"""Idempotency tests for the commit path: one receipt, one event, one version (T01).

Each test proves one part of C4's contract (plan section 6.4, ADR-002 "Transaction and commit
rules", ADR-004 "Versioning, idempotency and isolation"):

* the same key and the same payload return the identical receipt, with one event and one record
  version and nothing written on the replay;
* the same key with a different payload raises `IDEMPOTENCY_CONFLICT` and writes nothing at all;
* a stale expected version raises `STALE_VERSION` with both versions allowlisted and writes nothing;
* a create request for an existing record is the same stale conflict, not an overwrite;
* a replay never returns another owner's receipt, and a scope that is not the owner's is not found;
* the request hash covers the scope and the read set, and is independent of mapping order because it
  uses C2's one canonical encoder;
* an event identifier the journal already holds rolls the whole change set back;
* the commit path and `SqliteRecordStore.put` assign the same next version;
* a failed commit leaves authoritative state untouched and can be recorded as a failed run;
* a receipt or response hash changed outside the commit path is refused on the next replay;
* the transaction guard refuses a fake gateway call made inside a real write transaction, and allows
  the same call outside one;
* `roleward.dev verify` passes twice against one migrated database without writing anything, and
  fails with a non-zero exit when a committed payload was changed outside the store.

Databases are real migrated files copied from the session template (`tests/conftest.py`), never a
shared or in-memory database, so every statement runs with WAL, the busy timeout and foreign keys
exactly as in the demo deployment.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    CommitReceipt,
    EventChange,
    IdempotencyConflictFailure,
    OperationRun,
    RecordChange,
    SqliteCommitter,
    request_hash,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.guard import (
    GATEWAY_INSIDE_TRANSACTION_MESSAGE,
    GatewayInsideTransactionError,
    no_open_transaction,
)
from roleward.adapters.persistence.sqlite.journal import DuplicateEventFailure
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
from roleward.dev import cli as dev_cli
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.journey import JourneyMode
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime.errors import ConflictFailure as ConflictFailureFamily
from roleward.engine.runtime.projection import JourneyMilestone

#: Two demo principals; neither may replay the other's receipt.
OWNER_A = "owner-a"
OWNER_B = "owner-b"

#: Instance identifiers, each a D-04 prefix plus a lowercase UUIDv7.
PROFILE_ID = "profile:0190f3a0-0000-7000-8000-000000000041"
PLAN_ID = "plan:0190f3a0-0000-7000-8000-000000000042"
JOURNEY_A = "journey:0190f3a0-0000-7000-8000-000000000043"
JOURNEY_B = "journey:0190f3a0-0000-7000-8000-000000000044"
EVENT_APPROVED = "event:0190f3a0-0000-7000-8000-000000000045"
EVENT_OTHER = "event:0190f3a0-0000-7000-8000-000000000046"
RUN_FIRST = "run:0190f3a0-0000-7000-8000-000000000047"
RUN_REPLAY = "run:0190f3a0-0000-7000-8000-000000000048"
RUN_STALE = "run:0190f3a0-0000-7000-8000-000000000049"
RUN_FOREIGN = "run:0190f3a0-0000-7000-8000-00000000004a"
RUN_FAILED = "run:0190f3a0-0000-7000-8000-00000000004b"
PROFILE_B = "profile:0190f3a0-0000-7000-8000-00000000004c"
EVENT_SECOND = "event:0190f3a0-0000-7000-8000-00000000004d"
RUN_SECOND = "run:0190f3a0-0000-7000-8000-00000000004e"

#: The registered operation name the test change sets commit under.
OPERATION = "verify_commit_probe"

#: Fixed timestamps: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
STARTED_TIME = datetime(2026, 12, 4, 9, 29, 58, tzinfo=UTC)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def committer(engine: Engine) -> SqliteCommitter:
    """Build the commit path under test on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A committer with no state of its own.
    """
    return SqliteCommitter(engine)


@pytest.fixture()
def store(engine: Engine) -> SqliteRecordStore:
    """Build the record store on this test's engine, for reads and cross-checks.

    Args:
        engine: This test's engine.

    Returns:
        A store with no state of its own.
    """
    return SqliteRecordStore(engine)


def _seed_owner(engine: Engine, owner_id: str = OWNER_A) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode=JourneyMode.INTERVIEW_SPRINT.value,
                status="active",
                title="Verification journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _owner_scope(owner_id: str = OWNER_A) -> Scope:
    """Build one owner-scoped authorisation scope.

    Args:
        owner_id: Authenticated owner.

    Returns:
        The scope with no journey bound.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _profile_payload(
    version: int, *, record_id: str = PROFILE_ID, reviewed_at: datetime = COMMIT_TIME
) -> CandidateProfileVersion:
    """Build one reviewed-profile payload at a given record version.

    Args:
        version: Record version the payload records, kept equal to the committed version.
        record_id: Profile identifier the payload names.
        reviewed_at: Review timestamp; a second value makes an otherwise identical payload differ.

    Returns:
        A reviewed baseline with no claims, which the contract permits.
    """
    return CandidateProfileVersion(id=record_id, version=version, reviewed_at=reviewed_at)


def _approval_event(event_id: str, *, payload: Mapping[str, object] | None = None) -> EventChange:
    """Build one plan-approval event for the change set.

    Args:
        event_id: Identifier of the event to append.
        payload: Event payload, or `None` for the canonical `{"plan_id": ...}` shape.

    Returns:
        The event change the commit path journals.
    """
    return EventChange(
        event_id=event_id,
        event_type=JourneyMilestone.PLAN_APPROVED,
        aggregate_type="plan",
        aggregate_id=PLAN_ID,
        payload={"plan_id": PLAN_ID} if payload is None else payload,
        aggregate_version=1,
    )


def _run(
    run_id: str = RUN_FIRST,
    *,
    operation: str = OPERATION,
    usage: Mapping[str, object] | None = None,
) -> OperationRun:
    """Build one operation-run provenance for a change set.

    Args:
        run_id: Run identifier of this attempt.
        operation: Registered operation name.
        usage: Provider usage figures, or `None` when the provider reported nothing (T30).

    Returns:
        Provenance with fixed timestamps so a hash is reproducible.
    """
    return OperationRun(
        run_id=run_id,
        operation=operation,
        started_at=STARTED_TIME,
        finished_at=COMMIT_TIME,
        duration_ms=2000,
        prompt_version="prompt-v1",
        model="scripted-gateway-v1",
        policy_version="policy-v1",
        usage=usage,
        trace_ref="trace-verify-1",
    )


def _change_set(
    *,
    run_id: str = RUN_FIRST,
    record_id: str = PROFILE_ID,
    profile_version: int = 1,
    reviewed_at: datetime = COMMIT_TIME,
    event_id: str = EVENT_APPROVED,
    event_payload: Mapping[str, object] | None = None,
    operation: str = OPERATION,
) -> ChangeSet:
    """Build one commit-ready change set: a profile version plus a plan-approval event.

    Args:
        run_id: Run identifier of this attempt; the run table's primary key makes it per attempt.
        record_id: Profile identifier the record change writes.
        profile_version: Record version the profile payload records.
        reviewed_at: Review timestamp, used to make the payload differ between tests.
        event_id: Identifier of the event to append; the journal's unique key makes it per commit.
        event_payload: Event payload, or `None` for the canonical `{"plan_id": ...}` shape.
        operation: Registered operation name.

    Returns:
        A change set with one record change and one event change.
    """
    return ChangeSet(
        run=_run(run_id, operation=operation),
        records=(
            RecordChange(
                record_id=record_id,
                payload=_profile_payload(
                    profile_version, record_id=record_id, reviewed_at=reviewed_at
                ),
            ),
        ),
        events=(_approval_event(event_id, payload=event_payload),),
    )


def _counts(engine: Engine) -> dict[str, int]:
    """Count every row of the four tables one commit touches.

    Args:
        engine: This test's engine.

    Returns:
        Table name to row count. Counting the tables rather than reading through the store is what
        proves a rejected or replayed commit left nothing behind.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: connection.execute(
                sa.select(sa.func.count()).select_from(table)
            ).scalar_one()
            for table in (RECORDS, EVENTS, IDEMPOTENCY_KEYS, OPERATION_RUNS)
        }


def _receipts(engine: Engine) -> list[tuple[str, str, str | None]]:
    """Read every idempotency row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        `(owner_id, operation, key)` triples, so a test can prove which keys were stored.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(
                IDEMPOTENCY_KEYS.c.owner_id,
                IDEMPOTENCY_KEYS.c.operation,
                IDEMPOTENCY_KEYS.c.key,
            ).order_by(IDEMPOTENCY_KEYS.c.owner_id, IDEMPOTENCY_KEYS.c.operation)
        ).all()
    return [(row[0], row[1], row[2]) for row in rows]


def _runs(engine: Engine) -> list[tuple[str, str, str, str | None]]:
    """Read every operation run in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        `(run_id, operation, status, error_code)` tuples, so a test can prove which runs exist.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(
                OPERATION_RUNS.c.run_id,
                OPERATION_RUNS.c.operation,
                OPERATION_RUNS.c.status,
                OPERATION_RUNS.c.error_code,
            ).order_by(OPERATION_RUNS.c.run_id)
        ).all()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


def _event_ids(engine: Engine) -> list[str]:
    """Read the journal's event identifiers in sequence order.

    Args:
        engine: This test's engine.

    Returns:
        The identifiers, so a test can prove a rejected commit appended nothing.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(sa.select(EVENTS.c.event_id).order_by(EVENTS.c.event_seq)).all()
    return [row[0] for row in rows]


def test_same_key_and_payload_returns_the_identical_receipt(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A repeated request returns the stored receipt and writes no second row."""
    _seed_owner(engine)
    first = committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    before = _counts(engine)

    second = committer.commit(
        _owner_scope(), _change_set(run_id=RUN_REPLAY), {PROFILE_ID: None}, "request-key-1"
    )

    assert second == first
    assert isinstance(second, CommitReceipt)
    assert second.run_id == RUN_FIRST
    assert dict(second.record_versions) == {PROFILE_ID: 1}
    assert second.event_ids == (EVENT_APPROVED,)
    assert _counts(engine) == before
    assert _event_ids(engine) == [EVENT_APPROVED]
    assert _runs(engine) == [(RUN_FIRST, OPERATION, OperationStatus.COMPLETE.value, None)]


def test_a_replay_appends_no_second_event_or_version(
    engine: Engine, committer: SqliteCommitter, store: SqliteRecordStore
) -> None:
    """Three replays leave one committed version and one journaled event."""
    _seed_owner(engine)
    for attempt in range(3):
        committer.commit(
            _owner_scope(),
            _change_set(run_id=_run_id(attempt)),
            {PROFILE_ID: None},
            "request-key-1",
        )

    assert [row.version for row in store.list(_owner_scope(), RecordType.PROFILE)] == [1]
    assert _event_ids(engine) == [EVENT_APPROVED]
    assert _counts(engine) == {
        "records": 1,
        "events": 1,
        "idempotency_keys": 1,
        "operation_runs": 1,
    }


def test_reusing_a_key_for_a_different_payload_conflicts(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A key reused for another payload raises `IDEMPOTENCY_CONFLICT` and writes nothing."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    before = _counts(engine)

    with pytest.raises(IdempotencyConflictFailure) as conflict:
        committer.commit(
            _owner_scope(),
            _change_set(run_id=RUN_REPLAY, reviewed_at=datetime(2026, 12, 5, tzinfo=UTC)),
            {PROFILE_ID: None},
            "request-key-1",
        )

    assert conflict.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert dict(conflict.value.details) == {"operation": OPERATION}
    assert conflict.value.retryable is False
    assert isinstance(conflict.value, ConflictFailureFamily)
    assert _counts(engine) == before


def test_a_stale_expected_version_writes_nothing(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A commit whose expected version is behind the stored one raises `STALE_VERSION`."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    committer.commit(
        _owner_scope(),
        _change_set(run_id=RUN_SECOND, profile_version=2, event_id=EVENT_SECOND),
        {PROFILE_ID: 1},
        "request-key-2",
    )
    before = _counts(engine)

    with pytest.raises(ConflictFailure) as stale:
        committer.commit(
            _owner_scope(),
            _change_set(run_id=RUN_STALE, profile_version=2),
            {PROFILE_ID: 1},
            "request-key-3",
        )

    assert stale.value.code is ErrorCode.STALE_VERSION
    assert dict(stale.value.details) == {"expected_version": 1, "actual_version": 2}
    assert stale.value.retryable is True
    assert _counts(engine) == before
    assert _event_ids(engine) == [EVENT_APPROVED, EVENT_SECOND]


def test_creating_a_record_that_already_exists_is_stale(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A create request for an existing record reports `STALE_VERSION`, not an overwrite."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    before = _counts(engine)

    with pytest.raises(ConflictFailure) as stale:
        committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-2")

    assert dict(stale.value.details) == {"expected_version": 0, "actual_version": 1}
    assert _counts(engine) == before


def test_a_replay_never_returns_another_owners_receipt(
    engine: Engine, committer: SqliteCommitter, store: SqliteRecordStore
) -> None:
    """The same key and payload in another scope commits there instead of replaying."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    owned = committer.commit(_owner_scope(OWNER_A), _change_set(), {PROFILE_ID: None}, "shared-key")

    other = committer.commit(
        _owner_scope(OWNER_B),
        _change_set(run_id=RUN_FOREIGN, record_id=PROFILE_B, event_id=EVENT_OTHER),
        {PROFILE_B: None},
        "shared-key",
    )

    assert other.run_id == RUN_FOREIGN
    assert other != owned
    assert _receipts(engine) == [
        (OWNER_A, OPERATION, "shared-key"),
        (OWNER_B, OPERATION, "shared-key"),
    ]
    assert store.read(_owner_scope(OWNER_B), PROFILE_B).owner_id == OWNER_B


def test_a_scope_that_is_not_the_owners_journey_is_not_found(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A journey the owner does not hold is the same not-found a foreign read raises."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    before = _counts(engine)
    foreign_scope = Scope(owner_id=OWNER_A, journey_id=JOURNEY_B)

    with pytest.raises(NotFoundFailure):
        committer.commit(foreign_scope, _change_set(), {PROFILE_ID: None}, "request-key-1")

    assert _counts(engine) == before


def test_the_request_hash_is_independent_of_mapping_order() -> None:
    """Equal requests written in another key order hash equal, because one encoder is reused."""
    ascending = _change_set(event_payload={"a": 1, "b": 2})
    descending = _change_set(event_payload={"b": 2, "a": 1})

    assert request_hash(_owner_scope(), ascending, {PROFILE_ID: None}) == request_hash(
        _owner_scope(), descending, {PROFILE_ID: None}
    )


def test_the_read_set_is_part_of_the_request(engine: Engine, committer: SqliteCommitter) -> None:
    """The same key with a different expected version of a read-only record conflicts."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")

    with pytest.raises(IdempotencyConflictFailure):
        committer.commit(
            _owner_scope(),
            _change_set(run_id=RUN_REPLAY),
            {PROFILE_ID: None, PLAN_ID: 2},
            "request-key-1",
        )


def test_an_event_that_duplicates_the_journal_writes_nothing(
    engine: Engine, committer: SqliteCommitter, store: SqliteRecordStore
) -> None:
    """A duplicate event identifier rolls the record write back with it."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    before = _counts(engine)

    with pytest.raises(DuplicateEventFailure):
        committer.commit(
            _owner_scope(),
            _change_set(run_id=RUN_REPLAY, profile_version=2),
            {PROFILE_ID: 1},
            "request-key-2",
        )

    assert _counts(engine) == before
    assert store.read(_owner_scope(), PROFILE_ID).version == 1
    assert _event_ids(engine) == [EVENT_APPROVED]


def test_the_commit_and_the_store_share_one_version_scheme(
    engine: Engine, committer: SqliteCommitter, store: SqliteRecordStore
) -> None:
    """A commit after a store write gets the next version, and the store after a commit too."""
    _seed_owner(engine)
    store.put(
        _owner_scope(),
        PROFILE_ID,
        _profile_payload(1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    receipt = committer.commit(
        _owner_scope(), _change_set(profile_version=2), {PROFILE_ID: 1}, "request-key-1"
    )
    stored = store.put(
        _owner_scope(), PROFILE_ID, _profile_payload(3), created_at=COMMIT_TIME, expected_version=2
    )

    assert dict(receipt.record_versions) == {PROFILE_ID: 2}
    assert stored == 3
    assert store.read(_owner_scope(), PROFILE_ID, 2).payload == _profile_payload(2)


def test_a_failed_run_is_recorded_after_the_rollback(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """The recovery row a failed commit leaves is a failed run, with no idempotency row."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    before = _counts(engine)
    failed = _run(RUN_FAILED)

    with pytest.raises(ConflictFailure):
        committer.commit(
            _owner_scope(),
            _change_set(run_id=RUN_STALE, profile_version=3),
            {PROFILE_ID: 2},
            "key-2",
        )

    committer.record_failed_run(
        _owner_scope(), failed, {PROFILE_ID: 2}, "key-2", error_code=ErrorCode.STALE_VERSION
    )

    assert _counts(engine) == {
        **before,
        "operation_runs": before["operation_runs"] + 1,
    }
    assert _runs(engine) == [
        (RUN_FIRST, OPERATION, OperationStatus.COMPLETE.value, None),
        (RUN_FAILED, OPERATION, OperationStatus.FAILED.value, ErrorCode.STALE_VERSION.value),
    ]
    assert _receipts(engine) == [(OWNER_A, OPERATION, "request-key-1")]


def test_a_tampered_run_row_is_refused_on_replay(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A committed version rewritten in the stored run row no longer matches its response hash."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    _tamper_input_versions(engine)

    with pytest.raises(InvalidDocumentFailure) as tampered:
        committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")

    assert tampered.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(tampered.value.details) == {"field": "response_hash"}


def test_a_tampered_response_hash_is_refused_on_replay(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """A response hash changed outside the commit path fails the replay instead of returning it."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")
    with write_transaction(engine) as connection:
        connection.execute(sa.update(IDEMPOTENCY_KEYS).values(response_hash="0" * 64))

    with pytest.raises(InvalidDocumentFailure) as tampered:
        committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")

    assert dict(tampered.value.details) == {"field": "response_hash"}


def test_the_guard_refuses_a_gateway_call_inside_a_write_transaction(engine: Engine) -> None:
    """A fake gateway call made inside `write_transaction` raises and never runs."""
    gateway = _RecordingGateway()

    with pytest.raises(GatewayInsideTransactionError) as refused:
        with write_transaction(engine) as connection:
            with no_open_transaction(connection):
                gateway.generate("plan prompt")

    assert gateway.calls == []
    assert str(refused.value) == GATEWAY_INSIDE_TRANSACTION_MESSAGE


def test_the_guard_allows_a_gateway_call_outside_any_transaction(engine: Engine) -> None:
    """The same fake gateway call outside a transaction is permitted and records its prompt."""
    gateway = _RecordingGateway()

    with read_transaction(engine) as connection:
        with no_open_transaction(connection):
            gateway.generate("plan prompt")

    assert gateway.calls == ["plan prompt"]


def test_the_commit_path_journals_the_run_that_produced_each_event(
    engine: Engine, committer: SqliteCommitter
) -> None:
    """Every appended event carries the run identifier of the commit that wrote it."""
    _seed_owner(engine)
    committer.commit(_owner_scope(), _change_set(), {PROFILE_ID: None}, "request-key-1")

    with read_transaction(engine) as connection:
        stored = connection.execute(
            sa.select(EVENTS.c.operation_run_id, EVENTS.c.owner_id, EVENTS.c.journey_id)
        ).one()

    assert tuple(stored) == (RUN_FIRST, OWNER_A, None)


def test_a_journey_scoped_commit_writes_the_scope_columns(
    engine: Engine, committer: SqliteCommitter, store: SqliteRecordStore
) -> None:
    """A journey-bound commit stamps both scope columns from the scope, not from the payload."""
    _seed_owner(engine)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    scope = Scope(owner_id=OWNER_A, journey_id=JOURNEY_A)

    receipt = committer.commit(scope, _change_set(), {PROFILE_ID: None}, "request-key-1")

    assert dict(receipt.record_versions) == {PROFILE_ID: 1}
    assert store.read(scope, PROFILE_ID).journey_id == JOURNEY_A


class _RecordingGateway:
    """Stand-in for the model gateway that records whether it was called.

    The real gateway wrapper arrives with the live adapter (I5-02/E0) and F1's request path; this
    fake exists only to prove the guard runs before any call does.
    """

    def __init__(self) -> None:
        """Start with no recorded calls."""
        self.calls: list[str] = []

    def generate(self, prompt: str) -> str:
        """Record one prompt and return a fixed completion.

        Args:
            prompt: Text the caller would send to a provider.

        Returns:
            A fixed completion; nothing is sent anywhere.
        """
        self.calls.append(prompt)
        return "completion"


def _run_id(attempt: int) -> str:
    """Return a distinct run identifier per replay attempt.

    Args:
        attempt: Zero-based attempt number in this test.

    Returns:
        `run:<uuid7>` whose trailing characters vary with the attempt, so no two attempts share an
        identifier while every identifier keeps the D-04 grammar.
    """
    return f"run:0190f3a0-0000-7000-8000-0000000001{attempt:02d}"


def _tamper_input_versions(engine: Engine) -> None:
    """Rewrite the committed version of one stored receipt without updating its hash.

    Args:
        engine: This test's engine.

    Raises:
        AssertionError: If no operation run was stored, so the tamper cannot silently do nothing.
    """
    with read_transaction(engine) as connection:
        stored = connection.execute(sa.select(OPERATION_RUNS.c.input_versions)).scalar_one()
    document = dict(stored)
    committed = dict(document["committed_versions"])
    committed[PROFILE_ID] = 2
    document["committed_versions"] = committed
    with write_transaction(engine) as connection:
        result = connection.execute(sa.update(OPERATION_RUNS).values(input_versions=document))
    assert result.rowcount == 1


def test_verify_is_clean_and_idempotent_on_a_migrated_database(
    migrated_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """`verify` passes twice, reports no migration, and its second run writes nothing."""
    engine = create_sqlite_engine(migrated_db_path)
    try:
        first_exit = dev_cli.main(["verify", "--db", str(migrated_db_path)])
        first_line = capsys.readouterr().out.strip()
        after_first = _counts(engine)
        second_exit = dev_cli.main(["verify", "--db", str(migrated_db_path)])
        second_line = capsys.readouterr().out.strip()
        after_second = _counts(engine)
    finally:
        engine.dispose()
    first_summary = json.loads(first_line)
    second_summary = json.loads(second_line)

    assert (first_exit, second_exit) == (0, 0)
    assert first_summary["status"] == "clean"
    assert first_summary["migrated"] is False
    assert first_summary["problems"] == []
    assert [check["name"] for check in first_summary["checks"]] == [
        "migration",
        "stale_version",
        "double_replay",
    ]
    assert second_summary["checks"] == first_summary["checks"]
    assert after_second == after_first
    # One line of output is the command's contract: the JSON summary and nothing else.
    assert "\n" not in second_line


def test_verify_reports_a_tampered_committed_record(
    migrated_db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A payload changed outside the store fails the replay probe and exits non-zero."""
    assert dev_cli.main(["verify", "--db", str(migrated_db_path)]) == 0
    capsys.readouterr()
    engine = create_sqlite_engine(migrated_db_path)
    try:
        with write_transaction(engine) as connection:
            connection.execute(
                sa.update(RECORDS)
                .where(RECORDS.c.record_id == dev_cli.VERIFY_PROFILE_ID)
                .values(payload={"id": dev_cli.VERIFY_PROFILE_ID, "version": 1})
            )
    finally:
        engine.dispose()

    exit_code = dev_cli.main(["verify", "--db", str(migrated_db_path)])
    summary = json.loads(capsys.readouterr().out.strip())

    assert exit_code == dev_cli.EXIT_STALE
    assert summary["status"] == "stale"
    assert any("does not decode" in problem for problem in summary["problems"])
