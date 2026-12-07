"""INF-A08: durable spend reservations for overlapping analysis dispatches.

Two-way review may dispatch two provider calls at once, so admission may no longer be "count what
the ledger already spent": two contenders would read the same balance and both spend the final
allocation. Each test here pins one clause of the reservation port, and together they prove that
surface without a route, a worker, a provider or a network call.

* **Two contenders admit one.** The first ceiling that fits is held; the second contender for the
  same allocation is refused inside the write lock instead of reading a balance that is already
  spoken for.
* **A one-call remainder admits a single call.** A remainder the size of one ceiling admits exactly
  one more hold, not two.
* **A repeated reserve is idempotent.** A second admission of one work item answers with the hold it
  already has and writes nothing, so an interrupted caller cannot take a second envelope.
* **An undispatched hold releases.** A cancellation settled at the known charge of zero frees the
  allocation for the next contender.
* **Settlement is idempotent.** A settled hold is no longer open, so a second settlement answers
  `unknown` and leaves the stored figure untouched.
* **Unknown usage settles at the ceiling.** A call whose provider outcome nobody knows is recorded
  at its reserved ceiling, never at zero.
* **An expired dispatch settles as unknown.** A dispatch marker whose lease has lapsed is recovered
  by the same conservative settlement, and the port leaves the lease columns to the worker that owns
  them.
* **A serial scope takes no aggregate hold.** A scope that cannot honour aggregate holds answers
  `scope_is_serial` and admits calls one at a time against the ledger.
* **A call that does not fit is refused.** Both implementations answer `insufficient_budget` for a
  single call the remaining budget cannot pay.
* **A hold carries nothing private.** The reservation writes identifiers, integers and instants into
  the work item's existing hold columns and never stores text, a prompt or a provider payload.
* **The configured charges count.** The opening balance and the conservative charge for an `unknown`
  ledger row are part of the arithmetic, so admission cannot admit a hold the guard would refuse.

Everything is synthetic and offline. Each test opens a real migrated SQLite file copied from the
session template, supplies every instant from a literal clock and uses an empty-or-charged ledger,
so no socket is opened, no provider is called and two runs produce the same figures. The opening
charge
and the per-call charge for an `unknown` row are zero in the focused cases, so each expected figure
is the reservation arithmetic alone; both charges are exercised by
`test_the_configured_opening_and_unknown_charges_count_against_the_budget`, and the ledger policy
that prices them is covered by `tests/invariants/test_live_budget.py`.
"""

from __future__ import annotations

import re
from collections.abc import Generator, Mapping
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, insert, select, update

from roleward.adapters.persistence.spend import SqliteSpendLedger
from roleward.adapters.persistence.spend_reservations import (
    RESERVATION_ID_PREFIX,
    ReservationRequest,
    SerialSpendReservations,
    SpendReservationPort,
    SqliteSpendReservations,
)
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    WorkItemKind,
    WorkItemPhase,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ANALYSIS_WORK_ITEMS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.engine.contracts.ids import UUID7_PATTERN
from roleward.engine.contracts.live import SpendBasis, SpendRecord
from roleward.engine.contracts.scope import Scope

#: Owner every reservation case is charged to.
OWNER: Final[str] = "owner:infer-reservations"

#: Journey the work items are scoped to.
JOURNEY: Final[str] = "journey:0190f3a0-5000-7000-8000-0000000e0001"

#: Operation runs the work items name; both exist so a test can seed more than one item.
RUN_A: Final[str] = "run:0190f3a0-5000-7000-8000-0000000f0001"
RUN_B: Final[str] = "run:0190f3a0-5000-7000-8000-0000000f0002"

#: Work item identifiers, shaped `work:<uuid7>` as the registry states.
WORK_A: Final[str] = "work:0190f3a0-5000-7000-8000-0000000d0001"
WORK_B: Final[str] = "work:0190f3a0-5000-7000-8000-0000000d0002"
WORK_C: Final[str] = "work:0190f3a0-5000-7000-8000-0000000d0003"
WORK_D: Final[str] = "work:0190f3a0-5000-7000-8000-0000000d0004"

#: Synthetic model identifier recorded on every ledger row; it names no real deployment.
MODEL: Final[str] = "synthetic/reservation-model-v1"

#: Literal instant every case settles at; no test reads the wall clock.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)

#: A later instant, so "a repeat wrote nothing" is observable through `updated_at`.
LATER_TIME: Final[datetime] = FIXED_TIME + timedelta(minutes=5)

#: The lease a marked dispatch holds, and the instant after it lapses.
DISPATCH_LEASE: Final[timedelta] = timedelta(minutes=2)

#: The `rsv:<uuid7>` identifier shape this port mints.
RESERVATION_ID_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^{RESERVATION_ID_PREFIX}{UUID7_PATTERN}$"
)

#: Identifiers a work-item row may legitimately carry, by their documented prefix. `rsv:` is the
#: hold identifier this port mints; the rest are the scope, work item and operation-run anchors.
IDENTIFIER_PREFIXES: Final[tuple[str, ...]] = ("owner:", "journey:", "work:", "run:", "rsv:")

#: Every closed vocabulary value a work-item row may hold in a text column.
CLOSED_VALUES: Final[frozenset[str]] = frozenset(
    {member.value for member in WorkItemKind}
    | {member.value for member in WorkItemState}
    | {member.value for member in WorkItemPhase}
)

#: Column-name fragments that would mean the registry had started storing content or a secret.
FORBIDDEN_COLUMN_FRAGMENTS: Final[tuple[str, ...]] = (
    "prompt",
    "payload",
    "message",
    "excerpt",
    "url",
    "secret",
    "password",
    "response",
    "reasoning",
    "content",
    "title",
    "body",
    "model",
)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Generator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


def _seed_scope(engine: Engine) -> None:
    """Insert the owner, journey and two operation runs the work items anchor to.

    Args:
        engine: This test's engine.

    Notes:
        The work registry's foreign keys require all three, so every case starts from the same
        minimal scaffold. Nothing here is authoritative learner data.
    """
    with write_transaction(engine) as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIME.isoformat()))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic reservation journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360],
                updated_at=FIXED_TIME.isoformat(),
                version=1,
            )
        )
        for run_id in (RUN_A, RUN_B):
            connection.execute(
                insert(OPERATION_RUNS).values(
                    run_id=run_id,
                    operation="analyse_review",
                    owner_id=OWNER,
                    journey_id=JOURNEY,
                    idempotency_key=f"reservation-{run_id}",
                    input_versions={},
                    status="running",
                    attempt_count=0,
                    started_at=FIXED_TIME.isoformat(),
                )
            )


def _item(work_item_id: str, *, run_id: str = RUN_A) -> AnalysisWorkItem:
    """Build one queued work item with the "nothing has happened yet" values.

    Args:
        work_item_id: `work:<uuid7>` identifier of the row.
        run_id: Operation run the item commits through.

    Returns:
        A valid registry row whose hold columns are empty, so a reservation is the only writer of
        them.
    """
    return AnalysisWorkItem(
        work_item_id=work_item_id,
        owner_id=OWNER,
        journey_id=JOURNEY,
        kind=WorkItemKind.REVIEW,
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
        compatibility_digest=None,
        error_code=None,
        created_at=FIXED_TIME,
        updated_at=FIXED_TIME,
    )


def _append_item(engine: Engine, work_item_id: str, *, run_id: str = RUN_A) -> None:
    """Append one queued work item through the registry's own idempotent append.

    Args:
        engine: This test's engine.
        work_item_id: Identifier of the row to append.
        run_id: Operation run the item commits through.
    """
    AnalysisWorkItemStore(engine).append(_item(work_item_id, run_id=run_id), now=FIXED_TIME)


def _request(work_item_id: str, max_cost_micros: int, *, run_id: str = RUN_A) -> ReservationRequest:
    """Build one reservation request for a work item and a ceiling.

    Args:
        work_item_id: Work item the hold belongs to.
        max_cost_micros: Ceiling the caller asks to hold, in integer micro-USD.
        run_id: Operation run the work item commits through.

    Returns:
        The validated request a worker would build before dispatching.
    """
    return ReservationRequest(
        owner_id=OWNER,
        journey_id=JOURNEY,
        run_id=run_id,
        work_item_id=work_item_id,
        max_cost_micros=max_cost_micros,
        call_kind="job",
    )


def _aggregate(
    engine: Engine,
    *,
    cap_micro_usd: int,
    per_call_ceiling_micro_usd: int = 0,
    opening_charge_micro_usd: int = 0,
) -> SpendReservationPort:
    """Build the aggregate port over this test's engine and budget.

    Args:
        engine: This test's engine.
        cap_micro_usd: The owner's cap for the scope.
        per_call_ceiling_micro_usd: Charge for one `unknown` ledger row; zero unless a case
            prices it.
        opening_charge_micro_usd: Spend that predates the ledger; zero unless a case prices it.

    Returns:
        The atomic implementation A04 and A05 consume for overlapping dispatches.
    """
    return SqliteSpendReservations(
        engine,
        cap_micro_usd=cap_micro_usd,
        per_call_ceiling_micro_usd=per_call_ceiling_micro_usd,
        opening_charge_micro_usd=opening_charge_micro_usd,
    )


def _serial(
    engine: Engine,
    *,
    cap_micro_usd: int,
    per_call_ceiling_micro_usd: int = 0,
    opening_charge_micro_usd: int = 0,
) -> SpendReservationPort:
    """Build the serial port a scope that cannot hold aggregates falls back to.

    Args:
        engine: This test's engine.
        cap_micro_usd: The owner's cap for the scope.
        per_call_ceiling_micro_usd: Charge for one `unknown` ledger row; zero unless a case
            prices it.
        opening_charge_micro_usd: Spend that predates the ledger; zero unless a case prices it.

    Returns:
        The serial implementation: no durable hold, one call decided against the ledger.
    """
    return SerialSpendReservations(
        engine,
        cap_micro_usd=cap_micro_usd,
        per_call_ceiling_micro_usd=per_call_ceiling_micro_usd,
        opening_charge_micro_usd=opening_charge_micro_usd,
    )


def _append_charge(
    engine: Engine,
    *,
    cost_micro_usd: int,
    run_id: str = RUN_A,
    basis: SpendBasis = SpendBasis.REPORTED,
) -> None:
    """Record one actual charge through the existing ledger, as a worker's call would.

    Args:
        engine: This test's engine.
        cost_micro_usd: Integer micro-USD the call cost.
        run_id: Operation run the call belongs to.
        basis: `reported` for a priced call; `unknown` records a call whose usage nobody reported,
            which carries no figure at all.
    """
    record = (
        SpendRecord(
            run_id=run_id,
            model=MODEL,
            basis=SpendBasis.UNKNOWN,
            recorded_at=FIXED_TIME,
        )
        if basis is SpendBasis.UNKNOWN
        else SpendRecord(
            run_id=run_id,
            model=MODEL,
            basis=basis,
            cost_micro_usd=cost_micro_usd,
            recorded_at=FIXED_TIME,
        )
    )
    SqliteSpendLedger(engine).append(Scope(owner_id=OWNER, journey_id=JOURNEY), record)


def _mark_dispatch(
    engine: Engine, work_item_id: str, *, started_at: datetime, expires_at: datetime
) -> None:
    """Record the durable dispatch marker and claim lease a worker writes before its provider call.

    Args:
        engine: This test's engine.
        work_item_id: Work item being dispatched.
        started_at: Instant the provider call was marked.
        expires_at: Instant the claim lease lapses.

    Notes:
        A05 owns these columns. The reservation port must neither write nor clear them, which is why
        the expiry case seeds them outside the port.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.work_item_id == work_item_id)
            .values(
                dispatch_started_at=started_at.astimezone(UTC).isoformat(),
                lease_expires_at=expires_at.astimezone(UTC).isoformat(),
            )
        )


def _row(engine: Engine, work_item_id: str) -> dict[str, object]:
    """Read every column of one work item row, as plain values.

    Args:
        engine: This test's engine.
        work_item_id: Identifier of the row to read.

    Returns:
        Column name to stored value for the row that carries the hold. Every column is selected
        explicitly, because the point of several cases is which columns the port did *not* touch.
    """
    table = ANALYSIS_WORK_ITEMS.c
    with read_transaction(engine) as connection:
        row = (
            connection.execute(
                select(
                    table.work_item_id,
                    table.owner_id,
                    table.journey_id,
                    table.kind,
                    table.stage,
                    table.parent_work_item_id,
                    table.retry_of_work_item_id,
                    table.run_id,
                    table.state,
                    table.phase,
                    table.revision,
                    table.attempt_generation,
                    table.lease_token,
                    table.lease_expires_at,
                    table.dispatch_started_at,
                    table.reservation_id,
                    table.reserved_cost_micros,
                    table.compatibility_digest,
                    table.error_code,
                    table.created_at,
                    table.updated_at,
                ).where(table.work_item_id == work_item_id)
            )
            .mappings()
            .one()
        )
    return dict(row)


def _open_holds(engine: Engine) -> list[Mapping[str, object]]:
    """Read the scope's open holds, ordered by work item identifier.

    Args:
        engine: This test's engine.

    Returns:
        The rows whose `reservation_id` names an open hold, so "no hold was taken" and "exactly one
        hold exists" are both facts a case can state.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(
                    ANALYSIS_WORK_ITEMS.c.work_item_id,
                    ANALYSIS_WORK_ITEMS.c.reservation_id,
                    ANALYSIS_WORK_ITEMS.c.reserved_cost_micros,
                )
                .where(ANALYSIS_WORK_ITEMS.c.reservation_id.is_not(None))
                .order_by(ANALYSIS_WORK_ITEMS.c.work_item_id)
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def _hold_of(engine: Engine, work_item_id: str) -> tuple[object, object]:
    """Return one row's open hold identifier and cost, for a compact assertion.

    Args:
        engine: This test's engine.
        work_item_id: Identifier of the row to read.

    Returns:
        The pair `(reservation_id, reserved_cost_micros)` exactly as stored.
    """
    row = _row(engine, work_item_id)
    return row["reservation_id"], row["reserved_cost_micros"]


def test_two_contenders_for_the_final_allocation_admit_one(engine: Engine) -> None:
    """The second contender for the last allocation is refused inside the write lock."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    port = _aggregate(engine, cap_micro_usd=1_000)

    first = port.reserve(_request(WORK_A, 1_000), now=FIXED_TIME)
    second = port.reserve(_request(WORK_B, 1_000), now=FIXED_TIME)

    assert first.admitted is True
    assert first.reason == "admitted"
    assert RESERVATION_ID_PATTERN.match(first.reservation_id) is not None
    assert second.admitted is False
    assert second.reason == "insufficient_budget"
    assert second.reservation_id == ""
    # Exactly one hold exists, and the refused contender wrote nothing at all.
    assert _hold_of(engine, WORK_A) == (first.reservation_id, 1_000)
    assert _hold_of(engine, WORK_B) == (None, None)
    assert [hold["work_item_id"] for hold in _open_holds(engine)] == [WORK_A]


def test_a_one_call_remainder_admits_only_a_single_call(engine: Engine) -> None:
    """A remainder the size of one ceiling admits one more hold, not two."""
    _seed_scope(engine)
    for work_item_id in (WORK_A, WORK_B, WORK_C, WORK_D):
        _append_item(engine, work_item_id)
    port = _aggregate(engine, cap_micro_usd=3_000)

    assert port.reserve(_request(WORK_A, 2_000), now=FIXED_TIME).admitted is True
    assert port.reserve(_request(WORK_B, 1_000), now=FIXED_TIME).admitted is True
    # The cap is now fully held, so neither a second 1 000 call nor a smaller 500 one fits.
    assert port.reserve(_request(WORK_C, 1_000), now=FIXED_TIME).reason == "insufficient_budget"
    assert port.reserve(_request(WORK_D, 500), now=FIXED_TIME).reason == "insufficient_budget"
    assert len(_open_holds(engine)) == 2


def test_a_second_reserve_for_one_work_item_is_idempotent(engine: Engine) -> None:
    """A repeated admission returns the same hold and writes no second envelope."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    port = _aggregate(engine, cap_micro_usd=1_000)

    first = port.reserve(_request(WORK_A, 600), now=FIXED_TIME)
    row_after_first = _row(engine, WORK_A)
    repeat = port.reserve(_request(WORK_A, 600), now=LATER_TIME)

    assert repeat.admitted is True
    assert repeat.reason == "already_reserved"
    assert repeat.reservation_id == first.reservation_id
    # The repeat changed nothing: the same identifier, ceiling and change instant are still stored.
    assert _row(engine, WORK_A) == row_after_first
    assert row_after_first["updated_at"] == FIXED_TIME.isoformat()
    # A duplicate hold would have been 1 200 of a 1 000 cap and refused this 400 clue.
    assert port.reserve(_request(WORK_B, 400), now=FIXED_TIME).reason == "admitted"
    assert len(_open_holds(engine)) == 2


def test_cancelling_an_undispatched_hold_releases_the_allocation(engine: Engine) -> None:
    """A hold whose call was never dispatched settles at zero and frees its budget."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    port = _aggregate(engine, cap_micro_usd=1_000)

    held = port.reserve(_request(WORK_A, 700), now=FIXED_TIME)
    assert _hold_of(engine, WORK_A) == (held.reservation_id, 700)
    # The work item was never marked as dispatched, so no provider call can have billed.
    assert _row(engine, WORK_A)["dispatch_started_at"] is None
    assert port.reserve(_request(WORK_B, 400), now=FIXED_TIME).reason == "insufficient_budget"

    released = port.settle(held.reservation_id, usage_known=True, spent_micros=0, now=LATER_TIME)

    assert released.admitted is True
    assert released.reason == "admitted"
    assert _hold_of(engine, WORK_A) == (None, 0)
    # The released ceiling no longer counts, so the refused 400 now fits.
    assert port.reserve(_request(WORK_B, 400), now=LATER_TIME).admitted is True


def test_settlement_is_idempotent(engine: Engine) -> None:
    """A second settlement of one hold answers `unknown` and changes nothing."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    port = _aggregate(engine, cap_micro_usd=10_000)

    held = port.reserve(_request(WORK_A, 800), now=FIXED_TIME)
    first = port.settle(held.reservation_id, usage_known=True, spent_micros=300, now=FIXED_TIME)
    row_after_first = _row(engine, WORK_A)

    second = port.settle(held.reservation_id, usage_known=True, spent_micros=300, now=LATER_TIME)

    assert first.admitted is True
    assert second.admitted is False
    assert second.reason == "unknown"
    assert second.reservation_id == ""
    # The first settlement's figure is untouched: no second charge, no re-open, no re-release.
    assert _row(engine, WORK_A) == row_after_first
    assert _hold_of(engine, WORK_A) == (None, 300)
    # The settled hold is not open, so the scope's whole cap is available to the next dispatch.
    assert port.reserve(_request(WORK_B, 10_000), now=LATER_TIME).admitted is True


def test_unknown_usage_settles_conservatively_at_the_reserved_ceiling(engine: Engine) -> None:
    """A call whose provider outcome nobody knows settles at its ceiling, never at zero."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    port = _aggregate(engine, cap_micro_usd=10_000)

    held = port.reserve(_request(WORK_A, 900), now=FIXED_TIME)
    settled = port.settle(held.reservation_id, usage_known=False, spent_micros=None, now=FIXED_TIME)

    assert settled.admitted is True
    # The stored figure is the reserved ceiling itself, so a reader can see what the call must be
    # charged even though no provider figure exists.
    assert _hold_of(engine, WORK_A) == (None, 900)
    assert _row(engine, WORK_A)["reserved_cost_micros"] != 0
    # The hold no longer withholds budget, and the next contender gets the whole cap.
    assert [hold for hold in _open_holds(engine)] == []
    assert port.reserve(_request(WORK_B, 10_000), now=FIXED_TIME).admitted is True


def test_an_expired_dispatch_settles_as_unknown(engine: Engine) -> None:
    """A dispatched call whose claim lapsed settles at its ceiling without touching the lease."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    port = _aggregate(engine, cap_micro_usd=10_000)

    held = port.reserve(_request(WORK_A, 900), now=FIXED_TIME)
    expires_at = FIXED_TIME + DISPATCH_LEASE
    _mark_dispatch(engine, WORK_A, started_at=FIXED_TIME, expires_at=expires_at)
    recovery_instant = expires_at + DISPATCH_LEASE

    settled = port.settle(
        held.reservation_id, usage_known=False, spent_micros=None, now=recovery_instant
    )

    assert settled.admitted is True
    row = _row(engine, WORK_A)
    # Nothing about the expiry makes the call free: the reserved ceiling is the disposition.
    assert row["reservation_id"] is None
    assert row["reserved_cost_micros"] == 900
    # The dispatch marker and the lease belong to the worker's recovery path, not to this port.
    assert row["dispatch_started_at"] == FIXED_TIME.isoformat()
    assert row["lease_expires_at"] == expires_at.isoformat()
    assert row["updated_at"] == recovery_instant.isoformat()
    assert port.reserve(_request(WORK_B, 10_000), now=recovery_instant).admitted is True


def test_a_scope_that_cannot_hold_aggregate_budget_admits_serially(engine: Engine) -> None:
    """A serial scope grants no hold and admits its calls one at a time against the ledger."""
    _seed_scope(engine)
    for work_item_id in (WORK_A, WORK_B, WORK_C, WORK_D):
        _append_item(engine, work_item_id)
    port = _serial(engine, cap_micro_usd=3_000)

    for work_item_id in (WORK_A, WORK_B, WORK_C):
        answer = port.reserve(_request(work_item_id, 1_000), now=FIXED_TIME)
        # No aggregate hold is possible, so the port directs the caller to serial admission; it
        # never answers `admitted`, which a caller could mistake for a durable envelope.
        assert answer.admitted is False
        assert answer.reason == "scope_is_serial"
        assert answer.reservation_id == ""
        # The caller runs its one call and records the charge through the ordinary ledger.
        _append_charge(engine, cost_micro_usd=1_000)

    # Three serial calls have spent the whole cap, so the fourth single call is refused.
    assert port.reserve(_request(WORK_D, 1_000), now=FIXED_TIME).reason == "insufficient_budget"
    # A serial scope never writes a hold, so two callers cannot both believe they hold budget.
    assert _open_holds(engine) == []


def test_a_single_call_that_does_not_fit_is_refused(engine: Engine) -> None:
    """Both implementations refuse a call the recorded spend leaves no room for."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_charge(engine, cost_micro_usd=800)

    aggregate = _aggregate(engine, cap_micro_usd=1_000)
    serial = _serial(engine, cap_micro_usd=1_000)
    for answer in (
        aggregate.reserve(_request(WORK_A, 500), now=FIXED_TIME),
        serial.reserve(_request(WORK_A, 500), now=FIXED_TIME),
    ):
        assert answer.admitted is False
        assert answer.reason == "insufficient_budget"
        assert answer.reservation_id == ""
    # A refusal holds nothing, so the work item's hold columns stay empty.
    assert _hold_of(engine, WORK_A) == (None, None)


def test_the_reservation_row_carries_no_text_or_provider_payload(engine: Engine) -> None:
    """The port writes only identifiers, an integer and an instant into the existing columns."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    before = _row(engine, WORK_A)
    port = _aggregate(engine, cap_micro_usd=10_000)

    request = _request(WORK_A, 900)
    held = port.reserve(request, now=LATER_TIME)
    reserved = _row(engine, WORK_A)
    settlement_time = LATER_TIME + timedelta(minutes=5)
    port.settle(held.reservation_id, usage_known=False, spent_micros=None, now=settlement_time)
    after = _row(engine, WORK_A)

    # The request itself has no free-text field: identifiers, one integer and one closed value.
    assert {field.name for field in fields(ReservationRequest)} == {
        "owner_id",
        "journey_id",
        "run_id",
        "work_item_id",
        "max_cost_micros",
        "call_kind",
    }
    # At admission the port wrote the minted identifier and the ceiling, and nothing else: every
    # lease, state, counter and provenance column is untouched.
    assert RESERVATION_ID_PATTERN.match(held.reservation_id) is not None
    assert reserved["reservation_id"] == held.reservation_id
    assert {name for name in reserved if reserved[name] != before[name]} == {
        "reservation_id",
        "reserved_cost_micros",
        "updated_at",
    }
    # Over the whole reserve-and-settle cycle no other column changed either; the identifier is
    # cleared again because the hold is closed.
    assert {name for name in after if after[name] != before[name]} <= {
        "reservation_id",
        "reserved_cost_micros",
        "updated_at",
    }
    # No column of the row holds free text: every text value is an identifier, a closed vocabulary
    # value or an ISO-8601 instant, so there is nothing private to redact.
    for row in (reserved, after):
        for name, value in row.items():
            if not isinstance(value, str):
                continue
            assert (
                value.startswith(IDENTIFIER_PREFIXES)
                or value in CLOSED_VALUES
                or bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T[0-9:.+]+\+00:00", value))
            ), name
    # The registry has no column that could carry a prompt, a provider echo or a payload.
    assert {
        name for name in after for fragment in FORBIDDEN_COLUMN_FRAGMENTS if fragment in name
    } == set()


def test_the_configured_opening_and_unknown_charges_count_against_the_budget(
    engine: Engine,
) -> None:
    """Admission charges the opening balance and every `unknown` row, as the live guard does."""
    _seed_scope(engine)
    _append_item(engine, WORK_A)
    _append_item(engine, WORK_B)
    # One call happened whose usage nobody reported: the ledger holds no figure for it.
    _append_charge(engine, cost_micro_usd=0, basis=SpendBasis.UNKNOWN)

    pricing = _aggregate(
        engine, cap_micro_usd=1_000, per_call_ceiling_micro_usd=100, opening_charge_micro_usd=400
    )
    ignoring = _aggregate(engine, cap_micro_usd=1_000)

    # A port that ignored both charges reads an empty ledger and admits a 600 call; the priced port
    # must not, which is what keeps admission and the guard from disagreeing about the balance.
    unchecked = ignoring.reserve(_request(WORK_B, 600), now=FIXED_TIME)
    assert unchecked.admitted is True
    assert (
        ignoring.settle(
            unchecked.reservation_id, usage_known=True, spent_micros=0, now=FIXED_TIME
        ).admitted
        is True
    )
    # Spend is now 400 opening + 0 recorded + 100 for the unknown call = 500, so a 500 hold fits
    # exactly and a second 500 call does not.
    assert pricing.reserve(_request(WORK_A, 500), now=FIXED_TIME).admitted is True
    assert pricing.reserve(_request(WORK_B, 500), now=FIXED_TIME).reason == "insufficient_budget"
