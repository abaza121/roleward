"""I4.04: reviewing, disputing and explicitly resolving one learner judgement.

Each test pins one clause of the delivery card, and every one of them runs against the real
migrated database, the real record store, the real attempt store and the real projection adapter,
so a claim about persistence is a claim about the deployment's own SQL and hashing.

* **The original is preserved.** A review never mutates or deletes the attempt or the judgement: it
  writes a second record beside them, and the review's stored key names the judgement *and* the
  record version the learner read.
* **A stale expectation writes nothing.** A review whose expected version is not the stored one is
  `STALE_VERSION` with both versions in its allowlisted details, and the row counts, the stored
  projection and the identifier factories are unchanged.
* **Material sends the projection to review.** A material review raises one contradicting
  `candidate_correction` record per judged objective, and the fold sends a `demonstrated` projection
  to `needs_review` naming both the dispute's evidence and its note. An immaterial review records
  itself and changes no derived byte. A material review of *practice* is recorded without a
  downgrade, because only a demonstration can be contradicted.
* **Resolution is explicit and separate.** `resolve_evaluation_review` is the superseding event: it
  requires a later, unassisted attempt of the same activity whose own judgement published `met`, it
  names that judgement as the authority, and only then does the projection fold the new evidence.
  A later independent pass on its own never withdraws a self-reported dispute: superseding an
  earlier *judged* failure is I4.03's concern, and a learner's own objection needs the learner's own
  resolution rather than a recount of verdicts.
* **Nothing is averaged.** The projection is a fold over a set with no numeric field of its own, and
  the resolution withdraws the contradiction rather than blending the two verdicts: after it, the
  projection rests on the surviving records, and the disputed record, the original judgement and the
  version-1 review note all stay stored and readable by their exact versions.
* **Scope and replay.** A foreign judgement is denied byte-for-byte like an unknown one, and a
  replayed review returns the original review, minting nothing and writing no second record.

Everything is synthetic and offline: no model is constructed, no gateway is stubbed and no network
call is possible (the session guard blocks one). Aggregates are computed by the published
`aggregate_criterion_results` rule, evidence is minted by I4.03's own `record_evaluation_evidence`,
and every projection is folded by I4.03's `project_skill_state`, so the tests review the records the
production path would actually have written.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, Table, func, insert, select

from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.projections import SqliteProjectionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.assessment import (
    Attempt,
    CriterionResult,
    Evaluation,
    EvaluationReviewKind,
    EvaluatorProvenance,
    Observation,
    ObservationKind,
    ObservationStatus,
    ProjectionState,
    ResponseExcerpt,
    aggregate_criterion_results,
)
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
    EvaluationId,
    EvidenceId,
    ObjectiveId,
    RubricId,
    RunId,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    Rubric,
    RubricCriterion,
    RubricCriterionId,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure, RecordType
from roleward.engine.runtime.assessment import (
    ReviewNoteKey,
    review_note_applicability,
    review_note_key,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.evidence import (
    METHOD_CEILINGS,
    AcceptedEvidence,
    EvaluationReviewRequest,
    EvaluationReviewResolution,
    EvaluationReviewResolutionRequest,
    ProjectionRecords,
    SkillStateProjection,
    project_skill_state,
    record_evaluation_evidence,
    resolve_evaluation_review,
    retracted_evidence,
    review_evaluation,
)

#: The two synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i4-disputes"
OTHER_OWNER: Final[str] = "owner:i4-disputes-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000901"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000902"

#: The one activity, its two objectives of one skill, and the skill-state scope they are judged at.
ACTIVITY_ID: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000911"
OBJECTIVE_KEY: Final[ObjectiveId] = "objective:api-idempotency-key"
OBJECTIVE_REPLAY: Final[ObjectiveId] = "objective:api-idempotency-replay"
OBJECTIVES: Final[tuple[ObjectiveId, ...]] = (OBJECTIVE_KEY, OBJECTIVE_REPLAY)
SKILL_IDEMPOTENCY: Final[str] = "skill:api-idempotency"
RUBRIC_ID: Final[RubricId] = "rubric:api-idempotency-answer"
RUBRIC_VERSION: Final[str] = "api-idempotency/v1"
SCOPE_APPLY: Final[str] = "api-idempotency:apply"

#: The five rubric criteria: four required (the first critical) and one optional.
CRITERION_DURABLE: Final[RubricCriterionId] = "rubric:durable-key"
CRITERION_COORDINATION: Final[RubricCriterionId] = "rubric:atomic-coordination"
CRITERION_STORED: Final[RubricCriterionId] = "rubric:stored-outcome"
CRITERION_CONFLICT: Final[RubricCriterionId] = "rubric:conflict-retry"
CRITERION_CLARITY: Final[RubricCriterionId] = "rubric:optional-clarity"
CRITERIA: Final[tuple[RubricCriterionId, ...]] = (
    CRITERION_DURABLE,
    CRITERION_COORDINATION,
    CRITERION_STORED,
    CRITERION_CONFLICT,
    CRITERION_CLARITY,
)

#: The answers the two attempts submit; both are written explanations, so both can demonstrate.
ANSWER: Final[str] = (
    "The request key is stored in one table with the handler outcome, so a duplicate request "
    "replays the outcome instead of running the handler twice."
)

#: The attempts, judgements and replay keys the tests use.
ATTEMPT_ONE: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000921"
ATTEMPT_TWO: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000922"
ATTEMPT_ASSISTED: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000923"
ATTEMPT_UNJUDGED: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000924"
FOREIGN_ATTEMPT: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000925"
EVALUATION_ONE: Final[EvaluationId] = "evaluation:0190f3a0-0000-7000-8000-000000000931"
EVALUATION_TWO: Final[EvaluationId] = "evaluation:0190f3a0-0000-7000-8000-000000000932"
EVALUATION_ASSISTED: Final[EvaluationId] = "evaluation:0190f3a0-0000-7000-8000-000000000933"
EVALUATION_UNJUDGED: Final[EvaluationId] = "evaluation:0190f3a0-0000-7000-8000-000000000934"
EVALUATION_NOT_MET: Final[EvaluationId] = "evaluation:0190f3a0-0000-7000-8000-000000000935"
FOREIGN_EVALUATION: Final[EvaluationId] = "evaluation:0190f3a0-0000-7000-8000-000000000936"
RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000941"
DISPUTE_KEY: Final[str] = "review-dispute-0001"
CORRECTION_KEY: Final[str] = "review-correction-0002"

#: The learner's words, one paragraph each, as a dispute and as a correction.
DISPUTE_RATIONALE: Final[str] = (
    "The answer does store the key with its outcome, so the durable-key criterion should be met."
)
CORRECTION_RATIONALE: Final[str] = (
    "I meant the outcome row, not the key row; the screenshot shows both are written together."
)

#: The instant every stored row is written at, so a rerun cannot change a stored value.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 9, 8, 15, tzinfo=UTC)

#: The instant a retry's judgement is made, so its evidence is observed after the disputed one.
RETRY_TIME: Final[datetime] = datetime(2026, 12, 9, 9, 45, tzinfo=UTC)

#: Aggregates that argue against the claim, used by the refusal cases.
NOT_MET: Final[RubricOutcome] = RubricOutcome.NOT_MET


@dataclass(frozen=True, slots=True)
class Seed:
    """The activity, objectives and rubric every test reviews a judgement of.

    Attributes:
        objectives: The two objectives of one skill, in identifier order.
        rubric: The frozen rubric every evaluation in this file is judged against.
    """

    objectives: tuple[LearningObjective, ...]
    rubric: Rubric


@dataclass(frozen=True, slots=True)
class Judged:
    """One seeded judgement and the evidence minted for it.

    Attributes:
        attempt: The immutable attempt the judgement judged.
        evaluation: The judgement itself.
        evidence: The records I4.03 minted for the judgement, in objective order.
    """

    attempt: Attempt
    evaluation: Evaluation
    evidence: tuple[Evidence, ...]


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
    """Return the journey-scoped authorisation every seeded record is written under.

    Returns:
        The owner and journey the seeded records belong to.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def other_scope() -> Scope:
    """Return another owner's journey, which holds its own records and is never readable here.

    Returns:
        The scope a foreign judgement is written under.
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
def attempts(engine: Engine) -> SqliteAttemptStore:
    """Build the attempt adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The I4.01 attempt store, which the review reads the reviewed and resolving attempt through.
    """
    return SqliteAttemptStore(engine)


@pytest.fixture()
def projections(engine: Engine) -> SqliteProjectionStore:
    """Build the projection adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The I4.03 projection adapter, which the review folds the affected state through.
    """
    return SqliteProjectionStore(engine)


@pytest.fixture()
def seed(
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
    other_scope: Scope,
) -> Seed:
    """Seed the two owners, two journeys, the activity, its objectives and the frozen rubric.

    Args:
        engine: This test's engine, used for the literal owner and journey rows.
        records: The scoped record store the activity, objectives and rubric are committed through.
        scope: The journey the seeded records belong to.
        other_scope: Another owner's journey, which is created so a foreign write is legal.

    Returns:
        The seeded objectives and rubric.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(
                insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIME.isoformat())
            )
        for journey_id, owner_id, status, title in (
            (JOURNEY, OWNER, "active", "Synthetic I4 dispute journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "active", "Synthetic I4 dispute other journey"),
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
    objectives = (_objective(OBJECTIVE_KEY), _objective(OBJECTIVE_REPLAY))
    activity = _activity()
    rubric = _rubric()
    for record_id, payload in (
        (activity.id, activity),
        *((objective.id, objective) for objective in objectives),
        (rubric.id, rubric),
    ):
        records.put(scope, record_id, payload, created_at=FIXED_TIME, expected_version=None)
    # The foreign journey's attempt and judgement exist as legal records of that owner; the review
    # must still never read them from this scope.
    foreign_attempt = _attempt(attempt_id=FOREIGN_ATTEMPT, number=1, activity_id=None)
    foreign_evaluation = _evaluation_for(foreign_attempt, rubric, NOT_MET, FOREIGN_EVALUATION)
    records.put(
        other_scope,
        foreign_attempt.id,
        foreign_attempt,
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        other_scope,
        foreign_evaluation.id,
        foreign_evaluation,
        created_at=FIXED_TIME,
        expected_version=None,
    )
    return Seed(objectives=objectives, rubric=rubric)


def _activity(activity_id: ActivityId = ACTIVITY_ID) -> Activity:
    """Build the one scheduled activity every attempt answers.

    Args:
        activity_id: `activity:<uuid7>` identifier of the activity.

    Returns:
        The activity advancing both objectives of the skill.
    """
    return Activity(
        id=activity_id,
        title="Answer the duplicate-request question",
        activity_type="exercise",
        objective_ids=OBJECTIVES,
        minutes=45,
        deliverable="A written explanation of the stored key and the replayed outcome.",
        rationale="The objective is exercised by explaining one durable write path.",
    )


def _objective(objective_id: ObjectiveId) -> LearningObjective:
    """Build one reviewed objective of the skill, at version 1.

    Args:
        objective_id: Canonical `objective:` identifier.

    Returns:
        The objective whose evidence criteria describe a durable idempotency key.
    """
    return LearningObjective(
        id=objective_id,
        target_id=SKILL_IDEMPOTENCY,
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


def _rubric(rubric_id: RubricId = RUBRIC_ID) -> Rubric:
    """Build the frozen rubric every evaluation in this file is judged against.

    Args:
        rubric_id: Canonical `rubric:<slug>` identifier of the rubric.

    Returns:
        A five-criterion rubric: four required criteria, the first of them critical, and one
        optional clarity criterion that never decides the aggregate.
    """
    return Rubric(
        id=rubric_id,
        activity_id=ACTIVITY_ID,
        version=RUBRIC_VERSION,
        criteria=tuple(
            RubricCriterion(
                id=identifier,
                statement=f"Criterion {identifier} is stated for the reviewer.",
                observable_evidence=f"The answer shows {identifier} in its own words.",
                required=identifier != CRITERION_CLARITY,
                critical=identifier == CRITERION_DURABLE,
            )
            for identifier in CRITERIA
        ),
    )


def _attempt(
    *,
    attempt_id: AttemptId,
    number: int,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    activity_id: ActivityId | None = None,
    response: str = ANSWER,
) -> Attempt:
    """Build one immutable attempt against the frozen lesson and rubric versions.

    Args:
        attempt_id: `attempt:<uuid7>` identifier of the submission.
        number: One-based ordinal of the attempt within its activity.
        assistance: Assistance the learner recorded, which decides independence.
        activity_id: Activity the attempt answers, or `None` for the activity of this file.
        response: Submitted text; its shape decides the derived evidence method.

    Returns:
        The attempt, submitted at the fixed instant.
    """
    return Attempt(
        id=attempt_id,
        activity_id=ACTIVITY_ID if activity_id is None else activity_id,
        session_id=None,
        lesson_version=1,
        rubric_id=RUBRIC_ID,
        rubric_version=RUBRIC_VERSION,
        attempt_number=number,
        response=response,
        assistance=assistance,
        submitted_at=FIXED_TIME,
    )


def _outcomes(aggregate: RubricOutcome) -> Mapping[RubricCriterionId, RubricOutcome]:
    """Build the criterion results that the published rule aggregates to one verdict.

    Args:
        aggregate: Verdict the evaluation should carry.

    Returns:
        One outcome per criterion.

    Raises:
        AssertionError: If the assignment does not aggregate to the requested verdict, which would
            make the fixture a lie rather than a test.
    """
    assignments: Mapping[RubricOutcome, Mapping[RubricCriterionId, RubricOutcome]] = {
        RubricOutcome.MET: {identifier: RubricOutcome.MET for identifier in CRITERIA},
        RubricOutcome.PARTIALLY_MET: {
            CRITERION_DURABLE: RubricOutcome.MET,
            CRITERION_COORDINATION: RubricOutcome.PARTIALLY_MET,
            CRITERION_STORED: RubricOutcome.MET,
            CRITERION_CONFLICT: RubricOutcome.MET,
            CRITERION_CLARITY: RubricOutcome.MET,
        },
        RubricOutcome.NOT_MET: {
            CRITERION_DURABLE: RubricOutcome.NOT_MET,
            CRITERION_COORDINATION: RubricOutcome.NOT_MET,
            CRITERION_STORED: RubricOutcome.MET,
            CRITERION_CONFLICT: RubricOutcome.MET,
            CRITERION_CLARITY: RubricOutcome.MET,
        },
    }
    outcomes = assignments[aggregate]
    assert (
        aggregate_criterion_results(
            _rubric(),
            tuple(
                CriterionResult(
                    criterion_id=identifier,
                    outcome=outcomes[identifier],
                    response_excerpt=ResponseExcerpt.build(
                        response_text=ANSWER, start=0, end=len(ANSWER)
                    ),
                    rationale="The answer states the durable key and the outcome it replays.",
                )
                for identifier in CRITERIA
            ),
        )
        is aggregate
    ), "the fixture outcomes must aggregate to the requested verdict"
    return outcomes


def _evaluation_for(
    attempt: Attempt,
    rubric: Rubric,
    aggregate: RubricOutcome,
    evaluation_id: EvaluationId = EVALUATION_ONE,
    *,
    evaluated_at: datetime = FIXED_TIME,
) -> Evaluation:
    """Build one committed judgement of one attempt, with the published verdict.

    Args:
        attempt: The immutable attempt judged.
        rubric: The frozen rubric the attempt named.
        aggregate: Verdict the evaluation should carry.
        evaluation_id: `evaluation:<uuid7>` identifier of the judgement.
        evaluated_at: Instant the judgement was made; it becomes the evidence record's
            `observed_at`, so a retry's result is observed after the judgement it follows.

    Returns:
        The evaluation, with one result per criterion over the whole stored answer.
    """
    outcomes = _outcomes(aggregate)
    excerpt = ResponseExcerpt.build(
        response_text=attempt.response, start=0, end=len(attempt.response)
    )
    results = tuple(
        CriterionResult(
            criterion_id=criterion.id,
            outcome=outcomes[criterion.id],
            response_excerpt=excerpt,
            rationale="The answer states the durable key and the stored outcome it replays.",
        )
        for criterion in rubric.criteria
    )
    return Evaluation(
        id=evaluation_id,
        attempt_id=attempt.id,
        activity_id=attempt.activity_id,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        criterion_results=results,
        aggregate=aggregate,
        observation_ids=(),
        feedback="The answer names the shared key and the outcome a duplicate request replays.",
        provenance=EvaluatorProvenance(
            prompt_version="assessor/v1",
            model="scripted-assessor",
            run_id=RUN_ID,
        ),
        evaluated_at=evaluated_at,
    )


def _counted_factory(prefix: str, start: int = 1) -> tuple[list[str], Callable[[], str]]:
    """Build an identifier factory that records every call.

    Args:
        prefix: D-04 prefix the minted value carries.
        start: Number of the first identifier, so a test's values are fixed.

    Returns:
        The list the factory appends to and the factory itself, so a test can prove a refused or
        replayed call minted nothing.
    """
    minted: list[str] = []

    def mint() -> str:
        """Mint the next fixed identifier.

        Returns:
            The next `<prefix>:0190f3a0-6000-7000-8000-<n>` value.
        """
        minted.append(f"{prefix}:0190f3a0-6000-7000-8000-{start + len(minted):012d}")
        return minted[-1]

    return minted, mint


def _store_judgement(
    records: SqliteRecordStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    *,
    attempt: Attempt,
    evaluation: Evaluation,
    evidence_ids: Sequence[EvidenceId],
) -> Judged:
    """Commit one attempt and its judgement, mint its evidence and fold the projection.

    Args:
        records: The scoped record store.
        projections: The projection adapter.
        scope: Journey-scoped authorisation.
        attempt: The immutable attempt to store.
        evaluation: Its judgement, stored beside it.
        evidence_ids: Identifiers the evidence minting must use, in objective order.

    Returns:
        The stored judgement with the evidence minted for it.
    """
    records.put(scope, attempt.id, attempt, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, evaluation.id, evaluation, created_at=FIXED_TIME, expected_version=None)
    identifiers = iter(evidence_ids)

    def next_id() -> EvidenceId:
        """Return the next fixed evidence identifier.

        Returns:
            The next identifier from the case's fixed set.
        """
        return next(identifiers)

    evidence = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_objective(OBJECTIVE_KEY), _objective(OBJECTIVE_REPLAY)),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=next_id,
        recorded_at=FIXED_TIME,
    )
    project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=OBJECTIVES,
        stored_at=FIXED_TIME,
    )
    return Judged(attempt=attempt, evaluation=evaluation, evidence=evidence)


def _demonstrated(
    records: SqliteRecordStore, projections: SqliteProjectionStore, scope: Scope, seed: Seed
) -> Judged:
    """Seed one independent, met attempt whose projection is `demonstrated`.

    Args:
        records: The scoped record store.
        projections: The projection adapter.
        scope: Journey-scoped authorisation.
        seed: The seeded activity, objectives and rubric.

    Returns:
        The demonstrated judgement, with the two evidence records it minted.
    """
    attempt = _attempt(attempt_id=ATTEMPT_ONE, number=1)
    evaluation = _evaluation_for(attempt, seed.rubric, RubricOutcome.MET)
    return _store_judgement(
        records,
        projections,
        scope,
        attempt=attempt,
        evaluation=evaluation,
        evidence_ids=(
            "evidence:0190f3a0-0000-7000-8000-000000000951",
            "evidence:0190f3a0-0000-7000-8000-000000000952",
        ),
    )


def _practice(
    records: SqliteRecordStore, projections: SqliteProjectionStore, scope: Scope, seed: Seed
) -> Judged:
    """Seed one assisted, partially met attempt whose projection is `practising`.

    Args:
        records: The scoped record store.
        projections: The projection adapter.
        scope: Journey-scoped authorisation.
        seed: The seeded activity, objectives and rubric.

    Returns:
        The assisted judgement, with the two evidence records it minted.
    """
    attempt = _attempt(attempt_id=ATTEMPT_ASSISTED, number=1, assistance=AssistanceLevel.HINTS)
    evaluation = _evaluation_for(
        attempt, seed.rubric, RubricOutcome.PARTIALLY_MET, EVALUATION_ASSISTED
    )
    return _store_judgement(
        records,
        projections,
        scope,
        attempt=attempt,
        evaluation=evaluation,
        evidence_ids=(
            "evidence:0190f3a0-0000-7000-8000-000000000953",
            "evidence:0190f3a0-0000-7000-8000-000000000954",
        ),
    )


def _later_judgement(
    records: SqliteRecordStore,
    scope: Scope,
    seed: Seed,
    *,
    aggregate: RubricOutcome = RubricOutcome.MET,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    attempt_id: AttemptId = ATTEMPT_TWO,
    evaluation_id: EvaluationId = EVALUATION_TWO,
    number: int = 2,
    evaluated_at: datetime = FIXED_TIME,
    evidence_ids: Sequence[EvidenceId] = (
        "evidence:0190f3a0-0000-7000-8000-000000000955",
        "evidence:0190f3a0-0000-7000-8000-000000000956",
    ),
) -> Judged:
    """Store one later attempt and its judgement and mint the evidence I4.03 would mint.

    The projection is deliberately *not* folded here: a resolution is what makes the new evidence
    count, which is the behaviour under test.

    Args:
        records: The scoped record store.
        scope: Journey-scoped authorisation.
        seed: The seeded activity, objectives and rubric.
        aggregate: Verdict the later judgement publishes.
        assistance: Assistance the later attempt records.
        attempt_id: Identifier of the later attempt.
        evaluation_id: Identifier of the later judgement.
        number: Ordinal of the later attempt.
        evaluated_at: Instant the later judgement is made, observed as the new evidence's
            `observed_at`.
        evidence_ids: Identifiers the evidence minting must use, in objective order.

    Returns:
        The later judgement with the evidence minted for it.
    """
    attempt = _attempt(attempt_id=attempt_id, number=number, assistance=assistance)
    evaluation = _evaluation_for(
        attempt, seed.rubric, aggregate, evaluation_id, evaluated_at=evaluated_at
    )
    records.put(scope, attempt.id, attempt, created_at=FIXED_TIME, expected_version=None)
    records.put(scope, evaluation.id, evaluation, created_at=FIXED_TIME, expected_version=None)
    identifiers = iter(evidence_ids)

    def next_id() -> EvidenceId:
        """Return the next fixed evidence identifier.

        Returns:
            The next identifier from the case's fixed set.
        """
        return next(identifiers)

    return Judged(
        attempt=attempt,
        evaluation=evaluation,
        evidence=record_evaluation_evidence(
            records=records,
            scope=scope,
            evaluation=evaluation,
            attempt=attempt,
            objectives=(_objective(OBJECTIVE_KEY), _objective(OBJECTIVE_REPLAY)),
            projection_scope=SCOPE_APPLY,
            new_evidence_id=next_id,
            recorded_at=FIXED_TIME,
        ),
    )


def _review_request(
    *,
    kind: EvaluationReviewKind = EvaluationReviewKind.DISPUTE,
    rationale: str = DISPUTE_RATIONALE,
    material: bool = True,
    expected_version: int = 0,
    replay_key: str = DISPUTE_KEY,
    evaluation_id: EvaluationId = EVALUATION_ONE,
) -> EvaluationReviewRequest:
    """Build one review request against the demonstrated judgement.

    Args:
        kind: Whether the learner disputes the judgement or supplies a correction.
        rationale: What the learner says, one paragraph.
        material: Whether the learner claims the review is material.
        expected_version: Review-note version the caller expects to find.
        replay_key: Caller-chosen replay key of this review.
        evaluation_id: Judgement under review.

    Returns:
        The review request.
    """
    return EvaluationReviewRequest(
        replay_key=replay_key,
        evaluation_id=evaluation_id,
        kind=kind,
        rationale=rationale,
        material=material,
        expected_version=expected_version,
    )


def _clock() -> Callable[[], datetime]:
    """Build a clock that always answers the fixed instant.

    Returns:
        The clock the operations and resolutions are given.
    """
    return lambda: FIXED_TIME


def _stored_projection(projections: SqliteProjectionStore, scope: Scope) -> SkillStateProjection:
    """Read the stored projection of the skill at the scope of this file's evidence.

    Args:
        projections: The projection adapter.
        scope: Journey-scoped authorisation.

    Returns:
        The folded projection currently filed for the skill.

    Raises:
        AssertionError: If no row is filed, which would mean the fixture never projected the state
            the test asserts about.
    """
    stored = projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)
    assert stored is not None, "the fixture must have folded the skill-state projection"
    return stored.projection


def _record_rows(engine: Engine, record_type: RecordType) -> int:
    """Count the stored rows of one record type, whoever they belong to.

    Args:
        engine: This test's engine.
        record_type: Registered record type to count.

    Returns:
        The number of rows that type holds, including historical versions.
    """
    with engine.connect() as connection:
        return int(
            connection.execute(
                select(func.count())
                .select_from(RECORDS)
                .where(RECORDS.c.record_type == record_type.value)
            ).scalar_one()
        )


def _current_rows(engine: Engine, table: Table, record_id: str) -> int:
    """Count the current (non-superseded) versions one identifier holds.

    Args:
        engine: This test's engine.
        table: Table to count, `RECORDS` for stored records.
        record_id: Identifier whose current versions are counted.

    Returns:
        The number of current versions; one for every record the runtime writes.
    """
    with engine.connect() as connection:
        return int(
            connection.execute(
                select(func.count())
                .select_from(table)
                .where(table.c.record_id == record_id, table.c.superseded_by.is_(None))
            ).scalar_one()
        )


def _stored_row_count(engine: Engine, table: Table, record_id: str) -> int:
    """Count every stored version one identifier holds, including superseded ones.

    Args:
        engine: This test's engine.
        table: Table to count.
        record_id: Identifier whose versions are counted.

    Returns:
        The number of versions stored for that identifier.
    """
    with engine.connect() as connection:
        return int(
            connection.execute(
                select(func.count()).select_from(table).where(table.c.record_id == record_id)
            ).scalar_one()
        )


def _evidence_records(records: SqliteRecordStore, scope: Scope) -> tuple[Evidence, ...]:
    """Read every current evidence record of one scope.

    Args:
        records: The scoped record store.
        scope: Journey-scoped authorisation.

    Returns:
        The evidence payloads in identifier order.
    """
    return tuple(
        stored.payload
        for stored in records.list(scope, RecordType.EVIDENCE)
        if isinstance(stored.payload, Evidence)
    )


def _note_payloads(records: SqliteRecordStore, scope: Scope) -> tuple[Observation, ...]:
    """Read every current observation payload of one scope.

    Args:
        records: The scoped record store.
        scope: Journey-scoped authorisation.

    Returns:
        The observation payloads in identifier order.
    """
    payloads: list[Observation] = []
    for stored in records.list(scope, RecordType.OBSERVATION):
        payload = stored.payload
        assert isinstance(payload, Observation), "an observation row must decode as one"
        payloads.append(payload)
    return tuple(payloads)


def _payload_numbers(value: object, *, path: str = "") -> list[tuple[str, int | float]]:
    """Collect every numeric leaf of a JSON-shaped payload with its dotted path.

    Args:
        value: JSON-shaped value; mappings, sequences and primitives only.
        path: Dotted path of the value inside the payload.

    Returns:
        One `(path, number)` pair per numeric leaf, in document order.
    """
    found: list[tuple[str, int | float]] = []
    if isinstance(value, Mapping):
        for key, item in cast("Mapping[object, object]", value).items():
            found.extend(_payload_numbers(item, path=f"{path}.{key}" if path else str(key)))
    elif isinstance(value, Sequence) and not isinstance(value, str):
        for index, item in enumerate(cast("Sequence[object]", value)):
            found.extend(_payload_numbers(item, path=f"{path}[{index}]"))
    elif isinstance(value, int | float) and not isinstance(value, bool):
        found.append((path, value))
    return found


# ---------------------------------------------------------------------------------------------
# The original is preserved: a review is a second record beside the judgement, never an edit.
# ---------------------------------------------------------------------------------------------


def test_a_review_never_rewrites_the_attempt_or_the_judgement(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """The attempt and the judgement stay at version 1, hash-verified, after a material dispute."""
    demonstrated = _demonstrated(records, projections, scope, seed)
    attempt_before = records.read(scope, ATTEMPT_ONE)
    evaluation_before = records.read(scope, EVALUATION_ONE)

    result = review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )

    attempt_after = records.read(scope, ATTEMPT_ONE)
    evaluation_after = records.read(scope, EVALUATION_ONE)
    assert attempt_after.version == 1
    assert attempt_after.content_hash == attempt_before.content_hash
    assert attempt_after.payload == attempt_before.payload == demonstrated.attempt
    assert evaluation_after.version == 1
    assert evaluation_after.content_hash == evaluation_before.content_hash
    assert evaluation_after.payload == evaluation_before.payload == demonstrated.evaluation
    assert _current_rows(engine, RECORDS, ATTEMPT_ONE) == 1
    assert _stored_row_count(engine, RECORDS, ATTEMPT_ONE) == 1
    assert _current_rows(engine, RECORDS, EVALUATION_ONE) == 1
    assert _stored_row_count(engine, RECORDS, EVALUATION_ONE) == 1

    # The review itself is a separate record that names the judgement and the version it read.
    assert result.review.evaluation_id == EVALUATION_ONE
    assert result.review.attempt_id == ATTEMPT_ONE
    assert result.review.kind is EvaluationReviewKind.DISPUTE
    assert result.review.rationale == DISPUTE_RATIONALE
    assert result.review.material is True
    assert result.superseding_evaluation is None
    notes = _note_payloads(records, scope)
    assert len(notes) == 1
    key = review_note_key(notes[0])
    assert key is not None
    assert key.reviewed_version == 1
    assert key.evaluation_id == EVALUATION_ONE
    assert key.requested_at == FIXED_TIME
    assert notes[0].kind is ObservationKind.EXERCISE_OUTCOME
    assert notes[0].status is ObservationStatus.SUSPECTED
    assert notes[0].attempt_ids == (ATTEMPT_ONE,)


# ---------------------------------------------------------------------------------------------
# A stale expectation writes nothing, naming both versions.
# ---------------------------------------------------------------------------------------------


def test_a_stale_review_version_is_refused_and_writes_nothing(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A second review of one judgement under a different claim is stale, and writes nothing."""
    _demonstrated(records, projections, scope, seed)
    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )
    evidence_rows = _record_rows(engine, RecordType.EVIDENCE)
    observation_rows = _record_rows(engine, RecordType.OBSERVATION)
    projection_stored = projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)
    assert projection_stored is not None
    projection_hash = projection_stored.content_hash

    with pytest.raises(ConflictFailure) as refused:
        review_evaluation(
            scope,
            _review_request(rationale=CORRECTION_RATIONALE, replay_key=CORRECTION_KEY),
            records=records,
            attempts=attempts,
            projections=projections,
            clock=_clock(),
            new_evidence_id=_counted_factory("evidence")[1],
            new_observation_id=_counted_factory("observation")[1],
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert refused.value.details == {"expected_version": 0, "actual_version": 1}
    assert _record_rows(engine, RecordType.EVIDENCE) == evidence_rows
    assert _record_rows(engine, RecordType.OBSERVATION) == observation_rows
    stored_after = projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)
    assert stored_after is not None
    assert stored_after.content_hash == projection_hash


def test_an_expected_version_that_no_review_holds_is_refused_and_writes_nothing(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A review that asserts a version no review holds is stale, and writes nothing."""
    _demonstrated(records, projections, scope, seed)
    evidence_rows = _record_rows(engine, RecordType.EVIDENCE)

    with pytest.raises(ConflictFailure) as refused:
        review_evaluation(
            scope,
            _review_request(expected_version=2),
            records=records,
            attempts=attempts,
            projections=projections,
            clock=_clock(),
            new_evidence_id=_counted_factory("evidence")[1],
            new_observation_id=_counted_factory("observation")[1],
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert refused.value.details == {"expected_version": 2, "actual_version": 0}
    assert _record_rows(engine, RecordType.EVIDENCE) == evidence_rows
    assert _note_payloads(records, scope) == ()
    assert _stored_projection(projections, scope).state is SkillState.DEMONSTRATED


# ---------------------------------------------------------------------------------------------
# A material dispute sends a demonstrated projection to review and names the dispute.
# ---------------------------------------------------------------------------------------------


def test_a_material_dispute_sends_a_demonstrated_projection_to_review(
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A material review contradicts every judged objective; the projection names both parties."""
    demonstrated = _demonstrated(records, projections, scope, seed)
    before = _stored_projection(projections, scope)
    assert before.state is SkillState.DEMONSTRATED
    minted_evidence, mint_evidence_id = _counted_factory("evidence")
    minted_notes, mint_note_id = _counted_factory("observation")

    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=mint_evidence_id,
        new_observation_id=mint_note_id,
    )

    stored = _stored_projection(projections, scope)
    assert stored.state is SkillState.NEEDS_REVIEW
    assert stored.reported_state is ProjectionState.NEEDS_REVIEW
    assert len(minted_evidence) == len(OBJECTIVES)
    assert len(minted_notes) == 1
    assert stored.conflict_evidence_ids == tuple(sorted(minted_evidence))
    assert stored.conflict_observation_ids == (minted_notes[0],)
    assert stored.evidence_ids == tuple(sorted(record.id for record in demonstrated.evidence))
    assert stored.demonstrated_objective_ids == OBJECTIVES
    assert stored.missing_objective_ids == ()

    # The dispute is self-report evidence that argues against the judgement and cannot demonstrate.
    contradictions = tuple(
        record for record in _evidence_records(records, scope) if record.id in minted_evidence
    )
    assert len(contradictions) == len(OBJECTIVES)
    for record in contradictions:
        assert record.method is EvidenceMethod.CANDIDATE_CORRECTION
        assert record.claim_direction is EvidenceClaimDirection.CONTRADICTS
        assert record.assistance_level is AssistanceLevel.UNKNOWN
        assert record.attempt_id == ATTEMPT_ONE
        assert record.rubric_version == RUBRIC_VERSION
        assert record.scope == SCOPE_APPLY
        assert METHOD_CEILINGS[record.method] is SkillState.FAMILIAR
        assert can_support_demonstration(record) is False

    note = _note_payloads(records, scope)[0]
    assert note.evidence_ids == tuple(sorted(minted_evidence))
    assert note.statement == DISPUTE_RATIONALE
    assert note.skill_id == SKILL_IDEMPOTENCY


def test_a_later_independent_pass_alone_does_not_retire_a_material_dispute(
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A retry that met every criterion is not a retraction: the dispute still needs resolving.

    Only an explicit resolution withdraws the self-reported contradiction a review raised. A new
    independent judgement is stored and folded like any other evidence, and the projection names
    both sides of the live disagreement until the learner resolves it.
    """
    demonstrated = _demonstrated(records, projections, scope, seed)
    minted_evidence, mint_evidence_id = _counted_factory("evidence")
    minted_notes, mint_note_id = _counted_factory("observation")
    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=mint_evidence_id,
        new_observation_id=mint_note_id,
    )
    disputed = _stored_projection(projections, scope)
    assert disputed.state is SkillState.NEEDS_REVIEW

    later = _later_judgement(records, scope, seed, evaluated_at=RETRY_TIME)
    refolded = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=OBJECTIVES,
        stored_at=RETRY_TIME,
    )
    stored = refolded.stored.projection

    # The retry's evidence is folded — the payload changed — and the review still stands.
    assert refolded.written is True
    assert stored.state is SkillState.NEEDS_REVIEW
    assert stored.conflict_evidence_ids == tuple(sorted(minted_evidence))
    assert stored.conflict_observation_ids == (minted_notes[0],)
    assert stored.demonstrated_objective_ids == OBJECTIVES
    assert stored.missing_objective_ids == ()
    assert set(stored.evidence_ids) == {
        record.id for record in (*demonstrated.evidence, *later.evidence)
    }
    assert later.evaluation.aggregate is RubricOutcome.MET


def test_a_material_dispute_of_practice_is_recorded_without_a_downgrade(
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A contradiction is material only against a demonstration, so practice keeps its state."""
    assisted = _practice(records, projections, scope, seed)
    before = _stored_projection(projections, scope)
    assert before.state is SkillState.PRACTISING

    review_evaluation(
        scope,
        _review_request(evaluation_id=EVALUATION_ASSISTED),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )

    stored = _stored_projection(projections, scope)
    assert stored.state is SkillState.PRACTISING
    assert stored.conflict_evidence_ids == ()
    assert stored.conflict_observation_ids == ()
    assert stored.demonstrated_objective_ids == ()
    assert stored.missing_objective_ids == OBJECTIVES
    assert assisted.evaluation.aggregate is RubricOutcome.PARTIALLY_MET
    assert _note_payloads(records, scope)[0].statement == DISPUTE_RATIONALE


# ---------------------------------------------------------------------------------------------
# An immaterial review records itself and changes no derived byte.
# ---------------------------------------------------------------------------------------------


def test_an_immaterial_review_is_recorded_without_changing_the_projection(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """An immaterial dispute stores its reason and leaves the projection exactly as it was."""
    _demonstrated(records, projections, scope, seed)
    before = projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)
    assert before is not None
    assert before.projection.state is SkillState.DEMONSTRATED
    evidence_rows = _record_rows(engine, RecordType.EVIDENCE)
    observation_rows = _record_rows(engine, RecordType.OBSERVATION)

    review_evaluation(
        scope,
        _review_request(material=False),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )

    after = projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)
    assert after is not None
    assert after.projection.state is SkillState.DEMONSTRATED
    assert after.content_hash == before.content_hash
    assert after.updated_at == before.updated_at
    assert _record_rows(engine, RecordType.EVIDENCE) == evidence_rows
    assert _record_rows(engine, RecordType.OBSERVATION) == observation_rows + 1
    note = _note_payloads(records, scope)[0]
    assert note.statement == DISPUTE_RATIONALE
    assert note.evidence_ids == ()
    key = review_note_key(note)
    assert key is not None
    assert key.material is False


def test_a_correction_is_a_second_review_of_the_same_judgement(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """One judgement carries one dispute and one correction: the review kind is part of its key."""
    _demonstrated(records, projections, scope, seed)
    dispute = review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )
    observation_rows = _record_rows(engine, RecordType.OBSERVATION)
    correction = review_evaluation(
        scope,
        _review_request(
            kind=EvaluationReviewKind.CORRECTION,
            rationale=CORRECTION_RATIONALE,
            replay_key=CORRECTION_KEY,
        ),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence", start=20)[1],
        new_observation_id=_counted_factory("observation", start=20)[1],
    )

    assert dispute.review.kind is EvaluationReviewKind.DISPUTE
    assert correction.review.kind is EvaluationReviewKind.CORRECTION
    assert correction.review.rationale == CORRECTION_RATIONALE
    assert _record_rows(engine, RecordType.OBSERVATION) == observation_rows + 1
    kinds = sorted(
        key.kind.value
        for note in _note_payloads(records, scope)
        if (key := review_note_key(note)) is not None
    )
    assert kinds == [EvaluationReviewKind.CORRECTION.value, EvaluationReviewKind.DISPUTE.value]


# ---------------------------------------------------------------------------------------------
# Resolution is explicit, separate, and never averaged.
# ---------------------------------------------------------------------------------------------


def test_an_explicit_resolution_folds_the_new_evidence_and_keeps_the_history(
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """Only the explicit resolution restores the state, naming the judgement that replaced it."""
    demonstrated = _demonstrated(records, projections, scope, seed)
    minted_evidence, mint_evidence_id = _counted_factory("evidence")
    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=mint_evidence_id,
        new_observation_id=_counted_factory("observation")[1],
    )
    assert _stored_projection(projections, scope).state is SkillState.NEEDS_REVIEW
    later = _later_judgement(records, scope, seed)
    # Minting the later evidence alone changes nothing: the review is still open.
    assert _stored_projection(projections, scope).state is SkillState.NEEDS_REVIEW

    resolved: EvaluationReviewResolution = resolve_evaluation_review(
        scope,
        EvaluationReviewResolutionRequest(
            evaluation_id=EVALUATION_ONE,
            kind=EvaluationReviewKind.DISPUTE,
            expected_version=1,
            resolving_attempt_id=ATTEMPT_TWO,
            resolving_evaluation_id=EVALUATION_TWO,
        ),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
    )

    stored = _stored_projection(projections, scope)
    assert stored.state is SkillState.DEMONSTRATED
    assert stored.conflict_evidence_ids == ()
    assert stored.conflict_observation_ids == ()
    assert stored.missing_objective_ids == ()
    assert tuple(sorted(minted_evidence)) == resolved.retracted_evidence_ids
    surviving = tuple(sorted(record.id for record in (*demonstrated.evidence, *later.evidence)))
    assert stored.evidence_ids == surviving
    assert set(resolved.retracted_evidence_ids) & set(stored.evidence_ids) == set()

    assert resolved.review.superseding_evaluation_id == EVALUATION_TWO
    assert resolved.resolving_evaluation == later.evaluation
    assert resolved.reviewed_evaluation == demonstrated.evaluation
    assert resolved.review_version == 2

    # The dispute stays in the history: the filed note is still readable at version 1.
    notes = _note_payloads(records, scope)
    assert len(notes) == 1
    resolved_note = notes[0]
    assert resolved_note.status is ObservationStatus.RESOLVED
    assert resolved_note.statement == DISPUTE_RATIONALE
    assert set(resolved_note.evidence_ids) >= set(resolved.retracted_evidence_ids)
    assert resolved_note.attempt_ids == tuple(sorted((ATTEMPT_ONE, ATTEMPT_TWO)))
    first_version = records.read(scope, resolved_note.id, version=1)
    assert isinstance(first_version.payload, Observation)
    assert first_version.payload.status is ObservationStatus.SUSPECTED
    assert first_version.payload.statement == DISPUTE_RATIONALE
    assert first_version.version == 1
    resolved_key = review_note_key(resolved_note)
    assert resolved_key is not None
    assert resolved_key.resolved_by == EVALUATION_TWO
    assert resolved_key.reviewed_version == 1
    assert resolved_key.requested_at == FIXED_TIME

    # Nothing is averaged: the payload carries no score, mean or confidence anywhere.
    numeric = [
        path
        for path, _ in _payload_numbers(stored.as_state())
        if path not in {"schema_version", "watermark"}
    ]
    assert numeric == []


def test_a_resolution_refuses_the_attempt_under_review(
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A review is resolved by a later attempt, never by the answer it disputed."""
    _demonstrated(records, projections, scope, seed)
    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )

    with pytest.raises(ValidationFailure) as refused:
        resolve_evaluation_review(
            scope,
            EvaluationReviewResolutionRequest(
                evaluation_id=EVALUATION_ONE,
                kind=EvaluationReviewKind.DISPUTE,
                expected_version=1,
                resolving_attempt_id=ATTEMPT_ONE,
                resolving_evaluation_id=EVALUATION_ONE,
            ),
            records=records,
            attempts=attempts,
            projections=projections,
            clock=_clock(),
        )

    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert refused.value.details["field"] == "attempt_id"
    assert _stored_projection(projections, scope).state is SkillState.NEEDS_REVIEW
    assert all(
        note.status is ObservationStatus.SUSPECTED for note in _note_payloads(records, scope)
    )


def test_a_resolution_refuses_an_assisted_or_failed_later_attempt(
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A resolution needs an independent, met attempt: assisting or failing resolves nothing."""
    _demonstrated(records, projections, scope, seed)
    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )
    assisted = _later_judgement(
        records,
        scope,
        seed,
        assistance=AssistanceLevel.HINTS,
        attempt_id=ATTEMPT_ASSISTED,
        evaluation_id=EVALUATION_ASSISTED,
        evidence_ids=(
            "evidence:0190f3a0-0000-7000-8000-000000000957",
            "evidence:0190f3a0-0000-7000-8000-000000000958",
        ),
    )
    failed = _later_judgement(
        records,
        scope,
        seed,
        aggregate=NOT_MET,
        attempt_id=ATTEMPT_UNJUDGED,
        evaluation_id=EVALUATION_NOT_MET,
        number=3,
        evidence_ids=(
            "evidence:0190f3a0-0000-7000-8000-000000000959",
            "evidence:0190f3a0-0000-7000-8000-000000000960",
        ),
    )

    for judged, field in (
        (assisted, "assistance"),
        (failed, "aggregate"),
    ):
        with pytest.raises(ValidationFailure) as refused:
            resolve_evaluation_review(
                scope,
                EvaluationReviewResolutionRequest(
                    evaluation_id=EVALUATION_ONE,
                    kind=EvaluationReviewKind.DISPUTE,
                    expected_version=1,
                    resolving_attempt_id=judged.attempt.id,
                    resolving_evaluation_id=judged.evaluation.id,
                ),
                records=records,
                attempts=attempts,
                projections=projections,
                clock=_clock(),
            )
        assert refused.value.code is ErrorCode.POLICY_REJECTED
        assert refused.value.details["field"] == field

    assert _stored_projection(projections, scope).state is SkillState.NEEDS_REVIEW
    assert all(
        note.status is ObservationStatus.SUSPECTED for note in _note_payloads(records, scope)
    )


def test_a_stale_resolution_version_writes_nothing(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A resolution that expects a version the review does not hold is stale, and writes nothing."""
    _demonstrated(records, projections, scope, seed)
    review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=_counted_factory("evidence")[1],
        new_observation_id=_counted_factory("observation")[1],
    )
    _later_judgement(records, scope, seed)
    before = _stored_projection(projections, scope)
    note_before = _note_payloads(records, scope)[0]

    with pytest.raises(ConflictFailure) as refused:
        resolve_evaluation_review(
            scope,
            EvaluationReviewResolutionRequest(
                evaluation_id=EVALUATION_ONE,
                kind=EvaluationReviewKind.DISPUTE,
                expected_version=2,
                resolving_attempt_id=ATTEMPT_TWO,
                resolving_evaluation_id=EVALUATION_TWO,
            ),
            records=records,
            attempts=attempts,
            projections=projections,
            clock=_clock(),
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert refused.value.details == {"expected_version": 2, "actual_version": 1}
    assert before.state is SkillState.NEEDS_REVIEW
    assert _stored_projection(projections, scope) == before
    assert _note_payloads(records, scope)[0] == note_before
    assert _current_rows(engine, RECORDS, note_before.id) == 1


# ---------------------------------------------------------------------------------------------
# Scope and replay.
# ---------------------------------------------------------------------------------------------


def test_a_foreign_judgement_is_denied_exactly_like_a_missing_one(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A review of another owner's judgement raises the identical failure an unknown one does."""
    _demonstrated(records, projections, scope, seed)
    evidence_rows = _record_rows(engine, RecordType.EVIDENCE)

    with pytest.raises(NotFoundFailure) as foreign:
        review_evaluation(
            scope,
            _review_request(evaluation_id=FOREIGN_EVALUATION),
            records=records,
            attempts=attempts,
            projections=projections,
            clock=_clock(),
            new_evidence_id=_counted_factory("evidence")[1],
            new_observation_id=_counted_factory("observation")[1],
        )
    with pytest.raises(NotFoundFailure) as missing:
        review_evaluation(
            scope,
            _review_request(evaluation_id="evaluation:0190f3a0-0000-7000-8000-00000000dead"),
            records=records,
            attempts=attempts,
            projections=projections,
            clock=_clock(),
            new_evidence_id=_counted_factory("evidence")[1],
            new_observation_id=_counted_factory("observation")[1],
        )

    assert (foreign.value.code, foreign.value.message) == (
        missing.value.code,
        missing.value.message,
    )
    assert dict(foreign.value.details) == dict(missing.value.details) == {}
    assert foreign.value.retryable is missing.value.retryable is False
    assert _record_rows(engine, RecordType.EVIDENCE) == evidence_rows
    assert _note_payloads(records, scope) == ()
    assert _stored_projection(projections, scope).state is SkillState.DEMONSTRATED


def test_a_replayed_review_returns_the_original_and_writes_nothing(
    engine: Engine,
    records: SqliteRecordStore,
    attempts: SqliteAttemptStore,
    projections: SqliteProjectionStore,
    scope: Scope,
    seed: Seed,
) -> None:
    """A replayed review is the original review: no second note, no second evidence, no new ids."""
    _demonstrated(records, projections, scope, seed)
    minted_evidence, mint_evidence_id = _counted_factory("evidence")
    minted_notes, mint_note_id = _counted_factory("observation")

    first = review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=_clock(),
        new_evidence_id=mint_evidence_id,
        new_observation_id=mint_note_id,
    )
    evidence_rows = _record_rows(engine, RecordType.EVIDENCE)
    observation_rows = _record_rows(engine, RecordType.OBSERVATION)
    projection_hash = _stored_projection(projections, scope).content_hash

    replayed = review_evaluation(
        scope,
        _review_request(),
        records=records,
        attempts=attempts,
        projections=projections,
        clock=lambda: datetime(2026, 12, 9, 9, 45, tzinfo=UTC),
        new_evidence_id=_counted_factory("evidence", start=90)[1],
        new_observation_id=_counted_factory("observation", start=90)[1],
    )

    assert replayed.review == first.review
    assert replayed.superseding_evaluation is None
    assert replayed.review.requested_at == FIXED_TIME
    assert len(minted_evidence) == len(OBJECTIVES)
    assert len(minted_notes) == 1
    assert _record_rows(engine, RecordType.EVIDENCE) == evidence_rows
    assert _record_rows(engine, RecordType.OBSERVATION) == observation_rows
    assert _stored_projection(projections, scope).content_hash == projection_hash


def test_retraction_withdraws_only_a_self_reported_contradiction() -> None:
    """The fold withdraws a resolved dispute's contradiction and never a judged record."""
    contradiction = Evidence(
        id="evidence:0190f3a0-0000-7000-8000-000000000961",
        skill_id=SKILL_IDEMPOTENCY,
        objective_id=OBJECTIVE_KEY,
        scope=SCOPE_APPLY,
        method=EvidenceMethod.CANDIDATE_CORRECTION,
        claim_direction=EvidenceClaimDirection.CONTRADICTS,
        assistance_level=AssistanceLevel.UNKNOWN,
        attempt_id=ATTEMPT_ONE,
        rubric_version=RUBRIC_VERSION,
        observed_at=FIXED_TIME,
    )
    judged = Evidence(
        id="evidence:0190f3a0-0000-7000-8000-000000000962",
        skill_id=SKILL_IDEMPOTENCY,
        objective_id=OBJECTIVE_KEY,
        scope=SCOPE_APPLY,
        method=EvidenceMethod.WRITTEN_EXPLANATION,
        claim_direction=EvidenceClaimDirection.CONTRADICTS,
        assistance_level=AssistanceLevel.UNASSISTED,
        attempt_id=ATTEMPT_ONE,
        rubric_version=RUBRIC_VERSION,
        observed_at=FIXED_TIME,
    )

    def note(status: ObservationStatus) -> Observation:
        """Build one review note that names both records.

        Args:
            status: Lifecycle state of the note.

        Returns:
            The stored-shaped observation naming the two contradictions.
        """
        return Observation(
            id="observation:0190f3a0-0000-7000-8000-000000000963",
            kind=ObservationKind.EXERCISE_OUTCOME,
            statement=DISPUTE_RATIONALE,
            skill_id=SKILL_IDEMPOTENCY,
            status=status,
            evidence_ids=(contradiction.id, judged.id),
            attempt_ids=(ATTEMPT_ONE,),
            applicability=review_note_applicability(
                ReviewNoteKey(
                    evaluation_id=EVALUATION_ONE,
                    kind=EvaluationReviewKind.DISPUTE,
                    material=True,
                    requested_at=FIXED_TIME,
                    reviewed_version=1,
                )
            ),
            superseded_by=None,
        )

    live = retracted_evidence(
        ProjectionRecords(
            watermark=0,
            evidence=(AcceptedEvidence(contradiction), AcceptedEvidence(judged)),
            observations=(note(ObservationStatus.SUSPECTED),),
        )
    )
    retired = retracted_evidence(
        ProjectionRecords(
            watermark=0,
            evidence=(AcceptedEvidence(contradiction), AcceptedEvidence(judged)),
            observations=(note(ObservationStatus.RESOLVED),),
        )
    )

    assert live == frozenset()
    assert retired == frozenset({contradiction.id})
