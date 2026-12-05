"""Invariants of deterministic activity placement (card I2.01; Engine Spec §5.2; T11–T13).

`schedule_plan` turns a planner proposal into a `PlanVersion` and owns the hard capacity and
dependency checks the Engine Spec keeps out of the model's hands. These tests are the gate for what
the card makes the scheduler hold.

**Order.** An activity never precedes a prerequisite it depends on, whether the edge is declared
between activities or inherited from a prerequisite objective, and the ready set is ordered by the
caller's priority rank then the activity key. A cycle in either graph is a typed refusal, not a
partial plan.

**Capacity and splitting.** Greedy first-fit moves an activity that does not fit to a later week; it
is split only when it declares independent sub-deliverables, and a split either places every part or
none. No plan exceeds a week's effective minutes or the hard total cap.

**T11–T13.** Eight weeks at ten hours (4,800 minutes) schedule completely and exactly; a one-hour
sprint with a long chain yields a smaller coherent plan or explicit infeasibility, never
overbooking; an unavailable prerequisite defers the dependant as blocked unless accepted evidence
satisfies it, and the reason is in the result either way.

**Uncovered objectives and refusals.** Every objective no scheduled activity advances is listed
with a reason, and duplicate keys, non-positive minutes, unknown references and cycles each raise
the package's typed `ContractValidationError` with a specific code.

**Purity.** The scheduler reads no clock, file, socket or model, proved with an audit hook, and the
same request returns an equal result whatever order the caller declared or a set iterates in. Every
fixture here is synthetic.
"""

from __future__ import annotations

import sys
from collections.abc import Collection, Generator
from contextlib import contextmanager
from typing import Final

import pytest

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.planning import (
    LearningObjective,
    PlanInputKind,
    PlanInputVersion,
    validate_schedule,
)
from roleward.engine.runtime.planning import (
    ActivityCandidate,
    ActivityPart,
    DeferralReason,
    DeferredActivity,
    ObjectiveCandidate,
    ObjectivePrerequisite,
    SatisfiedPrerequisite,
    ScheduleRequest,
    SchedulingResult,
    schedule_plan,
)

#: Synthetic plan and activity identifiers; the runtime mints these with a UUIDv7 factory.
PLAN_ID: Final[str] = "plan:0190f3a0-1000-7000-8000-000000000001"

#: Audit events that would mean the scheduler touched something outside its arguments.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = ("open", "socket.", "subprocess.", "os.system")

#: The objective every basic fixture advances, for the `skill:api-idempotency` target.
HTTP_OBJECTIVE: Final[str] = "http"

_IDENTIFIER_BY_KEY: dict[str, str] = {}

_KEY_BY_IDENTIFIER: dict[str, str] = {}


def _activity_identifier(key: str) -> str:
    """Mint one stable synthetic `activity:` identifier per proposal key.

    Args:
        key: Call-scoped proposal key the activity is declared under.

    Returns:
        A UUIDv7-shaped identifier, stable within the test session, so a test can map a scheduled
        activity back to its proposal key without the scheduler returning keys.
    """
    identifier = _IDENTIFIER_BY_KEY.get(key)
    if identifier is None:
        index = len(_IDENTIFIER_BY_KEY) + 1
        identifier = f"activity:0190f3a0-{index:04d}-7000-8000-abcdefabcdef"
        _IDENTIFIER_BY_KEY[key] = identifier
        _KEY_BY_IDENTIFIER[identifier] = key
    return identifier


def _objective(
    key: str,
    *,
    target: str = "skill:api-idempotency",
    essential: bool = True,
    identifier: str | None = None,
) -> ObjectiveCandidate:
    """Build one proposed objective bound to a synthetic `LearningObjective`.

    Args:
        key: Proposal key that activities and prerequisite edges reference.
        target: Canonical skill the objective targets.
        essential: Whether the plan is complete only with this objective covered.
        identifier: Canonical objective identifier, or `None` to derive one from `key`.

    Returns:
        The bound objective candidate.
    """
    return ObjectiveCandidate(
        key=key,
        objective=LearningObjective(
            id=identifier or f"objective:{key}",
            target_id=target,
            observable_action=f"Demonstrate the {key} outcome from first principles",
            essential=essential,
            evidence_criteria=(f"Explains the {key} criterion in the learner's own words",),
            version=1,
        ),
    )


def _activity(
    key: str,
    minutes: int,
    *,
    objectives: tuple[str, ...] = (HTTP_OBJECTIVE,),
    identifier: str | None = None,
    depends_on: tuple[str, ...] = (),
    priority: int = 0,
    parts: tuple[ActivityPart, ...] = (),
) -> ActivityCandidate:
    """Build one proposed activity with synthetic text and exact integer minutes.

    Args:
        key: Proposal key the activity is declared under.
        minutes: Exact estimated effort; passed through unvalidated on purpose.
        objectives: Objectives the activity advances.
        identifier: Canonical activity identifier, or `None` to derive one from `key`.
        depends_on: Activity keys that must finish first.
        priority: The caller's rank, lower first.
        parts: Independent sub-deliverables that permit a split.

    Returns:
        The activity candidate.
    """
    return ActivityCandidate(
        key=key,
        id=identifier or _activity_identifier(key),
        title=f"Work through {key}",
        activity_type="reading",
        objective_keys=objectives,
        minutes=minutes,
        deliverable=f"A written summary for {key}",
        rationale=f"Advances the {', '.join(objectives)} objective",
        priority=priority,
        depends_on_keys=depends_on,
        parts=parts,
    )


def _part(identifier: str, minutes: int) -> ActivityPart:
    """Build one independent sub-deliverable of a splittable activity.

    Args:
        identifier: Canonical identifier the part is scheduled under.
        minutes: Exact effort of the part.

    Returns:
        The declared part, a coherent piece with its own estimate and deliverable.
    """
    return ActivityPart(
        id=identifier,
        title="Complete one independent piece",
        minutes=minutes,
        deliverable=f"A checkable artefact for {identifier}",
    )


def _requires(objective: str, prerequisite: str) -> ObjectivePrerequisite:
    """Build one approved prerequisite edge between two objectives.

    Args:
        objective: Objective that must wait.
        prerequisite: Objective that must be covered first.

    Returns:
        The prerequisite edge.
    """
    return ObjectivePrerequisite(objective_key=objective, prerequisite_key=prerequisite)


def _request(
    objectives: tuple[ObjectiveCandidate, ...],
    activities: tuple[ActivityCandidate, ...],
    *,
    capacities: tuple[int, ...],
    total_cap: int | None = None,
    prerequisites: tuple[ObjectivePrerequisite, ...] = (),
    evidenced: Collection[str] = (),
) -> ScheduleRequest:
    """Build one schedule request over synthetic records.

    Args:
        objectives: Proposed objectives.
        activities: Proposed activities.
        capacities: Effective weekly minutes.
        total_cap: Optional hard total ceiling.
        prerequisites: Approved objective prerequisite edges.
        evidenced: Targets accepted evidence already demonstrates.

    Returns:
        The request the scheduler places.
    """
    return ScheduleRequest(
        plan_id=PLAN_ID,
        plan_version=1,
        input_versions=(PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=3),),
        objectives=objectives,
        activities=activities,
        week_capacity_minutes=capacities,
        total_cap_minutes=total_cap,
        prerequisites=prerequisites,
        evidenced_target_ids=evidenced,
    )


def _order(result: SchedulingResult) -> list[str]:
    """Return scheduled activity identifiers in the order the learner works through them.

    Args:
        result: Scheduling result to read.

    Returns:
        Identifiers week by week, in plan order.
    """
    return [activity.id for week in result.plan.weeks for activity in week.activities]


def _week_minutes(result: SchedulingResult) -> list[int]:
    """Return the exact scheduled minutes of every week, in week order.

    Args:
        result: Scheduling result to read.

    Returns:
        Scheduled minutes per week.
    """
    return [sum(activity.minutes for activity in week.activities) for week in result.plan.weeks]


def _weeks_by_key(result: SchedulingResult) -> dict[str, list[int]]:
    """Return the weeks each proposal key occupies, in order.

    Args:
        result: Scheduling result to read.

    Returns:
        Week numbers per proposal key; a split activity maps to every week one of its parts uses.
    """
    weeks: dict[str, list[int]] = {}
    for week in result.plan.weeks:
        for activity in week.activities:
            weeks.setdefault(_KEY_BY_IDENTIFIER[activity.id], []).append(week.week)
    return weeks


def _deferral(result: SchedulingResult, key: str) -> DeferredActivity | None:
    """Return the deferral recorded for one proposal key.

    Args:
        result: Scheduling result to read.
        key: Proposal key to look up.

    Returns:
        The `DeferredActivity`, or `None` when the activity was scheduled.
    """
    for entry in result.deferred_activities:
        if entry.key == key:
            return entry
    return None


def _require_deferral(result: SchedulingResult, key: str) -> DeferredActivity:
    """Return the deferral recorded for one proposal key, failing when it was scheduled.

    Args:
        result: Scheduling result to read.
        key: Proposal key expected to be deferred.

    Returns:
        The recorded `DeferredActivity`.
    """
    deferred = _deferral(result, key)
    assert deferred is not None, f"activity {key} was scheduled, not deferred"
    return deferred


def _uncovered_reasons(result: SchedulingResult) -> dict[str, str]:
    """Return the reason the plan states for every uncovered objective.

    Args:
        result: Scheduling result to read.

    Returns:
        Reason per canonical objective identifier.
    """
    return {entry.objective_id: entry.reason for entry in result.plan.uncovered_objectives}


def _t11_request() -> tuple[ScheduleRequest, tuple[ActivityCandidate, ...]]:
    """Build the T11 candidate set: eight weeks at ten hours, exactly 4,800 minutes.

    The set mirrors the IDD §7.2 illustration for an eight-week journey at ten hours a week (28
    hours targeted learning, 24 practical application, 16 interview rehearsal, 12 assessment and
    revision) and is sized to tile every 600-minute week exactly.

    Returns:
        The request and the activities it proposes, so a test can assert how many were scheduled.
    """
    candidates = (
        _activity("gap-one", 600, objectives=("learning",), priority=0),
        _activity("gap-two", 600, objectives=("learning",), priority=1),
        _activity("gap-three", 480, objectives=("learning",), priority=2),
        _activity("build-one", 480, objectives=("practice",), priority=10),
        _activity("build-two", 480, objectives=("practice",), priority=11),
        _activity("build-three", 480, objectives=("practice",), priority=12),
        _activity("rehearse-one", 480, objectives=("rehearsal",), priority=20),
        _activity("rehearse-two", 480, objectives=("rehearsal",), priority=21),
        _activity("review-one", 120, objectives=("review",), priority=30),
        _activity("review-two", 120, objectives=("review",), priority=31),
        _activity("review-three", 120, objectives=("review",), priority=32),
        _activity("review-four", 120, objectives=("review",), priority=33),
        _activity("review-five", 120, objectives=("review",), priority=34),
        _activity("review-six", 120, objectives=("review",), priority=35),
    )
    objectives = (
        _objective("learning", target="skill:http-api-design"),
        _objective("practice", target="skill:api-idempotency"),
        _objective("rehearsal", target="skill:interview-rehearsal"),
        _objective("review", target="skill:assessment-revision"),
    )
    request = _request(
        objectives,
        candidates,
        capacities=(600,) * 8,
        total_cap=4800,
        prerequisites=(
            _requires("practice", "learning"),
            _requires("rehearsal", "practice"),
        ),
    )
    return request, candidates


def _sprint_request(
    *,
    evidenced: Collection[str] = (),
    prerequisite_target: str = "skill:sprint-one",
) -> ScheduleRequest:
    """Build the T13 prerequisite scenario: one dependant objective and an uncovered prerequisite.

    Args:
        evidenced: Targets accepted evidence already demonstrates.
        prerequisite_target: Target the prerequisite objective is about.

    Returns:
        A request whose dependent activity is available but whose prerequisite has no activity.
    """
    return _request(
        (
            _objective("prereq-core", target=prerequisite_target, essential=False),
            _objective("dependent", target="skill:api-idempotency"),
        ),
        (_activity("dependent-read", 60, objectives=("dependent",)),),
        capacities=(120,),
        prerequisites=(_requires("dependent", "prereq-core"),),
        evidenced=evidenced,
    )


@contextmanager
def _effect_recorder() -> Generator[list[str]]:
    """Record file, socket and process audit events while the block runs.

    Yields:
        The list the hook appends to. `sys.addaudithook` cannot be removed once installed, so the
        hook stays for the session and records nothing outside this block.
    """
    events: list[str] = []
    active = {"recording": True}

    def observe(event: str, args: tuple[object, ...]) -> None:
        """Record one audit event whose name has a watched prefix.

        Args:
            event: Audit event name.
            args: Event arguments, ignored: the name is the whole signal for these prefixes.
        """
        del args
        if active["recording"] and any(
            event.startswith(prefix) for prefix in EFFECT_EVENT_PREFIXES
        ):
            events.append(event)

    sys.addaudithook(observe)
    try:
        yield events
    finally:
        active["recording"] = False


def test_an_activity_is_scheduled_after_every_prerequisite_it_declares() -> None:
    """An activity never precedes a prerequisite it depends on (Engine Spec §5.2 step 7)."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (
            _activity("read", 60),
            _activity("apply", 60, depends_on=("read",)),
            _activity("review", 60, depends_on=("apply",)),
        ),
        capacities=(180,),
    )

    result = schedule_plan(request)

    assert _order(result) == [
        _activity_identifier("read"),
        _activity_identifier("apply"),
        _activity_identifier("review"),
    ]
    assert result.schedule.feasible is True
    assert result.schedule.complete is True
    assert result.deferred_activities == ()
    first = result.plan.weeks[0].activities[1]
    assert first.depends_on == (_activity_identifier("read"),)


def test_a_prerequisite_objective_is_scheduled_before_its_dependants() -> None:
    """Objective precedence orders activities even against a higher priority rank."""
    request = _request(
        (
            _objective("core", target="skill:concurrency-fundamentals"),
            _objective(HTTP_OBJECTIVE),
        ),
        (
            _activity("http-read", 60, priority=0),
            _activity("core-read", 60, objectives=("core",), priority=5),
        ),
        capacities=(120,),
        prerequisites=(_requires(HTTP_OBJECTIVE, "core"),),
    )

    result = schedule_plan(request)

    assert _order(result) == [
        _activity_identifier("core-read"),
        _activity_identifier("http-read"),
    ]
    assert _week_minutes(result) == [120]
    assert _weeks_by_key(result) == {"core-read": [1], "http-read": [1]}


def test_an_objective_prerequisite_cycle_is_refused() -> None:
    """A cycle between objectives is a typed refusal, not a partial plan (IDD §7.2)."""
    request = _request(
        (
            _objective("first", target="skill:first-target"),
            _objective("second", target="skill:second-target"),
        ),
        (
            _activity("first-read", 60, objectives=("first",)),
            _activity("second-read", 60, objectives=("second",)),
        ),
        capacities=(120,),
        prerequisites=(_requires("first", "second"), _requires("second", "first")),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "cycle" in str(raised.value)
    assert "first" in str(raised.value)
    assert "second" in str(raised.value)


def test_an_activity_dependency_cycle_is_refused() -> None:
    """A cycle between activities is a typed refusal that names every activity on it."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (
            _activity("read", 60, depends_on=("apply",)),
            _activity("apply", 60, depends_on=("read",)),
        ),
        capacities=(120,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "cycle" in str(raised.value)
    assert "read" in str(raised.value)
    assert "apply" in str(raised.value)


def test_an_activity_that_depends_on_itself_is_refused() -> None:
    """A self-dependency has no first activity and is refused before placement."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 60, depends_on=("read",)),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "depends on itself" in str(raised.value)


def test_an_activity_moves_to_a_later_week_instead_of_being_trimmed() -> None:
    """Greedy first-fit moves work that does not fit; it never shortens the estimate."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 80, priority=0), _activity("apply", 50, priority=1)),
        capacities=(100, 100),
    )

    result = schedule_plan(request)

    assert _weeks_by_key(result) == {"read": [1], "apply": [2]}
    assert _week_minutes(result) == [80, 50]
    assert result.schedule.scheduled_minutes == 130
    assert result.schedule.feasible is True
    assert [load.over_by_minutes for load in result.schedule.week_loads] == [0, 0]


def test_a_priority_rank_decides_which_activity_uses_scarce_capacity() -> None:
    """The caller's priority tuple orders placement; the key only breaks a tie."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("zeta", 500, priority=0), _activity("alpha", 500, priority=1)),
        capacities=(500,),
    )

    result = schedule_plan(request)

    assert _weeks_by_key(result) == {"zeta": [1]}
    deferred = _require_deferral(result, "alpha")
    assert deferred.reason is DeferralReason.NO_CAPACITY


def test_equal_priorities_are_ordered_by_key() -> None:
    """Two activities with one rank are ordered by key, never by declaration order."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("beta", 60), _activity("alpha", 60)),
        capacities=(120,),
    )

    result = schedule_plan(request)

    assert _order(result) == [_activity_identifier("alpha"), _activity_identifier("beta")]


def test_an_unsplittable_activity_is_deferred_rather_than_split() -> None:
    """An activity larger than any week is deferred, not divided without sub-deliverables."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 700),),
        capacities=(600, 600),
    )

    result = schedule_plan(request)

    assert _order(result) == []
    deferred = _require_deferral(result, "read")
    assert deferred.reason is DeferralReason.NO_CAPACITY
    assert result.schedule.scheduled_minutes == 0
    assert result.schedule.feasible is True
    assert result.schedule.complete is False
    reason = _uncovered_reasons(result)["objective:http"]
    assert "700 minutes" in reason
    assert "did not fit" in reason


def test_an_independently_splittable_activity_occupies_its_parts_in_order() -> None:
    """A declared split schedules each independent part as its own activity, in order."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (
            _activity(
                "build",
                600,
                parts=(
                    _part("activity:0190f3a0-9001-7000-8000-abcdefabcdef", 300),
                    _part("activity:0190f3a0-9002-7000-8000-abcdefabcdef", 300),
                ),
            ),
        ),
        capacities=(480, 480),
    )

    result = schedule_plan(request)

    assert _order(result) == [
        "activity:0190f3a0-9001-7000-8000-abcdefabcdef",
        "activity:0190f3a0-9002-7000-8000-abcdefabcdef",
    ]
    assert _week_minutes(result) == [300, 300]
    assert result.schedule.scheduled_minutes == 600
    assert result.schedule.complete is True
    assert result.deferred_activities == ()
    for activity in result.plan.weeks[0].activities + result.plan.weeks[1].activities:
        assert activity.minutes == 300
        assert activity.objective_ids == ("objective:http",)


def test_a_split_whose_parts_cannot_all_be_placed_is_deferred_whole() -> None:
    """A split attempt is rolled back entirely when one part does not fit (no silent splitting)."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (
            _activity(
                "build",
                500,
                parts=(
                    _part("activity:0190f3a0-9101-7000-8000-abcdefabcdef", 300),
                    _part("activity:0190f3a0-9102-7000-8000-abcdefabcdef", 200),
                ),
            ),
        ),
        capacities=(50, 400),
    )

    result = schedule_plan(request)

    assert _order(result) == []
    assert _week_minutes(result) == [0, 0]
    deferred = _require_deferral(result, "build")
    assert deferred.reason is DeferralReason.NO_CAPACITY
    assert result.schedule.complete is False


def test_the_hard_total_cap_stops_placement_even_when_a_week_has_room() -> None:
    """The total cap is a ceiling for the plan, not only for each week (IDD §7.2)."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 500, priority=0), _activity("apply", 200, priority=1)),
        capacities=(600, 600),
        total_cap=600,
    )

    result = schedule_plan(request)

    assert _weeks_by_key(result) == {"read": [1]}
    deferred = _require_deferral(result, "apply")
    assert deferred.reason is DeferralReason.TOTAL_CAP_REACHED
    assert result.schedule.scheduled_minutes == 500
    assert result.schedule.effective_total_minutes == 600
    assert result.schedule.complete is True


def test_t11_eight_weeks_at_ten_hours_schedule_the_candidate_set_completely() -> None:
    """T11: 8 × 10 hours holds the candidate set exactly, with nothing uncovered."""
    request, candidates = _t11_request()

    result = schedule_plan(request)

    assert len(candidates) == 14
    assert result.deferred_activities == ()
    assert len(_order(result)) == 14
    assert result.plan.uncovered_objectives == ()
    assert result.schedule.feasible is True
    assert result.schedule.complete is True
    assert result.schedule.scheduled_minutes == 4800
    assert result.schedule.total_capacity_minutes == 4800
    assert result.schedule.effective_total_minutes == 4800
    assert _week_minutes(result) == [600] * 8
    assert [load.over_by_minutes for load in result.schedule.week_loads] == [0] * 8
    revalidated = validate_schedule(result.plan, essential_objective_ids=("objective:learning",))
    assert revalidated == result.schedule


def test_t12_a_one_hour_sprint_returns_a_smaller_coherent_plan() -> None:
    """T12: the sprint is never overbooked; it holds what fits and names the rest."""
    request = _request(
        (
            _objective("sprint-one", target="skill:sprint-one"),
            _objective("sprint-two", target="skill:sprint-two"),
            _objective("sprint-three", target="skill:sprint-three"),
            _objective("sprint-four", target="skill:sprint-four"),
        ),
        (
            _activity("head", 30, objectives=("sprint-one",), priority=0),
            _activity("middle", 30, objectives=("sprint-two",), priority=1),
            _activity("late", 30, objectives=("sprint-three",), priority=2),
            _activity("tail", 30, objectives=("sprint-four",), priority=3),
        ),
        capacities=(60,),
        prerequisites=(
            _requires("sprint-two", "sprint-one"),
            _requires("sprint-three", "sprint-two"),
            _requires("sprint-four", "sprint-three"),
        ),
    )

    result = schedule_plan(request)

    assert _weeks_by_key(result) == {"head": [1], "middle": [1]}
    assert _week_minutes(result) == [60]
    assert result.schedule.scheduled_minutes == 60
    assert result.schedule.feasible is True
    assert result.schedule.complete is False
    late = _require_deferral(result, "late")
    tail = _require_deferral(result, "tail")
    assert late.reason is DeferralReason.NO_CAPACITY
    assert tail.reason is DeferralReason.BLOCKED_PREREQUISITE
    assert tail.blocked_objectives == ("sprint-three",)
    reasons = _uncovered_reasons(result)
    assert "30 minutes" in reasons["objective:sprint-three"]
    assert "sprint-three" in reasons["objective:sprint-four"]


def test_t12_a_sprint_that_cannot_hold_the_chain_head_is_explicit_infeasibility() -> None:
    """T12: when nothing fits, the plan is still valid, feasible and honestly incomplete."""
    request = _request(
        (
            _objective("sprint-head", target="skill:sprint-head"),
            _objective("sprint-tail", target="skill:sprint-tail"),
        ),
        (
            _activity("head", 90, objectives=("sprint-head",), priority=0),
            _activity("tail", 30, objectives=("sprint-tail",), depends_on=("head",), priority=1),
        ),
        capacities=(60,),
    )

    result = schedule_plan(request)

    assert _order(result) == []
    assert result.schedule.scheduled_minutes == 0
    assert result.schedule.feasible is True
    assert result.schedule.complete is False
    head = _require_deferral(result, "head")
    tail = _require_deferral(result, "tail")
    assert head.reason is DeferralReason.NO_CAPACITY
    assert tail.reason is DeferralReason.BLOCKED_PREREQUISITE
    assert tail.blocked_by == ("head",)
    reasons = _uncovered_reasons(result)
    assert "90 minutes" in reasons["objective:sprint-head"]
    assert "head" in reasons["objective:sprint-tail"]


def test_t13_an_unavailable_prerequisite_defers_its_dependant_as_blocked() -> None:
    """T13: an uncovered prerequisite with no accepted evidence blocks the dependant."""
    request = _sprint_request()

    result = schedule_plan(request)

    assert _order(result) == []
    deferred = _require_deferral(result, "dependent-read")
    assert deferred.reason is DeferralReason.BLOCKED_PREREQUISITE
    assert deferred.blocked_objectives == ("prereq-core",)
    assert result.satisfied_prerequisites == ()
    reasons = _uncovered_reasons(result)
    assert "no proposed activity advances it" in reasons["objective:prereq-core"]
    assert "prereq-core" in reasons["objective:dependent"]
    assert "no accepted evidence satisfies them" in reasons["objective:dependent"]
    assert result.schedule.complete is False


def test_t13_accepted_evidence_satisfies_the_prerequisite_instead() -> None:
    """T13: accepted evidence for the prerequisite's target lets the dependant proceed."""
    request = _sprint_request(evidenced=frozenset({"skill:sprint-one"}))

    result = schedule_plan(request)

    assert _weeks_by_key(result) == {"dependent-read": [1]}
    assert result.satisfied_prerequisites == (
        SatisfiedPrerequisite(
            objective_key="dependent",
            prerequisite_key="prereq-core",
            target_id="skill:sprint-one",
        ),
    )
    reason = _uncovered_reasons(result)["objective:prereq-core"]
    assert "accepted evidence already demonstrates skill:sprint-one" in reason
    assert result.schedule.complete is True
    assert result.schedule.feasible is True


def test_one_activity_may_advance_a_prerequisite_and_its_dependant_together() -> None:
    """An activity that covers both objectives is not blocked by its own prerequisite."""
    request = _request(
        (
            _objective("core", target="skill:concurrency-fundamentals"),
            _objective(HTTP_OBJECTIVE),
        ),
        (_activity("combined", 60, objectives=("core", HTTP_OBJECTIVE)),),
        capacities=(60,),
        prerequisites=(_requires(HTTP_OBJECTIVE, "core"),),
    )

    result = schedule_plan(request)

    assert _weeks_by_key(result) == {"combined": [1]}
    assert result.plan.uncovered_objectives == ()
    assert result.deferred_activities == ()
    assert result.schedule.complete is True


def test_every_objective_that_does_not_fit_is_named_with_its_reason() -> None:
    """Nothing is silently dropped: optional omissions are listed too (Engine Spec §5.2 step 8)."""
    request = _request(
        (
            _objective("essential", target="skill:essential-target"),
            _objective("desirable", target="skill:desirable-target", essential=False),
            _objective("absent", target="skill:absent-target", essential=False),
        ),
        (
            _activity("essential-read", 500, objectives=("essential",), priority=0),
            _activity("desirable-read", 500, objectives=("desirable",), priority=1),
        ),
        capacities=(500,),
    )

    result = schedule_plan(request)

    assert result.plan.objective_ids == (
        "objective:absent",
        "objective:desirable",
        "objective:essential",
    )
    reasons = _uncovered_reasons(result)
    assert set(reasons) == {"objective:desirable", "objective:absent"}
    assert "500 minutes" in reasons["objective:desirable"]
    assert "no proposed activity advances it" in reasons["objective:absent"]
    assert result.schedule.complete is True
    assert result.schedule.feasible is True


def test_a_duplicate_objective_key_is_refused() -> None:
    """Two objectives under one key would make every reference to it ambiguous."""
    request = _request(
        (_objective("http"), _objective("http", target="skill:http-api-design")),
        (_activity("read", 60),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "objective key http is proposed twice" in str(raised.value)


def test_a_duplicate_activity_key_is_refused() -> None:
    """Two activities under one key would make a prerequisite or a deferral ambiguous."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (
            _activity("read", 60),
            _activity(
                "read",
                60,
                identifier="activity:0190f3a0-0200-7000-8000-abcdefabcdef",
            ),
        ),
        capacities=(120,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "activity key read is proposed twice" in str(raised.value)


def test_a_duplicate_activity_identifier_is_refused() -> None:
    """Two activities sharing an instance identifier cannot be scheduled or referenced."""
    repeated = "activity:0190f3a0-0300-7000-8000-abcdefabcdef"
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 60, identifier=repeated), _activity("apply", 60, identifier=repeated)),
        capacities=(120,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert repeated in str(raised.value)


@pytest.mark.parametrize("minutes", [0, -30])
def test_non_positive_activity_minutes_are_refused(minutes: int) -> None:
    """A non-positive estimate is a typed refusal, not a generic model failure."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", minutes),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert f"estimates {minutes} minutes" in str(raised.value)


def test_an_activity_without_an_objective_is_refused() -> None:
    """An activity that advances nothing could never count as coverage."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 60, objectives=()),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "advances no objective" in str(raised.value)


def test_an_activity_that_advances_an_undeclared_objective_is_refused() -> None:
    """A reference the request cannot resolve is an `UNKNOWN_REFERENCE`, not a silent drop."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 60, objectives=("ghost",)),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert "ghost" in str(raised.value)


def test_an_unknown_activity_prerequisite_is_refused() -> None:
    """An activity prerequisite no proposal declares cannot be scheduled (IDD §7.2)."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 60, depends_on=("ghost",)),),
        capacities=(60,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert "ghost" in str(raised.value)


def test_an_unknown_objective_prerequisite_is_refused() -> None:
    """A prerequisite edge to an undeclared objective is an `UNKNOWN_REFERENCE`."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (_activity("read", 60),),
        capacities=(60,),
        prerequisites=(_requires(HTTP_OBJECTIVE, "ghost"),),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE
    assert "ghost" in str(raised.value)


def test_a_duplicate_prerequisite_edge_is_refused() -> None:
    """One approved edge is the whole requirement, so a repeat is refused as ambiguous."""
    request = _request(
        (
            _objective("core", target="skill:concurrency-fundamentals"),
            _objective(HTTP_OBJECTIVE),
        ),
        (_activity("read", 60), _activity("core-read", 60, objectives=("core",))),
        capacities=(120,),
        prerequisites=(
            _requires(HTTP_OBJECTIVE, "core"),
            _requires(HTTP_OBJECTIVE, "core"),
        ),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "declared twice" in str(raised.value)


def test_a_split_that_changes_the_estimate_is_refused() -> None:
    """A split redistributes approved effort; it must not change it (Engine Spec §5.2 step 8)."""
    request = _request(
        (_objective(HTTP_OBJECTIVE),),
        (
            _activity(
                "build",
                300,
                parts=(_part("activity:0190f3a0-9201-7000-8000-abcdefabcdef", 200),),
            ),
        ),
        capacities=(300,),
    )

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "its parts total 200" in str(raised.value)


def test_a_request_without_a_study_week_is_refused() -> None:
    """A plan needs at least one explicit week and capacity (Engine Spec §5.2)."""
    request = _request((_objective(HTTP_OBJECTIVE),), (_activity("read", 60),), capacities=())

    with pytest.raises(ContractValidationError) as raised:
        schedule_plan(request)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert "at least one study week" in str(raised.value)


def test_repeating_the_schedule_returns_an_equal_result() -> None:
    """The scheduler holds no state: the same request returns an equal result."""
    request, _ = _t11_request()

    first = schedule_plan(request)
    second = schedule_plan(request)

    assert first == second
    assert first.plan == second.plan


def test_declaration_order_and_set_membership_do_not_change_the_plan() -> None:
    """A shuffled request and evidence as a set or a list produce the same plan."""
    evidenced_list = ["skill:sprint-one"]
    evidenced_set = frozenset(evidenced_list)
    request = _sprint_request(evidenced=evidenced_list)
    shuffled = ScheduleRequest(
        plan_id=request.plan_id,
        plan_version=request.plan_version,
        input_versions=request.input_versions,
        objectives=tuple(reversed(request.objectives)),
        activities=tuple(reversed(request.activities)),
        week_capacity_minutes=request.week_capacity_minutes,
        total_cap_minutes=request.total_cap_minutes,
        prerequisites=tuple(reversed(request.prerequisites)),
        evidenced_target_ids=evidenced_set,
    )

    assert schedule_plan(request) == schedule_plan(shuffled)


def test_the_scheduler_reads_no_file_socket_or_process_state() -> None:
    """Placement is pure: it reads its arguments only (Engine Spec §5.2; plan §6.1)."""
    request, _ = _t11_request()

    with _effect_recorder() as events:
        schedule_plan(request)

    assert events == [], f"the scheduler produced effects: {events}"
