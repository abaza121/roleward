"""SQLite implementation of one-transaction journey and account deletion (I4.07/I4.09; D-18/D-22).

`SqliteJourneyDeletionStore` implements `JourneyDeletionStore` and `AccountDeletionStore` from
`roleward.engine.runtime.deletion` over the tables revisions `0001`–`0006` created. It adds no
table, column, index, trigger or migration: every family it removes and every receipt column it
writes already exists.

Journey deletion
----------------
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
4. `events`, `records`, `goals` and finally `journeys` — the journal, every version of every journey
   record, every version of the journey's own goal, and the row all of them reference.

The goal family is deleted explicitly even though `goals.journey_id` cascades from `journeys`: the
receipt states a count for it, and a family the receipt names should be removed by a statement this
adapter ran rather than only by the cascade the journey row happens to trigger.

The owner-scoped `skill_profiles` family is never touched here. It has no journey column at all
(ADR-014 §3), so a journey deletion cannot reach it, and the receipt counts no family the deletion
did not remove.

`records` goes after `passages` because a passage carries a composite foreign key to the exact
source version it was cut from; the reverse order would delete a passage through its cascade while
its index row also awaited the trigger. Every statement filters `owner_id` and `journey_id`, so the
deletion cannot reach another owner's or another journey's rows, and a row with `journey_id NULL` is
outside it entirely — that is how public and owner-scoped sources stay.

Account deletion extends the same transaction to every journey
--------------------------------------------------------------
`delete_account` filters only on `owner_id` for a journey-scoped family, and additionally requires
`journey_id IS NOT NULL`, so every journey of the owner is removed while a row whose `journey_id`
is `NULL` — an owner-scoped public source, its passages and runs — stays exactly as it was. It then
removes the owner's prior receipts, the owner's skill profiles, every session and the credential
row. The `owners` anchor stays: it is the principal identity the account receipt is scoped to, and
the receipt must outlive the account it describes. Removing the anchor would cascade the receipt row
away through its foreign key and leave no readable evidence that the deletion happened.

The account generation
-----------------------
No stored column versions an account, so the account generation is derived under the write lock from
the owner's journeys: the highest `journeys.version` the owner currently reports, or `1` before a
journey has advanced. A client that read the journey versions can compute it, and a journey edited
after the learner confirmed the deletion moves it, so a stale confirmation is refused with both
values instead of removing data the learner had not seen.

Counts before deletes, receipt after
-------------------------------------
Under the write lock, every family's row count is measured before any delete runs, so the receipt
states exactly what the transaction removed rather than what a driver's `rowcount` reported. The
counts are passed through `receipt_counts` or `account_receipt_counts`, which fix their order and
refuse a missing family, and `DeletionReceipt.build` computes the hash of the same values. The
receipt row carries only the target, the journey identifier (always `NULL` for an account), the
counts, the instant and the hash; no title, payload, excerpt, locator or claim can reach it.

The four I5 count columns
-------------------------
`deletion_receipts` also carries `goal_count`, `skill_profile_count`, `path_count` and
`progress_count`, which `0006_goal_layer` appended. They are filled from the same measured counts
the JSON inventory is built from, never from a constant: `goal_count` and `skill_profile_count`
are the `goals` and `skill_profiles` families, `path_count` is the journey's `skill_path`
projections and `progress_count` its `path_progress` projections. A family that held no row states
`0`, because a receipt that omitted it would understate the deletion. The `goal_gap` projections
are derived from the goal and travel in the family-wide `projections` count, which already states
every kind.

The journey receipt fills the same four columns, with the profile column at `0` by construction: a
journey deletion never removes a profile, so its receipt must not claim to have removed one.

Errors
------
A journey or account outside the caller's owner or scope raises the argument-less
`NotFoundFailure` before anything is written, so deleting a foreign record is the same response as
deleting one that never existed. A version mismatch raises `ConflictFailure` with `STALE_VERSION`
and both versions. Any driver refusal is translated into `JourneyDeletionFailure` or
`AccountDeletionFailure`, a `ValidationFailure` with safe text, after the transaction has rolled
back; no SQLAlchemy exception escapes this adapter.
"""

from __future__ import annotations

from collections.abc import Mapping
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
    ACCOUNTS,
    DELETION_RECEIPTS,
    EVENTS,
    GOALS,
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
    SESSIONS,
    SKILL_PROFILES,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import (
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    write_transaction,
)
from roleward.engine.contracts.deletion import (
    DeleteSourceResult,
    DeletionReceipt,
    DeletionTarget,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, NotFoundFailure, RecordType
from roleward.engine.runtime.deletion import account_receipt_counts, receipt_counts
from roleward.engine.runtime.errors import ValidationFailure

#: The FTS5 index as a lightweight table clause.
#:
#: `passage_fts` is a virtual table, so Core metadata cannot declare it. Only its identifier column
#: is named here, and every statement filters it by an identifier the `passages` statement also
#: selected.
_PASSAGE_FTS: Final = table("passage_fts", column("passage_id"), column("text"))

#: Safe text a refused journey deletion carries; it names no row value and no table content.
DELETION_FAILURE_MESSAGE: Final[str] = (
    "The journey deletion could not be committed in one transaction, so nothing was removed; "
    "reload the journey and retry once the storage failure is resolved."
)

#: Safe text a refused account deletion carries; it names no row value and no table content.
ACCOUNT_DELETION_FAILURE_MESSAGE: Final[str] = (
    "The account deletion could not be committed in one transaction, so nothing was removed; "
    "reload the account and retry once the storage failure is resolved."
)

#: The two projection kinds the derived path and its step progress are stored under (I5).
#:
#: `goal_gap` is deliberately absent: it belongs to the goal's own derivation and is already counted
#: inside the family-wide `projections` number, so a fourth receipt column would double-state it.
PATH_PROJECTION_KIND: Final[str] = "skill_path"
PROGRESS_PROJECTION_KIND: Final[str] = "path_progress"


class JourneyDeletionFailure(ValidationFailure):
    """The journey deletion transaction was refused by storage, so the previous state remains.

    The one exit for a duplicate receipt, a foreign-key refusal and any other driver exception the
    deletion raises. The write transaction has already rolled back when this failure is built, so
    the journey, its records, its passages and their index rows are exactly as they were.
    """

    def __init__(self) -> None:
        """Build the fixed safe refusal of one rolled-back journey deletion."""
        super().__init__(ErrorCode.INVALID_DOCUMENT, DELETION_FAILURE_MESSAGE)


class AccountDeletionFailure(ValidationFailure):
    """The account deletion transaction was refused by storage, so the previous state remains.

    The one exit for a duplicate receipt, a foreign-key refusal and any other driver exception the
    account deletion raises. The write transaction has already rolled back when this failure is
    built, so every journey, the credential, the sessions and the prior receipts are exactly as they
    were.
    """

    def __init__(self) -> None:
        """Build the fixed safe refusal of one rolled-back account deletion."""
        super().__init__(ErrorCode.INVALID_DOCUMENT, ACCOUNT_DELETION_FAILURE_MESSAGE)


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
                #    counts exact, and the receipt states all of them in inventory order. The two
                #    path kinds are measured here too, because they are deleted with the rest of
                #    the projections family and cannot be counted afterwards.
                counts = _count_inventory(connection, scope, run_ids, passage_ids)
                path_count, progress_count = _count_path_projections(connection, scope)
                # 2. Remove the derived index before the rows it indexes. The explicit FTS delete
                #    gives the receipt a count; the passage delete's trigger then finds nothing.
                _remove_fts(connection, passage_ids)
                _remove(connection, PASSAGES, scope)
                # 3. Derived views, then accounting and run state, then the journal, records, the
                #    journey's own goal and the row they all reference. `goals` is removed
                #    explicitly rather than left to the cascade, so the family the receipt counts
                #    is the family a statement of this adapter removed. `skill_profiles` is never
                #    named: the profile is owner-scoped and outlives the journey.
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
                _remove(connection, GOALS, scope)
                _remove(connection, JOURNEYS, scope)
                # 4. The receipt is written last, after the journey it names is gone, and commits
                #    with every delete above or not at all. Its four I5 columns state the counts
                #    this transaction measured; a family that held no row states 0.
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
                        **_receipt_values(
                            counts, path_count=path_count, progress_count=progress_count
                        ),
                    )
                )
        except DBAPIError as error:
            raise JourneyDeletionFailure() from error
        return receipt

    def delete_account(
        self, scope: Scope, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeletionReceipt:
        """Delete one account's journeys and retained data, then write its hashed receipt.

        Args:
            scope: Owner authorisation. `scope.journey_id` is required to be `None`; a
                journey-scoped request is `delete_journey`'s separate operation.
            expected_version: Account generation the caller last saw, compared under the write lock
                with the value derived from the owner's stored journeys.
            deleted_at: Commit instant from the caller's clock; it must carry a timezone and is
                stored in UTC.

        Returns:
            The account receipt written in the same transaction, with the measured count of every
            account inventory family and the hash of exactly those values.

        Raises:
            ValueError: If the scope names a journey, the version is not positive or the instant is
                naive.
            NotFoundFailure: If the account is not visible to this owner. Nothing is written.
            ConflictFailure: `STALE_VERSION` if the stored account generation differs; nothing is
                written.
            AccountDeletionFailure: If storage refuses a row and rolls back. The account and all
                its data remain.
        """
        if scope.journey_id is not None:
            raise ValueError(
                "an account deletion needs an owner-scoped authorisation; a journey-scoped scope "
                "is delete_journey (I4.07), not this operation."
            )
        if expected_version < 1:
            raise ValueError("an account version is positive; expected_version must be at least 1")
        if deleted_at.utcoffset() is None:
            raise ValueError(
                "deleted_at must carry a timezone; a naive instant would be stored as local time "
                "on one machine and UTC on another"
            )
        stored_at = deleted_at.astimezone(UTC)
        try:
            with write_transaction(self._engine) as connection:
                _require_account(connection, scope)
                stored_version = _account_version(connection, scope)
                if stored_version != expected_version:
                    raise ConflictFailure(
                        expected_version=expected_version, actual_version=stored_version
                    )
                run_ids = select(OPERATION_RUNS.c.run_id).where(
                    *_owned_journey_predicates(OPERATION_RUNS, scope)
                )
                passage_ids = select(PASSAGES.c.passage_id).where(
                    *_owned_journey_predicates(PASSAGES, scope)
                )
                # 1. Measure every family before deleting anything. The write lock makes the counts
                #    exact, and the receipt states all of them in account inventory order. The two
                #    path kinds are measured here too, before the projections family is removed.
                counts = _count_account_inventory(connection, scope, run_ids, passage_ids)
                path_count, progress_count = _count_path_projections(connection, scope)
                # 2. The derived index goes before the rows it indexes, so the receipt can count
                #    the explicit FTS delete and the passage trigger afterwards finds nothing.
                _remove_fts(connection, passage_ids)
                _remove_owned_journey_rows(connection, PASSAGES, scope)
                # 3. Derived views, accounting and durable run state, the journal, records and the
                #    journeys all of this owner.
                _remove_owned_journey_rows(connection, LESSONS, scope)
                _remove_owned_journey_rows(connection, PLAN_DOCUMENTS, scope)
                _remove_owned_journey_rows(connection, NOTEBOOKS, scope)
                _remove_owned_journey_rows(connection, PROJECTIONS, scope)
                _remove_owned_journey_rows(connection, SPEND_LEDGER, scope)
                _remove_owned_journey_rows(connection, OPERATION_RUN_CHECKPOINTS, scope)
                _remove_idempotency_keys(connection, scope, run_ids)
                _remove_owned_journey_rows(connection, OPERATION_RUNS, scope)
                _remove_owned_journey_rows(connection, EVENTS, scope)
                _remove_owned_journey_rows(connection, RECORDS, scope)
                _remove_owned_journey_rows(connection, GOALS, scope)
                _remove_owner_rows(connection, JOURNEYS, scope)
                # 4. The sessions go before the credential they reference, then the retained prior
                #    receipts are cleared so only the receipt of this deletion survives. The
                #    owner-scoped skill profile is removed here, after the journeys and their
                #    cascades and before the credential row it shares an owner with: it is the one
                #    family only an account deletion reaches.
                _remove_owner_rows(connection, SESSIONS, scope)
                _remove_owner_rows(connection, SKILL_PROFILES, scope)
                _remove_owner_rows(connection, ACCOUNTS, scope)
                _remove_owner_rows(connection, DELETION_RECEIPTS, scope)
                # 5. The account receipt is written last and commits with every delete above. The
                #    `owners` anchor deliberately stays: it scopes this receipt to the owner whose
                #    data was removed, and deleting it would cascade the receipt away. Its four I5
                #    columns state the counts this transaction measured.
                receipt = DeletionReceipt.build(
                    target=DeletionTarget.ACCOUNT,
                    journey_id=None,
                    counts=account_receipt_counts(counts),
                    deleted_at=stored_at,
                )
                connection.execute(
                    insert(DELETION_RECEIPTS).values(
                        owner_id=scope.owner_id,
                        receipt_hash=receipt.receipt_hash,
                        target=receipt.target.value,
                        journey_id=None,
                        counts=[count.model_dump(mode="json") for count in receipt.counts],
                        deleted_at=_timestamp_text(stored_at),
                        **_receipt_values(
                            counts, path_count=path_count, progress_count=progress_count
                        ),
                    )
                )
        except DBAPIError as error:
            raise AccountDeletionFailure() from error
        return receipt

    def delete_source(
        self, scope: Scope, source_id: str, expected_version: RecordVersion, *, deleted_at: datetime
    ) -> DeleteSourceResult:
        """Remove one source's payload, passages and index rows in one transaction.

        This is the retrieval half of a journey deletion, at one source's granularity. It removes
        the exact `records` row of the source version, every `passages` row cut from it and those
        rows' `passage_fts` entries, and it leaves every other family alone: an attempt, an
        evaluation, an observation and a projection are what the learner proved or derived, and a
        source deletion removes retrieval material rather than evidence (D-13).

        The version is checked under the same write lock the count and the deletes run in, so a
        source that changed after the learner decided is refused and nothing is written. A captured
        source has exactly one immutable version (D-04), so a row of another version is not a
        separate case: an expected version that is not the stored one is `STALE_VERSION`.

        No journey receipt is written and no `deletion_receipts` row is updated. A journey receipt
        describes the deletion of the journey it names; a source deletion is a narrower act whose
        own content-free result is the evidence, and writing a second receipt would state counts a
        journey receipt never measured.

        Args:
            scope: Owner and journey authorisation. `scope.journey_id` is required and every
                statement filters on both columns, so a source of another journey or owner is
                invisible.
            source_id: `source:<uuid7>` identifier of the captured source to remove.
            expected_version: Version the learner last read; compared with the stored
                `records.version` under the write lock.
            deleted_at: Commit instant from the caller's clock; it must carry a timezone.

        Returns:
            The content-free receipt: the echoed identifier, the passage and record counts this
            transaction removed, `citations_available=False` and the commit instant.

        Raises:
            ValueError: If the scope names no journey, the version is not positive or the instant
                is naive. All three are programmer errors, not domain outcomes.
            NotFoundFailure: If the source is not visible in this owner and journey. A foreign
                source, a source of another journey and an unknown identifier raise the identical
                argument-less failure.
            ConflictFailure: `STALE_VERSION` if the stored version is not `expected_version`;
                nothing is written.
            JourneyDeletionFailure: If storage refuses a row and rolls back. The source, its
                passages and its index rows all remain.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError(
                "a source deletion needs a journey-scoped authorisation; a source is journey data "
                "and the scope supplies the journey it belongs to."
            )
        if expected_version < 1:
            raise ValueError("a source version is positive; expected_version must be at least 1")
        if deleted_at.utcoffset() is None:
            raise ValueError(
                "deleted_at must carry a timezone; a naive instant would be stored as local time "
                "on one machine and UTC on another"
            )
        stored_at = deleted_at.astimezone(UTC)
        try:
            with write_transaction(self._engine) as connection:
                # The one row this deletion is about, proved under the write lock. The composite
                # predicate keeps a source of another journey or owner invisible, and a NULL
                # journey_id row (a public or owner-scoped source) is outside it by construction.
                stored_version = _source_version(connection, scope, source_id)
                if stored_version != expected_version:
                    raise ConflictFailure(
                        expected_version=expected_version, actual_version=stored_version
                    )
                # The passage and index rows of exactly this source version. Counting them before
                # the deletes is what lets the receipt state what the transaction removed rather
                # than what a driver's rowcount happened to report.
                passage_ids = select(PASSAGES.c.passage_id).where(
                    *_journey_predicates(PASSAGES, scope),
                    PASSAGES.c.source_id == source_id,
                    PASSAGES.c.source_version == expected_version,
                )
                removed_passages = _count(
                    connection,
                    PASSAGES,
                    *_journey_predicates(PASSAGES, scope),
                    PASSAGES.c.source_id == source_id,
                    PASSAGES.c.source_version == expected_version,
                )
                # The derived index goes first and explicitly, the same order `delete_journey`
                # uses: the explicit delete gives the receipt a counted family, and the passage
                # delete's trigger then finds nothing to remove.
                _remove_fts(connection, passage_ids)
                connection.execute(
                    delete(PASSAGES).where(
                        *_journey_predicates(PASSAGES, scope),
                        PASSAGES.c.source_id == source_id,
                        PASSAGES.c.source_version == expected_version,
                    )
                )
                # The payload row last, so a refused passage delete leaves the source readable and
                # the whole block rolls back rather than orphaning an index without its source.
                removed_records = _count(
                    connection,
                    RECORDS,
                    *_journey_predicates(RECORDS, scope),
                    RECORDS.c.record_id == source_id,
                    RECORDS.c.version == expected_version,
                )
                connection.execute(
                    delete(RECORDS).where(
                        *_journey_predicates(RECORDS, scope),
                        RECORDS.c.record_id == source_id,
                        RECORDS.c.version == expected_version,
                    )
                )
        except DBAPIError as error:
            raise JourneyDeletionFailure() from error
        return DeleteSourceResult(
            source_id=source_id,
            removed_passages=removed_passages,
            removed_records=removed_records,
            deleted_at=stored_at,
        )


class SqliteAccountDeletionStore(SqliteJourneyDeletionStore):
    """`AccountDeletionStore` over the same tables, under the account operation's own name.

    One store serves both targets because the transaction, the connection, the receipt columns and
    the error translation are the same; this subclass exists so a composition that composes only the
    account operation names the seam it uses without hiding the journey method. It adds no state.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine the account deletion transaction runs on.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        super().__init__(engine)


def _source_version(connection: Connection, scope: Scope, source_id: str) -> int:
    """Read the version of one source of the scope, inside the open write transaction.

    Only a current `source` record of this owner and journey is visible, which is the same
    predicate the passage index reads with: a row of another record type, another owner or another
    journey is not a source this deletion may remove.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`.
        scope: Owner and journey authorisation; both columns filter the statement.
        source_id: `source:<uuid7>` identifier to read.

    Returns:
        The stored version of that source record.

    Raises:
        NotFoundFailure: If no such source is visible in the scope. A foreign source, a source of
            another journey and an unknown identifier are the same argument-less failure.
    """
    row = connection.execute(
        select(RECORDS.c.version).where(
            *_journey_predicates(RECORDS, scope),
            RECORDS.c.record_id == source_id,
            RECORDS.c.record_type == RecordType.SOURCE.value,
        )
    ).one_or_none()
    if row is None:
        raise NotFoundFailure()
    return int(row[0])


def _require_account(connection: Connection, scope: Scope) -> None:
    """Prove the owner still holds a credential row, inside the open write transaction.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`.
        scope: Owner authorisation; its journey must be unset.

    Raises:
        NotFoundFailure: If no account row of this owner exists. A foreign account and a missing one
            are the same argument-less failure, and nothing is written.
    """
    row = connection.execute(
        select(ACCOUNTS.c.owner_id).where(ACCOUNTS.c.owner_id == scope.owner_id)
    ).one_or_none()
    if row is None:
        raise NotFoundFailure()


def _account_version(connection: Connection, scope: Scope) -> int:
    """Derive the account generation of one owner from its stored journeys.

    The highest journey version the owner reports is the generation a client that read the journey
    summaries can send back; an owner whose journeys are all at version one, or that holds no
    journey at all, has generation one. The value is read inside the write lock, so a concurrent
    journey edit cannot slip between the check and the deletes.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`.
        scope: Owner authorisation; its journey must be unset.

    Returns:
        The account generation, always at least one.
    """
    highest = connection.execute(
        select(func.max(JOURNEYS.c.version)).where(JOURNEYS.c.owner_id == scope.owner_id)
    ).scalar_one()
    return max(1, int(highest or 0))


def _receipt_values(
    counts: Mapping[str, int], *, path_count: int, progress_count: int
) -> dict[str, int]:
    """Build the four I5 receipt columns from the counts this transaction measured.

    The columns are filled from the measured inventory rather than from a constant, so a receipt
    that says it removed three goals can only be written by a transaction that removed three. A
    family that held no row states `0`, never a `NULL` or an omitted column. Every value was
    measured under the write lock before the first delete, so receipt time is never measuring time.

    Args:
        counts: Measured rows per inventory family, already keyed by table name.
        path_count: `skill_path` projections the deletion removed, measured before the deletes.
        progress_count: `path_progress` projections the deletion removed, measured the same way.

    Returns:
        Column name to measured row count for `goal_count`, `skill_profile_count`, `path_count` and
        `progress_count`. A family absent from `counts` is the profile on a journey receipt, which
        is `0` because a journey deletion never removes one.
    """
    return {
        "goal_count": counts["goals"],
        "skill_profile_count": counts.get("skill_profiles", 0),
        "path_count": path_count,
        "progress_count": progress_count,
    }


def _count_path_projections(connection: Connection, scope: Scope) -> tuple[int, int]:
    """Count the derived path and step-progress projections of the scope, before any delete.

    Args:
        connection: Connection inside the write transaction, measured before the deletes ran.
        scope: Owner authorisation; a journey in the scope narrows the count to that journey, and
            an owner scope counts every journey of the owner.

    Returns:
        The `skill_path` row count and the `path_progress` row count. Both kinds live in the one
        `projections` family, because the goal layer reuses that table instead of adding a second
        projection table, so each count is a kind filter over it.
    """
    counts: list[int] = []
    for kind in (PATH_PROJECTION_KIND, PROGRESS_PROJECTION_KIND):
        predicates = (*_scope_predicates(PROJECTIONS, scope), PROJECTIONS.c.kind == kind)
        counts.append(_count(connection, PROJECTIONS, *predicates))
    return (counts[0], counts[1])


def _scope_predicates(table: Table, scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Build the owner predicate, narrowed to one journey when the scope names one.

    Args:
        table: Stored table whose `owner_id` and optional `journey_id` columns are filtered.
        scope: Owner authorisation, journey-scoped or owner-scoped.

    Returns:
        `owner_id` equality and, when the scope names a journey, `journey_id` equality. A scope that
        names no journey counts every journey of the owner, which is what an account receipt states.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        return (table.c.owner_id == scope.owner_id,)
    return (table.c.owner_id == scope.owner_id, table.c.journey_id == journey_id)


def _count_account_inventory(
    connection: Connection,
    scope: Scope,
    run_ids: Select[tuple[str]],
    passage_ids: Select[tuple[str]],
) -> dict[str, int]:
    """Measure every account inventory family before the deletion removes any of them.

    Args:
        connection: Connection inside `BEGIN IMMEDIATE`.
        scope: Owner authorisation every statement filters on.
        run_ids: Select of the owner's journey-scoped operation run identifiers.
        passage_ids: Select of the owner's journey-scoped passage identifiers.

    Returns:
        Rows per inventory table, keyed exactly as `ACCOUNT_DELETION_TABLES` names them. Every
        family is present, including one that holds no row. A row whose `journey_id` is `NULL` is
        not part of the account's journeys and is never counted. The skill profile is counted for
        the owner alone: it has no journey column, so it must not join one.
    """
    return {
        "records": _count(connection, RECORDS, *_owned_journey_predicates(RECORDS, scope)),
        "events": _count(connection, EVENTS, *_owned_journey_predicates(EVENTS, scope)),
        "operation_runs": _count(
            connection, OPERATION_RUNS, *_owned_journey_predicates(OPERATION_RUNS, scope)
        ),
        "operation_run_checkpoints": _count(
            connection,
            OPERATION_RUN_CHECKPOINTS,
            *_owned_journey_predicates(OPERATION_RUN_CHECKPOINTS, scope),
        ),
        # The replay guard has no journey column; its run identifier is the only link, and the run
        # subquery already excludes the owner's journey-less public runs.
        "idempotency_keys": _count(
            connection,
            IDEMPOTENCY_KEYS,
            IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
            IDEMPOTENCY_KEYS.c.run_id.in_(run_ids),
        ),
        "plan_documents": _count(
            connection, PLAN_DOCUMENTS, *_owned_journey_predicates(PLAN_DOCUMENTS, scope)
        ),
        "notebooks": _count(connection, NOTEBOOKS, *_owned_journey_predicates(NOTEBOOKS, scope)),
        "lessons": _count(connection, LESSONS, *_owned_journey_predicates(LESSONS, scope)),
        "goals": _count(connection, GOALS, *_owned_journey_predicates(GOALS, scope)),
        "passages": _count(connection, PASSAGES, *_owned_journey_predicates(PASSAGES, scope)),
        "passage_fts": _count_fts(connection, passage_ids),
        "projections": _count(
            connection, PROJECTIONS, *_owned_journey_predicates(PROJECTIONS, scope)
        ),
        "spend_ledger": _count(
            connection, SPEND_LEDGER, *_owned_journey_predicates(SPEND_LEDGER, scope)
        ),
        "journeys": _count(connection, JOURNEYS, JOURNEYS.c.owner_id == scope.owner_id),
        "accounts": _count(connection, ACCOUNTS, ACCOUNTS.c.owner_id == scope.owner_id),
        "sessions": _count(connection, SESSIONS, SESSIONS.c.owner_id == scope.owner_id),
        "deletion_receipts": _count(
            connection, DELETION_RECEIPTS, DELETION_RECEIPTS.c.owner_id == scope.owner_id
        ),
        # The profile is owner-scoped by schema: it carries no journey column at all, so this count
        # is every version the owner holds and joining a journey is not even expressible.
        "skill_profiles": _count(
            connection, SKILL_PROFILES, SKILL_PROFILES.c.owner_id == scope.owner_id
        ),
    }


def _owned_journey_predicates(table: Table, scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Build the predicates that keep one account statement on the owner's journeys.

    Args:
        table: Stored table whose `owner_id` and `journey_id` columns are filtered.
        scope: Owner authorisation; its journey must be unset.

    Returns:
        `owner_id` equality and `journey_id IS NOT NULL` predicates, applied inside the statement.
        A row whose journey is `NULL` is an owner-scoped public source or run and stays untouched.
    """
    return (table.c.owner_id == scope.owner_id, table.c.journey_id.is_not(None))


def _remove_owned_journey_rows(connection: Connection, table: Table, scope: Scope) -> None:
    """Delete every journey-scoped row of one owner-scoped family.

    Args:
        connection: Connection inside the write transaction.
        table: Table whose rows are removed.
        scope: Owner authorisation; both columns filter the delete.

    Returns:
        None. The family's rows were measured before the deletes, so no driver row count is used.
    """
    connection.execute(delete(table).where(*_owned_journey_predicates(table, scope)))


def _remove_owner_rows(connection: Connection, table: Table, scope: Scope) -> None:
    """Delete every row of one owner-scoped family that has no journey column.

    Args:
        connection: Connection inside the write transaction.
        table: Table whose rows are removed, such as `accounts`, `sessions` or the receipts.
        scope: Owner authorisation; its owner filters the delete.

    Returns:
        None. The family's rows were measured before the deletes, so no driver row count is used.
    """
    connection.execute(delete(table).where(table.c.owner_id == scope.owner_id))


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
        # Every version of the journey's own goal, counted before a row is removed. The profile is
        # not here: it has no journey column, so it is never part of this inventory.
        "goals": _count(connection, GOALS, *_journey_predicates(GOALS, scope)),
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
