"""Learning objectives, plan versions and the pure schedule validator.

Engine Spec §5.2 draws the line this module keeps: "The planner proposes observable objectives and
candidate activities, not a free-form timetable. A deterministic scheduler owns hard capacity and
dependency checks." So `LearningObjective`, `Activity`, `PlanWeek` and `PlanVersion` are the
records a planner proposes and a learner approves, and `validate_schedule` is the deterministic
check that decides whether a proposed version is schedulable at all. No model output, no clock, no
storage and no randomness reaches the validator.

The validator separates three outcomes that are easy to conflate:

* **Structurally invalid** — duplicate activity identifiers, a broken dependency order, an activity
  targeting an objective the plan does not declare, an essential objective silently dropped from the
  plan, or an objective declared uncovered while an activity covers it. These raise
  `ContractValidationError`; a plan that lies about its own scope must not reach a learner.
* **Infeasible** — the scheduled minutes exceed a week's capacity or the plan's hard cap. This is
  *reported* in `ScheduleValidation.problems` with `feasible=False`, not raised. A 60-minute sprint
  cannot hold a large dependency chain, and T12 makes "smaller coherent plan or honest
  infeasibility" a legitimate outcome, so a caller needs the numbers rather than an exception
  (IDD §7.2 "If a plan fails, return structured validation errors").
* **Incomplete but valid** — an essential objective is listed in `uncovered_objectives` with its
  reason. IDD §7.2 allows such a plan to be approved "only when uncovered essentials are clearly
  displayed", so the omission list is returned as data and never buried.

Minutes are strict integers in every field, capacities and caps are positive, and all arithmetic is
exact summation: Engine Spec §5.2 requires storing minutes as integers "avoiding floating-point
accumulation", and no code path here divides minutes into weeks.
"""

from __future__ import annotations

from collections.abc import Collection
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from .base import StrictModel
from .enums import ErrorCode
from .envelope import RecordVersion
from .ids import ActivityId, ConceptId, ObjectiveId, PlanId, ResourceId, SkillId
from .journey import TotalCapMinutes, WeeklyCapacityMinutes
from .knowledge import ContractValidationError

#: Estimated effort of one activity in exact minutes, always positive (Engine Spec §5.2 "positive
#: estimated minutes"; IDD §7.2 "positive estimated minutes").
ActivityMinutes = Annotated[int, Field(ge=1, strict=True)]

#: A summed minute amount, which may be zero when a week holds no activity.
MinuteTotal = Annotated[int, Field(ge=0, strict=True)]

#: One-based week index inside a plan (Engine Spec §5.2 `"week": 1`).
WeekNumber = Annotated[int, Field(ge=1, strict=True)]

#: Title of one activity, shown in the weekly roadmap (Engine Spec §5.2; PRD US-08).
ActivityTitle = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Kind of one activity, for example reading, project, diagnostic or revision.
#:
#: Engine Spec §5.2 requires an activity type but no specification enumerates its values — it only
#: names example kinds in prose ("readings, projects, diagnostics, mock interview practice, review
#: and buffer"). Following the B2 precedent for an unenumerated field, this is a documented
#: non-empty string whose vocabulary is owned by the objective/activity schemas of I2-01; closing it
#: here would invent a closed enum, which plan §5 makes a contract version event.
ActivityType = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Deliverable a learner produces for one activity (Engine Spec §5.2 "deliverables").
ActivityDeliverable = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Why one activity is in the plan, recorded so priority stays reviewable (Engine Spec §5.2 "Record
#: priority reasons").
ActivityRationale = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Observable action a learner performs to satisfy an objective (IDD §3.2; Engine Spec §3.1).
ObservableAction = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One criterion that decides whether an objective was met (IDD §3.3 `TARGETS` "Explicit criteria").
EvidenceCriterion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Approved depth of one objective, for example "explain and apply".
#:
#: Engine Spec §3.1 lists "context/depth" for an objective and no specification enumerates depth
#: values, so this is a documented non-empty string owned by I2-01, not an invented closed enum.
ObjectiveDepth = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Reason an essential objective is not covered by any activity (Engine Spec §5.2 "reasons for every
#: uncovered essential objective"; IDD §7.2).
UncoveredReason = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Week index of the first study week; Engine Spec §5.2 numbers plan weeks from one.
PLAN_WEEK_FIRST: Final[int] = 1


class PlanApprovalState(StrEnum):
    """Approval state of one plan version (Engine Spec §3.4 "plan_proposed -> plan_approved").

    Attributes:
        PROPOSED: Generated and awaiting the learner's review; generation alone completes nothing
            (PRD US-09).
        APPROVED: Reviewed and approved; the latest approved version stays active until a revision
            is approved (PRD US-09).
    """

    PROPOSED = "proposed"  # Engine Spec §3.4 `plan_proposed`.
    APPROVED = "approved"  # Engine Spec §3.4 `plan_approved`; IDD §7.2 "Active plan version".


class PlanInputKind(StrEnum):
    """One frozen planning input (Engine Spec §5.2 step 1).

    Engine Spec §5.2 starts planning with "Freeze reviewed job/profile/evidence/ontology versions
    and constraints"; each member is one of those five words and the value is its snake-case form.
    A plan version that records which versions it read can be re-validated later without guessing.

    Attributes:
        JOB: Reviewed job snapshot and requirement versions.
        PROFILE: Reviewed candidate profile version.
        EVIDENCE: Accepted evidence and skill-state projection version.
        ONTOLOGY: Skill, concept and prerequisite graph version.
        CONSTRAINTS: Journey constraints version.
    """

    JOB = "job"  # Engine Spec §5.2 step 1.
    PROFILE = "profile"  # Engine Spec §5.2 step 1.
    EVIDENCE = "evidence"  # Engine Spec §5.2 step 1.
    ONTOLOGY = "ontology"  # Engine Spec §5.2 step 1.
    CONSTRAINTS = "constraints"  # Engine Spec §5.2 step 1.


class PlanInputVersion(StrictModel):
    """Version of one frozen planning input.

    Attributes:
        kind: Which input this version identifies.
        version: Monotonic version of that input at the time the plan was generated. A stale
            expected version is what `STALE_VERSION` (D-06) exists for at commit time; here the
            value makes a regenerated draft auditable.
    """

    kind: PlanInputKind
    version: RecordVersion


class LearningObjective(StrictModel):
    """One testable learning outcome an activity can be scheduled against.

    IDD §3.2 defines the type as "Testable learning outcome | observable action, depth, target
    skill, criteria", and IDD §3.3 restricts `TARGETS` to a Skill or a Concept. The identifier is a
    canonical `objective:` slug because objectives persist across plan revisions ("Preserve stable
    objective IDs across plan revisions", IDD §7.2).

    Attributes:
        id: `objective:<slug>` canonical identifier (D-04).
        target_id: Canonical skill or concept the outcome is about (IDD §3.3 `TARGETS`).
        observable_action: What the learner demonstrably does, not what they read.
        depth: Approved depth of the outcome, when the reviewer states one.
        essential: Whether this objective must be covered for the plan to be complete. The set a
            plan is validated against is frozen from the reviewed objective version and passed to
            `validate_schedule`, so the validator never has to read storage.
        evidence_criteria: Criteria that decide whether the objective was met, at least one
            (IDD §3.3 `TARGETS` "Explicit criteria").
        version: Content version; changing the action, depth or criteria creates a new version
            rather than mutating this one (Engine Spec §3.1 LearningObjective "version").
    """

    id: ObjectiveId
    target_id: SkillId | ConceptId
    observable_action: ObservableAction
    depth: ObjectiveDepth | None = None
    essential: bool
    evidence_criteria: tuple[EvidenceCriterion, ...] = Field(min_length=1)
    version: RecordVersion


class Activity(StrictModel):
    """One scheduled unit of work inside a plan week.

    Attributes:
        id: `activity:<uuid7>` instance identifier (D-04). Engine Spec §5.2's example uses the
            call-scoped `a1`, which D-04 forbids in authoritative state, so a persisted activity
            uses its own prefix.
        title: Human-readable title for the weekly roadmap.
        activity_type: Kind of work, an unenumerated documented string owned by I2-01.
        objective_ids: Objectives this activity advances, at least one (Engine Spec §3.1).
        minutes: Estimated effort in exact integer minutes; every reading, project, assessment and
            revision counts against the budget (Engine Spec §5.2).
        deliverable: What the learner produces, so the activity is checkable.
        rationale: Why this activity is scheduled, including its priority reason.
        resource_ids: Canonical resources the activity uses, when retrieval has resolved them; an
            activity without resources is allowed and its source coverage is labelled at pack
            preparation time (PRD US-08).
        depends_on: Activities that must finish before this one starts (Engine Spec §5.2 "activity
            dependencies", IDD §7.2 precedence).
    """

    id: ActivityId
    title: ActivityTitle
    activity_type: ActivityType
    objective_ids: tuple[ObjectiveId, ...] = Field(min_length=1)
    minutes: ActivityMinutes
    deliverable: ActivityDeliverable
    rationale: ActivityRationale
    resource_ids: tuple[ResourceId, ...] = ()
    depends_on: tuple[ActivityId, ...] = ()

    @model_validator(mode="after")
    def _does_not_depend_on_itself(self) -> Self:
        """Refuse an activity that lists itself as a prerequisite.

        Returns:
            The validated activity unchanged.

        Raises:
            ValueError: If `depends_on` contains its own identifier, which no schedule could ever
                satisfy (IDD §7.2 precedence).
        """
        if self.id in self.depends_on:
            raise ValueError(
                f"activity {self.id} lists itself in depends_on; IDD §7.2 requires a prerequisite "
                "to be scheduled earlier, and no schedule can place an activity before itself."
            )
        return self


class PlanWeek(StrictModel):
    """One study week of a plan.

    Attributes:
        week: One-based week index; a plan's weeks are numbered 1..n in order (Engine Spec §5.2
            "exact week coverage").
        activities: Activities in the order the learner works through them. A week may be empty
            when its approved capacity is spent elsewhere.
    """

    week: WeekNumber
    activities: tuple[Activity, ...] = ()


class UncoveredObjective(StrictModel):
    """One objective the plan does not cover, with the reason the learner is shown.

    Attributes:
        objective_id: Objective that no activity in this plan covers.
        reason: Why it is deferred, so an incomplete plan is honest rather than silent
            (Engine Spec §5.2; IDD §7.2 "declare a required objective deferred").
    """

    objective_id: ObjectiveId
    reason: UncoveredReason


class PlanVersion(StrictModel):
    """One immutable, versioned plan proposal for a journey.

    Attributes:
        id: `plan:<uuid7>` instance identifier (D-04).
        version: Monotonic plan version; approval and revision compare against it so a regenerated
            draft cannot change the active plan (PRD US-09, Engine Spec §5.2 step 9).
        approval_state: Whether the learner has approved this version.
        input_versions: Versions of the frozen planning inputs, one per `PlanInputKind`.
        objective_ids: Objectives this plan targets, at least one (Engine Spec §3.1 objective IDs).
        weeks: Study weeks numbered 1..n, at least one.
        week_capacity_minutes: Effective capacity of each week, in the same order; one entry per
            week, because Engine Spec §5.2 requires an explicit capacity rather than an assumed
            daily availability.
        total_cap_minutes: Hard ceiling for the whole plan, when the journey has one.
        uncovered_objectives: Objectives this version deliberately does not cover, each with a
            reason. A plan that omits an essential objective without listing it fails validation.
    """

    id: PlanId
    version: RecordVersion
    approval_state: PlanApprovalState
    input_versions: tuple[PlanInputVersion, ...] = Field(min_length=1)
    objective_ids: tuple[ObjectiveId, ...] = Field(min_length=1)
    weeks: tuple[PlanWeek, ...] = Field(min_length=1)
    week_capacity_minutes: tuple[WeeklyCapacityMinutes, ...] = Field(min_length=1)
    total_cap_minutes: TotalCapMinutes | None = None
    uncovered_objectives: tuple[UncoveredObjective, ...] = ()

    @model_validator(mode="after")
    def _weeks_capacities_and_objectives_line_up(self) -> Self:
        """Require one capacity per week, weeks numbered 1..n, and unique declared objectives.

        Returns:
            The validated plan version unchanged.

        Raises:
            ValueError: If the capacities do not number one per week, if the week numbers are not
                exactly 1..n in order, if an input kind or objective is declared twice, or if an
                objective is declared uncovered twice. Each case makes a per-week budget or a
                coverage statement ambiguous, which Engine Spec §5.2 forbids.
        """
        if len(self.week_capacity_minutes) != len(self.weeks):
            raise ValueError(
                f"plan has {len(self.weeks)} weeks but {len(self.week_capacity_minutes)} weekly "
                "capacities; Engine Spec §5.2 requires the effective capacity of every week, so no "
                "week may be scheduled against an assumed capacity."
            )
        for position, week in enumerate(self.weeks, start=PLAN_WEEK_FIRST):
            if week.week != position:
                raise ValueError(
                    f"plan week {week.week} is listed at position {position}; Engine Spec §5.2 "
                    "requires exact week coverage, so weeks are numbered 1..n in order."
                )
        input_kinds = [entry.kind for entry in self.input_versions]
        if len(set(input_kinds)) != len(input_kinds):
            raise ValueError(
                "a plan records one version per frozen input kind; Engine Spec §5.2 step 1 freezes "
                "each reviewed input once, so a repeated kind is ambiguous."
            )
        if len(set(self.objective_ids)) != len(self.objective_ids):
            raise ValueError(
                "a plan declares each target objective once; a repeated objective makes the "
                "coverage check ambiguous (Engine Spec §5.2 step 9)."
            )
        uncovered_ids = [entry.objective_id for entry in self.uncovered_objectives]
        if len(set(uncovered_ids)) != len(uncovered_ids):
            raise ValueError(
                "a plan declares each uncovered objective once with one reason, so the learner is "
                "shown a single deferral decision (Engine Spec §5.2)."
            )
        return self


class ScheduleProblemKind(StrEnum):
    """Closed set of ways a plan exceeds a declared budget (Engine Spec §5.2; IDD §7.2).

    These are the infeasibilities a scheduler reports rather than drops the plan for: a learner can
    still be offered a smaller coherent plan or an explicit deferral (T12).

    Attributes:
        WEEK_CAPACITY_EXCEEDED: A week schedules more minutes than its own capacity (IDD §7.2
            "require sum(activity minutes) <= available minutes for that week").
        TOTAL_CAP_EXCEEDED: The plan schedules more minutes than its hard total cap (IDD §7.2
            "require total scheduled minutes <= declared hard cap, if present").
    """

    WEEK_CAPACITY_EXCEEDED = "week_capacity_exceeded"  # IDD §7.2; Engine Spec §5.2.
    TOTAL_CAP_EXCEEDED = "total_cap_exceeded"  # IDD §7.2; Engine Spec §5.2.


class WeekLoad(StrictModel):
    """Scheduled minutes against capacity for one plan week.

    Attributes:
        week: One-based week index.
        capacity_minutes: Effective capacity the plan declared for that week.
        scheduled_minutes: Exact sum of the minutes of the week's activities.
        over_by_minutes: Minutes the week schedules beyond its capacity, zero when it fits.
    """

    week: WeekNumber
    capacity_minutes: WeeklyCapacityMinutes
    scheduled_minutes: MinuteTotal
    over_by_minutes: MinuteTotal


class ScheduleProblem(StrictModel):
    """One reported budget overrun, with the numbers a learner needs to see why.

    Attributes:
        kind: Which budget was exceeded.
        week: Week the overrun belongs to, or `None` for the plan-wide total cap.
        over_by_minutes: Exact minutes scheduled beyond the budget, always positive so a problem
            never carries a meaningless zero.
    """

    kind: ScheduleProblemKind
    week: WeekNumber | None = None
    over_by_minutes: ActivityMinutes


class ScheduleValidation(StrictModel):
    """Typed outcome of `validate_schedule`, carrying both feasibility and omissions.

    IDD §7.2 requires a failing plan to "return structured validation errors", and T12 makes honest
    infeasibility a valid planning outcome, so nothing here is an exception.

    Attributes:
        feasible: False when any week or the total cap is exceeded.
        complete: False when at least one essential objective is uncovered. A valid but incomplete
            plan may only be approved when the omission is displayed (IDD §7.2).
        scheduled_minutes: Exact sum of every scheduled activity's minutes.
        total_capacity_minutes: Sum of the declared weekly capacities.
        effective_total_minutes: Lower of `total_capacity_minutes` and the hard cap when one is set,
            because IDD §7.2 honours "the lower of any hard total cap and weekly capacity".
        week_loads: Per-week scheduled minutes against capacity, in week order.
        uncovered_objective_ids: Every objective the plan declares uncovered, sorted, including the
            essential ones whose display approval depends on.
        problems: Every capacity or cap overrun, in week order, with the cap problem last.
    """

    feasible: bool
    complete: bool
    scheduled_minutes: MinuteTotal
    total_capacity_minutes: MinuteTotal
    effective_total_minutes: MinuteTotal
    week_loads: tuple[WeekLoad, ...]
    uncovered_objective_ids: tuple[ObjectiveId, ...]
    problems: tuple[ScheduleProblem, ...]


def _require_week_coverage(plan: PlanVersion) -> None:
    """Re-check the week and capacity shape the plan model already enforces.

    The model refuses a mismatched plan, so this guard only fires if a caller built one without
    validation. It stays because `validate_schedule` is the documented gate: silently trusting a
    hand-built plan would put a guessed capacity back into the arithmetic (Engine Spec §5.2).

    Args:
        plan: Plan version under validation.

    Raises:
        ContractValidationError: If the plan has no weeks, if the capacities do not number one per
            week, or if the weeks are not numbered 1..n in order.
    """
    if not plan.weeks:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            "plan has no study week; Engine Spec §5.2 requires every plan to declare its weeks and "
            "their explicit capacities.",
        )
    if len(plan.weeks) != len(plan.week_capacity_minutes):
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"plan has {len(plan.weeks)} weeks and {len(plan.week_capacity_minutes)} weekly "
            "capacities; Engine Spec §5.2 requires an explicit capacity for every week.",
        )
    for position, week in enumerate(plan.weeks, start=PLAN_WEEK_FIRST):
        if week.week != position:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"plan week {week.week} is listed at position {position}; Engine Spec §5.2 "
                "requires weeks numbered 1..n in order.",
            )


def _ordered_activities(plan: PlanVersion) -> tuple[tuple[int, Activity], ...]:
    """Flatten a plan into schedule order and reject unusable activities.

    Schedule order is week order, then the order activities appear inside their week — the order a
    learner works through them, which is what Engine Spec §5.2 means by "including same-week ordered
    activities".

    Args:
        plan: Plan version whose week shape `_require_week_coverage` has accepted.

    Returns:
        Each activity paired with the week it is scheduled in, in schedule order.

    Raises:
        ContractValidationError: If two activities share an identifier, or if an activity has a
            non-positive duration. `Activity` refuses both already, so a plan built without model
            validation is the only way to reach these checks.
    """
    ordered: list[tuple[int, Activity]] = []
    seen: set[str] = set()
    for week in plan.weeks:
        for activity in week.activities:
            if activity.id in seen:
                raise ContractValidationError(
                    ErrorCode.INVALID_DOCUMENT,
                    f"duplicate activity identifier {activity.id}; IDD §7.2 requires a unique "
                    "stable activity ID, and two activities sharing one cannot be scheduled or "
                    "referenced by a dependency.",
                )
            seen.add(activity.id)
            if activity.minutes < 1:
                raise ContractValidationError(
                    ErrorCode.INVALID_DOCUMENT,
                    f"activity {activity.id} has {activity.minutes} estimated minutes; Engine Spec "
                    "§5.2 and IDD §7.2 require a positive estimated duration.",
                )
            ordered.append((week.week, activity))
    return tuple(ordered)


def _require_dependency_order(ordered: tuple[tuple[int, Activity], ...]) -> None:
    """Require every prerequisite to be scheduled strictly before the activity that needs it.

    Precedence is the plan's own order: a dependency must appear at a lower position in schedule
    order, which covers both "scheduled earlier" and "earlier in the same week". Because every edge
    must point backwards, a dependency cycle cannot exist in an accepted plan.

    Args:
        ordered: Activities in schedule order, as `_ordered_activities` returned them.

    Raises:
        ContractValidationError: With `UNKNOWN_REFERENCE` when a dependency is not scheduled in this
            plan, and with `INVALID_DOCUMENT` when a dependency is scheduled at or after the
            activity that depends on it.
    """
    positions = {activity.id: index for index, (_, activity) in enumerate(ordered)}
    for index, (_, activity) in enumerate(ordered):
        for dependency in activity.depends_on:
            dependency_position = positions.get(dependency)
            if dependency_position is None:
                raise ContractValidationError(
                    ErrorCode.UNKNOWN_REFERENCE,
                    f"activity {activity.id} depends on {dependency}, which this plan does not "
                    "schedule; IDD §7.2 requires a strict dependency to be evidenced already or "
                    "scheduled earlier.",
                )
            if dependency_position >= index:
                raise ContractValidationError(
                    ErrorCode.INVALID_DOCUMENT,
                    f"activity {activity.id} is scheduled at position {index} and depends on "
                    f"{dependency} at position {dependency_position}; IDD §7.2 requires an "
                    "activity to start no earlier than its prerequisites finish.",
                )


def _require_objective_coverage(
    plan: PlanVersion,
    ordered: tuple[tuple[int, Activity], ...],
    essential_objective_ids: Collection[ObjectiveId],
) -> tuple[ObjectiveId, ...]:
    """Require the plan's coverage claims to match its activities (T12, US-08).

    Args:
        plan: Plan version under validation.
        ordered: Activities in schedule order.
        essential_objective_ids: Objectives that must be covered or explicitly deferred, frozen from
            the reviewed objective version by the caller.

    Returns:
        Every objective the plan declares uncovered, sorted.

    Raises:
        ContractValidationError: With `UNKNOWN_REFERENCE` when an activity targets an objective the
            plan does not declare, or when an uncovered entry names an objective outside the plan;
            with `INVALID_DOCUMENT` when an essential objective is missing from the plan, when an
            essential objective is neither covered nor listed, or when an objective is declared
            uncovered while an activity covers it.
    """
    planned = set(plan.objective_ids)
    scheduled = {objective_id for _, activity in ordered for objective_id in activity.objective_ids}
    undeclared = scheduled - planned
    if undeclared:
        raise ContractValidationError(
            ErrorCode.UNKNOWN_REFERENCE,
            f"activities target objectives the plan does not declare: {_sorted_ids(undeclared)}; "
            "Engine Spec §3.1 makes the plan's objective IDs the frozen target set.",
        )
    declared_uncovered = {entry.objective_id for entry in plan.uncovered_objectives}
    stray = declared_uncovered - planned
    if stray:
        raise ContractValidationError(
            ErrorCode.UNKNOWN_REFERENCE,
            f"uncovered objectives are not part of the plan: {_sorted_ids(stray)}; a plan can only "
            "defer an objective it targets (Engine Spec §5.2).",
        )
    both = declared_uncovered & scheduled
    if both:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"objectives are declared uncovered while an activity covers them: "
            f"{_sorted_ids(both)}; a plan that contradicts its own coverage cannot be shown to a "
            "learner (Engine Spec §5.2 step 9).",
        )
    essential = set(essential_objective_ids)
    dropped = essential - planned
    if dropped:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"essential objectives are missing from the plan's objective set: "
            f"{_sorted_ids(dropped)}; dropping required scope silently is exactly what Engine Spec "
            "§5.2 and T12 forbid.",
        )
    unaccounted = essential - scheduled - declared_uncovered
    if unaccounted:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"essential objectives are neither covered nor listed as uncovered: "
            f"{_sorted_ids(unaccounted)}; IDD §7.2 requires an explicit coverage or defer reason "
            "for every essential requirement.",
        )
    return tuple(sorted(declared_uncovered))


def _sorted_ids(identifiers: Collection[str]) -> str:
    """Render identifiers for an error message in a stable order.

    Args:
        identifiers: Identifiers to render.

    Returns:
        Comma-separated identifiers, sorted, so a failure message is reproducible.
    """
    return ", ".join(sorted(identifiers))


def _measure_load(
    plan: PlanVersion, ordered: tuple[tuple[int, Activity], ...]
) -> tuple[tuple[WeekLoad, ...], tuple[ScheduleProblem, ...], int]:
    """Sum scheduled minutes per week and against the plan's hard cap.

    All arithmetic is exact integer addition; no minute value is rounded or divided, because Engine
    Spec §5.2 requires minutes stored as integers to avoid floating-point accumulation.

    Args:
        plan: Plan version under validation.
        ordered: Activities in schedule order, already checked for unique identifiers.

    Returns:
        The per-week loads, every capacity or cap overrun in week order with the cap problem last,
        and the scheduled total.
    """
    per_week: dict[int, int] = {week.week: 0 for week in plan.weeks}
    for week_number, activity in ordered:
        per_week[week_number] += activity.minutes
    week_loads: list[WeekLoad] = []
    problems: list[ScheduleProblem] = []
    for week, capacity in zip(plan.weeks, plan.week_capacity_minutes, strict=True):
        scheduled = per_week[week.week]
        over_by = scheduled - capacity
        if over_by > 0:
            problems.append(
                ScheduleProblem(
                    kind=ScheduleProblemKind.WEEK_CAPACITY_EXCEEDED,
                    week=week.week,
                    over_by_minutes=over_by,
                )
            )
        week_loads.append(
            WeekLoad(
                week=week.week,
                capacity_minutes=capacity,
                scheduled_minutes=scheduled,
                over_by_minutes=max(over_by, 0),
            )
        )
    scheduled_total = sum(per_week.values())
    if plan.total_cap_minutes is not None:
        cap_over_by = scheduled_total - plan.total_cap_minutes
        if cap_over_by > 0:
            problems.append(
                ScheduleProblem(
                    kind=ScheduleProblemKind.TOTAL_CAP_EXCEEDED,
                    over_by_minutes=cap_over_by,
                )
            )
    return tuple(week_loads), tuple(problems), scheduled_total


def validate_schedule(
    plan: PlanVersion,
    *,
    essential_objective_ids: Collection[ObjectiveId],
) -> ScheduleValidation:
    """Validate one plan version against capacity, dependency order and coverage.

    Pure: no I/O, no clock, no randomness and no mutation of `plan`. The function is the
    deterministic scheduler check of Engine Spec §5.2 step 9 and IDD §7.2, and it is deliberately
    callable before approval so a draft can be shown with its own infeasibility.

    Checks, in order so the first failure is the most actionable: week/capacity shape, unique
    activity identifiers and positive durations, dependency order, coverage claims, then capacity.
    Structural defects raise; budget overruns and omissions are returned. See the module docstring
    for why the line falls there.

    Args:
        plan: Plan version to validate.
        essential_objective_ids: Objectives that must be covered or explicitly deferred, frozen from
            the reviewed objective version. Required, because a plan is never complete for an
            unknown target set.

    Returns:
        The typed result, carrying `feasible`, `complete`, the per-week loads, the declared
        omissions and every capacity overrun.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` for a structurally invalid plan and with
            `UNKNOWN_REFERENCE` for a reference the plan does not contain.
    """
    _require_week_coverage(plan)
    ordered = _ordered_activities(plan)
    _require_dependency_order(ordered)
    uncovered = _require_objective_coverage(plan, ordered, essential_objective_ids)
    week_loads, problems, scheduled_total = _measure_load(plan, ordered)
    total_capacity = sum(plan.week_capacity_minutes)
    cap = plan.total_cap_minutes
    effective_total = total_capacity if cap is None else min(total_capacity, cap)
    essential = set(essential_objective_ids)
    return ScheduleValidation(
        feasible=not problems,
        complete=not (essential & set(uncovered)),
        scheduled_minutes=scheduled_total,
        total_capacity_minutes=total_capacity,
        effective_total_minutes=effective_total,
        week_loads=week_loads,
        uncovered_objective_ids=uncovered,
        problems=problems,
    )
