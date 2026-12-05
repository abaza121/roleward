"""Evidence vocabulary, the skill-state transition table and the evidence record.

IDD §5 separates three things a learner model must never merge: documented experience, assessed
ability and evidence quality (IDD §5.1), and it fixes the public state vocabulary plus a guarded
transition table (IDD §5.2). This module transcribes both as data:

* `EvidenceMethod` is the IDD §5.1 evidence-method table: one member per row, with the row's own
  limitation recorded in the member comment, so "CV / LinkedIn export" can never be mistaken for an
  assessment.
* `EVIDENCE_STATE_TRANSITIONS` is the IDD §5.2 transition table keyed by event and starting state.
  Every event lists every state explicitly — including the empty rows — so a missing row is a
  visible gap rather than a silent "anything goes".
* `DEMONSTRATION_METHODS` and `INDEPENDENT_ASSISTANCE_LEVELS` are the structural gate behind
  T19/T20: a self-report, a CV export, a reading completion or an assisted answer can never be
  considered for `demonstrated` at all, whatever the rubric says. `can_support_demonstration`
  answers only that structural question.

Promotion logic is deliberately absent. Deciding that all required criteria were met, aggregating a
rubric, recording an assessment and rebuilding a projection are I4 work (plan §5, X-03); the policy
version below is the placeholder that task replaces, and this module holds no code that could
change a skill state. The one thing I0 does guarantee is the shape of the answer: assistance level
and claim direction are separate, mandatory fields, so an assisted or contradicting record is
distinguishable from independent demonstration without reading free text.

The record carries no owner or journey field. IDD §5.1 lists `owner_id` and `journey_id` among the
fields an evidence record has, but plan §5 makes authorisation scope runtime-owned: the
authenticated invocation supplies `Scope`, payload JSON never does, and an evidence record cannot
claim another learner's scope. IDD §5.1 also lists `status`; no specification enumerates its
values, and the public lifecycle is the `SkillState` projection, so the field lands with I4's policy
implementation rather than as an unenumerated string here.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, StringConstraints, model_validator

from .base import StrictModel
from .enums import SkillState
from .ids import AttemptId, EvidenceId, ObjectiveId, ResourceId, SkillId, SourceId

#: Scope at which an evidence record supports a skill (Engine Spec §3.1 Evidence "scope").
#:
#: IDD §5.2 requires that a broad skill "is demonstrated only at a stated scope", so the scope is
#: mandatory and free text: no specification enumerates scopes, and freezing one would invent a
#: vocabulary rather than enforce an invariant.
EvidenceScope = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Version of the rubric an assessed evidence record was judged against (IDD §5.1).
#:
#: Rubric versions are independent version strings (plan §5), not contract versions: PRD §5 rule 1
#: makes the rubric version part of an attempt's immutable provenance, and D-04 never embeds a
#: version inside an identifier.
RubricVersion = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Placeholder policy version recorded on every evidence projection (plan §5; IDD §5.2).
#:
#: The evidence policy is one of the independent version strings — prompt, rubric and policy — that
#: plan §5 requires beside the wire contract version. I0 fixes only the placeholder: enforcement of
#: the policy is I4-02 (X-03), and that task bumps this value together with the rules it implements.
EVIDENCE_POLICY_VERSION: Final[str] = "evidence-policy/v1"


class EvidenceMethod(StrEnum):
    """How one piece of evidence was obtained (IDD §5.1 evidence-method table).

    One member per row of the IDD §5.1 table; the value is the snake-case form of the row's method
    name. The row's limitation is repeated in each comment because it is the reason a method may or
    may not appear in `DEMONSTRATION_METHODS`.

    Attributes:
        CV_LINKEDIN_EXPORT: Documented claims of experience; not independently verified.
        CANDIDATE_CORRECTION: Self-reported knowledge or a disputed mapping; never competence.
        WRITTEN_EXPLANATION: Conceptual reasoning judged against a rubric.
        PASTED_CODE: Static reasoning and visible code properties; no claim of execution or tests.
        EXTERNAL_ARTEFACT_LINK: A reference for later or permitted review; unassessed until
            genuinely inspected.
        READING_OR_LESSON_COMPLETION: Activity exposure only; never sufficient for mastery.
        OBJECTIVE_TEST_OR_HUMAN_REVIEW: Specific checked behaviour within the scope of the test or
            review that was actually available.
    """

    CV_LINKEDIN_EXPORT = "cv_linkedin_export"  # IDD §5.1 "CV / LinkedIn export".
    CANDIDATE_CORRECTION = "candidate_correction"  # IDD §5.1 "Candidate correction".
    WRITTEN_EXPLANATION = "written_explanation"  # IDD §5.1 "Written explanation".
    PASTED_CODE = "pasted_code"  # IDD §5.1 "Pasted code".
    EXTERNAL_ARTEFACT_LINK = "external_artefact_link"  # IDD §5.1 "External artefact link".
    READING_OR_LESSON_COMPLETION = "reading_or_lesson_completion"  # IDD §5.1 "Reading / lesson".
    OBJECTIVE_TEST_OR_HUMAN_REVIEW = "objective_test_or_human_review"  # IDD §5.1 "Objective test".


class AssistanceLevel(StrEnum):
    """How much help the learner received while producing the evidence (Engine Spec §5.3).

    Engine Spec §5.3 requires the three cases to stay distinguishable: "Hints, direct solutions, and
    unassisted answers must be distinguishable", and "if assistance is unknown or material, record
    supported practice and request an unseen independent follow-up". IDD §5.2 adds that "a heavily
    assisted answer can show learning progress but must not be treated as independent mastery".

    Attributes:
        UNASSISTED: The learner answered independently.
        HINTS: The learner used hints or partial guidance.
        DIRECT_SOLUTION: The learner was shown a direct solution.
        UNKNOWN: Assistance was not recorded, so independence cannot be claimed.
    """

    UNASSISTED = "unassisted"  # Engine Spec §5.3 "unassisted answers".
    HINTS = "hints"  # Engine Spec §5.3 "Hints".
    DIRECT_SOLUTION = "direct_solution"  # Engine Spec §5.3 "direct solutions".
    UNKNOWN = "unknown"  # Engine Spec §5.3 "assistance is unknown".


class EvidenceClaimDirection(StrEnum):
    """Whether one evidence record argues for or against a claim (IDD §3.3).

    Attributes:
        SUPPORTS: Evidence for a claim (IDD §3.3 `SUPPORTS`).
        CONTRADICTS: Evidence against a claim (IDD §3.3 `CONTRADICTS`).
    """

    SUPPORTS = "supports"  # IDD §3.3 `SUPPORTS`.
    CONTRADICTS = "contradicts"  # IDD §3.3 `CONTRADICTS`.


class EvidenceEvent(StrEnum):
    """Event that may move a skill state, one per IDD §5.2 transition-table row.

    Attributes:
        REVIEWED_CV_OR_CREDIBLE_SELF_REPORT: A reviewed CV or credible self-report was accepted.
        PRACTICE_STARTED: The candidate started practice.
        REQUIRED_CRITERIA_MET: Required objective criteria were met in an accepted evaluation.
        WEAK_OR_INCOMPLETE_RESPONSE: A weak or incomplete response was recorded.
        CONFLICTING_OR_DISPUTED_EVIDENCE: Material conflicting or disputed evidence appeared.
        NEW_ADEQUATE_ASSESSMENT_OR_REVIEWED_CORRECTION: A new adequate assessment or a reviewed
            correction resolves an earlier review.
        ACTIVITY_CHECKED_OFF: A lesson was checked off or an answer viewed. It updates activity
            progress only and never a skill state.
    """

    REVIEWED_CV_OR_CREDIBLE_SELF_REPORT = "reviewed_cv_or_credible_self_report"  # IDD §5.2 row 1.
    PRACTICE_STARTED = "practice_started"  # IDD §5.2 row 2.
    REQUIRED_CRITERIA_MET = "required_criteria_met"  # IDD §5.2 row 3.
    WEAK_OR_INCOMPLETE_RESPONSE = "weak_or_incomplete_response"  # IDD §5.2 row 4.
    CONFLICTING_OR_DISPUTED_EVIDENCE = "conflicting_or_disputed_evidence"  # IDD §5.2 row 5.
    NEW_ADEQUATE_ASSESSMENT_OR_REVIEWED_CORRECTION = (
        "new_adequate_assessment_or_reviewed_correction"  # IDD §5.2 row 6.
    )
    ACTIVITY_CHECKED_OFF = "activity_checked_off"  # IDD §5.2 row 7.


#: Methods whose stated limitation does not preclude judged criteria (IDD §5.1).
#:
#: A CV export is "not independently verified", a candidate correction "does not directly establish
#: competence", an external artefact is "not assessed unless genuinely inspected" and reading
#: completion is "never sufficient for mastery", so none of them can support `demonstrated`. The
#: three remaining rows are judged work: conceptual reasoning against a rubric, static reasoning
#: about visible code (limited to what static review can see), and a checked objective test or human
#: review.
DEMONSTRATION_METHODS: Final[frozenset[EvidenceMethod]] = frozenset(
    {
        EvidenceMethod.WRITTEN_EXPLANATION,
        EvidenceMethod.PASTED_CODE,
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
    }
)

#: Assistance levels compatible with an independent demonstration (IDD §5.2; Engine Spec §5.3).
#:
#: Deliberately one member. A hinted or directly solved answer is learning progress, and an
#: unrecorded assistance level cannot be assumed independent, so neither may reach `demonstrated`.
INDEPENDENT_ASSISTANCE_LEVELS: Final[frozenset[AssistanceLevel]] = frozenset(
    {AssistanceLevel.UNASSISTED}
)

#: One row of the IDD §5.2 transition table: event → starting state → permitted target states.
type TransitionTable = Mapping[EvidenceEvent, Mapping[SkillState, frozenset[SkillState]]]

#: IDD §5.2 transcribed as data, including the transitions that are deliberately impossible.
#:
#: Reading a row: `EVIDENCE_STATE_TRANSITIONS[event][state]` is the set of states that event may
#: move the skill to. An empty set means the event changes no skill state. The table is closed:
#: every event covers every `SkillState`, and a test proves it, so no row can be added, removed or
#: left blank without the change showing up in review.
#:
#: Two IDD §5.2 notes stay outside the table. Row 1 allows "familiar (or remain unknown)", and
#: unknown is a gap classification (IDD §5.2), not a `SkillState`, so the "remain unknown" half is
#: `not_assessed` and appears as the absence of a transition. Row 6 allows "needs review →
#: appropriate state", which is transcribed as every state except `needs_review` itself, so
#: resolving a review always leaves it.
EVIDENCE_STATE_TRANSITIONS: Final[TransitionTable] = {
    # Row 1: a reviewed CV or credible self-report gives familiarity, never more.
    EvidenceEvent.REVIEWED_CV_OR_CREDIBLE_SELF_REPORT: {
        SkillState.NOT_ASSESSED: frozenset({SkillState.FAMILIAR}),
        SkillState.FAMILIAR: frozenset(),
        SkillState.PRACTISING: frozenset(),
        SkillState.DEMONSTRATED: frozenset(),
        SkillState.NEEDS_REVIEW: frozenset(),
    },
    # Row 2: starting practice reaches practising from an unassessed or familiar skill.
    EvidenceEvent.PRACTICE_STARTED: {
        SkillState.NOT_ASSESSED: frozenset({SkillState.PRACTISING}),
        SkillState.FAMILIAR: frozenset({SkillState.PRACTISING}),
        SkillState.PRACTISING: frozenset(),
        SkillState.DEMONSTRATED: frozenset(),
        SkillState.NEEDS_REVIEW: frozenset(),
    },
    # Row 3: meeting required criteria is the only event that can reach demonstrated.
    EvidenceEvent.REQUIRED_CRITERIA_MET: {
        SkillState.NOT_ASSESSED: frozenset({SkillState.DEMONSTRATED}),
        SkillState.FAMILIAR: frozenset({SkillState.DEMONSTRATED}),
        SkillState.PRACTISING: frozenset({SkillState.DEMONSTRATED}),
        SkillState.DEMONSTRATED: frozenset(),
        SkillState.NEEDS_REVIEW: frozenset(),
    },
    # Row 4: "remain practising or unknown — no automatic global failure" is a self-transition.
    EvidenceEvent.WEAK_OR_INCOMPLETE_RESPONSE: {
        SkillState.NOT_ASSESSED: frozenset({SkillState.NOT_ASSESSED}),
        SkillState.FAMILIAR: frozenset(),
        SkillState.PRACTISING: frozenset({SkillState.PRACTISING}),
        SkillState.DEMONSTRATED: frozenset(),
        SkillState.NEEDS_REVIEW: frozenset(),
    },
    # Row 5: material conflict or dispute sends any affected state to needs review.
    EvidenceEvent.CONFLICTING_OR_DISPUTED_EVIDENCE: {
        SkillState.NOT_ASSESSED: frozenset({SkillState.NEEDS_REVIEW}),
        SkillState.FAMILIAR: frozenset({SkillState.NEEDS_REVIEW}),
        SkillState.PRACTISING: frozenset({SkillState.NEEDS_REVIEW}),
        SkillState.DEMONSTRATED: frozenset({SkillState.NEEDS_REVIEW}),
        SkillState.NEEDS_REVIEW: frozenset({SkillState.NEEDS_REVIEW}),
    },
    # Row 6: a resolved review returns to whichever state the new evidence justifies.
    EvidenceEvent.NEW_ADEQUATE_ASSESSMENT_OR_REVIEWED_CORRECTION: {
        SkillState.NOT_ASSESSED: frozenset(),
        SkillState.FAMILIAR: frozenset(),
        SkillState.PRACTISING: frozenset(),
        SkillState.DEMONSTRATED: frozenset(),
        SkillState.NEEDS_REVIEW: frozenset(
            {
                SkillState.NOT_ASSESSED,
                SkillState.FAMILIAR,
                SkillState.PRACTISING,
                SkillState.DEMONSTRATED,
            }
        ),
    },
    # Row 7: checking off a lesson or viewing an answer updates activity progress only.
    EvidenceEvent.ACTIVITY_CHECKED_OFF: {
        SkillState.NOT_ASSESSED: frozenset(),
        SkillState.FAMILIAR: frozenset(),
        SkillState.PRACTISING: frozenset(),
        SkillState.DEMONSTRATED: frozenset(),
        SkillState.NEEDS_REVIEW: frozenset(),
    },
}


def permitted_target_states(event: EvidenceEvent, from_state: SkillState) -> frozenset[SkillState]:
    """Return the states one event may move a skill to, per the IDD §5.2 table.

    Args:
        event: Event that occurred.
        from_state: Skill state before the event.

    Returns:
        The permitted target states; empty when the event changes no skill state. The result is the
        table row unchanged, so the caller sees the specification rather than an interpretation.
    """
    return EVIDENCE_STATE_TRANSITIONS[event][from_state]


class Evidence(StrictModel):
    """One supporting or contradicting observation about a skill, with its provenance.

    IDD §5.1 lists the fields an evidence record carries; this model keeps every one that is not
    runtime-owned (see the module docstring for `owner_id`, `journey_id` and `status`) and adds the
    scope IDD §5.2 requires. The record is immutable provenance: nothing here can promote a skill,
    and the decision about what the evidence is worth is I4's.

    Attributes:
        id: `evidence:<uuid7>` instance identifier (D-04).
        skill_id: Canonical skill the evidence is about (IDD §5.1 `skill_id`).
        objective_id: Objective the evidence was gathered for, when it was gathered for one.
        scope: Stated scope of the claim, for example a target depth; IDD §5.2 allows demonstrated
            status only at a stated scope.
        method: How the evidence was obtained (IDD §5.1).
        claim_direction: Whether it supports or contradicts the claim (IDD §3.3).
        assistance_level: How much help the learner had (Engine Spec §5.3).
        source_ids: Sources the evidence rests on, for example the CV snapshot (IDD §5.1
            `source_ref`).
        resource_ids: Canonical resources involved, for example the lesson a completion refers to.
        attempt_id: Immutable attempt the evidence came from, when it came from one (IDD §5.1).
        rubric_version: Rubric the work was judged against, when it was judged (IDD §5.1).
        observed_at: When the observation was made; must carry a timezone.
    """

    id: EvidenceId
    skill_id: SkillId
    objective_id: ObjectiveId | None = None
    scope: EvidenceScope
    method: EvidenceMethod
    claim_direction: EvidenceClaimDirection
    assistance_level: AssistanceLevel
    source_ids: tuple[SourceId, ...] = ()
    resource_ids: tuple[ResourceId, ...] = ()
    attempt_id: AttemptId | None = None
    rubric_version: RubricVersion | None = None
    observed_at: AwareDatetime

    @model_validator(mode="after")
    def _record_points_at_what_was_observed(self) -> Self:
        """Require an evidence record to reference something it was observed from.

        Returns:
            The validated evidence record unchanged.

        Raises:
            ValueError: If the record has no source, resource or attempt reference, or if it names
                an attempt without the rubric version that attempt was judged against.
        """
        # A candidate correction is the learner's own statement, so it has no external referent;
        # every other IDD §5.1 method observed something and must say what (IDD §5.1 "A criterion
        # judgement must point to the actual response excerpt or artefact observation").
        if self.method is not EvidenceMethod.CANDIDATE_CORRECTION and not (
            self.source_ids or self.resource_ids or self.attempt_id is not None
        ):
            raise ValueError(
                f"{self.method.value} evidence must reference the source, resource or attempt it "
                "was observed from; an unreferenced record is an opinion, and IDD §5.1 requires a "
                "criterion judgement to point at the actual response or artefact."
            )
        if self.attempt_id is not None and self.rubric_version is None:
            raise ValueError(
                "evidence taken from an attempt must record the rubric version it was judged "
                "against; PRD §5 rule 1 makes the rubric version part of an attempt's immutable "
                "provenance, and Engine Spec §5.2 freezes the rubric before submission."
            )
        return self


def can_support_demonstration(evidence: Evidence) -> bool:
    """Report whether one evidence record may even be considered for `demonstrated`.

    This is the structural gate behind T19/T20, not the promotion decision. It answers only whether
    the record is the right *kind* of evidence: it supports rather than contradicts the claim, its
    method can be judged against criteria, and it was produced without assistance. Deciding that
    the rubric threshold was met, that the scope is the required one, and that no conflict is
    outstanding is I4 policy against `EVIDENCE_POLICY_VERSION`.

    Args:
        evidence: Evidence record to test.

    Returns:
        True only for support-direction evidence from a judged method produced unassisted. False for
        a CV export, a self-report or correction, a reading completion, an unassessed link, an
        assisted answer, an unknown assistance level, and any contradicting record.
    """
    return (
        evidence.claim_direction is EvidenceClaimDirection.SUPPORTS
        and evidence.method in DEMONSTRATION_METHODS
        and evidence.assistance_level in INDEPENDENT_ASSISTANCE_LEVELS
    )
