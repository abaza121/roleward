"""Cross-owner invariants of the journey read model and record (H2, T22).

Each test proves one isolation or ordering property the journey routes depend on:

* `list_journeys` filters `owner_id` in SQL, so two accounts' lists are disjoint, and an account
  with no journey gets an empty tuple rather than a failure;
* the list is ordered by `updated_at` descending with ties broken by `journey_id`, so two calls with
  the same state return the same page;
* a journey-bound scope narrows the list and the single read to that journey only;
* `read_journey` and the owner-scoped record read raise the *identical* `NOT_FOUND` failure for a
  journey that belongs to another owner and for an identifier nobody holds — same class, code,
  message, empty details and retryability — which is what makes a foreign identifier
  indistinguishable from an unknown one at the API boundary;
* neither the projection read nor the record read can be widened by a journey identifier alone: the
  owner column is always part of the statement.

Databases are real migrated files copied from the session template (`tests/conftest.py`). Journey
rows are seeded directly with SQL because this module tests the read path; the create path is
covered by `tests/persistence/test_journey_commit.py`.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, OWNERS
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.journey import Journey, JourneyConstraints, JourneyMode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import JourneyRecord, NotFoundFailure
from roleward.engine.runtime.errors import NOT_FOUND_MESSAGE

#: Two demo principals; neither may see the other's journeys.
OWNER_A: Final[str] = "owner-a"
OWNER_B: Final[str] = "owner-b"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7. The last digits decide the
#: tie-break, so their order is stated here as a constant rather than read back from a database.
JOURNEY_A_ACTIVE: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000071"
JOURNEY_A_OLDER: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000072"
JOURNEY_A_TIE: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000073"
JOURNEY_B_ONLY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000074"
JOURNEY_UNKNOWN: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"

#: Fixed timestamps: no test reads the wall clock, so an order cannot change between runs.
NEWEST: Final[datetime] = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)
OLDER: Final[datetime] = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

#: Fixed start date every synthetic journey shares.
STARTS_ON: Final[date] = date(2026, 1, 5)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        An engine whose pool is disposed afterwards, releasing the file handle on Windows.
    """
    test_engine = create_sqlite_engine(migrated_db_path)
    try:
        yield test_engine
    finally:
        test_engine.dispose()


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every journey needs.

    Args:
        engine: The engine to write through.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=OLDER.isoformat())
        )


def _seed_journey(
    engine: Engine,
    owner_id: str,
    journey_id: str,
    *,
    updated_at: datetime,
    status: str = "active",
    title: str = "Synthetic journey",
) -> None:
    """Insert one `journeys` projection row.

    Args:
        engine: The engine to write through.
        owner_id: Owner the journey belongs to; it must already exist.
        journey_id: Journey identifier to insert.
        updated_at: Change time the list order is derived from.
        status: Stored status; only `active` is unique per owner.
        title: Display title.

    Notes:
        The row is seeded without its authoritative record because these tests read the projection.
        A projection row and a record version are always written together by the commit path; this
        module never exercises that write.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status=status,
                title=title,
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=updated_at.isoformat(),
                version=1,
            )
        )


def _owner_scope(owner_id: str) -> Scope:
    """Build one owner-scoped authorisation scope.

    Args:
        owner_id: Authenticated owner.

    Returns:
        The scope with no journey bound.
    """
    return Scope(owner_id=owner_id, journey_id=None)


def _journey_scope(owner_id: str, journey_id: str) -> Scope:
    """Build one journey-bound authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the scope names.

    Returns:
        The scope an operation bound to one journey carries.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _journey_ids(records: tuple[JourneyRecord, ...]) -> list[str]:
    """Return the identifiers of a list result in the order it was returned.

    Args:
        records: Rows `list_journeys` returned.

    Returns:
        The identifiers, so a test asserts order without restating every column.
    """
    return [record.journey_id for record in records]


def _seed_two_accounts(engine: Engine) -> None:
    """Seed two owners and three journeys for A plus one for B.

    Args:
        engine: The engine to write through.

    Notes:
        A's rows cover both order rules: `NEWEST` sorts before `OLDER`, and two rows share `OLDER`
        so the `journey_id` tie-break decides between them.
    """
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(
        engine,
        OWNER_A,
        JOURNEY_A_ACTIVE,
        updated_at=NEWEST,
        title="Active journey",
    )
    _seed_journey(
        engine,
        OWNER_A,
        JOURNEY_A_OLDER,
        updated_at=OLDER,
        status="archived",
        title="Archived journey",
    )
    _seed_journey(
        engine,
        OWNER_A,
        JOURNEY_A_TIE,
        updated_at=OLDER,
        status="pending",
        title="Pending journey",
    )
    _seed_journey(
        engine,
        OWNER_B,
        JOURNEY_B_ONLY,
        updated_at=OLDER + timedelta(hours=1),
        title="Another account's journey",
    )


def test_each_owner_lists_only_its_own_journeys(engine: Engine) -> None:
    """A's list holds A's three journeys, B's list holds B's one, and neither overlaps."""
    _seed_two_accounts(engine)
    store = SqliteRecordStore(engine)

    listed_a = store.list_journeys(_owner_scope(OWNER_A))
    listed_b = store.list_journeys(_owner_scope(OWNER_B))

    assert _journey_ids(listed_a) == [JOURNEY_A_ACTIVE, JOURNEY_A_OLDER, JOURNEY_A_TIE]
    assert _journey_ids(listed_b) == [JOURNEY_B_ONLY]
    assert {record.owner_id for record in listed_a} == {OWNER_A}
    assert {record.owner_id for record in listed_b} == {OWNER_B}
    assert not set(_journey_ids(listed_a)) & set(_journey_ids(listed_b))


def test_the_list_is_newest_first_with_a_deterministic_tie_break(engine: Engine) -> None:
    """The order is `updated_at` descending, ties broken by `journey_id` ascending, twice over."""
    _seed_two_accounts(engine)
    store = SqliteRecordStore(engine)

    first = store.list_journeys(_owner_scope(OWNER_A))
    second = store.list_journeys(_owner_scope(OWNER_A))

    assert _journey_ids(first) == [JOURNEY_A_ACTIVE, JOURNEY_A_OLDER, JOURNEY_A_TIE]
    assert _journey_ids(first) == _journey_ids(second)
    assert [record.updated_at for record in first[1:]] == [OLDER, OLDER]


def test_an_owner_with_no_journey_lists_an_empty_result(engine: Engine) -> None:
    """No journey is an empty tuple, not a not-found failure."""
    _seed_owner(engine, OWNER_A)

    assert SqliteRecordStore(engine).list_journeys(_owner_scope(OWNER_A)) == ()


def test_a_journey_bound_scope_narrows_the_list_to_that_journey(engine: Engine) -> None:
    """A scope naming one journey lists exactly it, so a journal-style read cannot widen."""
    _seed_two_accounts(engine)
    store = SqliteRecordStore(engine)

    narrowed = store.list_journeys(_journey_scope(OWNER_A, JOURNEY_A_TIE))

    assert _journey_ids(narrowed) == [JOURNEY_A_TIE]


def test_a_foreign_journey_read_is_the_identical_not_found(engine: Engine) -> None:
    """A's journey read as B and an unknown identifier raise the same failure, detail for detail."""
    _seed_two_accounts(engine)
    store = SqliteRecordStore(engine)

    visible = store.read_journey(_journey_scope(OWNER_A, JOURNEY_A_ACTIVE), JOURNEY_A_ACTIVE)
    with pytest.raises(NotFoundFailure) as foreign:
        store.read_journey(_owner_scope(OWNER_B), JOURNEY_A_ACTIVE)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read_journey(_owner_scope(OWNER_B), JOURNEY_UNKNOWN)

    assert visible.journey_id == JOURNEY_A_ACTIVE
    assert type(foreign.value) is type(unknown.value) is NotFoundFailure
    for failure in (foreign.value, unknown.value):
        assert failure.code is ErrorCode.NOT_FOUND
        assert failure.message == NOT_FOUND_MESSAGE
        assert failure.details == {}
        assert failure.retryable is False
    assert str(foreign.value) == str(unknown.value)


def test_a_journey_bound_scope_for_the_wrong_journey_is_not_found(engine: Engine) -> None:
    """Naming another journey in the scope hides the row even for its own owner."""
    _seed_two_accounts(engine)
    store = SqliteRecordStore(engine)

    with pytest.raises(NotFoundFailure) as raised:
        store.read_journey(_journey_scope(OWNER_A, JOURNEY_A_TIE), JOURNEY_A_ACTIVE)

    assert raised.value.details == {}


def test_the_authoritative_journey_record_is_owner_scoped(engine: Engine) -> None:
    """A journey record read by its identifier alone is not visible to another owner."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    store = SqliteRecordStore(engine)
    journey = Journey(
        id=JOURNEY_A_ACTIVE,
        constraints=_synthetic_constraints(),
        created_at=NEWEST,
    )
    store.put(
        _owner_scope(OWNER_A),
        JOURNEY_A_ACTIVE,
        journey,
        created_at=NEWEST,
        expected_version=None,
    )

    visible = store.read(_owner_scope(OWNER_A), JOURNEY_A_ACTIVE)
    with pytest.raises(NotFoundFailure) as foreign:
        store.read(_owner_scope(OWNER_B), JOURNEY_A_ACTIVE)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(_owner_scope(OWNER_B), JOURNEY_UNKNOWN)

    assert isinstance(visible.payload, Journey)
    assert foreign.value.details == unknown.value.details == {}
    assert str(foreign.value) == str(unknown.value)


def test_a_journey_scoped_record_read_cannot_reach_the_authoritative_record(engine: Engine) -> None:
    """The journey record is owner-scoped, so a journey-bound scope does not see it.

    This is why the service reads the journey with the owner scope and builds the journey-bound
    scope only afterwards: the owner column, not the identifier, is what proves ownership.
    """
    _seed_owner(engine, OWNER_A)
    store = SqliteRecordStore(engine)
    store.put(
        _owner_scope(OWNER_A),
        JOURNEY_A_ACTIVE,
        Journey(
            id=JOURNEY_A_ACTIVE,
            constraints=_synthetic_constraints(),
            created_at=NEWEST,
        ),
        created_at=NEWEST,
        expected_version=None,
    )

    with pytest.raises(NotFoundFailure):
        store.read(_journey_scope(OWNER_A, JOURNEY_A_ACTIVE), JOURNEY_A_ACTIVE)


def test_the_record_table_holds_no_journey_of_another_owner(engine: Engine) -> None:
    """A raw table read proves the seeded rows really are split by owner, not filtered after."""
    _seed_two_accounts(engine)

    with read_transaction(engine) as connection:
        owners = connection.execute(
            sa.select(JOURNEYS.c.owner_id).distinct().order_by(JOURNEYS.c.owner_id)
        ).scalars()

    assert list(owners) == [OWNER_A, OWNER_B]


def _synthetic_constraints() -> JourneyConstraints:
    """Build constraints for a record-only journey the read path stores.

    Returns:
        A validated two-week interview sprint with one uniform weekly capacity, which is the shape
        a journey create writes.
    """
    return JourneyConstraints(
        mode=JourneyMode.INTERVIEW_SPRINT,
        starts_on=STARTS_ON,
        duration_weeks=2,
        week_capacity_minutes=(360, 360),
    )
