"""Journey constraint tests: integer minutes, one horizon and explicit weekly capacity.

Engine Spec §5.2 fixes what a plan is validated against — duration or deadline, an explicit capacity
per study week and an optional hard total ceiling — and states the arithmetic rule in one sentence:
"Store minutes as integers, avoiding floating-point accumulation". These tests prove the contract
enforces that shape: no float reaches a capacity field, a journey has exactly one horizon, the
capacity list covers exactly the weeks the horizon implies, and the record itself is journey-scoped
with its scope owned by the runtime rather than by payload JSON (plan §5; T08).

US-04's "dates in the past cannot be selected" is an application check against the wall clock and is
deliberately absent here; the contract only requires the deadline to be after the start date.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.journey import (
    Journey,
    JourneyConstraints,
    JourneyMode,
)

#: Valid D-04 journey identifier used by the synthetic fixtures.
JOURNEY_ID = "journey:0190f3a0-2000-7000-8000-abcdefabcdef"

#: Fixed creation time so the fixtures stay deterministic.
CREATED_AT = datetime(2026, 12, 4, 9, 0, tzinfo=UTC)

#: Start date of the synthetic eight-week journey.
STARTS_ON = date(2026, 1, 5)


def _constraints(
    *,
    mode: JourneyMode = JourneyMode.CAREER_TRANSITION,
    starts_on: date = STARTS_ON,
    duration_weeks: int | None = 8,
    target_date: date | None = None,
    week_capacity_minutes: tuple[int, ...] = (600,) * 8,
    total_cap_minutes: int | None = None,
) -> JourneyConstraints:
    """Build one synthetic constraint set.

    Args:
        mode: Preparation mode.
        starts_on: First day of the first study week.
        duration_weeks: Number of full study weeks, or `None` for a deadline-bound journey.
        target_date: Deadline, or `None` for a duration-bound journey.
        week_capacity_minutes: Capacity of each study week in integer minutes.
        total_cap_minutes: Optional hard total ceiling.

    Returns:
        A valid constraint set carrying synthetic values only.
    """
    return JourneyConstraints(
        mode=mode,
        starts_on=starts_on,
        duration_weeks=duration_weeks,
        target_date=target_date,
        week_capacity_minutes=week_capacity_minutes,
        total_cap_minutes=total_cap_minutes,
    )


def test_eight_weeks_at_ten_hours_is_four_thousand_eight_hundred_integer_minutes() -> None:
    """T11's fixture budget: 8 weeks × 600 minutes, summed as integers."""
    constraints = _constraints()

    assert constraints.duration_weeks == 8
    assert constraints.target_date is None
    assert sum(constraints.week_capacity_minutes) == 4800
    assert all(isinstance(minutes, int) for minutes in constraints.week_capacity_minutes)


def test_a_journey_has_exactly_one_horizon() -> None:
    """`duration_weeks` xor `target_date` (PRD US-04; Engine Spec §5.2)."""
    with pytest.raises(ValidationError) as both:
        _constraints(target_date=date(2026, 3, 2))

    assert "exactly one horizon" in str(both.value)

    with pytest.raises(ValidationError) as neither:
        _constraints(duration_weeks=None)

    assert "exactly one horizon" in str(neither.value)


def test_a_deadline_journey_covers_exactly_its_calendar_weeks() -> None:
    """A deadline takes one explicit capacity per study week, including a partial final week."""
    deadline = _constraints(
        duration_weeks=None,
        target_date=date(2026, 1, 19),
        week_capacity_minutes=(600, 300),
    )
    assert deadline.target_date == date(2026, 1, 19)

    with pytest.raises(ValidationError) as short:
        _constraints(
            duration_weeks=None,
            target_date=date(2026, 1, 20),
            week_capacity_minutes=(600, 300),
        )

    assert "one explicit capacity per study week" in str(short.value)

    with pytest.raises(ValidationError) as same_day:
        _constraints(duration_weeks=None, target_date=STARTS_ON)

    assert "must be later than starts_on" in str(same_day.value)


def test_the_capacity_entries_must_match_the_duration() -> None:
    """A week with no declared capacity cannot be scheduled against an assumed one."""
    with pytest.raises(ValidationError) as failure:
        _constraints(week_capacity_minutes=(600, 600))

    assert "one explicit capacity per study week" in str(failure.value)


@pytest.mark.parametrize(
    "minutes", [0, -600, 480.0, "480"], ids=["zero", "negative", "float", "text"]
)
def _journey_constraints_payload() -> dict[str, object]:
    """Return a valid constraint payload as plain JSON-shaped data.

    Returns:
        A payload that validates, so a test can replace one field with an invalid value and prove
        the contract rejects it without a type lie in the test itself.
    """
    return {
        "mode": JourneyMode.INTERVIEW_SPRINT.value,
        "starts_on": STARTS_ON.isoformat(),
        "duration_weeks": 1,
        "week_capacity_minutes": [60],
    }


@pytest.mark.parametrize(
    "minutes", [0, -600, 480.0, "480"], ids=["zero", "negative", "float", "text"]
)
def test_weekly_capacity_is_a_positive_integer(minutes: object) -> None:
    """Capacity is a positive integer count of minutes and never a fractional hour value."""
    payload = _journey_constraints_payload()
    payload["week_capacity_minutes"] = [minutes]

    with pytest.raises(ValidationError):
        JourneyConstraints.model_validate(payload)


def test_hours_are_converted_by_the_caller_not_by_the_contract() -> None:
    """Ten hours is `600` minutes; passing `10.0` is refused rather than silently multiplied."""
    assert _constraints(duration_weeks=1, week_capacity_minutes=(600,)).week_capacity_minutes == (
        600,
    )

    payload = _journey_constraints_payload()
    payload["week_capacity_minutes"] = [10.0]
    with pytest.raises(ValidationError):
        JourneyConstraints.model_validate(payload)


def test_a_total_cap_is_optional_and_positive_when_present() -> None:
    """IDD §7.2 treats a hard cap as an optional ceiling, not a target to pad."""
    assert _constraints(total_cap_minutes=3000).total_cap_minutes == 3000

    with pytest.raises(ValidationError):
        _constraints(total_cap_minutes=0)


def test_a_cap_above_the_weekly_capacity_is_accepted_and_not_binding() -> None:
    """Planning honours "the lower of any hard total cap and weekly capacity" (IDD §7.2)."""
    constraints = _constraints(total_cap_minutes=99_999)

    assert constraints.total_cap_minutes == 99_999
    assert min(sum(constraints.week_capacity_minutes), constraints.total_cap_minutes) == 4800


def test_a_journey_carries_its_constraints_and_an_aware_creation_time() -> None:
    """IDD §3.2 requires timestamps, and a capacity decision is time-zone sensitive."""
    journey = Journey(id=JOURNEY_ID, constraints=_constraints(), created_at=CREATED_AT)

    assert journey.constraints.mode is JourneyMode.CAREER_TRANSITION
    assert journey.id == JOURNEY_ID

    with pytest.raises(ValidationError):
        Journey(
            id=JOURNEY_ID,
            constraints=_constraints(),
            created_at=datetime(2026, 12, 4, 9, 0),
        )


def test_a_journey_payload_cannot_carry_its_own_scope() -> None:
    """T08: scope is runtime-owned, so an owner or a journey field in JSON is rejected."""
    with pytest.raises(ValidationError):
        Journey.model_validate(
            {
                "id": JOURNEY_ID,
                "constraints": _constraints().model_dump(),
                "created_at": CREATED_AT.isoformat(),
                "owner_id": "somebody-else",
            }
        )


def test_the_mode_vocabulary_is_the_two_prd_modes() -> None:
    """PRD §1.3 names Career Transition and Interview Sprint; nothing else is invented."""
    assert [member.value for member in JourneyMode] == ["career_transition", "interview_sprint"]

    sprint = _constraints(
        mode=JourneyMode.INTERVIEW_SPRINT, duration_weeks=1, week_capacity_minutes=(60,)
    )
    assert sprint.mode is JourneyMode.INTERVIEW_SPRINT
