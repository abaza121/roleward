"""Journey record and the preparation constraints the scheduler reads.

A journey is one learner's preparation run for one target role: requirements, the reviewed profile,
plan versions, attempts and evidence are all journey-scoped (Engine Spec §3.1 "journey scope").
`JourneyConstraints` freezes the inputs every plan version is validated against — mode, start date,
horizon and study capacity — because Engine Spec §5.2 starts planning by freezing "reviewed
job/profile/evidence/ontology versions and constraints", and a validator cannot re-derive them
later.

Minutes are integers and nothing else. Engine Spec §5.2 requires it in one sentence: "Store minutes
as integers, avoiding floating-point accumulation". Every capacity below is a strict integer, so a
caller holding hours converts once, with their own rounding rule, before the contract sees it; no
contract field and no validator divides minutes into weeks.

The horizon is exactly one of `duration_weeks` and `target_date`. PRD US-04 asks the learner for
"duration, hours/week and mode" and separately allows "target date/duration"; Engine Spec §5.2
treats a duration as full study weeks and a deadline as explicit per-week capacities "including
partial final week". A journey with both horizons or neither has no defined length, so the model
rejects it instead of guessing which one wins.

PRD US-04 also says "dates in the past cannot be selected". That check needs a clock, and a
contract validator that reads the wall
clock stops being pure and reproducible. The form applies the calendar rule (H3), and this model
requires an ordered horizon. Full study weeks have positive capacity. The partial week of a
deadline-bound journey may have explicitly chosen zero capacity (Engine Spec §5.2).
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, Field, model_validator

from .base import StrictModel
from .ids import JourneyId


class JourneyMode(StrEnum):
    """Preparation mode of one journey (PRD §1.3 "Modes"; Engine Spec §5.2).

    Member names are the two modes PRD §1.3 names; each wire value is the snake-case form of that
    name, the convention B2 fixed for `EndpointKind`, so the value is derived from a specification
    name rather than invented.

    Attributes:
        CAREER_TRANSITION: A longer transition programme; Engine Spec §5.2 and §5.3 use the value
            `career_transition` in their synthetic examples. IDD §7.2 keeps the skill's
            20/50/20/10 split as a starting template for this mode only.
        INTERVIEW_SPRINT: A short rehearsal-focused sprint; PRD §1.3 names "Interview Sprint" and
            Engine Spec §5.2 says the split is "not a hard invariant in Interview Sprint mode".
    """

    CAREER_TRANSITION = "career_transition"  # PRD §1.3; Engine Spec §5.2, §5.3.
    INTERVIEW_SPRINT = "interview_sprint"  # PRD §1.3; Engine Spec §5.2.


#: Weekly study capacity in exact integer minutes, including an explicit zero (Engine Spec §5.2).
#:
#: `strict=True` is the "no float" rule: a caller holding `10.0` hours must convert to `600` minutes
#: itself, so no fractional value is silently truncated inside the contract.
WeeklyCapacityMinutes = Annotated[int, Field(ge=0, strict=True)]

#: Optional hard ceiling on total scheduled minutes, positive when present (IDD §7.2; Engine Spec
#: §5.2 "Total capacity is a ceiling").
TotalCapMinutes = Annotated[int, Field(ge=1, strict=True)]

#: Number of study weeks in the journey, at least one (Engine Spec §5.2).
DurationWeeks = Annotated[int, Field(ge=1, strict=True)]

#: Days in one nominal study week, used only to compare a deadline with the stated weeks.
DAYS_PER_WEEK: Final[int] = 7

#: Exact conversion from declared whole hours to study minutes.
MINUTES_PER_HOUR: Final[int] = 60


def has_partial_final_week(starts_on: date, target_date: date | None) -> bool:
    """Report whether an ordered deadline ends within a study week.

    Args:
        starts_on: First day of study.
        target_date: Optional deadline after the start.

    Returns:
        True for a positive interval that ends between week boundaries.
    """
    if target_date is None:
        return False
    days = (target_date - starts_on).days
    return days > 0 and days % DAYS_PER_WEEK != 0


def _require_deadline_covered(*, starts_on: date, target_date: date, capacity_weeks: int) -> None:
    """Require the stated per-week capacities to cover the interval up to the deadline.

    The convention Engine Spec §5.2 states for a deadline is one explicit capacity per calendar
    week, with the last week carrying whatever partial capacity remains. `W` weeks therefore cover
    the window where the elapsed days satisfy `(W - 1) * 7 < days <= W * 7`. The check is written
    with multiplications rather than a week division so no rounding rule hides inside it.

    Args:
        starts_on: First day of the first study week.
        target_date: Deadline the journey must finish by.
        capacity_weeks: Number of per-week capacity entries supplied.

    Raises:
        ValueError: If the deadline is not after `starts_on`, or if the capacity entries do not
            cover exactly the weeks between the start date and the deadline.
    """
    days = (target_date - starts_on).days
    if days < 1:
        raise ValueError(
            "journey target_date must be later than starts_on; which deadlines are still "
            "acceptable is an application question (PRD US-04, H3), but a deadline at or before "
            "the start leaves no study week at all."
        )
    covered_days_from = (capacity_weeks - 1) * DAYS_PER_WEEK
    if not covered_days_from < days <= capacity_weeks * DAYS_PER_WEEK:
        raise ValueError(
            f"journey week_capacity_minutes has {capacity_weeks} entries, which covers a deadline "
            f"{covered_days_from + 1} to {capacity_weeks * DAYS_PER_WEEK} days after starts_on, "
            f"but the deadline is {days} days away; Engine Spec §5.2 requires one explicit "
            "capacity per study week, including the partial final week."
        )


class JourneyConstraints(StrictModel):
    """Frozen preparation constraints every plan version of one journey is validated against.

    Attributes:
        mode: Preparation mode (PRD §1.3).
        starts_on: First day of the first study week. A plain date, because a study week is a date
            interval and no time of day is meaningful for capacity.
        duration_weeks: Number of full study weeks, or `None` when the journey is deadline-bound.
        target_date: Deadline in the learner's own calendar, or `None` when the journey is
            duration-bound. Exactly one of this field and `duration_weeks` is set.
        week_capacity_minutes: Explicit capacity for each study week, in order, first week first.
            Engine Spec §5.2: "`week_capacity_minutes` is explicit"; the final entry carries the
            partial final week of a deadline-bound journey.
        total_cap_minutes: Optional hard ceiling on total scheduled minutes. It is a ceiling, not a
            target to pad, and planning honours "the lower of any hard total cap and weekly
            capacity" (IDD §7.2), so a cap above the weekly sum is accepted and simply not binding.
    """

    mode: JourneyMode
    starts_on: date
    duration_weeks: DurationWeeks | None = None
    target_date: date | None = None
    week_capacity_minutes: tuple[WeeklyCapacityMinutes, ...] = Field(min_length=1)
    total_cap_minutes: TotalCapMinutes | None = None

    @model_validator(mode="after")
    def _horizon_and_capacity_agree(self) -> Self:
        """Require exactly one horizon and capacities that match it.

        Returns:
            The validated constraints unchanged.

        Raises:
            ValueError: If both horizons or neither are set, if the capacity entries do not number
                one per study week, or if a deadline is not covered by them.
        """
        duration_weeks = self.duration_weeks
        target_date = self.target_date
        # Exactly one horizon: `int(...)` keeps the count explicit instead of relying on truthiness.
        if int(duration_weeks is not None) + int(target_date is not None) != 1:
            raise ValueError(
                "journey constraints need exactly one horizon: duration_weeks xor target_date "
                "(PRD US-04 'duration, hours/week and mode' with 'target date/duration'; Engine "
                "Spec §5.2)."
            )
        capacity_weeks = len(self.week_capacity_minutes)
        if duration_weeks is not None and capacity_weeks != duration_weeks:
            raise ValueError(
                f"journey week_capacity_minutes has {capacity_weeks} entries but duration_weeks is "
                f"{duration_weeks}; Engine Spec §5.2 requires one explicit capacity per study "
                "week, so a week can never be scheduled without a declared capacity."
            )
        if target_date is not None:
            _require_deadline_covered(
                starts_on=self.starts_on,
                target_date=target_date,
                capacity_weeks=capacity_weeks,
            )
        full_weeks = (
            self.week_capacity_minutes[:-1]
            if has_partial_final_week(self.starts_on, target_date)
            else self.week_capacity_minutes
        )
        if 0 in full_weeks:
            raise ValueError("a full study week must have positive capacity")
        return self


class Journey(StrictModel):
    """One learner's preparation run and the constraints it was created with.

    The record carries no owner field: authorisation scope comes from the authenticated invocation
    and never from payload JSON (plan §5, Engine Spec §3.1), so `Scope` names the owner separately
    and a payload cannot promote itself into another owner's journey.

    Attributes:
        id: `journey:<uuid7>` instance identifier, minted by the `IdFactory` port (D-04).
        constraints: Frozen planning constraints; a regenerated plan version must reuse them or
            declare a new journey configuration rather than drifting mid-plan.
        created_at: Creation time with a timezone. IDD §3.2 requires every entity to carry
            created/updated timestamps; the mutable `updated_at` and record version arrive with
            persistence (C2) so this record stays immutable here.
        declared_hours_per_week: The learner's full-week hours when the final partial week has an
            explicit capacity. Older records and full-week journeys derive hours from capacity.
    """

    id: JourneyId
    constraints: JourneyConstraints
    created_at: AwareDatetime
    declared_hours_per_week: Annotated[int, Field(ge=1, strict=True)] | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    @model_validator(mode="after")
    def _declared_hours_match_capacity(self) -> Self:
        """Validate the declared full-week budget for a journey with a partial final week.

        Returns:
            The validated journey unchanged.

        Raises:
            ValueError: If the declared hours disagree with the stored weekly capacities.
        """
        hours = self.declared_hours_per_week
        if hours is None:
            return self
        weekly_minutes = hours * MINUTES_PER_HOUR
        capacity = self.constraints.week_capacity_minutes
        if (
            not has_partial_final_week(self.constraints.starts_on, self.constraints.target_date)
            or any(minutes != weekly_minutes for minutes in capacity[:-1])
            or capacity[-1] > weekly_minutes
        ):
            raise ValueError("the declared weekly hours do not match the journey capacities")
        return self
