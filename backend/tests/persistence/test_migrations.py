"""Migration tests for the schema baseline, its additive revisions, its pragmas and its manifest.

Each test proves one acceptance criterion of tasks C1, H1, I1-01 and X.04 (plan sections 6.2 and
7.2):

* `alembic upgrade head` on an empty file creates every documented table and index, including the
  `0002` account and session tables, the `0003` one-active-journey index, the `0004` I1 objects and
  the `0005` I2–I4 derived and accounting objects;
* `alembic check` reports no pending metadata diff, so `metadata.py` and the revision set agree;
* `downgrade base` then `upgrade head` reproduces the same schema;
* the account and session tables carry the documented keys, unique constraints and expiry check;
* foreign keys are enforced on a real connection, so an orphan insert fails;
* the connection reports WAL, the busy timeout, `foreign_keys` and `synchronous=NORMAL`;
* deleting a journey cascades to its journey-scoped rows and leaves the owner alone;
* a database at `0003` gains the I1 and I2–I4 objects without changing one value of an I0 row;
* the source index refuses a second version of a captured source and no other record type;
* the shared catalog keeps several alias candidates for one normalised string;
* run metadata round-trips output-schema identity and checkpoint state, and an I0-shaped run stays
  readable without it;
* the commit path refuses a second version of a single-version record before any insert;
* the derived FTS5 index is left out of the metadata comparison and of these table-set assertions,
  because Core metadata cannot declare a virtual table; `test_i2_i4_schema.py` proves it directly;
* editing a revision changes its SHA-256 and fails `roleward.dev check-migrations`;
* importing the application and the engine module opens no connection and creates no file.

Databases are real files copied from the session template (`tests/conftest.py`), never `:memory:`,
because WAL, the busy timeout and file locking are exactly what is under test.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import (
    CheckConstraint,
    Connection,
    Engine,
    ForeignKeyConstraint,
    PrimaryKeyConstraint,
    UniqueConstraint,
    delete,
    func,
    insert,
    select,
)
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    OperationRun,
    SqliteCommitter,
    require_single_version,
)
from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    connection_scope,
    create_sqlite_engine,
)
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    CANONICAL_ALIASES,
    CANONICAL_ENTRIES,
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    METADATA,
    NAMING_CONVENTION,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure

#: Alembic configuration for this checkout: `backend/tests/persistence/` -> `backend/`.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: Application tables revision `0001_init`, revision `0002_accounts_and_sessions`, revision
#: `0004_i1_records`, revision `0005_i2_i4_derived`, revision `0006_goal_layer` and revision
#: `0007_analysis_work_items` must create (plan section 6.2 plus H1's two auth tables, I1's catalog
#: and checkpoints, the I2-I4 derived and accounting tables, the two I5 versioned goal-layer tables
#: and the analysis work registry the async inference work joins through).
EXPECTED_TABLES: Final[frozenset[str]] = frozenset(
    {
        "owners",
        "journeys",
        "records",
        "events",
        "operation_runs",
        "idempotency_keys",
        "accounts",
        "sessions",
        "canonical_entries",
        "canonical_aliases",
        "operation_run_checkpoints",
        "lessons",
        "plan_documents",
        "notebooks",
        "passages",
        "projections",
        "deletion_receipts",
        "spend_ledger",
        "goals",
        "skill_profiles",
        "analysis_work_items",
    }
)

#: The derived lexical index `0005_i2_i4_derived` creates as raw FTS5 DDL, and the prefix FTS5 uses
#: for its private shadow tables. Core metadata cannot declare a virtual table, so `alembic check`
#: filters exactly these names (`migrations/env.py`) and these helpers do the same: the table-set
#: assertions stay about the schema `metadata.py` owns, while `test_i2_i4_schema.py` proves the
#: virtual table, its shadow tables and its maintenance triggers really exist.
FTS_VIRTUAL_TABLE: Final[str] = "passage_fts"
FTS_SHADOW_TABLE_PREFIX: Final[str] = "passage_fts_"

#: The documented query-path indexes and uniqueness rules, with the columns each one covers:
#: the four baseline indexes, H1's session-expiry index, H2's partial unique index, I1-01's
#: catalog, checkpoint and source indexes, and the eight read paths `0005_i2_i4_derived` adds (plan
#: section 6.2, plan §7.2). The `uq_journeys_one_active` and `uq_records_source_single_version`
#: entries are partial, which is why those revisions name them explicitly instead of letting the
#: naming convention derive an `ix_` name.
EXPECTED_INDEXES: Final[dict[str, tuple[str, tuple[str, ...]]]] = {
    "ix_journeys_owner_id_status": ("journeys", ("owner_id", "status")),
    "ix_records_owner_id_journey_id_record_type": (
        "records",
        ("owner_id", "journey_id", "record_type"),
    ),
    "ix_events_owner_id_journey_id_event_seq": ("events", ("owner_id", "journey_id", "event_seq")),
    "ix_operation_runs_owner_id_status": ("operation_runs", ("owner_id", "status")),
    "ix_sessions_expires_at": ("sessions", ("expires_at",)),
    "uq_journeys_one_active": ("journeys", ("owner_id",)),
    "uq_records_source_single_version": ("records", ("record_id",)),
    "ix_canonical_entries_catalog_version_kind": (
        "canonical_entries",
        ("catalog_version", "kind"),
    ),
    "ix_canonical_aliases_canonical_id_catalog_version": (
        "canonical_aliases",
        ("canonical_id", "catalog_version"),
    ),
    "ix_operation_run_checkpoints_owner_id_journey_id_run_id": (
        "operation_run_checkpoints",
        ("owner_id", "journey_id", "run_id"),
    ),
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

#: Head revision the whole revision set produces; INF-A01 appends `0007` to `0006`.
EXPECTED_HEAD: Final[str] = "0007"

#: Tables owned by Alembic or SQLite rather than by a revision, so a downgrade leaves them.
SYSTEM_TABLES: Final[frozenset[str]] = frozenset({"alembic_version", "sqlite_sequence"})

#: Indexes named deliberately instead of by the `ix_` convention, with the prefix each carries.
#:
#: A uniqueness rule is named `uq_` so the name states the rule; `metadata.JOURNEYS` and
#: `0003_one_active_journey` agree on the first name, and `metadata.RECORDS` and `0004_i1_records`
#: agree on the second, which is what keeps `alembic check` clean. Every other index still follows
#: the derived `ix_<table>_<columns>` form.
EXPLICIT_INDEX_NAMES: Final[dict[str, str]] = {
    "uq_journeys_one_active": "uq",
    "uq_records_source_single_version": "uq",
}

#: Expected name prefix per constraint type; the naming convention is what batch rebuilds rely on.
CONSTRAINT_PREFIXES: Final[dict[type[object], str]] = {
    PrimaryKeyConstraint: "pk_",
    ForeignKeyConstraint: "fk_",
    UniqueConstraint: "uq_",
    CheckConstraint: "ck_",
}

#: A stable ISO-8601 timestamp: every column is TEXT and no fixture depends on wall-clock time.
FIXED_TIMESTAMP: Final[str] = "2026-12-04T00:00:00Z"

#: The same instant as an aware `datetime`, which is what the commit path's run carries.
FIXED_TIMESTAMP_DATETIME: Final[datetime] = datetime(2026, 12, 4, tzinfo=UTC)

#: The demo principal these tests write as, and the owner-only scope a run is committed in.
OWNER: Final[str] = "owner:metadata"

#: Owner and journey scope used by the run-provenance tests; both are synthetic identifiers.
SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=None)

#: A captured source: the D-04 `source` prefix plus a lowercase UUIDv7.
SOURCE_ID: Final[str] = "source:0190f3a0-7777-7000-8000-abcdefabcdef"

#: A versioned record that must keep its history, so the source index can be shown to be narrow.
GAP_ID: Final[str] = "gap:0190f3a0-9999-7000-8000-abcdefabcdef"

#: Two reviewed canonical entries that share one normalised alias, which is why resolution may end
#: ambiguous instead of silently merging them.
SKILL_ID: Final[str] = "skill:api-idempotency"
CONCEPT_ID: Final[str] = "concept:idempotency-key"
SHARED_ALIAS: Final[str] = "idempotency key"

#: Reviewed catalog version every `canonical_entries`/`canonical_aliases` fixture row belongs to.
CATALOG_VERSION: Final[int] = 1

#: Imports an application startup touches, then prints what it resolved. It runs in a subprocess so
#: a module already imported by another test cannot hide a side effect.
IMPORT_PROBE: Final[str] = """
import roleward
import roleward.adapters.persistence.sqlite.engine as sqlite_engine
import roleward.adapters.persistence.sqlite.metadata as metadata

print(sqlite_engine.database_path_from_env())
print(",".join(sorted(metadata.METADATA.tables)))
"""


def _alembic_config(monkeypatch: pytest.MonkeyPatch, database_path: Path) -> Config:
    """Point one Alembic run at `database_path` through the documented environment variable.

    Args:
        monkeypatch: pytest patcher; the variable is restored when the test ends.
        database_path: Database file the revision set should migrate.

    Returns:
        A config for `backend/alembic.ini`, whose script location is the migrations directory of
        this checkout.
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


def _is_derived_fts_object(name: str) -> bool:
    """Report whether a SQLite table name is the derived FTS5 index or one of its shadow tables.

    Args:
        name: Table name returned by reflection or read from `sqlite_master`.

    Returns:
        True for `passage_fts` itself and for every `passage_fts_*` shadow table FTS5 creates for
        it. Those objects are created by raw DDL rather than by Core metadata, so the helpers that
        compare a database with `EXPECTED_TABLES` deliberately leave them out; the schema test
        asserts them directly.
    """
    return name == FTS_VIRTUAL_TABLE or name.startswith(FTS_SHADOW_TABLE_PREFIX)


def _application_tables(database_path: Path) -> frozenset[str]:
    """Return the application table names present in a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Table names excluding the Alembic version table, SQLite's own bookkeeping table and the
        derived FTS5 objects, which `metadata.py` does not own.
    """
    with _engine(database_path) as engine:
        inspector = sa.inspect(engine)
        return frozenset(
            name
            for name in inspector.get_table_names()
            if name not in SYSTEM_TABLES and not _is_derived_fts_object(name)
        )


def _schema_snapshot(database_path: Path) -> dict[str, object]:
    """Describe every table, column, key and index of a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        A JSON-comparable description keyed by table name. Two databases with the same structure
        produce equal snapshots, which is what the downgrade/upgrade round-trip test compares.
    """
    snapshot: dict[str, object] = {}
    with _engine(database_path) as engine:
        inspector = sa.inspect(engine)
        for table_name in sorted(inspector.get_table_names()):
            snapshot[table_name] = {
                "columns": [
                    (
                        str(column["name"]),
                        str(column["type"]),
                        bool(column["nullable"]),
                        str(column["default"]),
                    )
                    for column in inspector.get_columns(table_name)
                ],
                "foreign_keys": sorted(
                    (
                        tuple(str(name) for name in key["constrained_columns"]),
                        str(key["referred_table"]),
                        tuple(str(name) for name in key["referred_columns"]),
                    )
                    for key in inspector.get_foreign_keys(table_name)
                ),
                "indexes": sorted(
                    (
                        str(index["name"]),
                        tuple(str(name) for name in index["column_names"]),
                        bool(index["unique"]),
                    )
                    for index in inspector.get_indexes(table_name)
                ),
                "primary_key": tuple(
                    str(name)
                    for name in inspector.get_pk_constraint(table_name)["constrained_columns"]
                ),
                "unique": sorted(
                    (
                        str(constraint["name"]),
                        tuple(str(name) for name in constraint["column_names"]),
                    )
                    for constraint in inspector.get_unique_constraints(table_name)
                ),
            }
    return snapshot


def _pragmas(connection: sa.Connection) -> dict[str, int | str]:
    """Read the four documented pragmas from one connection.

    Args:
        connection: Open connection from the engine factory.

    Returns:
        Observed pragma values keyed by pragma name; integers stay integers, journal modes are text.
    """
    observed: dict[str, int | str] = {}
    for name in ("journal_mode", "busy_timeout", "foreign_keys", "synchronous"):
        value = connection.exec_driver_sql(f"PRAGMA {name}").scalar_one()
        observed[name] = value if isinstance(value, int) else str(value)
    return observed


def _stored_ddl(database_path: Path) -> dict[str, str]:
    """Return the DDL SQLite stored for every table and index of a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Mapping of `"<type>:<name>"` to the stored `CREATE` statement, excluding SQLite's own
        `sqlite_*` bookkeeping objects and the derived FTS5 virtual table with its shadow tables.
        The FTS maintenance triggers are kept: they are part of what this revision adds.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        rows = (
            connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            )
            .mappings()
            .all()
        )
    return {
        f"{row['type']}:{row['name']}": str(row["sql"] or "")
        for row in rows
        if not (row["type"] == "table" and _is_derived_fts_object(str(row["name"])))
    }


def _row_snapshot(database_path: Path) -> dict[str, list[dict[str, object]]]:
    """Read every row of every application table as plain column values.

    Args:
        database_path: Database file to read.

    Returns:
        Table name to its rows in primary-key order, each row a column-name-to-value mapping. Two
        databases holding the same values produce equal snapshots, which is how an upgrade proves it
        left every existing row alone.
    """
    snapshot: dict[str, list[dict[str, object]]] = {}
    with _engine(database_path) as engine:
        for table_name in sorted(_application_tables(database_path)):
            # The table is reflected from the database under test rather than taken from the
            # metadata, so the comparison sees the columns that are really there.
            table = sa.Table(table_name, sa.MetaData(), autoload_with=engine)
            with connection_scope(engine) as connection:
                rows = connection.execute(
                    select(table).order_by(*table.primary_key.columns)
                ).mappings()
                snapshot[table_name] = [dict(row) for row in rows.all()]
    return snapshot


def _insert_canonical_entry(
    connection: Connection, *, canonical_id: str, kind: str, label: str
) -> None:
    """Insert one reviewed catalog entry of the fixture catalog version.

    Args:
        connection: Open connection inside the test's transaction.
        canonical_id: D-04 canonical slug the entry is keyed by.
        kind: Canonical kind of the entry, for example `skill`.
        label: Human-readable label of the entry.
    """
    connection.execute(
        insert(CANONICAL_ENTRIES).values(
            canonical_id=canonical_id,
            catalog_version=CATALOG_VERSION,
            kind=kind,
            label=label,
            definition="Synthetic definition for the migration fixture.",
            status="approved",
            provenance={"kind": "authored", "note": "synthetic fixture"},
            created_at=FIXED_TIMESTAMP,
            reviewed_at=FIXED_TIMESTAMP,
        )
    )


def _insert_record_row(
    connection: Connection, *, record_id: str, version: int, record_type: str
) -> None:
    """Insert one `records` row of the given type and version for the fixture owner.

    Args:
        connection: Open connection inside the test's transaction.
        record_id: Record identifier the row is keyed by.
        version: Record version to store.
        record_type: Stored record type; `source` is the single-version type.
    """
    connection.execute(
        insert(RECORDS).values(
            record_id=record_id,
            version=version,
            record_type=record_type,
            schema_version=1,
            owner_id=OWNER,
            journey_id=None,
            payload={"synthetic": True},
            content_hash="2" * 64,
            created_at=FIXED_TIMESTAMP,
            superseded_by=None,
        )
    )


def test_upgrade_from_an_empty_file_creates_the_documented_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Migrating an empty file creates every table, the five indexes and the version row."""
    database_path = tmp_path / "empty.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "head")

    assert _application_tables(database_path) == EXPECTED_TABLES
    with _engine(database_path) as engine:
        inspector = sa.inspect(engine)
        for index_name, (table_name, columns) in EXPECTED_INDEXES.items():
            reflected = {
                str(index["name"]): tuple(str(name) for name in index["column_names"])
                for index in inspector.get_indexes(table_name)
            }
            assert reflected[index_name] == columns
        with connection_scope(engine) as connection:
            head = str(
                connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
            )
    assert head == EXPECTED_HEAD


def test_alembic_check_reports_no_pending_metadata_diff(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The migrated database and `metadata.py` agree; a drift would make `alembic check` raise."""
    config = _alembic_config(monkeypatch, migrated_db_path)

    assert command.check(config) is None


def test_downgrade_then_upgrade_reproduces_the_same_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`downgrade base` empties the schema and the next `upgrade head` rebuilds it identically."""
    database_path = tmp_path / "round-trip.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "head")
    first = _schema_snapshot(database_path)

    command.downgrade(config, "base")
    assert _application_tables(database_path) == frozenset()

    command.upgrade(config, "head")
    assert _schema_snapshot(database_path) == first


def test_upgrade_from_0001_adds_the_auth_tables_without_rebuilding_the_baseline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database already at `0001` gains exactly the two auth tables and the session index."""
    database_path = tmp_path / "from-0001.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "0001")
    baseline_tables = _application_tables(database_path)
    baseline_ddl = _stored_ddl(database_path)

    command.upgrade(config, "head")

    assert baseline_tables == EXPECTED_TABLES - {
        "accounts",
        "sessions",
        "canonical_entries",
        "canonical_aliases",
        "operation_run_checkpoints",
        "lessons",
        "plan_documents",
        "notebooks",
        "passages",
        "projections",
        "deletion_receipts",
        "spend_ledger",
        "goals",
        "skill_profiles",
        "analysis_work_items",
    }
    assert _application_tables(database_path) == EXPECTED_TABLES
    upgraded_ddl = _stored_ddl(database_path)
    # Additive means additive: `0002` adds two tables and one index, `0003` the one-active index,
    # `0004` three tables, four indexes and two nullable `operation_runs` columns, `0005` seven
    # tables, eight indexes, three FTS triggers and eight appended columns on `journeys` and
    # `operation_runs`, and `0007` one table with its four indexes. Only the last two touch a `0001`
    # object, and only by appending column definitions in place; no baseline table is rebuilt and no
    # baseline index is recreated.
    assert set(upgraded_ddl) - set(baseline_ddl) == {
        "table:accounts",
        "table:sessions",
        "table:canonical_entries",
        "table:canonical_aliases",
        "table:operation_run_checkpoints",
        "table:lessons",
        "table:plan_documents",
        "table:notebooks",
        "table:passages",
        "table:projections",
        "table:deletion_receipts",
        "table:spend_ledger",
        "table:goals",
        "table:skill_profiles",
        "table:analysis_work_items",
        "index:ix_sessions_expires_at",
        "index:uq_journeys_one_active",
        "index:uq_records_source_single_version",
        "index:ix_canonical_entries_catalog_version_kind",
        "index:ix_canonical_aliases_canonical_id_catalog_version",
        "index:ix_operation_run_checkpoints_owner_id_journey_id_run_id",
        "index:ix_lessons_owner_id_journey_id_activity_id_version",
        "index:ix_plan_documents_owner_id_journey_id_plan_id_version",
        "index:ix_notebooks_owner_id_journey_id",
        "index:ix_passages_owner_id_journey_id_source_id",
        "index:ix_deletion_receipts_owner_id_journey_id",
        "index:ix_spend_ledger_owner_id_recorded_at",
        "index:ix_spend_ledger_run_id",
        "index:ix_operation_runs_status_lease_expires_at",
        "index:ix_analysis_work_items_owner_id_journey_id_kind_created_at",
        "index:ix_analysis_work_items_state_lease_expires_at",
        "index:ix_analysis_work_items_parent_work_item_id_stage",
        "index:ix_analysis_work_items_compatibility_digest",
        "trigger:trg_passages_fts_insert",
        "trigger:trg_passages_fts_delete",
        "trigger:trg_passages_fts_update",
    }
    readded = {node for node in baseline_ddl if upgraded_ddl[node] != baseline_ddl[node]}
    assert readded == {"table:journeys", "table:operation_runs"}
    # The two changed tables differ only by the columns `0004` and `0005` appended: removing those
    # definitions from the stored DDL reproduces the `0001` table byte for byte.
    assert (
        upgraded_ddl["table:operation_runs"].replace(
            "output_schema_name TEXT, output_schema_version INTEGER, lease_owner TEXT, "
            "lease_expires_at TEXT, attempt_count INTEGER DEFAULT 0 NOT NULL, result_hash TEXT, ",
            "",
        )
        == baseline_ddl["table:operation_runs"]
    )
    assert (
        upgraded_ddl["table:journeys"].replace(
            "version INTEGER NOT NULL, active_plan_id TEXT, active_plan_version INTEGER, "
            "profile_version INTEGER, job_snapshot_id TEXT, goal_version INTEGER, "
            "skill_profile_version INTEGER, ",
            "version INTEGER NOT NULL, ",
        )
        == baseline_ddl["table:journeys"]
    )
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        assert (
            str(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one())
            == EXPECTED_HEAD
        )


def test_upgrade_from_0003_keeps_every_i0_row_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A database at `0003` gains the I1 objects and not one stored value changes."""
    database_path = tmp_path / "from-0003.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "0003")
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        # One row of every I0 table, so the assertion is about real stored values rather than an
        # empty table that could trivially stay empty.
        connection.execute(
            insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP),
        )
        connection.execute(
            insert(JOURNEYS).values(
                journey_id="journey:0190f3a0-6666-7000-8000-abcdefabcdef",
                owner_id=OWNER,
                mode="career_transition",
                status="active",
                title="Synthetic upgrade journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 600],
                updated_at=FIXED_TIMESTAMP,
                version=1,
            )
        )
        _insert_record_row(connection, record_id=GAP_ID, version=1, record_type="gap")
        connection.execute(
            insert(EVENTS).values(
                event_id="event:0190f3a0-6666-7000-8000-abcdefabcdef",
                owner_id=OWNER,
                journey_id=None,
                event_type="journey.created",
                aggregate_type="journal",
                aggregate_id="journey:0190f3a0-6666-7000-8000-abcdefabcdef",
                aggregate_version=1,
                operation_run_id=None,
                payload={"synthetic": True},
                occurred_at=FIXED_TIMESTAMP,
            )
        )
        connection.execute(
            insert(OPERATION_RUNS).values(
                run_id="run:0190f3a0-6666-7000-8000-abcdefabcdef",
                operation="analyse_job",
                owner_id=OWNER,
                journey_id=None,
                idempotency_key="fixture-01:analyse-job:legacy",
                input_versions={"expected_versions": {}, "committed_versions": {}},
                status="complete",
                started_at=FIXED_TIMESTAMP,
                finished_at=FIXED_TIMESTAMP,
            )
        )
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=OWNER,
                operation="analyse_job",
                key="fixture-01:analyse-job:legacy",
                request_hash="3" * 64,
                run_id="run:0190f3a0-6666-7000-8000-abcdefabcdef",
                response_hash=None,
                created_at=FIXED_TIMESTAMP,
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
        # Each row keeps the value it had. The columns `0004` appends to `operation_runs` and the
        # columns `0005` appends to `journeys` and `operation_runs` are the only new keys, and they
        # are excluded by projecting onto the columns that existed before.
        assert len(after[table_name]) == len(rows), table_name
        projected = [{column: row[column] for column in columns} for row in after[table_name]]
        assert projected == rows, table_name
    assert after["canonical_entries"] == []
    assert after["canonical_aliases"] == []
    assert after["operation_run_checkpoints"] == []
    # A run written before this revision reads back with no output-schema claim, which is what makes
    # "legacy runs remain readable" true without a backfill.
    assert after["operation_runs"][0]["output_schema_name"] is None
    assert after["operation_runs"][0]["output_schema_version"] is None
    # The runner columns are equally truthful: no lease and no result existed, and a run that
    # predates the runner has taken no claim, so `attempt_count` reads zero rather than NULL.
    assert after["operation_runs"][0]["lease_owner"] is None
    assert after["operation_runs"][0]["lease_expires_at"] is None
    assert after["operation_runs"][0]["result_hash"] is None
    assert after["operation_runs"][0]["attempt_count"] == 0
    # A journey written before this revision keeps every plan pointer absent; it is not given an
    # invented plan or profile version by the upgrade.
    assert after["journeys"][0]["active_plan_id"] is None
    assert after["journeys"][0]["active_plan_version"] is None
    assert after["journeys"][0]["profile_version"] is None
    assert after["journeys"][0]["job_snapshot_id"] is None
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        assert (
            str(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one())
            == EXPECTED_HEAD
        )


def test_the_source_index_refuses_a_second_version_of_a_captured_source(
    migrated_db_path: Path,
) -> None:
    """A source snapshot is one immutable version; every other record type keeps its history."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP),
            )
            _insert_record_row(connection, record_id=SOURCE_ID, version=1, record_type="source")
            connection.commit()

        # Version 2 of the same captured source is what a naive "edit the snapshot" flow would
        # write, and it is refused by the database rather than by a caller's memory of the rule.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            _insert_record_row(connection, record_id=SOURCE_ID, version=2, record_type="source")

        # The predicate covers the `source` type only: an ordinary versioned record still gains a
        # second version, which an unconditional unique index on `record_id` would have refused.
        with connection_scope(engine) as connection:
            _insert_record_row(connection, record_id=GAP_ID, version=1, record_type="gap")
            _insert_record_row(connection, record_id=GAP_ID, version=2, record_type="gap")
            connection.commit()
            stored = [
                (str(record_id), int(version))
                for record_id, version in connection.execute(
                    select(RECORDS.c.record_id, RECORDS.c.version).order_by(
                        RECORDS.c.record_id, RECORDS.c.version
                    )
                ).all()
            ]

    assert stored == [(GAP_ID, 1), (GAP_ID, 2), (SOURCE_ID, 1)]


def test_the_shared_catalog_holds_several_alias_candidates_for_one_normalised_string(
    migrated_db_path: Path,
) -> None:
    """One normalised alias may name two reviewed entries, and no alias escapes its version."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_canonical_entry(connection, canonical_id=SKILL_ID, kind="skill", label="API")
            _insert_canonical_entry(
                connection, canonical_id=CONCEPT_ID, kind="concept", label="Idempotency key"
            )
            for canonical_id in (SKILL_ID, CONCEPT_ID):
                connection.execute(
                    insert(CANONICAL_ALIASES).values(
                        alias=SHARED_ALIAS,
                        canonical_id=canonical_id,
                        catalog_version=CATALOG_VERSION,
                        status="candidate",
                        note=None,
                        created_at=FIXED_TIMESTAMP,
                    )
                )
            connection.commit()
            candidates = sorted(
                connection.execute(
                    select(CANONICAL_ALIASES.c.canonical_id).where(
                        CANONICAL_ALIASES.c.alias == SHARED_ALIAS
                    )
                )
                .scalars()
                .all()
            )

        assert candidates == sorted([SKILL_ID, CONCEPT_ID])

        # Repeating one candidate in the same catalog version is not a second opinion.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            connection.execute(
                insert(CANONICAL_ALIASES).values(
                    alias=SHARED_ALIAS,
                    canonical_id=SKILL_ID,
                    catalog_version=CATALOG_VERSION,
                    status="approved",
                    note=None,
                    created_at=FIXED_TIMESTAMP,
                )
            )

        # An alias may only name an entry of its own catalog version: version 2 holds no entry yet.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="FOREIGN KEY"),
        ):
            connection.execute(
                insert(CANONICAL_ALIASES).values(
                    alias="idempotency-key",
                    canonical_id=SKILL_ID,
                    catalog_version=CATALOG_VERSION + 1,
                    status="candidate",
                    note=None,
                    created_at=FIXED_TIMESTAMP,
                )
            )

        # A catalog version is a positive integer, so `0` cannot become the unknown version.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="CHECK constraint failed"),
        ):
            connection.execute(
                insert(CANONICAL_ENTRIES).values(
                    canonical_id="skill:zero-version",
                    catalog_version=0,
                    kind="skill",
                    label="Zero",
                    definition="Synthetic definition for the migration fixture.",
                    status="approved",
                    provenance=None,
                    created_at=FIXED_TIMESTAMP,
                    reviewed_at=None,
                )
            )


def test_a_committed_run_records_its_output_schema_and_still_replays(
    migrated_db_path: Path,
) -> None:
    """The run row carries the validated document's identity and the receipt still replays."""
    run_id = "run:0190f3a0-8888-7000-8000-abcdefabcdef"
    idempotency_key = "fixture-01:analyse-job:0001"
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP),
            )
            connection.commit()
        committer = SqliteCommitter(engine)
        receipt = committer.commit(
            SCOPE,
            ChangeSet(
                run=OperationRun(
                    run_id=run_id,
                    operation="analyse_job",
                    started_at=FIXED_TIMESTAMP_DATETIME,
                    finished_at=FIXED_TIMESTAMP_DATETIME,
                    output_schema_name="analysis_record",
                    output_schema_version=2,
                )
            ),
            {},
            idempotency_key,
        )
        replayed = committer.stored_receipt(SCOPE, "analyse_job", idempotency_key)
        with connection_scope(engine) as connection:
            row = connection.execute(
                select(
                    OPERATION_RUNS.c.output_schema_name,
                    OPERATION_RUNS.c.output_schema_version,
                    OPERATION_RUNS.c.status,
                    OPERATION_RUNS.c.owner_id,
                ).where(OPERATION_RUNS.c.run_id == run_id)
            ).one()
        # A half-stated identity is a caller defect, not a stored value: a name without its version
        # cannot be audited, so the write path refuses it before opening the transaction.
        with pytest.raises(ValueError, match="together or not at all"):
            committer.commit(
                SCOPE,
                ChangeSet(
                    run=OperationRun(
                        run_id="run:0190f3a0-8888-7000-8000-111111111111",
                        operation="analyse_job",
                        started_at=FIXED_TIMESTAMP_DATETIME,
                        finished_at=FIXED_TIMESTAMP_DATETIME,
                        output_schema_name="analysis_record",
                    )
                ),
                {},
                "fixture-01:analyse-job:0002",
            )

    assert replayed == receipt
    assert tuple(row) == ("analysis_record", 2, "complete", OWNER)


def test_a_legacy_run_stays_readable_and_its_checkpoints_stay_scoped(
    migrated_db_path: Path,
) -> None:
    """A run without output-schema identity reads back intact and its checkpoints follow it."""
    legacy_run = "run:0190f3a0-5555-7000-8000-abcdefabcdef"
    other_run = "run:0190f3a0-4444-7000-8000-abcdefabcdef"
    journey_id = "journey:0190f3a0-3333-7000-8000-abcdefabcdef"
    other_journey = "journey:0190f3a0-2222-7000-8000-abcdefabcdef"
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(OWNERS).values(owner_id=OWNER, created_at=FIXED_TIMESTAMP),
            )
            for journey, run in ((journey_id, legacy_run), (other_journey, other_run)):
                connection.execute(
                    insert(JOURNEYS).values(
                        journey_id=journey,
                        owner_id=OWNER,
                        mode="career_transition",
                        status="paused",
                        title="Synthetic checkpoint journey",
                        target_date=None,
                        hours_per_week=10,
                        capacity_minutes=[600],
                        updated_at=FIXED_TIMESTAMP,
                        version=1,
                    )
                )
                # The documented columns only: this is the row shape `0003` could write.
                connection.execute(
                    insert(OPERATION_RUNS).values(
                        run_id=run,
                        operation="analyse_job",
                        owner_id=OWNER,
                        journey_id=journey,
                        idempotency_key=f"fixture-01:analyse-job:{run}",
                        input_versions={"expected_versions": {}, "committed_versions": {}},
                        status="failed",
                        error_code="PROVIDER_UNAVAILABLE",
                        started_at=FIXED_TIMESTAMP,
                        finished_at=FIXED_TIMESTAMP,
                    )
                )
            connection.commit()
            for sequence, stage in ((1, "requirements_extracted"), (2, "gaps_classified")):
                connection.execute(
                    insert(OPERATION_RUN_CHECKPOINTS).values(
                        run_id=legacy_run,
                        checkpoint_seq=sequence,
                        owner_id=OWNER,
                        journey_id=journey_id,
                        stage=stage,
                        payload={"step": sequence, "synthetic": True},
                        created_at=FIXED_TIMESTAMP,
                    )
                )
            connection.execute(
                insert(OPERATION_RUN_CHECKPOINTS).values(
                    run_id=other_run,
                    checkpoint_seq=1,
                    owner_id=OWNER,
                    journey_id=other_journey,
                    stage="requirements_extracted",
                    payload={"step": 1},
                    created_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()

            # The documented resume read: the newest checkpoint of one run inside one scope.
            latest = connection.execute(
                select(OPERATION_RUN_CHECKPOINTS.c.stage)
                .where(
                    OPERATION_RUN_CHECKPOINTS.c.owner_id == OWNER,
                    OPERATION_RUN_CHECKPOINTS.c.journey_id == journey_id,
                    OPERATION_RUN_CHECKPOINTS.c.run_id == legacy_run,
                )
                .order_by(OPERATION_RUN_CHECKPOINTS.c.checkpoint_seq.desc())
                .limit(1)
            ).scalar_one()
            legacy_row = connection.execute(
                select(
                    OPERATION_RUNS.c.output_schema_name,
                    OPERATION_RUNS.c.output_schema_version,
                    OPERATION_RUNS.c.status,
                ).where(OPERATION_RUNS.c.run_id == legacy_run)
            ).one()
            assert latest == "gaps_classified"
            assert tuple(legacy_row) == (None, None, "failed")

            # Derived state never outlives the run it describes: deleting the run removes its
            # checkpoints and leaves the other journey's checkpoint alone.
            connection.execute(delete(OPERATION_RUNS).where(OPERATION_RUNS.c.run_id == legacy_run))
            connection.commit()
            remaining = {
                str(row[0]): int(row[1])
                for row in connection.execute(
                    select(
                        OPERATION_RUN_CHECKPOINTS.c.run_id,
                        func.count(),
                    ).group_by(OPERATION_RUN_CHECKPOINTS.c.run_id)
                ).all()
            }

    assert remaining == {other_run: 1}


def test_the_commit_path_refuses_a_second_version_of_a_single_version_record() -> None:
    """The source rule is stated on the write path, so no driver error can reach a caller."""
    with pytest.raises(InvalidDocumentFailure) as refused:
        require_single_version("source", SOURCE_ID, stored_version=1)

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert refused.value.details == {"record_id": SOURCE_ID, "field": "version"}
    # Every versioned record type keeps its history, so the rule must not widen into "records are
    # immutable".
    require_single_version("gap", GAP_ID, stored_version=3)


def test_the_account_and_session_tables_carry_the_documented_constraints(
    migrated_db_path: Path,
) -> None:
    """Both keys, the unique email and token constraints and the expiry check are present."""
    with _engine(migrated_db_path) as engine:
        inspector = sa.inspect(engine)
        assert tuple(inspector.get_pk_constraint("accounts")["constrained_columns"]) == (
            "owner_id",
        )
        assert tuple(inspector.get_pk_constraint("sessions")["constrained_columns"]) == (
            "session_id",
        )
        accounts_unique = {
            str(constraint["name"]): tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints("accounts")
        }
        sessions_unique = {
            str(constraint["name"]): tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints("sessions")
        }

    assert accounts_unique == {"uq_accounts_email": ("email",)}
    assert sessions_unique == {"uq_sessions_token_hash": ("token_hash",)}
    # SQLite reflection does not report a check constraint, so the stored DDL is the assertion that
    # the invariant exists rather than a promise in a docstring.
    ddl = _stored_ddl(migrated_db_path)
    assert (
        "CONSTRAINT ck_sessions_expires_at_after_issued_at CHECK (expires_at > issued_at)"
        in ddl["table:sessions"]
    )
    assert "ON DELETE CASCADE" in ddl["table:accounts"]
    assert "ON DELETE CASCADE" in ddl["table:sessions"]


def test_the_auth_tables_refuse_a_duplicate_email_token_and_non_positive_lifetime(
    migrated_db_path: Path,
) -> None:
    """The three auth invariants are enforced by the database, not only by application code."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(OWNERS).values(owner_id="owner:auth", created_at=FIXED_TIMESTAMP)
            )
            connection.execute(
                insert(ACCOUNTS).values(
                    owner_id="owner:auth",
                    email="learner@example.test",
                    password_hash="$argon2id$synthetic",
                    created_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()

        # One account per address, proven against the unique constraint rather than the service.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            connection.execute(
                insert(OWNERS).values(owner_id="owner:second", created_at=FIXED_TIMESTAMP)
            )
            connection.execute(
                insert(ACCOUNTS).values(
                    owner_id="owner:second",
                    email="learner@example.test",
                    password_hash="$argon2id$synthetic",
                    created_at=FIXED_TIMESTAMP,
                )
            )

        with connection_scope(engine) as connection:
            connection.execute(
                insert(SESSIONS).values(
                    session_id="session:0190f3a0-1111-7000-8000-abcdefabcdef",
                    owner_id="owner:auth",
                    token_hash="0" * 64,
                    csrf_token="synthetic-csrf",
                    issued_at=FIXED_TIMESTAMP,
                    expires_at="2026-12-04T12:00:00.000000Z",
                )
            )
            connection.commit()

        # A session may not outlive nothing: the expiry must follow the issue time.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="CHECK constraint failed"),
        ):
            connection.execute(
                insert(SESSIONS).values(
                    session_id="session:0190f3a0-2222-7000-8000-abcdefabcdef",
                    owner_id="owner:auth",
                    token_hash="1" * 64,
                    csrf_token="synthetic-csrf",
                    issued_at="2026-12-04T12:00:00.000000Z",
                    expires_at="2026-12-04T12:00:00.000000Z",
                )
            )

        # Two sessions may not share a token digest: the digest is what a lookup filters on.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            connection.execute(
                insert(SESSIONS).values(
                    session_id="session:0190f3a0-3333-7000-8000-abcdefabcdef",
                    owner_id="owner:auth",
                    token_hash="0" * 64,
                    csrf_token="synthetic-csrf",
                    issued_at="2026-12-04T12:00:00.000000Z",
                    expires_at="2026-12-05T00:00:00.000000Z",
                )
            )


def test_an_orphan_insert_violates_the_foreign_key(migrated_db_path: Path) -> None:
    """A journey without its owner and a record without its journey are both rejected."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(OWNERS).values(owner_id="owner:seeded", created_at=FIXED_TIMESTAMP)
            )
            connection.commit()

        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="FOREIGN KEY"),
        ):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id="journey:orphan",
                    owner_id="owner:missing",
                    mode="career_transition",
                    status="pending",
                    title="Synthetic orphan journey",
                    target_date=None,
                    hours_per_week=10,
                    capacity_minutes=[600, 600],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )

        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="FOREIGN KEY"),
        ):
            connection.execute(
                insert(RECORDS).values(
                    record_id="record:orphan",
                    version=1,
                    record_type="JobSnapshot",
                    schema_version=1,
                    owner_id="owner:seeded",
                    journey_id="journey:missing",
                    payload={"synthetic": True},
                    content_hash="0" * 64,
                    created_at=FIXED_TIMESTAMP,
                )
            )


def test_a_real_connection_reports_the_documented_pragmas(migrated_db_path: Path) -> None:
    """A file connection reports WAL, a 5000 ms busy timeout, foreign keys on and NORMAL sync."""
    with _engine(migrated_db_path) as engine, connection_scope(engine) as connection:
        observed = _pragmas(connection)

    assert observed == {
        "journal_mode": "wal",
        "busy_timeout": 5000,
        "foreign_keys": 1,
        "synchronous": 1,
    }


def test_an_in_memory_database_is_never_switched_to_wal() -> None:
    """The pragma listener skips WAL for `:memory:` and still applies the other three pragmas."""
    engine = create_sqlite_engine(":memory:")
    try:
        with connection_scope(engine) as connection:
            observed = _pragmas(connection)
    finally:
        engine.dispose()

    assert observed["journal_mode"] == "memory"
    assert observed["busy_timeout"] == 5000
    assert observed["foreign_keys"] == 1
    assert observed["synchronous"] == 1


def test_deleting_a_journey_cascades_to_its_scoped_rows(migrated_db_path: Path) -> None:
    """Journey-scoped records, events and runs go with the journey; the owner stays."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(OWNERS).values(owner_id="owner:cascade", created_at=FIXED_TIMESTAMP)
            )
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id="journey:cascade",
                    owner_id="owner:cascade",
                    mode="career_transition",
                    status="pending",
                    title="Synthetic cascade journey",
                    target_date=None,
                    hours_per_week=10,
                    capacity_minutes=[600],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )
            connection.execute(
                insert(RECORDS).values(
                    record_id="record:cascade",
                    version=1,
                    record_type="JobSnapshot",
                    schema_version=1,
                    owner_id="owner:cascade",
                    journey_id="journey:cascade",
                    payload={"synthetic": True},
                    content_hash="1" * 64,
                    created_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(EVENTS).values(
                    event_id="event:cascade",
                    owner_id="owner:cascade",
                    journey_id="journey:cascade",
                    event_type="journey.created",
                    aggregate_type="journal",
                    aggregate_id="journey:cascade",
                    aggregate_version=1,
                    operation_run_id=None,
                    payload={"synthetic": True},
                    occurred_at=FIXED_TIMESTAMP,
                )
            )
            connection.execute(
                insert(OPERATION_RUNS).values(
                    run_id="run:cascade",
                    operation="analyse_job",
                    owner_id="owner:cascade",
                    journey_id="journey:cascade",
                    idempotency_key="fixture-01:analyse-job:1",
                    input_versions={},
                    status="complete",
                    started_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()

        with connection_scope(engine) as connection:
            connection.execute(delete(JOURNEYS).where(JOURNEYS.c.journey_id == "journey:cascade"))
            connection.commit()
            remaining = {
                "owners": connection.execute(select(func.count()).select_from(OWNERS)).scalar_one(),
                "records": connection.execute(
                    select(func.count()).select_from(RECORDS)
                ).scalar_one(),
                "events": connection.execute(select(func.count()).select_from(EVENTS)).scalar_one(),
                "operation_runs": connection.execute(
                    select(func.count()).select_from(OPERATION_RUNS)
                ).scalar_one(),
            }
            # An idle read keeps the owner row from being an unverified claim.
            assert connection.execute(select(OWNERS.c.owner_id)).scalars().all() == [
                "owner:cascade"
            ]

    assert remaining["owners"] == 1
    assert remaining["records"] == 0
    assert remaining["events"] == 0
    assert remaining["operation_runs"] == 0


def test_the_migrated_database_keeps_named_constraints_and_indexes(migrated_db_path: Path) -> None:
    """The stored DDL carries the convention names batch rebuilds and error messages need."""
    ddl = _stored_ddl(migrated_db_path)

    journeys = ddl["table:journeys"]
    assert "CONSTRAINT pk_journeys PRIMARY KEY (journey_id)" in journeys
    assert "CONSTRAINT fk_journeys_owner_id_owners" in journeys
    assert "CONSTRAINT ck_journeys_version_positive" in journeys

    events = ddl["table:events"]
    assert "CONSTRAINT uq_events_event_id UNIQUE (event_id)" in events
    assert "PRIMARY KEY AUTOINCREMENT" in events

    assert "ON DELETE CASCADE" in ddl["table:records"]
    assert "CONSTRAINT pk_idempotency_keys PRIMARY KEY" in ddl["table:idempotency_keys"]
    for index_name in EXPECTED_INDEXES:
        assert f"index:{index_name}" in ddl


def test_every_metadata_constraint_and_index_follows_the_naming_convention() -> None:
    """Each key, constraint and index is named by the convention the metadata declares."""
    assert NAMING_CONVENTION == {
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }

    for table in METADATA.tables.values():
        assert table.primary_key.name == f"pk_{table.name}"
        for constraint in table.constraints:
            name = constraint.name
            assert isinstance(name, str), f"{table.name} has an unnamed {type(constraint).__name__}"
            assert name.startswith(CONSTRAINT_PREFIXES[type(constraint)]), name
        for index in table.indexes:
            if index.name in EXPLICIT_INDEX_NAMES:
                assert str(index.name).startswith(f"{EXPLICIT_INDEX_NAMES[index.name]}_")
                continue
            expected = f"ix_{table.name}_" + "_".join(column.name for column in index.columns)
            assert index.name == expected
    # The replay guard of `idempotency_keys` uses all three key columns, not just the owner.
    assert [column.name for column in IDEMPOTENCY_KEYS.primary_key.columns] == [
        "owner_id",
        "operation",
        "key",
    ]


def test_the_committed_revision_manifest_is_clean() -> None:
    """The checked-in manifest records exactly the committed revision files, unchanged."""
    outcome = cli.check_revision_manifest()

    assert outcome.problems == ()
    assert outcome.checked >= 1
    assert outcome.status == "clean"


def test_editing_a_revision_fails_the_manifest_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """One appended line changes a revision hash and makes `check-migrations` exit non-zero."""
    migrations = tmp_path / "migrations"
    shutil.copytree(
        cli.MIGRATIONS_DIRECTORY, migrations, ignore=shutil.ignore_patterns("__pycache__")
    )
    monkeypatch.setattr(cli, "MIGRATIONS_DIRECTORY", migrations)

    assert cli.main(["check-migrations"]) == 0
    clean = json.loads(capsys.readouterr().out)
    assert clean["status"] == "clean"
    assert clean["problems"] == []
    assert clean["checked"] >= 1

    revision = migrations / "versions" / "0001_init.py"
    revision.write_bytes(
        revision.read_bytes() + b"\n# probe: an edit after release must fail the check\n"
    )

    assert cli.main(["check-migrations"]) == cli.EXIT_STALE
    stale = json.loads(capsys.readouterr().out)
    assert stale["status"] == "stale"
    assert stale["problems"] == [
        "0001_init.py: revision bytes changed since manifest.json was recorded"
    ]


def test_a_revision_missing_from_the_manifest_is_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A new revision file must be added to the manifest in the same change."""
    migrations = tmp_path / "migrations"
    shutil.copytree(
        cli.MIGRATIONS_DIRECTORY, migrations, ignore=shutil.ignore_patterns("__pycache__")
    )
    (migrations / "versions" / "0002_probe.py").write_text(
        '"""Probe revision that must be recorded in the manifest."""\n', encoding="utf-8"
    )
    monkeypatch.setattr(cli, "MIGRATIONS_DIRECTORY", migrations)

    assert cli.main(["check-migrations"]) == cli.EXIT_STALE
    summary = json.loads(capsys.readouterr().out)
    assert summary["problems"] == ["0002_probe.py: revision file is not recorded in manifest.json"]


def test_importing_the_engine_opens_no_connection_and_creates_no_file(tmp_path: Path) -> None:
    """Importing the application and the engine module runs no migration and creates no file."""
    intended = tmp_path / "never-created.sqlite3"
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("ROLEWARD_")
    }
    environment[DATABASE_PATH_ENV] = str(intended)

    completed = subprocess.run(
        [sys.executable, "-c", IMPORT_PROBE],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    assert completed.returncode == 0, completed.stderr
    # The probe resolved the configured path and loaded the metadata without opening a connection.
    assert str(intended) in completed.stdout
    # The probe prints exactly the application tables the metadata declares, so a table that exists
    # in one and not the other fails here rather than in a later read.
    assert ",".join(sorted(EXPECTED_TABLES)) in completed.stdout
    assert not intended.exists()
    assert not (tmp_path / "data").exists()
