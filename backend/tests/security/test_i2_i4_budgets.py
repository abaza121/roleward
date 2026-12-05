"""X.09: per-owner usage counters and the budget gate that stops a run before its work.

The runner's owner budget is enforced inside the claim transaction, so these tests prove the two
properties that matter for safety:

* a run refused for budget is recorded `failed` with `BUDGET_EXCEEDED` before the step runs, takes
  no lease, writes no checkpoint and leaves no partial result; the refusal is a typed
  `BudgetFailure` naming the cap and when the window frees a slot;
* the counters are per owner, exclude the run being claimed (so a retry of a counted run spends no
  second slot) and roll off with the window, while a foreign scope can neither claim the run nor
  see it in its own usage.

Everything is synthetic and offline: literal owners, a literal clock, no model, no search provider
and no network. Databases are real migrated files, because the gate is a SQLite transaction and the
`operation_runs` lease columns are what it must leave untouched.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, func, insert, select

from roleward.adapters.persistence.runs import SqliteRunRepository
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import NotFoundFailure
from roleward.engine.runtime.errors import BudgetFailure, ProviderFailure
from roleward.engine.runtime.runner import (
    OperationPolicy,
    OperationRunner,
    OwnerBudget,
    OwnerBudgetFailure,
    OwnerUsage,
)

#: The owner the budget is charged to.
OWNER: Final[str] = "owner:budget"

#: A second owner, used to prove the counters are per principal.
OTHER_OWNER: Final[str] = "owner:budget-other"

#: Literal start instant; no test reads the wall clock.
START: Final[datetime] = datetime(2026, 12, 5, 0, 0, 0, tzinfo=UTC)

#: The I2-I4 operation the seeded runs name.
OPERATION: Final[str] = "generate_plan"

#: Run identifiers, written literally so no fixture mints one.
RUN_A: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000a1"
RUN_B: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000b2"
RUN_C: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000c3"

#: Safe message a synthetic provider failure carries; it names no prompt or provider text.
PROVIDER_MESSAGE: Final[str] = "The synthetic provider is unavailable."


class _Clock:
    """Injected instant source a test advances without sleeping.

    Attributes:
        now: The instant every read returns; timezone-aware.
    """

    def __init__(self, now: datetime) -> None:
        """Start the clock at one fixed instant.

        Args:
            now: Timezone-aware instant the test begins at.
        """
        self.now = now

    def __call__(self) -> datetime:
        """Return the current test instant.

        Returns:
            The instant stored in `now`.
        """
        return self.now

    def advance(self, seconds: int) -> None:
        """Move the clock forward.

        Args:
            seconds: How many seconds to add.
        """
        self.now = self.now + timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class _StoredRun:
    """The run columns these tests assert the budget gate left untouched.

    Attributes:
        status: Stored lifecycle status text.
        attempt_count: Claims the run has taken.
        lease_holder: Process holding the fence, or `None`.
        result_hash: Committed result hash, or `None`.
        error_code: Closed failure code, or `None`.
    """

    status: str
    attempt_count: int
    lease_holder: str | None
    result_hash: str | None
    error_code: str | None


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Yield a production-shaped engine over this test's migrated database.

    Args:
        migrated_db_path: Per-test copy of the session's migrated database.

    Yields:
        The engine. Disposal checkpoints the WAL and releases the file handle.
    """
    built = create_sqlite_engine(migrated_db_path)
    try:
        yield built
    finally:
        built.dispose()


def _scope(owner_id: str = OWNER) -> Scope:
    """Build the owner-scoped authorisation value these runs belong to.

    Args:
        owner_id: Principal the scope names.

    Returns:
        An owner-scoped `Scope` with no journey.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _seed_owner(engine: Engine, owner_id: str = OWNER) -> None:
    """Insert one synthetic owner row, the foreign-key anchor every run needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to create.
    """
    with engine.connect() as connection:
        connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=START.isoformat()))
        connection.commit()


def _seed_run(
    engine: Engine,
    run_id: RunId,
    *,
    owner_id: str = OWNER,
    started_at: datetime = START,
    attempt_count: int = 0,
) -> None:
    """Insert one pinned run row for a budget case.

    Args:
        engine: This test's engine.
        run_id: Run identifier to create.
        owner_id: Owner the run belongs to; it must already exist.
        started_at: Instant the run was pinned, which decides its usage window.
        attempt_count: Claims already recorded, so a case can start with a spent slot.
    """
    with engine.connect() as connection:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=run_id,
                operation=OPERATION,
                owner_id=owner_id,
                journey_id=None,
                idempotency_key=f"replay-{run_id[-4:]}",
                input_versions={},
                status=OperationStatus.NEEDS_INPUT.value,
                attempt_count=attempt_count,
                started_at=started_at.isoformat(),
            )
        )
        connection.commit()


def _stored_run(engine: Engine, run_id: RunId) -> _StoredRun:
    """Read the run columns the budget gate must leave or change.

    Args:
        engine: This test's engine.
        run_id: Run identifier to read.

    Returns:
        The stored columns in a typed value.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            select(
                OPERATION_RUNS.c.status,
                OPERATION_RUNS.c.attempt_count,
                OPERATION_RUNS.c.lease_owner,
                OPERATION_RUNS.c.result_hash,
                OPERATION_RUNS.c.error_code,
            ).where(OPERATION_RUNS.c.run_id == run_id)
        ).one()
    return _StoredRun(
        status=str(row.status),
        attempt_count=int(row.attempt_count),
        lease_holder=None if row.lease_owner is None else str(row.lease_owner),
        result_hash=None if row.result_hash is None else str(row.result_hash),
        error_code=None if row.error_code is None else str(row.error_code),
    )


def _checkpoint_count(engine: Engine, run_id: RunId) -> int:
    """Count the checkpoints one run stored.

    Args:
        engine: This test's engine.
        run_id: Run whose checkpoints are counted.

    Returns:
        The number of rows; a refused run has none.
    """
    with read_transaction(engine) as connection:
        count = connection.execute(
            select(func.count()).where(OPERATION_RUN_CHECKPOINTS.c.run_id == run_id)
        ).scalar_one()
    return int(count)


def _runner(
    engine: Engine,
    clock: _Clock,
    *,
    budget: OwnerBudget | None,
    max_attempts: int = 3,
) -> OperationRunner:
    """Build a runner over one engine with an explicit owner budget.

    Args:
        engine: This test's engine.
        clock: Injected instant source.
        budget: Per-owner ceiling, or `None` for a case that only counts usage.
        max_attempts: Attempt cap the policy enforces.

    Returns:
        The runner.
    """
    return OperationRunner(
        repository=SqliteRunRepository(engine),
        policy=OperationPolicy(lease_seconds=300, max_attempts=max_attempts, budget=budget),
        clock=clock,
    )


def _result(text: str) -> dict[str, object]:
    """Build one canonical JSON result document.

    Args:
        text: Marker stored in the result.

    Returns:
        A JSON object the runner can hash and store.
    """
    return {"marker": text}


def _usage_counts(usage: OwnerUsage) -> tuple[int, int, int, int]:
    """Project the counters a test asserts into one comparable tuple.

    Args:
        usage: Owner counters from the runner.

    Returns:
        `(claimed_runs, attempts, completed_runs, failed_runs)`.
    """
    return (
        usage.claimed_runs,
        usage.attempts,
        usage.completed_runs,
        usage.failed_runs,
    )


def test_an_exhausted_owner_budget_stops_before_work_and_records_the_refusal(
    engine: Engine,
) -> None:
    """The step never runs, no lease or checkpoint is written, and the run is visibly refused."""
    _seed_owner(engine)
    _seed_run(engine, RUN_A)
    _seed_run(engine, RUN_B)
    clock = _Clock(START)
    budget = OwnerBudget(max_claimed_runs=1, window_seconds=3600)
    runner = _runner(engine, clock, budget=budget)
    scope = _scope()
    # Arrange: owner A has spent its one slot on a completed run.
    runner.run_once(scope, RUN_A, lambda context: _result("first"), holder="process:first")
    worked: list[str] = []

    def never_runs(context: object) -> Mapping[str, object]:
        """Fail the test's safety property if the budget gate calls the step.

        Args:
            context: Unused live claim.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because the step must not run.
        """
        del context
        worked.append("budget-gate-called-the-step")
        raise AssertionError("a budget-refused run must not do work")

    # Act: the second run is refused inside the claim, before the step is called.
    with pytest.raises(OwnerBudgetFailure) as refused:
        runner.run_once(scope, RUN_B, never_runs, holder="process:second")

    assert isinstance(refused.value, BudgetFailure)
    assert refused.value.code is ErrorCode.BUDGET_EXCEEDED
    assert refused.value.retryable is True
    assert dict(refused.value.details) == {
        "operation": OPERATION,
        "limit": 1,
        "retry_after_seconds": 3600,
    }
    assert worked == []
    stored = _stored_run(engine, RUN_B)
    assert stored.status == OperationStatus.FAILED.value
    assert stored.attempt_count == 0
    assert stored.lease_holder is None
    assert stored.result_hash is None
    assert stored.error_code == ErrorCode.BUDGET_EXCEEDED.value
    assert _checkpoint_count(engine, RUN_B) == 0
    assert runner.owner_usage(OWNER).claimed_runs == 1
    assert runner.owner_usage(OWNER).failed_runs == 1
    # A refused run is terminal, so recovery never picks it up and no work is resumed.
    assert SqliteRunRepository(engine).recoverable_runs(scope, now=clock.now, limit=10) == ()


def test_the_refusal_reports_when_the_next_slot_frees(engine: Engine) -> None:
    """The wait is the time left until the oldest counted run leaves the window."""
    _seed_owner(engine)
    _seed_run(engine, RUN_A, started_at=START - timedelta(seconds=3000), attempt_count=1)
    _seed_run(engine, RUN_B)
    clock = _Clock(START)
    runner = _runner(engine, clock, budget=OwnerBudget(max_claimed_runs=1, window_seconds=3600))

    with pytest.raises(OwnerBudgetFailure) as refused:
        runner.run_once(_scope(), RUN_B, lambda context: _result("b"), holder="process:first")

    assert dict(refused.value.details)["retry_after_seconds"] == 600


def test_retrying_a_counted_run_does_not_spend_a_second_slot(engine: Engine) -> None:
    """A retry of the same run is excluded from its own usage, so the budget is spent once."""
    _seed_owner(engine)
    _seed_run(engine, RUN_A)
    _seed_run(engine, RUN_B)
    clock = _Clock(START)
    budget = OwnerBudget(max_claimed_runs=1, window_seconds=3600)
    runner = _runner(engine, clock, budget=budget)
    scope = _scope()

    def retryable(context: object) -> Mapping[str, object]:
        """Fail the first attempt retryably.

        Args:
            context: Unused live claim.

        Returns:
            Never returns.

        Raises:
            ProviderFailure: Always, marked retryable.
        """
        del context
        raise ProviderFailure(ErrorCode.PROVIDER_UNAVAILABLE, PROVIDER_MESSAGE, retryable=True)

    # Arrange: one retryable failure leaves the run resumable but the slot already counted.
    with pytest.raises(ProviderFailure):
        runner.run_once(scope, RUN_A, retryable, holder="process:first")

    assert _usage_counts(runner.owner_usage(OWNER)) == (1, 1, 0, 0)
    completed = runner.run_once(
        scope, RUN_A, lambda context: _result("retried"), holder="process:second"
    )
    assert completed.attempt == 2
    assert _usage_counts(runner.owner_usage(OWNER)) == (1, 2, 1, 0)

    # Act: the retry did not spend a second slot, so a fresh run is still refused at the cap.
    with pytest.raises(OwnerBudgetFailure):
        runner.run_once(scope, RUN_B, lambda context: _result("b"), holder="process:third")

    assert _stored_run(engine, RUN_B).error_code == ErrorCode.BUDGET_EXCEEDED.value


def test_another_owner_does_not_consume_the_budget(engine: Engine) -> None:
    """Two owners each get their own window: one owner's work never charges another."""
    _seed_owner(engine)
    _seed_owner(engine, OTHER_OWNER)
    _seed_run(engine, RUN_A)
    _seed_run(engine, RUN_B, owner_id=OTHER_OWNER)
    clock = _Clock(START)
    budget = OwnerBudget(max_claimed_runs=1, window_seconds=3600)
    runner = _runner(engine, clock, budget=budget)

    first = runner.run_once(_scope(), RUN_A, lambda context: _result("a"), holder="process:first")
    second = runner.run_once(
        _scope(OTHER_OWNER), RUN_B, lambda context: _result("b"), holder="process:second"
    )

    assert first.status is OperationStatus.COMPLETE
    assert second.status is OperationStatus.COMPLETE
    assert _usage_counts(runner.owner_usage(OWNER)) == (1, 1, 1, 0)
    assert _usage_counts(runner.owner_usage(OTHER_OWNER)) == (1, 1, 1, 0)


def test_a_foreign_scope_cannot_claim_the_run_or_see_its_usage(engine: Engine) -> None:
    """The gate and the read are both scoped: another owner sees an identical not-found."""
    _seed_owner(engine)
    _seed_owner(engine, OTHER_OWNER)
    _seed_run(engine, RUN_A)
    clock = _Clock(START)
    runner = _runner(engine, clock, budget=None)
    before = _stored_run(engine, RUN_A)

    with pytest.raises(NotFoundFailure) as foreign:
        runner.snapshot(_scope(OTHER_OWNER), RUN_A)
    with pytest.raises(NotFoundFailure) as missing:
        runner.snapshot(_scope(OTHER_OWNER), RUN_C)
    with pytest.raises(NotFoundFailure):
        runner.claim(_scope(OTHER_OWNER), RUN_A, holder="process:foreign")

    assert foreign.value.code is missing.value.code
    assert dict(foreign.value.details) == {}
    assert _stored_run(engine, RUN_A) == before
    assert _usage_counts(runner.owner_usage(OTHER_OWNER)) == (0, 0, 0, 0)


def test_the_window_frees_a_slot_after_it_passes(engine: Engine) -> None:
    """Usage is a rolling window: a run older than it no longer consumes a slot."""
    _seed_owner(engine)
    _seed_run(engine, RUN_A)
    clock = _Clock(START)
    budget = OwnerBudget(max_claimed_runs=1, window_seconds=3600)
    runner = _runner(engine, clock, budget=budget)
    scope = _scope()
    runner.run_once(scope, RUN_A, lambda context: _result("a"), holder="process:first")
    assert _usage_counts(runner.owner_usage(OWNER)) == (1, 1, 1, 0)

    clock.advance(3601)
    assert _usage_counts(runner.owner_usage(OWNER)) == (0, 0, 0, 0)
    _seed_run(engine, RUN_C, started_at=clock.now)
    completed = runner.run_once(scope, RUN_C, lambda context: _result("c"), holder="process:second")

    assert completed.status is OperationStatus.COMPLETE
    usage = runner.owner_usage(OWNER)
    assert _usage_counts(usage) == (1, 1, 1, 0)
    assert usage.oldest_claim_at == clock.now


def test_owner_usage_counts_claims_attempts_and_terminal_runs(engine: Engine) -> None:
    """The counters separate claimed runs from attempts and from terminal outcomes."""
    _seed_owner(engine)
    _seed_run(engine, RUN_A)
    _seed_run(engine, RUN_B)
    _seed_run(engine, RUN_C)
    clock = _Clock(START)
    runner = _runner(engine, clock, budget=None)
    scope = _scope()

    runner.run_once(scope, RUN_A, lambda context: _result("a"), holder="process:first")

    def retryable(context: object) -> Mapping[str, object]:
        """Fail once retryably so the same run records two attempts.

        Args:
            context: Unused live claim.

        Returns:
            Never returns.

        Raises:
            ProviderFailure: Always, marked retryable.
        """
        del context
        raise ProviderFailure(ErrorCode.PROVIDER_UNAVAILABLE, PROVIDER_MESSAGE, retryable=True)

    with pytest.raises(ProviderFailure):
        runner.run_once(scope, RUN_B, retryable, holder="process:second")
    runner.run_once(scope, RUN_B, lambda context: _result("b"), holder="process:third")

    def terminal(context: object) -> Mapping[str, object]:
        """Fail non-retryably.

        Args:
            context: Unused live claim.

        Returns:
            Never returns.

        Raises:
            ProviderFailure: Always, marked non-retryable.
        """
        del context
        raise ProviderFailure(
            ErrorCode.INVALID_MODEL_OUTPUT, "The synthetic output is invalid.", retryable=False
        )

    with pytest.raises(ProviderFailure):
        runner.run_once(scope, RUN_C, terminal, holder="process:fourth")

    # Act/Assert: three claimed runs, four attempts, two completions and one terminal failure.
    usage = runner.owner_usage(OWNER)
    assert _usage_counts(usage) == (3, 4, 2, 1)
    assert usage.oldest_claim_at == START
