"""I4.05: requirement coverage, review flags and the deterministic next action.

Each test pins one clause of the delivery card.

* **The denominator is the job.** `split_requirements` counts the explicit requirements the job
  states and reports inferred preparation topics beside them; a rejected requirement is neither an
  actual requirement nor an inferred topic. A report therefore carries one row per explicit
  requirement, never a row for an inferred topic.
* **Coverage truth table.** `adequate` needs one projection scope that demonstrates every required
  objective of every mapped skill; `partial` needs some accepted evidence; `missing` is the default.
  A requirement mapping no skill, or one no projection supports, is `missing` and never `adequate`.
* **Review is a flag.** A `needs_review` projection flags its requirement and caps it below
  adequate; when no supporting evidence remains the row is `missing`, never silently covered.
* **Recommendation order.** A review a scheduled activity can address comes first, then an
  essential requirement with missing coverage, then the partial requirement with the smallest gap,
  then the earliest scheduled activity whose objectives are not demonstrated. A tie is broken by
  identifier, so every fold of one record set returns the same action and reason.
* **No silent plan change.** Both operations read the approved plan and write only derived cache
  rows. A draft version is refused as `POLICY_REJECTED` and stays a draft; no plan or activity
  record is written or superseded.
* **No percentage, no probability.** The serialised report carries identifiers, priorities, closed
  coverage states, counts and evidence links only. No score, percentage, chance or hiring
  probability key or float value exists anywhere in the result.
* **Watermark and determinism.** The report stamps the journal head its inputs were read at, the
  same records render byte-identical reports whatever order a port returns them in, and a replay
  writes no second cache version.
* **Scope and purity.** A foreign journey is denied identically to a missing one, and the runtime
  module makes no clock, randomness, identifier or output call of its own.

Everything is synthetic and offline. Requirements, objectives, plans and projections are ordinary
records and derived rows in a real migrated SQLite file copied from the session template, so the
adapter runs under the same WAL, foreign-key, transaction and hash rules as the demo deployment.
No model is constructed and the suite's network guard blocks any attempt to reach one.
"""

from __future__ import annotations

import ast
import json
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.projections import (
    SqliteProjectionStore,
    SqliteReadinessStore,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    JOURNEYS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.engine.contracts.assessment import (
    EventWatermark,
    ReadinessCoverage,
    ReadinessReport,
    readiness_counts,
)
from roleward.engine.contracts.enums import ErrorCode, SkillState
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.ids import ActivityId, EvidenceId, ObjectiveId, SkillId
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceSpan
from roleward.engine.ports.store import NotFoundFailure, RecordType, payload_content_hash
from roleward.engine.runtime.errors import (
    ConflictFailure,
    PermissionFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.evidence import SkillStateProjection
from roleward.engine.runtime.operation_registry import (
    GetNextActionPayload,
    GetReadinessPayload,
    NextActionReport,
)
from roleward.engine.runtime.projection import JourneyMilestone
from roleward.engine.runtime.readiness import (
    NEXT_ACTION_PROJECTION_KIND,
    READINESS_PROJECTION_KIND,
    NextActionReportWrite,
    ReadinessRecords,
    ReadinessReportWrite,
    ReadinessStore,
    RequirementCoverage,
    StoredNextActionReport,
    StoredReadinessReport,
    get_next_action,
    get_readiness,
    recommend_next_action,
    requirement_coverage,
    split_requirements,
)

#: The two synthetic principals; the second proves a foreign journey is invisible.
OWNER: Final[str] = "owner:i4-readiness"
OTHER_OWNER: Final[str] = "owner:i4-readiness-other"

#: The journeys a test seeds: the authorised one, another owner's, and one that does not exist.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000009001"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000009002"
MISSING_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000009003"

#: The plan lineage: a superseded draft and the approved version the journey works through.
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-000000009011"
OTHER_PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-000000009012"
DRAFT_VERSION: Final[int] = 1
PLAN_VERSION: Final[int] = 2

#: The four activities in plan order, and the objectives each advances.
ACTIVITY_CORE: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000009021"
ACTIVITY_IDEMPOTENCY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000009022"
ACTIVITY_CSHARP: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000009023"
ACTIVITY_SECOND: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000009024"

#: The canonical skills the synthetic requirements map to.
SKILL_API: Final[SkillId] = "skill:http-api-reliability"
SKILL_CSHARP: Final[SkillId] = "skill:csharp"
SKILL_IDEMPOTENCY: Final[SkillId] = "skill:api-idempotency"
SKILL_UNMAPPED: Final[SkillId] = "skill:postgres-operations"

#: The stored objectives addressing those skills.
OBJECTIVE_API: Final[ObjectiveId] = "objective:http-api-reliability"
OBJECTIVE_CSHARP: Final[ObjectiveId] = "objective:csharp-service-work"
OBJECTIVE_IDEMPOTENCY: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_SECOND: Final[ObjectiveId] = "objective:durable-request-key"

#: The requirement identifiers, one per row of the scenario.
REQUIREMENT_ADEQUATE: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009031"
REQUIREMENT_PARTIAL: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009032"
REQUIREMENT_MISSING: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009033"
REQUIREMENT_UNKNOWN: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009034"
REQUIREMENT_EMPTY: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009035"
REQUIREMENT_INFERRED: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009036"
REQUIREMENT_REJECTED: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009037"
REQUIREMENT_STALE: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000009038"

#: The evidence identifiers the stored projections cite.
EVIDENCE_SUPPORT: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000009041"
EVIDENCE_PRACTICE: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000009042"
EVIDENCE_CONFLICT: Final[EvidenceId] = "evidence:0190f3a0-0000-7000-8000-000000009043"

#: The synthetic job snapshot every explicit requirement cites.
JOB_SNAPSHOT: Final[str] = "source:0190f3a0-0000-7000-8000-000000009051"

#: A replaced posting's snapshot, whose leftover requirements must not count.
STALE_SNAPSHOT: Final[str] = "source:0190f3a0-0000-7000-8000-000000009052"

#: The scopes the synthetic projections were gathered at.
SCOPE_APPLY: Final[str] = "http-api:apply"
SCOPE_CSHARP: Final[str] = "csharp:apply"
SCOPE_IDEMPOTENCY: Final[str] = "api-idempotency:apply"
SCOPE_SECOND: Final[str] = "durable-keys:apply"

#: The journal head the base scenario's projections were folded at.
BASE_WATERMARK: Final[EventWatermark] = 1

#: Fixed instants, so a cache write is reproducible and a replay can prove it changed nothing.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
LATER_TIME: Final[datetime] = datetime(2026, 12, 8, 10, 30, tzinfo=UTC)

#: The runtime module this card adds, read for its purity assertions.
READINESS_MODULE_PATH: Final[Path] = (
    Path(__file__).resolve().parents[2] / "roleward" / "engine" / "runtime" / "readiness.py"
)

#: Calls a pure projection may not make: no clock, randomness, identifier minting or output.
FORBIDDEN_CALLS: Final[frozenset[str]] = frozenset(
    {"now", "utcnow", "today", "uuid1", "uuid4", "random", "monotonic", "print"}
)

#: Import roots a runtime projection may not use: no network, process or adapter boundary.
FORBIDDEN_IMPORT_ROOTS: Final[frozenset[str]] = frozenset(
    {"socket", "httpx", "requests", "urllib", "subprocess", "random", "uuid"}
)

#: Terms that would turn coverage into a score, a confidence or a hiring prediction.
FORBIDDEN_REPORT_TERMS: Final[tuple[str, ...]] = (
    "percentage",
    "percent",
    "probability",
    "score",
    "chance",
    "hiring",
    "likelihood",
)


@dataclass(frozen=True, slots=True)
class Scenario:
    """The synthetic journey one readiness fold reads.

    Attributes:
        plan: The approved plan version stored at record version 2.
        requirements: Every current requirement record, including inferred and rejected ones.
        objectives: The four stored learning objectives, in identifier order.
    """

    plan: PlanVersion
    requirements: tuple[Requirement, ...]
    objectives: tuple[LearningObjective, ...]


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
    """Return the journey-scoped authorisation the scenario is seeded under.

    Returns:
        The owner and journey the seeded records belong to.
    """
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
def projection_store(engine: Engine) -> SqliteProjectionStore:
    """Build the I4.03 projection adapter over this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        The adapter the base skill projections are filed through.
    """
    return SqliteProjectionStore(engine)


@pytest.fixture()
def readiness_store(engine: Engine) -> ReadinessStore:
    """Build the I4.05 readiness adapter, typed as the runtime's port.

    Args:
        engine: This test's engine.

    Returns:
        The adapter; binding it to `ReadinessStore` is the structural proof X.10 mounts.
    """
    store: ReadinessStore = SqliteReadinessStore(engine)
    return store


@pytest.fixture()
def scenario(
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
    projection_store: SqliteProjectionStore,
) -> Scenario:
    """Seed the owners, journeys, plan, objectives, requirements and base projections.

    Args:
        engine: This test's engine, used for the literal owner and journey rows.
        records: The scoped record store the authoritative records are committed through.
        scope: The journey the scenario belongs to.
        projection_store: The adapter the base skill projections are filed through.

    Returns:
        The approved plan, the current requirements and the stored objectives.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(
                insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIME.isoformat())
            )
        for journey_id, owner_id, status, title, plan_id, plan_version in (
            (JOURNEY, OWNER, "active", "Synthetic I4 readiness journey", PLAN, PLAN_VERSION),
            (
                OTHER_JOURNEY,
                OTHER_OWNER,
                "active",
                "Synthetic I4 readiness other journey",
                OTHER_PLAN,
                1,
            ),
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
                    active_plan_id=plan_id,
                    active_plan_version=plan_version,
                    job_snapshot_id=JOB_SNAPSHOT if owner_id == OWNER else None,
                )
            )
    objectives = (
        _objective(OBJECTIVE_API, SKILL_API, essential=True),
        _objective(OBJECTIVE_CSHARP, SKILL_CSHARP, essential=True),
        _objective(OBJECTIVE_IDEMPOTENCY, SKILL_IDEMPOTENCY, essential=True),
        _objective(OBJECTIVE_SECOND, SKILL_API, essential=False),
    )
    for objective in objectives:
        records.put(scope, objective.id, objective, created_at=FIXED_TIME, expected_version=None)
    requirements = (
        _requirement(
            REQUIREMENT_ADEQUATE, priority=RequirementPriority.ESSENTIAL, skills=(SKILL_API,)
        ),
        _requirement(
            REQUIREMENT_PARTIAL,
            priority=RequirementPriority.DESIRABLE,
            skills=(SKILL_CSHARP,),
        ),
        _requirement(
            REQUIREMENT_MISSING,
            priority=RequirementPriority.ESSENTIAL,
            skills=(SKILL_IDEMPOTENCY,),
        ),
        _requirement(
            REQUIREMENT_UNKNOWN,
            priority=RequirementPriority.ESSENTIAL,
            skills=(SKILL_UNMAPPED,),
        ),
        _requirement(REQUIREMENT_EMPTY, priority=RequirementPriority.DESIRABLE, skills=()),
        _requirement(
            REQUIREMENT_INFERRED,
            basis=RequirementBasis.INFERRED,
            priority=RequirementPriority.UNCERTAIN,
            skills=(SKILL_API,),
        ),
        _requirement(
            REQUIREMENT_REJECTED,
            priority=RequirementPriority.ESSENTIAL,
            skills=(SKILL_API,),
            review_status=KnowledgeStatus.REJECTED,
        ),
    )
    for requirement in requirements:
        records.put(
            scope, requirement.id, requirement, created_at=FIXED_TIME, expected_version=None
        )
    _seed_plan(records, scope)
    _append_event(engine, scope, "event:0190f3a0-0000-7000-8000-000000009061")
    _seed_other_plan(engine, records)
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_API,
            scope_name=SCOPE_APPLY,
            state=SkillState.DEMONSTRATED,
            required=(OBJECTIVE_API,),
            demonstrated=(OBJECTIVE_API,),
            evidence=(EVIDENCE_SUPPORT,),
        ),
    )
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_CSHARP,
            scope_name=SCOPE_CSHARP,
            state=SkillState.PRACTISING,
            required=(OBJECTIVE_CSHARP,),
            demonstrated=(),
            evidence=(EVIDENCE_PRACTICE,),
        ),
    )
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_IDEMPOTENCY,
            scope_name=SCOPE_IDEMPOTENCY,
            state=SkillState.NOT_ASSESSED,
            required=(OBJECTIVE_IDEMPOTENCY,),
            demonstrated=(),
            evidence=(),
        ),
    )
    return Scenario(
        plan=_plan(PLAN_VERSION, state=PlanApprovalState.APPROVED),
        requirements=requirements,
        objectives=objectives,
    )


def _objective(
    objective_id: ObjectiveId, skill_id: SkillId, *, essential: bool
) -> LearningObjective:
    """Build one reviewed objective at version 1.

    Args:
        objective_id: Canonical `objective:` identifier.
        skill_id: Canonical skill the outcome targets.
        essential: Whether the plan must cover the objective.

    Returns:
        The objective with one observable criterion.
    """
    return LearningObjective(
        id=objective_id,
        target_id=skill_id,
        observable_action="Make a repeated request produce one observable effect.",
        depth="apply",
        essential=essential,
        evidence_criteria=("The answer states the effect and the check that proves it.",),
        version=1,
    )


def _requirement(
    requirement_id: str,
    *,
    basis: RequirementBasis = RequirementBasis.EXPLICIT,
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    skills: tuple[SkillId, ...] = (),
    review_status: KnowledgeStatus = KnowledgeStatus.ACCEPTED,
    snapshot_id: str = JOB_SNAPSHOT,
) -> Requirement:
    """Build one requirement record over the synthetic job snapshot.

    Args:
        requirement_id: `requirement:<uuid7>` identifier.
        basis: Explicit when the posting states it, inferred when the engine proposed it.
        priority: Recorded priority, never a readiness verdict.
        skills: Canonical skills the requirement maps to, possibly empty.
        review_status: Review lifecycle the record carries.
        snapshot_id: Job snapshot the requirement cites; another snapshot's record is a replaced
            posting's leftover rather than part of the current role.

    Returns:
        The requirement; an explicit one quotes the synthetic posting at a consistent span and an
        inferred one quotes nothing, as the contract requires.
    """
    text = f"Synthetic requirement {requirement_id.split(':')[-1]}."
    span = (
        SourceSpan(
            snapshot_id=snapshot_id,
            start=0,
            end=len(text),
            excerpt=text,
            index_state="indexed",
        )
        if basis is RequirementBasis.EXPLICIT
        else None
    )
    return Requirement(
        id=requirement_id,
        snapshot_id=snapshot_id,
        text=text,
        priority=priority,
        basis=basis,
        span=span,
        target_depth=None,
        mapped_skill_ids=skills,
        review_status=review_status,
    )


def _activity(
    activity_id: ActivityId, objective_id: ObjectiveId, minutes: int, title: str
) -> Activity:
    """Build one scheduled activity.

    Args:
        activity_id: `activity:<uuid7>` identifier.
        objective_id: Objective the activity advances.
        minutes: Exact integer effort.
        title: Human-readable title.

    Returns:
        The activity, with no resources and no prerequisite.
    """
    return Activity(
        id=activity_id,
        title=title,
        activity_type="practice",
        objective_ids=(objective_id,),
        minutes=minutes,
        deliverable="One written explanation checked against the criterion.",
        rationale="The objective is not demonstrated yet.",
        resource_ids=(),
        depends_on=(),
    )


def _plan(version: int, *, state: PlanApprovalState) -> PlanVersion:
    """Build one version of the synthetic two-week plan.

    Args:
        version: Record version the payload declares.
        state: Whether this version is a draft or the approved plan.

    Returns:
        The plan with four activities and explicit weekly capacities.
    """
    return PlanVersion(
        id=PLAN,
        version=version,
        approval_state=state,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
        objective_ids=(OBJECTIVE_API, OBJECTIVE_CSHARP, OBJECTIVE_IDEMPOTENCY, OBJECTIVE_SECOND),
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    _activity(ACTIVITY_CORE, OBJECTIVE_API, 30, "Practice API reliability"),
                    _activity(
                        ACTIVITY_IDEMPOTENCY,
                        OBJECTIVE_IDEMPOTENCY,
                        50,
                        "Practice idempotent writes",
                    ),
                ),
            ),
            PlanWeek(
                week=2,
                activities=(
                    _activity(ACTIVITY_CSHARP, OBJECTIVE_CSHARP, 40, "Practice C# service work"),
                    _activity(
                        ACTIVITY_SECOND,
                        OBJECTIVE_SECOND,
                        30,
                        "Practice a durable request key",
                    ),
                ),
            ),
        ),
        week_capacity_minutes=(120, 120),
        total_cap_minutes=240,
        uncovered_objectives=(),
    )


def _seed_plan(records: SqliteRecordStore, scope: Scope) -> None:
    """Commit the draft and then the approved plan version under the journey's active pointer.

    Args:
        records: The scoped record store.
        scope: Journey-scoped authorisation the rows belong to.

    Returns:
        None. The approved version 2 supersedes the draft version 1, exactly as approval does.
    """
    records.put(
        scope,
        PLAN,
        _plan(DRAFT_VERSION, state=PlanApprovalState.PROPOSED),
        created_at=FIXED_TIME,
        expected_version=None,
    )
    records.put(
        scope,
        PLAN,
        _plan(PLAN_VERSION, state=PlanApprovalState.APPROVED),
        created_at=FIXED_TIME,
        expected_version=DRAFT_VERSION,
    )


def _seed_other_plan(engine: Engine, records: SqliteRecordStore) -> None:
    """Commit another owner's plan, which the authorised scope must never read.

    Args:
        engine: This test's engine.
        records: The record store; the other owner's scope is used for this one write.

    Returns:
        None.
    """
    del engine
    other_scope = Scope(owner_id=OTHER_OWNER, journey_id=OTHER_JOURNEY)
    records.put(
        other_scope,
        OTHER_PLAN,
        _plan(1, state=PlanApprovalState.APPROVED).model_copy(update={"id": OTHER_PLAN}),
        created_at=FIXED_TIME,
        expected_version=None,
    )


def _projection(
    *,
    skill_id: SkillId,
    scope_name: str,
    state: SkillState,
    required: Sequence[ObjectiveId],
    demonstrated: Sequence[ObjectiveId],
    evidence: Sequence[EvidenceId],
    conflict_evidence: Sequence[EvidenceId] = (),
    watermark: EventWatermark = BASE_WATERMARK,
) -> SkillStateProjection:
    """Build one stored skill projection for the synthetic evidence fold.

    Args:
        skill_id: Canonical skill the projection reports.
        scope_name: Stated scope of the claim.
        state: IDD §5.2 state the evidence establishes.
        required: Objectives that must be demonstrated at this scope.
        demonstrated: Objectives accepted evidence demonstrates.
        evidence: Supporting records the state rests on.
        conflict_evidence: Contradicting records behind a review, when any.
        watermark: Journal head the projection was folded at.

    Returns:
        A validated `SkillStateProjection` with the required/demonstrated partition the contract
        enforces.
    """
    missing = tuple(sorted(set(required) - set(demonstrated)))
    return SkillStateProjection(
        skill_id=skill_id,
        state=state,
        scope=scope_name,
        policy_version=EVIDENCE_POLICY_VERSION,
        watermark=watermark,
        required_objective_ids=tuple(sorted(required)),
        demonstrated_objective_ids=tuple(sorted(demonstrated)),
        missing_objective_ids=missing,
        evidence_ids=tuple(sorted(evidence)),
        conflict_evidence_ids=tuple(sorted(conflict_evidence)),
    )


def _store_projection(
    store: SqliteProjectionStore, scope: Scope, projection: SkillStateProjection
) -> None:
    """File one projection through the I4.03 adapter.

    Args:
        store: The projection adapter.
        scope: Journey-scoped authorisation the row belongs to.
        projection: The validated projection to store.

    Returns:
        None.

    Returns:
        None. The projection is filed at the fixed instant under its skill and scope.
    """
    store.store_projection(scope, projection, stored_at=FIXED_TIME)


def _append_event(engine: Engine, scope: Scope, event_id: str) -> int:
    """Append one journey journal event and return the sequence it took.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation the event belongs to.
        event_id: D-04 `event:` identifier the append claims.

    Returns:
        The `event_seq` SQLite assigned, which becomes the scope's journal head.
    """
    event = NewEvent(
        event_id=event_id,
        event_type=JourneyMilestone.PLAN_APPROVED,
        aggregate_type="plan",
        aggregate_id=PLAN,
        payload={},
        aggregate_version=PLAN_VERSION,
    )
    with write_transaction(engine) as connection:
        return append(connection, scope, event, occurred_at=FIXED_TIME).event_seq


def _readiness_payload(plan_version: RecordVersion | None = None) -> GetReadinessPayload:
    """Build the operation payload for one readiness read.

    Args:
        plan_version: Exact plan version to pin, or `None` for the active version.

    Returns:
        The validated payload.
    """
    return GetReadinessPayload(plan_version=plan_version)


def _next_action_payload(plan_version: RecordVersion | None = None) -> GetNextActionPayload:
    """Build the operation payload for one recommendation read.

    Args:
        plan_version: Exact plan version to pin, or `None` for the active version.

    Returns:
        The validated payload.
    """
    return GetNextActionPayload(plan_version=plan_version)


def _active_plan_pointer(engine: Engine, scope: Scope) -> tuple[str | None, int | None]:
    """Read the journey's active plan pointer directly from the read-model row.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation.

    Returns:
        The stored plan identifier and version, either of which is `None` before approval.
    """
    with engine.connect() as connection:
        row = connection.execute(
            select(JOURNEYS.c.active_plan_id, JOURNEYS.c.active_plan_version).where(
                JOURNEYS.c.owner_id == scope.owner_id,
                JOURNEYS.c.journey_id == scope.journey_id,
            )
        ).one()
    plan_id = row[0]
    plan_version_value = row[1]
    return (
        None if plan_id is None else str(plan_id),
        None if plan_version_value is None else int(plan_version_value),
    )


def _head(engine: Engine, scope: Scope) -> int:
    """Read the scope's journal head directly, to compare with a report's watermark.

    Args:
        engine: This test's engine.
        scope: Journey-scoped authorisation.

    Returns:
        The maximum `event_seq` of the scope, or zero for an empty journal.
    """
    with engine.connect() as connection:
        return int(
            connection.execute(
                select(func.coalesce(func.max(EVENTS.c.event_seq), 0)).where(
                    EVENTS.c.owner_id == scope.owner_id,
                    EVENTS.c.journey_id == scope.journey_id,
                )
            ).scalar_one()
        )


def _record_count(engine: Engine, record_type: RecordType) -> int:
    """Count the stored current rows of one record type.

    Args:
        engine: This test's engine.
        record_type: Registered record type to count.

    Returns:
        The number of stored rows of that type, whoever they belong to.
    """
    with engine.connect() as connection:
        return int(
            connection.execute(
                select(func.count())
                .select_from(RECORDS)
                .where(RECORDS.c.record_type == record_type.value)
            ).scalar_one()
        )


def _projection_count(engine: Engine, kind: str) -> int:
    """Count the derived cache rows of one family.

    Args:
        engine: This test's engine.
        kind: Cache family, `readiness` or `next_action`.

    Returns:
        The number of rows of that kind.
    """
    with engine.connect() as connection:
        return int(
            connection.execute(
                select(func.count()).select_from(PROJECTIONS).where(PROJECTIONS.c.kind == kind)
            ).scalar_one()
        )


def _failure(error: BaseException) -> tuple[str, str, dict[str, object], bool]:
    """Render one typed failure as the facts an observer could compare.

    Args:
        error: The raised exception.

    Returns:
        Its error code, message, details and retryability. Two not-found failures must compare
        equal for a foreign journey and a missing one, so no identifier may appear here.

    Raises:
        TypeError: If the exception is not a `RolewardError`, which would mean the read failed for
            an unexpected reason.
    """
    if not isinstance(error, RolewardError):
        raise TypeError(f"expected a typed failure, got {type(error)!r}")
    return (error.code.value, error.message, dict(error.details), error.retryable)


def _numeric_leaves(value: object, *, path: str = "") -> list[tuple[str, int | float]]:
    """Collect every numeric leaf of a JSON-shaped payload with its dotted path.

    Args:
        value: JSON-shaped value; mappings, sequences and primitives only.
        path: Dotted path of the value inside the payload.

    Returns:
        One `(path, number)` pair per numeric leaf, in document order.
    """
    found: list[tuple[str, int | float]] = []
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        for key, item in mapping.items():
            found.extend(_numeric_leaves(item, path=f"{path}.{key}" if path else str(key)))
    elif isinstance(value, list):
        sequence = cast(list[object], value)
        for index, item in enumerate(sequence):
            found.extend(_numeric_leaves(item, path=f"{path}[{index}]"))
    elif isinstance(value, int | float) and not isinstance(value, bool):
        found.append((path, value))
    return found


def _key_names(value: object) -> set[str]:
    """Collect every object key of a JSON-shaped payload.

    Args:
        value: JSON-shaped value.

    Returns:
        The set of key names found at any depth.
    """
    found: set[str] = set()
    if isinstance(value, dict):
        mapping = cast(dict[object, object], value)
        for key, item in mapping.items():
            found.add(str(key))
            found |= _key_names(item)
    elif isinstance(value, list):
        sequence = cast(list[object], value)
        for item in sequence:
            found |= _key_names(item)
    return found


@dataclass()
class RecordingReadinessStore:
    """A port fake that returns one fixed record set and records the cache writes.

    The fake is deliberately not SQLite: it proves the runtime fold depends only on the port's
    values and that the same values in a different order render the same report.

    Attributes:
        records: The record set the fold reads.
        readiness: The last readiness row the fake stored, if any.
        next_action: The last next-action row the fake stored, if any.
        readiness_written: How many readiness write calls the fake accepted.
    """

    records: ReadinessRecords
    readiness: StoredReadinessReport | None = None
    next_action: StoredNextActionReport | None = None
    readiness_written: int = 0
    next_action_written: int = 0

    def readiness_records(
        self, scope: Scope, plan_version: RecordVersion | None
    ) -> ReadinessRecords:
        """Return the fixed record set, ignoring the pinned version.

        Args:
            scope: Journey-scoped authorisation; unused by the fake.
            plan_version: Pinned plan version; unused by the fake.

        Returns:
            The fixed records.
        """
        del scope, plan_version
        return self.records

    def stored_readiness(
        self, scope: Scope, plan_id: str, plan_version: RecordVersion
    ) -> StoredReadinessReport | None:
        """Return the last stored readiness row when it matches the key.

        Args:
            scope: Journey-scoped authorisation; unused by the fake.
            plan_id: Plan the key names.
            plan_version: Plan version the key names.

        Returns:
            The stored row, or `None` when it covers another plan version.
        """
        del scope
        stored = self.readiness
        if stored is not None and (
            stored.report.plan_id == plan_id and stored.report.plan_version == plan_version
        ):
            return stored
        return None

    def store_readiness(
        self, scope: Scope, report: ReadinessReport, *, stored_at: datetime
    ) -> ReadinessReportWrite:
        """Record one readiness report as stored.

        Args:
            scope: Journey-scoped authorisation; unused by the fake.
            report: The folded report.
            stored_at: Commit instant.

        Returns:
            The stored row and `written=True`.
        """
        del scope
        stored = StoredReadinessReport(
            report=report,
            content_hash=payload_content_hash(report.model_dump(mode="json")),
            updated_at=stored_at,
        )
        self.readiness = stored
        self.readiness_written += 1
        return ReadinessReportWrite(stored=stored, written=True)

    def stored_next_action(
        self, scope: Scope, plan_id: str, plan_version: RecordVersion
    ) -> StoredNextActionReport | None:
        """Return the last stored recommendation when it matches the key.

        Args:
            scope: Journey-scoped authorisation; unused by the fake.
            plan_id: Plan the key names.
            plan_version: Plan version the key names.

        Returns:
            The stored row, or `None` when it covers another plan version.
        """
        del scope
        stored = self.next_action
        if stored is not None and (
            stored.report.plan_id == plan_id and stored.report.plan_version == plan_version
        ):
            return stored
        return None

    def store_next_action(
        self, scope: Scope, report: NextActionReport, *, stored_at: datetime
    ) -> NextActionReportWrite:
        """Record one next-action report as stored.

        Args:
            scope: Journey-scoped authorisation; unused by the fake.
            report: The folded recommendation.
            stored_at: Commit instant.

        Returns:
            The stored row and `written=True`.
        """
        del scope
        stored = StoredNextActionReport(
            report=report,
            content_hash=payload_content_hash(report.model_dump(mode="json")),
            updated_at=stored_at,
        )
        self.next_action = stored
        self.next_action_written += 1
        return NextActionReportWrite(stored=stored, written=True)


def _coverage_requirements(requirement_id: str, skills: Sequence[SkillId]) -> RequirementCoverage:
    """Build one hand-made partial coverage row for the recommendation-order tests.

    Args:
        requirement_id: `requirement:<uuid7>` identifier.
        skills: Canonical skills the requirement maps to.

    Returns:
        A partial coverage row with one objective identifier per skill and no evidence, so the
        ordering test controls the gap without depending on a stored projection.
    """
    requirement = _requirement(
        requirement_id,
        priority=RequirementPriority.ESSENTIAL,
        skills=tuple(skills),
    )
    objective_by_skill = {SKILL_API: OBJECTIVE_API, SKILL_CSHARP: OBJECTIVE_CSHARP}
    return RequirementCoverage(
        requirement=requirement,
        coverage=ReadinessCoverage.PARTIAL,
        objective_ids=tuple(
            objective_by_skill[skill_id] for skill_id in skills if skill_id in objective_by_skill
        ),
    )


# ---------------------------------------------------------------------------------------------
# The denominator: explicit requirements only, with inferred topics beside it.
# ---------------------------------------------------------------------------------------------


def test_the_denominator_counts_explicit_requirements_and_separates_inferred_topics(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """A report counts every explicit requirement once and never counts an inferred topic."""
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    split = split_requirements(scenario.requirements)

    assert [item.requirement_id for item in report.items] == [
        requirement.id for requirement in split.denominator
    ]
    assert REQUIREMENT_INFERRED not in {item.requirement_id for item in report.items}
    assert REQUIREMENT_REJECTED not in {item.requirement_id for item in report.items}
    assert [topic.id for topic in split.inferred_topics] == [REQUIREMENT_INFERRED]
    assert len(report.items) == 5
    assert {item.priority for item in report.items} == {
        RequirementPriority.ESSENTIAL,
        RequirementPriority.DESIRABLE,
    }
    assert sum(1 for item in report.items if item.priority is RequirementPriority.ESSENTIAL) == 3
    assert sum(1 for item in report.items if item.priority is RequirementPriority.DESIRABLE) == 2


def test_a_job_with_only_inferred_topics_has_no_readiness_denominator(
    scenario: Scenario,
    scope: Scope,
) -> None:
    """Inferred topics are reported separately, so they cannot form a readiness denominator."""
    records = ReadinessRecords(
        watermark=BASE_WATERMARK,
        plan=scenario.plan,
        requirements=(
            _requirement(
                REQUIREMENT_INFERRED,
                basis=RequirementBasis.INFERRED,
                priority=RequirementPriority.UNCERTAIN,
                skills=(SKILL_API,),
            ),
        ),
        objectives=scenario.objectives,
        projections=(),
    )
    store = RecordingReadinessStore(records=records)

    with pytest.raises(ValidationFailure) as raised:
        get_readiness(scope, _readiness_payload(), store=store, clock=lambda: FIXED_TIME)

    assert raised.value.code is ErrorCode.POLICY_REJECTED
    assert store.readiness_written == 0
    recommendation = get_next_action(
        scope, _next_action_payload(), store=store, clock=lambda: FIXED_TIME
    )
    assert recommendation.next_action is not None
    assert recommendation.next_action.activity_id == ACTIVITY_CORE


def test_inferred_topics_and_a_rejected_requirement_are_never_denominator_rows() -> None:
    """The split returns inferred topics separately and drops a rejected extraction entirely."""
    requirements = (
        _requirement(REQUIREMENT_ADEQUATE, skills=(SKILL_API,)),
        _requirement(
            REQUIREMENT_INFERRED,
            basis=RequirementBasis.INFERRED,
            priority=RequirementPriority.UNCERTAIN,
            skills=(SKILL_API,),
        ),
        _requirement(
            REQUIREMENT_REJECTED,
            basis=RequirementBasis.INFERRED,
            skills=(SKILL_API,),
            review_status=KnowledgeStatus.REJECTED,
        ),
    )

    split = split_requirements(requirements)

    assert [row.id for row in split.denominator] == [REQUIREMENT_ADEQUATE]
    assert [row.id for row in split.inferred_topics] == [REQUIREMENT_INFERRED]
    assert REQUIREMENT_REJECTED not in {
        row.id for row in (*split.denominator, *split.inferred_topics)
    }


# ---------------------------------------------------------------------------------------------
# The coverage truth table, folded without storage.
# ---------------------------------------------------------------------------------------------


def test_adequate_needs_a_scope_that_demonstrates_every_required_objective() -> None:
    """One projection that demonstrates the essential objective makes the requirement adequate."""
    requirement = _requirement(REQUIREMENT_ADEQUATE, skills=(SKILL_API,))
    objective = _objective(OBJECTIVE_API, SKILL_API, essential=True)
    projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.DEMONSTRATED,
        required=(OBJECTIVE_API,),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
    )

    coverage = requirement_coverage(requirement, (objective,), (projection,))

    assert coverage.coverage is ReadinessCoverage.ADEQUATE
    assert coverage.evidence_ids == (EVIDENCE_SUPPORT,)
    assert coverage.demonstrated_objective_ids == (OBJECTIVE_API,)
    assert coverage.missing_objective_ids == ()
    assert coverage.adequate_scopes == (SCOPE_APPLY,)
    assert coverage.needs_review is False


def test_partial_when_some_required_objectives_lack_a_demonstration() -> None:
    """Some accepted evidence with a missing required objective is partial, never adequate."""
    requirement = _requirement(REQUIREMENT_PARTIAL, skills=(SKILL_API,))
    objectives = (
        _objective(OBJECTIVE_API, SKILL_API, essential=True),
        _objective(OBJECTIVE_SECOND, SKILL_API, essential=True),
    )
    projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.PRACTISING,
        required=(OBJECTIVE_API, OBJECTIVE_SECOND),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
    )

    coverage = requirement_coverage(requirement, objectives, (projection,))

    assert coverage.coverage is ReadinessCoverage.PARTIAL
    assert coverage.missing_objective_ids == (OBJECTIVE_SECOND,)
    assert coverage.demonstrated_objective_ids == (OBJECTIVE_API,)


def test_adequate_cannot_be_assembled_from_two_scope_specific_projections() -> None:
    """Two scopes that each demonstrate half the required set are partial, not adequate."""
    requirement = _requirement(REQUIREMENT_ADEQUATE, skills=(SKILL_API,))
    objectives = (
        _objective(OBJECTIVE_API, SKILL_API, essential=True),
        _objective(OBJECTIVE_SECOND, SKILL_API, essential=True),
    )
    first = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.DEMONSTRATED,
        required=(OBJECTIVE_API,),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
    )
    second = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_SECOND,
        state=SkillState.DEMONSTRATED,
        required=(OBJECTIVE_SECOND,),
        demonstrated=(OBJECTIVE_SECOND,),
        evidence=(EVIDENCE_PRACTICE,),
    )

    coverage = requirement_coverage(requirement, objectives, (first, second))

    assert coverage.coverage is ReadinessCoverage.PARTIAL
    assert coverage.adequate_scopes == ()
    assert set(coverage.scopes) == {SCOPE_APPLY, SCOPE_SECOND}


def test_review_flags_a_demonstrated_requirement_and_caps_it_at_partial() -> None:
    """A disputed projection is flagged and never counted as adequate, despite its evidence."""
    requirement = _requirement(REQUIREMENT_ADEQUATE, skills=(SKILL_API,))
    objective = _objective(OBJECTIVE_API, SKILL_API, essential=True)
    projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.NEEDS_REVIEW,
        required=(OBJECTIVE_API,),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
        conflict_evidence=(EVIDENCE_CONFLICT,),
    )

    coverage = requirement_coverage(requirement, (objective,), (projection,))

    assert coverage.coverage is ReadinessCoverage.PARTIAL
    assert coverage.needs_review is True
    assert coverage.review_evidence_ids == (EVIDENCE_CONFLICT,)
    assert "review" in coverage.reason


def test_review_without_supporting_evidence_is_missing_with_the_flag() -> None:
    """A review that leaves no supporting record is missing, flagged and carries no evidence."""
    requirement = _requirement(REQUIREMENT_ADEQUATE, skills=(SKILL_API,))
    objective = _objective(OBJECTIVE_API, SKILL_API, essential=True)
    projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.NEEDS_REVIEW,
        required=(OBJECTIVE_API,),
        demonstrated=(),
        evidence=(),
        conflict_evidence=(EVIDENCE_CONFLICT,),
    )

    coverage = requirement_coverage(requirement, (objective,), (projection,))

    assert coverage.coverage is ReadinessCoverage.MISSING
    assert coverage.needs_review is True
    assert coverage.evidence_ids == ()
    assert coverage.review_evidence_ids == (EVIDENCE_CONFLICT,)


def test_unknown_mapping_is_missing_never_adequate() -> None:
    """A requirement mapping no skill is missing with no records, whatever else exists."""
    requirement = _requirement(REQUIREMENT_EMPTY, skills=())
    objective = _objective(OBJECTIVE_API, SKILL_API, essential=True)
    projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.DEMONSTRATED,
        required=(OBJECTIVE_API,),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
    )

    coverage = requirement_coverage(requirement, (objective,), (projection,))

    assert coverage.coverage is ReadinessCoverage.MISSING
    assert coverage.evidence_ids == ()
    assert coverage.objective_ids == ()
    assert coverage.reason.startswith("Coverage is missing")
    assert ReadinessCoverage.ADEQUATE not in {coverage.coverage}


def test_a_mapping_with_no_projection_is_missing_and_names_the_uncovered_skill() -> None:
    """A known skill with no stored projection has unknown coverage, so it is missing."""
    requirement = _requirement(REQUIREMENT_UNKNOWN, skills=(SKILL_UNMAPPED,))
    objective = _objective("objective:postgres-operations", SKILL_UNMAPPED, essential=True)

    coverage = requirement_coverage(requirement, (objective,), ())

    assert coverage.coverage is ReadinessCoverage.MISSING
    assert coverage.uncovered_skill_ids == (SKILL_UNMAPPED,)
    assert coverage.evidence_ids == ()
    assert "no stored skill projection" in coverage.reason


def test_a_projection_with_no_evidence_is_missing_not_familiar() -> None:
    """A not-assessed projection demonstrates nothing, so it supports no coverage."""
    requirement = _requirement(REQUIREMENT_MISSING, skills=(SKILL_IDEMPOTENCY,))
    objective = _objective(OBJECTIVE_IDEMPOTENCY, SKILL_IDEMPOTENCY, essential=True)
    projection = _projection(
        skill_id=SKILL_IDEMPOTENCY,
        scope_name=SCOPE_IDEMPOTENCY,
        state=SkillState.NOT_ASSESSED,
        required=(OBJECTIVE_IDEMPOTENCY,),
        demonstrated=(),
        evidence=(),
    )

    coverage = requirement_coverage(requirement, (objective,), (projection,))

    assert coverage.coverage is ReadinessCoverage.MISSING
    assert coverage.evidence_ids == ()
    assert coverage.missing_objective_ids == (OBJECTIVE_IDEMPOTENCY,)


def test_documented_familiarity_is_partial_and_never_adequate() -> None:
    """A CV-style supporting record is evidence of part of the requirement, not of mastery."""
    requirement = _requirement(REQUIREMENT_PARTIAL, skills=(SKILL_CSHARP,))
    objective = _objective(OBJECTIVE_CSHARP, SKILL_CSHARP, essential=True)
    projection = _projection(
        skill_id=SKILL_CSHARP,
        scope_name=SCOPE_CSHARP,
        state=SkillState.FAMILIAR,
        required=(OBJECTIVE_CSHARP,),
        demonstrated=(),
        evidence=(EVIDENCE_PRACTICE,),
    )

    coverage = requirement_coverage(requirement, (objective,), (projection,))

    assert coverage.coverage is ReadinessCoverage.PARTIAL
    assert coverage.evidence_ids == (EVIDENCE_PRACTICE,)
    assert coverage.demonstrated_objective_ids == ()


def test_a_multi_skill_requirement_is_adequate_only_when_every_mapped_skill_is_covered() -> None:
    """A requirement spanning two skills needs both demonstrations; one is only partial."""
    requirement = _requirement(REQUIREMENT_ADEQUATE, skills=(SKILL_API, SKILL_CSHARP))
    objectives = (
        _objective(OBJECTIVE_API, SKILL_API, essential=True),
        _objective(OBJECTIVE_CSHARP, SKILL_CSHARP, essential=True),
    )
    api_projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.DEMONSTRATED,
        required=(OBJECTIVE_API,),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
    )
    csharp_projection = _projection(
        skill_id=SKILL_CSHARP,
        scope_name=SCOPE_CSHARP,
        state=SkillState.DEMONSTRATED,
        required=(OBJECTIVE_CSHARP,),
        demonstrated=(OBJECTIVE_CSHARP,),
        evidence=(EVIDENCE_PRACTICE,),
    )

    covered = requirement_coverage(requirement, objectives, (api_projection, csharp_projection))
    partial = requirement_coverage(requirement, objectives, (api_projection,))

    assert covered.coverage is ReadinessCoverage.ADEQUATE
    assert covered.evidence_ids == (EVIDENCE_SUPPORT, EVIDENCE_PRACTICE)
    assert partial.coverage is ReadinessCoverage.PARTIAL
    assert partial.uncovered_skill_ids == (SKILL_CSHARP,)


def test_a_plan_with_no_essential_objectives_requires_every_stored_objective() -> None:
    """Without an essential flag, a non-essential objective cannot leave the requirement partial."""
    requirement = _requirement(REQUIREMENT_PARTIAL, skills=(SKILL_API,))
    objectives = (
        _objective(OBJECTIVE_API, SKILL_API, essential=False),
        _objective(OBJECTIVE_SECOND, SKILL_API, essential=False),
    )
    projection = _projection(
        skill_id=SKILL_API,
        scope_name=SCOPE_APPLY,
        state=SkillState.PRACTISING,
        required=(OBJECTIVE_API, OBJECTIVE_SECOND),
        demonstrated=(OBJECTIVE_API,),
        evidence=(EVIDENCE_SUPPORT,),
    )

    coverage = requirement_coverage(requirement, objectives, (projection,))

    assert coverage.coverage is ReadinessCoverage.PARTIAL
    assert coverage.missing_objective_ids == (OBJECTIVE_SECOND,)


# ---------------------------------------------------------------------------------------------
# The whole report: counts, review flags, watermark, determinism and no percentage.
# ---------------------------------------------------------------------------------------------


def test_a_replaced_postings_requirements_do_not_inflate_the_denominator(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """Only the snapshot the journey pins supplies the actual job's requirements."""
    real = readiness_store.readiness_records(scope, None)
    stale = _requirement(
        REQUIREMENT_STALE,
        priority=RequirementPriority.ESSENTIAL,
        skills=(SKILL_API,),
        snapshot_id=STALE_SNAPSHOT,
    )
    records = replace(real, requirements=(*real.requirements, stale))
    store = RecordingReadinessStore(records=records)

    report = get_readiness(scope, _readiness_payload(), store=store, clock=lambda: FIXED_TIME)
    split = split_requirements(real.requirements, job_snapshot_id=JOB_SNAPSHOT)

    assert real.job_snapshot_id == JOB_SNAPSHOT
    assert REQUIREMENT_STALE not in {item.requirement_id for item in report.items}
    assert REQUIREMENT_STALE not in {row.id for row in split.denominator}
    assert readiness_counts(report) == (1, 1, 3)


def test_report_counts_adequate_partial_and_missing_against_the_real_denominator(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """The report's counts match the accepted evidence and the actual requirement set."""
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )

    rows = {item.requirement_id: item for item in report.items}
    assert rows[REQUIREMENT_ADEQUATE].coverage is ReadinessCoverage.ADEQUATE
    assert rows[REQUIREMENT_PARTIAL].coverage is ReadinessCoverage.PARTIAL
    assert rows[REQUIREMENT_MISSING].coverage is ReadinessCoverage.MISSING
    assert rows[REQUIREMENT_UNKNOWN].coverage is ReadinessCoverage.MISSING
    assert rows[REQUIREMENT_EMPTY].coverage is ReadinessCoverage.MISSING
    assert readiness_counts(report) == (1, 1, 3)
    assert report.policy_version == EVIDENCE_POLICY_VERSION
    assert report.next_action is not None
    assert report.next_action.activity_id == ACTIVITY_IDEMPOTENCY
    assert report.narration is None


def test_an_unknown_mapping_serialises_as_missing_and_never_adequate(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """The unknown-mapping row is missing in the wire document; no adequate value appears."""
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    rows = {item.requirement_id: item for item in report.items}
    payload = rows[REQUIREMENT_UNKNOWN].model_dump(mode="json")

    assert payload["coverage"] == "missing"
    assert rows[REQUIREMENT_UNKNOWN].evidence_ids == ()
    assert set(_key_names(payload)) >= {"coverage", "requirement_id", "reason"}
    assert payload["coverage"] != ReadinessCoverage.ADEQUATE.value


def test_a_review_row_is_flagged_and_never_adequate_in_the_report(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
    projection_store: SqliteProjectionStore,
) -> None:
    """A review replaces the clean projection and the row is flagged as disputed."""
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_API,
            scope_name=SCOPE_APPLY,
            state=SkillState.NEEDS_REVIEW,
            required=(OBJECTIVE_API,),
            demonstrated=(OBJECTIVE_API,),
            evidence=(EVIDENCE_SUPPORT,),
            conflict_evidence=(EVIDENCE_CONFLICT,),
        ),
    )
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    row = next(item for item in report.items if item.requirement_id == REQUIREMENT_ADEQUATE)

    assert row.needs_review is True
    assert row.coverage is ReadinessCoverage.PARTIAL
    assert EVIDENCE_CONFLICT not in row.evidence_ids
    assert "review" in row.reason


def test_no_percentage_probability_score_or_hiring_likelihood_is_representable(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """The serialised report carries no score-like key, term or float value."""
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    payload = report.model_dump(mode="json")
    text = json.dumps(payload, sort_keys=True).lower()

    assert set(ReadinessReport.model_fields) == {
        "schema_version",
        "plan_id",
        "plan_version",
        "policy_version",
        "watermark",
        "items",
        "next_action",
        "narration",
    }
    assert {member.value for member in ReadinessCoverage} == {"adequate", "partial", "missing"}
    for term in FORBIDDEN_REPORT_TERMS:
        assert term not in text
    assert all(isinstance(number, int) for _, number in _numeric_leaves(payload))
    assert not {
        name
        for name in _key_names(payload)
        if any(term in name.lower() for term in FORBIDDEN_REPORT_TERMS)
    }


def test_the_readiness_report_records_the_journal_head_and_is_stored_at_that_watermark(
    scenario: Scenario,
    engine: Engine,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """The report stamps the event head its inputs were read at, and the cache row agrees."""
    _append_event(engine, scope, "event:0190f3a0-0000-7000-8000-000000009062")
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    stored = readiness_store.stored_readiness(scope, PLAN, PLAN_VERSION)

    assert _head(engine, scope) == 2
    assert report.watermark == 2
    assert stored is not None
    assert stored.report.watermark == 2
    assert stored.content_hash == payload_content_hash(report.model_dump(mode="json"))


def test_the_same_records_render_byte_identical_reports_whatever_order_the_port_returns(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """The fold sorts its port inputs; a reversed record set renders the same bytes."""
    report = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    records = ReadinessRecords(
        watermark=BASE_WATERMARK,
        plan=scenario.plan,
        requirements=scenario.requirements,
        objectives=scenario.objectives,
        projections=tuple(
            _projection(
                skill_id=skill_id,
                scope_name=scope_name,
                state=state,
                required=required,
                demonstrated=demonstrated,
                evidence=evidence,
            )
            for skill_id, scope_name, state, required, demonstrated, evidence in (
                (
                    SKILL_API,
                    SCOPE_APPLY,
                    SkillState.DEMONSTRATED,
                    (OBJECTIVE_API,),
                    (OBJECTIVE_API,),
                    (EVIDENCE_SUPPORT,),
                ),
                (
                    SKILL_CSHARP,
                    SCOPE_CSHARP,
                    SkillState.PRACTISING,
                    (OBJECTIVE_CSHARP,),
                    (),
                    (EVIDENCE_PRACTICE,),
                ),
                (
                    SKILL_IDEMPOTENCY,
                    SCOPE_IDEMPOTENCY,
                    SkillState.NOT_ASSESSED,
                    (OBJECTIVE_IDEMPOTENCY,),
                    (),
                    (),
                ),
            )
        ),
    )
    forward = RecordingReadinessStore(records=records)
    reversed_records = replace(
        records,
        requirements=tuple(reversed(records.requirements)),
        objectives=tuple(reversed(records.objectives)),
        projections=tuple(reversed(records.projections)),
    )
    backward = RecordingReadinessStore(records=reversed_records)

    forward_report = get_readiness(
        scope, _readiness_payload(), store=forward, clock=lambda: FIXED_TIME
    )
    backward_report = get_readiness(
        scope, _readiness_payload(), store=backward, clock=lambda: FIXED_TIME
    )

    assert forward_report.model_dump_json() == report.model_dump_json()
    assert backward_report.model_dump_json() == report.model_dump_json()


def test_a_replayed_readiness_report_writes_no_second_cache_version(
    scenario: Scenario,
    engine: Engine,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """Two folds of one record set store one row and leave its update instant untouched."""
    first = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    second = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: LATER_TIME,
    )
    stored = readiness_store.stored_readiness(scope, PLAN, PLAN_VERSION)
    replay = readiness_store.store_readiness(scope, second, stored_at=LATER_TIME)

    assert first.model_dump_json() == second.model_dump_json()
    assert stored is not None
    assert stored.updated_at == FIXED_TIME
    assert replay.written is False
    assert replay.stored.updated_at == FIXED_TIME
    assert _projection_count(engine, READINESS_PROJECTION_KIND) == 1


# ---------------------------------------------------------------------------------------------
# The next action: branch order, determinism, no plan change and scope.
# ---------------------------------------------------------------------------------------------


def test_a_material_review_is_recommended_first(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
    projection_store: SqliteProjectionStore,
) -> None:
    """The review branch outranks a missing essential requirement with a later activity."""
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_API,
            scope_name=SCOPE_APPLY,
            state=SkillState.NEEDS_REVIEW,
            required=(OBJECTIVE_API,),
            demonstrated=(OBJECTIVE_API,),
            evidence=(EVIDENCE_SUPPORT,),
            conflict_evidence=(EVIDENCE_CONFLICT,),
        ),
    )
    report = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )

    action = report.next_action
    assert action is not None
    assert action.activity_id == ACTIVITY_CORE
    assert action.reason.startswith(f"Activity {ACTIVITY_CORE} in week 1 is next")
    assert f"skill {SKILL_API}" in action.reason
    assert SCOPE_APPLY in action.reason
    assert EVIDENCE_CONFLICT in action.reason
    assert action.evidence_ids == (EVIDENCE_CONFLICT,)


def test_a_missing_essential_requirement_is_recommended_before_a_partial_one(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """With no review to resolve, the earliest activity for a missing essential requirement wins."""
    report = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )

    action = report.next_action
    assert action is not None
    assert action.activity_id == ACTIVITY_IDEMPOTENCY
    assert REQUIREMENT_MISSING in action.reason
    assert OBJECTIVE_IDEMPOTENCY in action.reason
    assert "essential requirement" in action.reason


def test_the_smallest_partial_gap_is_recommended_when_no_essential_requirement_is_missing(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
    projection_store: SqliteProjectionStore,
) -> None:
    """Once the essential missing requirement is demonstrated, the partial row is next."""
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_IDEMPOTENCY,
            scope_name=SCOPE_IDEMPOTENCY,
            state=SkillState.DEMONSTRATED,
            required=(OBJECTIVE_IDEMPOTENCY,),
            demonstrated=(OBJECTIVE_IDEMPOTENCY,),
            evidence=(EVIDENCE_PRACTICE,),
        ),
    )
    report = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )

    action = report.next_action
    assert action is not None
    assert action.activity_id == ACTIVITY_CSHARP
    assert REQUIREMENT_PARTIAL in action.reason
    assert "smallest remaining gap" in action.reason


def test_the_earliest_unfinished_scheduled_activity_is_the_last_branch(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
    projection_store: SqliteProjectionStore,
) -> None:
    """With no reviewed, missing or partial row, the earliest unfinished activity is next."""
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_IDEMPOTENCY,
            scope_name=SCOPE_IDEMPOTENCY,
            state=SkillState.DEMONSTRATED,
            required=(OBJECTIVE_IDEMPOTENCY,),
            demonstrated=(OBJECTIVE_IDEMPOTENCY,),
            evidence=(EVIDENCE_PRACTICE,),
        ),
    )
    _store_projection(
        projection_store,
        scope,
        _projection(
            skill_id=SKILL_CSHARP,
            scope_name=SCOPE_CSHARP,
            state=SkillState.DEMONSTRATED,
            required=(OBJECTIVE_CSHARP,),
            demonstrated=(OBJECTIVE_CSHARP,),
            evidence=(EVIDENCE_PRACTICE,),
        ),
    )
    report = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )

    action = report.next_action
    assert action is not None
    assert action.activity_id == ACTIVITY_SECOND
    assert OBJECTIVE_SECOND in action.reason
    assert "not yet demonstrated" in action.reason


def test_no_action_is_returned_when_every_scheduled_objective_is_demonstrated(
    scenario: Scenario,
    scope: Scope,
    readiness_store: ReadinessStore,
    projection_store: SqliteProjectionStore,
) -> None:
    """A plan whose objectives are all demonstrated honestly recommends nothing."""
    for skill_id, scope_name, objective_id, evidence_id in (
        (SKILL_IDEMPOTENCY, SCOPE_IDEMPOTENCY, OBJECTIVE_IDEMPOTENCY, EVIDENCE_PRACTICE),
        (SKILL_CSHARP, SCOPE_CSHARP, OBJECTIVE_CSHARP, EVIDENCE_PRACTICE),
        (SKILL_API, SCOPE_SECOND, OBJECTIVE_SECOND, EVIDENCE_SUPPORT),
    ):
        _store_projection(
            projection_store,
            scope,
            _projection(
                skill_id=skill_id,
                scope_name=scope_name,
                state=SkillState.DEMONSTRATED,
                required=(objective_id,),
                demonstrated=(objective_id,),
                evidence=(evidence_id,),
            ),
        )
    report = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )
    readiness = get_readiness(
        scope, _readiness_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )

    assert report.next_action is None
    assert readiness.next_action is None
    assert report.plan_id == PLAN
    assert report.plan_version == PLAN_VERSION
    assert report.watermark == BASE_WATERMARK


def test_partial_recommendations_order_by_gap_priority_then_identifier() -> None:
    """The smallest gap wins; equal gaps prefer the essential row, then the earlier identifier."""
    plan = _plan(PLAN_VERSION, state=PlanApprovalState.APPROVED)
    objectives = (
        _objective(OBJECTIVE_API, SKILL_API, essential=True),
        _objective(OBJECTIVE_CSHARP, SKILL_CSHARP, essential=True),
    )
    big = replace(
        _coverage_requirements(REQUIREMENT_PARTIAL, (SKILL_API,)),
        missing_objective_ids=(OBJECTIVE_SECOND, OBJECTIVE_API),
    )
    small = replace(
        _coverage_requirements(REQUIREMENT_ADEQUATE, (SKILL_CSHARP,)),
        missing_objective_ids=(OBJECTIVE_CSHARP,),
    )

    by_gap = recommend_next_action(plan, (big, small), objectives, ())

    assert by_gap is not None
    assert by_gap.activity_id == ACTIVITY_CSHARP
    assert REQUIREMENT_ADEQUATE in by_gap.reason
    assert "smallest remaining gap (1 record" in by_gap.reason

    # The essential row's identifier sorts later than the desirable one, so choosing it proves the
    # priority tie-break rather than an accident of identifier order.
    essential = replace(
        _coverage_requirements(REQUIREMENT_PARTIAL, (SKILL_API,)),
        missing_objective_ids=(OBJECTIVE_API,),
    )
    desirable = replace(
        _coverage_requirements(REQUIREMENT_ADEQUATE, (SKILL_CSHARP,)),
        missing_objective_ids=(OBJECTIVE_CSHARP,),
        requirement=_requirement(
            REQUIREMENT_ADEQUATE,
            priority=RequirementPriority.DESIRABLE,
            skills=(SKILL_CSHARP,),
        ),
    )

    by_priority = recommend_next_action(plan, (essential, desirable), objectives, ())

    assert by_priority is not None
    assert by_priority.activity_id == ACTIVITY_CORE
    assert REQUIREMENT_PARTIAL in by_priority.reason

    # Equal gaps and equal priority leave the earlier identifier, which maps to the second
    # activity. This is the last tie-break in the published order.
    earlier = replace(
        _coverage_requirements(REQUIREMENT_ADEQUATE, (SKILL_CSHARP,)),
        missing_objective_ids=(OBJECTIVE_CSHARP,),
    )
    later = replace(
        _coverage_requirements(REQUIREMENT_PARTIAL, (SKILL_API,)),
        missing_objective_ids=(OBJECTIVE_API,),
    )

    by_identifier = recommend_next_action(plan, (earlier, later), objectives, ())

    assert by_identifier is not None
    assert by_identifier.activity_id == ACTIVITY_CSHARP
    assert REQUIREMENT_ADEQUATE in by_identifier.reason


def test_next_action_bytes_and_cache_are_deterministic_and_leave_the_plan_alone(
    scenario: Scenario,
    engine: Engine,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """Two calls agree byte for byte, write one cache row and change no authoritative record."""
    before_plans = _record_count(engine, RecordType.PLAN)
    before_activities = _record_count(engine, RecordType.ACTIVITY)
    first = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
    )
    second = get_next_action(
        scope, _next_action_payload(), store=readiness_store, clock=lambda: LATER_TIME
    )
    stored = readiness_store.stored_next_action(scope, PLAN, PLAN_VERSION)

    assert first.model_dump_json() == second.model_dump_json()
    assert stored is not None
    assert stored.updated_at == FIXED_TIME
    assert _projection_count(engine, NEXT_ACTION_PROJECTION_KIND) == 1
    assert _record_count(engine, RecordType.PLAN) == before_plans
    assert _record_count(engine, RecordType.ACTIVITY) == before_activities
    assert _head(engine, scope) == BASE_WATERMARK


def test_readiness_and_next_action_never_change_the_plan_or_write_an_activity_record(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """Both operations read the plan and write derived rows only, never a record version."""
    before = records.read(scope, PLAN)
    before_pointer = _active_plan_pointer(engine, scope)
    before_records = _record_count(engine, RecordType.REQUIREMENT)
    before_projects = _record_count(engine, RecordType.OBJECTIVE)
    get_readiness(scope, _readiness_payload(), store=readiness_store, clock=lambda: FIXED_TIME)
    get_next_action(scope, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME)
    after = records.read(scope, PLAN)
    after_pointer = _active_plan_pointer(engine, scope)

    assert after.version == before.version
    assert after.payload == before.payload
    assert after.content_hash == before.content_hash
    assert after_pointer == before_pointer
    assert _record_count(engine, RecordType.REQUIREMENT) == before_records
    assert _record_count(engine, RecordType.OBJECTIVE) == before_projects
    assert _record_count(engine, RecordType.ACTIVITY) == 0


def test_a_proposed_plan_version_is_refused_and_never_approved(
    scenario: Scenario,
    engine: Engine,
    records: SqliteRecordStore,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """A draft version is refused with POLICY_REJECTED before a cache row can be written."""
    before = records.read(scope, PLAN, version=DRAFT_VERSION)

    with pytest.raises(PermissionFailure) as raised:
        get_readiness(
            scope,
            _readiness_payload(DRAFT_VERSION),
            store=readiness_store,
            clock=lambda: FIXED_TIME,
        )

    assert raised.value.code is ErrorCode.POLICY_REJECTED
    after = records.read(scope, PLAN, version=DRAFT_VERSION)
    assert after.payload == before.payload
    # The record store decodes a `RecordType.PLAN` row through its registered model, so the payload
    # of this read is the frozen `PlanVersion` whose approval state the row stores.
    assert cast("PlanVersion", after.payload).approval_state is PlanApprovalState.PROPOSED
    assert readiness_store.stored_readiness(scope, PLAN, PLAN_VERSION) is None
    assert _projection_count(engine, READINESS_PROJECTION_KIND) == 0


def test_a_foreign_journey_is_denied_identically_to_a_missing_one(
    readiness_store: ReadinessStore,
    scenario: Scenario,
) -> None:
    """A journey of another owner and an absent journey answer with the same typed failure."""
    del scenario
    foreign = Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY)
    missing = Scope(owner_id=OWNER, journey_id=MISSING_JOURNEY)

    with pytest.raises(NotFoundFailure) as foreign_error:
        get_next_action(
            foreign, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
        )
    with pytest.raises(NotFoundFailure) as missing_error:
        get_next_action(
            missing, _next_action_payload(), store=readiness_store, clock=lambda: FIXED_TIME
        )

    assert _failure(foreign_error.value) == _failure(missing_error.value)
    assert readiness_store.stored_next_action(foreign, OTHER_PLAN, 1) is None


def test_a_stale_cache_write_is_refused_instead_of_rewinding_the_watermark(
    scenario: Scenario,
    engine: Engine,
    scope: Scope,
    readiness_store: ReadinessStore,
) -> None:
    """A report built at an older event head never replaces a newer stored projection."""
    newer = get_readiness(
        scope,
        _readiness_payload(),
        store=readiness_store,
        clock=lambda: FIXED_TIME,
    )
    older = newer.model_copy(update={"watermark": 0})

    with pytest.raises(ConflictFailure) as raised:
        readiness_store.store_readiness(scope, older, stored_at=LATER_TIME)

    assert raised.value.code is ErrorCode.STALE_VERSION
    stored = readiness_store.stored_readiness(scope, PLAN, PLAN_VERSION)
    assert stored is not None
    assert stored.report.watermark == newer.watermark
    assert _projection_count(engine, READINESS_PROJECTION_KIND) == 1


# ---------------------------------------------------------------------------------------------
# Purity: the runtime makes no clock, randomness, identifier or output call of its own.
# ---------------------------------------------------------------------------------------------


def test_the_readiness_runtime_is_pure_and_offline() -> None:
    """The module defines both operations and imports or calls none of the forbidden names."""
    source = READINESS_MODULE_PATH.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(READINESS_MODULE_PATH))
    defined = {
        node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    assert {"get_readiness", "get_next_action", "recommend_next_action"} <= defined
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = ""
            if isinstance(node.func, ast.Attribute):
                name = node.func.attr
            elif isinstance(node.func, ast.Name):
                name = node.func.id
            assert name not in FORBIDDEN_CALLS, f"{READINESS_MODULE_PATH} calls {name}"
        elif isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] not in FORBIDDEN_IMPORT_ROOTS
                assert not alias.name.startswith("roleward.adapters")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            assert module.split(".")[0] not in FORBIDDEN_IMPORT_ROOTS
            assert not module.startswith("roleward.adapters")
