"""Append-only event journal over the `events` table: transactional appends, scoped ordered reads.

The journal is the source every derived view is rebuilt from (plan sections 6.2 to 6.4, ADR-002
"Transaction and commit rules"). Rows are immutable: this module exposes `append` and `read_events`
and deliberately no update, delete or superseding path, because the only legal change to an event is
a later event. `event_seq` is the ordering key SQLite assigns with `AUTOINCREMENT`, so it stays
monotonic across deletes and two events can never share it; `event_id` is the caller's logical
identity and is unique.

Transaction contract
--------------------
`append` runs on the caller's connection and never opens, commits or rolls back a transaction. A
commit is C4's single `BEGIN IMMEDIATE` path (`roleward.adapters.persistence.sqlite.store.
write_transaction`) carrying the version checks, record inserts, event inserts, idempotency row and
run-state change, and this module adds only statements to it. An append outside an open transaction
is a programming error and raises `AppendOutsideTransactionError`; the journal never commits on the
caller's behalf. `read_events` keeps the same boundary for the opposite reason: a read must not take
the write lock, so the caller opens the deferred transaction (`store.read_transaction`) and the
journal adds no `BEGIN` of its own.

Ordering, scope and the watermark
---------------------------------
`read_events` filters `owner_id`, adds `journey_id` when the scope names a journey, and applies
`event_seq <= watermark` when a watermark is given, all inside the statement. A foreign scope
therefore receives no rows rather than a filtered list, and a watermark can never be honoured by
reading later events and discarding them. Rows come back in ascending `event_seq` order, which is
the sequence `roleward.engine.runtime.projection` folds and the order T21 replays.

Payloads and failures
---------------------
A payload is validated through C2's canonical encoder (`roleward.engine.ports.store.
canonical_json_bytes`) on write and on read, so a value the projection could not later hash — a
float, a non-string key, anything JSON cannot represent — is refused at the boundary instead of
being journaled or folded. A duplicate `event_id` raises `DuplicateEventFailure` and leaves the
decision to the caller's transaction: the journal does not deduplicate, because returning the stored
receipt for a repeated logical action is C4's idempotency contract. Deduplicating at the journal
would silently hide a replay that skipped its receipt.

The milestone vocabulary is imported from `roleward.engine.runtime.projection` rather than declared
here, because the engine layer may not import this adapter (ADR-001); that import is also what keeps
`append` from recording a step no projection can fold.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Any, Final, cast

from sqlalchemy import ColumnElement, Connection, CursorResult, Row, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import EVENTS, JOURNEYS
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    canonical_json_bytes,
)
from roleward.engine.runtime.projection import JourneyMilestone

#: Safe text every duplicate-event failure carries.
DUPLICATE_EVENT_MESSAGE: Final[str] = (
    "The event is already in the journal; replay the original commit receipt instead of appending "
    "it again."
)

#: Safe text every out-of-transaction failure carries, including the remedy the caller needs.
APPEND_OUTSIDE_TRANSACTION_MESSAGE: Final[str] = (
    "append needs an already-open transaction on the connection; run it inside "
    "store.write_transaction so the event commits with the rest of the change set"
)

#: Columns one event read selects, written out rather than `SELECT *` so a metadata change cannot
#: silently widen what the journal decodes.
_EVENT_SELECT: Final = select(
    EVENTS.c.event_seq,
    EVENTS.c.event_id,
    EVENTS.c.owner_id,
    EVENTS.c.journey_id,
    EVENTS.c.event_type,
    EVENTS.c.aggregate_type,
    EVENTS.c.aggregate_id,
    EVENTS.c.aggregate_version,
    EVENTS.c.operation_run_id,
    EVENTS.c.payload,
    EVENTS.c.occurred_at,
)


class AppendOutsideTransactionError(RuntimeError):
    """`append` was called with no open transaction on the connection.

    A programming error rather than a domain outcome (D-06): the caller must run the append inside
    the one write transaction that carries the rest of its commit, because an event that committed
    on its own would describe a change set that never landed. Nothing is written before this is
    raised, so the caller's state is unchanged.
    """

    def __init__(self) -> None:
        """Build the failure with the fixed sentence that states the remedy."""
        super().__init__(APPEND_OUTSIDE_TRANSACTION_MESSAGE)


class DuplicateEventFailure(Exception):
    """The journal already holds this `event_id`; nothing was appended.

    The journal is the replay surface, so a repeated logical action must come back through C4's
    idempotency receipt rather than as a second row. `event_seq` is not part of this failure: the
    caller supplied the identifier, the sequence was never assigned.

    Attributes:
        code: Always `IDEMPOTENCY_CONFLICT` (D-06, plan section 6.6): the append conflicts with an
            event already recorded for that identifier.
        message: The fixed safe sentence in `DUPLICATE_EVENT_MESSAGE`.
        details: `record_id` carrying the caller-supplied event identifier, the allowlisted key the
            store also uses to report a record identifier. No payload text travels here.
        retryable: Always False; retrying the identical append cannot succeed, and the caller must
            replay the stored receipt instead.
    """

    code: ErrorCode
    message: str
    details: Mapping[str, str | int]
    retryable: bool

    def __init__(self, event_id: str) -> None:
        """Build a duplicate-event failure for one caller-supplied identifier.

        Args:
            event_id: Identifier the caller tried to append twice.
        """
        super().__init__(DUPLICATE_EVENT_MESSAGE)
        self.code = ErrorCode.IDEMPOTENCY_CONFLICT
        self.message = DUPLICATE_EVENT_MESSAGE
        self.details = MappingProxyType({"record_id": event_id})
        self.retryable = False


@dataclass(frozen=True, slots=True)
class NewEvent:
    """One journal entry a caller wants appended inside its own transaction.

    The row's scope columns are not here: they are written from the caller's `Scope`, never from a
    payload, so an event cannot promote itself into another owner's or journey's journal (plan
    section 5, Engine Spec section 3.1).

    Attributes:
        event_id: D-04 `event:` identifier of the logical action; unique across the journal.
        event_type: Documented workflow milestone (Engine Spec section 3.4); the closed vocabulary
            keeps the journal to steps a projection can fold.
        aggregate_type: Kind of thing the event is about, such as `plan` or `attempt`; correlation
            only, so it is journaled as text rather than decoded through a contract enum.
        aggregate_id: Identifier of that aggregate.
        payload: JSON-shaped event payload the projection derives counters from. It is validated
            through the canonical encoder before it is written.
        aggregate_version: Version of the aggregate after this event, or `None` for an event that
            is not a versioned aggregate change, such as a status signal.
        operation_run_id: Correlation identifier of the operation run that produced the event, or
            `None`. Deliberately not a foreign key: a run may be recorded before or after its
            events, and the journal must never be rewritten by a cascade.
    """

    event_id: str
    event_type: JourneyMilestone
    aggregate_type: str
    aggregate_id: str
    payload: Mapping[str, object]
    aggregate_version: int | None = None
    operation_run_id: str | None = None


@dataclass(frozen=True, slots=True)
class JournalEvent:
    """One stored, decoded journal row.

    Every field is the stored column, typed: the milestone is decoded through its closed enum, the
    timestamp is timezone-aware and the payload is a plain JSON mapping. The class is immutable, and
    the module offers no path that replaces or removes a row.

    Attributes:
        event_seq: Monotonic ordering key SQLite assigned; the watermark is expressed in it.
        event_id: D-04 identifier of the logical action.
        owner_id: Owner the row is scoped to; the scope's owner, never a payload value.
        journey_id: Journey the row is scoped to, or `None` for an owner-scoped event.
        event_type: Documented workflow milestone the event records.
        aggregate_type: Kind of aggregate the event is about.
        aggregate_id: Identifier of that aggregate.
        aggregate_version: Version of the aggregate after the event, or `None`.
        operation_run_id: Correlation identifier of the producing run, or `None`.
        payload: Decoded canonical JSON payload, wrapped in a read-only mapping so a caller cannot
            mutate a stored event in memory.
        occurred_at: Time the caller recorded for the event, as an aware UTC instant.
    """

    event_seq: int
    event_id: str
    owner_id: str
    journey_id: str | None
    event_type: JourneyMilestone
    aggregate_type: str
    aggregate_id: str
    aggregate_version: int | None
    operation_run_id: str | None
    payload: Mapping[str, object]
    occurred_at: datetime


def append(
    connection: Connection,
    scope: Scope,
    event: NewEvent,
    *,
    occurred_at: datetime,
) -> JournalEvent:
    """Append one event inside the caller's open transaction.

    Args:
        connection: Connection already inside a transaction, normally the one
            `store.write_transaction` yields for the whole change set. The journal never begins,
            commits or rolls back a transaction on it.
        scope: Owner and optional journey the row is scoped to. The scope columns are written from
            here, never from the payload.
        event: The event to append.
        occurred_at: Time the caller's clock recorded for the event; it must be timezone-aware and
            is stored as ISO-8601 UTC text.

    Returns:
        The stored event, including the `event_seq` SQLite assigned to it.

    Raises:
        AppendOutsideTransactionError: If the connection has no open transaction. Nothing is
            written; an append never commits on its own.
        NotFoundFailure: If the scope names a journey this owner does not have. The foreign key
            would only prove the journey exists, so the ownership check is a scope-filtered read
            and raises the same failure a foreign record read does (D-06).
        DuplicateEventFailure: If `event_id` is already journaled, whether in this scope or any
            other. The insert is rolled back by the caller's transaction, never by the journal.
        InvalidDocumentFailure: If the payload cannot be encoded canonically, or the row violates
            another journal constraint: an owner that does not exist, or a non-positive aggregate
            version. A driver exception never escapes this function.
        ValueError: If `occurred_at` is naive; the timestamp format has one spelling, in UTC.
    """
    _require_open_transaction(connection)
    if scope.journey_id is not None and not _journey_belongs_to_owner(connection, scope):
        # The foreign key proves the journey exists, not that it is this owner's; binding an event
        # to someone else's journey is the same not-found as reading one.
        raise NotFoundFailure()
    payload_value = dict(event.payload)
    canonical_json_bytes(payload_value)
    occurred_at_text = _timestamp_text(occurred_at)
    try:
        result = connection.execute(
            insert(EVENTS).values(
                event_id=event.event_id,
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                event_type=event.event_type.value,
                aggregate_type=event.aggregate_type,
                aggregate_id=event.aggregate_id,
                aggregate_version=event.aggregate_version,
                operation_run_id=event.operation_run_id,
                payload=payload_value,
                occurred_at=occurred_at_text,
            )
        )
    except IntegrityError as error:
        raise _integrity_failure(error, event) from error
    return JournalEvent(
        event_seq=_inserted_seq(result),
        event_id=event.event_id,
        owner_id=scope.owner_id,
        journey_id=scope.journey_id,
        event_type=event.event_type,
        aggregate_type=event.aggregate_type,
        aggregate_id=event.aggregate_id,
        aggregate_version=event.aggregate_version,
        operation_run_id=event.operation_run_id,
        payload=MappingProxyType(payload_value),
        occurred_at=occurred_at.astimezone(UTC),
    )


def read_events(
    connection: Connection,
    scope: Scope,
    *,
    watermark: int | None = None,
) -> tuple[JournalEvent, ...]:
    """Read one scope's events in `event_seq` order, optionally only up to a watermark.

    Args:
        connection: Connection the caller has opened for reading, normally from
            `store.read_transaction`. The journal adds no transaction of its own.
        scope: Owner and optional journey the caller is authorised for. The predicates are applied
            in the statement, so a foreign scope receives no rows at all.
        watermark: Highest `event_seq` to return, or `None` for every committed event in scope. The
            predicate is part of the query, so a later event is never read and then discarded.

    Returns:
        The matching events, ordered by ascending `event_seq`.

    Raises:
        ValueError: If `watermark` is not a positive `event_seq` while being given.
        InvalidDocumentFailure: If a stored row cannot be typed: an unknown milestone, a malformed
            timestamp, or a payload that is no longer canonical JSON.
    """
    if watermark is not None and watermark < 1:
        raise ValueError(
            "watermark must be a positive event_seq, or None to read every event in scope"
        )
    statement = _EVENT_SELECT.where(*_scope_predicates(scope))
    if watermark is not None:
        statement = statement.where(EVENTS.c.event_seq <= watermark)
    statement = statement.order_by(EVENTS.c.event_seq)
    rows = connection.execute(statement).all()
    return tuple(_decode_event(row) for row in rows)


def _require_open_transaction(connection: Connection) -> None:
    """Require the caller's connection to be inside an open transaction.

    Args:
        connection: Connection the append would run on.

    Raises:
        AppendOutsideTransactionError: If the DBAPI connection reports no open transaction. The
            probe is the driver's own transaction state (`sqlite3.Connection.in_transaction`), not
            SQLAlchemy's bookkeeping: the commit path issues `BEGIN IMMEDIATE` through
            `exec_driver_sql`, so the driver is the only component that knows a transaction is
            really open. A deferred read transaction is not enough, and a fresh connection is not
            either.

    Notes:
        Reading before writing is what makes this a guard rather than a comment: the check runs
        before any statement of the append, so the failure leaves the caller's transaction exactly
        as it was.
    """
    dbapi_connection = connection.connection.dbapi_connection
    if not isinstance(dbapi_connection, sqlite3.Connection) or not dbapi_connection.in_transaction:
        raise AppendOutsideTransactionError()


def _journey_belongs_to_owner(connection: Connection, scope: Scope) -> bool:
    """Report whether the journey a scope names belongs to the scope's owner.

    Args:
        connection: Connection inside the caller's transaction.
        scope: Scope whose `journey_id` is not `None`.

    Returns:
        True when a journey with that identifier exists for `scope.owner_id`.

    Notes:
        `events.journey_id` is a single-column foreign key, so it proves the journey exists but not
        that it belongs to the writing owner. The statement filters on both columns; an owner-
        scoped scope (journey `None`) never reaches this helper.
    """
    statement = (
        select(JOURNEYS.c.journey_id)
        .where(JOURNEYS.c.journey_id == scope.journey_id, JOURNEYS.c.owner_id == scope.owner_id)
        .limit(1)
    )
    return connection.execute(statement).scalar_one_or_none() is not None


def _scope_predicates(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Build the SQL predicates that keep one event read inside the caller's scope.

    Args:
        scope: Owner and optional journey from the authenticated invocation.

    Returns:
        A tuple of predicates: `owner_id` always, plus `journey_id` when the scope names a journey.
        An owner-scoped read (journey `None`) therefore sees every event of that owner, including
        journey-scoped ones, which is what a journey list needs; a journey-scoped read sees only
        that journey's events. Nothing is filtered after the fetch.
    """
    predicates: list[ColumnElement[bool]] = [EVENTS.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(EVENTS.c.journey_id == scope.journey_id)
    return tuple(predicates)


def _integrity_failure(error: IntegrityError, event: NewEvent) -> Exception:
    """Translate one journal constraint failure into its typed failure.

    Args:
        error: Driver integrity error raised by the insert of `event`.
        event: The event that was being appended.

    Returns:
        The failure the caller should raise from the driver error.

    Notes:
        The unique index on `event_id` is the only authority on a duplicate: a pre-read would add a
        query and rely on the same lock the index already takes. SQLite names the violated
        constraint in its message ("UNIQUE constraint failed: events.event_id"), so the duplicate
        case is recognised by that name and every other constraint — an owner that does not exist,
        a non-positive aggregate version — is reported as a document failure. Neither message
        escapes as a driver error (D-06).
    """
    if "events.event_id" in str(error.orig):
        return DuplicateEventFailure(event.event_id)
    return InvalidDocumentFailure(
        "the event row violates a journal constraint: the owner must exist and a versioned "
        "aggregate must carry a positive version",
        record_id=event.event_id,
    )


def _inserted_seq(result: CursorResult[Any]) -> int:
    """Return the `event_seq` SQLite assigned to the inserted row.

    Args:
        result: Result of the single-row insert of one event.

    Returns:
        The generated sequence value, which is always positive.

    Raises:
        RuntimeError: If the insert did not report a positive generated key. Inside a successful
            insert that cannot happen, so it is a defect rather than a domain outcome (D-06).
    """
    sequence_row = result.inserted_primary_key
    if sequence_row is None:
        raise RuntimeError(
            "the journal insert reported no generated key; the events table must keep its "
            "autoincrement primary key"
        )
    sequence = sequence_row[0]
    if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 1:
        raise RuntimeError(
            "the journal insert did not return a positive event_seq; the events table must keep "
            "its autoincrement primary key"
        )
    return sequence


def _decode_event(row: Row[*tuple[Any, ...]]) -> JournalEvent:
    """Decode one `events` row into the typed journal event.

    Args:
        row: One selected row of differently typed columns, so the row itself is `Row[Any]`; every
            value is narrowed by the helpers below before it reaches the event.

    Returns:
        The typed event, with its payload wrapped in a read-only mapping.

    Raises:
        InvalidDocumentFailure: If a column cannot be typed: an unknown milestone, a malformed or
            naive timestamp, a payload that is not a JSON object, or a payload value the canonical
            encoder refuses.
    """
    event_id = _require_text(row.event_id, field="event_id", event_id=None)
    return JournalEvent(
        event_seq=_require_positive_int(row.event_seq, field="event_seq", event_id=event_id),
        event_id=event_id,
        owner_id=_require_text(row.owner_id, field="owner_id", event_id=event_id),
        journey_id=_optional_text(row.journey_id, field="journey_id", event_id=event_id),
        event_type=_require_milestone(row.event_type, event_id),
        aggregate_type=_require_text(row.aggregate_type, field="aggregate_type", event_id=event_id),
        aggregate_id=_require_text(row.aggregate_id, field="aggregate_id", event_id=event_id),
        aggregate_version=_optional_positive_int(
            row.aggregate_version, field="aggregate_version", event_id=event_id
        ),
        operation_run_id=_optional_text(
            row.operation_run_id, field="operation_run_id", event_id=event_id
        ),
        payload=MappingProxyType(_require_payload(row.payload, event_id)),
        occurred_at=_require_timestamp(row.occurred_at, field="occurred_at", event_id=event_id),
    )


def _require_text(value: object, *, field: str, event_id: str | None) -> str:
    """Require a stored column to hold non-blank text.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        event_id: Event being decoded, when its identifier is already known.

    Returns:
        The text, unchanged.

    Raises:
        InvalidDocumentFailure: If the value is not text or is blank; a blank identifier or type
            could not be compared with anything.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(
            f"the stored {field} is not non-blank text", record_id=event_id, field=field
        )
    return value


def _optional_text(value: object, *, field: str, event_id: str) -> str | None:
    """Decode a nullable text column.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        event_id: Event being decoded, for the failure details.

    Returns:
        `None` for SQL `NULL`, otherwise the text.

    Raises:
        InvalidDocumentFailure: If the value is neither `None` nor non-blank text.
    """
    if value is None:
        return None
    return _require_text(value, field=field, event_id=event_id)


def _require_positive_int(value: object, *, field: str, event_id: str) -> int:
    """Require a stored column to hold a positive integer.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        event_id: Event being decoded, for the failure details.

    Returns:
        The integer, unchanged.

    Raises:
        InvalidDocumentFailure: If the value is a bool, a non-integer or not positive.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidDocumentFailure(
            f"the stored {field} is not a positive integer", record_id=event_id, field=field
        )
    return value


def _optional_positive_int(value: object, *, field: str, event_id: str) -> int | None:
    """Decode a nullable positive-integer column.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        event_id: Event being decoded, for the failure details.

    Returns:
        `None` for SQL `NULL`, otherwise the positive integer.

    Raises:
        InvalidDocumentFailure: If the value is neither `None` nor a positive integer; a stored
            version of zero or less would break the ordering the watermark relies on.
    """
    if value is None:
        return None
    return _require_positive_int(value, field=field, event_id=event_id)


def _require_milestone(value: object, event_id: str) -> JourneyMilestone:
    """Decode a stored event type through the closed milestone vocabulary.

    Args:
        value: Raw `events.event_type` value.
        event_id: Event being decoded, for the failure details.

    Returns:
        The milestone the event records.

    Raises:
        InvalidDocumentFailure: If the value is not one of the documented milestones this code
            version folds. A row written by a newer vocabulary is refused rather than guessed at.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            "the stored event_type is not text", record_id=event_id, field="event_type"
        )
    try:
        return JourneyMilestone(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored event_type is not a milestone this projection folds",
            record_id=event_id,
            field="event_type",
        ) from error


def _require_payload(value: object, event_id: str) -> dict[str, object]:
    """Decode a stored payload and confirm it is still canonical JSON.

    Args:
        value: Raw `events.payload` value, already decoded by the driver's JSON type.
        event_id: Event being decoded, for the failure details.

    Returns:
        A plain dictionary copy of the payload, so the returned event cannot alias a driver-owned
        structure.

    Raises:
        InvalidDocumentFailure: If the stored value is not a JSON object, or holds a float, a
            non-string key or another value the canonical encoder refuses. The read applies the same
            rule the write did, so a row changed outside the journal fails here instead of reaching
            the projection.
    """
    if not isinstance(value, Mapping):
        raise InvalidDocumentFailure(
            "the stored payload is not a JSON object", record_id=event_id, field="payload"
        )
    mapping = cast(Mapping[str, object], value)
    payload = dict(mapping)
    canonical_json_bytes(payload)
    return payload


def _require_timestamp(value: object, *, field: str, event_id: str) -> datetime:
    """Parse a timezone-aware ISO-8601 timestamp column into UTC.

    Args:
        value: Raw timestamp column value.
        field: Column name reported in the failure.
        event_id: Event being decoded, for the failure details.

    Returns:
        The instant in UTC, so a comparison never depends on the stored offset spelling.

    Raises:
        InvalidDocumentFailure: If the value is not text, not ISO-8601, or carries no timezone.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            f"the stored {field} is not text", record_id=event_id, field=field
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            f"the stored {field} is not an ISO-8601 timestamp", record_id=event_id, field=field
        ) from error
    if parsed.utcoffset() is None:
        raise InvalidDocumentFailure(
            f"the stored {field} carries no timezone", record_id=event_id, field=field
        )
    return parsed.astimezone(UTC)


def _timestamp_text(occurred_at: datetime) -> str:
    """Render an event timestamp as the ISO-8601 UTC text the schema stores.

    Args:
        occurred_at: Timestamp from the caller's clock.

    Returns:
        The instant in UTC as ISO-8601 text, the format every timestamp column holds.

    Raises:
        ValueError: If the timestamp is naive. A stored time without an offset would compare as
            local time on one machine and UTC on another.
    """
    if occurred_at.utcoffset() is None:
        raise ValueError("occurred_at must carry a timezone")
    return occurred_at.astimezone(UTC).isoformat()
