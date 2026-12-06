"""I3.07: citation validation against the turn's retrieval manifest, and the support verdict.

Every test proves one clause of the card, in the order the runtime applies it:

* a citation resolves only against what the turn retrieved: a passage that exists in the pack but is
  absent from the turn's manifest is refused as *not retrieved*, which the refusal words differently
  from a span *not found* in the citation set;
* the citation must belong to the pack version and the lesson version it is attached to, and the
  refusal names both versions, so a superseded lesson or pack version cannot be substituted;
* the span must resolve against the exact snapshot version the turn retrieved, and the offsets and
  excerpt must address the stored text exactly: an off-by-one span or a re-typed excerpt fails;
* a structurally valid citation may still be `unsupported` or `contradicts`: the verdict is recorded
  beside the structural result, never in place of it, and structural validity never implies
  entailment;
* exactly one bounded repair exists. A first attempt that fails structurally, or whose verdict is
  not `supported`, may be repaired once; a second failure yields the qualify-or-omit outcome, which
  keeps the answer, marks the claim unsupported and records the refusal rather than dropping the
  citation silently or inventing one;
* the verdict vocabulary is closed. An unknown verdict, a confidence score or a fabricated source
  reference is a typed refusal, not a nearest match;
* the answer text says which claims are qualified, and the validator records the verdict and the
  stored evidence it rested on without ever asserting that the passage proves the claim.

The data is the frozen `backend-01` scenario through D1's loader, plus the committed
`citation-support/v1` scripted responses through the offline `ScriptedGateway`. The committed
responses are the only source of a verdict in this module: every verdict a review records starts as
the text an asset holds, and the one test that needs a verdict about another claim derives it from
that recorded verdict by name rather than inventing one. Nothing here reads a clock, calls a model,
a search provider or the network.
"""

from __future__ import annotations

import inspect
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import PurePosixPath
from typing import Final, cast

import pytest

from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import SourceId, SpanId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationSupportStatus,
    CitationValidationState,
    ContextBudget,
    Lesson,
    LessonSourcePack,
    ManifestPassage,
    PassageOrigin,
    RetrievalManifest,
    SourcePackRef,
)
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceSnapshot,
    SourceSpan,
    normalise_source_text,
)
from roleward.engine.library.citations import (
    CitationCheck,
    CitationDisposition,
    CitationReview,
    CitationSupportRefusal,
    CitationValidationResult,
    CitationVerdict,
    SupportRefusalReason,
    SupportVerdict,
    answer_with_qualifications,
    parse_support_verdicts,
    review_citation,
    validate_citation,
)
from roleward.engine.ports.model_gateway import GenerationLimits
from roleward.engine.runtime.lesson import validate_lesson_citations

#: The frozen scenario this module checks; its directory name is its identity.
SCENARIO_ID: Final[str] = "backend-01"

#: The answer file the fixture citation's claim offsets address, keyed by file stem by the loader.
ANSWER_NAME: Final[str] = "independent-cross-instance"

#: The frozen identifiers the scenario carries. They are literals so a test never mints one, and
#: each is asserted against the loaded fixture below.
PACK_ID: Final[str] = "pack:01a24276-7600-71e9-a083-f9311c22d389"
SNAPSHOT_ID: Final[SourceId] = "source:01a24276-7600-71e9-a083-f933fd592533"
SPAN_REPLAY: Final[SpanId] = "span:01a24276-7600-71e9-a083-f932b7e2d623"
SPAN_SUPERSEDED: Final[SpanId] = "span:01a24276-7600-71e9-a083-f9600d24b1e2"

#: A well-formed span ID the scenario's citation set does not hold, for the not-found case.
MISSING_SPAN: Final[SpanId] = "span:0190f3a0-9104-7000-8000-000000000001"

#: A well-formed snapshot ID the scenario does not carry, for the manifest-identity case.
OTHER_SNAPSHOT_ID: Final[SourceId] = "source:0190f3a0-9101-7000-8000-000000000001"

#: Task slug of the committed verdict assets; its `v1` directory holds the three responses.
SUPPORT_TASK: Final[str] = "citation-support"

#: Retrieval-policy version recorded on every manifest here; the value is not under test.
RETRIEVAL_POLICY_VERSION: Final[str] = "retrieval-policy/1"

#: Per-call budget for the scripted gateway; the offline adapter never tokenises a fixture.
LIMITS: Final[GenerationLimits] = GenerationLimits(
    max_output_tokens=1_024, max_context_tokens=4_096
)


class VerdictEntry(StrictModel):
    """One verdict entry as the `citation-support/v1` prompt family records it.

    The asset pins the shape the runtime gate must read: the passage it judged, the claim exactly as
    it was given, the closed status and a rationale. It carries no identifier the runtime mints and
    no confidence field.

    Attributes:
        span_id: `span:<uuid7>` passage the claim was cited to.
        claim: The claim exactly as it was given for review.
        status: Closed support status; `supported`, `unsupported` or `contradictory`.
        rationale: Why the verdict follows, in the passage's own terms.
    """

    span_id: str
    claim: str
    status: CitationSupportStatus
    rationale: str


class CitationSupportProposal(StrictModel):
    """The recorded `supported` verdict for the frozen replay claim."""

    verdicts: tuple[VerdictEntry, ...]


class CitationSupportUnsupportedProposal(CitationSupportProposal):
    """Selector for the recorded `unsupported` verdict on a claim the passage never makes."""


class CitationSupportContradictoryProposal(CitationSupportProposal):
    """Selector for the recorded `contradictory` verdict on the withdrawn retention rule."""


@dataclass(frozen=True, slots=True)
class CitationCase:
    """The frozen `backend-01` citation case plus the records a citation is checked against.

    Attributes:
        pack: Validated pack version the fixture's citation was produced from.
        citation: The one committed citation `citations.json` freezes.
        claim_text: Answer text its claim offsets address.
        passages: Citation set keyed by span ID, as `citations.json` stores it.
        snapshots: Snapshot records keyed by snapshot ID.
        source_texts: Stored text of each snapshot, keyed by snapshot ID, line endings untouched.
    """

    pack: LessonSourcePack
    citation: Citation
    claim_text: str
    passages: Mapping[SpanId, SourceSpan]
    snapshots: Mapping[SourceId, SourceSnapshot]
    source_texts: Mapping[SourceId, str]

    def validate(
        self,
        *,
        citation: Citation | None = None,
        pack: LessonSourcePack | None = None,
        claim_text: str | None = None,
        passages: Mapping[SpanId, SourceSpan] | None = None,
        snapshots: Mapping[SourceId, SourceSnapshot] | None = None,
        source_texts: Mapping[SourceId, str] | None = None,
        manifest: RetrievalManifest | None = None,
        lesson: Lesson | None = None,
    ) -> CitationValidationResult:
        """Check one variation, defaulting every unset record to the fixture's own.

        Args:
            citation: Replacement citation, or `None` for the fixture's.
            pack: Replacement pack, or `None` for the fixture's.
            claim_text: Replacement claim text, or `None` for the fixture's.
            passages: Replacement citation set, or `None` for the fixture's.
            snapshots: Replacement snapshot records, or `None` for the fixture's.
            source_texts: Replacement stored texts, or `None` for the fixture's.
            manifest: The turn's retrieval manifest, or `None` for "no manifest supplied".
            lesson: The lesson version being written, or `None` for no lesson pin.

        Returns:
            The validator's result for that variation.
        """
        return validate_citation(
            citation=self.citation if citation is None else citation,
            pack=self.pack if pack is None else pack,
            claim_text=self.claim_text if claim_text is None else claim_text,
            passages=self.passages if passages is None else passages,
            snapshots=self.snapshots if snapshots is None else snapshots,
            source_texts=self.source_texts if source_texts is None else source_texts,
            manifest=manifest,
            lesson=lesson,
        )


def _source_texts(scenario: ScenarioInputs) -> dict[SourceId, str]:
    """Map each fixture snapshot to the source file the scenario stored it from.

    Args:
        scenario: Loaded scenario. Its `sources` maps a source file's stem to decoded text, and each
            snapshot's locator names the file the text came from.

    Returns:
        Stored text per snapshot ID, with line endings untouched: the validator normalises them into
        the one offset space Engine Spec §3.2 defines.

    Raises:
        KeyError: If a snapshot's locator names a file the scenario does not carry, which means the
            fixture set is inconsistent rather than that a citation is wrong.
    """
    return {
        snapshot.id: scenario.sources[PurePosixPath(snapshot.locator).stem]
        for snapshot in scenario.snapshots
    }


def _retrieved(
    span_id: SpanId,
    *,
    rank: int,
    snapshot_id: SourceId = SNAPSHOT_ID,
    snapshot_version: int = 1,
    pack_id: str = PACK_ID,
    pack_version: int = 1,
) -> ManifestPassage:
    """Build one manifest entry for a passage the turn retrieved.

    Args:
        span_id: Passage the turn kept.
        rank: One-based position in the manifest's ranking.
        snapshot_id: Snapshot the passage was read from.
        snapshot_version: Exact snapshot version it was read from.
        pack_id: Pack the retrieval ran under.
        pack_version: Exact pack version the retrieval ran under.

    Returns:
        The entry, with a token share inside the passage allotment and a stated rank reason.
    """
    return ManifestPassage(
        span_id=span_id,
        snapshot_id=snapshot_id,
        snapshot_version=snapshot_version,
        pack_id=pack_id,
        pack_version=pack_version,
        origin=PassageOrigin.PACK,
        rank=rank,
        tokens=100,
        reason="the frozen pack's passage matched the query and fits the passage allotment",
    )


def _manifest(*entries: ManifestPassage) -> RetrievalManifest:
    """Build the retrieval manifest a tutor turn records for the passages it kept.

    Args:
        entries: Kept passages, in the order they were ranked.

    Returns:
        The validated manifest with the given ranking, no omissions and the frozen budget.
    """
    return RetrievalManifest(
        query="what happens when a request key is retried?",
        budget=ContextBudget(),
        passages=tuple(entries),
        omissions=(),
        retrieval_policy_version=RETRIEVAL_POLICY_VERSION,
    )


def _turn_manifest(*spans: SpanId) -> RetrievalManifest:
    """Build a turn manifest that retrieved exactly the named passages, in the given order.

    Args:
        spans: Passages the turn kept, in rank order.

    Returns:
        The manifest, ranked 1..len(spans).
    """
    return _manifest(
        *(_retrieved(span_id, rank=position) for position, span_id in enumerate(spans, start=1))
    )


@pytest.fixture(scope="module")
def case() -> CitationCase:
    """Build the frozen `backend-01` citation case through D1's loader.

    Returns:
        The validated pack, its one citation, the claim text it addresses and the records the
        validator checks against.

    Raises:
        AssertionError: If the frozen fixture no longer carries the identifiers this module names.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.pack is not None, "backend-01 must carry pack.json"
    assert len(scenario.citations) == 1, "backend-01 freezes exactly one committed citation"
    pack = LessonSourcePack.model_validate(scenario.pack)
    assert pack.id == PACK_ID
    assert set(scenario.passages) == {SPAN_REPLAY, SPAN_SUPERSEDED}
    assert SNAPSHOT_ID in pack.selected_snapshot_ids
    return CitationCase(
        pack=pack,
        citation=scenario.citations[0],
        claim_text=scenario.answers[ANSWER_NAME],
        passages=dict(scenario.passages),
        snapshots={snapshot.id: snapshot for snapshot in scenario.snapshots},
        source_texts=_source_texts(scenario),
    )


def _recorded(
    schema: type[StrictModel], *, manifest: RetrievalManifest
) -> tuple[SupportVerdict, ...]:
    """Read one committed verdict response through the scripted gateway and the payload gate.

    Args:
        schema: Recorded proposal model whose name selects the response asset.
        manifest: The turn's manifest, which bounds the spans a verdict may name.

    Returns:
        The verdicts the runtime accepted, exactly as the committed asset recorded them.
    """
    result = ScriptedGateway().generate(
        SUPPORT_TASK, "synthetic citation review context", schema, LIMITS
    )
    payload = cast("Mapping[str, object]", result.output.model_dump(mode="json"))
    return parse_support_verdicts(payload, manifest=manifest)


@dataclass(frozen=True, slots=True)
class RecordedVerdicts:
    """The three verdicts the committed `citation-support/v1` assets record.

    Each field is one asset's verdict exactly as the runtime gate accepted it, so a test never mints
    a verdict by hand: the recorded asset is the only verdict source this module uses.

    Attributes:
        supported: The `supported` verdict on the frozen replay claim.
        unsupported: The `unsupported` verdict on a claim the replay passage never makes.
        contradicts: The `contradictory` verdict on the withdrawn retention rule.
    """

    supported: SupportVerdict
    unsupported: SupportVerdict
    contradicts: SupportVerdict


@pytest.fixture(scope="module")
def both_retrieved() -> RetrievalManifest:
    """Return the manifest of a turn that retrieved both frozen passages.

    Returns:
        The manifest naming the replay passage first and the withdrawn revision second.
    """
    return _turn_manifest(SPAN_REPLAY, SPAN_SUPERSEDED)


def _one_verdict(schema: type[StrictModel], *, manifest: RetrievalManifest) -> SupportVerdict:
    """Read one committed asset and return the single verdict it records.

    Args:
        schema: Recorded proposal model whose name selects the response asset.
        manifest: The turn's manifest, which bounds the spans a verdict may name.

    Returns:
        The one verdict the asset recorded.

    Raises:
        AssertionError: If the asset records more or fewer than one verdict, which would change
            what this module proves.
    """
    recorded = _recorded(schema, manifest=manifest)
    assert len(recorded) == 1, "each citation-support asset records one verdict"
    return recorded[0]


@pytest.fixture(scope="module")
def recorded(both_retrieved: RetrievalManifest) -> RecordedVerdicts:
    """Load the three committed verdicts through the scripted gateway and the payload gate.

    Args:
        both_retrieved: The manifest naming both frozen passages.

    Returns:
        The `supported`, `unsupported` and `contradictory` verdicts the assets record.
    """
    return RecordedVerdicts(
        supported=_one_verdict(CitationSupportProposal, manifest=both_retrieved),
        unsupported=_one_verdict(CitationSupportUnsupportedProposal, manifest=both_retrieved),
        contradicts=_one_verdict(CitationSupportContradictoryProposal, manifest=both_retrieved),
    )


def _citation_over(
    claim: str,
    *,
    span_id: SpanId,
    snapshot_id: SourceId = SNAPSHOT_ID,
    pack_version: int = 1,
) -> Citation:
    """Build a citation whose claim span is the whole of one claim text.

    Args:
        claim: Claim text the citation annotates; the span covers it exactly.
        span_id: Passage the claim is cited to.
        snapshot_id: Snapshot the passage belongs to.
        pack_version: Exact pack version the citation pins.

    Returns:
        The citation proposal, structurally unvalidated until the validator runs.
    """
    return Citation(
        pack_id=PACK_ID,
        pack_version=pack_version,
        snapshot_id=snapshot_id,
        span_id=span_id,
        claim_start=0,
        claim_end=len(claim),
        support=None,
        validation=CitationValidationState.VALIDATED,
    )


def _lesson(pack: LessonSourcePack, *, version: int, citation: Citation) -> Lesson:
    """Build one lesson version whose citation set pins that version's pack.

    Args:
        pack: Pack version the lesson pins.
        version: Lesson version to build.
        citation: Citation belonging to that lesson version.

    Returns:
        The lesson contract record, with the scenario's claim text as its body.
    """
    return Lesson(
        activity_id=pack.activity_id,
        version=version,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        objective_id=pack.objective_id,
        objective_version=pack.objective_version,
        rubric_version="1",
        body="A request key makes a retried write safe to repeat.",
        exercise="Play out a duplicate request that arrives after the first one was stored.",
        citations=(citation,),
    )


def test_a_citation_resolves_against_the_turn_retrieval_manifest(case: CitationCase) -> None:
    """The frozen citation resolves, and the detail says retrieval was checked for this turn."""
    manifest = _manifest(_retrieved(SPAN_REPLAY, rank=1))

    result = case.validate(manifest=manifest)

    assert result.outcome is CitationValidationState.VALIDATED
    assert result.check is None
    assert "retrieved for this turn" in result.detail
    assert "does not imply semantic support" in result.detail


def test_a_pack_passage_not_retrieved_this_turn_is_refused_as_not_retrieved(
    case: CitationCase,
) -> None:
    """A passage the pack holds but this turn never retrieved is refused, and by name."""
    # The passage exists in the pack's citation set and the pack selected its snapshot, so the only
    # reason the citation fails is that the turn's manifest did not retrieve it.
    assert SPAN_REPLAY in case.passages
    assert case.passages[SPAN_REPLAY].snapshot_id in case.pack.selected_snapshot_ids

    result = case.validate(manifest=_turn_manifest(SPAN_SUPERSEDED))

    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.NOT_RETRIEVED
    assert "not retrieved" in result.detail
    assert "not found" not in result.detail


def test_a_span_absent_from_the_citation_set_is_refused_as_not_found(case: CitationCase) -> None:
    """A span the pack does not hold is a different refusal from one it did not retrieve."""
    missing = case.citation.model_copy(update={"span_id": MISSING_SPAN})

    result = case.validate(citation=missing, manifest=_turn_manifest(SPAN_REPLAY))

    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.SPAN_EXISTS
    assert "not found" in result.detail
    assert "not retrieved" not in result.detail


def test_a_citation_pinned_to_another_pack_version_names_both_versions(
    case: CitationCase,
) -> None:
    """A citation of another pack version is refused and the detail names both versions."""
    other = case.citation.model_copy(update={"pack_version": 2})

    result = case.validate(citation=other, manifest=_turn_manifest(SPAN_REPLAY))

    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.PACK_VERSION
    assert "version 2" in result.detail
    assert f"is version {case.pack.version}" in result.detail


def test_a_citation_from_a_superseded_lesson_version_names_both_versions(
    case: CitationCase,
) -> None:
    """A citation stored for lesson version 1 cannot be attached to lesson version 2."""
    second_pack = case.pack.model_copy(update={"version": 2})
    first = _lesson(case.pack, version=1, citation=case.citation)
    second = _lesson(
        second_pack,
        version=2,
        citation=case.citation.model_copy(update={"pack_version": 2}),
    )

    # The stored citation still resolves against the lesson version it belongs to.
    still_valid = case.validate(citation=first.citations[0], lesson=first)
    assert still_valid.outcome is CitationValidationState.VALIDATED

    refused = validate_citation(
        citation=first.citations[0],
        pack=second_pack,
        claim_text=case.claim_text,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=_turn_manifest(SPAN_REPLAY),
        lesson=second,
    )

    assert refused.outcome is CitationValidationState.UNSUPPORTED
    assert refused.check is CitationCheck.LESSON_VERSION
    assert "lesson version 2" in refused.detail
    assert f"version {first.citations[0].pack_version}" in refused.detail
    assert f"version {second.pack.version}" in refused.detail


def test_an_off_by_one_span_or_a_retyped_excerpt_is_refused(case: CitationCase) -> None:
    """A shifted span or a re-typed excerpt of the same width does not equal the stored slice."""
    manifest = _turn_manifest(SPAN_REPLAY)
    span = case.passages[SPAN_REPLAY]

    shifted = {**case.passages, SPAN_REPLAY: span.model_copy(update={"start": span.start + 1})}
    shifted_result = case.validate(passages=shifted, manifest=manifest)
    assert shifted_result.check is CitationCheck.EXCERPT

    replacement = "Y" if span.excerpt.endswith("X") else "X"
    retyped = {
        **case.passages,
        SPAN_REPLAY: span.model_copy(update={"excerpt": span.excerpt[:-1] + replacement}),
    }
    retyped_result = case.validate(passages=retyped, manifest=manifest)
    assert retyped_result.check is CitationCheck.EXCERPT

    text_length = len(normalise_source_text(case.source_texts[SNAPSHOT_ID]))
    beyond = {
        **case.passages,
        SPAN_REPLAY: span.model_copy(update={"end": text_length + 1}),
    }
    beyond_result = case.validate(passages=beyond, manifest=manifest)
    assert beyond_result.check is CitationCheck.OFFSETS


def test_the_snapshot_version_must_be_the_one_the_turn_retrieved(case: CitationCase) -> None:
    """A refreshed snapshot no longer resolves the citation the turn retrieved from version 1."""
    refreshed = {
        **case.snapshots,
        SNAPSHOT_ID: case.snapshots[SNAPSHOT_ID].model_copy(update={"version": 2}),
    }

    result = case.validate(
        snapshots=refreshed,
        manifest=_manifest(_retrieved(SPAN_REPLAY, rank=1)),
    )

    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.MANIFEST_SNAPSHOT
    assert "version 1" in result.detail
    assert "version 2" in result.detail


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (_retrieved(SPAN_REPLAY, rank=1, pack_version=2), CitationCheck.MANIFEST_PACK),
        (_retrieved(SPAN_REPLAY, rank=1, snapshot_version=2), CitationCheck.MANIFEST_SNAPSHOT),
    ],
)
def test_a_manifest_recorded_under_another_version_names_both_versions(
    case: CitationCase, entry: ManifestPassage, expected: CitationCheck
) -> None:
    """A manifest from another pack or snapshot version cannot ground the citation."""
    result = case.validate(manifest=_manifest(entry))

    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is expected
    assert "version 2" in result.detail
    assert "version 1" in result.detail


def test_a_manifest_recorded_for_another_snapshot_names_both_snapshots(
    case: CitationCase,
) -> None:
    """A manifest entry for another snapshot is not the passage the citation names."""
    result = case.validate(
        manifest=_manifest(_retrieved(SPAN_REPLAY, rank=1, snapshot_id=OTHER_SNAPSHOT_ID))
    )

    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.MANIFEST_SNAPSHOT
    assert OTHER_SNAPSHOT_ID in result.detail
    assert SNAPSHOT_ID in result.detail


def test_the_recorded_verdicts_are_the_three_lkres_judgements(
    recorded: RecordedVerdicts, both_retrieved: RetrievalManifest
) -> None:
    """The committed assets record one judgement of each kind on the frozen passages."""
    assert recorded.supported.verdict is CitationVerdict.SUPPORTED
    assert recorded.supported.span_id == SPAN_REPLAY
    assert recorded.unsupported.verdict is CitationVerdict.UNSUPPORTED
    assert recorded.unsupported.span_id == SPAN_REPLAY
    assert recorded.contradicts.verdict is CitationVerdict.CONTRADICTS
    assert recorded.contradicts.span_id == SPAN_SUPERSEDED
    assert {
        verdict.verdict
        for verdict in (recorded.supported, recorded.unsupported, recorded.contradicts)
    } == set(CitationVerdict)
    # Each recorded claim is different, so a verdict cannot be stretched onto another claim.
    assert len({verdict.claim for verdict in (recorded.supported, recorded.unsupported)}) == 2


def test_a_structurally_valid_citation_may_be_unsupported_or_contradicts(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """The verdict is recorded beside the structural result and never replaces it."""
    supported = recorded.supported
    replay = review_citation(
        citation=_citation_over(supported.claim, span_id=SPAN_REPLAY),
        pack=case.pack,
        claim_text=supported.claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(supported,),
    )
    assert replay.disposition is CitationDisposition.SUPPORTED
    assert replay.citation is not None
    assert replay.citation.support is CitationSupportStatus.SUPPORTED
    assert replay.citation.validation is CitationValidationState.VALIDATED
    assert replay.evidence == case.passages[SPAN_REPLAY].excerpt
    assert replay.attempts[-1].outcome is CitationValidationState.VALIDATED
    assert replay.qualification is None

    unsupported = recorded.unsupported
    refused_support = review_citation(
        citation=_citation_over(unsupported.claim, span_id=SPAN_REPLAY),
        pack=case.pack,
        claim_text=unsupported.claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(unsupported,),
    )
    assert refused_support.disposition is CitationDisposition.QUALIFIED
    assert refused_support.citation is not None
    assert refused_support.citation.support is CitationSupportStatus.UNSUPPORTED
    assert refused_support.citation.validation is CitationValidationState.VALIDATED
    assert refused_support.verdict is CitationVerdict.UNSUPPORTED
    assert refused_support.attempts[-1].outcome is CitationValidationState.VALIDATED
    assert refused_support.qualification is not None
    assert "unsupported" in refused_support.qualification

    contradicts = recorded.contradicts
    contradicted = review_citation(
        citation=_citation_over(contradicts.claim, span_id=SPAN_SUPERSEDED),
        pack=case.pack,
        claim_text=contradicts.claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(contradicts,),
    )
    assert contradicted.disposition is CitationDisposition.QUALIFIED
    assert contradicted.citation is not None
    assert contradicted.citation.support is CitationSupportStatus.CONTRADICTORY
    assert contradicted.verdict is CitationVerdict.CONTRADICTS
    assert contradicted.attempts[-1].outcome is CitationValidationState.VALIDATED
    assert contradicted.evidence == case.passages[SPAN_SUPERSEDED].excerpt
    assert contradicted.qualification is not None
    assert "conflict" in contradicted.qualification


def test_a_structural_failure_cannot_be_repaired_into_a_supported_citation(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """A supporting verdict never upgrades a citation that did not resolve."""
    supported = recorded.supported
    claim = supported.claim

    review = review_citation(
        citation=_citation_over(claim, span_id=SPAN_REPLAY, snapshot_id=OTHER_SNAPSHOT_ID),
        pack=case.pack,
        claim_text=claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(supported,),
        repair=_citation_over(claim, span_id=SPAN_REPLAY).model_copy(
            update={"claim_end": len(claim) + 5}
        ),
    )

    assert review.disposition is CitationDisposition.OMITTED
    assert review.citation is None
    assert review.verdict is None
    assert review.evidence is None
    assert review.repaired is True
    assert review.attempts[0].check is CitationCheck.SPAN_SNAPSHOT
    assert review.attempts[1].check is CitationCheck.CLAIM_SPAN
    assert review.qualification is not None
    assert "not presented as supported" in review.qualification
    answer = answer_with_qualifications(claim, (review,))
    assert answer.startswith(claim)
    assert "without a citation" in answer


def test_one_bounded_repair_recovers_a_citation_that_did_not_resolve(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """The single permitted repair turns a structural failure into a supported citation."""
    supported = recorded.supported
    claim = supported.claim
    too_long = _citation_over(claim, span_id=SPAN_REPLAY).model_copy(
        update={"claim_end": len(claim) + 5}
    )

    review = review_citation(
        citation=too_long,
        pack=case.pack,
        claim_text=claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(supported,),
        repair=_citation_over(claim, span_id=SPAN_REPLAY),
    )

    assert review.disposition is CitationDisposition.SUPPORTED
    assert review.repaired is True
    assert review.attempts[0].check is CitationCheck.CLAIM_SPAN
    assert review.attempts[1].outcome is CitationValidationState.VALIDATED
    assert review.citation is not None
    assert review.citation.span_id == SPAN_REPLAY
    assert review.citation.support is CitationSupportStatus.SUPPORTED


def test_a_third_attempt_cannot_be_expressed(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """The repair bound is structural: one repair parameter and at most two recorded attempts."""
    signature = inspect.signature(review_citation)
    assert "repair" in signature.parameters
    assert signature.parameters["repair"].default is None

    supported = recorded.supported
    claim = supported.claim
    review = review_citation(
        citation=_citation_over(claim, span_id=SPAN_REPLAY).model_copy(
            update={"claim_end": len(claim) + 5}
        ),
        pack=case.pack,
        claim_text=claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(supported,),
        repair=_citation_over(claim, span_id=SPAN_REPLAY).model_copy(
            update={"claim_start": 1, "claim_end": len(claim) + 5}
        ),
    )
    assert len(review.attempts) == 2
    assert review.disposition is CitationDisposition.OMITTED

    with pytest.raises(ValueError, match="one bounded repair"):
        CitationReview(
            proposal=review.proposal,
            citation=None,
            disposition=CitationDisposition.OMITTED,
            verdict=None,
            evidence=None,
            attempts=(review.attempts[0], review.attempts[1], review.attempts[1]),
            qualification=cast("str", review.qualification),
        )


def test_a_second_failure_qualifies_the_claim_and_keeps_its_citation(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """An unsupported claim survives the repair: the answer keeps it and its citation is kept."""
    claim = recorded.unsupported.claim
    proposal = _citation_over(claim, span_id=SPAN_REPLAY)

    review = review_citation(
        citation=proposal,
        pack=case.pack,
        claim_text=claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(recorded.unsupported,),
        repair=proposal,
    )

    assert review.disposition is CitationDisposition.QUALIFIED
    assert review.repaired is True
    assert review.citation is not None
    # The kept citation is the proposal's own passage: no repair invented one.
    assert review.citation.span_id == proposal.span_id
    assert review.citation.support is CitationSupportStatus.UNSUPPORTED
    assert review.qualification is not None
    assert f"[{proposal.claim_start}:{proposal.claim_end}]" in review.qualification
    answer = answer_with_qualifications(claim, (review,))
    assert answer.startswith(claim)
    assert review.qualification in answer
    assert "qualified" in answer

    # Without a repair the same claim is still kept and qualified, never dropped.
    single = review_citation(
        citation=proposal,
        pack=case.pack,
        claim_text=claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(recorded.unsupported,),
    )
    assert single.disposition is CitationDisposition.QUALIFIED
    assert single.repaired is False
    assert single.citation is not None


def test_a_claim_without_a_recorded_verdict_is_qualified_not_supported(
    case: CitationCase, both_retrieved: RetrievalManifest
) -> None:
    """No verdict means no support: the claim is qualified rather than presented as supported."""
    claim = case.citation.claim_slice(case.claim_text)
    proposal = _citation_over(claim, span_id=SPAN_REPLAY)

    review = review_citation(
        citation=proposal,
        pack=case.pack,
        claim_text=claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(),
    )

    assert review.disposition is CitationDisposition.QUALIFIED
    assert review.verdict is None
    assert review.citation is not None
    assert review.citation.support is None
    assert review.evidence == case.passages[SPAN_REPLAY].excerpt
    assert review.qualification is not None
    assert "no support verdict" in review.qualification


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("status", "likely", SupportRefusalReason.UNKNOWN_VERDICT),
        ("confidence", 0.82, SupportRefusalReason.CONFIDENCE_SCORE),
        ("score", 9137, SupportRefusalReason.CONFIDENCE_SCORE),
        (
            "snapshot_id",
            "source:0190f3a0-9101-7000-8000-000000000001",
            SupportRefusalReason.FABRICATED_SOURCE,
        ),
        ("source_url", "https://example.invalid/note", SupportRefusalReason.FABRICATED_SOURCE),
        ("trace", "kept", SupportRefusalReason.MALFORMED_VERDICT),
    ],
)
def test_a_payload_outside_the_closed_verdict_shape_is_refused(
    both_retrieved: RetrievalManifest,
    field: str,
    value: object,
    expected: SupportRefusalReason,
) -> None:
    """An unknown verdict, a confidence and a fabricated source are typed refusals."""
    result = ScriptedGateway().generate(
        SUPPORT_TASK, "synthetic citation review context", CitationSupportProposal, LIMITS
    )
    payload = cast("dict[str, object]", result.output.model_dump(mode="json"))
    entries = cast("list[dict[str, object]]", payload["verdicts"])
    entries[0][field] = value

    with pytest.raises(CitationSupportRefusal) as refused:
        parse_support_verdicts(payload, manifest=both_retrieved)

    assert refused.value.reason is expected
    # No payload text travels in the refusal detail (D-06).
    assert str(value) not in refused.value.detail


def test_a_verdict_for_a_passage_the_turn_did_not_retrieve_is_refused(
    both_retrieved: RetrievalManifest,
) -> None:
    """A verdict may only judge a span this turn's manifest recorded."""
    result = ScriptedGateway().generate(
        SUPPORT_TASK, "synthetic citation review context", CitationSupportProposal, LIMITS
    )
    payload = cast("Mapping[str, object]", result.output.model_dump(mode="json"))

    with pytest.raises(CitationSupportRefusal) as refused:
        parse_support_verdicts(payload, manifest=_turn_manifest(SPAN_SUPERSEDED))

    assert refused.value.reason is SupportRefusalReason.SPAN_MISMATCH
    # The same recorded verdict is accepted for the turn that did retrieve the passage.
    assert parse_support_verdicts(payload, manifest=both_retrieved)


def test_the_runtime_verdict_vocabulary_is_closed(
    both_retrieved: RetrievalManifest,
) -> None:
    """Exactly three runtime verdicts exist, and each maps onto one contract status."""
    assert {member.value for member in CitationVerdict} == {
        "supported",
        "unsupported",
        "contradicts",
    }
    assert {member.value for member in CitationSupportStatus} == {
        "supported",
        "unsupported",
        "contradictory",
    }
    assert CitationVerdict.parse("supported") is CitationVerdict.SUPPORTED
    assert CitationVerdict.parse("unsupported") is CitationVerdict.UNSUPPORTED
    assert CitationVerdict.parse("contradicts") is CitationVerdict.CONTRADICTS
    assert (
        CitationVerdict.from_support_status(CitationSupportStatus.CONTRADICTORY)
        is CitationVerdict.CONTRADICTS
    )
    for verdict in CitationVerdict:
        assert verdict.support_status in set(CitationSupportStatus)
    with pytest.raises(CitationSupportRefusal) as refused:
        CitationVerdict.parse("contradictory")
    assert refused.value.reason is SupportRefusalReason.UNKNOWN_VERDICT
    with pytest.raises(CitationSupportRefusal) as no_verdicts:
        parse_support_verdicts({"verdicts": []}, manifest=both_retrieved)
    assert no_verdicts.value.reason is SupportRefusalReason.MALFORMED_VERDICT


def test_a_verdict_that_judged_another_claim_is_refused(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """A judgement attaches to the claim it was given, never to a nearby one."""
    other_claim = "A request key is a client-supplied identifier."
    proposal = _citation_over(other_claim, span_id=SPAN_REPLAY)

    with pytest.raises(CitationSupportRefusal) as refused:
        review_citation(
            citation=proposal,
            pack=case.pack,
            claim_text=other_claim,
            passages=case.passages,
            snapshots=case.snapshots,
            source_texts=case.source_texts,
            manifest=both_retrieved,
            verdicts=(recorded.supported,),
        )

    assert refused.value.reason is SupportRefusalReason.CLAIM_MISMATCH
    assert f"[{proposal.claim_start}:{proposal.claim_end}]" in refused.value.detail


def test_the_answer_text_names_each_qualified_claim(
    case: CitationCase, both_retrieved: RetrievalManifest, recorded: RecordedVerdicts
) -> None:
    """The answer keeps every claim and states which of them are qualified."""
    supported = recorded.supported
    governed = review_citation(
        citation=_citation_over(supported.claim, span_id=SPAN_REPLAY),
        pack=case.pack,
        claim_text=supported.claim,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(supported,),
    )
    qualified_text = "Two instances agree through the stored outcome."
    qualified = review_citation(
        citation=_citation_over(qualified_text, span_id=SPAN_REPLAY),
        pack=case.pack,
        claim_text=qualified_text,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        manifest=both_retrieved,
        verdicts=(
            replace(recorded.supported, claim=qualified_text, verdict=CitationVerdict.UNSUPPORTED),
        ),
    )
    answer_text = f"{supported.claim}\n\n{qualified_text}"

    rendered = answer_with_qualifications(answer_text, (governed, qualified))

    assert rendered.startswith(answer_text)
    assert governed.qualification is None
    assert qualified.qualification is not None
    assert qualified.qualification in rendered
    assert f"[0:{len(qualified_text)}]" in rendered
    # An answer whose every claim is supported gains no qualification paragraph.
    assert answer_with_qualifications(supported.claim, (governed,)) == supported.claim


def test_a_lesson_materialisation_has_no_turn_manifest_and_says_so(case: CitationCase) -> None:
    """A lesson cites its pack's permitted passages and records that no turn was checked."""
    result = case.validate()

    assert result.outcome is CitationValidationState.VALIDATED
    assert "no retrieval manifest was supplied" in result.detail
    assert "retrieved for this turn" not in result.detail

    lesson = _lesson(case.pack, version=1, citation=case.citation)
    validated = validate_lesson_citations(
        lesson.citations,
        claim_text=case.claim_text,
        pack=case.pack,
        passages=case.passages,
        snapshots=case.snapshots,
        source_texts=case.source_texts,
        lesson=lesson,
    )

    assert validated[0].support is None
    assert validated[0].validation is CitationValidationState.VALIDATED


def test_an_unavailable_source_is_still_reported_as_unavailable(case: CitationCase) -> None:
    """Retrieval checks never reclassify a deleted source as a citation the model fabricated."""
    revoked = {
        **case.snapshots,
        SNAPSHOT_ID: case.snapshots[SNAPSHOT_ID].model_copy(
            update={"access_state": SourceAccessState.UNAVAILABLE}
        ),
    }

    result = case.validate(
        snapshots=revoked,
        source_texts={},
        manifest=_turn_manifest(SPAN_REPLAY),
    )

    assert result.outcome is CitationValidationState.UNAVAILABLE
    assert result.check is CitationCheck.SNAPSHOT_RETRIEVABLE
