"""Scope tests for the SQLite record store: isolation, the identical not-found and no injection.

Each test proves one part of C2's scope contract (plan section 12, ADR-004 "Versioning, idempotency
and isolation"):

* a read returns the record decoded through its contract model when the caller is in scope;
* a guessed foreign identifier and an unknown identifier raise the *same* `NOT_FOUND` failure, with
  no detail that could tell them apart (D-06/T22);
* a journey-bound scope cannot read another journey's record, while an owner-scoped call sees the
  whole owner, which is what a journey list needs;
* a list returns the scope's current versions only;
* no scope value can be smuggled in through a payload, and a create attempt on a foreign identifier
  reports the same failure a foreign read does;
* the typed `journeys` read model works and a malformed column is refused rather than coerced;
* a record type the store does not support is refused instead of guessed.

Databases are real migrated files copied from the session template (`tests/conftest.py`), so every
statement runs with WAL, the busy timeout and foreign keys exactly as in the demo deployment.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, cast

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    NOT_FOUND_MESSAGE,
    RECORD_MODELS,
    InvalidDocumentFailure,
    JourneyRecord,
    NotFoundFailure,
    RecordType,
    payload_content_hash,
)

#: Two demo principals; neither may see the other's rows.
OWNER_A = "owner-a"
OWNER_B = "owner-b"

#: Instance identifiers, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A1 = "journey:0190f3a0-0000-7000-8000-000000000001"
JOURNEY_A2 = "journey:0190f3a0-0000-7000-8000-000000000002"
JOURNEY_B1 = "journey:0190f3a0-0000-7000-8000-000000000003"
PROFILE_A1 = "profile:0190f3a0-0000-7000-8000-000000000011"
PROFILE_A2 = "profile:0190f3a0-0000-7000-8000-000000000012"
PROFILE_A3 = "profile:0190f3a0-0000-7000-8000-000000000013"
PROFILE_B1 = "profile:0190f3a0-0000-7000-8000-000000000014"
UNKNOWN_PROFILE = "profile:0190f3a0-0000-7000-8000-0000000000ff"
#: A D-04 instance prefix this store still does not decode, used to prove an unknown stored type
#: cannot be guessed into a model.
UNSUPPORTED_RECORD = "span:0190f3a0-0000-7000-8000-000000000021"

#: Fixed commit timestamp: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)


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
        A store with no state of its own, exactly as a request handler would build it.
    """
    return SqliteRecordStore(engine)


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _seed_journey(
    engine: Engine,
    owner_id: str,
    journey_id: str,
    *,
    mode: str = "interview_sprint",
    capacity_minutes: Sequence[int | float] = (600, 300),
    status: str = "active",
    target_date: str | None = None,
) -> None:
    """Insert one `journeys` projection row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
        mode: Stored mode value, an enum value by default.
        capacity_minutes: Stored JSON array; a test may store a malformed entry on purpose.
        status: Stored status. `uq_journeys_one_active` allows one active journey per owner, so a
            second journey of one owner is seeded as `archived`.
        target_date: Stored ISO-8601 deadline, or `None`.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode=mode,
                status=status,
                title="Backend interview sprint",
                target_date=target_date,
                hours_per_week=10,
                capacity_minutes=list(capacity_minutes),
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _journey_payload(journey_id: str) -> Journey:
    """Build one valid journey contract payload.

    Args:
        journey_id: Journey identifier the payload belongs to.

    Returns:
        A journey record with two study weeks of capacity.
    """
    return Journey(
        id=journey_id,
        constraints=JourneyConstraints(
            mode=JourneyMode.INTERVIEW_SPRINT,
            starts_on=date(2026, 12, 7),
            duration_weeks=2,
            week_capacity_minutes=(600, 300),
        ),
        created_at=COMMIT_TIME,
    )


def _profile_payload(profile_id: str, version: int = 1) -> CandidateProfileVersion:
    """Build one valid reviewed-profile payload.

    Args:
        profile_id: Profile identifier the payload belongs to.
        version: Record version the payload records, kept equal to the store version.

    Returns:
        A reviewed baseline with no claims, which the contract permits.
    """
    return CandidateProfileVersion(id=profile_id, version=version, reviewed_at=COMMIT_TIME)


def _not_found_payload(error: NotFoundFailure) -> tuple[type[Exception], str, str, dict[str, Any]]:
    """Reduce a not-found failure to the payload a caller or the API could observe.

    Args:
        error: Failure raised by the store.

    Returns:
        The exception class, the closed error code, the message and the details. Comparing this
        tuple for a foreign identifier and an unknown one is what proves the no-existence-oracle
        rule: an identifier the caller should not see cannot be told apart from one that never
        existed.
    """
    return (type(error), str(error.code), str(error), dict(error.details))


def _scope(owner_id: str, journey_id: str | None = None) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.

    Returns:
        The immutable scope, always stating the journey explicitly.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def test_read_returns_the_decoded_contract_inside_the_scope(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A scoped read returns the record decoded through its contract model."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    payload = _journey_payload(JOURNEY_A1)
    version = store.put(
        _scope(OWNER_A, JOURNEY_A1),
        JOURNEY_A1,
        payload,
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    record = store.read(_scope(OWNER_A, JOURNEY_A1), JOURNEY_A1)

    assert version == 1
    assert record.record_type is RecordType.JOURNEY
    assert record.version == 1
    assert record.schema_version == 1
    assert record.owner_id == OWNER_A
    assert record.journey_id == JOURNEY_A1
    assert isinstance(record.payload, Journey)
    assert record.payload == payload
    assert record.content_hash == payload_content_hash(payload.model_dump(mode="json"))


def test_a_foreign_identifier_and_an_unknown_one_raise_the_identical_not_found(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A guessed foreign identifier is indistinguishable from an identifier that does not exist."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    store.put(
        _scope(OWNER_A, JOURNEY_A1),
        PROFILE_A1,
        _profile_payload(PROFILE_A1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    with pytest.raises(NotFoundFailure) as foreign:
        store.read(_scope(OWNER_B, None), PROFILE_A1)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(_scope(OWNER_B, None), UNKNOWN_PROFILE)

    assert _not_found_payload(foreign.value) == _not_found_payload(unknown.value)
    assert str(foreign.value) == NOT_FOUND_MESSAGE
    assert dict(foreign.value.details) == {}
    assert str(foreign.value.code) == "NOT_FOUND"
    assert foreign.value.retryable is False


def test_a_journey_bound_scope_cannot_read_another_journeys_record(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A journey-bound scope filters on the journey; an owner scope still sees the whole owner."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    store.put(
        _scope(OWNER_A, JOURNEY_A1),
        PROFILE_A1,
        _profile_payload(PROFILE_A1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    with pytest.raises(NotFoundFailure) as other_journey:
        store.read(_scope(OWNER_A, JOURNEY_A2), PROFILE_A1)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(_scope(OWNER_A, JOURNEY_A2), UNKNOWN_PROFILE)

    assert _not_found_payload(other_journey.value) == _not_found_payload(unknown.value)
    assert store.read(_scope(OWNER_A, JOURNEY_A1), PROFILE_A1).record_id == PROFILE_A1
    # An owner-scoped call has no journey filter on purpose: listing an owner's records is exactly
    # what the shell does before it knows which journey the next operation will bind to.
    assert store.read(_scope(OWNER_A, None), PROFILE_A1).record_id == PROFILE_A1


def test_list_returns_only_the_scopes_current_records(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A list filters owner and journey in SQL and returns one row per current record."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    _seed_journey(engine, OWNER_A, JOURNEY_A2, status="archived")
    _seed_journey(engine, OWNER_B, JOURNEY_B1)
    for profile_id in (PROFILE_A1, PROFILE_A2):
        store.put(
            _scope(OWNER_A, JOURNEY_A1),
            profile_id,
            _profile_payload(profile_id),
            created_at=COMMIT_TIME,
            expected_version=None,
        )
    store.put(
        _scope(OWNER_A, JOURNEY_A2),
        PROFILE_A3,
        _profile_payload(PROFILE_A3),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    store.put(
        _scope(OWNER_B, JOURNEY_B1),
        PROFILE_B1,
        _profile_payload(PROFILE_B1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    def listed(owner_id: str, journey_id: str | None) -> list[str]:
        """Return the record identifiers one scope lists for profiles.

        Args:
            owner_id: Owner of the scope.
            journey_id: Optional journey the scope is bound to.

        Returns:
            Record identifiers in the order the store returned them.
        """
        return [
            record.record_id
            for record in store.list(_scope(owner_id, journey_id), RecordType.PROFILE)
        ]

    assert listed(OWNER_A, JOURNEY_A1) == [PROFILE_A1, PROFILE_A2]
    assert listed(OWNER_A, JOURNEY_A2) == [PROFILE_A3]
    assert listed(OWNER_B, None) == [PROFILE_B1]
    assert listed(OWNER_A, None) == [PROFILE_A1, PROFILE_A2, PROFILE_A3]
    assert store.list(_scope(OWNER_B, None), RecordType.JOURNEY) == ()


def test_list_returns_only_the_current_version(engine: Engine, store: SqliteRecordStore) -> None:
    """Superseded versions are history: a list returns the current version of each record."""
    _seed_owner(engine, OWNER_A)
    store.put(
        _scope(OWNER_A, None),
        PROFILE_A1,
        _profile_payload(PROFILE_A1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )
    store.put(
        _scope(OWNER_A, None),
        PROFILE_A1,
        _profile_payload(PROFILE_A1, version=2),
        created_at=COMMIT_TIME,
        expected_version=1,
    )

    listed = store.list(_scope(OWNER_A, None), RecordType.PROFILE)

    assert [(record.record_id, record.version) for record in listed] == [(PROFILE_A1, 2)]
    assert store.read(_scope(OWNER_A, None), PROFILE_A1, 1).payload == _profile_payload(PROFILE_A1)


def test_a_payload_cannot_carry_an_owner_or_journey_scope(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """Scope columns come from `Scope` only; a payload cannot overwrite them or stand in for one."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    store.put(
        _scope(OWNER_A, JOURNEY_A1),
        JOURNEY_A1,
        _journey_payload(JOURNEY_A1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    # A contract model rejects an owner or journey field outright, so a payload has nowhere to put
    # one (D-06; no identifier may include owner, journey or user-supplied text).
    smuggled = _journey_payload(JOURNEY_A1).model_dump(mode="json")
    smuggled["owner_id"] = OWNER_B
    with pytest.raises(ValidationError):
        Journey.model_validate(smuggled)

    # `put` accepts a contract model, not a dictionary, so a raw payload never reaches the row.
    with pytest.raises(InvalidDocumentFailure):
        store.put(
            _scope(OWNER_B, None),
            PROFILE_A1,
            cast(Any, {"owner_id": OWNER_A, "journey_id": JOURNEY_A1}),
            created_at=COMMIT_TIME,
            expected_version=None,
        )

    with write_transaction(engine) as connection:
        scope_row = connection.execute(
            sa.select(RECORDS.c.owner_id, RECORDS.c.journey_id).where(
                RECORDS.c.record_id == JOURNEY_A1
            )
        ).one()
    assert tuple(scope_row) == (OWNER_A, JOURNEY_A1)
    assert store.read(_scope(OWNER_A, JOURNEY_A1), JOURNEY_A1).payload == _journey_payload(
        JOURNEY_A1
    )


def test_creating_a_foreign_identifier_is_the_identical_not_found_and_writes_nothing(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """Creating someone else's identifier reports the same failure a foreign read does."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    store.put(
        _scope(OWNER_A, None),
        PROFILE_A1,
        _profile_payload(PROFILE_A1),
        created_at=COMMIT_TIME,
        expected_version=None,
    )

    with pytest.raises(NotFoundFailure) as foreign_write:
        store.put(
            _scope(OWNER_B, None),
            PROFILE_A1,
            _profile_payload(PROFILE_A1),
            created_at=COMMIT_TIME,
            expected_version=None,
        )
    with pytest.raises(NotFoundFailure) as unknown_read:
        store.read(_scope(OWNER_B, None), UNKNOWN_PROFILE)

    assert _not_found_payload(foreign_write.value) == _not_found_payload(unknown_read.value)
    with write_transaction(engine) as connection:
        versions = connection.execute(
            sa.select(RECORDS.c.version, RECORDS.c.owner_id).where(
                RECORDS.c.record_id == PROFILE_A1
            )
        ).all()
    assert [tuple(row) for row in versions] == [(1, OWNER_A)]


def test_a_write_cannot_bind_a_record_to_another_owners_journey(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A journey the caller does not own is not a scope it can write in, and nothing is written."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)

    with pytest.raises(NotFoundFailure) as crossed:
        store.put(
            _scope(OWNER_B, JOURNEY_A1),
            PROFILE_A1,
            _profile_payload(PROFILE_A1),
            created_at=COMMIT_TIME,
            expected_version=None,
        )
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(_scope(OWNER_B, JOURNEY_A1), UNKNOWN_PROFILE)

    assert _not_found_payload(crossed.value) == _not_found_payload(unknown.value)
    with write_transaction(engine) as connection:
        stored = connection.execute(
            sa.select(sa.func.count()).select_from(RECORDS).where(RECORDS.c.record_id == PROFILE_A1)
        ).scalar_one()
    assert stored == 0


def test_read_journey_returns_the_typed_projection(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """The `journeys` read model is typed: enum mode, date deadline, integer minutes, UTC times."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(
        engine,
        OWNER_A,
        JOURNEY_A1,
        mode="career_transition",
        capacity_minutes=(900, 450),
        target_date="2026-12-21",
    )

    journey = store.read_journey(_scope(OWNER_A, None), JOURNEY_A1)

    assert journey == JourneyRecord(
        journey_id=JOURNEY_A1,
        owner_id=OWNER_A,
        mode=JourneyMode.CAREER_TRANSITION,
        status="active",
        title="Backend interview sprint",
        target_date=date(2026, 12, 21),
        hours_per_week=10,
        capacity_minutes=(900, 450),
        updated_at=COMMIT_TIME,
        version=1,
    )
    assert store.read_journey(_scope(OWNER_A, JOURNEY_A1), JOURNEY_A1) == journey


def test_read_journey_of_a_foreign_journey_is_the_identical_not_found(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """The journeys read model shares the one not-found vocabulary, not a second one."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)

    with pytest.raises(NotFoundFailure) as foreign:
        store.read_journey(_scope(OWNER_B, None), JOURNEY_A1)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(_scope(OWNER_B, None), UNKNOWN_PROFILE)

    assert _not_found_payload(foreign.value) == _not_found_payload(unknown.value)


def test_read_journey_refuses_a_fractional_weekly_capacity(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A capacity that is not an integer count of minutes fails on read instead of being coerced."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A1, capacity_minutes=(600.5,))

    with pytest.raises(InvalidDocumentFailure) as failure:
        store.read_journey(_scope(OWNER_A, None), JOURNEY_A1)

    assert dict(failure.value.details) == {"record_id": JOURNEY_A1, "field": "capacity_minutes"}
    assert str(failure.value.code) == "INVALID_DOCUMENT"


def test_an_unsupported_record_type_is_refused_instead_of_guessed(
    engine: Engine, store: SqliteRecordStore
) -> None:
    """A stored type outside the registry fails on read; an unregistered model fails on write."""
    _seed_owner(engine, OWNER_A)
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(RECORDS).values(
                record_id=UNSUPPORTED_RECORD,
                version=1,
                record_type="span",
                schema_version=1,
                owner_id=OWNER_A,
                journey_id=None,
                payload={"id": UNSUPPORTED_RECORD},
                content_hash="0" * 64,
                created_at=COMMIT_TIME.isoformat(),
                superseded_by=None,
            )
        )

    with pytest.raises(InvalidDocumentFailure) as stored:
        store.read(_scope(OWNER_A, None), UNSUPPORTED_RECORD)

    # A contract model the registry does not name cannot be written either: the store never guesses
    # which record type a payload belongs to.
    with pytest.raises(InvalidDocumentFailure) as unregistered:
        store.put(
            _scope(OWNER_A, None),
            PROFILE_A1,
            Scope(owner_id=OWNER_A, journey_id=None),
            created_at=COMMIT_TIME,
            expected_version=None,
        )

    assert dict(stored.value.details)["field"] == "record_type"
    assert dict(unregistered.value.details)["field"] == "payload"


def test_the_record_type_registry_names_every_supported_type() -> None:
    """Every `RecordType` has exactly one model, and no model is registered twice."""
    assert set(RECORD_MODELS) == set(RecordType)
    assert len(set(RECORD_MODELS.values())) == len(RECORD_MODELS)
