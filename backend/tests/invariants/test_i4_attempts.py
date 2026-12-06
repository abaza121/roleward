"""I4.01: submitting an immutable attempt against the frozen lesson and rubric versions.

Each test pins one clause of the card:

* **Expected versions.** The submitter names the lesson version and the rubric version it saw. A
  stale one is refused with `STALE_VERSION` naming both values, and nothing is written: no attempt
  row and no replay guard.
* **Bounded response text.** The response is normalised once and refused — never truncated — when it
  is empty, whitespace-only or over the documented ceiling, and the ceiling applies to the stored
  text rather than the raw bytes.
* **Attempt numbering.** The first attempt of an activity is 1, a retry is the next ordinal, and a
  replay under the same replay key returns the original attempt with no second row.
* **Immutability.** A later submission never mutates an older attempt row: every attempt is record
  version 1 of its own identifier, nothing is superseded, and the operation issues no UPDATE or
  DELETE statement.
* **Assistance classification.** The attempt records whether it was independent or assisted
  (`none`/`assisted`/`reference`), an unrecorded level is refused, and only `none` maps to the
  independent level I4.03 will read.
* **Code is text, a link is an unassessed artefact.** A pasted code block round-trips as text with
  no execution event, a submitted link is stored as text and never fetched, and neither module this
  card adds can import an interpreter, a shell or a network client.
* **Scope.** An attempt against a foreign session, a foreign activity or a session of another
  activity is denied identically to a missing one, and nothing is written.

Everything is synthetic and offline. The lesson rows are committed directly through the I3.05 lesson
store so the submission runs with no model call at all; the scripted gateway is never built here.
Databases are real migrated files copied from the session template, so attempts, lessons and the
replay guard run under the same WAL, foreign-key, transaction and hash rules as the demo deployment.
Timestamps, identifiers and the replay keys are fixed, so a rerun cannot change a stored value.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Callable, Generator, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, event, func, insert, select

from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.assessment import Attempt
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import (
    DEMONSTRATION_METHODS,
    INDEPENDENT_ASSISTANCE_LEVELS,
    AssistanceLevel,
    EvidenceMethod,
)
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    ObjectiveId,
    RubricId,
    RunId,
    SessionId,
)
from roleward.engine.contracts.notebook import (
    Lesson,
    LessonSourcePackStatus,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import normalise_source_text
from roleward.engine.ports.store import NotFoundFailure, RecordType
from roleward.engine.runtime.assessment import (
    ASSISTANCE_CLASSIFICATIONS,
    MAX_ATTEMPT_RESPONSE_CHARS,
    AssistanceClassification,
    AttemptCommit,
    AttemptStore,
    SubmittedAttempt,
    attempt_can_demonstrate,
    attempt_request_hash,
    bounded_response,
    classify_assistance,
    submission_method,
    submit_attempt,
)
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.operation_registry import (
    SUBMIT_ATTEMPT,
    SubmitAttemptPayload,
)

#: The two synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i4-attempts"
OTHER_OWNER: Final[str] = "owner:i4-attempts-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000601"
SECOND_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000602"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000603"

#: The two activities, their objectives and their frozen rubrics.
ACTIVITY_IDEMPOTENCY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000611"
ACTIVITY_DI: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000612"
OBJECTIVE_IDEMPOTENCY: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_DI: Final[ObjectiveId] = "objective:di-lifetimes"
RUBRIC_IDEMPOTENCY: Final[RubricId] = "rubric:api-idempotency-written-answer"
RUBRIC_DI: Final[RubricId] = "rubric:di-lifetimes-registration"

#: The frozen rubric version the lesson pins and every submission names.
RUBRIC_VERSION: Final[str] = "api-idempotency-v1"

#: The revised rubric version a later record version carries.
REVISED_RUBRIC_VERSION: Final[str] = "api-idempotency-v2"

#: The sessions the attempts are submitted in.
SESSION_IDEMPOTENCY: Final[SessionId] = "session:0190f3a0-0000-7000-8000-000000000621"
SESSION_DI: Final[SessionId] = "session:0190f3a0-0000-7000-8000-000000000622"
FOREIGN_SESSION: Final[SessionId] = "session:0190f3a0-0000-7000-8000-000000000623"
UNKNOWN_SESSION: Final[SessionId] = "session:0190f3a0-0000-7000-8000-000000000624"
UNKNOWN_ACTIVITY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000613"

#: The frozen pack references the lesson rows pin.
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-000000000631"
OTHER_PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-000000000632"

#: The operation run that made the submission, and the caller-chosen replay keys.
RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000641"
REPLAY_KEY: Final[str] = "replay-idempotency-answer-1"
SECOND_REPLAY_KEY: Final[str] = "replay-idempotency-answer-2"

#: The one instant every stored row is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: A plausible written answer; its exact text is asserted back byte for byte.
WRITTEN_ANSWER: Final[str] = (
    "The request key is stored with the outcome in one durable table, and the write and the stored "
    "outcome share a single transaction. A duplicate request reads the stored outcome instead of "
    "running the effect twice. If the shared store is unavailable the request fails explicitly "
    "rather than applying a second effect."
)

#: A pasted code block, including a shell call that must never run.
CODE_ANSWER: Final[str] = (
    "Here is the write path I would use:\n\n"
    "```python\n"
    "import os\n\n"
    'os.system("echo this line must never run")\n'
    "```\n"
)

#: A submission that is exactly one absolute URL, so it is an artefact reference.
LINK_ANSWER: Final[str] = "https://example.invalid/synthetic/idempotent-write-path"

#: A written answer that quotes a URL inside its prose.
PROSE_WITH_URL: Final[str] = (
    "I compared my design with https://example.invalid/reference and kept the durable uniqueness "
    "constraint, because a process-local flag cannot coordinate two instances."
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: The two modules this card adds, which the static execution check parses.
ADDED_MODULES: Final[tuple[Path, ...]] = (
    BACKEND_ROOT / "roleward" / "engine" / "runtime" / "assessment.py",
    BACKEND_ROOT / "roleward" / "adapters" / "persistence" / "assessment.py",
)

#: Module roots that would make executing or fetching a submission possible.
FORBIDDEN_IMPORT_ROOTS: Final[frozenset[str]] = frozenset(
    {
        "ctypes",
        "http",
        "httpx",
        "requests",
        "shlex",
        "socket",
        "subprocess",
        "urllib",
        "webbrowser",
    }
)

#: Builtins that would compile or run the submitted text.
FORBIDDEN_BUILTINS: Final[frozenset[str]] = frozenset({"compile", "eval", "exec", "__import__"})

#: SQL statement prefixes a submission may issue: reads and the two inserts.
ALLOWED_STATEMENT_PREFIXES: Final[tuple[str, ...]] = (
    "BEGIN",
    "COMMIT",
    "ROLLBACK",
    "SELECT",
    "INSERT",
    "PRAGMA",
)

#: Callable the operation mints attempt identifiers through.
type AttemptMinter = Callable[[], AttemptId]

#: Audit events that would mean a submission was fetched or executed during the block.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = (
    "socket.",
    "subprocess.",
    "os.system",
    "os.exec",
    "os.spawn",
    "ctypes.",
)


@dataclass(frozen=True, slots=True)
class Seed:
    """The committed records and lessons every attempt test reads.

    Attributes:
        activity: The activity the submissions answer.
        other_activity: A second activity of the same journey, used to prove a session cannot be
            reused across activities.
        rubric: The frozen rubric the activity's lesson pins.
        lesson: The lesson row the submissions must answer.
        session: The session the submissions are submitted in.
    """

    activity: Activity
    other_activity: Activity
    rubric: Rubric
    lesson: Lesson
    session: StudySession


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scope() -> Scope:
    """Return the journey-scoped authorisation every submission is made under.

    Returns:
        The owner and journey the seeded records belong to.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def second_journey_scope() -> Scope:
    """Return a second journey of the same owner, so a replay key can be tested across journeys.

    Returns:
        An owner-scoped-below journey whose records are disjoint from the seeded journey.
    """
    return Scope(owner_id=OWNER, journey_id=SECOND_JOURNEY)


@pytest.fixture()
def other_scope() -> Scope:
    """Return a scope this journey's records are not visible in.

    Returns:
        Another owner's journey scope, used to prove no read is an existence oracle.
    """
    return Scope(owner_id=OTHER_OWNER, journey_id=OTHER_JOURNEY)


@pytest.fixture()
def records(engine: Engine) -> SqliteRecordStore:
    """Build the scoped record store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The store every record read and write goes through.
    """
    return SqliteRecordStore(engine)


@pytest.fixture()
def lessons(engine: Engine) -> SqliteLessonStore:
    """Build the lesson store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The I3.05 adapter the submission reads its frozen lesson through.
    """
    return SqliteLessonStore(engine)


@pytest.fixture()
def attempts(engine: Engine) -> SqliteAttemptStore:
    """Build the attempt store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the submission commits and reads attempts through.
    """
    return SqliteAttemptStore(engine)


@pytest.fixture()
def attempt_ids() -> Iterator[AttemptMinter]:
    """Yield one fresh `attempt:<uuid7>` identifier per call, so a rerun is byte-identical.

    Yields:
        The next identifier of a fixed sequence inside the test's own UUIDv7 space.
    """
    sequence = {"next": 0}

    def mint() -> AttemptId:
        """Mint the next fixed attempt identifier.

        Returns:
            The next `attempt:<uuid7>` value.
        """
        sequence["next"] += 1
        return f"attempt:0190f3a0-4000-7000-8000-{sequence['next']:012d}"

    yield mint


@pytest.fixture()
def seed(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> Seed:
    """Seed the owners, journeys, records, sessions and the frozen lesson version.

    Args:
        engine: This test's engine.
        scope: The journey the records belong to.
        records: The scoped record store.
        lessons: The lesson store the lesson version is committed through.

    Returns:
        The seeded activity, other activity, rubric, lesson and session.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        # The owner keeps one active journey at a time (`uq_journeys_one_active`), so the second
        # journey this suite reuses one replay key across is stored as archived.
        for journey_id, owner_id, status, title in (
            (JOURNEY, OWNER, "active", "Synthetic I4 attempt journey"),
            (SECOND_JOURNEY, OWNER, "archived", "Synthetic I4 archived journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "active", "Synthetic I4 other journey"),
        ):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status=status,
                    title=title,
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360, 360],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )

    objectives = _objectives()
    activities = _activities()
    rubrics = _rubrics(RUBRIC_VERSION)
    for objective in objectives:
        records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    for activity in activities:
        records.put(scope, activity.id, activity, created_at=FIXED_TIME, expected_version=None)
    for rubric in rubrics:
        records.put(scope, rubric.id, rubric, created_at=FIXED_TIME, expected_version=None)

    lesson = _lesson(activity_id=ACTIVITY_IDEMPOTENCY, version=1, rubric_version=RUBRIC_VERSION)
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=lesson,
            rubric_id=RUBRIC_IDEMPOTENCY,
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=None,
            created_at=FIXED_TIME,
        ),
    )
    session = _session(SESSION_IDEMPOTENCY, ACTIVITY_IDEMPOTENCY)
    other_session = _session(SESSION_DI, ACTIVITY_DI)
    foreign_session = _session(FOREIGN_SESSION, ACTIVITY_IDEMPOTENCY)
    records.put(scope, session.id, session, created_at=FIXED_TIME, expected_version=None)
    records.put(
        scope, other_session.id, other_session, created_at=FIXED_TIME, expected_version=None
    )
    records.put(
        Scope(owner_id=OTHER_OWNER, journey_id=OTHER_JOURNEY),
        foreign_session.id,
        foreign_session,
        created_at=FIXED_TIME,
        expected_version=None,
    )
    return Seed(
        activity=activities[0],
        other_activity=activities[1],
        rubric=rubrics[0],
        lesson=lesson,
        session=session,
    )


def _objectives() -> tuple[LearningObjective, LearningObjective]:
    """Build the two reviewed objectives the activities advance.

    Returns:
        The idempotency objective and the dependency-injection objective, both at version 1.
    """
    idempotency = LearningObjective(
        id=OBJECTIVE_IDEMPOTENCY,
        target_id="skill:api-idempotency",
        observable_action=(
            "Design a write path that answers a repeated request from a stored outcome."
        ),
        depth="apply",
        essential=True,
        evidence_criteria=(
            "The request key survives a restart and is visible to more than one instance.",
            "A duplicate request receives the stored outcome instead of a second effect.",
        ),
        version=1,
    )
    di_lifetimes = LearningObjective(
        id=OBJECTIVE_DI,
        target_id="concept:service-lifetimes",
        observable_action=(
            "Choose a service lifetime for two registrations and explain what it shares."
        ),
        depth="explain and apply",
        essential=False,
        evidence_criteria=("Each registration names one lifetime and the state it gives it.",),
        version=1,
    )
    return idempotency, di_lifetimes


def _activities() -> tuple[Activity, Activity]:
    """Build the two activities a submission can answer.

    Returns:
        The idempotency activity and the DI activity.
    """
    idempotency = Activity(
        id=ACTIVITY_IDEMPOTENCY,
        title="Design the idempotent write path",
        activity_type="project",
        objective_ids=(OBJECTIVE_IDEMPOTENCY,),
        minutes=90,
        deliverable="A written design of the request key, transaction boundary and replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )
    di_lifetimes = Activity(
        id=ACTIVITY_DI,
        title="Choose service lifetimes for two registrations",
        activity_type="project",
        objective_ids=(OBJECTIVE_DI,),
        minutes=60,
        deliverable="A written lifetime choice for a cache and a unit of work.",
        rationale="Lifetime safety is the next documented gap for the journey.",
    )
    return idempotency, di_lifetimes


def _rubrics(version: str) -> tuple[Rubric, Rubric]:
    """Build the two frozen rubrics the activities are judged against.

    Args:
        version: Independent rubric version string the idempotency rubric carries.

    Returns:
        The idempotency written-answer rubric and the DI registration rubric.
    """
    idempotency = _rubric(
        activity_id=ACTIVITY_IDEMPOTENCY,
        rubric_id=RUBRIC_IDEMPOTENCY,
        statements=(
            "A durable, shared request key survives a restart.",
            "The stored outcome is replayed for a duplicate request.",
            "The failure boundary is stated for an unavailable shared store.",
        ),
        version=version,
    )
    di_lifetimes = _rubric(
        activity_id=ACTIVITY_DI,
        rubric_id=RUBRIC_DI,
        statements=("One lifetime is chosen for each registration.",),
        version="di-lifetimes-v1",
    )
    return idempotency, di_lifetimes


def _rubric(
    *, activity_id: ActivityId, rubric_id: RubricId, statements: Sequence[str], version: str
) -> Rubric:
    """Build one frozen rubric from public criterion statements.

    Args:
        activity_id: Activity the rubric judges.
        rubric_id: Canonical `rubric:<slug>` identifier.
        statements: Criterion statements, in rubric order.
        version: Independent rubric version string.

    Returns:
        A rubric whose observable evidence restates each statement.
    """
    criteria = tuple(
        RubricCriterion(
            id=f"rubric:criterion-{index}",
            statement=statement,
            observable_evidence=statement,
            required=True,
            critical=False,
        )
        for index, statement in enumerate(statements, start=1)
    )
    return Rubric(id=rubric_id, activity_id=activity_id, version=version, criteria=criteria)


def _lesson(*, activity_id: ActivityId, version: int, rubric_version: str) -> Lesson:
    """Build one frozen lesson version for the idempotency activity.

    Args:
        activity_id: Activity the lesson teaches.
        version: Lesson version to carry.
        rubric_version: Rubric version the lesson pins.

    Returns:
        A ready-pack lesson with a body and an exercise, and no citations for the synthetic text.
    """
    return Lesson(
        activity_id=activity_id,
        version=version,
        pack=SourcePackRef(pack_id=PACK_ID, version=1),
        objective_id=OBJECTIVE_IDEMPOTENCY,
        objective_version=1,
        rubric_version=rubric_version,
        body=(
            "# Idempotent write paths\n\n"
            "A repeated request must return the outcome of the first one instead of running the "
            "effect again. The request key and the outcome live in one durable, shared store.\n"
        ),
        exercise=(
            "Explain how your write path answers a duplicate request from two instances, and state "
            "what happens when the shared store is unavailable."
        ),
    )


def _session(session_id: SessionId, activity_id: ActivityId) -> StudySession:
    """Build one resumable study session for an activity.

    Args:
        session_id: `session:<uuid7>` identifier to carry.
        activity_id: Activity the session works on.

    Returns:
        An active session pinning the lesson and pack version the activity holds.
    """
    return StudySession(
        id=session_id,
        activity_id=activity_id,
        lesson_version=1,
        pack=SourcePackRef(pack_id=PACK_ID, version=1),
        status=StudySessionStatus.ACTIVE,
    )


def _payload(**overrides: object) -> SubmitAttemptPayload:
    """Build the registered `submit_attempt` payload for this card's synthetic submission.

    Args:
        **overrides: Fields to replace on the default payload, for example a stale version or a
            different response.

    Returns:
        The validated payload.
    """
    document: dict[str, object] = {
        "replay_key": REPLAY_KEY,
        "activity_id": ACTIVITY_IDEMPOTENCY,
        "session_id": SESSION_IDEMPOTENCY,
        "lesson_version": 1,
        "rubric_id": RUBRIC_IDEMPOTENCY,
        "rubric_version": RUBRIC_VERSION,
        "response": WRITTEN_ANSWER,
        "assistance": AssistanceLevel.UNASSISTED,
    }
    document.update(overrides)
    return SubmitAttemptPayload.model_validate(document)


def _submit(
    scope: Scope,
    payload: SubmitAttemptPayload,
    *,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    mint: AttemptMinter,
    run_id: RunId = RUN_ID,
    instant: datetime = FIXED_TIME,
) -> SubmittedAttempt:
    """Call the submission operation with this module's fixed clock, run and identifier factory.

    Args:
        scope: Journey-scoped authorisation.
        payload: Registered submission payload.
        records: Scoped record store.
        lessons: The I3.05 lesson store.
        attempts: The attempt store.
        mint: Callable minting the next attempt identifier.
        run_id: Operation run identifier recorded on the replay guard.
        instant: Commit instant from the fixed test clock.

    Returns:
        The operation result.
    """
    return submit_attempt(
        scope,
        payload,
        run_id=run_id,
        records=records,
        lessons=lessons,
        attempts=attempts,
        clock=lambda: instant,
        new_attempt_id=mint,
    )


def _attempt_rows(engine: Engine, scope: Scope) -> list[dict[str, object]]:
    """Read every stored attempt row of one journey, in identifier order.

    Args:
        engine: This test's engine.
        scope: Journey whose attempt rows are read.

    Returns:
        One mapping per row with the columns an immutability assertion needs.
    """
    statement = (
        select(
            RECORDS.c.record_id,
            RECORDS.c.version,
            RECORDS.c.payload,
            RECORDS.c.content_hash,
            RECORDS.c.superseded_by,
        )
        .where(
            RECORDS.c.record_type == RecordType.ATTEMPT.value,
            RECORDS.c.owner_id == scope.owner_id,
            RECORDS.c.journey_id == scope.journey_id,
        )
        .order_by(RECORDS.c.record_id)
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(statement).mappings()]


def _record_count(engine: Engine, record_type: RecordType, scope: Scope) -> int:
    """Count the stored rows of one record type inside one journey.

    Args:
        engine: This test's engine.
        record_type: Record type to count.
        scope: Journey whose rows are counted.

    Returns:
        The number of stored rows, including superseded versions.
    """
    statement = (
        select(func.count())
        .select_from(RECORDS)
        .where(
            RECORDS.c.record_type == record_type.value,
            RECORDS.c.owner_id == scope.owner_id,
            RECORDS.c.journey_id == scope.journey_id,
        )
    )
    with engine.connect() as connection:
        return int(connection.execute(statement).scalar_one())


def _receipt_rows(engine: Engine, scope: Scope) -> list[dict[str, object]]:
    """Read every replay-guard row this owner's submissions wrote.

    Args:
        engine: This test's engine.
        scope: Owner whose replay guards are read.

    Returns:
        One mapping per row with the columns a replay assertion needs.
    """
    statement = (
        select(
            IDEMPOTENCY_KEYS.c.key,
            IDEMPOTENCY_KEYS.c.request_hash,
            IDEMPOTENCY_KEYS.c.response_hash,
            IDEMPOTENCY_KEYS.c.run_id,
        )
        .where(
            IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
            IDEMPOTENCY_KEYS.c.operation == SUBMIT_ATTEMPT,
        )
        .order_by(IDEMPOTENCY_KEYS.c.key)
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(statement).mappings()]


@contextmanager
def _statement_recorder(engine: Engine) -> Generator[list[str]]:
    """Record every SQL statement the engine executes while the block runs.

    Yields:
        The list the listener appends to; the listener is removed when the block exits.
    """
    statements: list[str] = []

    def record(
        connection: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        """Record one executed statement.

        Args:
            connection: Connection the statement ran on; unused.
            cursor: Cursor the statement ran through; unused.
            statement: SQL text SQLAlchemy sent.
            parameters: Bound parameters; unused.
            context: Execution context; unused.
            executemany: Whether the statement ran for many parameter sets; unused.
        """
        del connection, cursor, parameters, context, executemany
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


@contextmanager
def _effect_recorder() -> Generator[list[str]]:
    """Record fetch and process-execution audit events while the block runs.

    Yields:
        The list the hook appends to. `sys.addaudithook` cannot be removed once installed, so the
        hook stays for the session and records nothing outside this block.
    """
    events: list[str] = []
    active = {"recording": True}

    def observe(event: str, args: tuple[object, ...]) -> None:
        """Record one audit event whose name has a watched prefix.

        Args:
            event: Audit event name.
            args: Event arguments, ignored: the name is the whole signal for these prefixes.
        """
        del args
        if active["recording"] and any(
            event.startswith(prefix) for prefix in EFFECT_EVENT_PREFIXES
        ):
            events.append(event)

    sys.addaudithook(observe)
    try:
        yield events
    finally:
        active["recording"] = False


def test_the_first_attempt_is_number_one_and_stored_immutably(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A first submission commits one attempt at ordinal 1, version 1, naming its pins."""
    result = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert result.replayed is False
    assert result.attempt.attempt_number == 1
    assert result.attempt.activity_id == seed.activity.id
    assert result.attempt.session_id == seed.session.id
    assert result.attempt.lesson_version == seed.lesson.version
    assert result.attempt.rubric_id == seed.rubric.id
    assert result.attempt.rubric_version == seed.rubric.version
    assert result.attempt.submitted_at == FIXED_TIME
    assert result.attempt.response == WRITTEN_ANSWER

    rows = _attempt_rows(engine, scope)
    assert len(rows) == 1
    assert rows[0]["version"] == 1
    assert rows[0]["superseded_by"] is None
    assert attempts.stored_attempt(scope, result.attempt.id) == result.attempt


def test_a_retry_with_a_new_key_is_the_next_attempt_number(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A second submission of the same activity is ordinal 2, not a rewrite of ordinal 1."""
    first = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )
    second = _submit(
        scope,
        _payload(replay_key=SECOND_REPLAY_KEY),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert (first.attempt.attempt_number, second.attempt.attempt_number) == (1, 2)
    assert first.attempt.id != second.attempt.id
    assert attempts.latest_attempt_number(scope, seed.activity.id) == 2


def test_the_commit_guard_refuses_an_ordinal_a_concurrent_submission_took(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The commit re-reads the ordinal under the write lock, so a stale claim writes nothing."""
    first = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )
    contender = Attempt(
        id="attempt:0190f3a0-4000-7000-8000-000000000901",
        activity_id=ACTIVITY_IDEMPOTENCY,
        session_id=SESSION_IDEMPOTENCY,
        lesson_version=1,
        rubric_id=RUBRIC_IDEMPOTENCY,
        rubric_version=RUBRIC_VERSION,
        attempt_number=1,
        response="A concurrent answer claiming the ordinal the first submission took.",
        assistance=AssistanceLevel.UNASSISTED,
        submitted_at=FIXED_TIME,
    )

    with pytest.raises(ConflictFailure) as refused:
        attempts.commit_attempt(
            scope,
            AttemptCommit(
                attempt=contender,
                replay_key="concurrent-ordinal-claim",
                request_hash="a" * 64,
                run_id=RUN_ID,
                expected_attempt_number=1,
                created_at=FIXED_TIME,
            ),
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert refused.value.details == {
        "field": "attempt_number",
        "expected_version": 1,
        "actual_version": 2,
    }
    assert len(_attempt_rows(engine, scope)) == 1
    assert attempts.stored_attempt(scope, first.attempt.id) == first.attempt


def test_a_session_on_another_lesson_version_cannot_take_the_attempt(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A session that opened another lesson version cannot take an answer naming this one."""
    revised = _commit_revised_lesson(scope, seed, lessons)

    with pytest.raises(ConflictFailure) as refused:
        _submit(
            scope,
            _payload(lesson_version=revised.version),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert f"lesson version {seed.session.lesson_version}" in refused.value.message
    assert f"lesson version {revised.version}" in refused.value.message
    assert _attempt_rows(engine, scope) == []


def test_a_replay_returns_the_original_attempt_without_a_second_row(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """One replay key with one submission commits once and then returns that attempt."""
    first = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )
    replay = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert replay.replayed is True
    assert replay.attempt == first.attempt
    assert len(_attempt_rows(engine, scope)) == 1
    receipts = _receipt_rows(engine, scope)
    assert len(receipts) == 1
    assert receipts[0]["key"] == REPLAY_KEY
    assert receipts[0]["response_hash"] == first.attempt.id
    assert receipts[0]["run_id"] == RUN_ID


def test_a_changed_submission_under_one_key_is_an_idempotency_conflict(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The same replay key with different text is refused and leaves the original untouched."""
    first = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    with pytest.raises(ConflictFailure) as refused:
        _submit(
            scope,
            _payload(response="A different explanation under the same key."),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert len(_attempt_rows(engine, scope)) == 1
    assert attempts.stored_attempt(scope, first.attempt.id) == first.attempt


def test_a_replay_under_another_journeys_scope_is_a_conflict(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    second_journey_scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The digest binds the journey, so one key cannot replay another journey's attempt."""
    _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    with pytest.raises(ConflictFailure) as refused:
        _submit(
            second_journey_scope,
            _payload(),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert _attempt_rows(engine, second_journey_scope) == []


def test_a_stale_lesson_version_is_refused_with_both_versions_and_writes_nothing(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A submission naming a lesson version the activity no longer holds names both and writes 0."""
    with pytest.raises(ConflictFailure) as refused:
        _submit(
            scope,
            _payload(lesson_version=2),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert "lesson version 2" in refused.value.message
    assert f"lesson version {seed.lesson.version}" in refused.value.message
    assert refused.value.details == {
        "field": "lesson_version",
        "expected_version": 2,
        "actual_version": seed.lesson.version,
    }
    assert _attempt_rows(engine, scope) == []
    assert _receipt_rows(engine, scope) == []


def _commit_revised_lesson(scope: Scope, seed: Seed, lessons: SqliteLessonStore) -> Lesson:
    """Commit lesson version 2 with the same rubric version, as a pack refresh does.

    Args:
        scope: Journey-scoped authorisation.
        seed: The seeded lesson version 1 the revision supersedes.
        lessons: The I3.05 lesson store the revision is committed through.

    Returns:
        The committed lesson version 2.
    """
    revised = _lesson(
        activity_id=seed.activity.id,
        version=seed.lesson.version + 1,
        rubric_version=seed.lesson.rubric_version,
    )
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=revised,
            rubric_id=RUBRIC_IDEMPOTENCY,
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=seed.lesson.version,
            created_at=FIXED_TIME,
        ),
    )
    return revised


def test_a_replay_still_answers_after_the_lesson_moved_on(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A retry returns the original attempt even though a newer lesson version now exists."""
    first = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )
    _commit_revised_lesson(scope, seed, lessons)

    replay = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert replay.replayed is True
    assert replay.attempt == first.attempt
    assert replay.attempt.lesson_version == 1


def test_a_superseded_lesson_version_is_refused_after_a_revision(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """After a revision, a new answer against the older lesson names both versions and writes 0."""
    revised = _commit_revised_lesson(scope, seed, lessons)

    with pytest.raises(ConflictFailure) as refused:
        _submit(
            scope,
            _payload(replay_key=SECOND_REPLAY_KEY),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert f"lesson version {seed.lesson.version}" in refused.value.message
    assert f"lesson version {revised.version}" in refused.value.message
    assert _attempt_rows(engine, scope) == []


def test_a_stale_rubric_version_is_refused_with_both_versions_and_writes_nothing(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A submission naming another rubric version names both and writes nothing."""
    with pytest.raises(ConflictFailure) as refused:
        _submit(
            scope,
            _payload(rubric_version="api-idempotency-v0"),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert "api-idempotency-v0" in refused.value.message
    assert RUBRIC_VERSION in refused.value.message
    assert _attempt_rows(engine, scope) == []
    assert _receipt_rows(engine, scope) == []


def test_a_revised_rubric_makes_the_frozen_lesson_stale(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A rubric revised after the lesson froze refuses the answer until the lesson is rebuilt."""
    revised, _ = _rubrics(REVISED_RUBRIC_VERSION)
    records.put(
        scope,
        revised.id,
        revised,
        created_at=FIXED_TIME,
        expected_version=1,
    )

    with pytest.raises(ConflictFailure) as refused:
        _submit(
            scope,
            _payload(rubric_version=REVISED_RUBRIC_VERSION),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert seed.lesson.rubric_version in refused.value.message
    assert REVISED_RUBRIC_VERSION in refused.value.message
    assert _attempt_rows(engine, scope) == []


def test_a_rubric_for_another_activity_is_an_unknown_reference(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A rubric record the lesson did not freeze cannot judge this answer."""
    with pytest.raises(ValidationFailure) as refused:
        _submit(
            scope,
            _payload(rubric_id=RUBRIC_DI, rubric_version="di-lifetimes-v1"),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert refused.value.details == {"record_id": RUBRIC_DI, "field": "rubric_id"}
    assert _attempt_rows(engine, scope) == []


@pytest.mark.parametrize("response", ["", " ", "   \n\t  \r\n "])
def test_an_empty_or_whitespace_only_response_is_a_typed_refusal(response: str) -> None:
    """An answer of spaces asserts nothing, so both boundaries refuse it as a document defect."""
    with pytest.raises(ValidationError):
        _payload(response=response)

    with pytest.raises(ValidationFailure) as refused:
        bounded_response(response)

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert refused.value.details == {"field": "response"}


def test_an_over_long_response_is_refused_rather_than_truncated(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """One code point over the ceiling is a refusal carrying the limit, never a shorter answer."""
    with pytest.raises(ValidationFailure) as refused:
        _submit(
            scope,
            _payload(response="x" * (MAX_ATTEMPT_RESPONSE_CHARS + 1)),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert refused.value.details == {
        "field": "response",
        "limit": MAX_ATTEMPT_RESPONSE_CHARS,
    }
    assert _attempt_rows(engine, scope) == []


def test_the_ceiling_applies_to_the_normalised_response(
    seed: Seed,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A submission is bounded after normalisation, and exactly at the ceiling is accepted."""
    # Each part is 9,999 characters plus one CRLF pair: 20,002 raw code points become exactly
    # 20,000 stored ones, so the bound is applied after normalisation and not to the bytes sent.
    raw = ("x" * (MAX_ATTEMPT_RESPONSE_CHARS // 2 - 1) + "\r\n") * 2
    assert len(raw) > MAX_ATTEMPT_RESPONSE_CHARS
    assert len(normalise_source_text(raw)) == MAX_ATTEMPT_RESPONSE_CHARS

    result = _submit(
        scope,
        _payload(response=raw),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert len(result.attempt.response) == MAX_ATTEMPT_RESPONSE_CHARS


def test_the_response_is_normalised_once_and_stored_exactly(
    seed: Seed,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """CRLF becomes LF once, and every other code point is stored as submitted."""
    submitted = "first line\r\nsecond line\rthird line\r\n\r\n```\nkeep\r\n```\r\n"
    expected = normalise_source_text(submitted)

    result = _submit(
        scope,
        _payload(response=submitted),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert result.attempt.response == expected
    assert "\r" not in result.attempt.response
    assert expected.endswith("```\n")


@pytest.mark.parametrize(
    ("assistance", "expected"),
    [
        (AssistanceLevel.UNASSISTED, AssistanceClassification.NONE),
        (AssistanceLevel.HINTS, AssistanceClassification.ASSISTED),
        (AssistanceLevel.DIRECT_SOLUTION, AssistanceClassification.REFERENCE),
    ],
)
def test_assistance_classification_maps_three_levels_and_marks_one_independent(
    seed: Seed,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
    assistance: AssistanceLevel,
    expected: AssistanceClassification,
) -> None:
    """The attempt records one of three classifications, and only `none` is independent."""
    result = _submit(
        scope,
        _payload(assistance=assistance),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert result.assistance is expected
    assert result.attempt.assistance is assistance
    assert classify_assistance(result.attempt.assistance) is expected
    independent = expected is AssistanceClassification.NONE
    assert (result.attempt.assistance in INDEPENDENT_ASSISTANCE_LEVELS) is independent
    assert attempt_can_demonstrate(result.attempt) is independent


def test_the_assistance_mapping_is_the_published_three_value_set() -> None:
    """The classification vocabulary, its mapping and the independent set cannot drift apart."""
    assert {member.value for member in AssistanceClassification} == {
        "none",
        "assisted",
        "reference",
    }
    assert set(ASSISTANCE_CLASSIFICATIONS) == {
        AssistanceLevel.UNASSISTED,
        AssistanceLevel.HINTS,
        AssistanceLevel.DIRECT_SOLUTION,
    }
    assert {
        level
        for level, classification in ASSISTANCE_CLASSIFICATIONS.items()
        if classification is AssistanceClassification.NONE
    } == set(INDEPENDENT_ASSISTANCE_LEVELS)


def test_an_unrecorded_assistance_level_is_refused(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """`unknown` records nothing, so the submission is refused rather than guessed at."""
    with pytest.raises(ValidationFailure) as refused:
        _submit(
            scope,
            _payload(assistance=AssistanceLevel.UNKNOWN),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert refused.value.details == {"field": "assistance"}
    assert _attempt_rows(engine, scope) == []


def test_a_pasted_code_block_is_stored_as_text_and_never_executed(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A code block round-trips byte for byte, is labelled static review, and runs nothing."""
    with _effect_recorder() as events:
        result = _submit(
            scope,
            _payload(response=CODE_ANSWER),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert result.attempt.response == CODE_ANSWER
    assert result.method is EvidenceMethod.PASTED_CODE
    assert submission_method(result.attempt) is EvidenceMethod.PASTED_CODE
    assert result.method in DEMONSTRATION_METHODS
    assert events == []
    assert _record_count(engine, RecordType.EVALUATION, scope) == 0
    assert _record_count(engine, RecordType.EVIDENCE, scope) == 0


def test_a_submitted_link_is_an_unassessed_artefact_that_is_never_fetched(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A link is stored as text and never assessed: no fetch, no evaluation and no evidence."""
    with _effect_recorder() as events:
        result = _submit(
            scope,
            _payload(response=LINK_ANSWER),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert result.attempt.response == LINK_ANSWER
    assert result.method is EvidenceMethod.EXTERNAL_ARTEFACT_LINK
    assert result.method not in DEMONSTRATION_METHODS
    assert attempt_can_demonstrate(result.attempt) is False
    assert events == []
    assert _record_count(engine, RecordType.EVALUATION, scope) == 0
    assert _record_count(engine, RecordType.EVIDENCE, scope) == 0


def test_an_inline_url_in_a_written_answer_stays_a_written_explanation(
    seed: Seed,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The whole trimmed response is classified, so prose quoting a URL is not a link submission."""
    result = _submit(
        scope,
        _payload(response=PROSE_WITH_URL),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert result.method is EvidenceMethod.WRITTEN_EXPLANATION
    assert attempt_can_demonstrate(result.attempt) is True


def test_an_older_attempt_is_never_mutated_by_a_later_submission(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A later submission leaves the earlier row byte-identical at record version 1."""
    first = _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )
    before = _attempt_rows(engine, scope)

    _submit(
        scope,
        _payload(replay_key=SECOND_REPLAY_KEY, response="A corrected explanation."),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    after = _attempt_rows(engine, scope)
    assert len(after) == len(before) + 1
    assert after[: len(before)] == before
    assert attempts.stored_attempt(scope, first.attempt.id) == first.attempt


def test_the_submission_only_inserts_and_never_updates_or_deletes(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """Every statement one submission issues is transaction control, a read or an insert."""
    with _statement_recorder(engine) as statements:
        _submit(
            scope,
            _payload(),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert statements
    for statement in statements:
        assert statement.lstrip().upper().startswith(ALLOWED_STATEMENT_PREFIXES), statement


def test_every_attempt_row_is_version_one_and_never_superseded(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """Three submissions are three identifiers at version 1 with no supersession link."""
    identifiers = [
        _submit(
            scope,
            _payload(replay_key=f"replay-idempotency-answer-{index}", response=f"Answer {index}."),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        ).attempt.id
        for index in range(1, 4)
    ]

    rows = _attempt_rows(engine, scope)
    assert [row["record_id"] for row in rows] == sorted(identifiers)
    assert {row["version"] for row in rows} == {1}
    assert {row["superseded_by"] for row in rows} == {None}
    assert len({row["content_hash"] for row in rows}) == 3


@pytest.mark.parametrize("with_session", [True, False])
def test_the_attempt_stores_its_session_and_activity_association(
    scope: Scope,
    seed: Seed,
    with_session: bool,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The attempt names the activity it answers and the session it was submitted in, if any."""
    result = _submit(
        scope,
        _payload(session_id=SESSION_IDEMPOTENCY if with_session else None),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    assert result.attempt.activity_id == seed.activity.id
    assert result.attempt.session_id == (seed.session.id if with_session else None)


def test_a_foreign_session_and_a_missing_session_are_denied_identically(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A session of another owner raises the same failure as an identifier that never existed."""
    failures: list[NotFoundFailure] = []
    for session_id in (FOREIGN_SESSION, UNKNOWN_SESSION):
        with pytest.raises(NotFoundFailure) as refused:
            _submit(
                scope,
                _payload(session_id=session_id),
                records=records,
                lessons=lessons,
                attempts=attempts,
                mint=attempt_ids,
            )
        failures.append(refused.value)

    assert str(failures[0]) == str(failures[1])
    assert failures[0].details == failures[1].details == {}
    assert _attempt_rows(engine, scope) == []


def test_a_session_for_another_activity_cannot_take_the_attempt(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """A session of this journey working on another activity is denied as if it were missing."""
    with pytest.raises(NotFoundFailure) as refused:
        _submit(
            scope,
            _payload(session_id=SESSION_DI),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert refused.value.details == {}
    assert _attempt_rows(engine, scope) == []


def test_a_foreign_activity_is_denied_identically_to_a_missing_one(
    seed: Seed,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """An activity of another journey and an unknown identifier raise one identical failure."""
    messages: list[str] = []
    for activity_id in (ACTIVITY_IDEMPOTENCY, UNKNOWN_ACTIVITY):
        with pytest.raises(NotFoundFailure) as refused:
            _submit(
                Scope(owner_id=OTHER_OWNER, journey_id=OTHER_JOURNEY),
                _payload(activity_id=activity_id),
                records=records,
                lessons=lessons,
                attempts=attempts,
                mint=attempt_ids,
            )
        messages.append(str(refused.value))

    assert messages[0] == messages[1]


def test_an_activity_without_a_lesson_cannot_take_a_submission(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """An activity whose lesson was never materialised has nothing to submit against."""
    with pytest.raises(NotFoundFailure):
        _submit(
            scope,
            _payload(activity_id=seed.other_activity.id, session_id=None),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )

    assert _attempt_rows(engine, scope) == []


def test_the_submission_digest_stores_no_response_text(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The replay guard holds a digest of the submission, not the answer the learner wrote."""
    payload = _payload()
    _submit(
        scope,
        payload,
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    digest = attempt_request_hash(scope, payload)
    receipt = _receipt_rows(engine, scope)[0]
    assert digest == attempt_request_hash(scope, payload)
    assert digest != attempt_request_hash(scope, _payload(response="A changed answer."))
    assert len(digest) == 64
    assert receipt["request_hash"] == digest
    assert WRITTEN_ANSWER not in digest


def test_a_caller_defect_is_refused_before_any_write(
    seed: Seed,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """An owner-scoped scope, a bad run identifier and a bad factory are caller defects."""
    with pytest.raises(ValueError):
        _submit(
            Scope(owner_id=OWNER, journey_id=None),
            _payload(),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
        )
    with pytest.raises(ValueError):
        _submit(
            scope,
            _payload(),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=attempt_ids,
            run_id="not-a-run-identifier",
        )
    with pytest.raises(ValueError):
        _submit(
            scope,
            _payload(),
            records=records,
            lessons=lessons,
            attempts=attempts,
            mint=lambda: "attempt:call-scoped-1",
        )

    assert _attempt_rows(engine, scope) == []
    assert _receipt_rows(engine, scope) == []


def test_the_attempt_modules_cannot_execute_or_fetch_the_submission() -> None:
    """Neither module this card adds can import an interpreter, a shell or a network client."""
    for path in ADDED_MODULES:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] not in FORBIDDEN_IMPORT_ROOTS, path
            elif isinstance(node, ast.ImportFrom) and node.module is not None:
                assert node.module.split(".")[0] not in FORBIDDEN_IMPORT_ROOTS, path
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in FORBIDDEN_BUILTINS, path
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert not (
                    isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "os"
                    and node.func.attr in {"system", "popen", "execv", "spawnv"}
                ), path


def test_the_attempt_store_reads_the_registered_operation_name(
    engine: Engine,
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    attempt_ids: AttemptMinter,
) -> None:
    """The replay guard is keyed by the registered operation, not by an ad-hoc string."""
    _submit(
        scope,
        _payload(),
        records=records,
        lessons=lessons,
        attempts=attempts,
        mint=attempt_ids,
    )

    receipts = _receipt_rows(engine, scope)
    assert isinstance(attempts, AttemptStore)
    assert SUBMIT_ATTEMPT == "submit_attempt"
    assert [row["key"] for row in receipts] == [REPLAY_KEY]
    assert len(_attempt_rows(engine, scope)) == 1
