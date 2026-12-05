"""SQLite record store: scope-filtered reads, optimistic versions and the one write transaction.

The store is the only code that reads or writes authoritative records. Every statement it runs
carries the caller's `Scope`: `owner_id` always, and `journey_id` when the scope has one. A record
owned by somebody else is therefore never fetched and then discarded, and a lookup that finds
nothing raises the same `NotFoundFailure` whether the identifier belongs to another owner or to no
record at all (D-06/T22). The store never fetches a row unscoped to decide what to answer, with the
one documented exception in `_record_id_exists`, which cannot change the response.

Payloads are canonical JSON through `roleward.engine.ports.store`: a write validates the contract
model, dumps it with `model_dump(mode="json")` and stores the SHA-256 of its canonical bytes in
`content_hash`; a read decodes the stored payload through the contract model named by
`record_type`, re-encodes it and compares hashes before returning it. A payload changed outside the
store therefore fails on read instead of being handed out as a loose dictionary.

The write transaction
---------------------
`write_transaction` is **the only place in the codebase that opens a write transaction**. It takes
`BEGIN IMMEDIATE` on one connection so two writers cannot both read the same current version and
then both write the next one, and it commits exactly once at the end of the block. Everything a
commit writes — version checks, record inserts, the `superseded_by` update, and later the journal,
idempotency row and operation-run state — runs on the connection it yields.

Nothing slow may happen inside that block: no model gateway call, no search, no HTTP request. A
caller prepares every payload, timestamp and expected version before entering and passes only
validated models, and C4's guard test fails the build if a gateway call observes an open write
transaction. Read-only work uses `read_transaction`, an ordinary deferred transaction that never
commits.
"""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from typing import Any, Final, cast

from pydantic import ValidationError
from sqlalchemy import ColumnElement, Connection, Engine, Row, insert, select, update

from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, RECORDS
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import JourneyId, PersistedId
from roleward.engine.contracts.journey import JourneyMode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    RECORD_MODELS,
    ConflictFailure,
    InvalidDocumentFailure,
    JourneyRecord,
    NotFoundFailure,
    RecordType,
    StoredRecord,
    payload_content_hash,
    record_type_of,
    require_single_version,
)

#: Columns one record read selects, written out rather than `SELECT *` so a metadata change cannot
#: silently widen what the store decodes.
_RECORD_SELECT: Final = select(
    RECORDS.c.record_id,
    RECORDS.c.version,
    RECORDS.c.record_type,
    RECORDS.c.schema_version,
    RECORDS.c.owner_id,
    RECORDS.c.journey_id,
    RECORDS.c.payload,
    RECORDS.c.content_hash,
    RECORDS.c.created_at,
)

#: Columns one journey read selects, written out for the same reason.
_JOURNEY_SELECT: Final = select(
    JOURNEYS.c.journey_id,
    JOURNEYS.c.owner_id,
    JOURNEYS.c.mode,
    JOURNEYS.c.status,
    JOURNEYS.c.title,
    JOURNEYS.c.target_date,
    JOURNEYS.c.hours_per_week,
    JOURNEYS.c.capacity_minutes,
    JOURNEYS.c.updated_at,
    JOURNEYS.c.version,
)


@contextmanager
def read_transaction(engine: Engine) -> Generator[Connection]:
    """Yield one connection for a deferred, read-only transaction.

    Args:
        engine: Engine returned by `create_sqlite_engine`.

    Yields:
        A connection on which SQLAlchemy begins an ordinary deferred transaction at the first
        statement. Nothing is committed; closing the connection discards the read transaction.

    Notes:
        A read must not take the write lock, so this helper never opens `BEGIN IMMEDIATE`. Its
        counterpart `write_transaction` is the only place that does, and the asymmetry is the
        documented rule of ADR-002 section "Engine and connection baseline".
    """
    with engine.connect() as connection:
        yield connection


@contextmanager
def write_transaction(engine: Engine) -> Generator[Connection]:
    """Open the repository's one write transaction and commit it exactly once.

    Args:
        engine: Engine returned by `create_sqlite_engine`.

    Yields:
        A connection inside `BEGIN IMMEDIATE`. Every statement of one commit runs on it, including
        the version check that decides which version this commit writes.

    Raises:
        Exception: Whatever the block raised, after rolling the transaction back. A failed commit
            leaves the previous state intact; only a raise out of the block can do that.

    Notes:
        This is the single place in the codebase that opens a write transaction, and the only place
        that commits authoritative state. `BEGIN IMMEDIATE` takes SQLite's write lock before the
        first read, so a second writer waits (bounded by `busy_timeout`) instead of reading a
        version the first writer is about to replace. The connection runs in DBAPI autocommit mode
        because the stdlib driver would otherwise emit its own `BEGIN` in front of the first
        insert; SQLAlchemy restores the pooled connection's normal isolation level when it is
        returned.

        No model, search or HTTP call belongs inside this block: those happen before the caller
        opens it, which is what keeps the write short and the transaction free of network latency.
        C4 adds the guard test that proves a gateway call cannot observe an open write transaction.
    """
    with engine.connect() as connection:
        raw = connection.execution_options(isolation_level="AUTOCOMMIT")
        raw.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield raw
        except BaseException:
            raw.exec_driver_sql("ROLLBACK")
            raise
        else:
            raw.exec_driver_sql("COMMIT")


class SqliteRecordStore:
    """`RecordStore` implementation over the SQLite schema C1 created.

    One instance wraps one engine and owns no state of its own, so it is safe to build per request
    while the engine and its pool are shared. Every method takes the caller's scope first and
    filters on it inside the statement.

    Attributes:
        _engine: Engine the store borrows connections from; never owned or disposed here.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the store to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; its pool supplies every connection
                the store uses.
        """
        self._engine = engine

    def read(
        self, scope: Scope, record_id: PersistedId, version: int | None = None
    ) -> StoredRecord[StrictModel]:
        """Read one record version inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            record_id: Record to read.
            version: Exact version to read, or `None` for the current (highest) version.

        Returns:
            The decoded record, after its `content_hash` was recomputed and matched.

        Raises:
            NotFoundFailure: If no such version is visible in the scope. A foreign identifier and
                an unknown identifier raise the identical failure, because the statement filters
                on the scope and no second lookup distinguishes them.
            InvalidDocumentFailure: If the stored payload no longer matches its contract model or
                its hash, or the stored record type is unsupported.
        """
        statement = _RECORD_SELECT.where(*_scope_filter(scope), RECORDS.c.record_id == record_id)
        if version is None:
            statement = statement.order_by(RECORDS.c.version.desc()).limit(1)
        else:
            statement = statement.where(RECORDS.c.version == version)
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            # The one exit for both "not yours" and "not there": no fallback query may be added
            # here without breaking the no-existence-oracle rule (D-06).
            raise NotFoundFailure()
        return _decode_record(row)

    def list(self, scope: Scope, record_type: RecordType) -> tuple[StoredRecord[StrictModel], ...]:
        """List the current versions of one record type inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            record_type: Registered record type to list.

        Returns:
            The current version of each matching record, ordered by `record_id`. A superseded
            version is history and is only reachable through `read(version=...)`.

        Raises:
            InvalidDocumentFailure: If a stored payload or record type does not decode.
        """
        statement = _RECORD_SELECT.where(
            *_scope_filter(scope),
            RECORDS.c.record_type == record_type.value,
            RECORDS.c.superseded_by.is_(None),
        ).order_by(RECORDS.c.record_id)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement).all()
        return tuple(_decode_record(row) for row in rows)

    def put(
        self,
        scope: Scope,
        record_id: PersistedId,
        payload: StrictModel,
        *,
        created_at: datetime,
        expected_version: int | None,
    ) -> int:
        """Commit one new record version inside a single write transaction.

        Args:
            scope: Owner and optional journey the row is scoped to; the scope columns are written
                from here, never from the payload.
            record_id: Record to create or supersede.
            payload: Validated contract model; its class selects the stored record type.
            created_at: Commit timestamp from the caller's clock; it must be timezone-aware.
            expected_version: Current version the caller last read, or `None` when it asserts the
                record does not exist yet.

        Returns:
            The new monotonically incremented version.

        Raises:
            NotFoundFailure: If `expected_version` is set and no version is visible in the scope,
                if `expected_version` is `None` and the identifier already exists outside the
                scope, or if the scope's journey is not this owner's. All three raise the same
                failure an equivalent read raises.
            ConflictFailure: If the stored version differs from `expected_version`, including a
                create request for a record that already exists. Nothing is written: the raise
                rolls the transaction back.
            InvalidDocumentFailure: If the payload's model has no registered record type, if the
                identifier's stored versions use another type already, or if the record type has
                exactly one immutable version and a version already exists
                (`require_single_version`). A captured source is written once with its own
                identifier and never superseded. Nothing is written.
            ValueError: If `created_at` is naive or `expected_version` is not positive; both are
                caller defects rather than domain outcomes (D-06).
        """
        with write_transaction(self._engine) as connection:
            return write_record_version(
                connection,
                scope,
                record_id,
                payload,
                created_at=created_at,
                expected_version=expected_version,
            )

    def read_journey(self, scope: Scope, journey_id: JourneyId) -> JourneyRecord:
        """Read one journey through the typed `journeys` read model.

        Args:
            scope: Owner the caller is authorised for. When the scope also names a journey, the
                result is restricted to that journey inside the statement.
            journey_id: Journey to read.

        Returns:
            The typed projection row: mode as an enum, minutes as integers, a date deadline and
            timezone-aware timestamps.

        Raises:
            NotFoundFailure: If the journey is not visible in the scope, identical to the failure
                an unknown identifier raises.
            InvalidDocumentFailure: If a stored column cannot be typed, for example a fractional
                weekly capacity or a malformed timestamp.
        """
        statement = _JOURNEY_SELECT.where(JOURNEYS.c.journey_id == journey_id)
        if scope.journey_id is not None:
            # A journey-bound operation may only read its own journey; applying that as a
            # predicate keeps it a scope rule rather than a check after the fetch.
            statement = statement.where(JOURNEYS.c.journey_id == scope.journey_id)
        statement = statement.where(JOURNEYS.c.owner_id == scope.owner_id)
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _decode_journey(row)

    def list_journeys(self, scope: Scope) -> tuple[JourneyRecord, ...]:
        """List the journeys one owner holds, newest change first.

        Args:
            scope: Owner the caller is authorised for. A journey-bound scope narrows the result to
                that journey, stated as a predicate rather than filtered after the fetch.

        Returns:
            The typed projection rows, newest `updated_at` first with ties broken by `journey_id`
            ascending. An owner with no journey receives an empty tuple.

        Raises:
            InvalidDocumentFailure: If a stored column of a listed journey cannot be typed.

        Notes:
            The order is applied in SQL so the page is deterministic before any row is decoded, and
            every stored `updated_at` is ISO-8601 UTC from the one timestamp formatter, whose text
            order is chronological order. `journey_id` is the tie-break because two journeys of one
            owner can share an instant — fixture rows and a bulk import both do — and a list that
            reordered itself between two calls would be a UI that moves without a change.
        """
        statement = _JOURNEY_SELECT.where(JOURNEYS.c.owner_id == scope.owner_id)
        if scope.journey_id is not None:
            statement = statement.where(JOURNEYS.c.journey_id == scope.journey_id)
        statement = statement.order_by(JOURNEYS.c.updated_at.desc(), JOURNEYS.c.journey_id)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement).all()
        return tuple(_decode_journey(row) for row in rows)


def _scope_filter(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Build the SQL predicates that keep one statement inside the caller's scope.

    Args:
        scope: Owner and optional journey from the authenticated invocation.

    Returns:
        A tuple of predicates: `owner_id` always, plus `journey_id` when the scope names a journey.
        An owner-scoped call (journey `None`) therefore sees every record of that owner, including
        journey-scoped rows, which is what a journey list needs; a journey-scoped call sees only
        that journey.

    Notes:
        The predicates are applied to the statement, never to a fetched row, so a row outside the
        scope is not read at all.
    """
    predicates: list[ColumnElement[bool]] = [RECORDS.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(RECORDS.c.journey_id == scope.journey_id)
    return tuple(predicates)


def write_record_version(
    connection: Connection,
    scope: Scope,
    record_id: PersistedId,
    payload: StrictModel,
    *,
    created_at: datetime,
    expected_version: int | None,
    skip_identical: bool = False,
) -> int:
    """Write one record version on a connection the caller already holds open.

    This is the row-writing body of `SqliteRecordStore.put`, lifted out so a second transaction
    owner — the analysis-run committer, which writes a run, its analysis and the records that
    analysis derived in one `BEGIN IMMEDIATE` — can write a record row without opening a second
    transaction and without a second copy of the version, supersession or scope rules.

    Args:
        connection: Connection inside the caller's write transaction. The journey guard, the
            version check, the insert and the supersession update all run on it, under the write
            lock the caller took, so no other writer can insert between the read and the write.
        scope: Owner and optional journey the row is scoped to; the scope columns are written from
            here, never from the payload.
        record_id: Record to create or supersede.
        payload: Validated contract model; its class selects the stored record type.
        created_at: Commit timestamp from the caller's clock; it must be timezone-aware.
        expected_version: Current version the caller last read, or `None` when it asserts the
            record does not exist yet.
        skip_identical: When True, an already stored version of this identifier whose payload hash
            equals this payload's is reused instead of refused: the current version is returned and
            nothing is written. A stored version that differs still raises `ConflictFailure`, so an
            identical write can be repeated and a changed one can never overwrite a record
            silently. `put` leaves this False, which is the write it has always performed.

    Returns:
        The new, monotonically incremented version, or the current version when an identical
        version was skipped.

    Raises:
        NotFoundFailure: If `expected_version` is given but no version is visible in the scope, if
            `expected_version` is `None` and the identifier already exists outside the scope, or if
            the scope names a journey this owner does not have.
        ConflictFailure: If the stored version differs from `expected_version`, including a create
            request for a record that already exists with another payload.
        InvalidDocumentFailure: If the payload's model has no registered record type, if the
            record's committed versions already use a different type, or if the record type has
            exactly one immutable version and a version already exists.
        ValueError: If `created_at` is naive or `expected_version` is not positive.
    """
    if expected_version is not None and expected_version < 1:
        raise ValueError("expected_version must be a positive record version, or None to create")
    created_at_text = _timestamp_text(created_at)
    record_type = record_type_of(payload)
    payload_value = payload.model_dump(mode="json")
    content_hash = payload_content_hash(payload_value)
    if scope.journey_id is not None and not _journey_in_scope(connection, scope):
        # The foreign key would only prove the journey exists, not that it is this owner's:
        # binding a row to someone else's journey is the same not-found as reading one.
        raise NotFoundFailure()
    # The version check runs under the write lock the caller opened, so no other writer can insert
    # between this read and the insert below.
    current = _current_record(connection, scope, record_id)
    current_version: int | None = None
    if current is None:
        if expected_version is not None:
            raise ConflictFailure(expected_version=expected_version, actual_version=0)
        if _record_id_exists(connection, record_id):
            # The identifier belongs to a scope this caller cannot see: remember that this is the
            # same failure a foreign read raises, never a distinct one.
            raise NotFoundFailure()
        new_version = 1
    else:
        current_version, current_type = current
        if current_type != record_type.value:
            # A record is one thing for its whole life: letting version 2 claim another contract
            # would make read(version=1) and read(version=2) disagree about the type D-04 derives
            # from the identifier.
            raise InvalidDocumentFailure(
                "a record cannot change its record type between versions",
                record_id=record_id,
                field="record_type",
            )
        if expected_version is None:
            if (
                skip_identical
                and _stored_content_hash(connection, scope, record_id, current_version)
                == content_hash
            ):
                # The same bytes are already stored at this identifier, so the write is the
                # repeat of a commit this scope already holds: nothing is written and no second
                # version is invented.
                return current_version
            raise ConflictFailure(expected_version=0, actual_version=current_version)
        if expected_version != current_version:
            raise ConflictFailure(expected_version=expected_version, actual_version=current_version)
        # Only now, with the caller's expectation matching what is stored, is a second version a
        # statement about the record's kind rather than a stale read. A captured source has one
        # immutable version; every other record type keeps its history. The partial unique index
        # `uq_records_source_single_version` is the backstop, so this raises the typed refusal
        # before any driver error can reach a caller.
        require_single_version(record_type.value, record_id, stored_version=current_version)
        new_version = current_version + 1
    connection.execute(
        insert(RECORDS).values(
            record_id=record_id,
            version=new_version,
            record_type=record_type.value,
            schema_version=_schema_version(payload),
            owner_id=scope.owner_id,
            journey_id=scope.journey_id,
            payload=payload_value,
            content_hash=content_hash,
            created_at=created_at_text,
            superseded_by=None,
        )
    )
    if current_version is not None:
        # New row first, then the previous row's forward pointer: the schema's check constraint
        # requires `superseded_by` to be greater than the version it sits on.
        _mark_superseded(
            connection,
            scope,
            record_id,
            previous_version=current_version,
            new_version=new_version,
        )
    return new_version


def _stored_content_hash(
    connection: Connection, scope: Scope, record_id: PersistedId, version: int
) -> str:
    """Return the stored payload hash of one record version inside the caller's scope.

    Args:
        connection: Connection inside the write transaction that is deciding whether to write.
        scope: Owner and optional journey the caller is authorised for; the statement filters on it.
        record_id: Record whose stored hash is wanted.
        version: Exact version to read the hash of.

    Returns:
        The `content_hash` the store wrote when that version was committed.

    Raises:
        RuntimeError: If no visible row carries that version. The caller read the version in the
            same transaction, so a missing row is a defect rather than a domain outcome (D-06).
    """
    statement = select(RECORDS.c.content_hash).where(
        *_scope_filter(scope),
        RECORDS.c.record_id == record_id,
        RECORDS.c.version == version,
    )
    stored = connection.execute(statement).scalar_one_or_none()
    if stored is None:
        raise RuntimeError(
            "a record version the write transaction just read is not visible to it; the version "
            "check and the supersession read must share one connection"
        )
    return str(stored)


def _current_record(
    connection: Connection, scope: Scope, record_id: PersistedId
) -> tuple[int, str] | None:
    """Return the highest visible version of one record with its stored type.

    Args:
        connection: Connection inside the write transaction that will act on the result.
        scope: Owner and optional journey the caller is authorised for.
        record_id: Record whose current version is wanted.

    Returns:
        The highest version stored in the caller's scope together with its `record_type`, or
        `None` when no version is visible.

    Notes:
        The lookup is scope-filtered like every read, so a foreign record and a missing record both
        return `None` and the caller answers them identically. The type travels with the version so
        the write can refuse a version that would change what the record is.
    """
    statement = (
        select(RECORDS.c.version, RECORDS.c.record_type)
        .where(*_scope_filter(scope), RECORDS.c.record_id == record_id)
        .order_by(RECORDS.c.version.desc())
        .limit(1)
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        return None
    version: int
    record_type: str
    version, record_type = row
    return version, record_type


def _journey_in_scope(connection: Connection, scope: Scope) -> bool:
    """Report whether the journey a scope names belongs to the scope's owner.

    Args:
        connection: Connection inside the write transaction that is about to bind a row to it.
        scope: Scope whose `journey_id` is not `None`.

    Returns:
        True when a journey with that identifier exists for `scope.owner_id`.

    Notes:
        `records.journey_id` is a single-column foreign key, so it proves the journey exists but not
        that it belongs to the writing owner. This check closes that gap before an insert, and its
        failure is the same `NotFoundFailure` a foreign read raises.
    """
    statement = (
        select(JOURNEYS.c.journey_id)
        .where(JOURNEYS.c.journey_id == scope.journey_id, JOURNEYS.c.owner_id == scope.owner_id)
        .limit(1)
    )
    return connection.execute(statement).scalar_one_or_none() is not None


def _record_id_exists(connection: Connection, record_id: PersistedId) -> bool:
    """Report whether any owner already holds a version of this identifier.

    Args:
        connection: Connection inside the write transaction, after the scoped lookup found nothing.
        record_id: Record about to be created.

    Returns:
        True when at least one row with this `record_id` exists, whoever its owner is.

    Notes:
        This is the store's only unscoped query and it is safe: it runs only on the create path,
        returns no column of the row, and its result changes nothing the caller can observe. A
        record outside the scope raises the same `NotFoundFailure` a foreign read raises; a
        genuinely new identifier is created. Without the check the insert would fail on the
        `(record_id, version)` key and leak the collision as a driver error.
    """
    statement = select(RECORDS.c.record_id).where(RECORDS.c.record_id == record_id).limit(1)
    return connection.execute(statement).scalar_one_or_none() is not None


def _mark_superseded(
    connection: Connection,
    scope: Scope,
    record_id: PersistedId,
    *,
    previous_version: int,
    new_version: int,
) -> None:
    """Point one previous version's `superseded_by` at the version that replaced it.

    Args:
        connection: Connection inside the write transaction that inserted `new_version`.
        scope: Owner and optional journey the caller is authorised for; the update is filtered on
            it so a commit can never rewrite a row it could not read.
        record_id: Record being superseded.
        previous_version: Version that is now history.
        new_version: Version whose row was just inserted.

    Raises:
        RuntimeError: If the update did not touch exactly one row. Inside `BEGIN IMMEDIATE` that
            cannot happen, so it is a defect rather than a domain outcome (D-06).
    """
    result = connection.execute(
        update(RECORDS)
        .where(
            *_scope_filter(scope),
            RECORDS.c.record_id == record_id,
            RECORDS.c.version == previous_version,
        )
        .values(superseded_by=new_version)
    )
    if result.rowcount != 1:
        raise RuntimeError(
            "supersession updated "
            f"{result.rowcount} rows for {record_id} version {previous_version}; the write "
            "transaction should have made exactly one row visible"
        )


def _schema_version(payload: StrictModel) -> int:
    """Return the contract schema version a payload was written under.

    Args:
        payload: Validated contract model carrying `schema_version`.

    Returns:
        The model's contract version as the plain integer the `records` column stores.
    """
    return int(payload.schema_version)


def _decode_record(row: Row[*tuple[Any, ...]]) -> StoredRecord[StrictModel]:
    """Decode one `records` row through its contract model and verify its content hash.

    Args:
        row: One selected row of differently typed columns, so the row itself is `Row[Any]`; every
            value is narrowed by the helpers below before it reaches the record.

    Returns:
        The typed record with a re-verified `content_hash`.

    Raises:
        InvalidDocumentFailure: If a column cannot be typed, the record type is unsupported, the
            payload no longer matches its contract model, or the recomputed canonical hash differs
            from the stored one. No payload text appears in the failure.
    """
    record_id = _require_text(row.record_id, field="record_id", record_id=None)
    record_type = _require_record_type(row.record_type, record_id)
    model = RECORD_MODELS[record_type]
    try:
        payload = model.model_validate(row.payload)
    except ValidationError as error:
        raise InvalidDocumentFailure(
            "the stored payload no longer matches its contract model",
            record_id=record_id,
            field="payload",
        ) from error
    stored_hash = _require_text(row.content_hash, field="content_hash", record_id=record_id)
    if payload_content_hash(payload.model_dump(mode="json")) != stored_hash:
        raise InvalidDocumentFailure(
            "the stored payload does not match its content hash; the row was changed outside the "
            "store",
            record_id=record_id,
            field="content_hash",
        )
    return StoredRecord(
        record_id=record_id,
        record_type=record_type,
        version=_require_positive_int(row.version, field="version", record_id=record_id),
        schema_version=_require_positive_int(
            row.schema_version, field="schema_version", record_id=record_id
        ),
        owner_id=_require_text(row.owner_id, field="owner_id", record_id=record_id),
        journey_id=_optional_text(row.journey_id, field="journey_id", record_id=record_id),
        content_hash=stored_hash,
        created_at=_parse_timestamp(row.created_at, field="created_at", record_id=record_id),
        payload=payload,
    )


def _decode_journey(row: Row[*tuple[Any, ...]]) -> JourneyRecord:
    """Decode one `journeys` row into the typed read model.

    Args:
        row: One selected row of differently typed columns, so the row itself is `Row[Any]`; every
            value is narrowed by the helpers below before it reaches the read model.

    Returns:
        The typed projection row, with integer minutes, a date deadline and aware timestamps.

    Raises:
        InvalidDocumentFailure: If a column cannot be typed: an unknown mode, a fractional or
            negative capacity, an unparseable date or timestamp, or an empty title or status.
    """
    journey_id = _require_text(row.journey_id, field="journey_id", record_id=None)
    return JourneyRecord(
        journey_id=journey_id,
        owner_id=_require_text(row.owner_id, field="owner_id", record_id=journey_id),
        mode=_require_mode(row.mode, journey_id),
        status=_require_text(row.status, field="status", record_id=journey_id),
        title=_require_text(row.title, field="title", record_id=journey_id),
        target_date=_parse_date(row.target_date, journey_id),
        hours_per_week=_require_positive_int(
            row.hours_per_week, field="hours_per_week", record_id=journey_id
        ),
        capacity_minutes=_parse_capacity(row.capacity_minutes, journey_id),
        updated_at=_parse_timestamp(row.updated_at, field="updated_at", record_id=journey_id),
        version=_require_positive_int(row.version, field="version", record_id=journey_id),
    )


def _require_text(value: object, *, field: str, record_id: str | None) -> str:
    """Require a stored column to hold non-blank text.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        record_id: Record being decoded, when its identifier is already known.

    Returns:
        The text, unchanged.

    Raises:
        InvalidDocumentFailure: If the value is not a non-blank string.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(
            f"the stored {field} is not non-blank text", record_id=record_id, field=field
        )
    return value


def _optional_text(value: object, *, field: str, record_id: str | None) -> str | None:
    """Require a nullable stored column to hold `NULL` or non-blank text.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        record_id: Record being decoded.

    Returns:
        `None` for SQL `NULL`, otherwise the text.

    Raises:
        InvalidDocumentFailure: If the value is neither `None` nor non-blank text.
    """
    if value is None:
        return None
    return _require_text(value, field=field, record_id=record_id)


def _require_positive_int(value: object, *, field: str, record_id: str | None) -> int:
    """Require a stored column to hold a positive integer, excluding booleans.

    Args:
        value: Raw column value from a selected row.
        field: Column name reported in the failure.
        record_id: Record being decoded.

    Returns:
        The integer, unchanged.

    Raises:
        InvalidDocumentFailure: If the value is not an integer, is a boolean, or is below one. A
            fractional value here means a writer ignored the integer-minutes rule.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidDocumentFailure(
            f"the stored {field} is not a positive integer", record_id=record_id, field=field
        )
    return value


def _require_record_type(value: object, record_id: str) -> RecordType:
    """Require a stored record type to be one this store decodes.

    Args:
        value: Raw `records.record_type` value.
        record_id: Record being decoded, for the failure details.

    Returns:
        The registered record type.

    Raises:
        InvalidDocumentFailure: If the value is not text or not a supported type. Guessing a model
            for an unknown type would decode one record as another.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            "the stored record_type is not text", record_id=record_id, field="record_type"
        )
    try:
        return RecordType(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored record_type is not supported by this store; the record was written by a "
            "newer schema or by hand",
            record_id=record_id,
            field="record_type",
        ) from error


def _require_mode(value: object, journey_id: str) -> JourneyMode:
    """Require a stored journey mode to be one the contract defines.

    Args:
        value: Raw `journeys.mode` value.
        journey_id: Journey being decoded, for the failure details.

    Returns:
        The mode enum member.

    Raises:
        InvalidDocumentFailure: If the value is not text or not a known mode.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            "the stored mode is not text", record_id=journey_id, field="mode"
        )
    try:
        return JourneyMode(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored mode is not a journey mode this contract defines",
            record_id=journey_id,
            field="mode",
        ) from error


def _parse_date(value: object, journey_id: str) -> date | None:
    """Parse a nullable ISO-8601 date column.

    Args:
        value: Raw `journeys.target_date` value.
        journey_id: Journey being decoded, for the failure details.

    Returns:
        `None` for SQL `NULL`, otherwise the date.

    Raises:
        InvalidDocumentFailure: If the value is neither `None` nor an ISO-8601 calendar date.
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            "the stored target_date is not text", record_id=journey_id, field="target_date"
        )
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored target_date is not an ISO-8601 date",
            record_id=journey_id,
            field="target_date",
        ) from error


def _parse_capacity(value: object, journey_id: str) -> tuple[int, ...]:
    """Parse the per-week capacity array, keeping exact integer minutes.

    Args:
        value: Raw `journeys.capacity_minutes` JSON value.
        journey_id: Journey being decoded, for the failure details.

    Returns:
        The capacities in stored week order.

    Raises:
        InvalidDocumentFailure: If the value is not an array of nonnegative integers. A fractional
            entry means the integer-minutes rule was broken at write time (Engine Spec section 5.2).
    """
    if not isinstance(value, (list, tuple)):
        raise InvalidDocumentFailure(
            "the stored capacity_minutes is not a JSON array",
            record_id=journey_id,
            field="capacity_minutes",
        )
    entries = cast(Sequence[object], value)
    minutes: list[int] = []
    for entry in entries:
        if isinstance(entry, bool) or not isinstance(entry, int) or entry < 0:
            raise InvalidDocumentFailure(
                "the stored capacity_minutes contains an invalid count of minutes",
                record_id=journey_id,
                field="capacity_minutes",
            )
        minutes.append(entry)
    return tuple(minutes)


def _parse_timestamp(value: object, *, field: str, record_id: str | None) -> datetime:
    """Parse a timezone-aware ISO-8601 timestamp column into UTC.

    Args:
        value: Raw timestamp column value.
        field: Column name reported in the failure.
        record_id: Record or journey being decoded.

    Returns:
        The instant in UTC, so a comparison never depends on the stored offset spelling.

    Raises:
        InvalidDocumentFailure: If the value is not text, not ISO-8601, or carries no timezone.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            f"the stored {field} is not text", record_id=record_id, field=field
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            f"the stored {field} is not an ISO-8601 timestamp", record_id=record_id, field=field
        ) from error
    if parsed.utcoffset() is None:
        raise InvalidDocumentFailure(
            f"the stored {field} carries no timezone", record_id=record_id, field=field
        )
    return parsed.astimezone(UTC)


def _timestamp_text(created_at: datetime) -> str:
    """Render a commit timestamp as the ISO-8601 UTC text the schema stores.

    Args:
        created_at: Timestamp from the caller's clock.

    Returns:
        The instant in UTC as ISO-8601 text, the format every timestamp column holds.

    Raises:
        ValueError: If the timestamp is naive. A stored time without an offset would compare as
            local time on one machine and UTC on another.
    """
    if created_at.utcoffset() is None:
        raise ValueError("created_at must carry a timezone")
    return created_at.astimezone(UTC).isoformat()
