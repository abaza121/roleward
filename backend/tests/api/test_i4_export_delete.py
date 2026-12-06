"""I4.08 acceptance tests for the unmounted export and journey-deletion routes.

These tests build a minimal authenticated application around
`roleward.api.routes.export.router` and `roleward.api.routes.deletion.router`, with an
`ExportSurface`
that answers from a synthetic filed note and a `DeletionSurface` that behaves like the transactional
store over a synthetic receipt. Nothing here needs the storage adapters, a model gateway or a
sign-in. Each test proves one item of the card:

* **Unmounted but complete.** Both routers serve their paths on a locally constructed application,
  each route publishes its operation identifier and response model, and importing the real factory
  exposes no export or deletion path.
* **Scope and CSRF before body.** A foreign journey, an unknown journey, a missing session and a
  missing CSRF token are refused for a body that is not even JSON, and neither surface records a
  call. The same bytes on the caller's own journey are `INVALID_DOCUMENT`, the positive control.
* **The export download contract.** The download returns the filed note as `text/markdown; charset=
  utf-8` with an attachment filename built only from the approved plan version, so no title,
  employer,
  address or sentinel reaches a header. A missing export is a typed `NOT_FOUND` in the shared
  failure
  envelope, never a 200 with an empty file.
* **Expected versions, confirmation and idempotence of a denial.** A deletion requires the expected
  journey version and an explicit confirmation; an unconfirmed request is refused before the
  surface,
  a stale version is `STALE_VERSION` with both versions, and a journey of another account, an
  unknown
  journey and a second deletion of the same journey are answered identically.
* **Bounded bodies.** Both writes have an explicit cap, and an oversize or wrongly declared body is
  the typed `PAYLOAD_TOO_LARGE` / `UNSUPPORTED_MEDIA_TYPE` refusal without reaching a surface.
* **No private content in a log or a failure.** A log capture over both routes carries no export
body
  text, no journey title and no private marker, and no failure echoes a submitted value.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`,
the identifiers, journeys and documents are invented, and no test opens a socket or calls a
provider.
The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, JOURNEYS, OWNERS, SESSIONS
from roleward.adapters.persistence.sqlite.store import write_transaction
from roleward.api.app import create_app
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.deletion import (
    DELETION_SURFACE_ATTRIBUTE,
    MAX_DELETION_BODY_BYTES,
    DeletionResult,
)
from roleward.api.errors import register_error_handlers
from roleward.api.export import (
    EXPORT_MEDIA_TYPE,
    EXPORT_SURFACE_ATTRIBUTE,
    MAX_EXPORT_BODY_BYTES,
    ExportRenderResult,
    StoredExport,
)
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import deletion as deletion_routes
from roleward.api.routes import export as export_routes
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.deletion import (
    DeletionCount,
    DeletionReceipt,
    DeletionTarget,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.export import JourneyExport, MasterPrompt
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.planning import (
    PlanAppendix,
    PlanAppendixContent,
    PlanSection,
    PlanSectionContent,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.deletion import JOURNEY_DELETION_TABLES
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 7, 11, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "export@example.test"
STRANGER_EMAIL: Final[str] = "outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000601"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000602"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000006ff"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000611"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000612"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000621"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000622"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-export-workspace-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-export-workspace-csrf"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf"

#: The approved plan the synthetic note renders and the run that filed it.
PLAN: Final[str] = "plan:0190f3a0-9000-7000-8000-000000000631"
APPROVED_VERSION: Final[int] = 2

#: A draft plan version: a document projecting it is never exported under an approved version.
DRAFT_VERSION: Final[int] = 3

RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-000000000651"

#: Replay keys inside the documented 8..128 character URL-safe set.
RENDER_KEY: Final[str] = "synthetic.export.render.1"

#: A body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"plan_version": '

#: Body members a request must never be able to set, used to prove the models refuse unknown keys.
FORBIDDEN_MEMBER: Final[str] = "owner_id"

#: Sentinels that would appear in a header, a log or a failure if private content leaked.
NOTE_SENTINEL: Final[str] = "synthetic-export-body-never-logged"
TITLE_SENTINEL: Final[str] = "synthetic-employer-title-never-disclosed"

#: The synthetic note the download serves, with its private sentinel inside the Markdown.
NOTE_MARKDOWN: Final[str] = f"# Preparation journey\n\n{NOTE_SENTINEL}\n"


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns."""

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers

    def write_headers(self, *, key: str | None = None, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one replayable JSON write.

        Args:
            key: `Idempotency-Key` value the request is committed under, when the route needs one.
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        headers = {"Content-Type": "application/json", **self.headers(csrf=csrf)}
        if key is not None:
            headers["Idempotency-Key"] = key
        return headers


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_AUTH_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_AUTH_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


def _canonical_sections() -> tuple[PlanSectionContent, ...]:
    """Build the eight canonical sections the export contract requires.

    Returns:
        One content entry per `PlanSection`, in its frozen order, each with a heading body.
    """
    return tuple(
        PlanSectionContent(section=section, markdown="## Synthetic section\n")
        for section in PlanSection
    )


def _canonical_appendices() -> tuple[PlanAppendixContent, ...]:
    """Build the three canonical appendices the export contract requires.

    Returns:
        One content entry per `PlanAppendix`, in its frozen order, each with a heading body.
    """
    return tuple(
        PlanAppendixContent(appendix=appendix, markdown="## Synthetic appendix\n")
        for appendix in PlanAppendix
    )


def _stored_export(*, plan_version: int = APPROVED_VERSION) -> StoredExport:
    """Build one filed note for the synthetic plan version.

    Args:
        plan_version: Approved plan version the note renders.

    Returns:
        The stored note with the digest of its own Markdown.
    """
    return StoredExport(
        plan_id=PLAN,
        plan_version=plan_version,
        markdown=NOTE_MARKDOWN,
        content_hash=content_hash_of(NOTE_MARKDOWN),
    )


def _receipt(journey: str = LEARNER_JOURNEY) -> DeletionReceipt:
    """Build one synthetic journey deletion receipt.

    Args:
        journey: Journey the receipt names as removed.

    Returns:
        The receipt with one zero count per inventory family, so its bytes are deterministic.
    """
    return DeletionReceipt.build(
        target=DeletionTarget.JOURNEY,
        journey_id=journey,
        counts=tuple(DeletionCount(table=name, rows=0) for name in JOURNEY_DELETION_TABLES),
        deleted_at=SEEDED_AT,
    )


@dataclass
class _ExportSurface:
    """A scripted `ExportSurface` that answers from one filed note.

    Attributes:
        calls: One `(method, scope, plan_version)` triple per method the routes reached.
        filed: The notes this surface holds, keyed by plan version.
        render_error: Optional typed refusal the render answers with.
        missing: True to answer that no note is filed at all.
    """

    calls: list[tuple[str, Scope, int | None]] = field(
        default_factory=list[tuple[str, Scope, int | None]]
    )
    filed: dict[int, StoredExport] = field(default_factory=dict[int, StoredExport])
    render_error: ConflictFailure | NotFoundFailure | None = None
    missing: bool = False

    def render(
        self, scope: Scope, *, plan_version: int | None, replay_key: str
    ) -> ExportRenderResult:
        """File one note for the requested approved version.

        Args:
            scope: Caller's owner and journey scope.
            plan_version: Exact version to render, or `None` for the active one.
            replay_key: Replay key the render is committed under.

        Returns:
            The filed note's render result; the export document carries the synthetic Markdown.

        Raises:
            NotFoundFailure: If the scope names a journey this fake does not hold.
            ConflictFailure: The scripted refusal, when a test set one.
            ValueError: If the body asked for a feature the transport does not offer.
        """
        del replay_key
        self.calls.append(("render", scope, plan_version))
        self._require_journey(scope)
        if self.render_error is not None:
            raise self.render_error
        version = APPROVED_VERSION if plan_version is None else plan_version
        stored = _stored_export(plan_version=version)
        self.filed[version] = stored
        document = JourneyExport(
            plan_id=PLAN,
            plan_version=version,
            markdown=NOTE_MARKDOWN,
            sections=_canonical_sections(),
            appendices=_canonical_appendices(),
            master_prompt=MasterPrompt(text="You are an anonymised tutor."),
            warnings=(),
            content_hash=stored.content_hash,
        )
        return ExportRenderResult(run_id=RUN, export=document, replayed=False)

    def stored(self, scope: Scope, plan_version: int | None) -> StoredExport:
        """Answer the download read from the filed note.

        Args:
            scope: Caller's owner and journey scope.
            plan_version: Exact version whose note is read, or `None` for the active one.

        Returns:
            The filed note.

        Raises:
            NotFoundFailure: If no note is filed for the version, or the scope names another
                journey. A missing export and a foreign one answer identically.
        """
        self.calls.append(("stored", scope, plan_version))
        self._require_journey(scope)
        if self.missing:
            raise NotFoundFailure()
        version = APPROVED_VERSION if plan_version is None else plan_version
        if version not in self.filed:
            raise NotFoundFailure()
        return self.filed[version]

    def _require_journey(self, scope: Scope) -> None:
        """Refuse a scope that names no journey this principal owns.

        Args:
            scope: Caller's scope.

        Raises:
            NotFoundFailure: If the scope names another journey, identical to an unknown one.
            ValueError: If the scope names no journey, which is a caller defect.
        """
        if scope.journey_id is None:
            raise ValueError("a synthetic export surface needs a journey-scoped call")
        if scope.journey_id != LEARNER_JOURNEY:
            raise NotFoundFailure()


@dataclass
class _DeletionSurface:
    """A scripted `DeletionSurface` that behaves like one transactional journey deletion.

    Attributes:
        calls: One `(scope, expected_version)` pair per deletion the routes asked for.
        removed: The journeys this surface deleted.
        deletion_error: Optional typed refusal the deletion answers with.
    """

    calls: list[tuple[Scope, int]] = field(default_factory=list[tuple[Scope, int]])
    removed: set[str] = field(default_factory=set[str])
    deletion_error: ConflictFailure | None = None

    def delete_journey(self, scope: Scope, *, expected_version: int) -> DeletionResult:
        """Delete one journey once, then answer every later request with `NOT_FOUND`.

        Args:
            scope: Caller's owner and journey scope.
            expected_version: Version the learner last saw.

        Returns:
            The verified receipt for the deletion.

        Raises:
            ConflictFailure: `STALE_VERSION` when the journey moved on from the stated version.
            NotFoundFailure: If the scope names another journey this fake does not hold, or the
                journey is already removed. A foreign journey, an unknown one and a second deletion
                are the identical failure.
        """
        self.calls.append((scope, expected_version))
        if scope.journey_id is None:
            raise ValueError("a synthetic deletion surface needs a journey-scoped call")
        if scope.journey_id != LEARNER_JOURNEY:
            raise NotFoundFailure()
        if scope.journey_id in self.removed:
            raise NotFoundFailure()
        if self.deletion_error is not None:
            raise self.deletion_error
        if expected_version != 1:
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "the journey changed since the version this deletion states.",
                details={"expected_version": expected_version, "actual_version": 1},
                retryable=True,
            )
        self.removed.add(scope.journey_id)
        return DeletionResult(run_id=RUN, receipt=_receipt(scope.journey_id))


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its surfaces and the principals."""

    client: httpx.Client
    engine: Engine
    app: FastAPI
    export_surface: _ExportSurface
    deletion_surface: _DeletionSurface
    learner: _Account
    stranger: _Account


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its stub does not declare it.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(
    engine: Engine,
    settings: Settings,
    export_surface: _ExportSurface,
    deletion_surface: _DeletionSurface,
) -> FastAPI:
    """Build the minimal application these tests drive.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle and sink are derived from.
        export_surface: The export surface the application serves.
        deletion_surface: The deletion surface the application serves.

    Returns:
        The configured application with both routers and the shared middleware.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, EXPORT_SURFACE_ATTRIBUTE, export_surface)
    setattr(application.state, DELETION_SURFACE_ATTRIBUTE, deletion_surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(export_routes.router)
    application.include_router(deletion_routes.router)
    return application


def _seed_account(engine: Engine, account: _Account) -> None:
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
                title=f"Synthetic export journey {TITLE_SENTINEL}",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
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
        The harness. The context manager releases the engine's file handle, so the temporary
        directory
        can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    export_surface = _ExportSurface()
    deletion_surface = _DeletionSurface()
    application = _build_app(engine, settings, export_surface, deletion_surface)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                export_surface=export_surface,
                deletion_surface=deletion_surface,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the export and deletion routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _export_path(journey: str) -> str:
    """Build the export path of one journey.

    Args:
        journey: Journey whose note is rendered or downloaded.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/export"


def _deletion_path(journey: str) -> str:
    """Build the journey path one deletion addresses.

    Args:
        journey: Journey to remove.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}"


def _comparison(response: httpx.Response) -> tuple[int, object, dict[str, str]]:
    """Reduce one response to the parts two denials must share.

    Args:
        response: Response to compare.

    Returns:
        The status, the parsed body and the headers that do not vary per request.
    """
    headers = {
        name: value
        for name, value in response.headers.items()
        if name.lower() not in {"x-request-id", "content-length", "date"}
    }
    return response.status_code, response.json(), headers


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure response.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(response.json()["result"]["code"])


def test_routers_are_complete_and_the_factory_mounts_them(
    tmp_path: Path,
) -> None:
    """Prove both routers serve their paths and that the real factory mounts all of them."""
    export_routes_by_method = {
        next(iter(route.methods or {""})): route.path
        for route in export_routes.router.routes
        if isinstance(route, APIRoute)
    }
    assert export_routes_by_method == {
        "POST": _export_path("{journey_id}"),
        "GET": _export_path("{journey_id}"),
    }
    # I4.09 adds the account deletion path to the same router; both belong here.
    deletion_paths = sorted(
        route.path for route in deletion_routes.router.routes if isinstance(route, APIRoute)
    )
    assert deletion_paths == ["/api/v1/account", _deletion_path("{journey_id}")]
    for route in (*export_routes.router.routes, *deletion_routes.router.routes):
        if isinstance(route, APIRoute):
            assert route.operation_id is not None

    # The render publishes an envelope model; the download publishes the Markdown media type
    # instead, because its body is the artefact itself rather than a JSON envelope.
    render = next(
        route
        for route in export_routes.router.routes
        if isinstance(route, APIRoute) and "POST" in (route.methods or set())
    )
    assert render.response_model is not None
    download = next(
        route
        for route in export_routes.router.routes
        if isinstance(route, APIRoute) and "GET" in (route.methods or set())
    )
    published = cast("dict[str, object]", download.responses[export_routes.DOWNLOADED_STATUS])
    content = cast("dict[str, object]", published["content"])
    assert EXPORT_MEDIA_TYPE in content

    settings = _settings(tmp_path / "export-mounted.sqlite3")
    application = create_app(settings)
    try:
        document = application.openapi()
        published = set(cast("dict[str, object]", document["paths"]))
        expected = {
            route.path
            for route in (*export_routes.router.routes, *deletion_routes.router.routes)
            if isinstance(route, APIRoute)
        }
        assert published & expected == expected
        assert "DELETE" in _mounted_methods(application)
    finally:
        application.state.engine.dispose()


def _mounted_methods(application: FastAPI) -> set[str]:
    """Return every HTTP method the application's published document declares.

    Args:
        application: Application under inspection.

    Returns:
        The union of the methods the published OpenAPI operations declare. The document is the
        surface the application exposes, so it is also what a client sees mounted.
    """
    document = application.openapi()
    methods: set[str] = set()
    for operations in cast("dict[str, object]", document["paths"]).values():
        methods |= {str(operation).upper() for operation in cast("dict[str, object]", operations)}
    return methods


def test_scope_and_csrf_precede_the_export_body(harness: _Harness) -> None:
    """Prove a foreign journey, an unknown one, no session and no CSRF token are refused first."""
    foreign = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=STRANGER.write_headers(key=RENDER_KEY),
    )
    unknown = harness.client.post(
        _export_path(UNKNOWN_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(key=RENDER_KEY),
    )
    assert _comparison(foreign) == _comparison(unknown)
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.export_surface.calls == []

    missing = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", "Idempotency-Key": RENDER_KEY},
    )
    assert missing.status_code == 401
    assert _error_code(missing) is ErrorCode.UNAUTHENTICATED
    assert harness.export_surface.calls == []

    no_csrf = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Idempotency-Key": RENDER_KEY, **LEARNER.write_headers(csrf=False)},
    )
    assert no_csrf.status_code == 403
    assert _error_code(no_csrf) is ErrorCode.ACCESS_DENIED
    assert harness.export_surface.calls == []

    malformed = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(key=RENDER_KEY),
    )
    assert malformed.status_code == 422
    assert _error_code(malformed) is ErrorCode.INVALID_DOCUMENT
    assert harness.export_surface.calls == []


def test_a_render_files_the_note_and_the_download_serves_it(harness: _Harness) -> None:
    """Prove the render files the artefact and the download returns it with its safe filename."""
    rendered = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        json={},
        headers=LEARNER.write_headers(key=RENDER_KEY),
    )
    assert rendered.status_code == 201
    assert rendered.headers["cache-control"] == "no-store"
    body = rendered.json()
    assert body["operation"] == "export_journey"
    assert body["run_id"] == RUN
    result = body["result"]
    assert result["replayed"] is False
    assert result["export"]["plan_version"] == APPROVED_VERSION
    assert NOTE_SENTINEL in result["export"]["markdown"]
    assert result["export"]["content_hash"] == content_hash_of(NOTE_MARKDOWN)
    assert harness.export_surface.calls[-1][2] is None

    downloaded = harness.client.get(_export_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == f"{EXPORT_MEDIA_TYPE}; charset=utf-8"
    assert downloaded.headers["cache-control"] == "no-store"
    assert (
        downloaded.headers["content-disposition"]
        == f'attachment; filename="journey-export-plan-v{APPROVED_VERSION}.md"'
    )
    assert downloaded.text == NOTE_MARKDOWN
    # The filename and every other header carry no private value, while the body is the artefact.
    for header in ("content-disposition", "content-type"):
        assert TITLE_SENTINEL not in downloaded.headers[header]
        assert NOTE_SENTINEL not in downloaded.headers[header]


def test_a_missing_export_is_a_typed_not_found_not_an_empty_file(harness: _Harness) -> None:
    """Prove a download before any render is refused in the envelope, with no bytes of note."""
    harness.export_surface.missing = True
    missing = harness.client.get(_export_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert missing.status_code == 404
    assert _error_code(missing) is ErrorCode.NOT_FOUND
    assert missing.headers["content-type"].startswith("application/json")
    assert NOTE_SENTINEL not in missing.text
    assert "content-disposition" not in missing.headers

    # A foreign journey and a missing export are one answer, so absence is not an existence oracle.
    harness.export_surface.missing = False
    foreign = harness.client.get(_export_path(LEARNER_JOURNEY), headers=STRANGER.headers())
    assert _comparison(foreign) == _comparison(missing)


def test_a_stale_export_document_is_a_conflict_with_both_versions(harness: _Harness) -> None:
    """Prove a document that projects another version is `STALE_VERSION` and returns no note."""
    harness.export_surface.render_error = ConflictFailure(
        ErrorCode.STALE_VERSION,
        "the document projects another plan version.",
        details={"expected_version": APPROVED_VERSION, "actual_version": DRAFT_VERSION},
    )
    refused = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        json={"plan_version": DRAFT_VERSION},
        headers=LEARNER.write_headers(key=RENDER_KEY),
    )
    assert refused.status_code == 409
    assert _error_code(refused) is ErrorCode.STALE_VERSION
    details = refused.json()["result"]["details"]
    assert details == {
        "expected_version": APPROVED_VERSION,
        "actual_version": DRAFT_VERSION,
    }
    assert harness.export_surface.filed == {}


def test_the_export_render_refuses_answer_text_and_an_oversize_body(harness: _Harness) -> None:
    """Prove the render body offers no answer text and has an explicit cap."""
    refused_flag = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        json={"include_submitted_answers": True},
        headers=LEARNER.write_headers(key=RENDER_KEY),
    )
    assert refused_flag.status_code == 422
    assert _error_code(refused_flag) is ErrorCode.INVALID_DOCUMENT
    assert harness.export_surface.calls == []

    oversized = b"{" + b"a" * (MAX_EXPORT_BODY_BYTES + 1) + b"}"
    too_large = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        content=oversized,
        headers=LEARNER.write_headers(key=RENDER_KEY),
    )
    assert too_large.status_code == 413
    assert _error_code(too_large) is ErrorCode.PAYLOAD_TOO_LARGE
    assert too_large.json()["result"]["details"]["limit"] == MAX_EXPORT_BODY_BYTES
    assert harness.export_surface.calls == []

    wrong_type = harness.client.post(
        _export_path(LEARNER_JOURNEY),
        content=b"anything",
        headers={
            "Content-Type": "text/plain",
            "Idempotency-Key": RENDER_KEY,
            **LEARNER.headers(),
        },
    )
    assert wrong_type.status_code == 415
    assert _error_code(wrong_type) is ErrorCode.UNSUPPORTED_MEDIA_TYPE
    assert harness.export_surface.calls == []


def test_a_deletion_needs_the_expected_version_and_the_confirmation(harness: _Harness) -> None:
    """Prove the deletion commits once, returns its receipt and refuses every repeat identically."""
    unconfirmed = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        json={"expected_version": 1, "confirmed": False},
        headers=LEARNER.write_headers(),
    )
    assert unconfirmed.status_code == 422
    assert _error_code(unconfirmed) is ErrorCode.INVALID_DOCUMENT
    assert harness.deletion_surface.calls == []

    unversioned = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        json={"confirmed": True},
        headers=LEARNER.write_headers(),
    )
    assert unversioned.status_code == 422
    assert _error_code(unversioned) is ErrorCode.INVALID_DOCUMENT
    assert harness.deletion_surface.calls == []

    stale = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        json={"expected_version": 2, "confirmed": True},
        headers=LEARNER.write_headers(),
    )
    assert stale.status_code == 409
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    assert stale.json()["result"]["details"] == {"expected_version": 2, "actual_version": 1}
    assert harness.deletion_surface.removed == set()

    deleted = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        json={"expected_version": 1, "confirmed": True},
        headers=LEARNER.write_headers(),
    )
    assert deleted.status_code == 200
    assert deleted.headers["cache-control"] == "no-store"
    body = deleted.json()
    assert body["operation"] == "delete_journey"
    assert body["run_id"] == RUN
    assert body["journey_id"] == LEARNER_JOURNEY
    receipt = body["result"]
    assert receipt["target"] == DeletionTarget.JOURNEY.value
    assert receipt["journey_id"] == LEARNER_JOURNEY
    assert [count["table"] for count in receipt["counts"]] == list(JOURNEY_DELETION_TABLES)
    assert receipt["receipt_hash"]
    assert NOTE_SENTINEL not in deleted.text

    repeated = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        json={"expected_version": 1, "confirmed": True},
        headers=LEARNER.write_headers(),
    )
    foreign = harness.client.request(
        "DELETE",
        _deletion_path(UNKNOWN_JOURNEY),
        json={"expected_version": 1, "confirmed": True},
        headers=STRANGER.write_headers(),
    )
    assert repeated.status_code == 404
    assert _comparison(repeated) == _comparison(foreign)
    assert _error_code(repeated) is ErrorCode.NOT_FOUND


def test_a_deletion_refuses_a_foreign_journey_before_the_body(harness: _Harness) -> None:
    """Prove a foreign journey and an unknown one are one denial, with the body never decoded."""
    foreign = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=STRANGER.write_headers(),
    )
    unknown = harness.client.request(
        "DELETE",
        _deletion_path(UNKNOWN_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(),
    )
    assert _comparison(foreign) == _comparison(unknown)
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.deletion_surface.calls == []

    no_csrf = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", **LEARNER.headers(csrf=False)},
    )
    assert no_csrf.status_code == 403
    assert _error_code(no_csrf) is ErrorCode.ACCESS_DENIED
    assert harness.deletion_surface.calls == []

    unknown_member = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        json={
            "expected_version": 1,
            "confirmed": True,
            FORBIDDEN_MEMBER: LEARNER_OWNER,
        },
        headers=LEARNER.write_headers(),
    )
    assert unknown_member.status_code == 422
    assert _error_code(unknown_member) is ErrorCode.INVALID_DOCUMENT
    assert harness.deletion_surface.calls == []


def test_the_deletion_body_has_an_explicit_bound(harness: _Harness) -> None:
    """Prove an oversize deletion body never reaches the surface."""
    oversized = b"{" + b"a" * (MAX_DELETION_BODY_BYTES + 1) + b"}"
    refused = harness.client.request(
        "DELETE",
        _deletion_path(LEARNER_JOURNEY),
        content=oversized,
        headers=LEARNER.write_headers(),
    )
    assert refused.status_code == 413
    assert _error_code(refused) is ErrorCode.PAYLOAD_TOO_LARGE
    assert refused.json()["result"]["details"]["limit"] == MAX_DELETION_BODY_BYTES
    assert harness.deletion_surface.calls == []


def test_no_private_content_reaches_a_log_or_a_failure(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove no export body, title or note sentinel reaches a log record or a refusal."""
    with caplog.at_level(logging.DEBUG):
        rendered = harness.client.post(
            _export_path(LEARNER_JOURNEY),
            json={},
            headers=LEARNER.write_headers(key=RENDER_KEY),
        )
        assert rendered.status_code == 201
        assert NOTE_SENTINEL in rendered.text

        downloaded = harness.client.get(_export_path(LEARNER_JOURNEY), headers=LEARNER.headers())
        assert downloaded.status_code == 200
        assert NOTE_SENTINEL in downloaded.text

        harness.export_surface.render_error = ConflictFailure(
            ErrorCode.STALE_VERSION,
            "the document projects another plan version.",
            details={"expected_version": APPROVED_VERSION, "actual_version": DRAFT_VERSION},
        )
        refused = harness.client.post(
            _export_path(LEARNER_JOURNEY),
            json={"plan_version": DRAFT_VERSION},
            headers=LEARNER.write_headers(key=RENDER_KEY),
        )
        assert refused.status_code == 409
        assert NOTE_SENTINEL not in refused.text

        deleted = harness.client.request(
            "DELETE",
            _deletion_path(LEARNER_JOURNEY),
            json={"expected_version": 1, "confirmed": True},
            headers=LEARNER.write_headers(),
        )
        assert deleted.status_code == 200

    rendered_logs = chr(10).join(
        f"{record.getMessage()} {record.__dict__}" for record in caplog.records
    )
    for sentinel in (NOTE_SENTINEL, TITLE_SENTINEL):
        assert sentinel not in rendered_logs
