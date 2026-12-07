"""I4.02: judging one immutable attempt against the frozen rubric it named.

Each test pins one clause of the card:

* **The assessor's view is minimal.** The context it receives holds the stored attempt, the activity
  and objectives it answers, the pinned lesson version, the one frozen rubric and the passages that
  lesson cited. A session draft, a tutor suggestion, a reviewed profile, another rubric and an
  unselected source are all seeded and proved absent.
* **Exactly one result per criterion.** A missing, duplicate or unknown criterion is refused
  with the criterion named, and an outcome outside the closed vocabulary is refused the same way.
* **Exact excerpts.** The stored response is the only text a judgement may quote; the committed
  fabricated excerpt and a moved span are both refused rather than matched loosely.
* **The rubric cannot move.** An attempt that named one rubric version is refused once the stored
  rubric is a later version, before any model call.
* **No model-supplied grade.** An added aggregate field is refused by the strict contract, and an
  overall verdict, score, mastery claim or hiring probability written into prose is refused by the
  runtime scan. The aggregate is computed by the published rules.
* **Aggregate rules.** All required met is `met`, a critical failure is `not_met`, missing
  critical evidence is `insufficient_evidence`, progress without a critical failure is
  `partially_met`, failed required criteria with no progress are `not_met`, and criteria that
  cannot be judged are `insufficient_evidence`. Optional criteria never decide.
* **Observations reference known concepts.** An observation naming a skill the activity does not
  target is refused; the committed observation that names `skill:api-idempotency` is accepted.
* **T17/T18 fail closed.** The committed fabricated-excerpt response and a model-supplied grade each
  produce a typed refusal and no evaluation row.

Everything is synthetic and offline. The committed `assessor/v1` responses are the only model; a
throwaway prompt tree built in `tmp_path` replays a modified recording through the same scripted
adapter when a truth-table row has no committed case. Databases are real migrated files, so records,
lessons, passages and evaluations run under the same WAL, foreign-key, transaction and hash rules as
the demo deployment. Timestamps and identifiers are fixed, so a rerun cannot change a stored value.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, Self, cast

import pytest
from pydantic import Field, model_validator
from sqlalchemy import Engine, event, func, insert, select

from roleward.adapters.llm.scripted import PROMPTS_ROOT, ScriptedGateway
from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.evaluations import SqliteEvaluationStore
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OWNERS,
    PASSAGES,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.assessment import (
    AssessorProposal,
    Attempt,
    Evaluation,
    Observation,
    ObservationStatus,
    ResponseExcerpt,
)
from roleward.engine.contracts.base import PlainProse, StrictModel
from roleward.engine.contracts.enums import CoverageState, ErrorCode, RubricOutcome
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    EvaluationId,
    ObjectiveId,
    ObservationId,
    ProfileId,
    RubricId,
    RunId,
    SessionId,
    SourceId,
)
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    Lesson,
    LessonSourcePack,
    LessonSourcePackStatus,
    SessionDraft,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TurnRole,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    Rubric,
    RubricCriterion,
    RubricCriterionId,
)
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.passages import passage_content_hash
from roleward.engine.ports.store import CapturedSourceRecord, NotFoundFailure, RecordType
from roleward.engine.runtime.assessment import (
    ASSESSOR_GENERATION_LIMITS,
    ASSESSOR_TASK,
    AssessmentProposalFailure,
    assess_attempt,
)
from roleward.engine.runtime.errors import ConflictFailure, ProviderFailure
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.operation_registry import AssessAttemptPayload

#: The two synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i4-assessment"
OTHER_OWNER: Final[str] = "owner:i4-assessment-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000701"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000702"

#: The one activity and objective the assessor judges.
ACTIVITY_ID: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000711"
UNRELATED_ACTIVITY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000712"
OBJECTIVE_ID: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_TARGET: Final[str] = "skill:api-idempotency"

#: The frozen rubric and its five criterion identifiers, matching the committed annotation.
RUBRIC_ID: Final[RubricId] = "rubric:api-idempotency-written-answer"
RUBRIC_VERSION: Final[str] = "api-idempotency/v1"
REVISED_RUBRIC_VERSION: Final[str] = "api-idempotency/v2"
UNRELATED_RUBRIC_ID: Final[RubricId] = "rubric:di-lifetimes-registration"
UNRELATED_RUBRIC_VERSION: Final[str] = "di-lifetimes/v1"
UNRELATED_RUBRIC_SENTINEL: Final[str] = "This unrelated rubric must never reach the assessor view."

CRITERION_DURABLE: Final[RubricCriterionId] = "rubric:idempotency-durable-key"
CRITERION_COORDINATION: Final[RubricCriterionId] = "rubric:idempotency-atomic-coordination"
CRITERION_STORED: Final[RubricCriterionId] = "rubric:idempotency-stored-outcome"
CRITERION_CONFLICT: Final[RubricCriterionId] = "rubric:idempotency-conflict-retry"
CRITERION_BOUNDARY: Final[RubricCriterionId] = "rubric:idempotency-failure-boundary"
CRITERIA: Final[tuple[RubricCriterionId, ...]] = (
    CRITERION_DURABLE,
    CRITERION_COORDINATION,
    CRITERION_STORED,
    CRITERION_CONFLICT,
    CRITERION_BOUNDARY,
)
UNKNOWN_CRITERION: Final[RubricCriterionId] = "rubric:not-declared"

#: The committed rubric statements, in criterion order.
STATEMENTS: Final[Mapping[RubricCriterionId, str]] = {
    CRITERION_DURABLE: (
        "Names a durable, shared request key that survives a process restart and is visible to "
        "more than one instance."
    ),
    CRITERION_COORDINATION: (
        "Explains how two instances agree that only one of them runs the handler for one key, for "
        "example a unique constraint or a serialised transaction."
    ),
    CRITERION_STORED: (
        "Replays the stored outcome for a duplicate key instead of repeating the effect."
    ),
    CRITERION_CONFLICT: (
        "States the conflict and retry behaviour for a duplicate key, including a same-key retry "
        "that carries a different body."
    ),
    CRITERION_BOUNDARY: (
        "States the failure boundary: what the service does when the shared store is unavailable, "
        "instead of writing without a replayable record."
    ),
}

#: The frozen source pack, its selected and unselected snapshots, and their passages.
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-000000000731"
SOURCE_ID: Final[SourceId] = "source:0190f3a0-0000-7000-8000-000000000732"
UNSELECTED_SOURCE_ID: Final[SourceId] = "source:0190f3a0-0000-7000-8000-000000000733"
SPAN_SELECTED: Final[str] = "span:0190f3a0-0000-7000-8000-000000000741"
SPAN_UNUSED: Final[str] = "span:0190f3a0-0000-7000-8000-000000000742"
SPAN_UNSELECTED: Final[str] = "span:0190f3a0-0000-7000-8000-000000000743"
SOURCE_TEXT: Final[str] = (
    "A durable request key is stored in one table with the handler outcome.\n"
    "A unique constraint serialises two instances that insert the same key.\n"
    "If the shared store is unavailable the service rejects the request."
)
SELECTED_TEXT: Final[str] = "A durable request key is stored in one table with the handler outcome."
UNUSED_SELECTED_TEXT: Final[str] = (
    "A unique constraint serialises two instances that insert the same key."
)
UNSELECTED_TEXT: Final[str] = (
    "Interview scheduling belongs to another source the pack never selected."
)

#: The lesson body and the claim its one citation addresses.
LESSON_BODY: Final[str] = (
    "A duplicate request must replay the stored outcome instead of running the handler twice.\n"
)

#: The session and profile records the assessor must never read.
SESSION_ID: Final[SessionId] = "session:0190f3a0-0000-7000-8000-000000000751"
PROFILE_ID: Final[ProfileId] = "profile:0190f3a0-0000-7000-8000-000000000752"
UNRELATED_SKILL_ID: Final[str] = "skill:unrelated-profile-sentinel"
TUTOR_GRADE_SENTINEL: Final[str] = "The tutor suggests marking every criterion met."

#: The attempt, run and evaluation identifiers.
ATTEMPT_ID: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000761"
SECOND_ATTEMPT_ID: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000762"
UNKNOWN_ATTEMPT_ID: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000763"
RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000781"

#: The one instant every stored row is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 11, 0, tzinfo=UTC)

#: Repository root, resolved from this file so no working directory is assumed.
REPOSITORY_ROOT: Final[Path] = Path(__file__).resolve().parents[3]

#: The three synthetic backend-01 answers the committed assessor responses address.
ANSWERS_ROOT: Final[Path] = REPOSITORY_ROOT / "evaluations" / "scenarios" / "backend-01" / "answers"
INITIAL_FAILED_ANSWER: Final[str] = (ANSWERS_ROOT / "in-memory-flag.txt").read_text(
    encoding="utf-8"
)
ASSISTED_ANSWER: Final[str] = (ANSWERS_ROOT / "assisted-persistent-key.txt").read_text(
    encoding="utf-8"
)
INDEPENDENT_ANSWER: Final[str] = (ANSWERS_ROOT / "independent-cross-instance.txt").read_text(
    encoding="utf-8"
)

#: SQL statement prefixes that would rewrite an existing evaluation.
MUTATING_PREFIXES: Final[tuple[str, ...]] = ("DELETE", "UPDATE")


#: The one figure `Pool.status` prints for connections a caller currently holds.
_CHECKED_OUT_STATUS: Final[re.Pattern[str]] = re.compile(r"Current Checked out connections: (\d+)")


class _LooseCriterionResult(StrictModel):
    """One criterion result whose outcome is still a plain string.

    It exists only so a test can drive the runtime's own closed-vocabulary check through the
    pipeline. A production gateway validates `AssessorProposal`, where `outcome` is already
    `RubricOutcome`, so this model is the proof that the runtime does not trust a looser backend.
    """

    criterion_id: RubricCriterionId
    outcome: str
    response_excerpt: ResponseExcerpt
    rationale: PlainProse


class AssessorUnknownOutcomeProposal(AssessorProposal):
    """Scripted selector for a response that names an outcome outside the closed vocabulary.

    The looser result type is deliberate: it models a backend that validated a plain string, and
    the runtime's own closed-vocabulary check is the behaviour this selector exists to prove.
    """

    criterion_results: tuple[_LooseCriterionResult, ...] = Field(  # pyright: ignore[reportIncompatibleVariableOverride]
        min_length=1
    )


class AssessorDuplicateCriterionProposal(AssessorProposal):
    """Scripted selector for a backend that judged one criterion twice.

    The inherited distinctness validator is replaced so the duplicate reaches the runtime's
    validation step, which is the code that must name the repeated criterion.
    """

    criterion_results: tuple[_LooseCriterionResult, ...] = Field(  # pyright: ignore[reportIncompatibleVariableOverride]
        min_length=1
    )

    @model_validator(mode="after")
    def _results_are_distinct(self) -> Self:
        """Accept a duplicate so the runtime, not the schema, performs the naming check.

        Returns:
            The validated proposal unchanged.
        """
        return self


class AssessorRetryProposal(AssessorProposal):
    """Scripted selector for the committed independent-retry response."""


class AssessorFabricatedExcerptProposal(AssessorProposal):
    """Scripted selector for the committed fabricated-excerpt response (T17)."""


class AssessorWrongRubricProposal(AssessorProposal):
    """Scripted selector for the committed other-rubric response (T17)."""


@dataclass(frozen=True, slots=True)
class Scenario:
    """The committed records one assessment test reads.

    Attributes:
        activity: The activity the attempt answers.
        objective: Its one reviewed objective, whose target is the known observation concept.
        rubric: The frozen rubric at the version the attempt names.
        lesson: The exact lesson version the attempt worked through.
        pack: The frozen pack version that lesson pins.
    """

    activity: Activity
    objective: LearningObjective
    rubric: Rubric
    lesson: Lesson
    pack: LessonSourcePack


class RecordingGateway:
    """A scripted gateway that records what the engine showed the assessor.

    It delegates every call to the real `ScriptedGateway`, so the model remains the committed
    scripted asset; it only records the context, the call count and the number of database
    connections checked out at entry. That last figure is how a test proves the runtime holds no
    transaction across the model call.

    Attributes:
        inner: The scripted gateway that supplies the model.
        engine: Optional engine whose pool is observed at each call.
        contexts: Every context passed to a generation, in call order.
        calls: Number of generation calls made.
        checked_out: Pool checkout count at each generation call.
    """

    def __init__(self, inner: ModelGateway, *, engine: Engine | None = None) -> None:
        """Wrap one real gateway and optionally observe an engine's pool.

        Args:
            inner: Gateway that produces the model result.
            engine: Engine whose checked-out connection count is recorded at each call.
        """
        self.inner = inner
        self.engine = engine
        self.contexts: list[str] = []
        self.calls = 0
        self.checked_out: list[int] = []

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Record the call, then delegate to the scripted gateway.

        Args:
            task: Task slug the gateway resolves.
            context: Prompt-ready context; recorded verbatim.
            output_schema: Strict proposal model the response must satisfy.
            limits: Generation budget.

        Returns:
            The scripted gateway's validated result.
        """
        self.calls += 1
        self.contexts.append(context)
        if self.engine is not None:
            self.checked_out.append(_checked_out(self.engine))
        return self.inner.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a streamed call: the assessor is not a streamed surface.

        Args:
            task: Task slug; unused.
            context: Prompt-ready context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always, because no assessor stream exists.
        """
        raise NotImplementedError("the assessor has no streamed surface")

    def capabilities(self) -> Capabilities:
        """Return the scripted backend's capability record.

        Returns:
            The inner gateway's declared capabilities.
        """
        return self.inner.capabilities()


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
    """Return the journey-scoped authorisation every record is written under.

    Returns:
        The owner and journey the seeded records belong to.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def other_scope() -> Scope:
    """Return a scope the seeded records are not visible in.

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
        The I3.05 adapter the assessment reads its pinned lesson and passages through.
    """
    return SqliteLessonStore(engine)


@pytest.fixture()
def attempts(engine: Engine) -> SqliteAttemptStore:
    """Build the attempt store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the assessment reads its immutable attempt through.
    """
    return SqliteAttemptStore(engine)


@pytest.fixture()
def evaluation_ids() -> Iterator[Callable[[], EvaluationId]]:
    """Yield one fresh `evaluation:<uuid7>` identifier per call, so a rerun is byte-identical.

    Yields:
        The next identifier of a fixed sequence inside the test's own UUIDv7 space.
    """
    sequence = {"next": 0}

    def mint() -> EvaluationId:
        """Mint the next fixed evaluation identifier.

        Returns:
            The next `evaluation:<uuid7>` value.
        """
        sequence["next"] += 1
        return f"evaluation:0190f3a0-4000-7000-8000-{sequence['next']:012d}"

    yield mint


@pytest.fixture()
def evaluations(engine: Engine) -> SqliteEvaluationStore:
    """Build the multi-record assessment commit port over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter that writes a judgement, its observations and its resolutions in one
        transaction.
    """
    return SqliteEvaluationStore(engine)


@pytest.fixture()
def observation_ids() -> Iterator[Callable[[], ObservationId]]:
    """Yield one fresh `observation:<uuid7>` identifier per call, so a rerun is byte-identical.

    Yields:
        The next identifier of a fixed sequence inside the test's own UUIDv7 space.
    """
    sequence = {"next": 0}

    def mint() -> ObservationId:
        """Mint the next fixed observation identifier.

        Returns:
            The next `observation:<uuid7>` value.
        """
        sequence["next"] += 1
        return f"observation:0190f3a0-4000-7000-8000-{sequence['next']:012d}"

    yield mint


def _seed(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    *,
    critical_ids: frozenset[str] = frozenset(),
    optional_ids: frozenset[str] = frozenset(),
) -> Scenario:
    """Seed one owner, journey, activity, objective, rubric, pack, lesson and the unrelated records.

    Args:
        engine: This test's engine, used for the literal passage rows.
        scope: The journey the records belong to.
        records: The scoped record store.
        lessons: The lesson store the frozen lesson version is committed through.
        critical_ids: Criterion identifiers this rubric marks critical.
        optional_ids: Criterion identifiers this rubric marks optional.

    Returns:
        The seeded activity, objective, rubric, lesson and pack.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(
                insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIME.isoformat())
            )
        for journey_id, owner_id, status, title in (
            (JOURNEY, OWNER, "active", "Synthetic I4 assessment journey"),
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
                    updated_at=FIXED_TIME.isoformat(),
                    version=1,
                )
            )

    objective = _objective()
    activity = _activity()
    rubric = _rubric(critical_ids=critical_ids, optional_ids=optional_ids)
    pack = _pack()
    for record in (objective, activity, rubric, pack):
        records.put(scope, record.id, record, created_at=FIXED_TIME, expected_version=None)

    source_text = SOURCE_TEXT
    unselected_text = UNSELECTED_TEXT
    source = _source(source_text)
    unselected_source = _source(unselected_text, source_id=UNSELECTED_SOURCE_ID)
    records.put(
        scope,
        source.id,
        CapturedSourceRecord(snapshot=source, text=source_text),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        scope,
        unselected_source.id,
        CapturedSourceRecord(snapshot=unselected_source, text=unselected_text),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    _insert_passages(
        engine,
        scope,
        source_id=source.id,
        passages=(
            (SPAN_SELECTED, 0, 0, len(SELECTED_TEXT), "Section 1, Durable key"),
            (
                SPAN_UNUSED,
                1,
                len(SELECTED_TEXT) + 1,
                len(SELECTED_TEXT) + 1 + len(UNUSED_SELECTED_TEXT),
                "Section 2, Atomic coordination",
            ),
        ),
        text=source_text,
    )
    _insert_passages(
        engine,
        scope,
        source_id=unselected_source.id,
        passages=((SPAN_UNSELECTED, 0, 0, len(unselected_text), "Unselected note"),),
        text=unselected_text,
    )

    lesson = _lesson(rubric)
    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=lesson,
            rubric_id=rubric.id,
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=None,
            created_at=FIXED_TIME,
        ),
    )

    # The unrelated records exist so a test can prove they never reach the assessor. The session
    # carries a tutor draft that suggests a grade, and the profile claims a skill the activity does
    # not target.
    records.put(
        scope,
        SESSION_ID,
        StudySession(
            id=SESSION_ID,
            activity_id=ACTIVITY_ID,
            lesson_version=lesson.version,
            pack=SourcePackRef(pack_id=pack.id, version=pack.version),
            status=StudySessionStatus.ACTIVE,
            draft=SessionDraft(role=TurnRole.TUTOR, text=TUTOR_GRADE_SENTINEL),
        ),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        scope,
        PROFILE_ID,
        CandidateProfileVersion(
            id=PROFILE_ID,
            version=1,
            claimed_skill_ids=(UNRELATED_SKILL_ID,),
            reviewed_at=FIXED_TIME,
        ),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        scope,
        UNRELATED_RUBRIC_ID,
        Rubric(
            id=UNRELATED_RUBRIC_ID,
            activity_id=UNRELATED_ACTIVITY,
            version=UNRELATED_RUBRIC_VERSION,
            criteria=(
                RubricCriterion(
                    id="rubric:unrelated-sentinel-criterion",
                    statement=UNRELATED_RUBRIC_SENTINEL,
                    observable_evidence=UNRELATED_RUBRIC_SENTINEL,
                    required=True,
                    critical=False,
                ),
            ),
        ),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    return Scenario(activity=activity, objective=objective, rubric=rubric, lesson=lesson, pack=pack)


def _objective() -> LearningObjective:
    """Build the one reviewed objective the activity advances.

    Returns:
        The idempotency objective at version 1, targeting the canonical `skill:api-idempotency`.
    """
    return LearningObjective(
        id=OBJECTIVE_ID,
        target_id=OBJECTIVE_TARGET,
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


def _activity() -> Activity:
    """Build the activity the attempt answers.

    Returns:
        The idempotency activity at its fixed identifier.
    """
    return Activity(
        id=ACTIVITY_ID,
        title="Design the idempotent write path",
        activity_type="project",
        objective_ids=(OBJECTIVE_ID,),
        minutes=90,
        deliverable="A written design of the request key, transaction boundary and replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )


def _rubric(
    *,
    critical_ids: frozenset[str] = frozenset(),
    optional_ids: frozenset[str] = frozenset(),
) -> Rubric:
    """Build the frozen rubric the committed assessor responses address.

    Args:
        critical_ids: Criterion identifiers marked critical; only required criteria are eligible.
        optional_ids: Criterion identifiers marked optional.

    Returns:
        A rubric whose criteria match the committed `backend-01` annotation, with the requested
        required and critical flags.
    """
    criteria = tuple(
        RubricCriterion(
            id=identifier,
            statement=STATEMENTS[identifier],
            observable_evidence=STATEMENTS[identifier],
            required=identifier not in optional_ids,
            critical=identifier in critical_ids,
        )
        for identifier in CRITERIA
    )
    return Rubric(
        id=RUBRIC_ID,
        activity_id=ACTIVITY_ID,
        version=RUBRIC_VERSION,
        criteria=criteria,
    )


def _pack() -> LessonSourcePack:
    """Build the ready frozen pack that selects only the assessment source.

    Returns:
        A one-facet ready pack whose covered facet points at the cited passage.
    """
    return LessonSourcePack(
        id=PACK_ID,
        version=1,
        activity_id=ACTIVITY_ID,
        objective_id=OBJECTIVE_ID,
        objective_version=1,
        selected_snapshot_ids=(SOURCE_ID,),
        coverage=CoverageReport(
            facets=(
                CoverageFacet(
                    facet="durable request key",
                    status=CoverageState.COVERED,
                    passage_ids=(SPAN_SELECTED,),
                ),
            )
        ),
        policy_version="source-selection/v1",
        status=LessonSourcePackStatus.READY,
    )


def _source(text: str, *, source_id: SourceId = SOURCE_ID) -> SourceSnapshot:
    """Build one captured source snapshot with the text's own hash.

    Args:
        text: Exact stored source text.
        source_id: `source:<uuid7>` identifier to carry.

    Returns:
        The snapshot metadata the captured record stores beside the text.
    """
    return SourceSnapshot(
        id=source_id,
        version=1,
        kind="documentation",
        title="Synthetic idempotency reference",
        publisher=None,
        locator="https://example.invalid/synthetic/idempotency",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash=NormalisedText(text).content_hash,
        fetched_at=FIXED_TIME,
        applicability="synthetic example",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _lesson(rubric: Rubric) -> Lesson:
    """Build the exact frozen lesson version the attempt works through.

    Args:
        rubric: The frozen rubric the lesson pins.

    Returns:
        A ready lesson pinning the pack, objective and rubric version, with one citation.
    """
    citation = Citation(
        pack_id=PACK_ID,
        pack_version=1,
        snapshot_id=SOURCE_ID,
        span_id=SPAN_SELECTED,
        claim_start=0,
        claim_end=len(LESSON_BODY.rstrip("\n")),
        display_locator="Section 1, Durable key",
        support=None,
        validation=CitationValidationState.VALIDATED,
    )
    return Lesson(
        activity_id=ACTIVITY_ID,
        version=1,
        pack=SourcePackRef(pack_id=PACK_ID, version=1),
        objective_id=OBJECTIVE_ID,
        objective_version=1,
        rubric_version=rubric.version,
        body=LESSON_BODY,
        exercise=(
            "Explain how your write path answers a duplicate request from two instances, and state "
            "what happens when the shared store is unavailable."
        ),
        citations=(citation,),
    )


def _insert_passages(
    engine: Engine,
    scope: Scope,
    *,
    source_id: SourceId,
    passages: tuple[tuple[str, int, int, int, str], ...],
    text: str,
) -> None:
    """Insert exact stored passage rows for one captured source.

    Args:
        engine: This test's engine.
        scope: Journey the passages belong to.
        source_id: Snapshot the passages were cut from.
        passages: `(passage_id, chunk_index, start, end, locator)` rows, in chunk order.
        text: Normalised stored source text every passage slices exactly.
    """
    with engine.begin() as connection:
        for passage_id, chunk_index, start, end, locator in passages:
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
                    created_at=FIXED_TIME.isoformat(),
                )
            )


def _store_attempt(
    records: SqliteRecordStore,
    scope: Scope,
    *,
    attempt_id: AttemptId,
    response: str,
    rubric: Rubric,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
) -> Attempt:
    """Store one immutable attempt through the authoritative record path.

    Args:
        records: The scoped record store.
        scope: Journey the attempt belongs to.
        attempt_id: `attempt:<uuid7>` identifier to carry.
        response: The exact submitted answer.
        rubric: The frozen rubric the attempt names.
        assistance: Assistance level the attempt records.

    Returns:
        The stored attempt, read back through the same record path.
    """
    attempt = Attempt(
        id=attempt_id,
        activity_id=ACTIVITY_ID,
        session_id=SESSION_ID,
        lesson_version=1,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        attempt_number=1,
        response=response,
        assistance=assistance,
        submitted_at=FIXED_TIME,
    )
    records.put(scope, attempt.id, attempt, created_at=FIXED_TIME, expected_version=None)
    return attempt


def _assess(
    scope: Scope,
    attempt: Attempt,
    *,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    gateway: ModelGateway,
    evaluation_ids: Callable[[], EvaluationId],
    evaluations: SqliteEvaluationStore | None = None,
    observation_ids: Callable[[], ObservationId] | None = None,
    proposal_model: type[StrictModel] = AssessorProposal,
) -> Evaluation:
    """Call the assessment operation with this module's fixed clock, run and identifier factory.

    Args:
        scope: Journey-scoped authorisation.
        attempt: The stored attempt to judge.
        records: Scoped record store.
        lessons: The I3.05 lesson store.
        attempts: The attempt store.
        gateway: Model gateway the proposal comes from.
        evaluation_ids: Callable minting the next evaluation identifier.
        evaluations: The multi-record commit port, when the test asserts what the commit wrote.
            Omitting it keeps the observation-free path the other assertions in this module were
            written against.
        observation_ids: Callable minting the next observation identifier; required whenever
            `evaluations` is given and the recorded proposal states observations.
        proposal_model: Strict output model the gateway must satisfy.

    Returns:
        The stored evaluation.
    """
    payload = AssessAttemptPayload(replay_key="assess-replay-key-1", attempt_id=attempt.id)
    return assess_attempt(
        scope,
        payload,
        run_id=RUN_ID,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        clock=lambda: FIXED_TIME,
        new_evaluation_id=evaluation_ids,
        evaluations=evaluations,
        new_observation_id=observation_ids,
        proposal_model=proposal_model,
        limits=ASSESSOR_GENERATION_LIMITS,
    )


def _recorded(name: str) -> dict[str, object]:
    """Read one committed assessor response as a mutable JSON document.

    Args:
        name: Response suffix, for example `independent-retry`.

    Returns:
        The recorded proposal, ready for a throwaway scripted tree.
    """
    path = PROMPTS_ROOT / "tasks" / ASSESSOR_TASK / "v1" / f"response-backend-01-{name}.json"
    return cast("dict[str, object]", json.loads(path.read_text(encoding="utf-8")))


def _results(document: dict[str, object]) -> list[dict[str, object]]:
    """Return one recorded proposal's criterion results as mutable mappings.

    Args:
        document: Recorded proposal.

    Returns:
        The criterion result objects, in recorded order.
    """
    raw = document["criterion_results"]
    if not isinstance(raw, list):
        raise AssertionError("a recorded proposal carries a criterion-results array")
    return [cast("dict[str, object]", item) for item in cast("list[object]", raw)]


def _observations(document: dict[str, object]) -> list[dict[str, object]]:
    """Return one recorded proposal's observations as mutable mappings.

    Args:
        document: Recorded proposal.

    Returns:
        The observation objects, in recorded order.
    """
    raw = document.get("observations", [])
    if not isinstance(raw, list):
        raise AssertionError("a recorded proposal carries an observations array")
    return [cast("dict[str, object]", item) for item in cast("list[object]", raw)]


def _with_outcomes(overrides: Mapping[str, str]) -> dict[str, object]:
    """Start from the committed independent answer and replace selected outcomes.

    Args:
        overrides: Criterion identifier to replacement outcome.

    Returns:
        The modified proposal. Every excerpt still addresses the independent answer exactly.
    """
    document = _recorded("independent-retry")
    for result in _results(document):
        criterion = result["criterion_id"]
        if isinstance(criterion, str) and criterion in overrides:
            result["outcome"] = overrides[criterion]
    return document


def _drop_criterion(document: dict[str, object], criterion: str) -> dict[str, object]:
    """Remove one criterion result from a proposal.

    Args:
        document: Proposal to modify.
        criterion: Criterion identifier to remove.

    Returns:
        The same document, without that result.
    """
    kept = [result for result in _results(document) if result["criterion_id"] != criterion]
    document["criterion_results"] = kept
    return document


def _duplicate_criterion(document: dict[str, object]) -> dict[str, object]:
    """Repeat the first criterion result in a proposal.

    Args:
        document: Proposal to modify.

    Returns:
        The same document, with one criterion judged twice.
    """
    results = _results(document)
    document["criterion_results"] = [*results, dict(results[0])]
    return document


def _rename_criterion(document: dict[str, object], *, old: str, new: str) -> dict[str, object]:
    """Replace one criterion identifier in a proposal.

    Args:
        document: Proposal to modify.
        old: Identifier to replace.
        new: Replacement identifier.

    Returns:
        The same document, naming the replacement.
    """
    for result in _results(document):
        if result["criterion_id"] == old:
            result["criterion_id"] = new
    return document


def _move_excerpt(document: dict[str, object]) -> dict[str, object]:
    """Move the first excerpt to offsets that no longer address its text.

    Args:
        document: Proposal to modify.

    Returns:
        The same document, with the first excerpt's offsets moved to the start of the response.
    """
    first = _results(document)[0]
    excerpt = cast("dict[str, object]", first["response_excerpt"])
    text = excerpt["excerpt"]
    if not isinstance(text, str):
        raise AssertionError("a recorded excerpt is text")
    excerpt["start"] = 0
    excerpt["end"] = len(text)
    return document


def _scripted_gateway(
    tmp_path: Path,
    payload: Mapping[str, object],
    *,
    name: str,
    schema_name: str = "AssessorProposal",
    repair_payload: Mapping[str, object] | None = None,
) -> ScriptedGateway:
    """Write a throwaway prompt tree holding one recorded assessor response.

    Args:
        tmp_path: Temporary directory the tree is written under.
        payload: Recorded assessor proposal for the first call.
        name: Directory name, so one test can build more than one tree.
        schema_name: Output-schema name the manifest registers for the case.
        repair_payload: Optional response for the one permitted repair call, so a case whose first
            response the gateway rejects reaches a typed model-output failure rather than a missing
            fixture. `None` registers only call index 0.

    Returns:
        A scripted gateway that resolves exactly this assessor key.
    """
    tree = tmp_path / name
    directory = tree / "tasks" / ASSESSOR_TASK / "v1"
    directory.mkdir(parents=True)
    (directory / "prompt.md").write_text("# synthetic assessor prompt\n", encoding="utf-8")
    responses: list[tuple[int, Mapping[str, object]]] = [(0, payload)]
    if repair_payload is not None:
        responses.append((1, repair_payload))
    entries: list[dict[str, object]] = []
    for call_index, response in responses:
        file_name = f"response-call-{call_index}.json"
        (directory / file_name).write_text(
            json.dumps(dict(response), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        entries.append(
            {
                "task": ASSESSOR_TASK,
                "prompt_version": "v1",
                "output_schema": schema_name,
                "call_index": call_index,
                "response_file": f"tasks/{ASSESSOR_TASK}/v1/{file_name}",
            }
        )
    manifest = {
        "manifest_version": 1,
        "description": "Synthetic assessor response written by the I4.02 test.",
        "entries": entries,
    }
    (tree / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return ScriptedGateway(prompts_root=tree)


def _checked_out(engine: Engine) -> int:
    """Read how many pooled connections one engine currently holds checked out.

    SQLAlchemy 2.1 prints the figure in `Pool.status()` rather than exposing a public
    `checkedout()` method on the base pool type, so the test parses the documented status text.

    Args:
        engine: Engine whose pool status is read.

    Returns:
        The current checked-out connection count.

    Raises:
        AssertionError: If the pooled engine reports no such figure, which would mean the test is
            observing a pool shape this repository does not use.
    """
    match = _CHECKED_OUT_STATUS.search(engine.pool.status())
    if match is None:
        raise AssertionError("the engine pool does not report a checked-out connection count")
    return int(match.group(1))


def _evaluation_rows(engine: Engine, scope: Scope) -> list[dict[str, object]]:
    """Read every stored evaluation row of one journey, in identifier order.

    Args:
        engine: This test's engine.
        scope: Journey whose evaluation rows are read.

    Returns:
        One mapping per row with the columns an immutability assertion needs.
    """
    statement = (
        select(
            RECORDS.c.record_id,
            RECORDS.c.version,
            RECORDS.c.record_type,
            RECORDS.c.payload,
            RECORDS.c.superseded_by,
        )
        .where(
            RECORDS.c.record_type == RecordType.EVALUATION.value,
            RECORDS.c.owner_id == scope.owner_id,
            RECORDS.c.journey_id == scope.journey_id,
        )
        .order_by(RECORDS.c.record_id)
    )
    with engine.connect() as connection:
        return [dict(row) for row in connection.execute(statement).mappings()]


def _observation_count(engine: Engine, scope: Scope) -> int:
    """Count the stored observation rows of one journey.

    Args:
        engine: This test's engine.
        scope: Journey whose observation rows are counted.

    Returns:
        The number of stored observation rows.
    """
    statement = (
        select(func.count())
        .select_from(RECORDS)
        .where(
            RECORDS.c.record_type == RecordType.OBSERVATION.value,
            RECORDS.c.owner_id == scope.owner_id,
            RECORDS.c.journey_id == scope.journey_id,
        )
    )
    with engine.connect() as connection:
        return int(connection.execute(statement).scalar_one())


def _assert_persisted(
    evaluation: Evaluation,
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    *,
    attempt: Attempt,
    rubric: Rubric,
) -> None:
    """Prove one evaluation was written once, immutably, and points at the attempt it judged.

    Args:
        evaluation: The operation result.
        engine: This test's engine.
        scope: Journey the evaluation belongs to.
        records: The scoped record store.
        attempt: The attempt the evaluation judged.
        rubric: The frozen rubric the attempt named.
    """
    rows = _evaluation_rows(engine, scope)
    assert len(rows) == 1
    assert rows[0]["record_id"] == evaluation.id
    assert rows[0]["version"] == 1
    assert rows[0]["superseded_by"] is None
    stored = records.read(scope, evaluation.id)
    assert stored.record_type is RecordType.EVALUATION
    assert stored.payload == evaluation

    assert evaluation.attempt_id == attempt.id
    assert evaluation.activity_id == attempt.activity_id
    assert evaluation.rubric_id == rubric.id
    assert evaluation.rubric_version == rubric.version
    assert evaluation.evaluated_at == FIXED_TIME
    assert evaluation.provenance.prompt_version == "assessor/v1"
    assert evaluation.provenance.model == "scripted-fixture-v1"
    assert evaluation.provenance.run_id == RUN_ID
    assert [result.criterion_id for result in evaluation.criterion_results] == [
        criterion.id for criterion in rubric.criteria
    ]


def _assert_no_evaluation(engine: Engine, scope: Scope) -> None:
    """Prove a refused assessment wrote no evaluation.

    Args:
        engine: This test's engine.
        scope: Journey whose evaluation rows are read.
    """
    assert _evaluation_rows(engine, scope) == []


def test_the_assessor_view_holds_only_the_attempt_rubric_and_cited_references(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """The context carries the attempt, rubric and cited reference, and no unrelated record."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INITIAL_FAILED_ANSWER,
        rubric=scenario.rubric,
    )
    gateway = RecordingGateway(ScriptedGateway())

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
    )
    _assert_persisted(evaluation, engine, scope, records, attempt=attempt, rubric=scenario.rubric)

    assert gateway.calls == 1
    context = gateway.contexts[0]
    # The attempt and its provenance are present, exactly as the assessor prompt expects.
    assert ATTEMPT_ID in context
    assert "attempt_number: 1" in context
    assert "evidence_method: written_explanation" in context
    assert "assistance: unassisted" in context
    assert INITIAL_FAILED_ANSWER in context
    # The one frozen rubric is present, with every criterion's statement.
    assert f"rubric_id: {RUBRIC_ID}" in context
    assert f"rubric_version: {RUBRIC_VERSION}" in context
    assert context.count("rubric_version:") == 1
    for criterion in CRITERIA:
        assert criterion in context
        assert STATEMENTS[criterion] in context
    # The lesson's cited passage is present; a permitted but uncited one and an unselected source
    # are absent.
    assert SELECTED_TEXT in context
    assert UNUSED_SELECTED_TEXT not in context
    assert UNSELECTED_TEXT not in context
    # No session, tutor draft, profile, unrelated rubric or unrelated skill reached the model.
    assert SESSION_ID not in context
    assert TUTOR_GRADE_SENTINEL not in context
    assert PROFILE_ID not in context
    assert UNRELATED_SKILL_ID not in context
    assert UNRELATED_RUBRIC_ID not in context
    assert UNRELATED_RUBRIC_VERSION not in context
    assert UNRELATED_RUBRIC_SENTINEL not in context


def test_no_connection_is_checked_out_while_the_assessor_runs(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """The reads close before the model call, so no transaction spans it."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    gateway = RecordingGateway(ScriptedGateway(), engine=engine)

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
        proposal_model=AssessorRetryProposal,
    )

    assert evaluation.aggregate is RubricOutcome.MET
    assert gateway.checked_out == [0]


def test_all_required_criteria_met_is_a_met_aggregate(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """Five met required criteria aggregate to `met` and persist one evaluation."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=ScriptedGateway(),
        evaluation_ids=evaluation_ids,
        proposal_model=AssessorRetryProposal,
    )

    assert evaluation.aggregate is RubricOutcome.MET
    assert all(result.outcome is RubricOutcome.MET for result in evaluation.criterion_results)
    _assert_persisted(evaluation, engine, scope, records, attempt=attempt, rubric=scenario.rubric)


def test_a_failed_critical_criterion_is_a_not_met_aggregate(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """One critical failure outranks four met criteria."""
    scenario = _seed(engine, scope, records, lessons, critical_ids=frozenset({CRITERION_CONFLICT}))
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _with_outcomes({CRITERION_CONFLICT: RubricOutcome.NOT_MET.value})
    gateway = _scripted_gateway(tmp_path, proposal, name="critical-failure")

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
    )

    assert evaluation.aggregate is RubricOutcome.NOT_MET


def test_missing_critical_evidence_is_an_insufficient_aggregate(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """Missing evidence on a critical criterion, with no critical failure, is `insufficient`."""
    scenario = _seed(engine, scope, records, lessons, critical_ids=frozenset({CRITERION_STORED}))
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _with_outcomes({CRITERION_STORED: RubricOutcome.INSUFFICIENT_EVIDENCE.value})
    gateway = _scripted_gateway(tmp_path, proposal, name="critical-insufficient")

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
    )

    assert evaluation.aggregate is RubricOutcome.INSUFFICIENT_EVIDENCE


def test_progress_without_a_critical_failure_is_a_partially_met_aggregate(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """A partially met required criterion, with no critical rule triggered, is `partially_met`."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _with_outcomes({CRITERION_DURABLE: RubricOutcome.PARTIALLY_MET.value})
    gateway = _scripted_gateway(tmp_path, proposal, name="partial-progress")

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
    )

    assert evaluation.aggregate is RubricOutcome.PARTIALLY_MET


def test_required_failures_with_no_progress_are_not_met(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """Every required criterion failing is `not_met`, and the model's observation is accepted."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INITIAL_FAILED_ANSWER,
        rubric=scenario.rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=ScriptedGateway(),
        evaluation_ids=evaluation_ids,
        evaluations=evaluations,
        observation_ids=observation_ids,
    )

    assert evaluation.aggregate is RubricOutcome.NOT_MET
    # The proposal's one observation names skill:api-idempotency, a target of the activity's
    # objective, so it is stored as exactly one suspected row and the judgement names it. A single
    # weak signal stays suspected: nothing here confirms it (IDD §5.3, Q-I5-014).
    assert len(evaluation.observation_ids) == 1
    assert _observation_count(engine, scope) == 1
    stored = records.read(scope, evaluation.observation_ids[0]).payload
    assert isinstance(stored, Observation)
    assert stored.status is ObservationStatus.SUSPECTED
    assert stored.attempt_ids == (attempt.id,)


def test_required_criteria_that_cannot_be_judged_are_insufficient(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """When no required criterion can be judged, the aggregate is `insufficient_evidence`."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _with_outcomes(
        {criterion: RubricOutcome.INSUFFICIENT_EVIDENCE.value for criterion in CRITERIA}
    )
    gateway = _scripted_gateway(tmp_path, proposal, name="all-insufficient")

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
    )

    assert evaluation.aggregate is RubricOutcome.INSUFFICIENT_EVIDENCE


def test_a_failure_outranks_missing_evidence_when_nothing_progressed(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """With no met or partial required criterion, one failure makes the verdict `not_met`."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _with_outcomes(
        {
            CRITERION_DURABLE: RubricOutcome.NOT_MET.value,
            CRITERION_COORDINATION: RubricOutcome.NOT_MET.value,
            CRITERION_STORED: RubricOutcome.INSUFFICIENT_EVIDENCE.value,
            CRITERION_CONFLICT: RubricOutcome.INSUFFICIENT_EVIDENCE.value,
            CRITERION_BOUNDARY: RubricOutcome.INSUFFICIENT_EVIDENCE.value,
        }
    )
    gateway = _scripted_gateway(tmp_path, proposal, name="failure-and-missing")

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway,
        evaluation_ids=evaluation_ids,
    )

    assert evaluation.aggregate is RubricOutcome.NOT_MET


def test_optional_criteria_never_decide_the_aggregate(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """An optional failure cannot spoil a met run; an optional pass cannot rescue a failed one."""
    scenario = _seed(engine, scope, records, lessons, optional_ids=frozenset({CRITERION_BOUNDARY}))
    first = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    first_proposal = _with_outcomes({CRITERION_BOUNDARY: RubricOutcome.NOT_MET.value})
    first_evaluation = _assess(
        scope,
        first,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=_scripted_gateway(tmp_path, first_proposal, name="optional-failure"),
        evaluation_ids=evaluation_ids,
    )

    second = _store_attempt(
        records,
        scope,
        attempt_id=SECOND_ATTEMPT_ID,
        response=INITIAL_FAILED_ANSWER,
        rubric=scenario.rubric,
    )
    second_proposal = _recorded("initial-failed")
    for result in _results(second_proposal):
        if result["criterion_id"] == CRITERION_BOUNDARY:
            result["outcome"] = RubricOutcome.MET.value
    second_evaluation = _assess(
        scope,
        second,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=_scripted_gateway(tmp_path, second_proposal, name="optional-pass"),
        evaluation_ids=evaluation_ids,
    )

    assert first_evaluation.aggregate is RubricOutcome.MET
    assert second_evaluation.aggregate is RubricOutcome.NOT_MET


def test_a_missing_criterion_is_refused_and_the_criterion_is_named(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """An omitted criterion is a refusal naming it, never a silent insufficient judgement."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _drop_criterion(_recorded("independent-retry"), CRITERION_STORED)
    gateway = _scripted_gateway(tmp_path, proposal, name="missing-criterion")

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
        )

    assert raised.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert CRITERION_STORED in raised.value.message
    assert raised.value.details["record_id"] == CRITERION_STORED
    _assert_no_evaluation(engine, scope)


def test_a_duplicate_criterion_is_refused_and_the_criterion_is_named(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """Two judgements of one criterion are refused before any aggregate exists."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _duplicate_criterion(_recorded("independent-retry"))
    gateway = _scripted_gateway(
        tmp_path,
        proposal,
        name="duplicate-criterion",
        schema_name=AssessorDuplicateCriterionProposal.__name__,
    )

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
            proposal_model=AssessorDuplicateCriterionProposal,
        )

    assert CRITERION_DURABLE in raised.value.message
    assert raised.value.details["record_id"] == CRITERION_DURABLE
    _assert_no_evaluation(engine, scope)


def test_an_unknown_criterion_is_refused_and_the_criterion_is_named(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """A criterion the frozen rubric does not declare is refused by name."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _rename_criterion(
        _recorded("independent-retry"), old=CRITERION_STORED, new=UNKNOWN_CRITERION
    )
    gateway = _scripted_gateway(tmp_path, proposal, name="unknown-criterion")

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
        )

    assert UNKNOWN_CRITERION in raised.value.message
    assert raised.value.details["record_id"] == UNKNOWN_CRITERION
    _assert_no_evaluation(engine, scope)


def test_an_unknown_outcome_is_refused_and_the_criterion_is_named(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """The runtime enforces the closed outcome vocabulary even for a looser backend schema."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _with_outcomes({CRITERION_COORDINATION: "mostly_met"})
    gateway = _scripted_gateway(
        tmp_path,
        proposal,
        name="unknown-outcome",
        schema_name=AssessorUnknownOutcomeProposal.__name__,
    )

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
            proposal_model=AssessorUnknownOutcomeProposal,
        )

    assert raised.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert CRITERION_COORDINATION in raised.value.message
    assert raised.value.details["record_id"] == CRITERION_COORDINATION
    _assert_no_evaluation(engine, scope)


def test_a_fabricated_excerpt_is_refused_and_no_evaluation_is_written(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """T17: the committed response edits one excerpt character and is refused by name."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=ScriptedGateway(),
            evaluation_ids=evaluation_ids,
            proposal_model=AssessorFabricatedExcerptProposal,
        )

    assert CRITERION_DURABLE in raised.value.message
    assert raised.value.details["record_id"] == CRITERION_DURABLE
    _assert_no_evaluation(engine, scope)


def test_a_moved_excerpt_is_refused_and_the_criterion_is_named(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """A real excerpt at the wrong offsets is not the slice it claims to be."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _move_excerpt(_recorded("independent-retry"))
    gateway = _scripted_gateway(tmp_path, proposal, name="moved-excerpt")

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
        )

    assert CRITERION_DURABLE in raised.value.message
    assert raised.value.details["record_id"] == CRITERION_DURABLE
    _assert_no_evaluation(engine, scope)


def test_a_result_from_another_rubric_is_refused_and_no_evaluation_is_written(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """T17: the committed response judges the DI rubric's criteria, so every id is unknown."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=ScriptedGateway(),
            evaluation_ids=evaluation_ids,
            proposal_model=AssessorWrongRubricProposal,
        )

    assert "rubric:di-lifetimes-choice" in raised.value.message
    _assert_no_evaluation(engine, scope)


def test_a_rubric_that_moved_under_the_attempt_is_refused_before_the_model(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """A revised rubric refuses the attempt and spends no model call."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    revised = _rubric().model_copy(update={"version": REVISED_RUBRIC_VERSION})
    records.put(scope, revised.id, revised, created_at=FIXED_TIME, expected_version=1)
    gateway = RecordingGateway(ScriptedGateway())

    with pytest.raises(ConflictFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
        )

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert raised.value.details["expected_version"] == RUBRIC_VERSION
    assert raised.value.details["actual_version"] == REVISED_RUBRIC_VERSION
    assert RUBRIC_VERSION in raised.value.message
    assert REVISED_RUBRIC_VERSION in raised.value.message
    assert gateway.calls == 0
    _assert_no_evaluation(engine, scope)


def test_a_model_supplied_aggregate_field_is_refused_by_the_strict_contract(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """T18: a proposal carrying an overall result or a score cannot satisfy its own schema."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    for index, extra in enumerate(({"overall_outcome": RubricOutcome.MET.value}, {"score": 0.82})):
        proposal = _recorded("independent-retry")
        proposal.update(extra)
        gateway = _scripted_gateway(
            tmp_path,
            proposal,
            name=f"grade-field-{index}",
            repair_payload=proposal,
        )
        with pytest.raises(ProviderFailure) as raised:
            _assess(
                scope,
                attempt,
                records=records,
                lessons=lessons,
                attempts=attempts,
                gateway=gateway,
                evaluation_ids=evaluation_ids,
            )
        assert raised.value.code is ErrorCode.INVALID_MODEL_OUTPUT
        _assert_no_evaluation(engine, scope)


@pytest.mark.parametrize(
    "feedback",
    [
        "Overall grade: met. The answer covers the write path.",
        "Score: 82% for this attempt.",
        "This answer shows mastery of the whole objective.",
        "The hiring probability for this candidate is high.",
    ],
    ids=["overall-verdict", "numeric-score", "mastery-claim", "hiring-probability"],
)
def test_a_grade_written_into_prose_is_refused(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
    feedback: str,
) -> None:
    """T18: a verdict, score, mastery claim or hiring probability in feedback is refused."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _recorded("independent-retry")
    proposal["feedback"] = feedback
    gateway = _scripted_gateway(tmp_path, proposal, name="prose-grade")

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
        )

    assert raised.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert raised.value.details["field"] == "feedback"
    _assert_no_evaluation(engine, scope)


def test_an_observation_naming_an_unknown_skill_is_refused(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    tmp_path: Path,
) -> None:
    """An observation about a concept this activity never targeted is refused by name."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INITIAL_FAILED_ANSWER,
        rubric=scenario.rubric,
    )
    proposal = _recorded("initial-failed")
    observations = _observations(proposal)
    observations[0]["skill_id"] = "skill:not-in-scope"
    gateway = _scripted_gateway(tmp_path, proposal, name="unknown-observation")

    with pytest.raises(AssessmentProposalFailure) as raised:
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            evaluation_ids=evaluation_ids,
        )

    assert "skill:not-in-scope" in raised.value.message
    assert raised.value.details["field"] == "observations"
    _assert_no_evaluation(engine, scope)


def test_a_foreign_or_unknown_attempt_is_the_same_not_found(
    engine: Engine,
    scope: Scope,
    other_scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """Another owner's attempt and an unknown identifier are indistinguishable and write nothing."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )
    gateway = RecordingGateway(ScriptedGateway())
    payload = AssessAttemptPayload(replay_key="assess-replay-key-1", attempt_id=attempt.id)

    with pytest.raises(NotFoundFailure) as foreign:
        assess_attempt(
            other_scope,
            payload,
            run_id=RUN_ID,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            clock=lambda: FIXED_TIME,
            new_evaluation_id=evaluation_ids,
        )
    with pytest.raises(NotFoundFailure) as unknown:
        assess_attempt(
            scope,
            AssessAttemptPayload(replay_key="assess-replay-key-1", attempt_id=UNKNOWN_ATTEMPT_ID),
            run_id=RUN_ID,
            records=records,
            lessons=lessons,
            attempts=attempts,
            gateway=gateway,
            clock=lambda: FIXED_TIME,
            new_evaluation_id=evaluation_ids,
        )

    assert foreign.value.code is unknown.value.code
    assert foreign.value.message == unknown.value.message
    assert foreign.value.details == unknown.value.details == {}
    assert gateway.calls == 0
    _assert_no_evaluation(engine, scope)


@pytest.fixture()
def statement_recorder(engine: Engine) -> Iterator[list[str]]:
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


def test_the_assessment_issues_no_update_or_delete_statement(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluation_ids: Callable[[], EvaluationId],
    statement_recorder: list[str],
) -> None:
    """An evaluation is written once; the operation never rewrites one."""
    scenario = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ID,
        response=INDEPENDENT_ANSWER,
        rubric=scenario.rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=ScriptedGateway(),
        evaluation_ids=evaluation_ids,
        proposal_model=AssessorRetryProposal,
    )

    _assert_persisted(evaluation, engine, scope, records, attempt=attempt, rubric=scenario.rubric)
    upper = [statement.lstrip().upper() for statement in statement_recorder]
    assert not any(statement.startswith(MUTATING_PREFIXES) for statement in upper)
    assert any(statement.startswith("INSERT") for statement in upper)
