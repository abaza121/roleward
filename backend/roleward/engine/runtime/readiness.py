"""Project per-requirement readiness coverage and one next scheduled action (I4.05).

Engine Spec §5.4 fixes the vocabulary this module reports: readiness uses `adequate`, `partial`
and `missing` for requirement coverage "with an additional review flag", the core denominator is
"actual job requirements" while "inferred preparation topics are reported separately", and the
result carries counts, never a hiring probability. IDD §7.3 adds that "the LLM writes helpful
narrative and practice suggestions but cannot upgrade coverage without a valid evidence record"
and that an offered follow-up must come "with a clear reason" without silently rescheduling.

Four derivations happen here, and nothing else does.

**The denominator is the job's own requirements.** `split_requirements` separates the explicit
requirements the posting states from inferred preparation topics, restricts both sides to the job
snapshot the journey currently pins, and excludes a requirement the reviewer rejected. The inferred
topics are returned beside the denominator rather than inside it, so an inferred topic can never
inflate the count of requirement rows. Priority travels with each requirement unchanged: an
`uncertain` priority is reported as uncertain, never quietly promoted to essential.

**Coverage is folded from stored skill projections.** `requirement_coverage` maps one requirement
to the objective records and projection rows of its `mapped_skill_ids`; the projection rows are
I4.03's stored `SkillStateProjection` payloads, so the fold consumes exactly the state the evidence
layer published rather than raw evidence. The truth table, strongest first:

============================  ==============================================================
Coverage                       Rule
============================  ==============================================================
`adequate`                    Every mapped skill has one stored projection at a stated scope
                              that demonstrates every required objective of the requirement at
                              that scope, and no contributing projection needs review.
`partial`                     Some accepted evidence supports the requirement — a demonstrated
                              objective, or a supporting record on a mapped skill — but the
                              requirement is not adequate, or a reviewed projection caps it.
`missing`                     The default: the requirement maps to no skill, no projection
                              supports it, or a reviewed projection has no supporting evidence
                              left. An unknown mapping is `missing`, never `adequate`.
============================  ==============================================================

The required objectives of one mapped skill are the essential objectives that address it; when
the plan flags none of them essential, every objective that addresses the skill is required, so a
desirable requirement's adequacy cannot rest on an arbitrary subset. An objective named only by a
projection's `required_objective_ids` has no stored record to state its essential flag, so it is
treated as required. Coverage is always at a scope: a demonstration at one projection scope
covers the requirement, and objectives demonstrated only across different scopes for the same
skill are `partial`, because no single scope demonstrates the requirement's set.

**Review is a flag, not a promotion.** A requirement whose contributing projection is
`needs_review` carries `needs_review=True` and is never reported `adequate`, even when its
objectives are listed as demonstrated: IDD §5.2 row 5 says material disagreement "prevents a
reliable conclusion". It stays `partial` while supporting evidence remains and `missing` when the
only record left is the contradiction. The rows keep the conflict's identifiers in their reason
so a learner can see which records disagree.

**The next action is deterministic and never a replan.** `recommend_next_action` follows the
Engine Spec §5.4 order for the prototype, in this exact sequence:

1. a material review that a scheduled activity can address (earliest activity),
2. an essential requirement with `missing` coverage that a scheduled activity advances
   (earliest activity),
3. the partly evidenced requirement with the smallest remaining gap that a scheduled activity
   advances (smallest gap, then priority, then identifier),
4. the earliest scheduled activity whose objectives are not all demonstrated.

Every choice is made over the approved plan's own week and activity order and the requirement's
own identifier, so two folds of one record set return the same action. The reason names the
requirement, objective, skill, projection scope or evidence record that decided it. The result
never moves an activity, edits the plan, approves a draft or writes an activity record: a
revision remains the separate, explicit `propose_revision`/`approve_plan` path.

No percentage, no probability
-----------------------------
The registered contracts carry identifiers, priorities, closed states, counts and evidence links.
`ReadinessReport` has no score, percentage or hiring-probability field, and this module computes
none: `readiness_counts` counts rows by coverage, which is the only aggregate a report produces.
A "chance of hiring" is not representable in the result at all (IDD §7.3; PRD US-15).

Persistence and determinism
---------------------------
`ReadinessStore` is the port X.10 implements over the `projections` table: one scoped read of the
approved plan version, the requirement and objective records and every stored skill projection
together with the journal head they were read at, plus the readiness and next-action cache rows
(plan §7.2). `SqliteReadinessStore` in `roleward.adapters.persistence.projections` is that
implementation. A report stamps the `events.event_seq` head its inputs were read at, and the same
records produce the same payload bytes and therefore the same stored content hash; a second
`get_readiness` writes no second version. Reports are derived state and never an authority: the
plan row, its activities and the requirement records are read only.

What this module does not do
----------------------------
It writes no SQL, opens no connection, mints no identifier, calls no model, reads no clock beyond
the injected one and never edits an authoritative record. It does not rebuild a skill projection
(I4.03 owns that fold), does not reclassify a gap, and does not propose, approve or schedule a
plan revision.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Protocol

from roleward.engine.contracts.assessment import (
    EventWatermark,
    NextAction,
    ReadinessCoverage,
    ReadinessItem,
    ReadinessReport,
)
from roleward.engine.contracts.enums import ErrorCode, SkillState
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION, EvidenceScope
from roleward.engine.contracts.ids import (
    EvidenceId,
    ObjectiveId,
    ObservationId,
    PlanId,
    RequirementId,
    SkillId,
    SourceId,
)
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanVersion,
)
from roleward.engine.contracts.requirements import (
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.evidence import SkillStateProjection
from roleward.engine.runtime.operation_registry import (
    GET_NEXT_ACTION,
    GET_READINESS,
    GetNextActionPayload,
    GetReadinessPayload,
    NextActionReport,
)
from roleward.engine.runtime.planning import require_approved_version

#: Value the `projections.kind` column holds for one stored readiness report (plan §7.2).
READINESS_PROJECTION_KIND: Final[str] = "readiness"

#: Value the `projections.kind` column holds for one stored next-action recommendation.
NEXT_ACTION_PROJECTION_KIND: Final[str] = "next_action"

#: First week number a plan uses; Engine Spec §5.2 numbers study weeks from one.
FIRST_WEEK: Final[int] = 1

#: Text a readiness report gives an unresolvable denominator.
NO_REQUIREMENT_DENOMINATOR_MESSAGE: Final[str] = (
    "the job snapshot states no explicit requirement, so there is no readiness denominator; "
    "inferred preparation topics are reported separately and never counted as requirements"
)

#: Rank of a priority for ordering recommendations, lowest first.
_PRIORITY_ORDER: Final[dict[RequirementPriority, int]] = {
    RequirementPriority.ESSENTIAL: 0,
    RequirementPriority.DESIRABLE: 1,
    RequirementPriority.UNCERTAIN: 2,
}


@dataclass(frozen=True, slots=True)
class RequirementSplit:
    """The job's explicit requirements and its inferred preparation topics, kept apart.

    Attributes:
        denominator: The actual job requirements — explicit requirements whose review status is
            not `rejected`. These are the rows a readiness report counts.
        inferred_topics: Inferred preparation topics, in identifier order. They are reported
            beside the denominator and never inflate it (I4.05; Engine Spec §5.4).
    """

    denominator: tuple[Requirement, ...]
    inferred_topics: tuple[Requirement, ...]


@dataclass(frozen=True, slots=True)
class ReadinessRecords:
    """Everything one readiness or next-action fold reads, at one journal watermark.

    A store returns this from one read transaction: the watermark is the scope's `events.event_seq`
    head, and every record below was committed at or below it. The plan is the exact approved plan
    version the request named, never "the latest draft".

    Attributes:
        watermark: Journal head the records were read at; zero for an empty journal.
        plan: Approved plan version whose activities a recommendation may name.
        requirements: Current requirement records of the journey, in identifier order.
        objectives: Current learning-objective records, in identifier order.
        projections: Current stored skill projections of the journey, ordered by skill and scope.
        job_snapshot_id: The job snapshot the journey currently points at, or `None` when it
            states none. A requirement stated against another snapshot is not the actual job's
            requirement and is excluded from the readiness denominator.
    """

    watermark: EventWatermark
    plan: PlanVersion
    requirements: tuple[Requirement, ...]
    objectives: tuple[LearningObjective, ...]
    projections: tuple[SkillStateProjection, ...]
    job_snapshot_id: SourceId | None = None


@dataclass(frozen=True, slots=True)
class RequirementCoverage:
    """Coverage of one requirement, with every record the conclusion rests on.

    The value is derived data, not a contract: the report row is built from it, and the
    recommendation order reads the gap it states. It carries identifiers and closed states only,
    so no proportion or score can be derived from it by accident.

    Attributes:
        requirement: Requirement the row covers.
        coverage: `adequate`, `partial` or `missing` (I4.05).
        evidence_ids: Supporting records behind the coverage, each once. Empty when missing.
        objective_ids: Objectives that address the requirement, each once.
        demonstrated_objective_ids: Objects a stored projection demonstrates at a stated scope.
        missing_objective_ids: Required objectives no projection demonstrates.
        uncovered_skill_ids: Mapped skills no stored projection or evidence supports.
        needs_review: True when a contributing projection is `needs_review`.
        review_evidence_ids: Conflicting evidence the review rests on, each once.
        review_observation_ids: Conflicting observations the review rests on, each once.
        scopes: Stated scopes of the contributing projections, in identifier order.
        adequate_scopes: Scopes at which a single projection demonstrates the requirement set.
        reason: One paragraph naming the records that decided the coverage.
    """

    requirement: Requirement
    coverage: ReadinessCoverage
    evidence_ids: tuple[EvidenceId, ...] = ()
    objective_ids: tuple[ObjectiveId, ...] = ()
    demonstrated_objective_ids: tuple[ObjectiveId, ...] = ()
    missing_objective_ids: tuple[ObjectiveId, ...] = ()
    uncovered_skill_ids: tuple[SkillId, ...] = ()
    needs_review: bool = False
    review_evidence_ids: tuple[EvidenceId, ...] = ()
    review_observation_ids: tuple[ObservationId, ...] = ()
    scopes: tuple[EvidenceScope, ...] = ()
    adequate_scopes: tuple[EvidenceScope, ...] = ()
    reason: str = ""

    @property
    def gap_size(self) -> int:
        """Return a deterministic measure of what is still missing.

        Returns:
            The number of required objectives no projection demonstrates plus the number of
            mapped skills nothing supports. Used only to order the `partial` recommendation
            branch — never reported as a score — so a requirement with an unmapped extra skill
            ranks after one whose gap is fully known.
        """
        return len(self.missing_objective_ids) + len(self.uncovered_skill_ids)


@dataclass(frozen=True, slots=True)
class _SkillCoverage:
    """Coverage of one mapped skill, before the requirement aggregates its skills.

    Attributes:
        skill_id: Canonical skill the requirement maps to.
        objective_ids: Objectives that address the skill, each once.
        required_objective_ids: Objectives that must be demonstrated at one scope.
        demonstrated_objective_ids: Objectives a projection demonstrates.
        evidence_ids: Supporting records on this skill.
        uncovered: True when no projection or evidence supports the skill at all.
        needs_review: True when any projection of the skill is `needs_review`.
        review_evidence_ids: Conflicting evidence the review rests on.
        review_observation_ids: Conflicting observations the review rests on.
        scopes: Stated scopes of the skill's current projections.
        adequate_scopes: Scopes where one projection demonstrates the required set.
        projection_count: Number of stored projections of the skill.
    """

    skill_id: SkillId
    objective_ids: tuple[ObjectiveId, ...]
    required_objective_ids: tuple[ObjectiveId, ...]
    demonstrated_objective_ids: tuple[ObjectiveId, ...]
    evidence_ids: tuple[EvidenceId, ...]
    uncovered: bool
    needs_review: bool
    review_evidence_ids: tuple[EvidenceId, ...]
    review_observation_ids: tuple[ObservationId, ...]
    scopes: tuple[EvidenceScope, ...]
    adequate_scopes: tuple[EvidenceScope, ...]
    projection_count: int

    @property
    def has_evidence(self) -> bool:
        """Report whether any accepted record supports this skill.

        Returns:
            True when a supporting record exists or a projection demonstrates an objective.
        """
        return bool(self.evidence_ids) or bool(self.demonstrated_objective_ids)


@dataclass(frozen=True, slots=True)
class StoredReadinessReport:
    """One stored readiness report, with its verified hash and update instant.

    Attributes:
        report: Decoded readiness report.
        content_hash: Stored SHA-256 of the report's canonical payload bytes.
        updated_at: Instant the row was last written, timezone-aware.
    """

    report: ReadinessReport
    content_hash: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ReadinessReportWrite:
    """Outcome of storing one readiness report.

    Attributes:
        stored: The row now visible for the plan version.
        written: True when this call inserted or replaced the row; False when the stored report
            already had this payload, which is what makes a replay write no second version.
    """

    stored: StoredReadinessReport
    written: bool


@dataclass(frozen=True, slots=True)
class StoredNextActionReport:
    """One stored next-action recommendation, with its verified hash and update instant.

    Attributes:
        report: Decoded recommendation pinned to a plan version and watermark.
        content_hash: Stored SHA-256 of the report's canonical payload bytes.
        updated_at: Instant the row was last written, timezone-aware.
    """

    report: NextActionReport
    content_hash: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class NextActionReportWrite:
    """Outcome of storing one next-action recommendation.

    Attributes:
        stored: The row now visible for the plan version.
        written: True when this call inserted or replaced the row; False on an identical replay.
    """

    stored: StoredNextActionReport
    written: bool


class ReadinessStore(Protocol):
    """The scoped reads and the two idempotent cache writes behind readiness (X.10: SQLite).

    The protocol lives in the engine so the runtime holds no SQL: `roleward.adapters.persistence.
    projections` implements it over the `projections` table plan §7.2 reserves for the skill,
    readiness and next-action views. Every method takes the caller's `Scope` first and applies it
    inside the statement it runs, and every one refuses an owner-scoped `Scope`, because these
    views belong to one journey.
    """

    def readiness_records(
        self, scope: Scope, plan_version: RecordVersion | None
    ) -> ReadinessRecords:
        """Read one approved plan version and every input a readiness fold consumes.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads nothing.
            plan_version: Exact approved plan version to read, or `None` for the journey's active
                version. The plan id comes from the journey's own active pointer, never from a
                payload.

        Returns:
            The journal head and the plan, requirements, objectives and stored skill projections,
            all read inside one transaction so the watermark covers exactly the inputs returned.

        Raises:
            ValueError: If the scope names no journey.
            NotFoundFailure: If the journey is not visible in the scope, holds no active plan, or
                holds no record at the requested plan version. A foreign journey and a missing one
                raise the identical failure.
            InvalidDocumentFailure: If a stored record no longer decodes as its contract, or a
                stored projection disagrees with its key, hash or watermark.
        """
        ...

    def stored_readiness(
        self, scope: Scope, plan_id: PlanId, plan_version: RecordVersion
    ) -> StoredReadinessReport | None:
        """Read the readiness cache row filed for one plan version, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            plan_id: `plan:<uuid7>` plan the report covers.
            plan_version: Exact approved plan version the report covers.

        Returns:
            The stored report with its re-verified hash and update instant, or `None` when this
            scope holds no readiness report for the key.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored payload no longer decodes as a readiness report,
                names another plan version, disagrees with its hash or watermark column.
        """
        ...

    def store_readiness(
        self, scope: Scope, report: ReadinessReport, *, stored_at: datetime
    ) -> ReadinessReportWrite:
        """File one readiness report under its plan version, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            report: The folded report; its own fields supply the watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An existing row with the same
            content hash is returned unchanged, so a replay writes no second version and does not
            touch `updated_at`.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` if the stored row was built at a newer watermark
                than this fold; derived state never moves back to an older journal head.
            InvalidDocumentFailure: If the row already stored cannot be decoded while comparing.
        """
        ...

    def stored_next_action(
        self, scope: Scope, plan_id: PlanId, plan_version: RecordVersion
    ) -> StoredNextActionReport | None:
        """Read the next-action cache row filed for one plan version, if any.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row.
            plan_id: `plan:<uuid7>` plan the recommendation comes from.
            plan_version: Exact approved plan version the recommendation was selected in.

        Returns:
            The stored recommendation with its re-verified hash and update instant, or `None`.

        Raises:
            ValueError: If the scope names no journey.
            InvalidDocumentFailure: If the stored payload no longer decodes, names another plan
                version, disagrees with its hash or watermark column.
        """
        ...

    def store_next_action(
        self, scope: Scope, report: NextActionReport, *, stored_at: datetime
    ) -> NextActionReportWrite:
        """File one next-action recommendation under its plan version, idempotently.

        Args:
            scope: Journey-scoped authorisation the row's columns are written from.
            report: The folded recommendation; its own fields supply the watermark and payload.
            stored_at: Commit instant supplied by the caller's clock; it must carry a timezone.

        Returns:
            The row now stored and whether this call wrote it. An identical replay writes nothing.

        Raises:
            ValueError: If the scope names no journey or `stored_at` is naive.
            NotFoundFailure: If the scope names a journey this owner does not have.
            ConflictFailure: `STALE_VERSION` when storage holds a newer watermark.
            InvalidDocumentFailure: If the row already stored cannot be decoded while comparing.
        """
        ...


def split_requirements(
    requirements: Sequence[Requirement],
    *,
    job_snapshot_id: SourceId | None = None,
) -> RequirementSplit:
    """Separate the readiness denominator from inferred preparation topics.

    Engine Spec §5.4 makes the core denominator the actual job requirements and reports inferred
    topics separately. The actual set is the requirement records stated against the job snapshot
    the journey currently points at: a requirement left over from a replaced posting is history,
    not part of the role being prepared for. A requirement the reviewer rejected is not an actual
    requirement either, so it belongs to neither side; a proposed or pending one is still counted,
    because silently shrinking the denominator while the extraction is reviewed would understate
    the role.

    Args:
        requirements: Current requirement records, in any order.
        job_snapshot_id: The journey's current `source:<uuid7>` job snapshot, or `None` when the
            journey pins no posting. With a pin, requirements of another snapshot are excluded.

    Returns:
        The explicit, non-rejected requirements of the pinned snapshot in identifier order and the
        inferred, non-rejected topics beside them. Neither side repeats a requirement.
    """
    ordered = tuple(sorted(requirements, key=_requirement_id))
    denominator = tuple(
        requirement
        for requirement in ordered
        if requirement.basis is RequirementBasis.EXPLICIT
        and requirement.review_status is not KnowledgeStatus.REJECTED
        and _in_job_snapshot(requirement, job_snapshot_id)
    )
    inferred = tuple(
        requirement
        for requirement in ordered
        if requirement.basis is RequirementBasis.INFERRED
        and requirement.review_status is not KnowledgeStatus.REJECTED
        and _in_job_snapshot(requirement, job_snapshot_id)
    )
    return RequirementSplit(denominator=denominator, inferred_topics=inferred)


def _in_job_snapshot(requirement: Requirement, job_snapshot_id: SourceId | None) -> bool:
    """Report whether a requirement belongs to the job snapshot the journey is preparing for.

    Args:
        requirement: Requirement record to test.
        job_snapshot_id: The journey's current job snapshot, or `None` when it pins none.

    Returns:
        True when no snapshot is pinned or the requirement cites the pinned snapshot. A requirement
        of another snapshot is history of an earlier posting and cannot form the current role's
        denominator.
    """
    return job_snapshot_id is None or requirement.snapshot_id == job_snapshot_id


def requirement_coverages(
    split: RequirementSplit,
    objectives: Sequence[LearningObjective],
    projections: Sequence[SkillStateProjection],
) -> tuple[RequirementCoverage, ...]:
    """Fold every denominator requirement into its coverage rows.

    Args:
        split: The separated denominator and inferred topics.
        objectives: Current objective records, in any order.
        projections: Current stored skill projections, in any order.

    Returns:
        One coverage row per denominator requirement, in requirement identifier order. The fold
        sorts its inputs first, so two callers holding the same records obtain the same rows
        whatever order the port returned them in.
    """
    ordered_objectives = tuple(sorted(objectives, key=_objective_id))
    ordered_projections = tuple(
        sorted(projections, key=lambda projection: (projection.skill_id, projection.scope))
    )
    return tuple(
        requirement_coverage(requirement, ordered_objectives, ordered_projections)
        for requirement in split.denominator
    )


def requirement_coverage(
    requirement: Requirement,
    objectives: Sequence[LearningObjective],
    projections: Sequence[SkillStateProjection],
) -> RequirementCoverage:
    """Fold one requirement's mapped skills into its coverage, without averaging anything.

    The rule is the module's truth table: adequacy needs a single projection scope that
    demonstrates every required objective of every mapped skill; partial needs some supporting
    evidence; missing is the default, including an unknown mapping. A `needs_review` projection
    flags the row and caps it below adequate, because a disputed state "prevents a reliable
    conclusion" (IDD §5.2 row 5).

    Args:
        requirement: Requirement whose coverage is folded. Its basis does not change the fold; the
            caller decides the denominator with `split_requirements`.
        objectives: Current objective records addressing the requirement's mapped skills.
        projections: Current stored skill projections of the same journey.

    Returns:
        The coverage row with its supporting, demonstrated and conflicting identifiers, its scopes
        and a one-paragraph reason. A requirement mapping no skill is `missing` with an empty
        record set, never an assumed demonstration.
    """
    skills = tuple(sorted(set(requirement.mapped_skill_ids)))
    if not skills:
        return RequirementCoverage(
            requirement=requirement,
            coverage=ReadinessCoverage.MISSING,
            reason=(
                f"Coverage is missing: requirement {requirement.id} maps to no reviewed skill, so "
                "its coverage is unknown and is never reported adequate."
            ),
        )
    skill_coverages = tuple(
        _skill_coverage(skill_id, objectives, projections) for skill_id in skills
    )
    return _aggregate_coverage(requirement, skill_coverages)


def readiness_items(coverages: Sequence[RequirementCoverage]) -> tuple[ReadinessItem, ...]:
    """Render one report row per coverage, in requirement identifier order.

    Args:
        coverages: Coverage rows produced by `requirement_coverages`.

    Returns:
        The contract rows the readiness report carries. Each row names its requirement, the
        recorded priority, the closed coverage state, the supporting evidence and objectives, the
        review flag and the reason.
    """
    return tuple(
        ReadinessItem(
            requirement_id=coverage.requirement.id,
            priority=coverage.requirement.priority,
            coverage=coverage.coverage,
            evidence_ids=coverage.evidence_ids,
            objective_ids=coverage.objective_ids,
            reason=coverage.reason,
            needs_review=coverage.needs_review,
        )
        for coverage in sorted(coverages, key=lambda row: row.requirement.id)
    )


def get_readiness(
    scope: Scope,
    payload: GetReadinessPayload,
    *,
    store: ReadinessStore,
    clock: Callable[[], datetime],
) -> ReadinessReport:
    """Fold and cache one deterministic readiness report for an approved plan version.

    The order is observable: refuse a caller defect, read every input at one watermark, refuse a
    plan that is still a draft, refuse a journey whose job states no explicit requirement, fold
    the rows, select the next action with the same rule `get_next_action` uses, then write the
    derived cache row once. No authoritative record is written at any point.

    Args:
        scope: Journey-scoped authorisation; a readiness report belongs to one journey.
        payload: The optional plan version to report on, or `None` for the active version.
        store: The readiness port the inputs are read through and the cache row is written through.
        clock: Callable returning the cache commit instant; it must be timezone-aware.

    Returns:
        The report with one row per explicit requirement, the deterministic next action, the
        evidence policy version and the journal head its inputs were read at. `narration` stays
        `None`: this operation calls no model, and no narrative can upgrade a row.

    Raises:
        ValueError: If the scope is not journey-scoped, the payload is not one
            `GetReadinessPayload`, or the clock is not callable or returns a naive instant.
        NotFoundFailure: If the journey holds no active plan or no record at the pinned version.
            A foreign journey, an unknown journey and an absent plan version answer identically.
        PermissionFailure: `POLICY_REJECTED` if the named plan version is not approved, so a
            draft can never be reported as the plan in force.
        ValidationFailure: `POLICY_REJECTED` when the job states no explicit requirement, because
            inferred topics cannot form the report's denominator.
        ConflictFailure: `STALE_VERSION` if storage already holds a readiness report at a newer
            watermark; the cache never moves backwards.
        InvalidDocumentFailure: If a stored input or cache row no longer decodes.
    """
    if scope.journey_id is None:
        raise ValueError("get_readiness needs a journey-scoped Scope")
    if type(payload) is not GetReadinessPayload:
        raise ValueError("get_readiness needs one GetReadinessPayload")

    records = store.readiness_records(scope, payload.plan_version)
    require_approved_version(records.plan)
    split = split_requirements(records.requirements, job_snapshot_id=records.job_snapshot_id)
    if not split.denominator:
        raise ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            NO_REQUIREMENT_DENOMINATOR_MESSAGE,
            details={"field": "requirements", "operation": GET_READINESS},
        )
    coverages = requirement_coverages(split, records.objectives, records.projections)
    next_action = recommend_next_action(
        records.plan, coverages, records.objectives, records.projections
    )
    report = ReadinessReport(
        plan_id=records.plan.id,
        plan_version=records.plan.version,
        policy_version=EVIDENCE_POLICY_VERSION,
        watermark=records.watermark,
        items=readiness_items(coverages),
        next_action=next_action,
        narration=None,
    )
    instant = _clock_value(clock, operation=GET_READINESS)
    store.store_readiness(scope, report, stored_at=instant)
    return report


def get_next_action(
    scope: Scope,
    payload: GetNextActionPayload,
    *,
    store: ReadinessStore,
    clock: Callable[[], datetime],
) -> NextActionReport:
    """Fold and cache the one activity a learner should work on next.

    The recommendation reuses `recommend_next_action`, so `get_readiness` and `get_next_action`
    can never disagree about which branch produced the activity. The result is derived data pinned
    to the plan version and watermark it was read at; the plan itself is untouched.

    Args:
        scope: Journey-scoped authorisation; a recommendation belongs to one journey.
        payload: The optional plan version to answer from, or `None` for the active version.
        store: The readiness port the inputs are read through and the cache row is written through.
        clock: Callable returning the cache commit instant; it must be timezone-aware.

    Returns:
        The recommendation report. `next_action` is `None` when every scheduled activity's
        objectives are demonstrated or the plan schedules none, which is an honest "nothing is
        left in this plan" rather than an invented task.

    Raises:
        ValueError: If the scope is not journey-scoped, the payload is not one
            `GetNextActionPayload`, or the clock is not callable or returns a naive instant.
        NotFoundFailure: If the journey holds no active plan or no record at the pinned version.
            A foreign journey, an unknown journey and an absent plan version answer identically.
        PermissionFailure: `POLICY_REJECTED` if the named plan version is not approved.
        ConflictFailure: `STALE_VERSION` if storage already holds a recommendation at a newer
            watermark.
        InvalidDocumentFailure: If a stored input or cache row no longer decodes.
    """
    if scope.journey_id is None:
        raise ValueError("get_next_action needs a journey-scoped Scope")
    if type(payload) is not GetNextActionPayload:
        raise ValueError("get_next_action needs one GetNextActionPayload")

    records = store.readiness_records(scope, payload.plan_version)
    require_approved_version(records.plan)
    split = split_requirements(records.requirements, job_snapshot_id=records.job_snapshot_id)
    coverages = requirement_coverages(split, records.objectives, records.projections)
    next_action = recommend_next_action(
        records.plan, coverages, records.objectives, records.projections
    )
    report = NextActionReport(
        plan_id=records.plan.id,
        plan_version=records.plan.version,
        watermark=records.watermark,
        next_action=next_action,
    )
    instant = _clock_value(clock, operation=GET_NEXT_ACTION)
    store.store_next_action(scope, report, stored_at=instant)
    return report


def recommend_next_action(
    plan: PlanVersion,
    coverages: Sequence[RequirementCoverage],
    objectives: Sequence[LearningObjective],
    projections: Sequence[SkillStateProjection],
) -> NextAction | None:
    """Select the one next activity by the card's published branch order.

    The branches are tried in order and the first that finds a scheduled activity wins: a review
    a scheduled activity can address, an essential requirement with missing coverage, the partial
    requirement with the smallest gap, then the earliest activity whose objectives are not all
    demonstrated. Within each branch the plan's own order decides, so no dependency is reordered
    and no activity moves.

    Args:
        plan: Approved plan version whose activities may be recommended.
        coverages: Current coverage rows; an empty sequence is legitimate for a job whose
            explicit requirements are still being extracted.
        objectives: Current objective records, used to map an activity to a skill.
        projections: Current stored skill projections, used for demonstration and review.

    Returns:
        The recommended activity with its reason and linked records, or `None` when the plan
        schedules no activity whose objectives still need work.
    """
    activities = _ordered_activities(plan)
    objective_index = _objective_index(objectives)
    reviewed = _reviewed_projections(projections)
    action = _review_action(activities, objective_index, reviewed)
    if action is not None:
        return action
    action = _missing_action(activities, objective_index, coverages)
    if action is not None:
        return action
    action = _partial_action(activities, objective_index, coverages)
    if action is not None:
        return action
    return _scheduled_action(activities, demonstrated_objective_ids(projections))


def demonstrated_objective_ids(
    projections: Sequence[SkillStateProjection],
) -> frozenset[ObjectiveId]:
    """Return every objective any current projection demonstrates.

    Args:
        projections: Current stored skill projections, in any order.

    Returns:
        The objective identifiers a projection lists as demonstrated, so an activity whose
        objectives all appear here has already been evidenced somewhere in the journey.
    """
    return frozenset(
        objective_id
        for projection in projections
        for objective_id in projection.demonstrated_objective_ids
    )


def _skill_coverage(
    skill_id: SkillId,
    objectives: Sequence[LearningObjective],
    projections: Sequence[SkillStateProjection],
) -> _SkillCoverage:
    """Fold the objectives and projections of one mapped skill into its own coverage.

    Args:
        skill_id: Canonical skill the requirement maps to.
        objectives: Objective records of the journey, in identifier order.
        projections: Stored projections of the journey, in skill and scope order.

    Returns:
        The skill's required, demonstrated, supporting and conflicting records, its scopes and the
        scope at which one projection demonstrates the required set, if any.
    """
    stored = tuple(objective for objective in objectives if objective.target_id == skill_id)
    skill_projections = tuple(
        projection for projection in projections if projection.skill_id == skill_id
    )
    required = _required_objectives(stored, skill_projections)
    demonstrated = tuple(
        sorted(
            {
                objective_id
                for projection in skill_projections
                for objective_id in projection.demonstrated_objective_ids
            }
        )
    )
    evidence = tuple(
        sorted(
            {
                evidence_id
                for projection in skill_projections
                for evidence_id in projection.evidence_ids
            }
        )
    )
    review = tuple(
        projection
        for projection in skill_projections
        if projection.state is SkillState.NEEDS_REVIEW
    )
    review_evidence = tuple(
        sorted(
            {
                evidence_id
                for projection in review
                for evidence_id in projection.conflict_evidence_ids
            }
        )
    )
    review_observations = tuple(
        sorted(
            {
                observation_id
                for projection in review
                for observation_id in projection.conflict_observation_ids
            }
        )
    )
    scopes = tuple(sorted({projection.scope for projection in skill_projections}))
    adequate_scopes = tuple(
        sorted(
            {
                projection.scope
                for projection in skill_projections
                if required
                and set(required) <= set(projection.demonstrated_objective_ids)
                and projection.state is not SkillState.NEEDS_REVIEW
            }
        )
    )
    return _SkillCoverage(
        skill_id=skill_id,
        objective_ids=tuple(
            sorted(
                {objective.id for objective in stored}
                | {
                    objective_id
                    for projection in skill_projections
                    for objective_id in projection.required_objective_ids
                }
            )
        ),
        required_objective_ids=required,
        demonstrated_objective_ids=demonstrated,
        evidence_ids=evidence,
        uncovered=not evidence and not demonstrated,
        needs_review=bool(review),
        review_evidence_ids=review_evidence,
        review_observation_ids=review_observations,
        scopes=scopes,
        adequate_scopes=adequate_scopes,
        projection_count=len(skill_projections),
    )


def _required_objectives(
    stored: Sequence[LearningObjective],
    projections: Sequence[SkillStateProjection],
) -> tuple[ObjectiveId, ...]:
    """Return the objectives of one skill that must be demonstrated at one scope.

    The plan's essential objectives decide when it flags any; otherwise every objective addressing
    the skill is required, so an optional-only plan cannot turn a partial demonstration into
    adequacy. When no objective record exists for the skill, a projection's own required set is the
    only honest statement of what the skill was assessed on, and an objective with no record to
    state it is essential is treated as required rather than guessed optional.

    Args:
        stored: Objective records whose target is this skill, in identifier order.
        projections: Stored projections of this skill.

    Returns:
        The required objective identifiers, sorted. Empty only when neither the records nor the
        projections name an objective for this skill.
    """
    essential = tuple(objective.id for objective in stored if objective.essential)
    if essential:
        return tuple(sorted(essential))
    if stored:
        return tuple(sorted(objective.id for objective in stored))
    return tuple(
        sorted(
            {
                objective_id
                for projection in projections
                for objective_id in projection.required_objective_ids
            }
        )
    )


def _aggregate_coverage(
    requirement: Requirement, skills: Sequence[_SkillCoverage]
) -> RequirementCoverage:
    """Combine one requirement's per-skill coverages into its single report row.

    Args:
        requirement: Requirement the row reports.
        skills: Per-skill coverage, already folded from the stored projections.

    Returns:
        The requirement-level coverage. Adequacy requires every mapped skill to be adequate at a
        stated scope; any supporting evidence makes the row partial; a reviewed skill flags the
        row and caps it below adequate; nothing supporting leaves it missing.
    """
    evidence = tuple(
        sorted({evidence_id for skill in skills for evidence_id in skill.evidence_ids})
    )
    objective_ids = tuple(sorted({item for skill in skills for item in skill.objective_ids}))
    demonstrated = tuple(
        sorted({item for skill in skills for item in skill.demonstrated_objective_ids})
    )
    missing = tuple(
        sorted(
            {
                objective_id
                for skill in skills
                for objective_id in skill.required_objective_ids
                if objective_id not in skill.demonstrated_objective_ids
            }
        )
    )
    uncovered = tuple(sorted(skill.skill_id for skill in skills if skill.uncovered))
    needs_review = any(skill.needs_review for skill in skills)
    review_evidence = tuple(
        sorted({item for skill in skills for item in skill.review_evidence_ids})
    )
    review_observations = tuple(
        sorted({item for skill in skills for item in skill.review_observation_ids})
    )
    scopes = tuple(sorted({scope for skill in skills for scope in skill.scopes}))
    adequate_scopes = tuple(sorted({scope for skill in skills for scope in skill.adequate_scopes}))
    any_evidence = any(skill.has_evidence for skill in skills)
    every_adequate = all(skill.adequate_scopes and not skill.needs_review for skill in skills)

    if needs_review:
        # A disputed projection prevents a reliable conclusion (IDD §5.2 row 5); supporting
        # evidence keeps the row partial, but it can never be counted as adequate.
        coverage = ReadinessCoverage.PARTIAL if any_evidence else ReadinessCoverage.MISSING
    elif every_adequate and evidence:
        coverage = ReadinessCoverage.ADEQUATE
    elif every_adequate and any_evidence:
        # A projection listed a demonstration but carried no supporting record; the contract
        # refuses an adequate row without evidence, so the honest answer is partial.
        coverage = ReadinessCoverage.PARTIAL
    elif any_evidence:
        coverage = ReadinessCoverage.PARTIAL
    else:
        coverage = ReadinessCoverage.MISSING

    reason = _aggregate_reason(
        requirement=requirement,
        skills=skills,
        coverage=coverage,
        demonstrated=demonstrated,
        missing=missing,
        evidence=evidence,
        reviewed_evidence=review_evidence,
        reviewed_observations=review_observations,
        scopes=adequate_scopes or scopes,
    )
    return RequirementCoverage(
        requirement=requirement,
        coverage=coverage,
        evidence_ids=() if coverage is ReadinessCoverage.MISSING else evidence,
        objective_ids=objective_ids,
        demonstrated_objective_ids=demonstrated,
        missing_objective_ids=missing,
        uncovered_skill_ids=uncovered,
        needs_review=needs_review,
        review_evidence_ids=review_evidence,
        review_observation_ids=review_observations,
        scopes=scopes,
        adequate_scopes=adequate_scopes,
        reason=reason,
    )


def _aggregate_reason(
    *,
    requirement: Requirement,
    skills: Sequence[_SkillCoverage],
    coverage: ReadinessCoverage,
    demonstrated: Sequence[ObjectiveId],
    missing: Sequence[ObjectiveId],
    evidence: Sequence[EvidenceId],
    reviewed_evidence: Sequence[EvidenceId],
    reviewed_observations: Sequence[ObservationId],
    scopes: Sequence[EvidenceScope],
) -> str:
    """Render the one paragraph that names the records behind a coverage row.

    Args:
        requirement: Requirement the row reports.
        skills: Per-skill coverage rows.
        coverage: Aggregated coverage state.
        demonstrated: Objectives a projection demonstrates.
        missing: Required objectives no projection demonstrates.
        evidence: Supporting records.
        reviewed_evidence: Conflicting evidence behind a review.
        reviewed_observations: Conflicting observations behind a review.
        scopes: Stated scopes that support the conclusion.

    Returns:
        A single-line reason naming identifiers only: never requirement text, an objective
        statement or a source passage, so untrusted job prose cannot reach the wire through it.
    """
    required = tuple(sorted({item for skill in skills for item in skill.required_objective_ids}))
    skill_ids = _joined(skill.skill_id for skill in skills)
    reviewed_skills = _joined(skill.skill_id for skill in skills if skill.needs_review)
    if coverage is ReadinessCoverage.ADEQUATE:
        return (
            f"Coverage is adequate: {len(demonstrated)} of {len(required)} required objective(s) "
            f"are demonstrated at scope(s) {_joined(scopes)}; evidence {_joined(evidence)} "
            f"supports requirement {requirement.id}."
        )
    if coverage is ReadinessCoverage.PARTIAL and (reviewed_evidence or reviewed_observations):
        conflict = ", ".join(
            part
            for part in (
                _joined(reviewed_evidence) if reviewed_evidence else "",
                _joined(reviewed_observations) if reviewed_observations else "",
            )
            if part
        )
        return (
            f"Coverage is partial and flagged for review: skill(s) {reviewed_skills} disagree "
            f"over {conflict}; {len(demonstrated)} of {len(required)} required objective(s) are "
            "demonstrated, so the requirement is never counted as adequate while the review stands."
        )
    if coverage is ReadinessCoverage.PARTIAL:
        return (
            f"Coverage is partial: {len(demonstrated)} of {len(required)} required objective(s) "
            f"are demonstrated at scope(s) {_joined(scopes)}; missing {_joined(missing)}; "
            f"evidence {_joined(evidence)} supports the mapped skill(s)."
        )
    if reviewed_evidence or reviewed_observations:
        conflict = ", ".join(
            part
            for part in (
                _joined(reviewed_evidence) if reviewed_evidence else "",
                _joined(reviewed_observations) if reviewed_observations else "",
            )
            if part
        )
        return (
            f"Coverage is missing and flagged for review: skill(s) {reviewed_skills} disagree "
            f"over {conflict} and no supporting evidence remains, so the requirement is missing "
            "rather than counted as covered."
        )
    without_projection = _joined(skill.skill_id for skill in skills if skill.projection_count == 0)
    if without_projection != "none":
        return (
            f"Coverage is missing: mapped skill(s) {without_projection} have no stored skill "
            "projection, so the requirement's mapping is unknown and is never reported adequate."
        )
    return (
        f"Coverage is missing: stored projection(s) for {skill_ids} carry no accepted evidence "
        f"and demonstrate no required objective (missing {_joined(missing)}), so nothing supports "
        f"requirement {requirement.id}."
    )


def _reviewed_projections(
    projections: Sequence[SkillStateProjection],
) -> tuple[SkillStateProjection, ...]:
    """Return the current projections a material review has flagged.

    Args:
        projections: Current stored skill projections.

    Returns:
        The needs-review rows in skill and scope order, each once.
    """
    return tuple(
        sorted(
            (
                projection
                for projection in projections
                if projection.state is SkillState.NEEDS_REVIEW
            ),
            key=lambda projection: (projection.skill_id, projection.scope),
        )
    )


def _review_action(
    activities: Sequence[tuple[int, Activity]],
    objectives: dict[ObjectiveId, LearningObjective],
    reviewed: Sequence[SkillStateProjection],
) -> NextAction | None:
    """Recommend the earliest activity that can address a material review.

    Args:
        activities: Plan activities in schedule order, paired with their week.
        objectives: Objective records indexed by identifier.
        reviewed: Projections that need review.

    Returns:
        The action, or `None` when no scheduled activity advances an objective of a reviewed skill.
    """
    for week, activity in activities:
        for objective_id in activity.objective_ids:
            objective = objectives.get(objective_id)
            if objective is None:
                continue
            matching = tuple(
                projection for projection in reviewed if projection.skill_id == objective.target_id
            )
            if matching:
                projection = matching[0]
                links = projection.conflict_evidence_ids or projection.evidence_ids
                conflict = (
                    *projection.conflict_evidence_ids,
                    *projection.conflict_observation_ids,
                )
                reason = (
                    f"Activity {activity.id} in week {week} is next because skill "
                    f"{projection.skill_id} is under review at scope {projection.scope} after "
                    f"conflicting record(s) {_joined(conflict)}; resolving that disagreement comes "
                    "before ordinary practice."
                )
                return _next_action(activity, reason, links)
    return None


def _missing_action(
    activities: Sequence[tuple[int, Activity]],
    objectives: dict[ObjectiveId, LearningObjective],
    coverages: Sequence[RequirementCoverage],
) -> NextAction | None:
    """Recommend the earliest activity that advances an essential requirement with no coverage.

    Args:
        activities: Plan activities in schedule order, paired with their week.
        objectives: Objective records indexed by identifier.
        coverages: Current requirement coverage rows.

    Returns:
        The action, or `None` when no scheduled activity advances a missing essential requirement.
        A reviewed row is deliberately excluded: the review branch owns it, and ordinary practice
        must not be offered as if the disagreement were settled.
    """
    candidates = tuple(
        coverage
        for coverage in coverages
        if coverage.coverage is ReadinessCoverage.MISSING
        and coverage.requirement.priority is RequirementPriority.ESSENTIAL
        and not coverage.needs_review
    )
    for week, activity in activities:
        matching = tuple(
            coverage for coverage in candidates if _activity_matches(activity, coverage, objectives)
        )
        if not matching:
            continue
        coverage = min(matching, key=lambda row: row.requirement.id)
        missing = _joined(coverage.missing_objective_ids)
        detail = (
            f"required objective(s) {missing} are not demonstrated"
            if coverage.missing_objective_ids
            else f"its mapped skill(s) {_joined(coverage.requirement.mapped_skill_ids)} have no "
            "demonstrated coverage"
        )
        reason = (
            f"Activity {activity.id} in week {week} is next because essential requirement "
            f"{coverage.requirement.id} is missing coverage: {detail}, and the activity advances "
            "that requirement."
        )
        return _next_action(activity, reason, ())
    return None


def _partial_action(
    activities: Sequence[tuple[int, Activity]],
    objectives: dict[ObjectiveId, LearningObjective],
    coverages: Sequence[RequirementCoverage],
) -> NextAction | None:
    """Recommend the earliest activity for the partly evidenced requirement with the smallest gap.

    Args:
        activities: Plan activities in schedule order, paired with their week.
        objectives: Objective records indexed by identifier.
        coverages: Current requirement coverage rows.

    Returns:
        The action, or `None` when no scheduled activity advances a partial requirement. Ordering
        is the gap size, then priority, then requirement identifier, so the same rows always select
        the same requirement; the activity is the earliest one that advances it.
    """
    candidates = sorted(
        (
            coverage
            for coverage in coverages
            if coverage.coverage is ReadinessCoverage.PARTIAL and not coverage.needs_review
        ),
        key=lambda row: (
            row.gap_size,
            _PRIORITY_ORDER[row.requirement.priority],
            row.requirement.id,
        ),
    )
    for coverage in candidates:
        for week, activity in activities:
            if not _activity_matches(activity, coverage, objectives):
                continue
            reason = (
                f"Activity {activity.id} in week {week} is next because requirement "
                f"{coverage.requirement.id} is partly evidenced and has the smallest remaining "
                f"gap ({coverage.gap_size} record(s): missing objectives "
                f"{_joined(coverage.missing_objective_ids)}, unsupported skills "
                f"{_joined(coverage.uncovered_skill_ids)}); the activity advances it."
            )
            return _next_action(activity, reason, coverage.evidence_ids)
    return None


def _scheduled_action(
    activities: Sequence[tuple[int, Activity]],
    demonstrated: frozenset[ObjectiveId],
) -> NextAction | None:
    """Recommend the earliest scheduled activity whose objectives are not all demonstrated.

    Args:
        activities: Plan activities in schedule order, paired with their week.
        demonstrated: Every objective a current projection demonstrates.

    Returns:
        The action, or `None` when every activity's objectives are demonstrated or the plan
        schedules no activity. An objective with no stored performance yet counts as unfinished,
        because absence of a demonstration is not evidence that the work was done.
    """
    for week, activity in activities:
        pending = tuple(
            sorted(
                objective_id
                for objective_id in set(activity.objective_ids)
                if objective_id not in demonstrated
            )
        )
        if not pending:
            continue
        reason = (
            f"Activity {activity.id} in week {week} is next because objective(s) "
            f"{_joined(pending)} are not yet demonstrated and no reviewed, missing essential or "
            "partly evidenced requirement ranks above it."
        )
        return _next_action(activity, reason, ())
    return None


def _activity_matches(
    activity: Activity,
    coverage: RequirementCoverage,
    objectives: dict[ObjectiveId, LearningObjective],
) -> bool:
    """Report whether an activity advances at least one objective or skill of a requirement.

    Args:
        activity: Scheduled activity to test.
        coverage: Requirement coverage row.
        objectives: Objective records indexed by identifier.

    Returns:
        True when the activity names an objective the row addresses, or when one of the
        activity's objectives targets a skill the requirement maps. The second case keeps an
        unknown objective mapping from hiding an activity that works on the requirement's skill.
    """
    if set(activity.objective_ids) & set(coverage.objective_ids):
        return True
    mapped = set(coverage.requirement.mapped_skill_ids)
    return any(
        objectives[objective_id].target_id in mapped
        for objective_id in activity.objective_ids
        if objective_id in objectives
    )


def _next_action(activity: Activity, reason: str, evidence_ids: Sequence[EvidenceId]) -> NextAction:
    """Build the contract recommendation for one chosen activity.

    Args:
        activity: The activity the branch selected.
        reason: One single-line paragraph naming the record that decided it.
        evidence_ids: Evidence records that motivated the choice, each once.

    Returns:
        The recommendation, naming the activity, its exact minutes, the objectives it advances
        and the evidence the branch cited.
    """
    return NextAction(
        activity_id=activity.id,
        title=activity.title,
        minutes=activity.minutes,
        reason=reason,
        objective_ids=tuple(sorted(set(activity.objective_ids))),
        evidence_ids=tuple(sorted(set(evidence_ids))),
    )


def _ordered_activities(plan: PlanVersion) -> tuple[tuple[int, Activity], ...]:
    """Flatten a plan into the schedule order a recommendation reads.

    Args:
        plan: Approved plan version; its week numbers are validated as 1..n in order.

    Returns:
        Each activity paired with its one-based week, in week order and then in the order the
        plan lists it inside the week. Dependency order is the plan's own order (I2.01
        `validate_schedule`), so no activity is ever moved to make a recommendation.
    """
    return tuple((week.week, activity) for week in plan.weeks for activity in week.activities)


def _objective_index(
    objectives: Sequence[LearningObjective],
) -> dict[ObjectiveId, LearningObjective]:
    """Index objective records by their canonical identifier.

    Args:
        objectives: Objective records of the journey.

    Returns:
        A mapping from identifier to record. A duplicate identifier is impossible in a scoped
        record list, and the last one would be a stored-row defect the store already refuses.
    """
    return {objective.id: objective for objective in objectives}


def _requirement_id(requirement: Requirement) -> RequirementId:
    """Return the identifier one requirement is ordered by.

    Args:
        requirement: Requirement record.

    Returns:
        Its `requirement:<uuid7>` identifier.
    """
    return requirement.id


def _objective_id(objective: LearningObjective) -> ObjectiveId:
    """Return the identifier one objective is ordered by.

    Args:
        objective: Learning objective record.

    Returns:
        Its `objective:<slug>` identifier.
    """
    return objective.id


def _joined(identifiers: Iterable[str]) -> str:
    """Render identifiers as one comma-separated phrase, or a plain absence marker.

    Args:
        identifiers: Iterable of identifier strings, possibly empty.

    Returns:
        The identifiers in the order given, comma-separated, or `"none"` when empty. The helper
        deliberately takes text and returns text: no identifier is ever reformatted.
    """
    text = tuple(identifiers)
    return ", ".join(text) if text else "none"


def _clock_value(clock: Callable[[], datetime], *, operation: str) -> datetime:
    """Read the injected clock once and prove it returned a usable instant.

    Args:
        clock: Callable returning the cache commit instant.
        operation: Operation name used in the refusal.

    Returns:
        The timezone-aware instant.

    Raises:
        ValueError: If the clock is not callable or returned a naive datetime. A naive instant
            would compare as local time on one machine and UTC on another.
    """
    if not callable(clock):
        raise ValueError(f"{operation} needs a callable clock")
    instant = clock()
    if instant.utcoffset() is None:
        raise ValueError(f"the {operation} clock must return a timezone-aware datetime")
    return instant


def report_key(plan_id: PlanId, plan_version: RecordVersion) -> str:
    """Build the page key one readiness or next-action cache row is filed under.

    Args:
        plan_id: `plan:<uuid7>` plan the report covers.
        plan_version: Exact approved plan version the report covers.

    Returns:
        The canonical JSON object of the two values: injective, stable across processes and
        readable by an operator. The two kinds share the key shape but live in separate `kind`
        rows, so a readiness report and its recommendation cannot overwrite one another.
    """
    return json.dumps(
        {"plan_id": plan_id, "plan_version": plan_version},
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
