"""Requirement and gap classification tests: citations, T04 unknowns and T05 transfer scope.

Three B3 properties live here. An explicit requirement must quote the posting it belongs to, an
inferred one must quote nothing, and B2's `SourceSpan` is reused rather than re-implemented, so a
requirement cannot display a citation the snapshot does not support (Engine Spec §3.2, §5.1
acceptance; PRD US-05).

T04 lives here as well: "CV omits distributed systems" must read `unknown`. The gap classification
can only assert something about the candidate when a candidate evidence record exists, so the test
proves that every evidence-backed classification is unconstructible without one, and that a profile
whose experience claims never mention the skill leaves exactly one honest classification.

T05: a transfer hypothesis carries its scope and never implies mastery.
`transferable_needs_validation` requires `transfer_scope`, is refused on every other
classification, and sits outside the evidence-backed set, so it can never be read as support.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.profile import (
    CandidateProfileVersion,
    CorrectionKind,
    Experience,
    ProfileCorrection,
)
from roleward.engine.contracts.requirements import (
    EVIDENCE_BACKED_GAP_CLASSIFICATIONS,
    GapClassification,
    GapRecord,
    JobSnapshot,
    Requirement,
    RequirementBasis,
    RequirementPriority,
    requires_candidate_evidence,
)
from roleward.engine.contracts.sources import SourceAccessState, SourceSpan

#: Synthetic job text; no real employer, role or person (offline fixtures only).
JOB_TEXT = "Design reliable HTTP APIs.\nC# experience required for this backend role.\n"

#: Valid D-04 identifiers used by the synthetic fixtures.
SOURCE_ID = "source:0190f3a0-1000-7000-8000-abcdefabcdef"
OTHER_SOURCE_ID = "source:0190f3a0-1001-7000-8000-abcdefabcdef"
PROFILE_ID = "profile:0190f3a0-1002-7000-8000-abcdefabcdef"
EXPERIENCE_ID = "experience:0190f3a0-1003-7000-8000-abcdefabcdef"
REQUIREMENT_ID = "requirement:0190f3a0-1004-7000-8000-abcdefabcdef"
GAP_ID = "gap:0190f3a0-1005-7000-8000-abcdefabcdef"
EVIDENCE_ID = "evidence:0190f3a0-1006-7000-8000-abcdefabcdef"

#: Synthetic CV text, used to build the span a documented claim is attributed to.
CV_TEXT = "Built multiplayer state synchronisation for a cooperative game.\n"

#: Fixed observation time so the fixtures stay deterministic.
OBSERVED_AT = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


def _job_span(start: int = 0, end: int = 25) -> SourceSpan:
    """Build a validated span into the synthetic job text.

    Args:
        start: Code-point offset of the first excerpt character.
        end: Exclusive code-point offset of the last excerpt character.

    Returns:
        A span whose excerpt is exactly the normalised job text slice.
    """
    return SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=JOB_TEXT,
        start=start,
        end=end,
        index_state="indexed",
    )


def _requirement(
    basis: RequirementBasis = RequirementBasis.EXPLICIT,
    *,
    span: SourceSpan | None = None,
    snapshot_id: str = SOURCE_ID,
    priority: RequirementPriority = RequirementPriority.ESSENTIAL,
    mapped_skill_ids: tuple[str, ...] = ("skill:api-design",),
) -> Requirement:
    """Build one synthetic requirement for the synthetic job snapshot.

    Args:
        basis: Whether the posting states the requirement or the engine inferred it.
        span: Exact posting passage; defaults to the first sentence for an explicit requirement.
        snapshot_id: Snapshot the requirement is stated against.
        priority: Essential, desirable or uncertain.
        mapped_skill_ids: Canonical skills the requirement involves.

    Returns:
        A valid requirement carrying synthetic text only.
    """
    resolved_span = span
    if resolved_span is None and basis is RequirementBasis.EXPLICIT:
        resolved_span = _job_span()
    return Requirement(
        id=REQUIREMENT_ID,
        snapshot_id=snapshot_id,
        text="Design reliable HTTP APIs",
        priority=priority,
        basis=basis,
        span=resolved_span,
        target_depth="working knowledge, not architecture",
        mapped_skill_ids=mapped_skill_ids,
        review_status=KnowledgeStatus.PENDING_REVIEW,
    )


def _gap(
    classification: GapClassification,
    *,
    evidence_ids: tuple[str, ...] = (),
    transfer_scope: str | None = None,
) -> GapRecord:
    """Build one synthetic gap record for the synthetic requirement.

    Args:
        classification: Gap classification under test.
        evidence_ids: Candidate evidence considered for the requirement.
        transfer_scope: Stated scope of a transfer hypothesis.

    Returns:
        A valid gap record carrying synthetic text only.
    """
    return GapRecord(
        id=GAP_ID,
        requirement_id=REQUIREMENT_ID,
        objective_ids=("objective:api-idempotency",),
        evidence_ids=evidence_ids,
        classification=classification,
        rationale="The reviewed profile does not mention the skill and no assessment covered it",
        transfer_scope=transfer_scope,
        review_status=KnowledgeStatus.PENDING_REVIEW,
    )


def _profile() -> CandidateProfileVersion:
    """Build the synthetic reviewed profile: multiplayer work, no distributed-systems mention.

    Returns:
        A profile version whose only experience claim is about game networking.
    """
    return CandidateProfileVersion(
        id=PROFILE_ID,
        version=1,
        source_ids=(SOURCE_ID,),
        experiences=(
            Experience(
                id=EXPERIENCE_ID,
                context="Cooperative multiplayer game, two-year project",
                claimed_responsibility="Implemented state synchronisation across peers",
                source_ids=(SOURCE_ID,),
                claimed_skill_ids=("skill:state-synchronisation",),
                technology_ids=("technology:unity",),
            ),
        ),
        claimed_skill_ids=("skill:state-synchronisation", "skill:csharp"),
        reviewed_at=OBSERVED_AT,
    )


def test_an_explicit_requirement_quotes_the_posting_span() -> None:
    """The span is the exact normalised slice, not a retyped sentence (Engine Spec §3.2)."""
    requirement = _requirement()

    assert requirement.span is not None
    assert requirement.span.snapshot_id == SOURCE_ID
    assert requirement.span.excerpt == JOB_TEXT[:25]
    assert requirement.span.excerpt == requirement.text


def test_an_explicit_requirement_without_a_span_is_rejected() -> None:
    """Engine Spec §5.1 acceptance requires every displayed explicit requirement to resolve."""
    with pytest.raises(ValidationError) as failure:
        Requirement(
            id=REQUIREMENT_ID,
            snapshot_id=SOURCE_ID,
            text="Design reliable HTTP APIs",
            priority=RequirementPriority.ESSENTIAL,
            basis=RequirementBasis.EXPLICIT,
            review_status=KnowledgeStatus.PENDING_REVIEW,
        )

    assert "must quote the posting" in str(failure.value)


def test_an_inferred_requirement_carries_no_span_and_is_accepted_without_one() -> None:
    """PRD US-05 asks for an explicit "inferred" tag instead of a fabricated citation."""
    inferred = _requirement(RequirementBasis.INFERRED, span=None)
    assert inferred.span is None
    assert inferred.basis is RequirementBasis.INFERRED

    with pytest.raises(ValidationError) as failure:
        _requirement(RequirementBasis.INFERRED, span=_job_span())

    assert "carries no source span" in str(failure.value)


def test_a_requirement_span_must_belong_to_the_requirement_snapshot() -> None:
    """A requirement cannot cite another posting's passage."""
    with pytest.raises(ValidationError) as failure:
        _requirement(snapshot_id=OTHER_SOURCE_ID, span=_job_span())

    assert "cites its own posting" in str(failure.value)


def test_the_priority_vocabulary_is_essential_desirable_or_uncertain() -> None:
    """Engine Spec §5.2/§5.4 name the essential/desirable split; PRD US-02 names uncertainty."""
    assert [member.value for member in RequirementPriority] == [
        "essential",
        "desirable",
        "uncertain",
    ]

    uncertain = _requirement(priority=RequirementPriority.UNCERTAIN)
    assert uncertain.priority is RequirementPriority.UNCERTAIN


def test_a_gap_without_candidate_evidence_can_only_be_unknown() -> None:
    """T04: a confirmed learning gap is unconstructible without candidate evidence."""
    classification = GapClassification.CONFIRMED_LEARNING_GAP
    assert classification in EVIDENCE_BACKED_GAP_CLASSIFICATIONS
    assert requires_candidate_evidence(classification) is True

    with pytest.raises(ValidationError) as failure:
        _gap(classification)

    assert "can only be reported as unknown" in str(failure.value)


def test_every_asserting_classification_refuses_a_missing_evidence_record() -> None:
    """T04 for the whole evidence-backed set: support, partial support and a confirmed gap."""
    for classification in sorted(
        EVIDENCE_BACKED_GAP_CLASSIFICATIONS, key=lambda member: member.value
    ):
        with pytest.raises(ValidationError) as failure:
            _gap(classification)
        assert "can only be reported as unknown" in str(failure.value)

    unknown = _gap(GapClassification.UNKNOWN)
    assert unknown.classification is GapClassification.UNKNOWN
    assert requires_candidate_evidence(GapClassification.UNKNOWN) is False


def test_unknown_refuses_candidate_evidence_it_would_have_to_classify() -> None:
    """`unknown` means nothing was found; evidence obliges a classification or a review state."""
    with pytest.raises(ValidationError) as failure:
        _gap(GapClassification.UNKNOWN, evidence_ids=(EVIDENCE_ID,))

    assert "unknown means no candidate evidence was found" in str(failure.value)


def test_a_supported_gap_requires_candidate_evidence_and_classifies() -> None:
    """With evidence the same requirement can be reported as supported."""
    supported = _gap(GapClassification.SUPPORTED, evidence_ids=(EVIDENCE_ID,))

    assert supported.classification is GapClassification.SUPPORTED
    assert supported.evidence_ids == (EVIDENCE_ID,)


def test_a_transfer_hypothesis_carries_its_scope_and_never_implies_mastery() -> None:
    """T05: the transfer classification needs a scope and is outside the evidence-backed set."""
    assert requires_candidate_evidence(GapClassification.TRANSFERABLE_NEEDS_VALIDATION) is False
    assert (
        GapClassification.TRANSFERABLE_NEEDS_VALIDATION not in EVIDENCE_BACKED_GAP_CLASSIFICATIONS
    )

    with pytest.raises(ValidationError) as failure:
        _gap(GapClassification.TRANSFERABLE_NEEDS_VALIDATION)

    assert "requires a transfer_scope" in str(failure.value)

    transfer = _gap(
        GapClassification.TRANSFERABLE_NEEDS_VALIDATION,
        evidence_ids=(EVIDENCE_ID,),
        transfer_scope="Peer state reconciliation may transfer to request idempotency",
    )
    assert transfer.transfer_scope is not None
    assert transfer.classification is not GapClassification.SUPPORTED


def test_only_a_transfer_hypothesis_may_carry_a_transfer_scope() -> None:
    """IDD §3.3 gives a transfer condition meaning for `TRANSFERABLE_TO` only."""
    with pytest.raises(ValidationError) as failure:
        _gap(
            GapClassification.SUPPORTED,
            evidence_ids=(EVIDENCE_ID,),
            transfer_scope="Peer state reconciliation may transfer",
        )

    assert "carries no transfer_scope" in str(failure.value)


def test_the_gap_vocabulary_is_the_idd_classification_list_plus_suspected() -> None:
    """IDD §5.2's five classifications are present, plus ADR-017's `suspected`, in order."""
    assert [member.value for member in GapClassification] == [
        "supported",
        "transferable_needs_validation",
        "partially_supported",
        "confirmed_learning_gap",
        "unknown",
        "suspected",
    ]


def test_suspected_is_a_verification_request_and_never_evidence_backed() -> None:
    """A suspected classification asserts nothing, so no candidate evidence can be required."""
    assert requires_candidate_evidence(GapClassification.SUSPECTED) is False
    assert GapClassification.SUSPECTED not in EVIDENCE_BACKED_GAP_CLASSIFICATIONS


def test_a_version_one_gap_record_refuses_the_version_three_classification() -> None:
    """The frozen v1 record publishes five classes, so the live v1 model refuses the sixth."""
    with pytest.raises(ValidationError) as failure:
        _gap(GapClassification.SUSPECTED)

    assert "suspected is a version-3 gap classification" in str(failure.value)


def test_a_cv_that_never_mentions_a_skill_leaves_only_an_unknown_gap() -> None:
    """T04 end to end: the reviewed profile claims game networking, not distributed systems."""
    profile = _profile()

    assert "skill:distributed-systems" not in profile.claimed_skill_ids
    assert all(
        "skill:distributed-systems" not in experience.claimed_skill_ids
        for experience in profile.experiences
    )

    requirement = _requirement(mapped_skill_ids=("skill:distributed-systems",))
    gap = _gap(GapClassification.UNKNOWN)

    assert requirement.mapped_skill_ids == ("skill:distributed-systems",)
    assert gap.classification is GapClassification.UNKNOWN
    # The profile is a claim record, so it cannot itself report a proficiency or a gap state.
    assert "proficiency" not in CandidateProfileVersion.model_fields
    assert "evidence_ids" not in CandidateProfileVersion.model_fields


def test_documented_experience_stays_a_claim_with_its_attribution() -> None:
    """IDD §5.1 separates documented experience from assessed ability; the claim keeps its
    source."""
    profile = _profile()
    experience = profile.experiences[0]

    assert experience.source_ids == (SOURCE_ID,)
    assert experience.claimed_skill_ids == ("skill:state-synchronisation",)
    span = SourceSpan.build(
        snapshot_id=SOURCE_ID,
        normalised_text=CV_TEXT,
        start=0,
        end=len("Built multiplayer state synchronisation"),
        index_state="indexed",
    )
    assert span.excerpt == CV_TEXT[: len(span.excerpt)]
    assert span.excerpt.startswith("Built multiplayer")


def test_an_experience_claim_needs_source_attribution() -> None:
    """IDD §3.3 gives `HAS_EXPERIENCE` the constraint "Source attribution"."""
    with pytest.raises(ValidationError):
        Experience(
            id=EXPERIENCE_ID,
            context="Cooperative multiplayer game",
            claimed_responsibility="Implemented state synchronisation across peers",
            source_ids=(),
        )


def test_a_profile_version_lists_each_experience_once() -> None:
    """A duplicated experience identifier would make the claim projection ambiguous."""
    experience = _profile().experiences[0]

    with pytest.raises(ValidationError) as failure:
        CandidateProfileVersion(
            id=PROFILE_ID,
            version=1,
            experiences=(experience, experience),
            reviewed_at=OBSERVED_AT,
        )

    assert "lists each experience once" in str(failure.value)


def test_corrections_are_retained_with_the_learner_reason() -> None:
    """PRD US-06 names the three correction verbs and retains them for future plan versions."""
    assert [member.value for member in CorrectionKind] == ["confirm", "correct", "remove"]

    profile = CandidateProfileVersion(
        id=PROFILE_ID,
        version=2,
        source_ids=(SOURCE_ID,),
        corrections=(
            ProfileCorrection(
                kind=CorrectionKind.CORRECT,
                target_id="skill:state-synchronisation",
                note="The mapping should point at the idempotency skill instead",
                corrected_at=OBSERVED_AT,
            ),
        ),
        reviewed_at=OBSERVED_AT,
    )

    assert profile.corrections[0].kind is CorrectionKind.CORRECT
    assert "idempotency" in profile.corrections[0].note


def test_the_job_snapshot_pins_the_posting_and_its_access_state() -> None:
    """An inaccessible URL must never be reported as read (Engine Spec §5.1 acceptance)."""
    snapshot = JobSnapshot(
        snapshot_id=SOURCE_ID,
        title="Synthetic backend job description",
        role_title="Backend engineer",
        retrieved_at=OBSERVED_AT,
        access_state=SourceAccessState.UNAVAILABLE,
    )

    assert snapshot.snapshot_id == SOURCE_ID
    assert snapshot.access_state is SourceAccessState.UNAVAILABLE
