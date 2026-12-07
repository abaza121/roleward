"""Contract freeze for the I2–I4 public models (plan §7.1; card X.03).

The seven invariants this module pins are the ones plan §7.1 froze before four lanes started coding
against the shapes:

1. Rubric criteria are unique by identifier and every criterion carries observable evidence.
2. A rubric is frozen before an attempt: `Attempt` requires a lesson version and a rubric version.
3. An excerpt is an exact typed range, so a fabricated or out-of-range excerpt is rejected.
4. The projection vocabulary is closed, and readiness coverage uses its own closed three values.
5. The export carries the eight named sections, the three appendices and a content hash, and cannot
   represent private bytes or a hiring probability.
6. A deletion receipt carries counts and a hash, and no private payload.
7. Micro-USD arithmetic is integer-only, and unknown usage is never recorded as zero.

Two further properties belong here because they are the acceptance of the card rather than of a
model: every new model is registered in the schema manifest exactly once, and the additive I2–I4 set
publishes beside — never inside — the frozen v1 and v2 sets, so no published byte moved.
are synthetic throughout: no CV, job advert, learner content, account or secret appears in them, and
nothing here reads the clock, a file outside the committed schema set, or a provider.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import (
    assessment,
    deletion,
    export,
    live,
    notebook,
    planning,
    research,
    schema_manifest,
)
from roleward.engine.contracts.assessment import (
    AssessorProposal,
    Attempt,
    CriterionResult,
    ProjectionState,
    ReadinessCoverage,
    ReadinessItem,
    ReadinessReport,
    ResponseExcerpt,
    SkillProjection,
    aggregate_criterion_results,
    require_rubric_matches_attempt,
)
from roleward.engine.contracts.base import StrictModel, content_hash_of
from roleward.engine.contracts.deletion import (
    DeletionCount,
    DeletionReceipt,
    DeletionRequest,
    DeletionTarget,
    deletion_receipt_hash,
)
from roleward.engine.contracts.enums import ErrorCode, OperationStatus, RubricOutcome, SkillState
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.export import JourneyExport, MasterPrompt, SourceManifestEntry
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.live import (
    BudgetState,
    LiveSmokeResult,
    PromptOptimizationReport,
    PromptVariant,
    PromptVariantResult,
    SpendBasis,
    SpendRecord,
    micro_usd_for_tokens,
)
from roleward.engine.contracts.notebook import (
    ContextBudget,
    ManifestPassage,
    NotebookSelectionRevision,
    PassageOrigin,
    RetrievalManifest,
    SessionDraft,
    StudySession,
    StudySessionStatus,
    TurnRole,
    TutorProposal,
    TutorTurn,
)
from roleward.engine.contracts.planning import (
    PlanAppendix,
    PlanAppendixContent,
    PlanDocument,
    PlanGenerationResult,
    PlanNarrative,
    PlanProposal,
    PlanSection,
    PlanSectionContent,
    PlanVersion,
    ProposedActivity,
    ProposedObjective,
    ProposedRubric,
    Rubric,
    RubricCriterion,
    validate_schedule,
)
from roleward.engine.contracts.sources import SourceAccessState, SourceReusePolicy

#: Synthetic D-04 identifiers. Every value is a valid grammar and none of them names real data.
JOURNEY_ID = "journey:0190f3a0-1000-7000-8000-000000000001"
PLAN_ID = "plan:0190f3a0-1000-7000-8000-000000000002"
ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-000000000003"
SESSION_ID = "session:0190f3a0-1000-7000-8000-000000000004"
ATTEMPT_ID = "attempt:0190f3a0-1000-7000-8000-000000000005"
EVALUATION_ID = "evaluation:0190f3a0-1000-7000-8000-000000000006"
EVIDENCE_ID = "evidence:0190f3a0-1000-7000-8000-000000000007"
PACK_ID = "pack:0190f3a0-1000-7000-8000-000000000008"
SOURCE_ID = "source:0190f3a0-1000-7000-8000-000000000009"
SPAN_ID = "span:0190f3a0-1000-7000-8000-00000000000a"
RUN_ID = "run:0190f3a0-1000-7000-8000-00000000000b"
EVENT_ID = "event:0190f3a0-1000-7000-8000-00000000000c"
REQUIREMENT_ID = "requirement:0190f3a0-1000-7000-8000-00000000000d"
OBJECTIVE_ID = "objective:api-idempotency"
SKILL_ID = "skill:api-idempotency"
CONCEPT_ID = "concept:captive-dependency"
RUBRIC_ID = "rubric:api-idempotency-written-answer"
CRITERION_DURABLE = "rubric:idempotency-durable-key"
CRITERION_COORDINATION = "rubric:idempotency-atomic-coordination"
MODEL_ID = "zai-org/glm-5.3-flash"

#: Rubric version string the synthetic attempts and evaluations name.
RUBRIC_VERSION = "api-idempotency/v1"

#: The synthetic response every excerpt fixture slices. It is invented text, not learner content.
RESPONSE_TEXT = "A shared request key and one atomic insert make the retry safe."

#: Fixed instants, so no test reads the clock.
SUBMITTED_AT = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)
EVALUATED_AT = datetime(2026, 12, 5, 9, 30, tzinfo=UTC)
DELETED_AT = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)

#: The exact field set a deletion receipt may publish: counts and hashes, never content.
RECEIPT_FIELDS = {"counts", "deleted_at", "journey_id", "receipt_hash", "schema_version", "target"}


def _criterion(
    identifier: str,
    *,
    required: bool = True,
    critical: bool = False,
    statement: str = "States a durable, shared request key.",
    observable_evidence: str = "Names where the key is stored and who reads it.",
) -> RubricCriterion:
    """Build one synthetic rubric criterion.

    Args:
        identifier: Canonical `rubric:` criterion identifier.
        required: Whether the criterion must be met for a full pass.
        critical: Whether failing it fails the whole assessment.
        statement: What the learner must show.
        observable_evidence: The evidence that satisfies the criterion.

    Returns:
        A valid criterion carrying synthetic text only.
    """
    return RubricCriterion(
        id=identifier,
        statement=statement,
        observable_evidence=observable_evidence,
        required=required,
        critical=critical,
    )


def _rubric(*criteria: RubricCriterion) -> Rubric:
    """Build the synthetic frozen rubric of one activity.

    Args:
        *criteria: Criteria to include; the default is two required ones.

    Returns:
        A valid rubric bound to the synthetic activity.
    """
    selected = criteria or (_criterion(CRITERION_DURABLE), _criterion(CRITERION_COORDINATION))
    return Rubric(
        id=RUBRIC_ID,
        activity_id=ACTIVITY_ID,
        version=RUBRIC_VERSION,
        criteria=selected,
    )


def _excerpt(start: int = 0, end: int = 13) -> ResponseExcerpt:
    """Slice an excerpt out of the synthetic response.

    Args:
        start: First code point of the excerpt.
        end: Exclusive end code point of the excerpt.

    Returns:
        The excerpt whose text is exactly `RESPONSE_TEXT[start:end]`.
    """
    return ResponseExcerpt.build(response_text=RESPONSE_TEXT, start=start, end=end)


def _criterion_result(
    criterion_id: str,
    outcome: RubricOutcome,
    *,
    rationale: str = "The answer states the behaviour the criterion asks for.",
) -> CriterionResult:
    """Build one criterion result against the synthetic response.

    Args:
        criterion_id: Criterion the result judges.
        outcome: Closed rubric outcome.
        rationale: Why the outcome applies.

    Returns:
        A valid criterion result whose excerpt is the first response sentence.
    """
    return CriterionResult(
        criterion_id=criterion_id,
        outcome=outcome,
        response_excerpt=_excerpt(),
        rationale=rationale,
    )


def _attempt(**overrides: object) -> Attempt:
    """Build one immutable synthetic attempt.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid attempt, submitted unassisted against the frozen rubric version.
    """
    payload: dict[str, object] = {
        "id": ATTEMPT_ID,
        "activity_id": ACTIVITY_ID,
        "session_id": SESSION_ID,
        "lesson_version": 1,
        "rubric_id": RUBRIC_ID,
        "rubric_version": RUBRIC_VERSION,
        "attempt_number": 1,
        "response": RESPONSE_TEXT,
        "assistance": AssistanceLevel.UNASSISTED,
        "submitted_at": SUBMITTED_AT,
    }
    payload.update(overrides)
    return Attempt.model_validate(payload)


def _sections() -> tuple[PlanSectionContent, ...]:
    """Render the canonical eight sections with synthetic derived Markdown.

    Returns:
        One section per `PlanSection`, in the frozen order.
    """
    return tuple(
        PlanSectionContent(
            section=section,
            markdown=f"### {section.value}\n\nDerived from approved records.",
        )
        for section in PlanSection
    )


def _appendices() -> tuple[PlanAppendixContent, ...]:
    """Render the canonical three appendices with synthetic derived Markdown.

    Returns:
        One appendix per `PlanAppendix`, in the frozen order.
    """
    return tuple(
        PlanAppendixContent(
            appendix=appendix,
            markdown=f"### {appendix.value}\n\nDerived from approved records.",
        )
        for appendix in PlanAppendix
    )


def _plan_markdown() -> str:
    """Return the synthetic Markdown both derived documents publish."""
    return "# Preparation plan\n\nEight sections and three appendices, derived from records.\n"


def _plan_document(markdown: str | None = None) -> PlanDocument:
    """Build the synthetic eight-section plan document.

    Args:
        markdown: Document text; defaults to the synthetic plan Markdown.

    Returns:
        A valid projection whose hash describes its own Markdown.
    """
    text = _plan_markdown() if markdown is None else markdown
    return PlanDocument(
        plan_id=PLAN_ID,
        plan_version=1,
        markdown=text,
        sections=_sections(),
        appendices=_appendices(),
        content_hash=content_hash_of(text),
    )


def _source_entry() -> SourceManifestEntry:
    """Build one metadata-only synthetic source manifest entry.

    Returns:
        A valid entry naming an invented documentation page and its reviewed state.
    """
    return SourceManifestEntry(
        snapshot_id=SOURCE_ID,
        version=1,
        title="Synthetic framework documentation",
        publisher="Synthetic publisher",
        locator="https://example.test/docs/idempotency",
        fetched_at=SUBMITTED_AT,
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        review=notebook.SourceEvaluationDecision.ACCEPTED,
        pack_ids=(PACK_ID,),
        objective_ids=(OBJECTIVE_ID,),
        unresolved_facets=("framework-specific validation",),
    )


def _journey_export(**overrides: object) -> JourneyExport:
    """Build a synthetic portable export.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid export with one source entry and the anonymised master prompt.
    """
    markdown = _plan_markdown()
    payload: dict[str, object] = {
        "plan_id": PLAN_ID,
        "plan_version": 1,
        "markdown": markdown,
        "sections": _sections(),
        "appendices": _appendices(),
        "source_manifest": (_source_entry(),),
        "master_prompt": MasterPrompt(
            text="# Tutor prompt\n\nTeach the objectives from the selected sources.",
            objective_ids=(OBJECTIVE_ID,),
            source_snapshot_ids=(SOURCE_ID,),
        ),
        "warnings": (),
        "content_hash": content_hash_of(markdown),
    }
    payload.update(overrides)
    return JourneyExport.model_validate(payload)


def _spend(basis: SpendBasis, **overrides: object) -> SpendRecord:
    """Build one synthetic ledger row.

    Args:
        basis: How the record's figures were obtained.
        **overrides: Field values replacing the synthetic defaults for that basis.

    Returns:
        A valid spend record consistent with its basis.
    """
    reported: dict[str, object] = {
        "input_tokens": 1_200,
        "output_tokens": 300,
        "cost_micro_usd": 200,
    }
    estimated: dict[str, object] = {
        "input_tokens": 1_000,
        "output_tokens": 500,
        "cost_micro_usd": 70,
    }
    unknown: dict[str, object] = {}
    figures = {
        SpendBasis.REPORTED: reported,
        SpendBasis.ESTIMATED: estimated,
        SpendBasis.UNKNOWN: unknown,
    }[basis]
    payload: dict[str, object] = {
        "run_id": RUN_ID,
        "model": MODEL_ID,
        "basis": basis,
        "recorded_at": SUBMITTED_AT,
        **figures,
    }
    payload.update(overrides)
    return SpendRecord.model_validate(payload)


def _budget(cap: int = 30_000_000, spent: int = 0) -> BudgetState:
    """Build the synthetic live spend budget.

    Args:
        cap: Hard ceiling in micro-USD.
        spent: Recorded spend in micro-USD.

    Returns:
        A valid budget whose balance is exactly the cap minus the spend.
    """
    return BudgetState(
        cap_micro_usd=cap,
        spent_micro_usd=spent,
        remaining_micro_usd=cap - spent,
    )


def _manifest_passage(rank: int, *, tokens: int = 100) -> ManifestPassage:
    """Build one retained passage for a synthetic retrieval manifest.

    Args:
        rank: One-based rank in the manifest.
        tokens: Token share the passage consumed.

    Returns:
        A valid manifest passage.
    """
    return ManifestPassage(
        span_id=SPAN_ID,
        snapshot_id=SOURCE_ID,
        snapshot_version=1,
        pack_id=PACK_ID,
        pack_version=1,
        origin=PassageOrigin.PACK,
        rank=rank,
        tokens=tokens,
        reason="Named the request key the criterion asks about.",
    )


# -------------------------------------------------------------------------------------------------
# 1. A rubric states each criterion once, with observable evidence.
# -------------------------------------------------------------------------------------------------


def test_a_rubric_states_each_criterion_once_with_observable_evidence() -> None:
    """Every criterion carries observable evidence, and a repeated identifier is refused."""
    rubric = _rubric()

    assert [criterion.id for criterion in rubric.criteria] == [
        CRITERION_DURABLE,
        CRITERION_COORDINATION,
    ]
    for criterion in rubric.criteria:
        assert criterion.observable_evidence
        assert criterion.observable_evidence != criterion.statement

    with pytest.raises(ValidationError) as raised:
        _rubric(_criterion(CRITERION_DURABLE), _criterion(CRITERION_DURABLE))
    assert "states each criterion once" in str(raised.value)


def test_a_criterion_without_observable_evidence_is_refused() -> None:
    """A criterion that states no observable evidence cannot decide whether work met it."""
    with pytest.raises(ValidationError):
        RubricCriterion(
            id=CRITERION_DURABLE,
            statement="States a durable shared request key.",
            observable_evidence="   ",
            required=True,
            critical=False,
        )


def test_a_critical_criterion_must_also_be_required() -> None:
    """A critical criterion is a failure rule, so it can only be one the rubric requires."""
    with pytest.raises(ValidationError) as raised:
        _criterion(CRITERION_COORDINATION, required=False, critical=True)
    assert "critical" in str(raised.value)


def test_a_proposed_rubric_binds_the_activity_the_runtime_minted() -> None:
    """The proposal carries no activity identifier; `bind` is where the runtime's value lands."""
    proposed = ProposedRubric(
        id=RUBRIC_ID,
        version=RUBRIC_VERSION,
        criteria=(_criterion(CRITERION_DURABLE),),
    )

    bound = proposed.bind(ACTIVITY_ID)

    assert bound.activity_id == ACTIVITY_ID
    assert bound.id == proposed.id
    assert bound.version == proposed.version
    assert bound.criteria == proposed.criteria


# -------------------------------------------------------------------------------------------------
# 2. The rubric is frozen before the attempt.
# -------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["lesson_version", "rubric_version"])
def test_an_attempt_requires_a_lesson_and_rubric_version(missing: str) -> None:
    """An attempt without either version cannot name the rubric it was frozen against."""
    payload = _attempt().model_dump()
    payload.pop(missing)

    with pytest.raises(ValidationError) as raised:
        Attempt.model_validate(payload)

    assert {error["loc"][0] for error in raised.value.errors()} == {missing}
    assert raised.value.errors()[0]["type"] == "missing"


def test_an_attempt_is_refused_against_a_later_rubric_version() -> None:
    """A rubric updated after submission cannot judge the attempt it never saw."""
    attempt = _attempt()
    later = Rubric(
        id=RUBRIC_ID,
        activity_id=ACTIVITY_ID,
        version="api-idempotency/v2",
        criteria=(_criterion(CRITERION_DURABLE),),
    )

    with pytest.raises(ContractValidationError) as raised:
        require_rubric_matches_attempt(later, attempt)

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert RESPONSE_TEXT not in str(raised.value)


def test_an_attempt_is_refused_against_another_activity_rubric() -> None:
    """The rubric frozen for one activity never judges another activity's work."""
    attempt = _attempt()
    other = Rubric(
        id=RUBRIC_ID,
        activity_id="activity:0190f3a0-1000-7000-8000-0000000000ff",
        version=RUBRIC_VERSION,
        criteria=(_criterion(CRITERION_DURABLE),),
    )

    with pytest.raises(ContractValidationError) as raised:
        require_rubric_matches_attempt(other, attempt)

    assert raised.value.code is ErrorCode.UNKNOWN_REFERENCE


def test_the_frozen_rubric_judges_its_own_attempt() -> None:
    """The matching case is accepted, so the rejection above is not vacuous."""
    require_rubric_matches_attempt(_rubric(), _attempt())


# -------------------------------------------------------------------------------------------------
# 3. An excerpt is an exact typed range, not free text.
# -------------------------------------------------------------------------------------------------


def test_a_response_excerpt_quotes_the_exact_submitted_slice() -> None:
    """An excerpt built from the response is exactly the slice it addresses."""
    excerpt = _excerpt(2, 8)

    assert excerpt.excerpt == RESPONSE_TEXT[2:8]
    assert excerpt.verify(RESPONSE_TEXT) is excerpt


def test_a_fabricated_response_excerpt_is_refused() -> None:
    """Text that was retyped rather than sliced is not evidence of the submitted answer."""
    excerpt = ResponseExcerpt(start=0, end=13, excerpt="A durable key")

    with pytest.raises(ContractValidationError) as raised:
        excerpt.verify(RESPONSE_TEXT)

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert RESPONSE_TEXT not in str(raised.value)
    assert "A durable key" not in str(raised.value)


def test_an_out_of_range_response_excerpt_is_refused() -> None:
    """A span that runs past the submitted response cites text that never existed."""
    beyond = ResponseExcerpt(
        start=0, end=len(RESPONSE_TEXT) + 5, excerpt="x" * (len(RESPONSE_TEXT) + 5)
    )

    with pytest.raises(ContractValidationError) as raised:
        beyond.verify(RESPONSE_TEXT)
    assert raised.value.code is ErrorCode.INVALID_DOCUMENT

    with pytest.raises(ContractValidationError):
        ResponseExcerpt.build(response_text=RESPONSE_TEXT, start=0, end=len(RESPONSE_TEXT) + 1)


def test_a_response_excerpt_cannot_be_free_text_of_the_wrong_width() -> None:
    """The typed range fixes the width, so a free-text quote cannot stand in for it."""
    with pytest.raises(ValidationError) as raised:
        ResponseExcerpt(start=0, end=13, excerpt="short")
    assert "excerpt" in str(raised.value)

    with pytest.raises(ValidationError):
        ResponseExcerpt(start=13, end=13, excerpt="")


# -------------------------------------------------------------------------------------------------
# 4. The published aggregate rule, the projection vocabulary and readiness coverage.
# -------------------------------------------------------------------------------------------------


def test_the_published_rule_aggregates_a_full_pass_only_when_every_required_criterion_is_met() -> (
    None
):
    """All required criteria met is the only route to `met`; one miss lowers the verdict."""
    rubric = _rubric()

    met = aggregate_criterion_results(
        rubric,
        (
            _criterion_result(CRITERION_DURABLE, RubricOutcome.MET),
            _criterion_result(CRITERION_COORDINATION, RubricOutcome.MET),
        ),
    )
    partial = aggregate_criterion_results(
        rubric,
        (
            _criterion_result(CRITERION_DURABLE, RubricOutcome.MET),
            _criterion_result(CRITERION_COORDINATION, RubricOutcome.PARTIALLY_MET),
        ),
    )

    assert met is RubricOutcome.MET
    assert partial is RubricOutcome.PARTIALLY_MET


def test_a_critical_failure_outranks_every_other_outcome() -> None:
    """A critical criterion that failed makes the whole assessment `not_met`."""
    rubric = _rubric(
        _criterion(CRITERION_DURABLE, critical=True),
        _criterion(CRITERION_COORDINATION),
    )

    aggregate = aggregate_criterion_results(
        rubric,
        (
            _criterion_result(CRITERION_DURABLE, RubricOutcome.NOT_MET),
            _criterion_result(CRITERION_COORDINATION, RubricOutcome.MET),
        ),
    )

    assert aggregate is RubricOutcome.NOT_MET


def test_missing_critical_evidence_aggregates_to_insufficient_evidence() -> None:
    """A critical criterion nobody could judge is not a failure, it is missing evidence."""
    rubric = _rubric(
        _criterion(CRITERION_DURABLE, critical=True),
        _criterion(CRITERION_COORDINATION),
    )

    aggregate = aggregate_criterion_results(
        rubric,
        (
            _criterion_result(CRITERION_DURABLE, RubricOutcome.INSUFFICIENT_EVIDENCE),
            _criterion_result(CRITERION_COORDINATION, RubricOutcome.MET),
        ),
    )

    assert aggregate is RubricOutcome.INSUFFICIENT_EVIDENCE


def test_the_aggregate_refuses_a_missing_unknown_or_repeated_criterion_result() -> None:
    """The results must cover the rubric exactly once before any verdict is published."""
    rubric = _rubric()

    with pytest.raises(ContractValidationError) as missing:
        aggregate_criterion_results(
            rubric, (_criterion_result(CRITERION_DURABLE, RubricOutcome.MET),)
        )
    assert missing.value.code is ErrorCode.INVALID_DOCUMENT

    with pytest.raises(ContractValidationError) as unknown:
        aggregate_criterion_results(
            rubric,
            (
                _criterion_result(CRITERION_DURABLE, RubricOutcome.MET),
                _criterion_result(CRITERION_COORDINATION, RubricOutcome.MET),
                _criterion_result("rubric:invented-criterion", RubricOutcome.MET),
            ),
        )
    assert unknown.value.code is ErrorCode.UNKNOWN_REFERENCE

    with pytest.raises(ContractValidationError) as repeated:
        aggregate_criterion_results(
            rubric,
            (
                _criterion_result(CRITERION_DURABLE, RubricOutcome.MET),
                _criterion_result(CRITERION_DURABLE, RubricOutcome.NOT_MET),
                _criterion_result(CRITERION_COORDINATION, RubricOutcome.MET),
            ),
        )
    assert repeated.value.code is ErrorCode.INVALID_DOCUMENT


def test_an_assessor_proposal_cannot_state_an_overall_grade() -> None:
    """The aggregate is a runtime result, so the model's proposal has no field for one."""
    proposal = AssessorProposal(
        criterion_results=(_criterion_result(CRITERION_DURABLE, RubricOutcome.MET),),
        feedback="The answer names the shared key and the atomic insert.",
    )

    assert "aggregate" not in AssessorProposal.model_fields
    assert "aggregate" not in proposal.model_dump()
    with pytest.raises(ValidationError):
        AssessorProposal.model_validate(
            {
                "criterion_results": [
                    _criterion_result(CRITERION_DURABLE, RubricOutcome.MET).model_dump()
                ],
                "feedback": "The answer names the shared key.",
                "aggregate": "met",
            }
        )


def test_the_projection_vocabulary_is_closed() -> None:
    """A projection reports one of exactly five states and no other word."""
    assert {state.value for state in ProjectionState} == {
        "demonstrated",
        "practising",
        "familiar",
        "needs_review",
        "unknown",
    }

    with pytest.raises(ValidationError):
        SkillProjection.model_validate(
            {
                "skill_id": SKILL_ID,
                "state": "confident",
                "scope": "written explanation only",
                "policy_version": "evidence-policy/v1",
                "watermark": 3,
            }
        )


def test_readiness_coverage_is_closed_over_adequate_partial_and_missing() -> None:
    """Readiness coverage has exactly the three values I4.05 reports."""
    assert {coverage.value for coverage in ReadinessCoverage} == {"adequate", "partial", "missing"}

    with pytest.raises(ValidationError):
        ReadinessReport(
            plan_id=PLAN_ID,
            plan_version=1,
            policy_version="evidence-policy/v1",
            watermark=3,
            items=(
                ReadinessItem.model_validate(
                    {
                        "requirement_id": REQUIREMENT_ID,
                        "priority": "essential",
                        "coverage": "mostly there",
                        "reason": "The evidence covers most of the requirement.",
                    }
                ),
            ),
        )


def test_a_projected_skill_is_demonstrated_only_with_evidence() -> None:
    """A promotion without an evidence record is exactly the false promotion T19 forbids."""
    with pytest.raises(ValidationError) as promoted:
        SkillProjection(
            skill_id=SKILL_ID,
            state=ProjectionState.DEMONSTRATED,
            scope="written explanation only",
            policy_version="evidence-policy/v1",
            watermark=2,
        )
    assert "demonstrated" in str(promoted.value)

    with pytest.raises(ValidationError) as unknown:
        SkillProjection(
            skill_id=SKILL_ID,
            state=ProjectionState.UNKNOWN,
            scope="written explanation only",
            policy_version="evidence-policy/v1",
            watermark=2,
            evidence_ids=(EVIDENCE_ID,),
        )
    assert "unknown" in str(unknown.value)

    projection = SkillProjection(
        skill_id=SKILL_ID,
        state=ProjectionState.DEMONSTRATED,
        scope="written explanation only",
        policy_version="evidence-policy/v1",
        watermark=2,
        evidence_ids=(EVIDENCE_ID,),
    )
    assert projection.state is ProjectionState.DEMONSTRATED


def test_an_unassessed_skill_projects_as_unknown_and_the_rest_keep_their_name() -> None:
    """The projection spells `not_assessed` as `unknown` and maps the other four unchanged."""
    for state in SkillState:
        projected = ProjectionState.for_skill_state(state)
        if state is SkillState.NOT_ASSESSED:
            assert projected is ProjectionState.UNKNOWN
        else:
            assert projected.value == state.value


def test_adequate_readiness_needs_evidence_and_missing_readiness_claims_none() -> None:
    """Coverage never upgrades without evidence, and a missing row cannot cite one."""
    adequate_without_evidence = {
        "requirement_id": REQUIREMENT_ID,
        "priority": "essential",
        "coverage": ReadinessCoverage.ADEQUATE.value,
        "reason": "The stored answers cover the requirement.",
    }
    with pytest.raises(ValidationError):
        ReadinessItem.model_validate(adequate_without_evidence)

    missing_with_evidence = {
        "requirement_id": REQUIREMENT_ID,
        "priority": "essential",
        "coverage": ReadinessCoverage.MISSING.value,
        "evidence_ids": [EVIDENCE_ID],
        "reason": "Nothing covers the requirement yet.",
    }
    with pytest.raises(ValidationError):
        ReadinessItem.model_validate(missing_with_evidence)


# -------------------------------------------------------------------------------------------------
# 5. The export: eight sections, three appendices, a hash, and no private bytes.
# -------------------------------------------------------------------------------------------------


def test_the_export_carries_the_eight_sections_and_the_three_appendices() -> None:
    """The export renders the eight sections and three appendices in their frozen order."""
    exported = _journey_export()

    assert tuple(entry.section for entry in exported.sections) == tuple(PlanSection)
    assert tuple(entry.appendix for entry in exported.appendices) == tuple(PlanAppendix)

    with pytest.raises(ValidationError) as missing:
        _journey_export(sections=_sections()[:-1])
    assert "eight named sections" in str(missing.value)

    reordered = (_sections()[1], _sections()[0], *_sections()[2:])
    with pytest.raises(ValidationError) as out_of_order:
        _journey_export(sections=reordered)
    assert "eight named sections" in str(out_of_order.value)

    with pytest.raises(ValidationError) as no_appendix:
        _journey_export(appendices=_appendices()[:-1])
    assert "three named appendices" in str(no_appendix.value)


def test_the_export_publishes_a_content_hash_over_its_markdown() -> None:
    """A published hash that does not describe the Markdown makes the export unreproducible."""
    with pytest.raises(ValidationError) as raised:
        _journey_export(content_hash="0" * 64)
    assert "content_hash" in str(raised.value)

    exported = _journey_export()
    assert exported.content_hash == content_hash_of(exported.markdown)


def test_the_export_cannot_represent_private_bytes_or_a_hiring_probability() -> None:
    """The export's field set is the whole artefact: no source text, URL of an employer, or odds."""
    assert set(JourneyExport.model_fields) == {
        "appendices",
        "content_hash",
        "markdown",
        "master_prompt",
        "plan_id",
        "plan_version",
        "schema_version",
        "sections",
        "source_manifest",
        "warnings",
    }
    assert set(SourceManifestEntry.model_fields) == {
        "access_state",
        "fetched_at",
        "locator",
        "objective_ids",
        "pack_ids",
        "publisher",
        "review",
        "reuse_policy",
        "schema_version",
        "snapshot_id",
        "title",
        "unresolved_facets",
        "version",
    }
    assert set(MasterPrompt.model_fields) == {
        "objective_ids",
        "schema_version",
        "source_snapshot_ids",
        "text",
    }
    forbidden = ("probability", "percentage", "confidence", "excerpt", "bytes", "contact", "email")
    published = {
        name
        for model in (JourneyExport, SourceManifestEntry, MasterPrompt)
        for name in model.model_fields
    }
    assert not [name for name in published if any(word in name for word in forbidden)]


def test_a_source_manifest_entry_refuses_content_it_may_not_carry() -> None:
    """An added excerpt or byte field is rejected rather than stored in the manifest."""
    payload = _source_entry().model_dump()
    payload["excerpt"] = "A permitted passage that must not be redistributed."

    with pytest.raises(ValidationError):
        SourceManifestEntry.model_validate(payload)


# -------------------------------------------------------------------------------------------------
# 6. The deletion receipt: counts and hashes, no private payload.
# -------------------------------------------------------------------------------------------------


def _receipt(**overrides: object) -> DeletionReceipt:
    """Build one synthetic journey deletion receipt.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A receipt whose hash describes its own contents unless an override breaks that.
    """
    counts = (
        DeletionCount(table="records", rows=12),
        DeletionCount(table="events", rows=4),
    )
    payload: dict[str, object] = {
        "target": DeletionTarget.JOURNEY,
        "journey_id": JOURNEY_ID,
        "counts": counts,
        "deleted_at": DELETED_AT,
        "receipt_hash": deletion_receipt_hash(
            target=DeletionTarget.JOURNEY,
            journey_id=JOURNEY_ID,
            counts=counts,
            deleted_at=DELETED_AT,
        ),
    }
    payload.update(overrides)
    return DeletionReceipt.model_validate(payload)


def test_a_deletion_receipt_counts_rows_and_verifies_its_own_hash() -> None:
    """The receipt publishes what was removed and a digest over exactly that."""
    receipt = _receipt()

    assert {count.table: count.rows for count in receipt.counts} == {
        "events": 4,
        "records": 12,
    }
    assert sum(count.rows for count in receipt.counts) == 16
    assert receipt.receipt_hash == deletion_receipt_hash(
        target=receipt.target,
        journey_id=receipt.journey_id,
        counts=receipt.counts,
        deleted_at=receipt.deleted_at,
    )
    assert (
        DeletionReceipt.build(
            target=DeletionTarget.JOURNEY,
            journey_id=JOURNEY_ID,
            counts=receipt.counts,
            deleted_at=DELETED_AT,
        ).receipt_hash
        == receipt.receipt_hash
    )


def test_a_tampered_deletion_receipt_no_longer_verifies() -> None:
    """An edited count with the old hash is refused, which is what makes the receipt evidence."""
    original = _receipt()

    with pytest.raises(ValidationError) as raised:
        DeletionReceipt.model_validate(
            {
                **original.model_dump(),
                "counts": [{"table": "records", "rows": 1}, {"table": "events", "rows": 4}],
            }
        )
    assert "receipt hash" in str(raised.value)


def test_a_deletion_receipt_and_its_counts_carry_no_private_payload() -> None:
    """The receipt's field set is counts, identifiers and a digest — never content."""
    assert set(DeletionReceipt.model_fields) == RECEIPT_FIELDS
    assert set(DeletionCount.model_fields) == {"rows", "schema_version", "table"}
    assert set(DeletionRequest.model_fields) == {
        "confirmed",
        "expected_version",
        "journey_id",
        "schema_version",
        "target",
    }


def test_a_deletion_request_cannot_be_unconfirmed_or_ambiguous() -> None:
    """Only a confirmed, unambiguous request is representable at all."""
    with pytest.raises(ValidationError):
        DeletionRequest.model_validate(
            {
                "target": DeletionTarget.JOURNEY,
                "journey_id": JOURNEY_ID,
                "expected_version": 2,
                "confirmed": False,
            }
        )

    with pytest.raises(ValidationError) as journey:
        DeletionRequest.model_validate(
            {"target": DeletionTarget.JOURNEY, "expected_version": 2, "confirmed": True}
        )
    assert "journey" in str(journey.value)

    with pytest.raises(ValidationError) as account:
        DeletionRequest(
            target=DeletionTarget.ACCOUNT,
            journey_id=JOURNEY_ID,
            expected_version=2,
            confirmed=True,
        )
    assert "account" in str(account.value)

    request = DeletionRequest(
        target=DeletionTarget.ACCOUNT,
        expected_version=2,
        confirmed=True,
    )
    assert request.confirmed is True


# -------------------------------------------------------------------------------------------------
# 7. Micro-USD arithmetic is integer-only, and unknown usage is never zero.
# -------------------------------------------------------------------------------------------------


def test_a_spend_record_never_carries_a_float_cost() -> None:
    """A fractional dollar or micro-USD figure is refused, so a ledger cannot mix units."""
    with pytest.raises(ValidationError):
        _spend(SpendBasis.REPORTED, cost_micro_usd=200.5)

    with pytest.raises(ValidationError):
        _spend(SpendBasis.REPORTED, input_tokens=1200.0)

    record = _spend(SpendBasis.REPORTED)
    assert isinstance(record.cost_micro_usd, int)


def test_unknown_usage_is_never_recorded_as_zero() -> None:
    """An unknown call records no figure at all, and a priced call always records its cost."""
    with pytest.raises(ValidationError) as zero_cost:
        _spend(SpendBasis.UNKNOWN, cost_micro_usd=0)
    assert "unknown" in str(zero_cost.value)

    with pytest.raises(ValidationError) as zero_tokens:
        _spend(SpendBasis.UNKNOWN, input_tokens=0)
    assert "unknown" in str(zero_tokens.value)

    unknown = _spend(SpendBasis.UNKNOWN)
    assert unknown.cost_micro_usd is None
    assert unknown.input_tokens is None
    assert unknown.output_tokens is None

    with pytest.raises(ValidationError):
        _spend(SpendBasis.REPORTED, cost_micro_usd=None)

    with pytest.raises(ValidationError):
        _spend(SpendBasis.ESTIMATED, output_tokens=None)


def test_micro_usd_pricing_is_exact_integer_arithmetic_that_rounds_up() -> None:
    """A token price converts to whole micro-USD, rounding up so a cap is never undercut."""
    assert (
        micro_usd_for_tokens(tokens=1_000_000, price_micro_usd_per_million_tokens=50_000) == 50_000
    )
    assert micro_usd_for_tokens(tokens=1, price_micro_usd_per_million_tokens=50_000) == 1
    assert micro_usd_for_tokens(tokens=0, price_micro_usd_per_million_tokens=50_000) == 0
    assert (
        micro_usd_for_tokens(tokens=2_000_000, price_micro_usd_per_million_tokens=170_000)
        == 340_000
    )
    assert isinstance(micro_usd_for_tokens(tokens=3, price_micro_usd_per_million_tokens=1), int)

    with pytest.raises(ValueError):
        micro_usd_for_tokens(tokens=-1, price_micro_usd_per_million_tokens=50_000)
    with pytest.raises(ValueError):
        micro_usd_for_tokens(tokens=10, price_micro_usd_per_million_tokens=-1)


def test_a_budget_balance_is_exact_and_refuses_a_charge_past_the_cap() -> None:
    """The balance is exactly cap minus spend, and a charge beyond it is a typed refusal."""
    budget = _budget(cap=30_000_000, spent=5_000_000)
    assert budget.remaining_micro_usd == 25_000_000
    assert budget.covers(25_000_000)
    assert not budget.covers(25_000_001)

    charged = budget.after_charge(1_000_000)
    assert charged.spent_micro_usd == 6_000_000
    assert charged.remaining_micro_usd == 24_000_000

    with pytest.raises(ContractValidationError) as raised:
        budget.after_charge(25_000_001)
    assert raised.value.code is ErrorCode.BUDGET_EXCEEDED

    with pytest.raises(ValidationError) as inconsistent:
        BudgetState(
            cap_micro_usd=30_000_000,
            spent_micro_usd=5_000_000,
            remaining_micro_usd=30_000_000,
        )
    assert "remaining" in str(inconsistent.value)

    with pytest.raises(ValidationError):
        BudgetState(cap_micro_usd=10, spent_micro_usd=11, remaining_micro_usd=0)


def test_a_live_smoke_report_pairs_its_status_with_the_spend_it_recorded() -> None:
    """A failed smoke names a cause, a complete one names none, and both stay inside the ledger."""
    spend = _spend(SpendBasis.REPORTED, cost_micro_usd=200)
    budget = _budget(spent=200)

    smoke = LiveSmokeResult(
        model=MODEL_ID,
        prompt_version="contract-probe/v1",
        status=OperationStatus.COMPLETE,
        spend=spend,
        budget=budget,
    )
    assert smoke.failures == ()

    with pytest.raises(ValidationError) as failed:
        LiveSmokeResult(
            model=MODEL_ID,
            prompt_version="contract-probe/v1",
            status=OperationStatus.FAILED,
            spend=spend,
            budget=budget,
        )
    assert "failed" in str(failed.value)

    with pytest.raises(ValidationError) as over_spend:
        LiveSmokeResult(
            model=MODEL_ID,
            prompt_version="contract-probe/v1",
            status=OperationStatus.COMPLETE,
            spend=_spend(SpendBasis.REPORTED, cost_micro_usd=500),
            budget=_budget(spent=200),
        )
    assert "ledger" in str(over_spend.value)


def test_an_optimization_report_promotes_only_a_variant_it_evaluated() -> None:
    """Integer case counts describe the run, and a promotion must be one the run measured."""
    baseline = PromptVariantResult(
        variant=PromptVariant(
            version="assessor/v1", label="baseline", description="Current prompt."
        ),
        cases=6,
        passed=4,
        spend_micro_usd=1_000,
    )
    candidate = PromptVariantResult(
        variant=PromptVariant(
            version="assessor/v2", label="candidate", description="Rubric first."
        ),
        cases=6,
        passed=6,
        spend_micro_usd=1_200,
    )

    report = PromptOptimizationReport(
        baseline=baseline,
        candidates=(candidate,),
        promoted=candidate.variant,
        decision="The candidate passed every labelled case, so it is promoted.",
        budget=_budget(spent=2_200),
    )
    assert report.promoted is not None

    with pytest.raises(ValidationError) as unmeasured:
        PromptOptimizationReport(
            baseline=baseline,
            candidates=(candidate,),
            promoted=PromptVariant(
                version="assessor/v3", label="unmeasured", description="Never ran."
            ),
            decision="The unmeasured prompt is promoted.",
            budget=_budget(spent=2_200),
        )
    assert "not evaluated" in str(unmeasured.value)

    with pytest.raises(ValidationError):
        PromptVariantResult(
            variant=candidate.variant,
            cases=6,
            passed=7,
            spend_micro_usd=1_200,
        )


# -------------------------------------------------------------------------------------------------
# The remaining plan §7.1 shapes: proposal keys, lesson pins, turns and manifests, revisions.
# -------------------------------------------------------------------------------------------------


def _proposal(**overrides: object) -> PlanProposal:
    """Build a synthetic planner proposal for one objective and one activity.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid proposal whose references all resolve.
    """
    payload: dict[str, object] = {
        "objectives": (
            ProposedObjective(
                key="o1",
                target_id=SKILL_ID,
                observable_action="Explains why two instances cannot both run the handler.",
                depth="explain and apply",
                essential=True,
                criteria=("Names the durable shared key.",),
            ),
        ),
        "activities": (
            ProposedActivity(
                key="a1",
                title="Explain cross-instance idempotency",
                activity_type="written explanation",
                objective_keys=("o1",),
                minutes=90,
                deliverable="A written explanation of the shared key and atomic insert.",
                rationale="Closes the gap the reviewed requirement records.",
                rubric=ProposedRubric(
                    id=RUBRIC_ID,
                    version=RUBRIC_VERSION,
                    criteria=(_criterion(CRITERION_DURABLE),),
                ),
            ),
        ),
        "narratives": (
            PlanNarrative(
                section=PlanSection.PREPARATION_STRATEGY,
                text="Target the coordination gap first, then rehearse the explanation.",
            ),
        ),
    }
    payload.update(overrides)
    return PlanProposal.model_validate(payload)


def test_a_plan_proposal_resolves_every_key_it_references() -> None:
    """Proposal keys are call-scoped, so the proposal itself must resolve them."""
    proposal = _proposal()
    assert [objective.key for objective in proposal.objectives] == ["o1"]
    assert proposal.activities[0].objective_keys == ("o1",)

    with pytest.raises(ValidationError) as unknown_objective:
        _proposal(
            activities=(
                ProposedActivity(
                    key="a1",
                    title="Explain cross-instance idempotency",
                    activity_type="written explanation",
                    objective_keys=("o9",),
                    minutes=90,
                    deliverable="A written explanation.",
                    rationale="Closes the gap.",
                ),
            )
        )
    assert "does not declare" in str(unknown_objective.value)

    with pytest.raises(ValidationError) as self_dependency:
        ProposedActivity(
            key="a1",
            title="Explain cross-instance idempotency",
            activity_type="written explanation",
            objective_keys=("o1",),
            minutes=90,
            deliverable="A written explanation.",
            rationale="Closes the gap.",
            depends_on_keys=("a1",),
            rubric=None,
        )
    assert "depends_on_keys" in str(self_dependency.value)


def test_a_narrative_is_plain_prose_of_one_paragraph() -> None:
    """A narrative cannot open a Markdown block inside the derived document."""
    with pytest.raises(ValidationError) as raised:
        PlanNarrative(
            section=PlanSection.WEEKLY_ROADMAP,
            text="Eight weeks of study.\n## Invented heading",
        )
    assert "plain prose" in str(raised.value)


def test_a_generation_result_projects_its_own_plan_version() -> None:
    """The document, rubrics and schedule of one result describe the plan version it returns."""
    document = _plan_document()

    plan = PlanVersion.model_validate(
        {
            "id": PLAN_ID,
            "version": 1,
            "approval_state": "proposed",
            "input_versions": [{"kind": "job", "version": 1}],
            "objective_ids": [OBJECTIVE_ID],
            "weeks": [
                {
                    "week": 1,
                    "activities": [
                        {
                            "id": ACTIVITY_ID,
                            "title": "Explain cross-instance idempotency",
                            "activity_type": "written explanation",
                            "objective_ids": [OBJECTIVE_ID],
                            "minutes": 90,
                            "deliverable": (
                                "A written explanation of the shared key and atomic insert."
                            ),
                            "rationale": "Closes the gap the reviewed requirement records.",
                        }
                    ],
                }
            ],
            "week_capacity_minutes": [600],
        }
    )
    schedule = validate_schedule(plan, essential_objective_ids=(OBJECTIVE_ID,))
    result = PlanGenerationResult(
        plan=plan,
        proposal=_proposal(),
        rubrics=(_rubric(),),
        document=document,
        schedule=schedule,
    )
    assert result.document.plan_version == result.plan.version
    assert result.schedule.feasible is True
    assert result.schedule.complete is True

    with pytest.raises(ValidationError) as raised:
        PlanGenerationResult(
            plan=plan,
            proposal=_proposal(),
            rubrics=(_rubric(),),
            document=_plan_document().model_copy(update={"plan_version": 2}),
            schedule=schedule,
        )
    assert "document" in str(raised.value)


def test_a_lesson_citation_names_the_pack_version_the_lesson_pins() -> None:
    """A lesson cites only the pack version it was materialised from (LKRES §3, §7)."""
    pack = notebook.SourcePackRef(pack_id=PACK_ID, version=1)
    citation = notebook.Citation(
        pack_id=PACK_ID,
        pack_version=1,
        snapshot_id=SOURCE_ID,
        span_id=SPAN_ID,
        claim_start=0,
        claim_end=13,
        validation=notebook.CitationValidationState.VALIDATED,
    )

    lesson = notebook.Lesson(
        activity_id=ACTIVITY_ID,
        version=1,
        pack=pack,
        objective_id=OBJECTIVE_ID,
        objective_version=1,
        rubric_version=RUBRIC_VERSION,
        body="The shared key makes the retry safe.",
        exercise="Explain how two instances agree on one key.",
        citations=(citation,),
    )
    assert lesson.pack.version == 1

    with pytest.raises(ValidationError) as raised:
        notebook.Lesson(
            activity_id=ACTIVITY_ID,
            version=1,
            pack=pack,
            objective_id=OBJECTIVE_ID,
            objective_version=1,
            rubric_version=RUBRIC_VERSION,
            body="The shared key makes the retry safe.",
            exercise="Explain how two instances agree on one key.",
            citations=(citation.model_copy(update={"pack_version": 2}),),
        )
    assert "pack" in str(raised.value)


def _retrieval_manifest(**overrides: object) -> RetrievalManifest:
    """Build a synthetic retrieval manifest with one retained passage.

    Args:
        **overrides: Field values replacing the synthetic defaults.

    Returns:
        A valid manifest ranking one passage inside a default budget.
    """
    payload: dict[str, object] = {
        "query": "shared request key cross instance idempotency",
        "budget": ContextBudget(),
        "passages": (_manifest_passage(1),),
        "omissions": (),
        "retrieval_policy_version": "retrieval-policy/v1",
    }
    payload.update(overrides)
    return RetrievalManifest.model_validate(payload)


def test_a_retrieval_manifest_ranks_its_passages_and_fits_its_budget() -> None:
    """The manifest is a total ranking inside the turn's allotment, not a wish list."""
    manifest = _retrieval_manifest()
    assert manifest.passages[0].rank == 1
    assert sum(passage.tokens for passage in manifest.passages) <= manifest.budget.passage_tokens

    with pytest.raises(ValidationError) as rank:
        _retrieval_manifest(passages=(_manifest_passage(2),))
    assert "1..n" in str(rank.value)

    with pytest.raises(ValidationError) as budget:
        _retrieval_manifest(passages=(_manifest_passage(1, tokens=801),))
    assert "budget" in str(budget.value)

    with pytest.raises(ValidationError):
        ContextBudget(input_tokens=1_000, passage_tokens=800, graph_concept_tokens=400)


def test_a_tutor_turn_records_its_manifest_and_a_learner_turn_cannot() -> None:
    """Only the tutor's answer is grounded in retrieval, so only it carries citations."""
    learner = TutorTurn(
        session_id=SESSION_ID,
        index=1,
        role=TurnRole.LEARNER,
        text="Why does a process-local flag fail?",
        assistance=AssistanceLevel.UNASSISTED,
    )
    tutor = TutorTurn(
        session_id=SESSION_ID,
        index=2,
        role=TurnRole.TUTOR,
        text="Because the flag lives in one process.",
        assistance=AssistanceLevel.HINTS,
        manifest=_retrieval_manifest(),
    )
    assert learner.manifest is None
    assert tutor.manifest is not None

    with pytest.raises(ValidationError) as missing_manifest:
        TutorTurn(
            session_id=SESSION_ID,
            index=2,
            role=TurnRole.TUTOR,
            text="Because the flag lives in one process.",
            assistance=AssistanceLevel.UNASSISTED,
        )
    assert "manifest" in str(missing_manifest.value)


def test_a_study_session_draft_can_only_interrupt_tutor_text() -> None:
    """An interrupted stream is provisional tutor text, never a learner draft."""
    with pytest.raises(ValidationError) as raised:
        SessionDraft(role=TurnRole.LEARNER, text="Half-written answer", interrupted=True)
    assert "interrupted" in str(raised.value)

    session = StudySession(
        id=SESSION_ID,
        activity_id=ACTIVITY_ID,
        lesson_version=1,
        pack=notebook.SourcePackRef(pack_id=PACK_ID, version=1),
        status=StudySessionStatus.ACTIVE,
        draft=SessionDraft(role=TurnRole.LEARNER, text="Half-written answer"),
    )
    assert session.draft is not None
    assert session.last_turn is None


def test_a_tutor_proposal_cannot_cite_past_its_own_answer() -> None:
    """A claim span past the proposed answer could only be a fabricated citation."""
    proposal = TutorProposal(
        answer_text="The shared key makes the retry safe.",
        claim_citations=(notebook.ClaimCitation(span_id=SPAN_ID, claim_start=0, claim_end=13),),
    )
    assert len(proposal.answer_text) >= 13

    with pytest.raises(ValidationError) as raised:
        TutorProposal(
            answer_text="Short answer.",
            claim_citations=(
                notebook.ClaimCitation(span_id=SPAN_ID, claim_start=0, claim_end=100),
            ),
        )
    assert "answer" in str(raised.value)


def test_a_notebook_revision_advances_exactly_one_version() -> None:
    """One selection change is one new notebook version, so a gap hides nothing."""
    revision = NotebookSelectionRevision(
        journey_id=JOURNEY_ID,
        plan_id=PLAN_ID,
        plan_version=1,
        notebook_version=2,
        previous_version=1,
        selected_snapshot_ids=(SOURCE_ID,),
        reason="The learner selected the framework documentation.",
    )
    assert revision.previous_version == 1
    assert revision.notebook_version == 2

    with pytest.raises(ValidationError) as raised:
        NotebookSelectionRevision(
            journey_id=JOURNEY_ID,
            plan_id=PLAN_ID,
            plan_version=1,
            notebook_version=3,
            previous_version=1,
            reason="The learner selected the framework documentation.",
        )
    assert "advance" in str(raised.value)

    with pytest.raises(ValidationError):
        NotebookSelectionRevision(
            journey_id=JOURNEY_ID,
            plan_id=PLAN_ID,
            plan_version=1,
            notebook_version=2,
            previous_version=None,
            reason="The first revision must be version 1.",
        )


# -------------------------------------------------------------------------------------------------
# Acceptance: every new model is registered once, and the additive set moved no published byte.
# -------------------------------------------------------------------------------------------------


def test_every_model_in_the_i2_i4_modules_is_registered_exactly_once() -> None:
    """Every new contract published, and no v1 or v2 model was republished under a new name."""
    modules = (planning, notebook, assessment, export, live, deletion, research)
    discovered = {
        name
        for module in modules
        for name, value in inspect.getmembers(module, inspect.isclass)
        if inspect.isclass(value)
        and issubclass(value, StrictModel)
        and value is not StrictModel
        and value.__module__ == module.__name__
    }
    already_published = {
        target.__name__
        for schema_set in (schema_manifest.SCHEMA_V1_SET, schema_manifest.SCHEMA_V2_SET)
        for target in schema_set.exports
    }
    registered = {target.__name__ for target in schema_manifest.SCHEMA_I2_I4_SET.exports}
    # B5.04 publishes the source-deletion result from this deletion module, but in the v4 set: the
    # catalogue requires every I5 result to be a published document. It is registered exactly once,
    # just not here, so it is outside the I2–I4 comparison instead of inside it.
    later_published = {target.__name__ for target in schema_manifest.SCHEMA_I5_SET.exports}

    assert discovered - already_published - later_published == registered
    assert registered & already_published == set()
    assert len(registered) == len(schema_manifest.SCHEMA_I2_I4_SET.exports)


def test_the_i2_i4_set_publishes_beside_the_frozen_sets_and_moves_no_byte() -> None:
    """The new directory is additive: no v1 or v2 name or byte appears in it, and drift is clean."""
    v1_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V1_SET.exports
    }
    v2_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V2_SET.exports
    }
    v3_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_I2_I4_SET.exports
    }

    assert v3_names & v1_names == set()
    assert v3_names & v2_names == set()
    assert schema_manifest.SCHEMA_I2_I4_SET.version == 3
    assert schema_manifest.SCHEMA_I2_I4_SET.directory.name == "v3"
    for schema_set in schema_manifest.SCHEMA_SETS:
        assert schema_manifest.schema_drift(schema_set) == ()
    assert len(v1_names) == 48
    assert len(v2_names) == 4
    assert len(v3_names) == 53


def test_every_published_i2_i4_schema_is_committed_valid_json_with_a_recorded_hash() -> None:
    """Each new document is on disk, parses, and matches the manifest's recorded digest."""
    directory = schema_manifest.SCHEMA_I2_I4_SET.directory
    committed = sorted(path.name for path in directory.glob("*.json"))
    expected = sorted(
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_I2_I4_SET.exports
    )
    assert committed == expected

    entries = {
        entry.name: entry.sha256
        for entry in schema_manifest.manifest_entries()
        if entry.version == schema_manifest.SCHEMA_I2_I4_SET.version
    }
    assert set(entries) == set(expected)
    for name in committed:
        document = json.loads((directory / name).read_text(encoding="utf-8"))
        assert document["$schema"] == schema_manifest.JSON_SCHEMA_DIALECT
        payload = (directory / name).read_bytes()
        assert entries[name] == hashlib.sha256(payload).hexdigest()


def test_a_v1_or_v2_reader_cannot_receive_an_i2_i4_document_by_name() -> None:
    """Name selection is the compatibility rule: a v1 or v2 set has no I2–I4 file name."""
    for schema_set in (schema_manifest.SCHEMA_V1_SET, schema_manifest.SCHEMA_V2_SET):
        names = {schema_manifest.export_name(target) for target in schema_set.exports}
        assert "Rubric.json" not in names
        assert "JourneyExport.json" not in names
        assert "SkillProjection.json" not in names
    assert schema_manifest.export_name(Rubric) == "Rubric.json"
    assert not (schema_manifest.SCHEMA_V1_DIRECTORY / "Rubric.json").exists()
    assert not (schema_manifest.SCHEMA_V2_DIRECTORY / "Rubric.json").exists()


def test_the_i2_i4_schemas_are_readable_from_a_committed_path() -> None:
    """A consumer reads one new contract from its published directory, not a temporary export."""
    path = Path(schema_manifest.SCHEMA_I2_I4_SET.directory) / "Rubric.json"
    document = json.loads(path.read_text(encoding="utf-8"))

    assert document["additionalProperties"] is False
    assert "criteria" in document["properties"]
    assert document["properties"]["criteria"]["minItems"] == 1
