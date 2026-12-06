"""I3.06: starting and resuming the one study session of an activity.

Each test pins one clause of the card:

* **Scope before anything.** A foreign or unknown activity, lesson version or pack is refused with
  the one identical `NotFoundFailure`, and a recording store proves that no session row was read or
  written for the denied request.
* **Resume, not duplicate.** Starting the same activity again returns the stored session with its
  last completed turn, exercise, rubric and draft, and mints no second session.
* **New session only when none is resumable.** A finished session yields a new one, and the finished
  session stays readable at the version it held.
* **Complete-but-unrendered stays resumable.** A committed turn the session record has not recorded
  keeps the session resumable, and the response says why.
* **A stale lesson version is reported.** A session pinned to a superseded lesson returns that
  lesson's body and exercise and states both versions instead of swapping in the newer lesson.
* **Draft recovery.** A saved draft comes back as a draft and is never reported as a completed turn.
* **No content leak.** The response carries no other owner's activity, lesson text, turn or draft.

Everything is synthetic and offline. Databases are real migrated files copied from the session
template, so sessions, lessons and journal rows run under the same WAL, foreign-key and hash rules
as the demo deployment. The clock and the session-identifier source are fixed, so a rerun cannot
change a stored value. No model is called: a turn is seeded as the append-only journal row I3.08
writes, because this card only reads committed turns.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, insert, update

from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sessions import SqliteSessionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    JOURNEYS,
    LESSONS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import ActivityId, RubricId, SessionId
from roleward.engine.contracts.notebook import (
    Lesson,
    LessonSourcePack,
    LessonSourcePackStatus,
    RetrievalManifest,
    SessionDraft,
    SessionTurnRef,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TurnRole,
    TutorTurn,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
    payload_content_hash,
)
from roleward.engine.runtime.lesson import (
    LessonCommit,
    LessonStore,
    StoredLesson,
    lesson_content_hash,
    lesson_manifest_document,
)
from roleward.engine.runtime.session import (
    SESSION_TURN_AGGREGATE_TYPE,
    SESSION_TURN_EVENT_TYPE,
    SessionCommit,
    SessionLessonState,
    SessionResumption,
    SessionStore,
    StartedSession,
    StartSessionRequest,
    StoredSession,
    StoredTurn,
    start_session,
)

#: The frozen scenario whose pack is re-keyed to this module's synthetic activity.
SCENARIO_ID: Final[str] = "backend-01"

#: Synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i3-session"
OTHER_OWNER: Final[str] = "owner:i3-session-other"
JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-000000000601"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-000000000602"

#: The activity this card starts sessions for, and the other owner's unrelated activity.
ACTIVITY_A: Final[str] = "activity:0190f3a0-4000-7000-8000-0000000006a0"
ACTIVITY_B: Final[str] = "activity:0190f3a0-4000-7000-8000-0000000006b0"
UNKNOWN_ACTIVITY: Final[str] = "activity:0190f3a0-4000-7000-8000-0000000006ff"

#: The objective and frozen rubric of the activity, and the other owner's frozen rubric.
OBJECTIVE_A: Final[str] = "objective:session-idempotency"
RUBRIC_A: Final[str] = "rubric:session-idempotency-written-answer"
RUBRIC_B: Final[str] = "rubric:another-owner-written-answer"

#: The scenario's frozen pack, and the other owner's pack no session in this scope may pin.
PACK_ID: Final[str] = "pack:01a24276-7600-71e9-a083-f9311c22d389"
FOREIGN_PACK_ID: Final[str] = "pack:0190f3a0-4000-7000-8000-0000000006c0"

#: The lesson bodies and exercises each stored version carries, so a swap is observable.
BODY_V1: Final[str] = "## Idempotent writes\n\nA request key makes a repeated write answer once."
EXERCISE_V1: Final[str] = (
    "Design the request key, the transaction boundary and the replay. Rubric: a durable shared key."
)
BODY_V2: Final[str] = "## Idempotent writes, revised\n\nThe key is stored before the effect."
EXERCISE_V2: Final[str] = (
    "Revise your design for a shared store. Rubric: the replay path names the stored outcome."
)

#: The other owner's private lesson, turn and draft text, used by the leak test.
OTHER_BODY: Final[str] = (
    "## Another learner's private lesson\n\nThis text belongs to another owner."
)
OTHER_EXERCISE: Final[str] = "Another owner's exercise, which must not leak either."
OTHER_TURN_TEXT: Final[str] = "Another learner's committed tutor answer, which must not leak."
OTHER_DRAFT_TEXT: Final[str] = "Another learner's unsent draft, which must not leak."

#: Fixed instants: the seed commit, the later session writes and the clock every call reads.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
LATER_TIME: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The pack reference every lesson in this module pins, and every session may retrieve from.
DEFAULT_PACK: Final[SourcePackRef] = SourcePackRef(pack_id=PACK_ID, version=1)

#: The journal event identifiers the tests seed, so a pointer can name the row it expects.
EVENT_FIRST: Final[str] = "event:0190f3a0-4000-7000-8000-000000000801"
EVENT_SECOND: Final[str] = "event:0190f3a0-4000-7000-8000-000000000802"
EVENT_MISSING: Final[str] = "event:0190f3a0-4000-7000-8000-000000000899"
EVENT_OTHER_OWNER: Final[str] = "event:0190f3a0-4000-7000-8000-0000000008a0"


def _fixed_clock() -> datetime:
    """Return the one instant every call in this module commits at.

    Returns:
        The fixed timezone-aware commit instant.
    """
    return FIXED_TIME


class _SessionIds:
    """A deterministic `session:<uuid7>` source, so a test can name the identifier it expects.

    The default mints a real UUIDv7; every test here injects this source instead, so a created
    session identifier is a fact of the test rather than of the machine's clock.
    """

    def __init__(self, first: int = 1) -> None:
        """Start the sequence at one position.

        Args:
            first: Sequence position of the first identifier, so two owners can use disjoint ids.
        """
        self._next = first

    def __call__(self) -> SessionId:
        """Mint the next identifier of the sequence.

        Returns:
            `session:` followed by a UUIDv7 whose last digits encode the sequence position.
        """
        minted: SessionId = f"session:0190f3a0-4000-7000-8000-0000000007{self._next:02d}"
        self._next += 1
        return minted


class _RecordingLessonStore(SqliteLessonStore):
    """The real lesson store, appending every read it serves to a shared call log.

    It subclasses the adapter so it satisfies `LessonStore` structurally while keeping the real
    scope and decode rules; the log is what proves a denied request read no lesson row.
    """

    def __init__(self, engine: Engine, calls: list[str]) -> None:
        """Bind the adapter to the engine and the log this test inspects.

        Args:
            engine: This test's engine.
            calls: Shared log the test asserts on.
        """
        super().__init__(engine)
        self.calls = calls

    def current_lesson(self, scope: Scope, activity_id: ActivityId) -> StoredLesson | None:
        """Record the read and delegate to the adapter.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: Activity whose newest lesson is read.

        Returns:
            The newest stored lesson row, or `None`.
        """
        self.calls.append("current_lesson")
        return super().current_lesson(scope, activity_id)

    def stored_lesson(self, scope: Scope, activity_id: ActivityId, version: int) -> StoredLesson:
        """Record the read and delegate to the adapter.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: Activity the lesson belongs to.
            version: Exact lesson version to read.

        Returns:
            The stored lesson row.
        """
        self.calls.append("stored_lesson")
        return super().stored_lesson(scope, activity_id, version)


class _RecordingSessionStore(SqliteSessionStore):
    """The real session store, appending every read and write it serves to a shared call log."""

    def __init__(self, engine: Engine, calls: list[str]) -> None:
        """Bind the adapter to the engine and the log this test inspects.

        Args:
            engine: This test's engine.
            calls: Shared log the test asserts on.
        """
        super().__init__(engine)
        self.calls = calls

    def resumable_session(self, scope: Scope, activity_id: ActivityId) -> StoredSession | None:
        """Record the read and delegate to the adapter.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: Activity whose session is resumed.

        Returns:
            The newest open session of the activity, or `None`.
        """
        self.calls.append("resumable_session")
        return super().resumable_session(scope, activity_id)

    def create_session(self, scope: Scope, request: SessionCommit) -> StoredSession:
        """Record the write and delegate to the adapter.

        Args:
            scope: Owner and journey-scoped authorisation.
            request: The prepared session and the caller's commit instant.

        Returns:
            The committed record.
        """
        self.calls.append("create_session")
        return super().create_session(scope, request)

    def last_turn(self, scope: Scope, session: StudySession) -> StoredTurn | None:
        """Record the read and delegate to the adapter.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session: Session whose committed turns are read.

        Returns:
            The newest committed turn of the session, or `None`.
        """
        self.calls.append("last_turn")
        return super().last_turn(scope, session)


@dataclass(frozen=True, slots=True)
class Seed:
    """The committed records every test in this module reads.

    Attributes:
        activity: The activity this card starts sessions for.
        other_activity: The other owner's unrelated activity, used by the scope and leak tests.
        objective: The objective the activity advances.
        rubric: The activity's frozen rubric.
        other_rubric: The other owner's frozen rubric, which judges their activity.
        pack: The frozen pack re-keyed to this activity, visible in the owner's scope only.
        foreign_pack: A pack only the other owner holds.
    """

    activity: Activity
    other_activity: Activity
    objective: LearningObjective
    rubric: Rubric
    other_rubric: Rubric
    pack: LessonSourcePack
    foreign_pack: LessonSourcePack


@pytest.fixture(scope="module")
def scenario() -> ScenarioInputs:
    """Load the reviewed backend-01 scenario through the read-only fixture loader.

    Returns:
        The frozen scenario inputs, whose pack this module re-keys to its own activity.
    """
    return load_scenario(SCENARIO_ID)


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
    """Seed the two principals these tests use and return the first journey's scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner and journey every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP))
        connection.execute(insert(OWNERS).values(owner_id=OTHER_OWNER, created_at=FIXED_TIMESTAMP))
        for journey_id, owner_id, title in (
            (JOURNEY, OWNER, "Synthetic I3 session journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "Synthetic I3 other journey"),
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
        The adapter the lesson rows and the pinned lesson reads go through.
    """
    return SqliteLessonStore(engine)


@pytest.fixture()
def sessions(engine: Engine) -> SqliteSessionStore:
    """Build the session store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the session rows and committed turns go through.
    """
    return SqliteSessionStore(engine)


@pytest.fixture()
def seed(
    scope: Scope,
    other_scope: Scope,
    scenario: ScenarioInputs,
    records: SqliteRecordStore,
) -> Seed:
    """Seed both principals' records: objective, activities, rubric and the two packs.

    Args:
        scope: The journey this module's records belong to.
        other_scope: The other owner's journey.
        scenario: The frozen backend-01 inputs.
        records: The scoped record store.

    Returns:
        The committed records and packs the tests read.

    Raises:
        AssertionError: If the frozen scenario carries no pack, which would make the fixture untrue.
    """
    assert scenario.pack is not None, "backend-01 carries its frozen source pack"
    activity = _activity(ACTIVITY_A, "Design the idempotent write path")
    other_activity = _activity(ACTIVITY_B, "Another owner's unrelated activity")
    objective = _objective()
    rubric = _rubric()
    other_rubric = _rubric(activity_id=ACTIVITY_B, rubric_id=RUBRIC_B)
    pack = _rekeyed_pack(scenario.pack, activity=activity, objective=objective, pack_id=PACK_ID)
    foreign_pack = _rekeyed_pack(
        scenario.pack, activity=other_activity, objective=objective, pack_id=FOREIGN_PACK_ID
    )
    records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, activity.id, activity, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, rubric.id, rubric, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, pack.id, pack, created_at=FIXED_TIME, expected_version=None)
    records.put(
        other_scope,
        other_activity.id,
        other_activity,
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        other_scope, other_rubric.id, other_rubric, created_at=FIXED_TIME, expected_version=None
    )
    records.put(
        other_scope, foreign_pack.id, foreign_pack, created_at=FIXED_TIME, expected_version=None
    )
    return Seed(
        activity=activity,
        other_activity=other_activity,
        objective=objective,
        rubric=rubric,
        other_rubric=other_rubric,
        pack=pack,
        foreign_pack=foreign_pack,
    )


@pytest.fixture()
def lesson(scope: Scope, lessons: SqliteLessonStore) -> StoredLesson:
    """Commit lesson version 1 of the activity, which a new session pins.

    Args:
        scope: The journey the lesson belongs to.
        lessons: The lesson store.

    Returns:
        The stored lesson version 1.
    """
    return _commit_lesson(lessons, scope, version=1, body=BODY_V1, exercise=EXERCISE_V1)


def _activity(activity_id: ActivityId, title: str) -> Activity:
    """Build one synthetic activity the tests schedule work for.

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
        objective_ids=(OBJECTIVE_A,),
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
        id=OBJECTIVE_A,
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


def _rubric(*, activity_id: ActivityId = ACTIVITY_A, rubric_id: str = RUBRIC_A) -> Rubric:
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
        version="1",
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


def _rekeyed_pack(
    document: object, *, activity: Activity, objective: LearningObjective, pack_id: str
) -> LessonSourcePack:
    """Re-key the scenario's pack to this module's synthetic activity.

    Args:
        document: The scenario's frozen pack payload.
        activity: Activity the pack is prepared for.
        objective: Objective the pack teaches.
        pack_id: `pack:<uuid7>` identifier the re-keyed pack carries.

    Returns:
        The validated pack, with the scenario's coverage and selected snapshots intact.
    """
    payload = dict(_pack_document(document))
    payload.update(
        {"id": pack_id, "activity_id": activity.id, "objective_id": objective.id, "version": 1}
    )
    return LessonSourcePack.model_validate(payload)


def _pack_document(document: object) -> Mapping[str, object]:
    """Read the scenario's pack payload as a JSON document.

    Args:
        document: The scenario's parsed `pack.json`.

    Returns:
        The pack document, which this module re-keys.

    Raises:
        AssertionError: If the scenario's pack is not an object with string keys.
    """
    if not isinstance(document, Mapping):
        raise AssertionError("a scenario pack payload is a JSON object")
    raw = cast("Mapping[object, object]", document)
    if not all(isinstance(key, str) for key in raw):
        raise AssertionError("a scenario pack payload has string keys")
    return {cast("str", key): value for key, value in raw.items()}


def _commit_lesson(
    lessons: SqliteLessonStore,
    scope: Scope,
    *,
    version: int,
    body: str,
    exercise: str,
    expected_version: int | None = None,
    activity_id: ActivityId = ACTIVITY_A,
    pack: SourcePackRef = DEFAULT_PACK,
) -> StoredLesson:
    """Commit one frozen lesson version of an activity in this module.

    The lesson is written with no citations: I3.05 owns citation validation, and this card only
    needs a stored version with a distinct body and exercise to prove which one a session returns.

    Args:
        lessons: The lesson store.
        scope: The journey the lesson belongs to.
        version: Lesson version to write.
        body: Lesson body the version carries.
        exercise: Exercise and visible rubric text the version carries.
        expected_version: Version the caller read before writing, or `None` for a first write.
        activity_id: Activity the lesson teaches.
        pack: Pack reference the lesson pins.

    Returns:
        The stored lesson row at the committed version.
    """
    lesson = Lesson(
        activity_id=activity_id,
        version=version,
        pack=pack,
        objective_id=OBJECTIVE_A,
        objective_version=1,
        rubric_version="1",
        body=body,
        exercise=exercise,
    )
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=lesson,
            rubric_id=cast("RubricId", RUBRIC_A),
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=expected_version,
            created_at=FIXED_TIME,
        ),
    )
    return lessons.stored_lesson(scope, activity_id, version)


def _start(
    scope: Scope,
    *,
    records: SqliteRecordStore,
    lessons: LessonStore,
    sessions: SessionStore,
    ids: Callable[[], SessionId] | None = None,
    activity_id: ActivityId = ACTIVITY_A,
    lesson_version: int = 1,
    pack: SourcePackRef = DEFAULT_PACK,
    clock: object = _fixed_clock,
) -> StartedSession:
    """Call the operation with this module's fixed clock and identifier source.

    Args:
        scope: Journey-scoped authorisation.
        records: Scoped record store.
        lessons: Lesson store.
        sessions: Session store.
        ids: Session-identifier source, or a fresh deterministic sequence.
        activity_id: Activity to start or resume.
        lesson_version: Lesson version the caller asks to work through.
        pack: Pack version the caller asks the session to retrieve from.
        clock: Commit-instant source.

    Returns:
        The operation result.
    """
    return start_session(
        scope,
        StartSessionRequest(activity_id=activity_id, lesson_version=lesson_version, pack=pack),
        records=records,
        lessons=lessons,
        sessions=sessions,
        clock=clock,
        new_session_id=_SessionIds() if ids is None else ids,
    )


def _tutor_turn(session_id: SessionId, index: int, text: str) -> TutorTurn:
    """Build one committed tutor turn with the manifest a grounded answer carries.

    Args:
        session_id: Session the turn belongs to.
        index: One-based position of the turn.
        text: Committed answer text.

    Returns:
        The tutor turn, whose empty retrieval is a manifest with no passages.
    """
    return TutorTurn(
        session_id=session_id,
        index=index,
        role=TurnRole.TUTOR,
        text=text,
        assistance=AssistanceLevel.HINTS,
        manifest=RetrievalManifest(
            query="what does a request key protect?",
            retrieval_policy_version="retrieval-policy/1",
        ),
    )


def _learner_turn(session_id: SessionId, index: int, text: str) -> TutorTurn:
    """Build one committed learner turn.

    Args:
        session_id: Session the turn belongs to.
        index: One-based position of the turn.
        text: Committed message text.

    Returns:
        The learner turn, which carries no citation and no manifest.
    """
    return TutorTurn(
        session_id=session_id,
        index=index,
        role=TurnRole.LEARNER,
        text=text,
        assistance=AssistanceLevel.UNASSISTED,
    )


def _append_turn(
    engine: Engine,
    scope: Scope,
    turn: TutorTurn,
    *,
    event_id: str = EVENT_FIRST,
) -> str:
    """Append one committed turn row the way the journal stores it.

    I3.08 owns this write; the row is seeded literally so this card's resume reads a real
    append-only event under the same scope, key and hash rules as the deployment.

    Args:
        engine: This test's engine.
        scope: Owner and journey the row is scoped to.
        turn: Turn payload to store.
        event_id: `event:<uuid7>` identifier the row carries.

    Returns:
        The event identifier written.
    """
    with engine.begin() as connection:
        connection.execute(
            insert(EVENTS).values(
                event_id=event_id,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                event_type=SESSION_TURN_EVENT_TYPE,
                aggregate_type=SESSION_TURN_AGGREGATE_TYPE,
                aggregate_id=turn.session_id,
                aggregate_version=None,
                operation_run_id=None,
                payload=turn.model_dump(mode="json"),
                occurred_at=FIXED_TIMESTAMP,
            )
        )
    return event_id


def _advance_session(
    records: SqliteRecordStore,
    scope: Scope,
    session: StudySession,
    *,
    status: StudySessionStatus = StudySessionStatus.ACTIVE,
    last_turn: SessionTurnRef | None = None,
    draft: SessionDraft | None = None,
) -> StudySession:
    """Write the next version of a session, as a turn commit or a close would.

    Args:
        records: Scoped record store.
        scope: The journey the session belongs to.
        session: Session payload the next version builds on.
        status: Status the next version records.
        last_turn: Pointer to the last completed turn, or `None`.
        draft: Saved draft, or `None`.

    Returns:
        The session payload the new version holds.
    """
    current = records.read(scope, session.id)
    updated = session.model_copy(update={"status": status, "last_turn": last_turn, "draft": draft})
    records.put(
        scope,
        updated.id,
        updated,
        created_at=LATER_TIME,
        expected_version=current.version,
    )
    return updated


def _insert_foreign_lesson(
    engine: Engine, scope: Scope, *, version: int, body: str, exercise: str
) -> None:
    """Insert a lesson row for this module's activity that another owner holds.

    The table's key is `(activity_id, version)`, so a foreign row under this activity identifier is
    the one way to prove the lesson read applies the scope predicate inside its statement rather
    than filtering a fetched row.

    Args:
        engine: This test's engine.
        scope: The other owner's journey scope the row is written under.
        version: Lesson version the foreign row occupies.
        body: Lesson body the row carries.
        exercise: Exercise text the row carries.
    """
    lesson = Lesson(
        activity_id=ACTIVITY_A,
        version=version,
        pack=DEFAULT_PACK,
        objective_id=OBJECTIVE_A,
        objective_version=1,
        rubric_version="1",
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
                activity_id=ACTIVITY_A,
                version=version,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                pack_id=PACK_ID,
                pack_version=1,
                objective_id=OBJECTIVE_A,
                objective_version=1,
                rubric_id=RUBRIC_A,
                rubric_version="1",
                body=body,
                exercise=exercise,
                citation_manifest=manifest,
                content_hash=lesson_content_hash(body, exercise, manifest),
                created_at=FIXED_TIMESTAMP,
            )
        )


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


def _session_rows(
    records: SqliteRecordStore, scope: Scope
) -> tuple[StoredRecord[StrictModel], ...]:
    """Return the scope's current session rows, in stored identifier order.

    Args:
        records: Scoped record store.
        scope: Owner and journey the rows are read in.

    Returns:
        One stored row per session record; the caller reads `record_id` from each.
    """
    return records.list(scope, RecordType.SESSION)


def test_a_foreign_activity_is_refused_before_any_session_row_is_read(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    seed: Seed,
) -> None:
    """A foreign and an unknown activity are one refusal, and the session store is never asked."""
    calls: list[str] = []
    recording_lessons = _RecordingLessonStore(engine, calls)
    recording_sessions = _RecordingSessionStore(engine, calls)

    foreign = _refusal(
        lambda: _start(
            scope,
            records=records,
            lessons=recording_lessons,
            sessions=recording_sessions,
            activity_id=ACTIVITY_B,
        )
    )
    unknown = _refusal(
        lambda: _start(
            scope,
            records=records,
            lessons=recording_lessons,
            sessions=recording_sessions,
            activity_id=UNKNOWN_ACTIVITY,
        )
    )

    assert type(foreign) is type(unknown)
    assert foreign.message == unknown.message
    assert dict(foreign.details) == dict(unknown.details) == {}
    assert foreign.retryable is unknown.retryable is False
    # Scope before anything: the denied request reached neither a lesson row nor a session row.
    assert calls == []
    assert _session_rows(records, scope) == ()


def test_a_foreign_lesson_version_is_refused_before_any_session_row_is_read(
    scope: Scope,
    other_scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A lesson version another owner holds and an unknown one are one refusal."""
    _insert_foreign_lesson(engine, other_scope, version=2, body="Foreign", exercise="Foreign")
    calls: list[str] = []
    recording_sessions = _RecordingSessionStore(engine, calls)

    foreign = _refusal(
        lambda: _start(
            scope,
            records=records,
            lessons=lessons,
            sessions=recording_sessions,
            lesson_version=2,
        )
    )
    unknown = _refusal(
        lambda: _start(
            scope,
            records=records,
            lessons=lessons,
            sessions=recording_sessions,
            lesson_version=99,
        )
    )

    assert foreign.message == unknown.message
    assert dict(foreign.details) == dict(unknown.details) == {}
    # The visible lesson row is version 1, and the denied requests read no session row.
    assert lesson.lesson.version == 1
    assert calls == []
    assert _session_rows(records, scope) == ()


def test_a_pack_the_scope_cannot_see_is_refused_before_a_session_is_written(
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A pack another owner holds is the same not-found, and no session is written for it."""
    refusal = _refusal(
        lambda: _start(
            scope,
            records=records,
            lessons=lessons,
            sessions=sessions,
            pack=SourcePackRef(pack_id=seed.foreign_pack.id, version=1),
        )
    )

    assert dict(refusal.details) == {}
    assert _session_rows(records, scope) == ()


def test_starting_the_same_activity_again_resumes_the_session_with_its_turn_and_draft(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """The second start returns the stored session with its turn, exercise, rubric and draft."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    turn = _tutor_turn(first.session.id, 1, "A request key stored before the effect answers once.")
    event_id = _append_turn(engine, scope, turn)
    draft = SessionDraft(role=TurnRole.LEARNER, text="Half-written answer about the store.")
    _advance_session(
        records,
        scope,
        first.session,
        last_turn=SessionTurnRef(event_id=event_id, index=1),
        draft=draft,
    )

    second = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)

    assert first.resumed is False
    assert first.resumption is SessionResumption.NEW
    assert second.resumed is True
    assert second.resumption is SessionResumption.OPEN
    assert second.session.id == first.session.id
    assert second.session.status is StudySessionStatus.ACTIVE
    assert second.session.lesson_version == 1
    assert second.session.pack == DEFAULT_PACK
    assert second.stored.version == 2
    assert second.exercise == EXERCISE_V1
    assert second.rubric.id == RUBRIC_A
    assert second.lesson_state is SessionLessonState.CURRENT
    assert second.latest_lesson_version == 1
    assert second.last_turn == turn
    assert second.draft == draft
    assert second.session.draft == draft
    # Exactly one session was minted, and the resume itself wrote nothing.
    assert tuple(row.record_id for row in _session_rows(records, scope)) == (first.session.id,)
    assert records.read(scope, first.session.id).version == 2


def test_a_finished_session_is_kept_and_the_next_start_creates_a_new_one(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A completed session yields a new one, and the finished session stays readable."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    turn = _tutor_turn(first.session.id, 1, "A committed answer before the activity was closed.")
    event_id = _append_turn(engine, scope, turn)
    finished = _advance_session(
        records,
        scope,
        first.session,
        status=StudySessionStatus.COMPLETE,
        last_turn=SessionTurnRef(event_id=event_id, index=1),
    )

    second = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)

    assert second.resumed is False
    assert second.resumption is SessionResumption.NEW
    assert second.session.id != first.session.id
    assert second.stored.version == 1
    assert second.session.status is StudySessionStatus.ACTIVE
    assert second.last_turn is None
    assert second.draft is None
    assert tuple(row.record_id for row in _session_rows(records, scope)) == (
        first.session.id,
        second.session.id,
    )
    # The finished session keeps its own content, at its own version and at version 1.
    stored_finished = records.read(scope, first.session.id)
    assert stored_finished.payload == finished
    assert stored_finished.version == 2
    first_version = records.read(scope, first.session.id, 1)
    assert isinstance(first_version.payload, StudySession)
    assert first_version.payload.status is StudySessionStatus.ACTIVE
    assert first_version.payload.last_turn is None


def test_a_committed_turn_the_session_has_not_projected_keeps_it_resumable(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A turn committed before the session recorded it is returned again, not duplicated."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    turn = _learner_turn(first.session.id, 1, "My first message, committed but not yet projected.")
    _append_turn(engine, scope, turn)

    second = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)

    assert second.session.id == first.session.id
    assert second.resumed is True
    assert second.resumption is SessionResumption.UNRENDERED_TURN
    assert second.last_turn == turn
    assert second.session.last_turn is None
    assert tuple(row.record_id for row in _session_rows(records, scope)) == (first.session.id,)
    # Resuming re-renders; it does not repair the projection on this call.
    assert records.read(scope, first.session.id).version == 1


def test_a_superseded_lesson_is_reported_and_the_pinned_lesson_is_returned(
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A session on an older lesson returns that lesson and reports both versions."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    _commit_lesson(
        lessons, scope, version=2, body=BODY_V2, exercise=EXERCISE_V2, expected_version=1
    )

    # The page names the newest lesson version; the session still pins version 1.
    second = _start(
        scope, records=records, lessons=lessons, sessions=sessions, ids=ids, lesson_version=2
    )
    # A caller that asks for the pinned version gets the same answer.
    third = _start(
        scope, records=records, lessons=lessons, sessions=sessions, ids=ids, lesson_version=1
    )

    for started in (second, third):
        assert started.session.id == first.session.id
        assert started.resumed is True
        assert started.lesson_state is SessionLessonState.SUPERSEDED
        assert started.latest_lesson_version == 2
        assert started.session.lesson_version == 1
        assert started.lesson.lesson.version == 1
        assert started.lesson.lesson.body == BODY_V1
        assert started.exercise == EXERCISE_V1
    assert second.exercise != EXERCISE_V2


def test_a_saved_draft_is_returned_as_a_draft_and_never_as_a_turn(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """An unsent draft and an interrupted answer come back as drafts, not as completed turns."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    turn = _tutor_turn(first.session.id, 1, "The committed answer that was validated.")
    event_id = _append_turn(engine, scope, turn)
    pointer = SessionTurnRef(event_id=event_id, index=1)

    learner_draft = SessionDraft(role=TurnRole.LEARNER, text="Unsent: the key is stored first.")
    current = _advance_session(
        records, scope, first.session, last_turn=pointer, draft=learner_draft
    )
    resumed = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    assert resumed.draft == learner_draft
    assert resumed.draft is not None
    assert resumed.draft.role is TurnRole.LEARNER
    assert resumed.draft.interrupted is False
    assert resumed.last_turn == turn
    assert resumed.last_turn is not None
    assert resumed.last_turn.text != resumed.draft.text

    interrupted = SessionDraft(
        role=TurnRole.TUTOR,
        text="Provisional tutor text the stream never finished.",
        interrupted=True,
    )
    _advance_session(records, scope, current, last_turn=pointer, draft=interrupted)
    recovered = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    assert recovered.draft == interrupted
    assert recovered.draft is not None
    assert recovered.draft.interrupted is True
    # The interrupted text is not a turn, and the last completed turn is still the committed one.
    assert recovered.last_turn == turn
    assert recovered.resumption is SessionResumption.OPEN
    assert tuple(row.record_id for row in _session_rows(records, scope)) == (first.session.id,)


def test_a_pointer_the_journal_cannot_satisfy_is_refused_rather_than_resumed(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A pointer naming a turn the journal does not hold is a defect, not a resumable session."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    dangling = _advance_session(
        records, scope, first.session, last_turn=SessionTurnRef(event_id=EVENT_MISSING, index=1)
    )

    with pytest.raises(InvalidDocumentFailure) as caught:
        _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)

    assert caught.value.details["field"] == "last_turn"

    # The newest committed turn sitting behind a pointer that names a later index is the other
    # shape of the same defect: turns are append-only, so nothing at the pointer's index is missing.
    _append_turn(
        engine,
        scope,
        _learner_turn(first.session.id, 1, "Committed at index one."),
        event_id=EVENT_SECOND,
    )
    _advance_session(
        records, scope, dangling, last_turn=SessionTurnRef(event_id=EVENT_SECOND, index=2)
    )
    with pytest.raises(InvalidDocumentFailure) as ahead:
        _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    assert ahead.value.details["field"] == "last_turn"


def test_the_response_carries_no_other_owners_content(
    scope: Scope,
    other_scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """Another owner's activity, lesson text, turn and draft appear nowhere in the response."""
    other_lessons = SqliteLessonStore(engine)
    other_lessons.commit_lesson(
        other_scope,
        LessonCommit(
            lesson=Lesson(
                activity_id=ACTIVITY_B,
                version=1,
                pack=SourcePackRef(pack_id=FOREIGN_PACK_ID, version=1),
                objective_id=OBJECTIVE_A,
                objective_version=1,
                rubric_version="1",
                body=OTHER_BODY,
                exercise=OTHER_EXERCISE,
            ),
            rubric_id=cast("RubricId", RUBRIC_B),
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=None,
            created_at=FIXED_TIME,
        ),
    )
    other_started = _start(
        other_scope,
        records=records,
        lessons=other_lessons,
        sessions=SqliteSessionStore(engine),
        ids=_SessionIds(first=50),
        activity_id=ACTIVITY_B,
        pack=SourcePackRef(pack_id=FOREIGN_PACK_ID, version=1),
    )
    _, other_pointer = _advance_turn(
        engine,
        other_scope,
        other_started.session,
        _tutor_turn(other_started.session.id, 1, OTHER_TURN_TEXT),
        event_id=EVENT_OTHER_OWNER,
    )
    _advance_session(
        records,
        other_scope,
        other_started.session,
        last_turn=other_pointer,
        draft=SessionDraft(role=TurnRole.LEARNER, text=OTHER_DRAFT_TEXT),
    )

    started = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=_SessionIds())
    rendered = repr(started)

    assert started.activity.id == ACTIVITY_A
    assert started.session.id != other_started.session.id
    assert started.session.activity_id == ACTIVITY_A
    assert started.lesson.lesson.activity_id == ACTIVITY_A
    assert started.lesson.lesson.body == BODY_V1
    assert started.draft is None
    assert started.last_turn is None
    for forbidden in (
        ACTIVITY_B,
        other_started.session.id,
        "Another learner's private lesson",
        OTHER_EXERCISE,
        OTHER_TURN_TEXT,
        OTHER_DRAFT_TEXT,
    ):
        assert forbidden not in rendered


def _advance_turn(
    engine: Engine,
    scope: Scope,
    session: StudySession,
    turn: TutorTurn,
    *,
    event_id: str,
) -> tuple[str, SessionTurnRef]:
    """Append one committed turn and return the pointer a session would store for it.

    Args:
        engine: This test's engine.
        scope: Owner and journey the row is scoped to.
        session: Session the turn belongs to.
        turn: Turn payload to store.
        event_id: `event:<uuid7>` identifier the row carries.

    Returns:
        The event identifier and the pointer naming the turn.
    """
    written = _append_turn(engine, scope, turn, event_id=event_id)
    return written, SessionTurnRef(event_id=written, index=turn.index)


def test_a_session_turn_is_read_only_inside_its_own_scope(
    scope: Scope,
    other_scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """A turn row filed under this session identifier but owned elsewhere is invisible."""
    ids = _SessionIds()
    first = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)
    _append_turn(
        engine,
        other_scope,
        _tutor_turn(first.session.id, 1, OTHER_TURN_TEXT),
        event_id=EVENT_OTHER_OWNER,
    )

    resumed = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=ids)

    assert resumed.session.id == first.session.id
    assert resumed.resumption is SessionResumption.OPEN
    assert resumed.last_turn is None


def test_a_request_the_runtime_could_not_serve_is_refused_by_its_contract(
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
) -> None:
    """A caller defect is refused as a defect before storage is consulted."""
    owner_scoped = Scope(owner_id=OWNER, journey_id=None)
    with pytest.raises(ValueError, match="journey-scoped"):
        _start(owner_scoped, records=records, lessons=lessons, sessions=sessions)
    with pytest.raises(ValueError, match="callable clock"):
        _start(scope, records=records, lessons=lessons, sessions=sessions, clock=object())
    with pytest.raises(ValueError, match="timezone-aware"):
        _start(
            scope,
            records=records,
            lessons=lessons,
            sessions=sessions,
            clock=lambda: datetime(2026, 12, 6, 9, 0),
        )
    with pytest.raises(ValueError, match="StartSessionRequest"):
        start_session(
            scope,
            cast("StartSessionRequest", object()),
            records=records,
            lessons=lessons,
            sessions=sessions,
            clock=_fixed_clock,
        )
    with pytest.raises(ValueError, match="positive lesson version"):
        StartSessionRequest(activity_id=ACTIVITY_A, lesson_version=0, pack=DEFAULT_PACK)
    finished = StudySession(
        id=cast("SessionId", "session:0190f3a0-4000-7000-8000-0000000007f0"),
        activity_id=ACTIVITY_A,
        lesson_version=1,
        pack=DEFAULT_PACK,
        status=StudySessionStatus.COMPLETE,
    )
    with pytest.raises(ValueError, match="committed active"):
        SessionCommit(session=finished, created_at=FIXED_TIME)
    open_session = finished.model_copy(update={"status": StudySessionStatus.ACTIVE})
    with pytest.raises(ValueError, match="timezone-aware"):
        SessionCommit(session=open_session, created_at=datetime(2026, 12, 6, 9, 0))
    with pytest.raises(ValueError, match="no last turn"):
        SessionCommit(
            session=open_session.model_copy(
                update={"draft": SessionDraft(role=TurnRole.LEARNER, text="Recovered too early.")}
            ),
            created_at=FIXED_TIME,
        )


def test_the_stored_session_is_hash_verified_and_a_tampered_row_is_refused(
    scope: Scope,
    engine: Engine,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    seed: Seed,
    lesson: StoredLesson,
) -> None:
    """The committed session round-trips with its hash, and a row altered outside it is refused."""
    started = _start(scope, records=records, lessons=lessons, sessions=sessions, ids=_SessionIds())
    stored = sessions.resumable_session(scope, ACTIVITY_A)

    assert stored is not None
    assert stored.session == started.session
    assert stored.version == 1
    assert stored.content_hash == payload_content_hash(started.session.model_dump(mode="json"))

    altered = started.session.model_dump(mode="json")
    altered["status"] = StudySessionStatus.COMPLETE.value
    with engine.begin() as connection:
        connection.execute(
            update(RECORDS).where(RECORDS.c.record_id == started.session.id).values(payload=altered)
        )
    with pytest.raises(InvalidDocumentFailure):
        sessions.resumable_session(scope, ACTIVITY_A)
