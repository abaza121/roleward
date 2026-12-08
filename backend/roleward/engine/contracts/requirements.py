"""Job snapshot, employer requirement and gap classification contracts.

Three IDD §3.2 journey-scoped records live here. `JobSnapshot` is the target posting for one
journey, pinned to an immutable source version. `Requirement` is one employer-specific expected
ability, either an explicit statement with its exact source passage or an inferred preparation
topic with no employer passage at all. `GapRecord` is the separate projection IDD §5.2 describes
("A role gap classification is a separate projection"), relating one requirement to the candidate's
evidence.

Two hygiene rules are enforced structurally, because both are the kind of drift that makes a gap
report look more certain than the data supports:

* T04 — "CV omits distributed systems" must read `unknown`, never a confirmed gap. A classification
  that asserts something about the candidate (supported, partially supported, confirmed gap)
  requires at least one candidate evidence record, and `unknown` requires that there is none. A
  skill the CV never mentions and no assessment ever touched therefore cannot be reported as a
  confirmed gap; it has no classification available other than `unknown`.
* T05 — "CV shows game networking" must stay a transfer hypothesis. `transferable_needs_validation`
  requires a stated `transfer_scope` (IDD §3.3 makes a transfer edge "Not proof of competence;
  conditions required") and is deliberately outside the evidence-backed set, so it never reads as
  mastery. The classification vocabulary has no mastery or proficiency member at all.

ADR-017 decision 2 adds a sixth classification, `suspected`: what a model may say when it believes a
requirement is probably not covered and cannot assert it. It is a work queue entry asking for
verification, not a claim, so it asserts nothing about coverage, is never evidence-backed, and is
reachable only from the bases that make no claim (see `gap_analysis.GAP_BASIS_CLASSIFICATIONS`). The
five IDD §5.2 classes keep exactly their existing meaning.

The explicit/inferred basis comes from Engine Spec §3.2, whose synthetic requirement carries
`"basis": "explicit"` and a span, and from PRD US-05, which requires "reference to the saved job
snapshot or an explicit 'inferred' tag". The two are mutually exclusive by construction: an inferred
requirement must have *no* span, so a model cannot manufacture a citation for a topic it invented.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import AwareDatetime, StringConstraints, model_validator

from .base import StrictModel
from .ids import EvidenceId, GapId, ObjectiveId, RequirementId, SkillId, SourceId
from .knowledge import KnowledgeStatus
from .sources import SourceAccessState, SourceSpan, SourceTitle

#: The employer's wording of one requirement, or the reviewer's wording of an inferred topic.
RequirementText = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Expected depth of one requirement, for example "working knowledge, not architecture".
#:
#: Engine Spec §3.1 lists "target depth" for a requirement and IDD §3.3 requires a mapping to
#: "Explain mapping and expected depth", but no specification enumerates depth values. Following the
#: B2 precedent for an unenumerated field, this is a documented non-empty string; the vocabulary is
#: owned by objective extraction (I2), and closing it here would be an invented enum and therefore a
#: contract version event (plan §5).
RequirementDepth = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Why one gap received its classification (Engine Spec §3.1 GapRecord "rationale").
GapRationale = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Scope at which a transfer hypothesis is claimed (IDD §3.3 `TRANSFERABLE_TO`; T05).
GapTransferScope = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


class RequirementBasis(StrEnum):
    """Whether a requirement is stated by the posting or inferred by the engine.

    Attributes:
        EXPLICIT: The posting states it; the record must quote the exact source passage.
        INFERRED: The engine inferred a preparation topic, for example an unstated prerequisite. It
            carries no source span, because no employer statement exists to cite (PRD US-05).
    """

    EXPLICIT = "explicit"  # Engine Spec §3.2 requirement example `"basis": "explicit"`.
    INFERRED = "inferred"  # PRD §4 US-05 "an explicit 'inferred' tag"; Engine Spec §3.1.


class RequirementPriority(StrEnum):
    """How strongly one requirement bears on readiness (Engine Spec §5.2, §5.4; PRD US-02).

    The readiness projection counts "by essential/desirable category" and reports unresolved items
    separately (Engine Spec §5.4), and PRD US-02 requires extraction to identify "must-have and
    nice-to-have claims or label uncertain priority". `ESSENTIAL` and `DESIRABLE` are the
    specification's own category words; `UNCERTAIN` is the label PRD US-02 names for a claim whose
    strength the posting does not establish, which is also how PRD US-05 keeps a vague phrase from
    being "promoted to hard requirements". Engine Spec §3.2's illustrative payload says
    `"priority": "required"`; that example value maps to `ESSENTIAL` and is not a fourth member,
    because the closed categories the engine counts are the ones §5.2 and §5.4 name.

    Attributes:
        ESSENTIAL: Required for the role; UI-visible as must-have.
        DESIRABLE: Optional or nice-to-have.
        UNCERTAIN: The posting does not establish the priority, so it must not be treated as
            required.
    """

    ESSENTIAL = "essential"  # Engine Spec §5.2 "essential vs desirable/inferred"; §5.4.
    DESIRABLE = "desirable"  # Engine Spec §5.2; §5.4.
    UNCERTAIN = "uncertain"  # PRD §4 US-02 "labels uncertain priority".


class GapClassification(StrEnum):
    """Classification of one requirement against the candidate (IDD §5.2; ADR-017 decision 2).

    Five of the six members are the IDD §5.2 list "supported, transferable/needs validation,
    partially supported, confirmed learning gap, or unknown"; each value is the snake-case form of
    that name. `SUSPECTED` is ADR-017 decision 2's sixth member, and it is not a sixth claim: it
    records that a model thinks a requirement is probably not covered without asserting it, so it is
    read as a request for verification rather than as a finding. The vocabulary is deliberately
    parallel to, and separate from, `SkillState`: IDD §5.2 keeps gap classification a separate
    projection, and no member here states a proficiency level.

    Attributes:
        SUPPORTED: Candidate evidence covers the requirement.
        TRANSFERABLE_NEEDS_VALIDATION: A plausible transfer from a related ability; requires a
            stated scope and is never proof (IDD §3.3, T05).
        PARTIALLY_SUPPORTED: Some candidate evidence covers part of the requirement.
        CONFIRMED_LEARNING_GAP: Candidate evidence establishes the gap.
        UNKNOWN: Nothing is asserted; the case where a CV never mentions the skill (IDD §5.1, T04).
        SUSPECTED: The requirement is probably not covered, but nothing establishes that: it
            asserts nothing about coverage, is never evidence-backed, and asks the learner to verify
            the skill rather than treating it as a gap (ADR-017 decision 2).
    """

    SUPPORTED = "supported"  # IDD §5.2.
    TRANSFERABLE_NEEDS_VALIDATION = "transferable_needs_validation"  # IDD §5.2; §3.3; T05.
    PARTIALLY_SUPPORTED = "partially_supported"  # IDD §5.2.
    CONFIRMED_LEARNING_GAP = "confirmed_learning_gap"  # IDD §5.2.
    UNKNOWN = "unknown"  # IDD §5.1 "missing mention is unknown"; IDD §5.2; T04.
    # ADR-017 decision 2: a verification request, never a gap and never a coverage claim.
    SUSPECTED = "suspected"


#: Classifications that assert something about the candidate and therefore need candidate evidence.
#:
#: `UNKNOWN` asserts nothing, `SUSPECTED` asserts nothing and asks for verification (ADR-017
#: decision 2), and `TRANSFERABLE_NEEDS_VALIDATION` is explicitly "Not proof of competence"
#: (IDD §3.3), so none of the three is in this set. This is the T04 guard in data form.
EVIDENCE_BACKED_GAP_CLASSIFICATIONS: Final[frozenset[GapClassification]] = frozenset(
    {
        GapClassification.SUPPORTED,
        GapClassification.PARTIALLY_SUPPORTED,
        GapClassification.CONFIRMED_LEARNING_GAP,
    }
)


def requires_candidate_evidence(classification: GapClassification) -> bool:
    """Report whether a gap classification may only be used with candidate evidence.

    The evidence policy itself (what counts as adequate, how it is projected) is I4 work; this
    predicate answers the narrower contract question of whether a classification can exist at all
    without a candidate evidence record behind it.

    Args:
        classification: Gap classification under consideration.

    Returns:
        True for `SUPPORTED`, `PARTIALLY_SUPPORTED` and `CONFIRMED_LEARNING_GAP`; False for
        `UNKNOWN`, `TRANSFERABLE_NEEDS_VALIDATION` and `SUSPECTED`, which are the three honest "we
        do not know this about the candidate" answers (IDD §5.1, §5.2; T04, T05; ADR-017
        decision 2).
    """
    return classification in EVIDENCE_BACKED_GAP_CLASSIFICATIONS


class JobSnapshot(StrictModel):
    """The target posting of one journey, pinned to one immutable source version.

    D-04 defines no `job:` prefix and B2 maps the IDD `JobSnapshot` node onto `source:` (Engine Spec
    §3.2 records a job text as a source snapshot of kind `job_text`), so this record identifies the
    posting by the snapshot identifier it already has rather than inventing a second grammar.

    Attributes:
        snapshot_id: `source:<uuid7>` identifier of the job-text snapshot.
        title: Human-readable title shown with the posting and its citations.
        role_title: The advertised role, when the posting states one. Free text, because no
            specification enumerates role titles and IDD §3.2 makes `JobRole` an optional shared
            taxonomy that this journey-scoped record does not depend on.
        retrieved_at: When the posting text was saved, with a timezone (IDD §3.2 `fetchedAt`).
        access_state: Whether the posting text could be read. An inaccessible URL must never be
            reported as read (Engine Spec §5.1 acceptance), so the state is part of the record.
    """

    snapshot_id: SourceId
    title: SourceTitle
    role_title: Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)] | None = None
    retrieved_at: AwareDatetime
    access_state: SourceAccessState


class Requirement(StrictModel):
    """One employer-specific expected ability, explicit or inferred.

    Attributes:
        id: `requirement:<uuid7>` instance identifier (D-04).
        snapshot_id: The job snapshot this requirement belongs to (IDD §3.3 `REQUIRES`).
        text: The requirement's wording: the employer's words for an explicit requirement, the
            reviewer's words for an inferred topic.
        priority: Essential, desirable or uncertain (Engine Spec §5.2, §5.4; PRD US-02).
        basis: Explicit or inferred (Engine Spec §3.2; PRD US-05).
        span: The exact posting passage for an explicit requirement, validated by B2's
            `SourceSpan`, and `None` for an inferred one. The span carries its own snapshot
            identifier and must match `snapshot_id`, so a requirement cannot cite another posting.
        target_depth: Expected depth, when the posting or the reviewer states one.
        mapped_skill_ids: Canonical skills the requirement involves (IDD §3.3 `MAPS_TO_SKILL`).
        review_status: Review lifecycle of the extraction, reusing B2's `KnowledgeStatus` rather
            than declaring a second four-state vocabulary with the same members. Engine Spec §3.2's
            illustrative `"review_status": "pending"` corresponds to `PENDING_REVIEW`; PRD US-05 and
            the AI-correctness gate both require a human review of generated requirements.
    """

    id: RequirementId
    snapshot_id: SourceId
    text: RequirementText
    priority: RequirementPriority
    basis: RequirementBasis
    span: SourceSpan | None = None
    target_depth: RequirementDepth | None = None
    mapped_skill_ids: tuple[SkillId, ...] = ()
    review_status: KnowledgeStatus

    @model_validator(mode="after")
    def _basis_matches_the_citation(self) -> Self:
        """Require an explicit requirement to quote the posting and an inferred one to quote
        nothing.

        Returns:
            The validated requirement unchanged.

        Raises:
            ValueError: If an explicit requirement has no span, if the span belongs to another
                snapshot, or if an inferred requirement carries a span. Each case would let a
                requirement show a citation the posting does not support (Engine Spec §5.1
                acceptance "every displayed explicit requirement resolves to the actual source
                span"; PRD US-05).
        """
        if self.basis is RequirementBasis.EXPLICIT:
            if self.span is None:
                raise ValueError(
                    "an explicit requirement must quote the posting: Engine Spec §3.2 gives every "
                    "explicit requirement a source span, and §5.1 acceptance requires each "
                    "displayed explicit requirement to resolve to the actual source span."
                )
            if self.span.snapshot_id != self.snapshot_id:
                raise ValueError(
                    "requirement span belongs to snapshot "
                    f"{self.span.snapshot_id} but the requirement is stated against "
                    f"{self.snapshot_id}; an explicit requirement cites its own posting."
                )
            return self
        if self.span is not None:
            raise ValueError(
                "an inferred requirement carries no source span: PRD US-05 requires an explicit "
                "'inferred' tag instead, and a span on an invented topic would fabricate an "
                "employer citation."
            )
        return self


class GapRecord(StrictModel):
    """One requirement classified against the candidate's evidence, with its unknowns.

    Attributes:
        id: `gap:<uuid7>` instance identifier (D-04).
        requirement_id: The requirement this gap is about.
        objective_ids: Learning objectives that cover the requirement, when objectives exist yet.
        evidence_ids: Candidate evidence records considered. Empty for `UNKNOWN` and allowed for a
            transfer hypothesis, whose support is the candidate's related ability (IDD §5.1).
        classification: The gap classification (IDD §5.2).
        rationale: Why the classification holds, including the unknowns (Engine Spec §3.1).
        transfer_scope: Stated scope of a transfer hypothesis; required exactly for
            `TRANSFERABLE_NEEDS_VALIDATION` and refused for every other classification, so a
            transfer can neither appear without its conditions nor hide behind a supported gap
            (IDD §3.3; T05).
        review_status: Review lifecycle of this gap record, reusing B2's `KnowledgeStatus`.
    """

    id: GapId
    requirement_id: RequirementId
    objective_ids: tuple[ObjectiveId, ...] = ()
    evidence_ids: tuple[EvidenceId, ...] = ()
    classification: GapClassification
    rationale: GapRationale
    transfer_scope: GapTransferScope | None = None
    review_status: KnowledgeStatus

    @model_validator(mode="after")
    def _classification_matches_the_evidence(self) -> Self:
        """Require each classification to be backed by exactly what it claims (T04, T05).

        `SUSPECTED` is refused outright: it is a version-3 classification, and a version-1 record
        carries no basis, so it cannot say whether the suspicion rests on an inferred transfer or on
        nothing at all. The five classes the v1 document publishes keep their exact rules.

        Returns:
            The validated gap record unchanged.

        Raises:
            ValueError: If the classification is the version-3 `suspected`, if an evidence-backed
                classification carries no candidate evidence, if `unknown` carries evidence, or if
                the transfer scope is present on the wrong classification or missing from the right
                one.
        """
        if self.classification is GapClassification.SUSPECTED:
            raise ValueError(
                "suspected is a version-3 gap classification: a version-1 record carries no basis, "
                "so it cannot record whether the suspicion rests on an inferred transfer or on "
                "nothing at all, and the v1 document publishes the five classes (ADR-017 "
                "decision 2)."
            )
        if requires_candidate_evidence(self.classification):
            if not self.evidence_ids:
                raise ValueError(
                    f"{self.classification.value} asserts something about the candidate, so it "
                    "needs at least one candidate evidence record; a skill the CV never mentions "
                    "and no assessment touched can only be reported as unknown (IDD §5.1, T04)."
                )
        elif self.classification is GapClassification.UNKNOWN and self.evidence_ids:
            raise ValueError(
                "unknown means no candidate evidence was found; once evidence exists the gap must "
                "be classified, or left to needs_review rather than reported as unknown (IDD §5.2)."
            )
        is_transfer = self.classification is GapClassification.TRANSFERABLE_NEEDS_VALIDATION
        if is_transfer and self.transfer_scope is None:
            raise ValueError(
                "transferable_needs_validation requires a transfer_scope: IDD §3.3 makes "
                "TRANSFERABLE_TO 'Not proof of competence; conditions required', so a plausible "
                "transfer must state the scope it applies to (T05)."
            )
        if not is_transfer and self.transfer_scope is not None:
            raise ValueError(
                f"{self.classification.value} carries no transfer_scope: IDD §3.3 gives a transfer "
                "condition meaning only for a transferable hypothesis (T05)."
            )
        return self
