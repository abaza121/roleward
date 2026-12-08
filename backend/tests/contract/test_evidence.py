"""Evidence policy tests: the state table as data and the self-report guard.

B3 owns the *vocabulary* of the evidence policy, not its enforcement (I4-02 does that; X-03 records
the split). The tests therefore prove three shape properties the later policy depends on:

1. The IDD §5.2 transition table is present, closed and complete — every event has an entry for
   every `SkillState`, so no event can quietly mean "anything goes".
2. A self-report, a CV export, a reading completion or an assisted answer can never be a candidate
   for `demonstrated`, on either path: the transition table never offers `demonstrated` for the
   self-report event, and `can_support_demonstration` refuses the method and the assistance level
   even for the event that can demonstrate.
3. Assistance, claim direction and method are separate mandatory fields, so assisted or
   contradicting evidence is structurally distinguishable from independent demonstration (IDD §5.1,
   §5.2; PRD §5).
4. `assisted_validated` is the one labelled exception ADR-017 decision 3 adds to rule 2: a hints
   record that declares the tier may demonstrate, the same record without it may not, and the tier
   is legal only on a supporting hints record from a judged method. Acceptance changes eligibility
   and never the record's scope.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from roleward.engine.contracts.enums import SkillState
from roleward.engine.contracts.evidence import (
    ASSISTED_TIER_ASSISTANCE,
    DEMONSTRATION_METHODS,
    EVIDENCE_POLICY_VERSION,
    EVIDENCE_STATE_TRANSITIONS,
    INDEPENDENT_ASSISTANCE_LEVELS,
    AssistanceLevel,
    DemonstrationTier,
    Evidence,
    EvidenceClaimDirection,
    EvidenceEvent,
    EvidenceMethod,
    can_support_demonstration,
    permitted_target_states,
)

#: Valid D-04 identifiers used by the synthetic fixtures.
EVIDENCE_ID = "evidence:0190f3a0-3000-7000-8000-abcdefabcdef"
SOURCE_ID = "source:0190f3a0-3001-7000-8000-abcdefabcdef"
ATTEMPT_ID = "attempt:0190f3a0-3002-7000-8000-abcdefabcdef"

#: Fixed observation time so the fixtures stay deterministic.
OBSERVED_AT = datetime(2026, 12, 4, 13, 30, tzinfo=UTC)


def _evidence(
    method: EvidenceMethod = EvidenceMethod.WRITTEN_EXPLANATION,
    *,
    assistance_level: AssistanceLevel = AssistanceLevel.UNASSISTED,
    claim_direction: EvidenceClaimDirection = EvidenceClaimDirection.SUPPORTS,
    demonstration_tier: DemonstrationTier = DemonstrationTier.INDEPENDENT,
    attempt_id: str | None = None,
    rubric_version: str | None = None,
) -> Evidence:
    """Build one synthetic evidence record about a canonical skill.

    Args:
        method: How the evidence was obtained.
        assistance_level: How much help the learner had.
        claim_direction: Whether the record supports or contradicts the claim.
        demonstration_tier: Which demonstration claim the record carries.
        attempt_id: Attempt the record came from, when it came from one.
        rubric_version: Rubric the work was judged against, when it was judged.

    Returns:
        A valid evidence record carrying synthetic text only.
    """
    return Evidence(
        id=EVIDENCE_ID,
        skill_id="skill:api-idempotency",
        objective_id="objective:api-idempotency",
        scope="Retry handling in one HTTP handler",
        method=method,
        claim_direction=claim_direction,
        assistance_level=assistance_level,
        demonstration_tier=demonstration_tier,
        source_ids=(SOURCE_ID,),
        attempt_id=attempt_id,
        rubric_version=rubric_version,
        observed_at=OBSERVED_AT,
    )


def test_the_transition_table_covers_every_event_and_every_state() -> None:
    """The IDD §5.2 table is closed: a missing row would be a silent policy hole."""
    assert set(EVIDENCE_STATE_TRANSITIONS) == set(EvidenceEvent)

    for event, row in EVIDENCE_STATE_TRANSITIONS.items():
        assert set(row) == set(SkillState), f"{event.value} is missing a SkillState row"
        for state, target_states in row.items():
            assert target_states <= set(SkillState), (
                f"{event.value}/{state.value} targets an unknown state"
            )
            assert isinstance(target_states, frozenset)


def test_a_reviewed_cv_or_self_report_only_reaches_familiar() -> None:
    """IDD §5.2 row 1: documented familiarity is the ceiling for a self-report."""
    assert permitted_target_states(
        EvidenceEvent.REVIEWED_CV_OR_CREDIBLE_SELF_REPORT, SkillState.NOT_ASSESSED
    ) == frozenset({SkillState.FAMILIAR})

    for state in SkillState:
        assert SkillState.DEMONSTRATED not in permitted_target_states(
            EvidenceEvent.REVIEWED_CV_OR_CREDIBLE_SELF_REPORT, state
        )


def test_only_meeting_required_criteria_promotes_a_state_to_demonstrated() -> None:
    """IDD §5.2 names one promotion event; resolving a review may only land on `demonstrated`."""
    promoting_events = {
        event
        for event, row in EVIDENCE_STATE_TRANSITIONS.items()
        if any(
            SkillState.DEMONSTRATED in targets
            for state, targets in row.items()
            if state is not SkillState.NEEDS_REVIEW
        )
    }

    assert promoting_events == {EvidenceEvent.REQUIRED_CRITERIA_MET}
    # Row 6 is the one other route: a resolved review returns to whichever state the new evidence
    # justifies, and it starts from needs_review only.
    assert SkillState.DEMONSTRATED in permitted_target_states(
        EvidenceEvent.NEW_ADEQUATE_ASSESSMENT_OR_REVIEWED_CORRECTION, SkillState.NEEDS_REVIEW
    )


def test_checking_off_activity_progress_changes_no_skill_state() -> None:
    """IDD §5.2 row 7 and PRD §5: "Activity completion ≠ competency demonstrated"."""
    for state in SkillState:
        assert permitted_target_states(EvidenceEvent.ACTIVITY_CHECKED_OFF, state) == frozenset()


def test_material_conflict_sends_every_state_to_needs_review() -> None:
    """IDD §5.2 row 5: conflicting or disputed evidence is never averaged away."""
    for state in SkillState:
        assert permitted_target_states(
            EvidenceEvent.CONFLICTING_OR_DISPUTED_EVIDENCE, state
        ) == frozenset({SkillState.NEEDS_REVIEW})


def test_a_resolved_review_leaves_needs_review_for_a_concrete_state() -> None:
    """IDD §5.2 row 6: "needs review → appropriate state", so a review always ends."""
    targets = permitted_target_states(
        EvidenceEvent.NEW_ADEQUATE_ASSESSMENT_OR_REVIEWED_CORRECTION, SkillState.NEEDS_REVIEW
    )

    assert SkillState.NEEDS_REVIEW not in targets
    assert SkillState.DEMONSTRATED in targets
    assert (
        permitted_target_states(
            EvidenceEvent.NEW_ADEQUATE_ASSESSMENT_OR_REVIEWED_CORRECTION, SkillState.PRACTISING
        )
        == frozenset()
    )


@pytest.mark.parametrize(
    "method",
    [
        EvidenceMethod.CV_LINKEDIN_EXPORT,
        EvidenceMethod.CANDIDATE_CORRECTION,
        EvidenceMethod.EXTERNAL_ARTEFACT_LINK,
        EvidenceMethod.READING_OR_LESSON_COMPLETION,
    ],
    ids=["cv_export", "self_report", "unassessed_link", "reading_completion"],
)
def test_a_self_report_style_method_cannot_support_demonstration(method: EvidenceMethod) -> None:
    """T19/T20: a documented claim, self-report or exposure never counts as demonstrated."""
    evidence = _evidence(method)

    assert can_support_demonstration(evidence) is False
    assert method not in DEMONSTRATION_METHODS


@pytest.mark.parametrize(
    "assistance_level",
    [AssistanceLevel.HINTS, AssistanceLevel.DIRECT_SOLUTION, AssistanceLevel.UNKNOWN],
    ids=["hints", "direct_solution", "unknown"],
)
def test_assisted_or_unrecorded_assistance_cannot_support_demonstration(
    assistance_level: AssistanceLevel,
) -> None:
    """IDD §5.2 and Engine Spec §5.3: assisted success is progress, not independent mastery."""
    evidence = _evidence(assistance_level=assistance_level)

    assert can_support_demonstration(evidence) is False
    assert assistance_level not in INDEPENDENT_ASSISTANCE_LEVELS


def test_judged_unassisted_support_can_be_considered_for_demonstration() -> None:
    """The gate refuses the wrong shapes without refusing assessed, independent work."""
    evidence = _evidence(
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
        attempt_id=ATTEMPT_ID,
        rubric_version="di-lifetimes:v1",
    )

    assert can_support_demonstration(evidence) is True
    assert INDEPENDENT_ASSISTANCE_LEVELS == frozenset({AssistanceLevel.UNASSISTED})


def test_contradicting_evidence_never_supports_demonstration() -> None:
    """IDD §3.3 `CONTRADICTS` argues against a claim, whatever its method."""
    evidence = _evidence(claim_direction=EvidenceClaimDirection.CONTRADICTS)

    assert can_support_demonstration(evidence) is False


def test_the_method_vocabulary_is_the_idd_evidence_table() -> None:
    """Every IDD §5.1 row is present, in table order, and nothing else is invented."""
    assert [member.value for member in EvidenceMethod] == [
        "cv_linkedin_export",
        "candidate_correction",
        "written_explanation",
        "pasted_code",
        "external_artefact_link",
        "reading_or_lesson_completion",
        "objective_test_or_human_review",
    ]


def test_the_assistance_vocabulary_is_the_engine_spec_list() -> None:
    """Engine Spec §5.3 distinguishes hints, direct solutions and unassisted answers."""
    assert [member.value for member in AssistanceLevel] == [
        "unassisted",
        "hints",
        "direct_solution",
        "unknown",
    ]


def test_the_claim_direction_vocabulary_is_the_two_evidence_relations() -> None:
    """IDD §3.3 gives evidence exactly two directions."""
    assert [member.value for member in EvidenceClaimDirection] == ["supports", "contradicts"]


def test_the_policy_version_is_a_recorded_placeholder() -> None:
    """Plan §5 requires a policy version beside the contract version; I4 replaces this value."""
    assert EVIDENCE_POLICY_VERSION == "evidence-policy/v1"
    assert EVIDENCE_POLICY_VERSION.strip() == EVIDENCE_POLICY_VERSION


def test_evidence_must_reference_what_was_observed() -> None:
    """An unreferenced record is an opinion (IDD §5.1)."""
    with pytest.raises(ValidationError) as failure:
        Evidence(
            id=EVIDENCE_ID,
            skill_id="skill:api-idempotency",
            scope="Retry handling in one HTTP handler",
            method=EvidenceMethod.WRITTEN_EXPLANATION,
            claim_direction=EvidenceClaimDirection.SUPPORTS,
            assistance_level=AssistanceLevel.UNASSISTED,
            observed_at=OBSERVED_AT,
        )

    assert "must reference the source, resource or attempt" in str(failure.value)


def test_a_candidate_correction_needs_no_external_reference() -> None:
    """IDD §5.1 lists candidate correction as self-report, so it has no external referent."""
    correction = Evidence(
        id=EVIDENCE_ID,
        skill_id="skill:api-idempotency",
        scope="Stated familiarity with retry handling",
        method=EvidenceMethod.CANDIDATE_CORRECTION,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=AssistanceLevel.UNKNOWN,
        observed_at=OBSERVED_AT,
    )

    assert can_support_demonstration(correction) is False


def test_evidence_from_an_attempt_records_the_rubric_version() -> None:
    """PRD §5 rule 1: a rubric version is part of an attempt's immutable provenance."""
    with pytest.raises(ValidationError) as failure:
        _evidence(EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW, attempt_id=ATTEMPT_ID)

    assert "must record the rubric version" in str(failure.value)


def test_a_stored_evidence_payload_without_a_tier_still_decodes() -> None:
    """ADR-017 decision 3 defaults the tier, so no existing record or fixture is rewritten."""
    stored = {
        "id": EVIDENCE_ID,
        "skill_id": "skill:api-idempotency",
        "objective_id": "objective:api-idempotency",
        "scope": "Retry handling in one HTTP handler",
        "method": "written_explanation",
        "claim_direction": "supports",
        "assistance_level": "unassisted",
        "source_ids": [SOURCE_ID],
        "resource_ids": [],
        "attempt_id": None,
        "rubric_version": None,
        "observed_at": OBSERVED_AT.isoformat(),
        "schema_version": 1,
    }

    record = Evidence.model_validate(stored)

    assert record.demonstration_tier is DemonstrationTier.INDEPENDENT
    assert set(stored) == set(record.model_dump()) - {"demonstration_tier"}
    assert can_support_demonstration(record) is True


def test_the_demonstration_tier_vocabulary_is_the_two_recorded_members() -> None:
    """ADR-017 decision 3 adds exactly one tier beside independence."""
    assert [member.value for member in DemonstrationTier] == [
        "independent",
        "assisted_validated",
    ]
    assert ASSISTED_TIER_ASSISTANCE is AssistanceLevel.HINTS


def test_a_hints_record_labelled_assisted_validated_may_demonstrate() -> None:
    """ADR-017 decision 3: a hints pass whose criteria were met may support `demonstrated`."""
    record = _evidence(
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
        assistance_level=AssistanceLevel.HINTS,
        demonstration_tier=DemonstrationTier.ASSISTED_VALIDATED,
        attempt_id=ATTEMPT_ID,
        rubric_version="di-lifetimes:v1",
    )

    assert can_support_demonstration(record) is True
    # The relaxation is the label, not the assistance level: the independent set is untouched.
    assert record.assistance_level not in INDEPENDENT_ASSISTANCE_LEVELS
    assert INDEPENDENT_ASSISTANCE_LEVELS == frozenset({AssistanceLevel.UNASSISTED})


def test_the_same_hints_record_without_the_tier_cannot_demonstrate() -> None:
    """The unlabelled hints record keeps the pre-ADR-017 answer, so nothing widened silently."""
    unlabelled = _evidence(
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
        assistance_level=AssistanceLevel.HINTS,
        attempt_id=ATTEMPT_ID,
        rubric_version="di-lifetimes:v1",
    )
    labelled = _evidence(
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
        assistance_level=AssistanceLevel.HINTS,
        demonstration_tier=DemonstrationTier.ASSISTED_VALIDATED,
        attempt_id=ATTEMPT_ID,
        rubric_version="di-lifetimes:v1",
    )

    assert unlabelled.demonstration_tier is DemonstrationTier.INDEPENDENT
    assert can_support_demonstration(unlabelled) is False
    # Only the label differs between the two records.
    assert can_support_demonstration(labelled) is True


@pytest.mark.parametrize(
    "assistance_level",
    [
        AssistanceLevel.DIRECT_SOLUTION,
        AssistanceLevel.UNASSISTED,
        AssistanceLevel.UNKNOWN,
    ],
    ids=["direct_solution", "unassisted", "unknown"],
)
def test_the_assisted_tier_is_refused_for_any_other_assistance(
    assistance_level: AssistanceLevel,
) -> None:
    """ADR-017 decision 3 refuses a direct solution outright and admits only hints."""
    with pytest.raises(ValidationError) as failure:
        _evidence(
            EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
            assistance_level=assistance_level,
            demonstration_tier=DemonstrationTier.ASSISTED_VALIDATED,
            attempt_id=ATTEMPT_ID,
            rubric_version="di-lifetimes:v1",
        )

    assert "demonstration_tier" in str(failure.value)


@pytest.mark.parametrize(
    "method",
    [
        EvidenceMethod.CV_LINKEDIN_EXPORT,
        EvidenceMethod.CANDIDATE_CORRECTION,
        EvidenceMethod.READING_OR_LESSON_COMPLETION,
        EvidenceMethod.EXTERNAL_ARTEFACT_LINK,
    ],
    ids=["cv_export", "self_report", "completion", "unassessed_link"],
)
def test_the_assisted_tier_is_refused_for_a_method_no_rubric_judges(
    method: EvidenceMethod,
) -> None:
    """A CV, a self-report or a completion never reaches `demonstrated`, labelled or not."""
    with pytest.raises(ValidationError) as failure:
        _evidence(
            method,
            assistance_level=AssistanceLevel.HINTS,
            demonstration_tier=DemonstrationTier.ASSISTED_VALIDATED,
        )

    assert "demonstration_tier" in str(failure.value)
    assert method not in DEMONSTRATION_METHODS


def test_the_assisted_tier_is_refused_for_contradicting_evidence() -> None:
    """A contradiction argues against the claim, so there is no demonstration to label."""
    with pytest.raises(ValidationError) as failure:
        _evidence(
            EvidenceMethod.WRITTEN_EXPLANATION,
            assistance_level=AssistanceLevel.HINTS,
            claim_direction=EvidenceClaimDirection.CONTRADICTS,
            demonstration_tier=DemonstrationTier.ASSISTED_VALIDATED,
        )

    assert "demonstration_tier" in str(failure.value)


def test_accepting_the_assisted_tier_leaves_the_recorded_scope_unchanged() -> None:
    """ADR-017 decision 3: the assisted tier never widens the scope it was recorded at."""
    record = _evidence(
        EvidenceMethod.OBJECTIVE_TEST_OR_HUMAN_REVIEW,
        assistance_level=AssistanceLevel.HINTS,
        demonstration_tier=DemonstrationTier.ASSISTED_VALIDATED,
        attempt_id=ATTEMPT_ID,
        rubric_version="di-lifetimes:v1",
    )

    assert can_support_demonstration(record) is True
    assert record.scope == "Retry handling in one HTTP handler"
    # The tier is a separate field: acceptance reads it and rewrites nothing beside it.
    assert record.model_dump()["scope"] == record.scope
