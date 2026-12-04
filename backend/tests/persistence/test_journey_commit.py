"""Commit-path tests for journey create and replace: one row set, one version, one receipt (H2).

Each test proves one part of the persistence contract H2 adds to C4's commit path:

* one journey create writes the authoritative `journey` record version 1, the `journeys` projection
  row and the operation-run and idempotency rows in one transaction, and no journal event;
* the projection is derived from the validated record — mode, deadline, minutes and hours-per-week —
  never from a request document;
* a replay returns the stored receipt and rewrites neither row nor run;
* the same key with a different title is `IDEMPOTENCY_CONFLICT` and writes nothing;
* a replace writes record version `N+1` and projection version `N+1` together, keeps version `N`
  readable as history, and a stale version writes nothing;
* a second active journey for one account is refused inside the transaction with the fixed
  `POLICY_REJECTED` message, and two concurrent creates leave exactly one journey;
* the partial unique index refuses a second active row while a journey stored with another status
  is allowed, which is what makes the rule partial rather than one journey per account;
* a capacity that is not one uniform whole number of hours cannot be projected, and a change set
  that names no journey cannot carry a projection.

Databases are real migrated files copied from the session template (`tests/conftest.py`), so every
statement runs with WAL, the busy timeout and foreign keys exactly as in the demo deployment.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.commit import (
    ActiveJourneyConflict,
    ChangeSet,
    CommitReceipt,
    IdempotencyConflictFailure,
    JourneyProjectionWrite,
    OperationRun,
    RecordChange,
    SqliteCommitter,
    request_hash,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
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
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, InvalidDocumentFailure, NotFoundFailure

#: The demo principal every round writes as.
OWNER = "owner-a"

#: Instance identifiers, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_FIRST = "journey:0190f3a0-0000-7000-8000-000000000061"
JOURNEY_SECOND = "journey:0190f3a0-0000-7000-8000-000000000062"
RUN_FIRST = "run:0190f3a0-0000-7000-8000-000000000063"
RUN_REPLAY = "run:0190f3a0-0000-7000-8000-000000000064"
RUN_UPDATE = "run:0190f3a0-0000-7000-8000-000000000065"
RUN_SECOND = "run:0190f3a0-0000-7000-8000-000000000066"
RUN_LOSER = "run:0190f3a0-0000-7000-8000-000000000067"

#: Registered operation names a journey commit uses.
CREATE_OPERATION = "create_journey"
UPDATE_OPERATION = "update_journey"

#: Fixed timestamps: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
STARTS_ON = date(2026, 1, 5)
TARGET_DATE = date(2026, 1, 27)

#: How long one racing writer may take before the test fails instead of hanging forever.
THREAD_TIMEOUT_SECONDS = 60.0

#: One racing thread's outcome: the receipt it committed, or the failure it raised.
type Attempt = CommitReceipt | BaseException


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        An engine whose pool is disposed when the test ends, releasing the file handle on Windows.
    """
    test_engine = create_sqlite_engine(migrated_db_path)
    try:
        yield test_engine
    finally:
        test_engine.dispose()


@pytest.fixture()
def racing_engines(migrated_db_path: Path) -> Iterator[tuple[Engine, Engine]]:
    """Open two independent engines on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        One engine per racing writer, so each thread borrows from its own pool.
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


def _owner_scope(owner_id: str = OWNER) -> Scope:
    """Build one owner-scoped authorisation scope.

    Args:
        owner_id: Authenticated owner.

    Returns:
        The scope with no journey bound, which is the scope a create commits under.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _constraints(
    *, weeks: int = 2, minutes: int = 360, deadline: date | None = None
) -> JourneyConstraints:
    """Build the constraints one synthetic journey records.

    Args:
        weeks: Number of study weeks for a duration-bound journey.
        minutes: Capacity of every week, in exact integer minutes.
        deadline: Deadline for a deadline-bound journey, or `None` for the duration form.

    Returns:
        Validated constraints; a deadline form gets one capacity entry per covered week.
    """
    if deadline is None:
        return JourneyConstraints(
            mode=JourneyMode.INTERVIEW_SPRINT,
            starts_on=STARTS_ON,
            duration_weeks=weeks,
            week_capacity_minutes=(minutes,) * weeks,
        )
    covered_weeks = -(-((deadline - STARTS_ON).days) // 7)
    return JourneyConstraints(
        mode=JourneyMode.INTERVIEW_SPRINT,
        starts_on=STARTS_ON,
        target_date=deadline,
        week_capacity_minutes=(minutes,) * covered_weeks,
    )


def _run(run_id: str, operation: str = CREATE_OPERATION) -> OperationRun:
    """Build one operation-run provenance for one journey commit.

    Args:
        run_id: Run identifier of this attempt.
        operation: Registered operation name.

    Returns:
        Provenance with fixed timestamps and no provider figures.
    """
    return OperationRun(
        run_id=run_id, operation=operation, started_at=COMMIT_TIME, finished_at=COMMIT_TIME
    )


def _change_set(
    *,
    journey_id: str = JOURNEY_FIRST,
    run_id: str = RUN_FIRST,
    operation: str = CREATE_OPERATION,
    constraints: JourneyConstraints | None = None,
    title: str = "Backend interview sprint",
    status: str = "active",
    updated_at: datetime = COMMIT_TIME,
    capacity: tuple[int, ...] | None = None,
) -> ChangeSet:
    """Build one journey change set: one record version plus its projection.

    Args:
        journey_id: Journey to write.
        run_id: Run identifier of this attempt.
        operation: Registered operation name the key is bound to.
        constraints: Recorded constraints; the synthetic interview sprint when omitted.
        title: Projection title.
        status: Projection status.
        updated_at: Projection change time.
        capacity: Overrides the record's weekly capacity when the test needs a value that cannot
            be projected; the authority stays the record, so the payload is built from it.

    Returns:
        A change set with one `Journey` record and no journal event, because journey create and
        update are CRUD rather than Engine Spec section 3.4 workflow steps.
    """
    recorded = constraints if constraints is not None else _constraints()
    if capacity is not None:
        recorded = recorded.model_copy(update={"week_capacity_minutes": capacity})
    return ChangeSet(
        run=_run(run_id, operation),
        records=(
            RecordChange(
                record_id=journey_id,
                payload=Journey(id=journey_id, constraints=recorded, created_at=COMMIT_TIME),
            ),
        ),
        journey_projection=JourneyProjectionWrite(
            status=status, title=title, updated_at=updated_at
        ),
    )


def _commit(
    engine: Engine,
    change_set: ChangeSet,
    expected_versions: Mapping[str, int | None],
    key: str,
) -> CommitReceipt:
    """Commit one change set as the demo owner.

    Args:
        engine: The engine to commit through.
        change_set: Change set to write.
        expected_versions: Expected version per written record.
        key: Idempotency key.

    Returns:
        The receipt of the commit.
    """
    return SqliteCommitter(engine).commit(_owner_scope(), change_set, expected_versions, key)


def _counts(engine: Engine) -> dict[str, int]:
    """Count every table one journey commit writes.

    Args:
        engine: An engine over the database to inspect.

    Returns:
        Table name to row count, read from the tables rather than the store so a refused or
        replayed commit provably left nothing behind.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: int(
                connection.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
            )
            for table in (RECORDS, JOURNEYS, EVENTS, IDEMPOTENCY_KEYS, OPERATION_RUNS)
        }


def _projection(engine: Engine, journey_id: str = JOURNEY_FIRST) -> Mapping[str, object]:
    """Read one `journeys` row as a plain mapping.

    Args:
        engine: An engine over the database to inspect.
        journey_id: Journey to read.

    Returns:
        The stored columns of the row, so a test can assert what the projection really holds.
    """
    with read_transaction(engine) as connection:
        row = (
            connection.execute(
                sa.select(
                    JOURNEYS.c.owner_id,
                    JOURNEYS.c.mode,
                    JOURNEYS.c.status,
                    JOURNEYS.c.title,
                    JOURNEYS.c.target_date,
                    JOURNEYS.c.hours_per_week,
                    JOURNEYS.c.capacity_minutes,
                    JOURNEYS.c.updated_at,
                    JOURNEYS.c.version,
                ).where(JOURNEYS.c.journey_id == journey_id)
            )
            .mappings()
            .one()
        )
    return dict(row)


def _record_versions(engine: Engine, journey_id: str = JOURNEY_FIRST) -> dict[int, object]:
    """Read the stored record versions of one journey and their supersession pointers.

    Args:
        engine: An engine over the database to inspect.
        journey_id: Journey whose versions are read.

    Returns:
        Version to `superseded_by` (the pointer, `None` while current).
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(RECORDS.c.version, RECORDS.c.superseded_by).where(
                RECORDS.c.record_id == journey_id
            )
        ).all()
    return {int(row[0]): row[1] for row in rows}


def _race(attempts: tuple[Callable[[], CommitReceipt], ...]) -> list[Attempt]:
    """Run each attempt in its own thread after one shared barrier and collect the outcomes.

    Args:
        attempts: One callable per racing writer.

    Returns:
        The receipt of each attempt that committed, or the failure it raised, in completion order.

    Notes:
        The barrier is what makes the round a race: both writers are inside `commit` before either
        can write. A thread that outlives :data:`THREAD_TIMEOUT_SECONDS` fails the test rather than
        hanging it.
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


def test_a_create_writes_the_record_projection_and_receipt_in_one_commit(engine: Engine) -> None:
    """One commit writes version 1, its projection row, the run and the key, and no event."""
    _seed_owner(engine)

    receipt = _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")

    assert dict(receipt.record_versions) == {JOURNEY_FIRST: 1}
    assert receipt.event_ids == ()
    assert _counts(engine) == {
        "records": 1,
        "journeys": 1,
        "events": 0,
        "idempotency_keys": 1,
        "operation_runs": 1,
    }
    projection = _projection(engine)
    assert projection == {
        "owner_id": OWNER,
        "mode": "interview_sprint",
        "status": "active",
        "title": "Backend interview sprint",
        "target_date": None,
        "hours_per_week": 6,
        "capacity_minutes": [360, 360],
        "updated_at": COMMIT_TIME.isoformat(),
        "version": 1,
    }
    # The authoritative record is owner-scoped: its journey column stays NULL until a journey-bound
    # operation writes a journey-scoped record, which is what makes the owner's read the proof of
    # ownership the API relies on.
    with read_transaction(engine) as connection:
        row = connection.execute(
            sa.select(
                RECORDS.c.record_type,
                RECORDS.c.schema_version,
                RECORDS.c.owner_id,
                RECORDS.c.journey_id,
                RECORDS.c.superseded_by,
            ).where(RECORDS.c.record_id == JOURNEY_FIRST)
        ).one()
    assert tuple(row) == ("journey", 1, OWNER, None, None)


def test_a_replay_returns_the_stored_receipt_and_rewrites_nothing(engine: Engine) -> None:
    """The same key and request replay the receipt; a fresh title timestamp is not stored."""
    _seed_owner(engine)
    first = _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")
    before = _counts(engine)

    replay = _commit(
        engine,
        _change_set(run_id=RUN_REPLAY, updated_at=COMMIT_TIME + timedelta(hours=1)),
        {JOURNEY_FIRST: None},
        "create-key-0001",
    )

    assert replay == first
    assert _counts(engine) == before
    # The projection still carries the first attempt's change time: a replay writes no row at all,
    # so the value a shell reads cannot move because a client retried.
    assert _projection(engine)["updated_at"] == COMMIT_TIME.isoformat()


def test_the_same_key_with_a_different_title_conflicts_and_writes_nothing(engine: Engine) -> None:
    """A reused key whose projection differs is `IDEMPOTENCY_CONFLICT` with nothing written."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")
    before = _counts(engine)

    with pytest.raises(IdempotencyConflictFailure) as raised:
        _commit(
            engine,
            _change_set(run_id=RUN_REPLAY, title="A different journey"),
            {JOURNEY_FIRST: None},
            "create-key-0001",
        )

    assert raised.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert raised.value.details == {"operation": CREATE_OPERATION}
    assert _counts(engine) == before
    assert _projection(engine)["title"] == "Backend interview sprint"


def test_a_replace_writes_record_and_projection_version_two(engine: Engine) -> None:
    """A replace commits record version 2 and projection version 2, keeping version 1 as history."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")

    receipt = _commit(
        engine,
        _change_set(
            run_id=RUN_UPDATE,
            operation=UPDATE_OPERATION,
            constraints=_constraints(weeks=4, minutes=300),
            title="Four-week sprint",
        ),
        {JOURNEY_FIRST: 1},
        "update-key-0001",
    )

    assert dict(receipt.record_versions) == {JOURNEY_FIRST: 2}
    assert _record_versions(engine) == {1: 2, 2: None}
    projection = _projection(engine)
    assert projection["version"] == 2
    assert projection["title"] == "Four-week sprint"
    assert projection["hours_per_week"] == 5
    assert projection["capacity_minutes"] == [300, 300, 300, 300]
    # Version 1 stays readable as history, which is what preserves the constraints a plan was
    # generated under.
    historical = SqliteRecordStore(engine).read(_owner_scope(), JOURNEY_FIRST, version=1)
    assert historical.version == 1
    assert isinstance(historical.payload, Journey)
    assert historical.payload.constraints.week_capacity_minutes == (360, 360)


def test_a_stale_replace_writes_nothing(engine: Engine) -> None:
    """A replace that asserts version 1 after version 2 exists writes nothing."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")
    _commit(
        engine,
        _change_set(run_id=RUN_UPDATE, operation=UPDATE_OPERATION, title="Two"),
        {JOURNEY_FIRST: 1},
        "update-key-0001",
    )
    before = _counts(engine)

    with pytest.raises(ConflictFailure) as raised:
        _commit(
            engine,
            _change_set(run_id=RUN_SECOND, operation=UPDATE_OPERATION, title="Stale"),
            {JOURNEY_FIRST: 1},
            "update-key-0002",
        )

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert raised.value.details == {"expected_version": 1, "actual_version": 2}
    assert _counts(engine) == before
    assert _projection(engine)["title"] == "Two"


def test_a_second_active_journey_is_refused_inside_the_transaction(engine: Engine) -> None:
    """A second active journey is `POLICY_REJECTED` with the fixed message and writes nothing."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")
    before = _counts(engine)

    with pytest.raises(ActiveJourneyConflict) as raised:
        _commit(
            engine,
            _change_set(journey_id=JOURNEY_SECOND, run_id=RUN_SECOND),
            {JOURNEY_SECOND: None},
            "create-key-0002",
        )

    assert raised.value.code is ErrorCode.POLICY_REJECTED
    assert raised.value.message == "An active journey already exists for this account."
    assert raised.value.details == {}
    assert raised.value.retryable is False
    assert _counts(engine) == before
    assert _record_versions(engine, JOURNEY_SECOND) == {}


def test_a_journey_stored_with_another_status_does_not_block_creation(engine: Engine) -> None:
    """The rule is one *active* journey: a second journey kept as `pending` is storable."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")

    receipt = _commit(
        engine,
        _change_set(journey_id=JOURNEY_SECOND, run_id=RUN_SECOND, status="pending"),
        {JOURNEY_SECOND: None},
        "create-key-0002",
    )

    assert dict(receipt.record_versions) == {JOURNEY_SECOND: 1}
    assert _projection(engine, JOURNEY_SECOND)["status"] == "pending"


def test_the_partial_index_refuses_a_second_active_row(engine: Engine) -> None:
    """SQLite itself refuses two active journeys for one owner, and allows another status."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")

    def row(journey_id: str, status: str) -> sa.Insert:
        """Build one direct `journeys` insert the commit path did not write."""
        return sa.insert(JOURNEYS).values(
            journey_id=journey_id,
            owner_id=OWNER,
            mode="interview_sprint",
            status=status,
            title="Directly inserted journey",
            target_date=None,
            hours_per_week=6,
            capacity_minutes=[360, 360],
            updated_at=COMMIT_TIME.isoformat(),
            version=1,
        )

    with pytest.raises(IntegrityError):
        with write_transaction(engine) as connection:
            connection.execute(row(JOURNEY_SECOND, "active"))

    with write_transaction(engine) as connection:
        connection.execute(row(JOURNEY_SECOND, "archived"))

    assert _projection(engine, JOURNEY_SECOND)["status"] == "archived"


def test_two_concurrent_creates_leave_one_journey(racing_engines: tuple[Engine, Engine]) -> None:
    """Two racing creates: one commits, one gets the typed rejection, and one journey exists."""
    first, second = racing_engines
    _seed_owner(first)
    attempts = (
        lambda: _commit(
            first, _change_set(run_id=RUN_FIRST), {JOURNEY_FIRST: None}, "create-key-0001"
        ),
        lambda: _commit(
            second,
            _change_set(journey_id=JOURNEY_SECOND, run_id=RUN_LOSER),
            {JOURNEY_SECOND: None},
            "create-key-0002",
        ),
    )

    outcomes = _race(attempts)

    receipts = [outcome for outcome in outcomes if isinstance(outcome, CommitReceipt)]
    failures = [outcome for outcome in outcomes if isinstance(outcome, ActiveJourneyConflict)]
    assert len(receipts) == 1
    assert len(failures) == 1
    assert failures[0].code is ErrorCode.POLICY_REJECTED
    assert _counts(first) == {
        "records": 1,
        "journeys": 1,
        "events": 0,
        "idempotency_keys": 1,
        "operation_runs": 1,
    }


def test_a_deadline_journey_projects_its_target_date(engine: Engine) -> None:
    """A deadline-bound record projects the deadline and one capacity per covered week."""
    _seed_owner(engine)

    _commit(
        engine,
        _change_set(journey_id=JOURNEY_FIRST, constraints=_constraints(deadline=TARGET_DATE)),
        {JOURNEY_FIRST: None},
        "create-key-0001",
    )

    projection = _projection(engine)
    assert projection["target_date"] == TARGET_DATE.isoformat()
    assert projection["capacity_minutes"] == [360, 360, 360, 360]


def test_a_capacity_without_a_whole_hour_a_week_is_refused(engine: Engine) -> None:
    """A record whose weeks differ cannot state `hours_per_week`, so nothing is written."""
    _seed_owner(engine)
    before = _counts(engine)

    with pytest.raises(InvalidDocumentFailure) as raised:
        _commit(
            engine,
            _change_set(capacity=(360, 300)),
            {JOURNEY_FIRST: None},
            "create-key-0001",
        )

    assert raised.value.code is ErrorCode.INVALID_DOCUMENT
    assert raised.value.details == {
        "record_id": JOURNEY_FIRST,
        "field": "week_capacity_minutes",
    }
    assert _counts(engine) == before


def test_a_projection_without_a_journey_record_is_a_caller_defect(engine: Engine) -> None:
    """A change set that names no journey cannot carry a projection, and nothing is written."""
    _seed_owner(engine)
    change_set = ChangeSet(
        run=_run(RUN_FIRST),
        journey_projection=JourneyProjectionWrite(
            status="active", title="No record", updated_at=COMMIT_TIME
        ),
    )

    with pytest.raises(ValueError):
        request_hash(_owner_scope(), change_set, {})
    with pytest.raises(ValueError):
        SqliteCommitter(engine).commit(_owner_scope(), change_set, {}, "create-key-0001")
    assert _counts(engine) == {
        "records": 0,
        "journeys": 0,
        "events": 0,
        "idempotency_keys": 0,
        "operation_runs": 0,
    }


def test_another_owner_cannot_read_the_committed_journey(engine: Engine) -> None:
    """The owner-scoped record read treats the journey as not found for anyone else."""
    _seed_owner(engine)
    _commit(engine, _change_set(), {JOURNEY_FIRST: None}, "create-key-0001")

    store = SqliteRecordStore(engine)
    visible = store.read(_owner_scope(), JOURNEY_FIRST)
    with pytest.raises(NotFoundFailure) as raised:
        store.read(_owner_scope("owner-b"), JOURNEY_FIRST)

    assert visible.payload is not None
    assert raised.value.details == {}
