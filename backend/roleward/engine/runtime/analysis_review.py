"""Versioned learner review of one gap analysis: confirm, correct or remove, committed atomically.

Engine Spec §3.4 places `analysis_reviewed` after `analysis_proposed`, IDD §3.2 calls a candidate
correction "Self-reported knowledge or a disputed mapping; does not directly establish competence",
and Engine Spec §5.1 says "User correction creates a new reviewed version". This module is that
review: three intents over one stored analysis, each producing a new immutable version of the `gap:`
record and a new immutable `CandidateProfileVersion` that carries the learner's correction, written
together through one scoped commit.

The learner's intent is not a new vocabulary
--------------------------------------------
`roleward.engine.contracts.profile.CorrectionKind` already holds exactly the PRD US-06 vocabulary —
`confirm`, `correct`, `remove` — and `ProfileCorrection` already records one of them against the
record the learner corrected, with their own note and the time they made it. This module therefore
introduces no review enum, no review record type and no new field: a review is a new version of two
records the contracts already define, so the wire schema, the migration and the D-04 grammar are
untouched. The one thing the profile correction cannot carry is *what* the learner says instead, so
that lives where it belongs — in the reviewed analysis's `classification`, `basis` and claim
references.

The three intents, and what each may not do
-------------------------------------------
* **confirm** — the analysis stands. The new version differs from the reviewed one only in
  `review_status`, which becomes `ACCEPTED` (IDD §3.5 step 5). No basis, reference or rationale is
  rewritten, because confirming a proposal is not re-deriving it.
* **correct** — the learner replaces the candidate-side statement. The new version states the
  `SELF_REPORTED` basis (IDD §5.1 "Candidate correction"), the classification the learner stated,
  and the self-reported claim records that state it. It carries no source reference, no transfer
  scope and no evidence: a correction never becomes documented experience and is never an
  assessment, so this module refuses a correction that cites a source-backed claim exactly as the
  contract's own validator would. The mapping edge stays the requirement's `MAPS_TO_SKILL`; changing
  *which* skill a requirement maps to is a resolver decision (I1.13), not a review of the analysis.
* **remove** — the learner rejects the mapping. The new version keeps its content and becomes
  `REJECTED` (Engine Spec §3.3 "retained only where a caller needs the decision"), so nothing is
  deleted and the reason the mapping was proposed stays auditable.

Expected versions and replay
----------------------------
Every intent carries the analysis version the learner reviewed and the profile version the caller
last read (`None` when no profile version exists yet). A stored version that differs raises the
store's existing `ConflictFailure` with `STALE_VERSION` and both versions, and nothing at all is
written: the same race `SqliteCommitter.commit` already refuses. A missing or foreign identifier
behaves identically — in both cases the expected version is simply not present in the caller's
scope — so no error here distinguishes "not yours" from "not there" (D-06).

Replaying the same idempotency key returns the stored receipt, not a second version. The retry
rebuilds the *original* request from the versions the first attempt superseded, which is the version
`stored_review` reports, so the request hash is identical and `commit` replays rather than writing.
A different request under the same key stays `IDEMPOTENCY_CONFLICT`.

One short scoped transaction, and no work inside it
---------------------------------------------------
`review_analysis` does every read and every derivation first: the stored analysis, the profile, the
claims a correction cites and the reviewed payloads are all prepared before a connection is opened.
`AnalysisReviewCommitter.commit_review` then writes both record versions, their supersession
pointers, the idempotency row and the operation-run row in one `BEGIN IMMEDIATE`; a failure rolls
the whole review back, so a stale profile version cannot leave a new analysis version behind. No
model, adapter, search or HTTP call runs inside that transaction — this module makes none at all.

Changed input references, for the plan side
-------------------------------------------
`AnalysisReviewResult.changed_input_refs` names the analysis and profile versions the review
changed. `PlanVersion.input_versions` pins the same two kinds, so I2's approval check compares the
pinned version with what a review left current and refuses a stale approval (T10, Engine Spec §4.2
`approve_plan`). This module emits the references and touches nothing else: no plan and no evidence
record is read or written, so existing plan and evidence history stays exactly as it was.

Carry-forward on regeneration
-----------------------------
Re-running the analysis mints a fresh proposal per requirement and skill; the policy that produced
it has no memory of the learner, by design. `carry_forward_reviews` re-applies the committed
decisions to such a re-run: a confirmed mapping stays confirmed, a corrected mapping keeps the
learner's self-reported classification, and a removed mapping is excluded from the applicable set.
Decisions are matched on the *mapping* — requirement identifier plus canonical skill — rather than
on the gap record identifier, because a regeneration mints new `gap:` identifiers for the same
mapping. A stored analysis whose status is `PROPOSED` or `PENDING_REVIEW` is not a decision and is
ignored, so a proposal can never look like a learner's choice.

The carried kind is the learner's *intent*, not the mapping's basis: `carry_forward_reviews` reads
the `kind` of the committed `ProfileCorrection` the review wrote against that mapping — `confirm`
carries `CONFIRMED`, `correct` carries `CORRECTED`, `remove` carries `REMOVED` — so confirming a
mapping the policy proposed on a self-reported basis stays a confirmation instead of being
re-labelled as a correction. A committed decision whose correction the caller's profile versions do
not record is refused rather than guessed from the basis.

Out of scope
------------
Minting a `gap:` identifier and choosing `objective_ids` for a regenerated analysis is the
composition card's work (I1.25); this module never issues an identifier. Promoting a correction into
evidence, assessing it or projecting readiness is I4's policy, and the reviewed record has no field
one could occupy. The `analysis_reviewed` journal milestone is deliberately not appended: the closed
`JourneyMilestone` vocabulary and its projection live in `roleward.engine.runtime.projection`, which
this card's allowlist does not include, and inventing a second event vocabulary here would be a
contract event. The review's audit trail is the two immutable versions, the embedded
`ProfileCorrection` and the operation-run row written with them.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.gap_analysis import (
    GAP_BASIS_CLASSIFICATIONS,
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
)
from roleward.engine.contracts.ids import GapId, ProfileId, RunId
from roleward.engine.contracts.knowledge import ContractValidationError, KnowledgeStatus
from roleward.engine.contracts.profile import (
    CandidateProfileVersion,
    CorrectionKind,
    ProfileCorrection,
)
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    AnalysisReviewCommitter,
    ChangedInputRef,
    CommittedReview,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordStore,
    ReviewCommitRequest,
    StoredRecord,
)
from roleward.engine.runtime.gap_analysis import GapAnalysisResult, GapFinding

#: Version of the review policy this module applies (plan §5 "Extraction version identifiers").
#:
#: A substantive change to what one intent writes — the fixed correction rationale, the decision
#: that a correction is always a self-report, or the carry-forward rule — is a policy change with
#: its own version, and it is recorded on the operation run beside the prompt and model versions.
POLICY_VERSION: Final[str] = "review-policy-v1"

#: Registered operation name the review commits under (plan §4 facade registry).
#:
#: Engine Spec §4.2 and plan §4 name `review_analysis` as the operation, so the run row, the
#: idempotency key's uniqueness and the transport mapping all use that one spelling.
REVIEW_OPERATION: Final[str] = "review_analysis"

#: What the reviewed record states about a correction, authored here and naming no learner text.
#:
#: A correction is self-report (IDD §5.1) and the reviewed analysis's rationale must stay safe to
#: store and show, so it names the classification and the claim identifiers only. The learner's own
#: words live in the profile correction's `note`, which is the field the contract gives them.
CORRECTION_RATIONALE: Final[str] = (
    "The learner corrected this mapping to {classification} in their own words and it rests on the "
    "self-reported claim(s) {claims}; a correction is self-report, never documented experience and "
    "never an assessment (IDD §5.1)."
)

#: Review statuses that state a learner's decision; every other status is still a proposal.
DECIDED_STATUSES: Final[frozenset[KnowledgeStatus]] = frozenset(
    {KnowledgeStatus.ACCEPTED, KnowledgeStatus.REJECTED}
)

#: Classifications a correction may state, taken from the contract's own basis matrix.
SELF_REPORTED_CLASSIFICATIONS: Final[frozenset[GapClassification]] = GAP_BASIS_CLASSIFICATIONS[
    GapBasis.SELF_REPORTED
]


def _invalid(message: str) -> ContractValidationError:
    """Build one typed refusal of a review request that cannot be applied.

    Args:
        message: Safe text naming the rule and the identifiers involved. It never quotes the
            learner's note, a claim's scope or a source excerpt, so it can be logged and shown.

    Returns:
        The typed document failure, ready to raise. D-06 keeps one vocabulary, so a request naming
        something the caller did not supply and another owner's request are refused identically.
    """
    return ContractValidationError(ErrorCode.INVALID_DOCUMENT, message)


@dataclass(frozen=True, slots=True)
class ReviewRequest:
    """What one learner asked to do with one stored gap analysis, against expected versions.

    A plain value the caller builds from its validated request: it holds no connection, no
    timestamp source and no callback, so the review can validate it before any read happens.

    Attributes:
        gap_id: `gap:<uuid7>` identifier of the analysis being reviewed.
        expected_version: Analysis version the learner reviewed. A different stored version is
            `STALE_VERSION` and nothing is written.
        profile_id: `profile:<uuid7>` identifier of the profile version that carries the correction.
        expected_profile_version: Profile version the caller last read, or `None` when it asserts no
            profile version exists yet and the review creates the first one.
        intent: What the learner did: `confirm`, `correct` or `remove` (PRD US-06).
        note: The learner's own reason, in their words. It is stored in the profile correction, and
            never copied into the analysis rationale.
        corrected_at: When the learner made the decision, timezone-aware. It is the reviewed
            profile version's `reviewed_at` and part of the request the idempotency key is bound to.
        classification: The classification a `correct` states. Required for `correct` and refused
            for `confirm` and `remove`, whose content is the analysis's own.
        claim_refs: The self-reported claims a `correct` rests on, each pinned to the version the
            caller read. Required for `correct` and refused for the other two intents.
    """

    gap_id: GapId
    expected_version: RecordVersion
    profile_id: ProfileId
    expected_profile_version: int | None
    intent: CorrectionKind
    note: str
    corrected_at: datetime
    classification: GapClassification | None = None
    claim_refs: tuple[ClaimVersionRef, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a request that does not state one applicable intent.

        Raises:
            ValueError: If a version is not a positive integer (or `None` for the profile), the note
                is blank, the timestamp is naive, or the intent and the correction fields disagree.
                The last case is the important one: a `correct` with no stated change would record a
                correction that changes nothing, and a `confirm` carrying one would claim a change
                the learner did not make.
        """
        self._require_versions()
        if not self.note.strip():
            raise ValueError("a review carries the learner's own reason for the decision")
        if self.corrected_at.utcoffset() is None:
            raise ValueError("a review's corrected_at must be timezone-aware")
        if self.intent is CorrectionKind.CORRECT:
            if self.classification is None or not self.claim_refs:
                raise ValueError(
                    "a correction states the classification the learner asserts and the "
                    "self-reported claim it rests on; without both it would change nothing"
                )
            return
        if self.classification is not None or self.claim_refs:
            raise ValueError(
                f"a {self.intent.value} review states no changed classification and no claim; only "
                "a correction replaces the learner's statement"
            )

    def _require_versions(self) -> None:
        """Require the expected versions to be the positive integers a review can compare.

        Raises:
            ValueError: If the expected analysis version is not a positive integer, or the expected
                profile version is neither `None` nor positive. A review always supersedes an
                analysis, so it never asserts that none exists.
        """
        if isinstance(self.expected_version, bool) or self.expected_version < 1:
            raise ValueError(
                "a review names the positive analysis version the learner reviewed; a review never "
                "asserts that no analysis exists yet"
            )
        expected_profile = self.expected_profile_version
        if expected_profile is None:
            return
        if isinstance(expected_profile, bool) or expected_profile < 1:
            raise ValueError(
                "a review names the positive profile version it last read, or None when it asserts "
                "no profile version exists yet"
            )


@dataclass(frozen=True, slots=True)
class ReviewPreparation:
    """The reviewed records one intent produces, before anything is written.

    Attributes:
        analysis: The reviewed version-2 gap analysis, already validated against the contract's own
            basis, classification and lineage rules.
        profile: The reviewed profile version: the previous version's content, its corrections and
            the new correction appended.
        correction: The correction the profile version carries, which is also what a caller shows
            the learner as the history of their decision.
    """

    analysis: GapAnalysis
    profile: CandidateProfileVersion
    correction: ProfileCorrection


@dataclass(frozen=True, slots=True)
class AnalysisReviewResult:
    """One committed (or replayed) review, with everything the caller and I2 need.

    Attributes:
        policy_version: Version of the review policy that produced the reviewed records.
        run_id: Run identifier of the attempt that committed the review; on a replay, the original
            attempt's identifier.
        intent: What the learner did.
        analysis: The reviewed analysis version, read back from committed state.
        analysis_version: Version the commit assigned to it.
        profile: The reviewed profile version, read back from committed state.
        profile_version: Version the commit assigned to it.
        correction: The correction that version carries.
        changed_input_refs: The analysis and profile versions this review changed, for a later plan
            approval check to compare (T10). Nothing else was written.
        replayed: True when the result came from a stored receipt instead of a new write.
    """

    policy_version: str
    run_id: RunId
    intent: CorrectionKind
    analysis: GapAnalysis
    analysis_version: int
    profile: CandidateProfileVersion
    profile_version: int
    correction: ProfileCorrection
    changed_input_refs: tuple[ChangedInputRef, ...]
    replayed: bool


@dataclass(frozen=True, slots=True)
class _BaseVersions:
    """The versions a review starts from: current on a first attempt, superseded on a retry.

    Attributes:
        analysis_version: Version of the analysis the reviewed version supersedes.
        profile_version: Version of the profile the reviewed version supersedes, or `None` when the
            review creates the first one.
    """

    analysis_version: int
    profile_version: int | None


def prepare_review(
    *,
    request: ReviewRequest,
    analysis: GapAnalysis,
    profile: CandidateProfileVersion | None,
    claims: Sequence[CompetencyClaim] = (),
) -> ReviewPreparation:
    """Derive the reviewed records one intent produces, without writing anything.

    This is the pure half of the review: it takes values the caller already read in its authorised
    scope and returns the two records a commit would write. Nothing is generated here — the gap and
    profile identifiers come from the request and the record, so ADR-004 D-04 keeps identifier
    issuance in the application layer.

    Args:
        request: The learner's intent and the versions it was stated against.
        analysis: The stored analysis version being reviewed, already decoded and validated.
        profile: The stored profile version the review supersedes, or `None` when it creates the
            first one.
        claims: The claims the request cites, read at the versions it pinned. An empty sequence is
            correct for `confirm` and `remove`, which cite none.

    Returns:
        The reviewed analysis, the reviewed profile version and the correction between them.

    Raises:
        ValueError: If the request is internally inconsistent (see `ReviewRequest.__post_init__`).
        ContractValidationError: With `INVALID_DOCUMENT` when a correction states a classification
            the self-reported basis cannot support, cites a claim the caller did not supply, cites a
            claim that is not a self-report about the analysed skill, or when the derived record
            would violate its own contract.
    """
    if request.intent is CorrectionKind.CORRECT:
        reviewed = _corrected_analysis(request, analysis, _index_claims(claims))
    else:
        status = (
            KnowledgeStatus.ACCEPTED
            if request.intent is CorrectionKind.CONFIRM
            else KnowledgeStatus.REJECTED
        )
        reviewed = _with_review_status(analysis, status)
    correction, reviewed_profile = _reviewed_profile(request, profile)
    return ReviewPreparation(analysis=reviewed, profile=reviewed_profile, correction=correction)


def review_analysis(
    scope: Scope,
    request: ReviewRequest,
    *,
    store: RecordStore,
    committer: AnalysisReviewCommitter,
    idempotency_key: str,
    run_id: RunId,
    started_at: datetime,
    finished_at: datetime,
    operation: str = REVIEW_OPERATION,
) -> AnalysisReviewResult:
    """Apply one learner intent to one stored analysis through a scoped, atomic commit.

    Every read and every derivation happens before the write transaction opens: the stored analysis,
    the profile version, the claims a correction cites and both reviewed payloads. The commit then
    writes the two new versions, the supersession pointers, the idempotency row and the operation
    run in one transaction, and a failure rolls all of it back.

    Args:
        scope: Owner and optional journey the caller is authorised for. Every read is filtered on it
            and every row is written with it; no scope value comes from the request.
        request: The learner's intent and the versions it was stated against.
        store: Scope-aware record store the current and historical versions are read through.
        committer: Commit boundary the reviewed records and their receipt are written through.
        idempotency_key: Caller-supplied replay key, unique per `(owner, operation, key)`.
        run_id: `run:<uuid7>` identifier minted for this attempt.
        started_at: When the operation started, timezone-aware.
        finished_at: When the operation produced its request, timezone-aware; the commit stamps the
            reviewed rows with it.
        operation: Registered operation name; `review_analysis` unless a caller registers the same
            handler under another documented name.

    Returns:
        The committed analysis and profile versions, the correction, the changed input references
        and whether this call replayed a stored receipt.

    Raises:
        ConflictFailure: `STALE_VERSION` if the analysis or profile version the request expects is
            not the stored one, with both versions allowlisted, or `IDEMPOTENCY_CONFLICT` if the key
            already committed a different request. Nothing is written in either case.
        ContractValidationError: With `INVALID_DOCUMENT` if the request cannot be applied to this
            analysis, or if the analysis or a cited claim is not a record this review can use.
        InvalidDocumentFailure: If a stored row is not the record its type promises, or the receipt
            does not name the two records this review writes.
        NotFoundFailure: If the scope names a journey this owner does not have, or the operation run
            identifier is already recorded outside it.
        ValueError: If a timestamp is naive or the request is malformed; caller defects (D-06).
    """
    base = _base_versions(
        scope,
        request,
        store=store,
        committer=committer,
        operation=operation,
        idempotency_key=idempotency_key,
    )
    preparation = prepare_review(
        request=request,
        analysis=_analysis_payload(store.read(scope, request.gap_id, base.analysis_version)),
        profile=_profile_at(store, scope, request, base.profile_version),
        claims=_cited_claims(store, scope, request),
    )
    committed = committer.commit_review(
        scope,
        ReviewCommitRequest(
            operation=operation,
            idempotency_key=idempotency_key,
            run_id=run_id,
            started_at=started_at,
            finished_at=finished_at,
            analysis=preparation.analysis,
            profile=preparation.profile,
            expected_analysis_version=base.analysis_version,
            expected_profile_version=base.profile_version,
            policy_version=POLICY_VERSION,
        ),
    )
    return _result(scope, store=store, request=request, committed=committed)


def _base_versions(
    scope: Scope,
    request: ReviewRequest,
    *,
    store: RecordStore,
    committer: AnalysisReviewCommitter,
    operation: str,
    idempotency_key: str,
) -> _BaseVersions:
    """Decide which versions this attempt starts from: the current ones, or the superseded ones.

    Args:
        scope: Owner and optional journey the caller is authorised for.
        request: The learner's intent and its expected versions.
        store: Scope-aware record store the current versions are read through.
        committer: Commit boundary the stored receipt is looked up on.
        operation: Registered operation name the key was used with.
        idempotency_key: Caller-supplied replay key.

    Returns:
        The superseded versions when this key already committed, so the retry rebuilds the original
        request and the commit path can replay it; otherwise the versions the request expects, after
        checking that they really are current.

    Raises:
        ConflictFailure: `STALE_VERSION` if the expected version is not the stored one. A retry that
            reaches this path for an unknown key behaves exactly like a first attempt.
        InvalidDocumentFailure: If the stored receipt names a review that supersedes no analysis
            version, which no review can do.
    """
    stored = committer.stored_review(scope, operation, idempotency_key)
    if stored is not None:
        return _superseded_versions(scope, store=store, request=request, stored=stored)
    _require_current_version(scope, store=store, request=request)
    return _BaseVersions(
        analysis_version=request.expected_version,
        profile_version=request.expected_profile_version,
    )


def _superseded_versions(
    scope: Scope,
    *,
    store: RecordStore,
    request: ReviewRequest,
    stored: CommittedReview,
) -> _BaseVersions:
    """Rebuild the versions the stored review superseded, so a retry replays its receipt.

    Args:
        scope: Owner and optional journey the caller is authorised for.
        store: Scope-aware record store the superseded versions are read through.
        request: The retry's request, used only for its identifiers.
        stored: The committed review a caller cannot tell apart from its own attempt.

    Returns:
        The analysis version before the committed one and the profile version before it, or `None`
        when the committed review created the first profile version.

    Raises:
        InvalidDocumentFailure: If the committed review supersedes analysis version zero, which no
            review of an existing analysis can do.
    """
    if stored.analysis_version < 2:
        raise InvalidDocumentFailure(
            "the stored review supersedes no analysis version; a review always writes the version "
            "after the one it reviewed",
            record_id=request.gap_id,
            field="analysis_version",
        )
    return _BaseVersions(
        analysis_version=stored.analysis_version - 1,
        profile_version=stored.profile_version - 1 or None,
    )


def _require_current_version(scope: Scope, *, store: RecordStore, request: ReviewRequest) -> None:
    """Check that the versions the request expects are the ones currently stored.

    The check runs before any payload is derived and before the write transaction opens, so a stale
    review costs no work and writes nothing. The answers match the store's optimistic version check
    exactly: a version that is not current is `STALE_VERSION` with both versions, and an identifier
    with no visible version at all is the same stale conflict against version zero — which is what a
    foreign identifier and an unknown one both produce (D-06).

    Args:
        scope: Owner and optional journey the caller is authorised for.
        store: Scope-aware record store the current versions are read through.
        request: The learner's intent and its expected versions.

    Raises:
        ConflictFailure: `STALE_VERSION` if the analysis expected version is not current, or the
            profile version is not the stored one (including a create for an existing profile).
    """
    _require_analysis_version(
        scope, store=store, gap_id=request.gap_id, expected=request.expected_version
    )
    _require_profile_version(
        scope, store=store, profile_id=request.profile_id, expected=request.expected_profile_version
    )


def _require_analysis_version(
    scope: Scope, *, store: RecordStore, gap_id: GapId, expected: int
) -> None:
    """Require the expected analysis version to be the stored current one.

    Args:
        scope: Owner and optional journey the caller is authorised for.
        store: Scope-aware record store the analysis is read through.
        gap_id: `gap:<uuid7>` identifier being reviewed.
        expected: Analysis version the learner reviewed.

    Raises:
        ConflictFailure: `STALE_VERSION` with the expected and stored versions, or with stored
            version zero when no version is visible in the scope.
    """
    try:
        record = store.read(scope, gap_id)
    except NotFoundFailure:
        raise ConflictFailure(expected_version=expected, actual_version=0) from None
    if record.version != expected:
        raise ConflictFailure(expected_version=expected, actual_version=record.version)


def _require_profile_version(
    scope: Scope, *, store: RecordStore, profile_id: ProfileId, expected: int | None
) -> None:
    """Require the expected profile version to be the stored current one, or absent.

    Args:
        scope: Owner and optional journey the caller is authorised for.
        store: Scope-aware record store the profile is read through.
        profile_id: `profile:<uuid7>` identifier the correction is recorded on.
        expected: Profile version the caller last read, or `None` when it asserts none exists.

    Raises:
        ConflictFailure: `STALE_VERSION` when a version is expected but another is stored, when one
            is expected and none is visible, or when a create arrives for a profile that exists.
    """
    try:
        record = store.read(scope, profile_id)
    except NotFoundFailure:
        if expected is None:
            return
        raise ConflictFailure(expected_version=expected, actual_version=0) from None
    if expected is None:
        raise ConflictFailure(expected_version=0, actual_version=record.version)
    if record.version != expected:
        raise ConflictFailure(expected_version=expected, actual_version=record.version)


def _profile_at(
    store: RecordStore, scope: Scope, request: ReviewRequest, version: int | None
) -> CandidateProfileVersion | None:
    """Read the profile version a review supersedes, or report that it creates the first one.

    Args:
        store: Scope-aware record store the profile is read through.
        scope: Owner and optional journey the caller is authorised for.
        request: The learner's intent; its profile identifier names the record.
        version: Version to read, or `None` when the review creates the first one.

    Returns:
        The decoded profile version, or `None` for a create.

    Raises:
        NotFoundFailure: If the version is not visible in the scope, which the earlier version
            check already refused for a first attempt and which a stored receipt's own version
            cannot produce.
        InvalidDocumentFailure: If the stored row is not a candidate profile version.
    """
    if version is None:
        return None
    return _profile_payload(store.read(scope, request.profile_id, version))


def _cited_claims(
    store: RecordStore, scope: Scope, request: ReviewRequest
) -> tuple[CompetencyClaim, ...]:
    """Read every claim a correction cites, at exactly the version the request pinned.

    Args:
        store: Scope-aware record store the claims are read through.
        scope: Owner and optional journey the caller is authorised for.
        request: The learner's intent; only a correction cites claims.

    Returns:
        The claims, in the order the request listed them.

    Raises:
        NotFoundFailure: If a pinned claim version is not visible in the scope. A claim another
            owner holds and a claim that does not exist therefore produce the identical failure.
        InvalidDocumentFailure: If a stored row is not a competency claim.
    """
    return tuple(
        _claim_payload(store.read(scope, ref.id, ref.version)) for ref in request.claim_refs
    )


def _analysis_payload(record: StoredRecord[StrictModel]) -> GapAnalysis:
    """Narrow one decoded record to the version-2 gap analysis a review can re-version.

    Args:
        record: Stored record the identifier resolved to inside the caller's scope.

    Returns:
        The gap analysis, unchanged.

    Raises:
        InvalidDocumentFailure: If the payload is a version-1 `GapRecord`, another record type's
            model, or an analysis whose declared identifier is not the record it was stored under.
            A version-1 record has no basis, no analysed skill and no mapping, so reviewing it would
            require inventing the lineage the review is supposed to preserve.
    """
    payload = record.payload
    if not isinstance(payload, GapAnalysis):
        raise InvalidDocumentFailure(
            "the reviewed record is not a version-2 gap analysis; a version-1 gap record carries "
            "no basis, analysed skill or mapping, so it is re-analysed rather than reviewed",
            record_id=record.record_id,
            field="payload",
        )
    if payload.id != record.record_id:
        raise InvalidDocumentFailure(
            "the stored gap analysis declares an identifier the record is not stored under",
            record_id=record.record_id,
            field="id",
        )
    return payload


def _profile_payload(record: StoredRecord[StrictModel]) -> CandidateProfileVersion:
    """Narrow one decoded record to the candidate profile version a review supersedes.

    Args:
        record: Stored record the identifier resolved to inside the caller's scope.

    Returns:
        The profile version, unchanged.

    Raises:
        InvalidDocumentFailure: If the payload is another record type's model. A record's stored
            type and its document cannot disagree on the review path.
    """
    payload = record.payload
    if not isinstance(payload, CandidateProfileVersion):
        raise InvalidDocumentFailure(
            "the reviewed profile record is not a candidate profile version",
            record_id=record.record_id,
            field="payload",
        )
    return payload


def _claim_payload(record: StoredRecord[StrictModel]) -> CompetencyClaim:
    """Narrow one decoded record to the competency claim a correction cites.

    Args:
        record: Stored record the claim identifier and version resolved to inside the scope.

    Returns:
        The claim, unchanged.

    Raises:
        InvalidDocumentFailure: If the payload is another record type's model, which would let a
            correction cite something that is not a claim at all.
    """
    payload = record.payload
    if not isinstance(payload, CompetencyClaim):
        raise InvalidDocumentFailure(
            "a correction cites a competency claim, and the stored record is another type",
            record_id=record.record_id,
            field="payload",
        )
    return payload


def _index_claims(claims: Sequence[CompetencyClaim]) -> Mapping[str, CompetencyClaim]:
    """Index the supplied claims by identifier, refusing a repeated one.

    Args:
        claims: Claims the caller read at the versions its request pinned, in any order.

    Returns:
        Claim identifier to claim, for the references a correction may resolve.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the same claim identifier is supplied
            twice, because a correction could then cite two different versions of one claim.
    """
    indexed: dict[str, CompetencyClaim] = {}
    for claim in claims:
        if claim.id in indexed:
            raise _invalid(
                f"claim {claim.id} is supplied twice; one correction cites one version of a claim, "
                "because a second version would make the citation ambiguous (D-04)."
            )
        indexed[claim.id] = claim
    return indexed


def _with_review_status(analysis: GapAnalysis, status: KnowledgeStatus) -> GapAnalysis:
    """Return the same analysis content with the review lifecycle a confirm or remove states.

    Args:
        analysis: The stored analysis being reviewed.
        status: `ACCEPTED` for a confirm, `REJECTED` for a remove.

    Returns:
        A re-validated analysis whose only changed field is `review_status`, so confirming or
        removing a proposal never rewrites the basis, references or rationale it proposed.

    Raises:
        ContractValidationError: If the re-validated record fails a contract check, which the
            stored row could only do if it was decoded under another version.
    """
    document = analysis.model_dump(mode="json")
    document["review_status"] = status.value
    return _validated(document)


def _corrected_analysis(
    request: ReviewRequest, analysis: GapAnalysis, claims: Mapping[str, CompetencyClaim]
) -> GapAnalysis:
    """Return the analysis a correction states: a self-report over the claims the learner cites.

    Args:
        request: The correction, with its classification and pinned claim references.
        analysis: The stored analysis being corrected, whose mapping and requirement stay fixed.
        claims: The claims the caller read, indexed by identifier.

    Returns:
        A re-validated analysis resting on the `SELF_REPORTED` basis, carrying the learner's
        classification and the self-reported claim references, with no source, transfer scope or
        evidence reference left behind.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the requested classification is one a
            self-report cannot honestly support, or when a cited claim is missing, not a self-report
            or about another skill. A source-backed claim is refused here rather than relabelled, so
            a correction can never become documentation (IDD §5.1).
    """
    classification = _require_self_reported_classification(request.classification)
    refs = _require_self_reported_claims(request, analysis, claims)
    document = analysis.model_dump(mode="json")
    document.update(
        {
            "classification": classification.value,
            "basis": GapBasis.SELF_REPORTED.value,
            "rationale": _correction_rationale(classification, refs),
            "transfer_scope": None,
            "mapping": _maps_to_skill(analysis),
            "claim_refs": [ref.model_dump(mode="json") for ref in refs],
            "source_refs": [],
            "review_status": KnowledgeStatus.ACCEPTED.value,
        }
    )
    return _validated(document)


def _require_self_reported_classification(
    classification: GapClassification | None,
) -> GapClassification:
    """Return the classification a correction states, refusing one a self-report cannot support.

    Args:
        classification: Classification the learner stated, or `None` on a non-correct intent.

    Returns:
        The stated classification, when `GAP_BASIS_CLASSIFICATIONS` allows it beside a self-report.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the classification is missing or
            outside what the self-reported basis supports. A transfer or an unknown answer is not a
            correction the learner can state about their own experience.
    """
    if classification is not None and classification in SELF_REPORTED_CLASSIFICATIONS:
        return classification
    supported = ", ".join(sorted(item.value for item in SELF_REPORTED_CLASSIFICATIONS))
    raise _invalid(
        f"a correction states one of {supported}; that is all the self-reported basis supports, "
        "and a correction is never documented experience or an assessment (IDD §5.1)."
    )


def _require_self_reported_claims(
    request: ReviewRequest,
    analysis: GapAnalysis,
    claims: Mapping[str, CompetencyClaim],
) -> tuple[ClaimVersionRef, ...]:
    """Return the claim references a correction cites, after proving each is a self-report.

    Args:
        request: The correction, with the claim references and versions it pinned.
        analysis: The stored analysis being corrected; its skill is the one a claim must be about.
        claims: The claims the caller read, indexed by identifier.

    Returns:
        The pinned references, unchanged and in the order the learner listed them.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a reference does not resolve, cites a
            source-backed claim, or cites a claim about another skill. The first case refuses a
            claim the caller did not supply exactly like another owner's (D-06).
    """
    for ref in request.claim_refs:
        claim = claims.get(ref.id)
        if claim is None:
            raise _invalid(
                f"claim {ref.id} does not resolve in the caller's scope; a correction cites the "
                "claim it read, and an unknown claim and another owner's are refused identically."
            )
        if claim.basis is not ClaimBasis.SELF_REPORTED:
            raise _invalid(
                f"claim {ref.id} is source-backed and cannot be presented as a correction; a "
                "learner's change is self-report and never documented experience (IDD §5.1)."
            )
        if claim.skill_id != analysis.skill_id:
            raise _invalid(
                f"claim {ref.id} is about another skill than the analysed one; a correction "
                "changes what the learner claims about this skill, not which skill was mapped."
            )
    return request.claim_refs


def _correction_rationale(
    classification: GapClassification, refs: Sequence[ClaimVersionRef]
) -> str:
    """Return the safe rationale text a corrected analysis carries.

    Args:
        classification: Classification the learner stated.
        refs: Claim references the correction pins.

    Returns:
        One sentence naming the classification and the claim identifiers, never the learner's own
        wording: that wording belongs to the profile correction's `note`.
    """
    claims = ", ".join(sorted(ref.id for ref in refs))
    return CORRECTION_RATIONALE.format(classification=classification.value, claims=claims)


def _maps_to_skill(analysis: GapAnalysis) -> Mapping[str, str]:
    """Return the requirement-to-skill mapping edge a self-reported analysis cites.

    A correction replaces the candidate-side statement, not the requirement's reviewed mapping, so
    the edge stays `MAPS_TO_SKILL` from the pinned requirement to the analysed skill even when the
    reviewed version previously cited a transfer edge (IDD §3.3).

    Args:
        analysis: The stored analysis being corrected.

    Returns:
        The JSON-shaped mapping edge the re-validated record carries.
    """
    return {
        "relation_type": RelationType.MAPS_TO_SKILL.value,
        "from_id": analysis.requirement.id,
        "to_id": analysis.skill_id,
    }


def _validated(document: Mapping[str, object]) -> GapAnalysis:
    """Validate one derived analysis document against its own contract model.

    Args:
        document: JSON-shaped analysis document a review derived from a stored one.

    Returns:
        The validated analysis, so a reviewed record can never be written with a basis matrix,
        lineage or mapping rule the contract refuses.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the derived document fails the
            contract, naming the rule rather than quoting any stored or learner text.
    """
    try:
        return GapAnalysis.model_validate(document)
    except ValueError as error:
        raise _invalid(
            "the reviewed gap analysis does not satisfy its own contract; the stored version, the "
            f"intent and the claims cited cannot produce one record ({type(error).__name__})."
        ) from error


def _reviewed_profile(
    request: ReviewRequest, profile: CandidateProfileVersion | None
) -> tuple[ProfileCorrection, CandidateProfileVersion]:
    """Build the reviewed profile version that carries the learner's correction.

    Engine Spec §5.1 says a user correction creates a new reviewed version, and IDD §3.2 makes the
    corrections part of that anchor. The new version therefore repeats the previous version's
    content and corrections and appends this one, so earlier corrections are carried forward rather
    than dropped, and the superseded version keeps the history it had.

    Args:
        request: The learner's intent, note, target and decision time.
        profile: The profile version the review supersedes, or `None` when it creates the first one.

    Returns:
        The correction and the profile version to commit, whose `version` is the one the commit
        assigns.

    Raises:
        ValueError: If the note is blank or the decision time is naive; `ProfileCorrection` states
            both rules and refuses them.
    """
    correction = ProfileCorrection(
        kind=request.intent,
        target_id=request.gap_id,
        note=request.note.strip(),
        corrected_at=request.corrected_at,
    )
    next_version = _next_profile_version(profile)
    if profile is None:
        created = CandidateProfileVersion(
            id=request.profile_id,
            version=next_version,
            corrections=(correction,),
            reviewed_at=request.corrected_at,
        )
        return correction, created
    document = profile.model_dump(mode="json")
    document.update(
        {
            "version": next_version,
            "corrections": [
                *[item.model_dump(mode="json") for item in profile.corrections],
                correction.model_dump(mode="json"),
            ],
            "reviewed_at": request.corrected_at,
        }
    )
    return correction, CandidateProfileVersion.model_validate(document)


def _next_profile_version(profile: CandidateProfileVersion | None) -> int:
    """Return the version a reviewed profile row will carry.

    Args:
        profile: The profile version the review supersedes, or `None` for a create.

    Returns:
        The superseded version plus one, or `1` for the first version. The commit assigns the same
        number; computing it here keeps the stored payload's own `version` field honest.
    """
    if profile is None:
        return 1
    return profile.version + 1


def _result(
    scope: Scope,
    *,
    store: RecordStore,
    request: ReviewRequest,
    committed: CommittedReview,
) -> AnalysisReviewResult:
    """Read the committed versions back and build the review's result.

    Args:
        scope: Owner and optional journey the caller is authorised for.
        store: Scope-aware record store the committed versions are read through.
        request: The learner's intent and identifiers.
        committed: The committed review the adapter returned or replayed.

    Returns:
        The result, built from committed state rather than from the derived payloads, so a replay
        and a first attempt return equal values.

    Raises:
        InvalidDocumentFailure: If a committed row is not the record its type promises, or the
            reviewed profile does not carry the correction this review records.
    """
    review = committed
    analysis = _analysis_payload(store.read(scope, request.gap_id, review.analysis_version))
    profile = _profile_payload(store.read(scope, request.profile_id, review.profile_version))
    return AnalysisReviewResult(
        policy_version=POLICY_VERSION,
        run_id=review.run_id,
        intent=request.intent,
        analysis=analysis,
        analysis_version=review.analysis_version,
        profile=profile,
        profile_version=review.profile_version,
        correction=_correction_for(profile, request),
        changed_input_refs=review.changed_input_refs,
        replayed=review.replayed,
    )


def _correction_for(profile: CandidateProfileVersion, request: ReviewRequest) -> ProfileCorrection:
    """Return the correction a reviewed profile version records for this review.

    Args:
        profile: The reviewed profile version read back from committed state.
        request: The learner's intent and the gap identifier it was stated about.

    Returns:
        The newest correction in the version that names this mapping and this intent.

    Raises:
        InvalidDocumentFailure: If the version carries no such correction, which would mean the
            committed profile and the committed analysis disagree about what the review did.
    """
    for correction in reversed(profile.corrections):
        if correction.kind is request.intent and correction.target_id == request.gap_id:
            return correction
    raise InvalidDocumentFailure(
        "the reviewed profile version does not carry the correction this review records",
        record_id=profile.id,
        field="corrections",
    )


class CarriedDecisionKind(StrEnum):
    """What a regenerated proposal inherits from the learner's committed decision.

    Attributes:
        PENDING: The mapping has no committed decision, so the regenerated finding is a proposal
            awaiting review (IDD §3.4 `analysis_proposed`).
        CONFIRMED: The learner confirmed the mapping; it stays accepted through regeneration.
        CORRECTED: The learner corrected the mapping; the regenerated finding keeps the
            self-reported classification they stated rather than the policy's proposal.
        REMOVED: The learner removed the mapping; it is excluded from the applicable set without
            being deleted from the history.
    """

    PENDING = "pending"
    CONFIRMED = "confirmed"
    CORRECTED = "corrected"
    REMOVED = "removed"


#: The decision a regenerated finding carries for each committed correction kind.
#:
#: The correction's `kind` records what the learner did to the mapping; the analysis's `basis` only
#: says what the mapping rests on. A learner may confirm a mapping the policy proposed as a
#: self-report, and that decision is a confirmation, so carry-forward translates the intent and
#: never re-derives it from the basis. Every correction kind states exactly one decision, and a kind
#: this map does not hold has no carried decision at all.
CORRECTION_DECISION_KINDS: Final[Mapping[CorrectionKind, CarriedDecisionKind]] = {
    CorrectionKind.CONFIRM: CarriedDecisionKind.CONFIRMED,
    CorrectionKind.CORRECT: CarriedDecisionKind.CORRECTED,
    CorrectionKind.REMOVE: CarriedDecisionKind.REMOVED,
}


@dataclass(frozen=True, slots=True)
class CarriedDecision:
    """One regenerated finding with the learner's decision carried forward onto it.

    Attributes:
        finding: The finding the policy just produced, unchanged. This record carries the decision
            beside it rather than over it, so a caller can always show the proposal next to the
            learner's answer.
        kind: What the decision was, or `PENDING` when the mapping has none.
        reviewed: The committed analysis version the decision came from, or `None` when pending. It
            pins the version and carries the learner's classification, basis and claim references.
    """

    finding: GapFinding
    kind: CarriedDecisionKind
    reviewed: GapAnalysis | None

    @property
    def applicable(self) -> bool:
        """Report whether the mapping is still part of the analysis.

        Returns:
            False exactly for a removed mapping, which a plan must leave out; every other decision
            keeps the mapping, with the learner's classification where they stated one.
        """
        return self.kind is not CarriedDecisionKind.REMOVED

    @property
    def review_status(self) -> KnowledgeStatus:
        """Report the review lifecycle the mapping carries after carry-forward.

        Returns:
            The committed decision's status, or `PROPOSED` for a mapping the learner has not
            reviewed yet — a proposal is never reported as accepted.
        """
        if self.reviewed is None:
            return KnowledgeStatus.PROPOSED
        return self.reviewed.review_status


@dataclass(frozen=True, slots=True)
class CarriedForwardResult:
    """One regenerated analysis with the committed decisions carried forward.

    Attributes:
        policy_version: Version of the review policy that produced the decisions.
        decisions: One decision per regenerated finding, in the result's own order, so the same
            inputs produce the same order whatever order the caller supplied the reviews in.
    """

    policy_version: str
    decisions: tuple[CarriedDecision, ...]

    def decisions_with_kind(self, kind: CarriedDecisionKind) -> tuple[CarriedDecision, ...]:
        """Return the decisions of one kind, in result order.

        Args:
            kind: Decision kind to select.

        Returns:
            The matching decisions, in the order the result holds them.
        """
        return tuple(decision for decision in self.decisions if decision.kind is kind)

    @property
    def applicable_findings(self) -> tuple[GapFinding, ...]:
        """Return the findings a plan may still count.

        Returns:
            Every finding except the mappings the learner removed.
        """
        return tuple(decision.finding for decision in self.decisions if decision.applicable)

    @property
    def removed_findings(self) -> tuple[GapFinding, ...]:
        """Return the findings the learner removed.

        Returns:
            The removed mappings, retained so a caller can show what was excluded and why.
        """
        return tuple(
            decision.finding
            for decision in self.decisions
            if decision.kind is CarriedDecisionKind.REMOVED
        )


def carry_forward_reviews(
    result: GapAnalysisResult,
    *,
    reviewed: Sequence[GapAnalysis],
    profiles: Sequence[CandidateProfileVersion],
) -> CarriedForwardResult:
    """Re-apply the learner's committed decisions to a regenerated analysis.

    The policy that produced `result` is deterministic and stateless, so a re-run has no memory of
    the learner: the same inputs propose the same mappings again. This function is where the
    learner's decisions rejoin it. A confirmed mapping stays confirmed, a corrected one keeps the
    self-reported classification the learner stated, and a removed one is excluded from the
    applicable set while its history stays readable in the superseded version.

    Decisions are matched on the mapping — the requirement identifier and the canonical skill —
    rather than on the gap record identifier, because a regeneration mints fresh `gap:` identifiers
    for the same requirement and skill. A stored analysis that is still `PROPOSED` or
    `PENDING_REVIEW` is a proposal, not a decision, and is ignored.

    What the decision *was* comes from the committed correction, never from the mapped basis: the
    `kind` of the `ProfileCorrection` the review wrote against that analysis states the learner's
    intent (`confirm`, `correct` or `remove`), and the carried kind is that intent translated. A
    confirmed self-reported mapping therefore stays confirmed, while a corrected one stays corrected
    even though both rest on the same basis.

    Args:
        result: The finding set a regenerated analysis produced.
        reviewed: The current gap analyses the caller read in its authorised scope. Any analysis
            that states no decision is ignored.
        profiles: The current profile versions the caller read in the same scope. The committed
            correction in them states what each decided mapping's learner did.

    Returns:
        One decision per finding, in the finding result's order, with the applicable and removed
        findings exposed beside it.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when two committed decisions name the same
            requirement and skill, because a caller could then not tell which one applies; when a
            committed analysis names no requirement or skill; or when a committed decision's
            correction is absent from the supplied profile versions, because guessing the kind from
            the basis would report a decision the learner did not make. Nothing is written here.
    """
    decisions = _committed_decisions(reviewed)
    corrections = _committed_corrections(profiles)
    carried = tuple(_carried_decision(finding, decisions, corrections) for finding in result.gaps)
    return CarriedForwardResult(policy_version=POLICY_VERSION, decisions=carried)


def _committed_decisions(reviewed: Sequence[GapAnalysis]) -> Mapping[tuple[str, str], GapAnalysis]:
    """Index the committed decisions by mapping, ignoring proposals.

    Args:
        reviewed: Stored gap analyses the caller read in its scope.

    Returns:
        Requirement identifier and skill to the committed analysis that decided that mapping.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when two committed analyses decide the same
            mapping, which would make carry-forward depend on the order the caller supplied them in.
    """
    decided: dict[tuple[str, str], GapAnalysis] = {}
    for analysis in reviewed:
        if analysis.review_status not in DECIDED_STATUSES:
            continue
        key = (analysis.requirement.id, analysis.skill_id)
        if key in decided:
            raise _invalid(
                f"requirement {analysis.requirement.id} and {analysis.skill_id} carry two "
                "committed review decisions; one mapping has one current decision, so the caller "
                "supplies the current versions only (D-04)."
            )
        decided[key] = analysis
    return decided


def _carried_decision(
    finding: GapFinding,
    decisions: Mapping[tuple[str, str], GapAnalysis],
    corrections: Mapping[str, CorrectionKind],
) -> CarriedDecision:
    """Pair one regenerated finding with the decision that applies to its mapping.

    Args:
        finding: The finding the policy just produced.
        decisions: Committed decisions indexed by requirement identifier and skill.
        corrections: Committed correction kinds indexed by the record they were stated about.

    Returns:
        The finding, its decision kind and the committed analysis behind the decision.
    """
    reviewed = decisions.get((finding.requirement.id, finding.skill_id))
    if reviewed is None:
        return CarriedDecision(finding=finding, kind=CarriedDecisionKind.PENDING, reviewed=None)
    return CarriedDecision(
        finding=finding, kind=_decision_kind(reviewed, corrections), reviewed=reviewed
    )


def _decision_kind(
    reviewed: GapAnalysis, corrections: Mapping[str, CorrectionKind]
) -> CarriedDecisionKind:
    """Read the carried decision from the learner's committed intent for one decided mapping.

    The basis a mapping rests on says nothing about what the learner decided: the policy can propose
    a self-reported mapping that the learner then confirms, so the decision is read from the
    correction's `kind` and a missing one is refused rather than guessed.

    Args:
        reviewed: The committed analysis that decided the mapping.
        corrections: Committed correction kinds indexed by the record they were stated about.

    Returns:
        `CONFIRMED` for a `confirm`, `CORRECTED` for a `correct` and `REMOVED` for a `remove`.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the supplied profile versions record
            no correction for this analysis, or record a kind that states no carried decision; the
            committed analysis then disagrees with the committed profile and nothing is assumed.
    """
    intent = corrections.get(reviewed.id)
    if intent is None:
        raise _invalid(
            f"the committed decision on {reviewed.id} carries no correction in the supplied "
            "profile versions, so what the learner did cannot be carried forward without "
            "guessing it (D-04)."
        )
    carried = CORRECTION_DECISION_KINDS.get(intent)
    if carried is None:
        raise _invalid(
            f"a correction of kind {intent} on {reviewed.id} states no decision this policy can "
            "carry forward (PRD US-06)."
        )
    return carried


def _committed_corrections(
    profiles: Sequence[CandidateProfileVersion],
) -> Mapping[str, CorrectionKind]:
    """Index the newest committed correction kind per reviewed record.

    A profile version accumulates the corrections made against it, so the last correction naming a
    record is the one that decided it: a mapping confirmed and then corrected is a correction. The
    versions are read in ascending order regardless of the order the caller supplied them in, so the
    result cannot depend on that order.

    Args:
        profiles: Profile versions the caller read in its authorised scope.

    Returns:
        The target record identifier to the kind of the newest correction naming it.
    """
    stated: dict[str, CorrectionKind] = {}
    for profile in sorted(profiles, key=lambda supplied: supplied.version):
        for correction in profile.corrections:
            stated[correction.target_id] = correction.kind
    return stated
