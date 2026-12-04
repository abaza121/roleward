"""Concurrency tests for the commit path: two writers, one expected version, one commit (T29).

The documented rule (plan sections 6.1 and 6.4, ADR-002 "Engine and connection baseline",
ADR-002 "Transaction and commit rules") is that a write commit opens `BEGIN IMMEDIATE`, so two
writers cannot both read the same current version and then both write the next one. These tests
prove it with real file databases and real threads rather than a fake:

* two connections racing one expected version: exactly one commit succeeds, the other receives
  `STALE_VERSION` with both versions allowlisted, and no partial write survives;
* the loser is recoverable: after reloading the version it commits the next one;
* two connections racing one create: exactly one creates version 1, the other is told the record
  exists (`STALE_VERSION` with expected `0`);
* two connections racing one idempotency key and one payload: both receive the identical receipt and
  the change set is written once.

Each round uses engines on the same `tmp_path` database file, a copy of the session template
built by `tests/conftest.py`, so WAL, the busy timeout and file locking behave exactly as in the
demo deployment. No `:memory:` database and no shared `data/` file is used.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    CommitReceipt,
    EventChange,
    OperationRun,
    RecordChange,
    SqliteCommitter,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure
from roleward.engine.runtime.projection import JourneyMilestone

#: The demo principal every round writes as.
OWNER = "owner-a"

#: Instance identifiers, each a D-04 prefix plus a lowercase UUIDv7.
PROFILE_ID = "profile:0190f3a0-0000-7000-8000-000000000051"
PLAN_ID = "plan:0190f3a0-0000-7000-8000-000000000052"
EVENT_FIRST = "event:0190f3a0-0000-7000-8000-000000000053"
EVENT_SECOND = "event:0190f3a0-0000-7000-8000-000000000054"
RUN_CREATE = "run:0190f3a0-0000-7000-8000-000000000055"
RUN_FIRST = "run:0190f3a0-0000-7000-8000-000000000056"
RUN_SECOND = "run:0190f3a0-0000-7000-8000-000000000057"
RUN_RETRY = "run:0190f3a0-0000-7000-8000-000000000058"

#: The registered operation name every round commits under.
OPERATION = "verify_commit_probe"

#: Fixed timestamps: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
STARTED_TIME = datetime(2026, 12, 4, 9, 29, 58, tzinfo=UTC)

#: How long one racing thread may take before the test fails instead of hanging forever.
THREAD_TIMEOUT_SECONDS = 60.0

#: One racing thread's outcome: the receipt it committed, or the failure it raised.
type Attempt = CommitReceipt | BaseException


@pytest.fixture()
def engines(migrated_db_path: Path) -> Iterator[tuple[Engine, Engine]]:
    """Open two independent engines on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        Two engines over the same file, one per racing writer, so each thread borrows its own
        connection from its own pool. Both are disposed afterwards.
    """
    first = create_sqlite_engine(migrated_db_path)
    second = create_sqlite_engine(migrated_db_path)
    try:
        yield first, second
    finally:
        first.dispose()
        second.dispose()


def _seed_owner(engine: Engine, owner_id: str = OWNER) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: The engine to write through.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _owner_scope() -> Scope:
    """Build one owner-scoped authorisation scope.

    Returns:
        The scope with no journey bound.
    """
    return Scope(owner_id=OWNER, journey_id=None)


def _run(run_id: str) -> OperationRun:
    """Build one operation-run provenance for a racing attempt.

    Args:
        run_id: Run identifier of this attempt.

    Returns:
        Provenance with fixed timestamps so a request hash is reproducible.
    """
    return OperationRun(
        run_id=run_id,
        operation=OPERATION,
        started_at=STARTED_TIME,
        finished_at=COMMIT_TIME,
        duration_ms=2000,
    )


def _change_set(run_id: str, event_id: str, *, profile_version: int) -> ChangeSet:
    """Build one change set: a profile version plus a plan-approval event.

    Args:
        run_id: Run identifier of this attempt.
        event_id: Identifier of the event to append, unique per attempt.
        profile_version: Record version the profile payload records.

    Returns:
        A change set with one record change and one event change.
    """
    return ChangeSet(
        run=_run(run_id),
        records=(
            RecordChange(
                record_id=PROFILE_ID,
                payload=CandidateProfileVersion(
                    id=PROFILE_ID, version=profile_version, reviewed_at=COMMIT_TIME
                ),
            ),
        ),
        events=(
            EventChange(
                event_id=event_id,
                event_type=JourneyMilestone.PLAN_APPROVED,
                aggregate_type="plan",
                aggregate_id=PLAN_ID,
                payload={"plan_id": PLAN_ID},
                aggregate_version=profile_version,
            ),
        ),
    )


def _counts(engine: Engine) -> Mapping[str, int]:
    """Count every row of the four tables one commit touches.

    Args:
        engine: An engine over the database to inspect.

    Returns:
        Table name to row count. Reading the tables rather than the store is what proves a losing or
        replayed commit left nothing behind.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: connection.execute(
                sa.select(sa.func.count()).select_from(table)
            ).scalar_one()
            for table in (RECORDS, EVENTS, IDEMPOTENCY_KEYS, OPERATION_RUNS)
        }


def _event_ids(engine: Engine) -> list[str]:
    """Read the journal's event identifiers in sequence order.

    Args:
        engine: An engine over the database to inspect.

    Returns:
        The identifiers, so a round can prove only the winner appended one.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(sa.select(EVENTS.c.event_id).order_by(EVENTS.c.event_seq)).all()
    return [row[0] for row in rows]


def _keys(engine: Engine) -> list[str]:
    """Read the stored idempotency keys in a stable order.

    Args:
        engine: An engine over the database to inspect.

    Returns:
        The keys, so a round can prove the loser stored no receipt.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(IDEMPOTENCY_KEYS.c.key).order_by(IDEMPOTENCY_KEYS.c.key)
        )
    return [row[0] for row in rows]


def _race(attempts: tuple[Callable[[], CommitReceipt], ...]) -> list[Attempt]:
    """Run each attempt in its own thread after one shared barrier, and collect the outcomes.

    Args:
        attempts: One callable per racing writer; each returns the receipt it committed.

    Returns:
        Every outcome in completion order: the receipt of an attempt that committed, or the failure
        it raised. A thread that outlives :data:`THREAD_TIMEOUT_SECONDS` fails the test rather than
        hanging it.

    Notes:
        The barrier is what makes the race a race: both threads are inside `commit` before either
        can write. Outcomes are collected under a lock because list appends from two threads are
        not a documented atomic operation, even where CPython makes them behave.
    """
    barrier = threading.Barrier(len(attempts))
    outcomes: list[Attempt] = []
    lock = threading.Lock()

    def run(attempt: Callable[[], CommitReceipt]) -> None:
        """Wait for the other writer, run one attempt, and record its outcome."""
        barrier.wait()
        try:
            outcome: Attempt = attempt()
        except BaseException as error:  # noqa: BLE001 - the failure *is* the outcome under test
            outcome = error
        with lock:
            outcomes.append(outcome)

    threads = [threading.Thread(target=run, args=(attempt,)) for attempt in attempts]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(THREAD_TIMEOUT_SECONDS)
    assert not any(thread.is_alive() for thread in threads), "a racing writer did not finish"
    return outcomes


def _split(outcomes: list[Attempt]) -> tuple[list[CommitReceipt], list[BaseException]]:
    """Split raced outcomes into the receipts and the failures.

    Args:
        outcomes: What `_race` collected.

    Returns:
        The committed receipts and the raised failures, each in completion order.
    """
    receipts = [outcome for outcome in outcomes if isinstance(outcome, CommitReceipt)]
    failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
    return receipts, failures


def _commit_at_version_one(engine: Engine, committer: SqliteCommitter) -> None:
    """Create the record at version 1 so a raced update has a version to expect.

    Args:
        engine: The engine to seed through.
        committer: The commit path that writes version 1.
    """
    _seed_owner(engine)
    committer.commit(
        _owner_scope(),
        _change_set(RUN_CREATE, EVENT_FIRST, profile_version=1),
        {PROFILE_ID: None},
        "create-key",
    )


@pytest.mark.parametrize("round_index", range(3))
def test_two_connections_racing_one_expected_version_commit_once(
    engines: tuple[Engine, Engine], round_index: int
) -> None:
    """Exactly one of two writers expecting version 1 commits version 2."""
    first, second = engines
    committer = SqliteCommitter(first)
    _commit_at_version_one(first, committer)
    before = _counts(first)
    keys = (f"race-a-{round_index}", f"race-b-{round_index}")

    outcomes = _race(
        (
            lambda: SqliteCommitter(first).commit(
                _owner_scope(),
                _change_set(RUN_FIRST, EVENT_SECOND, profile_version=2),
                {PROFILE_ID: 1},
                keys[0],
            ),
            lambda: SqliteCommitter(second).commit(
                _owner_scope(),
                _change_set(RUN_SECOND, EVENT_SECOND, profile_version=2),
                {PROFILE_ID: 1},
                keys[1],
            ),
        )
    )
    receipts, failures = _split(outcomes)

    assert len(receipts) == 1
    assert len(failures) == 1
    loser = failures[0]
    assert isinstance(loser, ConflictFailure)
    assert loser.code is ErrorCode.STALE_VERSION
    assert dict(loser.details) == {"expected_version": 1, "actual_version": 2}
    assert loser.retryable is True
    assert dict(receipts[0].record_versions) == {PROFILE_ID: 2}
    # One record version, one new event, one receipt and one run beyond the seeded ones.
    assert _counts(first) == {
        "records": before["records"] + 1,
        "events": before["events"] + 1,
        "idempotency_keys": before["idempotency_keys"] + 1,
        "operation_runs": before["operation_runs"] + 1,
    }
    assert _event_ids(first) == [EVENT_FIRST, EVENT_SECOND]
    stored_keys = _keys(first)
    # Only the winner stored a receipt; the loser wrote neither a key nor a run row.
    assert len(stored_keys) == 2
    assert "create-key" in stored_keys
    assert len([key for key in keys if key in stored_keys]) == 1
    stored = SqliteRecordStore(first).read(_owner_scope(), PROFILE_ID)
    assert stored.version == 2
    assert stored.payload == CandidateProfileVersion(
        id=PROFILE_ID, version=2, reviewed_at=COMMIT_TIME
    )


def test_the_losing_writer_can_retry_after_reloading_the_version(
    engines: tuple[Engine, Engine],
) -> None:
    """The stale writer's identical change succeeds once it expects the committed version."""
    first, second = engines
    _commit_at_version_one(first, SqliteCommitter(first))
    outcomes = _race(
        (
            lambda: SqliteCommitter(first).commit(
                _owner_scope(),
                _change_set(RUN_FIRST, EVENT_SECOND, profile_version=2),
                {PROFILE_ID: 1},
                "race-a",
            ),
            lambda: SqliteCommitter(second).commit(
                _owner_scope(),
                _change_set(RUN_SECOND, EVENT_SECOND, profile_version=2),
                {PROFILE_ID: 1},
                "race-b",
            ),
        )
    )
    receipts, failures = _split(outcomes)
    assert len(receipts) == 1
    assert len(failures) == 1

    retried = SqliteCommitter(second).commit(
        _owner_scope(),
        _change_set(RUN_RETRY, "event:0190f3a0-0000-7000-8000-000000000059", profile_version=3),
        {PROFILE_ID: 2},
        "retry-key",
    )

    assert dict(retried.record_versions) == {PROFILE_ID: 3}
    assert SqliteRecordStore(first).read(_owner_scope(), PROFILE_ID).version == 3


@pytest.mark.parametrize("round_index", range(3))
def test_two_connections_racing_one_create_write_one_version(
    engines: tuple[Engine, Engine], round_index: int
) -> None:
    """Exactly one of two creating writers writes version 1; the other is told it exists."""
    first, second = engines
    _seed_owner(first)
    before = _counts(first)

    outcomes = _race(
        (
            lambda: SqliteCommitter(first).commit(
                _owner_scope(),
                _change_set(RUN_FIRST, EVENT_FIRST, profile_version=1),
                {PROFILE_ID: None},
                f"create-a-{round_index}",
            ),
            lambda: SqliteCommitter(second).commit(
                _owner_scope(),
                _change_set(RUN_SECOND, EVENT_SECOND, profile_version=1),
                {PROFILE_ID: None},
                f"create-b-{round_index}",
            ),
        )
    )
    receipts, failures = _split(outcomes)

    assert len(receipts) == 1
    assert len(failures) == 1
    assert isinstance(failures[0], ConflictFailure)
    assert dict(failures[0].details) == {"expected_version": 0, "actual_version": 1}
    assert _counts(first) == {
        "records": before["records"] + 1,
        "events": before["events"] + 1,
        "idempotency_keys": before["idempotency_keys"] + 1,
        "operation_runs": before["operation_runs"] + 1,
    }


def test_two_connections_racing_one_idempotency_key_replay_one_receipt(
    engines: tuple[Engine, Engine],
) -> None:
    """Both writers of one key and payload receive the identical receipt, written once."""
    first, second = engines
    _seed_owner(first)
    before = _counts(first)

    outcomes = _race(
        (
            lambda: SqliteCommitter(first).commit(
                _owner_scope(),
                _change_set(RUN_FIRST, EVENT_FIRST, profile_version=1),
                {PROFILE_ID: None},
                "shared-key",
            ),
            # The same request under a freshly minted run identifier: the run id is deliberately
            # outside the request hash, so this attempt must replay rather than conflict.
            lambda: SqliteCommitter(second).commit(
                _owner_scope(),
                _change_set(RUN_SECOND, EVENT_FIRST, profile_version=1),
                {PROFILE_ID: None},
                "shared-key",
            ),
        )
    )

    receipts, failures = _split(outcomes)
    assert failures == []
    assert len(receipts) == 2
    assert receipts[0] == receipts[1]
    assert _counts(first) == {
        "records": before["records"] + 1,
        "events": before["events"] + 1,
        "idempotency_keys": before["idempotency_keys"] + 1,
        "operation_runs": before["operation_runs"] + 1,
    }
