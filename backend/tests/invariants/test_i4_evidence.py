"""I4.03: minting scoped evidence from accepted evaluations and projecting one skill state.

Each test pins one clause of the delivery card.

* **One record per accepted evaluation.** `mint_evaluation_evidence` and
  `record_evaluation_evidence` mint one `Evidence` record per scoped objective, carrying the method
  I4.01 derives from the stored answer, the assistance the attempt recorded, the rubric version the
  judgement was made under, the attempt and the stated scope. A judgement that decided nothing
  (`insufficient_evidence`) mints nothing and consumes no identifier, and a replay of an accepted
  evaluation reuses the records its attempt already minted.
* **Assisted success is practice.** An assisted or reference attempt can never project
  `demonstrated`; it projects `practising` at most, whatever the aggregate says.
* **Completion is not mastery.** A reading or lesson completion, a documented claim and an
  unassessed artefact link are exposure only, and a submitted attempt or a materialised lesson is
  not evidence of anything: the truth-table rows below are built from evidence records alone.
* **All required objectives, at scope.** `demonstrated` needs every required objective shown at the
  stated scope by accepted, independent, judged evidence whose published aggregate is `met`. A
  partial set projects `practising` and names exactly what is missing.
* **Conflict is review.** An evaluation contradicting a demonstrated objective, or a live suspected
  misconception about a demonstrated skill, projects `needs_review` and names both parties; nothing
  is averaged and no side wins silently. A resolved observation stops conflicting.
* **No averaging.** The state is a fold over a set with a published ladder, proven by adding a
  weaker later attempt: it can neither lower nor raise a demonstrated state, and the supporting set
  does not change. The payload carries no score, mean or confidence field.
* **Rebuild equals incremental.** A stored projection at a watermark equals a full rebuild from the
  authoritative records at the same watermark — same payload, same hash, same watermark — and
  deleting the derived row and folding again reproduces it byte for byte.
* **Replay mints nothing.** Replaying an accepted evaluation writes no second evidence row and no
  projection version, and leaves the stored row's update instant untouched.
* **Scope.** A projection never folds another owner's or journey's records, and a read for a foreign
  journey is denied exactly like a read for a missing one.

Everything is synthetic and offline: no model is constructed, no gateway is stubbed and no network
call is possible (the session guard blocks one). Attempts and evaluations are committed as
authoritative records and every aggregate is computed by the published
`aggregate_criterion_results` rule, so the tests use the same verdict the assessor would store.
Databases are real migrated files copied from the session template, so the adapter runs under the
same WAL, foreign-key, transaction and hash rules as the demo deployment.
"""

from __future__ import annotations

import ast
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, Table, delete, func, insert, select, update

from roleward.adapters.persistence.projections import SqliteProjectionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.assessment import (
    Attempt,
    CriterionResult,
    Evaluation,
    EvaluatorProvenance,
    Observation,
    ObservationKind,
    ObservationProposal,
    ObservationStatus,
    ProjectionState,
    ResponseExcerpt,
    aggregate_criterion_results,
)
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome, SkillState
from roleward.engine.contracts.evidence import (
    DEMONSTRATION_METHODS,
    EVIDENCE_POLICY_VERSION,
    AssistanceLevel,
    DemonstrationTier,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
    can_support_demonstration,
)
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    EvidenceId,
    ObjectiveId,
    ObservationId,
    RubricId,
    RunId,
    SourceId,
)
from roleward.engine.contracts.planning import (
    LearningObjective,
    Rubric,
    RubricCriterion,
    RubricCriterionId,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.evidence import (
    EMPTY_WATERMARK,
    METHOD_CEILINGS,
    SKILL_STATE_PROJECTION_KIND,
    SUPPORT_LADDER,
    AcceptedEvidence,
    ProjectionRecords,
    SkillProjectionStore,
    SkillStateProjection,
    build_skill_state,
    demonstration_tier_for,
    evaluation_claim_direction,
    mint_evaluation_evidence,
    mint_evidence,
    mint_observations,
    project_skill_state,
    rebuild_skill_state,
    record_evaluation_evidence,
)
from roleward.engine.runtime.projection import JourneyMilestone

#: The two synthetic principals. The second owner and journey prove the scope boundary.
OWNER: Final[str] = "owner:i4-evidence"
OTHER_OWNER: Final[str] = "owner:i4-evidence-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000801"
SECOND_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000802"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000803"

#: The two objectives of one skill, the second skill's objective and a concept-only objective.
OBJECTIVE_KEY: Final[ObjectiveId] = "objective:api-idempotency-key"
OBJECTIVE_REPLAY: Final[ObjectiveId] = "objective:api-idempotency-replay"
OBJECTIVE_HTTP: Final[ObjectiveId] = "objective:http-api-design"
OBJECTIVE_CONCEPT: Final[ObjectiveId] = "objective:captive-dependency"
SKILL_IDEMPOTENCY: Final[str] = "skill:api-idempotency"
SKILL_HTTP: Final[str] = "skill:http-api"
CONCEPT_ID: Final[str] = "concept:captive-dependency"

#: The activity, its rubric and the two scopes one skill can be assessed at.
ACTIVITY_ID: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000811"
RUBRIC_ID: Final[RubricId] = "rubric:api-idempotency-answer"
RUBRIC_VERSION: Final[str] = "api-idempotency/v1"
SCOPE_APPLY: Final[str] = "api-idempotency:apply"
SCOPE_RECOGNISE: Final[str] = "api-idempotency:recognise"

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
CRITICAL_CRITERIA: Final[frozenset[RubricCriterionId]] = frozenset({CRITERION_DURABLE})
OPTIONAL_CRITERIA: Final[frozenset[RubricCriterionId]] = frozenset({CRITERION_CLARITY})

#: Aggregates that mint a record: `insufficient_evidence` decided nothing, so the tier invariant is
#: walked over the three verdicts that actually produce evidence.
MINTING_AGGREGATES: Final[tuple[RubricOutcome, ...]] = (
    RubricOutcome.MET,
    RubricOutcome.PARTIALLY_MET,
    RubricOutcome.NOT_MET,
)

#: The three stored answers whose text decides the derived evidence method (I4.01).
WRITTEN_ANSWER: Final[str] = (
    "The request key is stored in one table with the handler outcome, so a duplicate request "
    "replays the outcome instead of running the handler twice."
)
CODE_ANSWER: Final[str] = (
    "The unique index is what serialises two instances:\n\n"
    "```python\n"
    "insert into request_key(key) values (:key)\n"
    "```\n"
)
LINK_ANSWER: Final[str] = "https://example.test/notes/idempotency-keys"

#: The attempts, evaluations, evidence and observations the tests mint.
ATTEMPT_ONE: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000821"
ATTEMPT_TWO: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000822"
ATTEMPT_THREE: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-000000000823"
EVALUATION_ONE: Final[str] = "evaluation:0190f3a0-0000-7000-8000-000000000831"
EVALUATION_TWO: Final[str] = "evaluation:0190f3a0-0000-7000-8000-000000000832"
EVALUATION_THREE: Final[str] = "evaluation:0190f3a0-0000-7000-8000-000000000833"
EVIDENCE_ONE: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000000851"
EVIDENCE_TWO: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000000852"
EVIDENCE_THREE: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000000853"
EVIDENCE_FOUR: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000000854"
OBSERVATION_ONE: Final[ObservationId] = "observation:0190f3a0-0000-7000-8000-000000000861"
OBSERVATION_TWO: Final[ObservationId] = "observation:0190f3a0-0000-7000-8000-000000000862"
RUN_ID: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000841"
SOURCE_ID: Final[SourceId] = "source:0190f3a0-0000-7000-8000-000000000871"
EVENT_ONE: Final[str] = "event:0190f3a0-0000-7000-8000-000000000881"
EVENT_TWO: Final[str] = "event:0190f3a0-0000-7000-8000-000000000882"

#: The one instant every stored row is written at, so a rerun cannot change a stored value.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)

#: The runtime module this card adds, read for its purity assertions.
EVIDENCE_MODULE_PATH: Final[Path] = (
    Path(__file__).resolve().parents[2] / "roleward" / "engine" / "runtime" / "evidence.py"
)

#: Calls a pure projection may not make: no clock, randomness, identity minting or output.
FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {"now", "utcnow", "today", "uuid1", "uuid4", "random", "monotonic", "print"}
)

#: Imports the engine layer may not make: no network client, no adapter, no transport.
FORBIDDEN_IMPORT_ROOTS: Final[frozenset[str]] = frozenset(
    {"socket", "httpx", "requests", "urllib", "subprocess", "random", "uuid", "roleward.adapters"}
)


@dataclass(frozen=True, slots=True)
class Scenario:
    """The synthetic records one projection test folds.

    Attributes:
        objectives: The four objectives the seed stored, in identifier order.
        rubric: The frozen rubric every evaluation in these tests is judged against.
    """

    objectives: tuple[LearningObjective, ...]
    rubric: Rubric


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
def second_scope() -> Scope:
    """Return a second journey of the same owner, which holds no record.

    Returns:
        The scope a projection of an empty journey is read and written under.
    """
    return Scope(owner_id=OWNER, journey_id=SECOND_JOURNEY)


@pytest.fixture()
def other_scope() -> Scope:
    """Return another owner's journey scope, used to prove no read is an existence oracle.

    Returns:
        A scope no seeded record is visible in.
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
def projections(engine: Engine) -> SkillProjectionStore:
    """Build the projection adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The I4.03 adapter, typed as the runtime's port: binding it to `SkillProjectionStore` is the
        structural proof that the SQLite adapter implements the protocol X.10 mounts.
    """
    store: SkillProjectionStore = SqliteProjectionStore(engine)
    return store


@pytest.fixture()
def scenario(engine: Engine, records: SqliteRecordStore, scope: Scope) -> Scenario:
    """Seed the two owners, three journeys and the four objectives the tests project.

    Args:
        engine: This test's engine, used for the literal owner and journey rows.
        records: The scoped record store the objectives are committed through.
        scope: The journey the objectives belong to.

    Returns:
        The seeded objectives and the frozen rubric every evaluation is judged against.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(
                insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIME.isoformat())
            )
        for journey_id, owner_id, status, title in (
            (JOURNEY, OWNER, "active", "Synthetic I4 evidence journey"),
            (SECOND_JOURNEY, OWNER, "archived", "Synthetic I4 evidence archived journey"),
            (OTHER_JOURNEY, OTHER_OWNER, "active", "Synthetic I4 evidence other journey"),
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
    objectives = (
        _objective(OBJECTIVE_KEY, SKILL_IDEMPOTENCY),
        _objective(OBJECTIVE_REPLAY, SKILL_IDEMPOTENCY),
        _objective(OBJECTIVE_HTTP, SKILL_HTTP),
        _objective(OBJECTIVE_CONCEPT, CONCEPT_ID),
    )
    for objective in objectives:
        records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    return Scenario(objectives=objectives, rubric=_rubric())


def _objective(objective_id: ObjectiveId, target_id: str) -> LearningObjective:
    """Build one reviewed objective at version 1.

    Args:
        objective_id: Canonical `objective:` identifier.
        target_id: Canonical skill or concept the outcome is about.

    Returns:
        The objective whose criteria describe writing about a durable idempotency key.
    """
    return LearningObjective(
        id=objective_id,
        target_id=target_id,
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


def _rubric() -> Rubric:
    """Build the frozen rubric every evaluation in this file is judged against.

    Returns:
        A five-criterion rubric: four required criteria, the first of them critical, plus one
        optional clarity criterion that never decides the aggregate.
    """
    return Rubric(
        id=RUBRIC_ID,
        activity_id=ACTIVITY_ID,
        version=RUBRIC_VERSION,
        criteria=tuple(
            RubricCriterion(
                id=identifier,
                statement=f"Criterion {identifier} is stated for the reviewer.",
                observable_evidence=f"The answer shows {identifier} in its own words.",
                required=identifier not in OPTIONAL_CRITERIA,
                critical=identifier in CRITICAL_CRITERIA,
            )
            for identifier in CRITERIA
        ),
    )


def _attempt(
    *,
    attempt_id: AttemptId = ATTEMPT_ONE,
    number: int = 1,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    response: str = WRITTEN_ANSWER,
) -> Attempt:
    """Build one immutable attempt against the frozen lesson and rubric versions.

    Args:
        attempt_id: `attempt:<uuid7>` identifier of the submission.
        number: One-based ordinal of the attempt within its activity.
        assistance: Assistance the learner recorded, which decides independence.
        response: The submitted text; its shape decides the derived evidence method.

    Returns:
        The attempt, submitted at the fixed instant.
    """
    return Attempt(
        id=attempt_id,
        activity_id=ACTIVITY_ID,
        session_id=None,
        lesson_version=1,
        rubric_id=RUBRIC_ID,
        rubric_version=RUBRIC_VERSION,
        attempt_number=number,
        response=response,
        assistance=assistance,
        submitted_at=FIXED_TIME,
    )


def _outcomes(aggregate: RubricOutcome) -> dict[RubricCriterionId, RubricOutcome]:
    """Build one criterion-result assignment that the published rule aggregates to a verdict.

    Args:
        aggregate: Verdict the evaluation should carry.

    Returns:
        One outcome per criterion. The assignment is deliberately explicit rather than computed:
        each row of the truth table names the criterion results a human-reviewed answer would
        produce, and `aggregate_criterion_results` is then asked to confirm the verdict.

    Raises:
        AssertionError: If the assignment does not aggregate to the requested verdict, which would
            make the fixture a lie rather than a test.
    """
    assignments: Mapping[RubricOutcome, Mapping[RubricCriterionId, RubricOutcome]] = {
        RubricOutcome.MET: {
            CRITERION_DURABLE: RubricOutcome.MET,
            CRITERION_COORDINATION: RubricOutcome.MET,
            CRITERION_STORED: RubricOutcome.MET,
            CRITERION_CONFLICT: RubricOutcome.MET,
            CRITERION_CLARITY: RubricOutcome.MET,
        },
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
        RubricOutcome.INSUFFICIENT_EVIDENCE: {
            CRITERION_DURABLE: RubricOutcome.INSUFFICIENT_EVIDENCE,
            CRITERION_COORDINATION: RubricOutcome.INSUFFICIENT_EVIDENCE,
            CRITERION_STORED: RubricOutcome.INSUFFICIENT_EVIDENCE,
            CRITERION_CONFLICT: RubricOutcome.INSUFFICIENT_EVIDENCE,
            CRITERION_CLARITY: RubricOutcome.INSUFFICIENT_EVIDENCE,
        },
    }
    return dict(assignments[aggregate])


def _evaluation(
    attempt: Attempt,
    rubric: Rubric,
    aggregate: RubricOutcome,
    *,
    evaluation_id: str = EVALUATION_ONE,
    evaluated_at: datetime = FIXED_TIME,
) -> Evaluation:
    """Build one committed evaluation whose aggregate is the published rule's own verdict.

    Args:
        attempt: The immutable attempt judged.
        rubric: The frozen rubric the attempt named.
        aggregate: Verdict the evaluation should carry.
        evaluation_id: `evaluation:<uuid7>` identifier of the judgement.
        evaluated_at: Instant the judgement was made; it becomes the evidence record's
            `observed_at`, so successive judgements of a retried activity differ here.

    Returns:
        The evaluation, with one result per criterion pointing at the whole stored answer.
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
    published = aggregate_criterion_results(rubric, results)
    assert published is aggregate, "the fixture outcomes must aggregate to the requested verdict"
    return Evaluation(
        id=evaluation_id,
        attempt_id=attempt.id,
        activity_id=attempt.activity_id,
        rubric_id=rubric.id,
        rubric_version=rubric.version,
        criterion_results=results,
        aggregate=published,
        observation_ids=(),
        feedback="The answer names the shared key and the outcome a duplicate request replays.",
        provenance=EvaluatorProvenance(
            prompt_version="assessor/v1",
            model="scripted-assessor",
            run_id=RUN_ID,
        ),
        evaluated_at=evaluated_at,
    )


def _commit(records: SqliteRecordStore, scope: Scope, *payloads: Attempt | Evaluation) -> None:
    """Commit attempts and evaluations as authoritative records.

    Args:
        records: The scoped record store.
        scope: Journey-scoped authorisation the rows belong to.
        payloads: The attempt and evaluation records to store, in order.

    Returns:
        None. Each record is written as its own version 1.
    """
    for payload in payloads:
        records.put(scope, payload.id, payload, created_at=FIXED_TIME, expected_version=None)


def _evidence(
    *,
    evidence_id: EvidenceId,
    objective_id: ObjectiveId | None = OBJECTIVE_KEY,
    skill_id: str = SKILL_IDEMPOTENCY,
    scope: str = SCOPE_APPLY,
    method: EvidenceMethod = EvidenceMethod.WRITTEN_EXPLANATION,
    assistance: AssistanceLevel = AssistanceLevel.UNASSISTED,
    direction: EvidenceClaimDirection = EvidenceClaimDirection.SUPPORTS,
    attempt_id: AttemptId | None = None,
    observed_at: datetime = FIXED_TIME,
) -> Evidence:
    """Build one stored evidence record without going through the minting path.

    Args:
        evidence_id: `evidence:<uuid7>` identifier of the record.
        objective_id: Objective the record is attributed to, or `None` for skill-level evidence.
        skill_id: Canonical skill the record is about.
        scope: Stated scope of the claim.
        method: How the evidence was obtained.
        assistance: Assistance the learner had while producing it.
        direction: Whether it argues for or against the claim.
        attempt_id: Attempt the record came from, or `None` for a record resting on a synthetic
            source. A record that names an attempt also names the rubric version it was judged
            against, because the contract requires both.
        observed_at: Instant the record claims it observed the answer at.

    Returns:
        Evidence resting on a synthetic source or, when it names an attempt, on that attempt; the
        goldens that describe an evaluation are minted through `mint_evaluation_evidence` instead.
    """
    return Evidence(
        id=evidence_id,
        skill_id=skill_id,
        objective_id=objective_id,
        scope=scope,
        method=method,
        claim_direction=direction,
        assistance_level=assistance,
        source_ids=(SOURCE_ID,),
        attempt_id=attempt_id,
        rubric_version=None if attempt_id is None else RUBRIC_VERSION,
        observed_at=observed_at,
    )


def _observation(
    *,
    observation_id: ObservationId,
    kind: ObservationKind = ObservationKind.POSSIBLE_MISCONCEPTION,
    status: ObservationStatus = ObservationStatus.SUSPECTED,
    skill_id: str | None = SKILL_IDEMPOTENCY,
    confirmed_by: EvidenceId | None = None,
) -> Observation:
    """Build one stored observation about the projected skill.

    Args:
        observation_id: `observation:<uuid7>` identifier of the record.
        kind: What kind of memory the observation is.
        status: Its lifecycle state.
        skill_id: Canonical skill it is about, or `None` for a concept-only note.
        confirmed_by: Evidence record that confirms it, required exactly for a confirmed status
            (IDD §5.3 keeps a single answer suspected).

    Returns:
        The observation, resting on the synthetic attempt so it needs no accepted evidence unless it
        claims confirmation.
    """
    return Observation(
        id=observation_id,
        kind=kind,
        statement="The answer treats the request key as process-local state.",
        concept_id=CONCEPT_ID,
        skill_id=skill_id,
        status=status,
        evidence_ids=() if confirmed_by is None else (confirmed_by,),
        attempt_ids=(ATTEMPT_THREE,),
        applicability="lesson 1, exercise 2",
        superseded_by=None,
    )


def _accepted(evidence: Evidence, aggregate: RubricOutcome | None = None) -> AcceptedEvidence:
    """Pair one stored record with the aggregate a judgement published.

    Args:
        evidence: The evidence record.
        aggregate: Aggregate of the evaluation that minted it, or `None` for non-judged evidence.

    Returns:
        The fold input.
    """
    return AcceptedEvidence(evidence=evidence, aggregate=aggregate)


def _records(
    *,
    watermark: int = EMPTY_WATERMARK,
    evidence: Sequence[AcceptedEvidence] = (),
    observations: Sequence[Observation] = (),
) -> ProjectionRecords:
    """Build the fold input one projection is computed from.

    Args:
        watermark: Journal head the records are claimed to have been read at.
        evidence: Accepted evidence records.
        observations: Observations about the same skill.

    Returns:
        The fold input.
    """
    return ProjectionRecords(
        watermark=watermark,
        evidence=tuple(evidence),
        observations=tuple(observations),
    )


def _projection(
    records: ProjectionRecords,
    *,
    required: Sequence[ObjectiveId] = (OBJECTIVE_KEY,),
    skill_id: str = SKILL_IDEMPOTENCY,
    scope: str = SCOPE_APPLY,
) -> SkillStateProjection:
    """Fold one projection from hand-built records.

    Args:
        records: The fold input.
        required: Required objectives at this scope.
        skill_id: Canonical skill the projection reports.
        scope: Stated scope of the claim.

    Returns:
        The projection the records imply.
    """
    return build_skill_state(
        skill_id=skill_id,
        projection_scope=scope,
        required_objective_ids=required,
        records=records,
    )


def _counting_factory(prefix: str, start: int = 1) -> tuple[list[str], Callable[[], str]]:
    """Build an identifier factory that records every call.

    Args:
        prefix: D-04 prefix the minted value carries.
        start: Number of the first identifier, so a test's values are fixed.

    Returns:
        The list the factory appends to and the factory itself, so a test can prove an accepted
        path minted an identifier and a refused or replayed one minted none.
    """
    minted: list[str] = []

    def mint() -> str:
        """Mint the next fixed identifier.

        Returns:
            The next `<prefix>:0190f3a0-...-<n>` value.
        """
        minted.append(f"{prefix}:0190f3a0-5000-7000-8000-{start + len(minted):012d}")
        return minted[-1]

    return minted, mint


def _append_attempt_event(engine: Engine, scope: Scope, attempt: Attempt, *, event_id: str) -> int:
    """Append one submitted-attempt journal event in its own commit, advancing the watermark.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation the event belongs to.
        attempt: Attempt the event records.
        event_id: D-04 `event:` identifier the append claims.

    Returns:
        The `event_seq` SQLite assigned, which becomes the scope's journal head.
    """
    event = NewEvent(
        event_id=event_id,
        event_type=JourneyMilestone.ATTEMPT_SUBMITTED,
        aggregate_type="attempt",
        aggregate_id=attempt.id,
        payload={"activity_id": attempt.activity_id},
        aggregate_version=1,
    )
    with write_transaction(engine) as connection:
        stored = append(connection, scope, event, occurred_at=FIXED_TIME)
    return stored.event_seq


def _append_lesson_event(engine: Engine, scope: Scope, *, event_id: str) -> int:
    """Append one materialised-lesson journal event in its own commit.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation the event belongs to.
        event_id: D-04 `event:` identifier the append claims.

    Returns:
        The `event_seq` SQLite assigned, which advances the scope's journal head.
    """
    event = NewEvent(
        event_id=event_id,
        event_type=JourneyMilestone.LESSON_MATERIALISED,
        aggregate_type="activity",
        aggregate_id=ACTIVITY_ID,
        payload={"activity_id": ACTIVITY_ID},
        aggregate_version=1,
    )
    with write_transaction(engine) as connection:
        return append(connection, scope, event, occurred_at=FIXED_TIME).event_seq


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The number of rows the table holds.
    """
    with engine.connect() as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _stored_evidence(engine: Engine, scope: Scope) -> tuple[Evidence, ...]:
    """Read the evidence records of one scope.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation.

    Returns:
        The stored evidence payloads in identifier order.
    """
    store = SqliteRecordStore(engine)
    return tuple(
        record.payload
        for record in store.list(scope, RecordType.EVIDENCE)
        if isinstance(record.payload, Evidence)
    )


def _records_of(engine: Engine, record_type: RecordType) -> int:
    """Count the stored rows of one record type, whoever they belong to.

    Args:
        engine: This test's engine.
        record_type: Registered record type to count.

    Returns:
        The number of stored current rows of that type.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(func.count())
            .select_from(RECORDS)
            .where(RECORDS.c.record_type == record_type.value)
        ).scalar_one()
    return int(rows)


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
        for key, item in cast(Mapping[object, object], value).items():
            found.extend(_payload_numbers(item, path=f"{path}.{key}" if path else str(key)))
    elif isinstance(value, Sequence) and not isinstance(value, str):
        for index, item in enumerate(cast(Sequence[object], value)):
            found.extend(_payload_numbers(item, path=f"{path}[{index}]"))
    elif isinstance(value, int | float) and not isinstance(value, bool):
        found.append((path, value))
    return found


def _find(scenario: Scenario, objective_id: ObjectiveId) -> LearningObjective:
    """Return the seeded objective with one identifier.

    Args:
        scenario: The seeded records.
        objective_id: Objective to find.

    Returns:
        The objective record the seed stored.

    Raises:
        LookupError: If the seed holds no such objective, which would be a harness defect rather
            than a behaviour under test.
    """
    for objective in scenario.objectives:
        if objective.id == objective_id:
            return objective
    raise LookupError(f"the seed holds no objective {objective_id}")


# ---------------------------------------------------------------------------------------------
# One evidence record per accepted evaluation, with its whole provenance.
# ---------------------------------------------------------------------------------------------


def test_accepted_evaluation_mints_one_scoped_evidence_record(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
) -> None:
    """A met, independent evaluation mints one record carrying method, assistance and provenance."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    minted, factory = _counting_factory("evidence")

    evidence = mint_evaluation_evidence(
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
    )

    assert len(evidence) == 1
    record = evidence[0]
    assert minted == [record.id]
    assert record.skill_id == SKILL_IDEMPOTENCY
    assert record.objective_id == OBJECTIVE_KEY
    assert record.scope == SCOPE_APPLY
    assert record.method is EvidenceMethod.WRITTEN_EXPLANATION
    assert record.assistance_level is AssistanceLevel.UNASSISTED
    assert record.claim_direction is EvidenceClaimDirection.SUPPORTS
    assert record.attempt_id == attempt.id
    assert record.rubric_version == RUBRIC_VERSION
    assert record.observed_at == evaluation.evaluated_at

    # The record is authoritative state: it persists through the one record path and reads back.
    records.put(scope, record.id, record, created_at=FIXED_TIME, expected_version=None)
    assert _stored_evidence(engine, scope) == (record,)


def test_undecided_evaluation_mints_nothing_and_consumes_no_identifier(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
) -> None:
    """An `insufficient_evidence` judgement decided nothing, so it mints no record at all."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.INSUFFICIENT_EVIDENCE)
    _commit(records, scope, attempt, evaluation)
    minted, factory = _counting_factory("evidence")

    evidence = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
        recorded_at=FIXED_TIME,
    )

    assert evaluation_claim_direction(evaluation) is None
    assert evidence == ()
    assert minted == []
    assert _records_of(engine, RecordType.EVIDENCE) == 0


def test_failed_evaluation_mints_contradicting_evidence(
    scenario: Scenario,
    records: SqliteRecordStore,
    scope: Scope,
) -> None:
    """A `not_met` judgement is accepted evidence that argues against the claim, not a silence."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.NOT_MET)
    _commit(records, scope, attempt, evaluation)

    evidence = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
        recorded_at=FIXED_TIME,
    )

    assert evaluation_claim_direction(evaluation) is EvidenceClaimDirection.CONTRADICTS
    assert len(evidence) == 1
    assert evidence[0].claim_direction is EvidenceClaimDirection.CONTRADICTS


def test_an_evaluation_of_another_attempt_mints_nothing(
    scenario: Scenario,
    records: SqliteRecordStore,
    scope: Scope,
) -> None:
    """An evaluation that judged different text is refused before any record is minted."""
    judged = _attempt()
    other = _attempt(attempt_id=ATTEMPT_TWO, number=2)
    evaluation = _evaluation(judged, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, judged, evaluation)
    minted, factory = _counting_factory("evidence")

    with pytest.raises(InvalidDocumentFailure) as raised:
        record_evaluation_evidence(
            records=records,
            scope=scope,
            evaluation=evaluation,
            attempt=other,
            objectives=(_find(scenario, OBJECTIVE_KEY),),
            projection_scope=SCOPE_APPLY,
            new_evidence_id=factory,
            recorded_at=FIXED_TIME,
        )

    assert raised.value.details.get("field") == "attempt_id"
    assert minted == []


def test_each_objective_mints_its_own_record_at_that_objective_skill(
    scenario: Scenario,
    records: SqliteRecordStore,
    scope: Scope,
) -> None:
    """One record per objective names that objective and its target skill, in identifier order."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)

    evidence = mint_evaluation_evidence(
        evaluation=evaluation,
        attempt=attempt,
        objectives=(
            _find(scenario, OBJECTIVE_HTTP),
            _find(scenario, OBJECTIVE_REPLAY),
            _find(scenario, OBJECTIVE_KEY),
        ),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
    )

    assert [(record.objective_id, record.skill_id) for record in evidence] == [
        (OBJECTIVE_KEY, SKILL_IDEMPOTENCY),
        (OBJECTIVE_REPLAY, SKILL_IDEMPOTENCY),
        (OBJECTIVE_HTTP, SKILL_HTTP),
    ]
    assert len({record.id for record in evidence}) == len(evidence)


def test_a_concept_targeted_objective_cannot_back_skill_evidence(
    scenario: Scenario, records: SqliteRecordStore, scope: Scope
) -> None:
    """An objective about a concept is refused rather than recorded as skill evidence."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)

    with pytest.raises(InvalidDocumentFailure) as raised:
        mint_evidence(
            evaluation=evaluation,
            attempt=attempt,
            objective=_find(scenario, OBJECTIVE_CONCEPT),
            projection_scope=SCOPE_APPLY,
            evidence_id=EVIDENCE_ONE,
        )

    assert raised.value.details.get("field") == "target_id"


def test_minting_requires_at_least_one_distinct_objective(
    scenario: Scenario,
) -> None:
    """An evaluation of no objective, or of one objective twice, is a caller defect."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    objective = _find(scenario, OBJECTIVE_KEY)

    with pytest.raises(ValueError):
        mint_evaluation_evidence(
            evaluation=evaluation,
            attempt=attempt,
            objectives=(),
            projection_scope=SCOPE_APPLY,
            new_evidence_id=_counting_factory("evidence")[1],
        )
    with pytest.raises(ValueError):
        mint_evaluation_evidence(
            evaluation=evaluation,
            attempt=attempt,
            objectives=(objective, objective),
            projection_scope=SCOPE_APPLY,
            new_evidence_id=_counting_factory("evidence")[1],
        )


def test_an_assisted_attempt_records_assistance_that_cannot_demonstrate(
    scenario: Scenario, records: SqliteRecordStore, scope: Scope
) -> None:
    """An assisted success keeps its assistance, and the contract's gate refuses demonstration."""
    attempt = _attempt(assistance=AssistanceLevel.DIRECT_SOLUTION)
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)

    evidence = mint_evaluation_evidence(
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
    )

    assert [record.assistance_level for record in evidence] == [AssistanceLevel.DIRECT_SOLUTION]
    assert [record.demonstration_tier for record in evidence] == [DemonstrationTier.INDEPENDENT]
    assert not any(can_support_demonstration(record) for record in evidence)


def _minted(
    scenario: Scenario,
    records: SqliteRecordStore,
    scope: Scope,
    attempt: Attempt,
    aggregate: RubricOutcome,
) -> Evidence:
    """Commit one attempt and its judgement, then mint the single record I4.03 mints for it.

    Args:
        scenario: The synthetic objectives and frozen rubric this file judges against.
        records: The scoped record store both authoritative rows are written through.
        scope: Journey-scoped authorisation the records belong to.
        attempt: The immutable attempt the learner submitted.
        aggregate: Verdict the published rule must confirm for the judgement.

    Returns:
        The one evidence record the accepted evaluation minted for the apply objective.
    """
    evaluation = _evaluation(attempt, scenario.rubric, aggregate)
    _commit(records, scope, attempt, evaluation)
    (record,) = mint_evaluation_evidence(
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
    )
    return record


def test_a_hints_assisted_pass_mints_the_assisted_validated_tier(
    scenario: Scenario, records: SqliteRecordStore, scope: Scope
) -> None:
    """ADR-017 decision 3 is reachable: a hinted attempt that met every criterion demonstrates."""
    attempt = _attempt(assistance=AssistanceLevel.HINTS)

    record = _minted(scenario, records, scope, attempt, RubricOutcome.MET)

    assert record.assistance_level is AssistanceLevel.HINTS
    assert record.method is EvidenceMethod.WRITTEN_EXPLANATION
    assert record.claim_direction is EvidenceClaimDirection.SUPPORTS
    assert record.demonstration_tier is DemonstrationTier.ASSISTED_VALIDATED
    assert can_support_demonstration(record)
    # The tier labels the claim and never widens it, so the record keeps the assessor's scope.
    assert record.scope == SCOPE_APPLY


def test_a_hints_assisted_partial_result_keeps_the_independent_default(
    scenario: Scenario, records: SqliteRecordStore, scope: Scope
) -> None:
    """A hinted attempt whose required criteria were not all met demonstrates nothing."""
    attempt = _attempt(assistance=AssistanceLevel.HINTS)

    record = _minted(scenario, records, scope, attempt, RubricOutcome.PARTIALLY_MET)

    assert record.demonstration_tier is DemonstrationTier.INDEPENDENT
    assert not can_support_demonstration(record)


def test_an_unassisted_pass_keeps_the_independent_default(
    scenario: Scenario, records: SqliteRecordStore, scope: Scope
) -> None:
    """The unassisted pass is the stronger claim and earns the default tier, not the label."""
    attempt = _attempt()

    record = _minted(scenario, records, scope, attempt, RubricOutcome.MET)

    assert record.assistance_level is AssistanceLevel.UNASSISTED
    assert record.demonstration_tier is DemonstrationTier.INDEPENDENT
    assert can_support_demonstration(record)


@pytest.mark.parametrize("assistance", list(AssistanceLevel))
@pytest.mark.parametrize("aggregate", MINTING_AGGREGATES)
@pytest.mark.parametrize("response", [WRITTEN_ANSWER, CODE_ANSWER, LINK_ANSWER])
def test_the_minted_tier_is_never_one_the_contract_refuses(
    scenario: Scenario,
    records: SqliteRecordStore,
    scope: Scope,
    assistance: AssistanceLevel,
    aggregate: RubricOutcome,
    response: str,
) -> None:
    """The runtime never constructs an illegal tier combination, across every input it can see.

    The contract validator rejects `assisted_validated` beside a direct solution, an unrecorded
    level, a contradicting direction or an unjudgeable method, so this walks every assistance level,
    every aggregate that mints a record and every response shape the method derivation
    distinguishes. The label appears exactly when the attempt was hinted, the aggregate was `met`
    and the derived method is one a rubric can judge; every other combination keeps the default.
    Re-validating the minted payload proves the record the runtime wrote is one the contract admits,
    rather than assuming minting could not have produced anything else.
    """
    attempt = _attempt(assistance=assistance, response=response)
    evaluation = _evaluation(attempt, scenario.rubric, aggregate)
    direction = evaluation_claim_direction(evaluation)
    assert direction is not None, "an aggregate that mints a record always publishes a direction"

    record = _minted(scenario, records, scope, attempt, aggregate)

    expected = (
        DemonstrationTier.ASSISTED_VALIDATED
        if assistance is AssistanceLevel.HINTS
        and aggregate is RubricOutcome.MET
        and record.method in DEMONSTRATION_METHODS
        else DemonstrationTier.INDEPENDENT
    )
    assert record.demonstration_tier is expected
    assert Evidence.model_validate(record.model_dump()) == record
    assert (
        demonstration_tier_for(evaluation, attempt, method=record.method, direction=direction)
        is record.demonstration_tier
    )


def test_pasted_code_and_artefact_links_keep_their_derived_method(
    scenario: Scenario, records: SqliteRecordStore, scope: Scope
) -> None:
    """The method is I4.01's derivation from the stored text, never a claim of execution."""
    code_attempt = _attempt(response=CODE_ANSWER)
    code_evaluation = _evaluation(code_attempt, scenario.rubric, RubricOutcome.MET)
    link_attempt = _attempt(attempt_id=ATTEMPT_TWO, number=2, response=LINK_ANSWER)
    link_evaluation = _evaluation(
        link_attempt, scenario.rubric, RubricOutcome.MET, evaluation_id=EVALUATION_TWO
    )
    _commit(records, scope, code_attempt, code_evaluation, link_attempt, link_evaluation)

    code_evidence = mint_evaluation_evidence(
        evaluation=code_evaluation,
        attempt=code_attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
    )
    link_evidence = mint_evaluation_evidence(
        evaluation=link_evaluation,
        attempt=link_attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
    )

    assert [record.method for record in code_evidence] == [EvidenceMethod.PASTED_CODE]
    assert [record.method for record in link_evidence] == [EvidenceMethod.EXTERNAL_ARTEFACT_LINK]


def test_observations_are_always_minted_suspected(
    scenario: Scenario, engine: Engine, records: SqliteRecordStore, scope: Scope
) -> None:
    """A single answer leaves a suspected note linked to its attempt; it cannot confirm one."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    proposals = (
        ObservationProposal(
            kind=ObservationKind.POSSIBLE_MISCONCEPTION,
            statement="The answer treats the request key as process-local state.",
            concept_id=CONCEPT_ID,
            skill_id=SKILL_IDEMPOTENCY,
            applicability="lesson 1, exercise 2",
        ),
        ObservationProposal(
            kind=ObservationKind.LEARNING_PREFERENCE,
            statement="The learner prefers a worked example before an exercise.",
            applicability="session 1",
        ),
    )
    minted, factory = _counting_factory("observation")

    observations = mint_observations(
        evaluation=evaluation,
        attempt=attempt,
        proposals=proposals,
        evidence_ids=(EVIDENCE_ONE,),
        applicability="lesson 1, exercise 2",
        new_observation_id=factory,
    )

    assert [record.id for record in observations] == minted
    assert len(observations) == len(proposals)
    for record in observations:
        assert record.status is ObservationStatus.SUSPECTED
        assert record.evidence_ids == (EVIDENCE_ONE,)
        assert record.attempt_ids == (attempt.id,)
        assert record.superseded_by is None
        assert record.applicability == "lesson 1, exercise 2"
    records.put(
        scope, observations[0].id, observations[0], created_at=FIXED_TIME, expected_version=None
    )
    assert _records_of(engine, RecordType.OBSERVATION) == 1
    with pytest.raises(ValueError):
        mint_observations(
            evaluation=evaluation,
            attempt=attempt,
            proposals=proposals,
            evidence_ids=(EVIDENCE_ONE, EVIDENCE_ONE),
            applicability="lesson 1, exercise 2",
            new_observation_id=factory,
        )


# ---------------------------------------------------------------------------------------------
# Replay: an accepted evaluation mints its evidence once.
# ---------------------------------------------------------------------------------------------


def test_replaying_an_accepted_evaluation_writes_no_second_evidence_record(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
) -> None:
    """A retry of one accepted judgement returns the records its attempt already minted."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    first_minted, first_factory = _counting_factory("evidence")
    replay_minted, replay_factory = _counting_factory("evidence", start=91)

    first = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY), _find(scenario, OBJECTIVE_REPLAY)),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=first_factory,
        recorded_at=FIXED_TIME,
    )
    replay = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY), _find(scenario, OBJECTIVE_REPLAY)),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=replay_factory,
        recorded_at=FIXED_TIME,
    )

    assert len(first) == 2
    assert replay == first
    assert [record.id for record in replay] == first_minted
    assert replay_minted == []
    assert _records_of(engine, RecordType.EVIDENCE) == 2


# ---------------------------------------------------------------------------------------------
# The projection truth table, one case per row.
# ---------------------------------------------------------------------------------------------


def test_truth_table_not_assessed_without_accepted_evidence() -> None:
    """Nothing accepted, nothing claimed: the state is `not_assessed` and names every objective."""
    projection = _projection(_records(), required=(OBJECTIVE_KEY, OBJECTIVE_REPLAY))

    assert projection.state is SkillState.NOT_ASSESSED
    assert projection.demonstrated_objective_ids == ()
    assert projection.missing_objective_ids == (OBJECTIVE_KEY, OBJECTIVE_REPLAY)
    assert projection.evidence_ids == ()
    assert projection.conflict_evidence_ids == ()
    assert projection.conflict_observation_ids == ()
    assert projection.watermark == EMPTY_WATERMARK
    assert projection.policy_version == EVIDENCE_POLICY_VERSION
    assert projection.reported_state is ProjectionState.UNKNOWN


def test_truth_table_familiar_from_documented_exposure_only() -> None:
    """A CV claim, a completion and an unassessed link are exposure: `familiar`, never master."""
    projection = _projection(
        _records(
            watermark=3,
            evidence=(
                _accepted(
                    _evidence(evidence_id=EVIDENCE_ONE, method=EvidenceMethod.CV_LINKEDIN_EXPORT)
                ),
                _accepted(
                    _evidence(
                        evidence_id=EVIDENCE_TWO,
                        method=EvidenceMethod.READING_OR_LESSON_COMPLETION,
                    )
                ),
                _accepted(
                    _evidence(
                        evidence_id=EVIDENCE_THREE, method=EvidenceMethod.EXTERNAL_ARTEFACT_LINK
                    ),
                    RubricOutcome.MET,
                ),
            ),
        )
    )

    assert projection.state is SkillState.FAMILIAR
    assert projection.demonstrated_objective_ids == ()
    assert projection.missing_objective_ids == (OBJECTIVE_KEY,)
    assert projection.evidence_ids == (EVIDENCE_ONE, EVIDENCE_TWO, EVIDENCE_THREE)


def test_truth_table_practising_from_assisted_success() -> None:
    """An assisted answer that met every required criterion is practice, never demonstration."""
    projection = _projection(
        _records(
            evidence=(
                _accepted(
                    _evidence(evidence_id=EVIDENCE_ONE, assistance=AssistanceLevel.HINTS),
                    RubricOutcome.MET,
                ),
            )
        )
    )

    assert projection.state is SkillState.PRACTISING
    assert projection.demonstrated_objective_ids == ()
    assert projection.missing_objective_ids == (OBJECTIVE_KEY,)
    assert projection.evidence_ids == (EVIDENCE_ONE,)


def test_truth_table_practising_from_a_partial_result() -> None:
    """An independent but partial result is assessed practice without a demonstration."""
    projection = _projection(
        _records(
            evidence=(_accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.PARTIALLY_MET),)
        )
    )

    assert projection.state is SkillState.PRACTISING
    assert projection.missing_objective_ids == (OBJECTIVE_KEY,)


def test_truth_table_practising_from_a_failed_attempt_alone() -> None:
    """A failed attempt is assessed practice, never a global failure and never a demonstration."""
    projection = _projection(
        _records(
            evidence=(
                _accepted(
                    _evidence(
                        evidence_id=EVIDENCE_ONE,
                        direction=EvidenceClaimDirection.CONTRADICTS,
                    ),
                    RubricOutcome.NOT_MET,
                ),
            )
        )
    )

    assert projection.state is SkillState.PRACTISING
    assert projection.demonstrated_objective_ids == ()
    assert projection.missing_objective_ids == (OBJECTIVE_KEY,)
    assert projection.evidence_ids == (EVIDENCE_ONE,)
    assert projection.conflict_evidence_ids == ()
    assert projection.reported_state is ProjectionState.PRACTISING


def test_truth_table_demonstrated_when_every_required_objective_is_met() -> None:
    """Every required objective shown independently at the scope projects `demonstrated`."""
    projection = _projection(
        _records(
            watermark=7,
            evidence=(
                _accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET),
                _accepted(
                    _evidence(evidence_id=EVIDENCE_TWO, objective_id=OBJECTIVE_REPLAY),
                    RubricOutcome.MET,
                ),
            ),
        ),
        required=(OBJECTIVE_KEY, OBJECTIVE_REPLAY),
    )

    assert projection.state is SkillState.DEMONSTRATED
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY, OBJECTIVE_REPLAY)
    assert projection.missing_objective_ids == ()
    assert projection.evidence_ids == (EVIDENCE_ONE, EVIDENCE_TWO)
    assert projection.reported_state is ProjectionState.DEMONSTRATED


def test_truth_table_needs_review_when_an_evaluation_contradicts_a_demonstration() -> None:
    """Two judgements that materially disagree go to review; the support is kept, not outvoted."""
    projection = _projection(
        _records(
            evidence=(
                _accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET),
                _accepted(
                    _evidence(
                        evidence_id=EVIDENCE_TWO,
                        direction=EvidenceClaimDirection.CONTRADICTS,
                    ),
                    RubricOutcome.NOT_MET,
                ),
            )
        )
    )

    assert projection.state is SkillState.NEEDS_REVIEW
    assert projection.evidence_ids == (EVIDENCE_ONE,)
    assert projection.conflict_evidence_ids == (EVIDENCE_TWO,)
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY,)
    assert projection.missing_objective_ids == ()


def test_truth_table_needs_review_when_an_observation_contradicts_a_demonstration() -> None:
    """A live suspected misconception about a demonstrated skill is material disagreement."""
    projection = _projection(
        _records(
            evidence=(_accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET),),
            observations=(_observation(observation_id=OBSERVATION_ONE),),
        )
    )

    assert projection.state is SkillState.NEEDS_REVIEW
    assert projection.reported_state is ProjectionState.NEEDS_REVIEW
    assert projection.evidence_ids == (EVIDENCE_ONE,)
    assert projection.conflict_observation_ids == (OBSERVATION_ONE,)
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY,)


def test_a_resolved_observation_stops_conflicting() -> None:
    """A later adequate answer resolves review: the record stays, the contradiction ends."""
    projection = _projection(
        _records(
            evidence=(_accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET),),
            observations=(
                _observation(observation_id=OBSERVATION_ONE, status=ObservationStatus.RESOLVED),
            ),
        )
    )

    assert projection.state is SkillState.DEMONSTRATED
    assert projection.conflict_observation_ids == ()


def test_an_observation_alone_never_promotes_a_skill() -> None:
    """A confirmed misconception asserts no ability either; only assessment can promote."""
    projection = _projection(
        _records(
            observations=(
                _observation(
                    observation_id=OBSERVATION_ONE,
                    status=ObservationStatus.CONFIRMED,
                    confirmed_by=EVIDENCE_FOUR,
                ),
            )
        )
    )

    assert projection.state is SkillState.NOT_ASSESSED
    assert projection.evidence_ids == ()
    assert projection.conflict_observation_ids == ()


def test_a_partial_objective_set_names_the_missing_objective() -> None:
    """A demonstrated objective beside a missing one is practice, and the gap is named."""
    projection = _projection(
        _records(
            evidence=(
                _accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET),
                _accepted(
                    _evidence(
                        evidence_id=EVIDENCE_TWO,
                        objective_id=OBJECTIVE_REPLAY,
                        method=EvidenceMethod.READING_OR_LESSON_COMPLETION,
                    )
                ),
            )
        ),
        required=(OBJECTIVE_KEY, OBJECTIVE_REPLAY),
    )

    assert projection.state is SkillState.PRACTISING
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY,)
    assert projection.missing_objective_ids == (OBJECTIVE_REPLAY,)
    assert projection.evidence_ids == (EVIDENCE_ONE, EVIDENCE_TWO)


def test_the_fold_refuses_records_that_belong_to_another_claim() -> None:
    """Evidence about another skill, scope or unrequired objective would widen the claim."""
    with pytest.raises(ValueError):
        _projection(
            _records(
                evidence=(_accepted(_evidence(evidence_id=EVIDENCE_ONE, skill_id=SKILL_HTTP)),)
            )
        )
    with pytest.raises(ValueError):
        _projection(
            _records(
                evidence=(_accepted(_evidence(evidence_id=EVIDENCE_ONE, scope=SCOPE_RECOGNISE)),)
            )
        )
    with pytest.raises(ValueError):
        _projection(
            _records(
                evidence=(
                    _accepted(_evidence(evidence_id=EVIDENCE_ONE, objective_id=OBJECTIVE_HTTP)),
                )
            )
        )
    with pytest.raises(ValueError):
        _projection(
            _records(
                observations=(_observation(observation_id=OBSERVATION_ONE, skill_id=SKILL_HTTP),)
            )
        )
    with pytest.raises(ValueError):
        _projection(_records(), required=())


# ---------------------------------------------------------------------------------------------
# No averaging: the fold is a maximum over a published ladder, never a mean.
# ---------------------------------------------------------------------------------------------


def test_a_weaker_later_attempt_neither_lowers_nor_raises_a_demonstrated_state() -> None:
    """Adding practice after a demonstration leaves the state and its support unchanged."""
    strong = _accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET)
    weaker = _accepted(
        _evidence(evidence_id=EVIDENCE_TWO, assistance=AssistanceLevel.HINTS),
        RubricOutcome.MET,
    )
    partial = _accepted(
        _evidence(evidence_id=EVIDENCE_THREE, assistance=AssistanceLevel.DIRECT_SOLUTION),
        RubricOutcome.PARTIALLY_MET,
    )

    demonstrated = _projection(_records(evidence=(strong,)))
    with_weaker = _projection(_records(evidence=(strong, weaker)))
    with_both = _projection(_records(evidence=(strong, weaker, partial)))
    practice_only = _projection(_records(evidence=(weaker, partial)))
    reversed_order = _projection(_records(evidence=(partial, weaker, strong)))

    assert demonstrated.state is SkillState.DEMONSTRATED
    for projection in (with_weaker, with_both):
        assert projection.state is SkillState.DEMONSTRATED
        assert projection.demonstrated_objective_ids == demonstrated.demonstrated_objective_ids
        assert projection.evidence_ids == demonstrated.evidence_ids
        assert projection.missing_objective_ids == ()
    assert practice_only.state is SkillState.PRACTISING
    assert practice_only.demonstrated_objective_ids == ()
    assert reversed_order.content_hash == with_both.content_hash


def test_the_projection_payload_carries_no_score_or_average() -> None:
    """The state is a fold over a set: the payload's only numbers are its version and watermark."""
    projection = _projection(
        _records(
            watermark=4,
            evidence=(
                _accepted(_evidence(evidence_id=EVIDENCE_ONE), RubricOutcome.MET),
                _accepted(_evidence(evidence_id=EVIDENCE_TWO), RubricOutcome.PARTIALLY_MET),
                _accepted(_evidence(evidence_id=EVIDENCE_THREE), RubricOutcome.NOT_MET),
            ),
        )
    )
    state = projection.as_state()

    assert projection.state is SkillState.DEMONSTRATED
    assert {path for path, _ in _payload_numbers(state)} == {"schema_version", "watermark"}
    assert all(isinstance(value, int) for _, value in _payload_numbers(state))
    rendered = repr(state).lower()
    for forbidden in ("average", "score", "mean", "confidence", "percentage", "probability"):
        assert forbidden not in rendered


def test_the_method_ceiling_table_covers_every_evidence_method() -> None:
    """Every IDD §5.1 method states its ceiling, and only a judged method can reach practice."""
    assert set(METHOD_CEILINGS) == set(EvidenceMethod)
    for method in EvidenceMethod:
        expected = SkillState.PRACTISING if method in DEMONSTRATION_METHODS else SkillState.FAMILIAR
        assert METHOD_CEILINGS[method] is expected
    assert SUPPORT_LADDER == (
        SkillState.NOT_ASSESSED,
        SkillState.FAMILIAR,
        SkillState.PRACTISING,
        SkillState.DEMONSTRATED,
    )
    assert SkillState.NEEDS_REVIEW not in SUPPORT_LADDER


# ---------------------------------------------------------------------------------------------
# Persistence: watermark, rebuild equality, replay and scope.
# ---------------------------------------------------------------------------------------------


#: An instant after the fixed one, so a test can prove a write did or did not touch the row.
LATER_TIME: Final[datetime] = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)


def test_a_full_rebuild_equals_the_incremental_projection_at_the_same_watermark(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A rebuild from the records reproduces the stored payload, hash and watermark."""
    minted, factory = _counting_factory("evidence")
    required = (OBJECTIVE_KEY, OBJECTIVE_REPLAY)

    first_attempt = _attempt()
    first_evaluation = _evaluation(first_attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, first_attempt, first_evaluation)
    assert _append_attempt_event(engine, scope, first_attempt, event_id=EVENT_ONE) == 1
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=first_evaluation,
        attempt=first_attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
        recorded_at=FIXED_TIME,
    )
    partial = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=required,
        stored_at=FIXED_TIME,
    )

    second_attempt = _attempt(attempt_id=ATTEMPT_TWO, number=2)
    second_evaluation = _evaluation(
        second_attempt, scenario.rubric, RubricOutcome.MET, evaluation_id=EVALUATION_TWO
    )
    _commit(records, scope, second_attempt, second_evaluation)
    assert _append_attempt_event(engine, scope, second_attempt, event_id=EVENT_TWO) == 2
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=second_evaluation,
        attempt=second_attempt,
        objectives=(_find(scenario, OBJECTIVE_REPLAY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
        recorded_at=FIXED_TIME,
    )
    incremental = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=required,
        stored_at=LATER_TIME,
    )
    rebuilt = rebuild_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=required,
    )
    stored = projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)

    assert len(minted) == 2
    assert partial.written is True
    assert partial.stored.projection.state is SkillState.PRACTISING
    assert partial.stored.projection.watermark == 1
    assert partial.stored.projection.missing_objective_ids == (OBJECTIVE_REPLAY,)
    assert incremental.written is True
    assert incremental.stored.projection.state is SkillState.DEMONSTRATED
    assert incremental.stored.projection.watermark == 2
    assert rebuilt == incremental.stored.projection
    assert rebuilt.content_hash == incremental.stored.content_hash
    assert rebuilt.watermark == incremental.stored.projection.watermark == 2
    assert stored == incremental.stored
    with read_transaction(engine) as connection:
        kind = connection.execute(select(PROJECTIONS.c.kind)).scalar_one()
    assert kind == SKILL_STATE_PROJECTION_KIND

    # A rebuild after deleting the derived row produces the same rows from the records alone.
    with engine.begin() as connection:
        connection.execute(delete(PROJECTIONS))
    assert projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY) is None
    again = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=required,
        stored_at=LATER_TIME,
    )

    assert again.written is True
    assert again.stored.projection == rebuilt
    assert again.stored.content_hash == rebuilt.content_hash
    assert again.stored.projection.watermark == 2
    assert _row_count(engine, PROJECTIONS) == 1


def test_replaying_an_accepted_evaluation_writes_no_projection_version(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A retry mints no evidence and leaves the stored projection and its update instant alone."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    _, factory = _counting_factory("evidence")
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
        recorded_at=FIXED_TIME,
    )
    first = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )
    replay_minted, replay_factory = _counting_factory("evidence", start=41)

    replay_evidence = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=replay_factory,
        recorded_at=LATER_TIME,
    )
    replay = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=LATER_TIME,
    )

    assert first.written is True
    assert first.stored.updated_at == FIXED_TIME
    assert replay_evidence == _stored_evidence(engine, scope)
    assert replay_minted == []
    assert replay.written is False
    assert replay.stored == first.stored
    assert replay.stored.updated_at == FIXED_TIME
    assert _row_count(engine, PROJECTIONS) == 1


def test_the_watermark_is_the_journal_head_the_records_were_read_at(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
    second_scope: Scope,
) -> None:
    """The projection stamps the scope's event head, and an untouched journey reads zero."""
    assert projections.projection_records(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY).watermark == 0

    first = _attempt()
    second = _attempt(attempt_id=ATTEMPT_TWO, number=2)
    _append_attempt_event(engine, scope, first, event_id=EVENT_ONE)
    _append_attempt_event(engine, scope, second, event_id=EVENT_TWO)

    current = projections.projection_records(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)
    untouched = projections.projection_records(second_scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)

    assert current.watermark == 2
    assert current.evidence == ()
    assert current.observations == ()
    assert untouched.watermark == 0
    assert untouched.evidence == ()


def test_activity_and_lesson_completion_never_promote_a_skill(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A submitted attempt and a materialised lesson advance the journal, never a skill state."""
    attempt = _attempt()
    _commit(records, scope, attempt)
    assert _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE) == 1
    assert _append_lesson_event(engine, scope, event_id=EVENT_TWO) == 2

    projection = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )

    assert projection.written is True
    assert projection.stored.projection.state is SkillState.NOT_ASSESSED
    assert projection.stored.projection.watermark == 2
    assert projection.stored.projection.evidence_ids == ()
    assert projection.stored.projection.missing_objective_ids == (OBJECTIVE_KEY,)
    assert _records_of(engine, RecordType.EVIDENCE) == 0


def test_a_stored_misconception_sends_the_stored_projection_to_review(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A stored observation reaches the fold, and the stored row moves to review at that head."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    evidence = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
        recorded_at=FIXED_TIME,
    )
    demonstrated = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )
    observation = _observation(observation_id=OBSERVATION_ONE)
    records.put(scope, observation.id, observation, created_at=LATER_TIME, expected_version=None)

    reviewed = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=LATER_TIME,
    )
    rebuilt = rebuild_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
    )

    assert demonstrated.stored.projection.state is SkillState.DEMONSTRATED
    assert reviewed.written is True
    assert reviewed.stored.projection.state is SkillState.NEEDS_REVIEW
    assert reviewed.stored.projection.watermark == demonstrated.stored.projection.watermark == 1
    assert reviewed.stored.projection.conflict_observation_ids == (OBSERVATION_ONE,)
    assert reviewed.stored.projection.evidence_ids == tuple(record.id for record in evidence)
    assert rebuilt == reviewed.stored.projection
    assert projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY) == (reviewed.stored)


def test_a_fold_older_than_the_stored_projection_is_refused(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A derived row never moves back to an older journal head, and a refusal writes nothing."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    _append_attempt_event(
        engine, scope, _attempt(attempt_id=ATTEMPT_TWO, number=2), event_id=EVENT_TWO
    )
    _, factory = _counting_factory("evidence")
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
        recorded_at=FIXED_TIME,
    )
    stored = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )

    with pytest.raises(ConflictFailure) as raised:
        projections.store_projection(
            scope, _projection(_records(watermark=1)), stored_at=LATER_TIME
        )

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY) == stored.stored


def test_a_projection_never_folds_another_owners_or_journeys_evidence(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
    second_scope: Scope,
    other_scope: Scope,
) -> None:
    """One journey's evidence never reaches another journey, and a foreign read is just a miss."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
        recorded_at=FIXED_TIME,
    )
    stored = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )
    foreign_records = projections.projection_records(second_scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)

    assert stored.stored.projection.state is SkillState.DEMONSTRATED
    assert projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY) == stored.stored
    assert projections.stored_projection(second_scope, SKILL_IDEMPOTENCY, SCOPE_APPLY) is None
    assert projections.stored_projection(other_scope, SKILL_IDEMPOTENCY, SCOPE_APPLY) is None
    assert foreign_records.evidence == ()
    assert foreign_records.watermark == 0
    with pytest.raises(ValueError):
        projections.stored_projection(
            Scope(owner_id=OWNER, journey_id=None), SKILL_IDEMPOTENCY, SCOPE_APPLY
        )
    with pytest.raises(NotFoundFailure):
        project_skill_state(
            projections,
            Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY),
            skill_id=SKILL_IDEMPOTENCY,
            projection_scope=SCOPE_APPLY,
            required_objective_ids=(OBJECTIVE_KEY,),
            stored_at=FIXED_TIME,
        )


def test_evidence_at_another_scope_is_never_folded(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A record states a claim at its own scope, and another scope's projection does not see it."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_RECOGNISE,
        new_evidence_id=_counting_factory("evidence")[1],
        recorded_at=FIXED_TIME,
    )

    at_apply = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )
    at_recognise = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_RECOGNISE,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=LATER_TIME,
    )

    assert at_apply.stored.projection.state is SkillState.NOT_ASSESSED
    assert at_apply.stored.projection.evidence_ids == ()
    assert at_apply.stored.projection.watermark == 1
    assert at_recognise.stored.projection.state is SkillState.DEMONSTRATED
    assert at_recognise.stored.projection.scope == SCOPE_RECOGNISE
    assert _row_count(engine, PROJECTIONS) == 2


def test_a_projection_folds_only_its_own_skills_evidence(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """Two skills assessed by one activity keep separate projections and separate evidence."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY), _find(scenario, OBJECTIVE_HTTP)),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
        recorded_at=FIXED_TIME,
    )

    idempotency = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )
    http = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_HTTP,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_HTTP,),
        stored_at=LATER_TIME,
    )

    idempotency_evidence = _stored_evidence(engine, scope)
    assert idempotency.stored.projection.state is SkillState.DEMONSTRATED
    assert http.stored.projection.state is SkillState.DEMONSTRATED
    assert set(idempotency.stored.projection.evidence_ids) != set(
        http.stored.projection.evidence_ids
    )
    idempotency_ids = set(idempotency.stored.projection.evidence_ids)
    http_ids = set(http.stored.projection.evidence_ids)
    assert idempotency_ids | http_ids == {record.id for record in idempotency_evidence}
    assert _row_count(engine, PROJECTIONS) == 2


def test_a_stored_projection_is_verified_against_its_hash_and_watermark(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """A row changed outside the port is a document failure, never a served projection."""
    attempt = _attempt()
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    _commit(records, scope, attempt, evaluation)
    _append_attempt_event(engine, scope, attempt, event_id=EVENT_ONE)
    record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(_find(scenario, OBJECTIVE_KEY),),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=_counting_factory("evidence")[1],
        recorded_at=FIXED_TIME,
    )
    stored = project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=FIXED_TIME,
    )

    with engine.begin() as connection:
        connection.execute(update(PROJECTIONS).values(content_hash="0" * 64))
    with pytest.raises(InvalidDocumentFailure) as changed_hash:
        projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)

    with engine.begin() as connection:
        connection.execute(
            update(PROJECTIONS).values(content_hash=stored.stored.content_hash, watermark=7)
        )
    with pytest.raises(InvalidDocumentFailure) as changed_watermark:
        projections.stored_projection(scope, SKILL_IDEMPOTENCY, SCOPE_APPLY)

    assert changed_hash.value.details.get("field") == "content_hash"
    assert changed_watermark.value.details.get("field") == "watermark"


# ---------------------------------------------------------------------------------------------
# A later independent result supersedes an earlier failure (F-GOLDEN-03).
# ---------------------------------------------------------------------------------------------

#: Instants of the practice and retry judgements that follow the failed first attempt.
PRACTICE_TIME: Final[datetime] = datetime(2026, 12, 8, 10, 30, tzinfo=UTC)
PASS_TIME: Final[datetime] = datetime(2026, 12, 8, 11, 30, tzinfo=UTC)


def _judged_attempt(
    records: SqliteRecordStore,
    scope: Scope,
    *,
    attempt: Attempt,
    evaluation: Evaluation,
    objective: LearningObjective,
    new_evidence_id: Callable[[], EvidenceId],
    recorded_at: datetime = FIXED_TIME,
) -> tuple[Evidence, ...]:
    """Commit one attempt and its judgement, then mint the evidence I4.03 mints for it.

    Args:
        records: The scoped record store both rows are written through.
        scope: Journey-scoped authorisation the records belong to.
        attempt: The immutable attempt the learner submitted.
        evaluation: Its committed judgement.
        objective: Objective the verdict is about.
        new_evidence_id: Identifier factory the minting path uses.
        recorded_at: Commit instant supplied by the caller's clock.

    Returns:
        The evidence records the judgement minted, one per objective.
    """
    _commit(records, scope, attempt, evaluation)
    return record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=evaluation,
        attempt=attempt,
        objectives=(objective,),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=new_evidence_id,
        recorded_at=recorded_at,
    )


def _folded(
    projections: SkillProjectionStore, scope: Scope, *, stored_at: datetime = LATER_TIME
) -> SkillStateProjection:
    """Fold and file the projection of this file's skill at the apply scope.

    Args:
        projections: Projection port the row is written through.
        scope: Journey-scoped authorisation.
        stored_at: Commit instant supplied by the caller's clock; after the fixed write instant,
            so the stored row moves forward as evidence arrives.

    Returns:
        The projection now filed for the skill.
    """
    return project_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
        stored_at=stored_at,
    ).stored.projection


def test_a_later_independent_pass_supersedes_an_earlier_failed_attempt(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """Fail, practise, pass independently: the retry demonstrates; the failure stays readable.

    The three judgements are observed at successive instants, as they are when a learner submits,
    fails, practises and retries. The failed attempt, its judgement and its evidence record keep
    their version-1 payloads, so only the projection's current claim changes.
    """
    minted, factory = _counting_factory("evidence")
    objective = _find(scenario, OBJECTIVE_KEY)

    failure_attempt = _attempt(attempt_id=ATTEMPT_ONE, number=1)
    failure = _evaluation(failure_attempt, scenario.rubric, RubricOutcome.NOT_MET)
    (failure_record,) = _judged_attempt(
        records,
        scope,
        attempt=failure_attempt,
        evaluation=failure,
        objective=objective,
        new_evidence_id=factory,
    )
    after_failure = _folded(projections, scope)
    assert after_failure.state is SkillState.PRACTISING
    assert after_failure.demonstrated_objective_ids == ()
    assert after_failure.evidence_ids == (failure_record.id,)
    assert after_failure.conflict_evidence_ids == ()

    practice_attempt = _attempt(attempt_id=ATTEMPT_TWO, number=2, assistance=AssistanceLevel.HINTS)
    practice = _evaluation(
        practice_attempt,
        scenario.rubric,
        RubricOutcome.PARTIALLY_MET,
        evaluation_id=EVALUATION_TWO,
        evaluated_at=PRACTICE_TIME,
    )
    (practice_record,) = _judged_attempt(
        records,
        scope,
        attempt=practice_attempt,
        evaluation=practice,
        objective=objective,
        new_evidence_id=factory,
        recorded_at=PRACTICE_TIME,
    )
    after_practice = _folded(projections, scope)
    assert after_practice.state is SkillState.PRACTISING
    assert after_practice.demonstrated_objective_ids == ()
    assert after_practice.evidence_ids == (failure_record.id, practice_record.id)
    assert after_practice.conflict_evidence_ids == ()

    retry_attempt = _attempt(attempt_id=ATTEMPT_THREE, number=3)
    retry = _evaluation(
        retry_attempt,
        scenario.rubric,
        RubricOutcome.MET,
        evaluation_id=EVALUATION_THREE,
        evaluated_at=PASS_TIME,
    )
    (retry_record,) = _judged_attempt(
        records,
        scope,
        attempt=retry_attempt,
        evaluation=retry,
        objective=objective,
        new_evidence_id=factory,
        recorded_at=PASS_TIME,
    )
    after_retry = _folded(projections, scope)
    assert after_retry.state is SkillState.DEMONSTRATED
    assert after_retry.reported_state is ProjectionState.DEMONSTRATED
    assert after_retry.demonstrated_objective_ids == (OBJECTIVE_KEY,)
    assert after_retry.missing_objective_ids == ()
    assert after_retry.evidence_ids == (retry_record.id,)
    assert after_retry.conflict_evidence_ids == ()
    assert after_retry.conflict_observation_ids == ()

    # The failure is history: stored at version 1, byte-identical to what was minted for it.
    assert _records_of(engine, RecordType.EVIDENCE) == 3
    assert len(minted) == 3
    stored_failure = records.read(scope, failure_record.id)
    assert isinstance(stored_failure.payload, Evidence)
    assert stored_failure.payload == failure_record
    assert stored_failure.version == 1
    stored_attempt = records.read(scope, ATTEMPT_ONE)
    assert isinstance(stored_attempt.payload, Attempt)
    assert stored_attempt.payload == failure_attempt
    stored_evaluation = records.read(scope, EVALUATION_ONE)
    assert isinstance(stored_evaluation.payload, Evaluation)
    assert stored_evaluation.payload == failure

    # A replay of the retry mints nothing, and a rebuild still equals the filed projection.
    replayed = record_evaluation_evidence(
        records=records,
        scope=scope,
        evaluation=retry,
        attempt=retry_attempt,
        objectives=(objective,),
        projection_scope=SCOPE_APPLY,
        new_evidence_id=factory,
        recorded_at=PASS_TIME,
    )
    assert replayed == (retry_record,)
    assert len(minted) == 3
    rebuilt = rebuild_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
    )
    assert rebuilt == after_retry
    assert rebuilt.content_hash == after_retry.content_hash
    assert rebuilt.watermark == after_retry.watermark


def test_a_directly_solved_later_success_does_not_demonstrate(
    scenario: Scenario,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """The same later shape stays practice when the retry was solved for the learner.

    ADR-017 decision 3 admits a hints-assisted pass at the labelled tier, and refuses a direct
    solution outright: recency is not mastery, and being shown the answer is the one assistance
    level no tier admits.
    """
    minted, factory = _counting_factory("evidence")
    objective = _find(scenario, OBJECTIVE_KEY)

    failure_attempt = _attempt(attempt_id=ATTEMPT_ONE, number=1)
    failure = _evaluation(failure_attempt, scenario.rubric, RubricOutcome.NOT_MET)
    _judged_attempt(
        records,
        scope,
        attempt=failure_attempt,
        evaluation=failure,
        objective=objective,
        new_evidence_id=factory,
    )
    assisted_attempt = _attempt(
        attempt_id=ATTEMPT_TWO, number=2, assistance=AssistanceLevel.DIRECT_SOLUTION
    )
    assisted = _evaluation(
        assisted_attempt,
        scenario.rubric,
        RubricOutcome.MET,
        evaluation_id=EVALUATION_TWO,
        evaluated_at=PASS_TIME,
    )
    assisted_records = _judged_attempt(
        records,
        scope,
        attempt=assisted_attempt,
        evaluation=assisted,
        objective=objective,
        new_evidence_id=factory,
        recorded_at=PASS_TIME,
    )
    projection = _folded(projections, scope)

    assert [record.demonstration_tier for record in assisted_records] == [
        DemonstrationTier.INDEPENDENT
    ]
    assert len(minted) == 2
    assert projection.state is SkillState.PRACTISING
    assert projection.reported_state is ProjectionState.PRACTISING
    assert projection.demonstrated_objective_ids == ()
    assert projection.missing_objective_ids == (OBJECTIVE_KEY,)
    assert projection.conflict_evidence_ids == ()
    assert projection.evidence_ids == tuple(sorted(minted))


def test_a_hints_assisted_pass_demonstrates_at_the_labelled_tier(
    scenario: Scenario,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
) -> None:
    """ADR-017 decision 3 end to end: the minted label is what lets the record demonstrate."""
    minted, factory = _counting_factory("evidence")
    objective = _find(scenario, OBJECTIVE_KEY)
    attempt = _attempt(assistance=AssistanceLevel.HINTS)
    evaluation = _evaluation(attempt, scenario.rubric, RubricOutcome.MET)
    (record,) = _judged_attempt(
        records,
        scope,
        attempt=attempt,
        evaluation=evaluation,
        objective=objective,
        new_evidence_id=factory,
    )

    projection = _folded(projections, scope)

    assert record.demonstration_tier is DemonstrationTier.ASSISTED_VALIDATED
    assert projection.state is SkillState.DEMONSTRATED
    assert projection.reported_state is ProjectionState.DEMONSTRATED
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY,)
    assert projection.missing_objective_ids == ()
    assert projection.evidence_ids == (record.id,)
    assert len(minted) == 1
    # A rebuild folds the stored label rather than trusting the minting path: the tier is
    # authoritative-record data, so the same records reproduce the same state.
    assert records.read(scope, record.id).payload == record
    rebuilt = rebuild_skill_state(
        projections,
        scope,
        skill_id=SKILL_IDEMPOTENCY,
        projection_scope=SCOPE_APPLY,
        required_objective_ids=(OBJECTIVE_KEY,),
    )
    assert rebuilt == projection
    assert rebuilt.content_hash == projection.content_hash


@pytest.mark.parametrize("aggregate", [RubricOutcome.PARTIALLY_MET, RubricOutcome.NOT_MET])
def test_a_hints_assisted_result_short_of_met_never_demonstrates(
    scenario: Scenario,
    records: SqliteRecordStore,
    projections: SkillProjectionStore,
    scope: Scope,
    aggregate: RubricOutcome,
) -> None:
    """Hints plus a verdict short of `met` keeps the default tier and stays practice."""
    minted, factory = _counting_factory("evidence")
    objective = _find(scenario, OBJECTIVE_KEY)
    attempt = _attempt(assistance=AssistanceLevel.HINTS)
    evaluation = _evaluation(attempt, scenario.rubric, aggregate)
    (record,) = _judged_attempt(
        records,
        scope,
        attempt=attempt,
        evaluation=evaluation,
        objective=objective,
        new_evidence_id=factory,
    )

    projection = _folded(projections, scope)

    assert record.demonstration_tier is DemonstrationTier.INDEPENDENT
    assert not can_support_demonstration(record)
    assert projection.state is SkillState.PRACTISING
    assert projection.reported_state is ProjectionState.PRACTISING
    assert projection.demonstrated_objective_ids == ()
    assert projection.missing_objective_ids == (OBJECTIVE_KEY,)
    assert projection.evidence_ids == (record.id,)
    assert len(minted) == 1


def test_two_judgements_of_one_attempt_stay_a_material_conflict() -> None:
    """Results claiming the same answer at the same time are a conflict, not a sequence."""
    failure = _accepted(
        _evidence(
            evidence_id=EVIDENCE_ONE,
            direction=EvidenceClaimDirection.CONTRADICTS,
            attempt_id=ATTEMPT_ONE,
        ),
        RubricOutcome.NOT_MET,
    )
    same_attempt = _accepted(
        _evidence(evidence_id=EVIDENCE_TWO, attempt_id=ATTEMPT_ONE, observed_at=PASS_TIME),
        RubricOutcome.MET,
    )
    projection = _projection(_records(evidence=(failure, same_attempt)))

    assert projection.state is SkillState.NEEDS_REVIEW
    assert projection.conflict_evidence_ids == (EVIDENCE_ONE,)
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY,)


def test_a_failure_after_the_latest_demonstration_stays_a_material_conflict() -> None:
    """No later independent result supersedes a failed retry: the two claims still disagree."""
    demonstration = _accepted(
        _evidence(evidence_id=EVIDENCE_ONE, attempt_id=ATTEMPT_ONE), RubricOutcome.MET
    )
    later_failure = _accepted(
        _evidence(
            evidence_id=EVIDENCE_TWO,
            direction=EvidenceClaimDirection.CONTRADICTS,
            attempt_id=ATTEMPT_TWO,
            observed_at=PASS_TIME,
        ),
        RubricOutcome.NOT_MET,
    )
    simultaneous = _accepted(
        _evidence(
            evidence_id=EVIDENCE_THREE,
            direction=EvidenceClaimDirection.CONTRADICTS,
            attempt_id=ATTEMPT_THREE,
        ),
        RubricOutcome.NOT_MET,
    )
    projection = _projection(_records(evidence=(demonstration, later_failure, simultaneous)))

    assert projection.state is SkillState.NEEDS_REVIEW
    assert projection.conflict_evidence_ids == (EVIDENCE_TWO, EVIDENCE_THREE)
    assert projection.demonstrated_objective_ids == (OBJECTIVE_KEY,)
    assert projection.missing_objective_ids == ()


def test_a_superseding_pass_is_not_watered_down_by_a_weaker_later_attempt() -> None:
    """Neither the state nor its supporting set moves when weaker practice arrives afterwards."""
    failure = _accepted(
        _evidence(
            evidence_id=EVIDENCE_ONE,
            direction=EvidenceClaimDirection.CONTRADICTS,
            attempt_id=ATTEMPT_ONE,
        ),
        RubricOutcome.NOT_MET,
    )
    retry = _accepted(
        _evidence(evidence_id=EVIDENCE_TWO, attempt_id=ATTEMPT_TWO, observed_at=PASS_TIME),
        RubricOutcome.MET,
    )
    weaker = _accepted(
        _evidence(
            evidence_id=EVIDENCE_THREE,
            attempt_id=ATTEMPT_THREE,
            assistance=AssistanceLevel.DIRECT_SOLUTION,
            observed_at=PASS_TIME,
        ),
        RubricOutcome.PARTIALLY_MET,
    )

    superseded = _projection(_records(evidence=(failure, retry)))
    with_weaker = _projection(_records(evidence=(failure, retry, weaker)))

    assert superseded.state is SkillState.DEMONSTRATED
    assert with_weaker.state is SkillState.DEMONSTRATED
    assert superseded.demonstrated_objective_ids == with_weaker.demonstrated_objective_ids
    assert superseded.evidence_ids == with_weaker.evidence_ids == (EVIDENCE_TWO,)
    assert superseded.conflict_evidence_ids == with_weaker.conflict_evidence_ids == ()
    assert with_weaker.content_hash == superseded.content_hash


# ---------------------------------------------------------------------------------------------
# The module is pure, offline and inside the engine boundary.
# ---------------------------------------------------------------------------------------------


def test_the_projection_module_reads_no_clock_mints_no_identity_or_prints() -> None:
    """The projection is a pure fold: no clock, randomness, identity source, output or adapter."""
    tree = ast.parse(EVIDENCE_MODULE_PATH.read_text(encoding="utf-8"))
    calls: list[str] = []
    imports: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            function = node.func
            if isinstance(function, ast.Attribute):
                calls.append(function.attr)
            elif isinstance(function, ast.Name):
                calls.append(function.id)
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")

    assert not set(calls) & FORBIDDEN_CALLS
    for module in imports:
        root = module.split(".")[0]
        assert root not in FORBIDDEN_IMPORT_ROOTS, module
        assert not module.startswith("roleward.adapters"), module
        assert not module.startswith("roleward.api"), module
