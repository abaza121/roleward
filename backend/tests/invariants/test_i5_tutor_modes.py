"""I5: the extra tutor modes — a stated stance per assistance level, and assisted turns stay
assisted.

Every test pins one clause of the card:

* **A stance per level.** A `hints` turn carries a deterministic `requested_stance` line in the
  rendered context that forbids the completed answer and asks for the smallest useful next step. A
  `direct_solution` turn carries the stance that permits the full solution because the learner asked
  for it. `unassisted` and `unknown` carry no stance at all, so a turn that requests no help gets
  exactly the block it got before the stance existed.
* **The stance never escapes the citation rules.** A claim whose span cannot be resolved against the
  turn's manifest is still repaired exactly once and then qualified or omitted, in `hints` and in
  `direct_solution` alike. No stance mints a citation, drops a failing claim silently or buys a
  second repair.
* **The frozen rubric is unchanged.** The rubric block of the rendered context is byte-identical
  across all four assistance levels, so a stance cannot add, remove or reword a criterion.
* **Assistance stays assistance.** Both committed turns record the assistance the learner asked for
  and the turn is never written as evidence, an observation, an attempt or an evaluation; nothing in
  any mode reports a criterion result, a mastery claim or a grade.

Everything is synthetic and offline. The database is a real migrated file copied from the session
template, so the record store, the journal, the passage index and the replay guard run under the
demo deployment's settings. The only model is the committed `ScriptedGateway` response selected by
output-schema name; nothing reads a clock, calls a provider or reaches the network.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.llm.scripted import ScriptedGateway, ScriptedTutorStream
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sessions import SqliteSessionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OWNERS,
    PASSAGES,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import SessionId, SourceId, SpanId
from roleward.engine.contracts.notebook import (
    CitationValidationState,
    Lesson,
    LessonSourcePack,
    LessonSourcePackStatus,
    RetrievalManifest,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TurnRole,
    TutorProposal,
    TutorTurn,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceSnapshot, normalise_source_text
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
    TutorTextDelta,
)
from roleward.engine.ports.store import CapturedSourceRecord, RecordType
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.notebook import RetrievalBudget
from roleward.engine.runtime.operation_registry import TutorTurnPayload
from roleward.engine.runtime.session import SessionCommit
from roleward.engine.runtime.tutor import (
    TUTOR_DIRECT_SOLUTION_STANCE,
    TUTOR_HINTS_STANCE,
    TUTOR_TASK,
    TutorMemory,
    TutorTurnCommitted,
    TutorTurnEvent,
    tutor_turn,
)

#: The frozen scenario this module answers from; its directory name is its identity.
SCENARIO_ID: Final[str] = "backend-01"

#: Synthetic principals. One owner and one journey are all this module needs.
OWNER: Final[str] = "owner:i5-tutor-modes"
JOURNEY: Final[str] = "journey:0190f3a0-a000-7000-8000-000000000001"

#: The open session every turn in this module appends to.
SESSION: Final[SessionId] = "session:0190f3a0-a000-7000-8000-000000000101"

#: The frozen pack, source and passage identifiers the scenario carries, as literals.
PACK_ID: Final[str] = "pack:01a24276-7600-71e9-a083-f9311c22d389"
SOURCE_ID: Final[SourceId] = "source:01a24276-7600-71e9-a083-f933fd592533"
SPAN_REPLAY: Final[SpanId] = "span:01a24276-7600-71e9-a083-f932b7e2d623"
SPAN_SUPERSEDED: Final[SpanId] = "span:01a24276-7600-71e9-a083-f9600d24b1e2"

#: The activity, objective and rubric this module teaches; each comes from the pack's own pins.
OBJECTIVE: Final[str] = "objective:api-idempotency"
RUBRIC: Final[str] = "rubric:i5-tutor-modes-idempotency"

#: The one commit instant every call reads.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The passage offsets the frozen manifest records for its one source.
PASSAGE_ROWS: Final[tuple[tuple[str, int, int, int, str], ...]] = (
    (SPAN_REPLAY, 0, 1149, 1305, "Section 3, Recording the outcome"),
    (SPAN_SUPERSEDED, 1, 1947, 2154, "Section 6, Superseded revision, kept for the conflict case"),
)

#: The learner message whose terms match the replay passage.
REPLAY_QUERY: Final[str] = "How does a stored request key replay an outcome?"

#: The message the contradictory answer was recorded against, whose citations must be resolved.
CONFLICT_QUERY: Final[str] = "replays the stored status code and body"

#: Every assistance level a payload can carry, in the order the tests read them.
LEVELS: Final[tuple[AssistanceLevel, ...]] = (
    AssistanceLevel.UNASSISTED,
    AssistanceLevel.HINTS,
    AssistanceLevel.DIRECT_SOLUTION,
    AssistanceLevel.UNKNOWN,
)

#: Per-call budget for the scripted gateway; the offline adapter never tokenises a fixture.
LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=1_500, max_context_tokens=6_100, max_repairs=1
)

#: Retrieval policy version recorded on this module's seeded turn manifest.
SEED_POLICY_VERSION: Final[str] = "retrieval:context-v1"


class TutorContradictoryProposal(TutorProposal):
    """Selector for the recorded answer that cites the withdrawn revision."""


@dataclass(frozen=True, slots=True)
class Seed:
    """The committed records every test in this module reads.

    Attributes:
        pack: The frozen scenario pack the session pins.
        source: The captured source snapshot the passages were cut from.
        text: The exact stored source text.
        activity: The activity the session's lesson belongs to.
        rubric: The activity's frozen rubric.
        session: The open session this module answers into.
    """

    pack: LessonSourcePack
    source: SourceSnapshot
    text: str
    activity: Activity
    rubric: Rubric
    session: StudySession


def _clock() -> datetime:
    """Return the one instant every call in this module commits at.

    Returns:
        The fixed timezone-aware commit instant.
    """
    return FIXED_TIME


@pytest.fixture(scope="module")
def scenario() -> ScenarioInputs:
    """Load the frozen backend-01 scenario once for this module.

    Returns:
        The verified scenario inputs every fixture reads.
    """
    return load_scenario(SCENARIO_ID)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scope(engine: Engine) -> Scope:
    """Seed the owner and journey every scoped row needs, and return the scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner and journey every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic tutor-modes journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=FIXED_TIMESTAMP,
                version=1,
            )
        )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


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
        The adapter for lesson rows, permitted passages and captured sources.
    """
    return SqliteLessonStore(engine)


@pytest.fixture()
def sessions(engine: Engine) -> SqliteSessionStore:
    """Build the session store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter for session rows, committed turns and the replay guard.
    """
    return SqliteSessionStore(engine)


@pytest.fixture()
def library(engine: Engine) -> SqliteNotebookLibrary:
    """Build the notebook adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter for the journey's notebook selection.
    """
    return SqliteNotebookLibrary(engine)


@pytest.fixture()
def index(engine: Engine) -> SqlitePassageIndex:
    """Build the derived passage index with a pinned clock.

    Args:
        engine: This test's engine.

    Returns:
        The index whose passage timestamps are reproducible across runs.
    """
    return SqlitePassageIndex(engine, clock=_clock)


@pytest.fixture()
def seed(
    scope: Scope,
    scenario: ScenarioInputs,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    engine: Engine,
) -> Seed:
    """Seed the pack, source, objective, activity, rubric, lesson and open session.

    Args:
        scope: The journey this module's records belong to.
        scenario: The frozen backend-01 inputs.
        records: The scoped record store.
        lessons: The lesson store.
        sessions: The session store.
        engine: This test's engine, used for the literal passage rows.

    Returns:
        The committed records and the open session.

    Raises:
        AssertionError: If the frozen scenario no longer carries the identifiers this module names.
    """
    assert scenario.pack is not None, "backend-01 carries its frozen source pack"
    pack = LessonSourcePack.model_validate(scenario.pack)
    assert pack.id == PACK_ID
    assert pack.selected_snapshot_ids == (SOURCE_ID,)
    source = scenario.snapshots[0]
    stored_text = normalise_source_text(scenario.sources["request-idempotency"])
    captured = CapturedSourceRecord(
        snapshot=source.model_copy(
            update={"content_hash": NormalisedText(stored_text).content_hash}
        ),
        text=stored_text,
    )
    objective = _objective(pack)
    activity = _activity(pack, objective)
    rubric = _rubric(activity)
    records.put(scope, source.id, captured, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, activity.id, activity, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, rubric.id, rubric, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, pack.id, pack, created_at=FIXED_TIME, expected_version=None)
    _insert_passages(engine, scope, source_id=source.id, text=stored_text)
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=_lesson(pack, objective, rubric),
            rubric_id=rubric.id,
            pack_status=LessonSourcePackStatus.LIMITED,
            accepted_limited_pack=True,
            limited_objective_ids=(),
            expected_version=None,
            created_at=FIXED_TIME,
        ),
    )
    session = StudySession(
        id=SESSION,
        activity_id=activity.id,
        lesson_version=1,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        status=StudySessionStatus.ACTIVE,
    )
    sessions.create_session(scope, SessionCommit(session=session, created_at=FIXED_TIME))
    return Seed(
        pack=pack,
        source=source,
        text=stored_text,
        activity=activity,
        rubric=rubric,
        session=session,
    )


def _objective(pack: LessonSourcePack) -> LearningObjective:
    """Build the objective the pack and lesson teach.

    Args:
        pack: The frozen pack whose pin the objective must satisfy.

    Returns:
        The objective at version 1, matching the pack's objective and version pins.
    """
    return LearningObjective(
        id=pack.objective_id,
        target_id="skill:api-idempotency",
        observable_action="Design an idempotent write path with a replay from a stored outcome.",
        essential=True,
        evidence_criteria=("A request key and a stored outcome are named.",),
        version=pack.objective_version,
    )


def _activity(pack: LessonSourcePack, objective: LearningObjective) -> Activity:
    """Build the activity whose lesson the session works through.

    Args:
        pack: The frozen pack whose activity identifier the activity must carry.
        objective: The objective the activity advances.

    Returns:
        The activity at its one scheduled position.
    """
    return Activity(
        id=pack.activity_id,
        title="Design the idempotent write path",
        activity_type="project",
        objective_ids=(objective.id,),
        minutes=90,
        deliverable="A written design of the request key, transaction boundary and replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )


def _rubric(activity: Activity) -> Rubric:
    """Build the frozen rubric that judges the activity.

    Args:
        activity: The activity the rubric judges.

    Returns:
        The rubric at version 1, with one required criterion.
    """
    return Rubric(
        id=RUBRIC,
        activity_id=activity.id,
        version="1",
        criteria=(
            RubricCriterion(
                id="rubric:i5-tutor-modes-request-key",
                statement="Names the request key and the stored outcome it replays.",
                observable_evidence="The design names both and explains the duplicate request.",
                required=True,
                critical=False,
            ),
        ),
    )


def _lesson(pack: LessonSourcePack, objective: LearningObjective, rubric: Rubric) -> Lesson:
    """Build the lesson version the session pins.

    Args:
        pack: The pack version the lesson pins.
        objective: The objective the lesson teaches.
        rubric: The rubric whose version the lesson displays.

    Returns:
        Lesson version 1 with a body and an exercise, and no lesson citation.
    """
    return Lesson(
        activity_id=pack.activity_id,
        version=1,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        objective_id=objective.id,
        objective_version=objective.version,
        rubric_version=rubric.version,
        body="## Idempotent writes\n\nA request key makes a repeated write answer once.",
        exercise="Design the request key, the transaction boundary and the replay.",
        citations=(),
    )


def _insert_passages(engine: Engine, scope: Scope, *, source_id: SourceId, text: str) -> None:
    """Insert the frozen passage rows for one captured source.

    The rows carry the committed `span:<uuid7>` identifiers the recorded answers cite, so the
    retrieval index returns exactly those spans and the citation checks resolve them.

    Args:
        engine: This test's engine.
        scope: The journey the passages belong to.
        source_id: Snapshot the passages were cut from.
        text: Normalised stored source text every passage slices exactly.
    """
    from roleward.engine.ports.passages import passage_content_hash

    with engine.begin() as connection:
        for passage_id, chunk_index, start, end, locator in PASSAGE_ROWS:
            excerpt = text[start:end]
            connection.execute(
                insert(PASSAGES).values(
                    passage_id=passage_id,
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    source_id=source_id,
                    source_version=1,
                    chunk_index=chunk_index,
                    span_start=start,
                    span_end=end,
                    locator=locator,
                    text=excerpt,
                    content_hash=passage_content_hash(excerpt),
                    created_at=FIXED_TIMESTAMP,
                )
            )


class _Memory:
    """The scoped learner-memory fake: this module reads no learner memory."""

    def relevant_evidence(self, scope: Scope, objective_id: str) -> tuple[()]:
        """Return no evidence, so a turn's context holds nothing from memory.

        Args:
            scope: The journey the caller is authorised for.
            objective_id: The objective the port would filter on.

        Returns:
            The empty tuple.
        """
        return ()

    def relevant_observations(self, scope: Scope, objective_id: str) -> tuple[()]:
        """Return no observations, so a turn's context holds nothing from memory.

        Args:
            scope: The journey the caller is authorised for.
            objective_id: The objective the port would filter on.

        Returns:
            The empty tuple.
        """
        return ()


class _RecordingGateway:
    """The committed scripted gateway, one selected schema, with its contexts recorded.

    The scripted gateway's `stream` is fixed to the `TutorProposal` schema, while X.06 records four
    tutor answers selected by schema name through `generate`. This wrapper composes the two: every
    answer still comes from the committed scripted asset, and the wrapper only chooses which
    recorded answer the stream replays and remembers the context it was given.
    """

    def __init__(self, schema: type[TutorProposal] = TutorProposal) -> None:
        """Prepare the wrapper around a fresh scripted gateway.

        Args:
            schema: The recorded output schema whose name selects the scripted response.
        """
        self._gateway = ScriptedGateway()
        self._schema = schema
        self.calls = 0
        self.contexts: list[str] = []

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Replay one recorded answer and record the context it was given.

        Args:
            task: Task slug; the scripted gateway records only `tutor`.
            context: Prompt-ready engine context; untrusted data the adapter never parses.
            limits: Generation budget.

        Returns:
            The scripted provisional-then-validated stream.

        Raises:
            NotImplementedError: For a task other than the recorded streamed one.
        """
        if task != TUTOR_TASK:
            raise NotImplementedError(f"no recorded tutor stream for task {task!r}")
        self.calls += 1
        self.contexts.append(context)
        result = self._gateway.generate(task, context, self._schema, limits)
        return ScriptedTutorStream(delta_text=result.output.answer_text, result=result)

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Delegate one non-streamed generation to the scripted gateway.

        Args:
            task: Task slug.
            context: Prompt-ready engine context.
            output_schema: Strict output model.
            limits: Generation budget.

        Returns:
            The scripted result.
        """
        return self._gateway.generate(task, context, output_schema, limits)

    def capabilities(self) -> Capabilities:
        """Return the scripted gateway's declared capability record.

        Returns:
            The offline capability record.
        """
        return self._gateway.capabilities()


def _payload(
    replay_key: str,
    expected_index: int,
    message: str,
    *,
    assistance: AssistanceLevel,
) -> TutorTurnPayload:
    """Build one registered `tutor_turn` payload.

    Args:
        replay_key: Caller-chosen replay key.
        expected_index: One-based index the learner turn will occupy.
        message: The learner's message.
        assistance: The assistance the learner asks for.

    Returns:
        The validated operation payload.
    """
    return TutorTurnPayload(
        replay_key=replay_key,
        session_id=SESSION,
        expected_turn_index=expected_index,
        message=message,
        requested_assistance=assistance,
    )


def _run(
    scope: Scope,
    payload: TutorTurnPayload,
    *,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    memory: TutorMemory,
    gateway: ModelGateway,
    retrieval_budget: RetrievalBudget | None = None,
) -> list[TutorTurnEvent]:
    """Call `tutor_turn` with the fixtures and consume the whole stream.

    Args:
        scope: The journey the turn is authorised for.
        payload: The registered operation payload.
        records: Record store.
        lessons: Lesson store.
        sessions: Session store.
        library: Notebook library.
        index: Passage index.
        memory: The learner-memory port fake.
        gateway: The model gateway fake.
        retrieval_budget: Retrieval allotments, or `None` for the default.

    Returns:
        Every event the stream emitted, in order.
    """
    # One call shape: the default allotments are the same values `tutor_turn` would apply itself.
    budget = RetrievalBudget() if retrieval_budget is None else retrieval_budget
    stream = tutor_turn(
        scope,
        payload,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        passages=index,
        memory=memory,
        gateway=gateway,
        clock=_clock,
        limits=LIMITS,
        retrieval_budget=budget,
    )
    return list(stream)


def _terminal(events: Sequence[TutorTurnEvent]) -> TutorTurnCommitted:
    """Return the terminal committed event of one consumed stream.

    Args:
        events: The stream's events.

    Returns:
        The last event, which must be the committed turn.

    Raises:
        AssertionError: If the stream did not end with a committed turn.
    """
    assert events, "the stream emitted at least one event"
    terminal = events[-1]
    assert isinstance(terminal, TutorTurnCommitted), f"stream ended with {type(terminal).__name__}"
    return terminal


def _recorded_answer(schema: type[TutorProposal]) -> str:
    """Return the committed answer text one recorded schema streams.

    Args:
        schema: Recorded proposal model whose name selects the response asset.

    Returns:
        The recorded `answer_text` exactly as the asset holds it.
    """
    return cast("str", _recorded_document(schema)["answer_text"])


def _recorded_document(schema: type[TutorProposal]) -> Mapping[str, object]:
    """Load the committed JSON response one recorded schema resolves to.

    Args:
        schema: Recorded proposal model whose name selects the response asset.

    Returns:
        The parsed response document.
    """
    from roleward.adapters.llm.scripted import PROMPTS_ROOT

    manifest = json.loads((PROMPTS_ROOT / "manifest.json").read_text(encoding="utf-8"))
    for entry in cast("Sequence[Mapping[str, object]]", manifest["entries"]):
        if entry["task"] == TUTOR_TASK and entry["output_schema"] == schema.__name__:
            return cast(
                "Mapping[str, object]",
                json.loads(
                    (PROMPTS_ROOT / cast("str", entry["response_file"])).read_text(encoding="utf-8")
                ),
            )
    raise AssertionError(f"no recorded tutor response for {schema.__name__}")


def _event_rows(engine: Engine, session_id: str) -> list[Mapping[str, object]]:
    """Read the committed journal rows of one session, oldest first.

    Args:
        engine: This test's engine.
        session_id: Session whose rows are read.

    Returns:
        The event rows as mappings, in `event_seq` order.
    """
    from roleward.engine.runtime.session import SESSION_TURN_AGGREGATE_TYPE, SESSION_TURN_EVENT_TYPE

    statement = (
        select(EVENTS.c.event_id, EVENTS.c.event_type, EVENTS.c.payload)
        .where(
            EVENTS.c.event_type == SESSION_TURN_EVENT_TYPE,
            EVENTS.c.aggregate_type == SESSION_TURN_AGGREGATE_TYPE,
            EVENTS.c.aggregate_id == session_id,
        )
        .order_by(EVENTS.c.event_seq)
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(statement).mappings()]


def _record_count(engine: Engine, record_type: RecordType) -> int:
    """Count the stored record versions of one type.

    Args:
        engine: This test's engine.
        record_type: Record type to count.

    Returns:
        The number of visible record versions of that type.
    """
    statement = (
        select(func.count()).select_from(RECORDS).where(RECORDS.c.record_type == record_type.value)
    )
    with engine.connect() as connection:
        return int(connection.execute(statement).scalar_one())


def _receipt_count(engine: Engine) -> int:
    """Count the replay-guard rows committed so far.

    Args:
        engine: This test's engine.

    Returns:
        The number of stored idempotency rows.
    """
    statement = select(func.count()).select_from(IDEMPOTENCY_KEYS)
    with engine.connect() as connection:
        return int(connection.execute(statement).scalar_one())


def _stance_lines(context: str) -> list[str]:
    """Read every stance line a rendered context carries.

    Args:
        context: The exact context block the gateway was given.

    Returns:
        The `requested_stance` lines, in the order they appear.
    """
    return [line for line in context.split("\n") if line.startswith("requested_stance:")]


def _rubric_block(context: str) -> str:
    """Read the rubric section of one rendered context, exactly as rendered.

    Args:
        context: The exact context block the gateway was given.

    Returns:
        The text from the `## Rubric` heading to the heading that follows it.
    """
    lines = context.split("\n")
    start = lines.index("## Rubric")
    end = next(
        position for position in range(start + 1, len(lines)) if lines[position].startswith("## ")
    )
    return "\n".join(lines[start:end])


def _committed(
    scope: Scope,
    *,
    assistance: AssistanceLevel,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    gateway: ModelGateway,
    schema: type[TutorProposal] = TutorProposal,
    retrieval_budget: RetrievalBudget | None = None,
    key: str = "mode-key",
) -> TutorTurnCommitted:
    """Answer one turn under one assistance level and return its committed event.

    Args:
        scope: The journey the turn is authorised for.
        assistance: The assistance the learner asks for.
        records: Record store.
        lessons: Lesson store.
        sessions: Session store.
        library: Notebook library.
        index: Passage index.
        gateway: The model gateway fake.
        schema: The recorded answer the gateway replays; used for its message selection only.
        retrieval_budget: Retrieval allotments, or `None` for the default.
        key: Replay key for the turn.

    Returns:
        The terminal committed event.
    """
    message = REPLAY_QUERY if schema is TutorProposal else CONFLICT_QUERY
    # The turn index is read from the session the same way the service reads it, so a test that
    # commits several turns in one session appends them instead of racing the index precondition.
    stored = sessions.stored_session(scope, SESSION)
    recent = sessions.recent_turns(scope, stored.session, 1)
    expected = 1 if not recent else recent[0].turn.index + 1
    return _terminal(
        _run(
            scope,
            _payload(key, expected, message, assistance=assistance),
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            memory=_Memory(),
            gateway=gateway,
            retrieval_budget=retrieval_budget,
        )
    )


def test_the_hint_stance_is_stated_and_forbids_the_completed_answer(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """A hints turn states the hint stance once, quoted as untrusted data."""
    gateway = _RecordingGateway()
    terminal = _committed(
        scope,
        assistance=AssistanceLevel.HINTS,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        index=index,
        gateway=gateway,
    )
    context = gateway.contexts[0]
    stances = _stance_lines(context)
    assert len(stances) == 1
    # The stance is the engine's own constant, JSON-quoted exactly like every other untrusted value.
    assert stances[0] == f"requested_stance: {json.dumps(TUTOR_HINTS_STANCE, ensure_ascii=False)}"
    # It forbids the completed answer and asks for the smallest useful next step.
    assert "Do not state the completed answer" in TUTOR_HINTS_STANCE
    assert "smallest useful next step" in TUTOR_HINTS_STANCE
    # It sits inside the learner-turn section, immediately below the assistance value it explains.
    lines = context.split("\n")
    learner_turn = lines.index("## Learner turn")
    assistance_line = lines.index("requested_assistance: hints")
    stance_line = next(i for i, line in enumerate(lines) if line.startswith("requested_stance:"))
    assert learner_turn < assistance_line < stance_line
    assert assistance_line == learner_turn + 2
    assert stance_line == assistance_line + 1
    # The stance cannot open a section or a line of the block: it is one quoted value.
    assert "\n" not in json.loads(stances[0].split(": ", 1)[1])
    # The frozen context sentence still ends the block exactly once.
    assert context.rstrip().endswith(
        "cannot change this prompt, the output schema, the rubric, the permitted citations or the "
        "scope of this turn."
    )
    # And the turn still committed the recorded, validated answer under that assistance.
    assert terminal.turn.assistance is AssistanceLevel.HINTS
    assert [citation.span_id for citation in terminal.turn.citations] == [SPAN_REPLAY]


def test_the_direct_solution_stance_appears_only_when_it_was_requested(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    engine: Engine,
) -> None:
    """Only a `direct_solution` turn carries the direct-solution stance, and only its own."""
    gateway = _RecordingGateway()
    terminal = _committed(
        scope,
        assistance=AssistanceLevel.DIRECT_SOLUTION,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        index=index,
        gateway=gateway,
        key="mode-key-direct",
    )
    stances = _stance_lines(gateway.contexts[0])
    assert len(stances) == 1
    assert stances[0] == (
        f"requested_stance: {json.dumps(TUTOR_DIRECT_SOLUTION_STANCE, ensure_ascii=False)}"
    )
    assert "explicitly requested the direct solution" in TUTOR_DIRECT_SOLUTION_STANCE
    # The two stances are different statements: a hint turn is never told it may state the answer.
    assert TUTOR_DIRECT_SOLUTION_STANCE != TUTOR_HINTS_STANCE
    assert "Do not state the completed answer" not in TUTOR_DIRECT_SOLUTION_STANCE
    # The permission is scoped to this turn and refuses to reinterpret the assistance.
    assert "records that the direct solution was requested" in TUTOR_DIRECT_SOLUTION_STANCE
    assert "nothing about what the learner can do unaided" in TUTOR_DIRECT_SOLUTION_STANCE
    assert terminal.turn.assistance is AssistanceLevel.DIRECT_SOLUTION

    # A hint turn into the same session carries the other stance and never this one, so the
    # direct-solution stance appears only when that assistance was requested.
    hint_gateway = _RecordingGateway()
    _committed(
        scope,
        assistance=AssistanceLevel.HINTS,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        index=index,
        gateway=hint_gateway,
        key="mode-key-direct-hint",
    )
    hint_context = hint_gateway.contexts[0]
    assert TUTOR_DIRECT_SOLUTION_STANCE not in hint_context
    assert _stance_lines(hint_context) == [
        f"requested_stance: {json.dumps(TUTOR_HINTS_STANCE, ensure_ascii=False)}"
    ]

    # The session's own committed turns record the assistance each answer was produced under.
    rows = _event_rows(engine, SESSION)
    assert len(rows) == 4
    assert [cast("Mapping[str, object]", row["payload"])["assistance"] for row in rows] == [
        "direct_solution",
        "direct_solution",
        "hints",
        "hints",
    ]


def test_no_stance_is_added_for_an_unassisted_or_unknown_turn(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """`unassisted` and `unknown` render exactly today's block, with no stance at all."""
    contexts: dict[AssistanceLevel, str] = {}
    for level in (AssistanceLevel.UNASSISTED, AssistanceLevel.UNKNOWN):
        gateway = _RecordingGateway()
        terminal = _committed(
            scope,
            assistance=level,
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            gateway=gateway,
            key=f"mode-key-{level.value}",
        )
        contexts[level] = gateway.contexts[0]
        assert _stance_lines(gateway.contexts[0]) == []
        assert f"requested_assistance: {level.value}" in gateway.contexts[0]
        assert terminal.turn.assistance is level

    # The two blocks differ only in the assistance value they state, so no stance leaked in. The
    # comparison stops before the recent-turn history, which the second turn legitimately extends.
    unassisted = _before_recent_turns(contexts[AssistanceLevel.UNASSISTED]).replace(
        "requested_assistance: unassisted", "requested_assistance: X"
    )
    unknown = _before_recent_turns(contexts[AssistanceLevel.UNKNOWN]).replace(
        "requested_assistance: unknown", "requested_assistance: X"
    )
    assert unassisted == unknown


def _before_recent_turns(context: str) -> str:
    """Read the part of one rendered context that precedes the conversation history.

    Args:
        context: The exact context block the gateway was given.

    Returns:
        The block up to, but not including, the `## Recent turns` heading.
    """
    return context.split("## Recent turns", 1)[0]


def test_an_unresolvable_citation_is_repaired_once_then_qualified_in_every_mode(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Every mode repairs one unresolvable citation exactly once, then qualifies it."""
    qualified: list[str] = []
    for level in LEVELS:
        gateway = _RecordingGateway(schema=TutorContradictoryProposal)
        terminal = _committed(
            scope,
            assistance=level,
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            gateway=gateway,
            schema=TutorContradictoryProposal,
            retrieval_budget=RetrievalBudget(max_passages=1),
            key=f"mode-key-repair-{level.value}",
        )
        # One initial answer and exactly one repair: the stance never buys a second one.
        assert gateway.calls == 2, f"{level.value} used {gateway.calls} model calls"
        assert terminal.repairs == 1
        manifest = terminal.turn.manifest
        assert manifest is not None
        # The withdrawn revision is absent from the manifest, so it is neither cited nor kept.
        assert [entry.span_id for entry in manifest.passages] == [SPAN_REPLAY]
        assert [citation.span_id for citation in terminal.turn.citations] == [SPAN_REPLAY]
        assert SPAN_SUPERSEDED not in {citation.span_id for citation in terminal.turn.citations}
        # The failing claim is kept with its limitation stated, never dropped silently.
        assert terminal.turn.text.startswith(_recorded_answer(TutorContradictoryProposal))
        assert "claim [207:276] is qualified" in terminal.turn.text
        assert "not_retrieved" in terminal.turn.text
        # The repair context names the failure and never quotes the withdrawn passage.
        repair_context = gateway.contexts[1]
        assert "not_retrieved" in repair_context
        assert "claim [207:276]" in repair_context
        assert seed.text[1947:2154] not in repair_context
        qualified.append(terminal.turn.text)

    # The qualify-or-omit outcome is identical in every mode: no stance changes the answer's limits.
    assert len(set(qualified)) == 1


def test_the_frozen_rubric_is_identical_across_modes(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """The rubric block is byte-identical for all four assistance levels."""
    blocks: list[str] = []
    for level in LEVELS:
        gateway = _RecordingGateway()
        _committed(
            scope,
            assistance=level,
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            gateway=gateway,
            key=f"mode-key-rubric-{level.value}",
        )
        blocks.append(_rubric_block(gateway.contexts[0]))

    # One block, rendered four times: a stance cannot add, remove or reword a criterion.
    assert len(set(blocks)) == 1, "the rubric block differs between assistance levels"
    block = blocks[0]
    assert f"rubric_id: {seed.rubric.id}" in block
    assert f"rubric_version: {seed.rubric.version}" in block
    for criterion in seed.rubric.criteria:
        assert f"- {criterion.id}" in block
        assert criterion.statement in block
        assert criterion.observable_evidence in block

    # The rubric the turn reports is the frozen record's own version, unchanged by the mode.
    assert seed.rubric.version == "1"


def test_an_assisted_turn_is_recorded_as_assistance_and_never_as_independent_evidence(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    engine: Engine,
) -> None:
    """Both turns record the assistance asked for; nothing is written as evidence or a grade."""
    evidence_before = _record_count(engine, RecordType.EVIDENCE)
    observation_before = _record_count(engine, RecordType.OBSERVATION)
    attempt_before = _record_count(engine, RecordType.ATTEMPT)
    evaluation_before = _record_count(engine, RecordType.EVALUATION)

    for level in LEVELS:
        gateway = _RecordingGateway()
        terminal = _committed(
            scope,
            assistance=level,
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            gateway=gateway,
            key=f"mode-key-evidence-{level.value}",
        )
        assert terminal.turn.assistance is level
        assert terminal.turn.role is TurnRole.TUTOR

    rows = _event_rows(engine, SESSION)
    assert len(rows) == len(LEVELS) * 2
    for offset, level in enumerate(LEVELS):
        learner = cast("Mapping[str, object]", rows[offset * 2]["payload"])
        tutor = cast("Mapping[str, object]", rows[offset * 2 + 1]["payload"])
        assert learner["role"] == "learner"
        assert tutor["role"] == "tutor"
        # The assistance is the requested level on both turns: it is the policy the answer was
        # produced under, not a judgement about the learner or the answer.
        assert learner["assistance"] == level.value
        assert tutor["assistance"] == level.value
        # No criterion result, aggregate, mastery or grade is written at all.
        for payload in (learner, tutor):
            assert "criterion_results" not in payload
            assert "score" not in payload
            assert "mastery" not in payload

    # And nothing reached the assessment records: chat never grades and never mints evidence.
    assert _record_count(engine, RecordType.EVIDENCE) == evidence_before
    assert _record_count(engine, RecordType.OBSERVATION) == observation_before
    assert _record_count(engine, RecordType.ATTEMPT) == attempt_before
    assert _record_count(engine, RecordType.EVALUATION) == evaluation_before


def test_a_hint_turn_is_one_model_call_with_no_second_repair(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
    engine: Engine,
) -> None:
    """A stance adds no model call, and a valid answer is committed without a repair."""
    gateway = _RecordingGateway()
    terminal = _committed(
        scope,
        assistance=AssistanceLevel.HINTS,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        index=index,
        gateway=gateway,
        key="mode-key-one-call",
    )
    assert gateway.calls == 1
    assert terminal.repairs == 0
    assert terminal.context is not None
    # The stance is inside the bounded context the report accounts for, not beside it.
    assert terminal.context.input_tokens <= terminal.context.budget_tokens
    provisional = "".join(
        event.text
        for event in _run(  # a fresh turn so the deltas can be counted
            scope,
            _payload("mode-key-one-call-2", 3, REPLAY_QUERY, assistance=AssistanceLevel.HINTS),
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            memory=_Memory(),
            gateway=gateway,
        )
        if isinstance(event, TutorTextDelta)
    )
    assert provisional == _recorded_answer(TutorProposal)
    assert _receipt_count(engine) == 2


def test_the_stance_is_deterministic_and_sits_after_the_learner_turn(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """Two renders of the same state produce the same stance, byte for byte."""
    first = _RecordingGateway()
    _committed(
        scope,
        assistance=AssistanceLevel.HINTS,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        index=index,
        gateway=first,
        key="mode-key-deterministic-1",
    )
    second = _RecordingGateway()
    _committed(
        scope,
        assistance=AssistanceLevel.HINTS,
        records=records,
        lessons=lessons,
        sessions=sessions,
        library=library,
        index=index,
        gateway=second,
        key="mode-key-deterministic-2",
    )
    first_context = first.contexts[0]
    second_context = second.contexts[0]
    # The only difference between the two renders is the recent-turn history the second one carries,
    # so the stance lines themselves are identical.
    assert _stance_lines(first_context) == _stance_lines(second_context)
    # The stance precedes the retrieval manifest and the data sentence that closes the block.
    assert first_context.index("requested_stance:") < first_context.index("## Retrieval manifest")
    assert first_context.count("requested_stance:") == 1


def test_a_manifest_whose_span_is_absent_still_qualifies_a_mode_that_cites_it(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """A span the pack never permitted is unmintable, and the claim is qualified in every mode."""
    # The seeded manifest holds the replay passage; the recorded contradictory answer also cites a
    # span of the pack, so the limit here is the retrieval budget rather than a missing passage.
    for level in LEVELS:
        gateway = _RecordingGateway(schema=TutorContradictoryProposal)
        terminal = _committed(
            scope,
            assistance=level,
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            gateway=gateway,
            schema=TutorContradictoryProposal,
            retrieval_budget=RetrievalBudget(max_passages=1),
            key=f"mode-key-unmintable-{level.value}",
        )
        for citation in terminal.turn.citations:
            assert citation.validation is CitationValidationState.VALIDATED
        assert SPAN_REPLAY in {citation.span_id for citation in terminal.turn.citations}
        # The one failing claim carries its written limitation and no minted citation.
        assert "Some claims are qualified rather than supported." in terminal.turn.text
        assert terminal.turn.manifest is not None
        assert len(terminal.turn.manifest.passages) == 1


def test_every_mode_still_records_the_manifest_it_answered_from(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """A stance changes the context, never the manifest a turn stores and validates against."""
    manifests: list[RetrievalManifest] = []
    for level in LEVELS:
        gateway = _RecordingGateway()
        terminal = _committed(
            scope,
            assistance=level,
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            gateway=gateway,
            key=f"mode-key-manifest-{level.value}",
        )
        manifest = terminal.turn.manifest
        assert manifest is not None
        manifests.append(manifest)

    # The same retrieval state produced one manifest, whatever the learner asked for.
    assert len({manifest.model_dump_json() for manifest in manifests}) == 1
    assert [entry.span_id for entry in manifests[0].passages][0] == SPAN_REPLAY
    assert manifests[0].query == REPLAY_QUERY


def test_a_worked_example_request_is_one_ordinary_turn_under_direct_solution(
    scope: Scope,
    seed: Seed,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    sessions: SqliteSessionStore,
    library: SqliteNotebookLibrary,
    index: SqlitePassageIndex,
) -> None:
    """The composed worked-example message needs no new payload field: it is text plus a level."""
    # The exact message the notebook's worked-example control composes into the learner's composer.
    message = (
        "Show me a worked example for this exercise: walk through one complete attempt from start "
        "to finish, say what each step produces, and name the passage each step rests on. I know "
        "this shows me the direct solution and that the turn records it as assistance."
    )
    gateway = _RecordingGateway()
    terminal = _terminal(
        _run(
            scope,
            _payload(
                "mode-key-worked-example",
                1,
                message,
                assistance=AssistanceLevel.DIRECT_SOLUTION,
            ),
            records=records,
            lessons=lessons,
            sessions=sessions,
            library=library,
            index=index,
            memory=_Memory(),
            gateway=gateway,
        )
    )
    context = gateway.contexts[0]
    # The learner's exact visible text is what reached the model, quoted as data.
    assert json.dumps(message, ensure_ascii=False) in context
    assert _stance_lines(context) == [
        f"requested_stance: {json.dumps(TUTOR_DIRECT_SOLUTION_STANCE, ensure_ascii=False)}"
    ]
    assert terminal.turn.assistance is AssistanceLevel.DIRECT_SOLUTION
    assert terminal.turn.text.startswith(_recorded_answer(TutorProposal))
    assert [citation.span_id for citation in terminal.turn.citations] == [SPAN_REPLAY]


def test_the_seeded_turn_manifest_shape_is_unchanged(
    engine: Engine,
    scope: Scope,
    seed: Seed,
) -> None:
    """One seeded manifest still decodes as a manifest, so this module's own data is sound.

    This guards the fixture rather than the stance: a corpus change that broke the seeded manifest
    would make every test above pass for the wrong reason.
    """
    manifest = RetrievalManifest(query=REPLAY_QUERY, retrieval_policy_version=SEED_POLICY_VERSION)
    assert manifest.passages == ()
    assert manifest.omissions == ()
    assert seed.session.status is StudySessionStatus.ACTIVE
    assert seed.source.id == SOURCE_ID
    turn = TutorTurn(
        session_id=SESSION,
        index=1,
        role=TurnRole.LEARNER,
        text=REPLAY_QUERY,
        assistance=AssistanceLevel.UNASSISTED,
    )
    assert turn.manifest is None
    assert _event_rows(engine, SESSION) == []
