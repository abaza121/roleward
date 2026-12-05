"""I1.23 acceptance tests: the input router on the real application and its published contract.

The I1.19 router is mounted by `create_app`, so these tests never build a router or an application
of their own and never override a dependency: every request goes through the real session, CSRF,
journey-scope and intake wiring the deployed process serves.

Each test proves one acceptance item of the card:

* a fresh real application registers an account, reads its session, creates and reads a journey,
  stores a pasted input, lists and reads it inside the caller's scope, and refuses a preview that
  the document gates block — with the refusal storing nothing and leaving the earlier snapshot
  readable;
* a foreign journey answers the identical `NOT_FOUND` body, status and headers as an unknown one for
  a scoped read, a save with a valid body and a PDF upload, so owner and journey scope are decided
  server-side before a byte of the body is read;
* the four routes are registered and documented in every environment, answered with `401` without a
  session and absent from the dev-only gate: only `ROLEWARD_ENV=dev` adds the fixture routes, while
  the input routes exist everywhere and no environment serves an unscoped variant;
* the published document names the four versioned paths and their failure envelope, publishes the
  preview provenance as reusable component schemas, keeps raw PDF bytes, credentials and internal
  adapter types out of the contract, and resolves every reference it contains — which is what the
  pinned client generator needs to bundle it;
* the committed `backend/openapi.json` already carries the mounted routes and schemas, so the
  published artefact matches the application without a re-export;
* every status a refusal path can answer is declared on the operation that answers it, including
  the `503` a refused fixture URL produces on the save route and the `503` a blocked document
  produces on the preview route;
* the read publishes the stored locator and lineage of an input, which is what lets a reload report
  the provenance the application service claims it reports;
* the input audit record reaches stderr when the process configures no logging at all, which is the
  default server configuration PRD US-03 AC3's auditability rests on.

Status mapping note
-------------------
The card asks whether the published contract still describes the actual statuses. It does: the save
route documents `413` and `415` beside the mapped `422`, and this module performs all three, proving
each answers the shared failure envelope. Since CP9 the two transport refusals carry their own typed
codes — `PAYLOAD_TOO_LARGE` (413) and `UNSUPPORTED_MEDIA_TYPE` (415) — each with exactly one
`CODE_TO_STATUS` row, and the central mapper renders them instead of a route-local envelope.
`INVALID_DOCUMENT` keeps its single 422 row for a document whose content is malformed or
unsupported, which is why the blocked-signature preview below still answers it.

Every value is synthetic: `example.test` addresses, invented advert text, a payload that is not a
PDF, a migrated copy of the session's database template and telemetry switched off. Nothing here
opens a socket, calls a provider or reads a real document; the suite's autouse network guard stays
in force.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient

from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME
from roleward.api.routes import i1_inputs
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.dev import cli
from roleward.engine.ports.pdf_preview import BAD_SIGNATURE_MESSAGE

#: Environment the walkthrough application reports. `test` is not `dev`, so no fixture route is
#: mounted and the walkthrough proves the input routes are not behind the development flag.
TEST_ENVIRONMENT: Final[str] = "test"

#: Every environment the mounted routes must serve. `dev` is included to prove the routes are not
#: added by the same flag that adds the dev fixture routes.
ENVIRONMENTS: Final[tuple[str, ...]] = ("dev", "test", "staging", "production")

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"
OTHER_EMAIL: Final[str] = "other@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
PASSWORD: Final[str] = "correct horse battery staple"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
JOURNEY_KEY: Final[str] = "registration-journey-key-0001"
INPUT_KEY: Final[str] = "registration-input-key-0001"

#: The US-04 form every journey create submits: a four-week interview sprint at ten hours a week.
JOURNEY_FORM: Final[Mapping[str, object]] = {
    "mode": "interview_sprint",
    "starts_on": "2026-01-05",
    "duration_weeks": 4,
    "hours_per_week": 10,
}

#: Synthetic submitted text: two lines, so the read can prove the exact stored text.
PASTED_TEXT: Final[str] = (
    "Synthetic advert: platform engineer.\nMust have: reliable work on a public API.\n"
)

#: Title, applicability and kind the snapshot records; all synthetic.
TITLE: Final[str] = "Synthetic platform advert"
APPLICABILITY: Final[str] = "Synthetic sprint"
KIND: Final[str] = "job_text"

#: A payload that does not begin with the PDF signature, declared as a PDF all the same. The
#: preview port refuses it on its own gates, which is the blocked preview the card exercises.
BLOCKED_UPLOAD: Final[bytes] = b"This is a text file, not a PDF at all.\n"

#: A journey identifier nobody holds, in the `journey:<uuid7>` grammar the path accepts.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"

#: An input identifier nobody holds, in the `source:<uuid7>` grammar the path accepts.
UNKNOWN_INPUT: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000ff"

#: The four mounted route templates, with their parameters unfilled, as the document spells them.
INPUT_PATHS: Final[tuple[str, ...]] = (
    "/api/v1/journeys/{journey_id}/inputs",
    "/api/v1/journeys/{journey_id}/inputs/pdf-preview",
    "/api/v1/journeys/{journey_id}/inputs/{input_id}",
)

#: Operations the four paths publish, so a rename or a dropped route fails here.
EXPECTED_OPERATIONS: Final[frozenset[str]] = frozenset(
    {
        "createJourneyInput",
        "listJourneyInputs",
        "previewJourneyInputPdf",
        "readJourneyInput",
    }
)

#: Reference shape the generated client must be able to resolve: everything local.
LOCAL_REFERENCE_PREFIX: Final[str] = "#/"

#: Prefix a reference to a published component schema carries.
COMPONENT_SCHEMA_PREFIX: Final[str] = "#/components/schemas/"

#: Name of the JSON-Schema definitions block an inline fragment carries, which a published document
#: must not contain because its pointers cannot be resolved from a path item.
INLINE_DEFINITIONS_KEY: Final[str] = "$defs"

#: Request-body members the published submission schema may carry: the six documented submission
#: fields plus the contract version every strict model publishes. Any further member would be a
#: contract change, and none of these names an owner, a journey or a source identifier.
SUBMISSION_MEMBERS: Final[frozenset[str]] = frozenset(
    {"schema_version", "kind", "title", "applicability", "publisher", "text", "url", "preview"}
)

#: Request header a probe pins to one value, so two responses differ only by their own payload.
REQUEST_ID_HEADER: Final[str] = "X-Request-ID"

#: The pinned correlation value of a foreign/unknown comparison pair.
PROBE_REQUEST_ID: Final[str] = "input-registration-scope-probe"

#: Names that would mean a credential, a raw document or an internal adapter type was published.
FORBIDDEN_CONTRACT_TEXT: Final[tuple[str, ...]] = (
    "PdfUpload",
    "FixturePdfPreview",
    "FixtureSourceAcquisition",
    "llm_api_key",
    "api_key",
    "SecretStr",
    "password",
    "owner_id",
)


def _settings(database_path: Path, *, environment: str = TEST_ENVIRONMENT) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; the migrated fixture copy for the
            walkthrough, an absent path for the session sweep.
        environment: Environment name the application reports; `dev` mounts the fixture routes.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=environment,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


@contextmanager
def _client(database_path: Path, *, environment: str = TEST_ENVIRONMENT) -> Generator[httpx.Client]:
    """Serve one real application over `database_path` and dispose it on exit.

    Args:
        database_path: SQLite file the application should use.
        environment: Environment name the application reports.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply. The
        context manager runs the lifespan, so the engine's file handle is released on every
        platform when the block exits.

    Notes:
        Starlette types `TestClient` against `httpx2`, which this project does not install; the cast
        restores the base its response members come from, as the other API tests do.
    """
    with TestClient(
        create_app(_settings(database_path, environment=environment)), base_url=BASE_URL
    ) as client:
        yield cast("httpx.Client", client)


def _register(client: httpx.Client, *, email: str = LEARNER_EMAIL) -> dict[str, object]:
    """Register the synthetic account and return the session view it received.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Address to register; the default is the module's synthetic learner.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return _result(response)


def _create_journey(
    client: httpx.Client, csrf: str, *, key: str = JOURNEY_KEY
) -> dict[str, object]:
    """Create the synthetic account's journey through the real route.

    Args:
        client: Signed-in client.
        csrf: Session's CSRF token, which the unsafe request must present.
        key: `Idempotency-Key` value for the create.

    Returns:
        The created journey document.
    """
    response = client.post(
        "/api/v1/journeys",
        json=dict(JOURNEY_FORM),
        headers={"Idempotency-Key": key, CSRF_HEADER_NAME: csrf},
    )
    assert response.status_code == 201, response.text
    return _result(response)


def _inputs_path(journey: str) -> str:
    """Return the collection path of one journey's inputs.

    Args:
        journey: Journey identifier.

    Returns:
        The request path, without a trailing slash so no redirect is answered.
    """
    return f"/api/v1/journeys/{journey}/inputs"


def _preview_path(journey: str) -> str:
    """Return the PDF preview path of one journey.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_inputs_path(journey)}/pdf-preview"


def _save_headers(csrf: str, *, key: str = INPUT_KEY) -> dict[str, str]:
    """Build the headers of one JSON input save.

    Args:
        csrf: Session's CSRF token.
        key: `Idempotency-Key` value that makes the save replayable.

    Returns:
        The request headers, including the JSON media type the route requires.
    """
    return {"Content-Type": "application/json", "Idempotency-Key": key, CSRF_HEADER_NAME: csrf}


def _submission(text: str = PASTED_TEXT) -> bytes:
    """Serialise one pasted-text submission body.

    Args:
        text: Text the submission carries.

    Returns:
        The UTF-8 encoded JSON body.
    """
    return json.dumps(
        {"kind": KIND, "title": TITLE, "applicability": APPLICABILITY, "text": text}
    ).encode("utf-8")


def _json(response: httpx.Response) -> dict[str, object]:
    """Return one response body as a JSON object.

    Args:
        response: Response to read.

    Returns:
        The parsed body.
    """
    parsed: object = response.json()
    assert isinstance(parsed, dict)
    return cast("dict[str, object]", parsed)


def _object(value: object) -> dict[str, object]:
    """Narrow one JSON value to an object.

    Args:
        value: Value read from a document or a response body.

    Returns:
        The value as a JSON object.
    """
    assert isinstance(value, dict), value
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a document or a response body.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list), value
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one JSON value to a string.

    Args:
        value: Value read from a document or a response body.

    Returns:
        The value as text.
    """
    assert isinstance(value, str), value
    return value


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result document.
    """
    return _object(_json(response)["result"])


def _failure_code(response: httpx.Response) -> str:
    """Return the typed code of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The closed error code as text.
    """
    return _text(_result(response)["code"])


def _inputs_in(client: httpx.Client, journey: str) -> list[dict[str, object]]:
    """List one journey's inputs through the real route.

    Args:
        client: Signed-in client.
        journey: Journey identifier.

    Returns:
        The listed input summaries.
    """
    response = client.get(_inputs_path(journey))
    assert response.status_code == 200, response.text
    return [_object(item) for item in _items(_result(response)["inputs"])]


def _walk(value: object) -> Generator[object]:
    """Yield one JSON value and every value nested inside it, depth first.

    Args:
        value: Any JSON value.

    Yields:
        The value itself, then the values it contains.
    """
    yield value
    if isinstance(value, dict):
        for child in cast("dict[str, object]", value).values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in cast("list[object]", value):
            yield from _walk(child)


def _document() -> dict[str, object]:
    """Return the document a fresh real application publishes.

    Returns:
        The OpenAPI document of an application built with the fixture-mode settings the exporter
        uses for the environment name, so the assertion reads the same routes a deployment serves.
    """
    return create_app(_settings(Path("data") / "absent.sqlite3")).openapi()


def _references(value: object) -> set[str]:
    """Collect every local JSON pointer one document contains.

    Args:
        value: Any JSON value, normally the whole OpenAPI document.

    Returns:
        The `#/...` references, with external references excluded because they point elsewhere.
    """
    found: set[str] = set()
    for nested in _walk(value):
        if isinstance(nested, dict):
            reference = cast("dict[str, object]", nested).get("$ref")
            if isinstance(reference, str) and reference.startswith(LOCAL_REFERENCE_PREFIX):
                found.add(reference)
    return found


def _resolves(document: object, reference: str) -> bool:
    """Report whether one local JSON pointer addresses a value in the document.

    Args:
        document: Whole OpenAPI document.
        reference: `#/...` pointer to resolve.

    Returns:
        True when every token of the pointer exists, so the pinned client generator can bundle it.
    """
    current = document
    for raw_token in reference.removeprefix(LOCAL_REFERENCE_PREFIX).split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            mapping = cast("dict[str, object]", current)
            if token not in mapping:
                return False
            current = mapping[token]
        elif isinstance(current, list) and token.isdigit():
            sequence = cast("list[object]", current)
            if int(token) >= len(sequence):
                return False
            current = sequence[int(token)]
        else:
            return False
    return True


def _reachable_schemas(fragments: list[object], schemas: Mapping[str, object]) -> dict[str, object]:
    """Collect the component schemas a part of the document reaches, transitively.

    Args:
        fragments: Document fragments to start from, normally the input path items.
        schemas: Every published component schema, keyed by name.

    Returns:
        The reached schemas by name, including the ones the reached schemas reference.
    """
    reached: dict[str, object] = {}
    pending = list(fragments)
    while pending:
        fragment = pending.pop()
        for reference in _references(fragment):
            if not reference.startswith(COMPONENT_SCHEMA_PREFIX):
                continue
            name = reference.removeprefix(COMPONENT_SCHEMA_PREFIX)
            if name in reached or name not in schemas:
                continue
            reached[name] = schemas[name]
            pending.append(schemas[name])
    return reached


def _responses(operation: Mapping[str, object]) -> Mapping[str, object]:
    """Return one operation's documented responses.

    Args:
        operation: Path operation object.

    Returns:
        The responses object, keyed by status code.
    """
    return _object(operation["responses"])


def _documented_failure(operation: Mapping[str, object], status: str) -> Mapping[str, object]:
    """Return one documented failure response body schema.

    Args:
        operation: Path operation object.
        status: Status code key to read.

    Returns:
        The response's JSON schema, which must be the shared failure envelope.
    """
    response = _object(_responses(operation)[status])
    return _object(_object(_object(response["content"])["application/json"])["schema"])


def test_the_real_app_stores_reads_and_refuses_an_input_for_its_owner(
    migrated_db_path: Path,
) -> None:
    """A new account walks auth, journeys and inputs; a blocked preview stores none."""
    with _client(migrated_db_path) as client:
        session = _register(client)
        csrf = _text(session["csrf_token"])
        assert _text(session["owner_id"]).startswith("owner:")

        reloaded = client.get("/api/v1/auth/session")
        assert reloaded.status_code == 200
        assert _result(reloaded)["owner_id"] == session["owner_id"]
        assert reloaded.headers["Cache-Control"] == "no-store"

        journey = _create_journey(client, csrf)
        journey_id = _text(journey["journey_id"])
        assert journey["version"] == 1
        read_journey = client.get(f"/api/v1/journeys/{journey_id}")
        assert read_journey.status_code == 200
        assert _result(read_journey)["journey_id"] == journey_id

        saved = client.post(
            _inputs_path(journey_id),
            content=_submission(),
            headers=_save_headers(csrf),
        )
        assert saved.status_code == 201, saved.text
        assert saved.headers["Cache-Control"] == "no-store"
        stored = _result(saved)
        input_id = _text(stored["source_id"])
        assert input_id.startswith("source:")
        assert (stored["kind"], stored["title"], stored["replayed"]) == (KIND, TITLE, False)
        assert stored["byte_count"] == len(PASTED_TEXT.encode("utf-8"))
        assert "text" not in stored

        listed = _inputs_in(client, journey_id)
        assert [item["input_id"] for item in listed] == [input_id]
        assert "text" not in listed[0]

        read = client.get(f"{_inputs_path(journey_id)}/{input_id}")
        assert read.status_code == 200
        assert _result(read)["text"] == PASTED_TEXT
        assert _result(read)["authoritative"] is True
        # The read publishes what the save committed: the derived locator, and no lineage for a
        # paste, which is the reload claim the application service makes.
        assert _result(read)["locator"] == f"paste:{journey_id}"
        assert _result(read)["lineage"] is None

        blocked = client.post(
            _preview_path(journey_id),
            content=BLOCKED_UPLOAD,
            headers={"Content-Type": "application/pdf", CSRF_HEADER_NAME: csrf},
        )
        assert blocked.status_code == 422, blocked.text
        assert _failure_code(blocked) == "INVALID_DOCUMENT"
        assert _text(_result(blocked)["message"]) == BAD_SIGNATURE_MESSAGE
        assert BLOCKED_UPLOAD.decode("utf-8").strip() not in blocked.text

        # The preview wrote nothing: the one committed input is still the only one, and it is still
        # readable exactly as it was saved, which is what makes the refusal a paste fallback.
        assert [item["input_id"] for item in _inputs_in(client, journey_id)] == [input_id]
        assert client.get(f"{_inputs_path(journey_id)}/{input_id}").json() == read.json()


def test_the_transport_gates_answer_the_documented_statuses_with_the_shared_envelope(
    migrated_db_path: Path,
) -> None:
    """`413`, `415` and `503` are documented and real, and each carries the shared envelope."""
    save_operation = _object(
        _object(_object(_document()["paths"])[_inputs_path("{journey_id}")])["post"]
    )
    assert {"413", "415", "422", "503"} <= set(_responses(save_operation))
    for status in ("413", "415", "503"):
        assert _documented_failure(save_operation, status)["$ref"] == (
            "#/components/schemas/FailureEnvelope"
        )
    # The transport refusals name their own typed codes, and the published vocabulary lists both,
    # so a generated client switches on the code the operation documents.
    for status, code in (("413", "PAYLOAD_TOO_LARGE"), ("415", "UNSUPPORTED_MEDIA_TYPE")):
        description = _object(_responses(save_operation)[status])["description"]
        assert isinstance(description, str) and code in description
    published = _object(_object(_object(_document()["components"])["schemas"])["ErrorCode"])
    assert {"PAYLOAD_TOO_LARGE", "UNSUPPORTED_MEDIA_TYPE"} <= set(_items(published["enum"]))

    with _client(migrated_db_path) as client:
        csrf = _text(_register(client)["csrf_token"])
        journey_id = _text(_create_journey(client, csrf)["journey_id"])
        wrong_type = client.post(
            _inputs_path(journey_id),
            content=_submission(),
            headers={**_save_headers(csrf), "Content-Type": "text/plain"},
        )
        oversize = client.post(
            _inputs_path(journey_id),
            content=_submission().ljust(200_000, b" "),
            headers=_save_headers(csrf, key=f"{INPUT_KEY}-oversize"),
        )

    for response, expected_status in ((wrong_type, 415), (oversize, 413)):
        assert response.status_code == expected_status, response.text
        assert _result(response)["retryable"] is False
        assert _json(response)["status"] == "failed"
    assert _failure_code(wrong_type) == "UNSUPPORTED_MEDIA_TYPE"
    assert _failure_code(oversize) == "PAYLOAD_TOO_LARGE"
    # The refusals are the shared envelope: no submitted byte, path or filename is echoed, and the
    # only details are the D-06 allowlisted facts a client needs to correct the request.
    assert _result(oversize)["details"] == {"field": "body", "limit": 135_168}
    assert _result(wrong_type)["details"] == {"field": "content_type"}
    assert set(_result(oversize)) == {
        "code",
        "message",
        "details",
        "retryable",
        "schema_version",
    }
    for response in (wrong_type, oversize):
        assert PASTED_TEXT.strip() not in response.text
        assert TITLE not in response.text
        assert str(migrated_db_path) not in response.text


def test_the_audit_record_is_delivered_by_the_default_logging_configuration(
    migrated_db_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    """Building the application delivers the audit record to stderr with no logging configured."""
    audit_logger = logging.getLogger(i1_inputs.AUDIT_LOGGER_NAME)
    root = logging.getLogger()
    # A test run configures logging for its own capture, so the default process configuration is
    # reconstructed here: no handlers, the default root level and no level of the audit logger's
    # own. Everything is restored afterwards, so no other test inherits this state.
    saved_root_handlers = root.handlers[:]
    saved_root_level = root.level
    saved_audit_handlers = audit_logger.handlers[:]
    saved_audit_level = audit_logger.level
    saved_audit_propagate = audit_logger.propagate
    root.handlers.clear()
    audit_logger.handlers.clear()
    audit_logger.setLevel(logging.NOTSET)
    audit_logger.propagate = True
    try:
        with _client(migrated_db_path) as client:
            csrf = _text(_register(client)["csrf_token"])
            journey_id = _text(_create_journey(client, csrf)["journey_id"])
            saved = client.post(
                _inputs_path(journey_id), content=_submission(), headers=_save_headers(csrf)
            )
            assert saved.status_code == 201, saved.text
            refused = client.post(
                _preview_path(journey_id),
                content=BLOCKED_UPLOAD,
                headers={
                    "Content-Type": "application/pdf",
                    CSRF_HEADER_NAME: csrf,
                    "Idempotency-Key": f"{INPUT_KEY}-preview",
                },
            )
            assert refused.status_code == 422, refused.text

        enabled = audit_logger.isEnabledFor(i1_inputs.AUDIT_LOG_LEVEL)
        handler_levels = [handler.level for handler in audit_logger.handlers]
    finally:
        root.handlers[:] = saved_root_handlers
        audit_logger.handlers[:] = saved_audit_handlers
        audit_logger.setLevel(saved_audit_level)
        audit_logger.propagate = saved_audit_propagate

    assert enabled is True
    assert handler_levels == [i1_inputs.AUDIT_LOG_LEVEL]
    # Nothing else starts emitting: the root level and the other roleward loggers are untouched.
    assert root.level == saved_root_level
    delivered = capfd.readouterr().err
    assert "input_action action=save_input outcome=succeeded" in delivered
    assert "input_action action=preview_pdf outcome=refused code=INVALID_DOCUMENT" in delivered
    assert f"journey_id={journey_id}" in delivered
    assert f"input_id={_text(_result(saved)['source_id'])}" in delivered
    # The record is still the closed set: no submitted byte, title or page text is in it.
    assert PASTED_TEXT.strip() not in delivered
    assert TITLE not in delivered
    assert BLOCKED_UPLOAD.decode("utf-8").strip() not in delivered


def test_a_foreign_journey_is_the_identical_not_found_as_an_unknown_one(
    migrated_db_path: Path,
) -> None:
    """Another account's journey answers a read, a save and an upload exactly like an unknown id."""
    with _client(migrated_db_path) as owner:
        csrf = _text(_register(owner)["csrf_token"])
        foreign_journey = _text(_create_journey(owner, csrf)["journey_id"])

    with _client(migrated_db_path) as stranger:
        stranger_csrf = _text(_register(stranger, email=OTHER_EMAIL)["csrf_token"])
        pinned = {REQUEST_ID_HEADER: PROBE_REQUEST_ID}
        pairs = (
            (
                stranger.get(f"{_inputs_path(foreign_journey)}/{UNKNOWN_INPUT}", headers=pinned),
                stranger.get(f"{_inputs_path(UNKNOWN_JOURNEY)}/{UNKNOWN_INPUT}", headers=pinned),
            ),
            (
                stranger.get(_inputs_path(foreign_journey), headers=pinned),
                stranger.get(_inputs_path(UNKNOWN_JOURNEY), headers=pinned),
            ),
            (
                stranger.post(
                    _inputs_path(foreign_journey),
                    content=_submission(),
                    headers={**_save_headers(stranger_csrf), **pinned},
                ),
                stranger.post(
                    _inputs_path(UNKNOWN_JOURNEY),
                    content=_submission(),
                    headers={**_save_headers(stranger_csrf), **pinned},
                ),
            ),
            (
                stranger.post(
                    _preview_path(foreign_journey),
                    content=BLOCKED_UPLOAD,
                    headers={
                        "Content-Type": "application/pdf",
                        CSRF_HEADER_NAME: stranger_csrf,
                        **pinned,
                    },
                ),
                stranger.post(
                    _preview_path(UNKNOWN_JOURNEY),
                    content=BLOCKED_UPLOAD,
                    headers={
                        "Content-Type": "application/pdf",
                        CSRF_HEADER_NAME: stranger_csrf,
                        **pinned,
                    },
                ),
            ),
        )

    for foreign, unknown in pairs:
        assert foreign.status_code == unknown.status_code == 404
        assert foreign.content == unknown.content
        assert foreign.json()["result"]["code"] == "NOT_FOUND"
        assert foreign.json()["result"]["details"] == {}
        assert {name: value for name, value in foreign.headers.items() if name != "date"} == {
            name: value for name, value in unknown.headers.items() if name != "date"
        }


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_input_routes_are_mounted_scoped_in_every_environment(
    tmp_path: Path, environment: str
) -> None:
    """Every environment serves the four routes; only `dev` adds the fixture routes."""
    absent = tmp_path / "absent" / "roleward.sqlite3"
    application = create_app(_settings(absent, environment=environment))
    paths = _object(_object(application.openapi())["paths"])

    assert set(INPUT_PATHS) <= set(paths)
    assert ("/api/v1/dev/fixtures" in paths) is (environment == "dev")
    # Publishing the document is idempotent: a second read returns the same document, so the
    # exporter, the committed file and a served document stay byte-comparable.
    assert application.openapi() == application.openapi()

    with TestClient(application, base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        journey_id = UNKNOWN_JOURNEY
        probes = (
            client.get(_inputs_path(journey_id)),
            client.get(f"{_inputs_path(journey_id)}/{UNKNOWN_INPUT}"),
            client.post(_inputs_path(journey_id), content=_submission()),
            client.post(_preview_path(journey_id), content=BLOCKED_UPLOAD),
        )

    for response in probes:
        assert response.status_code == 401, (environment, response.text)
        assert _failure_code(response) == "UNAUTHENTICATED"
        assert response.headers["WWW-Authenticate"] == "Session"
    assert not absent.exists(), "a refused request must not create the database file"


def test_the_published_contract_documents_the_input_and_preview_operations() -> None:
    """The real document names the four operations, their bodies and the shared failure envelope."""
    document = _document()
    paths = _object(document["paths"])
    schemas = _object(_object(document["components"])["schemas"])
    operations = {
        _text(_object(_object(paths[path])[method])["operationId"])
        for path in INPUT_PATHS
        for method in _object(paths[path])
        if method in {"get", "post"}
    }
    assert operations == set(EXPECTED_OPERATIONS)

    collection = _object(paths[_inputs_path("{journey_id}")])
    preview = _object(paths[_preview_path("{journey_id}")])
    single = _object(paths["/api/v1/journeys/{journey_id}/inputs/{input_id}"])

    for operation in (collection["post"], collection["get"], preview["post"], single["get"]):
        responses = _object(operation)
        assert {"401", "404", "422"} <= set(_responses(responses))
        for status in ("401", "404", "422"):
            assert _documented_failure(responses, status)["$ref"] == (
                "#/components/schemas/FailureEnvelope"
            )

    # Both unsafe operations declare the 503 their content port answers, so a typed caller can
    # represent the paste-fallback refusal PRD US-02 AC2 depends on.
    for operation in (collection["post"], preview["post"]):
        responses = _object(operation)
        assert "503" in _responses(responses)
        assert _documented_failure(responses, "503")["$ref"] == (
            "#/components/schemas/FailureEnvelope"
        )

    # The read publishes the locator and the stored lineage, and lineage is nullable because a row
    # written before the field existed carries none.
    read_schema = _object(_object(schemas["StoredInputResult"])["properties"])
    assert read_schema["locator"] == {"minLength": 1, "title": "Locator", "type": "string"}
    assert _object(read_schema["lineage"])["anyOf"] == [
        {"$ref": "#/components/schemas/StoredPreviewLineage"},
        {"type": "null"},
    ]
    stored_lineage = _object(schemas["StoredPreviewLineage"])["properties"]
    assert set(_object(stored_lineage)) == {
        "captured_at",
        "content_hash",
        "edited",
        "page_locators_retained",
        "schema_version",
    }

    submission = _object(
        _object(_object(_object(collection["post"])["requestBody"])["content"])["application/json"]
    )
    submission_schema = _object(submission["schema"])
    assert set(_object(submission_schema["properties"])) == SUBMISSION_MEMBERS
    assert submission_schema["additionalProperties"] is False

    binary = _object(
        _object(_object(_object(preview["post"])["requestBody"])["content"])["application/pdf"]
    )
    assert binary["schema"] == {"type": "string", "format": "binary"}

    # Preview provenance is published as reusable components rather than an inline fragment whose
    # document-root pointers a path item cannot resolve.
    provenance = _object(schemas["PreviewProvenance"])
    assert "content_hash" in _object(provenance["properties"])
    assert _object(provenance["properties"])["pages"] == {
        "default": [],
        "items": {"$ref": "#/components/schemas/PreviewPage"},
        "title": "Pages",
        "type": "array",
    }
    assert "PreviewPage" in schemas

    for nested in _walk(document):
        if isinstance(nested, dict):
            assert INLINE_DEFINITIONS_KEY not in nested
    assert [
        reference for reference in _references(document) if not _resolves(document, reference)
    ] == []
    serialised = json.dumps(
        {
            "paths": {path: paths[path] for path in INPUT_PATHS},
            "components": {
                "schemas": _reachable_schemas([paths[path] for path in INPUT_PATHS], schemas)
            },
        },
        sort_keys=True,
    )
    for forbidden in FORBIDDEN_CONTRACT_TEXT:
        assert forbidden not in serialised, forbidden


def test_the_committed_document_already_carries_the_mounted_routes() -> None:
    """The committed artefact is the fresh export of the mounted application, not an older one."""
    assert cli.openapi_drift() == ()
    committed = _object(json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8")))
    paths = _object(committed["paths"])
    schemas = _object(_object(committed["components"])["schemas"])

    assert set(INPUT_PATHS) <= set(paths)
    assert {
        _text(_object(_object(paths[path])[method])["operationId"])
        for path in INPUT_PATHS
        for method in _object(paths[path])
        if method in {"get", "post"}
    } == set(EXPECTED_OPERATIONS)
    assert {"PreviewPage", "PreviewProvenance", "FailureEnvelope"} <= set(schemas)
