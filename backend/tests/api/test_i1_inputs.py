"""I1.19 acceptance tests for the authenticated input routes.

These tests build a minimal application around `roleward.api.routes.inputs.router` and seed two
synthetic principals, their sessions and their journeys directly, so nothing here needs the real
application factory, the sign-in routes or a password hash. The real factory mounts the same router
and the published contract is the same object a deployment serves; `test_i1_input_registration.py`
proves that end.

Each test proves one part of the card:

* the session is resolved before anything else — every route answers `401` without a cookie, both
  unsafe routes answer `403` without the session's CSRF token, and a foreign or unknown journey is
  the identical `NOT_FOUND` for a valid body, a malformed body and an oversize body alike, so scope
  is decided before a byte of the body is read;
* the text body is capped at the 128 KiB private-text ceiling plus its documented envelope
  allowance, and the PDF body at the approved 10,000,000 bytes, both refused with the typed
  `PAYLOAD_TOO_LARGE` code and a `413` before parsing — including for a chunked body that declares
  no length, which is read chunk by chunk and stops at the cap, so no parser is ever reached;
* a wrong declared media type is refused with the typed `UNSUPPORTED_MEDIA_TYPE` code and a `415`
  before the body is read, and the preview port is never reached for it; both transport refusals are
  rendered by the central failure mapper, so the envelope is the one every other failure carries and
  nothing a caller submitted travels in it;
* a wrong signature and an unregistered digest are still refused by the port's own gates, a scan
  verdict that is not clean refuses before a parser is constructed, and a document of exactly the
  approved byte ceiling still reaches the port — so the route neither bypasses nor duplicates the
  document gates;
* a save requires an `Idempotency-Key`, a replay returns the snapshot the first attempt committed,
  and the same key with a different body is the existing `409` conflict;
* a preview stores nothing and is marked non-authoritative, and only the explicit confirmation saves
  the text, with lineage that keeps page locators for an unedited text and drops them once edited;
* a scoped read returns metadata only from the list, and from one input the exact, re-verified text,
  the locator the commit derived and the lineage stored beside a confirmed preview, while an input
  of another journey or account answers the identical `404`;
* the audit record carries an action, an outcome, a typed code and identifiers only, and neither the
  audit record nor any refusal body echoes a submitted byte, title, locator or page text.

Every fixture is synthetic: the database is a copy of the migrated template from `tests.conftest`,
the text is invented, the PDF is the committed synthetic preview fixture, and nothing here opens a
socket, calls a provider or touches a real CV. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.pdf_preview import FixturePdfPreview
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.adapters.source_fixtures import (
    BLOCKED_FIXTURE_URL,
    FIXTURE_JOB_TEXT,
    FIXTURE_JOB_URL,
    FixtureSourceAcquisition,
)
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.intake import (
    IDEMPOTENCY_KEY_MAX_LENGTH,
    IDEMPOTENCY_KEY_MIN_LENGTH,
)
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import inputs
from roleward.api.routes.inputs import (
    AUDIT_LOGGER_NAME,
    MAX_PDF_BODY_BYTES,
    MAX_SUBMISSION_BODY_BYTES,
)
from roleward.api.settings import Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.ports.pdf_preview import (
    BAD_SIGNATURE_MESSAGE,
    MAX_PDF_BYTES,
    OVERSIZE_FILE_MESSAGE,
    PDF_MEDIA_TYPE,
    SCAN_UNAVAILABLE_MESSAGE,
    WRONG_MEDIA_TYPE_MESSAGE,
    ParsedPdf,
    PdfPreview,
    PreviewedDocument,
    ScanVerdict,
)
from roleward.engine.ports.source_acquisition import FetchedSource, SourceAcquisition
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES, normalise_input_text

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"
STRANGER_EMAIL: Final[str] = "stranger@example.test"

#: Journey and session identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000001"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000002"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"
UNKNOWN_INPUT: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000ff"

#: Owner and session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-000000000011"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-000000000012"
LEARNER_SESSION: Final[str] = "session:0190f3a0-0000-7000-8000-000000000021"
STRANGER_SESSION: Final[str] = "session:0190f3a0-0000-7000-8000-000000000022"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-learner-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-stranger-session-token"
LEARNER_CSRF: Final[str] = "synthetic-learner-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-stranger-csrf-token"

#: Replay keys inside the documented 8..128 character URL-safe set.
SAVE_KEY: Final[str] = "synthetic-input.save.1"
REPLAY_KEY: Final[str] = "synthetic-input.replay.1"
CONFIRM_KEY: Final[str] = "synthetic-input.confirm.1"
EDIT_KEY: Final[str] = "synthetic-input.confirm.2"
URL_KEY: Final[str] = "synthetic-input.url.1"
PASTE_AFTER_KEY: Final[str] = "synthetic-input.paste.1"
CEILING_KEY: Final[str] = "synthetic-input.ceiling.1"

#: Synthetic submitted text, two lines so the offset space is visible, and an edited variant.
PASTED_TEXT: Final[str] = (
    "Synthetic advert: platform engineer.\nMust have: reliable work on a public API.\n"
)
EDITED_TEXT: Final[str] = (
    "Synthetic advert: platform engineer.\nMust have: reliable work on a public API, edited.\n"
)

#: Titles, applicability and a kind the snapshot records; all synthetic and all sentinel values the
#: audit and error assertions search for.
TITLE: Final[str] = "Synthetic platform advert"
EDITED_TITLE: Final[str] = "Synthetic edited advert"
APPLICABILITY: Final[str] = "Synthetic sprint"
KIND: Final[str] = "job_text"

#: Every sentinel a refusal body or an audit record must never echo. Each is distinctive enough that
#: a substring search cannot match a fixed message by accident.
SECRETS: Final[tuple[str, ...]] = (
    PASTED_TEXT.strip(),
    EDITED_TEXT.strip(),
    TITLE,
    EDITED_TITLE,
    APPLICABILITY,
)

#: The committed synthetic PDF fixture, resolved from this file rather than a working directory.
FIXTURE_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "i1_preview.pdf"

#: Page text of the approved fixture, one line per page, as the preview must extract it.
PAGE_TEXTS: Final[tuple[str, ...]] = (
    "Synthetic candidate summary: fixture data only.",
    "Synthetic experience: three years of made-up platform work.",
)

#: The preview text: the page texts joined with one LF each, as `PreviewedDocument` builds it.
EXPECTED_PREVIEW_TEXT: Final[str] = "\n".join(PAGE_TEXTS)

#: A PDF-shaped payload whose digest is not registered, so the fail-closed scanner refuses it.
UNREGISTERED_PDF: Final[bytes] = (
    b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"
)

#: A payload that does not begin with the PDF signature, declared as a PDF all the same.
NON_PDF_BYTES: Final[bytes] = b"This is a text file, not a PDF at all.\n"

#: The closed audit field set the routes may write, spelled out so a new field must face review.
AUDIT_FIELDS: Final[frozenset[str]] = frozenset(
    {"action", "outcome", "code", "request_id", "journey_id", "input_id", "content_hash"}
)

#: Fields a `logging.LogRecord` already carries; the difference is what the audit record added.
#: `message` is added by the handler's formatter, so it is a stock field of a captured record too.
_LOG_RECORD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        *vars(
            logging.LogRecord(
                name="", level=0, pathname="", lineno=0, msg="", args=(), exc_info=None
            )
        ),
        "message",
    }
)


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns.

    Attributes:
        email: Address the account was seeded with; never used to sign in.
        owner_id: Principal identifier every scoped row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token an unsafe request must echo in `X-CSRF-Token`.
        journey: Journey the principal owns.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header. A test that omits it proves the
                unsafe route's refusal.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


@dataclass(frozen=True, slots=True)
class _Counts:
    """Row counts of the four tables a refused or preview-only request must leave untouched."""

    records: int
    keys: int
    runs: int
    events: int


class _RecordingPreview:
    """`PdfPreview` decorator that records what the route handed the port.

    The route's promise is that it neither duplicates nor bypasses the document gates and that an
    upload refused at the transport never reaches the port. Recording the call is what makes both
    observable.

    Attributes:
        calls: Size and declared media type of every document the port was asked to preview.
    """

    def __init__(self, inner: FixturePdfPreview) -> None:
        """Bind the decorator to the fixture adapter that performs the work.

        Args:
            inner: Adapter implementing the gates and the parse.
        """
        self._inner = inner
        self.calls: list[tuple[int, str]] = []

    def preview(self, content: bytes, *, declared_media_type: str) -> PreviewedDocument:
        """Record and delegate one preview.

        Args:
            content: Uploaded bytes, exactly as the route read them.
            declared_media_type: Media type the client declared, as the route passed it through.

        Returns:
            The adapter's preview.

        Raises:
            PdfPreviewError: Whatever the adapter refuses, unchanged.
        """
        self.calls.append((len(content), declared_media_type))
        return self._inner.preview(content, declared_media_type=declared_media_type)


class _RecordingAcquisition:
    """`SourceAcquisition` decorator that records every locator the route tried to resolve.

    Attributes:
        calls: Locators the port was asked for, in call order.
    """

    def __init__(self, inner: FixtureSourceAcquisition) -> None:
        """Bind the decorator to the fixture adapter that performs the work.

        Args:
            inner: Adapter resolving the committed synthetic locators.
        """
        self._inner = inner
        self.calls: list[str] = []

    def fetch(self, locator: str) -> FetchedSource:
        """Record and delegate one fixture resolution.

        Args:
            locator: URL the route handed to the port.

        Returns:
            The resolved fixture text.

        Raises:
            SourceAcquisitionError: Whatever the adapter refuses, unchanged.
        """
        self.calls.append(locator)
        return self._inner.fetch(locator)


class _FixtureScanner:
    """`PdfScanner` double that answers one fixed verdict for any document.

    The gates are the port's, so a test can prove that each one refuses without needing a document
    that fails it for a second reason.

    Attributes:
        verdicts: Every verdict this scanner returned, in call order.
    """

    def __init__(self, verdict: ScanVerdict) -> None:
        """Store the verdict this scanner will answer.

        Args:
            verdict: Closed verdict to return for every document.
        """
        self._verdict = verdict
        self.verdicts: list[ScanVerdict] = []

    def scan(self, content: bytes) -> ScanVerdict:
        """Record and answer one declarative verdict.

        Args:
            content: Document the port asked about; unused beyond recording that it was asked.

        Returns:
            The fixed verdict.
        """
        del content
        self.verdicts.append(self._verdict)
        return self._verdict


class _FixtureParser:
    """`PdfParser` double that must never be called.

    Attributes:
        calls: How often a parse was requested. A gate that refused must leave this at zero.
    """

    def __init__(self) -> None:
        """Build a parser that records every call."""
        self.calls: list[bytes] = []

    def parse(self, content: bytes) -> ParsedPdf:
        """Record and refuse to parse: nothing should reach a parser in these tests.

        Args:
            content: Document the port would have parsed.

        Raises:
            AssertionError: Always, because a gate in front of the parser failed to refuse.
        """
        self.calls.append(content)
        raise AssertionError("a refused document reached the parser")


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine and the principals the tests act as.

    Attributes:
        client: Client whose requests the in-process application answers.
        engine: This test's migrated database engine.
        app: The application the client drives.
        preview: Preview port the routes were given, recording every call.
        acquisition: Acquisition port the routes were given, recording every call.
        learner: The principal the journey-scoped tests act as.
        stranger: A second principal owning the other journey.
        learner_input: Identifier of the input the learner stored, once a test stored one.
    """

    client: httpx.Client
    engine: Engine
    app: FastAPI
    preview: _RecordingPreview
    acquisition: _RecordingAcquisition
    learner: _Account
    stranger: _Account
    learner_input: str | None = None


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; the migrated fixture copy.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(
    engine: Engine,
    settings: Settings,
    *,
    preview: PdfPreview,
    acquisition: SourceAcquisition,
) -> FastAPI:
    """Build the minimal application these tests drive.

    The application carries exactly what the router depends on — the engine, the sign-in throttle
    the session dependency requires, a request-ID/logging/telemetry stack, the failure-envelope
    handlers — and the input router. The real factory is deliberately not used: it mounts the router
    in every environment, and this minimal application drives it without the sign-in flow.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle is derived from.
        preview: PDF preview port the routes must resolve.
        acquisition: URL acquisition port the routes must resolve.

    Returns:
        The configured application.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(inputs.router)
    # The two replaceable ports are overridden rather than replaced, so the routes still build their
    # service through the same dependency a deployment uses.
    application.dependency_overrides[inputs.input_preview_port] = lambda: preview
    application.dependency_overrides[inputs.input_acquisition_port] = lambda: acquisition
    return application


def _seed(engine: Engine, account: _Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey it owns.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=account.owner_id, created_at=issued_at)
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=account.owner_id,
                email=account.email,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=account.session_id,
                owner_id=account.owner_id,
                token_hash=hash_session_token(account.token),
                csrf_token=account.csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode="interview_sprint",
                status="active",
                title=TITLE,
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager is what releases the engine's file handle, so on Windows
        the temporary directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    preview = _RecordingPreview(FixturePdfPreview())
    acquisition = _RecordingAcquisition(FixtureSourceAcquisition())
    application = _build_app(engine, settings, preview=preview, acquisition=acquisition)
    _seed(engine, LEARNER)
    _seed(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                preview=preview,
                acquisition=acquisition,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the input routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness with both principals seeded.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _inputs_path(journey: str) -> str:
    """Return the collection path of one journey's inputs.

    Args:
        journey: Journey identifier.

    Returns:
        The request path, without a trailing slash so no redirect is answered.
    """
    return f"/api/v1/journeys/{journey}/inputs"


def _input_path(journey: str, input_id: str) -> str:
    """Return the read path of one input.

    Args:
        journey: Journey identifier.
        input_id: Input identifier.

    Returns:
        The request path.
    """
    return f"{_inputs_path(journey)}/{input_id}"


def _preview_path(journey: str) -> str:
    """Return the PDF preview path of one journey.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"{_inputs_path(journey)}/pdf-preview"


def _submission(*, text: str = PASTED_TEXT, title: str = TITLE) -> dict[str, object]:
    """Build one pasted-text submission body.

    Args:
        text: Text to submit.
        title: Display title to submit.

    Returns:
        The submission document, ready to be serialised as JSON.
    """
    return {"kind": KIND, "title": title, "applicability": APPLICABILITY, "text": text}


def _json_body(document: dict[str, object]) -> bytes:
    """Serialise one submission document to UTF-8 JSON bytes.

    Args:
        document: Submission document.

    Returns:
        The encoded body.
    """
    return json.dumps(document).encode("utf-8")


def _json_headers(account: _Account, key: str = SAVE_KEY, *, csrf: bool = True) -> dict[str, str]:
    """Build the headers of a JSON save request.

    Args:
        account: Principal presenting the session.
        key: `Idempotency-Key` value.
        csrf: Whether to include the session's CSRF header.

    Returns:
        The request headers.
    """
    headers = {"Content-Type": "application/json", **account.headers(csrf=csrf)}
    headers["Idempotency-Key"] = key
    return headers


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
        value: Value read from a response body.

    Returns:
        The value as a JSON object.
    """
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a response body.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list)
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one JSON value to a string.

    Args:
        value: Value read from a response body.

    Returns:
        The value as text.
    """
    assert isinstance(value, str)
    return value


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result document.
    """
    return _object(_json(response)["result"])


def _details(response: httpx.Response) -> dict[str, object]:
    """Return the allowlisted details of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The failure's details mapping.
    """
    return _object(_result(response)["details"])


def _failure_code(response: httpx.Response) -> str:
    """Return the typed code of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The closed error code as text.
    """
    return _text(_result(response)["code"])


def _count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The number of stored rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _counts(engine: Engine) -> _Counts:
    """Count the tables a refused or preview-only request must leave untouched.

    Args:
        engine: This test's engine.

    Returns:
        Record, idempotency-key, operation-run and event row counts.
    """
    return _Counts(
        records=_count(engine, RECORDS),
        keys=_count(engine, IDEMPOTENCY_KEYS),
        runs=_count(engine, OPERATION_RUNS),
        events=_count(engine, EVENTS),
    )


def _save(
    harness: _Harness,
    *,
    text: str = PASTED_TEXT,
    title: str = TITLE,
    key: str = SAVE_KEY,
    journey: str | None = None,
) -> httpx.Response:
    """Store one pasted text through the route.

    Args:
        harness: Served application and principals.
        text: Text to submit.
        title: Display title to submit.
        key: `Idempotency-Key` value.
        journey: Journey to save into; defaults to the learner's own.

    Returns:
        The response.
    """
    return harness.client.post(
        _inputs_path(LEARNER_JOURNEY if journey is None else journey),
        content=_json_body(_submission(text=text, title=title)),
        headers=_json_headers(harness.learner, key),
    )


def _preview(
    harness: _Harness, content: bytes, *, media_type: str = PDF_MEDIA_TYPE
) -> httpx.Response:
    """Preview one document through the route.

    Args:
        harness: Served application and principals.
        content: Document bytes.
        media_type: Media type to declare.

    Returns:
        The response.
    """
    return harness.client.post(
        _preview_path(LEARNER_JOURNEY),
        content=content,
        headers={"Content-Type": media_type, **harness.learner.headers()},
    )


#: One reader of a journey-scoped route: the request it makes for a named journey.
type JourneyReader = Callable[[_Harness, str], httpx.Response]


def _journey_readers() -> tuple[JourneyReader, ...]:
    """Build one request per route that can be aimed at an arbitrary journey.

    Returns:
        Readers for the input list, one input read and the PDF preview, so a test can compare the
        answer a foreign journey receives with the answer an unknown one receives.
    """

    def read_list(harness: _Harness, journey: str) -> httpx.Response:
        """Read one journey's input list.

        Args:
            harness: Served application and principals.
            journey: Journey to read.

        Returns:
            The response.
        """
        return harness.client.get(_inputs_path(journey), headers=harness.learner.headers())

    def read_input(harness: _Harness, journey: str) -> httpx.Response:
        """Read one input of one journey.

        Args:
            harness: Served application and principals.
            journey: Journey to read.

        Returns:
            The response.
        """
        return harness.client.get(
            _input_path(journey, UNKNOWN_INPUT), headers=harness.learner.headers()
        )

    def preview_input(harness: _Harness, journey: str) -> httpx.Response:
        """Preview the fixture PDF for one journey.

        Args:
            harness: Served application and principals.
            journey: Journey to preview for.

        Returns:
            The response.
        """
        return harness.client.post(
            _preview_path(journey),
            content=FIXTURE_PATH.read_bytes(),
            headers={"Content-Type": PDF_MEDIA_TYPE, **harness.learner.headers()},
        )

    return (read_list, read_input, preview_input)


# --------------------------------------------------------------------------------------------
# Scope, session and CSRF
# --------------------------------------------------------------------------------------------


def test_every_input_route_refuses_a_request_without_a_session(harness: _Harness) -> None:
    """No route runs a statement for a request that presented no session cookie."""
    before = _counts(harness.engine)
    requests: tuple[tuple[str, str, dict[str, str], bytes | None], ...] = (
        ("POST", _inputs_path(LEARNER_JOURNEY), _json_headers(LEARNER), _json_body(_submission())),
        ("GET", _inputs_path(LEARNER_JOURNEY), {"X-CSRF-Token": LEARNER_CSRF}, None),
        (
            "GET",
            _input_path(LEARNER_JOURNEY, UNKNOWN_INPUT),
            {"X-CSRF-Token": LEARNER_CSRF},
            None,
        ),
        ("POST", _preview_path(LEARNER_JOURNEY), {"Content-Type": PDF_MEDIA_TYPE}, b"%PDF-1.7\n"),
    )

    for method, path, headers, body in requests:
        # The headers carry the idempotency key and CSRF token but never a cookie, which is the one
        # thing the session dependency reads first.
        stripped = {name: value for name, value in headers.items() if name != "Cookie"}
        response = harness.client.request(method, path, headers=stripped, content=body)
        assert response.status_code == 401, (method, path)
        assert _failure_code(response) == "UNAUTHENTICATED"
        assert response.headers["WWW-Authenticate"] == "Session"

    assert _counts(harness.engine) == before


def test_an_unsafe_input_route_requires_the_session_csrf_token(harness: _Harness) -> None:
    """Both save and preview refuse an unsafe request whose CSRF header is missing or wrong."""
    before = _counts(harness.engine)
    missing = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(_submission()),
        headers=_json_headers(harness.learner, csrf=False),
    )
    wrong = harness.client.post(
        _preview_path(LEARNER_JOURNEY),
        content=FIXTURE_PATH.read_bytes(),
        headers={"Content-Type": PDF_MEDIA_TYPE, **harness.learner.headers(csrf=False)},
    )

    assert (missing.status_code, wrong.status_code) == (403, 403)
    assert _failure_code(missing) == "ACCESS_DENIED"
    assert _failure_code(wrong) == "ACCESS_DENIED"
    assert harness.preview.calls == []

    # A read is token-free, which is what keeps a resumed page loadable without an unsafe request.
    listed = harness.client.get(_inputs_path(LEARNER_JOURNEY), headers=harness.learner.headers())
    assert listed.status_code == 200
    assert _counts(harness.engine) == before


def test_a_foreign_or_unknown_journey_is_the_identical_not_found(harness: _Harness) -> None:
    """A journey of another account and an identifier nobody holds answer one identical 404.

    The comparison covers a valid body, a body that could not be parsed and a body larger than the
    transport cap: all three answer the scope refusal, because ownership is resolved before a byte
    of the body is read.
    """
    oversize = b" " * (MAX_SUBMISSION_BODY_BYTES + 1)
    attempts: tuple[tuple[str, bytes | None], ...] = (
        ("valid", _json_body(_submission())),
        ("malformed", b"{"),
        ("oversize", oversize),
    )

    for label, body in attempts:
        foreign = harness.client.post(
            _inputs_path(STRANGER_JOURNEY),
            content=body,
            headers=_json_headers(harness.learner),
        )
        unknown = harness.client.post(
            _inputs_path(UNKNOWN_JOURNEY),
            content=body,
            headers=_json_headers(harness.learner),
        )
        assert foreign.status_code == 404, label
        assert _failure_code(foreign) == "NOT_FOUND"
        assert (foreign.status_code, foreign.json()) == (unknown.status_code, unknown.json()), label

    for read in _journey_readers():
        foreign = read(harness, STRANGER_JOURNEY)
        unknown = read(harness, UNKNOWN_JOURNEY)
        assert foreign.status_code == 404
        assert (foreign.status_code, foreign.json()) == (unknown.status_code, unknown.json())

    # The preview port was never reached for a journey the caller cannot see.
    assert harness.preview.calls == []


def test_a_foreign_or_unknown_input_is_the_identical_not_found(harness: _Harness) -> None:
    """One input is visible only inside its owner and journey, and both refusals are identical."""
    saved = _save(harness)
    assert saved.status_code == 201
    input_id = _text(_result(saved)["source_id"])

    owned = harness.client.get(
        _input_path(LEARNER_JOURNEY, input_id), headers=harness.learner.headers()
    )
    stranger_input = harness.client.get(
        _input_path(STRANGER_JOURNEY, input_id), headers=harness.stranger.headers()
    )
    unknown = harness.client.get(
        _input_path(STRANGER_JOURNEY, UNKNOWN_INPUT), headers=harness.stranger.headers()
    )

    assert owned.status_code == 200
    assert stranger_input.status_code == 404
    assert _failure_code(stranger_input) == "NOT_FOUND"
    assert (stranger_input.status_code, stranger_input.json()) == (
        unknown.status_code,
        unknown.json(),
    )

    # The owner reading their own identifier through the other journey is the same refusal: the
    # journey is part of the scope, not a path decoration.
    crossed = harness.client.get(
        _input_path(STRANGER_JOURNEY, input_id), headers=harness.learner.headers()
    )
    assert crossed.status_code == 404
    assert crossed.json() == stranger_input.json()


def test_a_foreign_journey_is_refused_before_the_body_is_read(harness: _Harness) -> None:
    """An oversize body is a 404 and not a 413 when the journey is not the caller's."""
    response = harness.client.post(
        _inputs_path(STRANGER_JOURNEY),
        content=b" " * (MAX_SUBMISSION_BODY_BYTES + 1),
        headers=_json_headers(harness.learner),
    )

    assert response.status_code == 404
    assert _failure_code(response) == "NOT_FOUND"
    assert _counts(harness.engine).records == 0


# --------------------------------------------------------------------------------------------
# Bounded bodies and media types
# --------------------------------------------------------------------------------------------


def test_a_text_body_over_the_cap_is_refused_and_writes_nothing(harness: _Harness) -> None:
    """A text body above the cap is a 413 carrying the ceiling, and nothing is stored."""
    before = _counts(harness.engine)
    response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=b" " * (MAX_SUBMISSION_BODY_BYTES + 1),
        headers=_json_headers(harness.learner),
    )

    assert response.status_code == 413
    assert _failure_code(response) == "PAYLOAD_TOO_LARGE"
    assert _details(response) == {"field": "body", "limit": MAX_SUBMISSION_BODY_BYTES}
    assert harness.acquisition.calls == []
    assert _counts(harness.engine) == before


def test_a_chunked_text_body_over_the_cap_is_refused_without_a_declared_length(
    harness: _Harness,
) -> None:
    """The cap holds for a body streamed in chunks, which declares no `Content-Length` at all."""
    chunk = b" " * 8192
    chunks = MAX_SUBMISSION_BODY_BYTES // len(chunk) + 2

    def body() -> Iterator[bytes]:
        """Yield oversize chunks, one buffer at a time.

        Yields:
            One chunk of filler, so the total crosses the cap while streaming.
        """
        for _ in range(chunks):
            yield chunk

    response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=body(),
        headers=_json_headers(harness.learner),
    )

    assert response.status_code == 413
    assert _failure_code(response) == "PAYLOAD_TOO_LARGE"
    assert _details(response) == {"field": "body", "limit": MAX_SUBMISSION_BODY_BYTES}
    assert response.request.headers.get("Content-Length") is None
    # The refusal is the shared envelope: no submitted byte, chunk or count travels back to the
    # caller, so a streamed oversize body is refused exactly like a declared one.
    assert set(_result(response)) == {
        "code",
        "message",
        "details",
        "retryable",
        "schema_version",
    }
    assert _counts(harness.engine).records == 0


def test_a_text_of_the_exact_engine_ceiling_is_accepted(harness: _Harness) -> None:
    """The envelope allowance leaves the engine's own 128 KiB text ceiling reachable."""
    ceiling = "a" * MAX_INPUT_TEXT_BYTES
    response = _save(harness, text=ceiling, key=CEILING_KEY)

    assert response.status_code == 201
    document = _result(response)
    assert document["byte_count"] == MAX_INPUT_TEXT_BYTES
    assert document["content_hash"] == normalise_input_text(ceiling).content_hash


def test_a_wrong_media_type_is_refused_before_the_body_is_read(harness: _Harness) -> None:
    """A body declared as another media type is a 415, even when it is also oversize."""
    text_response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=b" " * (MAX_SUBMISSION_BODY_BYTES + 1),
        headers={**_json_headers(harness.learner), "Content-Type": "text/plain"},
    )
    pdf_response = _preview(
        harness, FIXTURE_PATH.read_bytes(), media_type="application/octet-stream"
    )
    absent_response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(_submission()),
        headers={
            name: value
            for name, value in _json_headers(harness.learner).items()
            if name != "Content-Type"
        },
    )

    assert (text_response.status_code, pdf_response.status_code) == (415, 415)
    assert absent_response.status_code == 415
    assert _failure_code(text_response) == "UNSUPPORTED_MEDIA_TYPE"
    assert _text(_result(text_response)["message"]) == inputs.SUBMISSION_MEDIA_TYPE_MESSAGE
    assert _details(text_response) == {"field": "content_type"}
    assert _failure_code(pdf_response) == "UNSUPPORTED_MEDIA_TYPE"
    assert _failure_code(absent_response) == "UNSUPPORTED_MEDIA_TYPE"
    assert _text(_result(pdf_response)["message"]) == WRONG_MEDIA_TYPE_MESSAGE
    assert _details(pdf_response) == {"field": "declared_media_type"}
    assert harness.preview.calls == []
    assert _counts(harness.engine).records == 0


def test_a_pdf_body_over_the_cap_is_refused_before_the_port(harness: _Harness) -> None:
    """The PDF cap is enforced by the transport, so the port never sees an oversize upload."""
    oversize = b"%PDF-" + b"0" * MAX_PDF_BYTES
    assert len(oversize) == MAX_PDF_BODY_BYTES + 5

    response = _preview(harness, oversize)

    assert response.status_code == 413
    assert _failure_code(response) == "PAYLOAD_TOO_LARGE"
    assert _text(_result(response)["message"]) == OVERSIZE_FILE_MESSAGE
    assert _details(response) == {"field": "content", "limit": MAX_PDF_BYTES}
    assert harness.preview.calls == []


def test_a_pdf_body_of_exactly_the_cap_still_reaches_the_port_gates(harness: _Harness) -> None:
    """Exactly the approved byte ceiling is read and then refused by the port's own scan gate."""
    at_limit = b"%PDF-" + b"0" * (MAX_PDF_BYTES - len(b"%PDF-"))
    assert len(at_limit) == MAX_PDF_BYTES

    response = _preview(harness, at_limit)

    assert response.status_code == 503
    assert _failure_code(response) == "SOURCE_UNAVAILABLE"
    assert _text(_result(response)["message"]) == SCAN_UNAVAILABLE_MESSAGE
    assert harness.preview.calls == [(MAX_PDF_BYTES, PDF_MEDIA_TYPE)]


def test_a_chunked_pdf_body_over_the_cap_is_refused_without_a_declared_length(
    harness: _Harness,
) -> None:
    """A PDF streamed in chunks with no `Content-Length` is refused at the cap, before the port."""
    chunk = b"0" * (MAX_PDF_BODY_BYTES // 8)
    total_chunks = MAX_PDF_BODY_BYTES // len(chunk) + 2
    served: list[int] = []

    async def body() -> AsyncIterator[bytes]:
        """Yield PDF-shaped chunks past the cap, recording each one the route pulls.

        Yields:
            The signature, then one chunk at a time. A chunk is recorded as it is produced, so the
            count is exactly what the route read: a route that read the whole stream would record
            every chunk, and one that stopped at the ceiling records fewer.
        """
        yield b"%PDF-"
        for _ in range(total_chunks):
            served.append(len(chunk))
            yield chunk

    async def send() -> httpx.Response:
        """Send the streamed upload to the application without buffering it first.

        Returns:
            The application's response. `httpx.ASGITransport` pulls the request body from the app's
            own `receive` callable, so the count of produced chunks is the route's read behaviour
            and not the client's; `TestClient` buffers the body before the app runs and cannot show
            this.
        """
        transport = httpx.ASGITransport(app=harness.app)
        async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as client:
            return await client.post(
                _preview_path(LEARNER_JOURNEY),
                content=body(),
                headers={"Content-Type": PDF_MEDIA_TYPE, **harness.learner.headers()},
            )

    response = asyncio.run(send())

    assert response.status_code == 413
    assert _failure_code(response) == "PAYLOAD_TOO_LARGE"
    assert _text(_result(response)["message"]) == OVERSIZE_FILE_MESSAGE
    assert _details(response) == {"field": "content", "limit": MAX_PDF_BODY_BYTES}
    # The route streamed rather than refusing a declared length: at least one chunk was pulled, and
    # the body was still in progress when the ceiling was crossed.
    assert 1 <= len(served) < total_chunks
    assert sum(served) >= MAX_PDF_BODY_BYTES
    # No partial document reached the port, and the parser behind it was never built or called.
    assert harness.preview.calls == []
    assert _counts(harness.engine).records == 0


# --------------------------------------------------------------------------------------------
# Idempotency and the store
# --------------------------------------------------------------------------------------------


def test_a_pasted_text_is_stored_once_and_replayed_by_key(harness: _Harness) -> None:
    """A retried save returns the snapshot the first attempt committed; a changed body conflicts."""
    first = _save(harness, key=SAVE_KEY)
    assert first.status_code == 201
    first_document = _result(first)
    assert first_document["replayed"] is False
    source_id = _text(first_document["source_id"])
    after_first = _counts(harness.engine)

    replay = _save(harness, key=SAVE_KEY)
    assert replay.status_code == 201
    replay_document = _result(replay)
    assert replay_document["replayed"] is True
    assert replay_document["source_id"] == source_id

    changed = _save(harness, text=EDITED_TEXT, key=SAVE_KEY)
    assert changed.status_code == 409
    assert _failure_code(changed) == "IDEMPOTENCY_CONFLICT"

    # One attempt wrote once; the replay and the conflict wrote nothing at all.
    assert _counts(harness.engine) == after_first


def test_a_missing_or_malformed_idempotency_key_is_refused_without_writing(
    harness: _Harness,
) -> None:
    """A save without a usable replay key is a 422 naming the header."""
    before = _counts(harness.engine)
    headers = {"Content-Type": "application/json", **harness.learner.headers()}
    body = _json_body(_submission())

    absent = harness.client.post(_inputs_path(LEARNER_JOURNEY), content=body, headers=headers)
    short = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=body,
        headers={**headers, "Idempotency-Key": "x" * (IDEMPOTENCY_KEY_MIN_LENGTH - 1)},
    )
    long = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=body,
        headers={**headers, "Idempotency-Key": "x" * (IDEMPOTENCY_KEY_MAX_LENGTH + 1)},
    )

    for response in (absent, short, long):
        assert response.status_code == 422
        assert _failure_code(response) == "INVALID_DOCUMENT"
        assert _details(response) == {"field": "header.Idempotency-Key"}
    assert _counts(harness.engine) == before


def test_an_invalid_submission_names_the_field_and_never_the_value(harness: _Harness) -> None:
    """A body pydantic refuses reports the field and no submitted value."""
    body: dict[str, object] = {
        "kind": "",
        "title": TITLE,
        "applicability": APPLICABILITY,
        "text": PASTED_TEXT,
    }
    response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(body),
        headers=_json_headers(harness.learner),
    )

    assert response.status_code == 422
    assert _details(response) == {"field": "kind"}
    assert _counts(harness.engine).records == 0


def test_a_submission_naming_two_sources_is_refused(harness: _Harness) -> None:
    """A body carrying both a text and a URL names no single source and is refused."""
    body = _submission()
    body["url"] = FIXTURE_JOB_URL
    response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(body),
        headers=_json_headers(harness.learner),
    )

    assert response.status_code == 422
    assert _failure_code(response) == "INVALID_DOCUMENT"
    assert harness.acquisition.calls == []
    assert _counts(harness.engine).records == 0


def test_an_identity_field_in_the_body_is_refused(harness: _Harness) -> None:
    """A submission claiming an owner or journey is an unknown field, not a scope."""
    body = _submission()
    body["journey_id"] = STRANGER_JOURNEY
    response = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(body),
        headers=_json_headers(harness.learner),
    )

    assert response.status_code == 422
    assert _details(response) == {"field": "journey_id"}


# --------------------------------------------------------------------------------------------
# Preview, confirmation and scoped reads
# --------------------------------------------------------------------------------------------


def test_a_pdf_preview_is_non_authoritative_and_stores_nothing(harness: _Harness) -> None:
    """A preview returns editable text and mints no identifier, receipt, run or row."""
    before = _counts(harness.engine)
    document_bytes = FIXTURE_PATH.read_bytes()

    response = _preview(harness, document_bytes)

    assert response.status_code == 200
    result = _result(response)
    assert result["text"] == EXPECTED_PREVIEW_TEXT
    assert result["authoritative"] is False
    assert result["page_count"] == len(PAGE_TEXTS)
    assert _text(result["parser"]).startswith("pypdf ")
    assert "source_id" not in result
    assert _text(result["content_hash"]) == normalise_input_text(EXPECTED_PREVIEW_TEXT).content_hash
    # The port applied its gates to exactly the bytes the route read, with the declared type.
    assert harness.preview.calls == [(len(document_bytes), PDF_MEDIA_TYPE)]
    assert _counts(harness.engine) == before
    assert response.headers["Cache-Control"] == "no-store"


def test_a_refused_pdf_keeps_the_ports_typed_refusal_and_stores_nothing(harness: _Harness) -> None:
    """The document gates still refuse after the transport accepted the type and the size."""
    before = _counts(harness.engine)

    unregistered = _preview(harness, UNREGISTERED_PDF)
    unsigned = _preview(harness, NON_PDF_BYTES)

    assert unregistered.status_code == 503
    assert _failure_code(unregistered) == "SOURCE_UNAVAILABLE"
    assert _text(_result(unregistered)["message"]) == SCAN_UNAVAILABLE_MESSAGE
    assert _result(unregistered)["retryable"] is True

    assert unsigned.status_code == 422
    assert _failure_code(unsigned) == "INVALID_DOCUMENT"
    assert _text(_result(unsigned)["message"]) == BAD_SIGNATURE_MESSAGE

    for response in (unregistered, unsigned):
        assert EXPECTED_PREVIEW_TEXT not in response.text
        assert NON_PDF_BYTES.decode("utf-8").strip() not in response.text
    assert _counts(harness.engine) == before


def test_a_refused_document_never_reaches_the_parser(harness: _Harness) -> None:
    """A scan verdict that is not clean refuses before a parser is constructed or called."""
    parser = _FixtureParser()
    scanner = _FixtureScanner(ScanVerdict.MALICIOUS)
    harness.app.dependency_overrides[inputs.input_preview_port] = lambda: FixturePdfPreview(
        scanner=scanner, parser=parser
    )

    response = _preview(harness, FIXTURE_PATH.read_bytes())

    assert response.status_code == 422
    assert _failure_code(response) == "POLICY_REJECTED"
    assert scanner.verdicts == [ScanVerdict.MALICIOUS]
    assert parser.calls == []


def test_a_preview_edit_is_saved_only_by_a_confirmation_with_its_lineage(harness: _Harness) -> None:
    """The preview stores nothing; the confirmation stores the text and derives its lineage."""
    previewed = _preview(harness, FIXTURE_PATH.read_bytes())
    assert previewed.status_code == 200
    preview = _result(previewed)
    provenance = {
        "content_hash": preview["content_hash"],
        "page_count": preview["page_count"],
        "parser": preview["parser"],
        "pages": preview["pages"],
    }
    assert _counts(harness.engine).records == 0

    confirmed = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(
            {**_submission(text=EXPECTED_PREVIEW_TEXT), "preview": provenance},
        ),
        headers=_json_headers(harness.learner, CONFIRM_KEY),
    )

    assert confirmed.status_code == 201
    lineage = _object(_result(confirmed)["lineage"])
    assert lineage["edited"] is False
    assert _text(lineage["content_hash"]) == _text(preview["content_hash"])
    assert len(_items(lineage["pages"])) == len(PAGE_TEXTS)

    edited = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(
            {**_submission(text=EDITED_TEXT, title=EDITED_TITLE), "preview": provenance},
        ),
        headers=_json_headers(harness.learner, EDIT_KEY),
    )

    assert edited.status_code == 201
    edited_document = _result(edited)
    edited_lineage = _object(edited_document["lineage"])
    assert edited_lineage["edited"] is True
    # The offsets address text that is no longer there, so every stale locator is dropped.
    assert _items(edited_lineage["pages"]) == []
    assert _text(edited_document["content_hash"]) == normalise_input_text(EDITED_TEXT).content_hash


def test_the_input_read_returns_exact_text_and_the_list_returns_metadata_only(
    harness: _Harness,
) -> None:
    """The list carries metadata, the read carries the exact text, and both are uncacheable."""
    saved = _save(harness)
    assert saved.status_code == 201
    source_id = _text(_result(saved)["source_id"])

    listed = harness.client.get(_inputs_path(LEARNER_JOURNEY), headers=harness.learner.headers())
    assert listed.status_code == 200
    entries = _items(_result(listed)["inputs"])
    assert len(entries) == 1
    summary = _object(entries[0])
    assert summary["input_id"] == source_id
    assert summary["kind"] == KIND
    assert summary["title"] == TITLE
    assert "text" not in summary
    # A summary is metadata only: locator and lineage belong to the one input a learner read.
    assert "locator" not in summary
    assert "lineage" not in summary
    assert listed.headers["Cache-Control"] == "no-store"

    read = harness.client.get(
        _input_path(LEARNER_JOURNEY, source_id), headers=harness.learner.headers()
    )
    assert read.status_code == 200
    document = _result(read)
    assert document["text"] == PASTED_TEXT
    assert document["authoritative"] is True
    assert document["byte_count"] == len(PASTED_TEXT.encode("utf-8"))
    assert document["content_hash"] == normalise_input_text(PASTED_TEXT).content_hash
    # The read publishes the locator the commit derived, and a paste carries no preview lineage.
    assert document["locator"] == f"paste:{LEARNER_JOURNEY}"
    assert document["lineage"] is None
    assert read.headers["Cache-Control"] == "no-store"


def test_the_input_read_reports_the_lineage_stored_with_a_confirmed_preview(
    harness: _Harness,
) -> None:
    """A reload reports the persisted preview hash, edited flag, locator answer and capture date."""
    previewed = _preview(harness, FIXTURE_PATH.read_bytes())
    assert previewed.status_code == 200
    preview = _result(previewed)
    provenance = {
        "content_hash": preview["content_hash"],
        "page_count": preview["page_count"],
        "parser": preview["parser"],
        "pages": preview["pages"],
    }
    confirmed = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body({**_submission(text=EXPECTED_PREVIEW_TEXT), "preview": provenance}),
        headers=_json_headers(harness.learner, CONFIRM_KEY),
    )
    assert confirmed.status_code == 201
    source_id = _text(_result(confirmed)["source_id"])

    def read_document(input_id: str) -> dict[str, object]:
        """Read one stored input back through the published read route.

        Args:
            input_id: Identifier the save returned.

        Returns:
            The read route's result document.
        """
        response = harness.client.get(
            _input_path(LEARNER_JOURNEY, input_id), headers=harness.learner.headers()
        )
        assert response.status_code == 200
        return _result(response)

    unedited = read_document(source_id)
    lineage = _object(unedited["lineage"])
    assert unedited["locator"] == f"upload:{LEARNER_JOURNEY}"
    assert _text(lineage["content_hash"]) == _text(preview["content_hash"])
    assert lineage["edited"] is False
    assert lineage["page_locators_retained"] is True
    # A PDF preview reports no capture date, and the commit instant is never substituted for it.
    assert lineage["captured_at"] is None
    # The read reports the persisted answer; the echoed page count and parser are save-only details.
    assert "page_count" not in lineage
    assert "parser" not in lineage
    assert "pages" not in lineage

    edited = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(
            {**_submission(text=EDITED_TEXT, title=EDITED_TITLE), "preview": provenance}
        ),
        headers=_json_headers(harness.learner, EDIT_KEY),
    )
    assert edited.status_code == 201
    edited_lineage = _object(read_document(_text(_result(edited)["source_id"]))["lineage"])
    # An edited text keeps the hash of the preview it came from and retains no stale locator.
    assert _text(edited_lineage["content_hash"]) == _text(preview["content_hash"])
    assert edited_lineage["edited"] is True
    assert edited_lineage["page_locators_retained"] is False


def test_a_url_submission_stores_the_canonical_text_or_falls_back_to_paste(
    harness: _Harness,
) -> None:
    """A fixture URL stores its text; a blocked one refuses and the same fields still paste."""
    fetched = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body({**_submission(), "text": None, "url": FIXTURE_JOB_URL}),
        headers=_json_headers(harness.learner, URL_KEY),
    )

    assert fetched.status_code == 201
    fetched_document = _result(fetched)
    assert fetched_document["locator"] == FIXTURE_JOB_URL
    assert fetched_document["content_hash"] == normalise_input_text(FIXTURE_JOB_TEXT).content_hash
    assert harness.acquisition.calls == [FIXTURE_JOB_URL]

    written = _counts(harness.engine)
    blocked = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body({**_submission(), "text": None, "url": BLOCKED_FIXTURE_URL}),
        headers=_json_headers(harness.learner, PASTE_AFTER_KEY),
    )

    assert blocked.status_code == 503
    assert _failure_code(blocked) == "SOURCE_UNAVAILABLE"
    assert _counts(harness.engine) == written

    # The same descriptive fields still store through the paste path (PRD US-02 AC2).
    pasted = _save(harness, key=PASTE_AFTER_KEY)
    assert pasted.status_code == 201
    assert _result(pasted)["locator"] == f"paste:{LEARNER_JOURNEY}"


# --------------------------------------------------------------------------------------------
# Audit without content
# --------------------------------------------------------------------------------------------


def test_the_audit_record_carries_action_outcome_and_identifiers_only(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Every upload action writes one closed audit record that never quotes the submission."""
    with caplog.at_level(logging.INFO, logger=AUDIT_LOGGER_NAME):
        saved = _save(harness)
        assert saved.status_code == 201
        source_id = _text(_result(saved)["source_id"])
        content_hash = _text(_result(saved)["content_hash"])
        assert _save(harness).status_code == 201
        assert _preview(harness, UNREGISTERED_PDF).status_code == 503
        assert _save(harness, journey=STRANGER_JOURNEY).status_code == 404
        # The two transport refusals are audited like every other refusal, with their own codes:
        # the raise happens inside the audit context, so the central mapper's code is the record's.
        oversize = harness.client.post(
            _inputs_path(LEARNER_JOURNEY),
            content=b" " * (MAX_SUBMISSION_BODY_BYTES + 1),
            headers=_json_headers(harness.learner),
        )
        assert oversize.status_code == 413
        wrong_type = harness.client.post(
            _inputs_path(LEARNER_JOURNEY),
            content=_json_body(_submission()),
            headers={**_json_headers(harness.learner), "Content-Type": "text/plain"},
        )
        assert wrong_type.status_code == 415

    audit = [record for record in caplog.records if record.name == AUDIT_LOGGER_NAME]
    assert [record.getMessage() for record in audit] == [inputs.AUDIT_MESSAGE] * 6

    fields = [
        {name: value for name, value in vars(record).items() if name in AUDIT_FIELDS}
        for record in audit
    ]
    assert [entry["action"] for entry in fields] == [
        "save_input",
        "save_input",
        "preview_pdf",
        "save_input",
        "save_input",
        "save_input",
    ]
    assert [entry["outcome"] for entry in fields] == [
        "succeeded",
        "replayed",
        "refused",
        "not_found",
        "refused",
        "refused",
    ]
    assert [entry["code"] for entry in fields] == [
        None,
        None,
        "SOURCE_UNAVAILABLE",
        "NOT_FOUND",
        "PAYLOAD_TOO_LARGE",
        "UNSUPPORTED_MEDIA_TYPE",
    ]
    assert fields[0]["journey_id"] == LEARNER_JOURNEY
    assert fields[0]["input_id"] == source_id
    assert fields[0]["content_hash"] == content_hash
    # A scope refusal records no journey: the identifier the caller guessed is not the caller's.
    assert fields[3]["journey_id"] is None
    assert fields[3]["input_id"] is None
    # A transport refusal names only the code and the caller's own journey: no body, limit or
    # declared type is logged, because the audit vocabulary is closed.
    assert [entry["journey_id"] for entry in fields[4:]] == [LEARNER_JOURNEY, LEARNER_JOURNEY]
    assert [entry["input_id"] for entry in fields[4:]] == [None, None]

    for record, entry in zip(audit, fields, strict=True):
        assert set(entry) == AUDIT_FIELDS
        extra = set(vars(record)) - _LOG_RECORD_FIELDS
        assert extra == AUDIT_FIELDS
        rendered = " ".join(str(value) for value in entry.values())
        for secret in SECRETS:
            assert secret not in rendered
        assert EXPECTED_PREVIEW_TEXT not in rendered
        assert str(FIXTURE_PATH) not in rendered


def test_no_refusal_body_echoes_the_submitted_content(harness: _Harness) -> None:
    """Every refusal path answers safe text and none of them repeats what was submitted."""
    assert _save(harness).status_code == 201
    conflict = _save(harness, text=EDITED_TEXT, title=EDITED_TITLE)
    oversize = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(_submission()).ljust(MAX_SUBMISSION_BODY_BYTES + 1, b" "),
        headers=_json_headers(harness.learner, REPLAY_KEY),
    )
    wrong_type = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body(_submission()),
        headers={**_json_headers(harness.learner), "Content-Type": "text/plain"},
    )
    blocked_url = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body({**_submission(), "text": None, "url": BLOCKED_FIXTURE_URL}),
        headers=_json_headers(harness.learner, REPLAY_KEY),
    )

    assert (conflict.status_code, oversize.status_code) == (409, 413)
    assert (wrong_type.status_code, blocked_url.status_code) == (415, 503)
    assert (_failure_code(conflict), _failure_code(oversize)) == (
        "IDEMPOTENCY_CONFLICT",
        "PAYLOAD_TOO_LARGE",
    )
    assert (_failure_code(wrong_type), _failure_code(blocked_url)) == (
        "UNSUPPORTED_MEDIA_TYPE",
        "SOURCE_UNAVAILABLE",
    )
    for response in (conflict, oversize, wrong_type, blocked_url):
        for secret in SECRETS:
            assert secret not in response.text
        assert BLOCKED_FIXTURE_URL not in response.text


# --------------------------------------------------------------------------------------------
# The published contract
# --------------------------------------------------------------------------------------------


def test_the_input_routes_are_published_with_their_operations(harness: _Harness) -> None:
    """The router documents four operations, their bodies and every status they can answer."""
    document = harness.app.openapi()
    paths = cast("dict[str, object]", document["paths"])
    collection = _object(paths[_inputs_path("{journey_id}")])
    preview = _object(paths[_preview_path("{journey_id}")])
    single = _object(paths[_input_path("{journey_id}", "{input_id}")])

    assert _object(collection["post"])["operationId"] == "createJourneyInput"
    assert _object(collection["get"])["operationId"] == "listJourneyInputs"
    assert _object(preview["post"])["operationId"] == "previewJourneyInputPdf"
    assert _object(single["get"])["operationId"] == "readJourneyInput"

    created = _object(collection["post"])
    assert {"201", "401", "403", "404", "409", "413", "415", "422", "503"} <= set(
        cast("dict[str, object]", created["responses"])
    )
    previewed = _object(preview["post"])
    assert {"200", "401", "403", "404", "413", "415", "422", "503"} <= set(
        cast("dict[str, object]", previewed["responses"])
    )
    submission_body = _object(_object(created["requestBody"])["content"])
    assert "application/json" in submission_body
    preview_body = _object(_object(previewed["requestBody"])["content"])
    assert PDF_MEDIA_TYPE in preview_body
    # Every refusal a caller can meet is documented with the same shared envelope, including the
    # retryable 503 a refused fixture locator answers.
    for operation in (created, previewed):
        for status in ("413", "415", "503"):
            response = _object(_object(operation["responses"])[status])
            schema = _object(_object(_object(response["content"])["application/json"])["schema"])
            assert schema["$ref"] == "#/components/schemas/FailureEnvelope"

    # The two transport refusals are named by their own typed codes, not borrowed from the mapped
    # 422, and the published vocabulary a client switches on lists both of them.
    for operation in (created, previewed):
        for status, code in (
            ("413", "PAYLOAD_TOO_LARGE"),
            ("415", "UNSUPPORTED_MEDIA_TYPE"),
        ):
            description = _object(_object(operation["responses"])[status])["description"]
            assert isinstance(description, str) and code in description
    components = _object(_object(document["components"])["schemas"])
    vocabulary = _object(components["ErrorCode"])
    assert {"PAYLOAD_TOO_LARGE", "UNSUPPORTED_MEDIA_TYPE"} <= set(
        cast("list[object]", vocabulary["enum"])
    )


def test_the_published_save_operation_declares_the_503_a_refused_locator_answers(
    harness: _Harness,
) -> None:
    """The paste-fallback refusal is declared: a blocked fixture URL is a 503 the contract names."""
    blocked = harness.client.post(
        _inputs_path(LEARNER_JOURNEY),
        content=_json_body({**_submission(), "text": None, "url": BLOCKED_FIXTURE_URL}),
        headers=_json_headers(harness.learner, URL_KEY),
    )

    assert blocked.status_code == 503
    assert _failure_code(blocked) == "SOURCE_UNAVAILABLE"

    document = harness.app.openapi()
    paths = _object(document["paths"])
    created = _object(_object(paths[_inputs_path("{journey_id}")])["post"])
    declared = _object(created["responses"])["503"]
    response = _object(declared)
    schema = _object(_object(_object(response["content"])["application/json"])["schema"])
    assert schema["$ref"] == "#/components/schemas/FailureEnvelope"
    assert _text(response["description"]) == inputs.SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION
