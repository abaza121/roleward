"""Structural citation validation: whether a citation resolves, never whether it is supported.

LKRES §7 makes citation integrity two separate questions. The structural half is what this module
answers: the citation names the pack version being answered from, its passage exists in the citation
set and belongs to a snapshot that version selected, the offsets address the stored text with an
excerpt that is exactly that slice, and the claim span lands inside the answer (LKRES §7; §5
`validate_citations`). The semantic half — whether the passage actually entails the claim in its
version and context — is *not* answered here, and no value this module returns may be read as if it
were: LKRES §7 states that "structural validity alone does not imply entailment". At I0 this module
is the structural pass of LK-05 ("Hallucinated citation or irrelevant span → Reject/repair/qualify;
no invalid final citation", LKRES §10), and plan §15 records the semantic half as L3-02 work.

`validate_citation` is pure. It takes the validated records — a `Citation` proposal, the
`LessonSourcePack` version being answered from, the claim text, the citation set's passages, the
snapshot records and the stored source texts — and returns a `CitationValidationResult`. It opens no
file, reads no clock, calls no model and performs no retrieval; passing the records in is what lets
the runtime, a reviewer and a fixture test check a citation with the same function.

The outcome vocabulary is E1's `CitationValidationState`, not a second enum, because LKRES §3
already names those values as a citation's `validation` result:

* `validated` — every structural check passed. It says the citation resolves; it says nothing about
  entailment.
* `unsupported` — a structural check that is the citation's own fault failed: another pack or pack
  version, an invented or misplaced span, an unselected snapshot, offsets outside the stored text or
  an excerpt that is not the stored slice. LKRES §7 then requires the claim to be revised, qualified
  or omitted, and LK-05 calls the same set reject/repair/qualify.
* `unavailable` — the citation is structurally coherent but the source itself can no longer be read:
  the snapshot record is gone or marked unavailable, or its cached text was revoked. LKRES §3
  requires deletion to revoke indexed chunks and cached text and to mark affected historical
  citations unavailable, and LKRES §5/§7 show "access unavailable" to the learner. This is why a
  deleted source is not reported as `unsupported`: `unsupported` says the citation does not resolve,
  `unavailable` says it would resolve but the source may not be read now, and only the first is a
  reason to revise the claim.

A citation has no identifier of its own: D-04 defines no `citation:` prefix (E1's finding F-03), so
a citation is keyed by the pack version, snapshot, span and claim span it names. "Unknown citation"
therefore means a citation whose references do not resolve in the records it is checked against, and
`validate_citation` rejects it at the first reference that does not resolve rather than falling
back to a positional match or a similar identifier.

Deliberately not checked here, and who owns each:

* whether the passage was in *this turn's* retrieval manifest, as opposed to a snapshot the frozen
  pack selected — the contract set has no retrieval-manifest record yet, and L3-01 owns it;
* whether the display locator resolves, which needs the source library and its I/O (L1-02);
* whether the claim is entailed by the passage — L3-02, through `assert_semantic_support`;
* how an unsupported claim is repaired, qualified or abstained on — LKRES §7, L3-02.

The module imports only the standard library and `roleward.engine.contracts`, so `test_boundaries`
keeps it transport-free and storage-free. `Citation.support` and `Citation.validation` are proposal
and history: neither is read as evidence of anything here, and `validate_citation` never mutates the
citation it checks.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Never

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


class CitationCheck(StrEnum):
    """Structural check a citation failed (LKRES §3, §5, §7).

    This is runtime vocabulary, not a wire contract: it names *which* check failed so a caller can
    choose between repairing the citation and reporting an honest limitation, and it is never
    persisted on a citation, because `Citation.validation` records only the three-value outcome.
    Adding a member is therefore an internal change rather than a contract version event, but a
    caller that switches exhaustively over it still has to handle the new member.

    Attributes:
        PACK_ID: The citation names another pack. Failed outcome: `unsupported` (LKRES §3).
        PACK_VERSION: The citation names another version of the same pack. Failed outcome:
            `unsupported` (LKRES §3 "never substitute new contents under an old citation").
        CLAIM_SPAN: The claim span starts before the claim text, is empty or runs past it. Failed
            outcome: `unsupported` (LKRES §3 "claim ID or answer span"; §7).
        SPAN_EXISTS: The span ID is not in the citation set. Failed outcome: `unsupported`
            (LKRES §7, which requires the cited span to have been retrieved and authorised).
        SPAN_SNAPSHOT: The passage belongs to a different snapshot than the citation names. Failed
            outcome: `unsupported` (LKRES §3, §7).
        SNAPSHOT_SELECTED: The snapshot is not one the pack version selected. Failed outcome:
            `unsupported` (LKRES §3, §7 "retrieved and authorised for that turn").
        SNAPSHOT_RETRIEVABLE: The snapshot record is gone or marked unavailable. Failed outcome:
            `unavailable` (LKRES §3 deletion rules; §5 `refresh_source`; §7).
        TEXT_RETRIEVABLE: The snapshot has no stored text left to verify against. Failed outcome:
            `unavailable` (LKRES §3, which requires cached text to be revoked on deletion).
        OFFSETS: The span offsets are not a non-empty range inside the stored text. Failed outcome:
            `unsupported` (Engine Spec §3.2: zero-based code points, exclusive end, `start < end`).
        EXCERPT: The excerpt is not exactly the stored slice. Failed outcome: `unsupported`
            (Engine Spec §3.2; LKRES §7 "exact offsets/excerpt match stored text").
    """

    PACK_ID = "pack_id"
    PACK_VERSION = "pack_version"
    CLAIM_SPAN = "claim_span"
    SPAN_EXISTS = "span_exists"
    SPAN_SNAPSHOT = "span_snapshot"
    SNAPSHOT_SELECTED = "snapshot_selected"
    SNAPSHOT_RETRIEVABLE = "snapshot_retrievable"
    TEXT_RETRIEVABLE = "text_retrievable"
    OFFSETS = "offsets"
    EXCERPT = "excerpt"


@dataclass(frozen=True, slots=True)
class CitationValidationResult:
    """Outcome of one structural citation check (LKRES §3, §5, §7).

    It carries exactly the three facts a caller may act on: the outcome, the failed check and a
    detail that is safe to log. It deliberately has no support, entailment, confidence or score
    field: a structurally validated citation is not a supported claim (LKRES §7), and a result that
    could be read as support would invite the runtime to skip L3-02.

    Attributes:
        outcome: `validated`, `unsupported` or `unavailable` (LKRES §3, §5, §7).
        check: The structural check that failed, or `None` when the citation validated. The two
            always agree: a validated result names no check and a failed result names exactly one.
        detail: Safe explanation naming IDs, offsets and lengths only, never a source excerpt or
            claim text (D-06). It is for logs and repair decisions, not for the learner.
    """

    outcome: CitationValidationState
    check: CitationCheck | None
    detail: str

    def __post_init__(self) -> None:
        """Enforce that the outcome and the failed check state the same thing.

        Raises:
            ValueError: If a validated result names a failed check, if a failed result names none,
                or if the detail is blank. An outcome that disagrees with its check would let a
                caller read a validated citation as a failure, or the reverse.
        """
        if (self.outcome is CitationValidationState.VALIDATED) != (self.check is None):
            raise ValueError(
                "a validated result names no failed check and a non-validated result names one; "
                f"got outcome={self.outcome.value!r} and check={self.check!r}"
            )
        if not self.detail.strip():
            raise ValueError("a citation validation result requires a non-empty detail")


def _validated(pack: LessonSourcePack) -> CitationValidationResult:
    """Build the result of a citation that passed every structural check.

    Args:
        pack: The pack version the citation was checked against, named in the detail.

    Returns:
        A `validated` result whose detail states that the validation is structural only, so the
        value cannot be read as entailment (LKRES §7; L3-02).
    """
    return CitationValidationResult(
        outcome=CitationValidationState.VALIDATED,
        check=None,
        detail=(
            f"citation resolves to a selected, retrievable passage of pack {pack.id} version "
            f"{pack.version}; structural validity does not imply semantic support (L3-02, LKRES §7)"
        ),
    )


def _unsupported(check: CitationCheck, detail: str) -> CitationValidationResult:
    """Build the result of a structural check the citation itself failed.

    Args:
        check: The check that failed.
        detail: Safe explanation naming IDs, offsets and lengths only (D-06).

    Returns:
        An `unsupported` result, after which LKRES §7 requires the claim to be revised, qualified or
        omitted rather than committed with the citation (LK-05 reject/repair/qualify).
    """
    return CitationValidationResult(
        outcome=CitationValidationState.UNSUPPORTED,
        check=check,
        detail=detail,
    )


def _unavailable(check: CitationCheck, detail: str) -> CitationValidationResult:
    """Build the result of a citation whose source can no longer be read.

    Args:
        check: The retrievability check that failed.
        detail: Safe explanation naming the snapshot ID only (D-06).

    Returns:
        An `unavailable` result, which is a statement about the source's access — not about whether
        the claim was honest and not a reason to repoint the citation (LKRES §3, §5, §7).
    """
    return CitationValidationResult(
        outcome=CitationValidationState.UNAVAILABLE,
        check=check,
        detail=detail,
    )


def _claim_span_problem(citation: Citation, claim_text: str) -> str | None:
    """Check that the claim span is non-empty and inside the claim text.

    Args:
        citation: Citation proposal whose claim offsets are zero-based code points.
        claim_text: Committed answer or claim text the citation annotates.

    Returns:
        A safe explanation when the span starts before the claim text, is empty or ends after it,
        otherwise `None`. The explanation reports the offsets and the text length only, never the
        claim text (D-06).
    """
    if citation.claim_start < 0 or citation.claim_start >= citation.claim_end:
        return (
            f"claim span [{citation.claim_start}:{citation.claim_end}] is empty or starts before "
            "the claim text; LKRES §7 ties every citation to a non-empty span inside the answer"
        )
    if citation.claim_end > len(claim_text):
        return (
            f"claim span [{citation.claim_start}:{citation.claim_end}] ends after the "
            f"{len(claim_text)}-code-point claim text; LKRES §7 requires the span to address a "
            "claim inside the answer it annotates"
        )
    return None


def _span_offsets_problem(passage: SourceSpan, stored_text: str) -> str | None:
    """Check that the span offsets are a non-empty range inside the stored text.

    Args:
        passage: Passage record to check, with `start` inclusive and `end` exclusive.
        stored_text: Stored snapshot text already normalised into the one offset space Engine Spec
            §3.2 defines.

    Returns:
        A safe explanation when an offset is negative, the range is empty or the end runs past the
        text, otherwise `None`. It reports offsets and the text length only, never the excerpt.
    """
    if passage.start < 0 or passage.start >= passage.end:
        return (
            f"span offsets [{passage.start}:{passage.end}] are not a non-empty range; Engine Spec "
            "§3.2 fixes zero-based code points with an exclusive end and start < end"
        )
    if passage.end > len(stored_text):
        return (
            f"span [{passage.start}:{passage.end}] ends after the {len(stored_text)}-code-point "
            "stored text; Engine Spec §3.2 requires offsets into that normalised text"
        )
    return None


def validate_citation(
    *,
    citation: Citation,
    pack: LessonSourcePack,
    claim_text: str,
    passages: Mapping[SpanId, SourceSpan],
    snapshots: Mapping[SourceId, SourceSnapshot],
    source_texts: Mapping[SourceId, str],
) -> CitationValidationResult:
    """Check one citation structurally against its pack version and the stored source.

    The checks run in this order, and the first failure decides the result, so the reported check is
    the first reference that does not resolve:

    1. the citation names this pack and this pack version (LKRES §3);
    2. the claim span is non-negative, non-empty and inside `claim_text` (LKRES §3, §7);
    3. the span ID exists in the citation set (LKRES §7);
    4. that passage belongs to the snapshot the citation names (LKRES §3);
    5. the snapshot is one this pack version selected (LKRES §3, §7);
    6. the snapshot record exists and its access state is available, otherwise the result is
       `unavailable` (LKRES §3, §5, §7);
    7. stored text for the snapshot exists, otherwise the result is `unavailable` (LKRES §3);
    8. the offsets are a non-empty range inside the normalised stored text (Engine Spec §3.2);
    9. the excerpt equals that slice exactly (Engine Spec §3.2; LKRES §7).

    Checks 1-5 and 8-9 fail as `unsupported`; checks 6-7 fail as `unavailable`. No check reports
    support: whether the passage entails the claim is L3-02 and `assert_semantic_support` is its
    seam. The function is pure: it reads no file, clock, model or network, and it does not mutate
    the citation or any record it is given.

    Args:
        citation: Citation proposal to check. Its `support` and `validation` fields are not read.
        pack: The frozen pack version the answer is produced from.
        claim_text: Committed answer or claim text the citation annotates. Offsets are zero-based
            Unicode code points, the convention Engine Spec §3.2 fixes for source text.
        passages: Citation set of that pack version, keyed by the `span:<uuid7>` ID the citation,
            the pack and the coverage facets address.
        snapshots: Snapshot records the passages were read from, keyed by `source:<uuid7>`. A
            missing key means the record was deleted or revoked.
        source_texts: Stored snapshot text, keyed by `source:<uuid7>`. A missing key means the
            cached text is no longer retrievable. Text is normalised here, once, so a CRLF and an
            LF adapter share the one offset space Engine Spec §3.2 defines.

    Returns:
        A `CitationValidationResult` naming the outcome, the failed check (or `None`) and a safe
        detail. `validated` means the citation resolves structurally; it never means the passage
        supports the claim (LKRES §7).
    """
    if citation.pack_id != pack.id:
        return _unsupported(
            CitationCheck.PACK_ID,
            f"citation names pack {citation.pack_id} but is validated against pack {pack.id}; "
            "LKRES §3 pins a citation to the pack version that produced it",
        )
    if citation.pack_version != pack.version:
        return _unsupported(
            CitationCheck.PACK_VERSION,
            f"citation names pack version {citation.pack_version} but pack {pack.id} is version "
            f"{pack.version}; LKRES §3 never substitutes new contents under an old citation",
        )

    claim_problem = _claim_span_problem(citation, claim_text)
    if claim_problem is not None:
        return _unsupported(CitationCheck.CLAIM_SPAN, claim_problem)

    passage = passages.get(citation.span_id)
    if passage is None:
        return _unsupported(
            CitationCheck.SPAN_EXISTS,
            f"citation span {citation.span_id} is not in the citation set; LKRES §7 requires the "
            "cited span to have been retrieved, and an invented span is not resolved by position",
        )
    if passage.snapshot_id != citation.snapshot_id:
        return _unsupported(
            CitationCheck.SPAN_SNAPSHOT,
            f"citation names snapshot {citation.snapshot_id} but span {citation.span_id} belongs "
            f"to snapshot {passage.snapshot_id}; LKRES §3 requires the passage to be one the "
            "snapshot recorded",
        )
    if citation.snapshot_id not in pack.selected_snapshot_ids:
        return _unsupported(
            CitationCheck.SNAPSHOT_SELECTED,
            f"snapshot {citation.snapshot_id} is not selected by pack {pack.id} version "
            f"{pack.version}; LKRES §3 and §7 authorise only the snapshots that version selected",
        )

    snapshot = snapshots.get(citation.snapshot_id)
    if snapshot is None or snapshot.access_state is not SourceAccessState.AVAILABLE:
        return _unavailable(
            CitationCheck.SNAPSHOT_RETRIEVABLE,
            f"snapshot {citation.snapshot_id} is deleted, revoked or marked unavailable; LKRES §3 "
            "marks affected historical citations unavailable rather than repointing them",
        )

    stored_text = source_texts.get(citation.snapshot_id)
    if stored_text is None:
        return _unavailable(
            CitationCheck.TEXT_RETRIEVABLE,
            f"snapshot {citation.snapshot_id} has no stored text left to verify against; LKRES §3 "
            "revokes cached text on deletion and keeps the citation unavailable",
        )

    normalised_text = normalise_source_text(stored_text)
    offsets_problem = _span_offsets_problem(passage, normalised_text)
    if offsets_problem is not None:
        return _unsupported(CitationCheck.OFFSETS, offsets_problem)

    stored_slice = normalised_text[passage.start : passage.end]
    if stored_slice != passage.excerpt:
        return _unsupported(
            CitationCheck.EXCERPT,
            f"span {citation.span_id} excerpt does not equal stored_text"
            f"[{passage.start}:{passage.end}] (excerpt {len(passage.excerpt)} code points, slice "
            f"{len(stored_slice)}); LKRES §7 requires the exact stored slice",
        )

    return _validated(pack)


def assert_semantic_support(
    *,
    citation: Citation,
    claim_text: str,
    passage: SourceSpan,
) -> Never:
    """Refuse to judge whether a passage entails its claim, because that check is L3-02.

    LKRES §7 requires a semantic support check and states in the same section that "structural
    validity alone does not imply entailment". `validate_citation` therefore cannot report support,
    and this function is the one seam future semantic validation must pass through. At I0 it always
    raises, so a caller cannot mistake a structurally validated citation for a supported claim: the
    missing implementation is an explicit refusal rather than a `False` that could be read as "not
    supported" or a `True` that could be read as "supported".

    Args:
        citation: The structurally validated citation whose claim would be judged.
        claim_text: Answer or claim text the citation annotates, for the entailment question.
        passage: Stored passage that would have to entail the claim in its version and context.

    Raises:
        NotImplementedError: Always. Semantic entailment is LKRES §7 with L3-02, which must add the
            model or reviewer judgement, the version and context it needs, and the bounded repair or
            abstain decision that follows an unsupported claim (LK-05).
    """
    raise NotImplementedError(
        "semantic support is L3-02 (LKRES §7): structural validity never implies that a passage "
        "entails a claim, so no entailment check exists at I0."
    )
