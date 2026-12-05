"""SQLite persistence for the live spend ledger: the hard-cap source (plan §7.2; LIVE.02).

`roleward.engine.runtime.live_budget` owns what a spend means and when a call may run; this module
owns the rows. It implements the engine's `SpendLedger` seam over the `spend_ledger` table the
`0005` revision already created, so the policy holds no SQL and no driver while the arithmetic stays
in one place (ADR-001).

What it reads and writes
------------------------
`totals` is the one read the cap decision needs: the owner's row count, the sum of the recorded
integer costs and the count of `unknown` rows. It is deliberately **owner-wide**, because the $30
cap is the owner's and is shared by the smoke, the prompt-optimisation run and any live regression;
a journey scope narrows which rows a report names, never what the cap counts.

`append` writes one row inside one short `BEGIN IMMEDIATE` transaction and never spans a model
call: the policy records the charge after the provider answered, so the write lock is held for an
insert and nothing else. Before the insert it proves the record's run is visible in the caller's
scope, so a spend row can never be attached to another owner's run even though the foreign key alone
would allow it. A run that is not visible raises the identical `NotFoundFailure` a read raises
(D-06/T22).

Deletion
--------
The table carries `owner_id`, `journey_id` and `run_id` with cascading foreign keys, so the deletion
cards already own the path that removes a journey's or an account's spend with it. This adapter adds
no second ownership column and no soft-delete flag; the rows stay reachable by scope.

No clock, no provider
---------------------
Every instant and every figure arrives from the caller. This module opens no socket, reads no clock
and calls no model, so a test proves the ledger's behaviour on a migrated file with no provider.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Final

from sqlalchemy import Connection, Engine, case, func, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import (
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import (
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.live import SpendBasis, SpendRecord
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, NotFoundFailure
from roleward.engine.runtime.live_budget import SpendTotals

#: Safe text one ledger read reports when a stored row breaks the basis invariant.
#:
#: It names the column rule and never a value, so a malformed row cannot leak content through a
#: failure. A `reported` or `estimated` row always carries a cost; only an `unknown` row has none.
INVALID_LEDGER_MESSAGE: Final[str] = (
    "a stored spend row names a priced basis without an integer cost_micro_usd, so the ledger "
    "cannot total what it holds"
)

#: Safe text a spend insert reports when the database refuses it for an unexplained reason.
#:
#: The scope-filtered visibility check already explains every domain outcome, so a refused insert
#: that the check did not predict is a defect rather than a learner-facing failure.
LEDGER_INSERT_DEFECT_MESSAGE: Final[str] = (
    "the spend row was refused by the database after its run was found in scope"
)


class SqliteSpendLedger:
    """`SpendLedger` implementation over one SQLite engine.

    The class holds an engine and no per-call state, so a composition can build it once. It opens no
    connection while constructing, which keeps application startup free of file access.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the ledger to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`; its connection pragmas carry the
                foreign keys, WAL and busy timeout every statement relies on.
        """
        self._engine = engine

    def totals(self, scope: Scope) -> SpendTotals:
        """Read the owner's ledger totals the cap decision is made from.

        Args:
            scope: Authenticated owner and optional journey; the read is owner-wide because the cap
                is shared by every live path, not by one journey.

        Returns:
            The row count, the summed integer cost and the count of `unknown` rows.

        Raises:
            InvalidDocumentFailure: If a stored row names `reported` or `estimated` without a cost,
                or a summed figure is not a non-negative integer. Both mean the ledger no longer
                describes spend this code can total, so guessing would misstate the remaining
                budget.
        """
        unknown = SPEND_LEDGER.c.basis == SpendBasis.UNKNOWN.value
        with read_transaction(self._engine) as connection:
            row = connection.execute(
                select(
                    func.count(SPEND_LEDGER.c.ledger_seq),
                    func.coalesce(func.sum(SPEND_LEDGER.c.cost_micro_usd), 0),
                    func.coalesce(func.sum(case((unknown, 1), else_=0)), 0),
                    func.coalesce(
                        func.sum(
                            case(
                                (
                                    ~unknown & SPEND_LEDGER.c.cost_micro_usd.is_(None),
                                    1,
                                ),
                                else_=0,
                            )
                        ),
                        0,
                    ),
                ).where(SPEND_LEDGER.c.owner_id == scope.owner_id)
            ).one()
        malformed = _figure(row, 3)
        if malformed:
            raise InvalidDocumentFailure(INVALID_LEDGER_MESSAGE, field="cost_micro_usd")
        return SpendTotals(
            records=_figure(row, 0),
            recorded_cost_micro_usd=_figure(row, 1),
            unknown_calls=_figure(row, 2),
        )

    def append(self, scope: Scope, record: SpendRecord) -> None:
        """Append one spend record inside the caller's scope.

        Args:
            scope: Authenticated owner and optional journey the row is written with.
            record: Validated record carrying integer micro-USD cost, or no cost when unknown.

        Raises:
            NotFoundFailure: If the record's run is not visible in the scope, reported as the
                identical not-found a read raises (D-06/T22).
            RuntimeError: If the database refuses an insert the visibility check did not explain,
                which is a defect rather than a domain outcome.
        """
        with write_transaction(self._engine) as connection:
            if not _run_visible(connection, scope, record.run_id):
                raise NotFoundFailure()
            try:
                connection.execute(
                    insert(SPEND_LEDGER).values(
                        owner_id=scope.owner_id,
                        journey_id=scope.journey_id,
                        run_id=record.run_id,
                        model=record.model,
                        basis=record.basis.value,
                        input_tokens=record.input_tokens,
                        output_tokens=record.output_tokens,
                        cached_input_tokens=record.cached_input_tokens,
                        cost_micro_usd=record.cost_micro_usd,
                        recorded_at=_timestamp_text(record.recorded_at),
                    )
                )
            except IntegrityError as error:
                if _run_visible(connection, scope, record.run_id):
                    raise RuntimeError(LEDGER_INSERT_DEFECT_MESSAGE) from error
                raise NotFoundFailure() from error


def ensure_ledger_run(
    engine: Engine,
    *,
    scope: Scope,
    run_id: RunId,
    operation: str,
    started_at: datetime,
) -> None:
    """Create the owner and operation-run rows one developer command's ledger rows hang off.

    `spend_ledger` references both `owners` and `operation_runs`, so a developer command that wants
    its live spend recorded needs those anchors. The write is idempotent: a second run finds the
    rows and writes nothing, and the run's status stays `needs_input` because a developer command's
    result is a report, not an authoritative operation result.

    Args:
        engine: Engine over the migrated database the ledger belongs to.
        scope: Owner the ledger rows are scoped to; a journey-bound scope writes its journey too.
        run_id: `run:<uuid7>` identifier the spend rows name.
        operation: Operation name recorded on the run, for example `live_smoke`.
        started_at: Instant the run is pinned at, supplied by the caller's clock.

    Raises:
        ValueError: If the operation name is blank. It is a caller defect rather than a ledger
            outcome.
        NotFoundFailure: If the run identifier already exists in a different scope, or a
            journey-bound scope names a journey this owner does not have. Both are reported as the
            identical not-found a read raises.
    """
    if not operation.strip():
        raise ValueError("operation must be a non-empty operation name")
    with write_transaction(engine) as connection:
        _ensure_owner(connection, scope.owner_id, started_at)
        existing = connection.execute(
            select(OPERATION_RUNS.c.owner_id).where(OPERATION_RUNS.c.run_id == run_id)
        ).first()
        if existing is not None:
            if existing.owner_id != scope.owner_id:
                raise NotFoundFailure()
            return
        if scope.journey_id is not None:
            journey = connection.execute(
                select(JOURNEYS.c.journey_id).where(
                    JOURNEYS.c.journey_id == scope.journey_id,
                    JOURNEYS.c.owner_id == scope.owner_id,
                )
            ).first()
            if journey is None:
                raise NotFoundFailure()
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=run_id,
                operation=operation.strip(),
                owner_id=scope.owner_id,
                journey_id=scope.journey_id,
                idempotency_key=f"ledger-{operation.strip()}",
                input_versions={},
                status=OperationStatus.NEEDS_INPUT.value,
                attempt_count=0,
                started_at=_timestamp_text(started_at),
            )
        )


def _ensure_owner(connection: Connection, owner_id: str, created_at: datetime) -> None:
    """Insert the owner row a scoped ledger write anchors to, when it is absent.

    Args:
        connection: Connection inside the write transaction.
        owner_id: Principal identifier the ledger is scoped to.
        created_at: Instant the owner row is created at.

    Returns:
        None. An existing owner is left untouched, so a rerun writes nothing.
    """
    existing = connection.execute(select(OWNERS.c.owner_id).where(OWNERS.c.owner_id == owner_id))
    if existing.first() is None:
        connection.execute(
            insert(OWNERS).values(owner_id=owner_id, created_at=_timestamp_text(created_at))
        )


def _run_visible(connection: Connection, scope: Scope, run_id: RunId) -> bool:
    """Report whether one run is visible in the caller's scope.

    Args:
        connection: Connection inside the caller's transaction.
        scope: Authenticated owner and optional journey.
        run_id: Run identifier the spend record names.

    Returns:
        True when the run belongs to the owner and, for a journey-bound scope, to that journey, so a
        spend row can never be attached to another owner's run.
    """
    filters = [
        OPERATION_RUNS.c.run_id == run_id,
        OPERATION_RUNS.c.owner_id == scope.owner_id,
    ]
    if scope.journey_id is not None:
        filters.append(OPERATION_RUNS.c.journey_id == scope.journey_id)
    found = connection.execute(select(OPERATION_RUNS.c.run_id).where(*filters))
    return found.first() is not None


def _figure(row: Sequence[object], index: int) -> int:
    """Read one non-negative integer figure from an aggregate row.

    Args:
        row: Result row of the totals statement.
        index: Position of the figure in the row.

    Returns:
        The figure as an integer.

    Raises:
        InvalidDocumentFailure: If the value is absent, a boolean, a float or negative. A malformed
            total is a stored-document defect, never a zero to budget against.
    """
    value = row[index]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidDocumentFailure(INVALID_LEDGER_MESSAGE, field="cost_micro_usd")
    return value
