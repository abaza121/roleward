"""Version tests for the SQLite record store: monotonic versions, supersession, tamper detection.

Each test proves one part of C2's versioning contract (plan section 6.4, ADR-002 "Transaction and
commit rules", ADR-004 "Versioning, idempotency and isolation"):

* a record's version increments monotonically, and every committed version stays readable;
* a write whose expected version is stale raises `STALE_VERSION` and writes nothing at all;
* a create request for a record that already exists is the same conflict, not an overwrite;
* supersession writes the new row first and then points each previous row forward;
* a record cannot change its record type between versions;
* a payload tampered with outside the store is detected on read, whether it still fits its contract
  model or no longer does;
* the canonical payload hash agrees across two processes, which is what a content hash has to do to
  be verifiable after a restart.

Databases are real migrated files copied from the session template (`tests/conftest.py`).
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    STALE_VERSION_MESSAGE,
    ConflictFailure,
    InvalidDocumentFailure,
    payload_content_hash,
)

#: The demo principal these tests write as.
OWNER = "owner-a"

#: Instance identifiers, each a D-04 prefix plus a lowercase UUIDv7.
PROFILE_ID = "profile:0190f3a0-0000-7000-8000-000000000031"
JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-000000000032"

#: Fixed commit timestamp: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)

#: Writer script for the cross-process hash test. It runs in a second interpreter against the same
#: database file and prints the store version, the stored hash and the hash it computed locally, so
#: the test can compare what one process wrote with what another process verifies.
CROSS_PROCESS_WRITER = """
import sys
from datetime import UTC, datetime
from pathlib import Path

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import payload_content_hash

database_path = Path(sys.argv[1])
profile_id = sys.argv[2]
owner_id = sys.argv[3]
payload = CandidateProfileVersion(
    id=profile_id, version=1, reviewed_at=datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
)
engine = create_sqlite_engine(database_path)
try:
    store = SqliteRecordStore(engine)
    scope = Scope(owner_id=owner_id, journey_id=None)
    version = store.put(
        scope,
        profile_id,
        payload,
        created_at=datetime(2026, 12, 4, 9, 30, tzinfo=UTC),
        expected_version=None,
    )
    record = store.read(scope, profile_id)
finally:
    engine.dispose()
print(version)
print(record.content_hash)
print(payload_content_hash(payload.model_dump(mode="json")))
"""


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
def store(engine: Engine) -> SqliteRecordStore:
    """Build the record store under test on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A store with no state of its own.
    """
    return SqliteRecordStore(engine)


def _seed_owner(engine: Engine, owner_id: str = OWNER) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _profile_payload(
    version: int, *, reviewed_at: datetime = COMMIT_TIME
) -> CandidateProfileVersion:
    """Build one reviewed-profile payload at a given record version.

    Args:
        version: Record version the payload records, kept equal to the store version.
        reviewed_at: Review timestamp; a second value makes an otherwise identical payload differ.

    Returns:
        A reviewed baseline with no claims, which the contract permits.
    """
    return CandidateProfileVersion(id=PROFILE_ID, version=version, reviewed_at=reviewed_at)


def _journey_payload() -> Journey:
    """Build one valid journey payload, a different record type for the same identifier.

    Returns:
        A journey record with two study weeks of capacity.
    """
    return Journey(
        id=JOURNEY_ID,
        constraints=JourneyConstraints(
            mode=JourneyMode.INTERVIEW_SPRINT,
            starts_on=date(2026, 12, 7),
            duration_weeks=2,
            week_capacity_minutes=(600, 300),
        ),
        created_at=COMMIT_TIME,
    )


def _owner_scope(owner_id: str = OWNER) -> Scope:
    """Build one owner-scoped authorisation scope.

    Args:
        owner_id: Authenticated owner.

    Returns:
        The scope with no journey bound.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _stored_versions(engine: Engine, record_id: str) -> list[tuple[int, int | None, str]]:
    """Read one record's stored versions straight from the table.

    Args:
        engine: This test's engine.
        record_id: Record to inspect.

    Returns:
        `(version, superseded_by, record_type)` rows in version order. Reading the table rather than
        the store is what proves a rejected write left nothing behind.
    """
    with write_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(RECORDS.c.version, RECORDS.c.superseded_by, RECORDS.c.record_type)
            .where(RECORDS.c.record_id == record_id)
            .order_by(RECORDS.c.version)
        ).all()
    return [tuple(row) for row in rows]


def _replace_payload(engine: Engine, record_id: str, version: int, payload: object) -> None:
    """Overwrite a stored payload without touching its hash, standing in for tampering.

    Args:
        engine: This test's engine.
        record_id: Record to tamper with.
        version: Version whose payload is replaced.
        payload: New JSON payload value.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.update(RECORDS)
            .where(RECORDS.c.record_id == record_id, RECORDS.c.version == version)
            .values(payload=payload)
        )


def test_version_increments_monotonically(engine: Engine, store: SqliteRecordStore) -> None:
    """Each committed write gets the next version, and older versions stay readable."""
    _seed_owner(engine)
    first = store.put(
        _owner_scope(),
        PROFILE_ID,
        _profile_payload(1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    second = store.put(
        _owner_scope(), PROFILE_ID, _profile_payload(2), created_at=COMMIT_TIME, expected_version=1
    )
    third = store.put(
        _owner_scope(), PROFILE_ID, _profile_payload(3), created_at=COMMIT_TIME, expected_version=2
    )

    assert (first, second, third) == (1, 2, 3)
    assert store.read(_owner_scope(), PROFILE_ID).version == 3
    assert store.read(_owner_scope(), PROFILE_ID).payload == _profile_payload(3)
    assert store.read(_owner_scope(), PROFILE_ID, 1).payload == _profile_payload(1)
    assert [row[0] for row in _stored_versions(engine, PROFILE_ID)] == [1, 2, 3]


def test_a_stale_expected_version_writes_nothing(engine: Engine, store: SqliteRecordStore) -> None:
    """A write whose expected version is stale fails with `STALE_VERSION` and changes no row."""
    _seed_owner(engine)
    store.put(
        _owner_scope(),
        PROFILE_ID,
        _profile_payload(1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    store.put(
        _owner_scope(), PROFILE_ID, _profile_payload(2), created_at=COMMIT_TIME, expected_version=1
    )

    with pytest.raises(ConflictFailure) as stale:
        store.put(
            _owner_scope(),
            PROFILE_ID,
            _profile_payload(3),
            created_at=COMMIT_TIME,
            expected_version=1,
        )

    assert str(stale.value.code) == "STALE_VERSION"
    assert str(stale.value) == STALE_VERSION_MESSAGE
    assert dict(stale.value.details) == {"expected_version": 1, "actual_version": 2}
    assert stale.value.retryable is True
    # Nothing was written: still two versions, the second one still current and unchanged.
    assert _stored_versions(engine, PROFILE_ID) == [(1, 2, "profile"), (2, None, "profile")]
    assert store.read(_owner_scope(), PROFILE_ID).payload == _profile_payload(2)


def test_creating_an_existing_record_is_a_conflict(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A create request for an existing record is refused instead of silently overwriting it."""
    _seed_owner(engine)
    store.put(
        _owner_scope(),
        PROFILE_ID,
        _profile_payload(1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    with pytest.raises(ConflictFailure) as conflict:
        store.put(
            _owner_scope(),
            PROFILE_ID,
            _profile_payload(1, reviewed_at=datetime(2026, 12, 5, tzinfo=UTC)),
            created_at=COMMIT_TIME,
            expected_version=None,
        )

    assert dict(conflict.value.details) == {"expected_version": 0, "actual_version": 1}
    assert _stored_versions(engine, PROFILE_ID) == [(1, None, "profile")]
    assert store.read(_owner_scope(), PROFILE_ID).payload == _profile_payload(1)


def test_supersession_points_each_previous_version_forward(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """The new row is written first and every earlier version then points at its successor."""
    _seed_owner(engine)
    for version, expected in ((1, None), (2, 1), (3, 2)):
        store.put(
            _owner_scope(),
            PROFILE_ID,
            _profile_payload(version),
            created_at=COMMIT_TIME,
            expected_version=expected,
        )

    assert _stored_versions(engine, PROFILE_ID) == [
        (1, 2, "profile"),
        (2, 3, "profile"),
        (3, None, "profile"),
    ]
    assert store.read(_owner_scope(), PROFILE_ID, 2).payload == _profile_payload(2)


def test_a_record_cannot_change_its_record_type(engine: Engine, store: SqliteRecordStore) -> None:
    """A second version of one identifier must keep the contract the first version used."""
    _seed_owner(engine)
    store.put(
        _owner_scope(),
        JOURNEY_ID,
        _journey_payload(),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    with pytest.raises(InvalidDocumentFailure) as refused:
        store.put(
            _owner_scope(),
            JOURNEY_ID,
            CandidateProfileVersion(id=PROFILE_ID, version=2, reviewed_at=COMMIT_TIME),
            created_at=COMMIT_TIME,
            expected_version=1,
        )

    assert dict(refused.value.details) == {"record_id": JOURNEY_ID, "field": "record_type"}
    assert _stored_versions(engine, JOURNEY_ID) == [(1, None, "journey")]


def test_a_tampered_payload_is_detected_on_read(engine: Engine, store: SqliteRecordStore) -> None:
    """A payload that still fits its model but no longer matches its hash fails on read."""
    _seed_owner(engine)
    store.put(
        _owner_scope(),
        PROFILE_ID,
        _profile_payload(1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    tampered = _profile_payload(1, reviewed_at=datetime(2026, 12, 5, tzinfo=UTC))
    _replace_payload(engine, PROFILE_ID, 1, tampered.model_dump(mode="json"))

    with pytest.raises(InvalidDocumentFailure) as failure:
        store.read(_owner_scope(), PROFILE_ID)

    assert str(failure.value.code) == "INVALID_DOCUMENT"
    assert dict(failure.value.details) == {"record_id": PROFILE_ID, "field": "content_hash"}
    assert "content hash" in str(failure.value)
    # The failure never quotes the stored document, so it cannot leak it into a log or a response.
    assert "2026-12-05" not in str(failure.value)


def test_a_tampered_payload_that_breaks_its_model_is_detected(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A payload that no longer satisfies its contract model is refused, not returned as a dict."""
    _seed_owner(engine)
    store.put(
        _owner_scope(),
        PROFILE_ID,
        _profile_payload(1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    _replace_payload(engine, PROFILE_ID, 1, {"schema_version": 1, "id": PROFILE_ID})

    with pytest.raises(InvalidDocumentFailure) as failure:
        store.read(_owner_scope(), PROFILE_ID)

    assert dict(failure.value.details) == {"record_id": PROFILE_ID, "field": "payload"}
    assert "contract model" in str(failure.value)


def test_the_canonical_payload_hash_agrees_across_processes(
    engine: Engine, store: SqliteRecordStore, migrated_db_path: Path
) -> None:
    """One process writes a record; another computes the same canonical hash and verifies it."""
    _seed_owner(engine)
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("ROLEWARD_")
    }

    completed = subprocess.run(
        [sys.executable, "-c", CROSS_PROCESS_WRITER, str(migrated_db_path), PROFILE_ID, OWNER],
        cwd=migrated_db_path.parent,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    version, written_hash, writer_hash = completed.stdout.strip().splitlines()
    assert version == "1"
    assert writer_hash == written_hash
    # The reader process decodes the payload, re-encodes it canonically and compares the hash: a
    # mismatch would raise here instead of returning the record.
    record = store.read(_owner_scope(), PROFILE_ID)
    assert record.content_hash == written_hash
    assert record.payload == _profile_payload(1)
    assert payload_content_hash(record.payload.model_dump(mode="json")) == written_hash
