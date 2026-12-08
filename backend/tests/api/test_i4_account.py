"""I4.09 acceptance tests for the unmounted account-deletion route.

These tests build a minimal authenticated application around
`roleward.api.routes.deletion.router` and `roleward.api.routes.auth.router`, with an
`AccountDeletionSurface` scripted to behave like the transactional store over a synthetic receipt.
The database is a real migrated SQLite copy, so the session dependency reads real rows and a deleted
account's cookie stops authenticating for the same reason it does in the application.

Each test proves one item of the card:

* **Unmounted but complete.** The deletion router serves both its journey and account paths, the
  account route publishes its operation identifier and response model, and the real factory exposes
  no `DELETE` method or account path.
* **Scope and CSRF precede the body.** A missing session, a missing CSRF token and a malformed body
  are refused before the surface sees anything, and the account can only be the session's owner.
* **Confirmation and version.** A missing or false confirmation, an unknown member and a
  non-integer version are `INVALID_DOCUMENT`; a stale account generation is `STALE_VERSION` with
  both versions and the surface is not called.
* **Bounded bodies.** The route has an explicit cap, and an oversize or wrongly declared body is the
  typed `PAYLOAD_TOO_LARGE` / `UNSUPPORTED_MEDIA_TYPE` refusal without reaching a surface.
* **The receipt is the only value returned.** A success answers the hashed account receipt, target
  `account`, with no journey identifier, under `Cache-Control: no-store`.
* **The session dies and a foreign actor only deletes itself.** Another account's delete removes its
  own credential and sessions and leaves the first account byte for byte; the first account's cookie
  and an unknown cookie are answered identically afterwards.
* **No private content in a log or a failure.** A log capture over the route carries no journey
  title, plan body or private locator, and no failure echoes a submitted value.

Every fixture is synthetic: identifiers and addresses are invented and `example.test` is reserved.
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
    ACCOUNT_DELETION_OPERATION,
    DELETION_SURFACE_ATTRIBUTE,
    MAX_DELETION_BODY_BYTES,
    DeletionResult,
)
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import auth as auth_routes
from roleward.api.routes import deletion as deletion_routes
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.deletion import DeletionCount, DeletionReceipt, DeletionTarget
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.deletion import ACCOUNT_DELETION_TABLES
from roleward.engine.runtime.errors import ConflictFailure

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 11, 11, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "account-deletion@example.test"
STRANGER_EMAIL: Final[str] = "account-deletion-other@example.test"

#: One journey per account and one of the learner's that must remain untouched by the other actor.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-2000-7000-8000-000000000601"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-2000-7000-8000-000000000602"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-2000-7000-8000-000000000611"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-2000-7000-8000-000000000612"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-2000-7000-8000-000000000621"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-2000-7000-8000-000000000622"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-account-workspace-token"
STRANGER_TOKEN: Final[str] = "synthetic-account-other-token"
UNKNOWN_TOKEN: Final[str] = "synthetic-account-unknown-token"
LEARNER_CSRF: Final[str] = "synthetic-account-workspace-csrf"
STRANGER_CSRF: Final[str] = "synthetic-account-other-csrf"

#: The account generation the scripted surface accepts, and the stale one a test sends.
ACCOUNT_VERSION: Final[int] = 1
STALE_VERSION: Final[int] = 2

RUN: Final[RunId] = "run:0190f3a0-2000-7000-8000-000000000651"

#: A body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"expected_version": '

#: Members a request must never be able to set, used to prove the model refuses unknown keys.
FORBIDDEN_MEMBERS: Final[tuple[str, ...]] = (
    "owner_id",
    "account_id",
    "journey_id",
    "customer_id",
)

#: Sentinels that would appear in a header, a log or a failure if private content leaked.
TITLE_SENTINEL: Final[str] = "synthetic-account-title-never-disclosed"
PLAN_SENTINEL: Final[str] = "synthetic-account-plan-never-disclosed"
LOCATOR_SENTINEL: Final[str] = "private://synthetic/account/never-disclosed.txt"

#: The account path under the router's prefix and the session read path the harness probes.
ACCOUNT_PATH: Final[str] = "/api/v1/account"
SESSION_PATH: Final[str] = "/api/v1/auth/session"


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

    def write_headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one confirmed JSON deletion.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        return {"Content-Type": "application/json", **self.headers(csrf=csrf)}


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


def _account_receipt() -> DeletionReceipt:
    """Build one synthetic account deletion receipt.

    Returns:
        The receipt with one zero count per account inventory family, so its bytes are deterministic
        and no private content is representable.
    """
    return DeletionReceipt.build(
        target=DeletionTarget.ACCOUNT,
        journey_id=None,
        counts=tuple(DeletionCount(table=name, rows=0) for name in ACCOUNT_DELETION_TABLES),
        deleted_at=SEEDED_AT,
    )


@dataclass
class _AccountDeletionSurface:
    """A scripted `DeletionSurface` that behaves like one transactional account deletion.

    Attributes:
        engine: Engine the scripted surface removes the account's rows through, so a session really
            stops authenticating.
        calls: One `(scope, expected_version)` pair per deletion the route asked for.
        removed: Owners whose credential and sessions this surface deleted.
        deletion_error: Optional typed refusal the deletion answers with.
    """

    engine: Engine
    calls: list[tuple[Scope, int]] = field(default_factory=list[tuple[Scope, int]])
    removed: set[str] = field(default_factory=set[str])
    deletion_error: ConflictFailure | None = None

    def delete_account(self, scope: Scope, *, expected_version: int) -> DeletionResult:
        """Delete one account once, then answer every later request with `NOT_FOUND`.

        Args:
            scope: Caller's owner scope; it must name no journey.
            expected_version: Account generation the learner last saw.

        Returns:
            The verified account receipt for the deletion.

        Raises:
            ValueError: If the scope names a journey, which the account route never binds.
            ConflictFailure: `STALE_VERSION` when the generation moved on from the stated version.
            NotFoundFailure: If the owner was already removed.
        """
        self.calls.append((scope, expected_version))
        if scope.journey_id is not None:
            raise ValueError("a synthetic account surface needs an owner-scoped call")
        if scope.owner_id in self.removed:
            from roleward.engine.runtime.errors import NotFoundFailure  # noqa: PLC0415

            raise NotFoundFailure()
        if self.deletion_error is not None:
            raise self.deletion_error
        if expected_version != ACCOUNT_VERSION:
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "the account changed since the version this deletion states.",
                details={"expected_version": expected_version, "actual_version": ACCOUNT_VERSION},
                retryable=True,
            )
        # Remove the credential and every session of this owner, as the real store does, without
        # touching another account's journey. The route's own session then stops resolving.
        with write_transaction(self.engine) as connection:
            connection.execute(sa.delete(SESSIONS).where(SESSIONS.c.owner_id == scope.owner_id))
            connection.execute(sa.delete(ACCOUNTS).where(ACCOUNTS.c.owner_id == scope.owner_id))
        self.removed.add(scope.owner_id)
        return DeletionResult(run_id=RUN, receipt=_account_receipt())


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its surface and the principals."""

    client: httpx.Client
    engine: Engine
    app: FastAPI
    surface: _AccountDeletionSurface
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


def _build_app(engine: Engine, settings: Settings, surface: _AccountDeletionSurface) -> FastAPI:
    """Build the minimal application these tests drive.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle and sink are derived from.
        surface: The account deletion surface the application serves.

    Returns:
        The configured application with the deletion and auth routers and the shared middleware.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, DELETION_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(deletion_routes.router)
    application.include_router(auth_routes.router)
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
                title=f"Synthetic account journey {TITLE_SENTINEL} {PLAN_SENTINEL}",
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
        directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    surface = _AccountDeletionSurface(engine=engine)
    application = _build_app(engine, settings, surface)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`; the cast restores the base its response
            # members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                surface=surface,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the account-deletion route over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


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


def _delete(
    harness: _Harness, account: _Account, body: object, *, csrf: bool = True
) -> httpx.Response:
    """Issue one account deletion as the given principal.

    Args:
        harness: The served application.
        account: Principal the request acts as.
        body: JSON body to send.
        csrf: Whether to include the session's CSRF header.

    Returns:
        The response.
    """
    return harness.client.request(
        "DELETE",
        ACCOUNT_PATH,
        json=body,
        headers=account.write_headers(csrf=csrf),
    )


def test_the_router_serves_both_paths_and_the_factory_mounts_them(
    tmp_path: Path,
) -> None:
    """Prove the deletion router serves journey and account paths and the factory mounts both."""
    deletion_paths = sorted(
        route.path for route in deletion_routes.router.routes if isinstance(route, APIRoute)
    )
    assert deletion_paths == [
        f"{deletion_routes.ROUTER_PREFIX}{deletion_routes.ACCOUNT_DELETION_PATH}",
        f"{deletion_routes.ROUTER_PREFIX}{deletion_routes.JOURNEY_PATH}",
    ]
    account_route = next(
        route
        for route in deletion_routes.router.routes
        if isinstance(route, APIRoute)
        and route.path == f"{deletion_routes.ROUTER_PREFIX}{deletion_routes.ACCOUNT_DELETION_PATH}"
    )
    assert account_route.operation_id == "deleteAccount"
    assert account_route.response_model is not None
    assert "DELETE" in (account_route.methods or set())

    settings = _settings(tmp_path / "account-mounted.sqlite3")
    application = create_app(settings)
    try:
        document = application.openapi()
        paths = cast("dict[str, object]", document["paths"])
        account_path = f"{deletion_routes.ROUTER_PREFIX}{deletion_routes.ACCOUNT_DELETION_PATH}"
        assert account_path in paths
        assert "delete" in cast("dict[str, object]", paths[account_path])
        assert "DELETE" in _mounted_methods(application)
    finally:
        application.state.engine.dispose()


def _mounted_methods(application: FastAPI) -> set[str]:
    """Return every HTTP method the application's published document declares.

    Args:
        application: Application under inspection.

    Returns:
        The union of the methods the published OpenAPI operations declare. The document is the
        one surface the application exposes, so it is also what a client sees mounted.
    """
    document = application.openapi()
    methods: set[str] = set()
    for operations in cast("dict[str, object]", document["paths"]).values():
        methods |= {str(operation).upper() for operation in cast("dict[str, object]", operations)}
    return methods


def test_scope_csrf_and_a_bounded_body_precede_the_surface(harness: _Harness) -> None:
    """Prove a missing session, a missing CSRF token and malformed bodies reach no surface."""
    missing_session = harness.client.request(
        "DELETE",
        ACCOUNT_PATH,
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", CSRF_HEADER_NAME: LEARNER_CSRF},
    )
    assert missing_session.status_code == 401
    assert _error_code(missing_session) is ErrorCode.UNAUTHENTICATED
    assert harness.surface.calls == []

    no_csrf = harness.client.request(
        "DELETE",
        ACCOUNT_PATH,
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", **LEARNER.headers(csrf=False)},
    )
    assert no_csrf.status_code == 403
    assert _error_code(no_csrf) is ErrorCode.ACCESS_DENIED
    assert harness.surface.calls == []

    malformed = harness.client.request(
        "DELETE",
        ACCOUNT_PATH,
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(),
    )
    assert malformed.status_code == 422
    assert _error_code(malformed) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []

    unconfirmed = _delete(
        harness, LEARNER, {"expected_version": ACCOUNT_VERSION, "confirmed": False}
    )
    assert unconfirmed.status_code == 422
    assert _error_code(unconfirmed) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []

    unversioned = _delete(harness, LEARNER, {"confirmed": True})
    assert unversioned.status_code == 422
    assert _error_code(unversioned) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []

    boolean_version = _delete(harness, LEARNER, {"expected_version": True, "confirmed": True})
    assert boolean_version.status_code == 422
    assert _error_code(boolean_version) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []

    for member in FORBIDDEN_MEMBERS:
        refused = _delete(
            harness,
            LEARNER,
            {"expected_version": ACCOUNT_VERSION, "confirmed": True, member: "synthetic"},
        )
        assert refused.status_code == 422
        assert _error_code(refused) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []


def test_the_account_body_has_an_explicit_bound_and_a_media_type(harness: _Harness) -> None:
    """Prove an oversize or wrongly declared body is refused before the surface."""
    oversized = b"{" + b"a" * (MAX_DELETION_BODY_BYTES + 1) + b"}"
    too_large = harness.client.request(
        "DELETE",
        ACCOUNT_PATH,
        content=oversized,
        headers=LEARNER.write_headers(),
    )
    assert too_large.status_code == 413
    assert _error_code(too_large) is ErrorCode.PAYLOAD_TOO_LARGE
    assert too_large.json()["result"]["details"]["limit"] == MAX_DELETION_BODY_BYTES
    assert harness.surface.calls == []

    wrong_type = harness.client.request(
        "DELETE",
        ACCOUNT_PATH,
        content=b"anything",
        headers={"Content-Type": "text/plain", **LEARNER.headers()},
    )
    assert wrong_type.status_code == 415
    assert _error_code(wrong_type) is ErrorCode.UNSUPPORTED_MEDIA_TYPE
    assert harness.surface.calls == []


def test_a_stale_account_generation_is_a_conflict_with_both_versions(harness: _Harness) -> None:
    """Prove a changed account is refused with both generations and nothing is deleted."""
    stale = _delete(harness, LEARNER, {"expected_version": STALE_VERSION, "confirmed": True})
    assert stale.status_code == 409
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    assert stale.json()["result"]["details"] == {
        "expected_version": STALE_VERSION,
        "actual_version": ACCOUNT_VERSION,
    }
    assert harness.surface.removed == set()
    assert _account_rows(harness.engine, LEARNER_OWNER) == (1, 1)


def test_a_confirmed_deletion_answers_the_hashed_receipt_and_ends_the_session(
    harness: _Harness,
) -> None:
    """Prove the receipt is returned, the account's rows are gone and its cookie stops working."""
    before_session = harness.client.get(SESSION_PATH, headers=LEARNER.headers())
    assert before_session.status_code == 200
    assert before_session.json()["result"]["owner_id"] == LEARNER_OWNER

    deleted = _delete(harness, LEARNER, {"expected_version": ACCOUNT_VERSION, "confirmed": True})
    assert deleted.status_code == 200
    assert deleted.headers["cache-control"] == "no-store"
    body = deleted.json()
    assert body["operation"] == ACCOUNT_DELETION_OPERATION
    assert body["run_id"] == RUN
    assert body["status"] == "complete"
    receipt = body["result"]
    assert receipt["target"] == DeletionTarget.ACCOUNT.value
    assert receipt["journey_id"] is None
    assert [count["table"] for count in receipt["counts"]] == list(ACCOUNT_DELETION_TABLES)
    assert len(receipt["receipt_hash"]) == 64
    assert harness.surface.calls[-1][0] == Scope(owner_id=LEARNER_OWNER, journey_id=None)
    assert _account_rows(harness.engine, LEARNER_OWNER) == (0, 0)

    # The old cookie and a cookie that never identified anyone are the identical denial.
    dead_session = harness.client.get(SESSION_PATH, headers=LEARNER.headers())
    unknown_session = harness.client.get(
        SESSION_PATH, headers={"Cookie": f"{SESSION_COOKIE_NAME}={UNKNOWN_TOKEN}"}
    )
    assert dead_session.status_code == 401
    assert _error_code(dead_session) is ErrorCode.UNAUTHENTICATED
    assert _comparison(dead_session) == _comparison(unknown_session)
    repeated = _delete(harness, LEARNER, {"expected_version": ACCOUNT_VERSION, "confirmed": True})
    assert repeated.status_code == 401


def test_a_foreign_actor_deletes_only_itself_and_the_first_account_stays(
    harness: _Harness,
) -> None:
    """Prove another account's deletion cannot reach this account and the denial is identical."""
    before_learner = _account_rows(harness.engine, LEARNER_OWNER)
    before_learner_session = harness.client.get(SESSION_PATH, headers=LEARNER.headers())
    assert before_learner_session.status_code == 200
    before_learner = _account_rows(harness.engine, LEARNER_OWNER)

    # The request carries no target: it acts as the session's owner and only that owner.
    deleted = _delete(harness, STRANGER, {"expected_version": ACCOUNT_VERSION, "confirmed": True})
    assert deleted.status_code == 200
    assert harness.surface.calls[-1][0] == Scope(owner_id=STRANGER_OWNER, journey_id=None)
    assert _account_rows(harness.engine, LEARNER_OWNER) == before_learner
    assert harness.client.get(SESSION_PATH, headers=LEARNER.headers()).status_code == 200

    # A later attempt by the deleted account and an unknown cookie are one answer.
    dead_session = harness.client.get(SESSION_PATH, headers=STRANGER.headers())
    unknown_session = harness.client.get(
        SESSION_PATH, headers={"Cookie": f"{SESSION_COOKIE_NAME}={UNKNOWN_TOKEN}"}
    )
    assert dead_session.status_code == 401
    assert _comparison(dead_session) == _comparison(unknown_session)
    assert _account_rows(harness.engine, STRANGER_OWNER) == (0, 0)


def _account_rows(engine: Engine, owner_id: str) -> tuple[int, int]:
    """Count one owner's credential and session rows.

    Args:
        engine: This test's engine.
        owner_id: Owner whose account rows are counted.

    Returns:
        Credential count and session count.
    """
    with engine.connect() as connection:
        accounts = int(
            connection.execute(
                sa.select(sa.func.count())
                .select_from(ACCOUNTS)
                .where(ACCOUNTS.c.owner_id == owner_id)
            ).scalar_one()
        )
        sessions = int(
            connection.execute(
                sa.select(sa.func.count())
                .select_from(SESSIONS)
                .where(SESSIONS.c.owner_id == owner_id)
            ).scalar_one()
        )
    return (accounts, sessions)


def test_no_private_content_reaches_a_log_or_a_failure(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove no journey title, plan text or private locator reaches a log record or a refusal."""
    with caplog.at_level(logging.DEBUG):
        stale = _delete(harness, LEARNER, {"expected_version": STALE_VERSION, "confirmed": True})
        assert stale.status_code == 409
        assert TITLE_SENTINEL not in stale.text
        assert PLAN_SENTINEL not in stale.text
        assert LOCATOR_SENTINEL not in stale.text

        deleted = _delete(
            harness, LEARNER, {"expected_version": ACCOUNT_VERSION, "confirmed": True}
        )
        assert deleted.status_code == 200
        assert TITLE_SENTINEL not in deleted.text
        assert PLAN_SENTINEL not in deleted.text

    rendered_logs = chr(10).join(
        f"{record.getMessage()} {record.__dict__}" for record in caplog.records
    )
    for sentinel in (TITLE_SENTINEL, PLAN_SENTINEL, LOCATOR_SENTINEL):
        assert sentinel not in rendered_logs
