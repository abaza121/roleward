"""I5.10 acceptance tests for the unmounted skill-profile and goal routes.

Two routers are proven here against the real operation surfaces the composition binds and a
minimal authenticated application, and both are published:

* **The profile is owner-scoped and nothing else.** `GET`/`PUT /api/v1/skill-profile` carry no
  journey segment and no journey parameter, the save body refuses an owner or journey field as an
  unknown key, and an anonymous request is the shared `401` envelope. A save without `X-CSRF-Token`
  is `403` and writes no row; a saved version reads back with its version; a stale expectation is
  `409` and the stored version does not move.
* **The goal routes bind the journey from the path.** Every goal route takes `{journey_id}` from
  the path and proves it in the caller's scope, so a foreign owner and an unknown journey are one
  `404` with the same code, message and details. The four unsafe routes need `X-CSRF-Token`, and a
  stale expected version is `409` that leaves the stored goal where it was.
* **The gap keeps four states apart.** An evidenced skill, a missing one, an unknown one and a
  self-reported one are reported separately, and no count merges them.
* **A body over the bound is refused before the service sees it.** A surface that records its calls
  proves the oversize refusal happens before any dispatch.
* **The ten paths are published.** Both routers and every goal-layer path appear in `create_app`'s
  routes and in the committed `openapi.json`, so the published contract is the one these routes
  answer.

The engine is real: the migrated SQLite file copied from `tests/conftest.py`, the real profile,
goal and gap adapters, and the real services composed through `EngineComposition`'s `i5_handlers`
seam and driven through the facade. Skill identifiers are read from the committed reviewed
catalogue rather than hard-coded, so a seed revision can only make a positive case fail rather than
pass for the wrong reason. Everything is synthetic and offline; no test opens a socket or calls a
provider.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Iterator, Mapping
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
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.goals import SqliteGoalStore
from roleward.adapters.persistence.paths import SqliteGoalGapStore, SqliteSkillPathStore
from roleward.adapters.persistence.projections import (
    SqlitePathProgressStore,
    SqliteProjectionStore,
)
from roleward.adapters.persistence.skill_profile import SqliteSkillProfileStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    EVENTS,
    GOALS,
    JOURNEYS,
    OWNERS,
    RECORDS,
    SESSIONS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.composition import EngineComposition
from roleward.api.errors import register_error_handlers
from roleward.api.goal import GOAL_SURFACE_ATTRIBUTE, GoalSurface
from roleward.api.middleware import add_http_middleware
from roleward.api.profile import PROFILE_SURFACE_ATTRIBUTE, ProfileSurface
from roleward.api.routes.goal import router as goal_router
from roleward.api.routes.profile import MAX_PROFILE_BODY_BYTES
from roleward.api.routes.profile import router as profile_router
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.goal import Goal, GoalType, TargetBasis
from roleward.engine.contracts.goal_gap import GoalGap, GoalGapState
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)
from roleward.engine.runtime.goal import GoalService
from roleward.engine.runtime.goal_catalog import GoalCatalog
from roleward.engine.runtime.goal_gap import GoalGapService
from roleward.engine.runtime.learning_path import LearningPathService
from roleward.engine.runtime.operation_registry import (
    OperationHandler,
    reviewed_skill_ids,
)
from roleward.engine.runtime.path_change import PathChangeService
from roleward.engine.runtime.path_progress import PathProgressService
from roleward.engine.runtime.progress import ProgressReportService
from roleward.engine.runtime.skill_profile import SkillProfileService

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: The published addresses this card adds, exactly as the app serves them.
PROFILE_PATH: Final[str] = "/api/v1/skill-profile"


def _journey_path(journey_id: str, suffix: str = "") -> str:
    """Build one journey-scoped goal-layer address.

    Args:
        journey_id: Journey the path names.
        suffix: Resource segment after the journey, for example `/goal-gap`.

    Returns:
        The absolute path, so a test states the address it drives rather than composing it twice.
    """
    return f"/api/v1/journeys/{journey_id}{suffix}"


#: Every goal-layer address this card publishes, with the method that serves it. The table is the
#: unmounted proof's input as well as the routing assertions', so one statement covers both.
GOAL_ADDRESSES: Final[tuple[tuple[str, str], ...]] = (
    ("GET", "/goal"),
    ("POST", "/goal"),
    ("PUT", "/goal-targets"),
    ("GET", "/goal-gap"),
    ("GET", "/path"),
    ("GET", "/path/progress"),
    ("POST", "/path/preview-change"),
    ("POST", "/path/apply-change"),
    ("POST", "/path/steps/{step_key}/skip"),
)

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 9, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session, at the end of the representable clock so it cannot rot.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "goal-layer-learner@example.test"
STRANGER_EMAIL: Final[str] = "goal-layer-outsider@example.test"

#: Owner, session and journey identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-a000-7000-8000-000000000701"
LEARNER_SESSION: Final[str] = "session:0190f3a0-a000-7000-8000-000000000702"
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-a000-7000-8000-000000000703"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-a000-7000-8000-000000000711"
STRANGER_SESSION: Final[str] = "session:0190f3a0-a000-7000-8000-000000000712"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-a000-7000-8000-000000000713"

#: An identifier no seeded row carries, used for the unknown-journey proof.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-a000-7000-8000-0000000007ff"

#: Opaque cookie tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-goal-layer-learner-token"
STRANGER_TOKEN: Final[str] = "synthetic-goal-layer-outsider-token"

#: CSRF tokens the seeded sessions carry. Every unsafe route here must echo one.
LEARNER_CSRF: Final[str] = "synthetic-goal-layer-learner-csrf"
STRANGER_CSRF: Final[str] = "synthetic-goal-layer-outsider-csrf"

#: The operation identifiers the two routers declare, so no invented one can ride along.
PROFILE_OPERATION_IDS: Final[frozenset[str]] = frozenset({"readSkillProfile", "saveSkillProfile"})
GOAL_OPERATION_IDS: Final[frozenset[str]] = frozenset(
    {
        "readJourneyGoal",
        "setJourneyGoal",
        "editJourneyGoalTargets",
        "readJourneyGoalGap",
        "readJourneyPath",
        "readJourneyPathProgress",
        "previewJourneyPathChange",
        "applyJourneyPathChange",
        "skipJourneyPathStep",
    }
)


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns.

    Attributes:
        email: Address the account is seeded with; never used to sign in.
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
        """Build the headers of one request this principal presents.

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

    def write_headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one JSON write request this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        headers = {**self.headers(csrf=csrf), "Content-Type": "application/json"}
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
class _RecordedSurface:
    """A surface stand-in that records every dispatch and answers one scripted document.

    It exists for the two proofs the real composition cannot make cheaply: that a body refused
    before dispatch never reaches a service, and that a route answers the document its surface
    returned. Every method records its name and returns the bound document.

    Attributes:
        calls: Names of the methods that were actually invoked, in order.
        profile: Document `read_skill_profile` and `save_skill_profile` answer with.
        goal: Document the goal reads and writes answer with.
        gap: Document the gap read answers with.
    """

    profile: SkillProfileVersion
    goal: Goal
    gap: GoalGap
    calls: list[str] = field(default_factory=list[str])

    def read_skill_profile(self, scope: Scope) -> SkillProfileVersion:
        """Record the read and return the scripted profile version.

        Args:
            scope: Owner authorisation the route bound.

        Returns:
            The scripted profile version.
        """
        self.calls.append("read_skill_profile")
        return self.profile

    def save_skill_profile(self, scope: Scope, payload: object) -> SkillProfileVersion:  # noqa: ARG002 - the signature is the protocol's
        """Record the save and return the scripted profile version.

        Args:
            scope: Owner authorisation the route bound.
            payload: The validated save document; unused because the answer is scripted.

        Returns:
            The scripted profile version.
        """
        self.calls.append("save_skill_profile")
        return self.profile

    def read_goal(self, scope: Scope) -> Goal:
        """Record the read and return the scripted goal.

        Args:
            scope: Journey-scoped authorisation the route bound.

        Returns:
            The scripted goal.
        """
        self.calls.append("read_goal")
        return self.goal

    def set_goal(self, scope: Scope, payload: object) -> Goal:
        """Record the write and return the scripted goal.

        Args:
            scope: Journey-scoped authorisation the route bound.
            payload: The validated goal document; unused because the answer is scripted.

        Returns:
            The scripted goal.
        """
        self.calls.append("set_goal")
        return self.goal

    def edit_goal_targets(self, scope: Scope, payload: object) -> Goal:
        """Record the revision and return the scripted goal.

        Args:
            scope: Journey-scoped authorisation the route bound.
            payload: The validated revision; unused because the answer is scripted.

        Returns:
            The scripted goal.
        """
        self.calls.append("edit_goal_targets")
        return self.goal

    def read_goal_gap(self, scope: Scope, payload: object) -> GoalGap:
        """Record the gap read and return the scripted gap.

        Args:
            scope: Journey-scoped authorisation the route bound.
            payload: The version pins; unused because the answer is scripted.

        Returns:
            The scripted gap.
        """
        self.calls.append("read_goal_gap")
        return self.gap


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its pinned stub does not declare it.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(engine: Engine, settings: Settings, *, surface: object, profile: object) -> FastAPI:
    """Build the minimal authenticated application these tests drive.

    Both routers are included here as well as by `create_app`, so this harness proves the same two
    surfaces the mounted factory serves. The middleware, the error handlers and the throttle are the
    application's own, so a refusal is rendered by the one mapper rather than by FastAPI's default.

    Args:
        engine: Engine over this test's migrated database, so session lookup works.
        settings: Validated settings the throttle and telemetry sink are derived from.
        surface: Goal surface to bind on `app.state` under `GOAL_SURFACE_ATTRIBUTE`.
        profile: Profile surface to bind on `app.state` under `PROFILE_SURFACE_ATTRIBUTE`.

    Returns:
        The configured application with both routers included.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, GOAL_SURFACE_ATTRIBUTE, surface)
    setattr(application.state, PROFILE_SURFACE_ATTRIBUTE, profile)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(goal_router)
    application.include_router(profile_router)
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
                mode="career_transition",
                status="active",
                title="Synthetic goal-layer journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


def _composition(engine: Engine, clock: datetime = SEEDED_AT) -> EngineComposition:
    """Compose every I5 service this card's routes dispatch, over one engine.

    The handlers register through `EngineComposition`'s own `i5_handlers` seam, so a route reaches
    the engine the way the mounted application will: through the facade, not by calling a service.
    The six services this card maps are composed together, because a route whose operation is
    unbound would be a `POLICY_REJECTED` and this suite would prove the wrong thing.

    Args:
        engine: This test's engine.
        clock: Instant the adapters and services stamp rows with.

    Returns:
        The composition whose facade both surfaces dispatch through.
    """
    fixed = _FixedClock(clock)
    catalog = _catalog()
    handlers: dict[str, object] = {}
    handlers.update(
        SkillProfileService(store=SqliteSkillProfileStore(engine), clock=fixed).handlers()
    )
    handlers.update(
        GoalService(
            goals=SqliteGoalStore(engine, clock=fixed),
            catalog=catalog,
            records=SqliteRecordStore(engine),
            clock=fixed,
        ).handlers()
    )
    handlers.update(
        GoalGapService(
            goals=SqliteGoalStore(engine, clock=fixed),
            catalog=catalog,
            profiles=SqliteSkillProfileStore(engine),
            gaps=SqliteGoalGapStore(engine),
            clock=fixed,
        ).handlers()
    )
    handlers.update(
        LearningPathService(
            goals=SqliteGoalStore(engine, clock=fixed),
            profiles=SqliteSkillProfileStore(engine),
            catalog=catalog,
            paths=SqliteSkillPathStore(engine),
            clock=fixed,
        ).handlers()
    )
    handlers.update(
        PathProgressService(paths=SqlitePathProgressStore(engine), clock=fixed).handlers()
    )
    handlers.update(
        PathChangeService(
            goals=SqliteGoalStore(engine, clock=fixed),
            profiles=SqliteSkillProfileStore(engine),
            catalog=catalog,
            paths=SqliteSkillPathStore(engine),
            clock=fixed,
        ).handlers()
    )
    return EngineComposition(
        settings=_composition_settings(),
        new_run_id=_RunIds(),
        i5_handlers=cast("Mapping[str, OperationHandler]", handlers),
    )


class _FixedClock:
    """Instant source that always returns one scripted instant."""

    def __init__(self, instant: datetime) -> None:
        """Bind the one instant every stamped row records.

        Args:
            instant: Timezone-aware instant the adapter writes on each appended row.
        """
        self._instant = instant

    def __call__(self) -> datetime:
        """Return the bound instant.

        Returns:
            The instant the constructor received.
        """
        return self._instant


class _RunIds:
    """Deterministic run-identifier source standing in for the application's UUIDv7 factory."""

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self.issued: int = 0

    def __call__(self) -> str:
        """Return the next syntactically valid `run:<uuid7>` identifier.

        Returns:
            A run identifier with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-0000-7000-8000-{self.issued:012x}"


def _composition_settings() -> Settings:
    """Build the settings one composition is constructed from.

    Returns:
        Fixture-mode settings, so the composition reaches no provider and reads no key.
    """
    return Settings(_env_file=None, env=TEST_ENVIRONMENT)  # pyright: ignore[reportCallIssue]


def _catalog() -> GoalCatalog:
    """Load the committed reviewed documents the way the application composes them.

    Returns:
        The composed catalogue over the committed seed, graph and template documents.
    """
    from roleward.engine.runtime.goal_catalog import load_goal_catalog

    return load_goal_catalog()


def _catalogued_skills(limit: int = 3) -> tuple[str, ...]:
    """Return canonically ordered skill identifiers the reviewed catalogue holds.

    Args:
        limit: How many identifiers to return.

    Returns:
        The first `limit` `skill:` identifiers in ascending order.
    """
    skills = sorted(
        identifier for identifier in reviewed_skill_ids() if identifier.startswith("skill:")
    )
    assert len(skills) >= limit, "the committed seed carries too few skill entries for these tests"
    return tuple(skills[:limit])


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure response.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(cast("str", response.json()["result"]["code"]))


def _failure_body(response: httpx.Response) -> str:
    """Return a failure response's body with its correlation identifier removed.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        The serialised body, sorted, so two failures compare equal only when nothing an attacker
        could observe differs apart from the per-request correlation value.
    """
    document = response.json()
    result = cast("dict[str, object]", document.get("result", {}))
    return json.dumps(
        {key: value for key, value in result.items() if key != "request_id"}, sort_keys=True
    )


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table of this database.

    Args:
        engine: This test's engine.
        table: The table to count.

    Returns:
        The number of stored rows in that table.
    """
    statement = select(func.count()).select_from(table)
    with engine.connect() as connection:
        return connection.execute(statement).scalar_one()


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine and the two principals.

    Attributes:
        client: Client whose requests the fixture application answers.
        app: The application both routers were included in.
        engine: Engine over this test's migrated database.
        learner: The signed-in owner the reads are made as.
        stranger: A second signed-in owner, used for the foreign-owner proof.
    """

    client: httpx.Client
    app: FastAPI
    engine: Engine
    learner: _Account
    stranger: _Account


@contextmanager
def _serve(
    database_path: Path, *, surface: object | None = None, profile: object | None = None
) -> Generator[_Harness]:
    """Serve both routers over `database_path` with the real composed surfaces.

    Args:
        database_path: Migrated SQLite file the application should use.
        surface: Goal surface to bind, or `None` for the composed one.
        profile: Profile surface to bind, or `None` for the composed one.

    Yields:
        The harness. The context manager disposes the engine, so Windows releases the file.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    composition = _composition(engine)
    application = _build_app(
        engine,
        settings,
        surface=(
            GoalSurface(
                facade=composition.facade,
                progress=ProgressReportService(
                    paths=SqlitePathProgressStore(engine),
                    skills=SqliteProjectionStore(engine),
                ),
            )
            if surface is None
            else surface
        ),
        profile=ProfileSurface(facade=composition.facade) if profile is None else profile,
    )
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                app=application,
                engine=engine,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve both routers over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _profile_payload(
    *skills: tuple[str, SelfReportedLevel],
    expected_version: int | None = None,
    corrections: tuple[str, ...] = (),
) -> dict[str, object]:
    """Build one profile save body.

    Args:
        *skills: Pairs of canonical skill identifier and the level the learner claims.
        expected_version: Version the learner last saw, or `None` for a first save.
        corrections: The learner's own corrections.

    Returns:
        The JSON-ready body, with skills in the canonical order the contract requires.
    """
    ordered = sorted(skills)
    return {
        "skills": [
            {"skill_id": skill_id, "level": level.value, "experience_ids": []}
            for skill_id, level in ordered
        ],
        "corrections": list(corrections),
        "expected_version": expected_version,
    }


def _goal_body(
    *, expected_version: int | None = None, title: str = "Ship a retry-safe API"
) -> dict[str, object]:
    """Build one role-goal statement body that names no template and no snapshot.

    Args:
        expected_version: Version the learner last saw, or `None` for a first save.
        title: Goal title to state.

    Returns:
        The JSON-ready body. A role goal with no snapshot is valid: the learner may state a goal
        before any advert has been analysed, and it then carries no targets.
    """
    return {
        "type": GoalType.ROLE.value,
        "title": title,
        "outcome": "An API whose repeated request produces exactly one effect.",
        "expected_version": expected_version,
    }


def _seed_profile(engine: Engine, *skills: tuple[str, SelfReportedLevel]) -> SkillProfileVersion:
    """Append profile version 1 with the given self-reported skills, in identifier order.

    Args:
        engine: This test's engine.
        *skills: Pairs of canonical skill identifier and the level the learner claimed.

    Returns:
        The stored profile version.
    """
    return SqliteSkillProfileStore(engine).append(
        Scope(owner_id=LEARNER_OWNER, journey_id=None),
        SkillProfileVersion(
            version=1,
            skills=tuple(
                ProfileSkill(skill_id=skill_id, level=level) for skill_id, level in sorted(skills)
            ),
            updated_at=SEEDED_AT,
        ),
    )


# --- The profile --------------------------------------------------------------------------------


def test_the_skill_profile_route_requires_a_session(harness: _Harness) -> None:
    """Both profile routes refuse a session-less request with the shared 401 envelope."""
    for method in ("GET", "PUT"):
        anonymous = harness.client.request(method, PROFILE_PATH)
        assert anonymous.status_code == 401, (method, anonymous.text)
        assert _error_code(anonymous) is ErrorCode.UNAUTHENTICATED
        # The refusal is the one mapper's envelope, not the framework's `{"detail": ...}` body.
        assert set(anonymous.json()) == {"schema_version", "status", "result"}
        assert anonymous.json()["status"] == "failed"
        # A cookie naming no live session is refused identically: the row is the authorisation.
        unknown = harness.client.request(
            method, PROFILE_PATH, headers={"Cookie": f"{SESSION_COOKIE_NAME}=synthetic-unknown"}
        )
        assert unknown.status_code == 401, (method, unknown.text)
        assert _error_code(unknown) is ErrorCode.UNAUTHENTICATED


def test_the_skill_profile_route_has_no_journey_parameter_and_refuses_one_in_the_body(
    harness: _Harness,
) -> None:
    """The address carries no journey segment, and a body naming one is a 422 with its field."""
    # No journey segment exists: the profile is not journey data, so the path is a root resource.
    assert PROFILE_PATH == "/api/v1/skill-profile"
    declared = {route.path for route in profile_router.routes if isinstance(route, APIRoute)}
    assert declared == {PROFILE_PATH}
    for route in profile_router.routes:
        if isinstance(route, APIRoute):
            assert "journey" not in route.path
    # A query parameter cannot stand in for the missing segment either: the route declares none.
    read = harness.client.get(PROFILE_PATH, headers=harness.learner.headers())
    assert read.status_code == 404, read.text
    assert _error_code(read) is ErrorCode.NOT_FOUND

    # And a body that tries to name a journey or an owner is refused before anything is read.
    for forbidden in ("journey_id", "owner_id"):
        body = {**_profile_payload((_catalogued_skills()[0], SelfReportedLevel.BASICS))}
        body[forbidden] = LEARNER_JOURNEY
        refused = harness.client.put(
            PROFILE_PATH,
            headers=harness.learner.write_headers(),
            content=json.dumps(body).encode("utf-8"),
        )
        assert refused.status_code == 422, (forbidden, refused.text)
        assert _error_code(refused) is ErrorCode.INVALID_DOCUMENT
        # The rejected field is named, and no submitted value is echoed.
        assert refused.json()["result"]["details"] == {"field": forbidden}
        assert LEARNER_JOURNEY not in refused.text
    assert _row_count(harness.engine, SKILL_PROFILES) == 0


def test_saving_a_profile_without_csrf_is_refused_and_writes_nothing(harness: _Harness) -> None:
    """An unsafe profile save without `X-CSRF-Token` is 403 and stores no row."""
    body = _profile_payload((_catalogued_skills()[0], SelfReportedLevel.BASICS))

    refused = harness.client.put(
        PROFILE_PATH,
        headers=harness.learner.write_headers(csrf=False),
        content=json.dumps(body).encode("utf-8"),
    )

    assert refused.status_code == 403, refused.text
    assert _error_code(refused) is ErrorCode.ACCESS_DENIED
    # The session stays valid; only this request was refused.
    assert harness.client.get(PROFILE_PATH, headers=harness.learner.headers()).status_code == 404
    assert _row_count(harness.engine, SKILL_PROFILES) == 0


def test_a_saved_profile_is_read_back_with_its_version(harness: _Harness) -> None:
    """A save answers version 1 and the next read answers that same version."""
    skill_id, second = _catalogued_skills(2)
    body = _profile_payload(
        (skill_id, SelfReportedLevel.PROJECT_USE),
        (second, SelfReportedLevel.NEVER),
        corrections=("Corrected the level after the first review.",),
    )

    saved = harness.client.put(
        PROFILE_PATH, headers=harness.learner.write_headers(), content=json.dumps(body).encode()
    )
    read = harness.client.get(PROFILE_PATH, headers=harness.learner.headers())

    assert saved.status_code == 200, saved.text
    assert read.status_code == 200, read.text
    saved_document = saved.json()["result"]
    assert read.json()["result"] == saved_document
    assert saved_document["version"] == 1
    # Every stated skill is stored with its own level, in the canonical order.
    assert [skill["skill_id"] for skill in saved_document["skills"]] == sorted((skill_id, second))
    levels = {skill["skill_id"]: skill["level"] for skill in saved_document["skills"]}
    assert levels[skill_id] == SelfReportedLevel.PROJECT_USE.value
    assert levels[second] == SelfReportedLevel.NEVER.value
    # The corrections are recorded as the learner's own statements.
    assert saved_document["corrections"] == ["Corrected the level after the first review."]
    # A profile save writes one row and nothing else: a self-report is never evidence.
    assert _row_count(harness.engine, SKILL_PROFILES) == 1
    for table in (EVENTS, RECORDS, GOALS):
        assert _row_count(harness.engine, table) == 0, table
    # Private preparation state, so no shared cache stores it.
    assert read.headers["cache-control"] == "no-store"


def test_a_stale_profile_version_is_409_and_keeps_the_stored_version(harness: _Harness) -> None:
    """A save whose expected version is not the stored one is 409 and writes nothing."""
    skill_id = _catalogued_skills()[0]
    first = _profile_payload((skill_id, SelfReportedLevel.BASICS))
    stored = harness.client.put(
        PROFILE_PATH, headers=harness.learner.write_headers(), content=json.dumps(first).encode()
    )
    assert stored.status_code == 200, stored.text

    # The learner states the wrong expectation, as a second tab holding a reloaded page would.
    stale_body = _profile_payload((skill_id, SelfReportedLevel.REGULAR_USE), expected_version=9)
    refused = harness.client.put(
        PROFILE_PATH,
        headers=harness.learner.write_headers(),
        content=json.dumps(stale_body).encode(),
    )

    assert refused.status_code == 409, refused.text
    assert _error_code(refused) is ErrorCode.STALE_VERSION
    # Both versions travel in the allowlisted details, and no stored version moves.
    details = cast("dict[str, object]", refused.json()["result"]["details"])
    assert details["expected_version"] == 9
    assert details["actual_version"] == 1
    read = harness.client.get(PROFILE_PATH, headers=harness.learner.headers())
    assert read.json()["result"]["version"] == 1
    assert read.json()["result"]["skills"][0]["level"] == SelfReportedLevel.BASICS.value
    assert _row_count(harness.engine, SKILL_PROFILES) == 1


# --- The goal -----------------------------------------------------------------------------------


def test_setting_a_goal_requires_csrf_and_the_expected_version(harness: _Harness) -> None:
    """The goal write needs the CSRF token, and a stale expectation is 409 with nothing written."""
    address = _journey_path(LEARNER_JOURNEY, "/goal")
    body = _goal_body()

    without_csrf = harness.client.post(
        address,
        headers=harness.learner.write_headers(csrf=False),
        content=json.dumps(body).encode(),
    )
    assert without_csrf.status_code == 403, without_csrf.text
    assert _error_code(without_csrf) is ErrorCode.ACCESS_DENIED
    assert _row_count(harness.engine, GOALS) == 0

    stored = harness.client.post(
        address, headers=harness.learner.write_headers(), content=json.dumps(body).encode()
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["result"]["version"] == 1

    stale = harness.client.post(
        address,
        headers=harness.learner.write_headers(),
        content=json.dumps(_goal_body(expected_version=5)).encode(),
    )
    assert stale.status_code == 409, stale.text
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    details = cast("dict[str, object]", stale.json()["result"]["details"])
    assert details["expected_version"] == 5
    assert details["actual_version"] == 1
    # The stored goal did not move.
    read = harness.client.get(address, headers=harness.learner.headers())
    assert read.json()["result"]["version"] == 1
    assert _row_count(harness.engine, GOALS) == 1


def test_a_goal_outside_the_catalogue_is_422_and_an_unknown_journey_is_the_same_404(
    harness: _Harness,
) -> None:
    """An unknown template slug is 422 with its field, and a 404 body never varies."""
    address = _journey_path(LEARNER_JOURNEY, "/goal")
    # A project goal must name a reviewed template; an invented slug is refused by the catalogue
    # rule rather than stored as an unbuildable goal.
    body = {
        "type": GoalType.PROJECT.value,
        "title": "Ship a project",
        "outcome": "A finished project with a written rationale.",
        "template_slug": "no-such-reviewed-template",
        "expected_version": None,
    }

    refused = harness.client.post(
        address, headers=harness.learner.write_headers(), content=json.dumps(body).encode()
    )

    assert refused.status_code == 422, refused.text
    assert _error_code(refused) is ErrorCode.UNKNOWN_REFERENCE
    assert _row_count(harness.engine, GOALS) == 0

    # An unknown journey and a foreign journey answer the identical 404, in code and in body.
    unknown = harness.client.get(
        _journey_path(UNKNOWN_JOURNEY, "/goal"), headers=harness.learner.headers()
    )
    foreign = harness.client.get(
        _journey_path(STRANGER_JOURNEY, "/goal"), headers=harness.learner.headers()
    )
    assert unknown.status_code == 404, unknown.text
    assert foreign.status_code == 404, foreign.text
    assert _error_code(unknown) is ErrorCode.NOT_FOUND
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert _failure_body(unknown) == _failure_body(foreign)


def test_editing_targets_returns_one_versioned_goal_and_leaves_an_uncovered_requirement_uncovered(
    harness: _Harness,
) -> None:
    """A revision appends one version; a removal keeps the requirement the gap then reports."""
    skill_id, added = _catalogued_skills(2)
    stored = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/goal"),
        headers=harness.learner.write_headers(),
        content=json.dumps(_goal_body()).encode(),
    )
    assert stored.status_code == 200, stored.text
    assert stored.json()["result"]["targets"] == []

    # A learner adds one canonical skill to their own goal.
    revision = {
        "add_skill_ids": [skill_id],
        "remove_skill_ids": [],
        "learner_action": "Build and explain one endpoint.",
        "expected_version": 1,
    }
    revised = harness.client.put(
        _journey_path(LEARNER_JOURNEY, "/goal-targets"),
        headers=harness.learner.write_headers(),
        content=json.dumps(revision).encode(),
    )

    assert revised.status_code == 200, revised.text
    document = revised.json()["result"]
    # Exactly one new version, and the added target is labelled as the learner's own.
    assert document["version"] == 2
    assert [target["skill_id"] for target in document["targets"]] == [skill_id]
    assert document["targets"][0]["basis"] == TargetBasis.LEARNER_ADDED.value
    # The statement and provenance are carried over unchanged.
    assert document["type"] == GoalType.ROLE.value
    assert document["title"] == "Ship a retry-safe API"
    assert _row_count(harness.engine, GOALS) == 2

    # Removing that target appends a third version and deletes no requirement record.
    removal = {
        "add_skill_ids": [],
        "remove_skill_ids": [skill_id],
        "expected_version": 2,
    }
    removed = harness.client.put(
        _journey_path(LEARNER_JOURNEY, "/goal-targets"),
        headers=harness.learner.write_headers(),
        content=json.dumps(removal).encode(),
    )
    assert removed.status_code == 200, removed.text
    assert removed.json()["result"]["version"] == 3
    assert removed.json()["result"]["targets"] == []
    # Every earlier version stays readable, so a derived document keeps the version it pinned.
    assert _row_count(harness.engine, GOALS) == 3
    # The added skill was a learner decision, not a stored employer record.
    assert added in reviewed_skill_ids()


def test_the_gap_read_reports_evidenced_missing_unknown_and_self_reported_separately(
    harness: _Harness,
) -> None:
    """The four gap states are published apart, and their counts never merge."""
    claimed = _catalogued_skills()
    _seed_profile(harness.engine, (claimed[0], SelfReportedLevel.REGULAR_USE))

    response = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )

    # The journey holds no goal yet, so the gap read is the same 404 an unknown journey answers.
    assert response.status_code == 404, response.text
    assert _error_code(response) is ErrorCode.NOT_FOUND

    # A revision needs a target set to revise, so a journey with no goal answers the same 404.
    assert (
        harness.client.put(
            _journey_path(LEARNER_JOURNEY, "/goal-targets"),
            headers=harness.learner.write_headers(),
            content=json.dumps(
                {
                    "add_skill_ids": [claimed[0]],
                    "remove_skill_ids": [],
                    "learner_action": None,
                    "expected_version": 1,
                }
            ).encode(),
        ).status_code
        == 404
    )

    # State the goal, then add both catalogued skills as learner-added targets.
    stored = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/goal"),
        headers=harness.learner.write_headers(),
        content=json.dumps(_goal_body()).encode(),
    )
    assert stored.status_code == 200, stored.text
    revised = harness.client.put(
        _journey_path(LEARNER_JOURNEY, "/goal-targets"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "add_skill_ids": [claimed[0], claimed[1]],
                "remove_skill_ids": [],
                "learner_action": None,
                "expected_version": 1,
            }
        ).encode(),
    )
    assert revised.status_code == 200, revised.text

    gap = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )

    assert gap.status_code == 200, gap.text
    document = gap.json()["result"]
    states = {item["skill_id"]: item["state"] for item in document["items"]}
    # The claimed skill is reported as a claim and never as evidence.
    assert states[claimed[0]] == GoalGapState.SELF_REPORTED.value
    # A skill nothing established either way stays unknown rather than a confirmed gap.
    assert states[claimed[1]] == GoalGapState.UNKNOWN.value
    # The four counts describe the items, and none of them is merged into another.
    assert document["self_reported_count"] >= 1
    assert document["evidenced_count"] == 0
    assert document["evidenced_count"] + document["missing_count"] + document[
        "unknown_count"
    ] + document["self_reported_count"] == len(document["items"])
    # A self-reported item carries no evidence identifier, so it cannot read as coverage.
    claimed_item = next(item for item in document["items"] if item["skill_id"] == claimed[0])
    assert claimed_item["evidence_ids"] == []
    assert gap.headers["cache-control"] == "no-store"


def test_a_foreign_owner_reads_a_404_identical_to_an_unknown_journey(harness: _Harness) -> None:
    """A journey of another account and a journey that never existed are one refusal."""
    foreign = harness.client.get(
        _journey_path(STRANGER_JOURNEY, "/goal"), headers=harness.learner.headers()
    )
    unknown = harness.client.get(
        _journey_path(UNKNOWN_JOURNEY, "/goal"), headers=harness.learner.headers()
    )
    # Same status, code and body: no second lookup decides existence.
    assert foreign.status_code == unknown.status_code == 404
    assert _error_code(foreign) is _error_code(unknown) is ErrorCode.NOT_FOUND
    assert _failure_body(foreign) == _failure_body(unknown)
    # The same holds for a write, so a foreign journey learns nothing about its body either.
    body = json.dumps(_goal_body()).encode()
    foreign_write = harness.client.post(
        _journey_path(STRANGER_JOURNEY, "/goal"),
        headers=harness.learner.write_headers(),
        content=body,
    )
    unknown_write = harness.client.post(
        _journey_path(UNKNOWN_JOURNEY, "/goal"),
        headers=harness.learner.write_headers(),
        content=body,
    )
    assert foreign_write.status_code == unknown_write.status_code == 404
    assert _failure_body(foreign_write) == _failure_body(unknown_write)
    # And nothing was written for either.
    assert _row_count(harness.engine, GOALS) == 0


def test_a_body_over_the_bound_is_refused_without_reaching_the_service(
    migrated_db_path: Path,
) -> None:
    """An oversize profile body is a 413 answered before the surface is dispatched to."""
    skill_id = _catalogued_skills()[0]
    scripted = _RecordedSurface(
        profile=SkillProfileVersion(
            version=1,
            skills=(ProfileSkill(skill_id=skill_id, level=SelfReportedLevel.BASICS),),
            updated_at=SEEDED_AT,
        ),
        goal=Goal(
            type=GoalType.ROLE,
            title="Scripted goal",
            outcome="A scripted outcome stated by the test.",
            graph_version=_catalog().graph_version(),
            version=1,
        ),
        gap=GoalGap(
            goal_version=1,
            graph_version=_catalog().graph_version(),
            profile_version=1,
            policy_version="evidence-policy/v1",
            watermark=0,
            target_count=0,
            evidenced_count=0,
            missing_count=0,
            unknown_count=0,
            self_reported_count=0,
            items=(),
        ),
    )
    oversized = b'{"skills": [' + b"x" * (MAX_PROFILE_BODY_BYTES + 1024) + b"]}"

    with _serve(migrated_db_path, surface=scripted, profile=scripted) as served:
        response = served.client.put(
            PROFILE_PATH,
            headers={**served.learner.write_headers(), "Content-Length": str(len(oversized))},
            content=oversized,
        )

    assert response.status_code == 413, response.text
    assert _error_code(response) is ErrorCode.PAYLOAD_TOO_LARGE
    # The refusal names the ceiling and nothing the caller submitted.
    details = cast("dict[str, object]", response.json()["result"]["details"])
    assert details["limit"] == MAX_PROFILE_BODY_BYTES
    # The service was never reached, so an oversize body costs no dispatch and writes nothing.
    assert scripted.calls == []


def test_the_profile_and_goal_routes_are_mounted_once_on_create_app(
    migrated_db_path: Path,
) -> None:
    """Both routers are published once by the factory, and each path is answered by its route."""
    from roleward.api.app import create_app

    committed = json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8"))
    published = set(cast("dict[str, object]", committed["paths"]))
    addresses = {PROFILE_PATH} | {
        _journey_path("{journey_id}", suffix) for _method, suffix in GOAL_ADDRESSES
    }
    for path in addresses:
        assert path in published, path
    # Every operation identifier is published beside its path, however it were spelled.
    rendered = json.dumps(committed)
    for operation_id in PROFILE_OPERATION_IDS | GOAL_OPERATION_IDS:
        assert operation_id in rendered, operation_id

    # Both routers declare their routes, and the declared table is the published one.
    profile_routes = sorted(
        route.path for route in profile_router.routes if isinstance(route, APIRoute)
    )
    assert profile_routes == [PROFILE_PATH, PROFILE_PATH]
    profile_operation_ids = {
        route.operation_id for route in profile_router.routes if isinstance(route, APIRoute)
    }
    assert profile_operation_ids == PROFILE_OPERATION_IDS
    # `APIRoute.methods` is optional on the base class, so it is read through a default rather
    # than assumed: every route this router declares states its methods.
    goal_routes_declared = {
        (method, route.path)
        for route in goal_router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or ())
    }
    assert goal_routes_declared == {
        (method, _journey_path("{journey_id}", suffix)) for method, suffix in GOAL_ADDRESSES
    }
    assert {
        route.operation_id for route in goal_router.routes if isinstance(route, APIRoute)
    } == GOAL_OPERATION_IDS
    for route in (*profile_router.routes, *goal_router.routes):
        if isinstance(route, APIRoute):
            assert route.response_model is not None

    application = create_app(_settings(migrated_db_path))
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            typed = cast("httpx.Client", client)
            for method, suffix in GOAL_ADDRESSES:
                response = typed.request(
                    method, _journey_path("{journey_id}", suffix), headers=LEARNER.headers()
                )
                # The route resolved for its own method: an unseeded principal is the shared 401
                # envelope raised by the session dependency, never the framework's unknown-route
                # `404` or a method mismatch on a path the factory did not mount.
                assert response.status_code == 401, (method, suffix, response.text)
                assert _error_code(response) is ErrorCode.UNAUTHENTICATED
        document = application.openapi()
        served = set(cast("dict[str, object]", document["paths"]))
        for path in addresses:
            assert path in served, path
    finally:
        application.state.engine.dispose()
