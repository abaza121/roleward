"""I1.04: `ingest_source` stores one immutable private text per snapshot and reads it back exactly.

Every test here proves one part of the persistence contract the card states:

* the exact stored snapshot is the normalised text: the hash covers its UTF-8 bytes, the record and
  snapshot versions are both `1`, and the row is a `source` record inside the caller's scope;
* a repeat request with the same idempotency key and identical text replays the stored receipt and
  the same snapshot, without minting a second identifier or writing a second row;
* changed text under a new key is a fresh snapshot with a fresh identifier; changed text under the
  same key is `IDEMPOTENCY_CONFLICT` and writes nothing;
* a stale `expected_version` is `STALE_VERSION`, a second version of a source is the typed
  single-version refusal rather than a driver `IntegrityError`, and the partial unique index remains
  the backstop;
* another owner's snapshot, another journey's snapshot and an unknown identifier raise the identical
  `NOT_FOUND`; a scope denial or a failed commit leaves the stored text, receipt and history intact;
* errors and captured logs never carry the private text or a fragment of its hash.

All fixtures are synthetic and built from explicit escapes, so a CRLF checkout of this file cannot
change a fixture (`.gitattributes`; plan-review finding F-02). Databases are real migrated files
copied from the session template (`tests/conftest.py`), so every statement runs with WAL, the busy
timeout and foreign keys exactly as in the demo deployment. No test reads the wall clock, a provider
or the network: the pytest network guard stays in force.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, Table, func, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    IdempotencyConflictFailure,
    OperationRun,
    RecordChange,
    SqliteCommitter,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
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
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceVisibility,
)
from roleward.engine.ports.store import (
    NOT_FOUND_MESSAGE,
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ErrorDetailValue, ValidationFailure
from roleward.engine.runtime.ingestion import (
    INGEST_SOURCE_OPERATION,
    INITIAL_EXTRACTION_STATUS,
    SourceIngestionService,
    SourceSubmission,
)
from roleward.engine.runtime.input_text import PrivateInputText, normalise_input_text

#: Two demo principals; neither may see the other's rows.
OWNER_A = "owner-a"
OWNER_B = "owner-b"

#: Journey-scoped fixtures, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A = "journey:0190f3a0-0000-7000-8000-000000000001"
JOURNEY_B = "journey:0190f3a0-0000-7000-8000-000000000002"

#: Snapshot identifiers the deterministic identifier source returns, in call order.
SOURCE_A: Final[str] = "source:0190f3a0-0000-7000-8000-000000000101"
SOURCE_B: Final[str] = "source:0190f3a0-0000-7000-8000-000000000102"
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000001ff"

#: Operation-run identifiers the deterministic identifier source returns, in call order.
RUN_FIRST: Final[str] = "run:0190f3a0-0000-7000-8000-000000000201"
RUN_REPLAY: Final[str] = "run:0190f3a0-0000-7000-8000-000000000202"
RUN_SECOND: Final[str] = "run:0190f3a0-0000-7000-8000-000000000203"
RUN_CONFLICT: Final[str] = "run:0190f3a0-0000-7000-8000-000000000204"
RUN_DUPLICATE: Final[str] = "run:0190f3a0-0000-7000-8000-000000000205"

#: One fixed commit instant: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Synthetic job text with two CRLF terminators, a BMP apostrophe and one astral character.
CRLF_JOB_TEXT: Final[str] = "Design reliable APIs.\r\nShip it \U0001f980 today.\r\nDone."

#: The text CRLF_JOB_TEXT is stored as: two CRLF terminators become two LF terminators.
LF_JOB_TEXT: Final[str] = "Design reliable APIs.\nShip it \U0001f980 today.\nDone."

#: Synthetic changed text for the same logical job input, used for a fresh snapshot.
UPDATED_JOB_TEXT: Final[str] = "Design reliable APIs.\nShip it tomorrow.\nDone."

#: Idempotency key the fixtures use for the first capture of CRLF_JOB_TEXT.
JOB_KEY: Final[str] = "synthetic-job:1"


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


class _SequenceIds:
    """Callable identifier source returning a fixed sequence and counting every call.

    The service must mint an identifier only when no key has stored the request, so the call count
    is evidence in its own right. Exhausting the sequence is an `IndexError`, which fails the test
    instead of returning a duplicate identifier.
    """

    def __init__(self, values: Sequence[str]) -> None:
        """Store the sequence the source will hand out.

        Args:
            values: Identifiers to return, in call order.
        """
        self._values = list(values)
        self.calls = 0

    def __call__(self) -> str:
        """Return the next identifier and count the call.

        Returns:
            The next value in the configured sequence.

        Raises:
            IndexError: If the service asked for more identifiers than the test supplied.
        """
        value = self._values[self.calls]
        self.calls += 1
        return value


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.

    Returns:
        The immutable scope, always stating the journey explicitly.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _fixed_clock() -> datetime:
    """Return the one instant every fixture records.

    Returns:
        The fixed UTC commit instant.
    """
    return COMMIT_TIME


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
    """Insert one journey row so a journey-bound scope names a real journey of that owner.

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
                mode="interview_sprint",
                status="active",
                title="Synthetic backend sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _service(
    engine: Engine,
    *,
    source_ids: Sequence[str] = (SOURCE_A,),
    run_ids: Sequence[str] = (RUN_FIRST,),
) -> SourceIngestionService:
    """Build the ingestion service with deterministic identifier sources and a frozen clock.

    Args:
        engine: This test's engine.
        source_ids: Snapshot identifiers the injected source returns.
        run_ids: Run identifiers the injected source returns.

    Returns:
        The service under test, wired to the real store and commit path.
    """
    return SourceIngestionService(
        store=SqliteRecordStore(engine),
        committer=SqliteCommitter(engine),
        new_source_id=_SequenceIds(source_ids),
        new_run_id=_SequenceIds(run_ids),
        clock=_fixed_clock,
    )


def _submission(
    raw: str = CRLF_JOB_TEXT,
    *,
    kind: str = "job_text",
    title: str = "Synthetic backend role",
    locator: str = "file:///synthetic/job-description.txt",
    applicability: str = "Version-independent",
) -> SourceSubmission:
    """Build one accepted submission from synthetic text.

    Args:
        raw: Submitted text, exactly as an adapter decoded it.
        kind: Documented source kind.
        title: Display title the snapshot records.
        locator: Private locator the text came from.
        applicability: What the content applies to.

    Returns:
        The submission, with its private text already normalised and hashed.
    """
    return SourceSubmission(
        private_input=PrivateInputText.capture(kind=kind, raw=raw),
        title=title,
        locator=locator,
        applicability=applicability,
    )


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count. `RECORDS`, `IDEMPOTENCY_KEYS` and `OPERATION_RUNS` are the three this
            module's contract is stated in terms of.

    Returns:
        The number of stored rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _record_versions(engine: Engine, record_id: str) -> tuple[int, ...]:
    """Return the stored versions of one record identifier, ascending.

    Args:
        engine: This test's engine.
        record_id: Record identifier to inspect.

    Returns:
        The stored versions; an empty tuple means the record was never written.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(RECORDS.c.version)
            .where(RECORDS.c.record_id == record_id)
            .order_by(RECORDS.c.version)
        ).scalars()
        return tuple(int(version) for version in rows)


def _stored_document(
    service: SourceIngestionService, scope: Scope, source_id: str
) -> CapturedSourceRecord:
    """Read one snapshot through the service and rebuild the stored document from it.

    Args:
        service: Service under test.
        scope: Scope that can see the snapshot.
        source_id: Snapshot identifier to read.

    Returns:
        The document a second write of the same snapshot would carry.
    """
    read_back = service.read_source(scope, source_id)
    return CapturedSourceRecord(snapshot=read_back.snapshot, text=read_back.text)


def _record_scope(engine: Engine, record_id: str) -> tuple[str, str | None]:
    """Return the owner and journey columns one stored record was written with.

    Args:
        engine: This test's engine.
        record_id: Record identifier to inspect.

    Returns:
        The `owner_id` and `journey_id` columns; the journey is `None` for an owner-scoped row.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            select(RECORDS.c.owner_id, RECORDS.c.journey_id).where(RECORDS.c.record_id == record_id)
        ).one()
        return (str(row[0]), None if row[1] is None else str(row[1]))


def _failure_shape(
    failure: NotFoundFailure,
) -> tuple[str, str, dict[str, ErrorDetailValue], bool]:
    """Reduce one failure to the values an observer could compare.

    Args:
        failure: Failure to reduce.

    Returns:
        Code, message, details and retryability: everything a caller can observe about it.
    """
    return (str(failure.code), str(failure), dict(failure.details), failure.retryable)


def test_ingest_stores_the_exact_normalised_text_as_source_version_one(engine: Engine) -> None:
    """The saved snapshot is the normalised text, hashed over its bytes and stored as version 1."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine)

    ingested = service.ingest_source(_scope(OWNER_A, None), _submission(), JOB_KEY)

    expected_hash = hashlib.sha256(LF_JOB_TEXT.encode("utf-8")).hexdigest()
    assert ingested.source_id == SOURCE_A
    assert ingested.version == 1
    assert ingested.text == LF_JOB_TEXT
    assert ingested.text == normalise_input_text(CRLF_JOB_TEXT).text
    assert ingested.content_hash == expected_hash
    assert ingested.run_id == RUN_FIRST
    assert ingested.replayed is False
    assert ingested.created_at == COMMIT_TIME
    assert ingested.snapshot.id == SOURCE_A
    assert ingested.snapshot.version == 1
    assert ingested.snapshot.kind == "job_text"
    assert ingested.snapshot.content_hash == expected_hash
    assert ingested.snapshot.fetched_at == COMMIT_TIME
    assert ingested.snapshot.access_state is SourceAccessState.AVAILABLE
    assert ingested.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    assert ingested.snapshot.visibility is SourceVisibility.JOURNEY_PRIVATE
    assert ingested.snapshot.extraction_status == INITIAL_EXTRACTION_STATUS

    # The same scope reads the same snapshot, and the row is a `source` record whose canonical
    # payload hash is the one the store wrote.
    read_back = service.read_source(_scope(OWNER_A, None), SOURCE_A)
    assert read_back.captured == ingested.captured
    assert read_back.snapshot == ingested.snapshot
    record = SqliteRecordStore(engine).read(_scope(OWNER_A, None), SOURCE_A)
    assert record.record_type is RecordType.SOURCE
    assert record.version == 1
    assert isinstance(record.payload, CapturedSourceRecord)
    assert record.content_hash == payload_content_hash(record.payload.model_dump(mode="json"))
    assert _record_versions(engine, SOURCE_A) == (1,)


def test_a_repeat_request_replays_the_stored_receipt_and_snapshot(engine: Engine) -> None:
    """An identical retry returns the original receipt and snapshot and writes no second row."""
    _seed_owner(engine, OWNER_A)
    source_ids = _SequenceIds((SOURCE_A,))
    run_ids = _SequenceIds((RUN_FIRST, RUN_REPLAY))
    service = SourceIngestionService(
        store=SqliteRecordStore(engine),
        committer=SqliteCommitter(engine),
        new_source_id=source_ids,
        new_run_id=run_ids,
        clock=_fixed_clock,
    )

    first = service.ingest_source(_scope(OWNER_A, None), _submission(), JOB_KEY)
    second = service.ingest_source(_scope(OWNER_A, None), _submission(), JOB_KEY)

    assert first.replayed is False
    assert second.replayed is True
    assert second.source_id == first.source_id == SOURCE_A
    assert second.run_id == RUN_FIRST
    assert second.captured == first.captured
    assert second.snapshot == first.snapshot
    assert second.created_at == first.created_at
    # A replay allocates nothing and writes nothing: one identifier, one record, one receipt, one
    # operation run.
    assert source_ids.calls == 1
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1
    assert _row_count(engine, OPERATION_RUNS) == 1


def test_changed_content_creates_a_fresh_snapshot_and_keeps_the_previous_bytes(
    engine: Engine,
) -> None:
    """Changed text under a new key is a new identifier, and the earlier snapshot stays readable."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine, source_ids=(SOURCE_A, SOURCE_B), run_ids=(RUN_FIRST, RUN_SECOND))

    first = service.ingest_source(_scope(OWNER_A, None), _submission(), JOB_KEY)
    second = service.ingest_source(
        _scope(OWNER_A, None), _submission(UPDATED_JOB_TEXT), "synthetic-job:2"
    )

    assert first.source_id == SOURCE_A
    assert second.source_id == SOURCE_B
    assert first.source_id != second.source_id
    assert first.version == second.version == 1
    assert second.text == UPDATED_JOB_TEXT
    assert second.text != first.text
    # Neither snapshot was replaced: both identifiers keep their own single version.
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert _record_versions(engine, SOURCE_B) == (1,)
    previous = service.read_source(_scope(OWNER_A, None), SOURCE_A)
    assert previous.text == LF_JOB_TEXT
    assert previous.content_hash == first.content_hash


def test_the_same_key_with_different_content_is_a_conflict_that_writes_nothing(
    engine: Engine,
) -> None:
    """Reusing a key for changed text is IDEMPOTENCY_CONFLICT, not version 2 of the snapshot."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine, source_ids=(SOURCE_A,), run_ids=(RUN_FIRST, RUN_CONFLICT))
    first = service.ingest_source(_scope(OWNER_A, None), _submission(), JOB_KEY)

    with pytest.raises(IdempotencyConflictFailure) as refused:
        service.ingest_source(_scope(OWNER_A, None), _submission(UPDATED_JOB_TEXT), JOB_KEY)

    assert refused.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert dict(refused.value.details) == {"operation": INGEST_SOURCE_OPERATION}
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert _record_versions(engine, SOURCE_B) == ()
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1
    assert service.read_source(_scope(OWNER_A, None), SOURCE_A).text == first.text
    assert UPDATED_JOB_TEXT not in str(refused.value)


def test_a_stale_expected_version_is_refused_and_the_prior_bytes_stay_readable(
    engine: Engine,
) -> None:
    """A stale write to a source is the retryable STALE_VERSION and changes nothing."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine)
    scope = _scope(OWNER_A, None)
    ingested = service.ingest_source(scope, _submission(), JOB_KEY)
    document = _stored_document(service, scope, SOURCE_A)

    with pytest.raises(ConflictFailure) as refused:
        SqliteRecordStore(engine).put(
            scope,
            SOURCE_A,
            document,
            created_at=COMMIT_TIME,
            expected_version=ingested.version + 1,
        )

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert dict(refused.value.details) == {"expected_version": 2, "actual_version": 1}
    assert refused.value.retryable is True
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert service.read_source(scope, SOURCE_A).text == LF_JOB_TEXT


def test_a_second_version_of_a_source_is_a_typed_refusal_not_a_driver_error(
    engine: Engine,
) -> None:
    """`put` states the immutable rule itself; the partial unique index stays the backstop."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine)
    scope = _scope(OWNER_A, None)
    service.ingest_source(scope, _submission(), JOB_KEY)
    document = _stored_document(service, scope, SOURCE_A)

    with pytest.raises(InvalidDocumentFailure) as refused:
        SqliteRecordStore(engine).put(
            scope,
            SOURCE_A,
            document,
            created_at=COMMIT_TIME,
            expected_version=1,
        )

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(refused.value.details) == {"record_id": SOURCE_A, "field": "version"}
    assert "immutable version" in str(refused.value)
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert service.read_source(scope, SOURCE_A).text == LF_JOB_TEXT

    # The database rule is still there: a hand-written second row is refused by the partial unique
    # index, which is why the typed check above must run first on every write path.
    with pytest.raises(IntegrityError):
        with write_transaction(engine) as connection:
            connection.execute(
                sa.insert(RECORDS).values(
                    record_id=SOURCE_A,
                    version=2,
                    record_type="source",
                    schema_version=1,
                    owner_id=OWNER_A,
                    journey_id=None,
                    payload=document.model_dump(mode="json"),
                    content_hash=payload_content_hash(document.model_dump(mode="json")),
                    created_at=COMMIT_TIME.isoformat(),
                    superseded_by=None,
                )
            )
    assert _record_versions(engine, SOURCE_A) == (1,)


def test_the_commit_boundary_refuses_a_second_source_version(engine: Engine) -> None:
    """The commit path applies the same single-version rule before it inserts anything."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine)
    scope = _scope(OWNER_A, None)
    service.ingest_source(scope, _submission(), JOB_KEY)
    document = _stored_document(service, scope, SOURCE_A)
    change_set = ChangeSet(
        run=OperationRun(
            run_id=RUN_SECOND,
            operation=INGEST_SOURCE_OPERATION,
            started_at=COMMIT_TIME,
            finished_at=COMMIT_TIME,
        ),
        records=(RecordChange(record_id=SOURCE_A, payload=document),),
    )

    with pytest.raises(InvalidDocumentFailure) as refused:
        SqliteCommitter(engine).commit(scope, change_set, {SOURCE_A: 1}, "synthetic-job:2")

    assert dict(refused.value.details) == {"record_id": SOURCE_A, "field": "version"}
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, OPERATION_RUNS) == 1
    assert service.read_source(scope, SOURCE_A).text == LF_JOB_TEXT


def test_a_foreign_owner_reads_neither_text_nor_hash(engine: Engine) -> None:
    """Another owner's snapshot and an unknown identifier raise the identical NOT_FOUND."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    service = _service(engine)
    service.ingest_source(_scope(OWNER_A, None), _submission(), JOB_KEY)

    with pytest.raises(NotFoundFailure) as foreign:
        service.read_source(_scope(OWNER_B, None), SOURCE_A)
    with pytest.raises(NotFoundFailure) as unknown:
        service.read_source(_scope(OWNER_B, None), UNKNOWN_SOURCE)

    assert _failure_shape(foreign.value) == _failure_shape(unknown.value)
    assert str(foreign.value) == NOT_FOUND_MESSAGE
    assert dict(foreign.value.details) == {}
    assert foreign.value.retryable is False
    assert LF_JOB_TEXT not in str(foreign.value)


def test_a_foreign_journey_scope_cannot_ingest_or_read(engine: Engine) -> None:
    """A journey-bound scope is enforced in the statement, so a foreign journey writes nothing."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    service = _service(engine, source_ids=(SOURCE_A, SOURCE_B), run_ids=(RUN_FIRST, RUN_SECOND))
    service.ingest_source(_scope(OWNER_A, JOURNEY_A), _submission(), JOB_KEY)

    with pytest.raises(NotFoundFailure) as refused_ingest:
        service.ingest_source(
            _scope(OWNER_B, JOURNEY_A), _submission(UPDATED_JOB_TEXT), "synthetic-job:2"
        )
    with pytest.raises(NotFoundFailure) as refused_read:
        service.read_source(_scope(OWNER_B, JOURNEY_A), SOURCE_A)
    with pytest.raises(NotFoundFailure) as refused_other_journey:
        service.read_source(_scope(OWNER_A, JOURNEY_B), SOURCE_A)
    with pytest.raises(NotFoundFailure) as unknown:
        service.read_source(_scope(OWNER_B, JOURNEY_A), UNKNOWN_SOURCE)

    # The denied write minted an identifier and then wrote nothing: the first snapshot, its receipt
    # and its history are untouched.
    assert _record_versions(engine, SOURCE_B) == ()
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert _record_scope(engine, SOURCE_A) == (OWNER_A, JOURNEY_A)
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1
    assert _failure_shape(refused_ingest.value) == _failure_shape(refused_read.value)
    assert _failure_shape(refused_read.value) == _failure_shape(unknown.value)
    assert _failure_shape(refused_other_journey.value) == _failure_shape(unknown.value)
    assert service.read_source(_scope(OWNER_A, JOURNEY_A), SOURCE_A).text == LF_JOB_TEXT


def test_a_failed_commit_leaves_the_snapshot_receipt_and_history_intact(engine: Engine) -> None:
    """A failure after the record insert rolls the whole change set back: no partial row exists."""
    _seed_owner(engine, OWNER_A)
    scope = _scope(OWNER_A, None)
    first_service = _service(engine, source_ids=(SOURCE_A,), run_ids=(RUN_FIRST,))
    ingested = first_service.ingest_source(scope, _submission(), JOB_KEY)

    # The second attempt reuses a run identifier this scope already recorded. The commit refuses
    # that defect only after inserting the new source record and idempotency row, so a rollback that
    # removed both is exactly what "no partial row" means here.
    failing_service = _service(engine, source_ids=(SOURCE_B,), run_ids=(RUN_FIRST,))
    with pytest.raises(RuntimeError) as failed:
        failing_service.ingest_source(scope, _submission(UPDATED_JOB_TEXT), "synthetic-job:2")

    assert UPDATED_JOB_TEXT not in str(failed.value)
    assert _record_versions(engine, SOURCE_B) == ()
    assert _record_versions(engine, SOURCE_A) == (1,)
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1
    assert _row_count(engine, OPERATION_RUNS) == 1
    assert first_service.read_source(scope, SOURCE_A).text == ingested.text


def test_errors_and_captured_logs_carry_no_private_text_or_hash_fragment(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """Neither a typed failure nor any log line repeats the text or a piece of its hash."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine, run_ids=(RUN_FIRST, RUN_CONFLICT))
    scope = _scope(OWNER_A, None)
    ingested = service.ingest_source(scope, _submission(), JOB_KEY)
    hash_fragment = ingested.content_hash[:12]
    document = _stored_document(service, scope, SOURCE_A)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(IdempotencyConflictFailure) as conflict:
            service.ingest_source(scope, _submission(UPDATED_JOB_TEXT), JOB_KEY)
        with pytest.raises(InvalidDocumentFailure) as immutable:
            SqliteRecordStore(engine).put(
                scope,
                SOURCE_A,
                document,
                created_at=COMMIT_TIME,
                expected_version=1,
            )

    for failure in (conflict.value, immutable.value):
        rendered = f"{failure.code} {failure} {dict(failure.details)}"
        assert LF_JOB_TEXT not in rendered
        assert UPDATED_JOB_TEXT not in rendered
        assert hash_fragment not in rendered
    assert all(
        LF_JOB_TEXT not in record.getMessage() and hash_fragment not in record.getMessage()
        for record in caplog.records
    )


def test_blank_snapshot_metadata_is_a_typed_refusal_with_the_field_only() -> None:
    """A blank descriptive field refuses the submission without quoting the private text."""
    with pytest.raises(ValidationFailure) as refused:
        _submission(title="   ")

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(refused.value.details) == {"field": "title"}
    assert CRLF_JOB_TEXT not in str(refused.value)


def test_the_service_accepts_no_identifier_or_scope_from_its_caller() -> None:
    """The identifier, owner and journey are server-side; the submission carries no scope field."""
    parameters = inspect.signature(SourceIngestionService.ingest_source).parameters
    submission_fields = set(SourceSubmission.__dataclass_fields__)

    assert tuple(parameters) == ("self", "scope", "submission", "idempotency_key")
    assert submission_fields == {
        "private_input",
        "title",
        "locator",
        "applicability",
        "publisher",
    }
    assert not submission_fields & {"id", "source_id", "owner_id", "journey_id"}


def test_the_scoped_read_returns_the_current_and_exact_version(engine: Engine) -> None:
    """A captured source has one version, so the current read and the exact read agree exactly."""
    _seed_owner(engine, OWNER_A)
    service = _service(engine)
    scope = _scope(OWNER_A, None)
    ingested = service.ingest_source(scope, _submission(), JOB_KEY)

    current = service.read_source(scope, SOURCE_A)
    exact = service.read_source(scope, SOURCE_A, version=1)

    assert current.captured == exact.captured == ingested.captured
    assert current.snapshot == exact.snapshot
    assert current.created_at == exact.created_at
    assert current.run_id is None
    assert exact.replayed is False
