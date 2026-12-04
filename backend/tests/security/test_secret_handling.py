"""Secret handling across every outward surface: one planted credential, one proof (criterion 9).

Plan section 3 exit criterion 9 requires that no secret can reach logs, error payloads, OpenAPI
output or the built bundle, and section 7 fixes the mechanism: the provider key is read once, held
in a `SecretStr`, and never rendered, logged, exported or sent to the browser. Four modules already
prove the part of that rule each of them owns:

* `tests/api/test_settings.py` — the mask on every settings rendering, the fail-fast startup
  messages, and the meta, health, OpenAPI and not-found bodies plus the access log for one app;
* `tests/api/test_health.py` — the meta and health bodies, their headers, and the forbidden key
  names in the served OpenAPI document;
* `tests/api/test_openapi.py` — export determinism, the drift check and the committed document's
  forbidden field names;
* `tests/invariants/test_redaction.py` — the engine's trace and error-payload redaction and the D-06
  detail allowlist.

This module asserts the union of those surfaces instead of restating their individual cases. One
synthetic credential is configured in a real application, and every surface that application can
produce is swept for it in one place: the body and every header of every documented route (in both
the `dev` and the non-`dev` feature-flag states, and including the OpenAPI document the server
itself serves), the committed OpenAPI export, the failure envelope of a request whose path carries a
credential, a caller-supplied credential in a request header, every field of every log record a
sweep produces (including the server-side traceback of an unhandled defect), the renderings of the
settings object that holds the value, and — when a local build exists — the built frontend bundle.

Two invariants keep the proof from passing vacuously. The credential really is configured in the
application under test, read back through `get_secret_value()`, so an empty key cannot make every
"not in" assertion trivially true. And the value planted is a value the scan would catch: it matches
the credential-shaped pattern recorded as finding F-01, so a leak of this exact value would fail the
bundle scan rather than slip past a pattern no real key matches.

Scope notes.

* **The bundle is conditional here.** The backend CI job never builds the frontend, so
  `frontend/dist` is absent there and the bundle test skips with that reason. The guarantee in CI is
  the "Scan the built bundle for secret-shaped content" step of the frontend job in
  `.github/workflows/ci.yml`, which runs after `npm run build` and greps with the same two pattern
  lists as `CREDENTIAL_PATTERN` and `CONFIGURATION_TERMS` below. After a local `npm run build` this
  module covers the bundle too.
* **A credential a caller puts in a URL is not asserted against the log.** `middleware.py` records
  the request target on purpose — method, path, status, duration and request id, with bodies,
  headers and the query string deliberately unread — so a credential placed in a path becomes the
  caller's own text in an access log, not a configured secret escaping. The log sweep therefore
  requests credential-free targets, and the rejected-path test asserts on the response only.
"""

from __future__ import annotations

import json
import logging
import re
from http import HTTPStatus
from pathlib import Path
from typing import Final, NoReturn, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from roleward.api.app import create_app
from roleward.api.middleware import ACCESS_LOGGER_NAME
from roleward.api.routes import dev_fixtures
from roleward.api.settings import Settings
from roleward.dev import cli
from roleward.dev.fixtures import FixtureError

#: The one synthetic credential this module plants in every application it builds.
#:
#: No provider issued it and it grants nothing. It is shaped like a real key on purpose: it matches
#: `CREDENTIAL_PATTERN`, so if this exact value ever escaped to a scanned surface the bundle scan
#: would catch it as well as the assertions below.
PLANTED_SECRET: Final[str] = "sk_live_SYNTHETICevidence0000000001"

#: Finding F-01's credential-shaped pattern, word for word the first pattern the frontend CI job
#: greps the built bundle for. The plan's literal `sk-` is deliberately absent: it matches the SVG
#: attribute `mask-type` inside React DOM's production bundle, so it would fail on a clean build.
CREDENTIAL_PATTERN: Final[str] = r"sk_live_|sk_test_|sk-proj-|sk-[A-Za-z0-9]{20,}"

#: Configuration terms a browser bundle must never carry; word for word the second list the
#: frontend CI job greps for.
CONFIGURATION_TERMS: Final[tuple[str, ...]] = ("VITE_", "ROLEWARD_", "api_key", "Bearer ")

#: Compiled form of `CREDENTIAL_PATTERN`, used by the assertions and by the bundle scan here.
CREDENTIAL_RE: Final[re.Pattern[str]] = re.compile(CREDENTIAL_PATTERN)

#: The masked rendering `SecretStr` produces; the safe value, not a leak of one.
MASKED_RENDERING: Final[str] = "**********"

#: Route serving the OpenAPI document. FastAPI keeps it out of `paths`, so the sweep adds it.
OPENAPI_PATH: Final[str] = "/openapi.json"

#: Frozen scenario the dev fetch-one route serves; it fills the one path parameter in the document.
GOLDEN_SCENARIO_ID: Final[str] = "backend-01"

#: Targets every sweep must request, so a routing change cannot leave the proof with nothing to do.
BASELINE_TARGETS: Final[tuple[str, ...]] = ("/healthz", "/api/v1/meta", OPENAPI_PATH)

#: Endpoint a live-mode configuration is pointed at. `.invalid` is reserved (RFC 2606) and the
#: suite's autouse socket guard rejects any lookup, so a request can never leave the machine.
PROVIDER_BASE_URL: Final[str] = "https://provider.invalid/v1"

#: Vite build output of this checkout. It exists only after `frontend` runs `npm run build`.
BUNDLE_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def _settings(tmp_path: Path, *, environment: str = "test", **overrides: object) -> Settings:
    """Build live-mode settings that carry the planted credential and write only inside `tmp_path`.

    Args:
        tmp_path: Test directory. Both configured paths point inside it and neither is created,
            because no I0 route opens a database or a storage directory.
        environment: Value of `ROLEWARD_ENV`; only `dev` registers the dev-only fixture routes.
        **overrides: Field values replacing any default above.

    Returns:
        Validated settings for one test.
    """
    values: dict[str, object] = {
        "env": environment,
        "llm_mode": "live",
        "llm_base_url": PROVIDER_BASE_URL,
        "llm_model": "evidence-model",
        "llm_api_key": PLANTED_SECRET,
        "llm_timeout_seconds": 5,
        "llm_max_retries": 0,
        "db_path": tmp_path / "absent-db" / "roleward.sqlite3",
        "storage_path": tmp_path / "absent-storage",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def _typed_client(client: TestClient) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        client: Client built by `TestClient` over the application under test.

    Returns:
        The same client, typed through the httpx base its response members come from, so strict
        pyright can type a status, a body and a header value.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install: the
        client falls back to the pinned `httpx` at runtime. The cast restores that base without
        wrapping, copying or otherwise changing the client.
    """
    return cast("httpx.Client", client)


def _documented_paths(application: FastAPI) -> tuple[str, ...]:
    """Return the route templates the application documents, with their parameters unfilled.

    Args:
        application: Application created by `create_app`.

    Returns:
        Sorted route templates, for example `/api/v1/dev/fixtures/{scenario_id}`.
    """
    documented = cast("dict[str, object]", application.openapi().get("paths"))
    assert documented, "the application must document at least one path"
    return tuple(sorted(documented))


def _sweep_targets(application: FastAPI) -> tuple[str, ...]:
    """Return one GET target per documented route, plus the document route itself.

    Args:
        application: Application created by `create_app`.

    Returns:
        The targets the response and log sweeps request. Every documented route is included without
        editing this function, so a route added later is swept; the OpenAPI document route is added
        by hand because FastAPI keeps it out of `paths`, and a route deliberately hidden from the
        document would have to be added the same way.
    """
    filled = [
        template.replace("{scenario_id}", GOLDEN_SCENARIO_ID)
        for template in _documented_paths(application)
    ]
    return (*filled, OPENAPI_PATH)


def _assert_no_credential(
    response: httpx.Response, surface: str, value: str = PLANTED_SECRET
) -> None:
    """Fail when a response body or any of its headers carries the credential under test.

    Args:
        response: Response produced by the real application.
        surface: Human-readable name of the surface, used to name the leak in the failure.
        value: Credential text to look for; the planted value unless a variant was submitted.
    """
    assert value not in response.text, f"{surface} leaked the credential in its body"
    for name, header in response.headers.items():
        assert value not in header, f"{surface} leaked the credential in header {name}"


def _log_record_text(record: logging.LogRecord) -> str:
    """Render every field of one log record, so no part of it can hide a value.

    Args:
        record: Captured record.

    Returns:
        What a log sink would receive (the formatted message, the formatted traceback and the
        stack information) followed by every field the record holds, its `extra` fields included.
        Formatting through a `logging.Formatter` is what carries the exception text; the field dump
        is what catches a value that only an unstructured `extra` key holds.
    """
    formatted = logging.Formatter().format(record)
    fields = "\n".join(f"{name}={value!r}" for name, value in sorted(record.__dict__.items()))
    return f"{formatted}\n{fields}"


def _raise_fixture_error(scenario_id: str, *, root: Path | None = None) -> NoReturn:
    """Stand in for the fixture loader on the one dev route that reaches it.

    Args:
        scenario_id: Scenario id the route asked for; only named in the failure message.
        root: Evaluations root the loader would have read; unused.

    Raises:
        FixtureError: Always. It is the failure the route lets propagate to the catch-all handler,
            which is the path that logs a server-side traceback and answers a generic `INTERNAL`.

    Notes:
        The message is content-free, exactly as the real loader's messages are, so the traceback the
        handler logs is a fair sample of what production would write.
    """
    raise FixtureError(f"scenario {scenario_id} is not the frozen set its manifest describes")


def test_the_planted_credential_is_configured_and_matches_the_scan_shape(tmp_path: Path) -> None:
    """The proof cannot pass vacuously: the key is set and is a shape the bundle scan catches."""
    settings = _settings(tmp_path)

    assert settings.llm_api_key.get_secret_value() == PLANTED_SECRET
    assert CREDENTIAL_RE.search(PLANTED_SECRET), "the scan would not catch the planted value"
    # F-01: a value carrying only the plan's literal `sk-` prefix is not a credential shape, which
    # is why both the scan and this module demand one of the shapes above instead.
    assert CREDENTIAL_RE.search("sk-live-evidence-0001") is None


def test_every_documented_route_response_carries_no_credential_in_body_or_headers(
    tmp_path: Path,
) -> None:
    """Every route of a key-configured app, in both feature-flag states, is clean on the wire."""
    for environment in ("test", "dev"):
        application = create_app(_settings(tmp_path, environment=environment))
        targets = _sweep_targets(application)
        assert set(BASELINE_TARGETS) <= set(targets), environment
        client = _typed_client(TestClient(application))

        for target in targets:
            response = client.get(target)
            # A 5xx would mean the sweep scanned an error page instead of the route's own payload.
            assert response.status_code < HTTPStatus.INTERNAL_SERVER_ERROR, (environment, target)
            _assert_no_credential(response, f"{environment} {target}")


def test_a_credential_in_a_request_header_is_neither_echoed_nor_logged(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Untrusted caller text: no response and no record repeats a sent credential."""
    caplog.set_level(logging.INFO)
    client = _typed_client(TestClient(create_app(_settings(tmp_path))))
    supplied = {"Authorization": f"Bearer {PLANTED_SECRET}", "X-Api-Key": PLANTED_SECRET}

    for target in BASELINE_TARGETS:
        _assert_no_credential(client.get(target, headers=supplied), target)

    for record in caplog.records:
        assert PLANTED_SECRET not in _log_record_text(record), record.name


def test_a_credential_in_a_request_path_is_not_echoed_by_the_failure_envelope(
    tmp_path: Path,
) -> None:
    """A credential submitted as a record id is answered with the envelope, never the value."""
    client = _typed_client(TestClient(create_app(_settings(tmp_path, environment="dev"))))
    # The scenario-id pattern admits lowercase letters, digits, dot, underscore and hyphen. The
    # planted value's mixed case is therefore rejected at request validation, while its lowercased
    # form is a legal id that reaches the loader and gets the same not-found envelope any unknown id
    # gets, so both error handlers are exercised by one credential.
    rejected = client.get(f"/api/v1/dev/fixtures/{PLANTED_SECRET}")
    unknown = client.get(f"/api/v1/dev/fixtures/{PLANTED_SECRET.lower()}")

    assert rejected.status_code == HTTPStatus.UNPROCESSABLE_CONTENT
    assert rejected.json()["result"]["code"] == "INVALID_DOCUMENT"
    # The rejection is reduced to where the value was submitted, never to the value itself.
    assert rejected.json()["result"]["details"] == {"field": "path.scenario_id"}
    assert unknown.status_code == HTTPStatus.NOT_FOUND
    assert unknown.json()["result"]["code"] == "NOT_FOUND"
    assert unknown.json()["result"]["details"] == {}

    for response, submitted in ((rejected, PLANTED_SECRET), (unknown, PLANTED_SECRET.lower())):
        _assert_no_credential(response, "a rejected request path", submitted)


def test_no_log_record_field_carries_the_credential_including_the_defect_traceback(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The access log, the defect traceback and every `extra` field are clean field by field."""
    caplog.set_level(logging.DEBUG)
    application = create_app(_settings(tmp_path, environment="dev"))
    # The dev fetch-one route reaches the catch-all handler through the real loader, so this is the
    # application's own 500 path rather than a probe route added for the test.
    monkeypatch.setattr(dev_fixtures, "load_scenario", _raise_fixture_error)
    client = _typed_client(TestClient(application, raise_server_exceptions=False))
    targets = (*_sweep_targets(application), "/missing")

    responses = {target: client.get(target) for target in targets}
    client.post("/healthz")

    # The defect branch answered the generic envelope and kept its traceback server-side; the exact
    # envelope shape is pinned in `tests/api/test_error_mapping.py`, so only the leak is asserted.
    defect = responses[f"/api/v1/dev/fixtures/{GOLDEN_SCENARIO_ID}"]
    assert defect.status_code == HTTPStatus.INTERNAL_SERVER_ERROR
    _assert_no_credential(defect, "the unhandled-defect envelope")

    # Two positive controls: the sweep really produced access records, and the traceback path ran.
    assert any(record.name == ACCESS_LOGGER_NAME for record in caplog.records)
    defect_records = [record for record in caplog.records if record.name == "roleward.api.error"]
    assert defect_records and defect_records[0].exc_info is not None

    for record in caplog.records:
        assert PLANTED_SECRET not in _log_record_text(record), record.name


def test_the_settings_that_hold_the_credential_render_it_masked(tmp_path: Path) -> None:
    """`repr`, `str` and JSON — of the model and of the field — never carry the value."""
    settings = _settings(tmp_path)
    assert settings.llm_api_key.get_secret_value() == PLANTED_SECRET

    renderings = {
        "repr(settings)": repr(settings),
        "str(settings)": str(settings),
        "settings.model_dump_json()": settings.model_dump_json(),
        "repr(settings.model_dump())": repr(settings.model_dump()),
        "repr(settings.llm_api_key)": repr(settings.llm_api_key),
        "str(settings.llm_api_key)": str(settings.llm_api_key),
    }
    for rendering, text in renderings.items():
        assert PLANTED_SECRET not in text, rendering

    # The masked form is the one rendering that may leave the process; `test_settings.py` pins it.
    assert settings.model_dump(mode="json")["llm_api_key"] == MASKED_RENDERING


def test_the_exported_document_covers_the_swept_routes_and_carries_no_credential(
    tmp_path: Path,
) -> None:
    """The committed export lists exactly the routes the sweep proves, and holds no credential."""
    application = create_app(_settings(tmp_path, environment="dev"))
    exported_text = cli.render_openapi()

    assert set(json.loads(exported_text)["paths"]) == set(_documented_paths(application))
    assert PLANTED_SECRET not in exported_text


def test_the_built_bundle_carries_no_credential_shape_or_configuration_term() -> None:
    """A local build is scanned with the CI step's two lists; CI owns the guarantee when absent."""
    if not BUNDLE_DIRECTORY.is_dir():
        pytest.skip(
            "frontend/dist is absent: the backend CI job never builds the frontend, so the built "
            "bundle is guaranteed by the bundle scan step of the frontend CI job, not here"
        )

    files = sorted(path for path in BUNDLE_DIRECTORY.rglob("*") if path.is_file())
    assert files, f"{BUNDLE_DIRECTORY} exists but holds no file to scan"
    # Without this, an empty or placeholder build directory would make the scan meaningless.
    assert any(path.suffix == ".js" for path in files), "the build produced no JavaScript to scan"

    offenders: list[str] = []
    for path in files:
        relative = path.relative_to(BUNDLE_DIRECTORY).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        if CREDENTIAL_RE.search(text):
            offenders.append(f"{relative}: credential-shaped string")
        for term in CONFIGURATION_TERMS:
            if term in text:
                offenders.append(f"{relative}: configuration term {term!r}")

    report = "\n".join(offenders)
    assert offenders == [], f"the built bundle carries secret-shaped content:\n{report}"
