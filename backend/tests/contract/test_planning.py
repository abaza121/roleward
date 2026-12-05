"""Planning contract tests: integer minutes, capacity, dependency order and honest omissions.

The B3 acceptance items proven here are the schedule invariants of T11–T13 and Engine Spec §5.2:
durations are positive integer minutes with no floating-point arithmetic, a week never schedules
more than its declared capacity, a plan never exceeds its hard total cap, a dependency is always
scheduled before the activity that needs it, and an essential objective is either covered or listed
with a reason. T12 ("one-hour sprint with large dependency chain") is proven twice over: the
capacity overrun is returned as explicit infeasibility rather than hidden, and a cycle-free chain
cannot rescue a budget that cannot hold it.

Structural defects raise, budget overruns and declared omissions are returned; the module docstring
of `planning.py` says why the line falls there, and the tests below prove both sides of it.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
    ScheduleProblemKind,
    UncoveredObjective,
    validate_schedule,
)

#: Canonical objective identifiers used by the synthetic plans; all valid D-04 slugs.
OBJECTIVE_HTTP = "objective:http-api-design"
OBJECTIVE_IDEMPOTENCY = "objective:api-idempotency"
OBJECTIVE_RELIABILITY = "objective:reliability-review"
OBJECTIVE_DEPLOYMENT = "objective:production-deployment"

#: Instance identifiers used by the synthetic plans; all valid D-04 UUIDv7 values.
ACTIVITY_READ = "activity:0190f3a0-0001-7000-8000-abcdefabcdef"
ACTIVITY_BUILD = "activity:0190f3a0-0002-7000-8000-abcdefabcdef"
ACTIVITY_REVIEW = "activity:0190f3a0-0003-7000-8000-abcdefabcdef"
PLAN_ID = "plan:0190f3a0-0004-7000-8000-abcdefabcdef"


def _activity(
    identifier: str,
    *,
    minutes: int = 60,
    objective_ids: tuple[str, ...] = (OBJECTIVE_HTTP,),
    depends_on: tuple[str, ...] = (),
) -> Activity:
    """Build one synthetic activity against a synthetic objective.

    Args:
        identifier: `activity:<uuid7>` identifier of the activity.
        minutes: Estimated effort in integer minutes.
        objective_ids: Objectives the activity advances.
        depends_on: Identifiers of activities that must finish first.

    Returns:
        A valid activity carrying synthetic text only.
    """
    return Activity(
        id=identifier,
        title="Read the framework reference",
        activity_type="reading",
        objective_ids=objective_ids,
        minutes=minutes,
        deliverable="A one-page summary of the reference",
        rationale="Closes the prerequisite gap before the design activity",
        depends_on=depends_on,
    )


def _plan(
    weeks: tuple[tuple[int, tuple[Activity, ...]], ...],
    capacities: tuple[int, ...],
    *,
    objective_ids: tuple[str, ...] = (OBJECTIVE_HTTP,),
    uncovered: tuple[UncoveredObjective, ...] = (),
    total_cap_minutes: int | None = None,
    approval_state: PlanApprovalState = PlanApprovalState.PROPOSED,
) -> PlanVersion:
    """Build one synthetic plan version from week tuples.

    Args:
        weeks: One `(week number, activities)` pair per study week, in order.
        capacities: Effective capacity in integer minutes for each week, same order.
        objective_ids: Objectives the plan declares as its target set.
        uncovered: Objectives the plan declares uncovered, with their reasons.
        total_cap_minutes: Optional hard total ceiling.
        approval_state: Whether the version is proposed or approved.

    Returns:
        A valid plan version carrying synthetic content only.
    """
    return PlanVersion(
        id=PLAN_ID,
        version=1,
        approval_state=approval_state,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),),
        objective_ids=objective_ids,
        weeks=tuple(PlanWeek(week=week, activities=activities) for week, activities in weeks),
        week_capacity_minutes=capacities,
        total_cap_minutes=total_cap_minutes,
        uncovered_objectives=uncovered,
    )


def test_a_plan_within_every_budget_is_feasible_and_complete() -> None:
    """A covered plan returns exact minute sums and no problem."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, minutes=60),)), (2, (_activity(ACTIVITY_BUILD),))),
        capacities=(60, 120),
        objective_ids=(OBJECTIVE_HTTP,),
    )

    result = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert result.feasible is True
    assert result.complete is True
    assert result.scheduled_minutes == 120
    assert result.total_capacity_minutes == 180
    assert result.effective_total_minutes == 180
    assert result.problems == ()
    assert result.uncovered_objective_ids == ()
    assert [
        (load.week, load.scheduled_minutes, load.over_by_minutes) for load in result.week_loads
    ] == [
        (1, 60, 0),
        (2, 60, 0),
    ]


def test_a_week_over_capacity_is_reported_as_explicit_infeasibility() -> None:
    """A weekload beyond capacity sets `feasible` false and reports the exact overrun."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, minutes=120),)),),
        capacities=(60,),
    )

    result = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert result.feasible is False
    assert result.complete is True
    assert result.scheduled_minutes == 120
    assert result.problems[0].kind is ScheduleProblemKind.WEEK_CAPACITY_EXCEEDED
    assert result.problems[0].week == 1
    assert result.problems[0].over_by_minutes == 60
    assert result.week_loads[0].over_by_minutes == 60


def test_the_hard_total_cap_is_enforced_against_the_whole_plan() -> None:
    """Minutes that fit each week but exceed the plan cap are still reported as infeasible."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, minutes=60),)), (2, (_activity(ACTIVITY_BUILD),))),
        capacities=(60, 60),
        total_cap_minutes=100,
    )

    result = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert result.feasible is False
    assert result.scheduled_minutes == 120
    assert result.total_capacity_minutes == 120
    assert result.effective_total_minutes == 100
    assert [problem.kind for problem in result.problems] == [ScheduleProblemKind.TOTAL_CAP_EXCEEDED]
    assert result.problems[0].week is None
    assert result.problems[0].over_by_minutes == 20


def test_effective_total_is_the_lower_of_weekly_capacity_and_the_cap() -> None:
    """A cap above the weekly sum is accepted and simply not binding (IDD §7.2)."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, minutes=60),)),),
        capacities=(60,),
        total_cap_minutes=600,
    )

    result = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert result.feasible is True
    assert result.effective_total_minutes == 60


def test_a_dependency_scheduled_after_its_prerequisite_is_rejected() -> None:
    """An activity may not start before the prerequisite it depends on finished (IDD §7.2)."""
    plan = _plan(
        weeks=(
            (1, (_activity(ACTIVITY_BUILD, depends_on=(ACTIVITY_READ,)),)),
            (2, (_activity(ACTIVITY_READ),)),
        ),
        capacities=(60, 60),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert "requires an activity to start no earlier than its prerequisites finish" in str(
        failure.value
    )


def test_a_dependency_inside_one_week_must_be_ordered_before_its_dependant() -> None:
    """Same-week ordering follows the activity order inside the week (Engine Spec §5.2)."""
    reversed_week = _plan(
        weeks=(
            (
                1,
                (
                    _activity(ACTIVITY_BUILD, depends_on=(ACTIVITY_READ,)),
                    _activity(ACTIVITY_READ),
                ),
            ),
        ),
        capacities=(120,),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(reversed_week, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert failure.value.code is ErrorCode.INVALID_DOCUMENT

    ordered_week = _plan(
        weeks=(
            (
                1,
                (
                    _activity(ACTIVITY_READ),
                    _activity(ACTIVITY_BUILD, depends_on=(ACTIVITY_READ,)),
                ),
            ),
        ),
        capacities=(120,),
    )
    assert validate_schedule(ordered_week, essential_objective_ids=(OBJECTIVE_HTTP,)).feasible


def test_a_dependency_this_plan_never_schedules_is_unknown_reference() -> None:
    """A dangling dependency is a reference error, not a schedule choice."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_BUILD, depends_on=(ACTIVITY_REVIEW,)),)),),
        capacities=(120,),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert failure.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert "which this plan does not schedule" in str(failure.value)


def test_an_activity_cannot_depend_on_itself() -> None:
    """A self-dependency is refused by the model, so no validator ever sees one."""
    with pytest.raises(ValidationError) as failure:
        _activity(ACTIVITY_BUILD, depends_on=(ACTIVITY_BUILD,))

    assert "lists itself in depends_on" in str(failure.value)


def test_duplicate_activity_identifiers_are_rejected() -> None:
    """Two activities sharing one identifier stop the plan before scheduling arithmetic."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ),)), (2, (_activity(ACTIVITY_READ),))),
        capacities=(60, 60),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert "duplicate activity identifier" in str(failure.value)


@pytest.mark.parametrize(
    "minutes", [0, -60, 180.0, "180"], ids=["zero", "negative", "float", "text"]
)
def test_an_activity_duration_must_be_a_positive_integer(minutes: object) -> None:
    """Durations are positive integer minutes: no zero, no negative, no float (Engine Spec §5.2)."""
    payload = _activity(ACTIVITY_READ).model_dump()
    payload["minutes"] = minutes

    with pytest.raises(ValidationError):
        Activity.model_validate(payload)


def test_weekly_capacity_must_be_a_nonnegative_integer() -> None:
    """A plan cannot be scheduled against a fractional or negative capacity."""
    for invalid in (60.0, -1):
        payload = _plan(weeks=((1, ()),), capacities=(60,)).model_dump()
        payload["week_capacity_minutes"] = [invalid]
        with pytest.raises(ValidationError):
            PlanVersion.model_validate(payload)


def test_an_explicit_zero_capacity_week_allows_no_scheduled_minutes() -> None:
    """A declared zero-minute week remains visible and cannot take activities."""
    plan = _plan(weeks=((1, (_activity(ACTIVITY_READ),)),), capacities=(0,))

    result = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert result.week_loads[0].capacity_minutes == 0
    assert result.problems[0].kind is ScheduleProblemKind.WEEK_CAPACITY_EXCEEDED


def test_a_plan_needs_one_capacity_per_week_in_order() -> None:
    """Exact week coverage: no week may be scheduled against a guessed capacity."""
    with pytest.raises(ValidationError) as failure:
        _plan(weeks=((1, ()),), capacities=(60, 60))

    assert "weekly capacities" in str(failure.value)

    with pytest.raises(ValidationError) as gap_failure:
        PlanVersion(
            id=PLAN_ID,
            version=1,
            approval_state=PlanApprovalState.PROPOSED,
            input_versions=(PlanInputVersion(kind=PlanInputKind.JOB, version=3),),
            objective_ids=(OBJECTIVE_HTTP,),
            weeks=(PlanWeek(week=1, activities=()), PlanWeek(week=3, activities=())),
            week_capacity_minutes=(60, 60),
        )

    assert "exact week coverage" in str(gap_failure.value)


def test_the_plan_declares_each_frozen_input_version_once() -> None:
    """A repeated input kind would make the frozen input versions ambiguous (Engine Spec §5.2)."""
    with pytest.raises(ValidationError) as failure:
        PlanVersion(
            id=PLAN_ID,
            version=1,
            approval_state=PlanApprovalState.APPROVED,
            input_versions=(
                PlanInputVersion(kind=PlanInputKind.JOB, version=1),
                PlanInputVersion(kind=PlanInputKind.JOB, version=2),
            ),
            objective_ids=(OBJECTIVE_HTTP,),
            weeks=(PlanWeek(week=1, activities=()),),
            week_capacity_minutes=(60,),
        )

    assert "one version per frozen input kind" in str(failure.value)


def test_an_essential_objective_must_be_covered_or_listed_as_uncovered() -> None:
    """Silently dropping an essential objective is refused rather than reported (T12, US-08)."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ),)),),
        capacities=(60,),
        objective_ids=(OBJECTIVE_HTTP, OBJECTIVE_IDEMPOTENCY),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(
            plan,
            essential_objective_ids=(OBJECTIVE_HTTP, OBJECTIVE_IDEMPOTENCY),
        )

    assert failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert "neither covered nor listed as uncovered" in str(failure.value)


def test_an_essential_objective_missing_from_the_plan_is_refused() -> None:
    """A plan that never declares an essential objective has reduced scope without saying so."""
    plan = _plan(weeks=((1, (_activity(ACTIVITY_READ),)),), capacities=(60,))

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(
            plan,
            essential_objective_ids=(OBJECTIVE_HTTP, OBJECTIVE_DEPLOYMENT),
        )

    assert failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert "missing from the plan's objective set" in str(failure.value)


def test_a_declared_omission_is_returned_explicitly_and_keeps_the_plan_valid() -> None:
    """An uncovered essential objective makes the plan incomplete but approvable (IDD §7.2)."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ),)),),
        capacities=(60,),
        objective_ids=(OBJECTIVE_HTTP, OBJECTIVE_DEPLOYMENT),
        uncovered=(
            UncoveredObjective(
                objective_id=OBJECTIVE_DEPLOYMENT,
                reason="The sprint budget cannot cover a deployment project",
            ),
        ),
    )

    result = validate_schedule(
        plan,
        essential_objective_ids=(OBJECTIVE_HTTP, OBJECTIVE_DEPLOYMENT),
    )

    assert result.feasible is True
    assert result.complete is False
    assert result.uncovered_objective_ids == (OBJECTIVE_DEPLOYMENT,)


def test_an_objective_cannot_be_declared_uncovered_while_an_activity_covers_it() -> None:
    """A plan that contradicts its own coverage is refused (Engine Spec §5.2 step 9)."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, objective_ids=(OBJECTIVE_HTTP,)),)),),
        capacities=(60,),
        uncovered=(
            UncoveredObjective(objective_id=OBJECTIVE_HTTP, reason="Out of time this sprint"),
        ),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert failure.value.code is ErrorCode.INVALID_DOCUMENT
    assert "declared uncovered while an activity covers them" in str(failure.value)


def test_an_activity_targeting_an_undeclared_objective_is_unknown_reference() -> None:
    """Activities may only advance objectives the plan froze as its target set."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, objective_ids=(OBJECTIVE_RELIABILITY,)),)),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as failure:
        validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert failure.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert "target objectives the plan does not declare" in str(failure.value)


def test_the_same_plan_validates_identically_every_time() -> None:
    """`validate_schedule` is pure: same plan, same result, no clock and no accumulation."""
    plan = _plan(
        weeks=((1, (_activity(ACTIVITY_READ, minutes=60),)), (2, (_activity(ACTIVITY_BUILD),))),
        capacities=(120, 120),
    )

    first = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))
    second = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert first == second
    assert plan.weeks[0].activities[0].minutes == 60


def test_a_learning_objective_targets_a_skill_or_concept() -> None:
    """A `TARGETS` endpoint is a canonical skill or concept, never another type (IDD §3.3)."""
    objective = LearningObjective(
        id=OBJECTIVE_HTTP,
        target_id="skill:api-idempotency",
        observable_action="Explain why a retried request must not repeat its effect",
        essential=True,
        evidence_criteria=("Names the idempotency key", "Explains the duplicate request path"),
        version=1,
    )
    assert objective.target_id == "skill:api-idempotency"

    with pytest.raises(ValidationError):
        LearningObjective(
            id=OBJECTIVE_HTTP,
            target_id="requirement:0190f3a0-0005-7000-8000-abcdefabcdef",
            observable_action="Explain why a retried request must not repeat its effect",
            essential=True,
            evidence_criteria=("Names the idempotency key",),
            version=1,
        )


def test_a_learning_objective_needs_at_least_one_evidence_criterion() -> None:
    """IDD §3.3 gives `TARGETS` the constraint "Explicit criteria"."""
    with pytest.raises(ValidationError):
        LearningObjective(
            id=OBJECTIVE_HTTP,
            target_id="skill:api-idempotency",
            observable_action="Explain why a retried request must not repeat its effect",
            essential=True,
            evidence_criteria=(),
            version=1,
        )


def _sprint_plan() -> PlanVersion:
    """Build the T12 scenario: a one-hour sprint holding a five-step dependency chain.

    Returns:
        A plan with one 60-minute week and five 45-minute activities, each depending on the one
        before it, so the chain is orderable but cannot fit the budget.
    """
    chain: list[Activity] = []
    previous: tuple[str, ...] = ()
    for index in range(1, 6):
        identifier = f"activity:0190f3a0-001{index}-7000-8000-abcdefabcdef"
        chain.append(_activity(identifier, minutes=45, depends_on=previous))
        previous = (identifier,)
    return _plan(weeks=((1, tuple(chain)),), capacities=(60,))


def test_a_sixty_minute_sprint_with_a_large_chain_returns_explicit_infeasibility() -> None:
    """T12: the sprint is not overbooked silently; it returns infeasibility and the overrun."""
    plan = _sprint_plan()

    result = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_HTTP,))

    assert result.feasible is False
    assert result.scheduled_minutes == 225
    assert result.total_capacity_minutes == 60
    assert result.problems[0].kind is ScheduleProblemKind.WEEK_CAPACITY_EXCEEDED
    assert result.problems[0].week == 1
    assert result.problems[0].over_by_minutes == 165
    assert len(result.week_loads) == 1
    assert result.week_loads[0].capacity_minutes == 60
    assert result.week_loads[0].scheduled_minutes == 225
