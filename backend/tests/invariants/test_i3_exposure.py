"""I3.11: recording exposure and the assistance the next attempt carries.

Each test pins one clause of the card:

* **Three exposures, three events.** A completed reading, a viewed hint and a viewed direct solution
  each append a distinct journal event carrying the session, the activity, the exact lesson and
  objective versions and the recorded time, and nothing else is written.
* **Familiar is the ceiling.** Folding the evidence an exposure can support into the skill
  projection moves a skill to `familiar` at most, however many exposures are recorded and even if a
  completion carried the strongest published aggregate; an exposure never produces `practising` or
  `demonstrated`.
* **Assistance carries forward.** A viewed hint or direct solution records the assistance the next
  attempt on the activity must carry, the next attempt submission reads it through
  `assistance_for_next_attempt`, and a later reading does not erase it. Exposure never mutates an
  earlier attempt: the attempt stored before the hint keeps its version, its assistance and its
  text.
* **Append-only.** A replay of the same exposure key appends no second event, a changed request
  under that key is an `IDEMPOTENCY_CONFLICT`, and the whole operation issues no UPDATE or DELETE
  statement.
* **Scope.** A foreign session and a foreign lesson version are denied identically to a missing one,
  nothing is appended for either, and the event carries no other owner's content.
* **No grading.** The operation creates no criterion result, aggregate, evidence record, attempt,
  evaluation or observation; its payload names no such field.
* **Projection interaction.** A reading exposure folds as `familiar` evidence, and an exposure
  after a `demonstrated` state does not downgrade it: the projection is a fold over evidence, not
  last-write.

Everything is synthetic and offline. Databases are real migrated files copied from the session
template, so events, records and the replay guard run under the same WAL, foreign-key, transaction
and hash rules as the demo deployment. The clock, the event identifiers and the replay keys are
fixed, so a rerun cannot change a stored value, and no model is called: the lesson is committed
through the I3.05 lesson store and the attempts are submitted through the I4.01 operation with a
fixed assistance level.
"""

from __future__ import annotations

from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, event, insert, select

from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sessions import SqliteSessionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import EVENTS, JOURNEYS, LESSONS, OWNERS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.assessment import Attempt
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome, SkillState
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
    can_support_demonstration,
)
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    ObjectiveId,
    RubricId,
    RunId,
    SessionId,
    SkillId,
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
from roleward.engine.ports.store import InvalidDocumentFailure, NotFoundFailure, RecordType
from roleward.engine.runtime.assessment import (
    AssistanceClassification,
    SubmittedAttempt,
    submit_attempt,
)
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure
from roleward.engine.runtime.evidence import (
    AcceptedEvidence,
    ProjectionRecords,
    SkillStateProjection,
    build_skill_state,
)
from roleward.engine.runtime.lesson import (
    LessonCommit,
    lesson_content_hash,
    lesson_manifest_document,
)
from roleward.engine.runtime.operation_registry import SubmitAttemptPayload
from roleward.engine.runtime.session import (
    ASSISTANCE_STRENGTH,
    EXPOSURE_AGGREGATE_TYPE,
    EXPOSURE_ASSISTANCE,
    EXPOSURE_EVENT_TYPE,
    ExposureKind,
    ExposurePayload,
    ExposureRequest,
    ExposureSessionStore,
    RecordedExposure,
    SessionCommit,
    StoredExposure,
    assistance_for_next_attempt,
    exposure_request_hash,
    record_exposure,
    strongest_assistance,
)

#: Synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i3-exposure"
OTHER_OWNER: Final[str] = "owner:i3-exposure-other"
JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-000000000901"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-000000000902"

#: The activity this card records exposures for, and another owner's unrelated activity.
ACTIVITY: Final[ActivityId] = "activity:0190f3a0-4000-7000-8000-0000000009a0"
FOREIGN_ACTIVITY: Final[ActivityId] = "activity:0190f3a0-4000-7000-8000-0000000009b0"

#: The objective and rubric the activity's lesson pins.
OBJECTIVE: Final[ObjectiveId] = "objective:exposure-idempotency"
OTHER_OBJECTIVE: Final[ObjectiveId] = "objective:exposure-other-answer"
SKILL: Final[SkillId] = "skill:api-idempotency"
RUBRIC: Final[RubricId] = "rubric:exposure-idempotency-written-answer"
RUBRIC_VERSION: Final[str] = "1"

#: The frozen pack reference the lesson pins, and the projection scope its evidence is stated at.
PACK_ID: Final[str] = "pack:0190f3a0-4000-7000-8000-0000000009c0"
PROJECTION_SCOPE: Final[str] = "apply"

#: The session this card records exposures in, and the two identifiers a denied call names.
SESSION_ID: Final[SessionId] = "session:0190f3a0-4000-7000-8000-000000000970"
FOREIGN_SESSION: Final[SessionId] = "session:0190f3a0-4000-7000-8000-000000000971"
UNKNOWN_SESSION: Final[SessionId] = "session:0190f3a0-4000-7000-8000-0000000009f0"

#: The other owner's private lesson text, used by the leak assertion.
OTHER_BODY: Final[str] = "## Another learner's private lesson\n\nThis text must not travel."
OTHER_EXERCISE: Final[str] = "Another owner's exercise, which must not leak either."

#: One fixed instant every call in this module records, so a rerun cannot change a stored value.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The pack version the lesson pins and the session may retrieve from.
DEFAULT_PACK: Final[SourcePackRef] = SourcePackRef(pack_id=PACK_ID, version=1)

#: The operation run and replay keys this module's calls use.
RUN_ID: Final[RunId] = "run:0190f3a0-4000-7000-8000-000000000920"
READING_KEY: Final[str] = "exposure-reading-001"
HINT_KEY: Final[str] = "exposure-hint-001"
SOLUTION_KEY: Final[str] = "exposure-solution-001"
REPEAT_KEY: Final[str] = "exposure-reading-002"

#: The one written answer the submission test stores, and its submission replay keys.
WRITTEN_ANSWER: Final[str] = (
    "The request key is stored with the outcome in one durable table, and the write and the stored "
    "outcome share a single transaction. A duplicate request reads the stored outcome instead of "
    "running the effect twice."
)
SUBMISSION_KEY_ONE: Final[str] = "attempt-exposure-answer-1"
SUBMISSION_KEY_TWO: Final[str] = "attempt-exposure-answer-2"
SUBMISSION_KEY_THREE: Final[str] = "attempt-exposure-answer-3"

#: SQL statement prefixes this operation may issue: transaction control, reads and inserts.
ALLOWED_STATEMENT_PREFIXES: Final[frozenset[str]] = frozenset(
    {"BEGIN", "COMMIT", "ROLLBACK", "SELECT", "INSERT", "PRAGMA"}
)


@dataclass(frozen=True, slots=True)
class Seed:
    """The committed records, lesson, session and foreign rows every test reads.

    Attributes:
        activity: The activity the exposures are about.
        objective: The objective its lesson pins.
        rubric: The activity's frozen rubric.
        session: The open session the exposures happen in.
    """

    activity: Activity
    objective: LearningObjective
    rubric: Rubric
    session: StudySession


class _EventIds:
    """A deterministic `event:<uuid7>` source, so a test can name the identifier it expects."""

    def __init__(self, first: int = 1) -> None:
        """Start the sequence at one position.

        Args:
            first: Sequence position of the first identifier.
        """
        self._next = first

    def __call__(self) -> str:
        """Mint the next identifier of the sequence.

        Returns:
            `event:` followed by a UUIDv7 whose last digits encode the sequence position.
        """
        minted = f"event:0190f3a0-4000-7000-8000-0000000008{self._next:02d}"
        self._next += 1
        return minted


class _RunIds:
    """A deterministic `run:<uuid7>` source for the exposure replay guard."""

    def __init__(self, first: int = 1) -> None:
        """Start the sequence at one position.

        Args:
            first: Sequence position of the first identifier.
        """
        self._next = first

    def __call__(self) -> str:
        """Mint the next identifier of the sequence.

        Returns:
            `run:` followed by a UUIDv7 whose last digits encode the sequence position.
        """
        minted = f"run:0190f3a0-4000-7000-8000-0000000009{self._next:02d}"
        self._next += 1
        return minted


class _AttemptIds:
    """A deterministic `attempt:<uuid7>` source for the submissions this module makes."""

    def __init__(self) -> None:
        """Start the sequence at its first position."""
        self._next = 0

    def __call__(self) -> AttemptId:
        """Mint the next identifier of the sequence.

        Returns:
            `attempt:` followed by a UUIDv7 whose last digits encode the sequence position.
        """
        self._next += 1
        return f"attempt:0190f3a0-4000-7000-8000-{self._next:012d}"


def _fixed_clock() -> datetime:
    """Return the one instant every call in this module records.

    Returns:
        The fixed timezone-aware instant.
    """
    return FIXED_TIME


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
def scope(engine: Engine) -> Scope:
    """Seed the two principals and their journeys and return the first journey's scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner and journey every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        for journey_id, owner_id, title in (
            (JOURNEY, OWNER, "Synthetic I3 exposure journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "Synthetic I3 exposure other journey"),
        ):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="active",
                    title=title,
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360, 360],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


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
        The adapter the exact lesson version read goes through.
    """
    return SqliteLessonStore(engine)


@pytest.fixture()
def exposures(engine: Engine) -> SqliteSessionStore:
    """Build the session and exposure adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the session, exposure events and replay guard go through.
    """
    return SqliteSessionStore(engine)


@pytest.fixture()
def attempts(engine: Engine) -> SqliteAttemptStore:
    """Build the attempt store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the carry-forward submissions commit through.
    """
    return SqliteAttemptStore(engine)


@pytest.fixture()
def seed(
    engine: Engine,
    scope: Scope,
    other_scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
) -> Seed:
    """Seed the activity, objective, rubric, lesson, session and the two foreign rows.

    The two foreign rows are what the scope assertions need: another owner's session under their
    own activity, and another owner's lesson row occupying version 3 of this module's activity.
    Version 2 is deliberately left free so the stale-lesson test can commit a visible revision.

    Args:
        engine: This test's engine.
        scope: The journey this module's records belong to.
        other_scope: The other owner's journey.
        records: The scoped record store.
        lessons: The lesson store.
        exposures: The session and exposure adapter.

    Returns:
        The seeded activity, objective, rubric and open session.
    """
    activity = _activity(ACTIVITY, "Design the idempotent write path")
    foreign_activity = _activity(FOREIGN_ACTIVITY, "Another owner's unrelated activity")
    objective = _objective()
    rubric = _rubric()
    other_rubric = _rubric(activity_id=FOREIGN_ACTIVITY, rubric_id="rubric:other-written-answer")
    records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, activity.id, activity, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, rubric.id, rubric, created_at=FIXED_TIME, expected_version=None)
    records.put(
        other_scope,
        foreign_activity.id,
        foreign_activity,
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        other_scope, other_rubric.id, other_rubric, created_at=FIXED_TIME, expected_version=None
    )
    _commit_lesson(lessons, scope, version=1, body=_own_body(), exercise=_own_exercise())
    _insert_foreign_lesson(engine, other_scope, version=3, body=OTHER_BODY, exercise=OTHER_EXERCISE)
    session = _session(SESSION_ID, ACTIVITY)
    foreign_session = _session(FOREIGN_SESSION, FOREIGN_ACTIVITY)
    exposures.create_session(scope, SessionCommit(session=session, created_at=FIXED_TIME))
    exposures.create_session(
        other_scope, SessionCommit(session=foreign_session, created_at=FIXED_TIME)
    )
    return Seed(activity=activity, objective=objective, rubric=rubric, session=session)


def _own_body() -> str:
    """Return this module's lesson body.

    Returns:
        A synthetic lesson body the exposure records are about.
    """
    return "## Idempotent writes\n\nA request key makes a repeated write answer once."


def _own_exercise() -> str:
    """Return this module's lesson exercise.

    Returns:
        The exercise and visible rubric text the learner answers.
    """
    return "Design the request key, the transaction boundary and the replay."


def _activity(activity_id: ActivityId, title: str) -> Activity:
    """Build one synthetic activity.

    Args:
        activity_id: `activity:<uuid7>` identifier.
        title: Human-readable title.

    Returns:
        The activity, at version 1.
    """
    return Activity(
        id=activity_id,
        title=title,
        activity_type="project",
        objective_ids=(OBJECTIVE,),
        minutes=90,
        deliverable="A written design of the request key, transaction boundary and replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )


def _objective() -> LearningObjective:
    """Build the one reviewed objective the activity advances.

    Returns:
        The idempotency objective, at version 1.
    """
    return LearningObjective(
        id=OBJECTIVE,
        target_id=SKILL,
        observable_action=(
            "Design a write path that answers a repeated request from a stored outcome."
        ),
        depth=PROJECTION_SCOPE,
        essential=True,
        evidence_criteria=(
            "The request key survives a restart and is visible to more than one instance.",
            "A duplicate request receives the stored outcome instead of a second effect.",
        ),
        version=1,
    )


def _rubric(*, activity_id: ActivityId = ACTIVITY, rubric_id: RubricId = RUBRIC) -> Rubric:
    """Build one activity's frozen rubric.

    Args:
        activity_id: Activity the rubric judges.
        rubric_id: `rubric:<slug>` identifier the rubric carries.

    Returns:
        The rubric whose criteria judge the activity's written answer.
    """
    statements = (
        "A durable, shared request key survives a restart.",
        "The stored outcome is replayed for a duplicate request.",
    )
    return Rubric(
        id=rubric_id,
        activity_id=activity_id,
        version=RUBRIC_VERSION,
        criteria=tuple(
            RubricCriterion(
                id=f"rubric:criterion-{index}",
                statement=statement,
                observable_evidence=statement,
                required=True,
                critical=False,
            )
            for index, statement in enumerate(statements, start=1)
        ),
    )


def _session(session_id: SessionId, activity_id: ActivityId) -> StudySession:
    """Build one open session for one activity and lesson version 1.

    Args:
        session_id: `session:<uuid7>` identifier.
        activity_id: Activity the session works through.

    Returns:
        The open session the exposures are recorded in.
    """
    return StudySession(
        id=session_id,
        activity_id=activity_id,
        lesson_version=1,
        pack=DEFAULT_PACK,
        status=StudySessionStatus.ACTIVE,
    )


def _commit_lesson(
    lessons: SqliteLessonStore,
    scope: Scope,
    *,
    version: int,
    body: str,
    exercise: str,
    expected_version: int | None = None,
) -> None:
    """Commit one frozen lesson version of this module's activity.

    Args:
        lessons: The lesson store.
        scope: The journey the lesson belongs to.
        version: Lesson version to write.
        body: Lesson body the version carries.
        exercise: Exercise text the version carries.
        expected_version: Version the caller read before writing, or `None` for a first write.
    """
    lesson = Lesson(
        activity_id=ACTIVITY,
        version=version,
        pack=DEFAULT_PACK,
        objective_id=OBJECTIVE,
        objective_version=1,
        rubric_version=RUBRIC_VERSION,
        body=body,
        exercise=exercise,
    )
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=lesson,
            rubric_id=RUBRIC,
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=expected_version,
            created_at=FIXED_TIME,
        ),
    )


def _insert_foreign_lesson(
    engine: Engine, scope: Scope, *, version: int, body: str, exercise: str
) -> None:
    """Insert a lesson row for this module's activity that another owner holds.

    The table's key is `(activity_id, version)`, so a foreign row under this activity identifier
    is the one way to prove the lesson read applies the scope predicate inside its statement rather
    than filtering a fetched row.

    Args:
        engine: This test's engine.
        scope: The other owner's journey the row is written under.
        version: Lesson version the foreign row occupies.
        body: Lesson body the row carries.
        exercise: Exercise text the row carries.
    """
    lesson = Lesson(
        activity_id=ACTIVITY,
        version=version,
        pack=DEFAULT_PACK,
        objective_id=OBJECTIVE,
        objective_version=1,
        rubric_version=RUBRIC_VERSION,
        body=body,
        exercise=exercise,
    )
    manifest = lesson_manifest_document(
        lesson.citations,
        pack_status=LessonSourcePackStatus.READY,
        accepted_limited_pack=False,
        limited_objective_ids=(),
    )
    with engine.begin() as connection:
        connection.execute(
            insert(LESSONS).values(
                activity_id=ACTIVITY,
                version=version,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                pack_id=PACK_ID,
                pack_version=1,
                objective_id=OBJECTIVE,
                objective_version=1,
                rubric_id=RUBRIC,
                rubric_version=RUBRIC_VERSION,
                body=body,
                exercise=exercise,
                citation_manifest=manifest,
                content_hash=lesson_content_hash(body, exercise, manifest),
                created_at=FIXED_TIMESTAMP,
            )
        )


def _record(
    scope: Scope,
    exposures: ExposureSessionStore,
    lessons: SqliteLessonStore,
    *,
    kind: ExposureKind = ExposureKind.READING_COMPLETED,
    replay_key: str = READING_KEY,
    event_ids: Callable[[], str] | None = None,
    run_ids: Callable[[], str] | None = None,
    session_id: SessionId = SESSION_ID,
    lesson_version: int = 1,
    objective_id: ObjectiveId = OBJECTIVE,
    clock: object = _fixed_clock,
) -> RecordedExposure:
    """Call `record_exposure` with this module's fixed clock and identifier sources.

    Args:
        scope: Journey-scoped authorisation.
        exposures: The session and exposure adapter.
        lessons: The lesson store.
        kind: Which exposure to record.
        replay_key: Caller-chosen replay key.
        event_ids: Event-identifier source, or a fresh deterministic sequence.
        run_ids: Run-identifier source, or a fresh deterministic sequence.
        session_id: Session the exposure happens in.
        lesson_version: Exact lesson version the caller names.
        objective_id: Objective the caller says the learner was exposed to.
        clock: Commit-instant source.

    Returns:
        The operation result.
    """
    return record_exposure(
        scope,
        ExposureRequest(
            session_id=session_id,
            lesson_version=lesson_version,
            objective_id=objective_id,
            kind=kind,
            replay_key=replay_key,
        ),
        lessons=lessons,
        exposures=exposures,
        clock=clock,
        new_event_id=_EventIds() if event_ids is None else event_ids,
        new_run_id=_RunIds() if run_ids is None else run_ids,
    )


def _exposure_rows(engine: Engine) -> list[dict[str, object]]:
    """Return every stored exposure row, in journal order.

    Args:
        engine: This test's engine.

    Returns:
        The selected columns of each exposure row, so a test can assert the stored shape rather than
        only the decoded result.
    """
    statement = (
        select(
            EVENTS.c.event_seq,
            EVENTS.c.event_id,
            EVENTS.c.owner_id,
            EVENTS.c.journey_id,
            EVENTS.c.event_type,
            EVENTS.c.aggregate_type,
            EVENTS.c.aggregate_id,
            EVENTS.c.aggregate_version,
            EVENTS.c.payload,
            EVENTS.c.occurred_at,
        )
        .where(EVENTS.c.event_type == EXPOSURE_EVENT_TYPE)
        .order_by(EVENTS.c.event_seq)
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(statement).mappings()]


def _refusal(call: Callable[[], object]) -> NotFoundFailure:
    """Run one call that must be refused and return the refusal.

    Args:
        call: The call expected to raise.

    Returns:
        The typed not-found failure.
    """
    with pytest.raises(NotFoundFailure) as caught:
        call()
    return caught.value


@contextmanager
def _statement_recorder(engine: Engine) -> Generator[list[str]]:
    """Record every SQL statement the engine executes while the block runs.

    Args:
        engine: This test's engine.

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


def _exposure_evidence(
    recorded: RecordedExposure, evidence_id: str, *, judged: bool = False
) -> AcceptedEvidence:
    """Build the evidence record an exposure can contribute to the skill projection.

    The exposure operation itself writes no evidence record (the card forbids it), so this helper
    builds the projection's own input for one exposure: a reading-or-lesson-completion record whose
    assistance is the one the exposure recorded, referenced to the lesson the learner saw. `judged`
    additionally gives it the strongest published aggregate, so the ceiling test can prove the
    method caps the state rather than the absence of a verdict.

    Args:
        recorded: The exposure event to describe.
        evidence_id: Identifier the test assigns to the record.
        judged: Whether to attach the strongest supporting aggregate to the record.

    Returns:
        The accepted evidence the fold consumes.
    """
    evidence = Evidence(
        id=evidence_id,
        skill_id=SKILL,
        objective_id=recorded.objective_id,
        scope=PROJECTION_SCOPE,
        method=EvidenceMethod.READING_OR_LESSON_COMPLETION,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=recorded.assistance,
        resource_ids=("resource:exposure-lesson",),
        observed_at=recorded.observed_at,
    )
    return AcceptedEvidence(
        evidence=evidence,
        aggregate=RubricOutcome.MET if judged else None,
    )


def _projection(evidence: tuple[AcceptedEvidence, ...], *, watermark: int) -> SkillStateProjection:
    """Fold one skill projection from the exposure evidence this module builds.

    Args:
        evidence: Accepted evidence records to fold.
        watermark: Journal head the records were read at.

    Returns:
        The folded projection.
    """
    return build_skill_state(
        skill_id=SKILL,
        projection_scope=PROJECTION_SCOPE,
        required_objective_ids=(OBJECTIVE,),
        records=ProjectionRecords(watermark=watermark, evidence=evidence),
    )


def _demonstrating_evidence(observed_at: datetime, evidence_id: str) -> AcceptedEvidence:
    """Build the accepted evidence of one independent, judged demonstration.

    Args:
        observed_at: When the judged work was observed.
        evidence_id: Identifier the test assigns to the record.

    Returns:
        The evidence record the projection reads as a demonstration.
    """
    evidence = Evidence(
        id=evidence_id,
        skill_id=SKILL,
        objective_id=OBJECTIVE,
        scope=PROJECTION_SCOPE,
        method=EvidenceMethod.WRITTEN_EXPLANATION,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=AssistanceLevel.UNASSISTED,
        attempt_id="attempt:0190f3a0-4000-7000-8000-000000000211",
        rubric_version=RUBRIC_VERSION,
        observed_at=observed_at,
    )
    return AcceptedEvidence(evidence=evidence, aggregate=RubricOutcome.MET)


def _submit(
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    *,
    replay_key: str,
    assistance: AssistanceLevel,
    attempt_ids: _AttemptIds,
) -> SubmittedAttempt:
    """Submit one written attempt through I4.01 with a fixed run and identifier source.

    Args:
        scope: Journey-scoped authorisation.
        records: Scoped record store.
        lessons: The lesson store.
        attempts: The attempt store.
        replay_key: Caller-chosen submission replay key.
        assistance: Assistance level the submission records.
        attempt_ids: Attempt identifier source shared by this test's submissions.

    Returns:
        The submission result.
    """
    return submit_attempt(
        scope,
        SubmitAttemptPayload(
            replay_key=replay_key,
            activity_id=ACTIVITY,
            session_id=SESSION_ID,
            lesson_version=1,
            rubric_id=RUBRIC,
            rubric_version=RUBRIC_VERSION,
            response=WRITTEN_ANSWER,
            assistance=assistance,
        ),
        run_id=RUN_ID,
        records=records,
        lessons=lessons,
        attempts=attempts,
        clock=_fixed_clock,
        new_attempt_id=attempt_ids,
    )


# -------------------------------------------------------------------------------------------------
# Acceptance 1: three exposures, three scoped append-only events.
# -------------------------------------------------------------------------------------------------


def test_a_reading_a_hint_and_a_solution_persist_three_scoped_events(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """Each exposure is its own event, carrying the session, versions and recorded time."""
    event_ids = _EventIds()
    reading = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.READING_COMPLETED,
        replay_key=READING_KEY,
        event_ids=event_ids,
    )
    hint = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.HINT_VIEWED,
        replay_key=HINT_KEY,
        event_ids=event_ids,
    )
    solution = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.SOLUTION_VIEWED,
        replay_key=SOLUTION_KEY,
        event_ids=event_ids,
    )

    assert [reading.kind, hint.kind, solution.kind] == [
        ExposureKind.READING_COMPLETED,
        ExposureKind.HINT_VIEWED,
        ExposureKind.SOLUTION_VIEWED,
    ]
    assert [reading.assistance, hint.assistance, solution.assistance] == [
        AssistanceLevel.UNASSISTED,
        AssistanceLevel.HINTS,
        AssistanceLevel.DIRECT_SOLUTION,
    ]
    assert len({reading.event_id, hint.event_id, solution.event_id}) == 3
    for recorded in (reading, hint, solution):
        assert recorded.replayed is False
        assert recorded.session_id == SESSION_ID
        assert recorded.activity_id == ACTIVITY
        assert recorded.lesson_version == 1
        assert recorded.objective_id == OBJECTIVE
        assert recorded.objective_version == 1
        assert recorded.observed_at == FIXED_TIME

    rows = _exposure_rows(engine)
    assert [row["event_id"] for row in rows] == [
        reading.event_id,
        hint.event_id,
        solution.event_id,
    ]
    for row in rows:
        assert row["event_type"] == EXPOSURE_EVENT_TYPE
        assert row["aggregate_type"] == EXPOSURE_AGGREGATE_TYPE
        assert row["aggregate_id"] == ACTIVITY
        assert row["aggregate_version"] is None
        assert row["owner_id"] == OWNER
        assert row["journey_id"] == JOURNEY
        assert row["occurred_at"] == FIXED_TIMESTAMP

    # The scoped read returns the same decoded event, and the session row was not rewritten by an
    # exposure: exposure is append-only history, not session state.
    assert exposures.stored_exposure(scope, reading.event_id) == reading.stored
    assert isinstance(reading.stored, StoredExposure)
    assert records.read(scope, SESSION_ID).version == 1
    assert records.read(scope, SESSION_ID).payload == seed.session


# -------------------------------------------------------------------------------------------------
# Acceptance 2: familiar is the ceiling, whatever is recorded.
# -------------------------------------------------------------------------------------------------


def test_exposure_never_projects_a_skill_past_familiar(
    scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """Six exposures of every kind fold to `familiar`, even with the strongest aggregate."""
    event_ids = _EventIds(first=10)
    timeline: list[RecordedExposure] = []
    for kind, key_stem in (
        (ExposureKind.READING_COMPLETED, "reading"),
        (ExposureKind.HINT_VIEWED, "hint"),
        (ExposureKind.SOLUTION_VIEWED, "solution"),
    ):
        for repeat in range(2):
            timeline.append(
                _record(
                    scope,
                    exposures,
                    lessons,
                    kind=kind,
                    replay_key=f"exposure-{key_stem}-{repeat + 1:03d}",
                    event_ids=event_ids,
                )
            )

    assert len(_exposure_rows(engine)) == 6
    assert set(EXPOSURE_ASSISTANCE) == set(ExposureKind)
    assert tuple(EXPOSURE_ASSISTANCE[kind] for kind in ExposureKind) == (
        AssistanceLevel.UNASSISTED,
        AssistanceLevel.HINTS,
        AssistanceLevel.DIRECT_SOLUTION,
    )

    unjudged = _exposure_evidence(timeline[0], "evidence:0190f3a0-4000-7000-8000-000000000801")
    stronger = _exposure_evidence(
        timeline[0], "evidence:0190f3a0-4000-7000-8000-000000000802", judged=True
    )
    assert can_support_demonstration(unjudged.evidence) is False
    assert can_support_demonstration(stronger.evidence) is False

    for accepted in (unjudged, stronger):
        folded = _projection((accepted,), watermark=6)
        assert folded.state is SkillState.FAMILIAR
        assert folded.missing_objective_ids == (OBJECTIVE,)
        assert folded.demonstrated_objective_ids == ()

    # Every exposure of the timeline, together, is still familiarity rather than more.
    everything = tuple(
        _exposure_evidence(recorded, f"evidence:0190f3a0-4000-7000-8000-000000000{index:03d}")
        for index, recorded in enumerate(timeline, start=1)
    )
    folded_all = _projection(everything, watermark=6)
    assert folded_all.state is SkillState.FAMILIAR
    assert folded_all.missing_objective_ids == (OBJECTIVE,)


# -------------------------------------------------------------------------------------------------
# Acceptance 3: assistance carries forward into the next attempt.
# -------------------------------------------------------------------------------------------------


def test_a_viewed_hint_and_solution_carry_into_the_next_attempt_and_leave_the_prior_one_alone(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    attempts: SqliteAttemptStore,
    seed: Seed,
) -> None:
    """The next attempt carries the viewed help; the attempt stored before it does not change."""
    attempt_ids = _AttemptIds()
    event_ids = _EventIds()
    first = _submit(
        scope,
        records,
        lessons,
        attempts,
        replay_key=SUBMISSION_KEY_ONE,
        assistance=AssistanceLevel.UNASSISTED,
        attempt_ids=attempt_ids,
    )
    assert first.replayed is False
    assert first.assistance is AssistanceClassification.NONE

    hint = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.HINT_VIEWED,
        replay_key=HINT_KEY,
        event_ids=event_ids,
    )
    assert hint.assistance is AssistanceLevel.HINTS
    assert hint.next_attempt_assistance is AssistanceLevel.HINTS
    # Exposure changes no prior attempt: the row is still version 1, unassisted and identical.
    original = records.read(scope, first.attempt.id)
    assert original.version == 1
    assert isinstance(original.payload, Attempt)
    assert original.payload == first.attempt
    assert original.payload.assistance is AssistanceLevel.UNASSISTED

    pending = assistance_for_next_attempt(scope, ACTIVITY, exposures=exposures)
    assert pending is AssistanceLevel.HINTS
    second = _submit(
        scope,
        records,
        lessons,
        attempts,
        replay_key=SUBMISSION_KEY_TWO,
        assistance=AssistanceLevel.HINTS,
        attempt_ids=attempt_ids,
    )
    assert second.attempt.assistance is AssistanceLevel.HINTS
    assert second.assistance is AssistanceClassification.ASSISTED
    assert second.attempt.id != first.attempt.id

    solution = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.SOLUTION_VIEWED,
        replay_key=SOLUTION_KEY,
        event_ids=event_ids,
    )
    assert solution.next_attempt_assistance is AssistanceLevel.DIRECT_SOLUTION
    # A later reading is unassisted itself and does not erase the solution that was already viewed.
    reading = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.READING_COMPLETED,
        replay_key=REPEAT_KEY,
        event_ids=event_ids,
    )
    assert reading.assistance is AssistanceLevel.UNASSISTED
    assert reading.next_attempt_assistance is AssistanceLevel.DIRECT_SOLUTION
    assert (
        assistance_for_next_attempt(scope, ACTIVITY, exposures=exposures)
        is AssistanceLevel.DIRECT_SOLUTION
    )

    third = _submit(
        scope,
        records,
        lessons,
        attempts,
        replay_key=SUBMISSION_KEY_THREE,
        assistance=AssistanceLevel.DIRECT_SOLUTION,
        attempt_ids=attempt_ids,
    )
    assert third.attempt.assistance is AssistanceLevel.DIRECT_SOLUTION
    assert third.assistance is AssistanceClassification.REFERENCE

    # The two earlier attempts are still their own immutable version 1 rows.
    for stored in (first, second):
        reread = records.read(scope, stored.attempt.id)
        assert reread.version == 1
        assert reread.payload == stored.attempt
    # Nothing in this test graded or observed anything.
    assert records.list(scope, RecordType.EVALUATION) == ()
    assert records.list(scope, RecordType.OBSERVATION) == ()


# -------------------------------------------------------------------------------------------------
# Acceptance 4: append-only replay.
# -------------------------------------------------------------------------------------------------


def test_a_replay_of_the_same_exposure_key_writes_no_second_event(
    scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """A replay returns the event, a changed request conflicts, and nothing is rewritten."""
    event_ids = _EventIds()
    with _statement_recorder(engine) as statements:
        first = _record(
            scope,
            exposures,
            lessons,
            kind=ExposureKind.SOLUTION_VIEWED,
            replay_key=SOLUTION_KEY,
            event_ids=event_ids,
        )
        before = _exposure_rows(engine)
        replay = _record(
            scope,
            exposures,
            lessons,
            kind=ExposureKind.SOLUTION_VIEWED,
            replay_key=SOLUTION_KEY,
            event_ids=event_ids,
        )
        with pytest.raises(ConflictFailure) as conflict:
            _record(
                scope,
                exposures,
                lessons,
                kind=ExposureKind.HINT_VIEWED,
                replay_key=SOLUTION_KEY,
                event_ids=event_ids,
            )

    assert first.replayed is False
    assert replay.replayed is True
    assert replay.event_id == first.event_id
    assert replay.stored == first.stored
    assert replay.next_attempt_assistance is first.next_attempt_assistance
    assert conflict.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert conflict.value.details["field"] == "replay_key"
    assert conflict.value.details["operation"] == "record_exposure"
    # One event, unchanged: a replay and a conflicting request both append nothing.
    assert _exposure_rows(engine) == before
    assert len(before) == 1
    # Append-only by construction: the operation issued only transaction control, reads and the one
    # event insert, and never an UPDATE or DELETE.
    prefixes = {statement.split()[0].upper() for statement in statements}
    assert prefixes <= ALLOWED_STATEMENT_PREFIXES
    assert "INSERT" in prefixes
    assert "BEGIN" in prefixes
    assert prefixes & {"UPDATE", "DELETE"} == set()


def test_a_replay_answers_after_the_session_lesson_moved_on(
    scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """The guard is read first, so a retry returns the exposure the learner actually recorded."""
    first = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.HINT_VIEWED,
        replay_key=HINT_KEY,
    )
    _commit_lesson(
        lessons,
        scope,
        version=2,
        body="## Idempotent writes, revised\n\nThe key is stored before the effect.",
        exercise="Revise your design for a shared store.",
        expected_version=1,
    )

    replay = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.HINT_VIEWED,
        replay_key=HINT_KEY,
    )

    assert replay.replayed is True
    assert replay.event_id == first.event_id
    assert replay.lesson_version == 1
    assert len(_exposure_rows(engine)) == 1


# -------------------------------------------------------------------------------------------------
# Acceptance 5: scope, and no leak of another owner's content.
# -------------------------------------------------------------------------------------------------


def test_a_foreign_session_and_lesson_are_denied_identically_to_missing_ones(
    scope: Scope,
    other_scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """A foreign and an unknown session, and a foreign and an unknown lesson, are one refusal."""
    foreign_session = _refusal(
        lambda: _record(scope, exposures, lessons, session_id=FOREIGN_SESSION, replay_key="x-001")
    )
    unknown_session = _refusal(
        lambda: _record(scope, exposures, lessons, session_id=UNKNOWN_SESSION, replay_key="x-002")
    )
    # Version 3 of this activity is another owner's row; version 99 does not exist at all.
    foreign_lesson = _refusal(
        lambda: _record(scope, exposures, lessons, lesson_version=3, replay_key="x-003")
    )
    unknown_lesson = _refusal(
        lambda: _record(scope, exposures, lessons, lesson_version=99, replay_key="x-004")
    )

    for refused in (foreign_session, unknown_session, foreign_lesson, unknown_lesson):
        assert refused.code is ErrorCode.NOT_FOUND
        assert refused.message == unknown_session.message
        assert dict(refused.details) == {}
        assert refused.retryable is False
    assert _exposure_rows(engine) == []
    # The other owner's own scope reads nothing either: the denials appended nothing anywhere.
    assert exposures.pending_assistance(other_scope, ACTIVITY) is None

    recorded = _record(
        scope, exposures, lessons, kind=ExposureKind.HINT_VIEWED, replay_key=HINT_KEY
    )
    rendered = repr(recorded)
    for forbidden in (OTHER_BODY, OTHER_EXERCISE, FOREIGN_SESSION, FOREIGN_ACTIVITY, OTHER_OWNER):
        assert forbidden not in rendered
    assert recorded.activity_id == ACTIVITY
    assert recorded.session_id == SESSION_ID
    # The stored payload carries no lesson body text of any owner, only identifiers and versions.
    row = _exposure_rows(engine)[0]
    assert row["aggregate_id"] == ACTIVITY
    payload = row["payload"]
    assert isinstance(payload, Mapping)
    document = cast("Mapping[str, object]", payload)
    assert OTHER_BODY not in repr(document)


def test_a_visible_but_newer_lesson_version_is_a_stale_conflict(
    scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """The session pins version 1, so an exposure against visible version 2 is a stale write."""
    _commit_lesson(
        lessons,
        scope,
        version=2,
        body="## Idempotent writes, revised\n\nThe key is stored before the effect.",
        exercise="Revise your design for a shared store.",
        expected_version=1,
    )

    with pytest.raises(ConflictFailure) as caught:
        _record(scope, exposures, lessons, lesson_version=2, replay_key=READING_KEY)

    assert caught.value.code is ErrorCode.STALE_VERSION
    assert caught.value.details["field"] == "lesson_version"
    assert caught.value.details["expected_version"] == 2
    assert caught.value.details["actual_version"] == 1
    assert caught.value.retryable is True
    assert _exposure_rows(engine) == []


# -------------------------------------------------------------------------------------------------
# Acceptance 6: no grading.
# -------------------------------------------------------------------------------------------------


def test_exposure_creates_no_criterion_result_aggregate_evidence_or_observation(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """The operation appends one journal event per exposure and produces no grading artefact."""
    event_ids = _EventIds()
    recording = _record(
        scope, exposures, lessons, kind=ExposureKind.READING_COMPLETED, event_ids=event_ids
    )
    hint = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.HINT_VIEWED,
        replay_key=HINT_KEY,
        event_ids=event_ids,
    )
    solution = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.SOLUTION_VIEWED,
        replay_key=SOLUTION_KEY,
        event_ids=event_ids,
    )

    assert records.list(scope, RecordType.EVIDENCE) == ()
    assert records.list(scope, RecordType.ATTEMPT) == ()
    assert records.list(scope, RecordType.EVALUATION) == ()
    assert records.list(scope, RecordType.OBSERVATION) == ()
    assert [row.record_id for row in records.list(scope, RecordType.RUBRIC)] == [RUBRIC]

    # The stored payload is the closed exposure shape: no aggregate, criterion result or evidence.
    stored = _exposure_rows(engine)[0]["payload"]
    assert isinstance(stored, Mapping)
    document = cast("Mapping[str, object]", stored)
    assert set(document) == set(ExposurePayload.model_fields)
    for payload in (recording.stored.payload, hint.stored.payload, solution.stored.payload):
        dumped = payload.model_dump()
        for forbidden in (
            "criterion_results",
            "aggregate",
            "evaluation_id",
            "evidence_id",
            "observation_id",
            "attempt_id",
        ):
            assert forbidden not in dumped


# -------------------------------------------------------------------------------------------------
# Acceptance 7: the projection consumes exposure as familiar evidence and never downgrades.
# -------------------------------------------------------------------------------------------------


def test_a_reading_exposure_is_familiar_evidence_and_does_not_downgrade_a_demonstration(
    scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """A reading folds as `familiar`, and folding it beside a demonstration keeps `demonstrated`."""
    reading = _record(
        scope,
        exposures,
        lessons,
        kind=ExposureKind.READING_COMPLETED,
        replay_key=READING_KEY,
    )
    exposure_evidence = _exposure_evidence(reading, "evidence:0190f3a0-4000-7000-8000-000000000811")
    demonstration = _demonstrating_evidence(
        FIXED_TIME, "evidence:0190f3a0-4000-7000-8000-000000000812"
    )
    watermark = len(_exposure_rows(engine))

    alone = _projection((demonstration,), watermark=watermark)
    assert alone.state is SkillState.DEMONSTRATED
    assert alone.demonstrated_objective_ids == (OBJECTIVE,)
    assert alone.evidence_ids == (demonstration.evidence.id,)

    # A later, weaker exposure is folded beside the demonstration, not written over it.
    for folded in (
        _projection((demonstration, exposure_evidence), watermark=watermark),
        _projection((exposure_evidence, demonstration), watermark=watermark),
    ):
        assert folded.state is SkillState.DEMONSTRATED
        assert folded.demonstrated_objective_ids == (OBJECTIVE,)
        assert folded.missing_objective_ids == ()
        assert folded.evidence_ids == (demonstration.evidence.id,)
        assert folded.conflict_evidence_ids == ()
    # The reading alone is familiarity, never practice or demonstration.
    only_reading = _projection((exposure_evidence,), watermark=watermark)
    assert only_reading.state is SkillState.FAMILIAR
    assert only_reading.missing_objective_ids == (OBJECTIVE,)


# -------------------------------------------------------------------------------------------------
# Caller defects and the vocabulary itself.
# -------------------------------------------------------------------------------------------------


def test_the_exposure_vocabulary_is_total_and_the_assistance_fold_is_a_maximum() -> None:
    """Every kind states its assistance, and the fold returns the strongest recorded level."""
    assert set(EXPOSURE_ASSISTANCE) == set(ExposureKind)
    assert strongest_assistance(()) is None
    assert strongest_assistance([AssistanceLevel.UNASSISTED]) is AssistanceLevel.UNASSISTED
    assert (
        strongest_assistance([AssistanceLevel.UNASSISTED, AssistanceLevel.DIRECT_SOLUTION])
        is AssistanceLevel.DIRECT_SOLUTION
    )
    assert (
        strongest_assistance([AssistanceLevel.HINTS, AssistanceLevel.UNASSISTED])
        is AssistanceLevel.HINTS
    )
    with pytest.raises(InvalidDocumentFailure):
        strongest_assistance([AssistanceLevel.UNKNOWN])
    with pytest.raises(ValidationError, match="records hints assistance"):
        ExposurePayload(
            session_id=SESSION_ID,
            activity_id=ACTIVITY,
            lesson_version=1,
            objective_id=OBJECTIVE,
            objective_version=1,
            kind=ExposureKind.HINT_VIEWED,
            assistance=AssistanceLevel.UNASSISTED,
        )
    with pytest.raises(ValidationError, match="lists each of its resources once"):
        ExposurePayload(
            session_id=SESSION_ID,
            activity_id=ACTIVITY,
            lesson_version=1,
            objective_id=OBJECTIVE,
            objective_version=1,
            kind=ExposureKind.READING_COMPLETED,
            assistance=AssistanceLevel.UNASSISTED,
            resource_ids=("resource:a", "resource:a"),
        )


def test_a_request_the_runtime_could_not_serve_is_refused_before_storage(
    scope: Scope,
    engine: Engine,
    lessons: SqliteLessonStore,
    exposures: SqliteSessionStore,
    seed: Seed,
) -> None:
    """Caller defects are refused as defects, and nothing reaches the journal."""
    owner_scoped = Scope(owner_id=OWNER, journey_id=None)
    with pytest.raises(ValueError, match="journey-scoped"):
        _record(owner_scoped, exposures, lessons)
    with pytest.raises(ValueError, match="ExposureRequest"):
        record_exposure(
            scope,
            cast("ExposureRequest", object()),
            lessons=lessons,
            exposures=exposures,
            clock=_fixed_clock,
        )
    with pytest.raises(ValueError, match="callable clock"):
        _record(scope, exposures, lessons, clock=object())
    with pytest.raises(ValueError, match="timezone-aware"):
        _record(scope, exposures, lessons, clock=lambda: datetime(2026, 12, 8, 9, 0))
    with pytest.raises(ValueError, match="non-blank replay key"):
        ExposureRequest(
            session_id=SESSION_ID,
            lesson_version=1,
            objective_id=OBJECTIVE,
            kind=ExposureKind.READING_COMPLETED,
            replay_key="   ",
        )
    with pytest.raises(ValueError, match="positive lesson version"):
        ExposureRequest(
            session_id=SESSION_ID,
            lesson_version=0,
            objective_id=OBJECTIVE,
            kind=ExposureKind.READING_COMPLETED,
            replay_key=READING_KEY,
        )
    with pytest.raises(ValueError, match="lists each of its sources once"):
        ExposureRequest(
            session_id=SESSION_ID,
            lesson_version=1,
            objective_id=OBJECTIVE,
            kind=ExposureKind.READING_COMPLETED,
            replay_key=READING_KEY,
            source_ids=("source:a", "source:a"),
        )
    with pytest.raises(ValidationFailure) as mismatch:
        _record(scope, exposures, lessons, objective_id=OTHER_OBJECTIVE, replay_key=REPEAT_KEY)
    assert mismatch.value.details["field"] == "objective_id"

    # Every one of the refusals above wrote nothing.
    assert _exposure_rows(engine) == []
    request = ExposureRequest(
        session_id=SESSION_ID,
        lesson_version=1,
        objective_id=OBJECTIVE,
        kind=ExposureKind.HINT_VIEWED,
        replay_key=HINT_KEY,
    )
    assert exposure_request_hash(scope, request) == exposure_request_hash(scope, request)
    # The digest is journey-scoped even though the frozen key has no journey column.
    other_journey = Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY)
    assert exposure_request_hash(other_journey, request) != exposure_request_hash(scope, request)
    assert ASSISTANCE_STRENGTH[-1] is AssistanceLevel.DIRECT_SOLUTION
