"""INF-A02: analysis admission reserves one run and one queue membership per replay intent.

Each test pins one clause of the admission contract against a real migrated SQLite file and the
frozen synthetic fixtures:

* a valid job start pins the saved advert's exact version and hash, records one queued work item and
  writes one idempotency-key row;
* a valid review start pins the advert and the candidate, in that order;
* a repeated key answers with the original pins after the saved input disappeared and the reviewed
  catalog moved on, and writes nothing at all;
* the same key with a different intent is the typed `IDEMPOTENCY_CONFLICT` and writes nothing;
* two concurrent starts with one key produce one run and one work item, because the reservation is
  one `BEGIN IMMEDIATE`;
* a foreign, wrong-kind, deleted or unknown input is refused before any queue row exists;
* a different key with a matching digest joins active work and records an alias row pointing at the
  same run;
* a terminal run, or one whose recorded pins differ, is never joined;
* the queue row, the run row and the returned summary carry no source text and no provider payload;
* admission never reads a wall clock and never reaches a provider, a search port or the network.

Every fixture is synthetic and offline: the database is a copy of the migrated template from
`tests/conftest.py`, the advert and CV text is the frozen `backend-01` scenario, and the suite's
autouse network guard stays in force. Nothing here opens a socket or calls a model.
"""

from __future__ import annotations

import inspect
import json
import threading
from collections.abc import Generator
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, Table, delete, func, select, update

from roleward.adapters.persistence.sqlite.analysis_work_items import WorkItemKind, WorkItemState
from roleward.adapters.persistence.sqlite.commit import (
    IDEMPOTENCY_CONFLICT_MESSAGE,
    IdempotencyConflictFailure,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    ANALYSIS_WORK_ITEMS,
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
from roleward.api import analysis_operations as admission_module
from roleward.api.analysis import read_captured_source
from roleward.api.analysis_operations import (
    AdmissionRequest,
    AdmittedOperation,
    AnalysisOperationAdmission,
    operation_name,
)
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime.errors import NOT_FOUND_MESSAGE, NotFoundFailure, ValidationFailure
from roleward.engine.runtime.input_text import NormalisedText

#: Two synthetic principals; neither may see the other's rows.
OWNER: Final[str] = "owner-admission"
OTHER_OWNER: Final[str] = "owner-admission-other"

#: Journey-scoped fixtures, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY: Final[str] = "journey:0190f3a0-1000-7000-8000-000000000001"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-1000-7000-8000-000000000002"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-1000-7000-8000-000000000003"

#: The saved advert and the saved candidate the two kinds read.
JOB_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-000000000101"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-000000000102"

#: A snapshot stored with the wrong kind, one held by another owner, one deleted after storing.
WRONG_KIND_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-000000000103"
FOREIGN_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-000000000104"
DELETED_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-000000000105"
UNKNOWN_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-0000000001ff"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
JOB_KEY: Final[str] = "admission-job-0001"
REVIEW_KEY: Final[str] = "admission-review-0001"
ALIAS_JOB_KEY: Final[str] = "admission-job-alias-0001"

#: The frozen scenario and its private sentences, used to prove redaction.
SCENARIO: Final[str] = "backend-01"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"
JOB_PRIVATE_NEEDLE: Final[str] = "Design reliable HTTP APIs that other teams can depend on."
CV_PRIVATE_NEEDLE: Final[str] = "Owned the netcode for a squad-based shooter"

#: Fixed instants: no test reads the wall clock, so a rerun cannot change a stored value.
ADMITTED_AT: Final[datetime] = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
LATER_AT: Final[datetime] = datetime(2026, 12, 12, 9, 30, tzinfo=UTC)

#: The scopes the admission is called with.
SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=JOURNEY)
OTHER_SCOPE: Final[Scope] = Scope(owner_id=OTHER_OWNER, journey_id=STRANGER_JOURNEY)
SECOND_JOURNEY_SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY)

#: How long one racing thread may take before the test fails rather than hanging.
THREAD_TIMEOUT_SECONDS: Final[float] = 60.0

#: The four tables one admission touches, counted before and after every refusal and replay.
TRACKED_TABLES: Final[tuple[Table, ...]] = (
    RECORDS,
    IDEMPOTENCY_KEYS,
    OPERATION_RUNS,
    ANALYSIS_WORK_ITEMS,
)

#: The key of the admission group inside a reserved run's `input_versions` document.
ADMISSION_GROUP: Final[str] = "admission"


@pytest.fixture()
def engine(migrated_db_path: Path) -> Generator[Engine]:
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
    """Callable identifier source returning one increasing sequence and counting its calls.

    Attributes:
        calls: How many identifiers have been handed out.
    """

    def __init__(self, prefix: str, count: int, *, first: int = 1) -> None:
        """Start one increasing sequence of identifiers under one prefix.

        Args:
            prefix: Identifier prefix the contract grammar requires, for example `run`.
            count: How many identifiers the sequence can hand out.
            first: Sequence number the first identifier carries. Two sources that must never
                collide — a concurrent test building one admission per thread — draw
                non-overlapping ranges through this.
        """
        self._prefix = prefix
        self._count = count
        self._first = first
        self.calls = 0

    def __call__(self) -> str:
        """Return the next identifier and count the call.

        Returns:
            One `<prefix>:<uuid7>` value.

        Raises:
            IndexError: If more identifiers were asked for than the sequence holds.
        """
        if self.calls >= self._count:
            raise IndexError(f"the {self._prefix} sequence is exhausted")
        self.calls += 1
        return f"{self._prefix}:0190f3a0-1000-7000-8000-{self._first + self.calls - 1:012d}"


def _admission(engine: Engine, *, count: int = 20, first: int = 1) -> AnalysisOperationAdmission:
    """Build the admission boundary over one engine with deterministic identifier sources.

    Args:
        engine: This test's engine.
        count: How many identifiers each sequence can hand out.
        first: Sequence number the first identifier carries, so independent callers — two threads
            racing one replay key — can be given ranges that never produce the same identifier.

    Returns:
        The admission, whose run and queue identifiers are reproducible sequences rather than
        UUIDv7 values, so a test can name the rows it expects.
    """
    return AnalysisOperationAdmission(
        engine,
        new_run_id=_SequenceIds("run", count, first=first),
        new_work_item_id=_SequenceIds("work", count, first=first),
    )


def _scenario_text(kind: str) -> str:
    """Return one frozen synthetic text of the committed scenario.

    Args:
        kind: `job_text` or `candidate_text`.

    Returns:
        The scenario text at its frozen version.

    Raises:
        AssertionError: If the scenario does not carry that text.
    """
    scenario = load_scenario(SCENARIO)
    text = scenario.job_text if kind == JOB_TEXT_KIND else scenario.candidate_text
    assert text is not None, f"{SCENARIO} must carry a {kind} fixture"
    return text


def _seed_principals(engine: Engine) -> None:
    """Insert the two owners and their journeys, the foreign-key anchors every scoped row needs.

    Args:
        engine: This test's engine.
    """
    with write_transaction(engine) as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(
                sa.insert(OWNERS).values(owner_id=owner_id, created_at=ADMITTED_AT.isoformat())
            )
        for journey_id, owner_id, title, status in (
            (JOURNEY, OWNER, "Synthetic admission journey", "active"),
            # One account holds exactly one active journey, so the second one is paused.
            (OTHER_JOURNEY, OWNER, "Synthetic second journey of the same owner", "paused"),
            (STRANGER_JOURNEY, OTHER_OWNER, "Synthetic foreign journey", "active"),
        ):
            connection.execute(
                sa.insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="interview_sprint",
                    status=status,
                    title=title,
                    target_date=None,
                    hours_per_week=8,
                    capacity_minutes=[480, 240],
                    updated_at=ADMITTED_AT.isoformat(),
                    version=1,
                )
            )


def _store_source(engine: Engine, scope: Scope, *, source_id: str, kind: str, text: str) -> None:
    """Store one captured synthetic text in one scope.

    Args:
        engine: This test's engine.
        scope: Owner and journey the snapshot belongs to.
        source_id: Snapshot identifier.
        kind: Snapshot kind.
        text: Exact text of the snapshot.
    """
    normalised = NormalisedText(text)
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind=kind,
            title="Synthetic admission fixture",
            locator="private://synthetic-admission-fixture",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=ADMITTED_AT,
            applicability="synthetic admission fixture",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(
        scope, source_id, record, created_at=ADMITTED_AT, expected_version=None
    )


def _job_request(source_id: str = JOB_SOURCE_ID) -> AdmissionRequest:
    """Build one job admission request naming a saved advert.

    Args:
        source_id: Saved advert to analyse.

    Returns:
        The request, with the two review fields absent.
    """
    return AdmissionRequest(
        kind="job",
        source_id=source_id,
        job_source_id=None,
        candidate_source_id=None,
    )


def _review_request(
    job_source_id: str = JOB_SOURCE_ID, candidate_source_id: str = CV_SOURCE_ID
) -> AdmissionRequest:
    """Build one review admission request naming a saved advert and a saved candidate.

    Args:
        job_source_id: Saved advert the review reads.
        candidate_source_id: Saved candidate the review reads.

    Returns:
        The request, with the job-only field absent.
    """
    return AdmissionRequest(
        kind="review",
        source_id=None,
        job_source_id=job_source_id,
        candidate_source_id=candidate_source_id,
    )


def _counts(engine: Engine) -> dict[str, int]:
    """Count the rows of every table one admission touches.

    Args:
        engine: This test's engine.

    Returns:
        Table name to row count, so a refusal or a replay can be proved to have written nothing.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in TRACKED_TABLES
        }


def _work_item_rows(engine: Engine) -> list[sa.Row[tuple[object, ...]]]:
    """Read every queue row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        The raw rows, so a test can inspect a column the store's record does not expose.
    """
    with read_transaction(engine) as connection:
        return list(
            connection.execute(
                select(ANALYSIS_WORK_ITEMS).order_by(ANALYSIS_WORK_ITEMS.c.work_item_id)
            ).all()
        )


def _run_rows(engine: Engine) -> list[sa.Row[tuple[object, ...]]]:
    """Read every operation-run row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        The raw rows.
    """
    with read_transaction(engine) as connection:
        return list(
            connection.execute(select(OPERATION_RUNS).order_by(OPERATION_RUNS.c.run_id)).all()
        )


def _key_rows(engine: Engine) -> list[tuple[str, str, str]]:
    """Read every stored replay key with the operation and run it points at.

    Args:
        engine: This test's engine.

    Returns:
        `(operation, key, run_id)` triples ordered by operation then key, so an alias can be told
        apart from a replay and a job key from a review key.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(
                IDEMPOTENCY_KEYS.c.operation,
                IDEMPOTENCY_KEYS.c.key,
                IDEMPOTENCY_KEYS.c.run_id,
            ).order_by(IDEMPOTENCY_KEYS.c.operation, IDEMPOTENCY_KEYS.c.key)
        ).all()
    return [(str(row[0]), str(row[1]), str(row[2])) for row in rows]


def _key_instants(engine: Engine, key: str) -> datetime:
    """Read the instant one stored replay key row records.

    Args:
        engine: This test's engine.
        key: Replay key to read.

    Returns:
        The stored `created_at`, decoded into a timezone-aware instant.
    """
    with read_transaction(engine) as connection:
        raw = connection.execute(
            select(IDEMPOTENCY_KEYS.c.created_at).where(IDEMPOTENCY_KEYS.c.key == key)
        ).scalar_one()
    return datetime.fromisoformat(str(raw))


def _stored_snapshot(engine: Engine, scope: Scope, source_id: str) -> tuple[str, int, str]:
    """Read the stored kind, version and text hash of one snapshot.

    Args:
        engine: This test's engine.
        scope: Scope the snapshot belongs to.
        source_id: Snapshot to read.

    Returns:
        The three values the admission pins.
    """
    record, _text = read_captured_source(SqliteRecordStore(engine), scope, source_id)
    snapshot = record.snapshot
    return (snapshot.kind, snapshot.version, snapshot.content_hash)


def _set_work_state(engine: Engine, state: str, *, work_item_id: str | None = None) -> None:
    """Rewrite one queue row, or every one of them, to another state.

    Args:
        engine: This test's engine.
        state: State to store, which decides whether a later start may join the run.
        work_item_id: Row to rewrite, or `None` to rewrite every row the test's database holds.
    """
    statement = update(ANALYSIS_WORK_ITEMS).values(state=state)
    if work_item_id is not None:
        statement = statement.where(ANALYSIS_WORK_ITEMS.c.work_item_id == work_item_id)
    with write_transaction(engine) as connection:
        connection.execute(statement)


def _tamper_pins(engine: Engine, run_id: str) -> None:
    """Rewrite the pins one reserved run recorded, leaving its queue row untouched.

    This is the mismatch a join must never accept: the queue row's digest still matches, and the
    run it names no longer describes those pins.

    Args:
        engine: This test's engine.
        run_id: Reserved run whose recorded pins are rewritten.
    """
    rows = [row for row in _run_rows(engine) if str(row.run_id) == run_id]
    assert len(rows) == 1, f"expected exactly one reserved run, got {len(rows)}"
    document: dict[str, object] = json.loads(json.dumps(rows[0].input_versions))
    group = document[ADMISSION_GROUP]
    assert isinstance(group, dict)
    # The document is untrusted JSON; the cast names the shape the assertion above proved, so the
    # element type is concrete rather than an unknown list element.
    pins = cast("list[dict[str, object]]", group["inputs"])
    assert pins
    first = pins[0]
    first["content_hash"] = "0" * 64
    with write_transaction(engine) as connection:
        connection.execute(
            update(OPERATION_RUNS)
            .where(OPERATION_RUNS.c.run_id == run_id)
            .values(input_versions=document)
        )


def _delete_source(engine: Engine, scope: Scope, source_id: str) -> None:
    """Remove one stored snapshot row, simulating a deleted saved input.

    Args:
        engine: This test's engine.
        scope: Scope the snapshot was stored in.
        source_id: Snapshot to remove.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            delete(RECORDS).where(
                RECORDS.c.record_id == source_id,
                RECORDS.c.owner_id == scope.owner_id,
            )
        )


def _prepared(engine: Engine) -> None:
    """Seed the principals and the two saved inputs most of the module's tests read.

    Args:
        engine: This test's engine.
    """
    _seed_principals(engine)
    _store_source(
        engine,
        SCOPE,
        source_id=JOB_SOURCE_ID,
        kind=JOB_TEXT_KIND,
        text=_scenario_text(JOB_TEXT_KIND),
    )
    _store_source(
        engine,
        SCOPE,
        source_id=CV_SOURCE_ID,
        kind=CANDIDATE_TEXT_KIND,
        text=_scenario_text(CANDIDATE_TEXT_KIND),
    )


def _summary_inputs(admitted: AdmittedOperation) -> list[tuple[str, int]]:
    """Reduce one handle's pinned inputs to identifier-and-version pairs.

    Args:
        admitted: Handle returned by an admission.

    Returns:
        The pairs, in the order the request stated them.
    """
    return [(item.source_id, item.version) for item in admitted.summary.inputs]


def test_a_valid_job_start_pins_the_advert_version_and_queues_one_item(engine: Engine) -> None:
    """A job start pins the saved advert and appends exactly one queued work item."""
    _prepared(engine)
    kind, version, content_hash = _stored_snapshot(engine, SCOPE, JOB_SOURCE_ID)

    admitted = _admission(engine).start(SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)

    assert admitted.replayed is False
    assert admitted.summary.kind == "job"
    assert admitted.summary.state is WorkItemState.QUEUED
    assert admitted.summary.revision == 1
    assert admitted.summary.created_at == ADMITTED_AT
    assert admitted.summary.updated_at == ADMITTED_AT
    assert _summary_inputs(admitted) == [(JOB_SOURCE_ID, version)]
    # The run is pinned, unfinished and free of any provider provenance.
    runs = _run_rows(engine)
    assert len(runs) == 1
    run = runs[0]
    assert str(run.run_id) == admitted.run_id
    assert str(run.operation) == operation_name("job")
    assert str(run.status) == "needs_input"
    assert run.model is None
    assert run.prompt_version is None
    assert run.usage is None
    # The exact immutable pins travel on the run, not on the queue row.
    group = run.input_versions["admission"]
    assert group["inputs"] == [
        {
            "content_hash": content_hash,
            "kind": kind,
            "source_id": JOB_SOURCE_ID,
            "version": version,
        }
    ]
    # One queue membership, in the state the card fixes.
    items = _work_item_rows(engine)
    assert len(items) == 1
    item = items[0]
    assert str(item.work_item_id) == admitted.work_item_id
    assert str(item.kind) == "job"
    assert str(item.state) == "queued"
    assert str(item.phase) == "queued"
    assert int(item.revision) == 1
    assert int(item.attempt_generation) == 0
    assert item.lease_token is None
    assert item.lease_expires_at is None
    assert item.dispatch_started_at is None
    assert item.reservation_id is None
    assert item.reserved_cost_micros is None
    assert item.parent_work_item_id is None
    assert item.retry_of_work_item_id is None
    assert item.stage is None
    assert str(item.run_id) == admitted.run_id
    assert str(item.journey_id) == JOURNEY
    # One key row, pointing at the reserved run.
    assert _key_rows(engine) == [(operation_name("job"), JOB_KEY, admitted.run_id)]


def test_a_valid_review_start_pins_the_advert_and_candidate_versions(engine: Engine) -> None:
    """A review start pins both saved inputs, advert first, and queues one review item."""
    _prepared(engine)
    job_kind, job_version, job_hash = _stored_snapshot(engine, SCOPE, JOB_SOURCE_ID)
    cv_kind, cv_version, cv_hash = _stored_snapshot(engine, SCOPE, CV_SOURCE_ID)

    admitted = _admission(engine).start(SCOPE, _review_request(), REVIEW_KEY, now=ADMITTED_AT)

    assert admitted.summary.kind == "review"
    assert _summary_inputs(admitted) == [(JOB_SOURCE_ID, job_version), (CV_SOURCE_ID, cv_version)]
    group = _run_rows(engine)[0].input_versions["admission"]
    assert group["inputs"] == [
        {
            "content_hash": job_hash,
            "kind": job_kind,
            "source_id": JOB_SOURCE_ID,
            "version": job_version,
        },
        {
            "content_hash": cv_hash,
            "kind": cv_kind,
            "source_id": CV_SOURCE_ID,
            "version": cv_version,
        },
    ]
    item = _work_item_rows(engine)[0]
    assert str(item.kind) == "review"
    assert str(item.state) == "queued"
    # The queue row carries the digest of the pins it applies, and no content column holds text.
    assert item.compatibility_digest == admitted.summary.compatibility_digest
    assert _key_rows(engine) == [(operation_name("review"), REVIEW_KEY, admitted.run_id)]


def test_a_repeated_key_returns_the_original_pins_after_the_source_moves_on(
    engine: Engine,
) -> None:
    """A replay answers from the reservation after the saved input is gone and the catalog moved."""
    _prepared(engine)
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: ADMITTED_AT)
    catalog.seed_committed_catalog()
    admission = _admission(engine)
    first = admission.start(SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)
    before = _counts(engine)
    # The exact input disappears and the reviewed vocabulary advances. Neither can rewrite what the
    # key already reserved, because a replay reads no record at all.
    _delete_source(engine, SCOPE, JOB_SOURCE_ID)
    catalog.seed_committed_catalog()

    second = admission.start(SCOPE, _job_request(), JOB_KEY, now=LATER_AT)

    assert second.replayed is True
    assert second.run_id == first.run_id
    assert second.work_item_id == first.work_item_id
    assert _summary_inputs(second) == _summary_inputs(first)
    assert second.summary.created_at == ADMITTED_AT
    assert _counts(engine) == {**before, "records": before["records"] - 1}


def test_the_same_key_with_a_changed_intent_conflicts_and_writes_nothing(engine: Engine) -> None:
    """A key reused for another saved advert is the typed conflict, and no row is written."""
    _prepared(engine)
    _store_source(
        engine,
        SCOPE,
        source_id=WRONG_KIND_SOURCE_ID,
        kind=JOB_TEXT_KIND,
        text=_scenario_text(JOB_TEXT_KIND),
    )
    admission = _admission(engine)
    admission.start(SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)
    before = _counts(engine)

    with pytest.raises(IdempotencyConflictFailure) as refused:
        admission.start(SCOPE, _job_request(WRONG_KIND_SOURCE_ID), JOB_KEY, now=LATER_AT)

    failure = refused.value
    assert failure.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert str(failure) == IDEMPOTENCY_CONFLICT_MESSAGE
    assert dict(failure.details) == {"operation": operation_name("job")}
    assert failure.retryable is False
    assert _counts(engine) == before
    # A key row is owner-scoped while the run it names is journey-scoped, so the same key reused in
    # another journey of the same owner is the same conflict, never a replay of that journey's work.
    with pytest.raises(IdempotencyConflictFailure):
        admission.start(
            SECOND_JOURNEY_SCOPE, _job_request(WRONG_KIND_SOURCE_ID), JOB_KEY, now=LATER_AT
        )
    assert _counts(engine) == before


def test_two_concurrent_starts_with_one_key_create_one_run_and_one_item(
    migrated_db_path: Path,
) -> None:
    """Two threads starting one key produce one run, one queue membership and one replay."""
    first_engine = create_sqlite_engine(migrated_db_path)
    second_engine = create_sqlite_engine(migrated_db_path)
    try:
        _prepared(first_engine)
        barrier = threading.Barrier(2)
        outcomes: list[AdmittedOperation | BaseException] = []
        lock = threading.Lock()
        # Each thread mints from its own identifier range. Two threads drawing the same values would
        # make the loser's replay unrecognisable: the commit path reports a replay by returning the
        # stored receipt's run, and admission compares that with the run it minted, so an identical
        # value makes the replay look like the reservation this call just made. Production mints
        # UUIDv7 values, which never collide; the fixture must not collide either.
        second_range_first = 1000

        def start(engine: Engine, first: int) -> None:
            """Wait for the other thread, admit the same key, and record the outcome."""
            admission = _admission(engine, first=first)
            barrier.wait(timeout=THREAD_TIMEOUT_SECONDS)
            try:
                outcome: AdmittedOperation | BaseException = admission.start(
                    SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT
                )
            except BaseException as error:  # noqa: BLE001 - the failure is the outcome under test
                outcome = error
            with lock:
                outcomes.append(outcome)

        threads = [
            threading.Thread(target=start, args=(first_engine, 1)),
            threading.Thread(target=start, args=(second_engine, second_range_first)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=THREAD_TIMEOUT_SECONDS)
            assert not thread.is_alive(), "a racing admission thread never finished"

        handles = [outcome for outcome in outcomes if isinstance(outcome, AdmittedOperation)]
        assert len(handles) == 2, f"both starts must succeed, got {outcomes}"
        assert len({handle.run_id for handle in handles}) == 1
        assert len({handle.work_item_id for handle in handles}) == 1
        assert sorted(handle.replayed for handle in handles) == [False, True]
        # One run, one item, one key row: the reservation is one BEGIN IMMEDIATE, not two.
        assert len(_run_rows(first_engine)) == 1
        assert len(_work_item_rows(first_engine)) == 1
        assert len(_key_rows(first_engine)) == 1
    finally:
        first_engine.dispose()
        second_engine.dispose()


def test_a_foreign_wrong_kind_or_deleted_input_never_reaches_the_queue(engine: Engine) -> None:
    """Every ineligible saved input is refused before any queue row or run row exists."""
    _prepared(engine)
    # A snapshot of the other documented kind, and one held by another owner.
    _store_source(
        engine,
        SCOPE,
        source_id=WRONG_KIND_SOURCE_ID,
        kind=CANDIDATE_TEXT_KIND,
        text=_scenario_text(CANDIDATE_TEXT_KIND),
    )
    _store_source(
        engine,
        OTHER_SCOPE,
        source_id=FOREIGN_SOURCE_ID,
        kind=JOB_TEXT_KIND,
        text=_scenario_text(JOB_TEXT_KIND),
    )
    _store_source(
        engine,
        SCOPE,
        source_id=DELETED_SOURCE_ID,
        kind=JOB_TEXT_KIND,
        text=_scenario_text(JOB_TEXT_KIND),
    )
    _delete_source(engine, SCOPE, DELETED_SOURCE_ID)
    admission = _admission(engine)
    before = _counts(engine)

    # A foreign snapshot and an unknown one are the identical argument-less not-found.
    for source_id in (FOREIGN_SOURCE_ID, UNKNOWN_SOURCE_ID, DELETED_SOURCE_ID):
        with pytest.raises(NotFoundFailure) as refused:
            admission.start(SCOPE, _job_request(source_id), JOB_KEY, now=ADMITTED_AT)
        assert refused.value.code is ErrorCode.NOT_FOUND
        assert str(refused.value) == NOT_FOUND_MESSAGE
        assert dict(refused.value.details) == {}
    # The wrong documented kind for the role is the typed invalid-document refusal.
    with pytest.raises(ValidationFailure) as wrong_kind:
        admission.start(SCOPE, _job_request(WRONG_KIND_SOURCE_ID), JOB_KEY, now=ADMITTED_AT)
    assert wrong_kind.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(wrong_kind.value.details) == {"field": "source_id"}
    # A review whose candidate is really an advert is refused the same way.
    with pytest.raises(ValidationFailure) as wrong_candidate:
        admission.start(
            SCOPE,
            _review_request(candidate_source_id=JOB_SOURCE_ID),
            REVIEW_KEY,
            now=ADMITTED_AT,
        )
    assert dict(wrong_candidate.value.details) == {"field": "candidate_source_id"}
    # A foreign journey is refused before the first input read.
    with pytest.raises(NotFoundFailure):
        admission.start(OTHER_SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)
    # A request that states the wrong fields for its kind never reaches resolution either.
    with pytest.raises(ValidationFailure):
        admission.start(
            SCOPE,
            AdmissionRequest(
                kind="job",
                source_id=JOB_SOURCE_ID,
                job_source_id=JOB_SOURCE_ID,
                candidate_source_id=None,
            ),
            JOB_KEY,
            now=ADMITTED_AT,
        )
    assert _counts(engine) == before


def test_a_different_key_with_a_matching_digest_joins_active_work_and_records_an_alias(
    engine: Engine,
) -> None:
    """A second key describing the same intent joins the queued run and stores an alias row."""
    _prepared(engine)
    admission = _admission(engine)
    first = admission.start(SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)
    runs_before = len(_run_rows(engine))
    items_before = len(_work_item_rows(engine))

    joined = admission.start(SCOPE, _job_request(), ALIAS_JOB_KEY, now=LATER_AT)

    assert joined.replayed is True
    assert joined.run_id == first.run_id
    assert joined.work_item_id == first.work_item_id
    assert _summary_inputs(joined) == _summary_inputs(first)
    # No second run and no second queue row: the alias is one more key row, nothing else.
    assert len(_run_rows(engine)) == runs_before
    assert len(_work_item_rows(engine)) == items_before
    assert _key_rows(engine) == [
        (operation_name("job"), JOB_KEY, first.run_id),
        (operation_name("job"), ALIAS_JOB_KEY, first.run_id),
    ]
    # Replaying the alias answers the same handle without writing, and a third key joins too.
    before = _counts(engine)
    again = admission.start(SCOPE, _job_request(), ALIAS_JOB_KEY, now=LATER_AT)
    assert again.replayed is True
    assert again.run_id == first.run_id
    assert _counts(engine) == before
    # A different digest is not an alias: another advert reserves its own run even while the first
    # one is still queued.
    _store_source(
        engine,
        SCOPE,
        source_id=WRONG_KIND_SOURCE_ID,
        kind=JOB_TEXT_KIND,
        text=_scenario_text(JOB_TEXT_KIND),
    )
    separate = admission.start(
        SCOPE, _job_request(WRONG_KIND_SOURCE_ID), "admission-job-other", now=LATER_AT
    )
    assert separate.replayed is False
    assert separate.run_id != first.run_id
    assert len(_run_rows(engine)) == runs_before + 1


def test_a_terminal_or_mismatched_run_is_not_joined(engine: Engine) -> None:
    """A finished run, and one whose recorded pins differ, are never joined by a new key."""
    _prepared(engine)
    admission = _admission(engine)
    first = admission.start(SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)

    # A running run is still joinable: the work has not produced a result yet.
    _set_work_state(engine, "running")
    running_alias = admission.start(SCOPE, _job_request(), ALIAS_JOB_KEY, now=LATER_AT)
    assert running_alias.replayed is True
    assert running_alias.run_id == first.run_id

    # A terminal run is not: the new key must reserve its own work rather than claim a result.
    _set_work_state(engine, "complete")
    terminal = admission.start(SCOPE, _job_request(), "admission-job-terminal", now=LATER_AT)
    assert terminal.replayed is False
    assert terminal.run_id != first.run_id
    assert terminal.work_item_id != first.work_item_id

    # A run whose recorded pins no longer describe its queue row's digest is never joined either:
    # it is the only candidate left, so the start has to reserve its own work.
    _set_work_state(engine, "queued", work_item_id=terminal.work_item_id)
    _tamper_pins(engine, terminal.run_id)
    tampered = admission.start(SCOPE, _job_request(), "admission-job-tampered", now=LATER_AT)
    assert tampered.replayed is False
    assert tampered.run_id != terminal.run_id
    assert tampered.run_id != first.run_id


def test_the_queue_row_carries_no_source_text_or_provider_payload(engine: Engine) -> None:
    """The row, the run and the handle hold identifiers, versions and digests, never content."""
    _prepared(engine)
    admitted = _admission(engine).start(SCOPE, _review_request(), REVIEW_KEY, now=ADMITTED_AT)

    stored = json.dumps(
        {
            "work_items": [
                # `Row._mapping` is SQLAlchemy's documented accessor for a row as a mapping.
                {str(column): str(value) for column, value in row._mapping.items()}  # pyright: ignore[reportPrivateUsage]
                for row in _work_item_rows(engine)
            ],
            "runs": [
                # `Row._mapping` is SQLAlchemy's documented accessor for a row as a mapping.
                {str(column): str(value) for column, value in row._mapping.items()}  # pyright: ignore[reportPrivateUsage]
                for row in _run_rows(engine)
            ],
            "keys": [list(entry) for entry in _key_rows(engine)],
        }
    )
    summary = admitted.summary.model_dump(mode="json")
    for needle in (JOB_PRIVATE_NEEDLE, CV_PRIVATE_NEEDLE):
        assert needle not in stored
        assert needle not in json.dumps(summary)
    # The queue row itself has no content-shaped column to hold text in.
    for column in ANALYSIS_WORK_ITEMS.c:
        assert not any(
            fragment in column.name
            for fragment in ("text", "payload", "prompt", "content", "excerpt", "response")
        ), column.name
    # Nothing that reaches the caller is a model, prompt or provider figure.
    assert "model" not in summary
    assert "usage" not in summary
    assert "prompt_version" not in summary
    assert admitted.summary.kind == "review"


def test_the_admission_never_calls_a_provider_or_reads_a_wall_clock(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Admission answers from the caller's instant and touches no clock, gateway or socket."""

    class _RefusingDatetime(datetime):
        """`datetime` subclass whose class-level clock reads all fail the test."""

        @classmethod
        def now(cls, tz: object = None) -> datetime:
            """Fail: admission must derive every instant from the caller's `now`.

            Raises:
                AssertionError: Always.
            """
            raise AssertionError("an admission derives every instant from the caller's `now`")

        @classmethod
        def utcnow(cls) -> datetime:
            """Fail: admission must derive every instant from the caller's `now`.

            Raises:
                AssertionError: Always.
            """
            raise AssertionError("an admission derives every instant from the caller's `now`")

        @classmethod
        def today(cls) -> datetime:
            """Fail: admission must derive every instant from the caller's `now`.

            Raises:
                AssertionError: Always.
            """
            raise AssertionError("an admission derives every instant from the caller's `now`")

    _prepared(engine)
    admission = _admission(engine)
    # The instant is a required argument with no default: there is no constructor or clause that
    # could substitute a clock reading for it.
    signature = inspect.signature(AnalysisOperationAdmission.start)
    assert signature.parameters["now"].default is inspect.Parameter.empty
    assert signature.parameters["now"].kind is inspect.Parameter.KEYWORD_ONLY
    # The boundary holds no clock, gateway, acquisition or search collaborator at all.
    assert not hasattr(admission, "_clock")
    assert not hasattr(admission, "_gateway")
    assert not hasattr(admission, "_acquisition")
    # With every clock read poisoned, the admission still answers from the supplied instants.
    monkeypatch.setattr(admission_module, "datetime", _RefusingDatetime)

    admitted = admission.start(SCOPE, _job_request(), JOB_KEY, now=ADMITTED_AT)

    assert admitted.summary.created_at == ADMITTED_AT
    assert admitted.summary.updated_at == ADMITTED_AT
    assert _run_rows(engine)[0].started_at == ADMITTED_AT.isoformat()
    # A second call under a later supplied instant records that instant, not a clock reading: the
    # joined row keeps the instants of the reservation, and the alias key row records this call's.
    alias = admission.start(SCOPE, _job_request(), ALIAS_JOB_KEY, now=LATER_AT)
    assert alias.summary.created_at == ADMITTED_AT
    assert _key_instants(engine, ALIAS_JOB_KEY) == LATER_AT
    # The queue row carries the queue's own family, kind and state, and no provider provenance.
    item = _work_item_rows(engine)[0]
    assert [WorkItemKind(str(item.kind))] == [WorkItemKind.JOB]
    assert str(item.state) == "queued"
    assert item.reservation_id is None
    assert item.dispatch_started_at is None
