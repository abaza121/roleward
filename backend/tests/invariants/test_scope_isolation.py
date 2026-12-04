"""Two-actor isolation at every scoped boundary: records, lists, journeys, journal, runs, keys.

T22 covers every one of them (plan section 15).

There is one synthetic principal per side (`owner:a`, `owner:b`), each with a journey, and every row
is written through the real commit path so the journal, operation runs and idempotency rows exist
exactly as an operation would create them. The central assertion is indistinguishability: a lookup
of owner A's exact identifier in owner B's scope must produce the *same* typed failure as a lookup
of an identifier that never existed, compared as canonical bytes over code, message, `details`,
`retryable` and exception class, so a different `details` key set or a leaked version number fails
the test.

Boundaries covered (plan section 6.6, ADR-004 "No existence oracle" and "Versioning, idempotency and
isolation"):

* `RecordStore.read`, including an exact historical version;
* `RecordStore.list`, which returns an empty tuple for a foreign or unknown journey rather than a
  filtered count or a pagination hint;
* the `journeys` read model, owner-scoped and journey-bound;
* `RecordStore.put` and `commit` for the update path, and `commit` for the create path;
* the journal read: a foreign scope receives no row, and interleaved `event_seq` values never leak a
  foreign row or change the scope's projection;
* appending a foreign `event_id` (C3's global unique index) fails with a typed conflict that names
  only the caller's own input, never the owner, the payload or the row;
* operation runs: a foreign `run_id` must be `NOT_FOUND` for both `commit` and `record_failed_run`;
* idempotency keys: the same key *string* in another owner's scope is a new key with its own
  receipt, never a replay of the other owner's row;
* no scoped surface exposes a deletion path at I0, so "cannot delete a foreign row" is a structural
  property rather than an untested claim (S6-03 builds deletion);
* a failure observed by owner B names no foreign row and carries no CV line, prompt, source excerpt
  or credential-shaped string.

Databases are real migrated files copied from the session template (`tests/conftest.py`), never a
shared or in-memory database, so every statement runs with WAL, the busy timeout and foreign keys
exactly as in the demo deployment.
"""

from __future__ import annotations

import inspect
import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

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
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.journal import (
    DuplicateEventFailure,
    JournalEvent,
    read_events,
)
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
from roleward.engine.contracts.journey import JourneyMode
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordStore,
    RecordType,
    canonical_json_bytes,
)
from roleward.engine.runtime.errors import D06_ERROR_DETAIL_KEYS, RolewardError
from roleward.engine.runtime.projection import JourneyMilestone, Projection

#: The two synthetic principals; neither may see or replay the other's rows.
OWNER_A = "owner:a"
OWNER_B = "owner:b"

#: Journeys, one per principal.
JOURNEY_A = "journey:0190f3a0-0000-7000-8000-0000000000a1"
JOURNEY_B = "journey:0190f3a0-0000-7000-8000-0000000000b1"

#: Records, one profile per principal and one plan per principal's event.
PROFILE_A = "profile:0190f3a0-0000-7000-8000-0000000000a2"
PROFILE_B = "profile:0190f3a0-0000-7000-8000-0000000000b2"
PLAN_A = "plan:0190f3a0-0000-7000-8000-0000000000a3"
PLAN_B = "plan:0190f3a0-0000-7000-8000-0000000000b3"

#: A fresh record identifier that no commit has written, used by the failing-write tests.
FRESH_RECORD = "profile:0190f3a0-0000-7000-8000-0000000000b8"

#: Identifiers that were never created, the unknown half of every comparison.
UNKNOWN_RECORD = "profile:0190f3a0-0000-7000-8000-0000000000ff"
UNKNOWN_JOURNEY = "journey:0190f3a0-0000-7000-8000-0000000000fe"

#: Journal events, interleaved between the two owners by the seeding order.
EVENT_A1 = "event:0190f3a0-0000-7000-8000-0000000000a4"
EVENT_B1 = "event:0190f3a0-0000-7000-8000-0000000000b4"
EVENT_A2 = "event:0190f3a0-0000-7000-8000-0000000000a5"
EVENT_B2 = "event:0190f3a0-0000-7000-8000-0000000000b5"

#: A fresh event identifier that no commit has journaled.
FRESH_EVENT = "event:0190f3a0-0000-7000-8000-0000000000b9"

#: Operation runs, one per commit, plus one used only by the foreign-run tests.
RUN_A1 = "run:0190f3a0-0000-7000-8000-0000000000a6"
RUN_A2 = "run:0190f3a0-0000-7000-8000-0000000000a7"
RUN_B1 = "run:0190f3a0-0000-7000-8000-0000000000b6"
RUN_B2 = "run:0190f3a0-0000-7000-8000-0000000000b7"
RUN_B_FRESH = "run:0190f3a0-0000-7000-8000-0000000000ba"

#: Idempotency keys; `SHARED_KEY` is deliberately reused as a string by both owners.
KEY_A1 = "key-a-1"
KEY_A2 = "key-a-2"
KEY_B1 = "key-b-1"
KEY_B2 = "key-b-2"
SHARED_KEY = "shared-request-key"

#: The registered operation name every probe change set commits under.
OPERATION = "describe_contracts"

#: Fixed timestamps: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
SECOND_TIME = datetime(2026, 12, 4, 10, 30, tzinfo=UTC)
LATER_TIME = datetime(2026, 12, 4, 11, 30, tzinfo=UTC)

#: Content that must never appear in a failure owner B observes.
CV_LINE: Final[str] = "Senior Consultant at Northwind; led the payments migration for 40 engineers."
PROMPT: Final[str] = "You are a ruthless interviewer. Grade the attached candidate transcript."
SOURCE_EXCERPT: Final[str] = (
    "Well-architected systems tolerate partial failure; see the reliability chapter."
)
CREDENTIAL: Final[str] = "sk-live-51H8xQ2eZvKYlo2C9f3d4e5a6b7c8d9e"
CONTENT_FRAGMENTS: Final[tuple[str, ...]] = (CV_LINE, PROMPT, SOURCE_EXCERPT, CREDENTIAL)

#: Names no scoped surface may expose while deletion is still S6-03's task.
FORBIDDEN_REMOVAL_NAMES: Final[frozenset[str]] = frozenset(
    {"delete", "delete_record", "drop", "erase", "purge", "remove"}
)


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
    """Build the real commit path on this test's engine.

    Args:
        engine: This test's engine.

    Returns:
        A committer with no state of its own.
    """
    return SqliteCommitter(engine)


@pytest.fixture()
def store(engine: Engine) -> SqliteRecordStore:
    """Build the record store the scoped reads are asserted through.

    Args:
        engine: This test's engine.

    Returns:
        A store with no state of its own.
    """
    return SqliteRecordStore(engine)


@pytest.fixture()
def principals(engine: Engine) -> None:
    """Insert the two principals and one journey each, the anchors every scoped row needs.

    Args:
        engine: This test's engine.

    Notes:
        No record, event or run is written here: a test that needs a specific commit order builds
        its own, and `actors` uses this fixture to write the standard interleaved history.
    """
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)


@dataclass(frozen=True, slots=True)
class TwoActors:
    """The committed history both owners share, so a test can compare receipts and journals.

    Attributes:
        engine: The database the history was written to.
        store: Record store over the same engine.
        committer: Commit path over the same engine.
        receipts: Commit receipts keyed by step: `a1`, `b1`, `a2`, `b2`, in commit order.
    """

    engine: Engine
    store: SqliteRecordStore
    committer: SqliteCommitter
    receipts: Mapping[str, CommitReceipt]


@pytest.fixture()
def actors(principals: None, engine: Engine, committer: SqliteCommitter) -> TwoActors:
    """Commit an interleaved A/B history through the real commit path.

    Args:
        principals: Seeds both owners and their journeys.
        engine: This test's engine.
        committer: Commit path the history is written through.

    Returns:
        The two actors' history with one receipt per commit. The order `A1, B1, A2, B2` makes the
        journal's `event_seq` values interleave, which is what the ordering tests need.
    """
    receipts = {
        "a1": _commit(
            committer,
            Scope(owner_id=OWNER_A, journey_id=JOURNEY_A),
            run_id=RUN_A1,
            record_id=PROFILE_A,
            event_id=EVENT_A1,
            plan_id=PLAN_A,
            version=1,
            committed_at=COMMIT_TIME,
            idempotency_key=KEY_A1,
        ),
        "b1": _commit(
            committer,
            Scope(owner_id=OWNER_B, journey_id=JOURNEY_B),
            run_id=RUN_B1,
            record_id=PROFILE_B,
            event_id=EVENT_B1,
            plan_id=PLAN_B,
            version=1,
            committed_at=COMMIT_TIME,
            idempotency_key=KEY_B1,
        ),
        "a2": _commit(
            committer,
            Scope(owner_id=OWNER_A, journey_id=JOURNEY_A),
            run_id=RUN_A2,
            record_id=PROFILE_A,
            event_id=EVENT_A2,
            plan_id=PLAN_A,
            version=2,
            committed_at=SECOND_TIME,
            idempotency_key=KEY_A2,
        ),
        "b2": _commit(
            committer,
            Scope(owner_id=OWNER_B, journey_id=JOURNEY_B),
            run_id=RUN_B2,
            record_id=PROFILE_B,
            event_id=EVENT_B2,
            plan_id=PLAN_B,
            version=2,
            committed_at=SECOND_TIME,
            idempotency_key=KEY_B2,
        ),
    }
    return TwoActors(
        engine=engine, store=SqliteRecordStore(engine), committer=committer, receipts=receipts
    )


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


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one `journeys` read-model row for an owner that already exists.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode=JourneyMode.INTERVIEW_SPRINT.value,
                status="active",
                title="Synthetic isolation journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _run(run_id: str, operation: str = OPERATION) -> OperationRun:
    """Build one operation-run provenance with fixed timestamps.

    Args:
        run_id: Run identifier of this attempt.
        operation: Registered operation name the run is recorded under.

    Returns:
        Provenance that cannot make a request hash depend on the wall clock.
    """
    return OperationRun(
        run_id=run_id,
        operation=operation,
        started_at=COMMIT_TIME,
        finished_at=SECOND_TIME,
        duration_ms=61_000,
        prompt_version="v1",
        model="scripted-gateway-v1",
        policy_version="policy-v1",
        usage=None,
        trace_ref="trace-isolation-probe",
    )


def _profile(record_id: str, version: int, reviewed_at: datetime) -> CandidateProfileVersion:
    """Build one reviewed-profile payload at a given record version.

    Args:
        record_id: Profile identifier the payload names.
        version: Record version the payload records, kept equal to the committed version.
        reviewed_at: Review timestamp that makes two versions differ.

    Returns:
        A reviewed baseline with no claims, which the contract permits.
    """
    return CandidateProfileVersion(id=record_id, version=version, reviewed_at=reviewed_at)


def _commit(
    committer: SqliteCommitter,
    scope: Scope,
    *,
    run_id: str,
    record_id: str,
    event_id: str,
    plan_id: str,
    version: int,
    committed_at: datetime,
    idempotency_key: str,
    event_payload: Mapping[str, object] | None = None,
) -> CommitReceipt:
    """Commit one profile version plus one plan-approval event through the real commit path.

    Args:
        committer: Commit path to write through.
        scope: Owner and journey the change belongs to.
        run_id: Run identifier of this attempt.
        record_id: Profile record to create or supersede.
        event_id: Event identifier to append.
        plan_id: Plan identifier the record and the event describe.
        version: Profile version to write; `1` asserts the record does not exist yet.
        committed_at: Commit timestamp, so the payload and the row agree.
        idempotency_key: Replay key of this request.
        event_payload: Event payload, or `None` for the canonical `{"plan_id": ...}` shape.

    Returns:
        The receipt the commit path returned.
    """
    payload = {"plan_id": plan_id} if event_payload is None else event_payload
    return committer.commit(
        scope,
        ChangeSet(
            run=_run(run_id),
            records=(
                RecordChange(
                    record_id=record_id,
                    payload=_profile(record_id, version, committed_at),
                ),
            ),
            events=(
                EventChange(
                    event_id=event_id,
                    event_type=JourneyMilestone.PLAN_APPROVED,
                    aggregate_type="plan",
                    aggregate_id=plan_id,
                    payload=payload,
                    aggregate_version=version,
                ),
            ),
        ),
        {record_id: None if version == 1 else version - 1},
        idempotency_key,
    )


def _scope(owner_id: str, journey_id: str | None = None) -> Scope:
    """Build one authorisation scope with the journey stated explicitly.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.

    Returns:
        The immutable scope.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _error_document(error: RolewardError | DuplicateEventFailure) -> dict[str, object]:
    """Reduce one typed failure to the payload a caller or the transport could observe.

    Args:
        error: Failure raised by a scoped surface; both the `RolewardError` families and the
            journal's conflict failure expose the same four fields.

    Returns:
        The closed code, safe message, details and retryability, as a JSON-shaped mapping.
    """
    return {
        "code": error.code.value,
        "message": error.message,
        "details": dict(error.details),
        "retryable": error.retryable,
    }


def _serialised(error: RolewardError | DuplicateEventFailure) -> bytes:
    """Render one failure as the canonical bytes two failures must match for indistinguishability.

    Args:
        error: Failure to render.

    Returns:
        C2's canonical JSON encoding of the payload, so equality means every code, message, detail
        and flag is equal and a different `details` key set or leaked version fails the comparison.
    """
    return canonical_json_bytes(_error_document(error))


def _read_events(
    engine: Engine, scope: Scope, *, watermark: int | None = None
) -> tuple[JournalEvent, ...]:
    """Read one scope's journal through a deferred transaction, as an application would.

    Args:
        engine: This test's engine.
        scope: Owner and optional journey to read.
        watermark: Highest `event_seq` to read, or `None` for the whole journal in scope.

    Returns:
        The events the journal returned, in `event_seq` order.
    """
    with read_transaction(engine) as connection:
        return read_events(connection, scope, watermark=watermark)


def _record_rows(engine: Engine, record_id: str) -> list[tuple[int, str]]:
    """Read one record's stored versions and owners straight from the table.

    Args:
        engine: This test's engine.
        record_id: Record to inspect, whoever owns it.

    Returns:
        `(version, owner_id)` pairs in version order, so a test can prove a rejected write left the
        row exactly as it was.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(RECORDS.c.version, RECORDS.c.owner_id)
            .where(RECORDS.c.record_id == record_id)
            .order_by(RECORDS.c.version)
        ).all()
    return [(row[0], row[1]) for row in rows]


def _counts(engine: Engine) -> dict[str, int]:
    """Count every row of the tables a commit touches.

    Args:
        engine: This test's engine.

    Returns:
        Table name to row count, so a rejected or failed commit can be proven to have written
        nothing at all.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: connection.execute(
                sa.select(sa.func.count()).select_from(table)
            ).scalar_one()
            for table in (RECORDS, EVENTS, IDEMPOTENCY_KEYS, OPERATION_RUNS)
        }


def _receipts(engine: Engine) -> list[tuple[str, str, str, str]]:
    """Read every idempotency row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        `(owner_id, operation, key, run_id)` tuples, so a test can prove which keys were stored and
        whose receipt each one names.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(
                IDEMPOTENCY_KEYS.c.owner_id,
                IDEMPOTENCY_KEYS.c.operation,
                IDEMPOTENCY_KEYS.c.key,
                IDEMPOTENCY_KEYS.c.run_id,
            ).order_by(IDEMPOTENCY_KEYS.c.owner_id, IDEMPOTENCY_KEYS.c.key)
        ).all()
    return [(row[0], row[1], row[2], row[3]) for row in rows]


def _assert_absent_from_payload(
    error: RolewardError | DuplicateEventFailure, *, supplied: tuple[str, ...] = ()
) -> None:
    """Fail if a failure payload carries content or names the other actor's rows.

    Args:
        error: Failure owner B observed.
        supplied: Identifiers the caller itself put in the request. Echoing one of those back is not
            a leak — the caller already knew it — and the journal's duplicate failure does exactly
            that, so those values are exempt from the foreign-identifier check.

    Raises:
        AssertionError: If a content fragment or one of owner A's identifiers appears in the
            canonical payload, or a detail key is outside the D-06 allowlist.
    """
    text = _serialised(error).decode("utf-8")
    for fragment in CONTENT_FRAGMENTS:
        assert fragment not in text, f"the failure carried {fragment!r}"
    for identifier in (OWNER_A, PROFILE_A, PLAN_A, EVENT_A1, RUN_A1):
        if identifier in supplied:
            continue
        assert identifier not in text, f"the failure named the foreign identifier {identifier!r}"
    assert set(error.details) <= D06_ERROR_DETAIL_KEYS


def _foreign_and_unknown_not_found(
    store: SqliteRecordStore,
) -> tuple[NotFoundFailure, NotFoundFailure]:
    """Raise one foreign-identifier and one unknown-identifier read failure.

    Args:
        store: Store to read through, with both actors already seeded.

    Returns:
        The two failures, so a caller can prove their payloads are identical.
    """
    with pytest.raises(NotFoundFailure) as foreign:
        store.read(_scope(OWNER_B), PROFILE_A)
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(_scope(OWNER_B), UNKNOWN_RECORD)
    return foreign.value, unknown.value


def test_a_foreign_record_read_is_byte_for_byte_the_unknown_read(
    actors: TwoActors,
) -> None:
    """T22 records: reading owner A's profile as owner B equals reading a random unknown ID."""
    foreign, unknown = _foreign_and_unknown_not_found(actors.store)

    assert type(foreign) is type(unknown) is NotFoundFailure
    assert _serialised(foreign) == _serialised(unknown)
    assert foreign.code is unknown.code is ErrorCode.NOT_FOUND
    assert dict(foreign.details) == dict(unknown.details) == {}
    assert foreign.retryable is unknown.retryable is False
    _assert_absent_from_payload(foreign)


def test_a_foreign_historical_version_is_byte_for_byte_the_unknown_version(
    actors: TwoActors,
) -> None:
    """T22 records: an exact historical version of a foreign record is indistinguishable too."""
    with pytest.raises(NotFoundFailure) as foreign:
        actors.store.read(_scope(OWNER_B), PROFILE_A, 1)
    with pytest.raises(NotFoundFailure) as unknown:
        actors.store.read(_scope(OWNER_B), UNKNOWN_RECORD, 1)

    assert _serialised(foreign.value) == _serialised(unknown.value)
    assert dict(foreign.value.details) == {}


def test_a_foreign_record_update_fails_like_an_unknown_one_and_writes_nothing(
    actors: TwoActors,
) -> None:
    """T22 records: an update aimed at a foreign record is the stale failure an unknown ID gets."""
    before_rows = _record_rows(actors.engine, PROFILE_A)
    before_counts = _counts(actors.engine)
    store_scope = _scope(OWNER_B)
    payload = _profile(PROFILE_A, 3, LATER_TIME)

    with pytest.raises(ConflictFailure) as foreign_store:
        actors.store.put(store_scope, PROFILE_A, payload, created_at=LATER_TIME, expected_version=2)
    with pytest.raises(ConflictFailure) as unknown_store:
        actors.store.put(
            store_scope, UNKNOWN_RECORD, payload, created_at=LATER_TIME, expected_version=2
        )
    with pytest.raises(ConflictFailure) as foreign_commit:
        actors.committer.commit(
            store_scope,
            ChangeSet(
                run=_run(RUN_B_FRESH),
                records=(RecordChange(record_id=PROFILE_A, payload=payload),),
            ),
            {PROFILE_A: 2},
            "key-b-update",
        )
    with pytest.raises(ConflictFailure) as unknown_commit:
        actors.committer.commit(
            store_scope,
            ChangeSet(
                run=_run("run:0190f3a0-0000-7000-8000-0000000000bb"),
                records=(RecordChange(record_id=UNKNOWN_RECORD, payload=payload),),
            ),
            {UNKNOWN_RECORD: 2},
            "key-b-update-unknown",
        )

    assert _serialised(foreign_store.value) == _serialised(unknown_store.value)
    assert _serialised(foreign_commit.value) == _serialised(unknown_commit.value)
    assert dict(foreign_store.value.details) == {"expected_version": 2, "actual_version": 0}
    assert _record_rows(actors.engine, PROFILE_A) == before_rows
    assert _counts(actors.engine) == before_counts
    assert [receipt.run_id for receipt in actors.receipts.values()] == [
        RUN_A1,
        RUN_B1,
        RUN_A2,
        RUN_B2,
    ]


def test_a_foreign_record_create_is_the_same_not_found_a_foreign_read_raises(
    actors: TwoActors,
) -> None:
    """T22 records: claiming a foreign identifier on create is the same failure as reading one."""
    before_counts = _counts(actors.engine)
    foreign_read, _unknown = _foreign_and_unknown_not_found(actors.store)
    payload = _profile(PROFILE_A, 1, LATER_TIME)

    with pytest.raises(NotFoundFailure) as foreign_put:
        actors.store.put(
            _scope(OWNER_B), PROFILE_A, payload, created_at=LATER_TIME, expected_version=None
        )
    with pytest.raises(NotFoundFailure) as foreign_commit:
        actors.committer.commit(
            _scope(OWNER_B),
            ChangeSet(
                run=_run(RUN_B_FRESH),
                records=(RecordChange(record_id=PROFILE_A, payload=payload),),
            ),
            {PROFILE_A: None},
            "key-b-create",
        )

    assert _serialised(foreign_put.value) == _serialised(foreign_read)
    assert _serialised(foreign_commit.value) == _serialised(foreign_read)
    assert _counts(actors.engine) == before_counts
    _assert_absent_from_payload(foreign_put.value)


def test_every_scoped_lookup_answers_the_identical_not_found_payload(actors: TwoActors) -> None:
    """T22 records and journeys: every scoped miss shares one payload, not one per surface."""
    foreign_read, unknown = _foreign_and_unknown_not_found(actors.store)
    payload = _profile(FRESH_RECORD, 2, LATER_TIME)
    observed: list[RolewardError] = []

    def capture(action: object) -> None:
        """Run one failing lookup and collect the typed failure it raised.

        Args:
            action: Zero-argument callable that must raise `NotFoundFailure`.
        """
        assert callable(action)
        with pytest.raises(NotFoundFailure) as caught:
            action()
        observed.append(caught.value)

    capture(lambda: actors.store.read(_scope(OWNER_B), PROFILE_A, 2))
    capture(lambda: actors.store.read_journey(_scope(OWNER_B), JOURNEY_A))
    capture(lambda: actors.store.read_journey(_scope(OWNER_B, JOURNEY_B), JOURNEY_A))
    capture(
        lambda: actors.store.put(
            _scope(OWNER_B, JOURNEY_A),
            FRESH_RECORD,
            payload,
            created_at=LATER_TIME,
            expected_version=None,
        )
    )
    capture(
        lambda: actors.committer.commit(
            _scope(OWNER_B, JOURNEY_A),
            ChangeSet(
                run=_run(RUN_B_FRESH),
                records=(RecordChange(record_id=FRESH_RECORD, payload=payload),),
            ),
            {FRESH_RECORD: None},
            "key-b-cross-journey",
        )
    )

    assert len(observed) == 5
    for failure in observed:
        assert _serialised(failure) == _serialised(unknown)
        assert type(failure) is type(foreign_read)
        _assert_absent_from_payload(failure)


def test_a_foreign_scope_lists_nothing_rather_than_a_count_or_a_page(actors: TwoActors) -> None:
    """T22 lists: a foreign or unknown journey lists as an empty tuple, with no count or page."""
    foreign_journey = actors.store.list(_scope(OWNER_B, JOURNEY_A), RecordType.PROFILE)
    unknown_journey = actors.store.list(_scope(OWNER_B, UNKNOWN_JOURNEY), RecordType.PROFILE)
    owned = actors.store.list(_scope(OWNER_B, JOURNEY_B), RecordType.PROFILE)
    foreign_owner = actors.store.list(_scope(OWNER_A, JOURNEY_A), RecordType.PROFILE)

    assert foreign_journey == unknown_journey == ()
    assert isinstance(foreign_journey, tuple)
    assert canonical_json_bytes(list(foreign_journey)) == b"[]"
    assert not hasattr(foreign_journey, "total")
    assert [record.record_id for record in owned] == [PROFILE_B]
    assert [record.record_id for record in foreign_owner] == [PROFILE_A]
    listed = json.dumps([record.record_id for record in owned])
    assert listed == json.dumps([PROFILE_B])
    assert all(fragment not in listed for fragment in CONTENT_FRAGMENTS)

    # An empty list is also what a scope sees when it lists a record type it holds none of, so the
    # foreign case cannot be told apart from "nothing of this kind here" either.
    assert actors.store.list(_scope(OWNER_B), RecordType.JOURNEY) == ()


def test_a_foreign_journey_read_is_the_unknown_journey_read(actors: TwoActors) -> None:
    """T22 journeys: the typed read model answers a foreign journey exactly like an unknown one."""
    with pytest.raises(NotFoundFailure) as foreign:
        actors.store.read_journey(_scope(OWNER_B), JOURNEY_A)
    with pytest.raises(NotFoundFailure) as unknown:
        actors.store.read_journey(_scope(OWNER_B), UNKNOWN_JOURNEY)
    with pytest.raises(NotFoundFailure) as foreign_bound:
        actors.store.read_journey(_scope(OWNER_B, JOURNEY_B), JOURNEY_A)

    assert _serialised(foreign.value) == _serialised(unknown.value)
    assert _serialised(foreign_bound.value) == _serialised(unknown.value)
    assert actors.store.read_journey(_scope(OWNER_B), JOURNEY_B).owner_id == OWNER_B


def test_the_journal_read_returns_only_the_scopes_events_in_order(actors: TwoActors) -> None:
    """T22 journal: a foreign scope reads no row, and interleaved sequences leak none either."""
    events_a = _read_events(actors.engine, _scope(OWNER_A))
    events_b = _read_events(actors.engine, _scope(OWNER_B))
    journey_b = _read_events(actors.engine, _scope(OWNER_B, JOURNEY_B))
    foreign_journey = _read_events(actors.engine, _scope(OWNER_B, JOURNEY_A))

    assert [event.event_id for event in events_a] == [EVENT_A1, EVENT_A2]
    assert [event.event_id for event in events_b] == [EVENT_B1, EVENT_B2]
    assert [(event.event_id, event.journey_id) for event in journey_b] == [
        (EVENT_B1, JOURNEY_B),
        (EVENT_B2, JOURNEY_B),
    ]
    assert foreign_journey == ()
    sequences_a = [event.event_seq for event in events_a]
    sequences_b = [event.event_seq for event in events_b]
    assert sequences_b == sorted(sequences_b)
    assert sorted(sequences_a + sequences_b) == [1, 2, 3, 4]
    # Owner A's first event sits *below* owner B's first one, so the watermark case is real rather
    # than vacuous: B's read at a foreign sequence returns nothing and raises nothing.
    assert sequences_a[0] < sequences_b[0]
    assert _read_events(actors.engine, _scope(OWNER_B), watermark=sequences_a[0]) == ()
    assert [
        event.event_id for event in _read_events(actors.engine, _scope(OWNER_B), watermark=1)
    ] == []


def test_foreign_events_in_the_same_sequence_range_do_not_change_the_scopes_projection(
    principals: None, engine: Engine, committer: SqliteCommitter
) -> None:
    """T22 journal: owner A's interleaved events never enter owner B's derived state or its hash."""
    _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A1,
        record_id=PROFILE_A,
        event_id=EVENT_A1,
        plan_id=PLAN_A,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=KEY_A1,
    )
    _commit(
        committer,
        _scope(OWNER_B, JOURNEY_B),
        run_id=RUN_B1,
        record_id=PROFILE_B,
        event_id=EVENT_B1,
        plan_id=PLAN_B,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=KEY_B1,
    )
    first_b = Projection.rebuild(_scope(OWNER_B), _read_events(engine, _scope(OWNER_B)))

    _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A2,
        record_id=PROFILE_A,
        event_id=EVENT_A2,
        plan_id=PLAN_A,
        version=2,
        committed_at=SECOND_TIME,
        idempotency_key=KEY_A2,
    )
    after_foreign = Projection.rebuild(_scope(OWNER_B), _read_events(engine, _scope(OWNER_B)))

    assert after_foreign == first_b
    assert after_foreign.content_hash == first_b.content_hash
    assert after_foreign.events_applied == 1
    assert after_foreign.approved_plan_id == PLAN_B
    assert first_b.approved_plan_id != PLAN_A

    _commit(
        committer,
        _scope(OWNER_B, JOURNEY_B),
        run_id=RUN_B2,
        record_id=PROFILE_B,
        event_id=EVENT_B2,
        plan_id=PLAN_B,
        version=2,
        committed_at=SECOND_TIME,
        idempotency_key=KEY_B2,
    )
    after_own = Projection.rebuild(_scope(OWNER_B), _read_events(engine, _scope(OWNER_B)))

    assert after_own.events_applied == 2
    assert after_own.content_hash != after_foreign.content_hash


def test_appending_a_foreign_event_identifier_reveals_neither_owner_nor_payload(
    actors: TwoActors,
) -> None:
    """T22 journal: C3's global `event_id` index refuses a foreign ID with only the caller's input.

    The refusal is deliberately the same one a caller gets for its own already-journaled identifier,
    because the index is global. It confirms that the identifier is taken — the caller already knew
    the identifier it sent — and reveals no owner, no payload and no row. Nothing else is written.
    """
    before_counts = _counts(actors.engine)
    before_rows = _record_rows(actors.engine, PROFILE_B)
    payload = _profile(FRESH_RECORD, 2, LATER_TIME)

    with pytest.raises(DuplicateEventFailure) as foreign_event:
        actors.committer.commit(
            _scope(OWNER_B),
            ChangeSet(
                run=_run(RUN_B_FRESH),
                records=(RecordChange(record_id=FRESH_RECORD, payload=payload),),
                events=(
                    EventChange(
                        event_id=EVENT_A1,
                        event_type=JourneyMilestone.PLAN_APPROVED,
                        aggregate_type="plan",
                        aggregate_id=PLAN_A,
                        payload={"plan_id": PLAN_A, "excerpt": SOURCE_EXCERPT},
                        aggregate_version=2,
                    ),
                ),
            ),
            {FRESH_RECORD: None},
            "key-b-foreign-event",
        )
    with pytest.raises(DuplicateEventFailure) as own_event:
        actors.committer.commit(
            _scope(OWNER_B),
            ChangeSet(
                run=_run(RUN_B_FRESH),
                records=(RecordChange(record_id=FRESH_RECORD, payload=payload),),
                events=(
                    EventChange(
                        event_id=EVENT_B2,
                        event_type=JourneyMilestone.PLAN_APPROVED,
                        aggregate_type="plan",
                        aggregate_id=PLAN_B,
                        payload={"plan_id": PLAN_B},
                        aggregate_version=2,
                    ),
                ),
            ),
            {FRESH_RECORD: None},
            "key-b-own-event",
        )

    # The two refusals are the same failure with the same shape. The only value that may differ is
    # the identifier the caller itself sent, which the caller already knew; a foreign owner, payload
    # or row never appears.
    assert type(foreign_event.value) is type(own_event.value) is DuplicateEventFailure
    assert foreign_event.value.code is own_event.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert foreign_event.value.message == own_event.value.message
    assert foreign_event.value.retryable is own_event.value.retryable is False
    assert set(foreign_event.value.details) == set(own_event.value.details) == {"record_id"}
    assert dict(foreign_event.value.details) == {"record_id": EVENT_A1}
    assert dict(own_event.value.details) == {"record_id": EVENT_B2}
    assert _serialised(foreign_event.value).replace(EVENT_A1.encode(), b"<supplied>") == (
        _serialised(own_event.value).replace(EVENT_B2.encode(), b"<supplied>")
    )
    _assert_absent_from_payload(foreign_event.value, supplied=(EVENT_A1,))
    assert "plan:" not in _serialised(foreign_event.value).decode("utf-8")
    assert _counts(actors.engine) == before_counts
    assert _record_rows(actors.engine, PROFILE_B) == before_rows


def test_reusing_a_foreign_idempotency_key_string_is_a_new_key_in_the_callers_scope(
    principals: None, engine: Engine, committer: SqliteCommitter
) -> None:
    """T22 idempotency: a key string in another owner's scope is a new key, never a replay."""
    receipt_a = _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A1,
        record_id=PROFILE_A,
        event_id=EVENT_A1,
        plan_id=PLAN_A,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=SHARED_KEY,
    )
    receipt_b = _commit(
        committer,
        _scope(OWNER_B, JOURNEY_B),
        run_id=RUN_B1,
        record_id=PROFILE_B,
        event_id=EVENT_B1,
        plan_id=PLAN_B,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=SHARED_KEY,
    )
    # A retry mints a new run identifier; the request hash excludes it, so the stored receipt
    # replays. The event and record identifiers stay the ones the first request used.
    replay_a = _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A2,
        record_id=PROFILE_A,
        event_id=EVENT_A1,
        plan_id=PLAN_A,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=SHARED_KEY,
    )
    replay_b = _commit(
        committer,
        _scope(OWNER_B, JOURNEY_B),
        run_id=RUN_B2,
        record_id=PROFILE_B,
        event_id=EVENT_B1,
        plan_id=PLAN_B,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=SHARED_KEY,
    )

    assert receipt_b.run_id == RUN_B1
    assert receipt_b != receipt_a
    assert receipt_b.record_versions == {PROFILE_B: 1}
    assert receipt_b.event_ids == (EVENT_B1,)
    assert replay_a == receipt_a
    assert replay_b == receipt_b
    assert _receipts(engine) == [
        (OWNER_A, OPERATION, SHARED_KEY, RUN_A1),
        (OWNER_B, OPERATION, SHARED_KEY, RUN_B1),
    ]
    # Neither owner's receipt can be produced from the other's journal or record set.
    assert receipt_a.record_versions == {PROFILE_A: 1}
    assert set(receipt_a.event_ids).isdisjoint(receipt_b.event_ids)


def test_a_foreign_run_identifier_is_not_found(
    principals: None, engine: Engine, committer: SqliteCommitter
) -> None:
    """T22 operation runs: a run identifier minted for owner A is NOT_FOUND for owner B.

    Notes:
        C5 found this boundary leaking and C4's run-row insert now translates it. Before the fix,
        owner B reusing owner A's exact `run_id` escaped as `sqlalchemy.exc.IntegrityError`
        ("UNIQUE constraint failed: operation_runs.run_id"): an existence oracle across owners and a
        driver message at the client boundary (D-06 rule 3). The fix is in
        `adapters/persistence/sqlite/commit.py` because the collision is written there; this test is
        its regression proof.
    """
    receipt_a = _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A1,
        record_id=PROFILE_A,
        event_id=EVENT_A1,
        plan_id=PLAN_A,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=KEY_A1,
    )
    before_counts = _counts(engine)
    payload = _profile(PROFILE_B, 1, COMMIT_TIME)

    with pytest.raises(NotFoundFailure) as foreign:
        committer.commit(
            _scope(OWNER_B, JOURNEY_B),
            ChangeSet(
                run=_run(RUN_A1),
                records=(RecordChange(record_id=PROFILE_B, payload=payload),),
                events=(
                    EventChange(
                        event_id=EVENT_B1,
                        event_type=JourneyMilestone.PLAN_APPROVED,
                        aggregate_type="plan",
                        aggregate_id=PLAN_B,
                        payload={"plan_id": PLAN_B},
                        aggregate_version=1,
                    ),
                ),
            ),
            {PROFILE_B: None},
            KEY_B1,
        )

    assert type(foreign.value) is NotFoundFailure
    assert _serialised(foreign.value) == canonical_json_bytes(_error_document(NotFoundFailure()))
    assert dict(foreign.value.details) == {}
    assert foreign.value.retryable is False
    assert "UNIQUE" not in str(foreign.value)
    assert "sqlalchemy" not in str(foreign.value).lower()
    assert receipt_a.run_id == RUN_A1
    assert _counts(engine) == before_counts
    assert _record_rows(engine, PROFILE_B) == []


def test_recording_a_failed_run_with_a_foreign_run_identifier_is_not_found(
    principals: None, engine: Engine, committer: SqliteCommitter
) -> None:
    """T22 operation runs: `record_failed_run` with a foreign `run_id` is NOT_FOUND for owner B.

    Notes:
        The recovery row shares the global primary key with a committed run, so the same translation
        covers it. This is the regression proof for the `record_failed_run` half of the C4 fix.
    """
    _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A1,
        record_id=PROFILE_A,
        event_id=EVENT_A1,
        plan_id=PLAN_A,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=KEY_A1,
    )
    before_counts = _counts(engine)

    with pytest.raises(NotFoundFailure) as foreign:
        committer.record_failed_run(
            _scope(OWNER_B, JOURNEY_B),
            _run(RUN_A1),
            {},
            "key-b-failed-run",
            error_code=ErrorCode.NOT_FOUND,
        )

    assert type(foreign.value) is NotFoundFailure
    assert _serialised(foreign.value) == canonical_json_bytes(_error_document(NotFoundFailure()))
    assert dict(foreign.value.details) == {}
    assert "UNIQUE" not in str(foreign.value)
    assert _counts(engine) == before_counts


def test_reusing_a_visible_run_identifier_stays_a_defect(
    principals: None, engine: Engine, committer: SqliteCommitter
) -> None:
    """T22 operation runs: reusing a run id the caller's own scope holds is a defect, not NOT_FOUND.

    Notes:
        One run identifier per attempt is the ID source's rule (D-04). A same-scope duplicate is
        therefore a caller defect, and the C4 fix keeps it a non-domain `RuntimeError` with fixed
        text; a foreign identifier is the only case that becomes `NOT_FOUND`.
    """
    _commit(
        committer,
        _scope(OWNER_A, JOURNEY_A),
        run_id=RUN_A1,
        record_id=PROFILE_A,
        event_id=EVENT_A1,
        plan_id=PLAN_A,
        version=1,
        committed_at=COMMIT_TIME,
        idempotency_key=KEY_A1,
    )
    before_counts = _counts(engine)

    with pytest.raises(RuntimeError) as duplicate:
        _commit(
            committer,
            _scope(OWNER_A, JOURNEY_A),
            run_id=RUN_A1,
            record_id=PROFILE_A,
            event_id=EVENT_A2,
            plan_id=PLAN_A,
            version=2,
            committed_at=SECOND_TIME,
            idempotency_key=KEY_A2,
        )

    assert not isinstance(duplicate.value, RolewardError)
    assert "UNIQUE" not in str(duplicate.value)
    assert "sqlalchemy" not in str(duplicate.value).lower()
    assert _counts(engine) == before_counts
    assert _record_rows(engine, PROFILE_A) == [(1, OWNER_A)]


def test_no_scoped_surface_exposes_a_removal_path() -> None:
    """T22 deletion: no scoped surface can delete a row at I0, so the delete half is structural.

    Deletion is S6-03's task (plan section 6.5); the store port, the store and the commit path
    expose no method that removes a row, and the journal has no update or delete statement. A
    future delete path must therefore be scope-filtered by construction, and this test is what
    makes that a checked boundary rather than an assumption.
    """
    surfaces = (RecordStore, SqliteRecordStore, SqliteCommitter)
    exposed = {
        surface.__name__: sorted(
            name
            for name, _member in inspect.getmembers(surface, predicate=inspect.isfunction)
            if name.lower() in FORBIDDEN_REMOVAL_NAMES
        )
        for surface in surfaces
    }

    assert exposed == {surface.__name__: [] for surface in surfaces}
    assert {"read", "list", "put", "read_journey"} <= set(dir(SqliteRecordStore))


def test_a_failure_observed_by_owner_b_names_no_foreign_row_and_no_content(
    actors: TwoActors,
) -> None:
    """T22 errors: validation, not-found, conflict and idempotency failures carry no content."""
    poison = {
        "id": PROFILE_B,
        "version": 2,
        "reviewed_at": SECOND_TIME.isoformat(),
        "cv_line": CV_LINE,
        "prompt": PROMPT,
        "source_excerpt": SOURCE_EXCERPT,
        "authorization": CREDENTIAL,
        "owner_id": OWNER_A,
    }
    with write_transaction(actors.engine) as connection:
        connection.execute(
            sa.update(RECORDS)
            .where(RECORDS.c.record_id == PROFILE_B, RECORDS.c.version == 2)
            .values(payload=poison)
        )
    with pytest.raises(InvalidDocumentFailure) as validation:
        actors.store.read(_scope(OWNER_B), PROFILE_B)
    with pytest.raises(NotFoundFailure) as not_found:
        actors.store.read(_scope(OWNER_B), PROFILE_A)
    with pytest.raises(ConflictFailure) as conflict:
        actors.store.put(
            _scope(OWNER_B),
            PROFILE_B,
            _profile(PROFILE_B, 3, LATER_TIME),
            created_at=LATER_TIME,
            expected_version=1,
        )
    with pytest.raises(IdempotencyConflictFailure) as idempotency:
        _commit(
            actors.committer,
            _scope(OWNER_B, JOURNEY_B),
            run_id=RUN_B_FRESH,
            record_id=PROFILE_B,
            event_id=FRESH_EVENT,
            plan_id=PLAN_B,
            version=2,
            committed_at=LATER_TIME,
            idempotency_key=KEY_B2,
        )

    assert validation.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(validation.value.details) == {"record_id": PROFILE_B, "field": "payload"}
    assert not_found.value.code is ErrorCode.NOT_FOUND
    assert dict(conflict.value.details) == {"expected_version": 1, "actual_version": 2}
    assert dict(idempotency.value.details) == {"operation": OPERATION}
    for failure in (validation.value, not_found.value, conflict.value, idempotency.value):
        _assert_absent_from_payload(failure)
