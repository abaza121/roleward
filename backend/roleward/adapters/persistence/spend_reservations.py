"""Reserve provider spend for overlapping analysis dispatches: durable holds over one budget scope.

Two-way review may dispatch two provider calls at once, so budget admission can no longer be "count
what the ledger already spent": two contenders would each read the same balance and both spend the
final allocation. Plan §3 ("Persistence, provider and rollout") therefore asks for recorded spend
*plus open reservations* to be checked against the ledger scope under the SQLite writer lock, for
each admitted dispatch to settle once against its recorded charge or unknown-cost ceiling, and for
an undispatched step to release its allocation. This module is that reservation surface. It holds
no
route, no worker, no retry policy and no provider client: A04 and A05 consume the port, and the
engine keeps its arithmetic in `roleward.engine.runtime.live_budget`.

Where a hold lives, and why there is no new table
-------------------------------------------------
Revision `0007` already gave the work registry its hold columns: `reservation_id` and
`reserved_cost_micros` on `analysis_work_items`, with a CHECK that the cost is never negative. A
work item is already the one durable row per admitted dispatch, so one open hold per work item is a
property of the primary key rather than of a second table, and the journey/account deletion rules
that remove the work already remove its hold. No revision is added here, and no existing row changes
meaning for a reader that never looks at the hold: a work item without a hold keeps both columns
`NULL`.

The pair has one open/closed reading, and this module is its authoritative statement:

* `reservation_id` names the hold **while it is open**. `NULL` means no hold is open.
* `reserved_cost_micros` is the hold's **ceiling** while it is open, and the amount the hold
  **settled at** once `reservation_id` is cleared. A settled figure is a record, not a withhold:
  every budget read below sums the column only where `reservation_id` is present, so a settled hold
  never counts twice.

Retaining the settled figure is what makes conservative settlement observable and auditable. An
unknown settlement stores the reserved ceiling, a known one stores the caller's charge, and a
release stores zero, so "an unreported call settled as free" is a stored defect rather than an
invisible one. The charge itself stays in `spend_ledger`: this module never writes a ledger row, so
a reserved call that its worker records through the existing ledger seam cannot be charged twice.

Atomic admission
----------------
`SqliteSpendReservations.reserve` runs in one short `BEGIN IMMEDIATE`: it proves the work item is
visible in the caller's scope, returns any hold that is already open, reads the ledger's spend, sums
the **open** holds of the same budget scope, and writes the hold only when
`spent + open + ceiling` stays within the configured cap. Two contenders for the final allocation
serialise on the write lock, so the second one sees the first one's hold and answers
`insufficient_budget`; it never reads the same balance and spends it again. The ledger read goes
through the existing `SpendLedger` seam rather than repeating its SQL, so the recorded/estimated/
unknown rule keeps one owner; because the caller already holds SQLite's write lock, no other writer
can commit between that read and the hold write, which is what makes the pair one decision.

The charge arithmetic is the guard's, not a second opinion. Spend is the opening balance, plus the
ledger's recorded cost, plus every `unknown` row at `per_call_ceiling_micro_usd`, exactly as
`LiveBudgetGuard` charges an unreported call; a caller that passes the ceiling its guard will use
therefore cannot have a hold admitted that the guard would immediately refuse.

The budget scope is the owner's, because the cap is the owner's and is shared by every live path
(`SqliteSpendLedger.totals` is deliberately owner-wide). A journey narrows which rows a report
names, never what the cap counts, so the open holds are summed owner-wide too.

One hold, one settlement
------------------------
A second `reserve` for the same work item answers `already_reserved` with the **same** identifier
and writes nothing: the caller that was interrupted mid-admission has an answer, not a second
envelope.
`settle` closes a hold exactly once. When usage is known it records `spent_micros`; when usage is
unknown it records the hold's ceiling, never zero, so a call whose provider outcome nobody knows is
charged conservatively. Releasing an undispatched or cancelled step is a settlement at the known
charge of zero: a call that was never marked as dispatched cannot have billed, and its allocation is
free again. A second `settle` for the same identifier answers `unknown` and writes nothing, because
the identifier no longer names an open hold; the first settlement's stored figure is unchanged, so a
repeated settlement cannot double-charge, re-open or re-release anything.

`settle` deliberately records a settlement above the ceiling when a caller reports one. A call that
cost more than its envelope is a reservation that was too small, and hiding the difference would
understate what the owner spent.

Serial scope
------------
A budget scope whose configuration cannot honour aggregate holds answers `scope_is_serial` instead
of taking a hold: the live provider's single-call scope, where the ledger cannot be shared
atomically across its callers, and any scope whose cap is smaller than one call, where an aggregate
withhold would say nothing a serial decision does not already say. The caller then falls back to
serial admission, and `SerialSpendReservations` is that fallback: it takes no hold, decides one call
against the ledger, and refuses a call that does not fit with `insufficient_budget`. No network is
consulted
to decide either case; a parallel live mode simply stays off until a scope can hold aggregates.

No private text, no clock, no provider
--------------------------------------
A hold is identifiers, an integer ceiling or settled amount, an open/closed state and the two row
timestamps. The request's closed `call_kind` (`job`, `candidate`, `gaps`, `retry`) is validated but
not stored, because no existing column can express `retry` without overloading `stage`, and the
budget decision does not depend on it. No column and no log line here carries request text, source
text, a prompt, model output, a URL or a credential. Every instant and every figure arrives from the
caller, so this module opens no socket, reads no clock and calls no model, and its tests run on
migrated temporary files with no provider.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal, Protocol

from sqlalchemy import ColumnElement, Connection, Engine, func, select, update

from roleward.adapters.persistence.spend import SqliteSpendLedger
from roleward.adapters.persistence.sqlite.metadata import ANALYSIS_WORK_ITEMS
from roleward.adapters.persistence.sqlite.store import (
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.live_budget import OPENING_BALANCE, SpendLedger

#: Prefix of the server-minted identifier one hold is named by.
#:
#: It is minted here and never accepted from a request, so a caller cannot name the hold a second
#: admission would collide with, and a settlement can only address a hold this port created.
RESERVATION_ID_PREFIX: Final[str] = "rsv:"

#: The closed call families a reservation may cover.
#:
#: `retry` is a call kind rather than a work-item stage, which is why the value is validated here
#: and not reconstructed from the registry's `stage` column.
type CallKind = Literal["job", "candidate", "gaps", "retry"]

#: The closed answers this port gives. `admitted` and `already_reserved` name a hold; the other
#: three name no hold at all.
type ReservationReason = Literal[
    "admitted", "insufficient_budget", "scope_is_serial", "already_reserved", "unknown"
]

#: Runtime mirror of `CallKind`, because a `Literal` annotation alone is not a refusal.
_CALL_KINDS: Final[frozenset[str]] = frozenset({"job", "candidate", "gaps", "retry"})

#: Runtime mirror of `ReservationReason`.
_RESERVATION_REASONS: Final[frozenset[str]] = frozenset(
    {"admitted", "insufficient_budget", "scope_is_serial", "already_reserved", "unknown"}
)

#: The reasons that name an open hold, and therefore carry its identifier.
_HOLD_REASONS: Final[frozenset[str]] = frozenset({"admitted", "already_reserved"})

#: Safe text a malformed request reports. It names the field, never the offending value.
INVALID_REQUEST_MESSAGE: Final[str] = (
    "The spend reservation request does not satisfy the shape this port stores; a reservation "
    "names four non-empty identifiers, a non-negative integer cost ceiling in micro-USD and one "
    "closed call kind."
)

#: Safe text a stored hold reports when it cannot be decoded into a ceiling.
STORED_HOLD_MESSAGE: Final[str] = (
    "The stored spend hold cannot be decoded; a hold is a reservation identifier and a "
    "non-negative integer ceiling in micro-USD, and a row that breaks that rule cannot be budgeted "
    "against."
)

#: Safe text a hold write refused inside `BEGIN IMMEDIATE` carries.
HOLD_WRITE_DEFECT_MESSAGE: Final[str] = (
    "The spend hold could not be written inside BEGIN IMMEDIATE; the work item it names must exist "
    "in the same owner and journey scope, and the write lock makes a lost race impossible."
)

#: Safe text a reservation identifier held by more than one visible row carries.
AMBIGUOUS_HOLD_MESSAGE: Final[str] = (
    "The reservation identifier names more than one work item; one admission writes exactly one "
    "hold, so a second row is a registry defect rather than a state this port can settle."
)


@dataclass(frozen=True, slots=True)
class ReservationRequest:
    """One dispatch's request to hold the worst-case cost of the call it is about to make.

    Every field is an identifier, a closed value or an integer ceiling, so the request itself
    carries nothing private and needs no redaction before it is logged or stored.

    Attributes:
        owner_id: Owner the work item and the budget are scoped to.
        journey_id: Journey the work item is scoped to.
        run_id: Reserved `run:<uuid7>` operation run the work item commits through.
        work_item_id: `work:<uuid7>` work item the hold belongs to; it is the hold's identity.
        max_cost_micros: Ceiling of the call in integer micro-USD, counted while the hold is open.
        call_kind: Closed family of the call the hold covers.
    """

    owner_id: str
    journey_id: str
    run_id: str
    work_item_id: str
    max_cost_micros: int
    call_kind: CallKind

    def __post_init__(self) -> None:
        """Refuse a request the port could only answer by guessing.

        Raises:
            ValidationFailure: `INVALID_DOCUMENT` naming the failed field when an identifier is
                blank, the ceiling is not a non-negative integer, or the call kind is outside the
                closed vocabulary. A boolean is refused where an integer belongs, because `bool` is
                an `int` subclass and would otherwise slip through as `0` or `1`.
        """
        for field in ("owner_id", "journey_id", "run_id", "work_item_id"):
            value = getattr(self, field)
            if not isinstance(value, str) or not value.strip():
                raise _invalid(field)
        _require_count(self.max_cost_micros, field="max_cost_micros")
        if self.call_kind not in _CALL_KINDS:
            raise _invalid("call_kind")


@dataclass(frozen=True, slots=True)
class Reservation:
    """One answer from the reservation port: a hold, a refusal, or a serial-fallback instruction.

    `admitted` states whether a durable hold is in place, not whether a provider call may run: a
    serial scope answers `scope_is_serial` with no hold, and the caller decides the call with serial
    admission. A hold is named only by a reason that has one, so a refusal can never be mistaken for
    an admission.

    Attributes:
        reservation_id: `rsv:<uuid7>` identifier of the hold, or empty when no hold was admitted.
        admitted: True exactly when `reason` names an open hold.
        reason: Closed outcome, one of `admitted`, `already_reserved`, `insufficient_budget`,
            `scope_is_serial` and `unknown`.
    """

    reservation_id: str
    admitted: bool
    reason: ReservationReason

    def __post_init__(self) -> None:
        """Prove the answer is one this port can give.

        Raises:
            ValueError: If the reason is outside the closed vocabulary, a hold reason names no
                identifier, a no-hold reason names one, or `admitted` disagrees with the reason.
                These are construction defects of the port, not caller input, so they are refused
                as a programming error rather than as a domain failure.
        """
        if self.reason not in _RESERVATION_REASONS:
            raise ValueError("a reservation reason is one of the port's closed answers")
        holds = self.reason in _HOLD_REASONS
        if holds and not self.reservation_id.strip():
            raise ValueError("a reservation that names a hold carries its identifier")
        if not holds and self.reservation_id:
            raise ValueError("a reservation that names no hold carries no identifier")
        if self.admitted != holds:
            raise ValueError("admitted is true exactly when the reason names an open hold")


class SpendReservationPort(Protocol):
    """Storage seam A04 and A05 admit and settle overlapping dispatches through.

    The port owns the one decision "may this dispatch spend this ceiling now", under the write lock,
    and the one release "this hold is over". It never calls a provider, never writes a ledger row
    and never decides a route: a caller that has a hold makes its call, records the charge
    through the existing spend ledger, and settles the hold afterwards.
    """

    def reserve(self, request: ReservationRequest, *, now: datetime) -> Reservation:
        """Hold the request's ceiling for its work item when the budget can pay it.

        Args:
            request: Owner, journey, run, work item, integer ceiling and closed call kind.
            now: Commit instant supplied by the caller's clock.

        Returns:
            `admitted` with the new identifier, `already_reserved` with the identifier the work item
            already holds, `insufficient_budget`, `scope_is_serial`, or `unknown` when the work item
            is not visible in the request's scope.
        """
        ...

    def settle(
        self,
        reservation_id: str,
        *,
        usage_known: bool,
        spent_micros: int | None,
        now: datetime,
    ) -> Reservation:
        """Close one hold once, recording what its call cost.

        Args:
            reservation_id: Identifier a previous `reserve` returned.
            usage_known: True when the caller holds a charge or can state that none was made.
            spent_micros: The known charge in integer micro-USD, required when `usage_known` is
                true and refused otherwise.
            now: Settlement instant supplied by the caller's clock, recorded on the work item row.

        Returns:
            `admitted` when this call closed the hold; `unknown` when the identifier names no open
            hold, including a hold that a previous settlement already closed.
        """
        ...


def sqlite_spend_ledger(engine: Engine) -> SpendLedger:
    """Return the SQLite spend ledger over `engine`, for a caller that may not import the adapter.

    The API layer composes the queued executor's budget and records the charge a settled dispatch
    made, but its import graph must stay free of the live ledger adapter and the live spend policy
    (`tests/invariants/test_live_budget.py`; INF-A05). This module is already the spend surface that
    layer may import, so the one construction it needs lives here rather than being repeated there:
    the API builds the ledger through this function and the recorded/estimated/unknown rule keeps
    exactly one owner.

    Args:
        engine: Engine returned by `create_sqlite_engine`; the ledger borrows it per statement and
            opens no connection here.

    Returns:
        The SQLite spend ledger over that engine. It is the same implementation the guard writes
        and the reservation ports total through, so nothing about the ledger's behaviour changes
        with the caller.
    """
    return SqliteSpendLedger(engine)


class _BudgetScopedReservations:
    """The configured budget and the one spend read both implementations share.

    It holds no per-call state, so one instance is safe to share. The cap, the ceiling charged for
    an `unknown` ledger row and the opening balance are construction facts: they describe the budget
    the owner configured, and the two implementations differ only in how they turn that budget into
    an answer.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        cap_micro_usd: int,
        per_call_ceiling_micro_usd: int,
        opening_charge_micro_usd: int = OPENING_BALANCE.total_charge_micro_usd,
        ledger: SpendLedger | None = None,
    ) -> None:
        """Bind the port to one engine, one budget configuration and one ledger read.

        Args:
            engine: Engine returned by `create_sqlite_engine`; its connection pragmas carry the
                foreign keys, WAL and busy timeout every statement relies on.
            cap_micro_usd: The owner's hard cap for this scope in integer micro-USD.
            per_call_ceiling_micro_usd: Conservative charge for one ledger row whose basis is
                `unknown`, which is the figure `LiveBudgetGuard` charges for it.
            opening_charge_micro_usd: Spend that predates the ledger, defaulted to the recorded
                LIVE.01 balance so admission and the guard start from the same number.
            ledger: The existing spend ledger, or `None` to build the SQLite one over `engine`.

        Raises:
            ValueError: If the cap, the unknown-call ceiling or the opening charge is negative. A
                negative figure would describe a credit, and no admission could be honest about it.
        """
        if min(cap_micro_usd, per_call_ceiling_micro_usd, opening_charge_micro_usd) < 0:
            raise ValueError("a reservation budget never states a negative micro-USD figure")
        self._engine = engine
        self._ledger = SqliteSpendLedger(engine) if ledger is None else ledger
        self._cap_micro_usd = cap_micro_usd
        self._per_call_ceiling_micro_usd = per_call_ceiling_micro_usd
        self._opening_charge_micro_usd = opening_charge_micro_usd

    def _spent_micro_usd(self, owner_id: str) -> int:
        """Return what the owner has already spent, as the guard counts it.

        The opening charge, the ledger's recorded cost and every `unknown` row at the conservative
        per-call ceiling are added exactly as `LiveBudgetGuard` adds them, so admission and the
        guard cannot disagree about the balance a hold is measured against.

        Args:
            owner_id: Owner whose ledger is read; the cap is the owner's, not a journey's.

        Returns:
            Recorded spend in integer micro-USD.

        Raises:
            InvalidDocumentFailure: If a stored ledger row breaks its basis invariant. A ledger this
                code cannot total has no honest remaining balance, so admission fails closed.
        """
        totals = self._ledger.totals(Scope(owner_id=owner_id, journey_id=None))
        return (
            self._opening_charge_micro_usd
            + totals.recorded_cost_micro_usd
            + totals.unknown_calls * self._per_call_ceiling_micro_usd
        )

    def _fits(self, spent_micro_usd: int, held_micro_usd: int, max_cost_micros: int) -> bool:
        """Report whether one ceiling fits beside recorded spend and open holds.

        Args:
            spent_micro_usd: Spend the ledger already records, opening charge included.
            held_micro_usd: Summed ceilings of the scope's open holds.
            max_cost_micros: Ceiling the contender asks to hold.

        Returns:
            True when the three figures stay within the cap. The comparison is integer micro-USD
            throughout, so no rounding can turn a refusal into an admission.
        """
        return spent_micro_usd + held_micro_usd + max_cost_micros <= self._cap_micro_usd


class SqliteSpendReservations(_BudgetScopedReservations):
    """Aggregate reservation port: one atomic ledger-and-hold admission over SQLite.

    Use this implementation wherever two dispatches may overlap (the two-task Review strategy and
    any future worker pool). A scope that cannot share its ledger atomically must not use it; that
    scope asks `SerialSpendReservations` instead.
    """

    def reserve(self, request: ReservationRequest, *, now: datetime) -> Reservation:
        """Admit one hold inside one `BEGIN IMMEDIATE` transaction.

        Args:
            request: Validated request naming the work item and the ceiling to hold.
            now: Commit instant used for the row's `updated_at`.

        Returns:
            `already_reserved` when the work item already holds a ceiling, `scope_is_serial` when
            the cap itself is smaller than the requested call, `insufficient_budget` when recorded
            spend plus open holds leave no room, `admitted` with a new identifier otherwise, and
            `unknown` when the work item is not visible in the request's owner and journey.

        Raises:
            ValueError: If `now` is naive; a stored instant without an offset would compare as local
                time on one machine and UTC on another.
            InvalidDocumentFailure: If a stored ledger row or hold cannot be decoded.
            RuntimeError: If the hold cannot be read back after the write, which the write lock
                makes a defect rather than a lost race.
        """
        timestamp = _timestamp_text(now)
        with write_transaction(self._engine) as connection:
            visible = _visible_item(connection, request)
            if visible is None:
                # D-06: a foreign work item and an unknown one are the same answer, with no detail.
                return _unknown()
            if visible.run_id is not None and visible.run_id != request.run_id:
                # A row that names no run yet is still admissible, because the hold is scoped to the
                # work item; a request that names a different run than the row records is a defect
                # the port refuses rather than writing one run's hold onto another.
                return _unknown()
            held_id = visible.reservation_id
            if held_id is not None:
                # A second admission of one work item returns the hold it already has; the work item
                # is the hold's identity, so a second envelope can never exist for it.
                return Reservation(held_id, True, "already_reserved")
            if request.max_cost_micros > self._cap_micro_usd:
                # A cap below one call cannot hold aggregates meaningfully; the caller admits this
                # call serially, and a call that still does not fit is refused there.
                return Reservation("", False, "scope_is_serial")
            # The ledger is read after BEGIN IMMEDIATE, so no other writer can commit between this
            # read and the hold write below: the pair is one decision even though the totals rule
            # lives in the ledger adapter rather than here.
            spent = self._spent_micro_usd(request.owner_id)
            held = _open_holds_micro_usd(connection, request.owner_id)
            if not self._fits(spent, held, request.max_cost_micros):
                return Reservation("", False, "insufficient_budget")
            reservation_id = _mint_reservation_id()
            connection.execute(
                update(ANALYSIS_WORK_ITEMS)
                .where(*_item_filters(request))
                .values(
                    reservation_id=reservation_id,
                    reserved_cost_micros=request.max_cost_micros,
                    updated_at=timestamp,
                )
            )
            written = _visible_item(connection, request)
            if written is None or written.reservation_id != reservation_id:
                raise RuntimeError(HOLD_WRITE_DEFECT_MESSAGE)
            return Reservation(reservation_id, True, "admitted")

    def settle(
        self,
        reservation_id: str,
        *,
        usage_known: bool,
        spent_micros: int | None,
        now: datetime,
    ) -> Reservation:
        """Close one open hold, recording the charge or the conservative ceiling.

        Args:
            reservation_id: Identifier a previous `reserve` returned.
            usage_known: True when the caller holds a charge, or knows the call was never made.
            spent_micros: The charge in integer micro-USD, required when `usage_known` is true.
            now: Settlement instant used for the row's `updated_at`.

        Returns:
            `admitted` when this call closed the hold, `unknown` when the identifier names no open
            hold. A settled identifier is not open, so a repeated settlement is a no-op.

        Raises:
            ValueError: If `now` is naive.
            ValidationFailure: `INVALID_DOCUMENT` when the identifier is blank, a known settlement
                carries no figure, or an unknown settlement carries one.
            InvalidDocumentFailure: If the stored hold cannot be decoded.
            RuntimeError: If one identifier names more than one row, or the settlement cannot be
                read back after the write.
        """
        _require_reservation_id(reservation_id)
        _require_usage(usage_known, spent_micros)
        timestamp = _timestamp_text(now)
        with write_transaction(self._engine) as connection:
            holds = _holds(connection, reservation_id)
            if not holds:
                return _unknown()
            if len(holds) > 1:
                raise RuntimeError(AMBIGUOUS_HOLD_MESSAGE)
            hold = holds[0]
            # Unknown usage charges the reserved ceiling, never zero: a call whose provider outcome
            # nobody knows is still a call the owner may have paid for (T30; Engine Spec §4.4).
            settled = (
                spent_micros if usage_known and spent_micros is not None else hold.ceiling_micros
            )
            connection.execute(
                update(ANALYSIS_WORK_ITEMS)
                .where(
                    ANALYSIS_WORK_ITEMS.c.work_item_id == hold.work_item_id,
                    # The update names the hold it read, so it can only close the hold it decided
                    # to settle even if a future writer stops holding the write lock across both.
                    ANALYSIS_WORK_ITEMS.c.reservation_id == reservation_id,
                )
                .values(
                    reservation_id=None,
                    reserved_cost_micros=settled,
                    updated_at=timestamp,
                )
            )
            written = connection.execute(
                select(
                    ANALYSIS_WORK_ITEMS.c.reservation_id,
                    ANALYSIS_WORK_ITEMS.c.reserved_cost_micros,
                ).where(ANALYSIS_WORK_ITEMS.c.work_item_id == hold.work_item_id)
            ).one_or_none()
            if written is None:
                raise RuntimeError(HOLD_WRITE_DEFECT_MESSAGE)
            if _optional_identifier(written.reservation_id, field="reservation_id") is not None:
                raise RuntimeError(HOLD_WRITE_DEFECT_MESSAGE)
            if _ceiling(written.reserved_cost_micros) != settled:
                raise RuntimeError(HOLD_WRITE_DEFECT_MESSAGE)
            return Reservation(reservation_id, True, "admitted")


class SerialSpendReservations(_BudgetScopedReservations):
    """Serial reservation port: no durable hold, one call decided against the ledger.

    This is the fallback a scope that cannot honour aggregate holds uses, and the port the live
    provider's single-call scope keeps. `reserve` never writes a hold, so two contenders cannot
    mistake an answer for an admitted aggregate: the caller runs one call at a time, records its
    charge through the ordinary spend ledger, and asks again for the next call.
    """

    def reserve(self, request: ReservationRequest, *, now: datetime) -> Reservation:
        """Decide whether one call fits, without holding any budget.

        Args:
            request: Validated request naming the work item and the single call's ceiling.
            now: Instant supplied by the caller's clock. A serial decision writes no row, so the
                instant is only validated: a caller that later records a charge supplies its own.

        Returns:
            `scope_is_serial` when one call still fits the remaining budget, so the caller proceeds
            serially with no hold; `insufficient_budget` when the single call does not fit;
            `unknown` when the work item is not visible in the request's owner and journey.

        Raises:
            ValueError: If `now` is naive.
            InvalidDocumentFailure: If a stored ledger row cannot be decoded.
        """
        _timestamp_text(now)
        with read_transaction(self._engine) as connection:
            visible = _visible_item(connection, request)
            if visible is None or (visible.run_id is not None and visible.run_id != request.run_id):
                return _unknown()
        spent = self._spent_micro_usd(request.owner_id)
        if not self._fits(spent, 0, request.max_cost_micros):
            return Reservation("", False, "insufficient_budget")
        return Reservation("", False, "scope_is_serial")

    def settle(
        self,
        reservation_id: str,
        *,
        usage_known: bool,
        spent_micros: int | None,
        now: datetime,
    ) -> Reservation:
        """Answer that a serial scope has no hold to settle.

        Args:
            reservation_id: Identifier a caller believed it held. This implementation never mints
                one, so the identifier cannot name a hold.
            usage_known: Accepted for the port's contract and unused.
            spent_micros: Accepted for the port's contract and unused.
            now: Instant supplied by the caller's clock; validated and unused.

        Returns:
            `unknown`, because a serial scope records its charges in the ledger and has no durable
            hold that a settlement could close.

        Raises:
            ValueError: If `now` is naive.
            ValidationFailure: `INVALID_DOCUMENT` when the arguments do not form a settlement.
        """
        _require_reservation_id(reservation_id)
        _require_usage(usage_known, spent_micros)
        _timestamp_text(now)
        return _unknown()


@dataclass(frozen=True, slots=True)
class _VisibleItem:
    """The two identifiers of one work item that admission needs, decoded and scope-checked.

    Only the facts the hold decision reads are kept: the run the work item commits through, so a
    request that names a different run is refused, and the hold identifier, so a repeated admission
    can answer with the one the work item already has. No content column is decoded.

    Attributes:
        run_id: The `run:<uuid7>` the work item names, or `None` while it names none.
        reservation_id: The open hold's identifier, or `None` when no hold is open.
    """

    run_id: str | None
    reservation_id: str | None


@dataclass(frozen=True, slots=True)
class _Hold:
    """One open hold addressed by its identifier, with the stored ceiling already decoded.

    Attributes:
        work_item_id: The work item whose row carries the hold.
        ceiling_micros: The held ceiling in integer micro-USD.
    """

    work_item_id: str
    ceiling_micros: int


def _visible_item(connection: Connection, request: ReservationRequest) -> _VisibleItem | None:
    """Read the request's work item, filtered inside the caller's owner and journey scope.

    Args:
        connection: Connection inside the caller's read or write transaction.
        request: Request naming the owner, journey and work item.

    Returns:
        The work item's run and open-hold identifiers, or `None` when this scope holds no such work
        item. A foreign row and an absent one give the same answer, which is what keeps this read
        from being an existence oracle (D-06). A row that names no run yet is still visible: the
        hold is scoped to the work item, and only a request that names a *different* run is
        refused.

    Raises:
        InvalidDocumentFailure: If a stored identifier is not non-empty text.
    """
    row = connection.execute(
        select(
            ANALYSIS_WORK_ITEMS.c.run_id,
            ANALYSIS_WORK_ITEMS.c.reservation_id,
        )
        .where(*_item_filters(request))
        .limit(1)
    ).one_or_none()
    if row is None:
        return None
    return _VisibleItem(
        run_id=_optional_identifier(row.run_id, field="run_id"),
        reservation_id=_optional_identifier(row.reservation_id, field="reservation_id"),
    )


def _item_filters(request: ReservationRequest) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine one statement to the request's scope and work item.

    Args:
        request: Request naming the owner, journey and work item.

    Returns:
        The owner, journey and work item predicates, in that order, so every read and write of the
        hold is scoped before it can reach a foreign row.
    """
    return (
        ANALYSIS_WORK_ITEMS.c.owner_id == request.owner_id,
        ANALYSIS_WORK_ITEMS.c.journey_id == request.journey_id,
        ANALYSIS_WORK_ITEMS.c.work_item_id == request.work_item_id,
    )


def _open_holds_micro_usd(connection: Connection, owner_id: str) -> int:
    """Sum the open hold ceilings of one owner, the budget scope the cap belongs to.

    Args:
        connection: Connection inside the admitting write transaction.
        owner_id: Owner whose holds are summed; the cap is shared by every live path of the owner,
            not by one journey.

    Returns:
        The summed ceilings of the rows whose `reservation_id` names an open hold. A settled row
        keeps its settled figure but no identifier, so it cannot count twice.

    Raises:
        InvalidDocumentFailure: If the sum is not a non-negative integer. A malformed total is a
            stored-document defect, never a zero to budget against.
    """
    cost = ANALYSIS_WORK_ITEMS.c.reserved_cost_micros
    value = connection.execute(
        select(func.coalesce(func.sum(cost), 0)).where(
            ANALYSIS_WORK_ITEMS.c.owner_id == owner_id,
            ANALYSIS_WORK_ITEMS.c.reservation_id.is_not(None),
            cost.is_not(None),
        )
    ).scalar_one()
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidDocumentFailure(STORED_HOLD_MESSAGE, field="reserved_cost_micros")
    return value


def _holds(connection: Connection, reservation_id: str) -> list[_Hold]:
    """Read every row that names one open hold, so an ambiguous identifier is noticed.

    Args:
        connection: Connection inside the settlement's write transaction.
        reservation_id: Identifier a previous `reserve` returned, minted by this port.

    Returns:
        The decoded holds carrying that identifier. The identifier is server-minted and unguessable,
        which is why a settlement can address a hold without restating its owner and journey scope;
        a foreign identifier is not distinguishable from an absent one, because both return none.

    Raises:
        InvalidDocumentFailure: If a stored hold has no readable work item identifier or ceiling.
    """
    rows = connection.execute(
        select(
            ANALYSIS_WORK_ITEMS.c.work_item_id,
            ANALYSIS_WORK_ITEMS.c.reserved_cost_micros,
        ).where(ANALYSIS_WORK_ITEMS.c.reservation_id == reservation_id)
    ).all()
    return [
        _Hold(
            work_item_id=_stored_identifier(row.work_item_id, field="work_item_id"),
            ceiling_micros=_ceiling(row.reserved_cost_micros),
        )
        for row in rows
    ]


def _stored_identifier(value: object, *, field: str) -> str:
    """Decode one stored identifier, refusing anything but non-empty text.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The identifier.

    Raises:
        InvalidDocumentFailure: If the value is not text or is empty. The failure names the column
            and never the stored value.
    """
    if not isinstance(value, str) or not value:
        raise InvalidDocumentFailure(STORED_HOLD_MESSAGE, field=field)
    return value


def _optional_identifier(value: object, *, field: str) -> str | None:
    """Decode one nullable stored identifier.

    Args:
        value: Raw column value.
        field: Column name, used for the failure's allowlisted detail.

    Returns:
        The identifier, or `None` for a null column.

    Raises:
        InvalidDocumentFailure: If the value is neither null nor non-empty text.
    """
    return None if value is None else _stored_identifier(value, field=field)


def _ceiling(value: object) -> int:
    """Decode the stored ceiling of one open hold.

    Args:
        value: Raw `reserved_cost_micros` column of a row whose `reservation_id` is present.

    Returns:
        The ceiling in integer micro-USD.

    Raises:
        InvalidDocumentFailure: If the value is absent, a boolean, a float or negative. A hold whose
            ceiling cannot be read cannot be settled conservatively, so it fails closed.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidDocumentFailure(STORED_HOLD_MESSAGE, field="reserved_cost_micros")
    return value


def _mint_reservation_id() -> str:
    """Mint the identifier one hold is named by.

    Returns:
        A `rsv:<uuid7>` identifier. It is minted here rather than accepted from a request, so a
        caller cannot address another caller's hold or predict the next one.
    """
    return f"{RESERVATION_ID_PREFIX}{uuid.uuid7()}"


def _unknown() -> Reservation:
    """Return the one answer that names no hold.

    Returns:
        The shared `unknown` reservation, which states that no open hold exists for the identifier
        or work item the caller named.
    """
    return Reservation("", False, "unknown")


def _require_reservation_id(reservation_id: object) -> None:
    """Prove one caller-supplied reservation identifier is a non-empty string.

    Args:
        reservation_id: Identifier the caller wants to settle.

    Returns:
        None.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with `field="reservation_id"` when the value is blank
            or not text.
    """
    if not isinstance(reservation_id, str) or not reservation_id.strip():
        raise _invalid("reservation_id")


def _require_usage(usage_known: object, spent_micros: object) -> None:
    """Prove one settlement's two figures agree with each other.

    Args:
        usage_known: Caller's claim that the charge is known.
        spent_micros: The charge, which must be present exactly when the claim is true.

    Returns:
        None.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when `usage_known` is not a boolean, when a known
            settlement carries no non-negative integer charge, or when an unknown settlement carries
            a charge it also calls unknown. Each is a caller defect that would otherwise let one
            call be settled as free.
    """
    if not isinstance(usage_known, bool):
        raise _invalid("usage_known")
    if not usage_known:
        if spent_micros is not None:
            raise _invalid("spent_micros")
        return
    if spent_micros is None:
        raise _invalid("spent_micros")
    _require_count(spent_micros, field="spent_micros")


def _require_count(value: object, *, field: str) -> None:
    """Prove one caller-supplied integer is not negative.

    Args:
        value: Integer the caller states.
        field: Field name, used for the failure's allowlisted detail.

    Returns:
        None.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the value is a boolean, is not an integer, or is
            negative. `bool` is refused explicitly because it is an `int` subclass and would
            otherwise slip through as `0` or `1`.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise _invalid(field)


def _invalid(field: str) -> ValidationFailure:
    """Build the typed refusal one malformed reservation value raises.

    Args:
        field: Field that failed its contract, which is the D-06 allowlisted detail.

    Returns:
        The failure, ready to raise. The message is the module's safe text and names no value.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT, INVALID_REQUEST_MESSAGE, details={"field": field}
    )
