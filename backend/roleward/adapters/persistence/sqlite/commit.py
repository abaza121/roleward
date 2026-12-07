"""The one authoritative commit path: request hashing, receipt replay and one write transaction.

`SqliteCommitter.commit(scope, change_set, expected_versions, idempotency_key)` is the single place
authoritative state is written (plan section 6.4, ADR-002 "Transaction and commit rules", ADR-004
"Versioning, idempotency and isolation"). It implements the five documented steps and nothing else:

1. compute `request_hash` over the normalised change set and the expected versions;
2. an existing key with the same hash returns the stored `CommitReceipt`, without a second event;
3. an existing key with a different hash raises `IdempotencyConflictFailure`
   (`IDEMPOTENCY_CONFLICT`) and writes nothing;
4. any expected-version mismatch raises the store's `ConflictFailure` (`STALE_VERSION`) and writes
   nothing;
5. otherwise it writes the record versions, the events, the idempotency row and the operation-run
   state in one transaction and returns the receipt.

A change set may also carry one optional `journey_projection`: the `journeys` row the shell reads
(H2). It is written from the validated `Journey` record plus that value — never from request JSON —
in the same step 5 and the same transaction, after the record versions are checked and written and
before the receipt. A create of an active journey is refused when the account already has one
(`ActiveJourneyConflict`, `POLICY_REJECTED`). The check runs inside the `BEGIN IMMEDIATE` that would
write the row, and the partial unique index `uq_journeys_one_active` is the backstop that makes two
concurrent creates impossible even if the check were bypassed.

Transaction boundary
--------------------
One call opens exactly one transaction, C2's `write_transaction`: `BEGIN IMMEDIATE` on one
connection, committed once at the end of the block. Every statement of the commit — the
idempotency lookup, the version checks, the record inserts, the `superseded_by` updates, the
journal appends, the idempotency row and the operation-run row — runs on that one connection.
There is no nested application transaction and no partial write: any failure rolls the whole
change set back, so the prior state is intact. A model, search or HTTP call never happens inside
the block; a caller prepares its values first and the gateway call runs under
`roleward.adapters.persistence.sqlite.guard`.

The write rules are C2's, not a second copy of them. This module imports the store's private helpers
(`_current_record`, `_record_id_exists`, `_mark_superseded`, `_journey_in_scope`, `_schema_version`,
`_timestamp_text`) so the monotonic version it assigns, the supersession it writes and the timestamp
format it stores cannot drift from `SqliteRecordStore.put`. Adding a record version is
`current + 1` in one place: this module never derives a version from a client value.

Request hash contract
---------------------
`request_hash(scope, change_set, expected_versions)` is
`roleward.engine.ports.store.payload_content_hash` over one normalised document: the scope, the
operation name, each record change with its identifier, its registered record type and its contract
payload, each event change in supplied order, the expected version per record and, when present, the
journey projection's status and title. It reuses C2's one canonical encoder (UTF-8, keys sorted, no
insignificant whitespace, integers only) instead of defining a second canonical form, so two
processes that hold the same request agree on the hash.

The document deliberately excludes the run identifier, the provenance (prompt, model, policy), the
timestamps and the idempotency key. A retry mints a fresh run identifier and records a fresh start
time, and it must still replay the original receipt; the key is already the lookup, not part of the
request. The journey projection's `updated_at` is excluded for the same reason, while its status and
title are included: they are the two facts the `Journey` record does not carry, so two creates that
differ only in title can never share a receipt. It deliberately *includes* the scope, because a
receipt belongs to one owner and journey: a key reused by another journey is a conflict, never a
replay of a foreign receipt.

Receipt replay rule
-------------------
The idempotency row stores the request hash, the run identifier and the response hash; the
operation run row stores the receipt's data under the `input_versions` column, whose documented
shape (see `_input_versions_json`) is the expected version per record, the version this commit
wrote per record, and the event identifiers it appended. A replay rebuilds the receipt from those
stored values, never from the request and never by re-deriving a version, and verifies it against
the stored response hash. A mismatched hash is `InvalidDocumentFailure`: the row was changed
outside this module. A replay therefore returns exactly the values the first call returned and
writes nothing at all.

The `response_hash` covers the request hash as well as the receipt, so editing either stored row is
detected. `record_failed_run` is the recovery write the request path uses after a failed commit: it
records the operation run as `failed` in its own short transaction, because the commit transaction
that failed has already been rolled back and cannot carry it.

Operation-run identity
----------------------
`operation_runs.run_id` is a global primary key, so a run identifier another scope already holds
would otherwise collide as a driver error. `_insert_operation_run` is the one place that writes the
row: it runs a scope-filtered lookup under the same `BEGIN IMMEDIATE` write lock, reports a
same-scope duplicate as a caller defect, and translates an invisible collision into the identical
`NotFoundFailure` a read raises. No owner, table or constraint name travels in the failure, and no
driver exception escapes this module (D-06 rule 3, ADR-004 "No existence oracle").

Reserving async work
--------------------
A change set may also carry one optional `analysis_work_item`: the queue membership of one admitted
async analysis operation (INF-A02). It is written from the validated `AnalysisWorkItem` in step 5,
after the idempotency row and after the run row it names, so a queue row can never point at a run
that does not exist and a key can never resolve to work that was not queued. Such a change set
writes no record version and appends no event: admission is administrative, and the authoritative
records a run produces are written later by the operation itself.

The run row an admission reserves is not terminal. `ChangeSet.run_status` states the status the
commit writes: `complete` for every change set that produces a result, and `needs_input` for a
reservation, which is the value a pinned-but-unfinished analysis run already stores. The reservation
records the admission instant in both timing columns exactly as `analysis_runs` pins one; the
operation writes the real finish instant when it completes or fails.

An admission run's `input_versions` document gains one additional group beside the three documented
ones: `admission`, which holds the intent digest the replay key is bound to and the exact
`(kind, source_id, version, content_hash)` pin of every input. The three documented groups stay
untouched, so every reader of that column — the receipt rebuild here and the run decoder in
`analysis_runs` — keeps working unchanged. The pins are stored rather than re-derived, which is what
lets a repeated key answer with its original pins after the catalog or the source moved on.

An admission may also be *aliased*: a different replay key that describes the same intent joins work
that is still queued or running, and writes a second `idempotency_keys` row pointing at the same run
and the same receipt. `alias_admission` decides that inside one `BEGIN IMMEDIATE`, re-reading both
the run's recorded admission and the queue row's state before the alias row is written, so a run
that turned terminal or mismatched in between is never joined.

Single-version records and run provenance
-----------------------------------------
A captured source has exactly one immutable version (Engine Spec §3.1), so `records` never grows a
second version for a `source:<uuid7>` identifier. `require_single_version` is the port's one
statement of that rule; this path calls it after the expected-version checks, and
`SqliteRecordStore.put` calls it too, so the partial unique index
`uq_records_source_single_version` stays a backstop instead of surfacing as a driver error.
`stored_source_commit` and `commit_source` are the captured-source half of this class: they read the
snapshot an idempotency key already committed and write one immutable snapshot under the same
receipt, so an ingest retry reuses the first attempt's identity and retrieval time instead of
needing a second write path. The run's optional output-schema identity is written with the run and
is deliberately excluded from the request hash, like the prompt, model and policy versions: it
records how an operation validated its result, not what the caller asked for, so a retry with the
same request still replays its receipt.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import ClassVar, Final, cast

from sqlalchemy import Connection, Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.analysis_work_items import (
    ACTIVE_WORK_STATES,
    AnalysisWorkItem,
    decoded_work_item,
    write_work_item,
)
from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    ANALYSIS_WORK_ITEMS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    RECORDS,
)

# The six private helpers below are C2's implementation of the write rules this path has to share:
# `store.py` stays the only module that decides what a record version is, how supersession is
# written and how a timestamp is stored, and the commit path only runs those statements on its own
# connection. Copying them here would be a second write path that could drift from the store's.
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    _current_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _mark_superseded,  # pyright: ignore[reportPrivateUsage]
    _record_id_exists,  # pyright: ignore[reportPrivateUsage]
    _schema_version,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import PersistedId, RunId
from roleward.engine.contracts.journey import MINUTES_PER_HOUR, Journey
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ChangedInputRef,
    CommittedReview,
    CommittedSource,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    ReviewCommitRequest,
    SourceCommitRequest,
    payload_content_hash,
    record_type_of,
)
from roleward.engine.ports.store import (
    # Re-exported on purpose: the frozen migration test imports the single-version rule from this
    # module, where it lived before the rule moved to the port.
    require_single_version as require_single_version,
)
from roleward.engine.runtime import errors as runtime_errors
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.projection import JourneyMilestone

#: Safe text every idempotency conflict carries. It states the rule, never the stored payload.
IDEMPOTENCY_CONFLICT_MESSAGE: Final[str] = (
    "The idempotency key was already used for a different request; choose a new key for a new "
    "change and replay the original key only with the original request."
)

#: Safe text every inconsistent-receipt failure carries.
RECEIPT_MISMATCH_MESSAGE: Final[str] = (
    "The stored commit receipt does not match what the commit path writes; the idempotency or "
    "operation-run row was changed outside the commit path."
)

#: Safe text a run identifier reused inside the caller's own scope carries.
#:
#: The identifier source mints one `run:<uuid7>` per attempt, so writing the same identifier twice
#: in one scope is a caller or ID-source defect, not a domain outcome (D-06). A retry mints a new
#: run identifier and replays the original idempotency key instead.
DUPLICATE_RUN_ID_MESSAGE: Final[str] = (
    "the operation run identifier is already recorded in this scope; a retry mints a new run "
    "identifier and replays the original idempotency key instead"
)

#: Safe text a run insert refused by a constraint the scope check did not explain carries.
RUN_INSERT_DEFECT_MESSAGE: Final[str] = (
    "the operation run could not be recorded; the scope must name an existing owner and journey, "
    "and the run provenance must satisfy the table's constraints"
)

#: Prefix of a captured-source snapshot identifier (D-04's instance grammar).
#:
#: A source commit writes exactly one `source:<uuid7>` record, so this is how the commit path
#: recognises the snapshot inside a receipt's record-version mapping.
SOURCE_ID_PREFIX: Final[str] = "source:"

#: Safe text a receipt that does not name exactly one captured source carries.
SOURCE_RECEIPT_MISMATCH_MESSAGE: Final[str] = (
    "the stored commit receipt does not name exactly one captured source snapshot; the "
    "idempotency or operation-run row was changed outside the commit path"
)

#: Prefix of a gap analysis identifier (D-04's instance grammar).
#:
#: A review writes exactly one reviewed `gap:<uuid7>` version and one reviewed `profile:<uuid7>`
#: version, so these two prefixes are how the commit path recognises them inside a receipt's
#: record-version mapping.
GAP_ID_PREFIX: Final[str] = "gap:"

#: Prefix of a candidate profile identifier (D-04's instance grammar).
PROFILE_ID_PREFIX: Final[str] = "profile:"

#: Safe text a receipt that does not name one gap analysis and one profile version carries.
REVIEW_RECEIPT_MISMATCH_MESSAGE: Final[str] = (
    "the stored review receipt does not name exactly one gap analysis and one candidate profile "
    "version; the idempotency or operation-run row was changed outside the commit path"
)

#: Safe text a review payload that records no decision carries.
UNDECIDED_REVIEW_MESSAGE: Final[str] = (
    "a review writes a decided gap analysis; the payload's review_status must be accepted or "
    "rejected, because a proposed or pending-review version is not a learner's decision"
)

#: Review statuses that state a learner's decision, so a review may commit them.
DECIDED_REVIEW_STATUSES: Final[frozenset[str]] = frozenset(
    {KnowledgeStatus.ACCEPTED.value, KnowledgeStatus.REJECTED.value}
)

#: Stored status of the one journey an account may be working on at a time (PRD US-01).
#:
#: It is a stored literal rather than an enum member: no contract defines a closed journey-status
#: vocabulary yet, and inventing one here would be a contract version event (H2's specification).
ACTIVE_JOURNEY_STATUS: Final[str] = "active"

#: Fixed text a second active journey for one account receives, verbatim from H2's specification.
ONE_ACTIVE_JOURNEY_MESSAGE: Final[str] = "An active journey already exists for this account."

#: Safe text an unexpected `journeys` insert refusal carries.
JOURNEY_INSERT_DEFECT_MESSAGE: Final[str] = (
    "the journey projection could not be written; the row is derived from a validated Journey "
    "record and its owner, so a refused constraint the active-journey check does not explain is a "
    "defect"
)

#: Safe text an update that touched no `journeys` row carries.
JOURNEY_UPDATE_DEFECT_MESSAGE: Final[str] = (
    "the journey projection update touched no row; a journey record version is only committed "
    "with the projection row a previous commit created beside it"
)

#: Key of the expected-version mapping inside an operation run's `input_versions` JSON.
_EXPECTED_VERSIONS_KEY: Final[str] = "expected_versions"

#: Key of the committed-version mapping inside an operation run's `input_versions` JSON.
_COMMITTED_VERSIONS_KEY: Final[str] = "committed_versions"

#: Key of the appended event identifiers inside an operation run's `input_versions` JSON.
_EVENT_IDS_KEY: Final[str] = "event_ids"

#: Key of the admission group inside a reserved run's `input_versions` JSON.
#:
#: The three documented groups stay as they are, so every existing reader of that column keeps
#: working; an admission run adds this fourth group beside them.
_ADMISSION_KEY: Final[str] = "admission"

#: Key of the intent digest inside an admission group.
_ADMISSION_INTENT_KEY: Final[str] = "intent_hash"

#: Key of the pinned inputs inside an admission group.
_ADMISSION_INPUTS_KEY: Final[str] = "inputs"

#: Safe text a stored reservation whose admission group cannot be decoded carries.
STORED_ADMISSION_MESSAGE: Final[str] = (
    "The stored operation run does not carry the admission document this commit path writes; the "
    "run was reserved outside the admission path or its input_versions row was changed by hand."
)


class IdempotencyConflictFailure(runtime_errors.ConflictFailure):
    """The idempotency key was reused for a different request; nothing was written.

    D-06's `ConflictFailure` family narrowed to the one fact an idempotency conflict may state: the
    operation whose key was reused. It carries no record identifier, no version and no payload text,
    so a client learns that its key was taken but not what the first request was.

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT`.
        message: The fixed safe sentence in `IDEMPOTENCY_CONFLICT_MESSAGE`.
        details: `operation`, the allowlisted detail key, naming the operation whose key collided.
        retryable: Always False: retrying the same request with the same key cannot succeed, and the
            caller has to mint a new key for a new change set.
    """

    detail_keys: ClassVar[frozenset[str]] = frozenset({"operation"})

    def __init__(self, *, operation: str) -> None:
        """Build an idempotency conflict for one operation name.

        Args:
            operation: Registered operation name whose idempotency key was reused. It is the
                caller's own operation vocabulary, never payload or provider text.
        """
        super().__init__(
            ErrorCode.IDEMPOTENCY_CONFLICT,
            IDEMPOTENCY_CONFLICT_MESSAGE,
            details={"operation": operation},
            retryable=False,
        )


@dataclass(frozen=True, slots=True)
class RecordChange:
    """One record version a change set writes, already validated by its contract model.

    Attributes:
        record_id: D-04 identifier of the record to create or supersede. The stored scope columns
            come from the commit's `Scope`, never from the payload.
        payload: Validated contract model; its class selects the stored record type through C2's
            `record_type_of`, so the change set cannot claim a type the payload is not.
    """

    record_id: PersistedId
    payload: StrictModel


class ActiveJourneyConflict(RolewardError):
    """The account already has an active journey, so a second one is refused.

    PRD US-01 gives a learner one active journey; H2 makes that a rule of the commit path rather
    than a check a route could forget. The code is `POLICY_REJECTED` (422), the message is fixed and
    details are empty: the refusal says nothing about the existing journey — not its identifier, its
    title or when it changed — because the caller already holds it in its own list.

    Attributes:
        code: Always `POLICY_REJECTED`.
        message: The fixed sentence in `ONE_ACTIVE_JOURNEY_MESSAGE`.
        details: Always empty; nothing here can name the existing journey or another actor's data.
        retryable: Always False. The same request cannot succeed until the existing journey is
            archived, which is later work.
    """

    detail_keys: ClassVar[frozenset[str]] = frozenset()

    def __init__(self) -> None:
        """Build the one rejection a second active journey receives."""
        super().__init__(
            ErrorCode.POLICY_REJECTED,
            ONE_ACTIVE_JOURNEY_MESSAGE,
            details=None,
            retryable=False,
        )


@dataclass(frozen=True, slots=True)
class JourneyProjectionWrite:
    """The facts of one journey that the authoritative `Journey` record does not carry.

    The `journeys` row is a projection of the committed record (mode, target date, minutes and the
    version all derive from it), so only these three values are supplied beside it. They are
    validated values, never raw request JSON, and the commit writes them in the same transaction as
    the record version they describe.

    Attributes:
        status: Stored journey status; H2 creates and updates journeys with `active` only.
        title: Trimmed, non-blank display title the form supplied or the mode defaulted.
        updated_at: Instant of this change from the caller's clock. It becomes the row's
            `updated_at` and is deliberately outside the request hash, so a retry with a fresh
            clock still replays its original receipt.
    """

    status: str
    title: str
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class EventChange:
    """One journal event a change set appends, correlated with the change set's operation run.

    Attributes:
        event_id: D-04 `event:` identifier of the logical action; unique across the journal.
        event_type: Documented workflow milestone the event records.
        aggregate_type: Kind of aggregate the event is about; correlation only.
        aggregate_id: Identifier of that aggregate.
        payload: JSON-shaped event payload a projection derives counters from.
        aggregate_version: Version of the aggregate after this event, or `None` for an event that
            is not a versioned aggregate change.
    """

    event_id: str
    event_type: JourneyMilestone
    aggregate_type: str
    aggregate_id: str
    payload: Mapping[str, object]
    aggregate_version: int | None = None


@dataclass(frozen=True, slots=True)
class OperationRun:
    """Durable state and provenance of the one facade operation a change set belongs to.

    Every time is supplied by the caller's clock: the adapter never reads a wall clock, so a
    replayed or rebuilt operation is reproducible. `usage` is `None` when the provider reported
    nothing, which is how "unknown" stays distinct from zero (T30).

    Attributes:
        run_id: `run:<uuid7>` identifier of this attempt. A retry mints a new one; the receipt keeps
            the original, and the request hash excludes it so a retry still replays.
        operation: Registered operation name; part of the idempotency key's uniqueness.
        started_at: When the operation started, timezone-aware.
        finished_at: When the commit produced its result, timezone-aware; also the commit timestamp
            the record rows carry.
        duration_ms: Wall-clock duration the caller measured, or `None` when it measured none.
        prompt_version: Prompt manifest version the operation used, or `None`.
        model: Provider model identifier the operation used, or `None`.
        policy_version: Policy or rubric version the operation applied, or `None`.
        usage: Provider-reported usage as JSON-shaped figures, or `None` when the provider reported
            nothing. It is stored under `operation_runs.usage` and validated as canonical JSON.
        trace_ref: Correlation reference for the operator's trace, or `None`.
        output_schema_name: Name of the versioned document the result was validated against, for
            example `analysis_record`, or `None` when the operation returns no versioned document.
            Nullable so every run recorded before `0004_i1_records` stays readable.
        output_schema_version: Version of that document, or `None`. Stated together with
            `output_schema_name` or not at all: a name without a version (or a version without a
            name) would claim a validation that cannot be reproduced.
    """

    run_id: RunId
    operation: str
    started_at: datetime
    finished_at: datetime
    duration_ms: int | None = None
    prompt_version: str | None = None
    model: str | None = None
    policy_version: str | None = None
    usage: Mapping[str, object] | None = None
    trace_ref: str | None = None
    output_schema_name: str | None = None
    output_schema_version: int | None = None


@dataclass(frozen=True, slots=True)
class AnalysisInputPin:
    """One exact immutable input identity an admitted analysis run will read.

    A pin is the whole identity of one authorised saved input: which kind of document it is, which
    snapshot, which version and which text hash. It carries no text, which is what makes the pins
    storable on the run row and repeatable in a queue read without a redaction pass.

    Attributes:
        kind: Documented source kind the role requires, for example `job_text`.
        source_id: `source:<uuid7>` snapshot identifier.
        version: Snapshot version the run will read; a captured source is single-version.
        content_hash: SHA-256 of the exact stored text, so a later reuse can compare bytes.
    """

    kind: str
    source_id: PersistedId
    version: int
    content_hash: str


def _pins_document(pins: tuple[AnalysisInputPin, ...]) -> list[dict[str, object]]:
    """Render one pin tuple as the canonical list an admission document stores.

    Args:
        pins: Pins to render, in the caller's order.

    Returns:
        One JSON-shaped mapping per pin, holding identifiers and integers only.
    """
    return [
        {
            "content_hash": pin.content_hash,
            "kind": pin.kind,
            "source_id": pin.source_id,
            "version": pin.version,
        }
        for pin in pins
    ]


def _pins_of(document: object) -> tuple[AnalysisInputPin, ...]:
    """Decode one stored pin list back into the frozen values it was written from.

    Args:
        document: Raw `inputs` entry of a stored admission group.

    Returns:
        The pins, in stored order.

    Raises:
        InvalidDocumentFailure: If the value is not a list of well-formed pins. A row written by
            hand is refused rather than trusted, and no stored value is quoted in the failure.
    """
    if not isinstance(document, list):
        raise _admission_mismatch(field="input_versions")
    pins: list[AnalysisInputPin] = []
    for entry in cast("list[object]", document):
        if not isinstance(entry, Mapping):
            raise _admission_mismatch(field="input_versions")
        fields = cast("Mapping[object, object]", entry)
        pins.append(
            AnalysisInputPin(
                kind=_require_text(fields.get("kind"), field="input_versions"),
                source_id=_require_text(fields.get("source_id"), field="input_versions"),
                version=_require_positive_version(fields.get("version")),
                content_hash=_require_text(fields.get("content_hash"), field="input_versions"),
            )
        )
    return tuple(pins)


@dataclass(frozen=True, slots=True)
class AnalysisAdmission:
    """The admission facts one reserved run records: what it was reserved for, and from what.

    The value is what a replay and a join compare, so it holds exactly the two facts that make one
    reservation the same reservation: the digest of the intent the replay key was bound to, and the
    exact pins the run will read. It is stored on the run row rather than re-derived, because a
    re-derivation would answer from the current state of the inputs instead of from what the
    original call reserved.

    Attributes:
        intent_hash: Digest of the normalised intent (scope, kind and input identifiers).
        inputs: Exact pins the run was reserved with, in the request's order.
    """

    intent_hash: str
    inputs: tuple[AnalysisInputPin, ...]


def _admission_document(admission: AnalysisAdmission) -> dict[str, object]:
    """Render one admission as the canonical group an operation run stores.

    Args:
        admission: Admission facts to render.

    Returns:
        A JSON-shaped mapping of the intent digest and the pin list.
    """
    return {
        _ADMISSION_INTENT_KEY: admission.intent_hash,
        _ADMISSION_INPUTS_KEY: _pins_document(admission.inputs),
    }


def _decode_admission(value: object) -> AnalysisAdmission:
    """Decode one stored `input_versions` document into its admission facts.

    Args:
        value: Raw JSON value of the column, already decoded by the driver.

    Returns:
        The admission group the commit path wrote beside the three documented groups.

    Raises:
        InvalidDocumentFailure: If the value is not the documented mapping or carries no admission
            group. A run that was not reserved by the admission path has nothing to replay.
    """
    if not isinstance(value, Mapping):
        raise _admission_mismatch(field="input_versions")
    document = cast("Mapping[object, object]", value)
    group = document.get(_ADMISSION_KEY)
    if not isinstance(group, Mapping):
        raise _admission_mismatch(field="input_versions")
    fields = cast("Mapping[object, object]", group)
    return AnalysisAdmission(
        intent_hash=_require_text(fields.get(_ADMISSION_INTENT_KEY), field="input_versions"),
        inputs=_pins_of(fields.get(_ADMISSION_INPUTS_KEY)),
    )


@dataclass(frozen=True, slots=True)
class AnalysisWorkItemWrite:
    """One queue membership a change set writes beside the operation run it names.

    Attributes:
        item: Validated registry row; its `run_id` is the change set's own run.
        inputs: Exact pins the run was reserved with, stored on the run's `input_versions`
            document beside the queue row rather than on it, so the registry keeps no content.
        intent_hash: Digest of the intent the replay key is bound to.
    """

    item: AnalysisWorkItem
    inputs: tuple[AnalysisInputPin, ...]
    intent_hash: str


@dataclass(frozen=True, slots=True)
class StoredAdmission:
    """What one replay key already reserved, decoded from its key row and its run row.

    Attributes:
        receipt: The receipt the original commit returned.
        admission: The intent digest and pins the run recorded.
    """

    receipt: CommitReceipt
    admission: AnalysisAdmission


@dataclass(frozen=True, slots=True)
class ChangeSet:
    """Everything one commit writes, prepared before the transaction opens.

    A change set is a plain value: it holds validated contract models, event descriptions and the
    operation run's provenance, never a connection, a lambda or a timestamp source. That is what
    lets the caller do all the slow work — the model call, the search, the validation — before
    `commit` opens the write transaction.

    Attributes:
        run: Durable operation state the commit records beside the change.
        run_status: Status the run row is written with. `complete` for every change set that
            produces a result, and `needs_input` for the reservation an admission makes: a run that
            has been pinned and queued has not finished, and its result is written later.
        records: Record versions to write, in the order they are checked and inserted.
        events: Journal events to append, in the order they will be journaled.
        journey_projection: The `journeys` row to write beside the change set's one `Journey`
            record version, or `None` when the change set writes no journey. Journey create and
            update are CRUD, not Engine Spec section 3.4 workflow steps, so such a change set
            appends no event and passes an empty `events` tuple.
        analysis_work_item: The queue membership an admission writes after the run row, or `None`
            for every change set that is not an admission. Such a change set writes no record
            version and appends no event: admission reserves work, it does not produce a result.
    """

    run: OperationRun
    run_status: OperationStatus = OperationStatus.COMPLETE
    records: tuple[RecordChange, ...] = ()
    events: tuple[EventChange, ...] = ()
    journey_projection: JourneyProjectionWrite | None = None
    analysis_work_item: AnalysisWorkItemWrite | None = None


@dataclass(frozen=True, slots=True)
class CommitReceipt:
    """The stored result of one commit: what was written, and under which run.

    The receipt is a value, not a view: a replay rebuilds it from the idempotency and operation-run
    rows and returns an equal object, so two calls that the caller could not tell apart produce the
    same receipt. F1 maps it into the envelope's `CommitReceipt` (`commit_id` is this `run_id`) and
    the event identifiers into the operation's references.

    Attributes:
        run_id: Run identifier of the attempt that committed the change set.
        request_hash: Hash of the request that produced the receipt; identical on a replay.
        record_versions: Version this commit assigned to each record it wrote.
        event_ids: Identifiers of the events it appended, in journal order.
    """

    run_id: RunId
    request_hash: str
    record_versions: Mapping[PersistedId, int]
    event_ids: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _StoredKey:
    """One row of `idempotency_keys`, decoded to the three values a replay needs.

    Attributes:
        request_hash: Hash of the request that first committed under this key.
        run_id: Run identifier of that commit.
        response_hash: Hash of the stored receipt, or `None` for a row that never completed.
    """

    request_hash: str
    run_id: str
    response_hash: str | None


@dataclass(frozen=True, slots=True)
class _PlannedWrite:
    """One record version the commit will insert, decided under the write lock.

    Attributes:
        change: The record change being written.
        record_type: Registered record type string derived from the payload's model.
        previous_version: Version the new row supersedes, or `None` when the record is created.
        new_version: Version the commit assigns, which is `previous_version + 1` or `1`.
    """

    change: RecordChange
    record_type: str
    previous_version: int | None
    new_version: int


def request_hash(
    scope: Scope, change_set: ChangeSet, expected_versions: Mapping[PersistedId, int | None]
) -> str:
    """Compute the request hash one idempotency key is bound to.

    Args:
        scope: Owner and optional journey the request is made in. It is part of the hash because a
            receipt belongs to one scope: the same key and payload in another journey is a
            conflict, never a replay of the first journey's receipt.
        change_set: The change set the caller wants committed.
        expected_versions: Current version the caller last read per record, or `None` where it
            asserts the record does not exist yet.

    Returns:
        Sixty-four lowercase hexadecimal characters: SHA-256 over C2's canonical bytes of the
        normalised request document described in the module docstring.

    Raises:
        InvalidDocumentFailure: If a payload has no registered record type, or a payload, event
            payload or usage figure cannot be encoded canonically (a float, for example).
        ValueError: If the change set is malformed: a blank operation or run identifier, a duplicate
            record or event identifier, or an expected version that is neither `None` nor positive.
    """
    _require_well_formed(change_set, expected_versions)
    if change_set.analysis_work_item is not None:
        _require_admission(change_set)
    return payload_content_hash(_normalised_request(scope, change_set, expected_versions))


class SqliteCommitter:
    """The single commit path over C1's schema, bound to one engine.

    One instance wraps one engine and owns no state, so it is safe to build per request while the
    engine and its pool are shared. `commit` is the only method that writes authoritative state;
    `commit_source` is the captured-source form of it, and `record_failed_run` records the recovery
    row a failed commit leaves behind.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the commit path to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; its pool supplies the one connection
                the commit borrows.
        """
        self._engine = engine

    def commit(
        self,
        scope: Scope,
        change_set: ChangeSet,
        expected_versions: Mapping[PersistedId, int | None],
        idempotency_key: str,
    ) -> CommitReceipt:
        """Commit one change set idempotently inside a single write transaction.

        Args:
            scope: Owner and optional journey the caller is authorised for. Every read is filtered
                on it and every row is written with it; no scope value ever comes from a payload.
            change_set: Validated records, events and operation-run provenance to write.
            expected_versions: Version the caller last read per record it writes, or `None` where it
                asserts the record does not exist yet.
            idempotency_key: Caller-supplied replay key, unique per `(owner, operation, key)`.

        Returns:
            The receipt of the commit, or the identical stored receipt when this key and request
            already committed.

        Raises:
            IdempotencyConflictFailure: If the key already committed a different request. Nothing is
                written.
            ConflictFailure: `STALE_VERSION` if any expected version does not match the stored one,
                with both versions in the allowlisted details. Nothing is written.
            NotFoundFailure: If the scope names a journey this owner does not have, a record
                identifier belongs to another owner, or the run identifier is already recorded
                outside this scope. Identical to what a read of the same identifier raises (D-06).
            InvalidDocumentFailure: If a payload has no registered record type, cannot be encoded
                canonically, would change a record's record type, or a stored receipt no longer
                matches its response hash.
            DuplicateEventFailure: If an event identifier is already journaled. The caller's
                transaction is rolled back, and the receipt is the only legal replay.
            RuntimeError: If this scope already holds the run identifier, or the run row violates a
                constraint the scope-filtered check cannot explain. Both are defects, reported
                with fixed text so no driver message reaches a caller.
            ValueError: If the request is malformed (see `request_hash`). A caller defect, not a
                domain outcome.
        """
        computed_hash = request_hash(scope, change_set, expected_versions)
        run = change_set.run
        with write_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, run.operation, idempotency_key)
            if stored is not None:
                return _replayed_receipt(
                    connection, scope, stored, computed_hash, expected_versions
                )
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                # The foreign key would only prove the journey exists, not that it is this owner's.
                raise NotFoundFailure()
            planned = _plan_records(connection, scope, change_set.records, expected_versions)
            return _write_change_set(
                connection,
                scope,
                change_set,
                planned,
                expected_versions,
                idempotency_key,
                computed_hash,
            )

    def stored_receipt(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> CommitReceipt | None:
        """Read the receipt one key already committed, without judging a new request against it.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it, so
                another owner's key is simply not found.
            operation: Registered operation name the key was used with.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The stored receipt exactly as the original commit returned it, or `None` when this key
            has not committed in this scope yet. Reading changes nothing.

        Raises:
            InvalidDocumentFailure: If the stored run row is missing from the scope, its
                `input_versions` document is malformed, or the rebuilt receipt does not match the
                stored response hash; the row was changed outside this module.

        Notes:
            This is a read of the replay guard, not a second idempotency rule. A caller whose
            request carries a server-minted identifier — a journey create mints `journey:<uuid7>` as
            it starts — needs the identifier the first attempt committed in order to rebuild the
            same request, and the receipt is the only stored place it appears. Whether the rebuilt
            request really is the first one is still decided by `commit`'s request-hash comparison,
            so a key reused with a different request stays `IDEMPOTENCY_CONFLICT`.
        """
        with read_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, operation, idempotency_key)
            if stored is None:
                return None
            return _rebuild_receipt(connection, scope, stored, expected_versions=None)

    def stored_source_commit(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> CommittedSource | None:
        """Read the captured source one idempotency key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to; both the key lookup and the
                snapshot read are filtered on it.
            operation: Registered operation name the key was used with.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The stored snapshot with its receipt values, or `None` when this key has not committed
            in the scope yet. Reading changes nothing and opens no write transaction.

        Raises:
            NotFoundFailure: If the stored receipt names a snapshot that is no longer visible in
                the scope; the same failure a read of that identifier raises (D-06).
            InvalidDocumentFailure: If the stored receipt does not name exactly one source record,
                or the stored document no longer decodes as a captured source.

        Notes:
            This is the captured-source counterpart of `stored_receipt`: a retry has to rebuild the
            original request, and the snapshot identifier plus its retrieval time are only stored in
            the committed row. The `commit_source` call that follows still decides replay versus
            `IDEMPOTENCY_CONFLICT` by comparing request hashes, so this lookup adds no second
            idempotency rule.
        """
        receipt = self.stored_receipt(scope, operation, idempotency_key)
        if receipt is None:
            return None
        source_id, version = _single_committed_source(receipt)
        record = SqliteRecordStore(self._engine).read(scope, source_id, version)
        payload = _captured_source_payload(record.payload, record_id=record.record_id)
        return CommittedSource(
            run_id=receipt.run_id,
            snapshot=payload.snapshot,
            version=record.version,
            created_at=record.created_at,
            replayed=True,
        )

    def commit_source(self, scope: Scope, request: SourceCommitRequest) -> CommittedSource:
        """Commit one captured source snapshot through the one idempotent commit path.

        Args:
            scope: Owner and optional journey the snapshot is scoped to. The row's scope columns
                are written from here; the document carries no owner or journey field.
            request: Prepared operation metadata and the captured source document.

        Returns:
            The committed snapshot, or the identical stored result when this key and request
            already committed. A replay writes nothing.

        Raises:
            ConflictFailure: `STALE_VERSION` if the identifier already has a version; the snapshot
                is immutable and a create request for an existing one is stale.
                `IDEMPOTENCY_CONFLICT` if the key already committed a different request. Nothing is
                written.
            NotFoundFailure: If the scope names a journey this owner does not have, or the
                identifier belongs to another owner. Identical to what a read raises (D-06).
            InvalidDocumentFailure: If the receipt does not name the snapshot the request names,
                or the stored payload cannot be decoded.
            ValueError: If a timestamp is naive or the request is malformed; caller defects (D-06).

        Notes:
            The whole write is one `ChangeSet` under the existing commit path, so the version check,
            record insert, idempotency row and operation-run row share one `BEGIN IMMEDIATE`
            transaction and a failure rolls every row back. `request.record.snapshot.fetched_at` is
            part of the request hash, and a retry rebuilds it from `stored_source_commit`, which is
            what lets the same key and text replay instead of conflicting.
        """
        source_id = request.record.snapshot.id
        change_set = ChangeSet(
            run=OperationRun(
                run_id=request.run_id,
                operation=request.operation,
                started_at=request.started_at,
                finished_at=request.finished_at,
            ),
            records=(RecordChange(record_id=source_id, payload=request.record),),
        )
        receipt = self.commit(scope, change_set, {source_id: None}, request.idempotency_key)
        committed_id, version = _single_committed_source(receipt)
        if committed_id != source_id:
            raise InvalidDocumentFailure(
                SOURCE_RECEIPT_MISMATCH_MESSAGE, record_id=source_id, field="record_versions"
            )
        return CommittedSource(
            run_id=receipt.run_id,
            snapshot=request.record.snapshot,
            version=version,
            created_at=request.finished_at,
            replayed=receipt.run_id != request.run_id,
        )

    def stored_review(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> CommittedReview | None:
        """Read the review one idempotency key already committed, if any.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it.
            operation: Registered operation name the key was used with.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The committed analysis and profile versions with their changed input references, or
            `None` when this key has not committed in the scope yet. Reading changes nothing and
            opens no write transaction.

        Raises:
            InvalidDocumentFailure: If the stored receipt does not name exactly one `gap:` record
                and one `profile:` record, or the receipt cannot be rebuilt from its stored rows.

        Notes:
            This is the review counterpart of `stored_source_commit`: the runtime needs the versions
            the first attempt committed in order to rebuild the same request, and that receipt is
            the only stored place they appear. The `commit_review` call that follows still decides
            replay versus `IDEMPOTENCY_CONFLICT` by comparing request hashes, so this lookup adds
            no second idempotency rule.
        """
        receipt = self.stored_receipt(scope, operation, idempotency_key)
        if receipt is None:
            return None
        analysis_id, analysis_version = _review_analysis_version(receipt)
        profile_id, profile_version = _review_profile_version(receipt)
        return CommittedReview(
            run_id=receipt.run_id,
            analysis_version=analysis_version,
            profile_version=profile_version,
            changed_input_refs=(
                ChangedInputRef(
                    record_id=analysis_id,
                    record_type=RecordType.GAP,
                    version=analysis_version,
                ),
                ChangedInputRef(
                    record_id=profile_id,
                    record_type=RecordType.PROFILE,
                    version=profile_version,
                ),
            ),
            replayed=True,
        )

    def commit_review(self, scope: Scope, request: ReviewCommitRequest) -> CommittedReview:
        """Commit one review through the one idempotent commit path.

        Args:
            scope: Owner and optional journey the reviewed records are scoped to. The rows' scope
                columns are written from here; neither payload carries an owner or journey value.
            request: Prepared reviewed records, expected versions and operation metadata.

        Returns:
            The committed versions and changed input references, or the identical stored result
            when this key and request already committed. A replay writes nothing.

        Raises:
            ConflictFailure: `STALE_VERSION` if either expected version does not match the stored
                one, with both versions allowlisted; `IDEMPOTENCY_CONFLICT` if the key already
                committed a different request. Nothing is written either way.
            NotFoundFailure: If the scope names a journey this owner does not have, or an
                identifier belongs to another owner. Identical to what a read raises (D-06).
            InvalidDocumentFailure: If the receipt does not name the records the request names.
            ValueError: If the request is malformed; a caller defect (D-06).

        Notes:
            Both reviewed records are one `ChangeSet`, so the two expected-version checks, both
            inserts, the supersession pointers, the idempotency row and the operation-run row share
            one `BEGIN IMMEDIATE` transaction and any failure rolls all of them back. The analysis
            version is checked before the profile version is written, but the plan is built before
            the first insert, so a stale profile version cannot leave a new analysis version behind.
        """
        _require_review_request(request)
        expected_versions: dict[PersistedId, int | None] = {
            request.analysis.id: request.expected_analysis_version,
            request.profile.id: request.expected_profile_version,
        }
        change_set = ChangeSet(
            run=OperationRun(
                run_id=request.run_id,
                operation=request.operation,
                started_at=request.started_at,
                finished_at=request.finished_at,
                policy_version=request.policy_version,
            ),
            records=(
                RecordChange(record_id=request.analysis.id, payload=request.analysis),
                RecordChange(record_id=request.profile.id, payload=request.profile),
            ),
        )
        receipt = self.commit(scope, change_set, expected_versions, request.idempotency_key)
        analysis_id, analysis_version = _review_analysis_version(receipt)
        profile_id, profile_version = _review_profile_version(receipt)
        if analysis_id != request.analysis.id or profile_id != request.profile.id:
            raise InvalidDocumentFailure(
                REVIEW_RECEIPT_MISMATCH_MESSAGE, record_id=analysis_id, field="record_versions"
            )
        return CommittedReview(
            run_id=receipt.run_id,
            analysis_version=analysis_version,
            profile_version=profile_version,
            changed_input_refs=(
                ChangedInputRef(
                    record_id=analysis_id,
                    record_type=RecordType.GAP,
                    version=analysis_version,
                ),
                ChangedInputRef(
                    record_id=profile_id,
                    record_type=RecordType.PROFILE,
                    version=profile_version,
                ),
            ),
            replayed=receipt.run_id != request.run_id,
        )

    def record_failed_run(
        self,
        scope: Scope,
        run: OperationRun,
        expected_versions: Mapping[PersistedId, int | None],
        idempotency_key: str,
        *,
        error_code: ErrorCode,
    ) -> None:
        """Record an operation run that ended without an authoritative result.

        Args:
            scope: Owner and optional journey the run is scoped to.
            run: Provenance of the failed attempt, including the time it finished.
            expected_versions: Versions the operation had read when it failed, so the failure is as
                comparable as a committed run.
            idempotency_key: Key the caller used; stored for correlation only. No idempotency row is
                written, so a retry with the same key is a new attempt rather than a replay.
            error_code: Typed code the operation failed with, for example `STALE_VERSION`.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have, or the run
                identifier is already recorded outside this scope; the same not-found a read raises
                (D-06).
            RuntimeError: If this scope already holds the run identifier, or the row violates a
                constraint the scope-filtered check cannot explain. Both are defects, reported with
                fixed text so no driver message reaches a caller.
            ValueError: If the run is malformed or carries a naive timestamp.

        Notes:
            The write is its own short `BEGIN IMMEDIATE` transaction because the commit that failed
            has already been rolled back: a failed change set leaves the prior authoritative state
            intact, and this recovery row is the only thing the failure adds. Nothing here touches
            `records`, `events` or `idempotency_keys`.
        """
        _require_run(run)
        input_versions = _input_versions_json(expected_versions, {}, ())
        with write_transaction(self._engine) as connection:
            if scope.journey_id is not None and not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            _insert_operation_run(
                connection,
                scope,
                run,
                idempotency_key=idempotency_key,
                input_versions=input_versions,
                status=OperationStatus.FAILED,
                error_code=error_code,
            )

    def stored_admission(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> StoredAdmission | None:
        """Read what one replay key already reserved, before any input version is looked up.

        This is the admission path's first read and the reason a replay wins over freshness: an
        admitted key answers with the run and pins it reserved, so a start retried after the catalog
        or the source moved on cannot be re-resolved into different inputs.

        Args:
            scope: Owner and optional journey the key belongs to; the lookup is filtered on it, so
                another owner's key is simply not found.
            operation: Registered operation name the key was used with, which pins the kind.
            idempotency_key: Caller-supplied replay key.

        Returns:
            The stored receipt with the intent digest and pins its run recorded, or `None` when
            this key has reserved nothing in the scope yet. Reading writes nothing.

        Raises:
            IdempotencyConflictFailure: If the key is already used under another journey of this
                owner, which is the same conflict the commit path reports for the reuse.
            InvalidDocumentFailure: If the stored run row is missing from the scope, its
                `input_versions` document carries no admission group, or the rebuilt receipt does
                not match the stored response hash. The row was changed outside this path.

        Notes:
            This is a read of the replay guard, not a second idempotency rule. Whether a repeated
            key really describes the first request is still decided by comparing the stored intent
            digest with the one the caller's request would reserve.
        """
        with read_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, operation, idempotency_key)
            if stored is None:
                return None
            try:
                admission = _stored_admission(connection, scope, stored.run_id)
            except NotFoundFailure:
                # The key row is owner-scoped while the run it names is journey-scoped, so the same
                # key reused in another journey of the same owner resolves to a run this journey
                # cannot see. That is the conflict the commit path reports for the same reuse, never
                # a replay of another journey's work.
                raise IdempotencyConflictFailure(operation=operation) from None
            return StoredAdmission(
                receipt=_rebuild_receipt(connection, scope, stored, expected_versions=None),
                admission=admission,
            )

    def admission_of_run(self, scope: Scope, run_id: RunId) -> AnalysisAdmission:
        """Read the admission facts one reserved run recorded.

        Args:
            scope: Owner and optional journey the run is scoped to; the read is filtered on it.
            run_id: Reserved run to read.

        Returns:
            The intent digest and the exact pins the run was reserved with.

        Raises:
            NotFoundFailure: If the run is not visible in this scope, identical to a read.
            InvalidDocumentFailure: If the stored row carries no admission document.
        """
        with read_transaction(self._engine) as connection:
            return _stored_admission(connection, scope, run_id)

    def alias_admission(
        self,
        scope: Scope,
        operation: str,
        idempotency_key: str,
        run_id: RunId,
        *,
        now: datetime,
        expected: AnalysisAdmission,
    ) -> bool:
        """Record a second replay key for work that is still in flight, inside one write lock.

        Two keys that describe the same intent should share one run: a learner who reloads and
        presses again gets the work already queued instead of a second provider call. The alias row
        is written only when the run still holds the pins and intent the caller compared, and only
        while its queue row is still queued or running; both are re-read here, under the same
        `BEGIN IMMEDIATE` that writes the key row, so a run that turned terminal in between is never
        joined.

        Args:
            scope: Owner and optional journey the alias belongs to.
            operation: Registered operation name the new key is scoped to, which pins the kind.
            idempotency_key: The new caller key the alias row is written for.
            run_id: Run the caller wants to join.
            now: Instant the alias row records, from the caller's clock.
            expected: The admission facts the caller compared with its own intent.

        Returns:
            True when the alias row was written, False when the run may not be joined: it is
            terminal, invisible, or no longer records the pins and intent the caller compared.
            Nothing is written in that case, and the caller reserves its own run.

        Raises:
            IdempotencyConflictFailure: If this key was concurrently used for a different request;
                nothing is written.
            RuntimeError: If the alias row is refused by a constraint the guarded read above does
                not explain. The write lock makes a lost race impossible there, so it is a defect.
            ValueError: If `now` is naive.
        """
        with write_transaction(self._engine) as connection:
            stored = _stored_key(connection, scope, operation, idempotency_key)
            if stored is not None:
                # The key is already taken. A concurrent start with the same intent is a replay of
                # what it wrote; any other request under it is the documented conflict.
                stored_admission = _stored_admission(connection, scope, stored.run_id)
                if stored_admission.intent_hash != expected.intent_hash:
                    raise IdempotencyConflictFailure(operation=operation)
                return stored.run_id == run_id
            admission = _stored_admission(connection, scope, run_id)
            if admission != expected:
                return False
            item = _stored_work_item(connection, scope, run_id)
            if item is None or item.state not in ACTIVE_WORK_STATES:
                return False
            receipt = _rebuild_receipt(
                connection,
                scope,
                _stored_key_for_run(connection, scope, run_id),
                expected_versions=None,
            )
            _store_alias_key(
                connection,
                scope,
                operation=operation,
                idempotency_key=idempotency_key,
                request_hash_value=receipt.request_hash,
                receipt=receipt,
                now=now,
            )
            return True


def _review_analysis_version(receipt: CommitReceipt) -> tuple[str, int]:
    """Return the one gap analysis a review receipt committed, with its record version.

    Args:
        receipt: Receipt a review commit returned or a replay rebuilt from storage.

    Returns:
        The `gap:<uuid7>` identifier and the version the receipt assigned to it.

    Raises:
        InvalidDocumentFailure: If the mapping does not name exactly one gap analysis. A review
            changes one mapping, so any other shape means the idempotency or operation-run row was
            changed outside the commit path.
    """
    analyses = {
        record_id: version
        for record_id, version in receipt.record_versions.items()
        if record_id.startswith(GAP_ID_PREFIX)
    }
    if len(analyses) != 1:
        raise InvalidDocumentFailure(REVIEW_RECEIPT_MISMATCH_MESSAGE, field="record_versions")
    return next(iter(analyses.items()))


def _review_profile_version(receipt: CommitReceipt) -> tuple[str, int]:
    """Return the one candidate profile version a review receipt committed, with its version.

    Args:
        receipt: Receipt a review commit returned or a replay rebuilt from storage.

    Returns:
        The `profile:<uuid7>` identifier and the version the receipt assigned to it.

    Raises:
        InvalidDocumentFailure: If the mapping does not name exactly one profile version. A review
            writes exactly the one profile version that carries the learner's correction.
    """
    profiles = {
        record_id: version
        for record_id, version in receipt.record_versions.items()
        if record_id.startswith(PROFILE_ID_PREFIX)
    }
    if len(profiles) != 1:
        raise InvalidDocumentFailure(REVIEW_RECEIPT_MISMATCH_MESSAGE, field="record_versions")
    return next(iter(profiles.items()))


def _require_review_request(request: ReviewCommitRequest) -> None:
    """Reject a review request that cannot describe one committed review.

    Args:
        request: Candidate review request.

    Raises:
        ValueError: If the two records share an identifier, an expected version is not a positive
            integer or `None`, a timestamp is naive, or the analysis records no review decision.
            Each case is a caller defect: writing an undecided analysis under the review operation
            would store a proposal as if the learner had decided it.
    """
    if request.analysis.id == request.profile.id:
        raise ValueError(
            "a review writes one gap analysis and one profile version; the two identifiers must "
            "differ, because one record cannot be both"
        )
    if isinstance(request.expected_analysis_version, bool) or request.expected_analysis_version < 1:
        raise ValueError(
            "a review states the positive analysis version the learner reviewed; a review never "
            "asserts that no analysis exists yet"
        )
    expected_profile = request.expected_profile_version
    profile_version_is_invalid = expected_profile is not None and (
        isinstance(expected_profile, bool) or expected_profile < 1
    )
    if profile_version_is_invalid:
        raise ValueError(
            "a review expects a positive profile version, or None when it asserts no profile "
            "version exists yet"
        )
    if request.started_at.utcoffset() is None or request.finished_at.utcoffset() is None:
        raise ValueError("a review's operation times must be timezone-aware")
    if request.analysis.review_status.value not in DECIDED_REVIEW_STATUSES:
        raise ValueError(UNDECIDED_REVIEW_MESSAGE)


def _single_committed_source(receipt: CommitReceipt) -> tuple[str, int]:
    """Return the one source identifier a receipt committed, with its record version.

    Args:
        receipt: Receipt a commit returned or a replay rebuilt from storage.

    Returns:
        The `source:<uuid7>` identifier and the version the receipt assigned to it.

    Raises:
        InvalidDocumentFailure: If the mapping does not name exactly one source record. A source
            commit writes one snapshot, so any other shape means the idempotency or operation-run
            row was changed outside the commit path.

    Notes:
        A receipt for some other operation may legitimately carry no source at all; this helper is
        only called by the captured-source methods, where exactly one is the documented shape.
    """
    source_versions = {
        record_id: version
        for record_id, version in receipt.record_versions.items()
        if record_id.startswith(SOURCE_ID_PREFIX)
    }
    if len(source_versions) != 1:
        raise InvalidDocumentFailure(SOURCE_RECEIPT_MISMATCH_MESSAGE, field="record_versions")
    return next(iter(source_versions.items()))


def _captured_source_payload(payload: StrictModel, *, record_id: str) -> CapturedSourceRecord:
    """Narrow one decoded record payload to the captured-source document.

    Args:
        payload: Payload the store decoded through the model registered for the stored type.
        record_id: Record the payload belongs to, already visible in the caller's scope.

    Returns:
        The captured-source document, unchanged.

    Raises:
        InvalidDocumentFailure: If the payload is another record type's model. A record's stored
            type and its document cannot disagree on the commit path; if they do, the row was
            changed outside this module.
    """
    if not isinstance(payload, CapturedSourceRecord):
        raise InvalidDocumentFailure(
            "the committed record is not a captured source document",
            record_id=record_id,
            field="payload",
        )
    return payload


def _require_well_formed(
    change_set: ChangeSet, expected_versions: Mapping[PersistedId, int | None]
) -> None:
    """Reject a change set that cannot describe one commit.

    Args:
        change_set: Candidate change set.
        expected_versions: Candidate expected-version mapping.

    Raises:
        ValueError: If the run is malformed, the record or event identifiers repeat, a written
            record has no expected version, or an expected version is neither `None` nor positive.
            Each case is a caller defect: guessing which of two versions a caller meant would write
            state no operation asked for.

    Notes:
        Versions of records the operation only read are allowed in `expected_versions`; they are
        part of the request the key is bound to even when the commit does not write them.
    """
    _require_run(change_set.run)
    record_ids = [change.record_id for change in change_set.records]
    if len(set(record_ids)) != len(record_ids):
        raise ValueError("a change set writes each record once; two changes share an identifier")
    event_ids = [event.event_id for event in change_set.events]
    if len(set(event_ids)) != len(event_ids):
        raise ValueError("a change set appends each event once; two events share an identifier")
    for change in change_set.records:
        if change.record_id not in expected_versions:
            raise ValueError(
                f"expected_versions must state the version of every written record; "
                f"{change.record_id} is missing"
            )
    for record_id, version in expected_versions.items():
        if version is not None and version < 1:
            raise ValueError(
                f"expected_versions[{record_id}] must be a positive record version, or None to "
                "assert the record does not exist yet"
            )
    _require_journey_projection(change_set)


def _require_journey_projection(change_set: ChangeSet) -> None:
    """Reject a journey projection that cannot describe one `journeys` row.

    Args:
        change_set: Candidate change set.

    Raises:
        ValueError: If a projection accompanies anything other than exactly one `Journey` record
            version, that record's identifier disagrees with the payload, or the projection's
            status, title or timestamp is unusable. Each case is a caller defect: writing a
            projection that names another journey, or has no title, would put a row in the read
            model that the authoritative record does not explain.
    """
    projection = change_set.journey_projection
    if projection is None:
        return
    journeys = [change for change in change_set.records if isinstance(change.payload, Journey)]
    if len(journeys) != 1:
        raise ValueError(
            "a journey projection accompanies exactly one Journey record version; this change set "
            f"writes {len(journeys)}"
        )
    journey_change = journeys[0]
    payload = journey_change.payload
    if not isinstance(payload, Journey) or payload.id != journey_change.record_id:
        # Narrowing for the checker and the rule itself: the projection's primary key is the record
        # identifier, so a payload naming another journey would write a row nothing points at.
        raise ValueError(
            "a journey projection's Journey record must carry the identifier the change set writes"
        )
    if not projection.status.strip():
        raise ValueError("a journey projection needs a non-blank status")
    if not projection.title.strip():
        raise ValueError("a journey projection needs a non-blank title")
    if projection.updated_at.utcoffset() is None:
        raise ValueError("a journey projection needs a timezone-aware updated_at")


def _require_admission(change_set: ChangeSet) -> None:
    """Reject an admission change set that cannot describe one reserved run.

    Args:
        change_set: Change set carrying a queue membership.

    Raises:
        ValueError: If the membership names another run than the change set's own, carries no pin
            or a blank intent digest, or is written beside a record version or an event. Each case
            is a caller defect: admission reserves work and produces no authoritative result, so a
            change set that also writes records would report a result nobody computed.
    """
    membership = change_set.analysis_work_item
    if membership is None:
        return
    if membership.item.run_id != change_set.run.run_id:
        raise ValueError(
            "an admission change set writes the queue membership of its own run; a membership that "
            "names another run would queue work whose pins live in a row it does not point at"
        )
    if not membership.intent_hash.strip():
        raise ValueError("an admission records the non-blank digest of the intent it reserves")
    if not membership.inputs:
        raise ValueError(
            "an admission pins at least one saved input; work with no pin would read whatever the "
            "store happens to hold when a worker starts it"
        )
    if change_set.records or change_set.events or change_set.journey_projection is not None:
        raise ValueError(
            "an admission reserves work and writes no record version, no event and no journey "
            "projection; the authoritative result is written later by the operation itself"
        )
    if change_set.run_status is OperationStatus.FAILED:
        raise ValueError(
            "an admission reserves a run that is still queued; a failed status belongs to the "
            "recovery write, not to the reservation"
        )


def _write_analysis_work_item(
    connection: Connection,
    run: OperationRun,
    membership: AnalysisWorkItemWrite,
) -> None:
    """Insert one queue membership after the reserved run it names, in the caller's transaction.

    Args:
        connection: Connection inside the commit's write transaction.
        run: The reserved run the membership names; it is already inserted.
        membership: Validated registry row to write.

    Raises:
        NotFoundFailure: If the row's owner or journey is not visible in this transaction, which
            would mean the reservation was authorised for a scope the registry cannot store.
        RuntimeError: If the insert violates a constraint the guarded read does not explain. The
            write lock makes a lost race impossible, so it is a defect (D-06).
    """
    write_work_item(connection, membership.item, now=run.finished_at)


def _stored_admission(connection: Connection, scope: Scope, run_id: str) -> AnalysisAdmission:
    """Read and decode the admission group one reserved run recorded, inside a transaction.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner and optional journey the run is scoped to; the read is filtered on it.
        run_id: Reserved run to read.

    Returns:
        The intent digest and the exact pins the run was reserved with.

    Raises:
        NotFoundFailure: If the run is not visible in this scope, identical to a read.
        InvalidDocumentFailure: If the stored document carries no admission group, or the group
            does not decode. A run this path did not reserve has nothing to replay.
    """
    statement = select(OPERATION_RUNS.c.input_versions).where(
        OPERATION_RUNS.c.run_id == run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    )
    if scope.journey_id is not None:
        statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
    row = connection.execute(statement).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return _decode_admission(row[0])


def _stored_key_for_run(connection: Connection, scope: Scope, run_id: str) -> _StoredKey:
    """Read the replay key row a reserved run was committed under.

    Args:
        connection: Connection inside the alias write transaction.
        scope: Owner the key is scoped to; the read is filtered on it, and the run it names is then
            proved to be visible in the caller's journey by `_rebuild_receipt`.
        run_id: Run the alias is written for.

    Returns:
        The key row the run was reserved under, so the alias records the same request hash and the
        same response hash: the two keys are aliases of one request.

    Raises:
        NotFoundFailure: If no key row of this owner names the run.
        InvalidDocumentFailure: If the stored hash or run identifier is not non-blank text.
    """
    statement = select(
        IDEMPOTENCY_KEYS.c.request_hash,
        IDEMPOTENCY_KEYS.c.run_id,
        IDEMPOTENCY_KEYS.c.response_hash,
    ).where(
        IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
        IDEMPOTENCY_KEYS.c.run_id == run_id,
    )
    row = connection.execute(statement.limit(1)).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return _StoredKey(
        request_hash=_require_text(row[0], field="request_hash"),
        run_id=_require_text(row[1], field="run_id"),
        response_hash=(None if row[2] is None else _require_text(row[2], field="response_hash")),
    )


def _stored_work_item(connection: Connection, scope: Scope, run_id: str) -> AnalysisWorkItem | None:
    """Read the queue membership one run was admitted for, inside a transaction.

    Args:
        connection: Connection inside the alias write transaction.
        scope: Owner and optional journey the row is scoped to; the read is filtered on it.
        run_id: Run the membership names.

    Returns:
        The decoded row, or `None` when this scope holds none for the run. A missing membership is
        a candidate this call declines to join rather than a failure, because the caller still has
        its own reservation to make.

    Raises:
        InvalidDocumentFailure: If a stored column cannot be decoded.
    """
    statement = (
        select(ANALYSIS_WORK_ITEMS)
        .where(
            ANALYSIS_WORK_ITEMS.c.owner_id == scope.owner_id,
            ANALYSIS_WORK_ITEMS.c.run_id == run_id,
        )
        .limit(1)
    )
    if scope.journey_id is not None:
        statement = statement.where(ANALYSIS_WORK_ITEMS.c.journey_id == scope.journey_id)
    row = connection.execute(statement).one_or_none()
    return None if row is None else decoded_work_item(row)


def _store_alias_key(
    connection: Connection,
    scope: Scope,
    *,
    operation: str,
    idempotency_key: str,
    request_hash_value: str,
    receipt: CommitReceipt,
    now: datetime,
) -> None:
    """Insert the second replay key that points at work already in flight.

    The alias row carries the same request hash and response hash as the key that made the
    reservation, so either key replays the same receipt, and it records the caller's own instant
    because it is a real row someone wrote now.

    Args:
        connection: Connection inside the alias write transaction.
        scope: Owner the key is scoped to; part of the key.
        operation: Registered operation name the new key is used with.
        idempotency_key: The new caller key.
        request_hash_value: Request hash the joined run recorded.
        receipt: Receipt of the joined run, whose hash is stored as `response_hash`.
        now: Instant the alias row records, from the caller's clock.

    Raises:
        ValueError: If `now` is naive.
        RuntimeError: If the insert violates a constraint. The guarded lookup under the same write
            lock makes a duplicate impossible, so it is a defect rather than a lost race.
    """
    try:
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=scope.owner_id,
                operation=operation,
                key=idempotency_key,
                request_hash=request_hash_value,
                run_id=receipt.run_id,
                response_hash=payload_content_hash(_response_document(receipt, operation)),
                created_at=_timestamp_text(now),
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            "the alias key row collided inside BEGIN IMMEDIATE; the write lock should have made "
            "the guarded lookup the only decision about this key"
        ) from error


def _admission_mismatch(*, field: str) -> InvalidDocumentFailure:
    """Build the failure for a run that carries no decodable admission document.

    Args:
        field: Column that failed the check, an allowlisted detail value.

    Returns:
        A document-integrity failure with fixed safe text and no stored value in it.
    """
    return InvalidDocumentFailure(STORED_ADMISSION_MESSAGE, field=field)


def _require_run(run: OperationRun) -> None:
    """Reject an operation run that cannot be stored.

    Args:
        run: Candidate operation-run provenance.

    Raises:
        ValueError: If the run identifier or operation name is blank, the timestamps are naive or
            the duration is negative. Every case is a caller defect rather than a domain outcome
            (D-06), and a naive timestamp would compare as local time on one machine.
    """
    if not run.run_id.strip():
        raise ValueError("a committed operation run needs a non-blank run identifier")
    if not run.operation.strip():
        raise ValueError("a committed operation run needs a non-blank operation name")
    if run.duration_ms is not None and run.duration_ms < 0:
        raise ValueError("duration_ms must be a non-negative count of milliseconds")
    _require_output_schema(run)
    if run.started_at.utcoffset() is None or run.finished_at.utcoffset() is None:
        raise ValueError("started_at and finished_at must carry a timezone")
    if run.usage is not None:
        # A float or a non-string key would make the stored figures unhashable later; refuse it at
        # the boundary exactly as the journal refuses an uncanonical payload.
        payload_content_hash(dict(run.usage))


def _require_output_schema(run: OperationRun) -> None:
    """Reject output-schema provenance that cannot identify a versioned document.

    Args:
        run: Candidate operation-run provenance.

    Raises:
        ValueError: If only one of the schema name and version is set, the name is blank, or the
            version is not positive. Each case is a caller defect: a run that half-states the
            document it was validated against cannot be audited, and `0` is not a schema version.

    Notes:
        The two columns are nullable and carry no table-level CHECK, because SQLite can only add a
        constraint to `operation_runs` by rebuilding the table, and `0004_i1_records` must not
        rewrite the I0 rows. The rule therefore lives here, on the one path that writes a run row.
    """
    name = run.output_schema_name
    version = run.output_schema_version
    if name is None and version is None:
        return
    if name is None or version is None:
        raise ValueError(
            "output_schema_name and output_schema_version state the validated document together or "
            "not at all"
        )
    if not name.strip():
        raise ValueError("output_schema_name must be a non-blank schema name")
    if version < 1:
        raise ValueError("output_schema_version must be a positive schema version")


def _normalised_request(
    scope: Scope,
    change_set: ChangeSet,
    expected_versions: Mapping[PersistedId, int | None],
) -> dict[str, object]:
    """Build the canonical-JSON-ready document the request hash covers.

    Args:
        scope: Owner and optional journey the request is made in.
        change_set: Change set to normalise.
        expected_versions: Expected version per record.

    Returns:
        A plain mapping of JSON primitives: the scope, the operation, the record changes in order,
        the event changes in order and the expected versions. The document is described in the
        module docstring; it excludes the run identifier, the timestamps and the idempotency key,
        so a retry replays, and includes the scope so two scopes never share a receipt.

    Raises:
        InvalidDocumentFailure: If a payload's model has no registered record type, or a value is
            not representable as canonical JSON.
    """
    document: dict[str, object] = {
        "events": [
            {
                "aggregate_id": event.aggregate_id,
                "aggregate_type": event.aggregate_type,
                "aggregate_version": event.aggregate_version,
                "event_id": event.event_id,
                "event_type": event.event_type.value,
                "payload": dict(event.payload),
            }
            for event in change_set.events
        ],
        "expected_versions": dict(expected_versions),
        "operation": change_set.run.operation,
        "records": [
            {
                "payload": change.payload.model_dump(mode="json"),
                "record_id": change.record_id,
                "record_type": record_type_of(change.payload).value,
            }
            for change in change_set.records
        ],
        "scope": {"journey_id": scope.journey_id, "owner_id": scope.owner_id},
    }
    projection = change_set.journey_projection
    if projection is not None:
        # The status and title are the two journey facts the authoritative record does not carry,
        # so they belong to the request: two creates that differ only in title must not share a
        # receipt. `updated_at` is a caller timestamp like the run's and stays out of the document,
        # which is what lets a retry with a fresh clock still replay. The key is added only when a
        # projection is present, so every request that has no journey hashes exactly as before.
        document["journey_projection"] = {"status": projection.status, "title": projection.title}
    return document


def _stored_key(
    connection: Connection, scope: Scope, operation: str, idempotency_key: str
) -> _StoredKey | None:
    """Read the idempotency row for one `(owner, operation, key)`, inside the caller's transaction.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner the key is scoped to; the lookup is filtered on it, so a key of another
            owner is simply not found and never replayed.
        operation: Operation name the key was used with.
        idempotency_key: Caller-supplied key.

    Returns:
        The decoded row, or `None` when this key has not committed here before.

    Raises:
        InvalidDocumentFailure: If the stored hash or run identifier is not non-blank text; a row
            written by hand is refused rather than treated as a replay.
    """
    statement = select(
        IDEMPOTENCY_KEYS.c.request_hash,
        IDEMPOTENCY_KEYS.c.run_id,
        IDEMPOTENCY_KEYS.c.response_hash,
    ).where(
        IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
        IDEMPOTENCY_KEYS.c.operation == operation,
        IDEMPOTENCY_KEYS.c.key == idempotency_key,
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        return None
    return _StoredKey(
        request_hash=_require_text(row[0], field="request_hash"),
        run_id=_require_text(row[1], field="run_id"),
        response_hash=(None if row[2] is None else _require_text(row[2], field="response_hash")),
    )


def _replayed_receipt(
    connection: Connection,
    scope: Scope,
    stored: _StoredKey,
    request_hash_value: str,
    expected_versions: Mapping[PersistedId, int | None],
) -> CommitReceipt:
    """Rebuild the stored receipt for a repeated request without writing anything.

    Args:
        connection: Connection inside the commit's write transaction; this path runs no statement
            that writes.
        scope: Owner and optional journey the replay is bound to.
        stored: The idempotency row found for the key.
        request_hash_value: Hash of the request the caller sent now.
        expected_versions: Versions the caller sent now, compared with the stored run.

    Returns:
        The stored receipt, equal to the receipt the original commit returned.

    Raises:
        IdempotencyConflictFailure: If the key's stored hash differs from this request's hash; the
            key was reused for a different change set and nothing is written.
        InvalidDocumentFailure: If the stored operation run is missing from this scope, its
            `input_versions` JSON is malformed, its recorded expected versions differ from the
            request, or the rebuilt receipt does not match the stored response hash.

    Notes:
        The request-hash comparison is what decides replay versus conflict, and it stays here so no
        other caller can answer that question. `_rebuild_receipt` holds the scope-filtered read and
        the response-hash verification both entry points share; the version checks are deliberately
        skipped, because the stored receipt *is* the answer the original commit gave even if the
        record has been superseded since.
    """
    if stored.request_hash != request_hash_value:
        raise IdempotencyConflictFailure(operation=_operation_of(scope, connection, stored))
    return _rebuild_receipt(connection, scope, stored, expected_versions=expected_versions)


def _rebuild_receipt(
    connection: Connection,
    scope: Scope,
    stored: _StoredKey,
    *,
    expected_versions: Mapping[PersistedId, int | None] | None,
) -> CommitReceipt:
    """Rebuild one stored receipt from its run row and verify its response hash.

    Args:
        connection: Open connection; this function runs no statement that writes.
        scope: Owner and optional journey the receipt is bound to; the run read is filtered on it.
        stored: The idempotency row found for the key.
        expected_versions: Versions the caller sent now, compared with the run's recorded input, or
            `None` when the caller only needs the committed identifiers and holds no request to
            compare yet.

    Returns:
        The receipt the original commit returned: run identifier, request hash, committed record
        versions and event identifiers.

    Raises:
        InvalidDocumentFailure: If the stored operation run is missing from this scope, its
            `input_versions` JSON is malformed, its recorded expected versions differ from the one
            supplied, or the rebuilt receipt does not match the stored response hash.
    """
    statement = select(
        OPERATION_RUNS.c.operation,
        OPERATION_RUNS.c.input_versions,
    ).where(
        OPERATION_RUNS.c.run_id == stored.run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    )
    if scope.journey_id is not None:
        # A journey-bound scope sees only its own runs; the run of another journey is not found.
        statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
    row = connection.execute(statement).one_or_none()
    if row is None:
        raise _receipt_mismatch(field="run_id")
    operation = _require_text(row[0], field="operation")
    stored_expected, committed, event_ids = _decode_input_versions(row[1])
    if expected_versions is not None and stored_expected != dict(expected_versions):
        raise _receipt_mismatch(field="input_versions")
    receipt = CommitReceipt(
        run_id=stored.run_id,
        request_hash=stored.request_hash,
        record_versions=MappingProxyType(committed),
        event_ids=event_ids,
    )
    if stored.response_hash != payload_content_hash(_response_document(receipt, operation)):
        raise _receipt_mismatch(field="response_hash")
    return receipt


def _operation_of(scope: Scope, connection: Connection, stored: _StoredKey) -> str:
    """Return the operation name a conflicting key was used with.

    Args:
        scope: Owner the key is scoped to; part of the lookup.
        connection: Connection inside the commit's write transaction.
        stored: The idempotency row whose hash did not match.

    Returns:
        The operation name stored on the run the row names, or `"unknown"` when the run is no longer
        visible. Only an operation name — an engine vocabulary value — reaches the failure details.

    Notes:
        The lookup is scope-filtered like every other read, so a run outside the caller's scope
        cannot add its operation name to the failure.
    """
    statement = select(OPERATION_RUNS.c.operation).where(
        OPERATION_RUNS.c.run_id == stored.run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    )
    if scope.journey_id is not None:
        statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
    row = connection.execute(statement).one_or_none()
    return "unknown" if row is None else _require_text(row[0], field="operation")


def _receipt_mismatch(*, field: str) -> InvalidDocumentFailure:
    """Build the failure for a stored receipt that no longer matches the commit path.

    Args:
        field: Stored column that failed the check, an allowlisted detail value.

    Returns:
        A document-integrity failure with the fixed safe message and no stored text in it.
    """
    return InvalidDocumentFailure(RECEIPT_MISMATCH_MESSAGE, field=field)


def _plan_records(
    connection: Connection,
    scope: Scope,
    changes: tuple[RecordChange, ...],
    expected_versions: Mapping[PersistedId, int | None],
) -> tuple[_PlannedWrite, ...]:
    """Check every expected version and decide each new version before the first insert.

    Args:
        connection: Connection inside the commit's write transaction, already holding the write
            lock, so no other writer can insert between this check and the insert.
        scope: Owner and optional journey the caller is authorised for.
        changes: Record changes to write.
        expected_versions: Expected version per written record.

    Returns:
        One planned write per change, in the supplied order.

    Raises:
        ConflictFailure: `STALE_VERSION` if a stored version differs from the expected one, or if a
            create request arrives for a record that already exists. Nothing is written: the plan is
            built before the first insert, and the raise also rolls the transaction back.
        NotFoundFailure: If a create request names an identifier another owner already holds; the
            same failure a foreign read raises, so no existence oracle is added.
        InvalidDocumentFailure: If a payload's model has no registered record type, the record's
            committed versions use another type already, or the change set would append a second
            version of a record type that has exactly one (`require_single_version`).
    """
    planned: list[_PlannedWrite] = []
    for change in changes:
        expected = expected_versions[change.record_id]
        record_type = record_type_of(change.payload).value
        current = _current_record(connection, scope, change.record_id)
        if current is None:
            if expected is not None:
                raise ConflictFailure(expected_version=expected, actual_version=0)
            if _record_id_exists(connection, change.record_id):
                # The identifier belongs to a scope this caller cannot see: the same not-found a
                # foreign read raises, never a distinct failure.
                raise NotFoundFailure()
            planned.append(
                _PlannedWrite(
                    change=change,
                    record_type=record_type,
                    previous_version=None,
                    new_version=1,
                )
            )
            continue
        current_version, current_type = current
        if current_type != record_type:
            # A record is one thing for its whole life: letting version 2 claim another contract
            # would make read(version=1) and read(version=2) disagree about its type.
            raise InvalidDocumentFailure(
                "a record cannot change its record type between versions",
                record_id=change.record_id,
                field="record_type",
            )
        if expected is None:
            raise ConflictFailure(expected_version=0, actual_version=current_version)
        if expected != current_version:
            raise ConflictFailure(expected_version=expected, actual_version=current_version)
        # Only now, with the caller's expectation matching what is stored, is a second version a
        # statement about the record's kind rather than a stale read. A captured source has one
        # immutable version; every other record type keeps its history.
        require_single_version(record_type, change.record_id, stored_version=current_version)
        planned.append(
            _PlannedWrite(
                change=change,
                record_type=record_type,
                previous_version=current_version,
                new_version=current_version + 1,
            )
        )
    return tuple(planned)


def _write_change_set(
    connection: Connection,
    scope: Scope,
    change_set: ChangeSet,
    planned: tuple[_PlannedWrite, ...],
    expected_versions: Mapping[PersistedId, int | None],
    idempotency_key: str,
    request_hash_value: str,
) -> CommitReceipt:
    """Write the planned records, the events, the key row and the run row, then receipt them.

    Args:
        connection: Connection inside the commit's write transaction; every statement below runs on
            it and the transaction commits once, after this function returns.
        scope: Owner and optional journey every row is written with.
        change_set: The change set being committed.
        planned: Record versions decided by the version check.
        expected_versions: Version the operation read per record; stored on the run row as the
            column's documented input mapping.
        idempotency_key: Caller-supplied replay key.
        request_hash_value: Hash of the request, stored on the idempotency row.

    Returns:
        The receipt of the committed change set.

    Raises:
        DuplicateEventFailure: If an event identifier is already journaled; the caller's transaction
            rolls the whole change set back.
        NotFoundFailure: If the run identifier is already recorded outside the caller's scope. The
            collision is the same not-found an unknown run identifier raises, and the whole change
            set is rolled back.
        ActiveJourneyConflict: If the change set creates an active journey for an account that
            already has one. The check runs inside this transaction and nothing is written.
        RuntimeError: If this scope already holds the run identifier, the idempotency row collides
            inside `BEGIN IMMEDIATE`, the journey projection update touches no row, or a row
            violates another constraint. The write lock makes these impossible on the normal path,
            so each is a defect rather than a domain outcome (D-06).
        ValueError: If the change set carries a queue membership that cannot describe one reserved
            run; see `_require_admission`.
    """
    projection = change_set.journey_projection
    if projection is not None:
        # The one-active-journey rule is checked here, not by the route: this is the only place the
        # check shares the `BEGIN IMMEDIATE` write lock with the insert it guards, so two creates
        # cannot both read "no active journey" and both write one. The partial unique index is the
        # backstop; a raise here rolls back the whole change set, so the account keeps exactly the
        # journey it had.
        _require_single_active_journey(connection, scope, planned, projection)
    written_at = change_set.run.finished_at
    committed_versions: dict[PersistedId, int] = {}
    for write in planned:
        _insert_record(connection, scope, write, written_at)
        committed_versions[write.change.record_id] = write.new_version
    event_ids: list[str] = []
    for event in change_set.events:
        stored = append(
            connection,
            scope,
            NewEvent(
                event_id=event.event_id,
                event_type=event.event_type,
                aggregate_type=event.aggregate_type,
                aggregate_id=event.aggregate_id,
                payload=event.payload,
                aggregate_version=event.aggregate_version,
                # The event is correlated with the run by the commit path, so an event can never
                # claim another operation's run.
                operation_run_id=change_set.run.run_id,
            ),
            occurred_at=written_at,
        )
        event_ids.append(stored.event_id)
    if projection is not None:
        # The projection row is written after the record version it describes and before the
        # receipt, so the row a shell reads can never name a version the records table does not
        # hold, and a replay (which returns above, before this point) never rewrites it.
        _write_journey_projection(connection, scope, planned, projection)
    receipt = CommitReceipt(
        run_id=change_set.run.run_id,
        request_hash=request_hash_value,
        record_versions=MappingProxyType(committed_versions),
        event_ids=tuple(event_ids),
    )
    _store_key(
        connection,
        scope,
        change_set.run,
        idempotency_key,
        request_hash_value,
        receipt,
    )
    input_versions = _input_versions_json(
        expected_versions=expected_versions,
        committed=committed_versions,
        event_ids=tuple(event_ids),
    )
    membership = change_set.analysis_work_item
    if membership is not None:
        # The fourth group is added only for an admission, so every other run's document keeps
        # exactly the shape it had before admission existed. The pins are stored rather than
        # re-derived, which is what lets a repeated key answer after a source moved on.
        input_versions[_ADMISSION_KEY] = _admission_document(
            AnalysisAdmission(intent_hash=membership.intent_hash, inputs=membership.inputs)
        )
    _insert_operation_run(
        connection,
        scope,
        change_set.run,
        idempotency_key=idempotency_key,
        input_versions=input_versions,
        status=change_set.run_status,
        error_code=None,
    )
    if membership is not None:
        # The queue row is written after the run row it names and before the transaction commits,
        # so a key can never resolve to work that was not queued and a queue row can never point at
        # a run that does not exist. A replay returns above, before this point, so it rewrites
        # nothing.
        _write_analysis_work_item(connection, change_set.run, membership)
    return receipt


def _insert_record(
    connection: Connection, scope: Scope, write: _PlannedWrite, written_at: datetime
) -> None:
    """Insert one record version and point the previous version at it.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner and optional journey the row is written with; never the payload's values.
        write: Planned record version.
        written_at: Commit timestamp from the caller's clock; must be timezone-aware.

    Raises:
        ValueError: If `written_at` is naive.

    Notes:
        The new row is inserted first and the previous row's `superseded_by` is written second: the
        schema's check constraint requires the pointer to be greater than the version it sits on,
        so the order is fixed by the constraint rather than by preference.
    """
    payload_value = write.change.payload.model_dump(mode="json")
    connection.execute(
        insert(RECORDS).values(
            record_id=write.change.record_id,
            version=write.new_version,
            record_type=write.record_type,
            schema_version=_schema_version(write.change.payload),
            owner_id=scope.owner_id,
            journey_id=scope.journey_id,
            payload=payload_value,
            content_hash=payload_content_hash(payload_value),
            created_at=_timestamp_text(written_at),
            superseded_by=None,
        )
    )
    if write.previous_version is not None:
        _mark_superseded(
            connection,
            scope,
            write.change.record_id,
            previous_version=write.previous_version,
            new_version=write.new_version,
        )


def _require_single_active_journey(
    connection: Connection,
    scope: Scope,
    planned: tuple[_PlannedWrite, ...],
    projection: JourneyProjectionWrite,
) -> None:
    """Refuse a second active journey for one account inside the commit's write transaction.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`, so the answer cannot change before the row
            it guards is written.
        scope: Owner the journey is created for; the lookup is filtered on it.
        planned: Record versions the change set will write.
        projection: The `journeys` row that accompanies the journey record.

    Raises:
        ActiveJourneyConflict: If the change set creates an active journey and this owner already
            has one. Only a create can collide: an update rewrites the row that is already the
            account's journey, and a journey stored with any other status is deliberately outside
            the rule (archive and reactivation are later work).
    """
    write = _projected_journey(planned)
    if write.previous_version is not None or projection.status != ACTIVE_JOURNEY_STATUS:
        return
    if _active_journey_exists(connection, scope):
        raise ActiveJourneyConflict()


def _active_journey_exists(connection: Connection, scope: Scope) -> bool:
    """Report whether the scope's owner already holds an active journey row.

    Args:
        connection: Open connection inside the transaction that would write the new row.
        scope: Owner to look for; the statement is filtered on it and selects no other column.

    Returns:
        True when at least one `journeys` row of this owner has the active status.
    """
    statement = (
        select(JOURNEYS.c.journey_id)
        .where(
            JOURNEYS.c.owner_id == scope.owner_id,
            JOURNEYS.c.status == ACTIVE_JOURNEY_STATUS,
        )
        .limit(1)
    )
    return connection.execute(statement).scalar_one_or_none() is not None


def _projected_journey(planned: tuple[_PlannedWrite, ...]) -> _PlannedWrite:
    """Return the one planned write a journey projection describes.

    Args:
        planned: Record versions the change set will write; `_require_journey_projection` has
            already refused a change set with anything but one `Journey` among them.

    Returns:
        The planned write of the authoritative `Journey` record.

    Raises:
        ValueError: If no planned write carries a `Journey` payload, which means the change set was
            not validated by `request_hash` first.
    """
    for write in planned:
        if isinstance(write.change.payload, Journey):
            return write
    raise ValueError("a journey projection needs the Journey record version it describes")


def _write_journey_projection(
    connection: Connection,
    scope: Scope,
    planned: tuple[_PlannedWrite, ...],
    projection: JourneyProjectionWrite,
) -> None:
    """Insert or update the `journeys` read model row of one journey record version.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner the row belongs to; the owner column is written from here and the update is
            filtered on it.
        planned: Record versions the change set writes. The journey's own planned write supplies the
            identifier, the version and the constraints the row is derived from.
        projection: Status, title and change time the record does not carry.

    Raises:
        InvalidDocumentFailure: If a record without declared hours has no uniform positive
            whole-week budget to project. The exception rolls back the transaction.
        ActiveJourneyConflict: If the insert is refused by `uq_journeys_one_active`, which is the
            backstop behind `_require_single_active_journey`.
        RuntimeError: If the insert violates another constraint, or the update touched no row; both
            mean the projection and the record have drifted, which the commit path never allows.

    Notes:
        The row is derived from the validated `Journey` payload plus the caller's status, title and
        timestamp. Request JSON never reaches this function, so a caller cannot store a `journeys`
        row that disagrees with the authoritative record.
    """
    write = _projected_journey(planned)
    payload = write.change.payload
    if not isinstance(payload, Journey):
        raise ValueError("a journey projection needs the Journey record version it describes")
    values = _journey_projection_row(scope, write, payload, projection)
    if write.previous_version is None:
        try:
            connection.execute(insert(JOURNEYS).values(**values))
        except IntegrityError as error:
            # A partial unique index violation is the race losing after the service already found no
            # active journey. Re-reading the predicate decides whether that is what happened; any
            # other refused constraint is a defect, and neither case leaks driver text.
            if _active_journey_exists(connection, scope):
                raise ActiveJourneyConflict() from error
            raise RuntimeError(JOURNEY_INSERT_DEFECT_MESSAGE) from error
        return
    updated = {
        column: value
        for column, value in values.items()
        if column not in {"journey_id", "owner_id"}
    }
    result = connection.execute(
        update(JOURNEYS)
        .where(
            JOURNEYS.c.journey_id == write.change.record_id,
            JOURNEYS.c.owner_id == scope.owner_id,
        )
        .values(**updated)
    )
    if result.rowcount != 1:
        raise RuntimeError(JOURNEY_UPDATE_DEFECT_MESSAGE)


def _journey_projection_row(
    scope: Scope,
    write: _PlannedWrite,
    journey: Journey,
    projection: JourneyProjectionWrite,
) -> dict[str, object]:
    """Build the column values of one `journeys` row from the committed record and the projection.

    Args:
        scope: Owner the row is written with; never a payload value.
        write: Planned record version of the journey, which supplies the identifier and version.
        journey: Validated authoritative record; supplies mode, deadline and capacity.
        projection: Status, title and change time.

    Returns:
        Column name to value, with minutes kept as exact integers and the deadline as ISO-8601 text
        like every other stored date.

    Raises:
        InvalidDocumentFailure: If the declared hours are absent and the capacity does not give
            one uniform positive whole-week budget.
    """
    capacity = journey.constraints.week_capacity_minutes
    target_date = journey.constraints.target_date
    return {
        "journey_id": write.change.record_id,
        "owner_id": scope.owner_id,
        "mode": journey.constraints.mode.value,
        "status": projection.status,
        "title": projection.title,
        "target_date": None if target_date is None else target_date.isoformat(),
        "hours_per_week": (
            journey.declared_hours_per_week
            if journey.declared_hours_per_week is not None
            else _hours_per_week(capacity, journey.id)
        ),
        "capacity_minutes": list(capacity),
        "updated_at": _timestamp_text(projection.updated_at),
        "version": write.new_version,
    }


def _hours_per_week(capacity: tuple[int, ...], journey_id: str) -> int:
    """Derive the declared weekly hours the projection stores from the record's exact minutes.

    Args:
        capacity: The record's `week_capacity_minutes`, first week first.
        journey_id: Journey being projected, reported in the failure details.

    Returns:
        The whole number of hours one week's capacity is, which the form supplied and the record
        froze as minutes.

    Raises:
        InvalidDocumentFailure: If an entry is not the same as the first or is not a whole number of
            hours. A capacity that varied per week, or held a fraction of an hour, has no single
            `hours_per_week` the read model could state, and rounding one would report time the
            schedule cannot spend.
    """
    weekly = capacity[0]
    if weekly <= 0 or weekly % MINUTES_PER_HOUR != 0 or any(entry != weekly for entry in capacity):
        raise InvalidDocumentFailure(
            "the journey week_capacity_minutes is not one uniform whole number of hours per week, "
            "so the journeys read model has no hours_per_week to state",
            record_id=journey_id,
            field="week_capacity_minutes",
        )
    return weekly // MINUTES_PER_HOUR


def _store_key(
    connection: Connection,
    scope: Scope,
    run: OperationRun,
    idempotency_key: str,
    request_hash_value: str,
    receipt: CommitReceipt,
) -> None:
    """Insert the idempotency row that makes this request replayable.

    Args:
        connection: Connection inside the commit's write transaction.
        scope: Owner the key is scoped to; part of the key.
        run: Operation run the receipt belongs to; supplies the operation and the timestamp.
        idempotency_key: Caller-supplied replay key.
        request_hash_value: Hash of the request.
        receipt: Receipt whose hash is stored as `response_hash`.

    Raises:
        ValueError: If the run's `finished_at` is naive.
        RuntimeError: If the insert violates a constraint. `BEGIN IMMEDIATE` plus the lookup above
            make a duplicate impossible, so it is a defect rather than a domain outcome (D-06).
    """
    try:
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=scope.owner_id,
                operation=run.operation,
                key=idempotency_key,
                request_hash=request_hash_value,
                run_id=run.run_id,
                response_hash=payload_content_hash(_response_document(receipt, run.operation)),
                created_at=_timestamp_text(run.finished_at),
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            "the idempotency row collided inside BEGIN IMMEDIATE; the write lock should have made "
            "the lookup above the only decision about this key"
        ) from error


def _run_columns(
    scope: Scope, run: OperationRun, idempotency_key: str, input_versions: Mapping[str, object]
) -> dict[str, object]:
    """Build the column values one `operation_runs` row is written with.

    Args:
        scope: Owner and optional journey the row is scoped to.
        run: Operation-run provenance.
        idempotency_key: Key the caller used, kept for correlation only.
        input_versions: The documented JSON mapping of expected versions, committed versions and
            event identifiers.

    Returns:
        Column name to value, excluding `status` and `error_code`, which differ between a completed
        and a failed run.

    Raises:
        ValueError: If a timestamp is naive.
    """
    return {
        "duration_ms": run.duration_ms,
        "finished_at": _timestamp_text(run.finished_at),
        "idempotency_key": idempotency_key,
        "input_versions": input_versions,
        "journey_id": scope.journey_id,
        "model": run.model,
        "operation": run.operation,
        "output_schema_name": run.output_schema_name,
        "output_schema_version": run.output_schema_version,
        "owner_id": scope.owner_id,
        "policy_version": run.policy_version,
        "prompt_version": run.prompt_version,
        "run_id": run.run_id,
        "started_at": _timestamp_text(run.started_at),
        "trace_ref": run.trace_ref,
        "usage": None if run.usage is None else dict(run.usage),
    }


def _insert_operation_run(
    connection: Connection,
    scope: Scope,
    run: OperationRun,
    *,
    idempotency_key: str,
    input_versions: Mapping[str, object],
    status: OperationStatus,
    error_code: ErrorCode | None,
) -> None:
    """Insert one `operation_runs` row, translating a collision into a typed outcome.

    Args:
        connection: Connection inside the commit's write transaction. The scope-filtered lookup,
            the insert and any follow-up lookup all run under the one `BEGIN IMMEDIATE` write lock
            `write_transaction` took, so no other writer can insert between them.
        scope: Owner and optional journey the row is written with; never a payload value.
        run: Provenance of the attempt being recorded.
        idempotency_key: Key the caller used, stored for correlation only.
        input_versions: The documented JSON mapping of expected versions, committed versions and
            event identifiers.
        status: Terminal status of the run: `complete` or `failed`.
        error_code: Typed code a failed run ended with, or `None` for a completed run.

    Raises:
        NotFoundFailure: If another scope already holds `run.run_id`. The invisible row is reported
            as the identical not-found a read raises (D-06/T22): empty details, the fixed message
            and `retryable=False`, with no owner, table or constraint name in it.
        RuntimeError: If this scope already holds the run identifier, or SQLite refused a constraint
            the scope-filtered check did not explain. Both are defects rather than domain outcomes;
            the message is fixed, so no driver text reaches a caller.

    Notes:
        `operation_runs.run_id` is a global primary key, so a run identifier minted for one scope
        collides when another scope reuses it. Reporting that as a driver `IntegrityError` would be
        an existence oracle across owners and would put a database message at the client boundary
        (D-06 rule 3). The scope-filtered lookup before the insert reports the same-scope case as
        the defect it is; the lookup after a refused insert decides who owns the identifier, never
        the driver's error text alone.
    """
    if _visible_run(connection, scope, run.run_id) is not None:
        # One run identifier per attempt is D-04's rule for the ID source; reusing it in the same
        # scope is a caller defect, so it stays a non-domain failure instead of a typed not-found.
        raise RuntimeError(DUPLICATE_RUN_ID_MESSAGE)
    values = _run_columns(scope, run, idempotency_key, input_versions)
    values["status"] = status.value
    values["error_code"] = None if error_code is None else error_code.value
    try:
        connection.execute(insert(OPERATION_RUNS).values(**values))
    except IntegrityError as error:
        if not _is_run_id_collision(error):
            raise RuntimeError(RUN_INSERT_DEFECT_MESSAGE) from error
        if _visible_run(connection, scope, run.run_id) is not None:
            # Only reachable if the lookup above and the insert disagreed, which the write lock
            # makes impossible; reported as the same defect rather than silently accepted.
            raise RuntimeError(DUPLICATE_RUN_ID_MESSAGE) from error
        raise NotFoundFailure() from error


def _visible_run(connection: Connection, scope: Scope, run_id: str) -> str | None:
    """Return one run identifier when it is visible in the caller's scope.

    Args:
        connection: Connection inside the write transaction that is about to write the run row.
        scope: Owner and optional journey the caller is authorised for; the statement filters on it.
        run_id: Run identifier about to be written.

    Returns:
        The identifier when a row with it is visible in the scope, otherwise `None`.

    Notes:
        The lookup is scope-filtered exactly like `_replayed_receipt`'s, so it cannot by itself tell
        a foreign row from a missing one; that answer comes from the insert colliding, which the
        caller then decides with a second call to this helper. Both calls run inside one
        `BEGIN IMMEDIATE`, so the answer cannot change between the check and the insert.
    """
    statement = select(OPERATION_RUNS.c.run_id).where(
        OPERATION_RUNS.c.run_id == run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    )
    if scope.journey_id is not None:
        # A journey-bound scope sees only its own runs, the same rule `_replayed_receipt` applies.
        statement = statement.where(OPERATION_RUNS.c.journey_id == scope.journey_id)
    row = connection.execute(statement.limit(1)).one_or_none()
    return None if row is None else run_id


def _is_run_id_collision(error: IntegrityError) -> bool:
    """Report whether one integrity failure is the `operation_runs.run_id` primary-key collision.

    Args:
        error: Driver integrity error raised by the run insert.

    Returns:
        True when SQLite's constraint message names the `run_id` column of `operation_runs`.

    Notes:
        This is the module's one read of the driver's constraint text, and it only separates the
        primary-key collision from another constraint such as a missing owner. It never decides
        *whose* row holds the identifier: the scope-filtered lookup does that, and the text never
        reaches a caller.
    """
    return "operation_runs.run_id" in str(error.orig)


def _input_versions_json(
    expected_versions: Mapping[PersistedId, int | None],
    committed: Mapping[PersistedId, int],
    event_ids: tuple[str, ...],
) -> dict[str, object]:
    """Build the `operation_runs.input_versions` document one run stores.

    Args:
        expected_versions: Version the operation read per record, or `None` where it asserted the
            record did not exist. This is the column's documented mapping.
        committed: Version this commit assigned per written record.
        event_ids: Identifiers of the events this commit appended, in journal order.

    Returns:
        A JSON-shaped mapping of the three groups. The committed versions and event identifiers are
        what a replay needs: the schema has no dedicated receipt column, so the run row carries them
        beside the input mapping instead of the replay re-deriving a version from the expected one.

    Raises:
        InvalidDocumentFailure: If a value cannot be encoded canonically. Versions are integers and
            identifiers are text, so this only fires on a caller's own malformed input.
    """
    document: dict[str, object] = {
        _COMMITTED_VERSIONS_KEY: dict(committed),
        _EVENT_IDS_KEY: list(event_ids),
        _EXPECTED_VERSIONS_KEY: dict(expected_versions),
    }
    payload_content_hash(document)
    return document


def _decode_input_versions(
    value: object,
) -> tuple[dict[PersistedId, int | None], dict[PersistedId, int], tuple[str, ...]]:
    """Decode one stored `input_versions` document into the values a receipt needs.

    Args:
        value: Raw JSON value of the column, already decoded by the driver.

    Returns:
        The expected version per record, the committed version per record, and the event identifiers
        in stored order.

    Raises:
        InvalidDocumentFailure: If the value is not the documented mapping of three groups, a
            version is neither `null` nor a positive integer, or an event identifier is not text.
    """
    if not isinstance(value, Mapping):
        raise _receipt_mismatch(field="input_versions")
    document = cast("Mapping[object, object]", value)
    expected = _decode_expected_versions(document.get(_EXPECTED_VERSIONS_KEY))
    committed = _decode_committed_versions(document.get(_COMMITTED_VERSIONS_KEY))
    raw_events = document.get(_EVENT_IDS_KEY)
    if not isinstance(raw_events, list):
        raise _receipt_mismatch(field="input_versions")
    event_ids = tuple(
        _require_text(item, field="input_versions") for item in cast("list[object]", raw_events)
    )
    return expected, committed, event_ids


def _decode_expected_versions(value: object) -> dict[PersistedId, int | None]:
    """Decode the stored expected-version mapping of one operation run.

    Args:
        value: Candidate mapping value of the column.

    Returns:
        Record identifier to the version the operation read, or `None` where it asserted the record
        did not exist yet.

    Raises:
        InvalidDocumentFailure: If the value is not a mapping of text identifiers to versions, or an
            entry is neither `null` nor a positive integer.
    """
    decoded: dict[PersistedId, int | None] = {}
    for record_id, item in _version_entries(value):
        if item is None:
            decoded[record_id] = None
            continue
        decoded[record_id] = _require_positive_version(item)
    return decoded


def _decode_committed_versions(value: object) -> dict[PersistedId, int]:
    """Decode the stored committed-version mapping of one operation run.

    Args:
        value: Candidate mapping value of the column.

    Returns:
        Record identifier to the version that commit wrote; every entry is a positive integer.

    Raises:
        InvalidDocumentFailure: If the value is not a mapping of text identifiers to versions, or an
            entry is not a positive integer. `null` cannot name a version a commit wrote.
    """
    decoded: dict[PersistedId, int] = {}
    for record_id, item in _version_entries(value):
        decoded[record_id] = _require_positive_version(item)
    return decoded


def _version_entries(value: object) -> list[tuple[str, object]]:
    """Return one stored version mapping as identifier-and-value pairs.

    Args:
        value: Candidate mapping value of the column.

    Returns:
        Identifier and raw value per entry, in stored order. The values are narrowed by the caller,
        because the expected mapping allows `null` and the committed mapping does not.

    Raises:
        InvalidDocumentFailure: If the value is not a mapping, or a key is not non-blank text.
    """
    if not isinstance(value, Mapping):
        raise _receipt_mismatch(field="input_versions")
    entries: list[tuple[str, object]] = []
    for key, item in cast("Mapping[object, object]", value).items():
        entries.append((_require_text(key, field="input_versions"), item))
    return entries


def _require_positive_version(value: object) -> int:
    """Require one stored version to be a positive integer, excluding booleans.

    Args:
        value: Raw entry from a stored version mapping.

    Returns:
        The version, unchanged.

    Raises:
        InvalidDocumentFailure: If the value is a boolean, a non-integer or below one; no commit
            writes a zero or fractional version.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _receipt_mismatch(field="input_versions")
    return value


def _response_document(receipt: CommitReceipt, operation: str) -> dict[str, object]:
    """Build the canonical document the stored response hash covers.

    Args:
        receipt: Receipt about to be stored or just rebuilt.
        operation: Operation name from the run row, so two operations cannot share a hash.

    Returns:
        A JSON-shaped mapping of the receipt's stable values plus the operation name; the hash of
        its canonical bytes is `idempotency_keys.response_hash`.

    Notes:
        The request hash is part of the document, so editing the idempotency row's `request_hash`
        without editing `response_hash` is detected on the next replay.
    """
    return {
        "event_ids": list(receipt.event_ids),
        "operation": operation,
        "record_versions": dict(receipt.record_versions),
        "request_hash": receipt.request_hash,
        "run_id": receipt.run_id,
    }


def _require_text(value: object, *, field: str) -> str:
    """Require a stored or requested value to hold non-blank text.

    Args:
        value: Raw value from a selected row or from the caller's request.
        field: Column name reported in the failure.

    Returns:
        The text, unchanged.

    Raises:
        InvalidDocumentFailure: If the value is not a non-blank string.
    """
    if not isinstance(value, str) or not value.strip():
        raise _receipt_mismatch(field=field)
    return value
