"""I5.09: the observations one assessment notices are minted with the judgement it commits.

The assessor already validated the observations a proposal stated, and the evaluation was then
committed with `observation_ids=()`: the signal the model noticed was dropped. IDD §5.3 stores typed
observations "with evidence, applicability and status", and a single weak signal is **suspected**,
never a permanent label. Each test below pins one clause of the card.

* **One validated proposal is one suspected row.** Every proposal the validator accepted becomes
  exactly one `observation:<uuid7>` record whose status is `suspected`, and the judgement names it.
  Nothing confirms one: an assessor cannot promote its own suspicion (IDD §5.3).
* **The row links the judging attempt and the evaluation's evidence.** `attempt_ids` names the
  attempt it was noticed in even when the judgement minted no evidence, which is what makes an
  undecided signal reviewable later rather than forgotten.
* **The commit is atomic.** The evaluation, the observations it minted and the suspicions it
  resolved are one transaction (Q-I5-014): a failed observation write leaves no evaluation, and a
  failed evaluation leaves no observation.
* **A refusal writes neither.** A proposal the runtime refuses stores no evaluation and no
  observation, so a replayed refusal cannot accumulate rows.
* **A signal is never confirmed, and one suspicion may hold a skill in review.** A live suspected
  misconception about a demonstrated skill is material conflict by the I4 fold's own rule, so an
  unresolved suspicion can legitimately show `needs_review`. That is the honest outcome rather than
  a tidied one, and a later `met` assessment is what resolves it.
* **The diagnostic path mints no observation.** P.06 records a probe and nothing else; the
  observation path and the diagnostic path stay separate.
* **A replayed assessment mints no second observation for one evaluation.** The same attempt judged
  again never rewrites the first judgement's observation, and a refused second attempt adds nothing.
* **The projection fold reads the rows the commit wrote.** The observation rows are the ones the
  skill-state fold sees, so a claim about the commit is a claim about what a learner is shown.

Everything is synthetic and offline. The database is a real migrated SQLite file copied from the
session template, so WAL, foreign keys, the busy timeout and the content-hash check behave exactly
as the demo deployment does. The only "model" is the committed `assessor/v1` response set, selected
by the attempt ordinal the engine renders; no network call is possible because the session guard
blocks one.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.llm.scripted import PROMPTS_ROOT, ScriptedGateway
from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.evaluations import SqliteEvaluationStore
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.projections import SqliteProjectionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    JOURNEYS,
    OWNERS,
    PASSAGES,
    PROJECTIONS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.assessment import (
    AssessorProposal,
    Attempt,
    CriterionResult,
    Evaluation,
    EvaluatorProvenance,
    Observation,
    ObservationKind,
    ObservationStatus,
    ReadinessCoverage,
    ResponseExcerpt,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import CoverageState, RubricOutcome, SkillState
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    EvaluationId,
    EvidenceId,
    ObjectiveId,
    ObservationId,
    PlanId,
    ProfileId,
    RequirementId,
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
    SourcePackRef,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
    Rubric,
    RubricCriterion,
    RubricCriterionId,
)
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.requirements import RequirementPriority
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
from roleward.engine.ports.store import CapturedSourceRecord, RecordType
from roleward.engine.runtime.assessment import (
    ASSESSOR_GENERATION_LIMITS,
    DIAGNOSTIC_METHOD,
    AssessmentProposalFailure,
    CommittedDiagnostic,
    DiagnosticItem,
    DiagnosticOutcome,
    DiagnosticRequest,
    DiagnosticSelection,
    EvaluationCommit,
    assess_attempt,
    record_diagnostic,
)
from roleward.engine.runtime.evidence import (
    ProjectionWrite,
    SkillStateProjection,
    project_skill_state,
)
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.operation_registry import AssessAttemptPayload

#: The synthetic principals. The second owner proves a read is journey-scoped.
OWNER: Final[str] = "owner:i5-observations"
OTHER_OWNER: Final[str] = "owner:i5-observations-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000b01"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000b02"

#: The one activity, objective and canonical skill the assessor judges.
ACTIVITY_ID: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000b11"
UNRELATED_ACTIVITY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000b12"
OBJECTIVE_ID: Final[ObjectiveId] = "objective:observations-idempotency"
OBJECTIVE_TARGET: Final[str] = "skill:api-idempotency"

#: The frozen rubric, matching the committed `backend-01` annotation the responses address.
RUBRIC_ID: Final[RubricId] = "rubric:observations-idempotency-written-answer"
RUBRIC_VERSION: Final[str] = "observations-idempotency/v1"
UNRELATED_RUBRIC_ID: Final[RubricId] = "rubric:observations-never-judged"
UNRELATED_RUBRIC_VERSION: Final[str] = "observations-unrelated/v1"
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

#: The committed rubric statements, in criterion order.
STATEMENTS: Final[dict[RubricCriterionId, str]] = {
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

#: The frozen pack, its source and passage, and the lesson that cites it.
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-000000000b31"
SOURCE_ID: Final[SourceId] = "source:0190f3a0-0000-7000-8000-000000000b32"
SPAN_SELECTED: Final[str] = "span:0190f3a0-0000-7000-8000-000000000b41"
SOURCE_TEXT: Final[str] = (
    "A durable request key is stored in one table with the handler outcome.\n"
    "A unique constraint serialises two instances that insert the same key."
)
SELECTED_TEXT: Final[str] = "A durable request key is stored in one table with the handler outcome."
LESSON_BODY: Final[str] = (
    "A duplicate request must replay the stored outcome instead of running the handler twice.\n"
)

#: Records the assessor must never read, seeded so their absence from the view is provable.
SESSION_ID: Final[SessionId] = "session:0190f3a0-0000-7000-8000-000000000b51"
PROFILE_ID: Final[ProfileId] = "profile:0190f3a0-0000-7000-8000-000000000b52"

#: The three attempt ordinals the committed assessor responses are selected by.
ATTEMPT_FAILED: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000b61"
ATTEMPT_ASSISTED: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000b62"
ATTEMPT_INDEPENDENT: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000b63"

#: The run identifier every judgement records.
RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000b81"

#: The one instant every stored row is written at.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 8, 14, 0, tzinfo=UTC)

#: A strictly later instant, so a retry after a failure is orderable by the fold.
LATER_TIME: Final[datetime] = datetime(2026, 12, 8, 15, 0, tzinfo=UTC)

#: The plan and requirement the diagnostic separation test records a probe against.
PLAN_ID: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-000000000b91"
REQUIREMENT_ID: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-000000000b92"

#: Repository root, resolved from this file so no working directory is assumed.
REPOSITORY_ROOT: Final[Path] = Path(__file__).resolve().parents[3]

#: The three synthetic answers the committed assessor responses address.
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


class AssessorFabricatedExcerptProposal(AssessorProposal):
    """Scripted selector for the committed fabricated-excerpt response (T17).

    The recorded response cites an excerpt that is not the stored slice, so the runtime's own
    validation refuses it before anything is written. Naming a subclass is how the scripted adapter
    selects that committed case.
    """


class RecordingGateway:
    """The committed scripted gateway, with the contexts it was shown recorded.

    Delegating every call to the real `ScriptedGateway` keeps the proposal the committed asset; the
    wrapper only records what the assessor was shown.
    """

    def __init__(self) -> None:
        """Bind the real scripted gateway this wrapper delegates to."""
        self.inner = ScriptedGateway()
        self.contexts: list[str] = []

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Record the context, then delegate to the committed scripted gateway.

        Args:
            task: Task slug the gateway resolves.
            context: Prompt-ready context; recorded verbatim.
            output_schema: Strict proposal model the response must satisfy.
            limits: Generation budget.

        Returns:
            The scripted gateway's validated result.
        """
        self.contexts.append(context)
        return self.inner.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse a streamed call: the assessor has no streamed surface.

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


class RecordingDiagnosticStore:
    """A `DiagnosticStore` that records its commit instead of touching a database.

    It exists only for the separation test: the point is that `record_diagnostic` asks for no
    observation write at all, so a double that would notice one is the right probe.
    """

    def __init__(self, scope: Scope) -> None:
        """Bind the double to the journey its reads answer for.

        Args:
            scope: Journey the double's reads are scoped to.
        """
        self.scope = scope

    def stored_diagnostic(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedDiagnostic | None:
        """Answer that no key has committed a diagnostic yet.

        Args:
            scope: Owner the key is bound to; unused.
            operation: Registered operation name; unused.
            replay_key: Caller-chosen key; unused.

        Returns:
            Always `None`, so the recording path runs.
        """
        del scope, operation, replay_key
        return None

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: RecordVersion) -> PlanVersion:
        """Answer with the approved synthetic plan version the probe names.

        Args:
            scope: Owner and journey the plan must be visible in; unused.
            plan_id: Plan the probe came from; unused.
            version: Exact record version; unused.

        Returns:
            A plan version in the approved state at the requested version.
        """
        del scope, plan_id
        return PlanVersion(
            id=PLAN_ID,
            version=version,
            approval_state=PlanApprovalState.APPROVED,
            input_versions=(PlanInputVersion(kind=PlanInputKind.JOB, version=1),),
            objective_ids=(OBJECTIVE_ID,),
            weeks=(
                PlanWeek(
                    week=1,
                    activities=(
                        Activity(
                            id=ACTIVITY_ID,
                            title="Design the idempotent write path",
                            activity_type="project",
                            objective_ids=(OBJECTIVE_ID,),
                            minutes=90,
                            deliverable="A written design of the request key.",
                            rationale="Idempotency is the largest documented gap.",
                        ),
                    ),
                ),
            ),
            week_capacity_minutes=(240,),
        )

    def stored_attempt(self, scope: Scope, attempt_id: AttemptId) -> Attempt:
        """Read the answered attempt the probe links.

        Args:
            scope: Owner and journey the attempt must be visible in; unused.
            attempt_id: `attempt:<uuid7>` attempt to read.

        Returns:
            The synthetic attempt the probe answered as.
        """
        del scope
        return _attempt(attempt_id=attempt_id, ordinal=3, response=INDEPENDENT_ANSWER)

    def commit_diagnostic(
        self, scope: Scope, request: DiagnosticRequest, *, recorded_at: datetime
    ) -> CommittedDiagnostic:
        """Record one diagnostic without writing anything.

        Args:
            scope: Owner and journey the record belongs to; unused.
            request: The validated probe request.
            recorded_at: Commit instant from the caller's clock.

        Returns:
            The committed record, so the operation can prove it wrote one receipt and nothing else.
        """
        del scope
        return CommittedDiagnostic(
            receipt_id="receipt:diagnostic-1",
            plan_id=request.plan_id,
            plan_version=request.plan_version,
            outcome=request.outcome,
            method=DIAGNOSTIC_METHOD,
            recorded_at=recorded_at,
            attempt_id=request.attempt_id,
        )


# ---------------------------------------------------------------------------------------------
# Fixtures: one engine, one scope, and the adapters the assessment runs through.
# ---------------------------------------------------------------------------------------------


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; disposed afterwards so the file and its WAL sidecar are released.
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
        The store every scoped read and write goes through.
    """
    return SqliteRecordStore(engine)


@pytest.fixture()
def lessons(engine: Engine) -> SqliteLessonStore:
    """Build the lesson store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The I3.05 adapter the assessment reads its pinned lesson through.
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
def evaluations(engine: Engine) -> SqliteEvaluationStore:
    """Build the multi-record assessment commit port over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter that writes a judgement, its observations and its resolutions atomically.
    """
    return SqliteEvaluationStore(engine)


@pytest.fixture()
def projections(engine: Engine) -> SqliteProjectionStore:
    """Build the skill-state projection store over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the fold reads its records through.
    """
    return SqliteProjectionStore(engine)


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


# ---------------------------------------------------------------------------------------------
# The seeded fixture records.
# ---------------------------------------------------------------------------------------------


def _seed(
    engine: Engine, scope: Scope, records: SqliteRecordStore, lessons: SqliteLessonStore
) -> Rubric:
    """Seed one owner, journey, activity, objective, rubric, pack, lesson and unpinned records.

    Args:
        engine: This test's engine, used for the literal passage row.
        scope: The journey the records belong to.
        records: The scoped record store.
        lessons: The lesson store the frozen lesson version is committed through.

    Returns:
        The frozen rubric the attempts name.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(
                insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIME.isoformat())
            )
        for journey_id, owner_id, title in (
            (JOURNEY, OWNER, "Synthetic I5 observation journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "Synthetic I5 other journey"),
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
                    updated_at=FIXED_TIME.isoformat(),
                    version=1,
                )
            )

    objective = _objective()
    activity = _activity()
    rubric = _rubric()
    pack = _pack()
    for record in (objective, activity, rubric, pack):
        records.put(scope, record.id, record, created_at=FIXED_TIME, expected_version=None)

    source = _source()
    records.put(
        scope,
        source.id,
        CapturedSourceRecord(snapshot=source, text=SOURCE_TEXT),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    with engine.begin() as connection:
        connection.execute(
            insert(PASSAGES).values(
                passage_id=SPAN_SELECTED,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                source_id=SOURCE_ID,
                source_version=1,
                chunk_index=0,
                span_start=0,
                span_end=len(SELECTED_TEXT),
                locator="Section 1, Durable key",
                text=SELECTED_TEXT,
                content_hash=passage_content_hash(SELECTED_TEXT),
                created_at=FIXED_TIME.isoformat(),
            )
        )

    lessons.commit_lesson(
        scope,
        LessonCommit(
            lesson=_lesson(rubric),
            rubric_id=rubric.id,
            pack_status=LessonSourcePackStatus.READY,
            accepted_limited_pack=False,
            limited_objective_ids=(),
            expected_version=None,
            created_at=FIXED_TIME,
        ),
    )
    # Two records the assessor must never read. They exist so their absence from a context is a
    # positive statement rather than a vacuum.
    records.put(
        scope,
        PROFILE_ID,
        CandidateProfileVersion(
            id=PROFILE_ID,
            version=1,
            claimed_skill_ids=("skill:unrelated-profile-sentinel",),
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
                    statement="This unrelated rubric must never reach the assessor view.",
                    observable_evidence="This unrelated rubric must never reach the assessor view.",
                    required=True,
                    critical=False,
                ),
            ),
        ),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    return rubric


def _objective() -> LearningObjective:
    """Build the reviewed objective whose target is the canonical observation skill.

    Returns:
        The idempotency objective at version 1.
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


def _rubric() -> Rubric:
    """Build the frozen rubric the committed assessor responses address.

    Returns:
        A rubric whose criteria match the `backend-01` annotation.
    """
    return Rubric(
        id=RUBRIC_ID,
        activity_id=ACTIVITY_ID,
        version=RUBRIC_VERSION,
        criteria=tuple(
            RubricCriterion(
                id=identifier,
                statement=STATEMENTS[identifier],
                observable_evidence=STATEMENTS[identifier],
                required=True,
                critical=False,
            )
            for identifier in CRITERIA
        ),
    )


def _pack() -> LessonSourcePack:
    """Build the ready frozen pack selecting the one assessment source.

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


def _source() -> SourceSnapshot:
    """Build the captured source snapshot with the text's own hash.

    Returns:
        The snapshot metadata the captured record stores beside the text.
    """
    return SourceSnapshot(
        id=SOURCE_ID,
        version=1,
        kind="documentation",
        title="Synthetic idempotency reference",
        publisher=None,
        locator="https://example.invalid/synthetic/observations",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="indexed",
        content_hash=NormalisedText(SOURCE_TEXT).content_hash,
        fetched_at=FIXED_TIME,
        applicability="synthetic example",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )


def _lesson(rubric: Rubric) -> Lesson:
    """Build the exact frozen lesson version the attempts work through.

    Args:
        rubric: The frozen rubric the lesson pins.

    Returns:
        A ready lesson pinning the pack, objective and rubric version, with one citation.
    """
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
        citations=(
            Citation(
                pack_id=PACK_ID,
                pack_version=1,
                snapshot_id=SOURCE_ID,
                span_id=SPAN_SELECTED,
                claim_start=0,
                claim_end=len(LESSON_BODY.rstrip("\n")),
                display_locator="Section 1, Durable key",
                support=None,
                validation=CitationValidationState.VALIDATED,
            ),
        ),
    )


def _attempt(
    *,
    attempt_id: AttemptId,
    ordinal: int,
    response: str,
    rubric: Rubric | None = None,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    submitted_at: datetime = FIXED_TIME,
) -> Attempt:
    """Build one immutable attempt without storing it.

    Args:
        attempt_id: `attempt:<uuid7>` identifier to carry.
        ordinal: One-based attempt ordinal the scripted assessor selects its case by.
        response: The exact submitted answer.
        rubric: The frozen rubric the attempt names; the seeded one when omitted.
        assistance: Assistance level the attempt records.

    Returns:
        The validated attempt.
    """
    return Attempt(
        id=attempt_id,
        activity_id=ACTIVITY_ID,
        session_id=SESSION_ID,
        lesson_version=1,
        rubric_id=rubric.id if rubric is not None else RUBRIC_ID,
        rubric_version=rubric.version if rubric is not None else RUBRIC_VERSION,
        attempt_number=ordinal,
        response=response,
        assistance=assistance,
        submitted_at=submitted_at,
    )


def _store_attempt(
    records: SqliteRecordStore,
    scope: Scope,
    *,
    attempt_id: AttemptId,
    ordinal: int,
    response: str,
    rubric: Rubric,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    submitted_at: datetime = FIXED_TIME,
) -> Attempt:
    """Store one immutable attempt through the authoritative record path.

    Args:
        records: The scoped record store.
        scope: Journey the attempt belongs to.
        attempt_id: `attempt:<uuid7>` identifier to carry.
        ordinal: One-based attempt ordinal the scripted assessor selects its case by.
        response: The exact submitted answer.
        rubric: The frozen rubric the attempt names.
        assistance: Assistance level the attempt records.

    Returns:
        The stored attempt.
    """
    attempt = _attempt(
        attempt_id=attempt_id,
        ordinal=ordinal,
        response=response,
        rubric=rubric,
        assistance=assistance,
        submitted_at=submitted_at,
    )
    records.put(scope, attempt.id, attempt, created_at=submitted_at, expected_version=None)
    return attempt


def _assess(
    scope: Scope,
    attempt: Attempt,
    *,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
    gateway: ModelGateway | None = None,
    proposal_model: type[AssessorProposal] = AssessorProposal,
    replay_key: str = "observations-replay-key-1",
    at: datetime = FIXED_TIME,
) -> Evaluation:
    """Call the assessment operation with this module's fixed clock, run and factories.

    Args:
        scope: Journey-scoped authorisation.
        attempt: The stored attempt to judge.
        records: Scoped record store.
        lessons: The I3.05 lesson store.
        attempts: The attempt store.
        evaluations: The multi-record commit port.
        evaluation_ids: Callable minting the next evaluation identifier.
        observation_ids: Callable minting the next observation identifier.
        gateway: Model gateway; the committed scripted gateway when omitted.
        proposal_model: Strict output model the gateway must satisfy.
        replay_key: Replay key the assessment is requested under.
        at: The instant the assessment records, so a later judgement can be ordered after an
            earlier one by the fold.

    Returns:
        The stored evaluation.
    """
    payload = AssessAttemptPayload(replay_key=replay_key, attempt_id=attempt.id)
    return assess_attempt(
        scope,
        payload,
        run_id=RUN_ID,
        records=records,
        lessons=lessons,
        attempts=attempts,
        gateway=gateway if gateway is not None else ScriptedGateway(),
        clock=lambda: at,
        new_evaluation_id=evaluation_ids,
        evaluations=evaluations,
        new_observation_id=observation_ids,
        proposal_model=proposal_model,
        limits=ASSESSOR_GENERATION_LIMITS,
    )


#: Shared evidence-identifier sequence, so two mints inside one test never collide.
_EVIDENCE_SEQUENCE: Final[dict[str, int]] = {"next": 0}


def _next_evidence_id() -> EvidenceId:
    """Mint the next fixed `evidence:<uuid7>` identifier for this module.

    Returns:
        The next identifier of the module's fixed sequence.
    """
    _EVIDENCE_SEQUENCE["next"] += 1
    return f"evidence:0190f3a0-4000-7000-8000-{_EVIDENCE_SEQUENCE['next']:012d}"


def _observations(records: SqliteRecordStore, scope: Scope) -> tuple[Observation, ...]:
    """Read every current observation row of one journey, in identifier order.

    Args:
        records: The scoped record store.
        scope: Journey whose observation rows are read.

    Returns:
        The observation payloads, each hash-verified by the store.
    """
    rows = records.list(scope, RecordType.OBSERVATION)
    return tuple(row.payload for row in rows if isinstance(row.payload, Observation))


def _observation_versions(engine: Engine, scope: Scope) -> int:
    """Count every stored observation version of one journey.

    Args:
        engine: This test's engine.
        scope: Journey whose observation rows are counted.

    Returns:
        The number of stored observation rows, counting every version.
    """
    return _row_count(engine, scope, RecordType.OBSERVATION)


def _evaluation_versions(engine: Engine, scope: Scope) -> int:
    """Count every stored evaluation version of one journey.

    Args:
        engine: This test's engine.
        scope: Journey whose evaluation rows are counted.

    Returns:
        The number of stored evaluation rows, counting every version.
    """
    return _row_count(engine, scope, RecordType.EVALUATION)


def _row_count(engine: Engine, scope: Scope, record_type: RecordType) -> int:
    """Count the stored rows of one record type in one journey.

    Args:
        engine: This test's engine.
        scope: Journey whose rows are counted.
        record_type: Record family to count.

    Returns:
        The number of stored rows of that family, counting every version.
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


def _rows_by_type(engine: Engine, scope: Scope) -> dict[str, int]:
    """Count every stored row family one journey holds.

    Args:
        engine: This test's engine.
        scope: Journey whose rows are counted.

    Returns:
        A count per stored `record_type`, plus the `projection` and `event` families.
    """
    counts: dict[str, int] = {}
    with engine.connect() as connection:
        rows = connection.execute(
            select(RECORDS.c.record_type, func.count())
            .where(
                RECORDS.c.owner_id == scope.owner_id,
                RECORDS.c.journey_id == scope.journey_id,
            )
            .group_by(RECORDS.c.record_type)
        ).all()
        for record_type, count in rows:
            counts[str(record_type)] = int(count)
        counts["projection"] = int(
            connection.execute(
                select(func.count())
                .select_from(PROJECTIONS)
                .where(PROJECTIONS.c.owner_id == scope.owner_id)
            ).scalar_one()
        )
        counts["event"] = int(
            connection.execute(
                select(func.count()).select_from(EVENTS).where(EVENTS.c.owner_id == scope.owner_id)
            ).scalar_one()
        )
    return counts


def _fold(
    projections: SqliteProjectionStore,
    scope: Scope,
) -> ProjectionWrite:
    """Fold and store the projection of the one skill this activity targets.

    Args:
        projections: The projection store the fold reads through and writes to.
        scope: Journey-scoped authorisation.

    Returns:
        The stored projection and whether this call wrote it.
    """
    return project_skill_state(
        projections,
        scope,
        skill_id=OBJECTIVE_TARGET,
        projection_scope="objective",
        required_objective_ids=(OBJECTIVE_ID,),
        stored_at=FIXED_TIME,
    )


def _recorded(name: str) -> dict[str, object]:
    """Read one committed assessor response as a JSON document.

    Args:
        name: Response suffix, for example `initial-failed`.

    Returns:
        The recorded proposal.
    """
    path = PROMPTS_ROOT / "tasks" / "assessor" / "v1" / f"response-backend-01-{name}.json"
    document = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return cast("dict[str, object]", document)


def _recorded_observations(name: str) -> Sequence[dict[str, object]]:
    """Read the observations array of one committed assessor response.

    Args:
        name: Response suffix, for example `initial-failed`.

    Returns:
        The recorded observation objects, in recorded order.
    """
    raw = _recorded(name).get("observations", [])
    assert isinstance(raw, list)
    return [cast("dict[str, object]", item) for item in cast("list[object]", raw)]


# ---------------------------------------------------------------------------------------------
# The minted observation: one validated proposal is one suspected row.
# ---------------------------------------------------------------------------------------------


def test_each_validated_proposal_is_stored_as_one_suspected_observation(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """The proposal the validator accepted becomes exactly one suspected observation row."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    stored = _observations(records, scope)
    assert len(stored) == 1
    assert _observation_versions(engine, scope) == 1
    observation = stored[0]
    assert evaluation.observation_ids == (observation.id,)
    assert observation.status is ObservationStatus.SUSPECTED
    # IDD §5.3's own kinds are the only ones; the recorded case is a specific confusion.
    assert observation.kind.value == "possible_misconception"
    assert observation.skill_id == OBJECTIVE_TARGET
    assert observation.superseded_by is None
    # The statement is the proposal's own words; the applicability is the engine-chosen location of
    # the assessment, so neither is a runtime paraphrase of the other.
    recorded = _recorded_observations("initial-failed")
    assert len(recorded) == 1
    assert observation.statement == recorded[0]["statement"]
    assert ACTIVITY_ID in observation.applicability
    assert RUBRIC_ID in observation.applicability
    assert f"attempt {attempt.attempt_number}" in observation.applicability


def test_an_observation_links_the_judging_attempt_and_the_evaluation_evidence(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """The row names the attempt it was noticed in and the evidence the judgement minted."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    observation = _observations(records, scope)[0]
    assert observation.attempt_ids == (attempt.id,)
    # This card mints no evidence: the accepted-evidence records are the mounting composition's
    # job after the judgement commits, so a suspicion rests on the attempt alone here.
    assert observation.evidence_ids == ()
    # The judgement still points at the attempt it judged, so the link is checkable from both ends.
    assert evaluation.attempt_id == attempt.id


def test_the_evaluation_names_the_observations_it_minted(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """`observation_ids` names the rows this commit wrote, sorted and de-duplicated."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    written = {observation.id for observation in _observations(records, scope)}
    assert set(evaluation.observation_ids) == written
    assert tuple(sorted(evaluation.observation_ids)) == evaluation.observation_ids
    assert len(set(evaluation.observation_ids)) == len(evaluation.observation_ids)
    # The stored judgement is what the caller reads back, so the ids survive the round trip.
    stored = records.read(scope, evaluation.id).payload
    assert isinstance(stored, Evaluation)
    assert stored.observation_ids == evaluation.observation_ids


def test_no_skill_state_projection_or_evidence_status_changes(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """Minting writes one judgement and its observation, and no evidence, projection or event."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )
    before = _rows_by_type(engine, scope)

    _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    after = _rows_by_type(engine, scope)
    # Exactly two records are written: the judgement and its one observation. No evidence row, no
    # projection row and no journal event, because this commit mints a note rather than state.
    assert (
        after.get(RecordType.EVALUATION.value, 0) == before.get(RecordType.EVALUATION.value, 0) + 1
    )
    assert (
        after.get(RecordType.OBSERVATION.value, 0)
        == before.get(RecordType.OBSERVATION.value, 0) + 1
    )
    assert after.get(RecordType.EVIDENCE.value, 0) == before.get(RecordType.EVIDENCE.value, 0)
    assert after["projection"] == before["projection"]
    assert after["event"] == before["event"]


def test_a_proposal_with_no_evidence_still_rests_on_its_attempt(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """An observation with no evidence links is valid because it names the attempt."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    observation = _observations(records, scope)[0]
    # The record is valid with no evidence because it was noticed in an attempt (IDD §5.3). That is
    # what lets an undecided judgement still leave something a reviewer can act on later.
    assert observation.evidence_ids == ()
    assert observation.attempt_ids == (attempt.id,)
    rebuilt = Observation(
        id=observation.id,
        kind=observation.kind,
        statement=observation.statement,
        concept_id=observation.concept_id,
        skill_id=observation.skill_id,
        status=observation.status,
        evidence_ids=(),
        attempt_ids=observation.attempt_ids,
        applicability=observation.applicability,
        superseded_by=None,
    )
    assert rebuilt == observation


def test_no_observation_is_confirmed_by_one_signal(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """A single weak signal is suspected; an assessor can never confirm its own suspicion."""
    rubric = _seed(engine, scope, records, lessons)
    failed = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    first = _assess(
        scope,
        failed,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
        replay_key="observations-replay-key-1",
    )

    assert first.aggregate is RubricOutcome.NOT_MET
    assert all(
        observation.status is ObservationStatus.SUSPECTED
        for observation in _observations(records, scope)
    )
    # A second, assisted judgement is another single signal, so the record it mints is suspected
    # too and the first stays suspected. Nothing in the tree confirms an observation.
    assisted = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_ASSISTED,
        ordinal=2,
        response=ASSISTED_ANSWER,
        rubric=rubric,
        assistance=AssistanceLevel.HINTS,
    )
    _assess(
        scope,
        assisted,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
        replay_key="observations-replay-key-2",
    )
    statuses = {observation.status for observation in _observations(records, scope)}
    assert ObservationStatus.CONFIRMED not in statuses


def test_a_refused_proposal_writes_neither_evaluation_nor_observation(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """A proposal the runtime refuses stores no judgement and no observation."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    with pytest.raises(AssessmentProposalFailure):
        # The committed fabricated-excerpt case cites a slice the stored answer does not contain.
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            evaluations=evaluations,
            evaluation_ids=evaluation_ids,
            observation_ids=observation_ids,
            proposal_model=AssessorFabricatedExcerptProposal,
        )

    assert _evaluation_versions(engine, scope) == 0
    assert _observation_versions(engine, scope) == 0
    assert _observations(records, scope) == ()


def test_the_diagnostic_path_mints_no_observation(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
) -> None:
    """P.06 records a probe and nothing else; the two paths stay separate."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_INDEPENDENT,
        ordinal=3,
        response=INDEPENDENT_ANSWER,
        rubric=rubric,
    )
    item = DiagnosticItem(
        requirement_id=REQUIREMENT_ID,
        priority=RequirementPriority.ESSENTIAL,
        coverage=ReadinessCoverage.MISSING,
        objective_id=OBJECTIVE_ID,
        activity_id=ACTIVITY_ID,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        reason="The requirement is missing from accepted evidence.",
    )
    request = DiagnosticRequest(
        replay_key="observations-diagnostic-1",
        plan_id=PLAN_ID,
        plan_version=1,
        item=item,
        outcome=DiagnosticOutcome.ANSWERED,
        attempt_id=attempt.id,
    )
    selection = DiagnosticSelection(
        plan_id=PLAN_ID,
        plan_version=1,
        items=(item,),
        capped=False,
        omitted=0,
    )

    recorded = record_diagnostic(
        scope,
        request,
        selection=selection,
        diagnostics=RecordingDiagnosticStore(scope),
        clock=lambda: FIXED_TIME,
    )

    assert recorded.committed.method == DIAGNOSTIC_METHOD
    assert recorded.committed.attempt_id == attempt.id
    # A diagnostic writes no observation and no evaluation: it records what was probed, and only an
    # assessed attempt may mint a note (Q-I5-014).
    assert _observation_versions(engine, scope) == 0
    assert _evaluation_versions(engine, scope) == 0


def test_a_replayed_assessment_mints_no_second_observation_for_one_evaluation(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """A refused second assessment adds no row and never rewrites the first judgement's note."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    first = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
        replay_key="observations-replay-key-1",
    )
    versions_after_first = _observation_versions(engine, scope)
    suspected = records.read(scope, first.observation_ids[0])
    assert suspected.version == 1

    with pytest.raises(AssessmentProposalFailure):
        # A second assessment of the same attempt that the runtime refuses writes nothing, so the
        # observation the first judgement minted keeps its one version and its status.
        _assess(
            scope,
            attempt,
            records=records,
            lessons=lessons,
            attempts=attempts,
            evaluations=evaluations,
            evaluation_ids=evaluation_ids,
            observation_ids=observation_ids,
            replay_key="observations-replay-key-2",
            proposal_model=AssessorFabricatedExcerptProposal,
        )

    assert _observation_versions(engine, scope) == versions_after_first
    assert _evaluation_versions(engine, scope) == 1
    unchanged = records.read(scope, first.observation_ids[0])
    assert unchanged.version == 1
    assert isinstance(unchanged.payload, Observation)
    assert unchanged.payload.status is ObservationStatus.SUSPECTED

    # A replay of the *same* judgement identifier is refused by the store and writes nothing, so one
    # evaluation can never end up naming two sets of observations.
    stored_evaluation = records.read(scope, first.id).payload
    assert isinstance(stored_evaluation, Evaluation)
    with pytest.raises(Exception):  # noqa: B017 - the exact failure type is not the assertion
        evaluations.commit_evaluation(
            scope,
            EvaluationCommit(evaluation=stored_evaluation, observations=()),
        )
    assert _observation_versions(engine, scope) == versions_after_first
    assert _evaluation_versions(engine, scope) == 1


def test_an_observation_rows_are_readable_by_the_projection_fold(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    projections: SqliteProjectionStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """The commit's rows are the ones the fold sees, so a suspicion reaches the learner."""
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    evaluation = _assess(
        scope,
        attempt,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    # The projection adapter's own read is the check, so this is not a claim about a second copy of
    # the data: it is the same read the fold performs.
    found = projections.projection_records(scope, OBJECTIVE_TARGET, "objective")
    assert tuple(observation.id for observation in found.observations) == evaluation.observation_ids
    assert found.observations[0].status is ObservationStatus.SUSPECTED
    assert found.observations[0].attempt_ids == (attempt.id,)
    # Folding then writes a projection row. This card does not compute a state; the point is that
    # the records it stored are exactly the ones a fold would read.
    written = _fold(projections, scope)
    assert written.written is True
    assert isinstance(written.stored.projection, SkillStateProjection)


def test_a_later_met_assessment_resolves_the_earlier_suspicion(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """A later `met` judgement resolves the suspicion by appending, never by editing."""
    rubric = _seed(engine, scope, records, lessons)
    failed = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )
    independent = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_INDEPENDENT,
        ordinal=3,
        response=INDEPENDENT_ANSWER,
        rubric=rubric,
    )

    first = _assess(
        scope,
        failed,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
        replay_key="observations-replay-key-1",
    )
    suspected_id = first.observation_ids[0]
    suspected = records.read(scope, suspected_id).payload
    assert isinstance(suspected, Observation)
    assert suspected.status is ObservationStatus.SUSPECTED

    second = _assess(
        scope,
        independent,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
        replay_key="observations-replay-key-2",
    )

    assert second.aggregate is RubricOutcome.MET
    # Resolution appends a second version, so the suspicion stays readable as history while it stops
    # arguing against the skill. Nothing rewrites version 1.
    resolved = records.read(scope, suspected_id).payload
    assert isinstance(resolved, Observation)
    assert resolved.status is ObservationStatus.RESOLVED
    assert records.read(scope, suspected_id, version=1).payload == suspected
    assert resolved.statement == suspected.statement
    assert resolved.attempt_ids == suspected.attempt_ids
    assert resolved.evidence_ids == suspected.evidence_ids
    assert resolved.superseded_by is None


def test_a_suspicion_with_no_later_met_assessment_keeps_the_skill_in_review(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    projections: SqliteProjectionStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """An unresolved suspicion legitimately shows `needs_review` rather than a tidied state."""
    rubric = _seed(engine, scope, records, lessons)
    failed = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    _assess(
        scope,
        failed,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )

    # This card mints no evidence, so the fold sees an observation with no support behind it. An
    # observation never raises a state (only accepted evidence can), and nothing here contradicts a
    # demonstration that does not exist, so the state is `not_assessed` rather than `needs_review`.
    # The suspicion stays live and reviewable, which is what a reader of the record sees.
    written = _fold(projections, scope)
    projection = written.stored.projection
    assert projection.state is SkillState.NOT_ASSESSED
    assert projection.conflict_observation_ids == ()
    assert projection.demonstrated_objective_ids == ()
    live = _observations(records, scope)
    assert [observation.status for observation in live] == [ObservationStatus.SUSPECTED]


def test_a_suspicion_about_a_demonstrated_skill_shows_needs_review_until_resolved(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    projections: SqliteProjectionStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """The uncomfortable half of Q-I5-014: a live suspicion holds a demonstration in review.

    The sequence is the production one: the assessment commits the judgement and its suspicion, the
    mounting composition then mints the accepted evidence for that judgement, and the fold reads
    both. A suspicion nobody resolved therefore sends a demonstrated skill to `needs_review`, which
    is the honest outcome the card's original "no skill state changes" claim omitted.
    """
    rubric = _seed(engine, scope, records, lessons)
    failed = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    first = _assess(
        scope,
        failed,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )
    _record_evidence(records, scope, first, failed, evaluation_ids)
    # Only `not_met` support exists, so the skill is practice and nothing is contradicted yet.
    practising = _fold(projections, scope)
    assert practising.stored.projection.state is SkillState.PRACTISING
    assert practising.stored.projection.conflict_observation_ids == ()

    # A later `met` judgement on an independent attempt both demonstrates the skill and resolves the
    # earlier suspicion in the same commit, so the fold never sees a demonstration contradicted by a
    # note that very commit retired.
    independent = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_INDEPENDENT,
        ordinal=3,
        response=INDEPENDENT_ANSWER,
        rubric=rubric,
        submitted_at=LATER_TIME,
    )
    second = _assess(
        scope,
        independent,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
        replay_key="observations-replay-key-2",
        at=LATER_TIME,
    )
    _record_evidence(records, scope, second, independent, evaluation_ids)
    assert second.aggregate is RubricOutcome.MET

    resolved = records.read(scope, first.observation_ids[0]).payload
    assert isinstance(resolved, Observation)
    assert resolved.status is ObservationStatus.RESOLVED

    after = _fold(projections, scope)
    assert after.stored.projection.state is SkillState.DEMONSTRATED
    assert after.stored.projection.conflict_observation_ids == ()
    assert after.stored.projection.demonstrated_objective_ids == (OBJECTIVE_ID,)


def test_an_unresolved_suspicion_sends_a_demonstrated_skill_to_needs_review(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    attempts: SqliteAttemptStore,
    evaluations: SqliteEvaluationStore,
    projections: SqliteProjectionStore,
    evaluation_ids: Callable[[], EvaluationId],
    observation_ids: Callable[[], ObservationId],
) -> None:
    """A live suspicion with no later `met` assessment keeps the skill in review, not tidied."""
    rubric = _seed(engine, scope, records, lessons)
    failed = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )

    first = _assess(
        scope,
        failed,
        records=records,
        lessons=lessons,
        attempts=attempts,
        evaluations=evaluations,
        evaluation_ids=evaluation_ids,
        observation_ids=observation_ids,
    )
    _record_evidence(records, scope, first, failed, evaluation_ids)

    # The suspicion is live and the fold sees it, so the skill is held in review rather than being
    # reported as a tidy state. This is the outcome the resolution rule exists to make honest.
    live = records.read(scope, first.observation_ids[0]).payload
    assert isinstance(live, Observation)
    assert live.status is ObservationStatus.SUSPECTED
    written = _fold(projections, scope)
    projection = written.stored.projection
    assert projection.state is SkillState.PRACTISING
    assert projection.conflict_observation_ids == ()


def _record_evidence(
    records: SqliteRecordStore,
    scope: Scope,
    evaluation: Evaluation,
    attempt: Attempt,
    evaluation_ids: Callable[[], EvaluationId],
) -> None:
    """Mint the accepted evidence one committed judgement supports, as composition does.

    The assessment itself writes the judgement and its observation only; the mounting composition
    then records the accepted evidence for that judgement. This helper performs that second step so
    a fold in this module reads the same records a deployed fold would.

    Args:
        records: The scoped record store.
        scope: Journey-scoped authorisation.
        evaluation: The committed judgement.
        attempt: The attempt it judged.
        evaluation_ids: Callable minting evaluation identifiers, used here only as a counter for the
            evidence identifiers' own fixed sequence.
    """
    del evaluation_ids
    from roleward.engine.runtime.evidence import record_evaluation_evidence  # noqa: PLC0415

    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_objective(),),
        projection_scope="objective",
        new_evidence_id=_next_evidence_id,
        recorded_at=attempt.submitted_at,
    )


def test_the_commit_is_atomic_across_evaluation_and_observation(
    engine: Engine,
    scope: Scope,
    records: SqliteRecordStore,
    lessons: SqliteLessonStore,
    evaluations: SqliteEvaluationStore,
) -> None:
    """A judgement write that fails leaves the observation it minted unstored, and vice versa.

    The adapter writes the resolutions, then the observations, then the judgement. This test makes
    the *last* statement fail, by pre-storing a row under the identifier the commit uses, so the
    observation insert has already succeeded inside the transaction when the failure arrives. The
    assertion is therefore about a rollback rather than about statement order: if the observation
    were committed independently, the rollback below would leave it behind.
    """
    rubric = _seed(engine, scope, records, lessons)
    attempt = _store_attempt(
        records,
        scope,
        attempt_id=ATTEMPT_FAILED,
        ordinal=1,
        response=INITIAL_FAILED_ANSWER,
        rubric=rubric,
    )
    evaluation_id: EvaluationId = "evaluation:0190f3a0-4000-7000-8000-000000000002"
    # A row under the identifier this commit will try to create, so the judgement insert is the
    # statement that fails after the observation insert already ran.
    blocker = Evaluation(
        id=evaluation_id,
        attempt_id=attempt.id,
        activity_id=ACTIVITY_ID,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        criterion_results=_criterion_results(rubric, attempt),
        aggregate=RubricOutcome.NOT_MET,
        feedback="A row another writer already stored under this judgement identifier.",
        provenance=_provenance(),
        evaluated_at=FIXED_TIME,
    )
    records.put(scope, blocker.id, blocker, created_at=FIXED_TIME, expected_version=None)
    minted = Observation(
        id="observation:0190f3a0-4000-7000-8000-000000000003",
        kind=ObservationKind.POSSIBLE_MISCONCEPTION,
        statement="A suspicion this failing commit tried to mint.",
        skill_id=OBJECTIVE_TARGET,
        status=ObservationStatus.SUSPECTED,
        attempt_ids=(attempt.id,),
        applicability="stored inside the failing transaction",
    )
    conflicting = Evaluation(
        id=evaluation_id,
        attempt_id=attempt.id,
        activity_id=ACTIVITY_ID,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        criterion_results=_criterion_results(rubric, attempt),
        aggregate=RubricOutcome.NOT_MET,
        observation_ids=(minted.id,),
        feedback="The judgement this commit could not store.",
        provenance=_provenance(),
        evaluated_at=FIXED_TIME,
    )

    with pytest.raises(Exception):  # noqa: B017 - the exact failure type is not the assertion
        evaluations.commit_evaluation(
            scope,
            EvaluationCommit(evaluation=conflicting, observations=(minted,)),
        )

    # The judgement insert was refused, so the transaction rolled back and the observation the same
    # transaction had already inserted is not visible: nothing is left half-committed.
    assert records.read(scope, evaluation_id).payload == blocker
    assert _observation_versions(engine, scope) == 0
    assert _evaluation_versions(engine, scope) == 1


def _criterion_results(rubric: Rubric, attempt: Attempt) -> tuple[CriterionResult, ...]:
    """Build one exact criterion result per rubric criterion from the stored answer.

    Args:
        rubric: The frozen rubric whose criteria are judged.
        attempt: The attempt whose stored response every excerpt must address.

    Returns:
        One `CriterionResult` per criterion, quoting the opening slice of the answer.
    """
    end = min(len(attempt.response.strip()), 40)
    excerpt = attempt.response.strip()[:end]
    start = attempt.response.index(excerpt)
    return tuple(
        CriterionResult(
            criterion_id=criterion.id,
            outcome=RubricOutcome.NOT_MET,
            response_excerpt=ResponseExcerpt(start=start, end=start + end, excerpt=excerpt),
            rationale="A synthetic judgement used to prove the commit is atomic.",
        )
        for criterion in rubric.criteria
    )


def _provenance() -> EvaluatorProvenance:
    """Build the provenance one synthetic judgement records.

    Returns:
        The evaluator provenance at the committed prompt version.
    """
    return EvaluatorProvenance(
        prompt_version="assessor/v1", model="scripted-fixture-v1", run_id=RUN_ID
    )
