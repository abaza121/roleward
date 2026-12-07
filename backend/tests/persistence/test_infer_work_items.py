"""INF-A01: the durable analysis work registry, its indexes, scope, ordering and cascades.

Each test pins one clause of the card, and together they prove the additive seam the async analysis
work depends on without any admission, worker or route.

* **A fresh database has it.** An empty file migrates to the head revision with
  `analysis_work_items`, every documented column in order, and the four documented indexes.
* **An upgraded database keeps every earlier row.** A database written before this revision reads
  back unchanged through the projection onto its own columns, records the new head, and accepts a
  work item beside the analysis run it already stores.
* **Append is idempotent and reads are scoped.** Re-appending one identifier returns the stored row
  instead of overwriting its lease, and a foreign owner or journey is invisible.
* **`latest` is deterministic.** The newest `created_at` wins and the identifier breaks the tie.
* **`children` is ordered by stage.** `job`, `candidate`, `gaps` — the order the workflow runs them
  — and a foreign parent's children stay invisible.
* **Deletion cascades.** A journey deletion and an account deletion both remove the work recorded
  against them, and a retry survives its predecessor with the link cleared.
* **The registry stores no content.** The column set carries no request, source, prompt, model
  output, URL or token column, so a status read has nothing private to redact.

Everything is synthetic and offline. Databases are real migrated SQLite files: the fresh cases run
`alembic upgrade` on a temporary path and the rest copy the session template through
`migrated_db_path`, so WAL, foreign keys, the busy timeout and the check constraints behave exactly
as the deployment does.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, delete, insert, select

from roleward.adapters.persistence.sqlite.analysis_work_items import (
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    StaleLeaseFailure,
    WorkItemKind,
    WorkItemPhase,
    WorkItemStage,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    connection_scope,
    create_sqlite_engine,
)
from roleward.adapters.persistence.sqlite.metadata import (
    ANALYSIS_WORK_ITEMS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import NotFoundFailure

#: Alembic configuration for this checkout: `backend/tests/persistence/` -> `backend/`.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: The table this revision adds and the one it must leave alone.
WORK_TABLE: Final[str] = "analysis_work_items"

#: Every column of `analysis_work_items`, in the physical order the revision creates them.
EXPECTED_COLUMNS: Final[tuple[str, ...]] = (
    "work_item_id",
    "owner_id",
    "journey_id",
    "kind",
    "stage",
    "parent_work_item_id",
    "retry_of_work_item_id",
    "run_id",
    "state",
    "phase",
    "revision",
    "attempt_generation",
    "lease_token",
    "lease_expires_at",
    "dispatch_started_at",
    "reservation_id",
    "reserved_cost_micros",
    "compatibility_digest",
    "error_code",
    "created_at",
    "updated_at",
)

#: The four documented query paths, with the columns each one covers.
EXPECTED_INDEXES: Final[dict[str, tuple[str, ...]]] = {
    "ix_analysis_work_items_owner_id_journey_id_kind_created_at": (
        "owner_id",
        "journey_id",
        "kind",
        "created_at",
    ),
    "ix_analysis_work_items_state_lease_expires_at": ("state", "lease_expires_at"),
    "ix_analysis_work_items_parent_work_item_id_stage": ("parent_work_item_id", "stage"),
    "ix_analysis_work_items_compatibility_digest": ("compatibility_digest",),
}

#: The store's one invariant about timestamps: every stored instant carries an offset.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 11, 9, 30, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: A later instant, so `latest` has a real order to decide rather than a tie.
LATER_TIME: Final[datetime] = FIXED_TIME + timedelta(minutes=5)
LATER_TIMESTAMP: Final[str] = LATER_TIME.isoformat()

#: The two synthetic principals and their two journeys.
OWNER: Final[str] = "owner:infer-work"
OTHER_OWNER: Final[str] = "owner:infer-work-other"
JOURNEY: Final[str] = "journey:0190f3a0-5000-7000-8000-0000000a0001"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-5000-7000-8000-0000000a0002"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-5000-7000-8000-0000000a0003"

#: The two scopes the store is called with.
SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=JOURNEY)
OTHER_SCOPE: Final[Scope] = Scope(owner_id=OTHER_OWNER, journey_id=STRANGER_JOURNEY)

#: An owner-scoped call: the registry holds no owner-scoped row, so it must read nothing.
OWNER_ONLY_SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=None)

#: Registry identifiers, shaped `work:<uuid7>` as the card states.
PARENT: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0001"
JOB_CHILD: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0002"
CANDIDATE_CHILD: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0003"
GAPS_CHILD: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0004"
RETRY: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0005"
LATEST_JOB: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0006"
EARLIER_JOB: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0007"
TIE_ONE: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0008"
TIE_TWO: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b0009"
OTHER_PARENT: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b000a"
OTHER_CHILD: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b000b"
#: A job parent that belongs to this owner's second journey, because an identifier is global.
SECOND_JOURNEY_JOB: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b000c"
#: A retry of a work item of the account under deletion, scoped to another owner's journey.
CROSS_OWNER_RETRY: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b000d"
#: One child stage of a review parent, which a workflow claims by name (INF-A06).
PARENT_CHILD: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b000e"
UNKNOWN: Final[str] = "work:0190f3a0-5000-7000-8000-0000000b00ff"

#: Two distinct compatibility digests, so the retry's adoption read is narrowed by the digest.
DIGEST: Final[str] = "3f" * 32
OTHER_DIGEST: Final[str] = "4a" * 32

#: The `rsv:<uuid7>` identifier an open spend hold is named by.
HOLD_ID: Final[str] = "rsv:0190f3a0-5000-7000-8000-0000000e0f01"

#: The analysis run a work item commits through, and its idempotency key.
RUN: Final[str] = "run:0190f3a0-5000-7000-8000-0000000c0001"
RUN_KEY: Final[str] = "infer-work-01:analyse-job:0001"

#: Column-name fragments that would mean the registry had started storing content or a secret.
#: `lease_token` is deliberately absent: it is the opaque claim fence the card requires, not a
#: credential, and `token` as a bare fragment would also match the word inside unrelated columns.
FORBIDDEN_COLUMN_FRAGMENTS: Final[tuple[str, ...]] = (
    "text",
    "payload",
    "prompt",
    "title",
    "content",
    "excerpt",
    "message",
    "url",
    "uri",
    "secret",
    "password",
    "body",
    "markdown",
    "snapshot",
    "locator",
    "response",
    "reasoning",
)


def _alembic_config(monkeypatch: pytest.MonkeyPatch, database_path: Path) -> Config:
    """Point one Alembic run at `database_path` through the documented environment variable.

    Args:
        monkeypatch: pytest patcher; the variable is restored when the test ends.
        database_path: Database file the revision set should migrate.

    Returns:
        A config for `backend/alembic.ini`, whose script location is this checkout's migrations.
    """
    monkeypatch.setenv(DATABASE_PATH_ENV, str(database_path))
    return Config(str(ALEMBIC_CONFIG_PATH))


@contextmanager
def _engine(database_path: Path) -> Generator[Engine]:
    """Yield a production-shaped engine for one database and dispose it afterwards.

    Args:
        database_path: Database file to open; the pragma listener is attached by the factory.

    Yields:
        The engine. Disposal releases the file handle and checkpoints the WAL sidecar.
    """
    engine = create_sqlite_engine(database_path)
    try:
        yield engine
    finally:
        engine.dispose()


def _column_names(database_path: Path, table_name: str) -> tuple[str, ...]:
    """Return one table's column names in the order SQLite stores them.

    Args:
        database_path: Database file to inspect.
        table_name: Table whose columns are wanted.

    Returns:
        Column names as stored, which is the order the revision created and the metadata declares.
    """
    with _engine(database_path) as engine:
        return tuple(str(column["name"]) for column in sa.inspect(engine).get_columns(table_name))


def _indexes(database_path: Path, table_name: str) -> dict[str, tuple[str, ...]]:
    """Return one table's indexes as name to covered columns.

    Args:
        database_path: Database file to inspect.
        table_name: Table whose indexes are wanted.

    Returns:
        Index name to its column tuple, so an index's shape is asserted and not only its name.
    """
    with _engine(database_path) as engine:
        return {
            str(index["name"]): tuple(str(name) for name in index["column_names"])
            for index in sa.inspect(engine).get_indexes(table_name)
        }


def _stored_ddl(database_path: Path) -> dict[str, str]:
    """Return the DDL SQLite stored for every table and index of a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Mapping of `"<type>:<name>"` to its `CREATE` statement, excluding SQLite's own bookkeeping.
        Comparing two snapshots is how an additive upgrade is proved.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        rows = (
            connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
            .mappings()
            .all()
        )
    return {f"{row['type']}:{row['name']}": str(row["sql"] or "") for row in rows}


def _row_snapshot(database_path: Path) -> dict[str, list[dict[str, object]]]:
    """Read every row of every table as plain column values.

    Args:
        database_path: Database file to read.

    Returns:
        Table name to its rows in primary-key order. Two databases holding the same values produce
        equal snapshots, which is how an upgrade proves it left every existing row alone.
    """
    snapshot: dict[str, list[dict[str, object]]] = {}
    with _engine(database_path) as engine:
        with connection_scope(engine) as connection:
            names = [
                str(row[0])
                for row in connection.exec_driver_sql(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version'"
                ).all()
            ]
        for table_name in sorted(names):
            table = sa.Table(table_name, sa.MetaData(), autoload_with=engine)
            with connection_scope(engine) as connection:
                rows = connection.execute(select(table)).mappings().all()
            snapshot[table_name] = [dict(row) for row in rows]
    return snapshot


def _head(database_path: Path) -> str:
    """Return the revision one database records.

    Args:
        database_path: Database file to read.

    Returns:
        The recorded revision identifier.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        return str(
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        )


def _seed_principals(engine: Engine) -> None:
    """Insert the two owners and their journeys, one migration revision's worth of scaffolding.

    Args:
        engine: This test's engine.
    """
    with write_transaction(engine) as connection:
        for owner_id in (OWNER, OTHER_OWNER):
            connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        for journey_id, owner_id, title in (
            (JOURNEY, OWNER, "Synthetic work-registry journey"),
            (OTHER_JOURNEY, OWNER, "Synthetic second journey of the same owner"),
            (STRANGER_JOURNEY, OTHER_OWNER, "Synthetic foreign journey"),
        ):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="paused",
                    title=title,
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )


def _insert_run(engine: Engine, *, run_id: str = RUN, journey_id: str = JOURNEY) -> None:
    """Insert one completed analysis run a work item can name.

    Args:
        engine: This test's engine.
        run_id: Run identifier to store.
        journey_id: Journey the run is scoped to.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=run_id,
                operation="analyse_job",
                owner_id=OWNER,
                journey_id=journey_id,
                idempotency_key=RUN_KEY,
                input_versions={"expected_versions": {}},
                status="complete",
                attempt_count=0,
                started_at=FIXED_TIMESTAMP,
                finished_at=FIXED_TIMESTAMP,
            )
        )


def _item(
    work_item_id: str,
    *,
    owner_id: str = OWNER,
    journey_id: str = JOURNEY,
    kind: WorkItemKind = WorkItemKind.REVIEW,
    stage: WorkItemStage | None = None,
    parent_work_item_id: str | None = None,
    retry_of_work_item_id: str | None = None,
    run_id: str | None = RUN,
    state: WorkItemState = WorkItemState.QUEUED,
    phase: WorkItemPhase | None = WorkItemPhase.QUEUED,
    created_at: datetime | None = FIXED_TIME,
    error_code: ErrorCode | None = None,
) -> AnalysisWorkItem:
    """Build one registry row with the fixture defaults a test does not override.

    Args:
        work_item_id: `work:<uuid7>` identifier of the row.
        owner_id: Owner the row is scoped to.
        journey_id: Journey the row is scoped to.
        kind: Operation family of the row.
        stage: Child stage, or `None` on a parent.
        parent_work_item_id: Parent the row is a step of, or `None`.
        retry_of_work_item_id: Attempt the row continues, or `None`.
        run_id: Analysis run the row commits through, or `None`.
        state: Outcome the row reports.
        phase: Execution marker, or `None`.
        created_at: Instant the row records, or `None` to default it from the caller's `now`.
        error_code: Closed failure code, or `None`.

    Returns:
        A valid work item whose lease, hold and counters are the "nothing has happened yet" values.
    """
    return AnalysisWorkItem(
        work_item_id=work_item_id,
        owner_id=owner_id,
        journey_id=journey_id,
        kind=kind,
        stage=stage,
        parent_work_item_id=parent_work_item_id,
        retry_of_work_item_id=retry_of_work_item_id,
        run_id=run_id,
        state=state,
        phase=phase,
        revision=1,
        attempt_generation=0,
        lease_token=None,
        lease_expires_at=None,
        dispatch_started_at=None,
        reservation_id=None,
        reserved_cost_micros=None,
        compatibility_digest=None,
        error_code=error_code,
        created_at=created_at,
        updated_at=created_at,
    )


@pytest.fixture()
def engine(migrated_db_path: Path) -> Generator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


def test_a_fresh_database_has_the_work_item_registry_and_its_indexes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty file reaches the head with the registry, every column and the four indexes."""
    database_path = tmp_path / "fresh.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "head")

    with _engine(database_path) as engine:
        assert WORK_TABLE in sa.inspect(engine).get_table_names()
    assert _column_names(database_path, WORK_TABLE) == EXPECTED_COLUMNS
    assert _indexes(database_path, WORK_TABLE) == EXPECTED_INDEXES
    # The revision is the new head, and every table it did not touch is still there.
    assert _head(database_path) == "0007"
    ddl = _stored_ddl(database_path)
    assert "table:owners" in ddl and "table:operation_runs" in ddl
    work_ddl = ddl[f"table:{WORK_TABLE}"]
    # The closed vocabularies, both cascade rules and the self-references are in the stored DDL,
    # because SQLite reflection cannot report a check constraint.
    assert "CONSTRAINT ck_analysis_work_items_kind_known" in work_ddl
    assert "CONSTRAINT ck_analysis_work_items_stage_known" in work_ddl
    assert "CONSTRAINT ck_analysis_work_items_state_known" in work_ddl
    assert "CONSTRAINT ck_analysis_work_items_phase_known" in work_ddl
    assert "CONSTRAINT ck_analysis_work_items_revision_positive" in work_ddl
    assert "CONSTRAINT ck_analysis_work_items_attempt_generation_non_negative" in work_ddl
    assert "CONSTRAINT ck_analysis_work_items_reserved_cost_non_negative" in work_ddl
    assert "fk_analysis_work_items_owner_id_owners" in work_ddl
    assert "fk_analysis_work_items_journey_id_journeys" in work_ddl
    assert "fk_analysis_work_items_parent_work_item_id_analysis_work_items" in work_ddl
    assert "fk_analysis_work_items_retry_of_work_item_id_analysis_work_items" in work_ddl
    assert "fk_analysis_work_items_run_id_operation_runs" in work_ddl
    assert work_ddl.count("ON DELETE CASCADE") == 4
    assert work_ddl.count("ON DELETE SET NULL") == 1


def test_an_upgraded_database_preserves_existing_analysis_runs_and_accepts_a_work_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database at `0006` keeps every stored value and gains the registry on top of it."""
    database_path = tmp_path / "from-0006.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "0006")
    baseline_ddl = _stored_ddl(database_path)
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        connection.execute(insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP))
        connection.execute(
            insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="paused",
                title="Synthetic pre-revision journey",
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360],
                updated_at=FIXED_TIMESTAMP,
                version=1,
            )
        )
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=RUN,
                operation="analyse_job",
                owner_id=OWNER,
                journey_id=JOURNEY,
                idempotency_key=RUN_KEY,
                input_versions={"expected_versions": {}},
                status="complete",
                attempt_count=0,
                started_at=FIXED_TIMESTAMP,
                finished_at=FIXED_TIMESTAMP,
            )
        )
        connection.commit()
    before = _row_snapshot(database_path)

    command.upgrade(config, "head")

    after = _row_snapshot(database_path)
    for table_name, rows in before.items():
        if not rows:
            assert after[table_name] == [], table_name
            continue
        columns = tuple(rows[0])
        assert len(after[table_name]) == len(rows), table_name
        projected = [{column: row[column] for column in columns} for row in after[table_name]]
        assert projected == rows, table_name
    # The registry arrives empty: this revision stores no work item of its own.
    assert after[WORK_TABLE] == []
    # Additive means additive: only the new table and its indexes are new objects, and no earlier
    # object's stored DDL changed at all.
    upgraded_ddl = _stored_ddl(database_path)
    added = set(upgraded_ddl) - set(baseline_ddl)
    assert added == {f"table:{WORK_TABLE}", *(f"index:{name}" for name in EXPECTED_INDEXES)}
    assert not [name for name in baseline_ddl if upgraded_ddl.get(name) != baseline_ddl[name]]
    assert _head(database_path) == "0007"

    # The upgraded database accepts work that names the run it preserved.
    with _engine(database_path) as engine:
        stored = AnalysisWorkItemStore(engine).append(_item(PARENT), now=FIXED_TIME)
        assert stored.work_item_id == PARENT
        assert stored.run_id == RUN
        assert stored.revision == 1
        assert stored.attempt_generation == 0
        assert stored.created_at == FIXED_TIME
        assert stored.updated_at == FIXED_TIME


def test_append_is_idempotent_and_read_filters_by_owner_and_journey(
    migrated_db_path: Path, engine: Engine
) -> None:
    """Re-appending one identifier returns the stored row, and a foreign scope sees nothing."""
    _seed_principals(engine)
    _insert_run(engine)
    store = AnalysisWorkItemStore(engine)

    first = store.append(_item(PARENT), now=FIXED_TIME)
    # A second append of the same identifier carries a different state, and must not overwrite the
    # first row's lease, generation or state: a retry is a new attempt, never an edit of this one.
    changed = _item(PARENT, state=WorkItemState.RUNNING, phase=WorkItemPhase.REQUESTING_MODEL)
    second = store.append(changed, now=LATER_TIME)

    assert first == second
    assert second.state is WorkItemState.QUEUED
    assert second.phase is WorkItemPhase.QUEUED
    assert second.updated_at == FIXED_TIME
    assert store.read(SCOPE, PARENT) == first
    # The foreign owner, the same owner's other journey and the owner-scoped call all read nothing,
    # and each raises the one not-found that carries no details.
    for scope in (OTHER_SCOPE, Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY), OWNER_ONLY_SCOPE):
        with pytest.raises(NotFoundFailure) as refused:
            store.read(scope, PARENT)
        assert refused.value.code is ErrorCode.NOT_FOUND
        assert dict(refused.value.details) == {}
        assert str(refused.value) == str(NotFoundFailure())
    # An unknown identifier is the identical failure, so absence is not an oracle.
    with pytest.raises(NotFoundFailure) as unknown:
        store.read(SCOPE, UNKNOWN)
    assert str(unknown.value) == str(refused.value)
    # Appending a foreign row at the same identifier is a not-found too, not a second row.
    with pytest.raises(NotFoundFailure):
        store.append(
            _item(
                PARENT,
                owner_id=OTHER_OWNER,
                journey_id=STRANGER_JOURNEY,
                run_id=None,
            ),
            now=FIXED_TIME,
        )
    with read_transaction(engine) as connection:
        assert (
            connection.execute(
                select(sa.func.count()).select_from(ANALYSIS_WORK_ITEMS)
            ).scalar_one()
            == 1
        )


def test_latest_returns_the_newest_item_of_one_kind_in_scope(
    migrated_db_path: Path, engine: Engine
) -> None:
    """`latest` picks the newest `created_at` of one kind, ties broken by the identifier."""
    _seed_principals(engine)
    _insert_run(engine)
    store = AnalysisWorkItemStore(engine)

    store.append(_item(EARLIER_JOB, kind=WorkItemKind.JOB, created_at=FIXED_TIME), now=FIXED_TIME)
    store.append(
        _item(LATEST_JOB, kind=WorkItemKind.JOB, created_at=LATER_TIME),
        now=LATER_TIME,
    )
    # A review parent is a different family, so it never displaces the newest job.
    store.append(_item(PARENT, kind=WorkItemKind.REVIEW), now=LATER_TIME)
    # A second journey of the same owner is out of this scope's read.
    store.append(
        _item(
            SECOND_JOURNEY_JOB,
            journey_id=OTHER_JOURNEY,
            kind=WorkItemKind.JOB,
            created_at=LATER_TIME,
            run_id=None,
        ),
        now=LATER_TIME,
    )
    assert store.latest(SCOPE, WorkItemKind.JOB.value) is not None
    assert store.latest(SCOPE, WorkItemKind.JOB.value).work_item_id == LATEST_JOB  # type: ignore[union-attr]
    assert store.latest(SCOPE, WorkItemKind.REVIEW.value).work_item_id == PARENT  # type: ignore[union-attr]
    assert store.latest(OTHER_SCOPE, WorkItemKind.JOB.value) is None
    other_journey_job = store.latest(
        Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY), WorkItemKind.JOB.value
    )
    assert other_journey_job is not None
    assert other_journey_job.work_item_id == SECOND_JOURNEY_JOB

    # Two rows at one frozen instant are decided by the identifier, so a reload sees one answer.
    store.append(_item(TIE_ONE, kind=WorkItemKind.JOB, created_at=LATER_TIME), now=LATER_TIME)
    store.append(_item(TIE_TWO, kind=WorkItemKind.JOB, created_at=LATER_TIME), now=LATER_TIME)
    for _ in range(2):
        newest = store.latest(SCOPE, WorkItemKind.JOB.value)
        assert newest is not None
        assert newest.work_item_id == TIE_TWO


def test_children_are_ordered_by_stage_and_foreign_scope_is_invisible(
    migrated_db_path: Path, engine: Engine
) -> None:
    """Children come back in workflow stage order, and another scope's children never appear."""
    _seed_principals(engine)
    _insert_run(engine)
    store = AnalysisWorkItemStore(engine)

    store.append(_item(PARENT, kind=WorkItemKind.REVIEW), now=FIXED_TIME)
    # Inserted in an order that alphabetical sorting of the stage names would get wrong, so the
    # assertion is about the workflow order rather than about SQLite's default collation.
    for child, stage in (
        (GAPS_CHILD, WorkItemStage.GAPS),
        (CANDIDATE_CHILD, WorkItemStage.CANDIDATE),
        (JOB_CHILD, WorkItemStage.JOB),
    ):
        store.append(
            _item(
                child,
                kind=WorkItemKind.REVIEW,
                stage=stage,
                parent_work_item_id=PARENT,
                state=WorkItemState.PENDING,
                phase=None,
            ),
            now=FIXED_TIME,
        )
    # A child of a foreign parent, and a child of a parent of this owner's other journey.
    store.append(
        _item(
            OTHER_PARENT,
            owner_id=OTHER_OWNER,
            journey_id=STRANGER_JOURNEY,
            kind=WorkItemKind.REVIEW,
            run_id=None,
        ),
        now=FIXED_TIME,
    )
    store.append(
        _item(
            OTHER_CHILD,
            owner_id=OTHER_OWNER,
            journey_id=STRANGER_JOURNEY,
            kind=WorkItemKind.REVIEW,
            stage=WorkItemStage.JOB,
            parent_work_item_id=OTHER_PARENT,
            run_id=None,
        ),
        now=FIXED_TIME,
    )

    children = store.children(SCOPE, PARENT)

    assert tuple(child.stage for child in children) == (
        WorkItemStage.JOB,
        WorkItemStage.CANDIDATE,
        WorkItemStage.GAPS,
    )
    assert tuple(child.work_item_id for child in children) == (
        JOB_CHILD,
        CANDIDATE_CHILD,
        GAPS_CHILD,
    )
    # A foreign parent has no visible children, which is the same answer an unknown parent gives.
    assert store.children(SCOPE, OTHER_PARENT) == ()
    assert store.children(SCOPE, UNKNOWN) == ()
    assert store.children(OWNER_ONLY_SCOPE, PARENT) == ()


def test_journey_and_account_deletion_cascade_the_work_items(
    engine: Engine,
) -> None:
    """Deleting a journey or an account removes its work; a retry survives its predecessor."""
    _seed_principals(engine)
    _insert_run(engine)
    store = AnalysisWorkItemStore(engine)

    store.append(_item(PARENT, kind=WorkItemKind.REVIEW), now=FIXED_TIME)
    store.append(
        _item(
            JOB_CHILD,
            kind=WorkItemKind.REVIEW,
            stage=WorkItemStage.JOB,
            parent_work_item_id=PARENT,
            state=WorkItemState.PENDING,
            phase=None,
        ),
        now=FIXED_TIME,
    )
    # A retry of the job child on a journey of the same owner, so it survives the first journey's
    # deletion and its link to the removed attempt is cleared rather than its row being removed.
    store.append(
        _item(
            RETRY,
            journey_id=OTHER_JOURNEY,
            kind=WorkItemKind.REVIEW,
            stage=WorkItemStage.JOB,
            retry_of_work_item_id=JOB_CHILD,
            run_id=None,
        ),
        now=FIXED_TIME,
    )
    # A retry another owner holds pointing at this account's attempt: the attempt's deletion clears
    # that link instead of removing a row this owner is still owed an answer for.
    store.append(
        _item(
            CROSS_OWNER_RETRY,
            owner_id=OTHER_OWNER,
            journey_id=STRANGER_JOURNEY,
            kind=WorkItemKind.REVIEW,
            stage=WorkItemStage.CANDIDATE,
            retry_of_work_item_id=PARENT,
            run_id=None,
        ),
        now=FIXED_TIME,
    )
    store.append(
        _item(
            OTHER_PARENT,
            owner_id=OTHER_OWNER,
            journey_id=STRANGER_JOURNEY,
            kind=WorkItemKind.REVIEW,
            retry_of_work_item_id=None,
            run_id=None,
        ),
        now=FIXED_TIME,
    )

    # Deleting the first journey removes its parent and child, and leaves the retry and the other
    # account's rows alone with every link to a removed row cleared.
    with write_transaction(engine) as connection:
        connection.execute(delete(JOURNEYS).where(JOURNEYS.c.journey_id == JOURNEY))
    with read_transaction(engine) as connection:
        remaining = {
            str(row.work_item_id): row.retry_of_work_item_id
            for row in connection.execute(select(ANALYSIS_WORK_ITEMS)).all()
        }
    assert remaining == {RETRY: None, CROSS_OWNER_RETRY: None, OTHER_PARENT: None}
    assert (
        AnalysisWorkItemStore(engine)
        .read(Scope(owner_id=OWNER, journey_id=OTHER_JOURNEY), RETRY)
        .retry_of_work_item_id
        is None
    )

    # Account deletion is sequenced: the journeys of the account go first — which is what removes
    # the rest of its work through the journey rule — and only then the anchor row, because
    # `journeys` deliberately refuses to cascade from `owners` (revision `0001`). Nothing of the
    # other account's inventory is touched, even though one of its rows once continued this
    # account's work.
    with write_transaction(engine) as connection:
        connection.execute(delete(JOURNEYS).where(JOURNEYS.c.owner_id == OWNER))
    with read_transaction(engine) as connection:
        after_journeys = sorted(
            str(row.work_item_id) for row in connection.execute(select(ANALYSIS_WORK_ITEMS)).all()
        )
    assert after_journeys == sorted([OTHER_PARENT, CROSS_OWNER_RETRY])
    with write_transaction(engine) as connection:
        connection.execute(delete(OWNERS).where(OWNERS.c.owner_id == OWNER))
    with read_transaction(engine) as connection:
        survivors = sorted(
            str(row.work_item_id) for row in connection.execute(select(ANALYSIS_WORK_ITEMS)).all()
        )
        owners = [str(row[0]) for row in connection.execute(select(OWNERS.c.owner_id)).all()]
        journeys = [str(row[0]) for row in connection.execute(select(JOURNEYS.c.journey_id)).all()]
    assert survivors == sorted([OTHER_PARENT, CROSS_OWNER_RETRY])
    assert owners == [OTHER_OWNER]
    assert journeys == [STRANGER_JOURNEY]


def test_the_registry_has_no_content_or_provider_text_column() -> None:
    """The registry's columns are membership, fence and hold only; none holds private text."""
    columns = tuple(column.name for column in ANALYSIS_WORK_ITEMS.columns)

    assert columns == EXPECTED_COLUMNS
    for name in columns:
        lowered = name.lower()
        for fragment in FORBIDDEN_COLUMN_FRAGMENTS:
            assert fragment not in lowered, f"{name} looks like a content column ({fragment})"
    # The four content-free inspection points this card settles: no prompt, model, usage, request,
    # source or provider column exists, so a status read cannot echo one.
    for absent in (
        "prompt",
        "prompt_version",
        "model",
        "usage",
        "request",
        "request_hash",
        "source_id",
        "response_hash",
        "provider",
        "output_schema_name",
    ):
        assert absent not in columns


# --- Claims, fences and release (INF-A04) ---------------------------------------------------
#
# The executor needs one dispatch decision and one write fence over this registry, and nothing else:
# which row a tick may run, and whether the claim that asks to write still holds it. These tests
# pin those four accessors directly, without a worker, a provider or a route, so a later card can
# change the executor without changing the invariants its writes depend on.


def _queued_job(store: AnalysisWorkItemStore, work_item_id: str, *, created_at: datetime) -> None:
    """Append one queued job row the claim tests can take.

    Args:
        store: Registry over this test's engine.
        work_item_id: `work:<uuid7>` identifier to store.
        created_at: Instant the row records, which is the order `claim_next` reads it in.
    """
    store.append(_item(work_item_id, kind=WorkItemKind.JOB, created_at=created_at), now=created_at)


def test_claim_takes_the_oldest_job_and_advances_its_generation(engine: Engine) -> None:
    """The oldest queued `job` is claimed; the review parent and the newer job wait."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    store.append(_item(PARENT, created_at=FIXED_TIME), now=FIXED_TIME)
    _queued_job(store, EARLIER_JOB, created_at=FIXED_TIME + timedelta(seconds=1))
    _queued_job(store, LATEST_JOB, created_at=LATER_TIME)

    claimed = store.claim_next(holder="worker:one", now=FIXED_TIME, lease_seconds=60)

    assert claimed is not None
    assert claimed.work_item_id == EARLIER_JOB
    assert claimed.state is WorkItemState.RUNNING
    assert claimed.phase is WorkItemPhase.QUEUED
    assert claimed.attempt_generation == 1
    assert claimed.revision == 2
    assert claimed.lease_token is not None
    assert claimed.lease_token.startswith("worker:one:claim:")
    assert claimed.lease_expires_at == FIXED_TIME + timedelta(seconds=60)
    # A review parent has no executor in this card, so the claim left it exactly as it was.
    review = store.read(SCOPE, PARENT)
    assert review.state is WorkItemState.QUEUED
    assert review.attempt_generation == 0
    assert review.lease_token is None
    # The next claim takes the other job, and the third finds nothing rather than raising: an idle
    # poll is not a conflict with the live claim above.
    second = store.claim_next(holder="worker:two", now=FIXED_TIME, lease_seconds=60)
    assert second is not None
    assert second.work_item_id == LATEST_JOB
    assert store.claim_next(holder="worker:two", now=FIXED_TIME, lease_seconds=60) is None


def test_an_expired_or_released_lease_is_reclaimed_and_a_live_one_is_not(engine: Engine) -> None:
    """A live claim is left alone; once it lapses or is released, the next claim takes the row."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    _queued_job(store, EARLIER_JOB, created_at=FIXED_TIME)
    first = store.claim_next(holder="worker:one", now=FIXED_TIME, lease_seconds=60)
    assert first is not None

    # Thirty seconds into a sixty-second lease the row is still somebody's live work.
    assert (
        store.claim_next(
            holder="worker:two", now=FIXED_TIME + timedelta(seconds=30), lease_seconds=60
        )
        is None
    )
    reclaimed = store.claim_next(
        holder="worker:two", now=FIXED_TIME + timedelta(seconds=61), lease_seconds=60
    )
    assert reclaimed is not None
    assert reclaimed.attempt_generation == first.attempt_generation + 1
    assert reclaimed.lease_token is not None
    assert reclaimed.lease_token != first.lease_token
    assert reclaimed.state is WorkItemState.RUNNING

    released_at = FIXED_TIME + timedelta(seconds=90)
    store.release(
        reclaimed,
        holder="worker:two",
        generation=reclaimed.attempt_generation,
        now=released_at,
    )
    released = store.read(SCOPE, EARLIER_JOB)
    # Release gives the row back without claiming it finished: the state stays `running` and the
    # fence is gone, which is what makes an abandoned claim recoverable.
    assert released.state is WorkItemState.RUNNING
    assert released.lease_token is None
    assert released.lease_expires_at is None
    assert released.revision == reclaimed.revision + 1

    third = store.claim_next(holder="worker:three", now=released_at, lease_seconds=60)
    assert third is not None
    assert third.work_item_id == EARLIER_JOB
    assert third.attempt_generation == released.attempt_generation + 1


def test_publish_reports_the_state_and_refuses_a_stale_generation_token_or_scope(
    engine: Engine,
) -> None:
    """Only the claim that holds the row may publish, and a terminal report clears its fence."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    _queued_job(store, EARLIER_JOB, created_at=FIXED_TIME)
    claimed = store.claim_next(holder="worker:one", now=FIXED_TIME, lease_seconds=60)
    assert claimed is not None
    generation = claimed.attempt_generation

    with pytest.raises(StaleLeaseFailure):
        store.publish(
            claimed, holder="worker:one", generation=0, now=FIXED_TIME, state=WorkItemState.FAILED
        )
    with pytest.raises(StaleLeaseFailure):
        store.publish(
            claimed,
            holder="worker:two",
            generation=generation,
            now=FIXED_TIME,
            state=WorkItemState.FAILED,
        )
    with pytest.raises(StaleLeaseFailure):
        store.publish(
            replace(claimed, owner_id=OTHER_OWNER),
            holder="worker:one",
            generation=generation,
            now=FIXED_TIME,
            state=WorkItemState.FAILED,
        )
    untouched = store.read(SCOPE, EARLIER_JOB)
    assert untouched.state is WorkItemState.RUNNING
    assert untouched.phase is WorkItemPhase.QUEUED
    assert untouched.revision == claimed.revision
    assert untouched.error_code is None

    published = store.publish(
        claimed,
        holder="worker:one",
        generation=generation,
        now=LATER_TIME,
        state=WorkItemState.COMPLETE,
        phase=WorkItemPhase.READY,
    )
    assert published.state is WorkItemState.COMPLETE
    assert published.phase is WorkItemPhase.READY
    assert published.lease_token is None
    assert published.lease_expires_at is None
    # The claim is spent: a late write, a renewal or a release of it reports the same stale fence.
    for late in (
        lambda: store.publish(
            published, holder="worker:one", generation=generation, now=LATER_TIME
        ),
        lambda: store.renew(published, holder="worker:one", now=LATER_TIME, lease_seconds=60),
        lambda: store.release(
            published, holder="worker:one", generation=generation, now=LATER_TIME
        ),
    ):
        with pytest.raises(StaleLeaseFailure):
            late()


def test_renew_extends_only_the_claim_it_was_given(engine: Engine) -> None:
    """A renewal moves the expiry of the live claim; a reclaimed row refuses it."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    _queued_job(store, EARLIER_JOB, created_at=FIXED_TIME)
    claimed = store.claim_next(holder="worker:one", now=FIXED_TIME, lease_seconds=60)
    assert claimed is not None

    renewed = store.renew(
        claimed, holder="worker:one", now=FIXED_TIME + timedelta(seconds=30), lease_seconds=60
    )
    assert renewed.lease_expires_at == FIXED_TIME + timedelta(seconds=90)
    assert renewed.revision == claimed.revision + 1
    assert renewed.state is WorkItemState.RUNNING

    reclaimed = store.claim_next(
        holder="worker:two", now=FIXED_TIME + timedelta(seconds=91), lease_seconds=60
    )
    assert reclaimed is not None
    with pytest.raises(StaleLeaseFailure):
        store.renew(
            renewed,
            holder="worker:one",
            now=FIXED_TIME + timedelta(seconds=95),
            lease_seconds=60,
        )

    with pytest.raises(ValueError):
        store.claim_next(holder="worker:three", now=FIXED_TIME, lease_seconds=0)
    with pytest.raises(ValueError):
        store.claim_next(holder="worker:three", now=datetime(2026, 12, 11, 9, 30), lease_seconds=60)


def _hold(engine: Engine, work_item_id: str, *, reservation_id: str, ceiling: int) -> None:
    """Record the open spend hold a reservation port would have written.

    The port owns these two columns; this helper writes them directly because the accessor under
    test must prove that a dispatch marker never exists for a call nobody budgeted.

    Args:
        engine: This test's engine.
        work_item_id: Row the hold belongs to.
        reservation_id: `rsv:<uuid7>` identifier of the open hold.
        ceiling: Held ceiling in integer micro-USD.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.work_item_id == work_item_id)
            .values(reservation_id=reservation_id, reserved_cost_micros=ceiling)
        )


def test_begin_dispatch_marks_only_a_claim_that_names_its_open_hold(engine: Engine) -> None:
    """The marker needs the live claim and the admitted hold, and is written exactly once."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    _queued_job(store, EARLIER_JOB, created_at=FIXED_TIME)
    claimed = store.claim_next(holder="worker:one", now=FIXED_TIME, lease_seconds=60)
    assert claimed is not None

    # No hold is open on the row, so a marker naming one is refused: no call may follow a claim
    # whose budget was never admitted.
    with pytest.raises(StaleLeaseFailure):
        store.begin_dispatch(
            claimed,
            holder="worker:one",
            generation=claimed.attempt_generation,
            now=FIXED_TIME,
            reservation_id=HOLD_ID,
        )
    assert store.read(SCOPE, EARLIER_JOB).dispatch_started_at is None

    _hold(engine, EARLIER_JOB, reservation_id=HOLD_ID, ceiling=900)
    marked = store.begin_dispatch(
        claimed,
        holder="worker:one",
        generation=claimed.attempt_generation,
        now=LATER_TIME,
        reservation_id=HOLD_ID,
    )

    assert marked.dispatch_started_at == LATER_TIME
    assert marked.revision == claimed.revision + 1
    assert marked.state is WorkItemState.RUNNING
    assert marked.reservation_id == HOLD_ID
    assert marked.reserved_cost_micros == 900
    # A marker is written once: a second dispatch of the same attempt writes nothing.
    with pytest.raises(StaleLeaseFailure):
        store.begin_dispatch(
            marked,
            holder="worker:one",
            generation=marked.attempt_generation,
            now=LATER_TIME,
            reservation_id=HOLD_ID,
        )

    # Publishing the interrupted outcome keeps the settlement the port wrote: an outcome write never
    # restates the hold columns it read before the settlement ran.
    with write_transaction(engine) as connection:
        connection.execute(
            sa.update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.work_item_id == EARLIER_JOB)
            .values(reservation_id=None, reserved_cost_micros=900)
        )
    published = store.publish(
        marked,
        holder="worker:one",
        generation=marked.attempt_generation,
        now=LATER_TIME,
        state=WorkItemState.INTERRUPTED,
    )

    assert published.state is WorkItemState.INTERRUPTED
    assert published.lease_token is None
    assert published.dispatch_started_at == LATER_TIME
    assert published.reservation_id is None
    assert published.reserved_cost_micros == 900


def test_result_ready_with_digest_returns_only_finished_work_of_one_digest(engine: Engine) -> None:
    """The retry's adoption read returns finished rows carrying exactly the digest it asks for."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    store.append(
        replace(_item(EARLIER_JOB, kind=WorkItemKind.JOB), compatibility_digest=DIGEST),
        now=FIXED_TIME,
    )
    store.append(
        replace(
            _item(LATEST_JOB, kind=WorkItemKind.JOB, state=WorkItemState.COMPLETE),
            compatibility_digest=DIGEST,
        ),
        now=FIXED_TIME,
    )
    store.append(
        replace(_item(PARENT, state=WorkItemState.COMPLETE), compatibility_digest=OTHER_DIGEST),
        now=FIXED_TIME,
    )
    store.append(
        replace(
            _item(
                RETRY,
                kind=WorkItemKind.JOB,
                state=WorkItemState.FAILED,
                error_code=ErrorCode.PROVIDER_UNAVAILABLE,
            ),
            compatibility_digest=DIGEST,
        ),
        now=FIXED_TIME,
    )

    found = store.result_ready_with_digest(SCOPE, "job", DIGEST)

    # Only the finished job with this digest: the queued attempt, the failed one and the other
    # digest's completed row are all outside the read.
    assert [row.work_item_id for row in found] == [LATEST_JOB]
    assert store.result_ready_with_digest(OTHER_SCOPE, "job", DIGEST) == ()
    assert store.result_ready_with_digest(SCOPE, "job", OTHER_DIGEST) == ()


def test_a_child_is_claimed_by_name_and_a_poll_never_takes_it(engine: Engine) -> None:
    """A workflow names the child it runs; a poll takes parents only, and the claim is fenced."""
    _seed_principals(engine)
    store = AnalysisWorkItemStore(engine)
    _insert_run(engine)
    store.append(_item(PARENT, created_at=FIXED_TIME), now=FIXED_TIME)
    store.append(
        _item(
            PARENT_CHILD,
            stage=WorkItemStage.JOB,
            parent_work_item_id=PARENT,
            run_id=None,
            state=WorkItemState.PENDING,
            phase=None,
            created_at=FIXED_TIME + timedelta(seconds=1),
        ),
        now=FIXED_TIME,
    )
    # A child that a poll could see as ordinary work: the stage is what keeps it out of the queue.
    store.append(
        _item(
            OTHER_CHILD,
            stage=WorkItemStage.CANDIDATE,
            parent_work_item_id=PARENT,
            run_id=None,
            created_at=FIXED_TIME + timedelta(seconds=2),
        ),
        now=FIXED_TIME,
    )
    _queued_job(store, EARLIER_JOB, created_at=FIXED_TIME + timedelta(seconds=3))

    # A poll takes the queued parent and never a child, whatever state the child reports.
    polled = store.claim_next(holder="worker:one", now=FIXED_TIME, lease_seconds=60)
    assert polled is not None
    assert polled.work_item_id == EARLIER_JOB
    assert store.read(SCOPE, OTHER_CHILD).attempt_generation == 0

    child = store.read(SCOPE, PARENT_CHILD)
    claimed = store.claim_child(child, holder="worker:one", now=FIXED_TIME, lease_seconds=60)

    assert claimed.state is WorkItemState.RUNNING
    assert claimed.phase is WorkItemPhase.QUEUED
    assert claimed.attempt_generation == child.attempt_generation + 1
    assert claimed.lease_token is not None
    assert claimed.lease_token.startswith("worker:one:claim:")
    # Each stage is claimed by name, so the sibling is still the workflow's to take...
    sibling = store.claim_child(
        store.read(SCOPE, OTHER_CHILD), holder="worker:one", now=FIXED_TIME, lease_seconds=60
    )
    assert sibling.state is WorkItemState.RUNNING
    # ...and the claim is fenced by the generation the caller read: a second claim of the same read,
    # or a claim of a parent row, writes nothing.
    with pytest.raises(StaleLeaseFailure):
        store.claim_child(child, holder="worker:two", now=FIXED_TIME, lease_seconds=60)
    parent_row = store.read(SCOPE, PARENT)
    with pytest.raises(StaleLeaseFailure):
        store.claim_child(parent_row, holder="worker:one", now=FIXED_TIME, lease_seconds=60)
    assert store.read(SCOPE, PARENT).attempt_generation == parent_row.attempt_generation

    # The attempt records the run it committed through and settles the stage, both under the claim.
    attached = store.attach_run(
        claimed,
        holder="worker:one",
        generation=claimed.attempt_generation,
        now=LATER_TIME,
        run_id=RUN,
    )
    assert attached.run_id == RUN
    settled = store.publish(
        attached,
        holder="worker:one",
        generation=attached.attempt_generation,
        now=LATER_TIME,
        state=WorkItemState.COMPLETE,
        phase=WorkItemPhase.READY,
    )
    assert settled.state is WorkItemState.COMPLETE
    assert settled.run_id == RUN
    assert settled.lease_token is None
    # A settled child keeps its result: publishing again, or renewing the spent claim, is refused.
    with pytest.raises(StaleLeaseFailure):
        store.publish(
            settled, holder="worker:one", generation=settled.attempt_generation, now=LATER_TIME
        )
    with pytest.raises(StaleLeaseFailure):
        store.renew(settled, holder="worker:one", now=LATER_TIME, lease_seconds=60)
