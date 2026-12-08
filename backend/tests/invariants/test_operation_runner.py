"""X.09: the single-process durable operation runner's claim, lease, retry and recovery rules.

Each test proves one part of the state machine `roleward.engine.runtime.runner` defines over the
`operation_runs` and `operation_run_checkpoints` rows:

* one live claim per run, a second claim refused with a typed conflict, a renewal that extends the
  fence, and a lapsed fence that may be reclaimed at the next attempt;
* a run killed mid-operation leaves a recoverable row, and a new runner instance resumes it from
  its last checkpoint without repeating the work that checkpoint recorded;
* a completed run replays without minting an attempt, and a duplicate completion stores exactly one
  result while a different result is a typed conflict;
* the bounded attempt policy releases a retryable failure while attempts remain and ends the run
  `failed` with a visible closed code at the cap, including a final attempt killed instead of
  failed;
* no write transaction spans the external step: the step's own zero-timeout writer proves SQLite's
  write lock is free while it runs;
* the composition derives the lease and attempt cap from the settings X.05 exposed, without opening
  a database or introducing a second configuration layer.

All data is synthetic, the clock is a literal, and the step never calls a model, search provider or
socket. Databases are real migrated files from `tests/conftest.py`, because foreign keys, WAL and
`BEGIN IMMEDIATE` are exactly what the runner's transactions rely on.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
from sqlalchemy import Engine, insert, select

from roleward.adapters.persistence.runs import SqliteRunRepository
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.api.composition import EngineComposition
from roleward.api.settings import LlmMode, Settings
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ConflictFailure, ProviderFailure
from roleward.engine.runtime.runner import (
    RESULT_STAGE,
    AttemptsExhaustedFailure,
    LeaseHeldFailure,
    LeaseLapsedFailure,
    OperationPolicy,
    OperationRunner,
    OwnerBudget,
    ResultConflictFailure,
    RunContext,
    RunTerminalFailure,
)

#: The synthetic principal every run in this module belongs to.
OWNER: Final[str] = "owner:runner"

#: A second principal, used only to prove a claim is scoped.
OTHER_OWNER: Final[str] = "owner:runner-other"

#: Literal start instant; no test reads the wall clock.
START: Final[datetime] = datetime(2026, 12, 5, 0, 0, 0, tzinfo=UTC)

#: The I2-I4 operation a seeded run names.
OPERATION: Final[str] = "generate_plan"

#: Run identifiers, written literally so no fixture mints one.
RUN_ONE: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000001"
RUN_TWO: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000002"
RUN_THREE: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000003"
MISSING_RUN: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000ff"

#: Safe message a synthetic provider failure carries; it names no prompt or provider text.
PROVIDER_MESSAGE: Final[str] = "The synthetic provider is unavailable."


class _Killed(BaseException):
    """Stand-in for a process that dies mid-operation rather than failing a step.

    It derives from `BaseException` on purpose: the runner records a typed `RolewardError` and
    deliberately lets anything else propagate untouched, which is what leaves the run claimed with
    its last checkpoint for the recovery path to find.
    """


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
            seconds: How many seconds to add; never negative in these tests.
        """
        self.now = self.now + timedelta(seconds=seconds)


@dataclass(frozen=True, slots=True)
class _StoredRun:
    """The columns one test assertion reads back from a run row.

    Attributes:
        status: Stored lifecycle status text.
        attempt_count: Claims the run has taken.
        lease_holder: Process holding the fence, or `None`.
        lease_expires_at: Stored expiry text, or `None`.
        result_hash: Committed result hash, or `None`.
        error_code: Closed failure code, or `None`.
        trace_ref: Correlation column the transaction probe writes.
    """

    status: str
    attempt_count: int
    lease_holder: str | None
    lease_expires_at: str | None
    result_hash: str | None
    error_code: str | None
    trace_ref: str | None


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
    """Build the owner-scoped authorisation value this module's operations run under.

    Args:
        owner_id: Principal the scope names.

    Returns:
        An owner-scoped `Scope` with no journey, matching the seeded runs.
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
    status: OperationStatus = OperationStatus.NEEDS_INPUT,
    lease_holder: str | None = None,
    lease_expires_at: datetime | None = None,
) -> None:
    """Insert one pinned run row in the state a caller or a crashed process would leave.

    Args:
        engine: This test's engine.
        run_id: Run identifier to create.
        owner_id: Owner the run belongs to; it must already exist.
        started_at: Instant the run was pinned.
        attempt_count: Claims the run has already taken.
        status: Stored lifecycle state.
        lease_holder: Process holding a fence, when the case starts from a live or lapsed claim.
        lease_expires_at: Instant the stored fence lapses, when one is written.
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
                status=status.value,
                attempt_count=attempt_count,
                lease_owner=lease_holder,
                lease_expires_at=(
                    None if lease_expires_at is None else lease_expires_at.isoformat()
                ),
                started_at=started_at.isoformat(),
            )
        )
        connection.commit()


def _stored_run(engine: Engine, run_id: RunId) -> _StoredRun:
    """Read the run columns this module asserts on.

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
                OPERATION_RUNS.c.lease_expires_at,
                OPERATION_RUNS.c.result_hash,
                OPERATION_RUNS.c.error_code,
                OPERATION_RUNS.c.trace_ref,
            ).where(OPERATION_RUNS.c.run_id == run_id)
        ).one()
    return _StoredRun(
        status=str(row.status),
        attempt_count=int(row.attempt_count),
        lease_holder=None if row.lease_owner is None else str(row.lease_owner),
        lease_expires_at=None if row.lease_expires_at is None else str(row.lease_expires_at),
        result_hash=None if row.result_hash is None else str(row.result_hash),
        error_code=None if row.error_code is None else str(row.error_code),
        trace_ref=None if row.trace_ref is None else str(row.trace_ref),
    )


def _checkpoint_stages(engine: Engine, run_id: RunId) -> tuple[str, ...]:
    """Read the stage of every checkpoint one run stored, in sequence order.

    Args:
        engine: This test's engine.
        run_id: Run whose checkpoints are read.

    Returns:
        The stage names, oldest first.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(OPERATION_RUN_CHECKPOINTS.c.stage)
            .where(OPERATION_RUN_CHECKPOINTS.c.run_id == run_id)
            .order_by(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq)
        ).all()
    return tuple(str(row.stage) for row in rows)


def _runner(
    engine: Engine,
    clock: _Clock,
    *,
    lease_seconds: int = 300,
    max_attempts: int = 3,
    budget: OwnerBudget | None = None,
) -> OperationRunner:
    """Build a runner over one engine with an explicit bounded policy.

    Args:
        engine: This test's engine.
        clock: Injected instant source.
        lease_seconds: Fence length the policy uses.
        max_attempts: Attempt cap the policy enforces.
        budget: Optional per-owner budget.

    Returns:
        The runner.
    """
    return OperationRunner(
        repository=SqliteRunRepository(engine),
        policy=OperationPolicy(
            lease_seconds=lease_seconds, max_attempts=max_attempts, budget=budget
        ),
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


def test_a_claim_takes_the_run_and_a_second_live_claim_is_refused(engine: Engine) -> None:
    """One claim is live at a time; the second is a typed conflict and writes nothing."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, lease_seconds=300)
    scope = _scope()

    claim = runner.claim(scope, RUN_ONE, holder="process:first")

    assert claim.attempt == 1
    assert claim.holder == "process:first"
    assert claim.lease_expires_at == START + timedelta(seconds=300)
    assert claim.resumed_from is None
    stored = _stored_run(engine, RUN_ONE)
    assert stored.status == OperationStatus.NEEDS_INPUT.value
    assert stored.attempt_count == 1
    assert stored.lease_holder == "process:first"

    with pytest.raises(LeaseHeldFailure) as refused:
        runner.claim(scope, RUN_ONE, holder="process:second")

    assert isinstance(refused.value, ConflictFailure)
    assert dict(refused.value.details) == {
        "operation": OPERATION,
        "retry_after_seconds": 300,
    }
    assert refused.value.retryable is True
    # The refused claim wrote nothing: the first holder still owns attempt one.
    assert _stored_run(engine, RUN_ONE) == stored


def test_a_renewal_extends_the_fence_and_a_lapsed_renewal_is_refused(engine: Engine) -> None:
    """A heartbeat keeps the claim live; after it lapses the fence cannot be extended."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, lease_seconds=300)
    scope = _scope()
    claim = runner.claim(scope, RUN_ONE, holder="process:first")

    clock.advance(200)
    renewed = runner.renew(claim)

    assert renewed.lease_expires_at == clock.now + timedelta(seconds=300)
    with pytest.raises(LeaseHeldFailure):
        runner.claim(scope, RUN_ONE, holder="process:second")

    # The renewal moved the fence past the original expiry but not past the renewed one.
    clock.advance(301)
    with pytest.raises(LeaseLapsedFailure):
        runner.renew(claim)


def test_an_expired_lease_is_reclaimed_at_the_next_attempt(engine: Engine) -> None:
    """A lapsed fence admits exactly one reclaimer, and the attempt count increments."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, lease_seconds=60)
    scope = _scope()
    first = runner.claim(scope, RUN_ONE, holder="process:first")

    clock.advance(61)
    second = runner.claim(scope, RUN_ONE, holder="process:second")

    assert second.attempt == first.attempt + 1
    assert second.lease_expires_at == clock.now + timedelta(seconds=60)
    stored = _stored_run(engine, RUN_ONE)
    assert stored.attempt_count == 2
    assert stored.lease_holder == "process:second"
    with pytest.raises(LeaseLapsedFailure):
        runner.renew(first)


def test_a_killed_run_resumes_from_its_checkpoint_after_restart(engine: Engine) -> None:
    """A process death leaves a recoverable run, and a new runner finishes from the checkpoint."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, lease_seconds=60)
    scope = _scope()
    calls: list[str] = []

    # Arrange: the step saves the resumable state it would not want to repeat, then dies.
    def crashing(context: RunContext) -> Mapping[str, object]:
        """Record one step, then die like a killed process.

        Args:
            context: Live claim and checkpoint writer.

        Returns:
            Never returns; the death bypasses the runner's failure recording.

        Raises:
            _Killed: Always.
        """
        calls.append("attempt-one")
        context.save_checkpoint("inputs_pinned", {"pinned": 1})
        raise _Killed()

    # Act: the death is not a domain failure, so it propagates without a terminal write.
    with pytest.raises(_Killed):
        runner.run_once(scope, RUN_ONE, crashing, holder="process:first")

    killed = _stored_run(engine, RUN_ONE)
    assert killed.status == OperationStatus.NEEDS_INPUT.value
    assert killed.attempt_count == 1
    assert killed.lease_holder == "process:first"
    assert killed.result_hash is None
    assert _checkpoint_stages(engine, RUN_ONE) == ("inputs_pinned",)
    assert SqliteRunRepository(engine).recoverable_runs(scope, now=clock.now, limit=10) == ()

    # The process is gone: a new repository and runner over the same file are all that is left.
    # A restarted process is a fresh repository and runner over the same file; only the rows carry
    # the history, which is what makes recovery independent of the dead process's memory.
    clock.advance(61)
    restarted = _runner(engine, clock, lease_seconds=60)
    resumed: list[tuple[str, Mapping[str, object]]] = []

    def recovering(context: RunContext) -> Mapping[str, object]:
        """Resume from the stored checkpoint instead of repeating the killed step.

        Args:
            context: Live claim whose `resumed_from` is the killed attempt's checkpoint.

        Returns:
            The validated result document.
        """
        assert context.resumed_from is not None
        resumed.append((context.resumed_from.stage, context.resumed_from.payload))
        calls.append("attempt-two")
        context.save_checkpoint("work_complete", {"resumed": 1})
        return _result("recovered")

    outcomes = restarted.recover(
        scope,
        lambda snapshot: recovering,
        holder="process:second",
    )

    assert calls == ["attempt-one", "attempt-two"]
    assert resumed == [("inputs_pinned", {"pinned": 1})]
    assert len(outcomes) == 1
    assert outcomes[0].attempt == 2
    assert outcomes[0].status is OperationStatus.COMPLETE
    assert outcomes[0].result == _result("recovered")
    assert _checkpoint_stages(engine, RUN_ONE) == (
        "inputs_pinned",
        "work_complete",
        RESULT_STAGE,
    )
    assert _stored_run(engine, RUN_ONE).status == OperationStatus.COMPLETE.value


def test_a_completed_run_replays_without_minting_an_attempt(engine: Engine) -> None:
    """A repeat on a complete run returns the stored result and writes no row."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock)
    scope = _scope()
    calls: list[str] = []

    def work(context: RunContext) -> Mapping[str, object]:
        """Record the one real invocation and return a result.

        Args:
            context: Live claim; unused beyond proving the executor runs once.

        Returns:
            The result document.
        """
        del context
        calls.append("worked")
        return _result("first")

    # Arrange: one real completion, with the row and checkpoint history captured for comparison.
    completed = runner.run_once(scope, RUN_ONE, work, holder="process:first")
    before = _stored_run(engine, RUN_ONE)
    stages = _checkpoint_stages(engine, RUN_ONE)
    assert completed.replayed is False
    assert calls == ["worked"]

    def must_not_run(context: RunContext) -> Mapping[str, object]:
        """Fail if a replay calls the step.

        Args:
            context: Unused live claim.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because a replay must not do work.
        """
        del context
        raise AssertionError("a replay must not call the step")

    # Act: the same request again is a replay, not a second attempt.
    replay = runner.run_once(scope, RUN_ONE, must_not_run, holder="process:second")

    assert replay.replayed is True
    assert replay.attempt is None
    assert replay.result == _result("first")
    assert replay.result_hash == completed.result_hash
    assert calls == ["worked"]
    assert _stored_run(engine, RUN_ONE) == before
    assert _checkpoint_stages(engine, RUN_ONE) == stages


def test_a_duplicate_completion_stores_one_result_and_refuses_a_different_one(
    engine: Engine,
) -> None:
    """Re-completing with the same document replays; a different document is a typed conflict."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    repository = SqliteRunRepository(engine)
    runner = _runner(engine, clock)
    scope = _scope()
    # Arrange: one live claim and one committed result document.
    claim = runner.claim(scope, RUN_ONE, holder="process:first")
    result = _result("authoritative")
    completed = runner.execute(claim, lambda context: result)
    before = _stored_run(engine, RUN_ONE)
    stages = _checkpoint_stages(engine, RUN_ONE)

    # Act: the same document again is a replay; a different one is a typed conflict.
    duplicate = repository.complete(
        claim,
        result=result,
        result_hash=completed.result_hash or "",
        now=clock.now,
    )

    assert duplicate.replayed is True
    assert duplicate.result_hash == completed.result_hash
    assert _stored_run(engine, RUN_ONE) == before
    assert _checkpoint_stages(engine, RUN_ONE) == stages
    assert stages == (RESULT_STAGE,)

    with pytest.raises(ResultConflictFailure) as refused:
        repository.complete(
            claim,
            result=_result("different"),
            result_hash=payload_content_hash(_result("different")),
            now=clock.now,
        )

    assert isinstance(refused.value, ConflictFailure)
    assert dict(refused.value.details) == {"operation": OPERATION}
    with pytest.raises(ValueError):
        repository.complete(claim, result=result, result_hash="0" * 64, now=clock.now)
    assert _stored_run(engine, RUN_ONE) == before
    assert _checkpoint_stages(engine, RUN_ONE) == stages


def test_a_retryable_failure_releases_and_the_cap_ends_the_run_visibly(engine: Engine) -> None:
    """Attempts below the cap stay resumable; the last permitted attempt ends `failed`."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, max_attempts=2)
    scope = _scope()
    calls: list[int] = []

    def unavailable(context: RunContext) -> Mapping[str, object]:
        """Fail retryably, recording each attempt.

        Args:
            context: Live claim of the attempt.

        Returns:
            Never returns.

        Raises:
            ProviderFailure: Always, marked retryable.
        """
        calls.append(context.claim.attempt)
        raise ProviderFailure(ErrorCode.PROVIDER_UNAVAILABLE, PROVIDER_MESSAGE, retryable=True)

    # Act: the first failure is below the cap, so it releases rather than ending the run.
    with pytest.raises(ProviderFailure):
        runner.run_once(scope, RUN_ONE, unavailable, holder="process:first")

    released = _stored_run(engine, RUN_ONE)
    assert released.status == OperationStatus.NEEDS_INPUT.value
    assert released.attempt_count == 1
    assert released.lease_holder is None
    assert released.error_code is None

    # The second failure is the last permitted attempt, so it ends the run visibly.
    with pytest.raises(ProviderFailure):
        runner.run_once(scope, RUN_ONE, unavailable, holder="process:second")

    terminal = _stored_run(engine, RUN_ONE)
    assert terminal.status == OperationStatus.FAILED.value
    assert terminal.attempt_count == 2
    assert terminal.error_code == ErrorCode.PROVIDER_UNAVAILABLE.value
    assert terminal.lease_holder is None
    assert calls == [1, 2]

    with pytest.raises(RunTerminalFailure):
        runner.run_once(scope, RUN_ONE, unavailable, holder="process:third")

    assert calls == [1, 2]
    assert _stored_run(engine, RUN_ONE) == terminal


def test_a_killed_final_attempt_is_recorded_as_exhausted(engine: Engine) -> None:
    """A run killed on its last permitted attempt ends `failed` at the cap, not silently retried."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, lease_seconds=60, max_attempts=1)
    scope = _scope()
    calls: list[str] = []

    def crashing(context: RunContext) -> Mapping[str, object]:
        """Checkpoint, then die on the only permitted attempt.

        Args:
            context: Live claim.

        Returns:
            Never returns.

        Raises:
            _Killed: Always.
        """
        calls.append("killed")
        context.save_checkpoint("attempt_started", {"attempt": 1})
        raise _Killed()

    # Arrange: the only permitted attempt dies after saving its checkpoint.
    with pytest.raises(_Killed):
        runner.run_once(scope, RUN_ONE, crashing, holder="process:first")

    # Act: the next claim sees the cap already spent and must refuse rather than retry.
    clock.advance(61)
    with pytest.raises(AttemptsExhaustedFailure) as refused:
        runner.run_once(scope, RUN_ONE, lambda context: _result("never"), holder="process:second")

    assert dict(refused.value.details) == {"operation": OPERATION, "limit": 1}
    stored = _stored_run(engine, RUN_ONE)
    assert stored.status == OperationStatus.FAILED.value
    assert stored.attempt_count == 1
    assert stored.error_code == ErrorCode.POLICY_REJECTED.value
    assert stored.result_hash is None
    assert calls == ["killed"]


def test_no_write_transaction_spans_the_external_step(
    engine: Engine, migrated_db_path: Path
) -> None:
    """A step's own zero-timeout writer succeeds, proving the claim is not holding the lock."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock)
    scope = _scope()

    # Arrange: the step opens its own zero-timeout writer. If the runner still held `BEGIN
    # IMMEDIATE`, this statement would fail with SQLITE_BUSY instead of updating the row.
    def work(context: RunContext) -> Mapping[str, object]:
        """Write on a separate connection while the runner waits for the step.

        Args:
            context: Live claim; its checkpoint write is a separate short transaction too.

        Returns:
            The result document.
        """
        del context
        probe = sqlite3.connect(str(migrated_db_path), timeout=0, isolation_level=None)
        try:
            probe.execute("PRAGMA foreign_keys=ON")
            probe.execute("BEGIN IMMEDIATE")
            probe.execute(
                "UPDATE operation_runs SET trace_ref = ? WHERE run_id = ?",
                ("probe-wrote", RUN_ONE),
            )
            probe.execute("COMMIT")
        finally:
            probe.close()
        return _result("after-probe")

    completed = runner.run_once(scope, RUN_ONE, work, holder="process:first")

    assert completed.status is OperationStatus.COMPLETE
    stored = _stored_run(engine, RUN_ONE)
    assert stored.trace_ref == "probe-wrote"
    assert stored.status == OperationStatus.COMPLETE.value
    assert stored.result_hash == completed.result_hash


def test_a_checkpoint_cannot_be_written_after_the_fence_lapses(engine: Engine) -> None:
    """A late writer is refused with a typed conflict and stores no checkpoint."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    repository = SqliteRunRepository(engine)
    runner = _runner(engine, clock, lease_seconds=60)
    scope = _scope()
    claim = runner.claim(scope, RUN_ONE, holder="process:first")

    clock.advance(61)
    with pytest.raises(LeaseLapsedFailure):
        repository.save_checkpoint(claim, stage="late_step", payload={"late": True}, now=clock.now)

    assert _checkpoint_stages(engine, RUN_ONE) == ()
    assert _stored_run(engine, RUN_ONE).attempt_count == 1


def test_a_foreign_scope_cannot_claim_or_read_another_owners_run(engine: Engine) -> None:
    """A run of another owner is the identical not-found and is never claimed."""
    _seed_owner(engine)
    _seed_owner(engine, OTHER_OWNER)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock)
    before = _stored_run(engine, RUN_ONE)

    with pytest.raises(NotFoundFailure) as foreign:
        runner.snapshot(_scope(OTHER_OWNER), RUN_ONE)
    with pytest.raises(NotFoundFailure) as missing:
        runner.snapshot(_scope(OTHER_OWNER), MISSING_RUN)

    assert foreign.value.code is missing.value.code
    assert dict(foreign.value.details) == {}
    assert dict(missing.value.details) == {}
    with pytest.raises(NotFoundFailure):
        runner.claim(_scope(OTHER_OWNER), RUN_ONE, holder="process:foreign")
    assert _stored_run(engine, RUN_ONE) == before


def test_the_composition_derives_the_lease_and_attempt_cap(engine: Engine) -> None:
    """The X.05 settings seam feeds the runner policy without a second configuration layer."""
    settings = Settings(  # pyright: ignore[reportCallIssue]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        llm_mode=LlmMode.FIXTURE,
        operation_lease_seconds=120,
        operation_max_attempts=2,
    )

    def new_run_id() -> RunId:
        """Return one valid run identifier for the composition's facade.

        Returns:
            A lowercase UUIDv7-shaped identifier.
        """
        return MISSING_RUN

    composition = EngineComposition(settings=settings, new_run_id=new_run_id)
    budget = OwnerBudget(max_claimed_runs=4, window_seconds=600)
    policy = composition.runner_policy(budget=budget)

    assert policy.lease_seconds == 120
    assert policy.max_attempts == 2
    assert policy.budget == budget
    runner = composition.build_operation_runner(
        repository=SqliteRunRepository(engine),
        clock=_Clock(START),
        budget=budget,
    )
    assert runner.policy == policy
    assert composition.runner_policy().budget is None


def test_a_result_checkpoint_is_typed_and_canonical(engine: Engine) -> None:
    """The runner refuses a stage that is not identifier-shaped before it writes a row."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    repository = SqliteRunRepository(engine)
    runner = _runner(engine, clock)
    claim = runner.claim(_scope(), RUN_ONE, holder="process:first")

    # Arrange: an invalid stage and a float payload must both be refused before any row exists.
    with pytest.raises(ValueError):
        repository.save_checkpoint(claim, stage="Not A Stage", payload={"x": 1}, now=clock.now)
    with pytest.raises(InvalidDocumentFailure):
        repository.save_checkpoint(claim, stage="float_payload", payload={"x": 1.5}, now=clock.now)

    assert _checkpoint_stages(engine, RUN_ONE) == ()


def test_a_step_result_is_hashed_from_the_canonical_document(engine: Engine) -> None:
    """The completion stores exactly the hash of the canonical result bytes."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock)
    scope = _scope()

    result = runner.run_once(
        scope,
        RUN_ONE,
        lambda context: _result("canonical"),
        holder="process:first",
    )

    assert result.result_hash == payload_content_hash(_result("canonical"))
    assert _stored_run(engine, RUN_ONE).result_hash == result.result_hash
    assert _checkpoint_stages(engine, RUN_ONE) == (RESULT_STAGE,)


def test_a_failed_run_keeps_its_checkpoints_and_error_code(engine: Engine) -> None:
    """A non-retryable failure ends terminal without erasing the saved input checkpoint."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock)
    scope = _scope()

    def rejected(context: RunContext) -> Mapping[str, object]:
        """Save a checkpoint, then raise a non-retryable typed failure.

        Args:
            context: Live claim.

        Returns:
            Never returns.

        Raises:
            ProviderFailure: Always, marked non-retryable.
        """
        context.save_checkpoint("inputs_pinned", {"pinned": 1})
        raise ProviderFailure(
            ErrorCode.INVALID_MODEL_OUTPUT, "The synthetic output is invalid.", retryable=False
        )

    # Act: a non-retryable failure is terminal on the first attempt.
    with pytest.raises(ProviderFailure):
        runner.run_once(scope, RUN_ONE, rejected, holder="process:first")

    stored = _stored_run(engine, RUN_ONE)
    assert stored.status == OperationStatus.FAILED.value
    assert stored.error_code == ErrorCode.INVALID_MODEL_OUTPUT.value
    assert stored.result_hash is None
    assert _checkpoint_stages(engine, RUN_ONE) == ("inputs_pinned",)


def test_a_step_can_renew_its_fence_before_it_lapses(engine: Engine) -> None:
    """A heartbeat inside the step keeps the claim live past the original lease."""
    _seed_owner(engine)
    _seed_run(engine, RUN_ONE)
    clock = _Clock(START)
    runner = _runner(engine, clock, lease_seconds=300)
    scope = _scope()
    renewed_to: list[datetime] = []

    def long_work(context: RunContext) -> Mapping[str, object]:
        """Outlive the original lease by renewing halfway through.

        Args:
            context: Live claim, which renews its own fence.

        Returns:
            The result document.
        """
        clock.advance(200)
        renewed = context.renew()
        renewed_to.append(renewed.lease_expires_at)
        # Past the original expiry at START+300, but inside the renewed one at START+500.
        clock.advance(200)
        return _result("renewed")

    completed = runner.run_once(scope, RUN_ONE, long_work, holder="process:first")

    assert renewed_to == [START + timedelta(seconds=500)]
    assert completed.status is OperationStatus.COMPLETE
    stored = _stored_run(engine, RUN_ONE)
    assert stored.status == OperationStatus.COMPLETE.value
    assert stored.lease_holder is None
