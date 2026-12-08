"""The deterministic, versioned learning path, its progress fold and its change preview (D-28–D-29).

ADR-014 §5 makes the path a deterministic topological order over the reviewed `HAS_PREREQUISITE`
edges: no model participates in the ordering, no graph database is required, and rebuilding at the
same pinned versions produces an identical path. `SkillPathVersion` is that path and `PathStep` is
one step in it. Both are derived projections, so neither carries an owner: they are keyed by the
goal version, the graph version, the profile version and the policy version they came from.

Four rules are the contract.

**The step key is `f"{skill_id}:{kind}"` and unique inside a path.** A step is addressed by the
skill it teaches and the kind of work it asks for, so a skill may have a `learn` step and later an
`assess` step while any single key appears once. Progress, plan links and previews all address
steps by that key rather than by list position, so a reorder never re-labels a step whose state
was already recorded.

**A plan has not run yet, so the plan-dependent fields are empty.** `objective_ids`, `activity_id`
and `minutes` are optional because the path exists before a plan does (plan §7.1). A step is a
learning intention; `minutes` is a rough budget hint, and the authoritative integer minutes stay on
the plan's activities (Engine Spec §5.2). This module therefore never computes a schedule.

**Step state is not skill state (D-29).** `StepProgress.state` records what happened to one step of
one path; it never promotes or demotes the skill, and `SkillProjection` is unchanged by it (ADR-014
§7). `done` is defined per step kind: an activity completion for `learn`/`practise`, an accepted
evaluation for `assess`, a targeted diagnostic or an unassisted assessment for `validate`, or an
explicit unvalidated skip. The state vocabulary carries no mastery member for exactly this reason.

**One diff vocabulary, one diagnostic (D-40).** `PathChangePreview` reports additions, removals,
reorderings and an optional minutes delta — the same four words the P.04 `PlanRevisionDiff` review
uses — plus the evidence and rubrics a change would touch. It is not a second diff shape and not a
second review component, and it is read-only: nothing is written until the learner approves it
(ADR-014 §8).

Nothing here reads a clock, selects an identifier, traverses the graph or performs I/O. The caller
computes the topological order and the progress fold and passes the results in.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from .assessment import EventWatermark
from .base import ContentHash, PolicyVersion, StrictModel, content_hash_of
from .envelope import RecordVersion
from .ids import ActivityId, EvidenceId, ObjectiveId, RubricId, SkillId

#: One-based rough minute budget of one path step, when a caller states one.
#:
#: A hint, not a schedule: the authoritative integer minutes live on the plan's activities, and no
#: code path here sums them into weeks.
PathStepMinutes = Annotated[int, Field(ge=1, strict=True)]

#: Maximum length of a stated reason for a step state or a progress check.
REASON_MAX_LENGTH: Final[int] = 500

#: Why one step is in a state, or why a progress check names the next step it does.
StepReason = Annotated[
    str,
    StringConstraints(min_length=1, max_length=REASON_MAX_LENGTH, strip_whitespace=True),
]

#: The learner's note on a requested path change, bounded like every other learner-written text.
ChangeNote = Annotated[
    str,
    StringConstraints(min_length=1, max_length=REASON_MAX_LENGTH, strip_whitespace=True),
]

#: Minutes a learner has available for this change, if they state a different figure.
AvailabilityMinutes = Annotated[int, Field(ge=0, strict=True)]


def step_key_for(skill_id: str, kind: StepKind) -> str:
    """Return the canonical step key for one skill and one step kind.

    Args:
        skill_id: Canonical `skill:<slug>` identifier the step teaches.
        kind: Kind of work the step asks for.

    Returns:
        The key `f"{skill_id}:{kind}"`, which is the only spelling a step key may take. The runtime
        builds keys through this helper rather than by hand, so a path and its progress fold cannot
        disagree about how a step is addressed.
    """
    return f"{skill_id}:{kind.value}"


def path_content_hash(steps: Sequence[PathStep]) -> str:
    """Return the canonical content hash of one path's ordered steps.

    Args:
        steps: The path's steps in their deterministic order.

    Returns:
        Lowercase SHA-256 over each step's canonical JSON, in path order. The document is serialised
        with sorted keys and no insignificant whitespace, so two derivations at the same goal,
        graph, profile and policy versions produce the same digest on any platform and a reorder is
        visible as a different hash (plan §7.1; D-28).
    """
    canonical = json.dumps(
        [step.model_dump(mode="json") for step in steps],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )
    return content_hash_of(canonical)


class StepKind(StrEnum):
    """The closed kinds of work one path step asks for (ADR-014 §5; plan §7.1).

    The four members are ADR-014 §5's list: `learn`, `practise`, `assess` and `validate`. Each names
    the kind of work, never a difficulty, an order or a duration — the topological order over the
    prerequisite graph decides sequence, and the plan decides minutes.

    Attributes:
        LEARN: Study the skill for the first time.
        PRACTISE: Apply the skill in an exercise or a project.
        ASSESS: Demonstrate the skill against a rubric, so an accepted evaluation can record
            evidence.
        VALIDATE: Confirm a self-reported skill, because a self-report is never evidence. A
            self-reported skill gets this step rather than a silent skip (ADR-014 §5).
    """

    LEARN = "learn"  # ADR-014 §5; plan §7.1.
    PRACTISE = "practise"  # ADR-014 §5; plan §7.1.
    ASSESS = "assess"  # ADR-014 §5; plan §7.1.
    VALIDATE = "validate"  # ADR-014 §5; plan §7.1.


class StepState(StrEnum):
    """The closed state of one path step, which is never the state of its skill (D-29).

    The five members are ADR-014 §7's list. What "done" means depends on the step's kind — an
    activity completion for `learn`/`practise`, an accepted evaluation for `assess`, a targeted
    diagnostic or an unassisted assessment for `validate` — and no member here promotes a skill.

    Attributes:
        NOT_STARTED: The learner has not opened the step.
        IN_PROGRESS: Work on the step has begun and is not finished.
        DONE: The step's own definition of done is met, per the step kind (D-29).
        SKIPPED: The learner chose to skip the step; it is recorded as an explicit, unvalidated
            skip rather than a silent omission (ADR-014 §7).
        BLOCKED: Something prevents work on the step, for example a missing prerequisite.
    """

    NOT_STARTED = "not_started"  # ADR-014 §7; plan §7.1.
    IN_PROGRESS = "in_progress"  # ADR-014 §7; plan §7.1.
    DONE = "done"  # ADR-014 §7; D-29.
    SKIPPED = "skipped"  # ADR-014 §7.
    BLOCKED = "blocked"  # ADR-014 §7.


class PathStep(StrictModel):
    """One step of a learning path: one skill, one kind of work, and its prerequisites.

    Attributes:
        step_key: Stable key of this step inside the path, `f"{skill_id}:{kind}"` (see
            `step_key_for`). Progress and plan links address the step by this value rather than by
            position, so a reorder never re-labels a step whose state is already recorded.
        skill_id: Canonical skill the step teaches.
        kind: Kind of work the step asks for (see `StepKind`).
        prerequisite_step_keys: Keys of the steps that come before this one in the path, each once.
            They are step keys and not skill identifiers, because one skill may need a `learn` step
            finished before its `assess` step may start.
        objective_ids: Learning objectives the plan covers for this step, each once. Empty until an
            approved plan exists (plan §7.1).
        activity_id: `activity:<uuid7>` identifier of the plan activity that schedules this step, or
            `None` until an approved plan exists.
        minutes: Rough minute budget of the step, or `None` until an approved plan exists. It is a
            hint, never the authoritative schedule (Engine Spec §5.2).
    """

    step_key: str
    skill_id: SkillId
    kind: StepKind
    prerequisite_step_keys: tuple[str, ...] = ()
    objective_ids: tuple[ObjectiveId, ...] = ()
    activity_id: ActivityId | None = None
    minutes: PathStepMinutes | None = None

    @model_validator(mode="after")
    def _key_names_its_own_skill_and_kind(self) -> Self:
        """Require the key to be exactly this step's skill and kind.

        Returns:
            The validated step unchanged.

        Raises:
            ValueError: If the key is not `f"{skill_id}:{kind}"`. Progress is recorded against the
                key, so a key naming another skill or another kind would file one step's state under
                a step that never existed.
        """
        expected = step_key_for(self.skill_id, self.kind)
        if self.step_key != expected:
            raise ValueError(
                f"step key {self.step_key!r} does not name its own skill and kind; a step is keyed "
                f"{expected!r} so progress, plan links and previews address the same step "
                "(ADR-014 §5)."
            )
        return self


class SkillPathVersion(StrictModel):
    """One immutable version of a derived learning path (ADR-014 §5; D-28).

    The path is derived, not authored: rebuilding at the same goal, graph, profile and policy
    versions must produce identical steps and an identical `content_hash`. It carries no owner and
    no journey identifier, because it is read through the version pin instead (plan §7.2).

    Attributes:
        version: Monotonic version of this path, assigned by the commit that stored it. A stale
            expected version is what `STALE_VERSION` (D-06) exists for at commit time.
        goal_version: Goal version the path was derived for, pinned so a later goal does not
            silently re-aim an existing path.
        graph_version: Reviewed graph document version the topological order was read from.
        profile_version: Skill profile version whose self-reports shaped the steps, pinned so the
            `validate` steps the path added stay explainable.
        policy_version: Path policy version the derivation followed (for example
            `path-policy/v1`), kept independent of the wire contract version (plan §5).
        steps: The ordered steps of the path, each skill-and-kind pair once, in the deterministic
            topological order the graph produces.
        content_hash: SHA-256 over the canonical steps, so two derivations at the same pinned
            versions compare equal without re-reading the graph; `path_content_hash` is the one
            function that produces it and the validator refuses a hash of anything else.
    """

    version: RecordVersion
    goal_version: RecordVersion
    graph_version: str
    profile_version: RecordVersion
    policy_version: PolicyVersion
    steps: tuple[PathStep, ...] = ()
    content_hash: ContentHash

    @model_validator(mode="after")
    def _steps_are_unique_and_prerequisites_resolve(self) -> Self:
        """Require one step per key, resolvable prerequisites and a truthful content hash.

        Returns:
            The validated path unchanged.

        Raises:
            ValueError: If a key appears twice, if a prerequisite names a key the path does not
                carry, if a prerequisite appears at or after the step that needs it, or if
                `content_hash` is not the digest of the path's own steps. A path is a topological
                order, so a forward or self reference would make it unsatisfiable and a step would
                sit `blocked` forever (ADR-014 §5; D-28); a hash taken over other bytes would let
                two different paths compare equal (plan §7.1).
        """
        keys = [step.step_key for step in self.steps]
        if len(set(keys)) != len(keys):
            raise ValueError(
                "a path carries each step key once: a repeated key would give one step two "
                "positions, and progress recorded against it would be ambiguous (ADR-014 §5)."
            )
        position = {key: index for index, key in enumerate(keys)}
        for index, step in enumerate(self.steps):
            if len(set(step.prerequisite_step_keys)) != len(step.prerequisite_step_keys):
                raise ValueError(
                    f"step {step.step_key} lists one prerequisite twice; a duplicate records the "
                    "same dependency twice and reads as two (ADR-014 §5)."
                )
            for prerequisite in step.prerequisite_step_keys:
                if prerequisite not in position:
                    raise ValueError(
                        f"step {step.step_key} depends on {prerequisite!r}, which this path does "
                        "not carry; a path that references a step it does not publish is not "
                        "walkable (ADR-014 §5)."
                    )
                if position[prerequisite] >= index:
                    raise ValueError(
                        f"step {step.step_key} depends on {prerequisite!r}, which does not come "
                        "before it; the path is a topological order, so a forward or self "
                        "reference could never be satisfied (D-28)."
                    )
        if path_content_hash(self.steps) != self.content_hash:
            raise ValueError(
                "a path's content_hash is the SHA-256 of its canonical steps; the published hash "
                "does not describe the steps it is attached to, so a rebuild at the same pinned "
                "versions could not be compared with this path (plan §7.1; D-28)."
            )
        return self


class StepProgress(StrictModel):
    """The recorded state of one step, as one progress check reports it (ADR-014 §7).

    Attributes:
        step_key: Key of the step this state belongs to, exactly as the path spells it.
        state: Closed step state (see `StepState`); it never promotes the skill (D-29).
        reason: Why the step is in this state, for example the activity that completed it or what
            blocks it. Required for `blocked` and `skipped`, where the learner needs the
            explanation.
    """

    step_key: str
    state: StepState
    reason: StepReason | None = None

    @model_validator(mode="after")
    def _a_blocked_or_skipped_step_states_why(self) -> Self:
        """Require a reason where the state alone would leave the learner without an explanation.

        Returns:
            The validated progress entry unchanged.

        Raises:
            ValueError: If a `blocked` or `skipped` step carries no reason. A blocked step nobody
                can explain and a skipped step nobody justified are exactly the silent states
                ADR-014 §7 refuses; `done` and `in_progress` need none because the step's own
                records explain them.
        """
        if self.state in (StepState.BLOCKED, StepState.SKIPPED) and self.reason is None:
            raise ValueError(
                f"step {self.step_key} is {self.state.value}, so it states a reason; a blocked or "
                "skipped step without one is an unexplained state the learner cannot act on "
                "(ADR-014 §7)."
            )
        return self


class ProgressCheck(StrictModel):
    """The read-only progress fold over one path version (ADR-014 §7; plan §7.3).

    Attributes:
        path_version: Path version whose steps this fold describes, pinned so a later path cannot
            relabel a state that was recorded against the earlier one.
        goal_version: Goal version the path was derived for, kept beside the path version so a
            reader can see the fold describes the goal it was aimed at.
        watermark: Event watermark the fold was rebuilt to (Engine Spec §3.1; ADR-014 §5). A
            progress view is derived data, so it always names the watermark it reflects.
        steps: One entry per step key of the path, each once.
        next_step: Key of the step the learner should open next, or `None` when the path has no
            actionable step left.
        reason: Why `next_step` is the one named, or why no step is named.
    """

    path_version: RecordVersion
    goal_version: RecordVersion
    watermark: EventWatermark
    steps: tuple[StepProgress, ...] = ()
    next_step: str | None = None
    reason: StepReason | None = None

    @model_validator(mode="after")
    def _steps_are_unique_and_next_step_is_one_of_them(self) -> Self:
        """Require one entry per step key, and a named next step the fold actually reports.

        Returns:
            The validated progress check unchanged.

        Raises:
            ValueError: If one step key is reported twice, or if `next_step` names a key the fold
                does not carry. A fold that repeats a step reports two states for one step, and a
                next step outside the fold points the learner at a step this path does not have.
        """
        keys = [entry.step_key for entry in self.steps]
        if len(set(keys)) != len(keys):
            raise ValueError(
                "a progress check reports each step key once: two entries for one step would state "
                "two states for it, and neither would be authoritative (ADR-014 §7)."
            )
        if self.next_step is not None and self.next_step not in set(keys):
            raise ValueError(
                f"progress check names {self.next_step!r} as the next step, but this fold reports "
                "no such step; the next step is one of the steps the path carries (ADR-014 §7)."
            )
        return self


class PathChangeRequest(StrictModel):
    """A learner's requested path change, stated against the versions they reviewed.

    A change is proposed before it is written: the request names the versions the learner read, and
    the runtime either produces a `PathChangePreview` or refuses the request as stale. Nothing here
    mutates a path (ADR-014 §8).

    Attributes:
        expected_path_version: Path version the learner is looking at; a mismatch is `STALE_VERSION`
            at preview time, before any write.
        goal_version: Goal version the change is aimed at, so a preview cannot be applied to a goal
            the learner has since replaced.
        profile_version: Skill profile version the change was reasoned from.
        availability_minutes: Minutes per week the learner now has, when the change is about time.
            `None` means the change leaves availability alone.
        note: The learner's own word on why they want the change, bounded.
    """

    expected_path_version: RecordVersion
    goal_version: RecordVersion
    profile_version: RecordVersion
    availability_minutes: AvailabilityMinutes | None = None
    note: ChangeNote | None = None


class PathChangePreview(StrictModel):
    """The read-only difference a requested path change would make (D-40; ADR-014 §8).

    It reports the same four things the P.04 plan revision review reports — what would be added,
    removed and reordered, and the minute delta — and adds the evidence and rubrics the change would
    touch, so a learner can see which recorded work it affects. It is one vocabulary, not a second
    diff shape, and it writes nothing: the path, plan and evidence stay addressable until the
    learner approves the change.

    Attributes:
        expected_path_version: Path version the preview was computed against, copied from the
            request, so the approval can refuse a preview computed from another path.
        added: Step keys the change would add, each once.
        removed: Step keys the change would remove, each once.
        reordered: Step keys whose position changes while they stay in the path, each once.
        minutes_delta: Net change in the path's rough minute budget, or `None` when the change does
            not alter it. A negative value removes minutes; the sign is the delta the learner
            reviews.
        affected_evidence_ids: Evidence records the change puts out of the path's scope, each once.
            Nothing is deleted: the evidence stays addressable and the change states that it no
            longer supports a step of this path (ADR-014 §8).
        affected_rubric_ids: Rubrics whose activity the change would re-place, each once.
    """

    expected_path_version: RecordVersion
    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    reordered: tuple[str, ...] = ()
    minutes_delta: int | None = None
    affected_evidence_ids: tuple[EvidenceId, ...] = ()
    affected_rubric_ids: tuple[RubricId, ...] = ()

    @model_validator(mode="after")
    def _each_step_is_reported_under_one_change(self) -> Self:
        """Require each step key to appear under at most one kind of change, and each link once.

        Returns:
            The validated preview unchanged.

        Raises:
            ValueError: If a step is both added and removed or reordered, if a step key is repeated
                inside one group, or if the same evidence or rubric is listed twice. A step cannot
                be added and removed by one change, and a repeated link would read as two pieces of
                affected work (D-40).
        """
        groups: tuple[tuple[str, Sequence[str]], ...] = (
            ("added", self.added),
            ("removed", self.removed),
            ("reordered", self.reordered),
        )
        seen: dict[str, str] = {}
        for label, keys in groups:
            if len(set(keys)) != len(keys):
                raise ValueError(
                    f"a path change preview lists each {label} step once; a repeated key would "
                    "state the same change twice (D-40)."
                )
            for key in keys:
                other = seen.get(key)
                if other is not None:
                    raise ValueError(
                        f"step {key!r} is reported as both {other} and {label}; one change puts a "
                        "step in one place, so it is described by exactly one of added, removed "
                        "and reordered (D-40)."
                    )
                seen[key] = label
        # The two link groups are checked separately: a rubric and an evidence record may
        # legitimately be affected together, but neither may be listed twice.
        for label, identifiers in (
            ("evidence", self.affected_evidence_ids),
            ("rubric", self.affected_rubric_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"a path change preview lists each affected {label} once; a repeated link "
                    "would read as two pieces of affected work (D-40)."
                )
        return self
