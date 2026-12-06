"""The versioned goal record and its typed, basis-labelled targets (ADR-014 §1–§2; D-27).

The product enters through a goal, not through an advertisement: a learner states that they want a
role, a project or a new stack, and the goal carries the skills that goal requires. `Goal` is that
record and `GoalTarget` is one of its targets, and both are journey data — the journey comes from
`Scope`, never from the payload (plan §5; ADR-004). No model here may claim to belong to another
journey or owner.

Three rules shape the module.

**A target is goal data, not a new edge (D-27).** A target is stored on the versioned goal with a
`TargetBasis`, not written into the reviewed relation graph, and only `job_requirement` is ever
shown as an employer requirement. A `role_template`, `project_template`, `stack_template` or
`learner_added` target is labelled inferred, exactly as `RequirementBasis.INFERRED` labels a
requirement the posting does not state (PRD US-05). Storing a template target as a `Requirement`
would fabricate employer provenance and corrupt the readiness denominator, which is why this module
never constructs one (ADR-014 alternatives).

**Removing a target keeps the requirement (ADR-014 §4).** `edit_goal_targets` writes a new goal
version with the target removed; it does not delete the employer requirement the target pointed at,
and the gap and readiness views then report that requirement as uncovered by the learner's choice.
That action belongs to the engine, but the contract makes it representable: a later goal version may
name no target for a requirement an earlier version carried.

**A pinned graph version, and template provenance only where a template exists.** `graph_version`
names the reviewed graph document the targets were resolved against, so a later graph review cannot
silently change what an existing goal meant. A project or new-stack goal names the reviewed template
it was built from (`template_slug` plus `template_version`), and a role goal names none; a role goal
may carry a `job_snapshot_ref` instead, but neither is mandatory before an analysis has run, because
a learner may state a goal before uploading anything.

The model validator enforces exactly those conditionals and nothing more: it does not decide which
bases a goal type may use, because a `role` goal may mix `job_requirement` and `role_template`
targets, and a learner may add a skill to any goal.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import StringConstraints, model_validator

from .base import StrictModel
from .envelope import RecordVersion
from .ids import CANONICAL_SLUG_PATTERN, RequirementId, SkillId
from .planning import ObjectiveDepth
from .requirements import RequirementPriority

#: Maximum length of a goal's short title, as shown in the rail and the goal header (PRD US-24).
GOAL_TITLE_MAX_LENGTH: Final[int] = 200

#: Maximum length of the outcome statement a goal is measured against.
GOAL_OUTCOME_MAX_LENGTH: Final[int] = 1000

#: Maximum length of the learner's own wording for one target's next action.
LEARNER_ACTION_MAX_LENGTH: Final[int] = 300

#: Short title of one goal: bounded, so a pasted message cannot become the rail's heading.
GoalTitle = Annotated[
    str,
    StringConstraints(min_length=1, max_length=GOAL_TITLE_MAX_LENGTH, strip_whitespace=True),
]

#: What reaching the goal looks like, in the learner's or the template's words.
GoalOutcome = Annotated[
    str,
    StringConstraints(min_length=1, max_length=GOAL_OUTCOME_MAX_LENGTH, strip_whitespace=True),
]

#: The action a learner takes to demonstrate one target, when the template or the learner states it.
LearnerAction = Annotated[
    str,
    StringConstraints(min_length=1, max_length=LEARNER_ACTION_MAX_LENGTH, strip_whitespace=True),
]

#: Version of the reviewed graph document a goal's targets were resolved against (plan §7.4).
#:
#: A documented non-empty string rather than an integer, because plan §7.4 pins a *document* version
#: of a committed JSON file and the graph header already carries its own number; keeping it a string
#: lets the goal pin `knowledge_graph.v1.json`'s recorded version without restating the runtime's
#: typing. It is not a D-04 identifier and never addresses a record.
GraphVersion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Slug of a reviewed goal template, for example `backend-engineer`.
#:
#: The same grammar a canonical identifier's body uses, so a template slug is lowercase words joined
#: by single hyphens and cannot smuggle in a path fragment or a second line.
TemplateSlug = Annotated[
    str, StringConstraints(pattern=CANONICAL_SLUG_PATTERN, max_length=64, strip_whitespace=True)
]


class GoalType(StrEnum):
    """The closed kind of goal a learner may state (ADR-014 §1; PRD US-24).

    The three members are ADR-014 §1's list and plan §7.1's table. The type decides provenance, not
    difficulty: a `role` goal may reference an employer advert, a `project` or `new_stack` goal is
    built from a reviewed template and has no employer at all. Nothing here ranks the three, and no
    member implies that one produces a readiness report — that stays a requirement-based question.

    Attributes:
        ROLE: Preparing for a named role; may reference a job snapshot and its requirements.
        PROJECT: Preparing to build a specific project, described by a reviewed project template.
        NEW_STACK: Preparing to work with a technology stack, described by a reviewed stack
            template.
    """

    ROLE = "role"  # ADR-014 §1; PRD US-24.
    PROJECT = "project"  # ADR-014 §1; PRD US-24.
    NEW_STACK = "new_stack"  # ADR-014 §1; PRD US-24.


class TargetBasis(StrEnum):
    """Where one goal target came from, and therefore what may be claimed about it (D-27).

    The five members are ADR-014 §2's list and plan §7.1's table. Only `JOB_REQUIREMENT` is an
    employer requirement with an exact posting passage behind it; every other member is inferred or
    learner-supplied and must be presented that way, exactly as `RequirementBasis.INFERRED` is.

    Attributes:
        JOB_REQUIREMENT: Derived from an employer requirement of the journey's job snapshot, with
            that requirement's record version pinned. It is the only basis that may be shown as an
            employer requirement.
        ROLE_TEMPLATE: Taken from the reviewed role template the goal names; inferred, not
            employer-stated.
        PROJECT_TEMPLATE: Taken from the reviewed project template the goal names; inferred.
        STACK_TEMPLATE: Taken from the reviewed stack template the goal names; inferred.
        LEARNER_ADDED: Added by the learner from the reviewed catalogue (ADR-014 §4); neither
            employer-stated nor template-derived.
    """

    JOB_REQUIREMENT = "job_requirement"  # ADR-014 §2; D-27.
    ROLE_TEMPLATE = "role_template"  # ADR-014 §2.
    PROJECT_TEMPLATE = "project_template"  # ADR-014 §2.
    STACK_TEMPLATE = "stack_template"  # ADR-014 §2.
    LEARNER_ADDED = "learner_added"  # ADR-014 §4.


class GoalTarget(StrictModel):
    """One skill a goal requires, with the provenance of that requirement (D-27).

    Attributes:
        skill_id: Canonical skill the goal requires. It must exist in the reviewed catalogue: a
            target never mints canonical knowledge (ADR-014 §9).
        basis: Where the target came from (see `TargetBasis`); only `JOB_REQUIREMENT` is an
            employer requirement.
        priority: Essential, desirable or uncertain, reusing the requirement vocabulary so a goal
            target and a requirement are counted the same way (PRD US-02).
        depth: The depth of knowledge the target asks for, reusing the objective vocabulary so a
            path step and an objective mean the same thing by it.
        learner_action: What the learner does to demonstrate the target, when the template or the
            learner states it.
        source_ref: `requirement:<uuid7>` identifier of the employer requirement behind the target;
            present exactly for a `JOB_REQUIREMENT` target and refused for every other basis.
        source_version: Record version of that requirement, pinned so a later review of the posting
            cannot silently change what the goal required; present exactly with `source_ref`.
    """

    skill_id: SkillId
    basis: TargetBasis
    priority: RequirementPriority
    depth: ObjectiveDepth
    learner_action: LearnerAction | None = None
    source_ref: RequirementId | None = None
    source_version: RecordVersion | None = None

    @model_validator(mode="after")
    def _source_is_stated_exactly_for_a_job_requirement(self) -> Self:
        """Require the requirement reference exactly when the target claims an employer basis.

        Returns:
            The validated target unchanged.

        Raises:
            ValueError: If a `JOB_REQUIREMENT` target names no requirement or no version, or if a
                target of any other basis names one. D-27 makes only `job_requirement` an employer
                requirement, so a template or learner target carrying a requirement reference would
                claim employer provenance it does not have, and a job-requirement target without one
                would claim a requirement nobody can trace.
        """
        is_employer = self.basis is TargetBasis.JOB_REQUIREMENT
        if is_employer:
            # Both halves are required together: an identifier without its pinned version would let
            # a later review of the posting change what this target meant.
            if self.source_ref is None or self.source_version is None:
                raise ValueError(
                    f"target {self.skill_id} has the job_requirement basis, so it names the "
                    "requirement identifier and record version it came from; only a "
                    "job_requirement "
                    "target is an employer requirement, and an untraceable one may not be shown as "
                    "stated (D-27; ADR-014 §2)."
                )
            return self
        if self.source_ref is not None or self.source_version is not None:
            raise ValueError(
                f"target {self.skill_id} has the {self.basis.value} basis, so it names no "
                "requirement; D-27 makes only job_requirement an employer requirement, and a "
                "template or learner target carrying a requirement reference would fabricate "
                "employer provenance (ADR-014 §2)."
            )
        return self


class Goal(StrictModel):
    """One immutable version of the journey's goal, with its labelled targets (ADR-014 §1–§2).

    The journey is the authenticated `Scope` of the invocation, never a field of this payload, and
    the record is versioned rather than edited: a changed goal is a new version, and a plan, path or
    gap derived from version 2 keeps reading version 2 (ADR-004; plan §7.1).

    Attributes:
        type: Closed goal kind (see `GoalType`).
        title: Short title shown in the rail and the goal header.
        outcome: What reaching the goal looks like; the statement a path is aimed at.
        job_snapshot_ref: Identifier of the journey's saved job-text snapshot for a `role` goal. It
            is `JobSnapshot.snapshot_id`, the `source:<uuid7>` value the posting already has, so no
            second grammar is invented. Role goals only, and optional until an analysis has run.
        template_slug: Slug of the reviewed goal template a `project` or `new_stack` goal was built
            from; present exactly for those types.
        template_version: Document version of that template, pinned so a later template revision
            cannot silently change what the goal required; present exactly with `template_slug`.
        graph_version: Version of the reviewed graph document the targets were resolved against.
        version: Monotonic version of this goal for its journey, assigned by the commit that stored
            it. A stale expected version is what `STALE_VERSION` (D-06) exists for at commit time.
        targets: The goal's targets, each skill once (D-27). A target may be removed by a later
            version without deleting the requirement behind it.
    """

    type: GoalType
    title: GoalTitle
    outcome: GoalOutcome
    job_snapshot_ref: str | None = None
    template_slug: TemplateSlug | None = None
    template_version: RecordVersion | None = None
    graph_version: GraphVersion
    version: RecordVersion
    targets: tuple[GoalTarget, ...] = ()

    @model_validator(mode="after")
    def _template_and_snapshot_match_the_goal_type(self) -> Self:
        """Require the provenance fields the goal's type allows, and refuse the others.

        The checks run in a fixed order, so the first failure names the field a caller most likely
        got wrong: the template pair, then the role-only snapshot reference, then the target set.

        Returns:
            The validated goal unchanged.

        Raises:
            ValueError: If a `project` or `new_stack` goal does not name both template fields, if a
                `role` goal names either of them, if a non-role goal names a job snapshot, or if a
                skill is targeted twice. A goal that names the wrong provenance cannot be labelled
                honestly in the UI, and a twice-targeted skill would make the goal's own answer to
                "does this goal need this skill" ambiguous.
        """
        if self.type is GoalType.ROLE:
            # A role goal is built from an advert or from the learner's own statement, never from a
            # project or stack template: a template slug here would label those targets wrongly.
            if self.template_slug is not None or self.template_version is not None:
                raise ValueError(
                    f"goal version {self.version} is a role goal, so it names no goal template; a "
                    "project or new_stack goal is the one built from a reviewed template "
                    "(ADR-014 §1)."
                )
        else:
            # A template-derived goal must pin both halves: the slug alone cannot be re-read, and
            # the version alone names no template.
            if self.template_slug is None or self.template_version is None:
                raise ValueError(
                    f"goal version {self.version} is a {self.type.value} goal, so it names the "
                    "reviewed template slug and document version it was built from; a goal built "
                    "from a template that pins neither cannot be re-derived (ADR-014 §1)."
                )
            if self.job_snapshot_ref is not None:
                raise ValueError(
                    f"goal version {self.version} is a {self.type.value} goal, so it names no job "
                    "snapshot; only a role goal targets an employer advert, and a snapshot here "
                    "would suggest an employer basis this goal does not have (ADR-014 §1)."
                )
        skill_ids = [target.skill_id for target in self.targets]
        if len(set(skill_ids)) != len(skill_ids):
            raise ValueError(
                "a goal targets each skill once: D-27 stores the target on the goal, so two "
                "targets "
                "for one skill would leave the depth, priority and basis this goal asks of it "
                "undefined."
            )
        return self
