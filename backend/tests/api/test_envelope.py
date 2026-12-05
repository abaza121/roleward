"""Envelope and middleware tests: correlation, redaction, headers and the two response shapes.

Acceptance items covered here: request IDs propagate to the response and the access log, the access
log carries only the method, path, status, duration and request ID (never a query string, header or
body), the strict security header set is on every response including a 500, and an unknown route
returns the failure envelope rather than FastAPI's default `{"detail": ...}` body.

The success and failure shapes are deliberately different models: the success envelope is the
engine's `OperationResult`, which has no error member, and a failure is the minimal
`{status, result, schema_version}` document F2 exports.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient

from roleward.api.app import create_app
from roleward.api.errors import ERROR_LOGGER_NAME, INTERNAL_MESSAGE
from roleward.api.middleware import (
    ACCESS_LOGGER_NAME,
    LOGGED_PATH_MAX_LENGTH,
    REQUEST_ID_HEADER,
    REQUEST_ID_PATTERN,
    sanitise_log_text,
)
from roleward.api.settings import Settings
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import OperationResult
from roleward.engine.runtime.errors import BudgetFailure

#: Synthetic values that must never be copied into an access-log record.
QUERY_SECRET: Final[str] = "query-secret-value"
HEADER_SECRET: Final[str] = "header-secret-value"
BODY_SECRET: Final[str] = "body-secret-value"


def _settings() -> Settings:
    """Build fixture-mode settings that touch no shared path.

    Returns:
        Validated settings for one test.
    """
    return Settings(
        # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env="test",
        llm_mode="fixture",
        db_path=Path("data") / "absent.sqlite3",
        storage_path=Path("data") / "absent-private",
    )


def _typed_client(client: TestClient) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        client: Client built by `TestClient` over the application under test.

    Returns:
        The same client, typed through the httpx base its response members come from, so strict
        pyright can type a returned status, header, text and JSON document.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install: the
        client falls back to the pinned `httpx` at runtime. The cast restores that base without
        wrapping, copying or otherwise changing the client.
    """
    return cast("httpx.Client", client)


def _client() -> httpx.Client:
    """Build a typed client over an application created from fixture settings.

    Returns:
        Test client for the created application.
    """
    return _typed_client(TestClient(create_app(_settings())))


def _probe_client() -> httpx.Client:
    """Build a client over an application with the probe routes the middleware tests need.

    Returns:
        Test client that returns 500 responses instead of re-raising unhandled exceptions.
    """
    app = create_app(_settings())

    @app.post("/probe/echo")
    def echo(payload: dict[str, str]) -> dict[str, str]:
        """Return the body so a test can send a value that must never be logged."""
        return payload

    @app.get("/probe/domain")
    def raise_domain_error() -> None:
        """Raise a typed domain failure that the envelope handler renders."""
        raise BudgetFailure(ErrorCode.BUDGET_EXCEEDED, "The token budget is exhausted.")

    @app.get("/probe/defect")
    def raise_unexpected_error() -> None:
        """Raise a defect that the catch-all handler must hide from the client."""
        raise RuntimeError("defect-detail-must-not-leak")

    return _typed_client(TestClient(app, raise_server_exceptions=False))


def test_the_success_envelope_has_no_error_member_and_no_failure_status() -> None:
    """A successful route returns its own document; the failure shape is a separate model."""
    client = _client()

    health = client.get("/healthz").json()
    meta = client.get("/api/v1/meta").json()

    assert health == {"schema_version": 1, "status": "ok"}
    assert "result" not in health
    assert "status" not in meta
    assert "result" not in meta
    assert "error" not in OperationResult.model_fields


def test_the_failure_envelope_has_the_documented_stable_shape() -> None:
    """The failure body is `{status, result, schema_version}` with the typed error in `result`."""
    response = _client().get("/no-such-route")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")
    body = response.json()
    assert set(body) == {"schema_version", "status", "result"}
    assert body["schema_version"] == 1
    assert body["status"] == "failed"
    assert set(body["result"]) == {"schema_version", "code", "message", "details", "retryable"}
    assert body["result"]["code"] == "NOT_FOUND"
    assert body["result"]["message"] == "The requested record is not available."
    assert body["result"]["details"] == {}
    assert body["result"]["retryable"] is False
    # FastAPI's default detail body is not the API's error shape.
    assert "detail" not in body


def test_a_well_formed_request_id_is_propagated_to_response_and_access_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An inbound `X-Request-ID` is echoed and appears on the one access-log record."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER_NAME)
    request_id = "req-0190f3a0.abc:123"
    client = _client()

    response = client.get("/healthz", headers={REQUEST_ID_HEADER: request_id})

    assert response.headers[REQUEST_ID_HEADER] == request_id
    records = [record for record in caplog.records if record.name == ACCESS_LOGGER_NAME]
    assert len(records) == 1
    # Extra fields reach a LogRecord through its `__dict__`; there is no typed attribute.
    assert records[0].__dict__["request_id"] == request_id


def test_a_missing_request_id_is_minted_and_unique_per_request() -> None:
    """Each request without a correlation header gets its own well-formed identifier."""
    client = _client()

    first = client.get("/healthz").headers[REQUEST_ID_HEADER]
    second = client.get("/healthz").headers[REQUEST_ID_HEADER]

    assert REQUEST_ID_PATTERN.fullmatch(first)
    assert REQUEST_ID_PATTERN.fullmatch(second)
    assert first != second


def test_an_unsafe_request_id_is_replaced_instead_of_echoed() -> None:
    """A malformed correlation header is replaced so it cannot reach a header or a log record."""
    client = _client()

    response = client.get("/healthz", headers={REQUEST_ID_HEADER: "not a request id"})

    returned = response.headers[REQUEST_ID_HEADER]
    assert returned != "not a request id"
    assert REQUEST_ID_PATTERN.fullmatch(returned)
    assert re.fullmatch(r"[0-9a-f]{32}", returned)


def test_the_access_log_never_reads_the_query_string_a_header_or_the_body(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only method, path, status, duration and request ID are recorded."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER_NAME)
    request_id = "req-redaction-check"
    client = _probe_client()

    response = client.post(
        f"/probe/echo?token={QUERY_SECRET}",
        json={"note": BODY_SECRET},
        headers={"Authorization": f"Bearer {HEADER_SECRET}", REQUEST_ID_HEADER: request_id},
    )

    assert response.status_code == 200
    assert response.json() == {"note": BODY_SECRET}
    records = [record for record in caplog.records if record.name == ACCESS_LOGGER_NAME]
    assert len(records) == 1
    record = records[0]
    assert record.__dict__["request_id"] == request_id
    assert record.__dict__["method"] == "POST"
    assert record.__dict__["path"] == "/probe/echo"
    assert record.__dict__["status"] == 200
    assert isinstance(record.__dict__["duration_ms"], float)
    assert QUERY_SECRET not in caplog.text
    assert HEADER_SECRET not in caplog.text
    assert BODY_SECRET not in caplog.text
    assert "token=" not in caplog.text
    assert "Authorization" not in caplog.text


def test_a_control_character_in_the_request_target_cannot_forge_a_log_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An ANSI escape in a path reaches the log as inert text, not as a control sequence."""
    caplog.set_level(logging.INFO, logger=ACCESS_LOGGER_NAME)
    client = _client()

    response = client.get("/healthz%1B[31mred")

    assert response.status_code == 404
    records = [record for record in caplog.records if record.name == ACCESS_LOGGER_NAME]
    assert len(records) == 1
    logged_path = records[0].__dict__["path"]
    assert "\x1b" not in logged_path
    assert logged_path.startswith("/healthz?[31mred")
    assert "\x1b" not in caplog.text


def test_loggable_text_is_bounded_and_replaces_control_characters() -> None:
    """The log-field helper keeps ordinary text, replaces control characters and truncates."""
    assert sanitise_log_text("/api/v1/meta", 512) == "/api/v1/meta"
    assert sanitise_log_text("/a\x00b\tc\nd", 512) == "/a?b?c?d"
    assert sanitise_log_text("/" + "a" * 600, LOGGED_PATH_MAX_LENGTH) == "/" + "a" * 511


def test_the_error_log_sanitises_a_control_character_in_the_request_target(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A caller-controlled path segment cannot smuggle a control sequence into the error log."""
    caplog.set_level(logging.ERROR, logger=ERROR_LOGGER_NAME)
    app = create_app(_settings())

    @app.get("/probe/defect/{detail}")
    def raise_with_detail(detail: str) -> None:
        """Raise an unhandled defect for a caller-controlled path segment."""
        raise RuntimeError(f"defect for {detail}")

    client = _typed_client(TestClient(app, raise_server_exceptions=False))
    response = client.get("/probe/defect/%1B[31mred")

    assert response.status_code == 500
    records = [record for record in caplog.records if record.name == ERROR_LOGGER_NAME]
    assert len(records) == 1
    assert "\x1b" not in records[0].__dict__["path"]
    assert "\x1b" not in caplog.text


def test_every_response_carries_the_strict_security_headers_and_a_request_id() -> None:
    """Success, domain failure and unhandled defect share one header set, including the 500."""
    client = _probe_client()

    responses = {
        "health": client.get("/healthz"),
        "meta": client.get("/api/v1/meta"),
        "not-found": client.get("/no-such-route"),
        "domain-failure": client.get("/probe/domain"),
        "unhandled": client.get("/probe/defect"),
    }

    for name, response in responses.items():
        assert response.headers["X-Content-Type-Options"] == "nosniff", name
        assert response.headers["Referrer-Policy"] == "no-referrer", name
        policy = response.headers["Content-Security-Policy"]
        assert "default-src 'none'" in policy, name
        assert "frame-ancestors 'none'" in policy, name
        assert "unsafe-inline" not in policy, name
        assert REQUEST_ID_PATTERN.fullmatch(response.headers[REQUEST_ID_HEADER]), name
    assert responses["not-found"].status_code == 404
    assert responses["domain-failure"].status_code == 429
    assert responses["unhandled"].status_code == 500


def test_the_unhandled_failure_returns_the_generic_message_and_no_traceback() -> None:
    """A defect's text and traceback stay server-side; the client sees the fixed `INTERNAL` body."""
    response = _probe_client().get("/probe/defect")

    assert response.status_code == 500
    body = response.json()
    assert body["result"]["code"] == ErrorCode.INTERNAL.value
    assert body["result"]["message"] == INTERNAL_MESSAGE
    assert body["result"]["details"] == {}
    assert "defect-detail-must-not-leak" not in response.text
    assert "RuntimeError" not in response.text
    assert "Traceback" not in response.text
