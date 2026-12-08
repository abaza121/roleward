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

The second half of the module is the I2 boundary plan §7.1 froze: the planner's proposal
(`PlanProposal`, `ProposedObjective`, `ProposedActivity`), the rubric record and its criteria, the
derived eight-section `PlanDocument` and the typed `PlanGenerationResult`. A proposal carries
call-scoped keys and never a canonical identifier, while `Rubric` is keyed by the `activity_id` the
runtime bound, so `Attempt` can require the rubric version that was frozen before it (IDD §7.2).
Every model here is additive: no existing v1 document changed shape when they were added.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from .base import ContentHash, DerivedMarkdown, PlainProse, StrictModel, content_hash_of
from .enums import ErrorCode
from .envelope import RecordVersion, Warning
from .evidence import RubricVersion
from .ids import (
    CANONICAL_ID_MAX_LENGTH,
    CANONICAL_SLUG_PATTERN,
    ActivityId,
    ConceptId,
    ObjectiveId,
    PlanId,
    ResourceId,
    RubricId,
    SkillId,
)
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


class ActivityChangeKind(StrEnum):
    """The one way one activity differs between a plan version and its revision (IDD §7.2).

    IDD §7.2 requires "stable objective IDs across plan revisions" and PRD US-09 makes a revision a
    new version rather than an edit, so a learner reviewing a revision needs to see what moved. Each
    member is one kind of change and nothing here judges whether the change is good: an `ADDED`
    activity is described, not recommended.

    Attributes:
        ADDED: The revised version schedules an activity the base did not.
        REMOVED: The base scheduled an activity the revised version does not; its title is the one
            the base carried, because the activity no longer appears anywhere in the revision.
        MOVED: The same activity is scheduled in a different week, at the same minutes.
        RESIZED: The same activity keeps its week and changes its estimated minutes.
    """

    ADDED = "added"  # IDD §7.2; Engine Spec §5.2 step 9.
    REMOVED = "removed"  # IDD §7.2.
    MOVED = "moved"  # IDD §7.2.
    RESIZED = "resized"  # Engine Spec §5.2 "positive estimated minutes".


class PlanActivityChange(StrictModel):
    """One difference in one activity between a base plan version and its revision.

    A change is deliberately one record per change rather than one record per activity: an activity
    that both moves and is resized produces two records, so a reader never has to interpret a
    pair of optional fields to learn what happened. Every field that does not apply to the
    record's `kind` is `None` rather than a sentinel value, which is why the validator states the
    exact shape each kind allows.

    Attributes:
        kind: Which kind of change this record describes.
        activity_id: `activity:<uuid7>` identifier of the activity that changed; it is the same
            identifier on both sides, because IDD §7.2 keeps identifiers stable across revisions.
        title: Title of the activity — the revised one for `ADDED`, `MOVED` and `RESIZED`, and the
            base one for `REMOVED`, where no revised title exists.
        from_week: Week the activity was scheduled in the base version, or `None` when it was absent
            from it.
        to_week: Week the activity is scheduled in the revised version, or `None` when the revision
            drops it.
        from_minutes: Exact minutes the activity carried in the base version, or `None` when it was
            absent from it.
        to_minutes: Exact minutes the activity carries in the revised version, or `None` when the
            revision drops it.
        reason: Why the learner moved, resized, added or dropped this activity. It is the learner's
            stated reason, recorded with the change so the revision stays reviewable later.
    """

    kind: ActivityChangeKind
    activity_id: ActivityId
    title: ActivityTitle
    from_week: WeekNumber | None = None
    to_week: WeekNumber | None = None
    from_minutes: ActivityMinutes | None = None
    to_minutes: ActivityMinutes | None = None
    reason: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

    @model_validator(mode="after")
    def _fields_match_the_change_kind(self) -> Self:
        """Require exactly the fields the record's kind describes, and no others.

        Returns:
            The validated change unchanged.

        Raises:
            ValueError: If a field the kind does not describe is set, if a field it does describe is
                missing, or if a `MOVED` change names one week twice or a `RESIZED` change one
                minute value twice. Each case would leave the record claiming a difference that
                is not there, and a revision diff the learner cannot check is not a review.
        """
        if self.kind is ActivityChangeKind.ADDED:
            if self.from_week is not None or self.from_minutes is not None:
                raise ValueError(
                    f"activity {self.activity_id} is an added activity, so it has no base week or "
                    "base minutes; an added activity is absent from the plan it was added to "
                    "(IDD §7.2)."
                )
            _require_both_set(self.activity_id, self.kind, self.to_week, self.to_minutes)
        elif self.kind is ActivityChangeKind.REMOVED:
            if self.to_week is not None or self.to_minutes is not None:
                raise ValueError(
                    f"activity {self.activity_id} is a removed activity, so it has no revised week "
                    "or revised minutes; a removed activity no longer appears in the revised plan "
                    "(IDD §7.2)."
                )
            _require_both_set(self.activity_id, self.kind, self.from_week, self.from_minutes)
        elif self.kind is ActivityChangeKind.MOVED:
            _require_both_set(self.activity_id, self.kind, self.from_week, self.to_week)
            _require_both_set(self.activity_id, self.kind, self.from_minutes, self.to_minutes)
            if self.from_week == self.to_week:
                raise ValueError(
                    f"activity {self.activity_id} is recorded as moved between week "
                    f"{self.from_week} and week {self.to_week}; a move names two different weeks, "
                    "and an activity that stayed in its week has not moved (IDD §7.2)."
                )
            if self.from_minutes != self.to_minutes:
                raise ValueError(
                    f"activity {self.activity_id} is recorded as moved and also carries "
                    f"{self.from_minutes} then {self.to_minutes} minutes; a move keeps the "
                    "estimate, and a changed estimate is a separate resized record (IDD §7.2)."
                )
        else:
            _require_both_set(self.activity_id, self.kind, self.from_week, self.to_week)
            _require_both_set(self.activity_id, self.kind, self.from_minutes, self.to_minutes)
            if self.from_minutes == self.to_minutes:
                raise ValueError(
                    f"activity {self.activity_id} is recorded as resized from {self.from_minutes} "
                    "minutes to the same estimate; a resize changes the minutes, and an "
                    "unchanged estimate has not been resized (Engine Spec §5.2)."
                )
        return self


def _require_both_set(
    activity_id: str,
    kind: ActivityChangeKind,
    first: int | None,
    second: int | None,
) -> None:
    """Require both values of one kind's field pair, so a change is never half stated.

    Args:
        activity_id: Activity the change describes, for the error message.
        kind: Kind of change being checked, for the error message.
        first: First value of the pair, for example the base week.
        second: Second value of the pair, for example the revised week.

    Raises:
        ValueError: If either value is `None`. A `MOVED` record with one week and no other would
            describe a change the reader cannot check, and the same holds for every other pair.
    """
    if first is None or second is None:
        raise ValueError(
            f"activity {activity_id} is a {kind.value} change but states only one side of it; a "
            "change records both the base and the revised value, so a revision diff is checkable "
            "(IDD §7.2)."
        )


class PostponedObjective(StrictModel):
    """One objective whose first scheduled week moved later, or which the revision drops.

    IDD §7.2 keeps objective identifiers stable across revisions, so an objective is comparable by
    identifier alone. Comparing the *first* week that carries an activity for the objective is what
    makes a postponement visible: moving an activity later inside the same objective's work is not a
    postponement, while a later first week means the learner reaches the objective later.

    Attributes:
        objective_id: `objective:<slug>` identifier both versions target.
        from_week: First week that carried the objective in the base version, or `None` when
            the base scheduled nothing for it.
        to_week: First week that carries the objective in the revision, or `None` when the revision
            covers it nowhere.
        reason: Why the objective moved later or was dropped. Required when `to_week` is `None`,
            because a dropped objective is an omission the learner is shown (Engine Spec §5.2), and
            absent when it merely moved, because the revision does not omit it.
    """

    objective_id: ObjectiveId
    from_week: WeekNumber | None = None
    to_week: WeekNumber | None = None
    reason: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)] | None = None

    @model_validator(mode="after")
    def _a_dropped_objective_states_why(self) -> Self:
        """Require a dropped objective to carry its reason, and a moved one to carry none.

        Returns:
            The validated postponement unchanged.

        Raises:
            ValueError: If the objective is covered nowhere and states no reason, or if it is still
                covered and states one. A dropped objective without a reason is a silent omission,
                which Engine Spec §5.2 step 9 forbids.
        """
        if self.to_week is None and self.reason is None:
            raise ValueError(
                f"objective {self.objective_id} is covered nowhere in the revision and carries no "
                "reason; Engine Spec §5.2 requires a reason for every objective a plan leaves "
                "uncovered."
            )
        if self.to_week is not None and self.reason is not None:
            raise ValueError(
                f"objective {self.objective_id} is still covered in week {self.to_week} and states "
                "a reason for being dropped; a postponement states a reason only when the revision "
                "covers the objective nowhere."
            )
        return self


class PlanRevisionDiff(StrictModel):
    """The recorded difference between one approved plan version and its revision.

    A revision is the learner's, not the engine's (IDD §7.2; PRD US-09), so the diff is stored
    beside the version the commit writes: it names every activity that changed, every objective
    that moved later or disappeared, and the exact per-week minute totals before and after. The
    two totals are
    what makes the diff self-checking — the net change in scheduled minutes must equal the sum
    of the per-activity changes — so a diff that does not add up is refused rather than shown.

    Attributes:
        base_version: Version the revision was made from, which must be the approved one the learner
            reviewed.
        revised_version: Version the revision writes: always `base_version + 1`, because a revision
            never overwrites the version it revises.
        changes: Every activity change, one record per kind and activity.
        before_minutes: Exact scheduled minutes of each week of the base version, in week order from
            1, so the numbers are comparable position by position with `after_minutes`.
        after_minutes: Exact scheduled minutes of each week of the revised version, in week order
            from 1, one entry per week of `before_minutes`.
        postponed_objectives: Every objective whose first scheduled week moved later, or which the
            revision covers nowhere.
    """

    base_version: RecordVersion
    revised_version: RecordVersion
    changes: tuple[PlanActivityChange, ...] = ()
    before_minutes: tuple[int, ...] = Field(min_length=1)
    after_minutes: tuple[int, ...] = Field(min_length=1)
    postponed_objectives: tuple[PostponedObjective, ...] = ()

    @model_validator(mode="after")
    def _the_diff_adds_up(self) -> Self:
        """Require the arithmetic and the version chain the diff claims to hold.

        Returns:
            The validated diff unchanged.

        Raises:
            ValueError: If the revised version is not the base's successor, if the two minute lists
                describe a different number of weeks, or if the net change in scheduled minutes does
                not equal the sum of the per-activity changes. A revision diff is the record a
                learner reviews, so a diff whose numbers disagree with its own change list would
                show a revision nobody could check.
        """
        if self.revised_version != self.base_version + 1:
            raise ValueError(
                f"a revision diff names version {self.revised_version} as the successor of version "
                f"{self.base_version}; a revision writes exactly the next version of the plan it "
                "revises, never a later one (PRD US-09)."
            )
        if len(self.after_minutes) != len(self.before_minutes):
            raise ValueError(
                f"a revision diff carries {len(self.before_minutes)} base weeks and "
                f"{len(self.after_minutes)} revised weeks; the two lists are compared week by "
                "week, so they carry one entry per week on each side."
            )
        net = sum(self.after_minutes) - sum(self.before_minutes)
        stated = sum(
            (change.to_minutes or 0) - (change.from_minutes or 0) for change in self.changes
        )
        if net != stated:
            raise ValueError(
                f"a revision diff changes the scheduled total by {net} minutes while its "
                f"activities state {stated} minutes of change; the per-week totals and the change "
                "list describe the same revision, so they must agree."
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


# -------------------------------------------------------------------------------------------------
# Planner proposal, rubric and plan document (plan §7.1; Engine Spec §5.2, §3.1; IDD §7.1–§7.2).
#
# The planner is a model helper, so everything it returns is a *proposal*: Engine Spec §3.1 says
# "Source IDs and offsets are server-generated; model-proposed temporary IDs never become canonical
# directly", and IDD §7.2 freezes each rubric before a learner submits work. The models below split
# that boundary in three:
#
# * `PlanProposal`, `ProposedObjective` and `ProposedActivity` carry call-scoped `ProposalKey`s and
#   canonical target identifiers only. No `plan:` or `activity:` identifier appears in a proposal,
#   because the runtime mints those (D-04).
# * `Rubric` is the frozen record, keyed by the `activity_id` the runtime bound, so a `Rubric` in
#   this module always knows the activity it judges and an `Attempt` can name its version.
#   `ProposedRubric` is the pre-binding form; `bind` is the one place a rubric gains an activity.
# * `PlanDocument` is the derived eight-section projection of one plan version, including the
#   narratives a proposal supplied. Both the web view and the export read it (I2.05), so a
#   projection is identified by the plan version it rendered and a hash over its Markdown.
# -------------------------------------------------------------------------------------------------

#: A planner's call-scoped key for an objective or activity, before the runtime mints identifiers.
#:
#: The grammar admits a short lowercase token with no prefix and no UUID, so a model cannot propose
#: something that already looks like a persisted D-04 identifier (Engine Spec §3.1; plan §17.2).
ProposalKey = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]

#: Canonical identifier of one rubric criterion, for example `rubric:idempotency-durable-key`.
#:
#: The reviewed seed rubric (`evaluations/annotations/backend-01/rubric.json`) names its criteria
#: this way, and the grammar is D-04's canonical one, so a criterion is referable across an
#: evaluation, a review and an export without a second identifier space.
RubricCriterionId = Annotated[
    str,
    StringConstraints(
        pattern=rf"^rubric:{CANONICAL_SLUG_PATTERN}$", max_length=CANONICAL_ID_MAX_LENGTH
    ),
]


class PlanSection(StrEnum):
    """The eight named sections of the curriculum document, in their frozen order.

    IDD §7.1 requires the eight sections "in order" and Engine Spec §12 repeats the same order for
    the export. The member order below *is* that order, and the projection validators require
    exactly these eight, each once, in this sequence, so a document cannot silently drop, reorder
    or invent a section.

    Attributes:
        PREPARATION_STRATEGY: (1) Preparation strategy (IDD §7.1; Engine Spec §12).
        WEEKLY_ROADMAP: (2) Weekly roadmap (IDD §7.1; Engine Spec §12).
        PORTFOLIO_PROJECT: (3) Main portfolio project (IDD §7.1; Engine Spec §12).
        CERTIFICATION_STRATEGY: (4) Certification strategy (IDD §7.1; Engine Spec §12).
        ESSENTIAL_RESOURCES: (5) Essential learning resources (IDD §7.1; Engine Spec §12).
        INTERVIEW_PREPARATION: (6) Interview preparation (IDD §7.1; Engine Spec §12).
        PROGRESS_TRACKING: (7) Progress tracking (IDD §7.1 "progress tracking").
        PERSONALISED_PRIORITIES: (8) Personalised priorities (IDD §7.1; Engine Spec §12
            "personalised focus").
    """

    PREPARATION_STRATEGY = "preparation_strategy"  # IDD §7.1 section 1; Engine Spec §12.
    WEEKLY_ROADMAP = "weekly_roadmap"  # IDD §7.1 section 2; Engine Spec §12.
    PORTFOLIO_PROJECT = "portfolio_project"  # IDD §7.1 section 3; Engine Spec §12.
    CERTIFICATION_STRATEGY = "certification_strategy"  # IDD §7.1 section 4; Engine Spec §12.
    ESSENTIAL_RESOURCES = "essential_resources"  # IDD §7.1 section 5; Engine Spec §12.
    INTERVIEW_PREPARATION = "interview_preparation"  # IDD §7.1 section 6; Engine Spec §12.
    PROGRESS_TRACKING = "progress_tracking"  # IDD §7.1 section 7.
    PERSONALISED_PRIORITIES = "personalised_priorities"  # IDD §7.1 section 8; Engine Spec §12.


class PlanAppendix(StrEnum):
    """The three appendices every plan document and export carries (IDD §7.1; Engine Spec §12).

    IDD §7.1 names them: "Appendix A is the book companion, B the self-contained AI tutor master
    prompt, C sources and assumptions". Engine Spec §12 repeats the same three for the export, so
    both projections share this vocabulary and neither can ship a document with an unnamed
    appendix.

    Attributes:
        BOOK_COMPANION: Appendix A, the book companion with verification state (IDD §7.1).
        MASTER_PROMPT: Appendix B, the copy-ready anonymised tutor prompt (IDD §7.1; Engine Spec
            §12).
        SOURCES_AND_ASSUMPTIONS: Appendix C, evidence, assumptions and provenance (IDD §7.1;
            Engine Spec §12).
    """

    BOOK_COMPANION = "book_companion"  # IDD §7.1 Appendix A.
    MASTER_PROMPT = "master_prompt"  # IDD §7.1 Appendix B; Engine Spec §12.
    SOURCES_AND_ASSUMPTIONS = "sources_and_assumptions"  # IDD §7.1 Appendix C; Engine Spec §12.


class ProposedObjective(StrictModel):
    """One objective a planner proposes, before the runtime mints its canonical identifier.

    The shape mirrors `LearningObjective` field for field except the identifier: a proposal names
    its objective by a `ProposalKey`, and the runtime binds an `objective:<slug>` value only after
    the target and the criteria pass review (Engine Spec §3.1; plan §17.2).

    Attributes:
        key: Call-scoped key this proposal uses, referenced by `ProposedActivity.objective_keys`.
        target_id: Canonical skill or concept the outcome is about (IDD §3.3 `TARGETS`). A proposal
            may name a target only from the reviewed catalogue; resolving that is I2.02's check.
        observable_action: What the learner demonstrably does, not what they read (IDD §3.2).
        depth: Approved depth of the outcome when the proposal states one (Engine Spec §3.1).
        essential: Whether the objective must be covered for the plan to be complete. An essential
            objective the scheduler cannot place is reported as uncovered with a reason (T12).
        criteria: Criteria that decide whether the objective was met, at least one (IDD §3.3
            `TARGETS` "Explicit criteria").
    """

    key: ProposalKey
    target_id: SkillId | ConceptId
    observable_action: ObservableAction
    depth: ObjectiveDepth | None = None
    essential: bool
    criteria: tuple[EvidenceCriterion, ...] = Field(min_length=1)


class RubricCriterion(StrictModel):
    """One visible criterion a submitted response is judged against (Engine Spec §3.1, IDD §7.3).

    IDD §7.3 makes the rubric visible before an attempt and I4.02 judges each criterion on its own,
    so a criterion is a small record with a stable identifier rather than a sentence in a prompt.
    IDD §5.1 adds the evidence rule this model enforces: "A criterion judgement must point to the
    actual response excerpt or artefact observation", so a criterion that states no observable
    evidence could never be judged.

    Attributes:
        id: Canonical `rubric:<slug>` criterion identifier, unique inside its rubric.
        statement: What the learner must show, in one paragraph, as the learner reads it.
        observable_evidence: The observable evidence that satisfies the criterion — what the
            assessor must be able to point at in the submitted work, not a restatement of intent.
        required: Whether the criterion must be met for a full pass (IDD §7.3 "A required criterion
            that is not met prevents a full pass").
        critical: Whether failing the criterion fails the whole assessment regardless of the rest.
            Engine Spec §3.1 lists "critical criteria" separately, and a critical criterion that is
            not required would state a failure rule that can never apply.
    """

    id: RubricCriterionId
    statement: PlainProse
    observable_evidence: PlainProse
    required: bool
    critical: bool

    @model_validator(mode="after")
    def _critical_criteria_are_required(self) -> Self:
        """Require every critical criterion to be a required one.

        Returns:
            The validated criterion unchanged.

        Raises:
            ValueError: If `critical` is true while `required` is false. A critical criterion is
                the subset I4.02 fails an assessment for, so it can only be a criterion the rubric
                already requires; otherwise the rubric states a failure rule about an optional
                criterion.
        """
        if self.critical and not self.required:
            raise ValueError(
                f"criterion {self.id} is critical but not required; Engine Spec §3.1 separates "
                "critical criteria from optional ones, and I4.02 fails an assessment only on a "
                "required criterion."
            )
        return self


def _require_unique_criterion_ids(criteria: Sequence[RubricCriterion]) -> None:
    """Refuse a rubric that judges two criteria under one identifier.

    Args:
        criteria: Criteria of one rubric, in display order.

    Raises:
        ValueError: If two criteria share an identifier. An evaluation returns exactly one result
            per criterion id (I4.02), so a repeated id would make "one result per criterion"
            ambiguous before the assessor ran.
    """
    identifiers = [criterion.id for criterion in criteria]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError(
            "a rubric states each criterion once; I4.02 validates exactly one result per criterion "
            "id, so a repeated id would leave the verdict for that criterion undefined."
        )


class Rubric(StrictModel):
    """The frozen rubric of one activity, keyed by the activity the runtime bound.

    Plan §7.1 makes the rubric a separate record keyed by `activity_id` rather than a field of
    `Activity`, because the rubric is frozen before the learner submits work and a later activity
    edit must not rewrite a collected judgement (IDD §7.2 "freeze each rubric before a learner
    submits work"; PRD §5 rule 1). A version travels beside the identifier (D-04), and an `Attempt`
    and an `Evaluation` both name the exact version they were judged against.

    Attributes:
        id: Canonical `rubric:<slug>` identifier of the rubric itself.
        activity_id: `activity:<uuid7>` activity this rubric judges. One rubric per activity is the
            invariant; `PlanGenerationResult` enforces it.
        version: Independent rubric version string. PRD §5 rule 1 makes it part of an attempt's
            immutable provenance, so a rubric change is a new version rather than an edit.
        criteria: Visible criteria, at least one, each with a unique identifier.
    """

    id: RubricId
    activity_id: ActivityId
    version: RubricVersion
    criteria: tuple[RubricCriterion, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _criteria_are_unique(self) -> Self:
        """Refuse a rubric that repeats a criterion identifier.

        Returns:
            The validated rubric unchanged.

        Raises:
            ValueError: If two criteria share an identifier.
        """
        _require_unique_criterion_ids(self.criteria)
        return self


class ProposedRubric(StrictModel):
    """The criteria a proposal attaches to one activity, before identifiers are bound.

    A proposal cannot name an `activity:<uuid7>` value, because the runtime mints it
    (Engine Spec §3.1), so the proposed rubric carries the rubric's own identity and its criteria.
    `bind` is the single step that turns it into the frozen `Rubric` record.

    Attributes:
        id: Canonical `rubric:<slug>` identifier the rubric will be stored under.
        version: Independent rubric version string the attempt and evaluation will name.
        criteria: Visible criteria, at least one, each with a unique identifier.
    """

    id: RubricId
    version: RubricVersion
    criteria: tuple[RubricCriterion, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _criteria_are_unique(self) -> Self:
        """Refuse a proposed rubric that repeats a criterion identifier.

        Returns:
            The validated rubric unchanged.

        Raises:
            ValueError: If two criteria share an identifier.
        """
        _require_unique_criterion_ids(self.criteria)
        return self

    def bind(self, activity_id: ActivityId) -> Rubric:
        """Return the frozen rubric for one bound activity.

        Args:
            activity_id: `activity:<uuid7>` identifier the runtime minted for the activity.

        Returns:
            The `Rubric` record carrying this proposal's identity, version and criteria.
        """
        return Rubric(
            id=self.id,
            activity_id=activity_id,
            version=self.version,
            criteria=self.criteria,
        )


class ProposedActivity(StrictModel):
    """One activity a planner proposes, with the rubric it will be judged against.

    Durations are positive integer minutes for the reason the schedule validator states: Engine Spec
    §5.2 requires minutes stored as integers "avoiding floating-point accumulation". The proposal
    refers to its objectives and prerequisites by `ProposalKey`, so nothing here has to guess a
    canonical identifier.

    Attributes:
        key: Call-scoped key this proposal uses; the runtime maps it to an `activity:<uuid7>` value.
        title: Human-readable title for the weekly roadmap.
        activity_type: Kind of work, an unenumerated documented string owned by I2-01.
        objective_keys: Objectives this activity advances, at least one, each declared by the
            proposal (Engine Spec §3.1).
        minutes: Estimated effort in exact integer minutes.
        deliverable: What the learner produces, so the activity is checkable.
        rationale: Why this activity is scheduled, including its priority reason.
        depends_on_keys: Activities that must finish before this one starts. Empty when the activity
            has no prerequisite.
        rubric: The criteria the activity's submission is judged against, or `None` for an activity
            that is not assessed. An `Attempt` requires a rubric version, so an unassessed activity
            simply never has one.
    """

    key: ProposalKey
    title: ActivityTitle
    activity_type: ActivityType
    objective_keys: tuple[ProposalKey, ...] = Field(min_length=1)
    minutes: ActivityMinutes
    deliverable: ActivityDeliverable
    rationale: ActivityRationale
    depends_on_keys: tuple[ProposalKey, ...] = ()
    rubric: ProposedRubric | None = None

    @model_validator(mode="after")
    def _keys_are_distinct_and_resolve(self) -> Self:
        """Refuse a proposal that repeats a key or depends on itself.

        Returns:
            The validated activity unchanged.

        Raises:
            ValueError: If `key` appears in `depends_on_keys`, or if an objective or prerequisite
                key is listed twice. A self-dependency cannot be scheduled and a repeated key
                would double-count one objective or one prerequisite.
        """
        if self.key in self.depends_on_keys:
            raise ValueError(
                f"activity {self.key} lists itself in depends_on_keys; IDD §7.2 requires a "
                "prerequisite to be scheduled earlier, and no schedule can place an activity "
                "before itself."
            )
        for label, keys in (
            ("objective_keys", self.objective_keys),
            ("depends_on_keys", self.depends_on_keys),
        ):
            if len(set(keys)) != len(keys):
                raise ValueError(
                    f"activity {self.key} lists a {label} entry twice; each objective and "
                    "prerequisite is named once, so a repeated key would count it twice."
                )
        return self


class PlanNarrative(StrictModel):
    """The planner's plain-text commentary for one named section (I2.05; IDD §7.1).

    Narratives are the only model prose in the plan document: the tables, checklists and diagrams
    are derived from records (Engine Spec §12 "Deterministic rendering from approved records", "No
    new factual claims"). A section without a narrative stays absent, and the projection marks that
    honestly instead of inventing text.

    Attributes:
        section: Which of the eight named sections this narrative belongs to.
        text: The narrative itself, one paragraph (I2.02 "narratives are plain text").
    """

    section: PlanSection
    text: PlainProse


class PlanProposal(StrictModel):
    """Everything one planner call proposes for a journey, before scheduling and review.

    Engine Spec §4.2 describes the planner's result as "proposed plan with schedule and uncovered
    objectives; validated", and I2.02 adds the checks that make it a proposal a learner may safely
    see: canonical targets, observable criteria, a deliverable, positive minutes, unique keys and
    resolvable prerequisites. The proposal itself is not a schedule — `validate_schedule` and the
    deterministic placement of I2.01 own that from a `PlanVersion`.

    Attributes:
        objectives: Objectives the proposal targets, at least one, each with a unique key.
        activities: Activities the proposal proposes, at least one, each with a unique key.
        narratives: Section commentary, at most one per section.
        assumptions: Stated assumptions the plan relies on, for example a synthetic capacity
            assumption the learner should see. Empty when the proposal assumes nothing unstated.
    """

    objectives: tuple[ProposedObjective, ...] = Field(min_length=1)
    activities: tuple[ProposedActivity, ...] = Field(min_length=1)
    narratives: tuple[PlanNarrative, ...] = ()
    assumptions: tuple[PlainProse, ...] = ()

    @model_validator(mode="after")
    def _keys_resolve_and_are_unique(self) -> Self:
        """Require a self-consistent key space, so every reference resolves.

        Returns:
            The validated proposal unchanged.

        Raises:
            ValueError: If an objective or activity key is repeated, if an activity targets an
                objective the proposal does not declare, or if a prerequisite names an activity the
                proposal does not declare. I2.02 rejects exactly these cases, and a proposal whose
                own references do not resolve cannot be scheduled or reviewed.
        """
        objective_keys = [objective.key for objective in self.objectives]
        if len(set(objective_keys)) != len(objective_keys):
            raise ValueError(
                "a proposal declares each objective key once; objective:<slug> identifiers are "
                "minted from these keys, so a repeated key would name one objective twice."
            )
        activity_keys = [activity.key for activity in self.activities]
        if len(set(activity_keys)) != len(activity_keys):
            raise ValueError(
                "a proposal declares each activity key once; activity:<uuid7> identifiers are "
                "minted from these keys, so a repeated key would name one activity twice."
            )
        known_objectives = set(objective_keys)
        known_activities = set(activity_keys)
        for activity in self.activities:
            unknown_objectives = set(activity.objective_keys) - known_objectives
            if unknown_objectives:
                raise ValueError(
                    f"activity {activity.key} targets objectives the proposal does not declare: "
                    f"{', '.join(sorted(unknown_objectives))}; I2.02 rejects an unresolved key "
                    "because nothing would mint its identifier."
                )
            unknown_prerequisites = set(activity.depends_on_keys) - known_activities
            if unknown_prerequisites:
                raise ValueError(
                    f"activity {activity.key} depends on activities the proposal does not "
                    f"declare: {', '.join(sorted(unknown_prerequisites))}; I2.02 rejects an "
                    "unresolved prerequisite because no schedule could satisfy it."
                )
        sections = [narrative.section for narrative in self.narratives]
        if len(set(sections)) != len(sections):
            raise ValueError(
                "a proposal states at most one narrative per section; two narratives for one "
                "section would make the rendered document ambiguous (I2.05)."
            )
        return self


class PlanSectionContent(StrictModel):
    """One rendered section of the plan document, with the planner's optional narrative.

    Attributes:
        section: Which of the eight named sections this content belongs to.
        markdown: The section body derived from records: tables, checklists, lists and Mermaid
            sources (IDD §7.1; Engine Spec §12).
        narrative: The validated plain-text narrative for this section, or `None` when the planner
            supplied none. I2.05 requires an absent narrative to be marked honestly rather than
            filled with invented text.
    """

    section: PlanSection
    markdown: DerivedMarkdown
    narrative: PlainProse | None = None


class PlanAppendixContent(StrictModel):
    """One rendered appendix of the plan document.

    Attributes:
        appendix: Which of the three named appendices this content is (IDD §7.1).
        markdown: The appendix body derived from records.
    """

    appendix: PlanAppendix
    markdown: DerivedMarkdown


def require_canonical_sections(sections: Sequence[PlanSectionContent]) -> None:
    """Require exactly the eight named sections, each once, in their frozen order.

    Args:
        sections: Rendered sections of one plan document or export.

    Raises:
        ValueError: If a section is missing, repeated or out of order. IDD §7.1 and Engine Spec §12
            both fix the eight sections and their order, so a document that reorders or drops one
            is not the curriculum the learner approved.
    """
    rendered = tuple(entry.section for entry in sections)
    if rendered != tuple(PlanSection):
        raise ValueError(
            "a plan document carries exactly the eight named sections in order; IDD §7.1 fixes "
            f"them and Engine Spec §12 repeats the order, but the document carried "
            f"{', '.join(section.value for section in rendered) or 'none'}."
        )


def require_canonical_appendices(appendices: Sequence[PlanAppendixContent]) -> None:
    """Require exactly the three named appendices, each once, in their frozen order.

    Args:
        appendices: Rendered appendices of one plan document or export.

    Raises:
        ValueError: If an appendix is missing, repeated or out of order. IDD §7.1 fixes Appendix A
            as the book companion, B as the tutor master prompt and C as sources and assumptions.
    """
    rendered = tuple(entry.appendix for entry in appendices)
    if rendered != tuple(PlanAppendix):
        raise ValueError(
            "a plan document carries exactly the three named appendices in order (A book "
            "companion, B master prompt, C sources and assumptions); IDD §7.1 names all three, "
            f"but the document carried "
            f"{', '.join(appendix.value for appendix in rendered) or 'none'}."
        )


def require_content_hash(markdown: str, published_hash: str) -> None:
    """Require a published content hash to be the digest of the Markdown it describes.

    Args:
        markdown: The document Markdown the hash was taken over.
        published_hash: The hash the document carries.

    Raises:
        ValueError: If the digest differs. A derived document identifies its own content by this
            value, so a hash taken over other bytes would let two different documents compare
            equal.
    """
    if content_hash_of(markdown) != published_hash:
        raise ValueError(
            "a plan document's content_hash is the SHA-256 of its Markdown; the published hash "
            "does not describe the document it is attached to, so the projection would not be "
            "reproducible (Engine Spec §12 'Deterministic rendering')."
        )


class PlanDocument(StrictModel):
    """The validated eight-section projection of one plan version (I2.05; plan §7.2).

    plan §7.2 stores this beside the frozen `PlanVersion` rather than extending it: "It is separate
    from `PlanVersion` so the frozen plan record is not extended". The web view and the export both
    read it, so both render the same text for the same version.

    Attributes:
        plan_id: `plan:<uuid7>` plan the document projects.
        plan_version: Exact plan version the document rendered, so a regenerated draft cannot be
            shown under a version the learner approved.
        markdown: The complete rendered document, including all eight sections and appendices.
        sections: The eight named sections, in order (IDD §7.1; Engine Spec §12).
        appendices: The three named appendices, in order (IDD §7.1).
        content_hash: SHA-256 of `markdown`, so a reader or cache can detect a changed document.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    markdown: DerivedMarkdown
    sections: tuple[PlanSectionContent, ...] = Field(min_length=1)
    appendices: tuple[PlanAppendixContent, ...] = Field(min_length=1)
    content_hash: ContentHash

    @model_validator(mode="after")
    def _document_is_canonical(self) -> Self:
        """Require the eight sections, the three appendices and a truthful content hash.

        Returns:
            The validated document unchanged.

        Raises:
            ValueError: If a section or appendix is missing, repeated or out of order, or if
                `content_hash` is not the digest of `markdown`.
        """
        require_canonical_sections(self.sections)
        require_canonical_appendices(self.appendices)
        require_content_hash(self.markdown, self.content_hash)
        return self


class PlanGenerationResult(StrictModel):
    """The typed result of one plan generation run (Engine Spec §4.2; plan §7.1).

    It ties together the four artefacts a generation produces or freezes: the scheduled plan
    version, the proposal it came from, the rubrics that will judge its activities, and the
    document a learner reviews. The schedule verdict travels beside them, because T12 makes honest
    infeasibility a legitimate outcome rather than an error (Engine Spec §5.2).

    Attributes:
        plan: The draft plan version the deterministic scheduler produced.
        proposal: The validated proposal the plan was scheduled from, retained so a reviewer can
            see what the model asserted.
        rubrics: The frozen rubric per assessed activity, at most one per activity.
        document: The eight-section projection of `plan` at `plan.version`.
        schedule: The capacity, dependency and coverage verdict for `plan`.
        warnings: Non-fatal warnings in emission order, for example an uncovered facet of the plan.
    """

    plan: PlanVersion
    proposal: PlanProposal
    rubrics: tuple[Rubric, ...] = ()
    document: PlanDocument
    schedule: ScheduleValidation
    warnings: tuple[Warning, ...] = ()

    @model_validator(mode="after")
    def _artefacts_describe_the_same_plan(self) -> Self:
        """Require the document, rubrics and schedule to describe this plan version only.

        Returns:
            The validated result unchanged.

        Raises:
            ValueError: If the document projects another plan or version, if a rubric judges an
                activity the plan does not schedule, or if two rubrics judge the same activity.
        """
        if self.document.plan_id != self.plan.id or self.document.plan_version != self.plan.version:
            raise ValueError(
                "a generation result's document must project the plan version it returned; "
                f"the document describes {self.document.plan_id} version "
                f"{self.document.plan_version} but the result carries version "
                f"{self.plan.version} (Engine Spec §5.2 step 9)."
            )
        scheduled = {activity.id for week in self.plan.weeks for activity in week.activities}
        booked = [rubric.activity_id for rubric in self.rubrics]
        if len(set(booked)) != len(booked):
            raise ValueError(
                "a generation result freezes one rubric per activity; plan §7.1 keys a rubric by "
                "its activity, so two rubrics for one activity would leave its judgement ambiguous."
            )
        unknown = set(booked) - scheduled
        if unknown:
            raise ValueError(
                "a generation result's rubrics must judge activities the plan schedules; "
                f"{', '.join(sorted(unknown))} is not in the plan."
            )
        return self
