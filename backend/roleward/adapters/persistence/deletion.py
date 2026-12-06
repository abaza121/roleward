"""SQLite implementation of the one-transaction journey deletion (I4.07; D-18).

`SqliteJourneyDeletionStore` implements `JourneyDeletionStore` from
`roleward.engine.runtime.deletion` over the tables revisions `0001`–`0005` created. It adds no
table, column, index, trigger or migration: every family it removes and every receipt column it
writes already exists.

One transaction, one lock, one commit
-------------------------------------
`delete_journey` opens the repository's one write transaction
(`roleward.adapters.persistence.sqlite.store.write_transaction`), which takes `BEGIN IMMEDIATE`
before the first read. The journey version is read and compared inside that transaction, so no
other writer can change the journey between the version check and the deletes, and the receipt is
inserted before the block commits. A raise anywhere in the block — a stale version, a driver
refusal, an injected constraint failure — rolls the whole transaction back, so a caller never
observes a partial deletion.

The deletion order is the foreign-key order
-------------------------------------------
The rows are removed children first:

1. `passage_fts` and `passages` — the derived index and its rows. FTS5 rows are deleted explicitly
   rather than left to the `passages_fts_*` trigger so the receipt can count them, and deleting the
   passage rows afterwards leaves the trigger with nothing to do.
2. `lessons`, `plan_documents`, `notebooks` and `projections` — derived views that reference the
   journey.
3. `spend_ledger`, `operation_run_checkpoints`, `idempotency_keys` and `operation_runs` — accounting
   and durable run state, with the replay guards removed before the runs they name.
4. `events`, `records` and finally `journeys` — the journal, every version of every journey record,
   and the row all of them reference.

`records` goes after `passages` because a passage carries a composite foreign key to the exact
source version it was cut from; the reverse order would delete a passage through its cascade while
its index row also awaited the trigger. Every statement filters `owner_id` and `journey_id`, so the
deletion cannot reach another owner's or another journey's rows, and a row with `journey_id NULL` is
outside it entirely — that is how public and owner-scoped sources stay.

Counts before deletes, receipt after
-------------------------------------
Under the write lock, every family's row count is measured before any delete runs, so the receipt
states exactly what the transaction removed rather than what a driver's `rowcount` reported. The
counts are passed through `receipt_counts`, which fixes their order and refuses a missing family,
and `DeletionReceipt.build` computes the hash of the same values. The receipt row is scoped to the
caller's owner and carries only the target, the journey identifier, the counts, the instant and the
hash; no title, payload, excerpt, locator or claim can reach it.

Errors
------
A journey outside the caller's owner or scope raises the argument-less `NotFoundFailure` before
anything is written, so deleting a foreign journey is the same response as deleting one that never
existed. A version mismatch raises `ConflictFailure` with `STALE_VERSION` and both versions. Any
driver refusal is translated into `JourneyDeletionFailure`, a `ValidationFailure` with safe text,
after the transaction has rolled back; no SQLAlchemy exception escapes this adapter.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Final

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Select,
    Table,
    column,
    delete,
    func,
    insert,
    select,
    table,
)
from sqlalchemy.exc import DBAPIError

from roleward.adapters.persistence.sqlite.metadata import (
    DELETION_RECEIPTS,
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    LESSONS,
    NOTEBOOKS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    PASSAGES,
    PLAN_DOCUMENTS,
    PROJECTIONS,
    RECORDS,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import (
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    write_transaction,
)
from roleward.engine.contracts.deletion import DeletionReceipt, DeletionTarget
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure
from roleward.engine.runtime.deletion import receipt_counts
from roleward.engine.runtime.errors import ValidationFailure

#: The FTS5 index as a lightweight table clause.
#:
#: `passage_fts` is a virtual table, so Core metadata cannot declare it. Only its identifier column
#: is named here, and every statement filters it by an identifier the `passages` statement also
#: selected.
_PASSAGE_FTS: Final = table("passage_fts", column("passage_id"), column("text"))

#: Safe text a refused deletion carries; it names no row value and no table content.
DELETION_FAILURE_MESSAGE: Final[str] = (
    "The journey deletion could not be committed in one transaction, so nothing was removed; "
    "reload the journey and retry once the storage failure is resolved."
)


class JourneyDeletionFailure(ValidationFailure):
    """The deletion transaction was refused by storage, so the previous state remains.

    The one exit for a duplicate receipt, a foreign-key refusal and any other driver exception the
    deletion raises. The write transaction has already rolled back when this failure is built, so
    the journey, its records, its passages and their index rows are exactly as they were.
    """

    def __init__(self) -> None:
        """Build the fixed safe refusal of one rolled-back deletion."""
        super().__init__(ErrorCode.INVALID_DOCUMENT, DELETION_FAILURE_MESSAGE)


class SqliteJourneyDeletionStore:
    """`JourneyDeletionStore` over the 0001–0005 `records`, journal and derived tables.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock, no identifier factory and no transaction
    outside the one write transaction its method opens.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine the deletion transaction runs on.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine

    def delete_journey(
        self, scope: Scope, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeletionReceipt:
        """Delete one journey and its derived rows, then write its hashed receipt.

        Args:
            scope: Owner and journey authorisation. `scope.journey_id` is required and is the
                journey every statement filters on.
            expected_version: Version the caller last saw; compared under the write lock.
            deleted_at: Commit instant from the caller's clock; it must carry a timezone and is
                stored in UTC.

        Returns:
            The receipt written in the same transaction, with the measured count of every
            inventory family and the hash of exactly those values.

        Raises:
            ValueError: If the scope names no journey, the version is not positive or the instant
                is naive.
            NotFoundFailure: If the journey is not visible to this owner. Nothing is written.
            ConflictFailure: `STALE_VERSION` if the stored version differs; nothing is written.
            JourneyDeletionFailure: If storage refuses a row and rolls back. The journey and all
                its data remain.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError(
                "a journey deletion needs a journey-scoped authorisation; an owner-scoped scope is "
                "an account deletion (I4.09), not this operation."
            )
        if expected_version < 1:
            raise ValueError("a journey version is positive; expected_version must be at least 1")
        if deleted_at.utcoffset() is None:
            raise ValueError(
                "deleted_at must carry a timezone; a naive instant would be stored as local time "
                "on one machine and UTC on another"
            )
        # Store every instant in the repository's one UTC spelling, and hash the same value: a
        # receipt rebuilt from the stored column must verify against the hash it carries.
        stored_at = deleted_at.astimezone(UTC)
        try:
            with write_transaction(self._engine) as connection:
                stored_version = _journey_version(connection, scope)
                if stored_version != expected_version:
                    raise ConflictFailure(
                        expected_version=expected_version, actual_version=stored_version
                    )
                run_ids = select(OPERATION_RUNS.c.run_id).where(
                    *_journey_predicates(OPERATION_RUNS, scope)
                )
                passage_ids = select(PASSAGES.c.passage_id).where(
                    *_journey_predicates(PASSAGES, scope)
                )
                # 1. Measure every family before deleting anything. The write lock makes the
                #    counts exact, and the receipt states all of them in inventory order.
                counts = _count_inventory(connection, scope, run_ids, passage_ids)
                # 2. Remove the derived index before the rows it indexes. The explicit FTS delete
                #    gives the receipt a count; the passage delete's trigger then finds nothing.
                _remove_fts(connection, passage_ids)
                _remove(connection, PASSAGES, scope)
                # 3. Derived views, then accounting and run state, then the journal and records.
                _remove(connection, LESSONS, scope)
                _remove(connection, PLAN_DOCUMENTS, scope)
                _remove(connection, NOTEBOOKS, scope)
                _remove(connection, PROJECTIONS, scope)
                _remove(connection, SPEND_LEDGER, scope)
                _remove(connection, OPERATION_RUN_CHECKPOINTS, scope)
                _remove_idempotency_keys(connection, scope, run_ids)
                _remove(connection, OPERATION_RUNS, scope)
                _remove(connection, EVENTS, scope)
                _remove(connection, RECORDS, scope)
                _remove(connection, JOURNEYS, scope)
                # 4. The receipt is written last, after the journey it names is gone, and commits
                #    with every delete above or not at all.
                receipt = DeletionReceipt.build(
                    target=DeletionTarget.JOURNEY,
                    journey_id=journey_id,
                    counts=receipt_counts(counts),
                    deleted_at=stored_at,
                )
                connection.execute(
                    insert(DELETION_RECEIPTS).values(
                        owner_id=scope.owner_id,
                        receipt_hash=receipt.receipt_hash,
                        target=receipt.target.value,
                        journey_id=journey_id,
                        counts=[count.model_dump(mode="json") for count in receipt.counts],
                        deleted_at=_timestamp_text(stored_at),
                    )
                )
        except DBAPIError as error:
            raise JourneyDeletionFailure() from error
        return receipt


def _journey_version(connection: Connection, scope: Scope) -> int:
    """Read the version of the journey the scope names, inside the open write transaction.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`.
        scope: Owner and journey authorisation; both columns filter the statement.

    Returns:
        The stored optimistic journey version.

    Raises:
        NotFoundFailure: If no journey of this owner and scope exists. A foreign journey and a
            missing one are the same argument-less failure.
    """
    row = connection.execute(
        select(JOURNEYS.c.version).where(*_journey_predicates(JOURNEYS, scope))
    ).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return int(row[0])


def _count_inventory(
    connection: Connection,
    scope: Scope,
    run_ids: Select[tuple[str]],
    passage_ids: Select[tuple[str]],
) -> dict[str, int]:
    """Measure every inventory family before the deletion removes any of them.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`.
        scope: Owner and journey authorisation every statement filters on.
        run_ids: Select of the journey's operation run identifiers.
        passage_ids: Select of the journey's passage identifiers.

    Returns:
        Rows per inventory table, keyed exactly as `JOURNEY_DELETION_TABLES` names them. Every
        family is present, including one that holds no row.
    """
    return {
        "records": _count(connection, RECORDS, *_journey_predicates(RECORDS, scope)),
        "events": _count(connection, EVENTS, *_journey_predicates(EVENTS, scope)),
        "operation_runs": _count(
            connection, OPERATION_RUNS, *_journey_predicates(OPERATION_RUNS, scope)
        ),
        "operation_run_checkpoints": _count(
            connection,
            OPERATION_RUN_CHECKPOINTS,
            *_journey_predicates(OPERATION_RUN_CHECKPOINTS, scope),
        ),
        # The replay guard has no journey column; its run identifier is the only link, and only
        # runs of this owner and journey are named by the subquery.
        "idempotency_keys": _count(
            connection,
            IDEMPOTENCY_KEYS,
            IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
            IDEMPOTENCY_KEYS.c.run_id.in_(run_ids),
        ),
        "plan_documents": _count(
            connection, PLAN_DOCUMENTS, *_journey_predicates(PLAN_DOCUMENTS, scope)
        ),
        "notebooks": _count(connection, NOTEBOOKS, *_journey_predicates(NOTEBOOKS, scope)),
        "lessons": _count(connection, LESSONS, *_journey_predicates(LESSONS, scope)),
        "passages": _count(connection, PASSAGES, *_journey_predicates(PASSAGES, scope)),
        "passage_fts": _count_fts(connection, passage_ids),
        "projections": _count(connection, PROJECTIONS, *_journey_predicates(PROJECTIONS, scope)),
        "spend_ledger": _count(connection, SPEND_LEDGER, *_journey_predicates(SPEND_LEDGER, scope)),
        "journeys": _count(connection, JOURNEYS, *_journey_predicates(JOURNEYS, scope)),
    }


def _journey_predicates(table: Table, scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Build the two predicates that keep one statement on the scope's own journey.

    Args:
        table: Stored table whose `owner_id` and `journey_id` columns are filtered.
        scope: Owner and journey authorisation; its journey must be set.

    Returns:
        `owner_id` and `journey_id` equality predicates, applied inside the statement so a foreign
        row is never fetched and then discarded.

    Raises:
        ValueError: If the scope names no journey; a table-wide delete would be unscoped.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError(
            "a journey deletion needs a journey-scoped authorisation; an owner-scoped scope is an "
            "account deletion (I4.09), not this operation."
        )
    return (table.c.owner_id == scope.owner_id, table.c.journey_id == journey_id)


def _count(connection: Connection, table: Table, *predicates: ColumnElement[bool]) -> int:
    """Count the rows one scoped family holds.

    Args:
        connection: Connection inside the write transaction.
        table: Table whose rows are counted.
        predicates: Scope predicates every counted row must satisfy.

    Returns:
        The row count as an integer.
    """
    statement = select(func.count()).select_from(table).where(*predicates)
    return int(connection.execute(statement).scalar_one())


def _remove(connection: Connection, table: Table, scope: Scope) -> None:
    """Delete every row of one journey-scoped family.

    Args:
        connection: Connection inside the write transaction.
        table: Table whose rows are removed.
        scope: Owner and journey authorisation; both columns filter the delete.

    Returns:
        None. The family's rows were measured before the deletes, so no driver row count is used.
    """
    connection.execute(delete(table).where(*_journey_predicates(table, scope)))


def _count_fts(connection: Connection, passage_ids: Select[tuple[str]]) -> int:
    """Count the FTS index rows of the passages the deletion removes.

    Args:
        connection: Connection inside the write transaction.
        passage_ids: Select of the passage identifiers whose index rows are counted.

    Returns:
        The number of `passage_fts` rows the index holds for those passages.
    """
    statement = (
        select(func.count())
        .select_from(_PASSAGE_FTS)
        .where(_PASSAGE_FTS.c.passage_id.in_(passage_ids))
    )
    return int(connection.execute(statement).scalar_one())


def _remove_fts(connection: Connection, passage_ids: Select[tuple[str]]) -> None:
    """Delete the index rows of the passages the deletion removes, before those passages.

    Args:
        connection: Connection inside the write transaction.
        passage_ids: Select of the passage identifiers whose FTS rows are removed.

    Returns:
        None. The index rows were measured before this delete, so no driver row count is used.
    """
    connection.execute(delete(_PASSAGE_FTS).where(_PASSAGE_FTS.c.passage_id.in_(passage_ids)))


def _remove_idempotency_keys(
    connection: Connection, scope: Scope, run_ids: Select[tuple[str]]
) -> None:
    """Delete the replay guards whose operation run belongs to the journey.

    Args:
        connection: Connection inside the write transaction.
        scope: Owner the guards are scoped to; their table has no journey column.
        run_ids: Select of the journey's run identifiers; a guard's `run_id` is its only link.

    Returns:
        None. The guards were measured before the deletes, so no driver row count is used.
    """
    connection.execute(
        delete(IDEMPOTENCY_KEYS).where(
            IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
            IDEMPOTENCY_KEYS.c.run_id.in_(run_ids),
        )
    )
