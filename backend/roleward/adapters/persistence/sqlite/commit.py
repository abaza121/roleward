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
payload, each event change in supplied order, and the expected version per record. That reuses
C2's one canonical encoder (UTF-8, keys sorted, no insignificant whitespace, integers only) instead
of defining a second canonical form, so two processes that hold the same request agree on the hash.

The document deliberately excludes the run identifier, the provenance (prompt, model, policy), the
timestamps and the idempotency key. A retry mints a fresh run identifier and records a fresh start
time, and it must still replay the original receipt; the key is already the lookup, not part of the
request. It deliberately *includes* the scope, because a receipt belongs to one owner and journey: a
key reused by another journey is a conflict, never a replay of a foreign receipt.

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
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import ClassVar, Final, cast

from sqlalchemy import Connection, Engine, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import (
    IDEMPOTENCY_KEYS,
    OPERATION_RUNS,
    RECORDS,
)

# The six private helpers below are C2's implementation of the write rules this path has to share:
# `store.py` stays the only module that decides what a record version is, how supersession is
# written and how a timestamp is stored, and the commit path only runs those statements on its own
# connection. Copying them here would be a second write path that could drift from the store's.
from roleward.adapters.persistence.sqlite.store import (
    _current_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _mark_superseded,  # pyright: ignore[reportPrivateUsage]
    _record_id_exists,  # pyright: ignore[reportPrivateUsage]
    _schema_version,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import PersistedId, RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    payload_content_hash,
    record_type_of,
)
from roleward.engine.runtime import errors as runtime_errors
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

#: Key of the expected-version mapping inside an operation run's `input_versions` JSON.
_EXPECTED_VERSIONS_KEY: Final[str] = "expected_versions"

#: Key of the committed-version mapping inside an operation run's `input_versions` JSON.
_COMMITTED_VERSIONS_KEY: Final[str] = "committed_versions"

#: Key of the appended event identifiers inside an operation run's `input_versions` JSON.
_EVENT_IDS_KEY: Final[str] = "event_ids"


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


@dataclass(frozen=True, slots=True)
class ChangeSet:
    """Everything one commit writes, prepared before the transaction opens.

    A change set is a plain value: it holds validated contract models, event descriptions and the
    operation run's provenance, never a connection, a lambda or a timestamp source. That is what
    lets the caller do all the slow work — the model call, the search, the validation — before
    `commit` opens the write transaction.

    Attributes:
        run: Durable operation state the commit records beside the change.
        records: Record versions to write, in the order they are checked and inserted.
        events: Journal events to append, in the order they will be journaled.
    """

    run: OperationRun
    records: tuple[RecordChange, ...] = ()
    events: tuple[EventChange, ...] = ()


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
    return payload_content_hash(_normalised_request(scope, change_set, expected_versions))


class SqliteCommitter:
    """The single commit path over C1's schema, bound to one engine.

    One instance wraps one engine and owns no state, so it is safe to build per request while the
    engine and its pool are shared. `commit` is the only method that writes authoritative state;
    `record_failed_run` records the recovery row a failed commit leaves behind.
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
    if run.started_at.utcoffset() is None or run.finished_at.utcoffset() is None:
        raise ValueError("started_at and finished_at must carry a timezone")
    if run.usage is not None:
        # A float or a non-string key would make the stored figures unhashable later; refuse it at
        # the boundary exactly as the journal refuses an uncanonical payload.
        payload_content_hash(dict(run.usage))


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
    return {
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
        The run row is read scope-filtered, so a key of another owner or journey can never produce a
        receipt; the version checks are deliberately skipped, because the stored receipt *is* the
        answer the original commit gave even if the record has been superseded since.
    """
    if stored.request_hash != request_hash_value:
        raise IdempotencyConflictFailure(operation=_operation_of(scope, connection, stored))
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
    if stored_expected != dict(expected_versions):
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
        InvalidDocumentFailure: If a payload's model has no registered record type, or the record's
            committed versions use another type already.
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
        RuntimeError: If this scope already holds the run identifier, the idempotency row collides
            inside `BEGIN IMMEDIATE`, or the run row violates another constraint. The write lock
            makes these impossible on the normal path, so each is a defect rather than a domain
            outcome (D-06).
    """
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
    _insert_operation_run(
        connection,
        scope,
        change_set.run,
        idempotency_key=idempotency_key,
        input_versions=input_versions,
        status=OperationStatus.COMPLETE,
        error_code=None,
    )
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
