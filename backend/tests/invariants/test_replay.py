"""Replay tests for the append-only event journal and the deterministic projection rebuild (T21).

Each test proves one part of C3's contract (plan section 6.3, plan section 15 T21, ADR-002
"Transaction and commit rules": "Projection.rebuild(scope, watermark) reads only committed events at
or below the watermark and is deterministic"):

* replaying the same committed event prefix twice yields identical projection state and hash;
* a replayed rebuild appends nothing, and the journal holds no duplicate event identifier;
* a rebuild at a lower watermark ignores every event a later commit appended;
* a longer prefix changes only the fields its new events touch;
* a foreign scope reads no events, and the rebuild refuses a hand-built foreign event;
* an append outside an open transaction raises and leaves the database unchanged;
* a duplicate `event_id` raises, and the journal keeps the single row it already held;
* the journal has no update or delete path and the rebuild module names no clock, identifier
  generator or entropy source.

Databases are real migrated files copied from the session template (`tests/conftest.py`), so every
statement runs with WAL, the busy timeout and foreign keys exactly as in the demo deployment.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine

import roleward.adapters.persistence.sqlite.journal as journal_module
import roleward.engine.runtime.projection as projection_module
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import (
    AppendOutsideTransactionError,
    DuplicateEventFailure,
    JournalEvent,
    NewEvent,
    append,
    read_events,
)
from roleward.adapters.persistence.sqlite.metadata import EVENTS, JOURNEYS, OWNERS
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.projection import JourneyMilestone, Projection, ProjectionEventError

#: Two demo principals; neither may see the other's events.
OWNER_A = "owner-a"
OWNER_B = "owner-b"

#: Instance identifiers, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A1 = "journey:0190f3a0-0000-7000-8000-000000000001"
JOURNEY_A2 = "journey:0190f3a0-0000-7000-8000-000000000002"
JOURNEY_B1 = "journey:0190f3a0-0000-7000-8000-000000000003"
PLAN_A1 = "plan:0190f3a0-0000-7000-8000-000000000011"
ACTIVITY_A1 = "activity:0190f3a0-0000-7000-8000-000000000021"
ACTIVITY_A2 = "activity:0190f3a0-0000-7000-8000-000000000022"
EVENT_A_PLAN = "event:0190f3a0-0000-7000-8000-000000000031"
EVENT_A_LESSON = "event:0190f3a0-0000-7000-8000-000000000032"
EVENT_A_ATTEMPT_1 = "event:0190f3a0-0000-7000-8000-000000000033"
EVENT_A_ATTEMPT_2 = "event:0190f3a0-0000-7000-8000-000000000034"
EVENT_A2_LESSON = "event:0190f3a0-0000-7000-8000-000000000035"
EVENT_B1_LESSON = "event:0190f3a0-0000-7000-8000-000000000036"

#: Fixed occurrence time: no test reads the wall clock, so a rerun cannot change a hash.
OCCURRED_AT = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)

#: Tokens the rebuild module must never name: a clock reading, a generated identifier or an entropy
#: source would each make two rebuilds of the same prefix disagree (T21, plan section 6.3).
FORBIDDEN_PROJECTION_TOKENS = ("datetime", "now(", "uuid", "random")

#: Statement shapes the journal must never contain, because an event row is immutable once appended.
FORBIDDEN_JOURNAL_TOKENS = ("update(", "delete(", "UPDATE ", "DELETE ")


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Returns:
        The engine, yielded so its file and WAL sidecar are released afterwards.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=OCCURRED_AT.isoformat())
        )


def _seed_journey(
    engine: Engine, owner_id: str, journey_id: str, *, status: str = "active"
) -> None:
    """Insert one `journeys` row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
        status: Stored status. `uq_journeys_one_active` allows one active journey per owner, so a
            second journey of one owner is seeded as `archived`.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status=status,
                title="Backend interview sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=OCCURRED_AT.isoformat(),
                version=1,
            )
        )


def _scope(owner_id: str, journey_id: str | None = None) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.

    Returns:
        The immutable scope, always stating the journey explicitly.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _new_event(
    event_id: str,
    milestone: JourneyMilestone,
    payload: Mapping[str, object],
    *,
    aggregate_type: str,
    aggregate_id: str,
) -> NewEvent:
    """Build one journal entry for a test.

    Args:
        event_id: D-04 identifier the append will claim as its unique key.
        milestone: Documented workflow milestone the event records.
        payload: JSON-shaped payload the projection derives counters from.
        aggregate_type: Kind of aggregate the event is about.
        aggregate_id: Identifier of that aggregate.

    Returns:
        The entry, with aggregate version 1 and no operation run, which the schema permits.
    """
    return NewEvent(
        event_id=event_id,
        event_type=milestone,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=payload,
        aggregate_version=1,
    )


def _append_in_its_own_commit(engine: Engine, scope: Scope, event: NewEvent) -> JournalEvent:
    """Append one event through the repository's single write-transaction recipe.

    Args:
        engine: This test's engine.
        scope: Owner and journey the row is scoped to.
        event: Event to append.

    Returns:
        The stored event, with the `event_seq` SQLite assigned.
    """
    with write_transaction(engine) as connection:
        return append(connection, scope, event, occurred_at=OCCURRED_AT)


def _read(
    engine: Engine, scope: Scope, *, watermark: int | None = None
) -> tuple[JournalEvent, ...]:
    """Read one scope's committed events through the journal's deferred read transaction.

    Args:
        engine: This test's engine.
        scope: Owner and optional journey to read.
        watermark: Highest `event_seq` to return, or `None` for the whole scope.

    Returns:
        The scope's events in ascending `event_seq` order.
    """
    with read_transaction(engine) as connection:
        return read_events(connection, scope, watermark=watermark)


def _count(engine: Engine, statement: sa.Select[Any]) -> int:
    """Run one counting statement in a deferred read transaction.

    Args:
        engine: This test's engine.
        statement: Counting select to run.

    Returns:
        The single scalar count.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(statement).scalar_one())


def _event_count(engine: Engine) -> int:
    """Count every journal row, whoever owns it.

    Args:
        engine: This test's engine.

    Returns:
        The number of rows in `events`.
    """
    return _count(engine, sa.select(sa.func.count()).select_from(EVENTS))


def _distinct_event_count(engine: Engine) -> int:
    """Count the distinct `event_id` values in the journal.

    Args:
        engine: This test's engine.

    Returns:
        The number of distinct identifiers; equal to `_event_count` only while no event repeats.
    """
    return _count(engine, sa.select(sa.func.count(sa.distinct(EVENTS.c.event_id))))


def _source_of(module: ModuleType) -> str:
    """Read the source text of one imported module.

    Args:
        module: Imported module to read.

    Returns:
        The module's source, decoded as UTF-8.

    Notes:
        A source scan is the only way to assert a negative about code that no test executes: an
        unused clock import in the rebuild is invisible to a runtime assertion but visible here.
    """
    path = module.__file__
    assert path is not None, "an imported module always has a source file"
    return Path(path).read_text(encoding="utf-8")


def _seed_one_journey(engine: Engine) -> Scope:
    """Seed owner A with one journey and return the journey-scoped scope.

    Args:
        engine: This test's engine.

    Returns:
        The scope every seeded event belongs to.
    """
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A1)
    return _scope(OWNER_A, JOURNEY_A1)


def _append_plan_lesson_and_attempts(engine: Engine, scope: Scope) -> None:
    """Commit the four-event prefix the replay tests rebuild.

    Args:
        engine: This test's engine.
        scope: Journey-scoped scope of owner A.

    Notes:
        Four separate commits, so `event_seq` is 1 to 4 and a watermark can slice the history. The
        prefix covers all three milestones: an approved plan, one materialised lesson, and two
        submitted attempts on two different activities.
    """
    _append_in_its_own_commit(
        engine,
        scope,
        _new_event(
            EVENT_A_PLAN,
            JourneyMilestone.PLAN_APPROVED,
            {"plan_id": PLAN_A1},
            aggregate_type="plan",
            aggregate_id=PLAN_A1,
        ),
    )
    _append_in_its_own_commit(
        engine,
        scope,
        _new_event(
            EVENT_A_LESSON,
            JourneyMilestone.LESSON_MATERIALISED,
            {"activity_id": ACTIVITY_A1},
            aggregate_type="activity",
            aggregate_id=ACTIVITY_A1,
        ),
    )
    _append_in_its_own_commit(
        engine,
        scope,
        _new_event(
            EVENT_A_ATTEMPT_1,
            JourneyMilestone.ATTEMPT_SUBMITTED,
            {"activity_id": ACTIVITY_A1},
            aggregate_type="attempt",
            aggregate_id="attempt:0190f3a0-0000-7000-8000-000000000041",
        ),
    )
    _append_in_its_own_commit(
        engine,
        scope,
        _new_event(
            EVENT_A_ATTEMPT_2,
            JourneyMilestone.ATTEMPT_SUBMITTED,
            {"activity_id": ACTIVITY_A2},
            aggregate_type="attempt",
            aggregate_id="attempt:0190f3a0-0000-7000-8000-000000000042",
        ),
    )


def test_replaying_the_same_event_prefix_twice_yields_identical_state_and_hash(
    engine: Engine,
) -> None:
    """Two rebuilds of the same committed prefix agree exactly, including their hashes (T21)."""
    scope = _seed_one_journey(engine)
    _append_plan_lesson_and_attempts(engine, scope)

    first = Projection.rebuild(scope, _read(engine, scope))
    second = Projection.rebuild(scope, _read(engine, scope))

    assert first == second
    assert first.as_state() == second.as_state()
    assert first.content_hash == second.content_hash
    assert len(first.content_hash) == 64
    assert first.content_hash == first.content_hash.lower()
    assert first.status is JourneyMilestone.ATTEMPT_SUBMITTED
    assert first.approved_plan_id == PLAN_A1
    assert first.materials_by_activity == ((ACTIVITY_A1, 1),)
    assert first.attempts_by_activity == ((ACTIVITY_A1, 1), (ACTIVITY_A2, 1))
    assert first.events_applied == 4
    assert first.watermark == 4


def test_a_replayed_rebuild_appends_no_event_and_journals_no_duplicate(engine: Engine) -> None:
    """Rebuilding twice adds nothing to the journal and leaves every event identifier unique."""
    scope = _seed_one_journey(engine)
    _append_plan_lesson_and_attempts(engine, scope)
    before = _event_count(engine)

    Projection.rebuild(scope, _read(engine, scope))
    Projection.rebuild(scope, _read(engine, scope))

    assert _event_count(engine) == before == 4
    assert _distinct_event_count(engine) == _event_count(engine)


def test_a_rebuild_at_a_lower_watermark_ignores_the_later_events(engine: Engine) -> None:
    """A rebuild limited to the second event equals a rebuild of that shorter prefix."""
    scope = _seed_one_journey(engine)
    _append_plan_lesson_and_attempts(engine, scope)
    events = _read(engine, scope)
    watermark = events[1].event_seq

    limited = Projection.rebuild(scope, events, watermark=watermark)
    short_prefix = Projection.rebuild(scope, events[:2])

    assert limited == short_prefix
    assert limited.content_hash == short_prefix.content_hash
    assert limited.events_applied == 2
    assert limited.watermark == watermark
    assert limited.status is JourneyMilestone.LESSON_MATERIALISED
    assert limited.attempts_by_activity == ()


def test_a_longer_prefix_changes_only_the_fields_its_events_touch(engine: Engine) -> None:
    """Applying the attempt events changes the attempt counters and the status, nothing else."""
    scope = _seed_one_journey(engine)
    _append_plan_lesson_and_attempts(engine, scope)
    events = _read(engine, scope)

    before = Projection.rebuild(scope, events[:2])
    after = Projection.rebuild(scope, events)

    # Untouched by the two attempt events: the approved plan and the materialised lesson.
    assert before.approved_plan_id == after.approved_plan_id == PLAN_A1
    assert before.materials_by_activity == after.materials_by_activity == ((ACTIVITY_A1, 1),)
    # Touched by them: the status and the per-activity attempt counters.
    assert before.status is JourneyMilestone.LESSON_MATERIALISED
    assert after.status is JourneyMilestone.ATTEMPT_SUBMITTED
    assert before.attempts_by_activity == ()
    assert after.attempts_by_activity == ((ACTIVITY_A1, 1), (ACTIVITY_A2, 1))
    # Bookkeeping advances with the prefix, as the watermark contract requires.
    assert (before.events_applied, before.watermark) == (2, events[1].event_seq)
    assert (after.events_applied, after.watermark) == (4, events[3].event_seq)
    assert before.content_hash != after.content_hash


def test_a_foreign_scope_reads_no_events_and_the_rebuild_refuses_them(engine: Engine) -> None:
    """Scope is applied in SQL, and a hand-built foreign event cannot reach a projection."""
    scope = _seed_one_journey(engine)
    _append_plan_lesson_and_attempts(engine, scope)
    _seed_owner(engine, OWNER_B)

    assert _read(engine, _scope(OWNER_B, None)) == ()
    assert _read(engine, _scope(OWNER_B, JOURNEY_A1)) == ()
    with pytest.raises(ProjectionEventError):
        Projection.rebuild(_scope(OWNER_B, None), _read(engine, scope))
    with pytest.raises(ProjectionEventError):
        Projection.rebuild(_scope(OWNER_A, JOURNEY_A2), _read(engine, scope))


def test_reading_is_scoped_and_ordered_inside_the_statement(engine: Engine) -> None:
    """An owner read sees both journeys in sequence order and a journey read only its own."""
    owner_scope = _scope(OWNER_A, None)
    journey_scope = _seed_one_journey(engine)
    _seed_journey(engine, OWNER_A, JOURNEY_A2, status="archived")
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_B, JOURNEY_B1)
    second_journey_scope = _scope(OWNER_A, JOURNEY_A2)
    _append_plan_lesson_and_attempts(engine, journey_scope)
    _append_in_its_own_commit(
        engine,
        second_journey_scope,
        _new_event(
            EVENT_A2_LESSON,
            JourneyMilestone.LESSON_MATERIALISED,
            {"activity_id": ACTIVITY_A1},
            aggregate_type="activity",
            aggregate_id=ACTIVITY_A1,
        ),
    )
    _append_in_its_own_commit(
        engine,
        _scope(OWNER_B, JOURNEY_B1),
        _new_event(
            EVENT_B1_LESSON,
            JourneyMilestone.LESSON_MATERIALISED,
            {"activity_id": ACTIVITY_A2},
            aggregate_type="activity",
            aggregate_id=ACTIVITY_A2,
        ),
    )

    owner_events = _read(engine, owner_scope)
    a1_events = _read(engine, journey_scope)
    b1_events = _read(engine, _scope(OWNER_B, JOURNEY_B1))

    assert [event.event_id for event in owner_events] == [
        EVENT_A_PLAN,
        EVENT_A_LESSON,
        EVENT_A_ATTEMPT_1,
        EVENT_A_ATTEMPT_2,
        EVENT_A2_LESSON,
    ]
    assert [event.event_id for event in a1_events] == [
        EVENT_A_PLAN,
        EVENT_A_LESSON,
        EVENT_A_ATTEMPT_1,
        EVENT_A_ATTEMPT_2,
    ]
    assert [event.event_id for event in b1_events] == [EVENT_B1_LESSON]
    assert [event.event_seq for event in owner_events] == sorted(
        event.event_seq for event in owner_events
    )
    assert all(event.owner_id == OWNER_A for event in owner_events)
    assert all(event.journey_id == JOURNEY_A1 for event in a1_events)


def test_appending_outside_a_transaction_raises_and_writes_nothing(engine: Engine) -> None:
    """An append with no open transaction fails loudly instead of committing on its own."""
    scope = _seed_one_journey(engine)
    event = _new_event(
        EVENT_A_PLAN,
        JourneyMilestone.PLAN_APPROVED,
        {"plan_id": PLAN_A1},
        aggregate_type="plan",
        aggregate_id=PLAN_A1,
    )

    with engine.connect() as connection:
        with pytest.raises(AppendOutsideTransactionError) as on_fresh_connection:
            append(connection, scope, event, occurred_at=OCCURRED_AT)
    with read_transaction(engine) as connection:
        with pytest.raises(AppendOutsideTransactionError):
            append(connection, scope, event, occurred_at=OCCURRED_AT)

    assert "store.write_transaction" in str(on_fresh_connection.value)
    assert _event_count(engine) == 0
    assert _read(engine, scope) == ()


def test_appending_the_same_event_id_twice_raises_and_keeps_one_row(engine: Engine) -> None:
    """A repeated logical event fails loudly; the journal keeps the row it already held."""
    scope = _seed_one_journey(engine)
    event = _new_event(
        EVENT_A_PLAN,
        JourneyMilestone.PLAN_APPROVED,
        {"plan_id": PLAN_A1},
        aggregate_type="plan",
        aggregate_id=PLAN_A1,
    )
    first = _append_in_its_own_commit(engine, scope, event)

    with pytest.raises(DuplicateEventFailure) as duplicate:
        _append_in_its_own_commit(engine, scope, event)

    assert str(duplicate.value.code) == "IDEMPOTENCY_CONFLICT"
    assert dict(duplicate.value.details) == {"record_id": EVENT_A_PLAN}
    assert duplicate.value.retryable is False
    assert _event_count(engine) == 1
    assert _distinct_event_count(engine) == 1
    assert _read(engine, scope) == (first,)


def test_the_journal_has_no_mutation_path_and_the_rebuild_reads_no_clock() -> None:
    """Neither module names a statement that mutates a row or a source of nondeterminism."""
    journal_source = _source_of(journal_module)
    projection_source = _source_of(projection_module)

    assert [token for token in FORBIDDEN_JOURNAL_TOKENS if token in journal_source] == []
    assert [token for token in FORBIDDEN_PROJECTION_TOKENS if token in projection_source] == []
