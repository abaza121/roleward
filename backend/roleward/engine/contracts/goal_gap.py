"""The derived goal gap: what a goal needs, and how far accepted evidence covers it (ADR-014 §4).

ADR-014 §4 defines the gap as goal targets plus their `HAS_PREREQUISITE` closure, minus accepted
evidence **at the target's stated depth and scope**. `GoalGap` is that projection and `GoalGapItem`
is one skill in it. Both are derived data: they are keyed by the goal, graph, profile and policy
versions and by the event watermark they were rebuilt to, so a stored gap always names exactly what
it was computed from (Engine Spec §3.1; plan §7.2).

Three rules carry the honesty of the report.

**Self-report is its own state, and it is not evidence (D-26).** `self_reported` says the learner
claims the skill and nothing has validated it. It is never folded into `evidenced`: a self-reported
level sets a starting point and a priority, and the path gives that skill a `validate` step rather
than a silent skip. `evidenced` is reachable only through accepted evidence at the target's depth
and scope, which is why `GoalGapItem` carries `evidence_ids` and no level field at all.

**Narrow evidence leaves the skill missing.** A broad target is never satisfied by a narrow
demonstration (ADR-014 §4), so a skill whose evidence covers part of what the target asks for is
`missing` here, with the reason stating what is uncovered. The state vocabulary has no percentage or
confidence member: IDD §5.1 rejects invented confidence figures, and a four-state report is what the
learner can act on.

**It counts its own items.** Every coverage count is derived from `items`, and the model validator
refuses a record whose counts disagree with its own list. A stored gap is read by the path, the
progress view and the export, so a count that does not match its items would silently misreport
coverage in three places at once.

Nothing here reads a clock, traverses the graph, resolves evidence or performs I/O; the caller
supplies the computed items and the watermark.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from .assessment import EventWatermark
from .base import PolicyVersion, StrictModel
from .envelope import RecordVersion
from .goal import TargetBasis
from .ids import EvidenceId, ObjectiveId, SkillId

#: Maximum length of the stated reason one gap item carries.
GAP_REASON_MAX_LENGTH: Final[int] = 500

#: Why one skill is in the state the gap reports, including what remains uncovered.
GapReason = Annotated[
    str,
    StringConstraints(min_length=1, max_length=GAP_REASON_MAX_LENGTH, strip_whitespace=True),
]

#: One coverage count: a non-negative number of items in one state.
CoverageCount = Annotated[int, Field(ge=0, strict=True)]


class GoalGapState(StrEnum):
    """The closed coverage state of one skill in a goal gap (ADR-014 §4).

    The four members are ADR-014 §4's list: evidenced, missing, unknown and self-reported. They are
    deliberately not `SkillProjection`'s states and not `GapClassification`'s classes: this is a
    goal-coverage report, so it says whether the goal's need is met, not which of IDD §5.2's
    classifications applies to one employer requirement.

    Attributes:
        EVIDENCED: Accepted evidence covers the skill at the depth and scope the target asks for.
            This is the only member that means the goal's need for the skill is met.
        MISSING: The goal needs the skill and no accepted evidence covers it at that depth and
            scope. Narrow or partial evidence leaves the skill here (ADR-014 §4).
        UNKNOWN: Nothing establishes either way; no evidence exists and the learner made no claim.
            An omission stays unknown rather than reading as a confirmed gap (T04).
        SELF_REPORTED: The learner claims the skill and nothing has validated it. It is never
            evidence, so it is reported apart from `EVIDENCED` (D-26).
    """

    EVIDENCED = "evidenced"  # ADR-014 §4.
    MISSING = "missing"  # ADR-014 §4.
    UNKNOWN = "unknown"  # IDD §5.1 "missing mention is unknown"; T04.
    SELF_REPORTED = "self_reported"  # ADR-014 §3; D-26.


class GoalGapItem(StrictModel):
    """One skill of a goal gap, with its basis, its state and the evidence behind it.

    Attributes:
        skill_id: Canonical skill this item reports, either a goal target or a prerequisite of one.
        basis: Where the requirement for this skill came from (see `TargetBasis`); a prerequisite
            that no target names is labelled with the basis of the target that pulled it in. Only
            `job_requirement` is ever shown as an employer requirement (D-27).
        state: Closed coverage state (see `GoalGapState`).
        evidence_ids: Accepted evidence records covering the skill at the target's depth and scope,
            each once. Empty for every state except `evidenced`; a `missing` item citing evidence
            would report coverage its state denies.
        objective_ids: Learning objectives that address the skill, each once. Empty until a plan
            exists.
        reason: Why this state holds, including what remains uncovered. It states the course of
            action, never a score.
    """

    skill_id: SkillId
    basis: TargetBasis
    state: GoalGapState
    evidence_ids: tuple[EvidenceId, ...] = ()
    objective_ids: tuple[ObjectiveId, ...] = ()
    reason: GapReason

    @model_validator(mode="after")
    def _evidence_matches_the_state(self) -> Self:
        """Require evidence exactly when the state says accepted work covers the skill.

        Returns:
            The validated item unchanged.

        Raises:
            ValueError: If an `evidenced` item names no evidence, if any other state names some, or
                if one evidence record or objective is listed twice. IDD §5.2 permits an evidenced
                report only on accepted evidence, and a state that contradicts its own links would
                let the same record be both covered and uncovered depending on which field a reader
                believed (T19; ADR-014 §4).
        """
        if self.state is GoalGapState.EVIDENCED and not self.evidence_ids:
            raise ValueError(
                f"goal gap item {self.skill_id} is evidenced, so it names the accepted evidence "
                "that covers it; without one the report would claim mastery from nothing "
                "(D-26; T19)."
            )
        if self.state is not GoalGapState.EVIDENCED and self.evidence_ids:
            raise ValueError(
                f"goal gap item {self.skill_id} is {self.state.value}, so it names no evidence; "
                "only an evidenced item is covered by accepted work, and evidence beside another "
                "state contradicts the state (ADR-014 §4)."
            )
        # Both link lists are checked once each: a repeated evidence record would weight one piece
        # of work twice in a coverage read, and a repeated objective would read as two.
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError(
                f"goal gap item {self.skill_id} lists each evidence record once; a duplicate would "
                "weight one piece of accepted work twice (ADR-014 §4)."
            )
        if len(set(self.objective_ids)) != len(self.objective_ids):
            raise ValueError(
                f"goal gap item {self.skill_id} lists each objective once; a duplicate would read "
                "as two objectives addressing one skill (ADR-014 §4)."
            )
        return self


class GoalGap(StrictModel):
    """One derived goal-gap projection over a pinned goal, graph, profile and policy (ADR-014 §4).

    Attributes:
        goal_version: Goal version the gap was derived for, pinned so a later goal does not silently
            re-aim an existing report.
        graph_version: Reviewed graph document version the prerequisite closure was read from.
        profile_version: Skill profile version whose self-reports produced the `self_reported`
            states, pinned so the report stays explainable.
        policy_version: Evidence policy version the coverage was decided under (plan §7.2).
        watermark: Event watermark the projection was rebuilt to (Engine Spec §3.1).
        target_count: Number of goal targets the gap covers; each target appears once in `items`.
        evidenced_count: Number of items in the `evidenced` state.
        missing_count: Number of items in the `missing` state.
        unknown_count: Number of items in the `unknown` state.
        self_reported_count: Number of items in the `self_reported` state.
        items: The reported skills, each once.
    """

    goal_version: RecordVersion
    graph_version: str
    profile_version: RecordVersion
    policy_version: PolicyVersion
    watermark: EventWatermark
    target_count: CoverageCount
    evidenced_count: CoverageCount
    missing_count: CoverageCount
    unknown_count: CoverageCount
    self_reported_count: CoverageCount
    items: tuple[GoalGapItem, ...] = ()

    @model_validator(mode="after")
    def _counts_describe_the_items(self) -> Self:
        """Require the four state counts to add up to the item list, and each skill to appear once.

        Returns:
            The validated gap unchanged.

        Raises:
            ValueError: If one skill is reported twice, if a state count disagrees with the items,
                or if the four counts do not sum to the number of items. The path, the progress view
                and the export all read these numbers, so a count that does not describe its own
                list would misreport coverage in three places at once (ADR-014 §4).
        """
        skill_ids = [item.skill_id for item in self.items]
        if len(set(skill_ids)) != len(skill_ids):
            raise ValueError(
                "a goal gap reports each skill once: two items for one skill would state two "
                "coverage states for it, and neither would be authoritative (ADR-014 §4)."
            )
        counts = {
            GoalGapState.EVIDENCED: self.evidenced_count,
            GoalGapState.MISSING: self.missing_count,
            GoalGapState.UNKNOWN: self.unknown_count,
            GoalGapState.SELF_REPORTED: self.self_reported_count,
        }
        for state, stated in counts.items():
            actual = sum(1 for item in self.items if item.state is state)
            if stated != actual:
                raise ValueError(
                    f"goal gap states {stated} {state.value} items but its own list carries "
                    f"{actual}; the counts describe the items, so a reader can trust either "
                    "(ADR-014 §4)."
                )
        if sum(counts.values()) != len(self.items):
            raise ValueError(
                f"goal gap counts {sum(counts.values())} items across its four states but lists "
                f"{len(self.items)}; every item is in exactly one state, so the two must agree "
                "(ADR-014 §4)."
            )
        return self
