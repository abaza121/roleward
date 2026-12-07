"""X.04: the I2–I4 derived schema, its FTS5 passage index and its scope rules.

Each test proves one part of the card:

* an empty database and a `0004` database both reach `0005`, with every documented table, column,
  index, trigger and the FTS5 virtual table present;
* the passage index is built by the migration on the pinned interpreter, answers a search, and
  never returns a row outside the owner/journey scope the search was filtered by;
* deleting a passage, the source version it belongs to or the journey leaves no retrieval behind,
  and a rebuild reproduces the same stable `span:` identifiers with the same content hash;
* every new scoped table carries its owner and journey columns and the foreign keys a journey
  deletion needs, while the deletion receipt deliberately survives the journey it names;
* the spend ledger stores integer micro-USD, refuses a negative figure, and carries no content
  column; the run lease columns and the journey plan pointers round-trip;
* the additive `RecordType` members are registered with exactly one contract model each, so no
  payload can be stored under a type the store cannot decode;
* the downgrade removes only what `0005` created and leaves every `0004` row intact.

All fixtures are synthetic and offline: every identifier value is a literal, the timestamps are
fixed, and no test reads the wall clock, a model, a search provider or the network. Databases are
real files — a session template copy (`tests/conftest.py`) or a private file migrated for one test —
because WAL, foreign keys and the FTS5 extension are exactly what is under test.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, Engine, delete, func, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    connection_scope,
    create_sqlite_engine,
)
from roleward.adapters.persistence.sqlite.metadata import (
    DELETION_RECEIPTS,
    JOURNEYS,
    LESSONS,
    NOTEBOOKS,
    OPERATION_RUNS,
    OWNERS,
    PASSAGES,
    PLAN_DOCUMENTS,
    PROJECTIONS,
    RECORDS,
    SPEND_LEDGER,
)
from roleward.dev import cli
from roleward.engine.contracts.assessment import Attempt, Evaluation, Observation
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.notebook import LessonSourcePack, NotebookNote, StudySession
from roleward.engine.contracts.planning import Rubric
from roleward.engine.ports.store import RECORD_MODELS, RecordType, record_type_of

#: Alembic configuration for this checkout: `backend/tests/persistence/` -> `backend/`.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: A stable ISO-8601 UTC timestamp: every column is TEXT and no fixture depends on wall-clock time.
FIXED_TIMESTAMP: Final[str] = "2026-12-05T00:00:00Z"

#: Two synthetic principals. The second exists so a scope filter is proven against a real neighbor.
OWNER: Final[str] = "owner:i2i4"
OTHER_OWNER: Final[str] = "owner:i2i4-other"

#: Synthetic journey identifiers; one per owner so the foreign keys are satisfied.
JOURNEY_ID: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000001"
OTHER_JOURNEY_ID: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000002"

#: One captured source version; the passage fixture is cut from it.
SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000003"

#: One passage of that source. The `span:` prefix is the stable D-04 identifier space.
PASSAGE_ID: Final[str] = "span:0190f3a0-0000-7000-8000-000000000004"

#: The synthetic passage text and the two terms it is retrievable by.
PASSAGE_TEXT: Final[str] = "An idempotency key makes an HTTP retry safe to replay."
PRIMARY_TERM: Final[str] = "idempotency"
SECONDARY_TERM: Final[str] = "retry"

#: Identifiers of the other new records, kept literal so no fixture generates one.
PLAN_ID: Final[str] = "plan:0190f3a0-0000-7000-8000-000000000005"
ACTIVITY_ID: Final[str] = "activity:0190f3a0-0000-7000-8000-000000000006"
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-000000000007"
RUBRIC_ID: Final[str] = "rubric:http-retry-safety"
RUBRIC_VERSION: Final[str] = "http-retry-safety/v1"
OBJECTIVE_ID: Final[str] = "objective:api-reliability"
RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-000000000008"
RECEIPT_HASH: Final[str] = "a" * 64

#: The documented column set of every table this revision creates, in creation order. It is the
#: card's table contract written down once, so a renamed, missing or invented column fails here
#: instead of surfacing in a later lane's adapter.
EXPECTED_COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "lessons": (
        "activity_id",
        "version",
        "owner_id",
        "journey_id",
        "pack_id",
        "pack_version",
        "objective_id",
        "objective_version",
        "rubric_id",
        "rubric_version",
        "body",
        "exercise",
        "citation_manifest",
        "content_hash",
        "created_at",
    ),
    "plan_documents": (
        "plan_id",
        "version",
        "owner_id",
        "journey_id",
        "markdown",
        "sections",
        "appendices",
        "narratives",
        "content_hash",
        "created_at",
    ),
    "notebooks": (
        "journey_id",
        "owner_id",
        "plan_id",
        "plan_version",
        "selected_snapshot_ids",
        "excluded_snapshot_ids",
        "active_packs",
        "note_ids",
        "version",
        "updated_at",
    ),
    "passages": (
        "passage_id",
        "owner_id",
        "journey_id",
        "source_id",
        "source_version",
        "chunk_index",
        "span_start",
        "span_end",
        "locator",
        "text",
        "content_hash",
        "created_at",
    ),
    "projections": (
        "owner_id",
        "journey_id",
        "kind",
        "key",
        "watermark",
        "payload",
        "content_hash",
        "updated_at",
    ),
    "deletion_receipts": (
        "owner_id",
        "receipt_hash",
        "target",
        "journey_id",
        "counts",
        "deleted_at",
        "goal_count",
        "skill_profile_count",
        "path_count",
        "progress_count",
    ),
    "spend_ledger": (
        "ledger_seq",
        "owner_id",
        "journey_id",
        "run_id",
        "model",
        "basis",
        "input_tokens",
        "output_tokens",
        "cached_input_tokens",
        "cost_micro_usd",
        "recorded_at",
    ),
}

#: The indexes the revision adds for the documented query paths, with the columns each covers.
EXPECTED_INDEXES: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "ix_lessons_owner_id_journey_id_activity_id_version": (
        "lessons",
        ("owner_id", "journey_id", "activity_id", "version"),
    ),
    "ix_plan_documents_owner_id_journey_id_plan_id_version": (
        "plan_documents",
        ("owner_id", "journey_id", "plan_id", "version"),
    ),
    "ix_notebooks_owner_id_journey_id": ("notebooks", ("owner_id", "journey_id")),
    "ix_passages_owner_id_journey_id_source_id": (
        "passages",
        ("owner_id", "journey_id", "source_id"),
    ),
    "ix_deletion_receipts_owner_id_journey_id": (
        "deletion_receipts",
        ("owner_id", "journey_id"),
    ),
    "ix_spend_ledger_owner_id_recorded_at": ("spend_ledger", ("owner_id", "recorded_at")),
    "ix_spend_ledger_run_id": ("spend_ledger", ("run_id",)),
    "ix_operation_runs_status_lease_expires_at": (
        "operation_runs",
        ("status", "lease_expires_at"),
    ),
}

#: The maintenance triggers that keep the FTS index equal to `passages`.
FTS_TRIGGERS: Final[frozenset[str]] = frozenset(
    {"trg_passages_fts_insert", "trg_passages_fts_delete", "trg_passages_fts_update"}
)

#: The FTS5 shadow tables SQLite creates for a contentful virtual table. Their exact shape is the
#: extension's private state; the test only proves the index is real and not a plain table.
FTS_SHADOW_TABLES: Final[frozenset[str]] = frozenset(
    {
        "passage_fts_data",
        "passage_fts_idx",
        "passage_fts_content",
        "passage_fts_docsize",
        "passage_fts_config",
    }
)

#: Every table this revision creates, plus the two it alters. Stated once for the downgrade test.
NEW_TABLES: Final[frozenset[str]] = frozenset(EXPECTED_COLUMNS)

#: The seven `RecordType` members this revision registers, each with the contract model the store
#: decodes it as. The model must be exactly the one the registry names, not merely a Pydantic one.
NEW_RECORD_TYPES: Final[dict[RecordType, type[StrictModel]]] = {
    RecordType.RUBRIC: Rubric,
    RecordType.PACK: LessonSourcePack,
    RecordType.SESSION: StudySession,
    RecordType.ATTEMPT: Attempt,
    RecordType.EVALUATION: Evaluation,
    RecordType.OBSERVATION: Observation,
    RecordType.NOTE: NotebookNote,
}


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


def _sqlite_master(database_path: Path) -> dict[str, str]:
    """Return the stored `CREATE` statement of every object SQLite owns for a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Mapping of `"<type>:<name>"` to its DDL, excluding SQLite's own `sqlite_*` bookkeeping
        objects. It includes virtual tables, their shadow tables and triggers, which reflection
        does not report.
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


def _table_names(database_path: Path) -> frozenset[str]:
    """Return every table name SQLite reports, including virtual and shadow tables.

    Args:
        database_path: Database file to inspect.

    Returns:
        Table names minus SQLite's own `sqlite_*` bookkeeping table.
    """
    with _engine(database_path) as engine:
        return frozenset(sa.inspect(engine).get_table_names()) - {"sqlite_sequence"}


def _column_names(database_path: Path, table_name: str) -> tuple[str, ...]:
    """Return the column names of one table in physical order.

    Args:
        database_path: Database file to inspect.
        table_name: Table whose columns are wanted.

    Returns:
        Column names as SQLite stores them.
    """
    with _engine(database_path) as engine:
        return tuple(str(column["name"]) for column in sa.inspect(engine).get_columns(table_name))


def _row_snapshot(database_path: Path) -> dict[str, list[dict[str, object]]]:
    """Read every row of every application table as plain column values.

    Args:
        database_path: Database file to read.

    Returns:
        Table name to its rows in primary-key order. The derived FTS5 objects are excluded because
        they are rebuilt state rather than stored application rows.
    """
    snapshot: dict[str, list[dict[str, object]]] = {}
    with _engine(database_path) as engine:
        for table_name in sorted(sa.inspect(engine).get_table_names()):
            # Alembic's own version row and the derived FTS objects are not application rows.
            if table_name in {"alembic_version", "sqlite_sequence"} or table_name.startswith(
                "passage_fts"
            ):
                continue
            table = sa.Table(table_name, sa.MetaData(), autoload_with=engine)
            with connection_scope(engine) as connection:
                rows = connection.execute(select(table).order_by(*table.primary_key.columns))
                snapshot[table_name] = [dict(row) for row in rows.mappings().all()]
    return snapshot


def _insert_principal(connection: Connection, owner_id: str) -> None:
    """Insert one synthetic owner row.

    Args:
        connection: Open connection inside the test's transaction.
        owner_id: Principal to create.
    """
    connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))


def _insert_journey(connection: Connection, journey_id: str, owner_id: str) -> None:
    """Insert one synthetic journey row of the documented shape.

    Args:
        connection: Open connection inside the test's transaction.
        journey_id: Journey to create.
        owner_id: Owner the journey belongs to; it must already exist.
    """
    connection.execute(
        insert(JOURNEYS).values(
            journey_id=journey_id,
            owner_id=owner_id,
            mode="career_transition",
            status="active",
            title="Synthetic I2-I4 schema journey",
            target_date=None,
            hours_per_week=10,
            capacity_minutes=[600, 600],
            updated_at=FIXED_TIMESTAMP,
            version=1,
        )
    )


def _insert_source(connection: Connection, *, owner_id: str, journey_id: str) -> None:
    """Insert one captured source record the passage fixture can be cut from.

    Args:
        connection: Open connection inside the test's transaction.
        owner_id: Owner of the source.
        journey_id: Journey the source is scoped to.
    """
    connection.execute(
        insert(RECORDS).values(
            record_id=SOURCE_ID,
            version=1,
            record_type="source",
            schema_version=1,
            owner_id=owner_id,
            journey_id=journey_id,
            payload={"synthetic": True},
            content_hash="0" * 64,
            created_at=FIXED_TIMESTAMP,
            superseded_by=None,
        )
    )


def _insert_passage(
    connection: Connection,
    *,
    passage_id: str = PASSAGE_ID,
    owner_id: str = OWNER,
    journey_id: str = JOURNEY_ID,
    chunk_index: int = 0,
    text: str = PASSAGE_TEXT,
) -> None:
    """Insert one derived passage of the fixture source version.

    Args:
        connection: Open connection inside the test's transaction.
        passage_id: Stable `span:` identifier of the passage.
        owner_id: Owner the passage is scoped to.
        journey_id: Journey the passage is scoped to.
        chunk_index: Zero-based chunk position inside the source version.
        text: Passage text the FTS trigger indexes.
    """
    connection.execute(
        insert(PASSAGES).values(
            passage_id=passage_id,
            owner_id=owner_id,
            journey_id=journey_id,
            source_id=SOURCE_ID,
            source_version=1,
            chunk_index=chunk_index,
            span_start=0,
            span_end=len(text),
            locator="Synthetic source, paragraph 1",
            text=text,
            content_hash="1" * 64,
            created_at=FIXED_TIMESTAMP,
        )
    )


def _fts_passage_ids(connection: Connection, term: str) -> tuple[str, ...]:
    """Return the passage identifiers FTS5 matches for one term, in index order.

    Args:
        connection: Open connection inside the test's transaction.
        term: FTS5 query term; a plain word, not a query expression.

    Returns:
        Matched `span:` identifiers as text.
    """
    rows = connection.exec_driver_sql(
        "SELECT passage_id FROM passage_fts WHERE passage_fts MATCH ? ORDER BY passage_id",
        (term,),
    ).all()
    return tuple(str(row[0]) for row in rows)


def test_an_empty_database_upgrades_to_0005_with_every_documented_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty file reaches `0005` with the seven tables, the FTS5 index and its triggers."""
    database_path = tmp_path / "empty-0005.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "head")

    with _engine(database_path) as engine, connection_scope(engine) as connection:
        head = str(
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        )
    # `0007_analysis_work_items` is the head the additive work registry brought with it.
    assert head == "0007"
    # The derived FTS5 objects exist exactly once, and the virtual table carries the FTS5 module.
    stored = _sqlite_master(database_path)
    assert "table:passage_fts" in stored
    assert "USING fts5" in stored["table:passage_fts"]
    assert FTS_SHADOW_TABLES <= _table_names(database_path)
    assert {f"trigger:{name}" for name in FTS_TRIGGERS} <= set(stored)

    # Every documented column of every new table is present, in creation order.
    for table_name, columns in EXPECTED_COLUMNS.items():
        assert _column_names(database_path, table_name) == columns, table_name

    # The two altered tables carry exactly the appended columns at the end. `journeys` gained the
    # four `0005` pointers and then the two `0006_goal_layer` goal-layer pointers, in that order.
    assert _column_names(database_path, "journeys")[-6:] == (
        "active_plan_id",
        "active_plan_version",
        "profile_version",
        "job_snapshot_id",
        "goal_version",
        "skill_profile_version",
    )
    assert _column_names(database_path, "operation_runs")[-6:] == (
        "output_schema_name",
        "output_schema_version",
        "lease_owner",
        "lease_expires_at",
        "attempt_count",
        "result_hash",
    )

    with _engine(database_path) as engine:
        inspector = sa.inspect(engine)
        for index_name, (table_name, columns) in EXPECTED_INDEXES.items():
            reflected = {
                str(index["name"]): tuple(str(name) for name in index["column_names"])
                for index in inspector.get_indexes(table_name)
            }
            assert reflected[index_name] == columns, index_name


def test_upgrading_0004_adds_the_derived_schema_without_changing_a_stored_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `0004` database reaches `0005` and not one earlier value changes or is backfilled."""
    database_path = tmp_path / "from-0004.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "0004")
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        _insert_principal(connection, OWNER)
        _insert_journey(connection, JOURNEY_ID, OWNER)
        _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=RUN_ID,
                operation="generate_plan",
                owner_id=OWNER,
                journey_id=JOURNEY_ID,
                idempotency_key="fixture-01:generate-plan:0005",
                input_versions={"expected_versions": {}, "committed_versions": {}},
                status="complete",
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
        # Projecting onto the columns that existed before proves every stored value survived, and
        # an equality of row counts proves nothing was added to a pre-existing table.
        assert len(after[table_name]) == len(rows), table_name
        projected = [{column: row[column] for column in columns} for row in after[table_name]]
        assert projected == rows, table_name
    # None of the new tables is given a row by the upgrade.
    for table_name in NEW_TABLES:
        assert after[table_name] == [], table_name
    # The runner's attempt counter reads zero on a legacy run, because that run has taken no claim;
    # the three facts that did not exist stay NULL. A journey keeps every plan pointer absent.
    assert after["operation_runs"][0]["attempt_count"] == 0
    assert after["operation_runs"][0]["lease_owner"] is None
    assert after["operation_runs"][0]["lease_expires_at"] is None
    assert after["operation_runs"][0]["result_hash"] is None
    assert after["journeys"][0]["active_plan_id"] is None
    assert after["journeys"][0]["active_plan_version"] is None
    assert after["journeys"][0]["profile_version"] is None
    assert after["journeys"][0]["job_snapshot_id"] is None
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        head = str(
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        )
    # The upgraded database records the head `0007_analysis_work_items` established.
    assert head == "0007"


def test_the_passage_index_builds_and_never_returns_an_out_of_scope_row(
    migrated_db_path: Path,
) -> None:
    """A passage is retrievable by its terms, and a scoped search excludes a foreign row."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_principal(connection, OTHER_OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_journey(connection, OTHER_JOURNEY_ID, OTHER_OWNER)
            _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
            _insert_passage(connection)
            connection.commit()

        # The documented search: scope is applied on `passages` and the FTS index only ranks the
        # rows that survived that filter, so a foreign passage can never reach context.
        with connection_scope(engine) as connection:
            scoped = connection.exec_driver_sql(
                "SELECT p.passage_id FROM passages AS p "
                "JOIN passage_fts AS f ON f.passage_id = p.passage_id "
                "WHERE p.owner_id = ? AND p.journey_id = ? "
                "AND passage_fts MATCH ? ORDER BY p.passage_id",
                (OWNER, JOURNEY_ID, PRIMARY_TERM),
            ).all()
            foreign = connection.exec_driver_sql(
                "SELECT p.passage_id FROM passages AS p "
                "JOIN passage_fts AS f ON f.passage_id = p.passage_id "
                "WHERE p.owner_id = ? AND p.journey_id = ? AND passage_fts MATCH ?",
                (OTHER_OWNER, OTHER_JOURNEY_ID, PRIMARY_TERM),
            ).all()
            both_terms = _fts_passage_ids(connection, f"{PRIMARY_TERM} OR {SECONDARY_TERM}")

    assert [str(row[0]) for row in scoped] == [PASSAGE_ID]
    assert [str(row[0]) for row in foreign] == []
    assert both_terms == (PASSAGE_ID,)


def test_deleting_a_passage_or_its_source_leaves_no_retrieval_behind(
    migrated_db_path: Path,
) -> None:
    """The FTS index is deletion-aware: a removed passage, source or journey removes its rows."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
            _insert_passage(connection)
            connection.commit()
            assert _fts_passage_ids(connection, PRIMARY_TERM) == (PASSAGE_ID,)

            # A direct delete removes the retrieval row through the trigger.
            connection.execute(delete(PASSAGES).where(PASSAGES.c.passage_id == PASSAGE_ID))
            connection.commit()
            assert _fts_passage_ids(connection, PRIMARY_TERM) == ()

            # Rebuilding the passage brings its retrieval back; deleting the authoritative source
            # version removes the passage through the composite foreign key and the index with it.
            _insert_passage(connection)
            connection.commit()
            assert _fts_passage_ids(connection, PRIMARY_TERM) == (PASSAGE_ID,)
            connection.execute(delete(RECORDS).where(RECORDS.c.record_id == SOURCE_ID))
            connection.commit()
            remaining = connection.execute(select(func.count()).select_from(PASSAGES)).scalar_one()
            fts_rows = connection.exec_driver_sql("SELECT count(*) FROM passage_fts").scalar_one()

    assert int(remaining) == 0
    assert int(fts_rows) == 0


def test_a_rebuild_reproduces_the_same_stable_passage_ids_and_content(
    migrated_db_path: Path,
) -> None:
    """Dropping and rebuilding the index keeps the `span:` identifiers and the same hashes."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
            _insert_passage(connection)
            connection.commit()
            first = [
                (str(passage_id), int(chunk_index), str(content_hash))
                for passage_id, chunk_index, content_hash in connection.execute(
                    select(
                        PASSAGES.c.passage_id,
                        PASSAGES.c.chunk_index,
                        PASSAGES.c.content_hash,
                    ).order_by(PASSAGES.c.passage_id)
                ).all()
            ]
            first_hits = _fts_passage_ids(connection, PRIMARY_TERM)

            # A rebuild drops the derived rows and writes the same stable identifiers again; the
            # unique `(source_id, source_version, chunk_index)` key is what makes the boundaries
            # reproducible instead of renumbered.
            connection.execute(delete(PASSAGES))
            connection.commit()
            _insert_passage(connection)
            connection.commit()
            second = [
                (str(passage_id), int(chunk_index), str(content_hash))
                for passage_id, chunk_index, content_hash in connection.execute(
                    select(
                        PASSAGES.c.passage_id,
                        PASSAGES.c.chunk_index,
                        PASSAGES.c.content_hash,
                    ).order_by(PASSAGES.c.passage_id)
                ).all()
            ]
            second_hits = _fts_passage_ids(connection, PRIMARY_TERM)

    assert second == first
    assert second_hits == first_hits == (PASSAGE_ID,)


def test_a_second_chunk_index_for_one_source_version_is_refused(migrated_db_path: Path) -> None:
    """The unique boundary key refuses two chunks numbered alike, so a rebuild cannot renumber."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
            _insert_passage(connection)
            connection.commit()

        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            _insert_passage(connection, passage_id="span:0190f3a0-0000-7000-8000-000000000009")


def test_every_new_scoped_table_carries_owner_journey_and_its_foreign_keys(
    migrated_db_path: Path,
) -> None:
    """Scope columns are NOT NULL where the content is journey-owned, and the keys are enforced."""
    with _engine(migrated_db_path) as engine:
        inspector = sa.inspect(engine)
        owner_nullable = {}
        journey_nullable = {}
        foreign_keys = {}
        for table_name in NEW_TABLES:
            columns = {str(column["name"]): column for column in inspector.get_columns(table_name)}
            owner_nullable[table_name] = bool(columns["owner_id"]["nullable"])
            journey_nullable[table_name] = bool(columns["journey_id"]["nullable"])
            foreign_keys[table_name] = {
                (
                    str(key["referred_table"]),
                    tuple(str(name) for name in key["referred_columns"]),
                )
                for key in inspector.get_foreign_keys(table_name)
            }

    for table_name in NEW_TABLES:
        assert owner_nullable[table_name] is False, table_name
    # Journey content is journey-scoped; a passage follows `records.journey_id` and a receipt has
    # no journey foreign key at all because the journey it names is already gone.
    assert journey_nullable["passages"] is True
    assert journey_nullable["deletion_receipts"] is True
    assert journey_nullable["spend_ledger"] is True
    for table_name in NEW_TABLES - {"passages", "deletion_receipts", "spend_ledger"}:
        assert journey_nullable[table_name] is False, table_name

    assert ("owners", ("owner_id",)) in foreign_keys["lessons"]
    assert ("journeys", ("journey_id",)) in foreign_keys["lessons"]
    assert ("journeys", ("journey_id",)) in foreign_keys["notebooks"]
    assert ("journeys", ("journey_id",)) in foreign_keys["projections"]
    assert ("journeys", ("journey_id",)) in foreign_keys["passages"]
    # The passage belongs to one exact stored source version.
    assert ("records", ("record_id", "version")) in foreign_keys["passages"]
    assert ("operation_runs", ("run_id",)) in foreign_keys["spend_ledger"]
    # A deletion receipt has no journey foreign key on purpose; its journey is gone when it is
    # written, and the receipt must outlive it.
    assert ("journeys", ("journey_id",)) not in foreign_keys["deletion_receipts"]

    # The foreign keys are enforced on a real connection, not merely declared.
    with _engine(migrated_db_path) as engine:
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="FOREIGN KEY"),
        ):
            connection.execute(
                insert(LESSONS).values(
                    activity_id=ACTIVITY_ID,
                    version=1,
                    owner_id=OWNER,
                    journey_id="journey:missing",
                    pack_id=PACK_ID,
                    pack_version=1,
                    objective_id=OBJECTIVE_ID,
                    objective_version=1,
                    rubric_id=RUBRIC_ID,
                    rubric_version=RUBRIC_VERSION,
                    body="# Synthetic lesson",
                    exercise="Explain the rule.",
                    citation_manifest=[],
                    content_hash="2" * 64,
                    created_at=FIXED_TIMESTAMP,
                )
            )


def test_deleting_a_journey_removes_derived_rows_and_keeps_the_receipt(
    migrated_db_path: Path,
) -> None:
    """A journey delete cascades through every derived table and leaves the hashed receipt."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
            _insert_passage(connection)
            connection.execute(
                insert(LESSONS).values(
                    activity_id=ACTIVITY_ID,
                    version=1,
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    pack_id=PACK_ID,
                    pack_version=1,
                    objective_id=OBJECTIVE_ID,
                    objective_version=1,
                    rubric_id=RUBRIC_ID,
                    rubric_version=RUBRIC_VERSION,
                    body="# Synthetic lesson",
                    exercise="Explain the rule.",
                    citation_manifest=[],
                    content_hash="2" * 64,
                    created_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(PLAN_DOCUMENTS).values(
                    plan_id=PLAN_ID,
                    version=1,
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    markdown="# Synthetic plan",
                    sections=[{"section": "goals", "markdown": "Synthetic"}],
                    appendices=[{"appendix": "sources", "markdown": "Synthetic"}],
                    narratives=[],
                    content_hash="3" * 64,
                    created_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(NOTEBOOKS).values(
                    journey_id=JOURNEY_ID,
                    owner_id=OWNER,
                    plan_id=PLAN_ID,
                    plan_version=1,
                    selected_snapshot_ids=[SOURCE_ID],
                    excluded_snapshot_ids=[],
                    active_packs=[{"pack_id": PACK_ID, "version": 1}],
                    note_ids=[],
                    version=1,
                    updated_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(PROJECTIONS).values(
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    kind="readiness",
                    key="latest",
                    watermark=0,
                    payload={"state": "synthetic"},
                    content_hash="4" * 64,
                    updated_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(OPERATION_RUNS).values(
                    run_id=RUN_ID,
                    operation="generate_plan",
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    idempotency_key="fixture-01:generate-plan:0006",
                    input_versions={"expected_versions": {}, "committed_versions": {}},
                    status="complete",
                    started_at=FIXED_TIMESTAMP,
                    finished_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(SPEND_LEDGER).values(
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    run_id=RUN_ID,
                    model="synthetic-model",
                    basis="reported",
                    input_tokens=100,
                    output_tokens=50,
                    cached_input_tokens=0,
                    cost_micro_usd=2500,
                    recorded_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(DELETION_RECEIPTS).values(
                    owner_id=OWNER,
                    receipt_hash=RECEIPT_HASH,
                    target="journey",
                    journey_id=JOURNEY_ID,
                    counts=[{"table": "records", "rows": 1}],
                    deleted_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()

            connection.execute(delete(JOURNEYS).where(JOURNEYS.c.journey_id == JOURNEY_ID))
            connection.commit()
            remaining = {
                "lessons": connection.execute(
                    select(func.count()).select_from(LESSONS)
                ).scalar_one(),
                "plan_documents": connection.execute(
                    select(func.count()).select_from(PLAN_DOCUMENTS)
                ).scalar_one(),
                "notebooks": connection.execute(
                    select(func.count()).select_from(NOTEBOOKS)
                ).scalar_one(),
                "passages": connection.execute(
                    select(func.count()).select_from(PASSAGES)
                ).scalar_one(),
                "projections": connection.execute(
                    select(func.count()).select_from(PROJECTIONS)
                ).scalar_one(),
                "spend_ledger": connection.execute(
                    select(func.count()).select_from(SPEND_LEDGER)
                ).scalar_one(),
                "operation_runs": connection.execute(
                    select(func.count()).select_from(OPERATION_RUNS)
                ).scalar_one(),
                "deletion_receipts": connection.execute(
                    select(func.count()).select_from(DELETION_RECEIPTS)
                ).scalar_one(),
            }
            fts_rows = connection.exec_driver_sql("SELECT count(*) FROM passage_fts").scalar_one()

    assert remaining == {
        "lessons": 0,
        "plan_documents": 0,
        "notebooks": 0,
        "passages": 0,
        "projections": 0,
        "spend_ledger": 0,
        "operation_runs": 0,
        # The receipt deliberately outlives the journey; its owner still exists.
        "deletion_receipts": 1,
    }
    assert int(fts_rows) == 0


def test_the_spend_ledger_stores_integer_micro_usd_and_refuses_a_negative_figure(
    migrated_db_path: Path,
) -> None:
    """The ledger keeps an integer amount, allows unknown to stay NULL, and refuses negatives."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            connection.execute(
                insert(OPERATION_RUNS).values(
                    run_id=RUN_ID,
                    operation="generate_plan",
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    idempotency_key="fixture-01:generate-plan:0007",
                    input_versions={},
                    status="complete",
                    started_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(SPEND_LEDGER).values(
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    run_id=RUN_ID,
                    model="synthetic-model",
                    basis="estimated",
                    input_tokens=100,
                    output_tokens=50,
                    cached_input_tokens=None,
                    cost_micro_usd=2500,
                    recorded_at=FIXED_TIMESTAMP,
                )
            )
            # `unknown` is NULL, never zero: the three figures are simply absent.
            connection.execute(
                insert(SPEND_LEDGER).values(
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    run_id=RUN_ID,
                    model="synthetic-model",
                    basis="unknown",
                    input_tokens=None,
                    output_tokens=None,
                    cached_input_tokens=None,
                    cost_micro_usd=None,
                    recorded_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()
            stored = connection.execute(
                select(
                    SPEND_LEDGER.c.basis,
                    SPEND_LEDGER.c.cost_micro_usd,
                    SPEND_LEDGER.c.input_tokens,
                    SPEND_LEDGER.c.output_tokens,
                ).order_by(SPEND_LEDGER.c.ledger_seq)
            ).all()

    assert [tuple(row) for row in stored] == [
        ("estimated", 2500, 100, 50),
        ("unknown", None, None, None),
    ]
    assert isinstance(stored[0][1], int)

    # A negative amount is not a price, so the database refuses it rather than letting the cap
    # arithmetic subtract a spend from the total.
    with _engine(migrated_db_path) as engine:
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="CHECK constraint failed"),
        ):
            connection.execute(
                insert(SPEND_LEDGER).values(
                    owner_id=OWNER,
                    journey_id=None,
                    run_id=RUN_ID,
                    model="synthetic-model",
                    basis="reported",
                    input_tokens=1,
                    output_tokens=1,
                    cached_input_tokens=None,
                    cost_micro_usd=-1,
                    recorded_at=FIXED_TIMESTAMP,
                )
            )

    # No prompt, response or credential column exists on the ledger at all.
    assert _column_names(migrated_db_path, "spend_ledger") == EXPECTED_COLUMNS["spend_ledger"]
    assert "prompt" not in {name.lower() for name in EXPECTED_COLUMNS["spend_ledger"]}


def test_the_run_lease_columns_and_journey_pointers_round_trip(migrated_db_path: Path) -> None:
    """The runner's lease state and the journey's active plan pointers are writable and readable."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            connection.execute(
                insert(OPERATION_RUNS).values(
                    run_id=RUN_ID,
                    operation="generate_plan",
                    owner_id=OWNER,
                    journey_id=JOURNEY_ID,
                    idempotency_key="fixture-01:generate-plan:0008",
                    input_versions={},
                    status="running",
                    started_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()
            connection.execute(
                sa.update(OPERATION_RUNS)
                .where(OPERATION_RUNS.c.run_id == RUN_ID)
                .values(
                    lease_owner="runner:local:1",
                    lease_expires_at="2026-12-05T00:05:00Z",
                    attempt_count=2,
                    result_hash="5" * 64,
                )
            )
            connection.execute(
                sa.update(JOURNEYS)
                .where(JOURNEYS.c.journey_id == JOURNEY_ID)
                .values(
                    active_plan_id=PLAN_ID,
                    active_plan_version=2,
                    profile_version=1,
                    job_snapshot_id=SOURCE_ID,
                )
            )
            connection.commit()
            run_row = connection.execute(
                select(
                    OPERATION_RUNS.c.lease_owner,
                    OPERATION_RUNS.c.lease_expires_at,
                    OPERATION_RUNS.c.attempt_count,
                    OPERATION_RUNS.c.result_hash,
                ).where(OPERATION_RUNS.c.run_id == RUN_ID)
            ).one()
            journey_row = connection.execute(
                select(
                    JOURNEYS.c.active_plan_id,
                    JOURNEYS.c.active_plan_version,
                    JOURNEYS.c.profile_version,
                    JOURNEYS.c.job_snapshot_id,
                ).where(JOURNEYS.c.journey_id == JOURNEY_ID)
            ).one()

    assert tuple(run_row) == (
        "runner:local:1",
        "2026-12-05T00:05:00Z",
        2,
        "5" * 64,
    )
    assert tuple(journey_row) == (PLAN_ID, 2, 1, SOURCE_ID)


def test_one_notebook_per_journey_and_a_stale_selection_version_is_possible_to_detect(
    migrated_db_path: Path,
) -> None:
    """The notebook key is the journey: a second row is refused and the version advances."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            notebook_values: dict[str, object] = {
                "journey_id": JOURNEY_ID,
                "owner_id": OWNER,
                "plan_id": PLAN_ID,
                "plan_version": 1,
                "selected_snapshot_ids": [SOURCE_ID],
                "excluded_snapshot_ids": [],
                "active_packs": [],
                "note_ids": [],
                "version": 1,
                "updated_at": FIXED_TIMESTAMP,
            }
            connection.execute(insert(NOTEBOOKS).values(notebook_values))
            connection.commit()
            current = connection.execute(
                select(NOTEBOOKS.c.version).where(NOTEBOOKS.c.journey_id == JOURNEY_ID)
            ).scalar_one()
            connection.execute(
                sa.update(NOTEBOOKS)
                .where(
                    NOTEBOOKS.c.journey_id == JOURNEY_ID,
                    NOTEBOOKS.c.version == current,
                )
                .values(version=current + 1, updated_at=FIXED_TIMESTAMP)
            )
            connection.commit()
            advanced = connection.execute(
                select(NOTEBOOKS.c.version).where(NOTEBOOKS.c.journey_id == JOURNEY_ID)
            ).scalar_one()

        assert int(current) == 1
        assert int(advanced) == 2

        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            connection.execute(insert(NOTEBOOKS).values(notebook_values))


def test_the_deletion_receipt_is_keyed_by_its_hash_and_carries_no_private_payload(
    migrated_db_path: Path,
) -> None:
    """A receipt is owner-scoped by its hash and has no column that could hold deleted content."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_principal(connection, OTHER_OWNER)
            for owner_id in (OWNER, OTHER_OWNER):
                connection.execute(
                    insert(DELETION_RECEIPTS).values(
                        owner_id=owner_id,
                        receipt_hash=RECEIPT_HASH,
                        target="account",
                        journey_id=None,
                        counts=[{"table": "records", "rows": 0}],
                        deleted_at=FIXED_TIMESTAMP,
                    )
                )
            connection.commit()
            receipts = connection.execute(
                select(
                    DELETION_RECEIPTS.c.owner_id,
                    DELETION_RECEIPTS.c.receipt_hash,
                    DELETION_RECEIPTS.c.target,
                ).order_by(DELETION_RECEIPTS.c.owner_id)
            ).all()

    # The same digest is a different receipt for a different owner, and no identifier was invented.
    assert [tuple(row) for row in receipts] == [
        (OWNER, RECEIPT_HASH, "account"),
        (OTHER_OWNER, RECEIPT_HASH, "account"),
    ]
    assert _column_names(migrated_db_path, "deletion_receipts") == (
        "owner_id",
        "receipt_hash",
        "target",
        "journey_id",
        "counts",
        "deleted_at",
        "goal_count",
        "skill_profile_count",
        "path_count",
        "progress_count",
    )


def test_the_new_record_types_are_registered_with_exactly_one_contract_model() -> None:
    """Every additive `RecordType` member has exactly one registered contract model."""
    for record_type, model in NEW_RECORD_TYPES.items():
        assert RECORD_MODELS[record_type] is model, record_type
        assert record_type_of(model.model_construct()) is record_type
    # The registry invariant the store already relies on still holds with the seven additions.
    assert set(RECORD_MODELS) == set(RecordType)
    assert len(set(RECORD_MODELS.values())) == len(RECORD_MODELS)
    # No new identifier prefix was invented: every value is an existing D-04 type prefix.
    assert {record_type.value for record_type in NEW_RECORD_TYPES} == {
        "rubric",
        "pack",
        "session",
        "attempt",
        "evaluation",
        "observation",
        "note",
    }


def test_the_downgrade_removes_only_what_0005_created_and_keeps_every_earlier_row(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`0005` → `0004` drops its objects, keeps I0–I1 rows and re-upgrades to the same schema."""
    database_path = tmp_path / "downgrade.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "head")
    head_ddl = _sqlite_master(database_path)
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        _insert_principal(connection, OWNER)
        _insert_journey(connection, JOURNEY_ID, OWNER)
        _insert_source(connection, owner_id=OWNER, journey_id=JOURNEY_ID)
        _insert_passage(connection)
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id=RUN_ID,
                operation="generate_plan",
                owner_id=OWNER,
                journey_id=JOURNEY_ID,
                idempotency_key="fixture-01:generate-plan:0009",
                input_versions={},
                status="complete",
                started_at=FIXED_TIMESTAMP,
            )
        )
        connection.commit()
    before = _row_snapshot(database_path)

    command.downgrade(config, "0004")

    # Every `0005` object is gone: no new table, no FTS virtual table or shadow table, no trigger
    # and no appended column on the two tables the revision altered.
    after_downgrade = _sqlite_master(database_path)
    assert NEW_TABLES.isdisjoint(_table_names(database_path))
    assert not {name for name in _table_names(database_path) if name.startswith("passage_fts")}
    assert FTS_TRIGGERS.isdisjoint(
        name.removeprefix("trigger:") for name in after_downgrade if name.startswith("trigger:")
    )
    journey_columns = set(_column_names(database_path, "journeys"))
    assert {
        "active_plan_id",
        "active_plan_version",
        "profile_version",
        "job_snapshot_id",
    }.isdisjoint(journey_columns)
    run_columns = set(_column_names(database_path, "operation_runs"))
    assert {"lease_owner", "lease_expires_at", "attempt_count", "result_hash"}.isdisjoint(
        run_columns
    )
    # The `0004` output-schema columns were not this revision's and survive the downgrade.
    assert {"output_schema_name", "output_schema_version"} <= run_columns
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        recorded = str(
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        )
    assert recorded == "0004"

    # The rows this revision did not create are untouched, including the source and the run. Each
    # pre-existing row is projected onto the columns the downgraded table still has, so the columns
    # the downgrade removed cannot hide a changed value.
    after = _row_snapshot(database_path)
    for table_name in ("owners", "journeys", "records", "operation_runs"):
        assert len(after[table_name]) == len(before[table_name]), table_name
        columns = tuple(after[table_name][0]) if after[table_name] else ()
        projected = [{column: row[column] for column in columns} for row in before[table_name]]
        assert after[table_name] == projected, table_name

    # Re-upgrading reproduces exactly the schema the first upgrade produced.
    command.upgrade(config, "head")
    assert _sqlite_master(database_path) == head_ddl
    assert [row["run_id"] for row in _row_snapshot(database_path)["operation_runs"]] == [RUN_ID]


def test_the_0005_revision_is_recorded_in_the_manifest() -> None:
    """The revision manifest names `0005`, so `check-migrations` can prove its bytes unchanged."""
    revision_path = cli.MIGRATIONS_DIRECTORY / "versions" / "0005_i2_i4_derived.py"

    assert revision_path.is_file()
    # The manifest check fails for a revision file the manifest does not record, so a clean result
    # is what proves this revision is recorded with its current bytes.
    assert cli.check_revision_manifest().problems == ()
