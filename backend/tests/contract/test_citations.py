"""Structural citation validation tests over the frozen `backend-01` fixture (E3, LK-05).

E3 implements only the structural half of LKRES §7 citation integrity: the citation names this
pack version, its span exists in the citation set and belongs to a snapshot the pack selected,
the passage offsets address the stored text with an excerpt that is exactly that slice, and the
claim span lands inside the answer. The semantic question — whether the passage entails the claim —
belongs to L3-02, and these tests prove the module does not answer it: `assert_semantic_support`
raises, and the result type has no field that could be read as support. Plan §15 records LK-05 as a
structural pass at I0 with the semantic half at L3-02.

Every input comes from the real scenario through D1's loader, so the positive case is the passage
and citation E2 froze rather than a locally invented pair. The loader exposes `pack.json` as parsed
JSON; it is validated here through E1's `LessonSourcePack`, which is contract validation of the
loaded document, not a second JSON parser. Each negative case changes one field of those records,
so every test names exactly one structural check and its outcome.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath
from typing import Final

import pytest

from roleward.dev.fixtures import ScenarioInputs, load_scenario
from roleward.engine.contracts.ids import SourceId, SpanId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    LessonSourcePack,
)
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceSnapshot,
    SourceSpan,
    normalise_source_text,
)
from roleward.engine.library.citations import (
    CitationCheck,
    CitationValidationResult,
    assert_semantic_support,
    validate_citation,
)

#: The frozen scenario this module checks; its directory name is its identity.
SCENARIO_ID: Final[str] = "backend-01"

#: The answer file the fixture citation's claim offsets address, keyed by file stem by the loader.
ANSWER_NAME: Final[str] = "independent-cross-instance"

#: A well-formed pack ID no record in the scenario carries, for the wrong-pack case.
OTHER_PACK_ID: Final[str] = "pack:0190f3a0-9100-7000-8000-abcdefabcdef"

#: A well-formed snapshot ID the scenario does not select, for the unselected-snapshot case.
OTHER_SNAPSHOT_ID: Final[SourceId] = "source:0190f3a0-9101-7000-8000-abcdefabcdef"

#: A well-formed span ID the citation set does not carry, for the moved-passage case.
OTHER_SPAN_ID: Final[SpanId] = "span:0190f3a0-9102-7000-8000-abcdefabcdef"

#: Well-formed IDs no record in the scenario carries, for the unknown-citation case.
UNKNOWN_SNAPSHOT_ID: Final[SourceId] = "source:0190f3a0-9103-7000-8000-abcdefabcdef"
UNKNOWN_SPAN_ID: Final[SpanId] = "span:0190f3a0-9104-7000-8000-abcdefabcdef"


@dataclass(frozen=True, slots=True)
class CitationFixture:
    """The frozen `backend-01` citation case plus one entry point to vary it.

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
    ) -> CitationValidationResult:
        """Check one variation, defaulting every unset record to the fixture's own.

        Args:
            citation: Replacement citation, or `None` for the fixture's.
            pack: Replacement pack, or `None` for the fixture's.
            claim_text: Replacement claim text, or `None` for the fixture's.
            passages: Replacement citation set, or `None` for the fixture's.
            snapshots: Replacement snapshot records, or `None` for the fixture's.
            source_texts: Replacement stored texts, or `None` for the fixture's.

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


@pytest.fixture(scope="module")
def case() -> CitationFixture:
    """Build the frozen `backend-01` citation case through D1's loader.

    Returns:
        The validated pack, its one citation, the claim text it addresses and the records the
        validator checks against.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.pack is not None, "backend-01 must carry pack.json"
    assert len(scenario.citations) == 1, "backend-01 freezes exactly one committed citation"
    return CitationFixture(
        pack=LessonSourcePack.model_validate(scenario.pack),
        citation=scenario.citations[0],
        claim_text=scenario.answers[ANSWER_NAME],
        passages=dict(scenario.passages),
        snapshots={snapshot.id: snapshot for snapshot in scenario.snapshots},
        source_texts=_source_texts(scenario),
    )


def test_the_frozen_citation_validates_structurally(case: CitationFixture) -> None:
    """The fixture's committed citation passes every structural check (LK-05 structural half).

    It proves the citation resolves to a selected, retrievable passage and a non-empty claim span.
    It proves nothing about entailment, which is why a validated result is not reported as support.
    """
    result = case.validate()
    assert result.outcome is CitationValidationState.VALIDATED
    assert result.check is None
    assert case.citation.claim_slice(case.claim_text), "the claim span must address real text"


def test_a_fabricated_span_identifier_is_unsupported(case: CitationFixture) -> None:
    """An invented span ID is rejected rather than resolved by position (LKRES §7; LK-05)."""
    fabricated = case.citation.model_copy(update={"span_id": UNKNOWN_SPAN_ID})
    result = case.validate(citation=fabricated)
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.SPAN_EXISTS


def test_an_unknown_citation_reference_is_unsupported(case: CitationFixture) -> None:
    """A citation no record resolves is unsupported and is never repaired by a guess.

    E1 records finding F-03: D-04 defines no `citation:` identifier, so a citation is keyed by the
    pack version, snapshot, span and claim span it names. An unknown citation is therefore a
    citation whose references do not resolve; here its snapshot is one the corpus does not carry and
    the pack version never selected.
    """
    moved = case.passages[case.citation.span_id].model_copy(
        update={"snapshot_id": UNKNOWN_SNAPSHOT_ID}
    )
    citation = case.citation.model_copy(
        update={"snapshot_id": UNKNOWN_SNAPSHOT_ID, "span_id": UNKNOWN_SPAN_ID}
    )
    result = case.validate(
        citation=citation,
        passages={**case.passages, UNKNOWN_SPAN_ID: moved},
    )
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.SNAPSHOT_SELECTED


@pytest.mark.parametrize(
    ("field_name", "value", "expected"),
    [
        ("pack_id", OTHER_PACK_ID, CitationCheck.PACK_ID),
        ("pack_version", 2, CitationCheck.PACK_VERSION),
    ],
)
def test_a_citation_pinned_to_another_pack_is_unsupported(
    case: CitationFixture,
    field_name: str,
    value: object,
    expected: CitationCheck,
) -> None:
    """Another pack ID or version is a different frozen pack, so the citation does not apply.

    LKRES §3 pins a citation to its pack version and forbids substituting new contents under an old
    citation, so both mismatches are structural rejections rather than a rebuild.
    """
    changed = case.citation.model_copy(update={field_name: value})
    result = case.validate(citation=changed)
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is expected


def test_a_passage_that_quotes_different_text_is_unsupported(case: CitationFixture) -> None:
    """An excerpt that is not the stored slice is rejected even when its width matches.

    LKRES §7 requires the exact offsets and excerpt to match the stored text; a retyped passage that
    still occupies the same number of code points is the case a width check alone misses.
    """
    span_id = case.citation.span_id
    passage = case.passages[span_id]
    replacement = "Y" if passage.excerpt.endswith("X") else "X"
    tampered = {
        **case.passages,
        span_id: passage.model_copy(update={"excerpt": passage.excerpt[:-1] + replacement}),
    }
    result = case.validate(passages=tampered)
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.EXCERPT


def test_a_passage_from_an_unselected_snapshot_is_unsupported(case: CitationFixture) -> None:
    """A passage of a snapshot this pack version did not select is not authorised (LKRES §3, §7).

    The other snapshot exists, is available and has text, so the only reason the citation fails is
    that the frozen pack version never selected it.
    """
    snapshot_id = case.citation.snapshot_id
    other_snapshot = case.snapshots[snapshot_id].model_copy(update={"id": OTHER_SNAPSHOT_ID})
    other_passage = case.passages[case.citation.span_id].model_copy(
        update={"snapshot_id": OTHER_SNAPSHOT_ID}
    )
    citation = case.citation.model_copy(
        update={"snapshot_id": OTHER_SNAPSHOT_ID, "span_id": OTHER_SPAN_ID}
    )
    result = case.validate(
        citation=citation,
        passages={**case.passages, OTHER_SPAN_ID: other_passage},
        snapshots={**case.snapshots, OTHER_SNAPSHOT_ID: other_snapshot},
        source_texts={**case.source_texts, OTHER_SNAPSHOT_ID: case.source_texts[snapshot_id]},
    )
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.SNAPSHOT_SELECTED


def test_a_passage_recorded_under_another_snapshot_is_unsupported(case: CitationFixture) -> None:
    """A span whose recorded snapshot differs from the citation's is a mismatch (LKRES §3, §7)."""
    span_id = case.citation.span_id
    moved = case.passages[span_id].model_copy(update={"snapshot_id": OTHER_SNAPSHOT_ID})
    result = case.validate(passages={**case.passages, span_id: moved})
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.SPAN_SNAPSHOT


def test_a_deleted_snapshot_is_unavailable_rather_than_unsupported(case: CitationFixture) -> None:
    """A source revoked after the answer was committed is unavailable, not a fabrication.

    LKRES §3 requires deletion to revoke cached text and mark affected historical citations
    unavailable, and LKRES §5/§7 show "access unavailable". The citation was coherent when
    committed, so the outcome describes the source's access and does not accuse the model of
    inventing it.
    """
    snapshot_id = case.citation.snapshot_id
    revoked = case.snapshots[snapshot_id].model_copy(
        update={"access_state": SourceAccessState.UNAVAILABLE}
    )
    remaining_texts = {
        other_id: text for other_id, text in case.source_texts.items() if other_id != snapshot_id
    }
    result = case.validate(
        snapshots={**case.snapshots, snapshot_id: revoked},
        source_texts=remaining_texts,
    )
    assert result.outcome is CitationValidationState.UNAVAILABLE
    assert result.check is CitationCheck.SNAPSHOT_RETRIEVABLE


def test_a_snapshot_record_that_no_longer_exists_is_unavailable(case: CitationFixture) -> None:
    """A deleted snapshot record is unavailable while the frozen pack still selected it."""
    snapshot_id = case.citation.snapshot_id
    result = case.validate(
        snapshots={
            other_id: snapshot
            for other_id, snapshot in case.snapshots.items()
            if other_id != snapshot_id
        },
        source_texts={
            other_id: text
            for other_id, text in case.source_texts.items()
            if other_id != snapshot_id
        },
    )
    assert result.outcome is CitationValidationState.UNAVAILABLE
    assert result.check is CitationCheck.SNAPSHOT_RETRIEVABLE


def test_a_snapshot_whose_stored_text_was_revoked_is_unavailable(case: CitationFixture) -> None:
    """Deleting the cached text makes verification impossible, so the outcome is unavailable.

    LKRES §3 revokes indexed chunks and cached text on deletion; without the text the excerpt cannot
    be verified, and the honest outcome is that the source is no longer retrievable.
    """
    snapshot_id = case.citation.snapshot_id
    result = case.validate(
        source_texts={
            other_id: text
            for other_id, text in case.source_texts.items()
            if other_id != snapshot_id
        }
    )
    assert result.outcome is CitationValidationState.UNAVAILABLE
    assert result.check is CitationCheck.TEXT_RETRIEVABLE


def test_an_empty_claim_span_is_unsupported(case: CitationFixture) -> None:
    """A citation that asserts no claim text supports nothing (LKRES §3, §7).

    The contract already refuses this at construction, so the copy bypasses validation on purpose:
    the validator must not rely on its input having been constructed by the happy path.
    """
    empty = case.citation.model_copy(update={"claim_end": case.citation.claim_start})
    result = case.validate(citation=empty)
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.CLAIM_SPAN


def test_a_negative_claim_offset_is_unsupported(case: CitationFixture) -> None:
    """A negative claim offset is not a code-point index into the answer (Engine Spec §3.2)."""
    negative = case.citation.model_copy(update={"claim_start": -1})
    result = case.validate(citation=negative)
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.CLAIM_SPAN


def test_a_claim_span_outside_the_answer_is_unsupported(case: CitationFixture) -> None:
    """A claim span that runs past the answer cannot be checked and is rejected (LKRES §7)."""
    truncated = case.claim_text[: case.citation.claim_end - 1]
    result = case.validate(claim_text=truncated)
    assert result.outcome is CitationValidationState.UNSUPPORTED
    assert result.check is CitationCheck.CLAIM_SPAN


def test_span_offsets_outside_the_stored_text_are_unsupported(case: CitationFixture) -> None:
    """A negative or overflowing offset is not an index into stored text (Engine Spec §3.2).

    Both cases bypass the span contract through `model_copy`, because a passage read from storage
    may have been recorded against another version of the text; the validator, not the constructor,
    is what proves the offsets still address this snapshot.
    """
    span_id = case.citation.span_id
    passage = case.passages[span_id]
    text_length = len(normalise_source_text(case.source_texts[case.citation.snapshot_id]))
    for offsets in ({"start": -1}, {"end": text_length + 1}):
        altered = passage.model_copy(update=offsets)
        result = case.validate(passages={**case.passages, span_id: altered})
        assert result.outcome is CitationValidationState.UNSUPPORTED, offsets
        assert result.check is CitationCheck.OFFSETS, offsets


def test_semantic_support_is_not_judged_at_i0(case: CitationFixture) -> None:
    """The semantic seam raises and names L3-02 instead of returning a judgement (LKRES §7).

    LK-05's semantic half is L3-02, so a structurally valid citation must not be promoted to a
    supported claim at I0: the only entry point refuses explicitly.
    """
    with pytest.raises(NotImplementedError, match="L3-02"):
        assert_semantic_support(
            citation=case.citation,
            claim_text=case.claim_text,
            passage=case.passages[case.citation.span_id],
        )


def test_a_validation_result_carries_no_semantic_support_field(case: CitationFixture) -> None:
    """A result exposes only the outcome, the failed check and a safe detail.

    LKRES §7 separates structural validity from entailment, so no field a caller could read as
    "supported" may exist; the validated detail says the opposite in words.
    """
    result = case.validate()
    assert set(asdict(result)) == {"outcome", "check", "detail"}
    assert "does not imply semantic support" in result.detail
