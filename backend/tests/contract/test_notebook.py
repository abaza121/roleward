"""Learning-knowledge contract tests: packs, coverage, citations, runs and private notes.

E1 owns the LKRES §3 contract set. Four acceptance items are proven here, each by the tests named in
its docstring:

1. a `limited` or `blocked` pack requires its unresolved facets or reasons and an explanation, and a
   `ready` pack may carry none of them (LKRES §3, §4 step 8);
2. a citation may only cite a snapshot its own pack version selected, which one citation cannot see
   alone, so `validate_pack_citations` takes the pair (LKRES §3, §7);
3. a research run that measured nothing records `unknown=True` and no cost, never zeros (LKRES §9,
   T30);
4. a private note cannot be represented as evidence: its fields are unknown to B3's `Evidence`, its
   `note:` identifier cannot satisfy `EvidenceId`, and it has no method, assistance or
   claim-direction field (LKRES §3, §8).

The last two tests close finding F-04: the snapshot `locator`/`version` and the shared-entity and
relation `source_refs` that the specifications name but B2's task card did not require. Every source
in this file is a synthetic passage or identifier; nothing is fetched and no real content appears.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import schema_manifest
from roleward.engine.contracts.enums import CoverageState, RelationType
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.knowledge import (
    ContractValidationError,
    KnowledgeStatus,
    Relation,
    RelationBasis,
    Skill,
)
from roleward.engine.contracts.notebook import (
    SOURCE_POLICY_VERSION,
    Citation,
    CitationSupportStatus,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    LessonSourcePackStatus,
    NotebookNote,
    ResearchBudget,
    ResearchErrorState,
    ResearchRun,
    SourceAuthority,
    SourceEvaluation,
    SourceEvaluationDecision,
    SourcePackRef,
    unknown_usage,
    validate_pack_citations,
)
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    canonical_json_bytes,
    payload_content_hash,
)

#: Valid D-04 identifiers used by the synthetic fixtures.
SOURCE_ID = "source:0190f3a0-9000-7000-8000-abcdefabcdef"
OTHER_SOURCE_ID = "source:0190f3a0-9001-7000-8000-abcdefabcdef"
SPAN_ID = "span:0190f3a0-9002-7000-8000-abcdefabcdef"
PACK_ID = "pack:0190f3a0-9004-7000-8000-abcdefabcdef"
RUN_ID = "run:0190f3a0-9005-7000-8000-abcdefabcdef"
NOTE_ID = "note:0190f3a0-9006-7000-8000-abcdefabcdef"
ACTIVITY_ID = "activity:0190f3a0-9007-7000-8000-abcdefabcdef"
JOURNEY_ID = "journey:0190f3a0-9008-7000-8000-abcdefabcdef"
PLAN_ID = "plan:0190f3a0-9009-7000-8000-abcdefabcdef"
OBJECTIVE_ID = "objective:explain-lifetime-compatibility"
SKILL_ID = "skill:object-lifetime"

#: Synthetic answer text a citation's claim span addresses; no real material is quoted anywhere.
ANSWER_TEXT = "A singleton is created once per container and reused for that container's lifetime."

#: One engine-derived facet name, including a non-ASCII word so UTF-8 encoding is observable.
#:
#: A facet is a topic label derived from the objective (LKRES §4 step 1), not learner content.
FACET_TEXT = "durée de vie du conteneur"

#: The facet a `limited` pack leaves unresolved.
MISSING_FACET_TEXT = "framework-specific configuration validation"

#: A fixed fetch time, so the fixture snapshot is deterministic.
FETCHED_AT = datetime(2026, 12, 4, 13, 30, tzinfo=UTC)

#: Every field B3's `Evidence` needs beyond the ones a note already has.
EVIDENCE_SHAPED_FIELDS = {
    "skill_id": SKILL_ID,
    "scope": "explain container lifetime",
    "method": EvidenceMethod.WRITTEN_EXPLANATION.value,
    "claim_direction": EvidenceClaimDirection.SUPPORTS.value,
    "assistance_level": AssistanceLevel.UNASSISTED.value,
    "observed_at": "2026-12-04T13:30:00Z",
}


def _covered_facet() -> CoverageFacet:
    """Build the facet the synthetic pack covers with one passage.

    Returns:
        A `covered` facet naming exactly one synthetic passage (LKRES §3).
    """
    return CoverageFacet(facet=FACET_TEXT, status=CoverageState.COVERED, passage_ids=(SPAN_ID,))


def _missing_facet() -> CoverageFacet:
    """Build the facet the synthetic pack cannot cover.

    Returns:
        A `missing` facet naming no passage (LKRES §3).
    """
    return CoverageFacet(facet=MISSING_FACET_TEXT, status=CoverageState.MISSING)


def _coverage() -> CoverageReport:
    """Build one synthetic coverage report with a covered and a missing facet.

    Returns:
        A valid report that also carries an unresolved question, which is what a `limited` pack
        explains (LKRES §3).
    """
    return CoverageReport(
        facets=(_covered_facet(), _missing_facet()),
        unresolved_questions=("Confirm lifetime behaviour of the target framework version.",),
    )


def _pack_payload() -> dict[str, object]:
    """Build the wire payload of one `ready` pack, for validation-path tests.

    Returns:
        The JSON-mode dump of a valid pack, so a test can change one field and re-validate it.
    """
    return _pack().model_dump(mode="json")


def _pack(
    status: LessonSourcePackStatus = LessonSourcePackStatus.READY,
    *,
    selected: tuple[str, ...] = (SOURCE_ID,),
    unresolved_facets: tuple[str, ...] = (),
    reasons: tuple[str, ...] = (),
    explanation: str | None = None,
    version: int = 1,
) -> LessonSourcePack:
    """Build one synthetic lesson source pack.

    Args:
        status: Whether the pack may carry a lesson.
        selected: Snapshot identifiers the pack selected.
        unresolved_facets: Facets the pack could not resolve.
        reasons: Why the pack is not ready.
        explanation: Explanation a learner reads for a non-ready pack.
        version: Pack version every citation must name.

    Returns:
        A pack carrying synthetic values only.
    """
    return LessonSourcePack(
        id=PACK_ID,
        version=version,
        activity_id=ACTIVITY_ID,
        objective_id=OBJECTIVE_ID,
        objective_version=1,
        selected_snapshot_ids=selected,
        coverage=_coverage(),
        policy_version=SOURCE_POLICY_VERSION,
        status=status,
        unresolved_facets=unresolved_facets,
        reasons=reasons,
        explanation=explanation,
    )


def _limited_pack() -> LessonSourcePack:
    """Build the `limited` pack the citation tests cite from.

    Returns:
        A limited pack that selects `SOURCE_ID` and explains its missing facet (LKRES §4 step 8).
    """
    return _pack(
        LessonSourcePackStatus.LIMITED,
        unresolved_facets=(MISSING_FACET_TEXT,),
        explanation="Framework-specific validation is not covered by a permitted source.",
    )


def _citation(
    snapshot_id: str = SOURCE_ID,
    *,
    pack_version: int = 1,
    claim_start: int = 0,
    claim_end: int = 11,
    validation: CitationValidationState = CitationValidationState.VALIDATED,
) -> Citation:
    """Build one synthetic citation of the first two words of `ANSWER_TEXT`.

    Args:
        snapshot_id: Snapshot the cited passage belongs to.
        pack_version: Pack version the citation is valid against.
        claim_start: Zero-based offset of the claim's first code point.
        claim_end: Exclusive offset of the claim's last code point.
        validation: Runtime validation result.

    Returns:
        A citation carrying synthetic identifiers only.
    """
    return Citation(
        pack_id=PACK_ID,
        pack_version=pack_version,
        snapshot_id=snapshot_id,
        span_id=SPAN_ID,
        claim_start=claim_start,
        claim_end=claim_end,
        validation=validation,
    )


def _run(**overrides: object) -> ResearchRun:
    """Build one synthetic research run, with overrides applied last.

    Args:
        **overrides: Fields to replace, for example `usage` or `queries`.

    Returns:
        A bounded research run for one synthetic objective.
    """
    fields: dict[str, object] = {
        "id": RUN_ID,
        "objective_id": OBJECTIVE_ID,
        "objective_version": 1,
        "queries": ("container lifetime semantics",),
        "public_scope": "framework container lifetime semantics",
        "provider": "synthetic-fixture-search",
    }
    return ResearchRun.model_validate({**fields, **overrides})


def _note() -> NotebookNote:
    """Build one private synthetic notebook note.

    Returns:
        A note attached to a synthetic source and objective.
    """
    return NotebookNote(
        id=NOTE_ID,
        text="Re-read the container lifetime section before the next exercise.",
        source_id=SOURCE_ID,
        objective_id=OBJECTIVE_ID,
    )


def test_limited_pack_requires_an_unresolved_facet_or_reason_and_an_explanation() -> None:
    """Acceptance 1: a limited pack states the gap and explains it (LKRES §3, §4 step 8)."""
    with_facet = _pack(
        LessonSourcePackStatus.LIMITED,
        unresolved_facets=(MISSING_FACET_TEXT,),
        explanation="Framework-specific validation is uncovered.",
    )
    with_reason = _pack(
        LessonSourcePackStatus.LIMITED,
        reasons=("No permitted source states the framework-specific rule.",),
        explanation="The lesson can be delivered without the framework-specific rule.",
    )

    assert with_facet.status is LessonSourcePackStatus.LIMITED
    assert with_facet.unresolved_facets == (MISSING_FACET_TEXT,)
    assert with_reason.reasons == ("No permitted source states the framework-specific rule.",)


def test_blocked_pack_requires_an_unresolved_facet_or_reason_and_an_explanation() -> None:
    """Acceptance 1: a blocked pack must also name the gap and explain it (LKRES §4 step 8)."""
    pack = _pack(
        LessonSourcePackStatus.BLOCKED,
        selected=(),
        reasons=("No permitted source covers the objective.",),
        explanation="The lesson cannot be delivered responsibly without a permitted source.",
    )

    assert pack.status is LessonSourcePackStatus.BLOCKED
    assert pack.selected_snapshot_ids == ()
    assert pack.reasons


def test_limited_pack_with_no_reason_or_explanation_is_rejected() -> None:
    """Acceptance 1 and the quoted failure: a non-ready pack cannot be silent (LKRES §4 step 8)."""
    with pytest.raises(ValidationError, match="requires a non-empty explanation"):
        _pack(LessonSourcePackStatus.LIMITED)
    with pytest.raises(
        ValidationError, match="requires at least one unresolved facet or one reason"
    ):
        _pack(LessonSourcePackStatus.BLOCKED, explanation="Blocked.")


def test_ready_pack_must_not_carry_an_unresolved_facet_a_reason_or_an_explanation() -> None:
    """Acceptance 1: a ready pack states no gap, so it cannot contradict its own status."""
    assert _pack().explanation is None

    for gap in (
        {"unresolved_facets": [MISSING_FACET_TEXT]},
        {"reasons": ["A reason a ready pack cannot have."]},
        {"explanation": "An explanation a ready pack cannot have."},
    ):
        with pytest.raises(ValidationError, match="a ready pack carries no unresolved facet"):
            LessonSourcePack.model_validate({**_pack_payload(), **gap})


def test_pack_status_vocabulary_is_exactly_ready_limited_blocked() -> None:
    """The pack status is the LKRES §3 three-member vocabulary, in the specification's order."""
    assert [member.value for member in LessonSourcePackStatus] == ["ready", "limited", "blocked"]
    # The selection-policy placeholder is the LKRES §3 example value, owned by L2.
    assert SOURCE_POLICY_VERSION == "source-policy:v1"
    with pytest.raises(ValidationError):
        LessonSourcePack.model_validate({**_pack_payload(), "status": "partial"})


def test_coverage_facet_status_uses_the_closed_four_member_vocabulary() -> None:
    """Acceptance 2 shape: facet statuses are exactly B1's closed four (LKRES §3)."""
    assert [member.value for member in CoverageState] == [
        "covered",
        "partial",
        "missing",
        "conflicting",
    ]
    for status in CoverageState:
        passage_ids = (SPAN_ID,) if status is CoverageState.COVERED else ()
        facet = CoverageFacet(facet=FACET_TEXT, status=status, passage_ids=passage_ids)
        assert facet.status is status

    with pytest.raises(ValidationError):
        CoverageFacet.model_validate({"facet": FACET_TEXT, "status": "unknown"})


def test_covered_facet_requires_a_passage_and_missing_facet_requires_none() -> None:
    """Acceptance 2 shape: coverage is evidence-based, never a title match (LKRES §3)."""
    with pytest.raises(ValidationError, match="covered must name at least one matching passage"):
        CoverageFacet(facet=FACET_TEXT, status=CoverageState.COVERED)
    with pytest.raises(ValidationError, match="missing must name no passage"):
        CoverageFacet(facet=FACET_TEXT, status=CoverageState.MISSING, passage_ids=(SPAN_ID,))
    with pytest.raises(ValidationError, match="lists each matching passage once"):
        CoverageFacet(
            facet=FACET_TEXT, status=CoverageState.PARTIAL, passage_ids=(SPAN_ID, SPAN_ID)
        )


def test_coverage_report_states_one_status_per_facet() -> None:
    """LKRES §3 reports the status of each facet, so a repeated facet is ambiguous."""
    with pytest.raises(ValidationError, match="one status per facet"):
        CoverageReport(facets=(_covered_facet(), _covered_facet()))
    with pytest.raises(ValidationError):
        CoverageReport(facets=())


def test_citation_inside_its_pack_version_is_accepted_and_slices_its_claim() -> None:
    """Acceptance 2: a citation of a selected snapshot validates and addresses its claim span."""
    pack = _limited_pack()
    citation = _citation()

    assert validate_pack_citations(pack, (citation,)) is None
    assert citation.claim_slice(ANSWER_TEXT) == "A singleton"
    assert citation.support is None
    assert citation.validation is CitationValidationState.VALIDATED


def test_citation_to_a_snapshot_the_pack_version_did_not_select_is_rejected() -> None:
    """Acceptance 2 and the quoted failure: an unselected snapshot cannot be cited (LKRES §7)."""
    pack = _limited_pack()

    with pytest.raises(ContractValidationError, match="does not select") as caught:
        validate_pack_citations(pack, (_citation(OTHER_SOURCE_ID),))
    assert caught.value.code.value == "UNKNOWN_REFERENCE"
    assert OTHER_SOURCE_ID in str(caught.value)


def test_citation_from_another_pack_version_is_rejected() -> None:
    """LKRES §3 forbids reading new contents through an old citation's version."""
    pack = _limited_pack()

    with pytest.raises(ContractValidationError, match="validated against pack") as caught:
        validate_pack_citations(pack, (_citation(pack_version=2),))
    assert caught.value.code.value == "INVALID_DOCUMENT"


def test_citation_cannot_cite_an_empty_pack_selection() -> None:
    """A pack that selected nothing authorises no citation, which is the blocked-pack case."""
    with pytest.raises(ContractValidationError, match="does not select"):
        validate_pack_citations(_pack(selected=()), (_citation(),))


def test_citation_claim_span_must_be_non_empty_and_inside_the_claim_text() -> None:
    """LKRES §7 ties a citation to a claim, so an empty or out-of-range claim span is refused."""
    with pytest.raises(ValidationError, match="claim span must be non-empty"):
        _citation(claim_start=11, claim_end=11)
    with pytest.raises(ValidationError, match="claim span must be non-empty"):
        _citation(claim_start=12, claim_end=11)

    outside = _citation(claim_end=11)
    with pytest.raises(ContractValidationError, match="ends after the") as caught:
        outside.claim_slice(ANSWER_TEXT[:10])
    assert caught.value.code.value == "INVALID_DOCUMENT"
    # The claim text is learner content, so the message reports offsets and lengths only (D-06).
    assert "singleton" not in str(caught.value)


def test_citation_support_and_validation_vocabularies_are_the_lkres_members() -> None:
    """Every citation member comes from LKRES §5, §7 or §10, and support is never inferred."""
    assert [member.value for member in CitationSupportStatus] == [
        "supported",
        "unsupported",
        "contradictory",
    ]
    assert [member.value for member in CitationValidationState] == [
        "validated",
        "unsupported",
        "unavailable",
    ]

    contradictory = Citation.model_validate(
        {**_citation().model_dump(mode="json"), "support": "contradictory"}
    )
    assert contradictory.support is CitationSupportStatus.CONTRADICTORY
    # Structural validation is not entailment: a validated citation may carry no support value.
    assert _citation().support is None
    with pytest.raises(ValidationError):
        Citation.model_validate({**_citation().model_dump(mode="json"), "support": "entailed"})


def test_research_run_without_usage_is_unknown_not_zero() -> None:
    """Acceptance 3: omitting usage records an unknown run, never a zero-token or zero-cost one."""
    run = _run()

    assert run.usage.unknown is True
    assert run.usage.input_tokens is None
    assert run.usage.output_tokens is None
    assert run.usage.cost is None
    assert unknown_usage().cost is None

    payload = run.model_dump(mode="json")
    assert payload["usage"] == {
        "cost": None,
        "input_tokens": None,
        "output_tokens": None,
        "schema_version": 1,
        "unknown": True,
    }


def test_research_run_rejects_an_unknown_usage_that_reports_a_cost() -> None:
    """T30: unknown usage is never recorded as a zero or invented amount (LKRES §9)."""
    with pytest.raises(ValidationError, match="must not report a cost"):
        _run(usage={"input_tokens": None, "output_tokens": None, "cost": "0", "unknown": True})
    with pytest.raises(ValidationError, match="must report every usage figure"):
        _run(usage={"input_tokens": 10, "output_tokens": None, "cost": "0.00", "unknown": False})


def test_research_run_records_measured_usage_unchanged() -> None:
    """A fully reported run keeps its figures, so the unknown rule is not a blanket ban."""
    run = _run(
        usage={"input_tokens": 12, "output_tokens": 34, "cost": "0.0012", "unknown": False},
    )

    assert run.usage.unknown is False
    assert run.usage.input_tokens == 12
    assert run.usage.output_tokens == 34
    assert str(run.usage.cost) == "0.0012"


def test_research_run_defaults_are_the_lkres_provisional_limits() -> None:
    """The budget defaults transcribe LKRES §9 once, in exact integer units."""
    budget = ResearchBudget()

    assert budget.max_queries == 3
    assert budget.max_fetched_sources == 5
    assert budget.max_missing_topics == 3
    assert budget.max_results_per_query == 10
    assert budget.max_extracted_bytes_per_source == 2 * 1024 * 1024
    assert budget.max_fetch_seconds == 30
    with pytest.raises(ValidationError):
        ResearchBudget.model_validate_json('{"max_queries": 3.0}')
    with pytest.raises(ValidationError):
        ResearchBudget(max_fetch_seconds=0)


def test_research_run_cannot_issue_more_queries_than_its_budget() -> None:
    """LKRES §9 bounds a run, so a record cannot already exceed the budget it reports."""
    with pytest.raises(ValidationError, match="its budget allows"):
        _run(queries=("one", "two", "three", "four"), budget={"max_queries": 3})
    with pytest.raises(ValidationError, match="records each recoverable state once"):
        _run(error_states=("blocked", "blocked"))


def test_research_run_error_states_are_the_five_recoverable_lkres_states() -> None:
    """LKRES §9 names exactly five recoverable states; provider failure is one of them."""
    assert [member.value for member in ResearchErrorState] == [
        "limited",
        "needs_input",
        "budget_exhausted",
        "provider_unavailable",
        "blocked",
    ]

    run = _run(error_states=("provider_unavailable",), coverage_before=_coverage())
    assert run.error_states == (ResearchErrorState.PROVIDER_UNAVAILABLE,)
    assert run.coverage_before == _coverage()
    assert run.coverage_after is None


def test_note_cannot_be_validated_as_evidence() -> None:
    """Acceptance 4: a note is not an evidence record, on either path (LKRES §3, §8)."""
    note = _note()

    # The note's own payload: `Evidence` rejects its text and source fields as unknown.
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        Evidence.model_validate(note.model_dump())

    # Even a caller who supplies every evidence field cannot make it one: the note's own fields stay
    # unknown to `Evidence` and its identifier is outside the `evidence:` grammar.
    with pytest.raises(ValidationError) as caught:
        Evidence.model_validate({**note.model_dump(), **EVIDENCE_SHAPED_FIELDS})
    reported = str(caught.value)
    assert "Extra inputs are not permitted" in reported
    assert "evidence:" in reported


def test_note_identifier_cannot_become_an_evidence_identifier() -> None:
    """Acceptance 4: D-04 gives a note its own identifier space (LKRES §3; plan §17.2)."""
    note = _note()

    assert note.id.startswith("note:")
    with pytest.raises(ValidationError) as caught:
        Evidence.model_validate({**note.model_dump(), "id": note.id, **EVIDENCE_SHAPED_FIELDS})
    assert "String should match pattern" in str(caught.value)
    with pytest.raises(ValidationError):
        NotebookNote(id="evidence:0190f3a0-9010-7000-8000-abcdefabcdef", text="Not a note id.")


def test_note_carries_no_evidence_method_assistance_or_claim_direction() -> None:
    """Acceptance 4: the closed field set has no field an evidence judgement could use."""
    note_fields = set(NotebookNote.model_fields)
    evidence_only_fields = {"method", "assistance_level", "claim_direction"}

    assert note_fields == {"id", "text", "source_id", "objective_id", "schema_version"}
    assert evidence_only_fields.isdisjoint(note_fields)
    for absent in sorted(evidence_only_fields):
        assert not hasattr(_note(), absent)
    # The note keeps its text exactly as written and has no status or assessment field at all.
    assert _note().text.startswith("Re-read the container lifetime section")


def test_notebook_is_keyed_by_its_journey_and_plan_version() -> None:
    """No D-04 notebook prefix exists, so the notebook is keyed by journey and plan (F-03)."""
    notebook = LearningNotebook(
        journey_id=JOURNEY_ID,
        plan_id=PLAN_ID,
        plan_version=2,
        selected_snapshot_ids=(SOURCE_ID,),
        excluded_snapshot_ids=(OTHER_SOURCE_ID,),
        active_packs=(SourcePackRef(pack_id=PACK_ID, version=1),),
        note_ids=(NOTE_ID,),
    )

    assert "id" not in LearningNotebook.model_fields
    assert notebook.journey_id == JOURNEY_ID
    assert notebook.active_packs[0].version == 1
    assert notebook.note_ids == (NOTE_ID,)


def test_notebook_rejects_a_source_that_is_both_selected_and_excluded() -> None:
    """LKRES §6 keeps an explicitly deselected source excluded, so the two lists cannot overlap."""
    with pytest.raises(ValidationError, match="cannot select and exclude"):
        LearningNotebook(
            journey_id=JOURNEY_ID,
            plan_id=PLAN_ID,
            plan_version=1,
            selected_snapshot_ids=(SOURCE_ID,),
            excluded_snapshot_ids=(SOURCE_ID,),
        )


def test_notebook_rejects_two_versions_of_one_active_pack() -> None:
    """A notebook activates each pack once, so the active selection stays unambiguous (LKRES §3)."""
    with pytest.raises(ValidationError, match="activates each pack once"):
        LearningNotebook(
            journey_id=JOURNEY_ID,
            plan_id=PLAN_ID,
            plan_version=1,
            active_packs=(
                SourcePackRef(pack_id=PACK_ID, version=1),
                SourcePackRef(pack_id=PACK_ID, version=2),
            ),
        )


def test_source_evaluation_requires_reasons_and_a_closed_decision() -> None:
    """LKRES §3 records an authority, a relevance, a licence review, a decision and its reasons."""
    evaluation = SourceEvaluation(
        snapshot_id=SOURCE_ID,
        authority=SourceAuthority.PRIMARY,
        relevance="States container lifetime semantics for the target version.",
        applicable_technology_ids=("technology:dotnet-8",),
        licence_review_evidence="Permitted reuse recorded in the fixture manifest.",
        decision=SourceEvaluationDecision.ACCEPTED,
        reasons=("Primary source with the exact lifetime rule.",),
    )

    assert evaluation.decision is SourceEvaluationDecision.ACCEPTED
    assert [member.value for member in SourceEvaluationDecision] == [
        "accepted",
        "limited",
        "rejected",
        "pending_review",
    ]
    with pytest.raises(ValidationError):
        SourceEvaluation.model_validate({**evaluation.model_dump(), "decision": "approved"})
    with pytest.raises(ValidationError):
        SourceEvaluation.model_validate({**evaluation.model_dump(), "reasons": []})


def test_pack_and_citation_manifests_serialise_canonically() -> None:
    """E2's hash input: sorted keys, UTF-8 bytes and integers, through the existing encoder."""
    for model in (_limited_pack(), _citation()):
        payload = model.model_dump(mode="json")
        canonical = canonical_json_bytes(payload)
        # Key order in the mapping cannot change the bytes, because the encoder sorts keys.
        reversed_payload = dict(reversed(list(payload.items())))
        assert canonical == canonical_json_bytes(reversed_payload)
        # No insignificant whitespace between items or around a colon.
        text = canonical.decode("utf-8")
        assert ", " not in text
        assert '": ' not in text
        # A re-validated model hashes identically, so a round trip is hash-stable (LK-13).
        restored = type(model).model_validate_json(model.model_dump_json())
        assert payload_content_hash(payload) == payload_content_hash(
            restored.model_dump(mode="json")
        )

    pack = _limited_pack()
    pack_payload = pack.model_dump(mode="json")
    # Non-ASCII facet text stays UTF-8 in the bytes rather than becoming a \\u escape.
    assert FACET_TEXT.encode("utf-8") in canonical_json_bytes(pack_payload)
    assert isinstance(pack_payload["version"], int)
    assert isinstance(pack_payload["objective_version"], int)


def test_canonical_encoder_refuses_a_float_where_an_integer_is_meant() -> None:
    """No count or offset in a manifest is a float, so the existing encoder accepts the payload."""
    payload = _pack_payload()

    with pytest.raises(InvalidDocumentFailure, match="no floating-point value"):
        canonical_json_bytes({**payload, "version": 1.0})
    with pytest.raises(ValidationError):
        ResearchBudget.model_validate_json('{"max_extracted_bytes_per_source": 2097152.0}')


def test_notebook_contracts_are_registered_in_the_schema_manifest() -> None:
    """Every new model is exported, so a schema reader sees the same shapes."""
    exported = {schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_EXPORTS}

    assert {
        "Citation.json",
        "CoverageFacet.json",
        "CoverageReport.json",
        "LearningNotebook.json",
        "LessonSourcePack.json",
        "NotebookNote.json",
        "ResearchBudget.json",
        "ResearchRun.json",
        "SourceEvaluation.json",
        "SourcePackRef.json",
    } <= exported


def test_source_snapshot_carries_its_locator_and_version() -> None:
    """F-04: LKRES §3 and Engine Spec §3.1 name a snapshot locator and version, now modelled."""
    snapshot = SourceSnapshot(
        id=SOURCE_ID,
        version=3,
        kind="documentation",
        title="Synthetic container lifetime guide",
        locator="file:///synthetic/container-lifetime.md",
        access_state=SourceAccessState.AVAILABLE,
        reuse_policy=SourceReusePolicy.PERMITTED,
        extraction_status="extracted",
        content_hash="synthetic-content-hash-0002",
        fetched_at=FETCHED_AT,
        applicability=".NET 8",
        visibility=SourceVisibility.JOURNEY_PRIVATE,
    )
    payload = snapshot.model_dump()

    assert snapshot.locator.startswith("file:///synthetic/")
    assert snapshot.version == 3
    with pytest.raises(ValidationError):
        SourceSnapshot.model_validate({**payload, "version": 0})
    without_locator = {name: value for name, value in payload.items() if name != "locator"}
    with pytest.raises(ValidationError, match="Field required"):
        SourceSnapshot.model_validate(without_locator)


def test_shared_entities_and_relations_carry_optional_source_refs() -> None:
    """F-04: Engine Spec §3.1 gives entities and relations source refs; both stay optional."""
    skill = Skill(
        id=SKILL_ID,
        label="Object lifetime",
        definition="Reason about when a container creates and disposes an object",
        status=KnowledgeStatus.ACCEPTED,
        source_refs=(SOURCE_ID,),
    )
    relation = Relation(
        type=RelationType.RELATED_TO,
        from_id=SKILL_ID,
        to_id=SKILL_ID,
        basis=RelationBasis.EXPLICIT,
        status=KnowledgeStatus.ACCEPTED,
        source_refs=(SOURCE_ID,),
    )
    unsourced = Skill(
        id=SKILL_ID,
        label="Object lifetime",
        definition="Reason about when a container creates and disposes an object",
        status=KnowledgeStatus.PROPOSED,
    )

    assert skill.source_refs == (SOURCE_ID,)
    assert relation.source_refs == (SOURCE_ID,)
    assert unsourced.source_refs == ()
    with pytest.raises(ValidationError):
        Skill.model_validate({**skill.model_dump(), "source_refs": ["container-lifetime-guide"]})
