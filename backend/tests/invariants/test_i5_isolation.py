"""Two-actor isolation across the I5 owner-scoped and journey-scoped boundaries (I5.11).

The goal layer added one owner-scoped resource beside seven journey-scoped ones: the skill profile
belongs to its owner and outlives any journey, while the goal and its target revisions, the gap, the
path, the step fold with the US-14 report beside it, and the path-change preview and approval belong
to one journey. The I2-I4 isolation suite proves the older boundaries; this module proves these,
against the real stores and the real handlers, in the shape that suite establishes.

Three principals, one of each kind
----------------------------------
* **Actor A** completes material for every operation. Its profile carries two self-reported skills
  read from the committed reviewed catalogue, and its journey holds a stated goal and one target
  revision (so the goal sits at version 2), the gap derived and filed at that goal, the path derived
  and filed at version 1, and an approved plan the journey's pointer names.
* **Actor B** is the stranger that names A's identifiers. It holds no profile and no journey
  document, so its own reads are genuine absences: that is what makes "a foreign identifier and an
  unknown one are one refusal" a statement about A rather than a coincidence about B.
* **Actor C** owns an account and a journey and holds nothing else. It is the control for the
  owner-scoped read and the scope a store-level probe uses, so no other test's writes can have
  created the key the probe says nothing holds.

The identical-refusal rule these probes read is ADR-004 D-06: a scope miss raises the argument-less
`NOT_FOUND` and the API answers one 404 body, so "does not exist" and "is not yours" are the same
answer. This module is that rule's proof at the eight boundaries the goal layer added.

Three shapes of proof, and no fourth
------------------------------------
1. **The owner-scoped profile.** The profile has no journey in its key and its address carries no
   journey segment, so the proof is that B's read is the same refusal an owner holding no profile
   receives, that B's save appends B's own row and nothing of A's, and that a save asserting A's
   stored version is refused as stale against B's own version. A's stored row and its document are
   compared byte for byte before and after.
2. **The journey-scoped operations.** `get_goal`, `set_goal`, `edit_goal_targets`,
   `derive_goal_gap`, `derive_learning_path`, `get_progress` (with the US-14 read beside it),
   `preview_path_change` and `apply_path_change` are each probed twice for actor B: once naming A's
   journey and once naming a journey nothing holds. The two refusals must be the same response in
   status, code, body bytes and the headers that matter (`cache-control`, and neither `set-cookie`
   nor `location`). All eight refusals must also be the same bytes as each other. A cross-oracle
   probe disagrees about which half of the request is wrong — A's journey with an absent version
   against an unknown journey with A's version — and must answer identically.
3. **The engine and the stores.** Every journey-scoped service and both store shapes are driven
   directly over the same engine and compared the same way, so the transport proof is not the only
   evidence and no layer of the boundary is left to the routes alone.

What a refusal must not do
--------------------------
A refusal is also a write assertion and a disclosure assertion. The row count of every table the
card names — `owners`, `sessions`, `journeys`, `records`, `events`, `projections`,
`skill_profiles`, `goals`, `operation_runs` and `replay_keys` (the `idempotency_keys` table) —
plus the run checkpoint table is identical before and after every refused call, so no refusal
writes a journal row, a run, a checkpoint, a projection or a replay key. A's own profile, goal, gap,
path and progress read the identical bytes before and after. No refusal body and no structured
`roleward` record may carry A's goal title or outcome, a path step key, a profile skill or level,
its email address, or an identifier the caller did not itself supply; the log assertion reads the
rendered record, not a formatted object.

The profile outlives the journey
--------------------------------
The last test proves the scope difference rather than asserting it: A's journey is deleted through
the real deletion adapter, every journey-scoped read of A's then answers the same `NOT_FOUND` an
unknown journey answers, and A's profile still reads its version — while B still cannot read it and
B's rows are byte-identical. The deletion card owns the write; this module asserts the isolation.

Offline and deterministic
-------------------------
The database is a copy of the session's migrated template, no operation here calls a model,
telemetry is off and the network guard stays in force. The seed uses the real services for the goal,
the gap and the path rather than the route writes that are themselves under test, so a probe never
depends on the behaviour it proves.
"""

from __future__ import annotations

import json
import logging
import shutil
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Literal, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.deletion import SqliteJourneyDeletionStore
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
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
    SESSIONS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.composition import EngineComposition
from roleward.api.errors import register_error_handlers
from roleward.api.goal import GOAL_SURFACE_ATTRIBUTE, GoalSurface
from roleward.api.middleware import REQUEST_ID_HEADER, add_http_middleware
from roleward.api.profile import PROFILE_SURFACE_ATTRIBUTE, ProfileSurface
from roleward.api.routes.goal import router as goal_router
from roleward.api.routes.profile import router as profile_router
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.goal import GoalType
from roleward.engine.contracts.path import PathChangePreview, PathChangeRequest, SkillPathVersion
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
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
from roleward.engine.ports.store import canonical_json_bytes
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.goal import GoalService
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.goal_gap import GoalGapService, gap_key
from roleward.engine.runtime.learning_path import LearningPathService
from roleward.engine.runtime.operation_registry import (
    ApplyPathChangePayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
    EditGoalTargetsPayload,
    GetProgressPayload,
    OperationHandler,
    SetGoalPayload,
)
from roleward.engine.runtime.path_change import PathChangeService
from roleward.engine.runtime.path_progress import PathProgressService
from roleward.engine.runtime.progress import ProgressReportService
from roleward.engine.runtime.skill_profile import SkillProfileService

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)

#: Expiry of every seeded session, at the end of the representable clock so it cannot rot.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Correlation identifier both halves of a comparison present, so no correlation value can differ
#: for a reason the boundary under test did not cause.
PROBE_REQUEST_ID: Final[str] = "i5-isolation-scope-probe"

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
ACTOR_A_EMAIL: Final[str] = "i5-isolation-a@example.test"
ACTOR_B_EMAIL: Final[str] = "i5-isolation-b@example.test"

#: A third owner that never saves a profile, whose read the profile boundary is compared against.
ACTOR_C_EMAIL: Final[str] = "i5-isolation-c@example.test"

#: Actor A's owner, session and journey, and actor B's. Identifiers nothing holds use `ff` endings.
A_OWNER: Final[str] = "owner:0190f3a0-d000-7000-8000-000000000a01"
A_SESSION: Final[str] = "session:0190f3a0-d000-7000-8000-000000000a02"
A_JOURNEY: Final[str] = "journey:0190f3a0-d000-7000-8000-000000000a03"
B_OWNER: Final[str] = "owner:0190f3a0-d000-7000-8000-000000000b01"
B_SESSION: Final[str] = "session:0190f3a0-d000-7000-8000-000000000b02"
B_JOURNEY: Final[str] = "journey:0190f3a0-d000-7000-8000-000000000b03"
C_OWNER: Final[str] = "owner:0190f3a0-d000-7000-8000-000000000c01"
C_SESSION: Final[str] = "session:0190f3a0-d000-7000-8000-000000000c02"
C_JOURNEY: Final[str] = "journey:0190f3a0-d000-7000-8000-000000000c03"

#: Well-formed identifiers nothing holds. Two of them, so a comparison never depends on one value.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-d000-7000-8000-000000000ff1"
UNKNOWN_JOURNEY_OTHER: Final[str] = "journey:0190f3a0-d000-7000-8000-000000000ff2"

#: Opaque session tokens and CSRF tokens; synthetic and never real credentials.
A_TOKEN: Final[str] = "synthetic-i5-isolation-a-token"
B_TOKEN: Final[str] = "synthetic-i5-isolation-b-token"
C_TOKEN: Final[str] = "synthetic-i5-isolation-c-token"
A_CSRF: Final[str] = "synthetic-i5-isolation-a-csrf"
B_CSRF: Final[str] = "synthetic-i5-isolation-b-csrf"
C_CSRF: Final[str] = "synthetic-i5-isolation-c-csrf"

#: The two skills A's own material names, both read from the reviewed catalogue at collection.
A_SKILL_SELF_REPORTED: Final[tuple[str, ...]] = (
    "skill:api-idempotency",
    "skill:structured-logging",
)

#: Skills A claims in its profile, each with the closed level below.
A_PROFILE_LEVEL: Final[SelfReportedLevel] = SelfReportedLevel.REGULAR_USE
A_SECOND_PROFILE_LEVEL: Final[SelfReportedLevel] = SelfReportedLevel.BASICS

#: B's own profile, which claims one skill at one level so B's read has a document of its own.
B_SKILL: Final[str] = "skill:csharp"

#: A's goal carries the first skill as its single target, so the gap, path and fold reach a step.
A_GOAL_TITLE: Final[str] = "Ship a retry-safe payments endpoint"
A_GOAL_OUTCOME: Final[str] = "An endpoint whose repeated request produces exactly one effect."

#: A's plan, objective and activity, which the goal, the path and the fold address.
A_PLAN: Final[str] = "plan:0190f3a0-d000-7000-8000-000000000a10"
A_OBJECTIVE: Final[str] = "objective:i5-isolation-idempotent-write-path"
A_ACTIVITY: Final[str] = "activity:0190f3a0-d000-7000-8000-000000000a11"

#: The activity title the seeded plan schedules; private preparation text like the goal's own.
A_ACTIVITY_TITLE: Final[str] = "Design the idempotent write path"

#: A's goal version as the seed leaves it: one stated version, then one target revision.
A_GOAL_VERSION: Final[int] = 2


#: The profile address, the one published resource that carries no journey segment.
PROFILE_ADDRESS: Final[str] = "/api/v1/skill-profile"

#: Every journey-scoped suffix the goal router declares, so the numbering in this module is stated
#: once: the goal and its revisions, the gap, the path, the fold and the change pair.
GOAL_SUFFIXES: Final[tuple[str, ...]] = (
    "/goal",
    "/goal-targets",
    "/goal-gap",
    "/path",
    "/path/progress",
    "/path/preview-change",
    "/path/apply-change",
)

#: A version number the closed `RecordVersion` grammar accepts and no row anywhere carries, so a
#: pin cannot be used as an existence oracle.
ABSENT_VERSION: Final[int] = 42

#: A page key no `goal_gap` row can hold: the digest of a document nothing was derived from.
ABSENT_GAP_KEY: Final[str] = "0" * 64

#: The closed failure code every scope miss produces through the one central mapping.
NOT_FOUND: Final[str] = "NOT_FOUND"

#: Status a scope miss answers with, and the code a success would never carry.
NOT_FOUND_STATUS: Final[int] = 404

#: Headers two compared refusals must agree on beyond the ones the framework always sets, and the
#: two a refusal must never carry at all.
MATTERING_HEADERS: Final[tuple[str, ...]] = ("cache-control", "content-type", "content-length")
FORBIDDEN_HEADERS: Final[tuple[str, ...]] = ("set-cookie", "location")

#: Row counts the card names, in the order it names them, plus the two families the review added:
#: the replay guard and the run checkpoint table, because a refused write that minted a run would
#: otherwise be invisible.
COUNTED_TABLES: Final[tuple[Table, ...]] = (
    OWNERS,
    SESSIONS,
    JOURNEYS,
    RECORDS,
    EVENTS,
    PROJECTIONS,
    SKILL_PROFILES,
    GOALS,
    OPERATION_RUNS,
    OPERATION_RUN_CHECKPOINTS,
    IDEMPOTENCY_KEYS,
)

#: Standard `LogRecord` attributes; every other attribute is a structured field the record carries.
LOG_RECORD_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "name",
        "msg",
        "args",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "exc_info",
        "exc_text",
        "stack_info",
        "lineno",
        "funcName",
        "created",
        "msecs",
        "relativeCreated",
        "thread",
        "threadName",
        "processName",
        "process",
        "taskName",
        "message",
        "asctime",
    }
)

#: A's self-reported level values. A refusal or a record that carried one would disclose what A
#: claims about itself, so both spellings of A's two claims are asserted absent.
A_LEVEL_TEXTS: Final[tuple[str, ...]] = (
    A_PROFILE_LEVEL.value,
    A_SECOND_PROFILE_LEVEL.value,
)


class RecordingHandler(logging.Handler):
    """Capture every structured `roleward` record written while this module's harness is alive.

    The audit logger turns propagation off when it installs a handler of its own, so this handler is
    attached both to the root logger and to the audit logger; a record that reaches both is stored
    once, by identity.

    Attributes:
        records: Captured records in emission order, without duplicates.
    """

    def __init__(self) -> None:
        """Build a capture handler that admits `INFO` and above."""
        super().__init__(level=logging.INFO)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        """Store one `roleward` record once.

        Args:
            record: Record the logging framework is delivering.
        """
        if not record.name.startswith("roleward"):
            return
        if any(existing is record for existing in self.records):
            return
        self.records.append(record)


@dataclass(frozen=True, slots=True)
class Account:
    """One synthetic principal and the journey its own seed created.

    Attributes:
        label: Short label used in assertion messages.
        email: Synthetic `example.test` address, asserted absent from every refusal and record.
        owner_id: Principal the session was issued for.
        session_id: Session row identifier.
        token: Raw session cookie value, replayed explicitly so every actor shares one client.
        csrf: Token the actor's unsafe requests must echo.
        journey: Journey the seed created, or the identifier the actor owns.
    """

    label: str
    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self) -> dict[str, str]:
        """Build the headers of one safe request this principal presents.

        Returns:
            The `Cookie` header, so the row is the authorisation rather than any query value.
        """
        return {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}

    def write_headers(self) -> dict[str, str]:
        """Build the headers of one JSON write this principal presents.

        Returns:
            The cookie, the session's `X-CSRF-Token` and the declared JSON media type.
        """
        return {
            **self.headers(),
            CSRF_HEADER_NAME: self.csrf,
            "Content-Type": "application/json",
        }


ACTOR_A: Final[Account] = Account(
    label="A",
    email=ACTOR_A_EMAIL,
    owner_id=A_OWNER,
    session_id=A_SESSION,
    token=A_TOKEN,
    csrf=A_CSRF,
    journey=A_JOURNEY,
)
ACTOR_B: Final[Account] = Account(
    label="B",
    email=ACTOR_B_EMAIL,
    owner_id=B_OWNER,
    session_id=B_SESSION,
    token=B_TOKEN,
    csrf=B_CSRF,
    journey=B_JOURNEY,
)
ACTOR_C: Final[Account] = Account(
    label="C",
    email=ACTOR_C_EMAIL,
    owner_id=C_OWNER,
    session_id=C_SESSION,
    token=C_TOKEN,
    csrf=C_CSRF,
    journey=C_JOURNEY,
)


@dataclass(frozen=True, slots=True)
class Material:
    """Actor A's complete I5 material, read back from the stores and the surfaces.

    Attributes:
        profile_version: Version A's profile is stored at, which every foreign save must leave.
        profile_skills: Skill identifiers A's profile claims, in canonical order.
        goal_version: Version A's goal is stored at after the stated and revised versions.
        path_version: Version A's derived path is filed at.
        path_steps: Step keys A's path carries, in the derived order.
        gap_watermark: Journal head the stored gap states.
        plan_version: Version of the approved plan the journey's pointer names.
        fold_watermark: Journal head the step fold states.
        report_watermark: Journal head the US-14 report states.
        preview: The frozen preview a change application carries whole.
        preview_request: The change request the preview answers, so B can send the same shape.
    """

    profile_version: int
    profile_skills: tuple[str, ...]
    goal_version: int
    path_version: int
    path_steps: tuple[str, ...]
    gap_watermark: int
    plan_version: int
    fold_watermark: int
    report_watermark: int
    preview: Mapping[str, object]
    preview_request: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class Harness:
    """The served application, its engine, the three principals and A's material.

    Attributes:
        client: Client whose requests the fixture application answers.
        app: The application both routers were included in.
        engine: Engine over this module's migrated database.
        composition: The one composition both surfaces dispatch through.
        goal: The goal surface the goal router dispatches through.
        profile: The profile surface the profile router dispatches through.
        a: Actor A, whose material every foreign probe addresses.
        b: Actor B, the stranger.
        c: Actor C, the owner that never saved a profile.
        material: A's material, read back after the seed.
    """

    client: httpx.Client
    app: FastAPI
    engine: Engine
    composition: EngineComposition
    goal: GoalSurface
    profile: ProfileSurface
    a: Account
    b: Account
    c: Account
    material: Material


@dataclass(frozen=True, slots=True)
class Probe:
    """One comparison between a foreign request and an unknown-identifier request.

    Attributes:
        name: Short case name used in assertion messages.
        boundary: One sentence naming the published boundary this probe covers.
        foreign: Sends B's request naming an identifier A owns.
        unknown: Sends B's request naming a well-formed identifier nothing holds.
        code: Closed error code both responses must carry.
        details: Details mapping both responses must carry.
        retryable: Whether the closed code tells the caller that repeating the request can help. A
            scope miss is not retryable; a stale expectation is, because reloading the document and
            resubmitting is exactly the intended recovery.
        supplied: Identifiers the caller itself named, so a request log that echoes its own target
            is not counted as a disclosure.
    """

    name: str
    boundary: str
    foreign: Callable[[], httpx.Response]
    unknown: Callable[[], httpx.Response]
    code: str
    details: Mapping[str, object]
    retryable: bool
    supplied: frozenset[str]


@dataclass(slots=True)
class Evidence:
    """The evidence the probes collect, so one test can assert across all of them.

    Attributes:
        refusals: `(case, response bytes)` pairs, one per proved refusal.
        probe_names: Every case name proved, in execution order.
        journey_refusals: The bytes of each journey-scoped refusal, so one test can state that all
            of them are the same refusal rather than eight similar ones.
        counts_before: Row counts of every counted family before the probes began.
        counts_after: The same counts after the last probe, so a refusal that wrote a row shows up
            even if the per-probe comparison were weakened.
    """

    refusals: list[tuple[str, bytes]] = field(default_factory=list[tuple[str, bytes]])
    probe_names: list[str] = field(default_factory=list[str])
    journey_refusals: list[bytes] = field(default_factory=list[bytes])
    counts_before: dict[str, int] = field(default_factory=dict[str, int])
    counts_after: dict[str, int] = field(default_factory=dict[str, int])


# --- Settings, composition and application --------------------------------------------------------


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point one application at the test database.

    Args:
        database_path: Migrated SQLite file this module's application serves.

    Returns:
        Validated settings with telemetry off, so the run leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its pinned stub does not declare it.
    return Settings(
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


class _FixedClock:
    """Instant source that always returns one scripted instant."""

    def __init__(self, instant: datetime = SEEDED_AT) -> None:
        """Bind the one instant every stamped row records.

        Args:
            instant: Timezone-aware instant the adapters write on each appended row.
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
        return f"run:0190f3a0-d000-7000-8000-{self.issued:012x}"


def _catalog() -> GoalCatalog:
    """Load the committed reviewed documents the way the application composes them.

    Returns:
        The composed catalogue over the committed seed, graph and template documents.
    """
    return load_goal_catalog()


def _composition(engine: Engine) -> EngineComposition:
    """Compose every I5 service this card's routes dispatch, over one engine.

    The handlers register through `EngineComposition`'s own `i5_handlers` seam, so both halves of
    every proof reach the engine the way the mounted application will: through the facade. All six
    services are composed together, because a route whose operation is unbound would be a
    `POLICY_REJECTED` and this module would then prove the wrong thing.

    Args:
        engine: This module's engine.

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
            gaps=SqliteGoalGapStore(engine),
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


def _build_app(engine: Engine, settings: Settings, *, surface: object, profile: object) -> FastAPI:
    """Build the minimal authenticated application these tests drive.

    Both routers are included here and nowhere else: `create_app` mounts neither, which the two
    unmounted proofs on the merged cards state. The middleware, the error handlers and the throttle
    are the application's own, so a refusal is rendered by the one mapper rather than by FastAPI's
    default, and the correlation header is pinned by the caller.

    Args:
        engine: Engine over this module's migrated database, so session lookup works.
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


# --- Seeding --------------------------------------------------------------------------------------


def _seed_account(engine: Engine, account: Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This module's engine.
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
                title="Synthetic I5 isolation journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


def _seed_profile(engine: Engine, account: Account, skills: tuple[SkillProfileVersion, ...]) -> int:
    """Append one profile version of the given skills for one owner.

    Args:
        engine: This module's engine.
        account: Owner the profile belongs to. The scope names no journey, which is the point: a
            profile is owner-scoped and outlives any journey the owner has.
        skills: Profile versions to append, in the order they were saved.

    Returns:
        The version the last append left stored.
    """
    store = SqliteSkillProfileStore(engine)
    scope = Scope(owner_id=account.owner_id, journey_id=None)
    stored = 0
    for version in skills:
        stored = store.append(scope, version).version
    return stored


def _profile_version(
    version: int,
    skills: tuple[tuple[str, SelfReportedLevel], ...],
    *,
    corrections: tuple[str, ...] = (),
) -> SkillProfileVersion:
    """Build one immutable profile version carrying the given claims.

    Args:
        version: Version number the document declares.
        skills: Pairs of canonical skill identifier and claimed level; they are sorted, because the
            contract requires the canonical order.
        corrections: The learner's own corrections, as the contract's bounded notes.

    Returns:
        The validated profile version stamped with this module's fixed instant.
    """
    return SkillProfileVersion(
        version=version,
        skills=tuple(
            ProfileSkill(skill_id=skill_id, level=level) for skill_id, level in sorted(skills)
        ),
        corrections=tuple(corrections),
        updated_at=SEEDED_AT,
    )


def _seed_goal(engine: Engine, account: Account) -> int:
    """State one goal and revise its targets, so A's goal sits at version 3.

    The seed goes through the real goal service, so the versions the gap and the path pin are the
    ones the service wrote rather than values this module guessed. It exists because the two route
    writes that would do this are the very boundaries under test: driving them here would make a
    probe depend on the behaviour it is supposed to prove.

    Args:
        engine: This module's engine.
        account: Owner and journey the goal belongs to.

    Returns:
        The version the revised goal is stored at.
    """
    service = GoalService(
        goals=SqliteGoalStore(engine, clock=_FixedClock()),
        catalog=_catalog(),
        records=SqliteRecordStore(engine),
        clock=_FixedClock(),
    )
    scope = Scope(owner_id=account.owner_id, journey_id=account.journey)
    first = service.set(
        scope,
        _set_goal_payload(),
    )
    revised = service.edit_targets(scope, _edit_targets_payload(first.version))
    return revised.version


def _seed_plan(engine: Engine, account: Account) -> int:
    """File one approved plan and point the journey at it, so the fold and report can read.

    Args:
        engine: This module's engine.
        account: Owner and journey the plan belongs to.

    Returns:
        The plan version the journey's active pointer names.
    """
    scope = Scope(owner_id=account.owner_id, journey_id=account.journey)
    records = SqliteRecordStore(engine)
    records.put(
        scope,
        A_OBJECTIVE,
        LearningObjective(
            id=A_OBJECTIVE,
            target_id=A_SKILL_SELF_REPORTED[0],
            observable_action="Build the write path and explain why a repeated request is safe.",
            depth="apply",
            essential=True,
            evidence_criteria=("A duplicate request receives the stored outcome.",),
            version=1,
        ),
        created_at=SEEDED_AT,
        expected_version=None,
    )
    activity = Activity(
        id=A_ACTIVITY,
        title=A_ACTIVITY_TITLE,
        activity_type="project",
        objective_ids=(A_OBJECTIVE,),
        minutes=90,
        deliverable="A written design of the request key, its transaction boundary and its replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )
    records.put(
        scope,
        A_PLAN,
        PlanVersion(
            id=A_PLAN,
            version=1,
            approval_state=PlanApprovalState.APPROVED,
            input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
            objective_ids=(A_OBJECTIVE,),
            weeks=(PlanWeek(week=1, activities=(activity,)),),
            week_capacity_minutes=(600,),
        ),
        created_at=SEEDED_AT,
        expected_version=None,
    )
    with write_transaction(engine) as connection:
        connection.execute(
            JOURNEYS.update()
            .where(JOURNEYS.c.journey_id == account.journey)
            .values(active_plan_id=A_PLAN, active_plan_version=1)
        )
    return 1


def _seed_gap_and_path(engine: Engine, account: Account) -> tuple[SkillPathVersion, int]:
    """Derive and file the gap, then derive and file the path at version 1.

    Args:
        engine: This module's engine.
        account: Owner and journey the documents belong to.

    Returns:
        The stored path document and the journal head the stored gap states.
    """
    fixed = _FixedClock()
    scope = Scope(owner_id=account.owner_id, journey_id=account.journey)
    gap = GoalGapService(
        goals=SqliteGoalStore(engine, clock=fixed),
        catalog=_catalog(),
        profiles=SqliteSkillProfileStore(engine),
        gaps=SqliteGoalGapStore(engine),
        clock=fixed,
    ).derive(scope, _derive_gap_payload())
    derived = LearningPathService(
        goals=SqliteGoalStore(engine, clock=fixed),
        profiles=SqliteSkillProfileStore(engine),
        catalog=_catalog(),
        gaps=SqliteGoalGapStore(engine),
        clock=fixed,
    ).derive(scope, _derive_path_payload())
    stored = SqliteSkillPathStore(engine).store_path(
        scope, derived, watermark=gap.watermark, stored_at=SEEDED_AT
    )
    return stored.stored.path, gap.watermark


# --- Seed payloads --------------------------------------------------------------------------------


def _set_goal_payload() -> SetGoalPayload:
    """Build the goal statement A's seed states.

    Returns:
        The payload the real operation model validates: a role goal naming no job snapshot, so no
        analysed advert is needed and no target is invented from one.
    """
    return SetGoalPayload(
        type=GoalType.ROLE,
        title=A_GOAL_TITLE,
        outcome=A_GOAL_OUTCOME,
        expected_version=None,
    )


def _edit_targets_payload(version: int) -> EditGoalTargetsPayload:
    """Build the target revision A's seed applies to the stated goal.

    Args:
        version: Goal version the revision expects.

    Returns:
        The payload adding the first of A's claimed skills as the learner's own target.
    """
    return EditGoalTargetsPayload(
        add_skill_ids=(A_SKILL_SELF_REPORTED[0],),
        remove_skill_ids=(),
        learner_action="Build and explain one endpoint.",
        expected_version=version,
    )


def _derive_gap_payload() -> DeriveGoalGapPayload:
    """Build the gap derivation A's seed runs at the current versions.

    Returns:
        The payload pinning nothing, so the operation reads the journey's current goal.
    """
    return DeriveGoalGapPayload()


def _derive_path_payload() -> DeriveLearningPathPayload:
    """Build the path derivation A's seed runs at the current pins.

    Returns:
        The payload pinning nothing, so the operation reads the current goal, profile and stored
        gap.
    """
    return DeriveLearningPathPayload()


# --- Material read-back ---------------------------------------------------------------------------


def _material(harness_client: httpx.Client, engine: Engine) -> Material:
    """Read A's material back from the real surfaces and stores.

    Every value here is read rather than guessed: the versions, watermarks, step keys and the
    preview all come from the documents the routes answer, so a change to a derivation shows up as
    a failing assertion here rather than as a probe that compares two refusals of the wrong shape.

    Args:
        harness_client: Client driving the application, used for the preview.
        engine: This module's engine, used for the stored profile and the fold.

    Returns:
        A's material as the documents state it.

    Raises:
        AssertionError: If a seeded read refuses, which would be a harness defect rather than a
            boundary result.
    """
    profile = _get(harness_client, ACTOR_A, PROFILE_ADDRESS)
    assert profile.status_code == 200, profile.text
    profile_document = _result(profile)
    goal = _require_ok(harness_client, ACTOR_A, _journey_address(A_JOURNEY, "/goal"))
    gap = _require_ok(harness_client, ACTOR_A, _journey_address(A_JOURNEY, "/goal-gap"))
    path = _require_ok(harness_client, ACTOR_A, _journey_address(A_JOURNEY, "/path"))
    progress = _require_ok(harness_client, ACTOR_A, _journey_address(A_JOURNEY, "/path/progress"))
    # The preview is read as A, so the frozen document B carries whole is exactly the one A
    # reviewed, computed at the versions the reads above reported.
    request = _change_request(
        expected_path_version=_number(path["version"]),
        goal_version=_number(goal["version"]),
        profile_version=_number(profile_document["version"]),
    )
    preview = _post(
        harness_client,
        ACTOR_A,
        _journey_address(A_JOURNEY, "/path/preview-change"),
        request,
    )
    assert preview.status_code == 200, preview.text
    stored_profile = SqliteSkillProfileStore(engine).current(
        Scope(owner_id=A_OWNER, journey_id=None)
    )
    fold = _object(progress["progress_check"])
    report = _object(progress["progress_report"])
    return Material(
        profile_version=stored_profile.version,
        profile_skills=tuple(skill.skill_id for skill in stored_profile.skills),
        goal_version=_number(goal["version"]),
        path_version=_number(path["version"]),
        path_steps=tuple(_text(_object(step)["step_key"]) for step in _items(path["steps"])),
        gap_watermark=_number(gap["watermark"]),
        plan_version=_number(report["plan_version"]),
        fold_watermark=_number(fold["watermark"]),
        report_watermark=_number(report["watermark"]),
        preview=_result(preview),
        preview_request=request,
    )


def _change_request(
    *, expected_path_version: int, goal_version: int, profile_version: int
) -> dict[str, object]:
    """Build the change request A's preview answers.

    Args:
        expected_path_version: Version of A's stored path the request is looking at.
        goal_version: Version of A's goal the change is aimed at.
        profile_version: Version of A's profile the change is reasoned from.

    Returns:
        The JSON-ready request body, with no availability change and no note. Every value comes
        from a read, so the request cannot pin a version this seed did not produce.
    """
    return {
        "expected_path_version": expected_path_version,
        "goal_version": goal_version,
        "profile_version": profile_version,
    }


# --- Request helpers ------------------------------------------------------------------------------


def _journey_address(journey: str, suffix: str) -> str:
    """Build one journey-scoped address.

    Args:
        journey: Journey the address names.
        suffix: Resource segment after the journey.

    Returns:
        The absolute path the route serves.
    """
    return f"/api/v1/journeys/{journey}{suffix}"


def _get(client: httpx.Client, account: Account, path: str) -> httpx.Response:
    """Send one safe read as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        account: Actor whose session the request presents.
        path: Request path.

    Returns:
        The response.
    """
    return client.get(path, headers={**account.headers(), REQUEST_ID_HEADER: PROBE_REQUEST_ID})


def _post(
    client: httpx.Client, account: Account, path: str, body: Mapping[str, object]
) -> httpx.Response:
    """Send one JSON POST as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        account: Actor whose session the request presents.
        path: Request path.
        body: JSON body mapping; it never names an owner or a journey.

    Returns:
        The response.
    """
    return client.post(
        path,
        content=json.dumps(body, sort_keys=True).encode("utf-8"),
        headers={**account.write_headers(), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
    )


def _put(
    client: httpx.Client, account: Account, path: str, body: Mapping[str, object]
) -> httpx.Response:
    """Send one JSON PUT as one actor, with a pinned correlation identifier.

    Args:
        client: Client driving the application.
        account: Actor whose session the request presents.
        path: Request path.
        body: JSON body mapping; it never names an owner or a journey.

    Returns:
        The response.
    """
    return client.put(
        path,
        content=json.dumps(body, sort_keys=True).encode("utf-8"),
        headers={**account.write_headers(), REQUEST_ID_HEADER: PROBE_REQUEST_ID},
    )


def _write(
    client: httpx.Client,
    account: Account,
    method: Literal["POST", "PUT"],
    path: str,
    body: Mapping[str, object],
) -> httpx.Response:
    """Send one JSON write of either unsafe method as one actor.

    Args:
        client: Client driving the application.
        account: Actor whose session the request presents.
        method: Unsafe HTTP method the route serves.
        path: Request path.
        body: JSON body mapping.

    Returns:
        The response.
    """
    if method == "POST":
        return _post(client, account, path, body)
    return _put(client, account, path, body)


def _require_ok(client: httpx.Client, account: Account, path: str) -> dict[str, object]:
    """Read one document and fail loudly when the owner cannot read it.

    Args:
        client: Client driving the application.
        account: Owner the read is made as.
        path: Request path.

    Returns:
        The `result` document.

    Raises:
        AssertionError: If the read refused. A positive control that fails is a harness defect, so
            it is reported here rather than silently weakening an assertion below.
    """
    response = _get(client, account, path)
    assert response.status_code == 200, (path, response.text)
    return _result(response)


def _result(response: httpx.Response) -> dict[str, object]:
    """Return one response's `result` document.

    Args:
        response: Success response in the shared envelope.

    Returns:
        Its `result` member as a mapping.
    """
    return _object(response.json()["result"])


def _failure(response: httpx.Response) -> dict[str, object]:
    """Return one failure response's `result` document.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        Its `result` member as a mapping.
    """
    return _object(response.json()["result"])


def _object(value: object) -> dict[str, object]:
    """Narrow one decoded JSON value to a mapping.

    Args:
        value: Decoded JSON value.

    Returns:
        The value as a mapping.

    Raises:
        AssertionError: If it is not a mapping, which would make every assertion below vague.
    """
    assert isinstance(value, dict), value
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one decoded JSON value to a list.

    Args:
        value: Decoded JSON value.

    Returns:
        The value as a list.

    Raises:
        AssertionError: If it is not a list.
    """
    assert isinstance(value, list), value
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one decoded JSON value to a string.

    Args:
        value: Decoded JSON value.

    Returns:
        The value as a string.

    Raises:
        AssertionError: If it is not a string.
    """
    assert isinstance(value, str), value
    return value


def _number(value: object) -> int:
    """Narrow one decoded JSON value to an integer that is not a boolean.

    Args:
        value: Decoded JSON value.

    Returns:
        The value as an integer.

    Raises:
        AssertionError: If it is not an integer, or is a boolean wearing one's clothes.
    """
    assert isinstance(value, int) and not isinstance(value, bool), value
    return value


# --- State and log evidence -----------------------------------------------------------------------


def _row_counts(engine: Engine) -> dict[str, int]:
    """Count the rows of every table a refusal could write.

    Args:
        engine: This module's engine.

    Returns:
        The row count of each named family, read in one transaction so two snapshots describe one
        consistent state.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in COUNTED_TABLES
        }


def _profile_document(engine: Engine, owner_id: str) -> bytes:
    """Render one owner's stored profile version as canonical bytes.

    Args:
        engine: This module's engine.
        owner_id: Principal whose profile is rendered.

    Returns:
        Canonical JSON over the stored version, or `b""` when the owner holds none. Two equal
        values prove a foreign write changed nothing of the row.
    """
    profiles = SKILL_PROFILES
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(profiles.c.version, profiles.c.payload, profiles.c.created_at)
            .where(profiles.c.owner_id == owner_id)
            .order_by(profiles.c.version)
        ).mappings()
        materialised = [dict(row) for row in rows]
    if not materialised:
        return b""
    return canonical_json_bytes(materialised)


def _owner_rows(engine: Engine, owner_id: str) -> bytes:
    """Render every owner-filtered row one principal holds as canonical bytes.

    Args:
        engine: This module's engine.
        owner_id: Principal whose rows are rendered.

    Returns:
        Canonical JSON over every table carrying an `owner_id`, ordered by primary key. Two equal
        values prove a refusal or a foreign deletion changed none of this owner's bytes.
    """
    tables: dict[str, list[dict[str, object]]] = {}
    with read_transaction(engine) as connection:
        for table in sorted(COUNTED_TABLES, key=lambda item: item.name):
            owner_column = table.columns.get("owner_id")
            if owner_column is None:
                continue
            statement = select(table).where(owner_column == owner_id)
            order = list(table.primary_key.columns)
            if order:
                statement = statement.order_by(*order)
            tables[table.name] = [dict(row) for row in connection.execute(statement).mappings()]
    return canonical_json_bytes(tables)


def _record_text(record: logging.LogRecord) -> str:
    """Render one structured log record, including its non-standard fields, as text.

    Args:
        record: Record to render.

    Returns:
        A JSON rendering of the logger, level, message and every structured field beyond the
        logging framework's own attributes, so the assertion reads what a reader would see.
    """
    fields = {
        key: value
        for key, value in record.__dict__.items()
        if key not in LOG_RECORD_FIELDS and not key.startswith("_")
    }
    return json.dumps(
        {
            "logger": record.name,
            "level": record.levelname,
            "message": record.getMessage(),
            "fields": fields,
        },
        sort_keys=True,
        default=str,
    )


def _private_fragments(harness: Harness) -> tuple[str, ...]:
    """Return every private fragment of A's material that no refusal may disclose.

    Args:
        harness: The served application and A's material.

    Returns:
        A's email address, its goal title and outcome, its activity title, its path step keys, its
        profile skills and the level values it claims, and the plan, activity and objective
        identifiers it owns.
    """
    return (
        ACTOR_A_EMAIL,
        A_GOAL_TITLE,
        A_GOAL_OUTCOME,
        A_ACTIVITY_TITLE,
        A_ACTIVITY,
        A_OBJECTIVE,
        A_PLAN,
        *harness.material.path_steps,
        *harness.material.profile_skills,
        *A_LEVEL_TEXTS,
    )


def _identifier_set(harness: Harness) -> frozenset[str]:
    """Return every identifier A's material owns.

    Args:
        harness: The served application and A's material.

    Returns:
        A's owner, session, journey, plan, objective and activity identifiers plus the skills its
        profile names. A refusal body may repeat none of them, and a request log may repeat only the
        journey the caller itself sent.
    """
    return frozenset(
        {
            A_OWNER,
            A_SESSION,
            A_JOURNEY,
            A_PLAN,
            A_OBJECTIVE,
            A_ACTIVITY,
            *harness.material.profile_skills,
        }
    )


def _matter_headers(response: httpx.Response) -> dict[str, str]:
    """Return the headers two compared refusals must agree on.

    Args:
        response: Failure response.

    Returns:
        The three headers the boundary could plausibly differ on: the cache directive, the declared
        media type and the body length. Every other header is either the framework's own security
        set, which is one constant, or the per-request correlation value the caller pinned.
    """
    return {name: response.headers.get(name, "") for name in MATTERING_HEADERS}


def _assert_indistinguishable(foreign: httpx.Response, unknown: httpx.Response, case: str) -> None:
    """Require two refusals to be the same response in status, code, body and the headers.

    Args:
        foreign: Response to the request naming an identifier A owns.
        unknown: Response to the same request for an identifier nothing holds.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If the status, the bytes, the code or the headers that matter differ, or if
            either refusal set a cookie or redirected.
    """
    assert foreign.status_code == unknown.status_code, (
        case,
        foreign.status_code,
        unknown.status_code,
    )
    assert foreign.content == unknown.content, (case, foreign.content, unknown.content)
    assert _matter_headers(foreign) == _matter_headers(unknown), case
    assert _text(_failure(foreign)["code"]) == _text(_failure(unknown)["code"]), case
    for header in FORBIDDEN_HEADERS:
        assert header not in foreign.headers, (case, header)
        assert header not in unknown.headers, (case, header)


def _assert_denial(
    harness: Harness, evidence: Evidence, capture: RecordingHandler, probe: Probe
) -> httpx.Response:
    """Assert one boundary denies a foreign identifier exactly like an unknown one.

    Args:
        harness: The served application, the actors and A's material.
        evidence: Evidence collector the proved refusal is appended to.
        capture: Structured log capture installed for the module.
        probe: The foreign-vs-unknown comparison and the documents it must leave alone.

    Returns:
        The foreign refusal, so a caller can assert one more thing about its body.

    Raises:
        AssertionError: If the two responses differ, the code or details differ from the documented
            refusal, any counted row moved, A's own documents changed, or a refusal carried private
            content or an identifier the caller did not itself hand over.
    """
    case = f"{probe.name} ({probe.boundary})"
    before_counts = _row_counts(harness.engine)
    before_profile = _profile_document(harness.engine, A_OWNER)
    before_documents = _own_documents(harness)
    window_start = len(capture.records)
    foreign = probe.foreign()
    unknown = probe.unknown()
    window = tuple(capture.records[window_start:])
    _assert_indistinguishable(foreign, unknown, case)
    failure = _failure(foreign)
    assert _text(failure["code"]) == probe.code, (case, failure)
    assert _object(failure["details"]) == dict(probe.details), (case, failure)
    assert failure["retryable"] is probe.retryable, (case, failure)
    body = foreign.content.decode("utf-8")
    for fragment in _private_fragments(harness):
        assert fragment not in body, f"{case}: the refusal carried {fragment!r}"
    for identifier in _identifier_set(harness):
        assert identifier not in body, f"{case}: the refusal named {identifier!r}"
    assert _row_counts(harness.engine) == before_counts, (case, "a refused call wrote a row")
    assert _profile_document(harness.engine, A_OWNER) == before_profile, case
    assert _own_documents(harness) == before_documents, (case, "A's documents moved")
    _assert_logs(window, harness, probe.supplied, case)
    evidence.refusals.append((case, foreign.content))
    evidence.probe_names.append(case)
    return foreign


def _assert_logs(
    records: tuple[logging.LogRecord, ...],
    harness: Harness,
    supplied: frozenset[str],
    case: str,
) -> None:
    """Fail if a refusal wrote a log record that adds an identifier or private content.

    Args:
        records: Records emitted while the two refusal requests were served.
        harness: The served application and A's material.
        supplied: Identifiers the caller itself named, which a request log may echo.
        case: Case name used in the assertion message.

    Raises:
        AssertionError: If a rendered record carries a private fragment of A's material, or names
            one of A's identifiers the caller did not itself supply.
    """
    caller_supplied = supplied | _own_identifiers(harness.b)
    for record in records:
        text = _record_text(record)
        for fragment in _private_fragments(harness):
            assert fragment not in text, f"{case}: a log record carried {fragment!r}"
        for identifier in _identifier_set(harness):
            if identifier in caller_supplied:
                continue
            assert identifier not in text, f"{case}: a log record named {identifier!r}"


def _own_identifiers(account: Account) -> frozenset[str]:
    """Return every identifier one actor owns, which its own request log may echo.

    Args:
        account: Actor whose identifiers are returned.

    Returns:
        The actor's owner, session and journey identifiers.
    """
    return frozenset({account.owner_id, account.session_id, account.journey})


def _own_documents(harness: Harness) -> dict[str, bytes]:
    """Read A's own profile, goal, gap, path and progress as canonical bytes.

    The reads are made as A, through the same routes and the same surface the foreign probes
    address, so two equal values prove no refusal changed a document rather than merely a row.

    Args:
        harness: The served application, the actors and A's material.

    Returns:
        One canonical byte string per document, keyed by the address that answered it.
    """
    addresses = (
        PROFILE_ADDRESS,
        _journey_address(A_JOURNEY, "/goal"),
        _journey_address(A_JOURNEY, "/goal-gap"),
        _journey_address(A_JOURNEY, "/path"),
        _journey_address(A_JOURNEY, "/path/progress"),
    )
    documents: dict[str, bytes] = {}
    for address in addresses:
        response = _get(harness.client, harness.a, address)
        assert response.status_code == 200, (address, response.text)
        documents[address] = response.content
    return documents


# --- Fixtures -------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def capture() -> Iterator[RecordingHandler]:
    """Retain every structured `roleward` record written while the module's harness runs.

    Yields:
        The capture handler. The root and audit levels are raised to `INFO` for the module and
        restored afterwards, so a deployment's own configuration is left exactly as it was.
    """
    from roleward.api.routes.inputs import AUDIT_LOGGER_NAME

    handler = RecordingHandler()
    root = logging.getLogger()
    audit = logging.getLogger(AUDIT_LOGGER_NAME)
    root_level = root.level
    audit_level = audit.level
    audit_propagation = audit.propagate
    root.setLevel(logging.INFO)
    audit.setLevel(logging.INFO)
    audit.propagate = True
    root.addHandler(handler)
    audit.addHandler(handler)
    try:
        yield handler
    finally:
        root.removeHandler(handler)
        audit.removeHandler(handler)
        root.setLevel(root_level)
        audit.setLevel(audit_level)
        audit.propagate = audit_propagation


@pytest.fixture(scope="module")
def database(migrated_database_template: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the session's migrated template into this module's private temporary directory.

    Args:
        migrated_database_template: Template the session built with `alembic upgrade head`.
        tmp_path_factory: Session-scoped factory for the module's directory.

    Returns:
        Path to the migrated file the module's application serves. It is a real file with WAL, the
        busy timeout and foreign keys, never an in-memory or shared database.
    """
    directory = tmp_path_factory.mktemp("i5-isolation")
    path = directory / "i5-isolation.sqlite3"
    shutil.copyfile(migrated_database_template, path)
    return path


@pytest.fixture(scope="module")
def harness(database: Path, capture: RecordingHandler) -> Iterator[Harness]:
    """Serve the real application over the migrated file and seed all three principals.

    Args:
        database: This module's migrated database file.
        capture: Log capture installed before the application is built, so every later record is
            retained.

    Yields:
        The harness. The context manager runs the application lifespan and disposes the engine, so
        Windows releases the file when the module finishes.
    """
    settings = _settings(database)
    engine = create_sqlite_engine(database)
    composition = _composition(engine)
    goal = GoalSurface(
        facade=composition.facade,
        # The US-14 read is not a catalogue operation: it reads the same path-progress store the
        # fold reads and the journey's stored skill states, so both members come from one store.
        progress=ProgressReportService(
            paths=SqlitePathProgressStore(engine),
            skills=SqliteProjectionStore(engine),
        ),
    )
    profile = ProfileSurface(facade=composition.facade)
    application = _build_app(engine, settings, surface=goal, profile=profile)
    for account in (ACTOR_A, ACTOR_B, ACTOR_C):
        _seed_account(engine, account)
    # A saves two versions, so its stored version is 2 rather than 1 and a foreign save that
    # appended would be visible as a moved version rather than as a coincidence.
    _seed_profile(
        engine,
        ACTOR_A,
        (
            _profile_version(1, ((A_SKILL_SELF_REPORTED[0], A_PROFILE_LEVEL),)),
            _profile_version(
                2,
                (
                    (A_SKILL_SELF_REPORTED[0], A_PROFILE_LEVEL),
                    (A_SKILL_SELF_REPORTED[1], A_SECOND_PROFILE_LEVEL),
                ),
                corrections=("Corrected the level of the second skill after the first review.",),
            ),
        ),
    )
    # Neither B nor C saves a profile, so both reads are the genuine absence the owner-scoped proof
    # compares, and the one save test below appends B's first version on purpose.
    try:
        with TestClient(application, base_url=BASE_URL) as raw_client:
            client = cast("httpx.Client", raw_client)
            _seed_goal(engine, ACTOR_A)
            _seed_plan(engine, ACTOR_A)
            _seed_gap_and_path(engine, ACTOR_A)
            material = _material(client, engine)
            yield Harness(
                client=client,
                app=application,
                engine=engine,
                composition=composition,
                goal=goal,
                profile=profile,
                a=ACTOR_A,
                b=ACTOR_B,
                c=ACTOR_C,
                material=material,
            )
    finally:
        engine.dispose()


# --- The store-level proof ------------------------------------------------------------------------


def _profile_refusal_probe(harness: Harness) -> Probe:
    """Build the owner-scoped profile write probe: a save asserting a version nothing holds.

    A profile has no journey in its key, so the version a save asserts is the only identifier it
    carries. Asserting one nothing holds is therefore the profile's own unknown-identifier request,
    and it must be refused as stale against the caller's stored version — naming that version and no
    other owner's. The details are read from the store when the probe is built, so the expectation
    is the live one rather than a value this module assumed.

    Args:
        harness: The served application, the actors and A's material.

    Returns:
        The probe, whose two halves are the same refusal sent twice so the request itself is
        identical and only the answer's content can be judged.
    """
    stored = SqliteSkillProfileStore(harness.engine).current(
        Scope(owner_id=B_OWNER, journey_id=None)
    )
    body = _profile_save_body(
        skills=((B_SKILL, A_SECOND_PROFILE_LEVEL),), expected_version=ABSENT_VERSION
    )

    return Probe(
        name="profile-save-absent-version",
        boundary=(
            "A profile save asserting a version nothing holds is refused as stale against the "
            "caller's own stored version, and appends no row."
        ),
        foreign=lambda: _put(harness.client, harness.b, PROFILE_ADDRESS, body),
        unknown=lambda: _put(harness.client, harness.b, PROFILE_ADDRESS, body),
        code="STALE_VERSION",
        details={"expected_version": ABSENT_VERSION, "actual_version": stored.version},
        retryable=True,
        supplied=frozenset(),
    )


def _profile_save_body(
    *, skills: tuple[tuple[str, SelfReportedLevel], ...], expected_version: int | None
) -> dict[str, object]:
    """Build one profile save body, with its skills in the canonical order.

    Args:
        skills: Pairs of canonical skill identifier and the level the caller claims.
        expected_version: Version the caller asserts, or `None` for a first save.

    Returns:
        The JSON-ready body. It names no owner and no journey, because the session's own owner is
        the whole scope of a profile and the body's model refuses either field.
    """
    return {
        "skills": [
            {"skill_id": skill_id, "level": level.value, "experience_ids": []}
            for skill_id, level in sorted(skills)
        ],
        "corrections": [],
        "expected_version": expected_version,
    }


def _journey_probes(harness: Harness) -> tuple[Probe, ...]:
    """Build the journey-scoped probes, each naming A's journey and an unknown one.

    Both halves of every pair send the identical body and differ only in the journey segment, so a
    differing response could only come from the scope. The change pair carries A's frozen preview
    whole in both halves, so no refusal can come from the approval's own validation either.

    Args:
        harness: The served application, the actors and A's material.

    Returns:
        One probe per journey-scoped operation the card names, in the order the card states them.
    """
    material = harness.material
    goal_body: dict[str, object] = {
        "type": "role",
        "title": A_GOAL_TITLE,
        "outcome": A_GOAL_OUTCOME,
        "expected_version": material.goal_version,
    }
    targets_body: dict[str, object] = {
        "add_skill_ids": [A_SKILL_SELF_REPORTED[1]],
        "remove_skill_ids": [],
        "learner_action": None,
        "expected_version": material.goal_version,
    }
    approval_body: dict[str, object] = {
        "preview": material.preview,
        "expected_path_version": material.path_version,
        "approved": True,
    }
    supplied = frozenset({A_JOURNEY})

    def send(
        method: Literal["GET", "POST", "PUT"],
        suffix: str,
        body: dict[str, object] | None,
    ) -> Callable[[str], httpx.Response]:
        """Bind one method, suffix and body into a sender that takes the journey.

        Args:
            method: HTTP method the route serves.
            suffix: Resource segment after the journey.
            body: JSON body for an unsafe route, or `None` for a read.

        Returns:
            A callable that sends the request for one journey identifier.
        """

        def call(journey: str) -> httpx.Response:
            """Send the request naming one journey.

            Args:
                journey: Journey the address names.

            Returns:
                The response.
            """
            address = _journey_address(journey, suffix)
            if body is None:
                return _get(harness.client, harness.b, address)
            # The method is decided by whether a body exists, so the unsafe branch is the only one
            # that can reach `_write` and its closed pair of methods is what it passes.
            if method == "POST":
                return _write(harness.client, harness.b, "POST", address, body)
            if method == "PUT":
                return _write(harness.client, harness.b, "PUT", address, body)
            raise AssertionError("a read must send no body")

        return call

    def probe(
        name: str,
        boundary: str,
        *,
        method: Literal["GET", "POST", "PUT"],
        suffix: str,
        body: dict[str, object] | None = None,
    ) -> Probe:
        """Build one probe from a method, a suffix and an optional body.

        Args:
            name: Case name.
            boundary: Boundary description.
            method: HTTP method the route serves.
            suffix: Resource segment after the journey.
            body: JSON body for an unsafe route, or `None` for a read.

        Returns:
            The probe, whose two halves differ only in the journey they name.
        """
        sender = send(method, suffix, body)
        return Probe(
            name=name,
            boundary=boundary,
            foreign=lambda: sender(A_JOURNEY),
            unknown=lambda: sender(UNKNOWN_JOURNEY),
            code=NOT_FOUND,
            details={},
            retryable=False,
            supplied=supplied,
        )

    return (
        probe(
            "goal-read-foreign-journey",
            "A's goal answers like the goal of a journey nothing holds.",
            method="GET",
            suffix="/goal",
        ),
        probe(
            "goal-set-foreign-journey",
            "A goal statement aimed at A's journey answers like one aimed at an unknown journey.",
            method="POST",
            suffix="/goal",
            body=goal_body,
        ),
        probe(
            "goal-targets-foreign-journey",
            "A target revision aimed at A's journey answers like one aimed at an unknown journey.",
            method="PUT",
            suffix="/goal-targets",
            body=targets_body,
        ),
        probe(
            "goal-gap-foreign-journey",
            "A's derived gap answers like the gap of a journey nothing holds.",
            method="GET",
            suffix="/goal-gap",
        ),
        probe(
            "path-foreign-journey",
            "A's derived path answers like the path of a journey nothing holds.",
            method="GET",
            suffix="/path",
        ),
        probe(
            "path-progress-foreign-journey",
            "A's step fold and the US-14 report beside it answer like an unknown journey's.",
            method="GET",
            suffix="/path/progress",
        ),
        probe(
            "path-preview-foreign-journey",
            "A preview of a change to A's path answers like one for an unknown journey.",
            method="POST",
            suffix="/path/preview-change",
            body=dict(material.preview_request),
        ),
        probe(
            "path-apply-foreign-journey",
            "An approval of a change to A's path answers like one for an unknown journey.",
            method="POST",
            suffix="/path/apply-change",
            body=approval_body,
        ),
    )


def _cross_oracle_probe(harness: Harness) -> Probe:
    """Build the probe whose two halves disagree about which part of the request is wrong.

    One half names A's journey with a path version nothing holds; the other names an unknown journey
    with A's own path version. A single lookup that decided existence before the scope would answer
    them differently, so one refusal proves the scope is applied before anything is claimed about
    the identifier.

    Args:
        harness: The served application, the actors and A's material.

    Returns:
        The probe, whose two halves must be the same refusal in status, code, body and headers.
    """
    return Probe(
        name="path-progress-cross-oracle",
        boundary=(
            "A's journey threaded with a path version nothing holds equals an unknown journey "
            "threaded with A's own path version."
        ),
        foreign=lambda: _get(
            harness.client,
            harness.b,
            _journey_address(A_JOURNEY, "/path/progress") + f"?path_version={ABSENT_VERSION}",
        ),
        unknown=lambda: _get(
            harness.client,
            harness.b,
            _journey_address(UNKNOWN_JOURNEY, "/path/progress")
            + f"?path_version={harness.material.path_version}",
        ),
        code=NOT_FOUND,
        details={},
        retryable=False,
        supplied=frozenset({A_JOURNEY}),
    )


def _assert_store_denials(harness: Harness) -> int:
    """Assert the two store shapes refuse a foreign key exactly like an absent one.

    The transport proof answers what a caller sees; this answers what the store does, which is where
    a scope rule actually lives. Every pair reads through the real adapters on the same engine, so a
    row that was fetched and then filtered would have to be discarded before the answer was built,
    and the bytes would still have to agree.

    Args:
        harness: The served application and A's material.

    Returns:
        The number of store-level comparisons proved.

    Raises:
        AssertionError: If either store answers a foreign key, or if the two failures differ in any
            observable part.
    """
    profiles = SqliteSkillProfileStore(harness.engine)
    goals = SqliteGoalStore(harness.engine, clock=_FixedClock())
    # The third owner's *owner* is used with A's *keys*, which is the only shape that proves the
    # scope rule: a probe that named a key nothing holds would pass even if the store ignored the
    # owner predicate entirely. The third owner is chosen because no other test in this module
    # writes for it, so its own rows cannot mask a leak.
    stranger_owner = Scope(owner_id=C_OWNER, journey_id=None)
    stranger_journey = Scope(owner_id=C_OWNER, journey_id=A_JOURNEY)
    a_owner = Scope(owner_id=A_OWNER, journey_id=None)
    a_journey = Scope(owner_id=A_OWNER, journey_id=A_JOURNEY)
    paths = SqliteSkillPathStore(harness.engine)
    gaps = SqliteGoalGapStore(harness.engine)
    own_gap_key = gap_key(
        harness.material.goal_version,
        _catalog().graph_version(),
        harness.material.profile_version,
        EVIDENCE_POLICY_VERSION,
    )
    own_profile = profiles.current(a_owner)
    own_goal = goals.current(a_journey)
    own_path = paths.current_path(a_journey)
    own_gap = gaps.stored_gap(a_journey, own_gap_key)
    assert own_path is not None and own_gap is not None, (
        "A must hold the path and the gap the probes address"
    )
    cases = (
        (
            "profile-store-read",
            "a profile version is keyed by its owner alone",
            lambda: profiles.version(stranger_owner, harness.material.profile_version),
            lambda: profiles.version(stranger_owner, ABSENT_VERSION),
        ),
        (
            "goal-store-read",
            "a goal version is keyed by its journey and its owner",
            lambda: goals.version(stranger_journey, harness.material.goal_version),
            lambda: goals.version(stranger_journey, ABSENT_VERSION),
        ),
    )
    # The two cache families answer absence with `None` rather than a typed failure, so they are
    # compared as the absence they return: a foreign journey's path and gap must be the same empty
    # answer a journey holding neither receives.
    absences = (
        (
            "path-store-keyed-read",
            "a stored path version is addressed inside its journey's rows",
            lambda: _stored_path_version(paths, stranger_journey, harness.material.path_version),
            lambda: _stored_path_version(paths, stranger_journey, ABSENT_VERSION),
        ),
        (
            "gap-store-keyed-read",
            "a stored gap is addressed by the pins its journey filed it under",
            lambda: _stored_gap_bytes(gaps, stranger_journey, own_gap_key),
            lambda: _stored_gap_bytes(gaps, stranger_journey, ABSENT_GAP_KEY),
        ),
    )
    for name, boundary, foreign, unknown in absences:
        case = f"{name} ({boundary})"
        assert foreign() == unknown() == b"", case
        assert paths.current_path(a_journey) == own_path, case
        assert gaps.stored_gap(a_journey, own_gap_key) == own_gap, case
    for name, boundary, foreign, unknown in cases:
        case = f"{name} ({boundary})"
        assert _failure_bytes(foreign) == _failure_bytes(unknown), case
        # A's own keys still read the identical documents, so the refusal touched nothing.
        assert profiles.current(a_owner) == own_profile, case
        assert goals.current(a_journey) == own_goal, case
    return len(cases) + len(absences)


def _stored_path_version(paths: SqliteSkillPathStore, scope: Scope, version: int) -> bytes:
    """Render one scoped path version read as bytes, absence included.

    Args:
        paths: The journey-scoped path store.
        scope: Owner and journey the read is authorised for.
        version: Exact path version addressed.

    Returns:
        Canonical bytes of the stored version, or `b""` when the scope holds none. Two equal values
        mean the read answered the same way for a foreign version and for one nothing holds.
    """
    stored = paths.stored_path(scope, version)
    if stored is None:
        return b""
    return canonical_json_bytes(stored.path.model_dump(mode="json"))


def _stored_gap_bytes(gaps: SqliteGoalGapStore, scope: Scope, key: str) -> bytes:
    """Render one scoped stored gap read as bytes, absence included.

    Args:
        gaps: The journey-scoped gap store.
        scope: Owner and journey the read is authorised for.
        key: Page key the gap is filed under.

    Returns:
        Canonical bytes of the stored gap, or `b""` when the scope holds none.
    """
    stored = gaps.stored_gap(scope, key)
    if stored is None:
        return b""
    return canonical_json_bytes(stored.gap.model_dump(mode="json"))


def _assert_service_denials(harness: Harness) -> int:
    """Assert every journey-scoped service refuses a foreign journey like an absent one.

    The progress route publishes two documents computed by two different operations, so the
    transport proof would leave one of them unproven if either read answered a foreign journey
    without reaching the route's own dispatch. Every service is driven directly here, over the same
    engine and the same scopes the route binds, and each is compared against a journey that nothing
    holds.

    Args:
        harness: The served application and A's material.

    Returns:
        The number of service-level comparisons proved.

    Raises:
        AssertionError: If either service answered a foreign journey, or if the two failures differ
            in any observable part.
    """
    catalog = _catalog()
    fixed = _FixedClock()
    stranger = Scope(owner_id=C_OWNER, journey_id=C_JOURNEY)
    absent = Scope(owner_id=C_OWNER, journey_id=UNKNOWN_JOURNEY)
    a_journey = Scope(owner_id=A_OWNER, journey_id=A_JOURNEY)
    fold = PathProgressService(paths=SqlitePathProgressStore(harness.engine), clock=fixed)
    report = ProgressReportService(
        paths=SqlitePathProgressStore(harness.engine),
        skills=SqliteProjectionStore(harness.engine),
    )
    gap = GoalGapService(
        goals=SqliteGoalStore(harness.engine, clock=fixed),
        catalog=catalog,
        profiles=SqliteSkillProfileStore(harness.engine),
        gaps=SqliteGoalGapStore(harness.engine),
        clock=fixed,
    )
    path = LearningPathService(
        goals=SqliteGoalStore(harness.engine, clock=fixed),
        profiles=SqliteSkillProfileStore(harness.engine),
        catalog=catalog,
        gaps=SqliteGoalGapStore(harness.engine),
        clock=fixed,
    )
    change = PathChangeService(
        goals=SqliteGoalStore(harness.engine, clock=fixed),
        profiles=SqliteSkillProfileStore(harness.engine),
        catalog=catalog,
        paths=SqliteSkillPathStore(harness.engine),
        clock=fixed,
    )
    request = _change_request_model(harness)
    cases: tuple[tuple[str, str, Callable[[Scope], object]], ...] = (
        (
            "goal-gap-service",
            "the gap derivation is journey-scoped",
            lambda scope: gap.derive(scope, _derive_gap_payload()),
        ),
        (
            "path-service",
            "the path derivation is journey-scoped",
            lambda scope: path.derive(scope, _derive_path_payload()),
        ),
        (
            "progress-fold-service",
            "the step fold is journey-scoped",
            lambda scope: fold.fold(scope, GetProgressPayload()),
        ),
        ("progress-report-service", "the US-14 report is journey-scoped", report.read),
        (
            "path-preview-service",
            "the change preview is journey-scoped",
            lambda scope: change.preview(scope, request),
        ),
        (
            "path-apply-service",
            "the change approval is journey-scoped",
            lambda scope: change.apply(scope, _approval_payload(harness)),
        ),
    )
    own_fold = fold.fold(a_journey, GetProgressPayload())
    own_report = report.read(a_journey)
    for name, boundary, call in cases:
        case = f"{name} ({boundary})"
        foreign = _failure_bytes(lambda bound=call: bound(stranger))
        unknown = _failure_bytes(lambda bound=call: bound(absent))
        assert foreign == unknown, case
        # A's own documents still read the identical values, so the refusal changed nothing.
        assert fold.fold(a_journey, GetProgressPayload()) == own_fold, case
        assert report.read(a_journey) == own_report, case
    return len(cases)


def _change_request_model(harness: Harness) -> PathChangeRequest:
    """Build the change request A's stored path answers, as the operation's own model.

    Args:
        harness: The served application and A's material.

    Returns:
        The validated request model the service takes, pinned to the versions A's documents state.
    """
    return PathChangeRequest.model_validate(dict(harness.material.preview_request))


def _approval_payload(harness: Harness) -> ApplyPathChangePayload:
    """Build the approval A's frozen preview describes.

    Args:
        harness: The served application and A's material.

    Returns:
        The validated approval model carrying the preview whole, as the route would dispatch it.
    """
    return ApplyPathChangePayload(
        preview=PathChangePreview.model_validate(dict(harness.material.preview)),
        expected_path_version=harness.material.path_version,
        approved=True,
    )


def _failure_bytes(read: Callable[[], object]) -> bytes:
    """Run one scoped read and render the failure it raises as canonical bytes.

    Args:
        read: Store call expected to refuse.

    Returns:
        Canonical JSON over the failure's own type, closed code, safe message, details and
        retryability, so two refusals compare equal only when every observable part agrees.

    Raises:
        AssertionError: If the read answered. A store that served a foreign key is exactly the leak
            this module exists to rule out, so it fails here rather than as unequal bytes.
    """
    try:
        read()
    except RolewardError as error:
        return canonical_json_bytes(
            {
                "type": type(error).__name__,
                "code": error.code.value,
                "message": error.message,
                "details": dict(error.details),
                "retryable": error.retryable,
            }
        )
    raise AssertionError("a scoped store read that must refuse answered instead")


# --- The seeded state, so the probes below are known to address real material ---------------------


def test_the_two_actors_hold_the_material_every_probe_addresses(harness: Harness) -> None:
    """A holds a profile, a goal, a gap, a path, a fold and a report; B holds none of them.

    Args:
        harness: The served application, the actors and A's material.
    """
    material = harness.material
    # A's profile carries the two catalogue skills it saved, at the version it saved last.
    assert material.profile_version == 2
    assert material.profile_skills == tuple(sorted(A_SKILL_SELF_REPORTED))
    # A's journey holds the goal at the version the stated and revised writes left, and the path the
    # derivation filed at version 1 with at least one step: a fold over an empty path would make the
    # progress probes vacuous.
    assert material.goal_version == A_GOAL_VERSION
    assert material.path_version == 1
    assert material.path_steps, "the derived path must carry at least one step"
    # The fold and the report are computed at one watermark over the same record set, and the gap
    # the path was derived from was filed under the same journal head.
    assert material.gap_watermark == 0
    assert material.fold_watermark == material.report_watermark
    assert material.plan_version == 1
    # The preview the approval probe carries is the engine's own document, at the pinned versions.
    assert _number(material.preview["expected_path_version"]) == material.path_version
    assert _object(material.preview_request)["goal_version"] == material.goal_version

    # B holds none of it: every journey-scoped read of A's journey is the absence proof above, and
    # B's own journey holds no goal, so B's own reads are genuine absences rather than documents.
    b_goal = _get(harness.client, harness.b, _journey_address(B_JOURNEY, "/goal"))
    assert b_goal.status_code == NOT_FOUND_STATUS, b_goal.text
    assert _profile_document(harness.engine, B_OWNER) == b""
    assert _profile_document(harness.engine, C_OWNER) == b""


# --- The profile: owner-scoped, and never journey-scoped ------------------------------------------


def test_b_cannot_read_a_profile_an_owner_holds(
    harness: Harness, capture: RecordingHandler
) -> None:
    """B's read of the profile is the refusal an owner that holds none receives.

    B holds no profile version, so the two documents the card compares are B's own read and the read
    of an owner that never saved one. They must be the same response, and A's profile must never be
    served in either place.

    Args:
        harness: The served application, the actors and A's material.
        capture: Structured log capture installed for the module.
    """
    evidence = Evidence(
        counts_before=_row_counts(harness.engine), counts_after=_row_counts(harness.engine)
    )
    a_before = _profile_document(harness.engine, A_OWNER)
    b_before = _profile_document(harness.engine, B_OWNER)
    assert b_before == b"", "the second owner must hold no profile for the comparison to be real"

    # A's own read is the positive control: A's profile exists and carries the claims A saved.
    a_read = _get(harness.client, harness.a, PROFILE_ADDRESS)
    assert a_read.status_code == 200, a_read.text
    a_document = _result(a_read)
    assert _number(a_document["version"]) == harness.material.profile_version
    assert [_object(skill)["skill_id"] for skill in _items(a_document["skills"])] == list(
        harness.material.profile_skills
    )

    # B's read and a third owner's read are one refusal: an owner holding no version is refused
    # without stating whose profile was asked for, so neither answer can disclose whose it is.
    probe = Probe(
        name="profile-read-owner-scope",
        boundary=(
            "An owner that holds no profile version is refused identically whichever session "
            "asked, and A's document is never served in its place."
        ),
        foreign=lambda: _get(harness.client, harness.b, PROFILE_ADDRESS),
        unknown=lambda: _get(harness.client, harness.c, PROFILE_ADDRESS),
        code=NOT_FOUND,
        details={},
        retryable=False,
        supplied=frozenset(),
    )
    refused = _assert_denial(harness, evidence, capture, probe)

    # The refusal carries nothing of A's, and A's profile is unchanged after it.
    assert A_SKILL_SELF_REPORTED[0].encode() not in refused.content
    assert _profile_document(harness.engine, A_OWNER) == a_before
    assert _profile_document(harness.engine, B_OWNER) == b_before
    assert _get(harness.client, harness.a, PROFILE_ADDRESS).content == a_read.content
    evidence.counts_after = _row_counts(harness.engine)
    assert evidence.counts_after == evidence.counts_before
    assert len(evidence.refusals) == 1


def test_a_save_by_b_appends_only_b_row_and_leaves_a_profile_untouched(
    harness: Harness,
) -> None:
    """B's save writes B's version, and a save asserting A's version is refused and writes nothing.

    The write half of the owner-scoped proof: the version a save asserts is compared with the
    caller's own stored version, so naming another owner's number can neither reach that owner's row
    nor be answered as though it had. A's row and version stay exactly as they were throughout.

    Args:
        harness: The served application, the actors and A's material.
    """
    before = _row_counts(harness.engine)
    a_before = _profile_document(harness.engine, A_OWNER)
    a_version = harness.material.profile_version
    assert a_version != 1, "the two owners must hold different versions for this proof to bite"

    # B's first save succeeds and answers B's own version 1, which no owner but B holds.
    saved = _put(
        harness.client,
        harness.b,
        PROFILE_ADDRESS,
        _profile_save_body(skills=((B_SKILL, A_SECOND_PROFILE_LEVEL),), expected_version=None),
    )
    assert saved.status_code == 200, saved.text
    assert _number(_result(saved)["version"]) == 1
    saved_skill = _object(_items(_result(saved)["skills"])[0])
    assert _text(saved_skill["skill_id"]) == B_SKILL
    assert _text(saved_skill["level"]) == A_SECOND_PROFILE_LEVEL.value

    # A's profile is untouched by B's write, in its row and in its document.
    a_after = _get(harness.client, harness.a, PROFILE_ADDRESS)
    assert a_after.status_code == 200, a_after.text
    assert _number(_result(a_after)["version"]) == a_version
    assert _profile_document(harness.engine, A_OWNER) == a_before

    # A save that asserts A's stored version is refused as stale against B's own version, so the
    # number cannot be used to address another owner's row.
    refused = _put(
        harness.client,
        harness.b,
        PROFILE_ADDRESS,
        _profile_save_body(skills=((B_SKILL, A_SECOND_PROFILE_LEVEL),), expected_version=a_version),
    )
    assert refused.status_code == 409, refused.text
    assert _text(_failure(refused)["code"]) == "STALE_VERSION"
    details = _object(_failure(refused)["details"])
    assert _number(details["expected_version"]) == a_version
    assert _number(details["actual_version"]) == 1

    # Exactly one row was appended, and it is B's own: every other family is unchanged.
    after = _row_counts(harness.engine)
    assert after["skill_profiles"] == before["skill_profiles"] + 1
    for family, count in before.items():
        if family != "skill_profiles":
            assert after[family] == count, family
    assert _profile_document(harness.engine, A_OWNER) == a_before
    stored_b = SqliteSkillProfileStore(harness.engine).current(
        Scope(owner_id=B_OWNER, journey_id=None)
    )
    assert stored_b.version == 1
    assert [skill.skill_id for skill in stored_b.skills] == [B_SKILL]


def test_the_profile_carries_no_journey_and_so_no_journey_can_narrow_it(harness: Harness) -> None:
    """The profile address takes no journey segment and the save body refuses one as a field.

    Args:
        harness: The served application, the actors and A's material.
    """
    declared = sorted(route.path for route in profile_router.routes if isinstance(route, APIRoute))
    assert declared == [PROFILE_ADDRESS, PROFILE_ADDRESS]
    for declared_route in (route for route in profile_router.routes if isinstance(route, APIRoute)):
        assert "journey" not in declared_route.path
    # The goal router's counterpart: every one of its addresses carries the journey segment, so the
    # two routers state the two scopes in their addressing rather than in a comment.
    journey_paths = {route.path for route in goal_router.routes if isinstance(route, APIRoute)}
    assert journey_paths == {_journey_address("{journey_id}", suffix) for suffix in GOAL_SUFFIXES}

    # A body that tries to name a journey or an owner is refused as an unknown field, and nothing
    # is written: the transport states the same rule the store's key states.
    before = _row_counts(harness.engine)
    profile_before = _profile_document(harness.engine, B_OWNER)
    for forbidden in ("journey_id", "owner_id"):
        body = _profile_save_body(
            skills=((B_SKILL, A_SECOND_PROFILE_LEVEL),), expected_version=None
        )
        body[forbidden] = A_JOURNEY
        refused = _put(harness.client, harness.b, PROFILE_ADDRESS, body)
        assert refused.status_code == 422, (forbidden, refused.text)
        assert _text(_failure(refused)["code"]) == "INVALID_DOCUMENT"
        assert _object(_failure(refused)["details"]) == {"field": forbidden}
        # The rejected field is named and the submitted value is never echoed.
        assert A_JOURNEY not in refused.text
    assert _row_counts(harness.engine) == before
    assert _profile_document(harness.engine, B_OWNER) == profile_before


# --- The journey-scoped operations ----------------------------------------------------------------


def test_every_journey_scoped_operation_refuses_a_foreign_journey_like_an_unknown_one(
    harness: Harness, capture: RecordingHandler
) -> None:
    """The journey-scoped operations answer A's journey exactly as they answer an absent one.

    Args:
        harness: The served application, the actors and A's material.
        capture: Structured log capture installed for the module.
    """
    evidence = Evidence(
        counts_before=_row_counts(harness.engine), counts_after=_row_counts(harness.engine)
    )
    for probe in _journey_probes(harness):
        refused = _assert_denial(harness, evidence, capture, probe)
        evidence.journey_refusals.append(refused.content)
    refused = _assert_denial(harness, evidence, capture, _cross_oracle_probe(harness))

    # Every journey refusal is the same refusal, not several similar ones: one shape, one body.
    assert len(set(evidence.journey_refusals)) == 1, set(evidence.journey_refusals)
    assert len(evidence.journey_refusals) == len(_journey_probes(harness)) == 8
    # The cross-oracle refusal is that same body, so which half of the request was wrong is not
    # recoverable from the response either.
    assert refused.content == evidence.journey_refusals[0]

    evidence.counts_after = _row_counts(harness.engine)
    assert evidence.counts_after == evidence.counts_before
    assert len(evidence.refusals) == 9


def test_the_composed_services_refuse_a_foreign_journey_like_an_absent_one(
    harness: Harness,
) -> None:
    """Every journey-scoped service and every store shape refuse a foreign key identically.

    The transport proof states what a caller sees; this states what the engine and the stores do,
    which is where a scope rule actually lives. Six services are driven directly over the same
    engine and the same scopes the routes bind, and four store shapes are read by key — the
    owner-scoped profile, the journey-scoped goal, the path cache and the gap cache — so no layer of
    the boundary is left to the routes alone.

    Args:
        harness: The served application, the actors and A's material.
    """
    before = _row_counts(harness.engine)
    assert _assert_service_denials(harness) == 6
    assert _assert_store_denials(harness) == 4
    assert _row_counts(harness.engine) == before


# --- The evidence, stated once across every probe -------------------------------------------------


def test_no_refusal_body_or_structured_record_carries_private_material(
    harness: Harness, capture: RecordingHandler
) -> None:
    """Collected refusals and every structured record carry none of A's material or identifiers.

    Args:
        harness: The served application, the actors and A's material.
        capture: Structured log capture installed for the module.
    """
    evidence = Evidence(
        counts_before=_row_counts(harness.engine), counts_after=_row_counts(harness.engine)
    )
    for probe in (*_journey_probes(harness), _profile_refusal_probe(harness)):
        _assert_denial(harness, evidence, capture, probe)
    _assert_denial(harness, evidence, capture, _cross_oracle_probe(harness))
    assert len(evidence.refusals) == 10

    for case, body in evidence.refusals:
        text = body.decode("utf-8")
        for fragment in _private_fragments(harness):
            assert fragment not in text, f"{case}: the refusal carried {fragment!r}"
        for identifier in _identifier_set(harness):
            assert identifier not in text, f"{case}: the refusal named {identifier!r}"

    # The capture is read as rendered text, so a field that reached a sink is caught whatever
    # formatter the deployment installs.
    assert capture.records, "the run must emit at least one structured record"
    rendered = [_record_text(record) for record in capture.records]
    for text in rendered:
        for fragment in _private_fragments(harness):
            assert fragment not in text, f"structured-log carried {fragment!r}"
        # One record may name the scope it served — the access log states the requested path — but
        # no single record may enumerate the material's identifier set.
        enumerated = [identifier for identifier in _material_identifiers() if identifier in text]
        assert len(enumerated) <= 1, ("one record listed several identifiers", enumerated)
        assert not all(identifier in text for identifier in _material_identifiers())
    evidence.counts_after = _row_counts(harness.engine)
    assert evidence.counts_after == evidence.counts_before
    assert not _telemetry_files(harness)


def _material_identifiers() -> frozenset[str]:
    """Return every material identifier this module's proof addresses.

    Returns:
        A's owner, session, journey, plan, objective and activity identifiers plus the two skills
        its material names. A refusal may name the journey the caller itself sent; no refusal or
        record may name anything else, and no single record may name them all.
    """
    return frozenset(
        {
            A_OWNER,
            A_SESSION,
            A_JOURNEY,
            A_PLAN,
            A_OBJECTIVE,
            A_ACTIVITY,
            *A_SKILL_SELF_REPORTED,
        }
    )


def _telemetry_files(harness: Harness) -> tuple[Path, ...]:
    """Return every telemetry file under the application's configured storage directory.

    Args:
        harness: The served application.

    Returns:
        The files a trace sink would have written. Empty proves the `off` sink discarded each event,
        so no record escaped to a second surface a log capture would not see.
    """
    configured = harness.engine.url.database
    assert configured is not None
    storage = Path(configured).parent / "private"
    if not storage.exists():
        return ()
    return tuple(sorted(path for path in storage.rglob("*") if path.is_file()))


# --- The scope difference: the profile outlives the journey ---------------------------------------


def test_deleting_the_journey_leaves_the_owner_profile_readable_and_still_private(
    harness: Harness,
) -> None:
    """A journay deletion removes every journey document and leaves the owner profile untouched.

    This is the pair the card asks for and the reason the two scopes are separate resources. The
    deletion is driven through the real adapter, because the deletion card owns that write and the
    route that will carry it is not mounted; what this test asserts is the isolation, not the
    receipt.

    Args:
        harness: The served application, the actors and A's material.
    """
    a_journey_scope = Scope(owner_id=A_OWNER, journey_id=A_JOURNEY)
    a_owner_scope = Scope(owner_id=A_OWNER, journey_id=None)
    b_rows_before = _owner_rows(harness.engine, B_OWNER)
    profile_before = _profile_document(harness.engine, A_OWNER)
    a_read_before = _get(harness.client, harness.a, PROFILE_ADDRESS)
    assert a_read_before.status_code == 200, a_read_before.text
    journey_documents = (
        _journey_address(A_JOURNEY, "/goal"),
        _journey_address(A_JOURNEY, "/goal-gap"),
        _journey_address(A_JOURNEY, "/path"),
        _journey_address(A_JOURNEY, "/path/progress"),
    )
    addresses_before = [_get(harness.client, harness.a, address) for address in journey_documents]
    for response in addresses_before:
        assert response.status_code == 200, response.text

    receipt = SqliteJourneyDeletionStore(harness.engine).delete_journey(
        a_journey_scope, 1, deleted_at=SEEDED_AT
    )
    assert receipt.journey_id == A_JOURNEY

    # Every journey-scoped read now answers the refusal an unknown journey answers, and the two
    # refusals are the same bytes.
    for address in journey_documents:
        gone = _get(harness.client, harness.a, address)
        unknown = _get(harness.client, harness.a, address.replace(A_JOURNEY, UNKNOWN_JOURNEY))
        assert gone.status_code == NOT_FOUND_STATUS, (address, gone.text)
        assert gone.content == unknown.content, address
    # The store's own journey-scoped keys are gone too, not merely hidden from the routes.
    goals = SqliteGoalStore(harness.engine, clock=_FixedClock())
    assert _failure_bytes(lambda: goals.current(a_journey_scope)) == _failure_bytes(
        lambda: goals.current(Scope(owner_id=A_OWNER, journey_id=UNKNOWN_JOURNEY_OTHER))
    )

    # The profile is owner-scoped, so the journey deletion never reached it: A still reads the same
    # document, byte for byte, and the store still holds the same row.
    after = _get(harness.client, harness.a, PROFILE_ADDRESS)
    assert after.status_code == 200, after.text
    assert after.content == a_read_before.content
    assert _profile_document(harness.engine, A_OWNER) == profile_before
    assert SqliteSkillProfileStore(harness.engine).current(a_owner_scope).version == (
        harness.material.profile_version
    )

    # And the profile is still owner-scoped after the deletion: B cannot read A's document, and the
    # absence a third owner sees is unchanged.
    b_profile_after = _get(harness.client, harness.b, PROFILE_ADDRESS)
    assert b_profile_after.status_code == 200, b_profile_after.text
    assert b_profile_after.content != after.content
    assert _get(harness.client, harness.c, PROFILE_ADDRESS).status_code == NOT_FOUND_STATUS
    # B's rows are untouched by A's deletion, in every owner-filtered table.
    assert _owner_rows(harness.engine, B_OWNER) == b_rows_before
