"""Citation validation: does a citation resolve, and what did the support verdict say?

LKRES §7 makes citation integrity two separate questions. The structural half is what this module
answers: the citation names the pack version being answered from, its passage exists in the citation
set and belongs to a snapshot that version selected, the passage was retrieved for *this turn* at
the pack and snapshot versions the turn's retrieval manifest records, the offsets address the
stored text with an excerpt that is exactly that slice, and the claim span lands inside the answer
(LKRES §7; §5 `validate_citations`; I3.07). The semantic half — whether the passage actually entails
the claim in its version and context — is recorded here but never judged here: LKRES §7 states that
"structural validity alone does not imply entailment", and no value this module returns may be read
as if it were. At I3.07 the module is the structural pass of LK-05 ("Hallucinated citation or
irrelevant span → Reject/repair/qualify; no invalid final citation", LKRES §10) *and* the bounded
repair that follows it; a live entailment judgement, and the version and context it needs, remain
L3-02 work.

`validate_citation` is pure. It takes the validated records — a `Citation` proposal, the
`LessonSourcePack` version being answered from, the claim text, the citation set's passages, the
snapshot records, the stored source texts, and optionally the turn's `RetrievalManifest` and the
`Lesson` version being written — and returns a `CitationValidationResult`. It opens no file, reads
no clock, calls no model and performs no retrieval; passing the records in is what lets the
runtime, a reviewer and a fixture test check a citation with the same function.

The checks run in this order, and the first failure decides the result, so the reported check is the
first reference that does not resolve:

1. the citation names this pack (LKRES §3);
2. the citation belongs to the lesson version being written, when one is named (LKRES §3);
3. the citation names this pack version (LKRES §3);
4. the claim span is non-negative, non-empty and inside the claim text (LKRES §3, §7);
5. the span ID exists in the citation set (LKRES §7);
6. the passage belongs to the snapshot the citation names (LKRES §3);
7. the snapshot is one this pack version selected (LKRES §3, §7);
8. the span was retrieved for this turn, when the turn's manifest is supplied (LKRES §3, §4);
9. the manifest recorded that span under the pack version the citation pins (LKRES §3);
10. the manifest recorded that span from the snapshot the citation names (LKRES §3);
11. the snapshot record exists and is available, otherwise the result is `unavailable` (LKRES §3,
    §5, §7);
12. the snapshot's current version is the one the turn retrieved, when a manifest is supplied
    (LKRES §3, §4.1);
13. stored text for the snapshot exists, otherwise the result is `unavailable` (LKRES §3);
14. the offsets are a non-empty range inside the normalised stored text (Engine Spec §3.2);
15. the excerpt equals that slice exactly (Engine Spec §3.2; LKRES §7).

Checks 1-2, 3-10, 12 and 14-15 fail as `unsupported`; checks 11 and 13 fail as `unavailable`. A
manifest is optional because a lesson materialisation is not a tutor turn: a turn always records one
(LKRES §3, and the `TutorTurn` contract requires it for a tutor turn), while a lesson cites the
pack's permitted passages and has no turn to retrieve for. When no manifest is supplied the detail
says so, so a caller can never mistake "retrieval was not checked" for "the passage was retrieved".

The outcome vocabulary is E1's `CitationValidationState`, not a second enum, because LKRES §3
already names those values as a citation's `validation` result:

* `validated` — every structural check passed. It says the citation resolves; it says nothing about
  entailment.
* `unsupported` — a structural check that is the citation's own fault failed: another pack or pack
  version, a citation carried over from a superseded lesson version, an invented or misplaced span,
  an unselected snapshot, a passage this turn never retrieved, a manifest recorded under another
  pack or snapshot version, offsets outside the stored text or an excerpt that is not the stored
  slice. LKRES §7 then requires the claim to be revised, qualified or omitted, and LK-05 calls the
  same set reject/repair/qualify.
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

The support verdict
-------------------
`CitationVerdict` is the runtime vocabulary for the three judgements LKRES §7 names — `supported`,
`unsupported` and `contradicts` — and `SupportVerdict` is one recorded judgement of one claim on one
retrieved passage. A verdict is *recorded*, never derived: `parse_support_verdicts` accepts only the
reviewed verdict payload the `citation-support/v1` prompt family returns, checks every field against
the closed vocabulary and the turn's manifest, and refuses anything else with a typed
`CitationSupportRefusal`. The only field it reads beside the four a verdict declares is the wire
contract's own `schema_version`, which every parsed contract record carries; it must be the one
contract version. The contract's wire value for the contradiction verdict is
`CitationSupportStatus.CONTRADICTORY`, so `CitationVerdict.support_status` maps `contradicts` onto
it when a citation records what the verdict said; the two vocabularies name the same judgement and
this module adds no contract value.

No verdict upgrades a citation's structural status, and a structural failure can never be repaired
into a supported one: `review_citation` runs the structural check first and only consults a verdict
for a citation that resolved. It permits exactly one repair — the caller supplies one alternative
proposal, and the review holds at most two attempts, so a second repair cannot be expressed. A
citation that is still unresolved, still unsupported or still contradicted after that attempt
yields `qualified` (the claim is kept, marked unsupported and its citation recorded) or `omitted`
(the claim is kept without a citation and marked unsupported). Neither outcome drops the claim
silently, and neither mints a citation the proposal did not name. `answer_with_qualifications`
renders the answer text that says which claims are qualified, so the learner reads the limitation
rather than an unqualified assertion.

Deliberately not checked here, and who owns each:

* whether a display locator resolves, which needs the source library and its I/O (L1-02);
* whether the claim is entailed by the passage — L3-02, which must add the model or reviewer
  judgement `assert_semantic_support` names;
* how a qualified claim is rendered in the interface, which belongs to the web workspace (I3.08).

The module imports only the standard library and `roleward.engine.contracts`, so `test_boundaries`
keeps it transport-free and storage-free. `Citation.support` and `Citation.validation` are proposal
and history: neither is read as evidence of anything here, and neither `validate_citation` nor
`review_citation` mutates the citation it checks.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Never, cast

from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION
from roleward.engine.contracts.ids import SourceId, SpanId
from roleward.engine.contracts.notebook import (
    Citation,
    CitationSupportStatus,
    CitationValidationState,
    Lesson,
    LessonSourcePack,
    ManifestPassage,
    RetrievalManifest,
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
        LESSON_VERSION: The citation does not belong to the lesson version being written, for
            example one carried over from a superseded lesson version. Failed outcome:
            `unsupported` (LKRES §3 "Lesson references a frozen pack version").
        PACK_VERSION: The citation names another version of the same pack. Failed outcome:
            `unsupported` (LKRES §3 "never substitute new contents under an old citation").
        CLAIM_SPAN: The claim span starts before the claim text, is empty or runs past it. Failed
            outcome: `unsupported` (LKRES §3 "claim ID or answer span"; §7).
        SPAN_EXISTS: The span ID is not in the citation set, so it was not found there. Failed
            outcome: `unsupported` (LKRES §7).
        SPAN_SNAPSHOT: The passage belongs to a different snapshot than the citation names. Failed
            outcome: `unsupported` (LKRES §3, §7).
        SNAPSHOT_SELECTED: The snapshot is not one the pack version selected. Failed outcome:
            `unsupported` (LKRES §3, §7 "retrieved and authorised for that turn").
        NOT_RETRIEVED: The passage exists in the citation set but is absent from this turn's
            retrieval manifest. Failed outcome: `unsupported` (LKRES §3 "records its exact retrieval
            manifest"; §4; §7 "retrieved and authorised for that turn").
        MANIFEST_PACK: The manifest recorded the span under another pack or pack version, for
            example one from a turn of a superseded lesson version. Failed outcome: `unsupported`
            (LKRES §3, §4).
        MANIFEST_SNAPSHOT: The manifest recorded the span from another snapshot, or at another
            snapshot version than the one now stored. Failed outcome: `unsupported` (LKRES §3,
            §4.1 "use the target version").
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
    LESSON_VERSION = "lesson_version"
    PACK_VERSION = "pack_version"
    CLAIM_SPAN = "claim_span"
    SPAN_EXISTS = "span_exists"
    SPAN_SNAPSHOT = "span_snapshot"
    SNAPSHOT_SELECTED = "snapshot_selected"
    NOT_RETRIEVED = "not_retrieved"
    MANIFEST_PACK = "manifest_pack"
    MANIFEST_SNAPSHOT = "manifest_snapshot"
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
    could be read as support would invite the runtime to skip the recorded verdict.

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


def _validated(pack: LessonSourcePack, *, retrieved: bool) -> CitationValidationResult:
    """Build the result of a citation that passed every structural check.

    Args:
        pack: The pack version the citation was checked against, named in the detail.
        retrieved: True when a retrieval manifest was supplied and the passage was found in it, so
            the detail can say what was actually checked rather than imply more.

    Returns:
        A `validated` result whose detail states that the validation is structural only, so the
        value cannot be read as entailment (LKRES §7; L3-02).
    """
    basis = (
        "the passage was retrieved for this turn at the manifest's exact pack and snapshot versions"
        if retrieved
        else "no retrieval manifest was supplied, so retrieval for a turn was not checked"
    )
    return CitationValidationResult(
        outcome=CitationValidationState.VALIDATED,
        check=None,
        detail=(
            f"citation resolves to a selected, retrievable passage of pack {pack.id} version "
            f"{pack.version}; {basis}; structural validity does not imply semantic support "
            "(L3-02, LKRES §7)"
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


def _manifest_passage(manifest: RetrievalManifest, span_id: SpanId) -> ManifestPassage | None:
    """Return the manifest entry that recorded one span for the turn, if it retrieved it.

    Args:
        manifest: The exact retrieval manifest the tutor turn recorded (LKRES §3).
        span_id: `span:<uuid7>` passage the citation names.

    Returns:
        The entry that retrieved that span, or `None` when this turn did not retrieve it. A
        manifest keeps at most `MAX_MANIFEST_PASSAGES` passages, so the scan is bounded.
    """
    for passage in manifest.passages:
        if passage.span_id == span_id:
            return passage
    return None


def validate_citation(
    *,
    citation: Citation,
    pack: LessonSourcePack,
    claim_text: str,
    passages: Mapping[SpanId, SourceSpan],
    snapshots: Mapping[SourceId, SourceSnapshot],
    source_texts: Mapping[SourceId, str],
    manifest: RetrievalManifest | None = None,
    lesson: Lesson | None = None,
) -> CitationValidationResult:
    """Check one citation structurally against its pack version, its lesson and the stored source.

    The checks run in the order the module docstring lists, and the first failure decides the
    result, so the reported check is the first reference that does not resolve. The function is
    pure: it reads no file, clock, model or network, and it does not mutate the citation or any
    record it is given.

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
        manifest: The exact retrieval manifest the tutor turn recorded, or `None` when no turn
            retrieved for this citation — a lesson materialisation reads the pack's permitted
            passages and has no turn (LKRES §3, §4). When it is supplied, the span must be in it and
            must have been retrieved under the pack and snapshot versions the citation pins. When it
            is `None` the validated detail says retrieval was not checked; it is never claimed.
        lesson: The lesson version being written, or `None` when the caller is not writing one. When
            supplied, the citation must belong to that lesson version's pack pin, so a citation
            carried over from a superseded lesson version is refused (LKRES §3).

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
    if lesson is not None and (
        citation.pack_id != lesson.pack.pack_id or citation.pack_version != lesson.pack.version
    ):
        return _unsupported(
            CitationCheck.LESSON_VERSION,
            f"citation pins pack {citation.pack_id} version {citation.pack_version} but lesson "
            f"version {lesson.version} pins pack {lesson.pack.pack_id} version "
            f"{lesson.pack.version}; a citation carried over from a superseded lesson version "
            "cannot be attached to this one, and LKRES §3 never substitutes new contents under an "
            "old citation",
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
            f"citation span {citation.span_id} is not found in the citation set; LKRES §7 requires "
            "the cited span to exist there, and an invented span is not resolved by position",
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

    retrieved = _manifest_passage(manifest, citation.span_id) if manifest is not None else None
    if manifest is not None and retrieved is None:
        return _unsupported(
            CitationCheck.NOT_RETRIEVED,
            f"span {citation.span_id} was not retrieved for this turn: it is absent from the "
            "turn's retrieval manifest, and that is a different refusal from a span the citation "
            "set does not contain (LKRES §4, §7)",
        )
    if retrieved is not None and (
        retrieved.pack_id != citation.pack_id or retrieved.pack_version != citation.pack_version
    ):
        return _unsupported(
            CitationCheck.MANIFEST_PACK,
            f"span {citation.span_id} was retrieved for this turn under pack {retrieved.pack_id} "
            f"version {retrieved.pack_version} but the citation pins pack {citation.pack_id} "
            f"version {citation.pack_version}; a manifest from a superseded lesson or pack version "
            "cannot ground this citation (LKRES §3, §4)",
        )
    if retrieved is not None and retrieved.snapshot_id != citation.snapshot_id:
        return _unsupported(
            CitationCheck.MANIFEST_SNAPSHOT,
            f"span {citation.span_id} was retrieved for this turn from snapshot "
            f"{retrieved.snapshot_id} but the citation resolves to snapshot "
            f"{citation.snapshot_id}; LKRES §3 requires the retrieved passage to be the one the "
            "citation names",
        )

    snapshot = snapshots.get(citation.snapshot_id)
    if snapshot is None or snapshot.access_state is not SourceAccessState.AVAILABLE:
        return _unavailable(
            CitationCheck.SNAPSHOT_RETRIEVABLE,
            f"snapshot {citation.snapshot_id} is deleted, revoked or marked unavailable; LKRES §3 "
            "marks affected historical citations unavailable rather than repointing them",
        )
    if retrieved is not None and retrieved.snapshot_version != snapshot.version:
        return _unsupported(
            CitationCheck.MANIFEST_SNAPSHOT,
            f"span {citation.span_id} was retrieved from snapshot {citation.snapshot_id} version "
            f"{retrieved.snapshot_version} but that snapshot is now version {snapshot.version}; "
            "the citation no longer resolves to the exact version the turn retrieved (LKRES §3, "
            "§4.1)",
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

    return _validated(pack, retrieved=retrieved is not None)


class SupportRefusalReason(StrEnum):
    """Why one recorded support verdict could not be used (LKRES §7; I3.07).

    This is runtime vocabulary: a reason names the rule the payload broke, so the caller can refuse
    the turn, ask for the one bounded repair and log a typed value instead of prose. Every reason
    describes the *payload*, never the claim's truth: a refused verdict is a verdict the runtime
    could not read, not a judgement that the claim is false.

    Attributes:
        UNKNOWN_VERDICT: The status is outside `supported`, `unsupported` and the contract's
            contradiction value (LKRES §7 names exactly three judgements).
        CONFIDENCE_SCORE: The payload carries a confidence, score, probability or percentage, which
            LKRES §7 does not define and no citation may record.
        FABRICATED_SOURCE: The payload names a citation, pack, snapshot, source or locator the
            context did not supply, so the verdict rests on an invented reference.
        CLAIM_MISMATCH: The verdict judges text that is not the claim the citation addresses, so it
            cannot be attached to that claim.
        SPAN_MISMATCH: The verdict names a span this turn did not retrieve, or the same span twice.
        MALFORMED_VERDICT: The payload is not the declared shape: a missing or blank field, a wrong
            type, an undeclared field or no verdict at all.
    """

    UNKNOWN_VERDICT = "unknown_verdict"
    CONFIDENCE_SCORE = "confidence_score"
    FABRICATED_SOURCE = "fabricated_source"
    CLAIM_MISMATCH = "claim_mismatch"
    SPAN_MISMATCH = "span_mismatch"
    MALFORMED_VERDICT = "malformed_verdict"


class CitationSupportRefusal(ValueError):
    """One recorded support verdict the runtime refuses to use (LKRES §7; I3.07).

    It is a refusal, not an outcome: a verdict the runtime cannot read is model output that broke
    its contract, so the caller must repair or refuse the turn rather than commit a judgement it
    does not understand. The reason is a closed value and the detail names identifiers, positions
    and lengths only — never a claim, an excerpt or any other text from the payload (D-06).

    Attributes:
        reason: The closed rule the payload broke.
        detail: Safe explanation for logs and repair decisions.
    """

    def __init__(self, reason: SupportRefusalReason, detail: str) -> None:
        """Build the typed refusal for one unusable support verdict.

        Args:
            reason: The rule the payload broke.
            detail: Safe explanation naming identifiers, positions and lengths only.

        Raises:
            ValueError: If the reason is not a `SupportRefusalReason` or the detail is blank, which
                would make the refusal unreadable at its raising site rather than a typed outcome.
        """
        if type(reason) is not SupportRefusalReason:
            raise ValueError("a support refusal names one SupportRefusalReason")
        if not detail.strip():
            raise ValueError("a support refusal needs a non-empty detail")
        self.reason = reason
        self.detail = detail
        super().__init__(f"citation support refused the {reason.value} rule: {detail}")


class CitationVerdict(StrEnum):
    """The three judgements LKRES §7 names for one claim against one retrieved passage.

    LKRES §7 fixes the vocabulary: a passage either entails the claim, does not entail it, or
    contradicts it. The members are the runtime vocabulary I3.07 records; the contract's wire value
    for the contradiction is `CitationSupportStatus.CONTRADICTORY`, and `support_status` maps onto
    it so a citation stores what the verdict said without a second contract value. No member is a
    structural state: a `validated` citation can carry any of them.

    Attributes:
        SUPPORTED: The passage entails the claim in its version and context (LKRES §7).
        UNSUPPORTED: The passage does not entail the claim, so the claim must be revised, qualified
            or omitted (LKRES §7).
        CONTRADICTS: The passage states something conflicting, which is surfaced rather than hidden
            (LKRES §5 `validate_citations` "contradictory claims"; §7).
    """

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"
    CONTRADICTS = "contradicts"

    @property
    def support_status(self) -> CitationSupportStatus:
        """Return the citation contract's status for this verdict.

        Returns:
            The `CitationSupportStatus` a `Citation.support` field records for this verdict, so the
            runtime vocabulary and the wire value cannot drift apart.
        """
        if self is CitationVerdict.SUPPORTED:
            return CitationSupportStatus.SUPPORTED
        if self is CitationVerdict.UNSUPPORTED:
            return CitationSupportStatus.UNSUPPORTED
        return CitationSupportStatus.CONTRADICTORY

    @classmethod
    def parse(cls, value: str) -> CitationVerdict:
        """Read one runtime verdict from its exact member value.

        Args:
            value: The verdict text, exactly `supported`, `unsupported` or `contradicts`.

        Returns:
            The matching member.

        Raises:
            CitationSupportRefusal: `unsupported` is a member, so the reason is `UNKNOWN_VERDICT`
                for any other text. The value is not echoed: it is untrusted model text (D-06).
        """
        try:
            return cls(value)
        except ValueError as error:
            vocabulary = ", ".join(member.value for member in cls)
            raise CitationSupportRefusal(
                SupportRefusalReason.UNKNOWN_VERDICT,
                f"the verdict is not one of {vocabulary}; LKRES §7 defines exactly three "
                "judgements "
                "and no fourth value, confidence or score",
            ) from error

    @classmethod
    def from_support_status(cls, status: CitationSupportStatus) -> CitationVerdict:
        """Map the citation contract's status onto the runtime verdict it names.

        Args:
            status: The `CitationSupportStatus` value a reviewed verdict payload recorded.

        Returns:
            The runtime verdict for that status; the contract's `contradictory` value and this
            vocabulary's `contradicts` name the same judgement.

        Raises:
            CitationSupportRefusal: If the status is not a `CitationSupportStatus`, which would mean
                a caller bypassed the payload gate rather than a recorded verdict being wrong.
        """
        if type(status) is not CitationSupportStatus:
            raise CitationSupportRefusal(
                SupportRefusalReason.UNKNOWN_VERDICT,
                "a verdict status must be a CitationSupportStatus; LKRES §7 defines exactly three "
                "judgements and this module reads no other value",
            )
        if status is CitationSupportStatus.SUPPORTED:
            return cls.SUPPORTED
        if status is CitationSupportStatus.UNSUPPORTED:
            return cls.UNSUPPORTED
        return cls.CONTRADICTS


@dataclass(frozen=True, slots=True)
class SupportVerdict:
    """One recorded semantic-support judgement for one claim against one retrieved passage.

    It is a record of what a reviewed verdict source said, never a conclusion this module draws: it
    names the passage, the claim exactly as it was given, the closed verdict and the reviewer's
    rationale. It carries no confidence, score or source reference, because LKRES §7 defines none
    and `parse_support_verdicts` refuses a payload that supplies one.

    Attributes:
        span_id: `span:<uuid7>` passage the claim was cited to; it must be in the turn's manifest.
        claim: The claim exactly as it was given for review, so a verdict for other text is
            detectable as a mismatch rather than applied to the nearest claim.
        verdict: One of the three judgements LKRES §7 names.
        rationale: Why the verdict follows, in the passage's own terms; never shown as the claim's
            proof and never quoted into a log detail (D-06).
    """

    span_id: SpanId
    claim: str
    verdict: CitationVerdict
    rationale: str

    def __post_init__(self) -> None:
        """Prove the record names a passage, a claim, one verdict and a rationale.

        Raises:
            ValueError: If the span is not a `span:` identifier, the claim or rationale is blank, or
                the verdict is not a `CitationVerdict`. Each would make a recorded judgement
                unusable or unattributable.
        """
        if not self.span_id.startswith("span:") or len(self.span_id) <= len("span:"):
            raise ValueError("a support verdict names the span:<uuid7> passage it judges")
        if not self.claim.strip():
            raise ValueError("a support verdict records the claim exactly as it was given")
        if type(self.verdict) is not CitationVerdict:
            raise ValueError("a support verdict records one CitationVerdict")
        if not self.rationale.strip():
            raise ValueError("a support verdict records why the judgement follows")


#: Field names that would record a confidence or a score, which LKRES §7 does not define.
_CONFIDENCE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "confidence",
        "confidence_score",
        "certainty",
        "likelihood",
        "percentage",
        "probability",
        "score",
    }
)

#: Field names that would name a source the context did not supply, which is a fabricated reference.
_SOURCE_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "citation",
        "citation_manifest",
        "locator",
        "pack_id",
        "snapshot_id",
        "source_id",
        "source_url",
        "url",
    }
)

#: Fields one verdict entry declares; anything else is refused rather than carried along.
_VERDICT_FIELDS: Final[frozenset[str]] = frozenset({"span_id", "claim", "status", "rationale"})

#: The wire contract's own version field. Every parsed contract record carries it, so it is read as
#: the record's version rather than mistaken for an invented verdict field; any value but the one
#: contract version is refused.
_ENVELOPE_FIELDS: Final[frozenset[str]] = frozenset({"schema_version"})

#: The one top-level field a verdict payload declares.
_VERDICT_PAYLOAD_FIELD: Final[str] = "verdicts"


def _refuse_field(name: str, position: str) -> Never:
    """Refuse one undeclared payload field by classifying what it would have recorded.

    Args:
        name: The undeclared field name. It is untrusted model text, so it is classified and never
            echoed into the refusal detail (D-06).
        position: Where the field appeared, for example `verdict 2`. It is engine-written.

    Returns:
        Never returns: every branch raises.

    Raises:
        CitationSupportRefusal: `CONFIDENCE_SCORE` for a confidence-shaped field,
            `FABRICATED_SOURCE` for a source-shaped field, and `MALFORMED_VERDICT` for anything
            else. None of the details quote the field's value.
    """
    if name in _CONFIDENCE_FIELDS:
        raise CitationSupportRefusal(
            SupportRefusalReason.CONFIDENCE_SCORE,
            f"{position} carries a confidence field; LKRES §7 defines no confidence, score or "
            "percentage, so a verdict must state one of the three judgements and nothing else",
        )
    if name in _SOURCE_FIELDS:
        raise CitationSupportRefusal(
            SupportRefusalReason.FABRICATED_SOURCE,
            f"{position} carries a source field the context did not supply; the prompt forbids a "
            "citation, pack, snapshot or locator value the runtime did not give, so a verdict may "
            "name only a span it was shown (LKRES §7)",
        )
    raise CitationSupportRefusal(
        SupportRefusalReason.MALFORMED_VERDICT,
        f"{position} carries an undeclared field; the verdict record declares span_id, claim, "
        "status and rationale only, and no field this module does not read",
    )


def _require_schema_version(value: object, position: str) -> None:
    """Require a record's `schema_version` to be the one contract version.

    Args:
        value: The field's value as the payload carried it.
        position: Where the field appeared, for the refusal detail.

    Raises:
        CitationSupportRefusal: `MALFORMED_VERDICT` when the version is not the contract version.
            A record of another version is not read as the current shape, and the value is not
            quoted because a payload can carry any text.
    """
    if isinstance(value, bool) or value != CONTRACT_SCHEMA_VERSION:
        raise CitationSupportRefusal(
            SupportRefusalReason.MALFORMED_VERDICT,
            f"{position} carries a schema_version this runtime does not read; the record is "
            f"contract version {CONTRACT_SCHEMA_VERSION} and no other",
        )


def _verdict_payload_entries(payload: Mapping[str, object]) -> tuple[Mapping[str, object], ...]:
    """Read the declared verdict entries out of one untrusted payload.

    Args:
        payload: Parsed model output, as the gateway decoded it. Its text is untrusted (T09).

    Returns:
        The verdict entries, each a mapping, in the order the payload listed them.

    Raises:
        CitationSupportRefusal: `MALFORMED_VERDICT` when a top-level field is undeclared, when the
            `verdicts` field is missing or not a sequence of mappings, when a `schema_version` is
            not the contract version, or when the payload names no verdict. An empty payload would
            otherwise look like "nothing to refute".
    """
    for name in payload:
        if name in _ENVELOPE_FIELDS:
            _require_schema_version(payload[name], "the verdict payload")
            continue
        if name != _VERDICT_PAYLOAD_FIELD:
            _refuse_field(name, "the verdict payload")
    if _VERDICT_PAYLOAD_FIELD not in payload:
        raise CitationSupportRefusal(
            SupportRefusalReason.MALFORMED_VERDICT,
            "the verdict payload declares no verdicts field; LKRES §7 requires one judgement per "
            "claim under review",
        )
    declared = payload[_VERDICT_PAYLOAD_FIELD]
    if isinstance(declared, (str, bytes)) or not isinstance(declared, Sequence):
        raise CitationSupportRefusal(
            SupportRefusalReason.MALFORMED_VERDICT,
            "the verdicts field is not a sequence; a verdict proposal carries a list of entries",
        )
    entries: list[Mapping[str, object]] = []
    for position, entry in enumerate(cast("Sequence[object]", declared), start=1):
        if not isinstance(entry, Mapping):
            raise CitationSupportRefusal(
                SupportRefusalReason.MALFORMED_VERDICT,
                f"verdict {position} is not an object; every entry declares span_id, claim, status "
                "and rationale",
            )
        entries.append(cast("Mapping[str, object]", entry))
    if not entries:
        raise CitationSupportRefusal(
            SupportRefusalReason.MALFORMED_VERDICT,
            "the verdict payload names no claim; LKRES §7 requires a judgement for every claim "
            "under review, and an empty list is not a judgement",
        )
    return tuple(entries)


def _text_field(entry: Mapping[str, object], name: str, position: str) -> str:
    """Read one required non-blank text field from a verdict entry.

    Args:
        entry: One verdict entry from the payload.
        name: Declared field name to read.
        position: Where the entry appeared, for the refusal detail.

    Returns:
        The field's text.

    Raises:
        CitationSupportRefusal: `MALFORMED_VERDICT` when the field is missing, not a string or
            blank. The value is never quoted, only its role and position (D-06).
    """
    value = entry.get(name)
    if not isinstance(value, str) or not value.strip():
        raise CitationSupportRefusal(
            SupportRefusalReason.MALFORMED_VERDICT,
            f"{position} has no non-empty {name}; a verdict records the claim as given, one closed "
            "status and a rationale",
        )
    return value


def parse_support_verdicts(
    payload: Mapping[str, object],
    *,
    manifest: RetrievalManifest,
) -> tuple[SupportVerdict, ...]:
    """Turn one untrusted verdict payload into the recorded judgements the turn may use.

    The payload is model output (T09), so every field is checked before it can become a judgement:
    the top level declares `verdicts` only, each entry declares `span_id`, `claim`, `status` and
    `rationale` only, the status is the contract's closed vocabulary, and the span is one the turn
    actually retrieved. The wire contract's own `schema_version` is read at either level only to
    prove it is the one contract version. Anything else is a typed refusal, which is the honest
    outcome for output that was not the declared shape — never a default, a guess or a silently
    dropped field.

    Args:
        payload: Parsed model output for the `citation-support/v1` prompt family.
        manifest: The exact retrieval manifest of the turn the verdicts were asked about. A verdict
            names a passage, so a span the turn did not retrieve cannot be judged for it.

    Returns:
        The recorded verdicts in payload order, one per claim.

    Raises:
        CitationSupportRefusal: Naming the `SupportRefusalReason` the payload broke. It covers an
            unknown verdict, a confidence or score field, a fabricated source reference, a span the
            turn did not retrieve, a repeated span and a malformed entry.
    """
    retrieved = {passage.span_id for passage in manifest.passages}
    verdicts: list[SupportVerdict] = []
    seen: set[SpanId] = set()
    for position, entry in enumerate(_verdict_payload_entries(payload), start=1):
        for name in entry:
            if name in _ENVELOPE_FIELDS:
                _require_schema_version(entry[name], f"verdict {position}")
                continue
            if name not in _VERDICT_FIELDS:
                _refuse_field(name, f"verdict {position}")
        span_id = _text_field(entry, "span_id", f"verdict {position}")
        claim = _text_field(entry, "claim", f"verdict {position}")
        status = _text_field(entry, "status", f"verdict {position}")
        rationale = _text_field(entry, "rationale", f"verdict {position}")
        if span_id not in retrieved:
            raise CitationSupportRefusal(
                SupportRefusalReason.SPAN_MISMATCH,
                f"verdict {position} names a span the turn did not retrieve; a verdict may only "
                "judge a passage this turn's manifest recorded (LKRES §3, §7)",
            )
        if span_id in seen:
            raise CitationSupportRefusal(
                SupportRefusalReason.SPAN_MISMATCH,
                f"verdict {position} names a span another verdict already judged; one claim under "
                "review receives exactly one verdict (LKRES §7)",
            )
        try:
            recorded = CitationSupportStatus(status)
        except ValueError as error:
            raise CitationSupportRefusal(
                SupportRefusalReason.UNKNOWN_VERDICT,
                f"verdict {position} does not use the three judgements LKRES §7 defines; its "
                "status "
                "status is not printed here because model text is not copied into a refusal (D-06)",
            ) from error
        verdicts.append(
            SupportVerdict(
                span_id=span_id,
                claim=claim,
                verdict=CitationVerdict.from_support_status(recorded),
                rationale=rationale,
            )
        )
        seen.add(span_id)
    return tuple(verdicts)


class CitationDisposition(StrEnum):
    """What the runtime does with one cited claim once structure and support are both known.

    The vocabulary is LKRES §7's decision, not a second validation state: a `validated` citation can
    end as `supported`, `qualified` or `omitted`, and only the first may be presented as supported.

    Attributes:
        SUPPORTED: The citation resolved and the recorded verdict is `supported`, so the claim is
            presented with its citation and is not qualified.
        QUALIFIED: The citation resolved but its support verdict is `unsupported`, `contradicts` or
            absent, so the claim is kept, marked unsupported and its limitation stated (LKRES §7
            "revised, qualified or omitted"; "emit an honest limitation").
        OMITTED: The citation did not resolve and the one bounded repair did not resolve it either,
            so the claim is kept without a citation and marked unsupported. The refusal is recorded,
            so nothing is dropped silently and no citation is minted (LKRES §7; LK-05).
    """

    SUPPORTED = "supported"
    QUALIFIED = "qualified"
    OMITTED = "omitted"


@dataclass(frozen=True, slots=True)
class CitationReview:
    """One cited claim after its structure, its recorded verdict and at most one repair.

    It records the verdict and the evidence it rested on without claiming that the passage proves
    the claim: `verdict` is what the reviewed source said, `evidence` is the exact stored slice it
    judged, and `disposition` is what the runtime may now present. A structural outcome and a
    verdict are recorded separately, so reading either cannot be mistaken for the other (LKRES §7).

    Attributes:
        proposal: The last proposal the review checked, kept even when the review omits it, so a
            refused citation is recorded rather than silently dropped. Its offsets are the claim
            span.
        citation: The citation to commit with its recorded `support` and `validation`, or `None`
            when the disposition is `omitted` because the citation never resolved.
        disposition: `supported`, `qualified` or `omitted` (LKRES §7).
        verdict: The verdict the recorded source gave, or `None` when no verdict judged this
            citation. `None` is never presented as support.
        evidence: The exact stored excerpt the verdict was recorded against, or `None` when the
            citation never resolved. It is a stored slice, not model text.
        attempts: The structural results of each attempt, one or two, so the bounded repair is
            visible on the record.
        qualification: The sentence the answer text must carry for a claim that is not supported, or
            `None` when the claim is presented as supported.
    """

    proposal: Citation
    citation: Citation | None
    disposition: CitationDisposition
    verdict: CitationVerdict | None
    evidence: str | None
    attempts: tuple[CitationValidationResult, ...]
    qualification: str | None

    def __post_init__(self) -> None:
        """Prove the review states one coherent outcome.

        Raises:
            ValueError: If no attempt was recorded, if more than two attempts were recorded (the
                bound is one initial attempt plus one repair), if the disposition disagrees with the
                recorded citation, verdict or qualification, or if a record is blank. An incoherent
                review would let a caller present an unsupported claim as supported or drop a
                citation without saying so.
        """
        if not 1 <= len(self.attempts) <= 2:
            raise ValueError(
                "a citation review holds one attempt plus at most one bounded repair; LKRES §7 and "
                "ADR-005 permit exactly one repair, so a third attempt is a caller defect"
            )
        last = self.attempts[-1]
        if self.disposition is CitationDisposition.SUPPORTED:
            if (
                self.citation is None
                or self.citation.support is not CitationSupportStatus.SUPPORTED
            ):
                raise ValueError("a supported review commits a citation whose support is supported")
            if self.verdict is not CitationVerdict.SUPPORTED:
                raise ValueError("a supported review records the supported verdict it rested on")
            if not self.evidence or not self.evidence.strip():
                raise ValueError("a supported review records the stored evidence it rested on")
            if self.qualification is not None:
                raise ValueError("a supported review qualifies nothing")
            if last.outcome is not CitationValidationState.VALIDATED:
                raise ValueError("a supported review rests on a structurally validated citation")
            return
        if self.disposition is CitationDisposition.QUALIFIED:
            if self.citation is None:
                raise ValueError("a qualified review keeps the citation and marks the claim")
            if last.outcome is not CitationValidationState.VALIDATED:
                raise ValueError("a qualified review keeps a structurally validated citation")
            if self.citation.validation is not CitationValidationState.VALIDATED:
                raise ValueError("a qualified review records the structural result it validated")
            if self.verdict is CitationVerdict.SUPPORTED:
                raise ValueError("a supported verdict cannot qualify a claim")
            expected = None if self.verdict is None else self.verdict.support_status
            if self.citation.support is not expected:
                raise ValueError("a qualified review records the verdict it rested on, or none")
            if not self.evidence or not self.evidence.strip():
                raise ValueError("a qualified review records the stored evidence it rested on")
            if not self.qualification or not self.qualification.strip():
                raise ValueError("a qualified claim states the limitation in the answer text")
            return
        if self.citation is not None:
            raise ValueError(
                "an omitted review commits no citation; the claim keeps its limitation"
            )
        if self.verdict is not None or self.evidence is not None:
            raise ValueError("an omitted review records no verdict and no evidence to rest on")
        if last.outcome is CitationValidationState.VALIDATED:
            raise ValueError("an omitted review rests on a citation that did not resolve")
        if not self.qualification or not self.qualification.strip():
            raise ValueError("an omitted citation states the limitation rather than disappearing")

    @property
    def claim_start(self) -> int:
        """Return the zero-based code-point offset where the reviewed claim starts.

        Returns:
            The last proposal's `claim_start`, so a caller names the claim without a second copy of
            the offsets on the review.
        """
        return self.proposal.claim_start

    @property
    def claim_end(self) -> int:
        """Return the exclusive code-point offset where the reviewed claim ends.

        Returns:
            The last proposal's `claim_end`, which is always greater than `claim_start`.
        """
        return self.proposal.claim_end

    @property
    def repaired(self) -> bool:
        """Return whether the review used its one permitted repair.

        Returns:
            True when a second attempt was recorded, which is at most one repair (ADR-005).
        """
        return len(self.attempts) > 1


@dataclass(frozen=True, slots=True)
class _ReviewContext:
    """The records every attempt of one review is checked against.

    It exists so the check of one attempt takes one argument beside the proposal, which keeps the
    bounded repair readable: a review never re-reads a record between attempts.

    Attributes:
        pack: The frozen pack version the answer is produced from.
        claim_text: Answer text the claim offsets address.
        passages: Citation set of that pack version, keyed by span ID.
        snapshots: Snapshot records keyed by snapshot ID.
        source_texts: Stored snapshot text keyed by snapshot ID.
        manifest: The turn's exact retrieval manifest.
        lesson: The lesson version being written, or `None`.
        verdicts: Recorded verdicts keyed by the span each one judged.
    """

    pack: LessonSourcePack
    claim_text: str
    passages: Mapping[SpanId, SourceSpan]
    snapshots: Mapping[SourceId, SourceSnapshot]
    source_texts: Mapping[SourceId, str]
    manifest: RetrievalManifest
    lesson: Lesson | None
    verdicts: Mapping[SpanId, SupportVerdict]


@dataclass(frozen=True, slots=True)
class _AttemptedClaim:
    """One proposal after its structural check, with the verdict and passage when it resolved.

    Attributes:
        proposal: The citation proposal this attempt checked.
        result: The structural result of the attempt.
        verdict: The recorded verdict for the proposal's span, or `None` when the source recorded
            none or the citation did not resolve.
        passage: The stored passage the citation resolved to, or `None` when it did not.
    """

    proposal: Citation
    result: CitationValidationResult
    verdict: SupportVerdict | None
    passage: SourceSpan | None


def _verdict_index(verdicts: Sequence[SupportVerdict]) -> dict[SpanId, SupportVerdict]:
    """Index the recorded verdicts by the span each judged.

    Args:
        verdicts: Verdicts the payload gate accepted, in payload order.

    Returns:
        The verdicts keyed by span, so an attempt finds its own judgement without scanning.

    Raises:
        CitationSupportRefusal: `SPAN_MISMATCH` when two verdicts name one span, which would let an
            attempt pick a judgement by ordering rather than by the source's decision.
    """
    index: dict[SpanId, SupportVerdict] = {}
    for verdict in verdicts:
        if verdict.span_id in index:
            raise CitationSupportRefusal(
                SupportRefusalReason.SPAN_MISMATCH,
                f"span {verdict.span_id} received two verdicts; one claim under review receives "
                "exactly one judgement (LKRES §7)",
            )
        index[verdict.span_id] = verdict
    return index


def _attempt_claim(context: _ReviewContext, proposal: Citation) -> _AttemptedClaim:
    """Check one proposal structurally and attach the verdict and passage it resolved to.

    Args:
        context: The records the attempt is checked against.
        proposal: Citation proposal to check, either the original one or the one repair.

    Returns:
        The attempt, with the verdict and passage only when the citation resolved.

    Raises:
        CitationSupportRefusal: `CLAIM_MISMATCH` when the recorded verdict judged text other than
            the claim the citation addresses. Applying it would attach a judgement to a claim it was
            not about, so the refusal is honest and the caller must repair.
    """
    result = validate_citation(
        citation=proposal,
        pack=context.pack,
        claim_text=context.claim_text,
        passages=context.passages,
        snapshots=context.snapshots,
        source_texts=context.source_texts,
        manifest=context.manifest,
        lesson=context.lesson,
    )
    if result.outcome is not CitationValidationState.VALIDATED:
        return _AttemptedClaim(proposal=proposal, result=result, verdict=None, passage=None)
    verdict = context.verdicts.get(proposal.span_id)
    if verdict is not None:
        claim_slice = context.claim_text[proposal.claim_start : proposal.claim_end]
        if verdict.claim != claim_slice:
            raise CitationSupportRefusal(
                SupportRefusalReason.CLAIM_MISMATCH,
                f"the verdict for span {proposal.span_id} judges text other than claim "
                f"[{proposal.claim_start}:{proposal.claim_end}]; a judgement attaches to the claim "
                "it was given and is never stretched to a nearby one (LKRES §7)",
            )
    return _AttemptedClaim(
        proposal=proposal,
        result=result,
        verdict=verdict,
        passage=context.passages[proposal.span_id],
    )


def _is_supported(attempt: _AttemptedClaim) -> bool:
    """Report whether one attempt resolved and its recorded verdict is `supported`.

    Args:
        attempt: The attempt to classify.

    Returns:
        True only when the citation validated and a recorded verdict said `supported`. No structural
        success alone can make this true (LKRES §7).
    """
    return (
        attempt.result.outcome is CitationValidationState.VALIDATED
        and attempt.verdict is not None
        and attempt.verdict.verdict is CitationVerdict.SUPPORTED
    )


def _supported_review(
    attempt: _AttemptedClaim, attempts: tuple[CitationValidationResult, ...]
) -> CitationReview:
    """Build the review of a claim whose citation resolved and whose verdict said `supported`.

    Args:
        attempt: The attempt that resolved and was supported.
        attempts: Structural results of every attempt this review made, in order.

    Returns:
        A `supported` review whose citation records the verdict's contract status and whose evidence
        is the stored excerpt, so the record says what the judgement rested on (LKRES §7).
    """
    return CitationReview(
        proposal=attempt.proposal,
        citation=attempt.proposal.model_copy(
            update={
                "support": CitationSupportStatus.SUPPORTED,
                "validation": CitationValidationState.VALIDATED,
            }
        ),
        disposition=CitationDisposition.SUPPORTED,
        verdict=CitationVerdict.SUPPORTED,
        evidence=None if attempt.passage is None else attempt.passage.excerpt,
        attempts=attempts,
        qualification=None,
    )


def _claim_span_text(proposal: Citation) -> str:
    """Return the learner-facing name of the claim one proposal annotates.

    Args:
        proposal: Citation proposal whose claim offsets are named.

    Returns:
        The claim span in brackets, so a qualification sentence says which claim it qualifies
        without quoting the claim text or an excerpt (D-06).
    """
    return f"claim [{proposal.claim_start}:{proposal.claim_end}]"


def _limitation(attempt: _AttemptedClaim) -> str:
    """Return the sentence that states why one resolved claim is not presented as supported.

    Args:
        attempt: A resolved attempt whose verdict is absent, `unsupported` or `contradicts`.

    Returns:
        One sentence naming the claim span and the limitation, with no excerpt and no claim text:
        the answer already carries the claim, and the sentence says how to read it (LKRES §7).
    """
    span = _claim_span_text(attempt.proposal)
    if attempt.verdict is None:
        return (
            f"{span} is qualified: no support verdict was recorded for its passage, so the claim "
            "is presented as unsupported rather than as supported."
        )
    if attempt.verdict.verdict is CitationVerdict.CONTRADICTS:
        return (
            f"{span} is qualified: the recorded verdict is `contradicts`, so the conflicting "
            "passage is shown with the claim and the claim is not presented as supported; the "
            "conflict is surfaced rather than hidden."
        )
    return (
        f"{span} is qualified: the recorded verdict is `unsupported`, so the claim is presented as "
        "unsupported rather than as supported by the cited passage."
    )


def _unresolved_review(
    attempt: _AttemptedClaim, attempts: tuple[CitationValidationResult, ...]
) -> CitationReview:
    """Build the qualify-or-omit outcome of a claim that is still unresolved after the repair.

    Args:
        attempt: The last attempt, which either failed structurally or was not supported.
        attempts: Structural results of every attempt this review made, in order.

    Returns:
        A `qualified` review when the last attempt resolved, so its citation is kept and marked with
        the verdict that failed to support the claim; an `omitted` review when it did not resolve,
        so the claim keeps its limitation and the failed check is recorded instead of the citation.
    """
    if attempt.result.outcome is CitationValidationState.VALIDATED:
        return CitationReview(
            proposal=attempt.proposal,
            citation=attempt.proposal.model_copy(
                update={
                    "support": None
                    if attempt.verdict is None
                    else attempt.verdict.verdict.support_status,
                    "validation": CitationValidationState.VALIDATED,
                }
            ),
            disposition=CitationDisposition.QUALIFIED,
            verdict=None if attempt.verdict is None else attempt.verdict.verdict,
            evidence=None if attempt.passage is None else attempt.passage.excerpt,
            attempts=attempts,
            qualification=_limitation(attempt),
        )
    check = attempt.result.check
    if check is None:
        raise ValueError(
            "a citation validation result that is not validated must name the check it failed"
        )
    return CitationReview(
        proposal=attempt.proposal,
        citation=None,
        disposition=CitationDisposition.OMITTED,
        verdict=None,
        evidence=None,
        attempts=attempts,
        qualification=(
            f"{_claim_span_text(attempt.proposal)} is qualified: the citation failed the "
            f"{check.value} check and the one permitted repair did not resolve it, so the claim is "
            "presented without a citation and is not presented as supported."
        ),
    )


def review_citation(
    *,
    citation: Citation,
    pack: LessonSourcePack,
    claim_text: str,
    passages: Mapping[SpanId, SourceSpan],
    snapshots: Mapping[SourceId, SourceSnapshot],
    source_texts: Mapping[SourceId, str],
    manifest: RetrievalManifest,
    verdicts: Sequence[SupportVerdict],
    repair: Citation | None = None,
    lesson: Lesson | None = None,
) -> CitationReview:
    """Validate one citation, record its verdict and apply at most one bounded repair.

    The order is the card's contract, and structure always runs before the verdict:

    1. the proposal is checked structurally against the turn's manifest, the pack and stored text;
    2. only a citation that resolved is matched with a recorded verdict, and a verdict that judged
       other text is refused rather than applied;
    3. a resolved citation whose verdict is `supported` ends the review as `supported`;
    4. a structural failure, or a verdict that is `unsupported`, `contradicts` or absent, consumes
       the one permitted repair when the caller supplied one;
    5. a second failure yields `qualified` (resolved, marked unsupported) or `omitted` (unresolved,
       claim kept and marked unsupported). No third attempt exists, and no verdict can upgrade a
       citation that did not validate.

    The function is pure: it reads no file, clock, model or network, calls no model and mutates no
    record. The one repair is a proposal the caller already holds, which is what makes the bound
    provable instead of a policy the caller is trusted to honour.

    Args:
        citation: Citation proposal the model proposed for one claim.
        pack: The frozen pack version the answer is produced from.
        claim_text: Answer text the claim offsets address.
        passages: Citation set of that pack version, keyed by `span:<uuid7>`.
        snapshots: Snapshot records keyed by `source:<uuid7>`.
        source_texts: Stored snapshot text keyed by `source:<uuid7>`.
        manifest: The exact retrieval manifest this turn recorded (LKRES §3, §4).
        verdicts: Recorded verdicts the payload gate accepted; a span with no verdict is reviewed
            without one rather than given an invented judgement.
        repair: The single repaired proposal to try when the first attempt is not supported, or
            `None` when the caller supplies no repair. Passing a second repair is not expressible.
        lesson: The lesson version being written, or `None` when the caller is not writing one.

    Returns:
        The review, whose disposition says whether the claim is presented as supported, qualified or
        without a citation.

    Raises:
        CitationSupportRefusal: `CLAIM_MISMATCH` when a recorded verdict judged other text than the
            claim a resolved citation addresses, or `SPAN_MISMATCH` when one span received two
            verdicts. Both are unusable judgements rather than claims the runtime may present.
    """
    context = _ReviewContext(
        pack=pack,
        claim_text=claim_text,
        passages=passages,
        snapshots=snapshots,
        source_texts=source_texts,
        manifest=manifest,
        lesson=lesson,
        verdicts=_verdict_index(verdicts),
    )
    first = _attempt_claim(context, citation)
    if _is_supported(first):
        return _supported_review(first, (first.result,))
    if repair is None:
        return _unresolved_review(first, (first.result,))
    second = _attempt_claim(context, repair)
    if _is_supported(second):
        return _supported_review(second, (first.result, second.result))
    return _unresolved_review(second, (first.result, second.result))


def answer_with_qualifications(claim_text: str, reviews: Sequence[CitationReview]) -> str:
    """Return the answer text that states which of its claims are qualified (LKRES §7).

    A supported claim needs no note, so an answer whose reviews are all supported is returned
    unchanged. Otherwise the answer keeps every claim and gains one closing paragraph naming each
    qualified or uncited claim, so the learner reads an honest limitation rather than an unqualified
    assertion (LKRES §7 "emit an honest limitation").

    Args:
        claim_text: Answer text the reviews' claim spans address.
        reviews: The reviews of that answer's citations, in display order.

    Returns:
        The answer, with a qualification paragraph appended when any claim is qualified or omitted.
    """
    qualifications = [
        review.qualification for review in reviews if review.qualification is not None
    ]
    if not qualifications:
        return claim_text
    return (
        f"{claim_text}\n\nSome claims are qualified rather than supported. "
        f"{' '.join(qualifications)}"
    )


def assert_semantic_support(
    *,
    citation: Citation,
    claim_text: str,
    passage: SourceSpan,
) -> Never:
    """Refuse to judge whether a passage entails its claim, because that check is L3-02.

    LKRES §7 requires a semantic support check and states in the same section that "structural
    validity alone does not imply entailment". `validate_citation` therefore cannot report support,
    and `review_citation` records a verdict a reviewed source gave rather than judging one. This
    function remains the one seam a live entailment judgement must pass through, and it always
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
