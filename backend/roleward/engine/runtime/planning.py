"""Deterministic placement of proposed activities into a versioned plan (I2.01; Engine Spec §5.2).

`schedule_plan` is the deterministic scheduler Engine Spec §5.2 asks for: "The planner proposes
observable objectives and candidate activities, not a free-form timetable. A deterministic
scheduler owns hard capacity and dependency checks." A planner call yields a proposal; this module
turns that proposal — objectives bound to their canonical records, activities with exact integer
minutes and optional independent sub-deliverables, approved prerequisite edges between objectives,
and the journey's effective weekly minutes — into one `PlanVersion` the learner can review.

**Order.** Precedence is topological. An activity is never placed before an activity it depends
on, whether the dependency is declared between activities or inherited from a prerequisite
objective. The order is deterministic because the ready set is a heap keyed by the caller's priority
rank and then the activity key, so neither declaration order nor set iteration can change a
placement. A cycle in the objective graph or the activity graph is refused before anything is
placed, never returned as a partial plan.

**Capacity.** Placement is greedy first-fit in that order: an activity goes to the earliest week at
or after its prerequisites whose remaining effective minutes hold it. Minutes are exact integers,
no path divides them, no week ever holds more than its own capacity, and the plan never schedules
beyond the hard total cap when the journey has one. An activity that does not fit in one week
moves to a later one rather than being trimmed or silently shortened.

**Splitting.** An activity is split only when it declares independent sub-deliverables
(`ActivityPart`), each a coherent piece the learner can complete on its own, as Engine Spec §5.2
step 8 requires ("split only if it has coherent independent sub-deliverables; otherwise defer it").
Its parts keep the activity's objectives, rationale and declared prerequisites, are placed in
declaration order, and consume exactly the activity's estimate. The attempt is made on a copy of
the remaining minutes, so if any part cannot be placed none is: a split activity is never left half
scheduled. An activity without parts is never split.

**What does not fit is reported.** A deferred activity is returned with a typed reason — no eligible
week had room, the hard total cap was reached, or a prerequisite was unavailable — together with the
prerequisite it waited for. An objective no scheduled activity advances is listed in
`PlanVersion.uncovered_objectives` with a reason that names why, so nothing is silently dropped
(Engine Spec §5.2 steps 8–9; IDD §7.2).

**Prerequisites and evidence.** An approved prerequisite edge is required: while the prerequisite
objective is uncovered, every activity of the dependent objective is deferred as blocked. Accepted
evidence for the prerequisite's target satisfies the edge instead (Engine Spec §5.2 "A prerequisite
may be satisfied by relevant accepted evidence"), and that decision is reported as a
`SatisfiedPrerequisite`. An inferred or unapproved edge is not a scheduler input at all, which is
how "an unapproved inferred edge cannot block planning" is kept.

**Refusals are whole.** Duplicate objective or activity keys, duplicate identifiers, non-positive
activity minutes, an activity without an objective or with blank text, an activity or prerequisite
edge naming something the request does not declare, an objective prerequisite cycle and an activity
dependency cycle all raise the package's typed `ContractValidationError` before any placement. The
code is `INVALID_DOCUMENT` for a request that breaks its own invariants and `UNKNOWN_REFERENCE` for
a reference that does not exist.

**Pure.** No clock, no randomness, no I/O, no model call and no storage: the same request returns an
equal result, whatever order a set or mapping happens to iterate in.

The result wraps the plan instead of being the plan for one reason: `PlanVersion` is a frozen
contract with no field for a deferral or a blocked dependant, and the card requires both to be
explicit. `SchedulingResult.plan` is the `PlanVersion`; the other fields are the scheduler's
decisions about it.

**The proposal gate (I2.02).** `validate_plan_proposal` is the check a `PlanProposal` passes before
anything is scheduled from it, and it returns the proposal it was given: every target is a member of
the reviewed catalogue version the generation pinned, every objective criterion and every rubric's
observable evidence names behaviour an assessor can see, every activity carries a deliverable, a
positive integer estimate, at least one declared objective and prerequisites that resolve, every
rubric states at least one criterion with a unique identifier and a required criterion, no free-text
field states a mastery, readiness or hiring-probability claim, and every narrative and assumption is
one plain paragraph free of markup the document renderer would read as structure or HTML. A defect
raises `ProposalRefusal`, a `ContractValidationError` that carries the field path a caller repairs,
so the gateway's single permitted repair can act on one precise refusal instead of guessing
(ADR-005). The reviewed catalogue arrives as an argument, so the gate reads no file, clock, store or
model of its own.
"""

from __future__ import annotations

import heapq
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, NamedTuple, NoReturn

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import ActivityId, ConceptId, ObjectiveId, PlanId, SkillId
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.planning import (
    Activity,
    ActivityDeliverable,
    ActivityRationale,
    ActivityTitle,
    ActivityType,
    LearningObjective,
    PlanApprovalState,
    PlanInputVersion,
    PlanProposal,
    PlanVersion,
    PlanWeek,
    ProposalKey,
    ProposedRubric,
    RubricCriterion,
    ScheduleValidation,
    UncoveredObjective,
    UncoveredReason,
    validate_schedule,
)


@dataclass(frozen=True, slots=True)
class ObjectiveCandidate:
    """One proposed objective bound to the canonical record the runtime minted for it.

    A planner proposes objectives by call-scoped key (I2.02); the runtime binds each key to a
    `LearningObjective` with its `objective:<slug>` identifier. The scheduler needs both: the key
    to resolve activity and prerequisite references, the record to declare the plan's target set
    and to decide whether the objective is essential.

    Attributes:
        key: Call-scoped proposal key that activities and prerequisite edges reference.
        objective: Bound objective record; `LearningObjective.essential` decides whether the plan
            is complete only with it covered, and `target_id` is what accepted evidence satisfies
            when a prerequisite is unavailable.
    """

    key: ProposalKey
    objective: LearningObjective


@dataclass(frozen=True, slots=True)
class ActivityPart:
    """One coherent, independently deliverable piece of a splittable activity.

    A part is what Engine Spec §5.2 step 8 calls an independent sub-deliverable: work a learner can
    complete and hand over on its own, with its own estimate and deliverable. Declaring parts is the
    only way an activity may be split; the parts must add up to the activity's own estimate so a
    split never changes the approved effort.

    Attributes:
        id: `activity:<uuid7>` identifier the runtime minted for this piece. Each part is its own
            scheduled activity, so each needs its own instance identifier.
        title: Human-readable title of the piece in the weekly roadmap.
        minutes: Exact effort of the piece; positive, and summed over the activity's parts it must
            equal the activity's `minutes`.
        deliverable: What the learner produces for this piece, so it stays independently checkable.
    """

    id: ActivityId
    title: ActivityTitle
    minutes: int
    deliverable: ActivityDeliverable


@dataclass(frozen=True, slots=True)
class ActivityCandidate:
    """One proposed activity the caller bound for scheduling.

    The fields mirror `ProposedActivity` for everything the scheduler needs, plus the three facts a
    proposal does not carry: the canonical activity identifier the runtime minted, the priority
    rank the caller computed from its priority tuple, and the optional independent sub-deliverables
    that alone permit a split. Minutes are validated by `schedule_plan`, not by this dataclass, so
    a non-positive estimate is refused with a typed error rather than a generic model failure.

    Attributes:
        key: Call-scoped proposal key; prerequisite references and deferral reports use it.
        id: `activity:<uuid7>` identifier for the unsplit activity.
        title: Human-readable title for the weekly roadmap.
        activity_type: Kind of work, an unenumerated documented string (I2-01 owns the vocabulary).
        objective_keys: Objectives the activity advances, at least one, each declared by the
            request. All of them count as covered when the activity is scheduled.
        minutes: Exact estimated effort in integer minutes; positive.
        deliverable: What the learner produces, so the activity is checkable.
        rationale: Why this activity is scheduled, including its priority reason (Engine Spec §5.2
            step 5 "Record priority reasons").
        priority: The caller's rank, lower first. It orders the ready set of the topological sort
            and therefore decides which activity consumes scarce capacity first; ties break on
            `key`, so a set or declaration order never decides.
        depends_on_keys: Activities that must finish before this one starts.
        parts: Independent sub-deliverables that permit a split, in the order they are worked
            through. Empty for an atomic activity.
    """

    key: ProposalKey
    id: ActivityId
    title: ActivityTitle
    activity_type: ActivityType
    objective_keys: tuple[ProposalKey, ...]
    minutes: int
    deliverable: ActivityDeliverable
    rationale: ActivityRationale
    priority: int = 0
    depends_on_keys: tuple[ProposalKey, ...] = ()
    parts: tuple[ActivityPart, ...] = ()


@dataclass(frozen=True, slots=True)
class ObjectivePrerequisite:
    """One approved hard prerequisite edge between two proposed objectives.

    The edge runs from the objective that needs preparation to the objective that provides it, the
    same orientation `HAS_PREREQUISITE` stores (IDD §3.3: "target -> prerequisite, acyclic"). Only
    approved edges are scheduling inputs: an inferred, unapproved edge must not block planning
    (Engine Spec §5.2), so the caller does not pass one.

    Attributes:
        objective_key: Objective that must wait for `prerequisite_key`.
        prerequisite_key: Objective that must be covered first, or satisfied by accepted evidence.
    """

    objective_key: ProposalKey
    prerequisite_key: ProposalKey


@dataclass(frozen=True, slots=True)
class ScheduleRequest:
    """Everything one deterministic placement run needs, and nothing it does not.

    Identity travels with the request rather than being minted here: identifiers come from the
    runtime's injected factory and a pure scheduler must not call a clock or a random source
    (D-04; plan §6.1). `approval_state` is not a field because a placement is always a draft.

    Attributes:
        plan_id: `plan:<uuid7>` identifier the runtime minted for this version.
        plan_version: Monotonic version of the plan being drafted.
        input_versions: Versions of the frozen planning inputs (Engine Spec §5.2 step 1), at least
            one; the caller reads them and the scheduler records them unchanged.
        objectives: Proposed objectives, at least one, each with a unique key.
        activities: Proposed activities, in any order; priority and key decide placement order.
        week_capacity_minutes: Effective capacity of each study week in integer minutes, one entry
            per week. Zero is allowed for a week the learner explicitly keeps free.
        total_cap_minutes: Hard ceiling for the whole plan, when the journey declares one.
        prerequisites: Approved prerequisite edges between objectives, in any order.
        evidenced_target_ids: Targets that accepted evidence already demonstrates, for example the
            demonstrated skills of the reviewed projection. Used only for membership, so a list and
            a set of the same values give the same plan.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    input_versions: tuple[PlanInputVersion, ...]
    objectives: tuple[ObjectiveCandidate, ...]
    activities: tuple[ActivityCandidate, ...]
    week_capacity_minutes: tuple[int, ...]
    total_cap_minutes: int | None = None
    prerequisites: tuple[ObjectivePrerequisite, ...] = ()
    evidenced_target_ids: Collection[SkillId | ConceptId] = ()


class DeferralReason(StrEnum):
    """Why one proposed activity is not scheduled (Engine Spec §5.2 step 8).

    Attributes:
        NO_CAPACITY: No eligible week, at or after the activity's prerequisites, has enough
            remaining effective minutes for the whole activity, or for every one of its declared
            parts, and its estimate is not trimmed to fit.
        TOTAL_CAP_REACHED: Scheduling the activity would exceed the plan's hard total cap, which
            IDD §7.2 honours as a ceiling rather than a target.
        BLOCKED_PREREQUISITE: A declared prerequisite activity is deferred, or a prerequisite
            objective is uncovered and no accepted evidence satisfies it (T13).
    """

    NO_CAPACITY = "no_capacity"
    TOTAL_CAP_REACHED = "total_cap_reached"
    BLOCKED_PREREQUISITE = "blocked_prerequisite"


@dataclass(frozen=True, slots=True)
class DeferredActivity:
    """One proposed activity the plan does not schedule, with the reason a reviewer can act on.

    Attributes:
        key: Proposal key of the deferred activity.
        activity_id: Canonical identifier the runtime minted for it, so a later draft can point at
            the same activity.
        reason: Typed reason the activity was left out.
        blocked_by: Prerequisite activity keys that were themselves deferred and made this one
            blocked; empty for a capacity deferral.
        blocked_objectives: Prerequisite objective keys that stayed uncovered without accepted
            evidence; empty for a capacity deferral.
    """

    key: ProposalKey
    activity_id: ActivityId
    reason: DeferralReason
    blocked_by: tuple[ProposalKey, ...] = ()
    blocked_objectives: tuple[ProposalKey, ...] = ()


@dataclass(frozen=True, slots=True)
class SatisfiedPrerequisite:
    """One prerequisite edge accepted evidence satisfied instead of a scheduled activity (T13).

    Attributes:
        objective_key: Dependent objective whose activity was allowed to proceed.
        prerequisite_key: Prerequisite objective the plan does not cover.
        target_id: Skill or concept the accepted evidence demonstrates, which is what satisfied
            the edge.
    """

    objective_key: ProposalKey
    prerequisite_key: ProposalKey
    target_id: SkillId | ConceptId


@dataclass(frozen=True, slots=True)
class SchedulingResult:
    """The draft plan, its contract verdict and the typed decisions that shaped it.

    Attributes:
        plan: The `PlanVersion` this run produced; weeks are numbered 1..n and hold their activities
            in the order the learner works through them.
        schedule: `validate_schedule`'s verdict over `plan`. The greedy placement never overbooks a
            week or the total cap, so `feasible` is true; `complete` is false exactly when an
            essential objective is uncovered and therefore listed in the plan.
        deferred_activities: Every proposed activity the plan does not schedule, sorted by proposal
            key.
        satisfied_prerequisites: Prerequisite edges accepted evidence satisfied, sorted by
            dependent and prerequisite key.
    """

    plan: PlanVersion
    schedule: ScheduleValidation
    deferred_activities: tuple[DeferredActivity, ...]
    satisfied_prerequisites: tuple[SatisfiedPrerequisite, ...]


class _Piece(NamedTuple):
    """One atomic unit the planner places in exactly one week.

    Attributes:
        identifier: `activity:<uuid7>` identifier the piece is scheduled under.
        title: Title of the scheduled activity.
        deliverable: Deliverable of the scheduled activity.
        minutes: Exact effort the piece consumes in its week.
    """

    identifier: ActivityId
    title: ActivityTitle
    deliverable: ActivityDeliverable
    minutes: int


def schedule_plan(request: ScheduleRequest) -> SchedulingResult:
    """Place every proposed activity into a draft plan, deterministically and without overbooking.

    Pure: no clock, no randomness, no I/O and no model call. The function refuses a request that
    breaks its own invariants before placing anything, so a refusal never returns a partial plan.

    Args:
        request: Objectives, activities, prerequisite edges, priority ranks and effective weekly
            minutes to place.

    Returns:
        The draft `PlanVersion`, its `validate_schedule` verdict, every deferred activity with its
        reason, and the prerequisite edges accepted evidence satisfied.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` for a duplicate key or identifier, a
            non-positive activity estimate, an activity without an objective or with blank text,
            an inconsistent part list, a prerequisite cycle, a dependency cycle, a malformed week
            budget or a duplicate prerequisite edge; with `UNKNOWN_REFERENCE` for an activity,
            objective or prerequisite edge that names something the request does not declare.
    """
    objectives_by_key, objective_ids_by_key = _index_objectives(request)
    activities_by_key, activity_ids_by_key = _index_activities(request, objectives_by_key)
    prerequisites = _index_prerequisites(request, objectives_by_key)
    _require_acyclic_objectives(prerequisites, tuple(objectives_by_key))
    scheduler = _Scheduler(
        request=request,
        objectives_by_key=objectives_by_key,
        activities_by_key=activities_by_key,
        objective_ids_by_key=objective_ids_by_key,
        activity_ids_by_key=activity_ids_by_key,
        prerequisites=prerequisites,
        remaining=_checked_capacities(request),
        evidenced=frozenset(request.evidenced_target_ids),
    )
    return scheduler.run()


def _refuse(code: ErrorCode, message: str) -> NoReturn:
    """Raise the package's typed refusal instead of a generic failure.

    Args:
        code: Closed error code the refusal maps to.
        message: Safe explanation naming the invariant and the offending identifier or count.

    Raises:
        ContractValidationError: Always; the function exists so no raising site spells a code as a
            string and every refusal carries the same type.
    """
    raise ContractValidationError(code, message)


def _index_objectives(
    request: ScheduleRequest,
) -> tuple[dict[str, LearningObjective], dict[str, ObjectiveId]]:
    """Index the proposed objectives by proposal key and refuse an ambiguous target set.

    Args:
        request: Scheduling request being placed.

    Returns:
        The bound objective per proposal key, and the canonical objective identifier per key.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the request proposes no objective,
            repeats a proposal key, or binds two keys to one objective identifier. Each case makes
            the plan's declared target set or a prerequisite reference ambiguous.
    """
    if not request.objectives:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            "a schedule request proposes at least one objective; Engine Spec §5.2 step 2 expands "
            "target requirements into observable objectives, and a plan with no target declares "
            "nothing to cover.",
        )
    objectives: dict[str, LearningObjective] = {}
    identifiers: dict[str, ObjectiveId] = {}
    bound: set[str] = set()
    for candidate in request.objectives:
        if candidate.key in objectives:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"objective key {candidate.key} is proposed twice; activities and prerequisite "
                "edges reference objectives by key, so a repeated key would resolve to two "
                "targets (Engine Spec §5.2).",
            )
        if candidate.objective.id in bound:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"objective identifier {candidate.objective.id} is bound to two proposal keys; "
                "IDD §7.2 preserves stable objective identifiers across revisions, so one "
                "identifier names exactly one objective.",
            )
        objectives[candidate.key] = candidate.objective
        identifiers[candidate.key] = candidate.objective.id
        bound.add(candidate.objective.id)
    return objectives, identifiers


def _index_activities(
    request: ScheduleRequest, objectives_by_key: Mapping[str, LearningObjective]
) -> tuple[dict[str, ActivityCandidate], dict[str, ActivityId]]:
    """Index the proposed activities and validate every field the scheduler relies on.

    Two passes: identifiers first, because a duplicate is the more specific defect and must not be
    hidden behind a missing reference; then references, durations, text and parts.

    Args:
        request: Scheduling request being placed.
        objectives_by_key: Bound objectives, already indexed by proposal key.

    Returns:
        The activity candidate per proposal key, and the canonical identifier per key.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` for a duplicate key, activity or part
            identifier, a non-positive estimate, blank text, an objective key listed twice, a
            self-dependency or an inconsistent part list; with `UNKNOWN_REFERENCE` for an objective
            or prerequisite the request does not declare.
    """
    activities: dict[str, ActivityCandidate] = {}
    identifiers: dict[str, ActivityId] = {}
    reserved: set[str] = set()
    for candidate in request.activities:
        if candidate.key in activities:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"activity key {candidate.key} is proposed twice; a deferral report and a "
                "prerequisite reference name activities by key, so a repeated key would be "
                "ambiguous (Engine Spec §5.2).",
            )
        if candidate.id in reserved:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"activity identifier {candidate.id} is used twice; IDD §7.2 requires a unique "
                "stable activity identifier, and two activities sharing one cannot be scheduled "
                "or referenced by a dependency.",
            )
        activities[candidate.key] = candidate
        identifiers[candidate.key] = candidate.id
        reserved.add(candidate.id)
        for part in candidate.parts:
            if part.id in reserved:
                _refuse(
                    ErrorCode.INVALID_DOCUMENT,
                    f"activity identifier {part.id} is used twice; a part is scheduled as its "
                    "own activity, so it needs the unique identifier IDD §7.2 requires.",
                )
            reserved.add(part.id)
    for candidate in request.activities:
        _require_activity(candidate, objectives_by_key, activities)
    return activities, identifiers


def _require_activity(
    candidate: ActivityCandidate,
    objectives_by_key: Mapping[str, LearningObjective],
    known_activities: Mapping[str, ActivityCandidate],
) -> None:
    """Require one activity candidate to be schedulable on its own terms.

    Args:
        candidate: Activity candidate to check.
        objectives_by_key: Objectives the request declares.
        known_activities: Activities the request declares, by proposal key.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` for a non-positive estimate, blank text, no
            objective, a repeated objective or prerequisite, a self-dependency or an inconsistent
            part list; with `UNKNOWN_REFERENCE` for an undeclared objective or prerequisite.
    """
    if candidate.minutes < 1:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity {candidate.key} estimates {candidate.minutes} minutes; Engine Spec §5.2 and "
            "IDD §7.2 require a positive integer estimate, and no week can schedule work that "
            "takes no time.",
        )
    for field, value in (
        ("title", candidate.title),
        ("activity_type", candidate.activity_type),
        ("deliverable", candidate.deliverable),
        ("rationale", candidate.rationale),
    ):
        if not value.strip():
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"activity {candidate.key} has a blank {field}; Engine Spec §3.1 requires a "
                "titled activity with a deliverable and a recorded rationale.",
            )
    if not candidate.objective_keys:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity {candidate.key} advances no objective; Engine Spec §3.1 requires every "
            "activity to serve at least one objective, or nothing could count it as coverage.",
        )
    if len(set(candidate.objective_keys)) != len(candidate.objective_keys):
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity {candidate.key} names an objective twice; each objective is recorded once "
            "so coverage is counted once.",
        )
    unknown_objectives = sorted(set(candidate.objective_keys) - set(objectives_by_key))
    if unknown_objectives:
        _refuse(
            ErrorCode.UNKNOWN_REFERENCE,
            f"activity {candidate.key} advances objectives the request does not declare: "
            f"{', '.join(unknown_objectives)}; nothing would declare their coverage.",
        )
    if len(set(candidate.depends_on_keys)) != len(candidate.depends_on_keys):
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity {candidate.key} names a prerequisite twice; each prerequisite is required "
            "once, so a repeated key would count it twice.",
        )
    if candidate.key in candidate.depends_on_keys:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity {candidate.key} depends on itself; IDD §7.2 requires a prerequisite to be "
            "scheduled earlier, and no schedule can place an activity before itself.",
        )
    unknown_dependencies = sorted(set(candidate.depends_on_keys) - set(known_activities))
    if unknown_dependencies:
        _refuse(
            ErrorCode.UNKNOWN_REFERENCE,
            f"activity {candidate.key} depends on activities the request does not declare: "
            f"{', '.join(unknown_dependencies)}; no schedule could satisfy an unresolved "
            "prerequisite (IDD §7.2).",
        )
    if candidate.parts:
        _require_parts(candidate)


def _require_parts(candidate: ActivityCandidate) -> None:
    """Require a declared split to keep the effort and every piece independently deliverable.

    Args:
        candidate: Activity candidate that declares parts.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a part has a non-positive estimate or
            blank text, or when the parts do not add up to the activity's own estimate. A split
            that changes the approved effort would misstate the budget the learner approved.
    """
    total = 0
    for part in candidate.parts:
        if part.minutes < 1:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"activity {candidate.key} declares part {part.id} with {part.minutes} minutes; a "
                "piece of scheduled work needs a positive integer estimate (Engine Spec §5.2).",
            )
        if not part.title.strip() or not part.deliverable.strip():
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"activity {candidate.key} declares part {part.id} without a title or a "
                "deliverable; Engine Spec §5.2 step 8 splits only into coherent independent "
                "sub-deliverables, and a piece with no deliverable is not one.",
            )
        total += part.minutes
    if total != candidate.minutes:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity {candidate.key} estimates {candidate.minutes} minutes but its parts total "
            f"{total}; a split redistributes approved effort and must not change it (Engine Spec "
            "§5.2 step 8).",
        )


def _index_prerequisites(
    request: ScheduleRequest, objectives_by_key: Mapping[str, LearningObjective]
) -> dict[str, frozenset[str]]:
    """Index approved prerequisite edges as a prerequisite set per dependent objective.

    Args:
        request: Scheduling request being placed.
        objectives_by_key: Objectives the request declares.

    Returns:
        Prerequisite objective keys per dependent objective key, in declaration-independent form.

    Raises:
        ContractValidationError: With `UNKNOWN_REFERENCE` when an edge names an objective the
            request does not declare, and with `INVALID_DOCUMENT` when an edge is a self
            prerequisite or is declared twice. Each case makes the precedence graph unusable.
    """
    prerequisites: dict[str, set[str]] = {}
    declared: set[tuple[str, str]] = set()
    for edge in request.prerequisites:
        for field, key in (
            ("objective", edge.objective_key),
            ("prerequisite objective", edge.prerequisite_key),
        ):
            if key not in objectives_by_key:
                _refuse(
                    ErrorCode.UNKNOWN_REFERENCE,
                    f"prerequisite edge names an undeclared {field}: {key}; a prerequisite that "
                    "no proposal declares cannot be scheduled or satisfied (IDD §7.2).",
                )
        if edge.objective_key == edge.prerequisite_key:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"objective {edge.objective_key} is its own prerequisite; IDD §7.2 requires the "
                "precedence graph to be acyclic, and a self edge is a cycle.",
            )
        pair = (edge.objective_key, edge.prerequisite_key)
        if pair in declared:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"prerequisite edge {edge.objective_key} -> {edge.prerequisite_key} is declared "
                "twice; one approved edge is the whole requirement, so a repeat is ambiguous.",
            )
        declared.add(pair)
        prerequisites.setdefault(edge.objective_key, set()).add(edge.prerequisite_key)
    return {key: frozenset(required) for key, required in prerequisites.items()}


def _checked_capacities(request: ScheduleRequest) -> list[int]:
    """Validate the declared week and total budgets and return the minutes each week starts with.

    Args:
        request: Scheduling request being placed.

    Returns:
        Remaining effective minutes per week, starting at the declared capacity. The list is a
        fresh mutable copy, so placement never writes into the request.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the request declares no study week, a
            negative weekly capacity, or a non-positive hard total cap. Engine Spec §5.2 requires an
            explicit capacity per week and treats the total as a ceiling, not a target.
    """
    if not request.week_capacity_minutes:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            "a schedule request declares at least one study week with its effective minutes; "
            "Engine Spec §5.2 requires an explicit capacity rather than an assumed weekly "
            "availability.",
        )
    remaining: list[int] = []
    for position, capacity in enumerate(request.week_capacity_minutes, start=1):
        if capacity < 0:
            _refuse(
                ErrorCode.INVALID_DOCUMENT,
                f"week {position} declares {capacity} effective minutes; a week holds zero or "
                "more minutes, and a negative budget would silently add capacity elsewhere.",
            )
        remaining.append(capacity)
    cap = request.total_cap_minutes
    if cap is not None and cap < 1:
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"the plan declares a {cap}-minute hard total cap; IDD §7.2 makes the cap a positive "
            "ceiling, and a plan that can schedule nothing should say so with zero weekly minutes "
            "instead.",
        )
    return remaining


def _require_acyclic_objectives(
    prerequisites: Mapping[str, frozenset[str]], objective_keys: tuple[str, ...]
) -> None:
    """Require the objective prerequisite graph to be acyclic (IDD §7.2 precedence).

    Kahn's algorithm over the objective keys; a key that never becomes ready sits on a cycle, and
    the leftover set is reported sorted so the refusal is reproducible.

    Args:
        prerequisites: Prerequisite objective keys per dependent objective key.
        objective_keys: Every objective key the request declares.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a cycle leaves objectives unready. No
            objective on a cycle has a first activity, so no placement order exists.
    """
    indegree = {key: 0 for key in objective_keys}
    successors: dict[str, set[str]] = {key: set() for key in objective_keys}
    for dependent, required in prerequisites.items():
        for prerequisite in required:
            successors[prerequisite].add(dependent)
            indegree[dependent] += 1
    ready = [key for key in objective_keys if indegree[key] == 0]
    heapq.heapify(ready)
    settled = 0
    while ready:
        key = heapq.heappop(ready)
        settled += 1
        for successor in successors[key]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                heapq.heappush(ready, successor)
    if settled != len(objective_keys):
        cycle = ", ".join(sorted(key for key in objective_keys if indegree[key] > 0))
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"objective prerequisite cycle: {cycle}; IDD §7.2 requires strictly ordered "
            "dependencies, and no first objective exists inside a cycle, so no plan can be "
            "produced.",
        )


def _topological_order(
    requirements: Mapping[str, frozenset[str]], priorities: Mapping[str, tuple[int, str]]
) -> tuple[str, ...]:
    """Order activities so every prerequisite precedes its dependants, honouring priority.

    Kahn's algorithm with a heap ready set: the next activity is the ready one with the lowest
    `(priority, key)` pair. Because keys are unique, the order is total and independent of the
    order the caller declared activities in or the order a set happens to iterate in.

    Args:
        requirements: Prerequisite activity keys per activity key; already expanded from objective
            prerequisite edges.
        priorities: `(priority, key)` rank per activity key.

    Returns:
        Every activity key exactly once, prerequisites first.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a dependency cycle leaves activities
            unready; the refusal names them sorted. A cycle has no first activity, so a partial
            order could only silently drop work.
    """
    indegree = {key: len(required) for key, required in requirements.items()}
    successors: dict[str, set[str]] = {key: set() for key in requirements}
    for dependent, required in requirements.items():
        for prerequisite in required:
            successors[prerequisite].add(dependent)
    ready = [priorities[key] for key in requirements if indegree[key] == 0]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        _, key = heapq.heappop(ready)
        order.append(key)
        for successor in successors[key]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                heapq.heappush(ready, priorities[successor])
    if len(order) != len(requirements):
        cycle = ", ".join(sorted(key for key in requirements if indegree[key] > 0))
        _refuse(
            ErrorCode.INVALID_DOCUMENT,
            f"activity dependency cycle: {cycle}; IDD §7.2 requires an activity to start no "
            "earlier than its prerequisites finish, and a cycle has no first activity.",
        )
    return tuple(order)


def _first_week_with_room(remaining: Sequence[int], minutes: int, start_week: int) -> int | None:
    """Return the earliest week at or after `start_week` whose remaining minutes hold a piece.

    Args:
        remaining: Remaining effective minutes per week, index zero being week one.
        minutes: Exact effort the piece needs.
        start_week: One-based earliest week the piece may use.

    Returns:
        The one-based week number, or `None` when no eligible week has room.
    """
    for index in range(start_week - 1, len(remaining)):
        if remaining[index] >= minutes:
            return index + 1
    return None


def _pieces(candidate: ActivityCandidate) -> tuple[_Piece, ...]:
    """Return the atomic pieces one activity is placed as.

    Args:
        candidate: Activity candidate whose parts were already validated.

    Returns:
        The declared independent parts in declaration order, or one piece describing the whole
        activity. An activity is never split without declared sub-deliverables.
    """
    if candidate.parts:
        return tuple(
            _Piece(part.id, part.title, part.deliverable, part.minutes) for part in candidate.parts
        )
    return (_Piece(candidate.id, candidate.title, candidate.deliverable, candidate.minutes),)


class _Scheduler:
    """One greedy placement run over a validated schedule request.

    Attributes:
        request: Request the run places; read-only.
        objectives_by_key: Bound objective per proposal key.
        activities_by_key: Activity candidate per proposal key.
        objective_ids_by_key: Canonical objective identifier per proposal key.
        activity_ids_by_key: Canonical activity identifier per proposal key.
        prerequisites: Prerequisite objective keys per dependent objective key.
        remaining: Remaining effective minutes per week; mutated only by a committed placement.
        evidenced: Targets accepted evidence demonstrates; used for membership only.
        weeks: Scheduled activities per week, in the order the learner works through them.
        scheduled_total: Exact minutes committed so far.
        last_week: One-based week of the latest placed piece per activity key.
        scheduled_objectives: Objective keys at least one placed activity advances.
        deferred: Deferred activities by proposal key.
    """

    def __init__(
        self,
        *,
        request: ScheduleRequest,
        objectives_by_key: dict[str, LearningObjective],
        activities_by_key: dict[str, ActivityCandidate],
        objective_ids_by_key: dict[str, ObjectiveId],
        activity_ids_by_key: dict[str, ActivityId],
        prerequisites: dict[str, frozenset[str]],
        remaining: list[int],
        evidenced: frozenset[str],
    ) -> None:
        """Bind one validated request and start with no placement.

        Args:
            request: Request being placed.
            objectives_by_key: Bound objective per proposal key.
            activities_by_key: Activity candidate per proposal key.
            objective_ids_by_key: Canonical objective identifier per proposal key.
            activity_ids_by_key: Canonical activity identifier per proposal key.
            prerequisites: Prerequisite objective keys per dependent objective key.
            remaining: Effective minutes each week still has free.
            evidenced: Targets accepted evidence demonstrates.
        """
        self.request = request
        self.objectives_by_key = objectives_by_key
        self.activities_by_key = activities_by_key
        self.objective_ids_by_key = objective_ids_by_key
        self.activity_ids_by_key = activity_ids_by_key
        self.prerequisites = prerequisites
        self.remaining = remaining
        self.evidenced = evidenced
        self.weeks: list[list[Activity]] = [[] for _ in remaining]
        self.scheduled_total = 0
        self.last_week: dict[str, int] = {}
        self.scheduled_objectives: set[str] = set()
        self.deferred: dict[str, DeferredActivity] = {}

    def run(self) -> SchedulingResult:
        """Place every activity and return the plan with its typed decisions.

        Returns:
            The draft `PlanVersion`, its `validate_schedule` verdict, every deferred activity in
            proposal-key order, and the prerequisite edges accepted evidence satisfied.
        """
        requirements = self._requirements()
        for key in _topological_order(requirements, self._priorities()):
            self._place(self.activities_by_key[key], requirements[key])
        plan = self._plan()
        schedule = validate_schedule(plan, essential_objective_ids=self._essential_ids())
        return SchedulingResult(
            plan=plan,
            schedule=schedule,
            deferred_activities=tuple(self.deferred[key] for key in sorted(self.deferred)),
            satisfied_prerequisites=self._satisfied_prerequisites(),
        )

    def _priorities(self) -> dict[str, tuple[int, str]]:
        """Return the deterministic ready-set rank of every activity.

        Returns:
            `(priority, key)` per activity key, lower first. The key breaks a priority tie, so the
            placement order never depends on declaration order.
        """
        return {key: (candidate.priority, key) for key, candidate in self.activities_by_key.items()}

    def _requirements(self) -> dict[str, frozenset[str]]:
        """Expand declared activity prerequisites and objective edges into one requirement graph.

        Returns:
            Prerequisite activity keys per activity key: the ones the activity declares, plus every
            activity of an objective it must wait for through an approved prerequisite edge.
            Objective-level precedence is expanded here so a single topological sort orders both
            kinds of edge together, and an activity never requires itself even when it advances
            both the dependent and the prerequisite objective.
        """
        activities_of: dict[str, list[str]] = {}
        for key, candidate in self.activities_by_key.items():
            for objective_key in candidate.objective_keys:
                activities_of.setdefault(objective_key, []).append(key)
        requirements: dict[str, frozenset[str]] = {}
        for key, candidate in self.activities_by_key.items():
            required = set(candidate.depends_on_keys)
            for objective_key in candidate.objective_keys:
                for prerequisite in self.prerequisites.get(objective_key, frozenset()):
                    required.update(activities_of.get(prerequisite, ()))
            # One activity may advance the dependent objective and its prerequisite at once; it
            # cannot wait for itself, so its own key never becomes a requirement of itself.
            required.discard(key)
            requirements[key] = frozenset(required)
        return requirements

    def _place(self, candidate: ActivityCandidate, requirements: frozenset[str]) -> None:
        """Place one activity, or record the typed reason it was deferred.

        Args:
            candidate: Activity to place, already validated.
            requirements: Prerequisite activity keys that must finish before it.
        """
        blocked_activities = tuple(
            sorted(key for key in candidate.depends_on_keys if key in self.deferred)
        )
        unavailable_objectives = {
            prerequisite
            for objective_key in candidate.objective_keys
            for prerequisite in self.prerequisites.get(objective_key, frozenset())
            if prerequisite not in self.scheduled_objectives
            # An activity may advance the dependent objective and its prerequisite together; it
            # cannot wait for itself, and both outcomes are covered when it is scheduled.
            and prerequisite not in candidate.objective_keys
            and self.objectives_by_key[prerequisite].target_id not in self.evidenced
        }
        if blocked_activities or unavailable_objectives:
            self._defer(
                candidate,
                DeferralReason.BLOCKED_PREREQUISITE,
                blocked_by=blocked_activities,
                blocked_objectives=tuple(sorted(unavailable_objectives)),
            )
            return
        cap = self.request.total_cap_minutes
        if cap is not None and self.scheduled_total + candidate.minutes > cap:
            self._defer(candidate, DeferralReason.TOTAL_CAP_REACHED)
            return
        # Deferred requirements cannot hold the start week back: a declared prerequisite activity
        # would already have blocked this activity, and an expanded one belongs to a prerequisite
        # objective that is still covered by another scheduled activity.
        start_week = max(
            (self.last_week[key] for key in requirements if key in self.last_week), default=1
        )
        if not self._place_pieces(candidate, start_week):
            self._defer(candidate, DeferralReason.NO_CAPACITY)

    def _place_pieces(self, candidate: ActivityCandidate, start_week: int) -> bool:
        """Try to place every piece of one activity at or after the allowed week.

        The attempt works on a copy of the remaining minutes, so a piece that cannot be placed
        discards the whole attempt and leaves the plan exactly as it was: a split activity is never
        left half scheduled.

        Args:
            candidate: Activity to place.
            start_week: One-based earliest week the activity may start in.

        Returns:
            True when every piece was placed and committed; False when none was.
        """
        pieces = _pieces(candidate)
        tentative = list(self.remaining)
        cursor = start_week
        weeks: list[int] = []
        for piece in pieces:
            week = _first_week_with_room(tentative, piece.minutes, cursor)
            if week is None:
                return False
            tentative[week - 1] -= piece.minutes
            cursor = week
            weeks.append(week)
        self.remaining = tentative
        for piece, week in zip(pieces, weeks, strict=True):
            self.weeks[week - 1].append(self._activity(candidate, piece))
        self.scheduled_total += candidate.minutes
        self.last_week[candidate.key] = weeks[-1]
        self.scheduled_objectives.update(candidate.objective_keys)
        return True

    def _activity(self, candidate: ActivityCandidate, piece: _Piece) -> Activity:
        """Build one scheduled `Activity` record from a candidate and one of its pieces.

        Args:
            candidate: Activity candidate that was placed.
            piece: Atomic piece placed in one week.

        Returns:
            The contract activity, carrying canonical identifiers and the declared prerequisites
            mapped to their identifiers in sorted order.
        """
        return Activity(
            id=piece.identifier,
            title=piece.title,
            activity_type=candidate.activity_type,
            objective_ids=tuple(self.objective_ids_by_key[key] for key in candidate.objective_keys),
            minutes=piece.minutes,
            deliverable=piece.deliverable,
            rationale=candidate.rationale,
            depends_on=tuple(
                sorted(self.activity_ids_by_key[key] for key in candidate.depends_on_keys)
            ),
        )

    def _defer(
        self,
        candidate: ActivityCandidate,
        reason: DeferralReason,
        *,
        blocked_by: tuple[ProposalKey, ...] = (),
        blocked_objectives: tuple[ProposalKey, ...] = (),
    ) -> None:
        """Record one activity the plan does not schedule, with the typed reason.

        Args:
            candidate: Activity that was not placed.
            reason: Why it was left out.
            blocked_by: Deferred prerequisite activity keys, when the reason is a blockage.
            blocked_objectives: Unavailable prerequisite objective keys, when the reason is a
                blockage.
        """
        self.deferred[candidate.key] = DeferredActivity(
            key=candidate.key,
            activity_id=candidate.id,
            reason=reason,
            blocked_by=blocked_by,
            blocked_objectives=blocked_objectives,
        )

    def _plan(self) -> PlanVersion:
        """Build the draft plan version from the committed placements.

        Returns:
            A proposed plan with weeks 1..n in order, one explicit capacity per week, every
            proposed objective in its declared target set, and each objective no scheduled
            activity advances listed uncovered with its reason.
        """
        weeks = tuple(
            PlanWeek(week=position, activities=tuple(activities))
            for position, activities in enumerate(self.weeks, start=1)
        )
        return PlanVersion(
            id=self.request.plan_id,
            version=self.request.plan_version,
            approval_state=PlanApprovalState.PROPOSED,
            input_versions=self.request.input_versions,
            objective_ids=tuple(
                sorted(objective.id for objective in self.objectives_by_key.values())
            ),
            weeks=weeks,
            week_capacity_minutes=self.request.week_capacity_minutes,
            total_cap_minutes=self.request.total_cap_minutes,
            uncovered_objectives=self._uncovered(),
        )

    def _essential_ids(self) -> tuple[ObjectiveId, ...]:
        """Return the canonical identifiers of the objectives that must be covered.

        Returns:
            Essential objective identifiers, sorted, which is the target set
            `validate_schedule` checks completeness against.
        """
        return tuple(
            sorted(
                objective.id for objective in self.objectives_by_key.values() if objective.essential
            )
        )

    def _uncovered(self) -> tuple[UncoveredObjective, ...]:
        """Return every objective no scheduled activity advances, with its reason.

        Returns:
            Uncovered objectives sorted by canonical identifier, so the list does not depend on the
            order the proposal declared them in.
        """
        uncovered = [
            UncoveredObjective(objective_id=objective.id, reason=self._uncovered_reason(key))
            for key, objective in self.objectives_by_key.items()
            if key not in self.scheduled_objectives
        ]
        uncovered.sort(key=lambda entry: entry.objective_id)
        return tuple(uncovered)

    def _uncovered_reason(self, key: str) -> UncoveredReason:
        """Explain why one objective is not covered, deterministically and honestly.

        Args:
            key: Proposal key of the uncovered objective.

        Returns:
            One sentence naming each reason that applies, in a fixed order: no proposed activity,
            blocked prerequisites, capacity, then accepted evidence. A learner can act on each
            reason, and no objective is left without one (Engine Spec §5.2 step 9).
        """
        objective = self.objectives_by_key[key]
        advancing = [
            candidate
            for candidate in self.activities_by_key.values()
            if key in candidate.objective_keys
        ]
        left_out = [
            (candidate, self.deferred[candidate.key])
            for candidate in advancing
            if candidate.key in self.deferred
        ]
        reasons: list[str] = []
        if not advancing:
            reasons.append("no proposed activity advances it")
        blocked_objectives = sorted(
            {blocked for _, entry in left_out for blocked in entry.blocked_objectives}
        )
        if blocked_objectives:
            reasons.append(
                "prerequisite objectives are unavailable and no accepted evidence satisfies them: "
                + ", ".join(blocked_objectives)
            )
        blocked_activities = sorted(
            {blocked for _, entry in left_out for blocked in entry.blocked_by}
        )
        if blocked_activities:
            reasons.append(
                "prerequisite activities are unscheduled: " + ", ".join(blocked_activities)
            )
        capacity_minutes = sum(
            candidate.minutes
            for candidate, entry in left_out
            if entry.reason is not DeferralReason.BLOCKED_PREREQUISITE
        )
        if capacity_minutes:
            reasons.append(
                f"{capacity_minutes} minutes of proposed activity did not fit the declared capacity"
            )
        if objective.target_id in self.evidenced:
            reasons.append(f"accepted evidence already demonstrates {objective.target_id}")
        if not reasons:
            reasons.append("no declared week could hold its activities")
        return "Not scheduled: " + "; ".join(reasons) + "."

    def _satisfied_prerequisites(self) -> tuple[SatisfiedPrerequisite, ...]:
        """Report prerequisite edges accepted evidence satisfied instead of a scheduled activity.

        Returns:
            One record per `(objective, prerequisite)` edge whose prerequisite objective is
            uncovered but whose target accepted evidence demonstrates, sorted so the report does
            not depend on set iteration (T13).
        """
        satisfied = {
            (objective_key, prerequisite_key)
            for objective_key in self.scheduled_objectives
            for prerequisite_key in self.prerequisites.get(objective_key, frozenset())
            if prerequisite_key not in self.scheduled_objectives
            and self.objectives_by_key[prerequisite_key].target_id in self.evidenced
        }
        return tuple(
            SatisfiedPrerequisite(
                objective_key=objective_key,
                prerequisite_key=prerequisite_key,
                target_id=self.objectives_by_key[prerequisite_key].target_id,
            )
            for objective_key, prerequisite_key in sorted(satisfied)
        )


# -------------------------------------------------------------------------------------------------
# Proposal validation (I2.02; Engine Spec §4.2, §5.2 step 6; IDD §7.2; ADR-009 decision 2).
#
# `schedule_plan` places what a planner proposed; this gate is what the proposal passes first. The
# planner is a model helper, so its output is untrusted: a slug may not exist, a criterion may
# restate "understanding", an activity may carry no deliverable, a rubric may judge two criteria
# under one identifier, and a narrative may assert a verdict about the person. Each of those is
# refused with a typed error naming the field, never repaired in place, because validation that
# rewrites the output would hide what the model actually asserted (ADR-008 decision 2).
# -------------------------------------------------------------------------------------------------

#: Phrases that state a mastery, readiness or hiring-probability judgement about the learner.
#:
#: ADR-009 and the planner prompt forbid such a claim about a person, and I2.02 requires it to be
#: refused rather than stripped: a removed sentence would leave a criterion nobody can judge while
#: hiding that the model asserted a verdict (D-12; IDD §5.2 "no unsupported readiness assertions").
#: The entries are phrases rather than bare nouns on purpose. A rubric criterion may legitimately
#: *forbid* a claim — the scripted planner's own criterion reads "makes no claim of
#: distributed-systems mastery beyond the compared patterns" — and a probe for the noun would
#: refuse that prohibition as if it were the claim it forbids.
FORBIDDEN_CLAIM_PHRASES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        "mastery",
        (
            "mastery of",
            "has mastery",
            "achieves mastery",
            "achieved mastery",
            "demonstrates mastery",
            "mastered",
            "mastering",
            "expert level",
            "expert-level",
        ),
    ),
    (
        "readiness",
        (
            "readiness",
            "job-ready",
            "job ready",
            "work-ready",
            "career-ready",
            "is ready for",
            "are ready for",
            "ready for a role",
            "ready for the role",
            "ready to apply for",
            "ready to be hired",
            "ready for employment",
        ),
    ),
    (
        "hiring probability",
        (
            "hiring probability",
            "probability of being hired",
            "chance of being hired",
            "chances of being hired",
            "employability",
            "guaranteed job",
            "guaranteed hire",
            "guaranteed offer",
            "guarantee of a job",
            "guarantees employment",
            "will be hired",
            "likely to be hired",
        ),
    ),
)

#: Phrases that name a mental state instead of a behaviour an assessor can observe.
#:
#: Engine Spec §3.1 makes an objective's action observable and IDD §5.1 requires a criterion
#: judgement to "point to the actual response excerpt or artefact observation", so a criterion or
#: an evidence statement resting on "understanding" cannot be judged at all. Matched case-folded
#: against the whole field, which is why `knows` and `knowledge` are listed separately.
NON_OBSERVABLE_PHRASES: Final[tuple[str, ...]] = (
    "understand",
    "knows",
    "knowledge",
    "appreciates",
    "appreciation",
    "is aware",
    "awareness",
    "familiar with",
    "familiarity",
    "comprehends",
    "comprehension",
    "grasps",
    "grasp of",
    "insight into",
    "intuitively",
    "feels confident",
    "confidence with",
    "realises",
    "realizes",
    "internalises",
    "internalizes",
)

#: Stems of actions an assessor can see in submitted work.
#:
#: Each stem is matched with any suffix and any case, so `name`, `names` and `named` all count, and
#: a stem such as `stat` covers `state`, `states`, `stated` and `statement`. The list is
#: deliberately broad: its only job is to require a behaviour, because the mental-state rule above
#: is what refuses a criterion that is really a claim about understanding. A text with no action at
#: all — a bare slug, a level, an adjective — is what it still catches.
OBSERVABLE_ACTION_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"\b(?:"
    r"nam|stat|design|compar|choos|explan|writ|wrote|written|show|shown|produc|implement|identif|"
    r"describ|demonstrat|calculat|trac|select|list|outlin|justif|refactor|debug|build|built|quot|"
    r"pair|map|sketch|test|appl|match|label|record|annotat|reproduc|diagnos|carr|contain|answer|"
    r"run|set|plac|giv|check|review|document|summaris|summariz|decompos|estimat|prioritis|"
    r"prioritiz|enumerat|articulat|classif|group|order|rank|configure|measur|profil|validat|reject|"
    r"handl|retry|illustrat|assert|mention"
    r")\w*",
    re.IGNORECASE,
)

#: Markup a narrative or assumption must not carry, as `(description, pattern)` pairs.
#:
#: Narratives and assumptions are the only model prose in the plan document: the renderer inserts
#: each one as a paragraph, so a tag would rely on the sanitiser and a block opener would turn
#: prose into document structure the reader did not approve (ADR-006; I2.05 renders the section
#: shape from records, not from text). The patterns are matched against the stripped paragraph.
FORBIDDEN_MARKUP: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("a raw HTML tag or comment", re.compile(r"<\s*/?\s*[A-Za-z!][^<>]*>")),
    ("a Markdown block opener", re.compile(r"^(?:#|>|\||```|~~~|[-*+]\s|\d+[.)]\s)")),
    ("inline Markdown formatting", re.compile(r"\*\*|__|`|!?\[[^\]\n]*\]\(")),
)


class ProposalRefusal(ContractValidationError):
    """Typed refusal of one planner proposal, carrying the location a caller repairs.

    `ContractValidationError` carries the D-06 code, so a caller can map the refusal without
    parsing text; this subclass adds the one fact a repair needs, the path of the offending field.
    The path names identifiers the proposal itself declared — a proposal key, a section name or a
    criterion id — rather than a list position, so it still finds the field after an edit reorders
    the tuple. The offending sentence is never included: D-06 allows an identifier, a version or a
    count in a detail, and prose is untrusted content (T09).

    Attributes:
        field: Dotted path of the field that failed, for example
            `activities[idempotent-write-design].rubric.criteria[rubric:x].observable_evidence`.
    """

    def __init__(self, code: ErrorCode, message: str, *, field: str) -> None:
        """Build one located refusal.

        Args:
            code: Closed D-06 error code the refusal maps to.
            message: Safe explanation naming the invariant and the offending key or slug.
            field: Dotted path of the field the caller repairs.
        """
        super().__init__(code, message)
        self.field = field


class _LocatedText(NamedTuple):
    """One free-text field of a proposal, beside the path a refusal reports.

    Attributes:
        field: Dotted path of the field, for example `objectives[api-idempotency].criteria[0]`.
        text: The text the planner wrote there, checked and never echoed in a refusal.
    """

    field: str
    text: str


def validate_plan_proposal(
    proposal: PlanProposal,
    *,
    reviewed_target_ids: Collection[SkillId | ConceptId],
) -> PlanProposal:
    """Validate one planner proposal as a proposal, before anything is scheduled from it.

    Pure and deterministic: no clock, no randomness, no I/O and no model call. The reviewed
    catalogue arrives as an argument, so the same proposal and the same catalogue always produce
    either the same object back or the same refusal. The checks run in the order a repair needs
    them — the key space, catalog membership, forbidden claims, then objective criteria, activity
    completeness, rubric integrity and plain text — so the first refusal is the one to fix first.
    The claim rule runs before the per-record rules because a verdict about the person is refused
    wherever it appears, while a criterion that also carries one is re-judged after the claim is
    gone.

    Args:
        proposal: Proposal the planner returned, already parsed by its strict model.
        reviewed_target_ids: Canonical identifiers of the reviewed catalogue version the generation
            pinned; the only targets a proposal may name (I2.02; Engine Spec §5.2 step 1).

    Returns:
        The very object that was passed in. Validation never rewrites, reorders or narrows the
        planner's output, so a reviewer reads exactly what the model asserted.

    Raises:
        ProposalRefusal: With `UNKNOWN_REFERENCE` for a target, objective key or prerequisite key
            the reviewed catalogue or the proposal does not contain, and with `INVALID_DOCUMENT`
            for every other defect this gate names. Each refusal carries the field to repair.
    """
    reviewed = frozenset(reviewed_target_ids)
    _require_unique_keys(proposal)
    _require_reviewed_targets(proposal, reviewed)
    _require_no_forbidden_claim(proposal)
    _require_observable_criteria(proposal)
    _require_complete_activities(proposal)
    _require_rubric_integrity(proposal)
    _require_plain_prose(proposal)
    return proposal


def _reject(code: ErrorCode, field: str, message: str) -> NoReturn:
    """Raise one located proposal refusal.

    Args:
        code: Closed error code the refusal maps to.
        field: Dotted path of the offending field.
        message: Safe explanation naming the invariant and the offending key or slug.

    Raises:
        ProposalRefusal: Always; the function exists so no raising site spells a code as a string.
    """
    raise ProposalRefusal(code, message, field=field)


def _require_unique_keys(proposal: PlanProposal) -> None:
    """Require every objective and activity key in a proposal to name exactly one thing.

    `PlanProposal` refuses a repeated key already, so this guard only fires for a value built
    without model validation. It stays first because a repeated key makes every later field path
    ambiguous, and it is the defect a repair should fix before anything else.

    Args:
        proposal: Proposal under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when an objective or an activity key is declared
            twice; the message names the key and the tuple it repeats in.
    """
    for noun, group, keys in (
        (
            "objective",
            "objectives",
            tuple(objective.key for objective in proposal.objectives),
        ),
        (
            "activity",
            "activities",
            tuple(activity.key for activity in proposal.activities),
        ),
    ):
        seen: set[str] = set()
        for key in keys:
            if key in seen:
                _reject(
                    ErrorCode.INVALID_DOCUMENT,
                    f"{group}[{key}].key",
                    f"{noun} key {key} is proposed twice; the runtime mints one identifier "
                    "from each key, so a repeated key would name two records with one "
                    "identifier (Engine Spec §3.1; I2.02 rejects a duplicate key).",
                )
            seen.add(key)


def _require_reviewed_targets(proposal: PlanProposal, reviewed: frozenset[str]) -> None:
    """Require every proposed target to be a member of the reviewed catalogue.

    A proposal's only target field is `ProposedObjective.target_id`. `ProposedRubric` carries no
    target of its own because it judges the activity it is attached to, so the target set a rubric
    judges is exactly the objective set this rule checks; an activity's objectives are required to
    resolve and to be reviewed, which is what makes its rubric's target reviewed too.

    Args:
        proposal: Proposal under validation.
        reviewed: Canonical identifiers of the reviewed catalogue version.

    Raises:
        ProposalRefusal: With `UNKNOWN_REFERENCE` when an objective names a target the reviewed
            catalogue does not contain; the refusal names the objective key, the slug and the field.
    """
    for objective in proposal.objectives:
        if objective.target_id in reviewed:
            continue
        _reject(
            ErrorCode.UNKNOWN_REFERENCE,
            f"objectives[{objective.key}].target_id",
            f"objective {objective.key} targets {objective.target_id}, which the reviewed "
            "catalogue version does not contain; I2.02 admits only catalogue members, because a "
            "plan cannot schedule work towards a target nothing reviewed (Engine Spec §5.2).",
        )


def _require_observable_criteria(proposal: PlanProposal) -> None:
    """Require every objective criterion to name behaviour an assessor can observe.

    IDD §3.3 `TARGETS` requires explicit criteria and Engine Spec §3.1 makes an objective's action
    observable. A criterion the assessor can only read as a mental state — "understands the replay
    rule" — cannot be judged from a submitted answer, and a criterion with no action at all names
    no behaviour either, so both are refused.

    Args:
        proposal: Proposal under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when an objective carries no criterion, when one
            restates a mental state, or when one names no observable action.
    """
    for objective in proposal.objectives:
        _require_observable(f"objectives[{objective.key}].criteria", tuple(objective.criteria))


def _require_observable(field: str, texts: Sequence[str]) -> None:
    """Require a criterion tuple to be non-empty and every statement in it to be observable.

    Args:
        field: Path of the tuple, for the refusal.
        texts: Criterion statements in declaration order.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when the tuple is empty or a statement fails
            `_require_observable_text`.
    """
    if not texts:
        _reject(
            ErrorCode.INVALID_DOCUMENT,
            field,
            f"{field} carries no criterion; IDD §3.3 requires explicit criteria for every "
            "objective, so an objective with none could never be judged (I2.02).",
        )
    for position, text in enumerate(texts):
        _require_observable_text(f"{field}[{position}]", text)


def _require_observable_text(field: str, text: str) -> None:
    """Require one criterion or evidence statement to name observable behaviour.

    Args:
        field: Path of the statement, for the refusal.
        text: Statement the planner wrote.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when the statement restates a mental state, or
            when it contains no observable action at all. The refusal names the field, never the
            sentence.
    """
    folded = text.casefold()
    for phrase in NON_OBSERVABLE_PHRASES:
        if phrase in folded:
            _reject(
                ErrorCode.INVALID_DOCUMENT,
                field,
                f"{field} restates a mental state rather than observable behaviour; IDD §5.1 "
                "requires a criterion judgement to point at the response excerpt or the "
                "artefact, so a claim about understanding cannot be judged (I2.02).",
            )
    if OBSERVABLE_ACTION_PATTERN.search(text) is None:
        _reject(
            ErrorCode.INVALID_DOCUMENT,
            field,
            f"{field} names no observable behaviour; Engine Spec §3.1 makes an objective's "
            "action something the learner demonstrably does, so a criterion without an action "
            "leaves the assessor nothing to check (I2.02).",
        )


def _require_complete_activities(proposal: PlanProposal) -> None:
    """Require every activity to be checkable, budgeted, purposeful and schedulable.

    The strict model already refuses a blank deliverable, a non-positive estimate, an empty
    objective tuple and an unknown reference, so this guard only fires for a value built without
    validation. It stays because these four fields are exactly what the scheduler and the reviewer
    read: minutes for capacity, a deliverable to inspect, an objective to cover and prerequisites
    to order by.

    Args:
        proposal: Proposal under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` for a blank deliverable, a minute budget that is
            not a positive integer, or an activity that advances no objective; with
            `UNKNOWN_REFERENCE` for an objective or prerequisite key the proposal does not declare.
    """
    objectives = frozenset(objective.key for objective in proposal.objectives)
    activities = frozenset(activity.key for activity in proposal.activities)
    for activity in proposal.activities:
        base = f"activities[{activity.key}]"
        if not activity.deliverable.strip():
            _reject(
                ErrorCode.INVALID_DOCUMENT,
                f"{base}.deliverable",
                f"activity {activity.key} states no deliverable; Engine Spec §5.2 step 6 "
                "requires what the learner produces, or a reviewer has nothing to inspect "
                "(I2.02).",
            )
        minutes = activity.minutes
        if not _is_positive_integer(minutes):
            _reject(
                ErrorCode.INVALID_DOCUMENT,
                f"{base}.minutes",
                f"activity {activity.key} estimates {minutes!r} minutes; Engine Spec §5.2 "
                "stores minutes as positive integers, so a fractional, boolean or non-positive "
                "estimate cannot be placed or summed (I2.02).",
            )
        if not activity.objective_keys:
            _reject(
                ErrorCode.INVALID_DOCUMENT,
                f"{base}.objective_keys",
                f"activity {activity.key} advances no objective; Engine Spec §3.1 requires "
                "every activity to serve at least one objective, or nothing could count it as "
                "coverage (I2.02).",
            )
        for key in activity.objective_keys:
            if key not in objectives:
                _reject(
                    ErrorCode.UNKNOWN_REFERENCE,
                    f"{base}.objective_keys",
                    f"activity {activity.key} advances objective {key}, which the proposal does "
                    "not declare; I2.02 rejects an unresolved key because nothing would mint its "
                    "identifier.",
                )
        for key in activity.depends_on_keys:
            if key not in activities:
                _reject(
                    ErrorCode.UNKNOWN_REFERENCE,
                    f"{base}.depends_on_keys",
                    f"activity {activity.key} depends on activity {key}, which the proposal does "
                    "not declare; I2.02 rejects an unresolved prerequisite because no schedule "
                    "could satisfy it.",
                )


def _is_positive_integer(value: object) -> bool:
    """Return whether one value is a positive integer minute budget.

    A boolean is refused even though Python treats it as an `int`, because a model that answered
    `true` for a duration has not estimated minutes. The parameter is typed `object` on purpose:
    the guard exists for a proposal built without model validation, where the field can hold
    anything.

    Args:
        value: Candidate estimate the activity carries.

    Returns:
        True when the value is an integer of at least one minute.
    """
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _require_rubric_integrity(proposal: PlanProposal) -> None:
    """Require every proposed rubric to be judgeable before it is frozen.

    ADR-009 decision 2 freezes a rubric only after its criteria have unique identifiers,
    observable evidence and at least one required criterion. The strict rubric model refuses a
    repeated criterion id already; the remaining rules are this gate's, because a rubric that is
    ambiguous, unjudgeable or unable to fail would be frozen before the learner answers and could
    never be corrected.

    Args:
        proposal: Proposal under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when a rubric carries no criterion, states no
            required criterion, repeats a criterion id, reuses another activity's rubric
            identifier, or carries evidence that is not observable.
    """
    booked: dict[str, str] = {}
    for activity in proposal.activities:
        rubric = activity.rubric
        if rubric is None:
            continue
        field = f"activities[{activity.key}].rubric"
        holder = booked.get(rubric.id)
        if holder is not None:
            _reject(
                ErrorCode.INVALID_DOCUMENT,
                f"{field}.id",
                f"activities {holder} and {activity.key} both propose rubric {rubric.id}; a "
                "frozen rubric is keyed by its own identifier, so one identifier cannot name two "
                "rubrics (ADR-009 decision 2; I2.02).",
            )
        booked[rubric.id] = activity.key
        _require_required_criterion(field, rubric)
        seen: set[str] = set()
        for criterion in rubric.criteria:
            if criterion.id in seen:
                _reject(
                    ErrorCode.INVALID_DOCUMENT,
                    f"{field}.criteria[{criterion.id}].id",
                    f"rubric {rubric.id} states criterion {criterion.id} twice; I4.02 validates "
                    "exactly one result per criterion id, so a repeated id leaves that "
                    "criterion's verdict undefined (ADR-009 decision 2; I2.02).",
                )
            seen.add(criterion.id)
            _require_observable_text(
                f"{field}.criteria[{criterion.id}].observable_evidence",
                criterion.observable_evidence,
            )


def _require_required_criterion(field: str, rubric: ProposedRubric) -> None:
    """Require a rubric to state at least one criterion and at least one required criterion.

    Args:
        field: Path of the rubric, for the refusal.
        rubric: Proposed rubric under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when the rubric carries no criterion, or when no
            criterion is required. I4.02 fails an assessment only on a required criterion, so a
            rubric without one could never report a failure (ADR-009 decision 2).
    """
    if not rubric.criteria:
        _reject(
            ErrorCode.INVALID_DOCUMENT,
            f"{field}.criteria",
            f"rubric {rubric.id} states no criterion; IDD §7.3 shows the learner the criteria "
            "before an attempt, so a rubric with none judges nothing (I2.02).",
        )
    if not any(criterion.required for criterion in rubric.criteria):
        _reject(
            ErrorCode.INVALID_DOCUMENT,
            f"{field}.criteria",
            f"rubric {rubric.id} states no required criterion; I4.02 fails an assessment only on "
            "a required criterion, so a rubric whose criteria are all optional could never report "
            "a failure (ADR-009 decision 2).",
        )


def _require_no_forbidden_claim(proposal: PlanProposal) -> None:
    """Refuse a proposal that states a mastery, readiness or hiring-probability claim.

    D-12 and the planner prompt forbid a verdict about the person, and I2.02 requires the claim to
    be refused rather than removed: a stripped sentence leaves a criterion nobody can judge while
    hiding that the model asserted one. The scan covers every free-text field of the proposal,
    including the narratives and assumptions that reach the rendered document, and the refusal
    names the field and the claim family but never quotes the sentence.

    Args:
        proposal: Proposal under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when any free-text field carries such a claim.
    """
    for located in _proposal_texts(proposal):
        folded = located.text.casefold()
        for family, phrases in FORBIDDEN_CLAIM_PHRASES:
            if any(phrase in folded for phrase in phrases):
                _reject(
                    ErrorCode.INVALID_DOCUMENT,
                    located.field,
                    f"{located.field} states a {family} claim about the learner; D-12 and IDD "
                    "§5.2 refuse an unsupported verdict about a person, and I2.02 requires the "
                    "claim to be rejected rather than stripped.",
                )


def _require_plain_prose(proposal: PlanProposal) -> None:
    """Require every narrative and assumption to be one plain paragraph.

    Narratives and assumptions are the only model prose the plan document renders, each inserted
    as a paragraph. `PlainProse` already refuses a line break; this gate refuses the markup a
    single line can still carry, so the renderer never has to interpret model text as structure
    or HTML (ADR-006; I2.05 derives the section shape from records).

    Args:
        proposal: Proposal under validation.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when a narrative or assumption carries raw HTML
            or Markdown that would render as structure; the refusal names the section and the
            markup kind, never the text.
    """
    for narrative in proposal.narratives:
        _require_plain_text(f"narratives[{narrative.section.value}].text", narrative.text)
    for position, assumption in enumerate(proposal.assumptions):
        _require_plain_text(f"assumptions[{position}]", assumption)


def _require_plain_text(field: str, text: str) -> None:
    """Require one narrative or assumption to carry no markup.

    Args:
        field: Path of the field, for the refusal.
        text: Text the planner wrote.

    Raises:
        ProposalRefusal: With `INVALID_DOCUMENT` when the paragraph carries markup; the refusal
            names the kind of markup it carries and never the text itself.
    """
    paragraph = text.strip()
    for description, pattern in FORBIDDEN_MARKUP:
        if pattern.search(paragraph) is not None:
            _reject(
                ErrorCode.INVALID_DOCUMENT,
                field,
                f"{field} carries {description}; a narrative or assumption is one plain "
                "paragraph, because the renderer would otherwise treat model prose as document "
                "structure or HTML (ADR-006; I2.02).",
            )


def _proposal_texts(proposal: PlanProposal) -> tuple[_LocatedText, ...]:
    """Collect every free-text field of a proposal with the path a refusal reports.

    Args:
        proposal: Proposal under validation.

    Returns:
        Each field the planner wrote prose in, in document order, so "anywhere in the proposal" is
        a single loop a reviewer can check against the model's field set.
    """
    located: list[_LocatedText] = []
    for objective in proposal.objectives:
        base = f"objectives[{objective.key}]"
        located.append(_LocatedText(f"{base}.observable_action", objective.observable_action))
        if objective.depth is not None:
            located.append(_LocatedText(f"{base}.depth", objective.depth))
        located.extend(
            _LocatedText(f"{base}.criteria[{position}]", criterion)
            for position, criterion in enumerate(objective.criteria)
        )
    for activity in proposal.activities:
        base = f"activities[{activity.key}]"
        located.extend(
            (
                _LocatedText(f"{base}.title", activity.title),
                _LocatedText(f"{base}.activity_type", activity.activity_type),
                _LocatedText(f"{base}.deliverable", activity.deliverable),
                _LocatedText(f"{base}.rationale", activity.rationale),
            )
        )
        rubric = activity.rubric
        if rubric is not None:
            for criterion in rubric.criteria:
                located.extend(_rubric_criterion_texts(base, criterion))
    located.extend(
        _LocatedText(f"narratives[{narrative.section.value}].text", narrative.text)
        for narrative in proposal.narratives
    )
    located.extend(
        _LocatedText(f"assumptions[{position}]", assumption)
        for position, assumption in enumerate(proposal.assumptions)
    )
    return tuple(located)


def _rubric_criterion_texts(base: str, criterion: RubricCriterion) -> tuple[_LocatedText, ...]:
    """Collect the two prose fields of one rubric criterion with their paths.

    Args:
        base: Path of the activity whose rubric carries the criterion.
        criterion: Criterion to read.

    Returns:
        The statement and the observable evidence, each with its own field path.
    """
    field = f"{base}.rubric.criteria[{criterion.id}]"
    return (
        _LocatedText(f"{field}.statement", criterion.statement),
        _LocatedText(f"{field}.observable_evidence", criterion.observable_evidence),
    )
