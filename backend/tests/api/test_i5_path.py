"""I5.10 acceptance tests for the unmounted path, progress-fold and path-change routes.

Three route groups are proven against the real composed surfaces on a minimal authenticated
application, and all three are published:

* **The path read answers the derived document.** `GET .../path` returns the deterministic path with
  its ordered steps, its pins and its content hash, and the derivation reads the gap the learner
  reviewed rather than re-deciding coverage.
* **The progress read publishes the fold and no skill metric.** This is the boundary the card
  reaches today: the US-14 metrics document is I5.08's and is not merged on this branch, so
  `GET .../path/progress` answers `progress_check` and nothing else. Two tests prove the substitute
  claim the coordinator authorised — the result's key set is exactly the fold, and a `done` step is
  never reported as a skill state or a skill identifier — and one proves a step state and a skill
  state stay separate for the same skill.
* **The change pair is a preview and an approval.** `preview-change` returns the diff and writes
  nothing; `apply-change` needs the CSRF token and the expected path version, returns the new
  version, and a stale approval is `409` with the active path untouched.
* **A frame the contract refuses is `422` with the rejected field named.** An unknown member, a
  non-positive version and a preview whose path version disagrees with the approval's are each
  refused before any write.
* **The two path routers are mounted.** The paths are present in `create_app` and in the committed
  `openapi.json`, so the published contract is the one these routes answer.

The engine is real: the migrated SQLite file copied from `tests/conftest.py`, the real goal, gap and
path adapters and the real services composed through `EngineComposition`'s `i5_handlers` seam and
driven through the facade. The path is derived from a stored goal and profile, so a preview can only
describe a path the derivation publishes. One test states the target's own contract for a threaded
path version — a version the journey does not hold is the same `404` an unknown journey is.

Skill identifiers are read from the committed reviewed catalogue rather than hard-coded, so a seed
or graph revision can only make a positive case fail rather than pass for the wrong reason.
Everything is synthetic and offline; no test opens a socket or calls a provider.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast
from urllib.parse import quote

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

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
    JOURNEYS,
    OWNERS,
    PROJECTIONS,
    SESSIONS,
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
from roleward.api.goal import GOAL_SURFACE_ATTRIBUTE, GoalSurface, PathProgressResult
from roleward.api.middleware import add_http_middleware
from roleward.api.profile import PROFILE_SURFACE_ATTRIBUTE
from roleward.api.routes.goal import MAX_GOAL_BODY_BYTES
from roleward.api.routes.goal import router as goal_router
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode, SkillState
from roleward.engine.contracts.path import (
    PathStep,
    ProgressCheck,
    SkillPathVersion,
    StepKind,
    StepProgress,
    StepState,
    step_key_for,
)
from roleward.engine.contracts.planning import (
    Activity,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import (
    ProfileSkill,
    SelfReportedLevel,
    SkillProfileVersion,
)
from roleward.engine.runtime.goal import GoalService
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.goal_gap import GoalGapService
from roleward.engine.runtime.learning_path import LearningPathService
from roleward.engine.runtime.operation_registry import (
    OperationHandler,
    reviewed_skill_ids,
)
from roleward.engine.runtime.path_change import PathChangeService
from roleward.engine.runtime.path_progress import PathProgressService
from roleward.engine.runtime.progress import (
    ProgressCounts,
    ProgressReport,
    ProgressReportService,
    SkillEvidenceRow,
)
from roleward.engine.runtime.skill_profile import SkillProfileService

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 9, 14, 0, tzinfo=UTC)

#: Expiry of every seeded session, at the end of the representable clock so it cannot rot.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "path-layer-learner@example.test"
STRANGER_EMAIL: Final[str] = "path-layer-outsider@example.test"

#: Owner, session and journey identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-b000-7000-8000-000000000801"
LEARNER_SESSION: Final[str] = "session:0190f3a0-b000-7000-8000-000000000802"
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-b000-7000-8000-000000000803"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-b000-7000-8000-000000000811"
STRANGER_SESSION: Final[str] = "session:0190f3a0-b000-7000-8000-000000000812"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-b000-7000-8000-000000000813"

#: The plan every step's activity is resolved against, and the version the pointer names.
PLAN: Final[str] = "plan:0190f3a0-b000-7000-8000-0000000008e1"

#: The one objective the synthetic plan's activities advance; no step state depends on it.
PLAN_OBJECTIVE: Final[str] = "objective:synthetic-path-layer-endpoint"

#: A journey identifier no seeded row carries, and a path version no stored row holds.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-b000-7000-8000-0000000008ff"
ABSENT_PATH_VERSION: Final[int] = 42

#: Opaque cookie tokens and CSRF tokens; synthetic and never real credentials.
LEARNER_TOKEN: Final[str] = "synthetic-path-layer-learner-token"
STRANGER_TOKEN: Final[str] = "synthetic-path-layer-outsider-token"
LEARNER_CSRF: Final[str] = "synthetic-path-layer-learner-csrf"
STRANGER_CSRF: Final[str] = "synthetic-path-layer-outsider-csrf"

#: The step-key segment one skip address carries, spelled as the path spells a step key.
STEP_KEY_PARAM: Final[str] = "{step_key}"

#: Every path-layer address this card publishes, with the method that serves it.
PATH_ADDRESSES: Final[tuple[tuple[str, str], ...]] = (
    ("GET", "/path"),
    ("GET", "/path/progress"),
    ("POST", "/path/preview-change"),
    ("POST", "/path/apply-change"),
    ("POST", f"/path/steps/{STEP_KEY_PARAM}/skip"),
    ("GET", "/goal-gap"),
)

#: The operation identifiers the goal router declares, so no invented one can ride along.
PATH_OPERATION_IDS: Final[frozenset[str]] = frozenset(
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

#: The exact member set of the progress result document, excluding the contract's own
#: `schema_version` that every `StrictModel` carries.
#:
#: Both members are the engine's contracts, published unchanged: the step fold and the US-14 report.
#: They stay separate members rather than one flattened document, so no member holds a step state
#: and a skill state together.
PROGRESS_RESULT_FIELDS: Final[frozenset[str]] = frozenset({"progress_check", "progress_report"})

#: Members the US-14 report carries, so its three metric groups are asserted rather than sampled.
PROGRESS_REPORT_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "watermark",
        "plan_version",
        "path_version",
        "counts",
        "learned_minutes",
        "planned_minutes",
        "skills",
        "demonstrated",
        "needs_review",
        "not_assessed",
    }
)

#: Members the fold itself carries, so its shape is asserted rather than sampled.
PROGRESS_CHECK_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "path_version",
        "goal_version",
        "watermark",
        "steps",
        "next_step",
        "reason",
    }
)

#: Members that belong to the US-14 report and never to the step fold. Their presence on the fold
#: would mean the two documents had been flattened, which is exactly what makes a step state
#: readable as a skill state (D-29).
REPORT_ONLY_FIELDS: Final[frozenset[str]] = frozenset(
    {"skills", "state", "evidence_ids", "learned_minutes", "planned_minutes", "demonstrated"}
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
            csrf: Whether to include the session's CSRF header.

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
        return {**self.headers(csrf=csrf), "Content-Type": "application/json"}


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


class _FixedClock:
    """Instant source that always returns one scripted instant."""

    def __init__(self, instant: datetime = SEEDED_AT) -> None:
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


def _journey_path(journey_id: str, suffix: str) -> str:
    """Build one journey-scoped path-layer address.

    Args:
        journey_id: Journey the path names.
        suffix: Resource segment after the journey, for example `/path/progress`.

    Returns:
        The absolute path, so a test states the address it drives rather than composing it twice.
    """
    return f"/api/v1/journeys/{journey_id}{suffix}"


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
    return load_goal_catalog()


def _catalogued_skills(limit: int = 2) -> tuple[str, ...]:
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


def _composition(engine: Engine) -> EngineComposition:
    """Compose every I5 service this card's routes dispatch, over one engine.

    The handlers register through `EngineComposition`'s own `i5_handlers` seam, so a route reaches
    the engine the way the mounted application will: through the facade, not by calling a service.
    All six are composed together, because a route whose operation is unbound would be a
    `POLICY_REJECTED` and this suite would then prove the wrong thing.

    Args:
        engine: This test's engine.

    Returns:
        The composition whose facade both surfaces dispatch through.
    """
    fixed = _FixedClock()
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


def _build_app(engine: Engine, settings: Settings, *, surface: object) -> FastAPI:
    """Build the minimal authenticated application these tests drive.

    The goal router is included here and nowhere else: `create_app` does not mount it, which is what
    the unmounted proof asserts. The middleware, the error handlers and the throttle are the
    application's own, so a refusal is rendered by the one mapper rather than by FastAPI's default.

    Args:
        engine: Engine over this test's migrated database, so session lookup works.
        settings: Validated settings the throttle and telemetry sink are derived from.
        surface: Goal surface to bind on `app.state` under `GOAL_SURFACE_ATTRIBUTE`.

    Returns:
        The configured application with the goal router included.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, GOAL_SURFACE_ATTRIBUTE, surface)
    # The progress read dispatches a goal operation, so the profile surface is bound too; a route
    # that needed it would otherwise be a start-up defect rather than a proof.
    setattr(application.state, PROFILE_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(goal_router)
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
                title="Synthetic path-layer journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine and the two principals.

    Attributes:
        client: Client whose requests the fixture application answers.
        app: The application the goal router was included in.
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
def _serve(database_path: Path, *, surface: object | None = None) -> Generator[_Harness]:
    """Serve the goal router over `database_path` with the real composed surface.

    Args:
        database_path: Migrated SQLite file the application should use.
        surface: Surface to bind, or `None` for the composed goal surface.

    Yields:
        The harness. The context manager disposes the engine, so Windows releases the file.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    composed = _composition(engine)
    bound = (
        GoalSurface(
            facade=composed.facade,
            # The US-14 read is not a catalogue operation: it reads the same path-progress store
            # I5.07 folds and the journey's stored skill states, so both members come from one
            # store rather than two adapters that could disagree.
            progress=ProgressReportService(
                paths=SqlitePathProgressStore(engine),
                skills=SqliteProjectionStore(engine),
            ),
        )
        if surface is None
        else surface
    )
    application = _build_app(engine, settings, surface=bound)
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
    """Serve the goal router over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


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


def _row_count(engine: Engine, table: sa.Table) -> int:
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


def _stated_goal(harness: _Harness) -> int:
    """State one role goal and add two catalogued targets, so a path can be derived.

    Args:
        harness: The served application.

    Returns:
        The goal version the added targets produced, which a change request pins.

    Raises:
        AssertionError: If either write is refused, because then no path case below is meaningful.
    """
    first, second = _catalogued_skills(2)
    stored = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/goal"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "type": "role",
                "title": "Ship a retry-safe API",
                "outcome": "An API whose repeated request produces exactly one effect.",
                "expected_version": None,
            }
        ).encode(),
    )
    assert stored.status_code == 200, stored.text
    revised = harness.client.put(
        _journey_path(LEARNER_JOURNEY, "/goal-targets"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "add_skill_ids": [first, second],
                "remove_skill_ids": [],
                "learner_action": None,
                "expected_version": 1,
            }
        ).encode(),
    )
    assert revised.status_code == 200, revised.text
    return cast("int", revised.json()["result"]["version"])


def _seed_profile(engine: Engine, skill_id: str) -> SkillProfileVersion:
    """Append profile version 1 claiming one skill, which the gap reports as a claim.

    Args:
        engine: This test's engine.
        skill_id: Canonical skill the learner claims.

    Returns:
        The stored profile version.
    """
    return SqliteSkillProfileStore(engine).append(
        Scope(owner_id=LEARNER_OWNER, journey_id=None),
        SkillProfileVersion(
            version=1,
            skills=(ProfileSkill(skill_id=skill_id, level=SelfReportedLevel.BASICS),),
            updated_at=SEEDED_AT,
        ),
    )


def _store_path(engine: Engine, path: SkillPathVersion) -> SkillPathVersion:
    """File one path version through the adapter, which a route read has already done.

    The path read files the version it derives, so a scenario that reached `/path` first is
    containing a replay: `store_path` finds the same content hash under the same key and returns the
    stored row unchanged. The helper stays because a scenario that needs a path version without
    reading the route still has to file one, and it states the same rule the service follows.

    Args:
        engine: This test's engine.
        path: Derived document to file.

    Returns:
        The stored document, which is the row the read already wrote when it got there first.
    """
    return (
        SqliteSkillPathStore(engine)
        .store_path(
            Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY),
            path,
            watermark=0,
            stored_at=SEEDED_AT,
        )
        .stored.path
    )


# --- The path read ------------------------------------------------------------------------------


def test_the_path_read_answers_the_current_path_and_its_steps(harness: _Harness) -> None:
    """The path read answers the derived document, which it files as the journey's version 1."""
    _seed_profile(harness.engine, _catalogued_skills()[0])
    _stated_goal(harness)
    # The gap has to exist: the path orders the gap the learner reviewed rather than re-deciding
    # coverage, so the read is a 404 until a goal is stated.
    gap = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    assert gap.status_code == 200, gap.text

    response = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    # The document names every pin it was derived from, so a later revision cannot re-aim it.
    assert set(document) == {
        "schema_version",
        "version",
        "goal_version",
        "graph_version",
        "profile_version",
        "policy_version",
        "steps",
        "content_hash",
    }
    assert document["version"] == 1
    assert document["goal_version"] == 2
    assert document["content_hash"] == document["content_hash"].lower()
    steps = cast("list[dict[str, object]]", document["steps"])
    # Every uncovered gap item became at least one step, and none became none.
    assert steps, "the derived path carries at least one step"
    for step in steps:
        assert set(step) == {
            "schema_version",
            "step_key",
            "skill_id",
            "kind",
            "prerequisite_step_keys",
            "objective_ids",
            "activity_id",
            "minutes",
        }
        # A step key names its own skill and kind, and a step carries no skill state.
        assert step["step_key"] == step_key_for(
            cast("str", step["skill_id"]), StepKind(cast("str", step["kind"]))
        )
        assert "state" not in step
        # No plan has run, so no objective, activity or minute budget is invented.
        assert step["objective_ids"] == []
        assert step["activity_id"] is None
        assert step["minutes"] is None
    # The steps are a topological order: every prerequisite appears before the step needing it.
    keys = [cast("str", step["step_key"]) for step in steps]
    for index, step in enumerate(steps):
        for prerequisite in cast("list[str]", step["prerequisite_step_keys"]):
            assert keys.index(prerequisite) < index
    assert response.headers["cache-control"] == "no-store"
    # The read filed the version it derived, so a second read at the same pins answers those bytes
    # and a stored version exists for every later operation that pins one.
    again = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert again.status_code == 200, again.text
    assert again.content == response.content
    stored = SqliteSkillPathStore(harness.engine).current_path(
        Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)
    )
    assert stored is not None
    assert stored.path.version == 1


# --- The progress read: two documents -----------------------------------------------------------


def test_the_progress_read_carries_the_fold_and_the_us14_report_as_separate_members(
    harness: _Harness,
) -> None:
    """The progress result carries the step fold and the US-14 report as two distinct members.

    Both are the engine's contracts published unchanged, and the key set is asserted exactly from
    the router's own model, so a member cannot be added or merged without this test failing.
    """
    _seed_profile(harness.engine, _catalogued_skills()[0])
    _stated_goal(harness)
    harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    derived = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert derived.status_code == 200, derived.text
    assert _store_path(harness.engine, SkillPathVersion.model_validate(derived.json()["result"]))

    response = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path/progress"), headers=harness.learner.headers()
    )

    # A journey whose active plan pointer names no approved version is a 404, identical to an
    # unknown journey: neither read invents a document for a plan nobody approved.
    assert response.status_code == 404, response.text
    assert _error_code(response) is ErrorCode.NOT_FOUND

    # The published shape is the contract itself, so the allowlist cannot drift from it.
    result_fields = frozenset(PathProgressResult.model_fields) - {"schema_version"}
    assert result_fields == PROGRESS_RESULT_FIELDS
    # Each member is its own contract document, published unchanged rather than re-declared.
    assert PathProgressResult.model_fields["progress_check"].annotation is ProgressCheck
    assert PathProgressResult.model_fields["progress_report"].annotation is ProgressReport
    assert frozenset(ProgressCheck.model_fields) == PROGRESS_CHECK_FIELDS
    assert frozenset(ProgressReport.__dataclass_fields__) == PROGRESS_REPORT_FIELDS
    # The two documents overlap only in the pins both must state, and never in a state, evidence or
    # metric member: that is what keeps the step vocabulary and the skill vocabulary apart.
    assert frozenset(ProgressCheck.model_fields) & PROGRESS_REPORT_FIELDS == {
        "path_version",
        "watermark",
    }
    assert PROGRESS_CHECK_FIELDS & REPORT_ONLY_FIELDS == frozenset()


def test_a_step_state_is_never_reported_as_a_skill_state(migrated_db_path: Path) -> None:
    """A `done` step's state appears only in the fold, never in the report's skill rows."""
    skill_id = _catalogued_skills()[0]
    key = step_key_for(skill_id, StepKind.LEARN)
    other = _catalogued_skills(2)[1]
    fold = ProgressCheck(
        path_version=1,
        goal_version=1,
        watermark=0,
        steps=(StepProgress(step_key=key, state=StepState.DONE),),
        next_step=None,
        reason="Every step of this path is done.",
    )
    report = _report(
        skills=(
            SkillEvidenceRow(
                skill_id=other,
                state=SkillState.NOT_ASSESSED,
                evidence_ids=(),
                objective_ids=(),
                watermark=0,
            ),
        )
    )
    stubbed = _StubProgressSurface(fold=fold, report=report)

    with _serve(migrated_db_path, surface=stubbed) as served:
        response = served.client.get(
            _journey_path(LEARNER_JOURNEY, "/path/progress"), headers=served.learner.headers()
        )

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    assert set(document) - {"schema_version"} == PROGRESS_RESULT_FIELDS

    # The fold says the step is done, and it says nothing about the skill the step teaches.
    check = cast("dict[str, object]", document["progress_check"])
    assert check["steps"] == [
        {"schema_version": 1, "step_key": key, "state": StepState.DONE.value, "reason": None}
    ]
    assert set(check) == PROGRESS_CHECK_FIELDS
    # The fold carries no skill row, no evidence and no demonstrated count, so a done step has no
    # member in which to be read as a promoted skill.
    assert PROGRESS_CHECK_FIELDS & REPORT_ONLY_FIELDS == frozenset()

    # The report's skill rows describe stored projections only: the done step's skill is absent,
    # because a completion is not a skill state and no projection was written for it.
    report_document = cast("dict[str, object]", document["progress_report"])
    assert set(report_document) == PROGRESS_REPORT_FIELDS
    rows = cast("list[dict[str, object]]", report_document["skills"])
    assert [row["skill_id"] for row in rows] == [other]
    assert SkillState.NOT_ASSESSED.value == rows[0]["state"]
    # The step's skill appears nowhere in the report, and `demonstrated` is a report count only.
    assert skill_id not in {cast("str", row["skill_id"]) for row in rows}
    assert report_document["demonstrated"] == 0
    assert "demonstrated" not in check
    assert stubbed.calls == ["read_path_progress"]


def test_a_step_state_and_a_skill_state_are_reported_separately_for_the_same_skill(
    migrated_db_path: Path,
) -> None:
    """For one skill, the step fold says `done` while the report row says not assessed."""
    skill_id = _catalogued_skills()[0]
    key = step_key_for(skill_id, StepKind.LEARN)
    fold = ProgressCheck(
        path_version=1,
        goal_version=1,
        watermark=0,
        steps=(StepProgress(step_key=key, state=StepState.DONE),),
        next_step=None,
        reason="Every step of this path is done.",
    )
    report = _report(
        skills=(
            SkillEvidenceRow(
                skill_id=skill_id,
                state=SkillState.NOT_ASSESSED,
                evidence_ids=(),
                objective_ids=(),
                watermark=0,
            ),
        )
    )
    stubbed = _StubProgressSurface(fold=fold, report=report)

    with _serve(migrated_db_path, surface=stubbed) as served:
        progress = served.client.get(
            _journey_path(LEARNER_JOURNEY, "/path/progress"), headers=served.learner.headers()
        )

    assert progress.status_code == 200, progress.text
    document = progress.json()["result"]
    # The step for that skill is done.
    steps = cast("list[dict[str, object]]", document["progress_check"]["steps"])
    assert [step["state"] for step in steps] == [StepState.DONE.value]
    assert steps[0]["step_key"] == key
    # And for the very same skill the report's row says the skill was never assessed: the two
    # vocabularies answer different questions and neither is derived from the other.
    rows = cast("list[dict[str, object]]", document["progress_report"]["skills"])
    assert [row["skill_id"] for row in rows] == [skill_id]
    assert rows[0]["state"] == SkillState.NOT_ASSESSED.value
    # The step state appears only in the fold, and the skill state only in the report.
    assert rows[0]["state"] != steps[0]["state"]
    for member in REPORT_ONLY_FIELDS:
        assert member not in document["progress_check"]


def test_a_threaded_path_version_that_is_not_current_is_404_like_an_unknown_journey(
    harness: _Harness,
) -> None:
    """A pinned path version the journey does not hold answers the identical 404."""
    _seed_profile(harness.engine, _catalogued_skills()[0])
    _stated_goal(harness)
    harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    derived = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert derived.status_code == 200, derived.text
    assert _store_path(harness.engine, SkillPathVersion.model_validate(derived.json()["result"]))

    threaded = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path/progress"),
        headers=harness.learner.headers(),
        params={"path_version": ABSENT_PATH_VERSION},
    )
    unknown_journey = harness.client.get(
        _journey_path(UNKNOWN_JOURNEY, "/path/progress"), headers=harness.learner.headers()
    )
    foreign_journey = harness.client.get(
        _journey_path(STRANGER_JOURNEY, "/path/progress"), headers=harness.learner.headers()
    )

    # A version the journey does not hold, a journey that never existed and another account's
    # journey are one refusal in status, code and body.
    assert threaded.status_code == 404, threaded.text
    assert unknown_journey.status_code == 404, unknown_journey.text
    assert foreign_journey.status_code == 404, foreign_journey.text
    assert _error_code(threaded) is ErrorCode.NOT_FOUND
    assert _failure_body(threaded) == _failure_body(unknown_journey)
    assert _failure_body(foreign_journey) == _failure_body(unknown_journey)


# --- The step skip write ------------------------------------------------------------------------


def _step_skip_address(journey_id: str, step_key: str) -> str:
    """Build one step-skip address, with the step key encoded into its own segment.

    Args:
        journey_id: Journey the path names.
        step_key: Key of the step the skip concerns, exactly as the path spells it.

    Returns:
        The absolute path the write is sent to.
    """
    return _journey_path(journey_id, f"/path/steps/{quote(step_key, safe='')}/skip")


def _validate_step_key(path: SkillPathVersion) -> str:
    """Return the first `validate` step key of one derived path.

    Args:
        path: The derived path document.

    Returns:
        The key of a step whose kind is `validate`, which is the only kind a skip is offered on.

    Raises:
        AssertionError: If the path carries no validation step, because then no skip case below is
            meaningful and the test would pass for the wrong reason.
    """
    keys = [step.step_key for step in path.steps if step.kind is StepKind.VALIDATE]
    assert keys, "the derived path carries at least one validation step"
    return keys[0]


def _scheduled_activity_id(step: PathStep) -> str:
    """Return the activity identifier one path step links, proved present.

    Args:
        step: The derived path step whose activity the synthetic plan schedules.

    Returns:
        The `activity:<uuid7>` identifier the step links.

    Raises:
        AssertionError: If the step links no activity, because the derivation then produced a step
            no plan can schedule and the plan below would silently omit it.
    """
    assert step.activity_id is not None, f"step {step.step_key} links no activity to schedule"
    return step.activity_id


def _store_approved_plan(engine: Engine, path: SkillPathVersion) -> PlanVersion:
    """Store one approved plan version and point the journey at it.

    The fold resolves every step against the journey's active plan, so a skip case needs one: an
    approved plan whose single week schedules each step's activity. Its activities are the ones the
    derived path links, so the fold reports real step states rather than a whole path of blocks.

    Args:
        engine: This test's engine.
        path: The derived path whose steps the plan schedules.

    Returns:
        The stored plan version, whose id and version the journey's pointer now names.
    """
    activities = tuple(
        Activity(
            # The plan schedules exactly the activity the path derived links, so the link is
            # proved present before it is used rather than asserted with a cast.
            id=_scheduled_activity_id(step),
            title=f"Work the {step.kind.value} step of {step.skill_id}",
            activity_type="practice",
            objective_ids=(PLAN_OBJECTIVE,),
            minutes=45,
            deliverable="One written explanation checked against the criterion.",
            rationale="The objective is not demonstrated yet.",
        )
        for step in path.steps
        if step.activity_id is not None
    )
    plan = PlanVersion(
        id=PLAN,
        version=1,
        approval_state=PlanApprovalState.APPROVED,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
        objective_ids=(PLAN_OBJECTIVE,),
        weeks=(PlanWeek(week=1, activities=activities),),
        week_capacity_minutes=(600,),
    )
    scope = Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)
    SqliteRecordStore(engine).put(scope, plan.id, plan, created_at=SEEDED_AT, expected_version=None)
    with write_transaction(engine) as connection:
        connection.execute(
            sa.update(JOURNEYS)
            .where(JOURNEYS.c.journey_id == LEARNER_JOURNEY)
            .values(active_plan_id=plan.id, active_plan_version=1)
        )
    return plan


def _derived_path_with_plan(harness: _Harness) -> SkillPathVersion:
    """Derive one path through the routes, file it, and give it an approved plan.

    Args:
        harness: The served application.

    Returns:
        The stored path whose steps the seeded plan schedules, so a skip has a real fold to answer.
    """
    _seed_profile(harness.engine, _catalogued_skills()[0])
    _stated_goal(harness)
    harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    derived = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert derived.status_code == 200, derived.text
    path = SkillPathVersion.model_validate(derived.json()["result"])
    stored = _store_path(harness.engine, path)
    _store_approved_plan(harness.engine, stored)
    return stored


def test_the_skip_route_requires_a_session_and_csrf(harness: _Harness) -> None:
    """Without a session the write is 401, and without the session's CSRF token it is 403."""
    path = _derived_path_with_plan(harness)
    address = _step_skip_address(LEARNER_JOURNEY, _validate_step_key(path))
    body = json.dumps({"path_version": 1, "reason": "Already validated at work."}).encode()

    anonymous = harness.client.post(
        address,
        headers={"Content-Type": "application/json"},
        content=body,
    )
    without_csrf = harness.client.post(
        address,
        headers=harness.learner.write_headers(csrf=False),
        content=body,
    )

    assert anonymous.status_code == 401, anonymous.text
    assert _error_code(anonymous) is ErrorCode.UNAUTHENTICATED
    assert without_csrf.status_code == 403, without_csrf.text
    assert _error_code(without_csrf) is ErrorCode.ACCESS_DENIED
    # Neither refusal wrote an event, so the session proof is what stands between a caller and the
    # journal rather than a documented but unenforced header.
    assert _row_count(harness.engine, EVENTS) == 0


def test_the_skip_route_returns_the_refreshed_fold(harness: _Harness) -> None:
    """An accepted skip answers the fold that reports the step skipped with its recorded reason."""
    path = _derived_path_with_plan(harness)
    step_key = _validate_step_key(path)
    address = _step_skip_address(LEARNER_JOURNEY, step_key)

    response = harness.client.post(
        address,
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {"path_version": 1, "reason": "  I have already validated this at work.  "}
        ).encode(),
    )

    assert response.status_code == 200, response.text
    document = response.json()["result"]
    # The result is the same `ProgressCheck` the progress read publishes, not a receipt of the
    # write, so a page renders the server's answer instead of patching its own fold.
    assert set(document) == PROGRESS_CHECK_FIELDS
    assert document["path_version"] == 1
    entries = cast("list[dict[str, object]]", document["steps"])
    skipped = [entry for entry in entries if entry["step_key"] == step_key]
    assert len(skipped) == 1
    assert skipped[0]["state"] == StepState.SKIPPED.value
    assert skipped[0]["reason"] == "I have already validated this at work."
    assert response.headers["cache-control"] == "no-store"
    # The read the page makes next agrees: the write committed the event the fold reads, so the
    # two calls report one state rather than the route answering something the journal does not.
    read = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path/progress"), headers=harness.learner.headers()
    )
    assert read.status_code == 200, read.text
    read_fold = cast("dict[str, object]", read.json()["result"]["progress_check"])
    assert read_fold["steps"] == document["steps"]


def test_the_skip_route_refuses_a_foreign_journey_identically(harness: _Harness) -> None:
    """A foreign journey, an unknown journey and an unknown step key are one refusal."""
    path = _derived_path_with_plan(harness)
    step_key = _validate_step_key(path)
    body = json.dumps({"path_version": 1, "reason": "Not applicable to this project."}).encode()

    foreign = harness.client.post(
        _step_skip_address(STRANGER_JOURNEY, step_key),
        headers=LEARNER.write_headers(),
        content=body,
    )
    unknown = harness.client.post(
        _step_skip_address(UNKNOWN_JOURNEY, step_key),
        headers=LEARNER.write_headers(),
        content=body,
    )
    unknown_step = harness.client.post(
        _step_skip_address(
            LEARNER_JOURNEY, step_key_for("skill:not-on-this-path", StepKind.VALIDATE)
        ),
        headers=LEARNER.write_headers(),
        content=body,
    )

    # Another account's journey, a journey that never existed and a step key no path carries are
    # one refusal in status, code and body, so a key cannot be used as an existence oracle.
    for response in (foreign, unknown, unknown_step):
        assert response.status_code == 404, response.text
        assert _error_code(response) is ErrorCode.NOT_FOUND
    assert _failure_body(foreign) == _failure_body(unknown)
    assert _failure_body(unknown_step) == _failure_body(unknown)
    # And the stranger's own journey was untouched: no event reached its journal either.
    assert _row_count(harness.engine, EVENTS) == 0


# --- The change pair ----------------------------------------------------------------------------


def test_previewing_a_change_returns_the_diff_and_writes_nothing(harness: _Harness) -> None:
    """A preview answers the diff and leaves every stored row and the path version untouched."""
    _seed_profile(harness.engine, _catalogued_skills()[0])
    goal_version = _stated_goal(harness)
    harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    derived = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert derived.status_code == 200, derived.text
    path = SkillPathVersion.model_validate(derived.json()["result"])
    assert _store_path(harness.engine, path)
    before = _row_count(harness.engine, PROJECTIONS)

    preview = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/preview-change"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "expected_path_version": 1,
                "goal_version": goal_version,
                "profile_version": 1,
            }
        ).encode(),
    )

    assert preview.status_code == 200, preview.text
    document = preview.json()["result"]
    # The diff is the engine's own vocabulary: four change groups and the links it would touch.
    assert set(document) == {
        "schema_version",
        "expected_path_version",
        "added",
        "removed",
        "reordered",
        "minutes_delta",
        "affected_evidence_ids",
        "affected_rubric_ids",
    }
    assert document["expected_path_version"] == 1
    # The same goal and profile the stored path was derived from produce no change at all.
    assert document["added"] == []
    assert document["removed"] == []
    assert document["reordered"] == []
    assert document["minutes_delta"] is None
    # A preview writes nothing: no projection row was added and the path version did not move.
    assert _row_count(harness.engine, PROJECTIONS) == before
    after = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert after.json()["result"]["version"] == 1


def test_applying_a_change_needs_csrf_and_the_expected_version_and_returns_the_new_version(
    harness: _Harness,
) -> None:
    """The approval needs the CSRF token and a current expectation, and answers the next version."""
    _seed_profile(harness.engine, _catalogued_skills()[0])
    goal_version = _stated_goal(harness)
    harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    derived = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert derived.status_code == 200, derived.text
    path = SkillPathVersion.model_validate(derived.json()["result"])
    assert _store_path(harness.engine, path)

    preview = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/preview-change"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "expected_path_version": 1,
                "goal_version": goal_version,
                "profile_version": 1,
            }
        ).encode(),
    )
    assert preview.status_code == 200, preview.text
    approved = preview.json()["result"]
    body = {
        "preview": approved,
        "expected_path_version": 1,
        "approved": True,
    }

    without_csrf = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/apply-change"),
        headers=harness.learner.write_headers(csrf=False),
        content=json.dumps(body).encode(),
    )
    assert without_csrf.status_code == 403, without_csrf.text
    assert _error_code(without_csrf) is ErrorCode.ACCESS_DENIED

    applied = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/apply-change"),
        headers=harness.learner.write_headers(),
        content=json.dumps(body).encode(),
    )

    assert applied.status_code == 200, applied.text
    document = applied.json()["result"]
    # The stored document is the derivation's own at the approved version's successor.
    assert document["version"] == 2
    assert document["goal_version"] == path.goal_version
    assert document["content_hash"] == path.content_hash
    # The successor is stored beside the version it replaced, so a state recorded against the
    # earlier path stays addressable by version rather than being overwritten.
    store = SqliteSkillPathStore(harness.engine)
    scope = Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)
    successor = store.stored_path(scope, 2)
    replaced = store.stored_path(scope, 1)
    assert successor is not None and replaced is not None
    assert successor.path.version == 2
    assert replaced.path.version == 1
    assert replaced.path.content_hash == path.content_hash


def test_a_stale_preview_is_409_and_the_active_path_is_untouched(harness: _Harness) -> None:
    """An approval whose preview was computed against another path is 409 and writes nothing."""
    _seed_profile(harness.engine, _catalogued_skills()[0])
    goal_version = _stated_goal(harness)
    harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/goal-gap"), headers=harness.learner.headers()
    )
    derived = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert derived.status_code == 200, derived.text
    path = SkillPathVersion.model_validate(derived.json()["result"])
    assert _store_path(harness.engine, path)

    # A preview computed against a path version the journey does not hold is refused as stale, and
    # nothing is written, so the active path stays exactly where it was.
    stale = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/preview-change"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "expected_path_version": ABSENT_PATH_VERSION,
                "goal_version": goal_version,
                "profile_version": 1,
            }
        ).encode(),
    )
    assert stale.status_code == 409, stale.text
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    details = cast("dict[str, object]", stale.json()["result"]["details"])
    # Both versions travel in the allowlisted details.
    assert details["expected_version"] == ABSENT_PATH_VERSION
    assert details["actual_version"] == 1
    current = harness.client.get(
        _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
    )
    assert current.json()["result"]["version"] == 1

    # And an approval naming a path version nobody previewed is refused the same way.
    forged = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/apply-change"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "preview": {
                    "expected_path_version": ABSENT_PATH_VERSION,
                    "added": [],
                    "removed": [],
                    "reordered": [],
                    "minutes_delta": None,
                    "affected_evidence_ids": [],
                    "affected_rubric_ids": [],
                },
                "expected_path_version": ABSENT_PATH_VERSION,
                "approved": True,
            }
        ).encode(),
    )
    assert forged.status_code == 409, forged.text
    assert _error_code(forged) is ErrorCode.STALE_VERSION
    assert _row_count(harness.engine, PROJECTIONS) >= 1
    assert (
        harness.client.get(
            _journey_path(LEARNER_JOURNEY, "/path"), headers=harness.learner.headers()
        ).json()["result"]["version"]
        == 1
    )


def test_a_frame_the_contract_refuses_is_422_with_the_rejected_field(harness: _Harness) -> None:
    """An unknown member, a non-positive version and a disagreeing frame are 422 with the field."""
    address = _journey_path(LEARNER_JOURNEY, "/path/preview-change")
    base = {
        "expected_path_version": 1,
        "goal_version": 1,
        "profile_version": 1,
    }

    # An unknown member is refused as an unknown field, and no submitted value is echoed.
    unknown_member = {**base, "unexpected_member": "synthetic-value-never-published"}
    refused = harness.client.post(
        address,
        headers=harness.learner.write_headers(),
        content=json.dumps(unknown_member).encode(),
    )
    assert refused.status_code == 422, refused.text
    assert _error_code(refused) is ErrorCode.INVALID_DOCUMENT
    assert refused.json()["result"]["details"] == {"field": "unexpected_member"}
    assert "synthetic-value-never-published" not in refused.text

    # A version that is not positive is refused by the model rather than read as version zero.
    non_positive = {**base, "expected_path_version": 0}
    invalid_version = harness.client.post(
        address,
        headers=harness.learner.write_headers(),
        content=json.dumps(non_positive).encode(),
    )
    assert invalid_version.status_code == 422, invalid_version.text
    assert _error_code(invalid_version) is ErrorCode.INVALID_DOCUMENT
    assert invalid_version.json()["result"]["details"] == {"field": "expected_path_version"}

    # An approval whose two version fields disagree is refused before any read of the path.
    disagreeing = harness.client.post(
        _journey_path(LEARNER_JOURNEY, "/path/apply-change"),
        headers=harness.learner.write_headers(),
        content=json.dumps(
            {
                "preview": {
                    "expected_path_version": 1,
                    "added": [],
                    "removed": [],
                    "reordered": [],
                    "minutes_delta": None,
                    "affected_evidence_ids": [],
                    "affected_rubric_ids": [],
                },
                "expected_path_version": 2,
                "approved": True,
            }
        ).encode(),
    )
    assert disagreeing.status_code == 422, disagreeing.text
    # The frame itself is refused before any path is resolved, so the typed code is the body
    # refusal rather than a version conflict, and the two versions are never echoed.
    assert _error_code(disagreeing) is ErrorCode.INVALID_DOCUMENT
    assert str(ABSENT_PATH_VERSION) not in disagreeing.text
    assert _row_count(harness.engine, PROJECTIONS) == 0


def test_an_oversize_change_body_is_refused_without_reaching_the_surface(
    migrated_db_path: Path,
) -> None:
    """A body past the cap is 413 and the surface is never dispatched to."""
    stubbed = _StubProgressSurface(fold=_empty_fold(), report=_report())
    oversized = b'{"note": "' + b"x" * (MAX_GOAL_BODY_BYTES + 1024) + b'"}'

    with _serve(migrated_db_path, surface=stubbed) as served:
        refused = served.client.post(
            _journey_path(LEARNER_JOURNEY, "/path/preview-change"),
            headers={**served.learner.write_headers(), "Content-Length": str(len(oversized))},
            content=oversized,
        )

    assert refused.status_code == 413, refused.text
    assert _error_code(refused) is ErrorCode.PAYLOAD_TOO_LARGE
    # The service was never reached, so an oversize body costs no dispatch and writes nothing.
    assert stubbed.calls == []
    # And the refusal names the ceiling rather than anything the caller submitted.
    details = cast("dict[str, object]", refused.json()["result"]["details"])
    assert details["limit"] == MAX_GOAL_BODY_BYTES


def test_the_path_routes_are_mounted_once_on_create_app(migrated_db_path: Path) -> None:
    """Every path-layer route is published once, and the committed document names each one."""
    from roleward.api.app import create_app

    committed = json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8"))
    published = set(cast("dict[str, object]", committed["paths"]))
    addresses = {_journey_path("{journey_id}", suffix) for _method, suffix in PATH_ADDRESSES}
    for path in addresses:
        assert path in published, path
    rendered = json.dumps(committed)
    for operation_id in PATH_OPERATION_IDS:
        assert operation_id in rendered, operation_id

    # The declared table is the published one. `APIRoute.methods` is optional on the base class, so
    # it is read through a default rather than assumed: every route here states its methods.
    declared = {
        (method, route.path)
        for route in goal_router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or ())
    }
    assert addresses <= {path for _method, path in declared}
    assert {route.operation_id for route in goal_router.routes if isinstance(route, APIRoute)} == (
        PATH_OPERATION_IDS
    )

    application = create_app(_settings(migrated_db_path))
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            typed = cast("httpx.Client", client)
            for suffix in ("/path", "/path/progress"):
                response = typed.get(
                    _journey_path(LEARNER_JOURNEY, suffix), headers=LEARNER.headers()
                )
                # The route resolved: an unseeded session is the shared 401 envelope raised by
                # the session dependency, never the framework's unknown-route answer.
                assert response.status_code == 401, (suffix, response.text)
                assert _error_code(response) is ErrorCode.UNAUTHENTICATED
        document = application.openapi()
        served = set(cast("dict[str, object]", document["paths"]))
        for path in addresses:
            assert path in served, path
    finally:
        application.state.engine.dispose()


# --- Stubs --------------------------------------------------------------------------------------


def _empty_fold() -> ProgressCheck:
    """Build one fold with no step and no next step, used where only the envelope matters.

    Returns:
        A validated `ProgressCheck` at version 1 with an empty step list.
    """
    return ProgressCheck(
        path_version=1,
        goal_version=1,
        watermark=0,
        steps=(),
        next_step=None,
        reason="This path carries no step.",
    )


def _report(*, skills: tuple[SkillEvidenceRow, ...] = ()) -> ProgressReport:
    """Build one scripted US-14 report with no recorded work and the given skill rows.

    Args:
        skills: Skill-evidence rows the report carries, ordered by skill identifier.

    Returns:
        A validated `ProgressReport` whose three metric groups are separate members and whose
        counts describe exactly the rows it was given.
    """
    return ProgressReport(
        watermark=0,
        plan_version=1,
        path_version=1,
        counts=ProgressCounts(
            planned_activities=0,
            completed_activities=0,
            attempts=0,
            accepted_evaluations=0,
        ),
        learned_minutes=0,
        planned_minutes=0,
        skills=skills,
        demonstrated=sum(1 for row in skills if row.state is SkillState.DEMONSTRATED),
        needs_review=sum(1 for row in skills if row.state is SkillState.NEEDS_REVIEW),
        not_assessed=sum(1 for row in skills if row.state is SkillState.NOT_ASSESSED),
    )


@dataclass(slots=True)
class _StubProgressSurface:
    """A surface stand-in that answers the progress read with one scripted fold.

    It exists for the two proofs the real composition cannot make cheaply: that the transport
    publishes the fold exactly and adds no skill metric, and that a `done` step is served without
    any skill member. Every other method refuses, so a test that reached one would fail loudly
    rather than silently pass.

    Attributes:
        fold: The `ProgressCheck` the progress read answers with.
        report: The `ProgressReport` the progress read answers with beside the fold.
        calls: Names of the methods that were invoked, in order.
    """

    fold: ProgressCheck
    report: ProgressReport
    calls: list[str] = field(default_factory=list[str])

    def read_path_progress(
        self, scope: Scope, payload: object
    ) -> tuple[ProgressCheck, ProgressReport]:
        """Record the read and return the two scripted documents.

        Args:
            scope: Journey-scoped authorisation the route bound.
            payload: The version pins; unused because the answer is scripted.

        Returns:
            The scripted fold and report, as the surface's own contract states.
        """
        self.calls.append("read_path_progress")
        return self.fold, self.report

    def __getattr__(self, name: str) -> object:
        """Refuse every method this stub does not implement.

        Args:
            name: Attribute the route asked for.

        Returns:
            Nothing; the lookup always fails.

        Raises:
            AttributeError: Always, so a test that reached another operation fails visibly rather
                than silently answering a scripted document.
        """
        raise AttributeError(f"the stub surface does not implement {name!r}")
