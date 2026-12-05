"""The gap review application service: one `review_analysis` operation over the facade and store.

Plan §4 gives the application composition one job — "API application services resolve authenticated
journey scope, inject the adapters and build one immutable `OperationRegistry` for the application
facade" — and lists `review_analysis` beside the analysis operations. I1.24 implemented the review
itself as a pure engine step over a scoped store and a commit boundary; this module is the
composition that puts it behind the facade, and `roleward.api.routes.i1_review` is the transport
that reaches it. Nothing here mounts a route, so the real application is unchanged until I1.30.

One registry, one dispatch path
-------------------------------
The service owns one `OperationFacade` over one `OperationRegistry` built as
`INTERNAL_OPERATIONS.with_operations(...)` with exactly one addition: the `review_analysis` triple.
The facade — never a public method — validates the caller's payload, mints the run identifier, runs
the handler and builds the envelope, so an unregistered name is the facade's typed `POLICY_REJECTED`
and a payload that adds an owner, journey or unknown field fails before the handler runs. The
`reviewed` reader is not an operation: it reads the record store inside the caller's scope and
returns a typed document — including, once the analysis has been reviewed, the profile identifier
and current version a further correction must extend — because a read is not something the
catalogue dispatches. The route makes
no adapter call of its own; both paths go through this service.

Scope before any read, and one uniform denial
---------------------------------------------
`Scope` is the first argument of both public methods and the only authority on ownership: the
payload has no owner or journey field, the route builds the scope from the session and the path
only, and the handler proves the journey through the scope-filtered journey projection before the
review reads the analysis. The store then filters every statement inside SQL, so a foreign journey
and an unknown one are the identical `NOT_FOUND` — same body, same headers, no detail and no retry
(D-06/T22) — and no handler decides existence before the statement does. A foreign or unknown
mapping *inside* a journey the caller owns is the engine's documented `STALE_VERSION` with the
stored version `0`, indistinguishable from a stale read of a mapping that does not exist.

What the request states, and what the server owns
-------------------------------------------------
A request carries the analysis version the learner reviewed, the profile version the caller last
read, the intent (`confirm`, `correct` or `remove`), the learner's own reason, and the instant they
decided. The replay key arrives in the `Idempotency-Key` header, never in the body: `ReviewPayload`
holds it beside the request rather than inside it, so a client cannot choose the key that a second
request will be compared against. A correction additionally states the classification the learner
asserts and the self-reported claims it rests on, which is what the engine's `ReviewRequest` already
refuses to accept a correction without.

The decision instant is the caller's because the review's replay is bound to the request it
commits: `SqliteCommitter` hashes the reviewed records — including the profile version's
`reviewed_at` — and excludes the run's own timestamps, so a retry under the same key replays only
when the learner's decision time is the same value. Nothing else about the request is invented here:
the run identifier comes from the facade, the clock stamps the operation run, and the reviewed
records are derived by the engine.

What this module deliberately does not do
-----------------------------------------
It adds no review vocabulary, no second record type and no migration: a review is a new version of
the `gap:` analysis and of the `profile:` version that carries the learner's correction, which the
contracts already define. It issues no identifier — the mapping's `gap:` and `profile:` identifiers
arrive in the request, so ADR-004 D-04 keeps issuance in the composition that authors the request.
It writes no event, touches no plan and promotes nothing to evidence: the learner's correction
stays self-report, and I4 owns any promotion. `carry_forward_reviews` and the policy version stay in
the engine module, which this one calls and never re-implements.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final

from pydantic import AwareDatetime, Field, StringConstraints, field_validator

from roleward.api.i1_intake import IdempotencyKey
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import OperationResult, RecordVersion
from roleward.engine.contracts.gap_analysis import ClaimVersionRef, GapAnalysis
from roleward.engine.contracts.ids import GapId, PersistedId, ProfileId, RunId
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.profile import (
    CandidateProfileVersion,
    CorrectionKind,
    CorrectionNote,
    ProfileCorrection,
)
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    AnalysisReviewCommitter,
    ChangedInputRef,
    InvalidDocumentFailure,
    RecordStore,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime import analysis_review
from roleward.engine.runtime.analysis_review import AnalysisReviewResult, ReviewRequest
from roleward.engine.runtime.errors import RolewardError, ValidationFailure
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES
from roleward.engine.runtime.operation_registry import (
    INTERNAL_OPERATIONS,
    Operation,
    OperationRegistry,
    OperationRequest,
)

#: Registered operation name the whole review surface is addressed by.
#:
#: The name is the engine module's own constant rather than a second spelling, because the run row,
#: the idempotency key's uniqueness and the transport mapping all have to agree on it.
REVIEW_OPERATION: Final[str] = analysis_review.REVIEW_OPERATION

#: Safe text a review that does not state one applicable intent is refused with.
#:
#: The engine's `ReviewRequest` refuses the same shape with its own message, but that rule is stated
#: for a programmer building the value by hand; the transport answer is one fixed sentence so a
#: client learns which intents exist without being told which field the server checked.
REJECTED_REVIEW_MESSAGE: Final[str] = (
    "A review states exactly one of confirm, correct or remove: only a correction carries the "
    "classification the learner asserts and the claims it rests on, and it carries both."
)

#: Largest number of claims one correction may cite.
#:
#: A correction states the self-reported claim it rests on, which is one or two in every documented
#: flow, and every reference costs one scoped read. The bound is a transport ceiling rather than a
#: contract rule: it keeps one request from asking the store for an arbitrary number of records
#: while leaving any honest correction far below it.
MAX_CITED_CLAIMS: Final[int] = 32

#: One learner note, bounded by the engine's own private-text ceiling.
#:
#: `CorrectionNote` already refuses a blank value and trims surrounding whitespace, which is exactly
#: what the stored correction keeps; the transport adds the byte ceiling the input boundary uses so
#: one request cannot carry an unbounded document.
ReviewNote = Annotated[CorrectionNote, StringConstraints(max_length=MAX_INPUT_TEXT_BYTES)]

#: The options the facade hands a handler. The closed model has no members at this milestone, so a
#: handler cannot read an option this operation has not declared.
_NO_OPTIONS: Final[OperationOptions] = OperationOptions()


def utc_now() -> datetime:
    """Return the current instant as a timezone-aware UTC datetime.

    Returns:
        `datetime.now(UTC)`, which the review stamps the operation run with. It is a module function
        rather than a default argument so the application and a test can pass the same callable and
        a test can substitute a fixed clock.
    """
    return datetime.now(UTC)


class GapReviewRequest(StrictModel):
    """One learner review of one stored gap analysis, as the caller states it.

    This is the model the router validates the request body with, so the transport rules and the
    rules the facade applies are one implementation: an unknown key, a missing version or an
    identifier outside its grammar is refused by the same model, whichever boundary reaches it.
    The model carries no owner, journey, run or replay key, so the authorised scope and the key
    come from the session and the header only.

    Attributes:
        gap_id: `gap:<uuid7>` identifier of the analysis being reviewed.
        expected_version: Analysis version the learner reviewed. A different stored version is
            `STALE_VERSION` and nothing is written.
        profile_id: `profile:<uuid7>` identifier of the profile the correction is recorded on.
        expected_profile_version: Profile version the caller last read, or `None` when it asserts
            no profile version exists yet and the review creates the first one.
        intent: What the learner did: `confirm`, `correct` or `remove` (PRD US-06).
        note: The learner's own reason, in their words. It is stored in the profile correction and
            never copied into the analysis rationale.
        corrected_at: When the learner decided, timezone-aware. It is the reviewed profile
            version's `reviewed_at` and part of the request the idempotency key is bound to, which
            is why the client states it instead of the server stamping it.
        classification: The classification a `correct` states, one the self-reported basis
            supports. Required for `correct` and refused for the other two intents.
        claim_refs: The self-reported claims a `correct` rests on, each pinned to the version the
            caller read. Required for `correct` and refused for the other two intents.
    """

    gap_id: GapId
    expected_version: RecordVersion
    profile_id: ProfileId
    expected_profile_version: RecordVersion | None = None
    intent: CorrectionKind
    note: ReviewNote
    corrected_at: AwareDatetime
    classification: GapClassification | None = None
    claim_refs: tuple[ClaimVersionRef, ...] = Field(default=(), max_length=MAX_CITED_CLAIMS)

    @field_validator("expected_version", "expected_profile_version", mode="before")
    @classmethod
    def _version_is_an_integer(cls, value: object) -> object:
        """Refuse a boolean where a record version belongs.

        Pydantic's non-strict mode reads `true` as `1`, and a version of one is a real version, so
        without this rule a body could review version 1 while saying `true`. Every other shape —
        zero, a negative number, a fraction, text that is not a number — is already refused by the
        field's own type and bound.

        Args:
            value: Candidate version exactly as the request body carried it.

        Returns:
            The value unchanged, for the version field to validate.
        """
        if isinstance(value, bool):
            raise ValueError("a record version is a positive integer")
        return value


class GapReviewPayload(StrictModel):
    """The facade payload of `review_analysis`: the caller's request plus its replay key.

    The key travels beside the request rather than inside it so the router can take it from the
    `Idempotency-Key` header and the body has no field that could supply another. The facade
    validates this model, and the handler reads both members, so no second dispatch path exists.

    Attributes:
        idempotency_key: Caller-supplied replay key, unique per `(owner, operation, key)`.
        request: The learner's review, exactly as the transport validated it.
    """

    idempotency_key: IdempotencyKey
    request: GapReviewRequest


class ChangedInputRefDocument(StrictModel):
    """One authoritative input version a committed review changed.

    Attributes:
        record_id: D-04 identifier of the record the review versioned.
        record_type: Registered record type of that identifier.
        version: Version the commit assigned, positive and monotonic for that record.
    """

    record_id: PersistedId
    record_type: RecordType
    version: RecordVersion


class GapReviewResult(StrictModel):
    """The committed review document `review_analysis` returns.

    Every member is read back from committed state, so a first attempt and a replay of the same key
    return equal values apart from `replayed`.

    Attributes:
        policy_version: Version of the review policy that produced the reviewed records.
        run_id: Run identifier of the attempt that committed the review; on a replay, the original
            attempt's identifier rather than the retry's. The envelope carries the identifier of the
            attempt this request made, so a caller can tell the two apart.
        intent: What the learner did.
        analysis: The reviewed gap analysis version, as committed.
        analysis_version: Version the commit assigned to it.
        profile: The reviewed profile version that carries the correction, as committed.
        profile_version: Version the commit assigned to it.
        correction: The correction the reviewed profile version records for this review.
        changed_input_refs: The analysis and profile versions this review changed, for a later plan
            approval check to compare (T10). Nothing else was written.
        replayed: True when the result came from a stored receipt instead of a new write.
    """

    policy_version: Annotated[str, StringConstraints(min_length=1)]
    run_id: RunId
    intent: CorrectionKind
    analysis: GapAnalysis
    analysis_version: RecordVersion
    profile: CandidateProfileVersion
    profile_version: RecordVersion
    correction: ProfileCorrection
    changed_input_refs: tuple[ChangedInputRefDocument, ...]
    replayed: bool


class ProfileRefDocument(StrictModel):
    """The reviewed profile and the version a correction of this analysis must state.

    A correction creates a new profile version, so the expected version is the current one of the
    record the earlier review wrote. Reporting it here is what lets the correction form submit a
    legitimate expected version instead of guessing one; the caller cannot supply either member.

    Attributes:
        profile_id: `profile:<uuid7>` identifier the correction is recorded on.
        profile_version: Current record version of that profile, positive.
    """

    profile_id: ProfileId
    profile_version: RecordVersion


class GapReviewReadResult(StrictModel):
    """One stored gap analysis version, as a reload of the review reads it.

    The analysis document carries the decision itself — `review_status`, `basis` and the
    classification the learner stated — so a reload reports what was committed without re-deriving
    anything. The version the reload asked for is repeated beside it because a document's own
    `schema_version` is the wire contract version, not the record version.

    Attributes:
        gap_id: `gap:<uuid7>` identifier of the analysis.
        version: Record version this document is.
        is_current: True when this is the highest stored version, so a client knows whether its
            copy can still be reviewed or is superseded history.
        profile: The reviewed profile that carries this analysis's newest committed correction, with
            the version a correction must state, or `None` when no review has been committed for
            it yet. It is read from the correction that named this analysis, never from the caller.
        analysis: The stored analysis version, re-validated against its contract model.
    """

    gap_id: GapId
    version: RecordVersion
    is_current: bool
    profile: ProfileRefDocument | None = None
    analysis: GapAnalysis


@dataclass(frozen=True, slots=True)
class ServedReview:
    """One facade envelope paired with the typed review document it carries.

    Attributes:
        envelope: The `OperationResult` the transport renders: operation, run identifier, status,
            warnings, references and usage.
        document: The same result, re-validated into `GapReviewResult`, so the route reads fields
            instead of decoding the envelope's JSON mapping.
    """

    envelope: OperationResult
    document: GapReviewResult


class GapReviewService:
    """The `review_analysis` operation and its scoped read over one facade and one store.

    The service holds no per-call state: the store, the commit boundary, the run-identifier source
    and the clock are injected, so one instance serves the routes and a test harness with no
    difference in behaviour.

    Attributes:
        _store: Scope-filtered record store the review reads its inputs through.
        _committer: Commit boundary the reviewed versions, receipt and run row are written through.
        _clock: Source of every instant the review records, never read inside a write transaction.
        _registry: Instance registry: the internal catalogue plus `review_analysis`.
        _facade: The one facade every operation is executed through.
    """

    def __init__(
        self,
        *,
        store: RecordStore,
        committer: AnalysisReviewCommitter,
        new_run_id: Callable[[], RunId],
        clock: Callable[[], datetime],
    ) -> None:
        """Bind the review operation to its collaborators and register its handler.

        Args:
            store: Scope-filtered record store.
            committer: Commit boundary; the SQLite adapter in the application.
            new_run_id: Source of facade run identifiers.
            clock: Source of every instant the review records.
        """
        self._store = store
        self._committer = committer
        self._clock = clock
        self._registry: OperationRegistry = INTERNAL_OPERATIONS.with_operations(
            (
                Operation(
                    name=REVIEW_OPERATION,
                    payload_model=GapReviewPayload,
                    result_model=GapReviewResult,
                    handler=self._handle_review,
                ),
            )
        )
        self._facade = OperationFacade(new_run_id=new_run_id, registry=self._registry)

    def operation_names(self) -> tuple[str, ...]:
        """Return the registered operation names this service serves, in registration order.

        Returns:
            The probe first, because the instance registry extends the internal catalogue rather
            than replacing it, followed by `review_analysis`.
        """
        return self._registry.names()

    def review(self, scope: Scope, payload: GapReviewPayload) -> ServedReview:
        """Apply one learner intent to one stored analysis through the facade.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            payload: The learner's review and the replay key it is committed under.

        Returns:
            The envelope the transport renders and the reviewed document it carries, or the stored
            receipt of an earlier attempt with the same key and request.

        Raises:
            NotFoundFailure: If the journey is not visible in this scope, identical to an unknown
                identifier.
            ConflictFailure: `STALE_VERSION` if the analysis or profile version the request expects
                is not the stored one, with both versions allowlisted, or `IDEMPOTENCY_CONFLICT` if
                the key already committed a different request. Nothing is written in either case.
            ValidationFailure: `INVALID_DOCUMENT` if the request cannot be applied to this analysis.
            PermissionFailure: `POLICY_REJECTED` if the operation is not registered.
        """
        envelope = self._facade.execute(REVIEW_OPERATION, scope, payload, _NO_OPTIONS)
        return ServedReview(envelope=envelope, document=_document(envelope))

    def reviewed(
        self, scope: Scope, gap_id: GapId, version: int | None = None
    ) -> GapReviewReadResult:
        """Read one stored gap analysis version inside the caller's scope.

        Args:
            scope: Authenticated owner and journey; every statement filters on it.
            gap_id: Analysis to read.
            version: Exact record version to read, or `None` for the current one.

        Returns:
            The stored analysis with its record version, whether it is still the current one and
            the reviewed profile a further correction must name, when one exists.

        Raises:
            NotFoundFailure: If the journey or the analysis version is not visible in this scope.
                A foreign identifier and an unknown one answer identically.
            InvalidDocumentFailure: If the stored row is not a version-2 gap analysis.
        """
        self._require_journey(scope)
        stored = self._store.read(scope, gap_id, version)
        analysis = _gap_analysis(stored)
        # A read for the current version already answered the question; an explicit version needs
        # one comparison read, which is the same scope-filtered statement either way.
        current = stored.version if version is None else self._store.read(scope, gap_id).version
        return GapReviewReadResult(
            gap_id=analysis.id,
            version=stored.version,
            is_current=stored.version == current,
            profile=_reviewed_profile_ref(self._store, scope, analysis.id),
            analysis=analysis,
        )

    def _handle_review(self, request: OperationRequest) -> GapReviewResult:
        """Handler of `review_analysis`: prove scope, then commit the learner's intent.

        Args:
            request: Validated invocation; `payload` is the caller's `GapReviewPayload`.

        Returns:
            The committed review document, or the stored receipt of an earlier attempt.

        Raises:
            NotFoundFailure: If the journey is not visible in this scope.
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`, with nothing written.
            ValidationFailure: `INVALID_DOCUMENT` when the request does not state one applicable
                intent or cannot be applied to this analysis.
            InvalidDocumentFailure: If a stored row is not the record its type promises.
        """
        payload = _payload(request)
        self._require_journey(request.scope)
        review_request = _review_request(payload.request)
        started_at = self._clock()
        try:
            outcome = analysis_review.review_analysis(
                request.scope,
                review_request,
                store=self._store,
                committer=self._committer,
                idempotency_key=payload.idempotency_key,
                run_id=request.run_id,
                started_at=started_at,
                finished_at=self._clock(),
                operation=REVIEW_OPERATION,
            )
        except ContractValidationError as error:
            # The review's own validator refuses a document it cannot derive; its message names the
            # rule and identifiers only, so it is safe to carry into the shared failure envelope.
            raise _translated_failure(error) from error
        return _result_document(outcome)

    def _require_journey(self, scope: Scope) -> None:
        """Prove a journey-bound scope before the review reads a record.

        Args:
            scope: Authenticated owner and optional journey. An owner-scoped call has no journey to
                prove and is left to the store's own scope columns.

        Raises:
            NotFoundFailure: If the scope names a journey the caller cannot see.
            InvalidDocumentFailure: If a stored projection row cannot be typed.
        """
        if scope.journey_id is None:
            return
        self._store.read_journey(scope, scope.journey_id)


def build_review_service(
    *,
    store: RecordStore,
    committer: AnalysisReviewCommitter,
    new_run_id: Callable[[], RunId],
    clock: Callable[[], datetime],
) -> GapReviewService:
    """Build the review service over the application's store and commit boundary.

    Args:
        store: Scope-filtered record store.
        committer: Commit boundary the reviewed versions are written through.
        new_run_id: Source of facade run identifiers.
        clock: Source of every instant the review records.

    Returns:
        The composed service. It opens no connection, contacts no host and calls no model: a review
        makes no model call at all, and constructing the service opens nothing.
    """
    return GapReviewService(store=store, committer=committer, new_run_id=new_run_id, clock=clock)


def _payload(request: OperationRequest) -> GapReviewPayload:
    """Narrow one validated invocation to the payload model its operation registered.

    Args:
        request: Validated invocation handed to the handler.

    Returns:
        The payload, typed as this operation's own model.

    Raises:
        ValueError: If the request's payload is not a `GapReviewPayload`, which would mean the
            registry and the handler disagree.
    """
    payload = request.payload
    if not isinstance(payload, GapReviewPayload):
        raise ValueError(
            f"operation {request.operation!r} received a payload that is not GapReviewPayload"
        )
    return payload


def _review_request(request: GapReviewRequest) -> ReviewRequest:
    """Build the engine's review value from one validated transport request.

    Args:
        request: The learner's review, already validated by its own strict model.

    Returns:
        The engine value the runtime applies, with the request's own fields and nothing derived.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the intent and the correction fields disagree.
            The engine's `ReviewRequest` states that rule, and a caller that breaks it is refused
            here rather than reaching the store or the commit path.
    """
    try:
        return ReviewRequest(
            gap_id=request.gap_id,
            expected_version=request.expected_version,
            profile_id=request.profile_id,
            expected_profile_version=request.expected_profile_version,
            intent=request.intent,
            note=request.note,
            corrected_at=request.corrected_at,
            classification=request.classification,
            claim_refs=tuple(request.claim_refs),
        )
    except ValueError as error:
        # A naive timestamp and a non-positive version are refused by the model above, so the only
        # rule left for `ReviewRequest` to break is the one intent shape this sentence names.
        raise ValidationFailure(ErrorCode.INVALID_DOCUMENT, REJECTED_REVIEW_MESSAGE) from error


def _translated_failure(error: ContractValidationError) -> RolewardError:
    """Return the typed failure one contract refusal maps to.

    Args:
        error: The review validator's refusal; its message is documented as safe to show, naming the
            rule and identifiers rather than any learner or stored text.

    Returns:
        The validation failure its code belongs to. The review validator states `INVALID_DOCUMENT`
        for every refusal it makes, and the code is carried through unchanged rather than restated
        so a code added there later still reaches the transport through the one status table.
    """
    return ValidationFailure(error.code, str(error))


def _gap_analysis(record: StoredRecord[StrictModel]) -> GapAnalysis:
    """Narrow one decoded record to the version-2 gap analysis a review re-versions.

    Args:
        record: Stored record the identifier and version resolved to inside the caller's scope.

    Returns:
        The gap analysis, unchanged.

    Raises:
        InvalidDocumentFailure: If the payload is a version-1 `GapRecord`, another record type's
            model, or an analysis whose declared identifier is not the record it was stored under.
            A version-1 record has no basis, analysed skill or mapping, so it is re-analysed rather
            than reviewed.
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


def _profile_version(record: StoredRecord[StrictModel]) -> CandidateProfileVersion:
    """Narrow one decoded record to the candidate profile version a correction was recorded on.

    Args:
        record: Stored record the identifier and version resolved to inside the caller's scope.

    Returns:
        The profile version, unchanged.

    Raises:
        InvalidDocumentFailure: If the stored row is another record type's model, which would mean
            the record type and the document disagree.
    """
    payload = record.payload
    if not isinstance(payload, CandidateProfileVersion):
        raise InvalidDocumentFailure(
            "the profile record is not a candidate profile version",
            record_id=record.record_id,
            field="payload",
        )
    return payload


def _reviewed_profile_ref(
    store: RecordStore, scope: Scope, gap_id: GapId
) -> ProfileRefDocument | None:
    """Return the reviewed profile that carries this analysis's newest committed correction.

    A review records the learner's decision as a correction of a profile version and names the
    reviewed analysis in the correction's target, so that correction is the only link between an
    analysis and the profile a further correction extends. The current versions are read inside the
    caller's scope, so a correction held by another owner or journey is unreachable; an analysis no
    review has decided yet answers `None`, which states that no profile ref exists rather than
    inventing one.

    Args:
        store: Scope-filtered record store.
        scope: Authenticated owner and journey; every statement filters on it.
        gap_id: Analysis a correction must name to be the one reported.

    Returns:
        The profile identifier and its current record version, or `None` when no current profile
        version carries a correction for this analysis.

    Raises:
        InvalidDocumentFailure: If a stored profile row is not a candidate profile version.
    """
    # One scoped statement lists the current version of every profile the caller holds, which is
    # also the version a correction has to extend: a superseded version is history, not the base.
    candidates: list[tuple[datetime, ProfileId, int]] = []
    for record in store.list(scope, RecordType.PROFILE):
        profile = _profile_version(record)
        corrected = [
            correction.corrected_at
            for correction in profile.corrections
            if correction.target_id == gap_id
        ]
        if not corrected:
            continue
        candidates.append((max(corrected), profile.id, record.version))
    if not candidates:
        return None
    # Two profiles corrected the same analysis is a data defect rather than a normal state; the
    # newest correction wins and the identifier breaks the tie, so the answer is deterministic.
    newest = max(candidates, key=lambda item: (item[0], item[1]))
    return ProfileRefDocument(profile_id=newest[1], profile_version=newest[2])


def _document(envelope: OperationResult) -> GapReviewResult:
    """Re-validate one envelope's result document into the operation's typed result model.

    Args:
        envelope: Result of a completed operation.

    Returns:
        The result document as `GapReviewResult`.

    Raises:
        ValueError: If the envelope carries no result. The facade always sets one for a completed
            operation, so this is a composition defect.
    """
    if envelope.result is None:
        raise ValueError(f"operation {envelope.operation!r} returned no result document")
    return GapReviewResult.model_validate(envelope.result)


def _result_document(outcome: AnalysisReviewResult) -> GapReviewResult:
    """Map one engine review outcome onto the document the transport returns.

    Args:
        outcome: The committed (or replayed) review the runtime returned.

    Returns:
        The response document, with every value taken from committed state and no field re-derived
        here.
    """
    return GapReviewResult(
        policy_version=outcome.policy_version,
        run_id=outcome.run_id,
        intent=outcome.intent,
        analysis=outcome.analysis,
        analysis_version=outcome.analysis_version,
        profile=outcome.profile,
        profile_version=outcome.profile_version,
        correction=outcome.correction,
        changed_input_refs=tuple(_changed_ref(ref) for ref in outcome.changed_input_refs),
        replayed=outcome.replayed,
    )


def _changed_ref(ref: ChangedInputRef) -> ChangedInputRefDocument:
    """Map one changed input reference onto its wire document.

    Args:
        ref: Reference the commit returned, naming a record and the version it assigned.

    Returns:
        The response document for that reference.
    """
    return ChangedInputRefDocument(
        record_id=ref.record_id, record_type=ref.record_type, version=ref.version
    )
