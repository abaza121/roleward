"""Analysis admission: one reserved operation run and one queue membership per replay intent.

The async analysis operations (plan §3 "Persistence", INF-A02) need one boundary that decides what a
start request means before anything is executed: it resolves the saved advert — and, for a review,
the saved candidate as well — inside the authorised journey, pins the exact immutable input
versions, reserves one `operation_runs` row and appends one `analysis_work_items` row in one short
transaction. This module is that boundary: it resolves, pins, reserves and queues a start, reads one
admitted operation back, and continues a failed or interrupted attempt through one explicit retry.
It mounts no route, claims no lease and calls no provider: INF-A03 mounts it and INF-A04 executes
what it queues.

Replay before resolution
------------------------
The idempotency key wins over a fresh version lookup. `start` looks the key up first, scoped to the
owner, the journey and the operation name (`analysis_operation:` plus the kind), and a stored key
returns the run and queue membership that key reserved — even when the reviewed catalog or the
source has moved on since. Nothing about the current state of the inputs can change that answer,
because the replay path reads no record at all.

The key is bound to a normalised intent document, not to a timestamp: the digest covers the
authorised scope, the kind and the exact input identifiers, and it excludes the key, the clock and
every provider fact. A key reused for a different intent is the commit path's typed
`IDEMPOTENCY_CONFLICT` and writes nothing, because the request hash stored with the reservation is
compared with the intent document this call would have reserved.

Answered inputs only
--------------------
`kind=job` reads exactly one `source_id`, `kind=review` reads `job_source_id` and
`candidate_source_id`, and each input is read through the same scope-filtered captured-source path
the synchronous analysis operations use (`roleward.api.analysis`), so a foreign, unknown, deleted or
wrong-kind identifier is refused before any queue row exists — with the existing argument-less
not-found or the typed invalid-document failure. The admission therefore holds no resolution rule of
its own that could drift from the one an analysis run applies.

What is pinned, and what is not
-------------------------------
For each input the run records `(source_id, version, content_hash)` in its `input_versions`
document, beside the intent digest; the queue row carries the same typed identities only, so the
registry can be read, logged and returned without a redaction pass. No source text, prompt, model
output or provider payload is written anywhere on this path, and the run row states no model.

Single-flight, not a second idempotency rule
--------------------------------------------
A start with a *different* key may join compatible work that is already in flight: `start` computes
the minimal compatibility digest — scope, kind and the exact input identities with their versions
and hashes — and asks the registry for a `queued` or `running` row that carries it. The join is
decided inside the write transaction that writes the second key row, so a candidate that turned
terminal in between is skipped rather than joined, and the run's own recorded pins must match, so a
row whose digest no longer describes its run is never joined. The full version/policy digest is
INF-D03's; this digest only has to be exact enough to be safe and small enough to be stable.

No clock, no provider
---------------------
`start` takes `now` and derives every stored instant from it; the adapter reads no wall clock and
holds no clock, gateway, search or acquisition collaborator at all. Everything it touches is one
SQLite file through the existing scope-filtered store, commit path and work registry.

Two reads, and nothing else
---------------------------
The doors this boundary opens after the start are `read` and `latest`: one admitted operation by its
reserved run identifier, and the newest admitted operation of one kind for a journey. Both answer
from the queue row and the pins its run recorded, so a client can reattach after a reload without
holding a handle from an earlier page. Neither publishes a transport document: the summary, the
steps and the result link of the HTTP response are INF-A03's, and these reads hand it the closed
internal values it renders. Neither read starts, claims, renews or executes anything.

The explicit retry, and why it is not automatic
----------------------------------------------
`retry` continues one `failed` or `interrupted` job operation, and it is the only path that ever
creates a second attempt: no read, poll or recovery tick calls it. Three rules make it safe to press
twice. The replay key is scoped to the owner, the journey and the retry operation, so the same key
answers the attempt it already admitted; a different key joins an *active* retry of the same prior
operation, so duplicate presses create one attempt; and before either, a complete and still
compatible result over the prior pins is adopted as the answer, so a retry never pays for work that
was already committed.

The prior pins are re-proved at their exact recorded versions and never re-resolved from the
catalog: a deleted snapshot is the scoped not-found, a snapshot that moved or was withdrawn is the
typed conflict, and nothing is queued in either case. A catalog that changed since the first attempt
is deliberately *not* a reason to re-pin — the retry continues the work the learner already
reserved, which is what makes its answer comparable with the attempt it replaces.

A review parent is continued like a job attempt, and its children are not re-paid for
The retry's rules are the same for both families: only a `failed` or `interrupted` row is
continued, the key decides whether this call does anything, and a compatible committed result is
adopted instead of bought. What differs is where the adopted work lives. A job retry adopts one
committed job result; a review retry queues a new parent over the same pins and lets the review
executor's own recovery adopt whichever of its children already committed, so the second attempt
pays only for the stages that did not. A review in any other state keeps the refusal INF-A05
published for it, so the refused shape its clients decode is unchanged.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, Field, StringConstraints, TypeAdapter
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.analysis_runs import AnalysisRunStage, SqliteAnalysisRuns
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    RETRYABLE_WORK_STATES,
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    WorkItemKind,
    WorkItemPhase,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.commit import (
    AnalysisInputPin,
    AnalysisWorkItemWrite,
    ChangeSet,
    IdempotencyConflictFailure,
    OperationRun,
    SqliteCommitter,
    StoredAdmission,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.analysis import (
    CANDIDATE_TEXT_KIND,
    GAP_SOURCE_KIND_MESSAGE,
    JOB_TEXT_KIND,
    InputVersionDocument,
    read_captured_source,
)
from roleward.api.intake import IdempotencyKey
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import UUID7_PATTERN, RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import SourceAccessState
from roleward.engine.ports.store import InvalidDocumentFailure, RecordStore, payload_content_hash
from roleward.engine.runtime.analysis_reuse import (
    CompatibilityPins,
    ExistingWork,
    ExistingWorkStatus,
    SourcePin,
    assess_reuse,
)
from roleward.engine.runtime.errors import (
    ConflictFailure,
    NotFoundFailure,
    ValidationFailure,
)

#: The two analysis families an admission may start.
type AnalysisOperationKind = Literal["job", "review"]

#: Prefix of the operation name an admission records, so a key is scoped to the kind it started.
#:
#: The operation name is stored on the run row and is part of the idempotency key's uniqueness, so
#: a `job` key and a `review` key can never replay each other's reservation.
ANALYSIS_OPERATION_PREFIX: Final[str] = "analysis_operation:"

#: Operation name an explicit retry reserves its run and replay key under.
#:
#: It is a scope of its own rather than the started kind, so a retry key and a start key can never
#: replay each other's reservation. The pinned execution path accepts it because the attempt reads
#: exactly the same kind of pinned job; only the way the run was admitted differs.
RETRY_OPERATION_NAME: Final[str] = f"{ANALYSIS_OPERATION_PREFIX}retry"

#: Safe text a retry of an operation whose state cannot be continued carries.
RETRY_INELIGIBLE_MESSAGE: Final[str] = (
    "An explicit retry continues one failed or interrupted analysis operation. A queued or running "
    "attempt is already in flight, a completed one needs no second attempt, and a needs-input "
    "operation waits for the caller's input rather than for another dispatch."
)

#: Safe text a retry of a review parent whose own attempt cannot be continued carries.
#:
#: A review is continued only from a failed or interrupted parent, and its committed children are
#: then adopted rather than paid for again. The refusal keeps the `kind` detail INF-A05 published
#: for a review, so the transport contract its clients decode does not change; the message names
#: the state rule the refusal really applies, because the executor that the earlier message waited
#: for now exists (INF-A06).
REVIEW_RETRY_MESSAGE: Final[str] = (
    "A review operation is continued only from a failed or interrupted attempt, and its committed "
    "child stages are then adopted instead of analysed again; a queued, running or finished review "
    "keeps the outcome it already reports."
)

#: Safe text a retry whose pinned snapshot moved on carries.
RETRY_SOURCE_MOVED_MESSAGE: Final[str] = (
    "A saved input this operation pinned no longer holds the exact version and content the attempt "
    "reserved; a retry continues the reserved version or creates no work at all."
)

#: Safe text a retry whose pinned snapshot was withdrawn carries.
RETRY_SOURCE_WITHDRAWN_MESSAGE: Final[str] = (
    "A saved input this operation pinned is no longer available to its owner, so the reserved "
    "version cannot be analysed again unless the learner restores it."
)

#: Digest a job admission records for the requirement scope it pins.
#:
#: A job analysis derives the requirements, so it reads no requirement scope of its own; this
#: sentinel states that absence rather than inventing a digest. INF-D03 owns the full version and
#: policy signature, and the value is identical on both sides of one retry's comparison, so it can
#: neither admit nor refuse a candidate.
NO_REQUIREMENT_SCOPE_DIGEST: Final[str] = "0" * 64

#: Model profile a job admission records when the composition pins none.
#:
#: It says "not pinned yet" rather than naming a deployment: the run records the model it really
#: used when it commits, and INF-D03 will pin the profile the request applies.
UNPINNED_MODEL_PROFILE: Final[str] = "unpinned"

#: Safe text every malformed admission request carries. It names the field, never the value.
INVALID_ADMISSION_MESSAGE: Final[str] = (
    "An analysis admission states one kind and exactly the saved inputs that kind reads: one saved "
    "advert for a job analysis, or one saved advert and one saved candidate for a review analysis, "
    "each named by a non-empty identifier inside the authorised journey."
)

#: Safe text a stored replay key without its queue membership carries.
MISSING_QUEUE_MESSAGE: Final[str] = (
    "The stored replay key names an operation run that has no queued work item in this scope; the "
    "idempotency row, the reserved run and the queue membership are written by one transaction."
)

#: Safe text an owner-scoped admission carries: the registry holds no owner-scoped work item.
JOURNEY_REQUIRED_MESSAGE: Final[str] = (
    "An analysis admission is journey-scoped: the queue records which journey the work belongs to, "
    "so the authorised scope must name one."
)

#: Pattern of the `work:<uuid7>` identifier the queue assigns to one admitted work item.
WORK_ITEM_ID_PATTERN: Final[str] = rf"^work:{UUID7_PATTERN}$"

#: The validated replay-key shape intake already fixes, so a key is refused before any write.
_IDEMPOTENCY_KEY: Final[TypeAdapter[str]] = TypeAdapter(IdempotencyKey)

#: The validated snapshot-identifier shape, so a malformed identifier is a typed refusal.
_SOURCE_ID: Final[TypeAdapter[str]] = TypeAdapter(SourceId)


@dataclass(frozen=True, slots=True)
class AdmissionRequest:
    """What one start request asks to analyse, as the transport will state it.

    The value carries identifiers only: the scope is a separate argument and is never read from
    here, so a caller cannot name whose advert to analyse. A field that the request's kind does not
    read must be absent (`None`), which is what keeps "an advert analysis" and "a review analysis"
    from being expressible as one ambiguous request.

    Attributes:
        kind: Operation family to admit: `job` reads one advert, `review` an advert and a candidate.
        source_id: Saved advert of a `job` admission, otherwise `None`.
        job_source_id: Saved advert of a `review` admission, otherwise `None`.
        candidate_source_id: Saved candidate of a `review` admission, otherwise `None`.
    """

    kind: AnalysisOperationKind
    source_id: str | None
    job_source_id: str | None
    candidate_source_id: str | None


class AnalysisOperationSummary(StrictModel):
    """The adapter's closed view of one admitted operation, by identifiers only.

    INF-A03 publishes the transport document with its steps and result links; this is the internal
    value admission returns and the queue row it was written from, so no field here can hold source,
    prompt or provider text.

    Attributes:
        run_id: Reserved `run:<uuid7>` identifier of the operation run.
        work_item_id: `work:<uuid7>` identifier of the queue membership.
        kind: Operation family the run belongs to.
        state: Closed queue state of the work item.
        revision: Optimistic revision of the queue row; `1` for a freshly admitted item.
        phase: Execution marker the row publishes, or `None` before it publishes one.
        inputs: Exact saved inputs the run pinned, as identifier-and-version pairs.
        compatibility_digest: Minimal digest of the pins this work applies, or `None` when the row
            records none.
        error_code: Closed failure code the queue row records, or `None` while it records none. It
            is the registry's own vocabulary, so a read can publish the reason for a failure
            without a message, a provider detail or a prompt.
        created_at: Admitted instant, derived from the caller's `now`.
        updated_at: Last-change instant of the queue row, derived from the caller's `now`.
    """

    run_id: RunId
    work_item_id: Annotated[str, StringConstraints(pattern=WORK_ITEM_ID_PATTERN)]
    kind: AnalysisOperationKind
    state: WorkItemState
    revision: Annotated[int, Field(ge=1)]
    phase: WorkItemPhase | None = None
    inputs: tuple[InputVersionDocument, ...] = ()
    compatibility_digest: Annotated[str, StringConstraints(min_length=1)] | None = None
    error_code: ErrorCode | None = None
    created_at: AwareDatetime
    updated_at: AwareDatetime


@dataclass(frozen=True, slots=True)
class AdmittedOperation:
    """The handle one admission answers with: the reserved run and its queue membership.

    Attributes:
        run_id: Reserved operation run the queued work commits through.
        work_item_id: Queue row that carries the work's state, revision and progress.
        summary: Closed identifier-only view of the admitted operation.
        replayed: True when this call returned a run that already existed — the same key seen
            again, compatible work already in flight, or a compatible committed result a retry
            adopted — instead of reserving a new one. The written idempotency-key row, if any, is
            what distinguishes the cases for a caller that needs to know.
    """

    run_id: RunId
    work_item_id: str
    summary: AnalysisOperationSummary
    replayed: bool


@dataclass(frozen=True, slots=True)
class StoredOperation:
    """One admitted operation read back from the registry, with the stages it published.

    Attributes:
        summary: Closed identifier-only view of the operation, rebuilt from its queue row and the
            pins its run recorded. It therefore always reports the row's current state, revision,
            phase and closed error code rather than what the start answered with.
        stages: Child stage rows the operation published, in stage order and only for the stages
            that exist. A job operation has none until a worker publishes the child that runs it,
            and a review names `job`, `candidate` and `gaps` as each child is created.
    """

    summary: AnalysisOperationSummary
    stages: tuple[AnalysisWorkItem, ...]


class AnalysisOperationAdmission:
    """The admission boundary over one SQLite file: resolve, pin, reserve, queue.

    One instance wraps one engine and owns no per-call state, so it is safe to build per request and
    to share. The collaborators it composes are the ones the rest of the application already uses:
    the scope-filtered record store, the one commit path, the work registry and the durable run
    store a retry reads a candidate's committed result from. It holds no clock, no model gateway and
    no acquisition port, which is what makes "an admission never calls a provider" a structural fact
    rather than a promise.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        records: RecordStore | None = None,
        committer: SqliteCommitter | None = None,
        work_items: AnalysisWorkItemStore | None = None,
        runs: SqliteAnalysisRuns | None = None,
        new_run_id: Callable[[], RunId] | None = None,
        new_work_item_id: Callable[[], str] | None = None,
    ) -> None:
        """Bind admission to one engine and its four persistence collaborator interfaces.

        Args:
            engine: Engine returned by `create_sqlite_engine`; the pool supplies every connection.
            records: Scope-filtered record store the saved inputs are resolved through, or `None` to
                build the SQLite one over `engine`.
            committer: The one commit path, or `None` to build it over `engine`.
            work_items: The work registry, or `None` to build it over `engine`.
            runs: Durable run store the retry reads a candidate's committed result from, or `None`
                to build it over `engine`.
            new_run_id: Source of reserved run identifiers, or `None` to mint `run:<uuid7>`.
            new_work_item_id: Source of queue identifiers, or `None` to mint `work:<uuid7>`.
        """
        self._records = SqliteRecordStore(engine) if records is None else records
        self._committer = SqliteCommitter(engine) if committer is None else committer
        self._work_items = AnalysisWorkItemStore(engine) if work_items is None else work_items
        self._runs = SqliteAnalysisRuns(engine) if runs is None else runs
        self._new_run_id = new_run_id if new_run_id is not None else _mint_run_id
        self._new_work_item_id = (
            new_work_item_id if new_work_item_id is not None else _mint_work_item_id
        )

    def start(
        self,
        scope: Scope,
        request: AdmissionRequest,
        idempotency_key: str,
        *,
        now: datetime,
    ) -> AdmittedOperation:
        """Reserve one operation run and one queue membership for one replay intent.

        Args:
            scope: Authenticated owner and journey. Every read and every row is filtered on it.
            request: Kind and saved input identifiers the caller asked to analyse.
            idempotency_key: Caller-supplied replay key, unique per owner, operation and key.
            now: Admission instant supplied by the caller's clock; every stored value derives
                from it.

        Returns:
            The handle of the reserved run and its queue row, or the identical handle of the run
            this key already reserved, or of compatible work already in flight.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` when the request names the wrong inputs for its
                kind, an identifier or the replay key is malformed, or the scope names no journey.
            NotFoundFailure: If the scope names a journey this owner does not have, or an input is
                deleted, unknown or belongs to another scope. Identical for all four cases (D-06).
            InvalidDocumentFailure: If a stored capture or snapshot is not the document this
                repository writes, or a stored reservation lost its pins or queue membership.
            IdempotencyConflictFailure: `IDEMPOTENCY_CONFLICT` when the key already reserved a
                different intent. Nothing is written.
            ValueError: If `now` is naive. A caller defect, not a domain outcome.
        """
        if now.utcoffset() is None:
            raise ValueError("an analysis admission records a timezone-aware instant")
        key = _replay_key(idempotency_key)
        kind = _kind(request)
        journey_id = _journey_id(scope)
        operation = operation_name(kind)
        intent_hash = _intent_hash(scope, kind, request)
        stored = self._committer.stored_admission(scope, operation, key)
        if stored is not None:
            # The key decides, before any version is read: the caller gets the run and the queue row
            # the original call reserved, whatever has happened to the inputs since.
            return self._replayed(scope, stored, intent_hash=intent_hash, operation=operation)
        pins = self._resolve(scope, kind, request, journey_id)
        digest = compatibility_digest(scope, kind, pins)
        joined = self._join(
            scope, operation, kind, key, pins=pins, intent_hash=intent_hash, now=now
        )
        if joined is not None:
            return joined
        return self._reserve(
            scope,
            operation=operation,
            journey_id=journey_id,
            key=key,
            kind=kind,
            pins=pins,
            intent_hash=intent_hash,
            digest=digest,
            now=now,
        )

    def read(self, scope: Scope, run_id: str) -> StoredOperation:
        """Read one admitted operation back by the run identifier a start answered with.

        Args:
            scope: Authenticated owner and journey. The reads filter on it, so a foreign or unknown
                identifier is the identical not-found (D-06).
            run_id: Reserved `run:<uuid7>` identifier of the operation.

        Returns:
            The current summary of the operation and the stage rows it has published.

        Raises:
            NotFoundFailure: If no queue row of this scope names that run. An attempt that only
                ever ran synchronously has no queue row, so it is not addressable here.
            InvalidDocumentFailure: If the queue row or the pins its run recorded cannot be decoded.
        """
        item = self._work_items.for_run(scope, run_id)
        return self._stored(scope, item)

    def latest(self, scope: Scope, kind: str) -> StoredOperation | None:
        """Read the newest admitted operation of one kind, which is how a reload reattaches.

        Args:
            scope: Authenticated owner and journey; the queue read filters on both.
            kind: Operation family to narrow to, `job` or `review`.

        Returns:
            The newest operation of that family in this scope, or `None` when the journey holds
            none. The caller decides what an absent operation means to its client.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` with `field="kind"` when the family is outside
                the registry's closed pair, because a guessed family would answer with the wrong
                operation.
            InvalidDocumentFailure: If the queue row, its run identifier or the pins its run
                recorded cannot be decoded.
        """
        item = self._work_items.latest(scope, kind)
        if item is None:
            return None
        return self._stored(scope, item)

    def retry(
        self,
        scope: Scope,
        run_id: str,
        idempotency_key: str,
        *,
        now: datetime,
    ) -> AdmittedOperation:
        """Continue one failed or interrupted job operation, once per replay key.

        The prior operation decides everything: its kind, its exact pinned versions and its run. The
        key decides *whether* this call does anything, and a compatible committed result decides
        whether anything must be paid for at all.

        Args:
            scope: Authenticated owner and journey. The prior read, the pin reads and every written
                row are filtered on it.
            run_id: Reserved run identifier of the operation to continue.
            idempotency_key: Caller-supplied replay key, scoped to this owner, journey and the retry
                operation.
            now: Retry instant supplied by the caller's clock; every stored value derives from it.

        Returns:
            The handle of the attempt this key already admitted, of the active retry another key
            admitted for the same prior operation, or of a compatible committed result that was
            adopted instead of paid for; otherwise the handle of the newly queued attempt.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` when the prior operation is not continuable — it
                is queued, running, complete, partial or needs input — when it is a review parent,
                or when the replay key is malformed. Nothing is queued.
            NotFoundFailure: If the prior operation, its journey or a pinned snapshot is not visible
                in this scope. A foreign and an unknown identifier answer identically (D-06), and a
                deleted input lets the work item stay exactly as it was.
            ConflictFailure: `STALE_VERSION` (409) when a pinned snapshot moved past the recorded
                version or was withdrawn, because the retry never re-pins.
            IdempotencyConflictFailure: If the key already reserved a different retry intent.
            InvalidDocumentFailure: If a stored queue row, run or pin cannot be decoded.
            ValueError: If `now` is naive. A caller defect, not a domain outcome.
        """
        if now.utcoffset() is None:
            raise ValueError("an analysis admission records a timezone-aware instant")
        key = _replay_key(idempotency_key)
        journey_id = _journey_id(scope)
        intent_hash = _retry_intent_hash(scope, run_id)
        stored = self._committer.stored_admission(scope, RETRY_OPERATION_NAME, key)
        if stored is not None:
            # The key decides, before anything is read again: the caller gets the attempt this key
            # already admitted, whatever has happened to the prior operation or its inputs since.
            return self._replayed(
                scope, stored, intent_hash=intent_hash, operation=RETRY_OPERATION_NAME
            )
        prior = self._work_items.for_run(scope, run_id)
        kind = _continuable_kind(prior)
        pins = self._reprove_pins(scope, run_id)
        digest = compatibility_digest(scope, kind, pins)
        adopted = self._adopt(scope, journey_id=journey_id, kind=kind, pins=pins, digest=digest)
        if adopted is not None:
            return adopted
        joined = self._join_retry(
            scope, prior, kind, key, pins=pins, digest=digest, intent_hash=intent_hash, now=now
        )
        if joined is not None:
            return joined
        return self._append_retry(
            scope,
            prior,
            journey_id=journey_id,
            key=key,
            kind=kind,
            pins=pins,
            digest=digest,
            intent_hash=intent_hash,
            now=now,
        )

    def _reprove_pins(self, scope: Scope, run_id: str) -> tuple[AnalysisInputPin, ...]:
        """Re-read the prior operation's pins at their exact recorded versions.

        A retry continues the work the first attempt reserved, so nothing is resolved from the
        current catalog: each pinned snapshot is read through the same scope-filtered
        captured-source path admission used, and its version and content hash must still be the
        recorded ones. A withdrawn snapshot is refused here rather than silently skipped, because
        an analysis over material the owner may no longer use is not one this path may queue.

        Args:
            scope: Authenticated owner and journey; every read filters on it.
            run_id: Reserved run whose admission pins are re-proved.

        Returns:
            The prior pins, in the order the first admission recorded them.

        Raises:
            NotFoundFailure: If the run or a pinned snapshot is not visible in this scope; a deleted
                snapshot is indistinguishable from an unknown one (D-06).
            ConflictFailure: `STALE_VERSION` when a snapshot's version or content hash moved, or its
                access state is no longer available.
            InvalidDocumentFailure: If the run recorded no pins, or a stored capture cannot be
                trusted.
        """
        pins = self._committer.admission_of_run(scope, run_id).inputs
        if not pins:
            raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field="inputs")
        for pin in pins:
            record, _text = read_captured_source(self._records, scope, pin.source_id)
            snapshot = record.snapshot
            if snapshot.version != pin.version:
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION,
                    RETRY_SOURCE_MOVED_MESSAGE,
                    details={
                        "field": "source_id",
                        "expected_version": pin.version,
                        "actual_version": snapshot.version,
                    },
                )
            if snapshot.content_hash != pin.content_hash:
                # The version is the pinned one but its bytes are not: the pin cannot be reproved,
                # and re-reading the stored text would analyse what the attempt never reserved.
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION,
                    RETRY_SOURCE_MOVED_MESSAGE,
                    details={"field": "source_id"},
                )
            if snapshot.access_state is not SourceAccessState.AVAILABLE:
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION,
                    RETRY_SOURCE_WITHDRAWN_MESSAGE,
                    details={"field": "source_id"},
                )
        return pins

    def _adopt(
        self,
        scope: Scope,
        *,
        journey_id: str,
        kind: AnalysisOperationKind,
        pins: tuple[AnalysisInputPin, ...],
        digest: str,
    ) -> AdmittedOperation | None:
        """Return a compatible committed result over the same pins, or `None` to pay for a call.

        This is the reuse decision the engine already publishes (`assess_reuse`) applied to the
        retry's own pins: a candidate must be this owner's and journey's, undeleted, untouched by a
        withdrawn source, hash to the same signature, be complete and have committed its result. A
        refusal only states a reason here; the caller appends a new attempt instead.

        Args:
            scope: Authenticated owner and journey; every read filters on it.
            journey_id: Journey the retry is scoped to, already proved to be this owner's.
            kind: Operation family the retry continues, which narrows the candidate read.
            pins: The prior operation's re-proved pins, which the candidate must share exactly.
            digest: Minimal compatibility digest the same pins produce, so the candidate read is
                narrowed in the statement rather than in a loop over every finished row.

        Returns:
            The adopted run's handle with `replayed=True` when a compatible committed result exists,
            otherwise `None`. Nothing is written on either path: an adopted attempt is not a new
            run, a new queue row or a new reservation.
        """
        for candidate in self._work_items.result_ready_with_digest(scope, kind, digest):
            run_id = candidate.run_id
            if run_id is None:
                continue
            try:
                admission = self._committer.admission_of_run(scope, run_id)
                run = self._runs.stored_run(scope, run_id)
            except NotFoundFailure, InvalidDocumentFailure:
                # A run this scope cannot see, or one that recorded no admission facts, is not a
                # candidate: adopting it would answer with pins nobody reserved for this retry.
                continue
            if admission.inputs != pins:
                continue
            decision = assess_reuse(
                _retry_signature(scope, journey_id, kind, pins),
                ExistingWork(
                    run_id=run_id,
                    pins=_retry_signature(scope, journey_id, kind, admission.inputs),
                    status=_reuse_status(candidate.state),
                    result_committed=run.checkpoint_at(AnalysisRunStage.RESULT_READY) is not None,
                ),
            )
            if not decision.eligible:
                continue
            return _admitted(candidate, pins, replayed=True)
        return None

    def _join_retry(
        self,
        scope: Scope,
        prior: AnalysisWorkItem,
        kind: AnalysisOperationKind,
        key: str,
        *,
        pins: tuple[AnalysisInputPin, ...],
        digest: str,
        intent_hash: str,
        now: datetime,
    ) -> AdmittedOperation | None:
        """Join the retry another key already admitted for this prior operation, if there is one.

        Two presses of one retry button carry two keys. Without this step each would queue its own
        attempt and the learner would pay twice; with it the second key is aliased to the first
        attempt's run, inside the write lock that also re-reads the run's pins and state.

        Args:
            scope: Authenticated owner and journey.
            prior: The operation being continued, whose identifier the joined row must name.
            kind: Operation family the retry continues.
            key: This call's replay key, which the alias row is written for.
            pins: The prior operation's re-proved pins.
            digest: Minimal compatibility digest those pins produce, which the active attempt must
                carry for it to be the retry of this operation.
            intent_hash: Intent digest this call would reserve.
            now: Instant the alias row records.

        Returns:
            The joined handle when an active retry of this prior operation records exactly these
            pins and this intent, otherwise `None`.

        Raises:
            IdempotencyConflictFailure: If this key was concurrently used for another intent.
            InvalidDocumentFailure: If a candidate run or its pins cannot be decoded.
        """
        for candidate in self._work_items.active_with_digest(scope, kind, digest):
            run_id = candidate.run_id
            if run_id is None or candidate.retry_of_work_item_id != prior.work_item_id:
                continue
            try:
                admission = self._committer.admission_of_run(scope, run_id)
            except NotFoundFailure, InvalidDocumentFailure:
                continue
            if admission.inputs != pins or admission.intent_hash != intent_hash:
                continue
            if not self._committer.alias_admission(
                scope, RETRY_OPERATION_NAME, key, run_id, now=now, expected=admission
            ):
                # The attempt turned terminal between the read and the write lock; a finished retry
                # is not joined, so this call reserves its own attempt below.
                continue
            return _admitted(self._item_for_run(scope, run_id), admission.inputs, replayed=True)
        return None

    def _append_retry(
        self,
        scope: Scope,
        prior: AnalysisWorkItem,
        *,
        journey_id: str,
        key: str,
        kind: AnalysisOperationKind,
        pins: tuple[AnalysisInputPin, ...],
        digest: str,
        intent_hash: str,
        now: datetime,
    ) -> AdmittedOperation:
        """Queue one new attempt that continues the prior operation over the same pins.

        Args:
            scope: Authenticated owner and journey.
            prior: The operation this attempt continues; its identifier is stored as the link.
            journey_id: Journey the queue row is scoped to.
            key: Replay key the reservation is recorded under.
            kind: Operation family the row states.
            pins: The prior operation's re-proved pins, written on the run's admission document.
            digest: Minimal compatibility digest those pins produce, carried by the new row so a
                later retry of the same work can find it.
            intent_hash: Intent digest the run records, so a later replay can compare intents.
            now: Retry instant; the run's and the row's timestamps both derive from it.

        Returns:
            The newly reserved handle, or the handle of the attempt a concurrent call reserved under
            the same key, which the commit path reports by replaying its receipt.

        Raises:
            IdempotencyConflictFailure: If the key already reserved a different intent.
            NotFoundFailure: If the scope names a foreign journey, or the minted run identifier is
                already held outside this scope.
            InvalidDocumentFailure: If a stored reservation cannot be decoded.
        """
        run_id = self._new_run_id()
        item = AnalysisWorkItem(
            work_item_id=self._new_work_item_id(),
            owner_id=scope.owner_id,
            journey_id=journey_id,
            kind=WorkItemKind(kind),
            stage=None,
            parent_work_item_id=None,
            # The link is what a later reader renders as "this attempt continues that one"; it is
            # the only durable record of the retry, because the prior row is left exactly as it was.
            retry_of_work_item_id=prior.work_item_id,
            run_id=run_id,
            state=WorkItemState.QUEUED,
            phase=WorkItemPhase.QUEUED,
            revision=1,
            attempt_generation=0,
            lease_token=None,
            lease_expires_at=None,
            dispatch_started_at=None,
            reservation_id=None,
            reserved_cost_micros=None,
            compatibility_digest=digest,
            error_code=None,
            created_at=now,
            updated_at=now,
        )
        change_set = ChangeSet(
            run=OperationRun(
                run_id=run_id,
                operation=RETRY_OPERATION_NAME,
                started_at=now,
                finished_at=now,
            ),
            # A retry reserves work; it produces no result until a worker executes the new attempt.
            run_status=OperationStatus.NEEDS_INPUT,
            analysis_work_item=AnalysisWorkItemWrite(
                item=item,
                inputs=pins,
                intent_hash=intent_hash,
            ),
        )
        receipt = self._committer.commit(
            scope,
            change_set,
            {pin.source_id: pin.version for pin in pins},
            key,
        )
        if receipt.run_id == run_id:
            return _admitted(item, pins, replayed=False)
        # A concurrent call reserved this key first. The commit path replayed its receipt and wrote
        # nothing, so the intent has to match for the same handle to be the honest answer.
        admission = self._committer.admission_of_run(scope, receipt.run_id)
        if admission.intent_hash != intent_hash:
            raise IdempotencyConflictFailure(operation=RETRY_OPERATION_NAME)
        return _admitted(self._item_for_run(scope, receipt.run_id), admission.inputs, replayed=True)

    def _stored(self, scope: Scope, item: AnalysisWorkItem) -> StoredOperation:
        """Render one stored queue row and its run's pins as the closed value a route publishes.

        Args:
            scope: Authenticated owner and journey; the pin and stage reads filter on it.
            item: Queue row that carries the work.

        Returns:
            The current summary paired with the child stage rows this operation published.

        Raises:
            NotFoundFailure: If the row names a run whose pins are not visible in this scope.
            InvalidDocumentFailure: If the row records no run, or its run's pins cannot be decoded.
        """
        run_id = item.run_id
        if run_id is None:
            raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field="run_id")
        pins = self._committer.admission_of_run(scope, run_id).inputs
        stages = self._work_items.children(scope, item.work_item_id)
        return StoredOperation(summary=_summary(item, pins), stages=stages)

    def _replayed(
        self,
        scope: Scope,
        stored: StoredAdmission,
        *,
        intent_hash: str,
        operation: str,
    ) -> AdmittedOperation:
        """Return the run one replay key already reserved, refusing a changed intent.

        Args:
            scope: Authenticated owner and journey; the queue read is filtered on it.
            stored: The stored key's receipt and the pins and intent its run recorded.
            intent_hash: Intent digest this call would have reserved.
            operation: Registered operation name of this admission.

        Returns:
            The original handle, with `replayed=True`.

        Raises:
            IdempotencyConflictFailure: If the stored run was reserved for another intent. Nothing
                is written.
            InvalidDocumentFailure: If the reserved run has no queue membership in this scope.
        """
        if stored.admission.intent_hash != intent_hash:
            raise IdempotencyConflictFailure(operation=operation)
        item = self._item_for_run(scope, stored.receipt.run_id)
        return _admitted(item, stored.admission.inputs, replayed=True)

    def _join(
        self,
        scope: Scope,
        operation: str,
        kind: AnalysisOperationKind,
        key: str,
        *,
        pins: tuple[AnalysisInputPin, ...],
        intent_hash: str,
        now: datetime,
    ) -> AdmittedOperation | None:
        """Join compatible work already in flight, or report that nothing could be joined.

        Args:
            scope: Authenticated owner and journey.
            operation: Registered operation name of this admission.
            kind: Operation family the request states, which narrows the candidates.
            key: This call's replay key, which the alias row is written for.
            pins: Pins this call resolved.
            intent_hash: Intent digest this call would have reserved.
            now: Admission instant of the alias row.

        Returns:
            The joined handle when an active row's run records exactly these pins and this intent,
            otherwise `None`, in which case the caller reserves a new run. A row that turned
            terminal, or whose run records other pins, is skipped rather than joined.

        Raises:
            IdempotencyConflictFailure: If the key was used concurrently for another intent.
            InvalidDocumentFailure: If the alias row cannot be written from the joined run.
        """
        digest_hash = compatibility_digest(scope, kind, pins)
        for candidate in self._work_items.active_with_digest(scope, kind, digest_hash):
            if candidate.run_id is None:
                continue
            try:
                admission = self._committer.admission_of_run(scope, candidate.run_id)
            except NotFoundFailure, InvalidDocumentFailure:
                # A run this scope cannot see, or one that recorded no admission facts, is not
                # eligible: joining it would answer with pins nobody reserved for this intent.
                continue
            if admission.inputs != pins or admission.intent_hash != intent_hash:
                continue
            joined = self._committer.alias_admission(
                scope, operation, key, candidate.run_id, now=now, expected=admission
            )
            if not joined:
                # The row turned terminal between the read and the write lock; a terminal run is
                # never joined, so this call reserves its own run below.
                continue
            item = self._item_for_run(scope, candidate.run_id)
            return _admitted(item, admission.inputs, replayed=True)
        return None

    def _reserve(
        self,
        scope: Scope,
        *,
        operation: str,
        journey_id: str,
        key: str,
        kind: AnalysisOperationKind,
        pins: tuple[AnalysisInputPin, ...],
        intent_hash: str,
        digest: str,
        now: datetime,
    ) -> AdmittedOperation:
        """Reserve one run and one queued work item in the commit path's single transaction.

        Args:
            scope: Authenticated owner and journey.
            operation: Registered operation name of this admission.
            journey_id: Journey the queue row is scoped to.
            key: Replay key the reservation is recorded under.
            kind: Operation family the row states.
            pins: Pins this call resolved, written on the run's `input_versions` document.
            intent_hash: Intent digest the run records, so a later replay can compare intents.
            digest: Minimal compatibility digest the queue row carries.
            now: Admission instant; the run's timestamps and the row's both derive from it.

        Returns:
            The newly reserved handle, or the handle of the run a concurrent call reserved under the
            same key, which the commit path reports by replaying its receipt.

        Raises:
            IdempotencyConflictFailure: If the key already reserved a different intent.
            NotFoundFailure: If the scope names a foreign journey, or the minted run identifier is
                already held outside this scope.
            InvalidDocumentFailure: If a stored reservation cannot be decoded.
        """
        run_id = self._new_run_id()
        item = AnalysisWorkItem(
            work_item_id=self._new_work_item_id(),
            owner_id=scope.owner_id,
            journey_id=journey_id,
            kind=WorkItemKind(kind),
            stage=None,
            parent_work_item_id=None,
            retry_of_work_item_id=None,
            run_id=run_id,
            state=WorkItemState.QUEUED,
            phase=WorkItemPhase.QUEUED,
            revision=1,
            attempt_generation=0,
            lease_token=None,
            lease_expires_at=None,
            dispatch_started_at=None,
            reservation_id=None,
            reserved_cost_micros=None,
            compatibility_digest=digest,
            error_code=None,
            created_at=now,
            updated_at=now,
        )
        change_set = ChangeSet(
            run=OperationRun(
                run_id=run_id,
                operation=operation,
                started_at=now,
                finished_at=now,
            ),
            # The reserved run has produced no result yet: the queue row is what reports progress,
            # and the run becomes terminal when INF-A04 commits or fails it.
            run_status=OperationStatus.NEEDS_INPUT,
            analysis_work_item=AnalysisWorkItemWrite(
                item=item,
                inputs=pins,
                intent_hash=intent_hash,
            ),
        )
        receipt = self._committer.commit(
            scope,
            change_set,
            {pin.source_id: pin.version for pin in pins},
            key,
        )
        if receipt.run_id == run_id:
            return _admitted(item, pins, replayed=False)
        # A concurrent call reserved this key first. The commit path replayed its receipt and wrote
        # nothing, so the intent has to match for the same handle to be the honest answer.
        admission = self._committer.admission_of_run(scope, receipt.run_id)
        if admission.intent_hash != intent_hash:
            raise IdempotencyConflictFailure(operation=operation)
        stored_item = self._item_for_run(scope, receipt.run_id)
        return _admitted(stored_item, admission.inputs, replayed=True)

    def _resolve(
        self, scope: Scope, kind: AnalysisOperationKind, request: AdmissionRequest, journey_id: str
    ) -> tuple[AnalysisInputPin, ...]:
        """Resolve the saved inputs of one request inside the authorised scope.

        The journey is proved before the first input read, exactly as the synchronous operations do,
        so a foreign or unknown journey raises the one not-found rather than an input failure, and a
        start never queues work against a journey it has not proved.

        Args:
            scope: Authenticated owner and journey; the journey is proved before the first read.
            kind: Operation family that decides which inputs the request must name.
            request: Request whose identifiers are resolved.
            journey_id: Journey the work is queued against, already proved to be this owner's.

        Returns:
            One pin per input, in the order the request states them: the advert alone for a job
            admission, the advert and then the candidate for a review.

        Raises:
            ValidationFailure: If an input is not the documented kind for its role.
            NotFoundFailure: If the journey or an input is unknown, deleted or belongs to another
                scope.
            InvalidDocumentFailure: If a stored capture is not a captured source, or its recorded
                text hash no longer describes its text.
        """
        self._records.read_journey(scope, journey_id)
        if kind == "job":
            return (
                self._pin(
                    scope,
                    _source_id(request.source_id, field="source_id"),
                    JOB_TEXT_KIND,
                    "source_id",
                ),
            )
        return (
            self._pin(
                scope,
                _source_id(request.job_source_id, field="job_source_id"),
                JOB_TEXT_KIND,
                "job_source_id",
            ),
            self._pin(
                scope,
                _source_id(request.candidate_source_id, field="candidate_source_id"),
                CANDIDATE_TEXT_KIND,
                "candidate_source_id",
            ),
        )

    def _pin(self, scope: Scope, source_id: str, kind: str, field: str) -> AnalysisInputPin:
        """Read one saved input and pin its exact immutable identity.

        The read is the one `roleward.api.analysis.read_captured_source` performs for the
        synchronous operations, so admission inherits the same scope filter, the same not-found and
        the same
        text-hash re-verification. Only the kind rule is added here, because it is admission's own:
        a job start reads a job advert and a review start reads a job advert and a candidate.

        Args:
            scope: Authenticated owner and journey.
            source_id: Snapshot to read.
            kind: Source kind the role requires, for example `job_text`.
            field: Request field the refusal names.

        Returns:
            The pinned identity: snapshot identifier, version and text hash, with no content.

        Raises:
            NotFoundFailure: If the snapshot is not visible in this scope.
            ValidationFailure: `INVALID_DOCUMENT` when the snapshot is of another kind.
            InvalidDocumentFailure: If the stored capture or its text hash cannot be trusted.
        """
        record, _text = read_captured_source(self._records, scope, source_id)
        snapshot = record.snapshot
        if snapshot.kind != kind:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT,
                GAP_SOURCE_KIND_MESSAGE,
                details={"field": field},
            )
        return AnalysisInputPin(
            kind=snapshot.kind,
            source_id=snapshot.id,
            version=snapshot.version,
            content_hash=snapshot.content_hash,
        )

    def _item_for_run(self, scope: Scope, run_id: str) -> AnalysisWorkItem:
        """Read the queue row one reserved run was admitted for.

        Args:
            scope: Authenticated owner and journey; the read is filtered on it.
            run_id: Reserved run identifier.

        Returns:
            The queue row that carries the work.

        Raises:
            NotFoundFailure: If no row of this scope names that run.
            InvalidDocumentFailure: If a stored column cannot be decoded.
        """
        return self._work_items.for_run(scope, run_id)


def operation_name(kind: AnalysisOperationKind) -> str:
    """Return the operation name one admission records for a kind.

    Args:
        kind: Operation family the start request states.

    Returns:
        `analysis_operation:` plus the kind, which scopes the replay key to the kind it started.
    """
    return f"{ANALYSIS_OPERATION_PREFIX}{kind}"


def compatibility_digest(
    scope: Scope, kind: AnalysisOperationKind, pins: tuple[AnalysisInputPin, ...]
) -> str:
    """Compute the minimal compatibility digest of one admission intent.

    Two starts may share one run only when this digest matches, so it covers exactly the facts that
    make the work the same work: the authorised scope, the kind and each input's kind, identifier,
    exact version and content hash. It deliberately excludes the replay key, the clock, the budget
    policy, the prompt, the model and the catalog version — INF-D03 owns the full version and policy
    digest, and a digest computed here must stay small enough to be stable and honest.

    Args:
        scope: Authenticated owner and journey the work is scoped to.
        kind: Operation family of the work.
        pins: Pins one call resolved, in the request's order.

    Returns:
        Lowercase hexadecimal SHA-256 over the canonical bytes of the document described above.

    Raises:
        InvalidDocumentFailure: If a value cannot be encoded canonically; pins hold text and
            integers only, so this only fires on a caller's own malformed value.
    """
    return payload_content_hash(
        {
            "inputs": [
                {
                    "content_hash": pin.content_hash,
                    "kind": pin.kind,
                    "source_id": pin.source_id,
                    "version": pin.version,
                }
                for pin in pins
            ],
            "kind": kind,
            "scope": {"journey_id": scope.journey_id, "owner_id": scope.owner_id},
        }
    )


def compatibility_pins(
    scope: Scope,
    *,
    kind: AnalysisOperationKind,
    pins: tuple[AnalysisInputPin, ...],
    catalog_version: int = 0,
) -> CompatibilityPins:
    """Build the compatibility signature one set of admission pins produces.

    This is the one place the repository reconciles its two digests: the minimal signature
    `compatibility_digest` computes from the same pins decides whether two starts may *share* a run,
    while this full signature decides whether one request may *reuse* committed work (INF-D03). Both
    are built from the authorised scope, the kind and the exact pinned input versions, so neither
    can admit a different request's answer, and the remaining members are stated once here and used
    identically on both sides of a comparison.

    A retry compares the prior operation against a candidate under this signature, and a review's
    children are judged against it too, so a child committed under another source version, another
    content hash or another catalog version is refused rather than adopted.

    Args:
        scope: Authenticated owner and journey the work is scoped to; the journey must be bound.
        kind: Operation family the signature belongs to, so a job and a review of the same inputs
            can never answer for each other.
        pins: Pins recorded by the work whose signature is built.
        catalog_version: Reviewed catalog version the work was mapped against, or `0` for a
            signature that predates the catalog (a job admission pins none).

    Returns:
        The signature value `assess_reuse` hashes and compares.

    Raises:
        ValueError: If the scope names no journey. A signature without a journey could not be
            compared with anything, so that is a composition defect.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError("a compatibility signature is journey-scoped")
    return CompatibilityPins(
        owner_id=scope.owner_id,
        journey_id=journey_id,
        kind=kind,
        input_pins=tuple(
            SourcePin(
                # An admission pins the snapshot identifier a saved source resolves to; the snapshot
                # *is* the immutable version, so the two members name the same record.
                source_id=pin.source_id,
                snapshot_id=pin.source_id,
                version=pin.version,
                content_hash=pin.content_hash,
            )
            for pin in pins
        ),
        requirement_scope_digest=NO_REQUIREMENT_SCOPE_DIGEST,
        catalog_version=catalog_version,
        prompt_version=None,
        schema_version=0,
        policy_version=None,
        model_profile=UNPINNED_MODEL_PROFILE,
    )


def _continuable_kind(prior: AnalysisWorkItem) -> AnalysisOperationKind:
    """Prove one prior operation is an attempt an explicit retry may continue.

    A job attempt and a review parent are both continuable from a failed or interrupted row. A
    review is continued as a new parent over the same pins: its committed children are adopted
    through the review executor's own recovery rather than analysed again, which is what makes the
    second attempt cost only the work that did not commit.

    Args:
        prior: Stored row of the operation a caller asked to retry.

    Returns:
        The operation family the retry reserves, which is the prior row's own kind.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the prior row's state is not a continuable
            failure (see `RETRYABLE_WORK_STATES`). A review keeps the `kind` detail INF-A05
            published for it, so the refused shape its clients decode is unchanged; the message
            names the state rule. Nothing is queued either way.
    """
    if prior.state not in RETRYABLE_WORK_STATES:
        if prior.kind is WorkItemKind.REVIEW:
            raise ValidationFailure(
                ErrorCode.INVALID_DOCUMENT, REVIEW_RETRY_MESSAGE, details={"field": "kind"}
            )
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT, RETRY_INELIGIBLE_MESSAGE, details={"field": "state"}
        )
    return _summary_kind(prior.kind)


def _retry_intent_hash(scope: Scope, run_id: str) -> str:
    """Compute the intent digest one retry replay key is bound to.

    A retry states no input of its own: it continues one prior operation, so that operation is the
    whole intent. The digest carries the authorised scope and the prior run identifier and nothing
    else, which is what makes the same key with another prior operation the typed conflict.

    Args:
        scope: Authenticated owner and journey the retry was made in.
        run_id: Reserved run of the operation being continued.

    Returns:
        Lowercase hexadecimal SHA-256 over the canonical bytes of the intent document.

    Raises:
        InvalidDocumentFailure: If a value cannot be encoded canonically, which two identifiers
            cannot cause.
    """
    return payload_content_hash(
        {
            "retry_of_run_id": run_id,
            "scope": {"journey_id": scope.journey_id, "owner_id": scope.owner_id},
        }
    )


def _retry_signature(
    scope: Scope,
    journey_id: str,
    kind: AnalysisOperationKind,
    pins: tuple[AnalysisInputPin, ...],
) -> CompatibilityPins:
    """Build the compatibility signature one retry compares prior and candidate work under.

    The signature is the one `compatibility_pins` builds from the same pins, so a retry and a review
    judge compatible work by one rule rather than by two that could drift apart.

    Args:
        scope: Authenticated owner the pins belong to.
        journey_id: Journey the work is scoped to, already proved to be this owner's. It is compared
            with the scope's own journey so a caller cannot sign work for another journey.
        kind: Operation family the retry continues.
        pins: Pins recorded by the run whose signature is built.

    Returns:
        The signature value `assess_reuse` hashes and compares.

    Raises:
        ValueError: If the scope names another journey than `journey_id`. That is a composition
            defect: the pins were read inside one journey and would be signed for another.
    """
    if scope.journey_id != journey_id:
        raise ValueError("a retry signature is built inside the journey its pins were read in")
    return compatibility_pins(scope, kind=kind, pins=pins)


def _reuse_status(state: WorkItemState) -> ExistingWorkStatus:
    """Narrow one result-ready registry state to the reuse vocabulary.

    Args:
        state: State of a queue row read as a reuse candidate, which is `complete` or `partial`.

    Returns:
        The same value as one of the reuse statuses; `partial` is refused by the decision itself.

    Raises:
        InvalidDocumentFailure: If the row states a state that is not result-ready, which the
            candidate read cannot return and a row changed outside it could.
    """
    if state is WorkItemState.COMPLETE:
        return "complete"
    if state is WorkItemState.PARTIAL:
        return "partial"
    raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field="state")


def _intent_hash(scope: Scope, kind: AnalysisOperationKind, request: AdmissionRequest) -> str:
    """Compute the intent digest one replay key is bound to.

    The digest carries the authorised scope, the kind and the exact input identifiers, and nothing
    else: it excludes the replay key, every timestamp and every provider fact, so a retry of the
    same intent is the same request and a different advert under the same key is a conflict — even
    when the sources have not changed.

    Args:
        scope: Authenticated owner and journey the request was made in.
        kind: Operation family the request states.
        request: Request whose identifiers the digest covers.

    Returns:
        Lowercase hexadecimal SHA-256 over the canonical bytes of the intent document.

    Raises:
        InvalidDocumentFailure: If a value cannot be encoded canonically, which the identifiers
            and the kind cannot cause.
    """
    return payload_content_hash(
        {
            "candidate_source_id": request.candidate_source_id,
            "job_source_id": request.job_source_id,
            "kind": kind,
            "scope": {"journey_id": scope.journey_id, "owner_id": scope.owner_id},
            "source_id": request.source_id,
        }
    )


def _admitted(
    item: AnalysisWorkItem, pins: tuple[AnalysisInputPin, ...], *, replayed: bool
) -> AdmittedOperation:
    """Build the handle one admission answers with from its stored queue row.

    Args:
        item: Stored queue row that carries the work.
        pins: Pins the reserved run recorded, in the request's order.
        replayed: Whether the run already existed before this call.

    Returns:
        The handle, with the closed identifier-only summary INF-A03 renders.

    Raises:
        InvalidDocumentFailure: If the row names no run, or records no instant. A queue row is
            always written with both by the admission path.
    """
    if item.run_id is None:
        raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field="run_id")
    return AdmittedOperation(
        run_id=item.run_id,
        work_item_id=item.work_item_id,
        summary=_summary(item, pins),
        replayed=replayed,
    )


def _summary(
    item: AnalysisWorkItem, pins: tuple[AnalysisInputPin, ...]
) -> AnalysisOperationSummary:
    """Render one stored queue row and its run's pins as the closed internal summary.

    Args:
        item: Stored queue row that carries the work.
        pins: Pins the reserved run recorded, in the request's order.

    Returns:
        The summary a start answers with and a read rebuilds, so both describe the same row.

    Raises:
        InvalidDocumentFailure: If the row names no run, records no instant, or states a family an
            admission cannot have reserved. The admission path writes all three with the row.
    """
    if item.run_id is None:
        raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field="run_id")
    return AnalysisOperationSummary(
        run_id=item.run_id,
        work_item_id=item.work_item_id,
        kind=_summary_kind(item.kind),
        state=item.state,
        revision=item.revision,
        phase=item.phase,
        inputs=tuple(
            InputVersionDocument(source_id=pin.source_id, version=pin.version) for pin in pins
        ),
        compatibility_digest=item.compatibility_digest,
        error_code=item.error_code,
        created_at=_instant(item.created_at, field="created_at"),
        updated_at=_instant(item.updated_at, field="updated_at"),
    )


def _summary_kind(kind: WorkItemKind) -> AnalysisOperationKind:
    """Narrow one registry family to the admission vocabulary.

    Args:
        kind: Family the queue row states, one of the registry's two members.

    Returns:
        The same value as one of the two literals an admission starts.

    Raises:
        InvalidDocumentFailure: If the row states a family an admission cannot have reserved.
    """
    if kind is WorkItemKind.JOB:
        return "job"
    if kind is WorkItemKind.REVIEW:
        return "review"
    raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field="kind")


def _replay_key(value: str) -> str:
    """Validate one replay key against the intake contract.

    Args:
        value: Caller-supplied `Idempotency-Key` value.

    Returns:
        The key, unchanged.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with `field="idempotency_key"` when the value is not a
            documented replay key. A malformed key is refused before a row is written, so it can
            never become a silently different key.
    """
    try:
        return _IDEMPOTENCY_KEY.validate_python(value)
    except PydanticValidationError as error:
        raise _invalid("idempotency_key") from error


def _source_id(value: str | None, *, field: str) -> str:
    """Validate the snapshot identifier one request role must state.

    Args:
        value: Identifier the request states for this role, or `None` when it states none.
        field: Request field the refusal names.

    Returns:
        The identifier, unchanged.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with the role's field name when the request states no
            identifier, or one that is not a `source:<uuid7>` value.
    """
    if value is None:
        raise _invalid(field)
    try:
        return _SOURCE_ID.validate_python(value)
    except PydanticValidationError as error:
        raise _invalid(field) from error


def _kind(request: AdmissionRequest) -> AnalysisOperationKind:
    """Prove the request states one kind and exactly the inputs that kind reads.

    Args:
        request: Candidate admission request.

    Returns:
        The kind the request states.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the kind is outside the closed pair, a field the
            kind does not read is set, or a field it requires is missing. Guessing which advert a
            request meant would reserve work nobody asked for.
    """
    if request.kind == "job":
        if request.job_source_id is not None or request.candidate_source_id is not None:
            raise _invalid("kind")
        return "job"
    if request.kind == "review":
        if request.source_id is not None:
            raise _invalid("kind")
        return "review"
    raise _invalid("kind")


def _journey_id(scope: Scope) -> str:
    """Return the journey every admission-backed row is scoped to.

    Args:
        scope: Authenticated owner and optional journey.

    Returns:
        The journey identifier.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with `field="journey_id"` when the scope names none,
            because the work registry stores no owner-scoped row.
    """
    if scope.journey_id is None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            JOURNEY_REQUIRED_MESSAGE,
            details={"field": "journey_id"},
        )
    return scope.journey_id


def _instant(value: datetime | None, *, field: str) -> datetime:
    """Require one stored queue instant to be present.

    Args:
        value: Instant the decoded row carries.
        field: Column name the refusal names.

    Returns:
        The instant, unchanged and already timezone-aware.

    Raises:
        InvalidDocumentFailure: If the column holds no instant; an admitted row always records one.
    """
    if value is None:
        raise InvalidDocumentFailure(MISSING_QUEUE_MESSAGE, field=field)
    return value


def _invalid(field: str) -> ValidationFailure:
    """Build the typed refusal one malformed admission request raises.

    Args:
        field: Request field that failed its contract, which is the D-06 allowlisted detail.

    Returns:
        The failure, ready to raise. The message names no value the caller sent.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT, INVALID_ADMISSION_MESSAGE, details={"field": field}
    )


def _mint_run_id() -> RunId:
    """Mint one `run:<uuid7>` identifier, from the same source the other identities come from.

    Returns:
        A fresh run identifier the contract grammar accepts.
    """
    return f"run:{uuid.uuid7()}"


def _mint_work_item_id() -> str:
    """Mint one `work:<uuid7>` identifier for one queue membership.

    Returns:
        A fresh queue identifier, matching `WORK_ITEM_ID_PATTERN`.
    """
    return f"work:{uuid.uuid7()}"
