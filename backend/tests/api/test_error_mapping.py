"""Error-code to status mapping and failure-envelope tests.

Plan section 6.6 and ADR-004 (D-06) put one `CODE_TO_STATUS` table at the transport boundary. This
module proves the two properties that keep it honest:

* **Exhaustive.** The table is iterated against `ErrorCode` itself, so a code added to the enum
  without a row — or a row for a code that no longer exists — fails the build instead of surfacing
  as an unhandled 500.
* **Exact.** Every row is compared with the documented status and retryability from plan section
  6.6, including the "conditional" 409 pair and the transient 503 pair.

The transport pair CP9 added is part of the same table: `PAYLOAD_TOO_LARGE` (413) and
`UNSUPPORTED_MEDIA_TYPE` (415) each have exactly one row, both final, and the input routes raise
them as `ValidationFailure` so the one handler here renders them instead of a route-local envelope.
`INVALID_DOCUMENT` keeps its single 422 row for malformed or unsupported document content.

The second half checks the rendered failure envelope: one row per code produces its mapped status,
the safe message and the allowlisted details; an unhandled defect becomes a generic `INTERNAL` 500
with a server-side traceback and nothing readable in the body; and an unknown route and a
scope-invisible record produce the identical `NOT_FOUND` body.
"""

from __future__ import annotations

import logging
from http import HTTPStatus
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from roleward.api.app import create_app
from roleward.api.errors import (
    CODE_TO_STATUS,
    INTERNAL_MESSAGE,
    ErrorMapping,
    FailureEnvelope,
    OperationFailure,
)
from roleward.api.settings import Settings
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import OperationResult
from roleward.engine.runtime.errors import (
    ConflictFailure,
    NotFoundFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)

#: The documented mapping from plan section 6.6, written out so a table edit must face review.
#:
#: H1 adds one additive row: `UNAUTHENTICATED` maps to 401. CP9 adds two more: the body-cap and
#: declared-type refusals map to 413 and 415. No existing row changes, so the contract version stays
#: 1 and the v1 error vocabulary stays frozen.
EXPECTED_MAPPING: Final[dict[ErrorCode, tuple[int, bool]]] = {
    ErrorCode.INVALID_DOCUMENT: (HTTPStatus.UNPROCESSABLE_CONTENT, False),
    ErrorCode.UNKNOWN_REFERENCE: (HTTPStatus.UNPROCESSABLE_CONTENT, False),
    ErrorCode.AMBIGUOUS_ENTITY: (HTTPStatus.UNPROCESSABLE_CONTENT, False),
    ErrorCode.POLICY_REJECTED: (HTTPStatus.UNPROCESSABLE_CONTENT, False),
    ErrorCode.NOT_FOUND: (HTTPStatus.NOT_FOUND, False),
    ErrorCode.ACCESS_DENIED: (HTTPStatus.FORBIDDEN, False),
    ErrorCode.UNAUTHENTICATED: (HTTPStatus.UNAUTHORIZED, False),
    ErrorCode.STALE_VERSION: (HTTPStatus.CONFLICT, False),
    ErrorCode.IDEMPOTENCY_CONFLICT: (HTTPStatus.CONFLICT, False),
    ErrorCode.BUDGET_EXCEEDED: (HTTPStatus.TOO_MANY_REQUESTS, False),
    ErrorCode.INVALID_MODEL_OUTPUT: (HTTPStatus.BAD_GATEWAY, False),
    ErrorCode.PROVIDER_UNAVAILABLE: (HTTPStatus.SERVICE_UNAVAILABLE, True),
    ErrorCode.SOURCE_UNAVAILABLE: (HTTPStatus.SERVICE_UNAVAILABLE, True),
    ErrorCode.INTERNAL: (HTTPStatus.INTERNAL_SERVER_ERROR, False),
    ErrorCode.PAYLOAD_TOO_LARGE: (HTTPStatus.CONTENT_TOO_LARGE, False),
    ErrorCode.UNSUPPORTED_MEDIA_TYPE: (HTTPStatus.UNSUPPORTED_MEDIA_TYPE, False),
}

#: Environment name the status-mapping tests report through the meta route settings.
TEST_ENVIRONMENT: Final[str] = "test"


def _settings() -> Settings:
    """Build fixture-mode settings that touch no shared path.

    Returns:
        Validated settings for one test.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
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
        pyright can type a returned status, header and JSON document.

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


def _client_with_domain_route(error: RolewardError) -> httpx.Client:
    """Build a client over an application exposing one route that raises a typed failure.

    Args:
        error: Domain failure the probe route raises.

    Returns:
        Test client for the created application.
    """
    app = create_app(_settings())

    @app.get("/probe/domain")
    def raise_domain_error() -> None:
        """Raise the typed failure under test."""
        raise error

    return _typed_client(TestClient(app))


def test_every_error_code_has_exactly_one_mapping() -> None:
    """The table covers the enum exactly once, in both directions and with no duplicate row."""
    assert set(CODE_TO_STATUS) == set(ErrorCode)
    assert len(CODE_TO_STATUS) == len(ErrorCode)
    for code, mapping in CODE_TO_STATUS.items():
        assert isinstance(mapping, ErrorMapping), f"{code} is not mapped by an ErrorMapping"
        assert isinstance(mapping.status_code, int)
        assert isinstance(mapping.retryable, bool)


@pytest.mark.parametrize("code", list(ErrorCode))
def test_each_mapping_matches_plan_section_6_6(code: ErrorCode) -> None:
    """Every row carries the documented status and retryability; a missing row fails collection."""
    expected_status, expected_retryable = EXPECTED_MAPPING[code]

    mapping = CODE_TO_STATUS[code]

    assert (mapping.status_code, mapping.retryable) == (expected_status, expected_retryable)


def test_the_expected_table_covers_every_enum_member() -> None:
    """The reviewed expectation cannot quietly omit a code the table maps."""
    assert set(EXPECTED_MAPPING) == set(ErrorCode)


def test_the_transport_codes_share_one_failure_family_and_one_status_each() -> None:
    """Both CP9 refusals are `ValidationFailure`s with a final, distinct transport status."""
    refusals = (
        ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            "the submitted input is too large",
            details={"field": "body", "limit": 135_168},
        ),
        ValidationFailure(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            "the request declared another media type",
            details={"field": "content_type"},
        ),
    )

    assert [type(refusal) for refusal in refusals] == [ValidationFailure, ValidationFailure]
    assert len({CODE_TO_STATUS[refusal.code] for refusal in refusals}) == 2
    assert [CODE_TO_STATUS[refusal.code].status_code for refusal in refusals] == [
        HTTPStatus.CONTENT_TOO_LARGE,
        HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
    ]
    assert not any(CODE_TO_STATUS[refusal.code].retryable for refusal in refusals)


@pytest.mark.parametrize("code", list(ErrorCode))
def test_every_code_renders_its_mapped_status_in_the_failure_envelope(code: ErrorCode) -> None:
    """Each code produces its mapped status, the safe message and an empty details object."""
    response = _client_with_domain_route(
        RolewardError(code, "The operation was refused for a documented reason.")
    ).get("/probe/domain")

    expected_status, expected_retryable = EXPECTED_MAPPING[code]
    assert response.status_code == expected_status
    body = response.json()
    assert body["status"] == "failed"
    assert body["result"]["code"] == code.value
    assert body["result"]["message"] == "The operation was refused for a documented reason."
    assert body["result"]["details"] == {}
    assert body["result"]["retryable"] is expected_retryable
    assert response.headers["X-Request-ID"]


def test_unhandled_exception_is_a_generic_internal_envelope_with_a_server_side_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An engine defect is logged with its traceback and answered without revealing it."""
    caplog.set_level(logging.ERROR)
    app = create_app(_settings())

    @app.get("/probe/defect")
    def raise_unexpected_error() -> None:
        """Raise an exception no handler declares, as an engine defect would."""
        raise RuntimeError("boom-internal-detail")

    client = _typed_client(TestClient(app, raise_server_exceptions=False))

    response = client.get("/probe/defect")

    assert response.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    body = response.json()
    assert body["status"] == "failed"
    assert body["result"]["code"] == ErrorCode.INTERNAL.value
    assert body["result"]["message"] == INTERNAL_MESSAGE
    assert body["result"]["details"] == {}
    assert body["result"]["retryable"] is False
    assert "boom-internal-detail" not in response.text
    assert "Traceback" not in response.text
    # The traceback is retained server-side, where an operator can diagnose it.
    assert "Traceback (most recent call last)" in caplog.text
    assert "RuntimeError: boom-internal-detail" in caplog.text
    internal_records = [record for record in caplog.records if record.name == "roleward.api.error"]
    assert internal_records and internal_records[0].exc_info is not None


def test_a_transient_code_is_retryable_even_when_the_raising_site_forgot() -> None:
    """The table is a floor: an unavailable provider is always reported retryable."""
    error = ProviderFailure(
        ErrorCode.PROVIDER_UNAVAILABLE,
        "The model provider is temporarily unavailable.",
    )

    body = _client_with_domain_route(error).get("/probe/domain").json()

    assert body["result"]["code"] == "PROVIDER_UNAVAILABLE"
    assert body["result"]["retryable"] is True


def test_a_conditional_conflict_may_widen_its_retryability() -> None:
    """A stale-version failure asks for a reload and retry, and the wire reports it."""
    error = ConflictFailure(
        ErrorCode.STALE_VERSION,
        "The record changed since it was read; reload the current version and retry.",
        details={"expected_version": 2, "actual_version": 3},
        retryable=True,
    )

    response = _client_with_domain_route(error).get("/probe/domain")

    assert response.status_code == HTTPStatus.CONFLICT
    assert response.json()["result"]["retryable"] is True
    assert response.json()["result"]["details"] == {"expected_version": 2, "actual_version": 3}


def test_allowlisted_details_are_serialised_and_nothing_else_is_available() -> None:
    """The failure envelope carries the D-06 allowlisted facts the engine attached."""
    error = ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        "The operation input does not satisfy its contract.",
        details={
            "field": "payload.title",
            "record_id": "journey:0190f3a0-1111-7000-8000-abcdefabcdef",
        },
    )

    body = _client_with_domain_route(error).get("/probe/domain").json()

    assert body["result"]["details"] == {
        "field": "payload.title",
        "record_id": "journey:0190f3a0-1111-7000-8000-abcdefabcdef",
    }


def test_an_unknown_route_and_an_invisible_record_have_the_identical_not_found_body() -> None:
    """D-06's no-existence-oracle rule holds at the transport: both failures are one body."""
    unknown_route = _client()
    invisible_record = _client_with_domain_route(NotFoundFailure())

    first = unknown_route.get("/no-such-route")
    second = invisible_record.get("/probe/domain")

    assert first.status_code == second.status_code == HTTPStatus.NOT_FOUND
    assert first.json() == second.json()
    assert first.json()["result"]["code"] == "NOT_FOUND"


def test_the_failure_envelope_is_strict_and_the_success_envelope_has_no_error_member() -> None:
    """The two envelope shapes stay separate: failure rejects unknown keys, success has no error."""
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        OperationFailure.model_validate(
            {
                "code": "NOT_FOUND",
                "message": "The requested record is not available.",
                "details": {},
                "retryable": False,
                "detail": "unexpected",
            }
        )
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        FailureEnvelope.model_validate(
            {
                "status": "failed",
                "result": {
                    "code": "NOT_FOUND",
                    "message": "The requested record is not available.",
                    "details": {},
                    "retryable": False,
                },
                "error": "unexpected",
            }
        )
    assert "error" not in OperationResult.model_fields
    assert "code" not in OperationResult.model_fields


def test_a_401_carries_the_session_challenge_and_no_other_code_does() -> None:
    """The challenge header belongs to `UNAUTHENTICATED` alone; every other code is unchanged."""
    challenged = _client_with_domain_route(
        RolewardError(ErrorCode.UNAUTHENTICATED, "Authentication is required.")
    ).get("/probe/domain")

    assert challenged.status_code == HTTPStatus.UNAUTHORIZED
    assert challenged.headers.get("WWW-Authenticate") == "Session"
    for code in ErrorCode:
        if code is ErrorCode.UNAUTHENTICATED:
            continue
        response = _client_with_domain_route(
            RolewardError(code, "The operation was refused for a documented reason.")
        ).get("/probe/domain")
        assert "WWW-Authenticate" not in response.headers, code


def test_a_method_mismatch_keeps_the_framework_status_because_no_code_maps_to_405() -> None:
    """A status no D-06 code describes keeps the framework's safe response, not a second format.

    This pins the current boundary: inventing a 405 mapping would break the one-table rule. F2 must
    revisit it if a non-GET route makes a method mismatch reachable in a client flow.
    """
    response = _client().post("/healthz")

    assert response.status_code == HTTPStatus.METHOD_NOT_ALLOWED
    assert "Traceback" not in response.text
