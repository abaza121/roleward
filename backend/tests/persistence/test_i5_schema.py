"""X5.04: the I5 goal layer, its versioned keys, its pointers and its projection vocabulary.

Each test proves one part of the card:

* an empty database migrates to the head, and a `0005` database gains the goal layer on top of every
  byte it already stored;
* the layer downgrades cleanly and re-upgrades to the same schema;
* `goals` is keyed by `(journey_id, version)` and `skill_profiles` by `(owner_id, version)`, so a
  goal is journey data and a profile is owner data that survives a journey deletion;
* a stored version is an immutable row: the same version twice is refused rather than overwritten;
* the two journey pointers are nullable, and a journey written before the revision reads them as
  absent instead of being given an invented version;
* the closed `projections.kind` vocabulary accepts the three I5 kinds and refuses anything else,
  while every earlier kind keeps working;
* the four receipt counts default to zero, so a receipt that predates the families still reads;
* the migration is additive: no v1–v5 table is rebuilt, no earlier row changes and no revision file
  before `0006` moves.

All fixtures are synthetic and offline: every identifier and hash is a literal, the timestamps are
fixed and no test reads the wall clock, a model, a search provider or the network. Databases are
real files, because WAL, foreign keys and the foreign-key pragma are exactly what is under test.
"""

from __future__ import annotations

import hashlib
import re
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
    GOALS,
    JOURNEYS,
    METADATA,
    OWNERS,
    PROJECTION_KINDS,
    PROJECTIONS,
    SKILL_PROFILES,
)
from roleward.dev import cli

#: Alembic configuration for this checkout: `backend/tests/persistence/` -> `backend/`.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: A stable ISO-8601 UTC timestamp: every timestamp column is TEXT and nothing reads a clock.
FIXED_TIMESTAMP: Final[str] = "2026-12-06T00:00:00Z"

#: Two synthetic principals, so a scope rule is proven against a real neighbouring owner.
OWNER: Final[str] = "owner:i5-schema"
OTHER_OWNER: Final[str] = "owner:i5-schema-other"

#: Two synthetic journeys, one per owner, so the cascade is proven against a real neighbour.
JOURNEY_ID: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000101"
OTHER_JOURNEY_ID: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000102"

#: The two new tables this revision creates.
NEW_TABLES: Final[frozenset[str]] = frozenset({"goals", "skill_profiles"})

#: The documented column set of each new table, in creation order.
EXPECTED_COLUMNS: Final[dict[str, tuple[str, ...]]] = {
    "goals": ("journey_id", "version", "owner_id", "payload", "created_at"),
    "skill_profiles": ("owner_id", "version", "payload", "created_at"),
}

#: The two columns this revision appends to `journeys`, in physical order.
JOURNEY_POINTERS: Final[tuple[str, ...]] = ("goal_version", "skill_profile_version")

#: The four columns this revision appends to `deletion_receipts`, in physical order.
RECEIPT_COUNTS: Final[tuple[str, ...]] = (
    "goal_count",
    "skill_profile_count",
    "path_count",
    "progress_count",
)

#: The three projection kinds the I5 derived rows are written under.
I5_PROJECTION_KINDS: Final[tuple[str, ...]] = ("skill_path", "path_progress", "goal_gap")

#: A projection kind no revision creates, used to prove the vocabulary is closed.
INVENTED_PROJECTION_KIND: Final[str] = "invented_projection"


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


def _table_names(database_path: Path) -> frozenset[str]:
    """Return the application table names present in a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Table names minus SQLite's own bookkeeping table and the derived FTS5 objects, which
        `metadata.py` does not declare.
    """
    with _engine(database_path) as engine:
        return frozenset(
            name
            for name in sa.inspect(engine).get_table_names()
            if name != "sqlite_sequence"
            and name != "passage_fts"
            and not name.startswith("passage_fts_")
        )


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


def _stored_ddl(database_path: Path) -> dict[str, str]:
    """Return the stored DDL of every table, index and trigger of a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Mapping of `"<type>:<name>"` to its `CREATE` statement, excluding SQLite's bookkeeping and
        the derived FTS5 virtual table with its shadow tables. Comparing two snapshots is how a
        round trip and an additive upgrade are proved.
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
        if not (
            row["type"] == "table"
            and (str(row["name"]) == "passage_fts" or str(row["name"]).startswith("passage_fts_"))
        )
    }


def _schema_snapshot(database_path: Path) -> dict[str, object]:
    """Describe every table's columns, keys, checks, foreign keys and indexes.

    Args:
        database_path: Database file to inspect.

    Returns:
        A comparable description keyed by table name. Two databases with the same structure produce
        equal snapshots, which is what proves a rebuilt table is really the earlier shape again:
        SQLite stores a recreated table's `CREATE` text with its own quoting and whitespace, so the
        structure rather than the raw DDL is the thing a round trip must reproduce.
    """
    snapshot: dict[str, object] = {}
    with _engine(database_path) as engine:
        inspector = sa.inspect(engine)
        for table_name in sorted(_table_names(database_path) - {"alembic_version"}):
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
                "checks": sorted(
                    (str(check["name"]), str(check["sqltext"]))
                    for check in inspector.get_check_constraints(table_name)
                ),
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


def _row_snapshot(database_path: Path) -> dict[str, list[dict[str, object]]]:
    """Read every row of every application table as plain column values.

    Args:
        database_path: Database file to read.

    Returns:
        Table name to its rows in primary-key order. Two databases holding the same values produce
        equal snapshots, which is how an upgrade proves it leaves earlier rows alone. Alembic's own
        version row is excluded: it records which revision ran, not an application value.
    """
    snapshot: dict[str, list[dict[str, object]]] = {}
    with _engine(database_path) as engine:
        for table_name in sorted(_table_names(database_path) - {"alembic_version"}):
            # The table is reflected from the database under test rather than taken from the
            # metadata, so the comparison sees the columns that are really there.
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
            title="Synthetic I5 schema journey",
            target_date=None,
            hours_per_week=10,
            capacity_minutes=[600, 600],
            updated_at=FIXED_TIMESTAMP,
            version=1,
        )
    )


def _insert_goal(connection: Connection, *, version: int, journey_id: str = JOURNEY_ID) -> None:
    """Insert one synthetic goal version of the fixture journey.

    Args:
        connection: Open connection inside the test's transaction.
        version: Goal version to store; it is part of the key.
        journey_id: Journey the goal belongs to.
    """
    connection.execute(
        insert(GOALS).values(
            journey_id=journey_id,
            version=version,
            owner_id=OWNER,
            payload={"schema_version": 1, "type": "role", "title": "Synthetic goal"},
            created_at=FIXED_TIMESTAMP,
        )
    )


def _insert_profile(connection: Connection, *, version: int, owner_id: str = OWNER) -> None:
    """Insert one synthetic skill-profile version of the fixture owner.

    Args:
        connection: Open connection inside the test's transaction.
        version: Profile version to store; it is part of the key.
        owner_id: Owner the profile belongs to.
    """
    connection.execute(
        insert(SKILL_PROFILES).values(
            owner_id=owner_id,
            version=version,
            payload={"schema_version": 1, "version": version, "skills": []},
            created_at=FIXED_TIMESTAMP,
        )
    )


def test_an_empty_database_migrates_to_the_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty file reaches the head revision with both goal-layer tables and every column."""
    database_path = tmp_path / "empty.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "head")

    assert NEW_TABLES <= _table_names(database_path)
    for table_name, columns in EXPECTED_COLUMNS.items():
        assert _column_names(database_path, table_name) == columns, table_name
    assert _column_names(database_path, "journeys")[-2:] == JOURNEY_POINTERS
    assert _column_names(database_path, "deletion_receipts")[-4:] == RECEIPT_COUNTS
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        head = str(
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        )
    # The metadata and the revision set agree, so `alembic check` has nothing to report. `head` is
    # `0007_analysis_work_items`, which adds no goal-layer object and leaves this layer untouched.
    assert head == "0007"
    assert command.check(config) is None
    assert set(METADATA.tables) >= NEW_TABLES


def test_the_goal_layer_applies_on_top_of_0005(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `0005` database gains exactly the goal layer, keeping every row it already stored."""
    database_path = tmp_path / "from-0005.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "0005")
    baseline_ddl = _stored_ddl(database_path)
    baseline_columns = {
        table_name: _column_names(database_path, table_name)
        for table_name in ("journeys", "deletion_receipts")
    }
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        _insert_principal(connection, OWNER)
        _insert_journey(connection, JOURNEY_ID, OWNER)
        connection.execute(
            insert(PROJECTIONS).values(
                owner_id=OWNER,
                journey_id=JOURNEY_ID,
                kind="readiness",
                key="plan-version-1",
                watermark=0,
                payload={"synthetic": True},
                content_hash="c" * 64,
                updated_at=FIXED_TIMESTAMP,
            )
        )
        connection.execute(
            insert(DELETION_RECEIPTS).values(
                owner_id=OWNER,
                receipt_hash="a" * 64,
                target="journey",
                journey_id=JOURNEY_ID,
                counts=[{"table": "records", "rows": 1}],
                deleted_at=FIXED_TIMESTAMP,
            )
        )
        connection.commit()
    before = _row_snapshot(database_path)

    command.upgrade(config, "head")

    assert NEW_TABLES <= _table_names(database_path)
    after = _row_snapshot(database_path)
    # Every earlier row keeps every value it had; the projection is copied onto the rebuilt table.
    for table_name, rows in before.items():
        if not rows:
            assert after[table_name] == [], table_name
            continue
        columns = tuple(rows[0])
        assert len(after[table_name]) == len(rows), table_name
        projected = [{column: row[column] for column in columns} for row in after[table_name]]
        assert projected == rows, table_name
    # The new tables arrive empty: the revision stores no goal, profile or work item of its own.
    for table_name in (*NEW_TABLES, "analysis_work_items"):
        assert after[table_name] == [], table_name
    # The additive columns are the only new keys of the altered tables.
    assert _column_names(database_path, "journeys")[-2:] == JOURNEY_POINTERS
    assert _column_names(database_path, "deletion_receipts")[-4:] == RECEIPT_COUNTS
    upgraded_ddl = _stored_ddl(database_path)
    added = set(upgraded_ddl) - set(baseline_ddl)
    # `0006` adds the two goal-layer tables; `0007_analysis_work_items` adds the async work registry
    # and its four query-path indexes on top, and touches no `0005` object.
    assert added == {
        "table:goals",
        "table:skill_profiles",
        "table:analysis_work_items",
        "index:ix_analysis_work_items_owner_id_journey_id_kind_created_at",
        "index:ix_analysis_work_items_state_lease_expires_at",
        "index:ix_analysis_work_items_parent_work_item_id_stage",
        "index:ix_analysis_work_items_compatibility_digest",
    }
    # Three earlier tables have new DDL text: `journeys` and `deletion_receipts` gained appended
    # columns, and `projections` was recreated to state the closed kind vocabulary. No other object
    # this revision did not add changed at all.
    changed = {
        name
        for name in baseline_ddl
        if name in upgraded_ddl and upgraded_ddl[name] != baseline_ddl[name]
    }
    assert changed == {"table:journeys", "table:deletion_receipts", "table:projections"}
    # Additive means additive: every earlier column of the two appended-to tables keeps its place,
    # and the new columns follow it. No earlier column is renamed, retyped or reordered.
    for table_name in ("journeys", "deletion_receipts"):
        before_columns = baseline_columns[table_name]
        after_columns = _column_names(database_path, table_name)
        assert after_columns[: len(before_columns)] == before_columns, table_name
        assert len(after_columns) > len(before_columns), table_name


def test_the_goal_layer_downgrades_cleanly(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`0006` → `0005` removes only what it added, and re-upgrading reproduces the same schema."""
    database_path = tmp_path / "downgrade.sqlite3"
    config = _alembic_config(monkeypatch, database_path)

    command.upgrade(config, "0005")
    baseline_schema = _schema_snapshot(database_path)
    command.upgrade(config, "head")
    head_schema = _schema_snapshot(database_path)
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        _insert_principal(connection, OWNER)
        _insert_journey(connection, JOURNEY_ID, OWNER)
        _insert_goal(connection, version=1)
        _insert_profile(connection, version=1)
        connection.commit()
    head_rows = _row_snapshot(database_path)

    command.downgrade(config, "0005")

    # Every object this revision created or rewrote is back to its `0005` shape: the two tables are
    # gone and the one rebuilt table carries exactly the columns, keys and checks it had.
    assert NEW_TABLES.isdisjoint(_table_names(database_path))
    assert _schema_snapshot(database_path) == baseline_schema
    journey_columns = set(_column_names(database_path, "journeys"))
    assert set(JOURNEY_POINTERS).isdisjoint(journey_columns)
    assert set(RECEIPT_COUNTS).isdisjoint(set(_column_names(database_path, "deletion_receipts")))
    # Every row this revision did not create is untouched: each surviving table holds exactly the
    # head snapshot projected onto the columns the downgraded table still has.
    after = _row_snapshot(database_path)
    for table_name, rows in after.items():
        columns = tuple(rows[0]) if rows else ()
        projected = [{column: row[column] for column in columns} for row in head_rows[table_name]]
        assert rows == projected, table_name
    # The goal and profile rows left with the tables that held them, and the journey they belonged
    # to survived: this revision removes no authoritative row.
    assert NEW_TABLES.isdisjoint(after)
    assert [row["journey_id"] for row in after["journeys"]] == [JOURNEY_ID]
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        recorded = str(
            connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one()
        )
    assert recorded == "0005"

    command.upgrade(config, "head")
    assert _schema_snapshot(database_path) == head_schema


def test_the_goals_table_is_keyed_by_journey_and_version(migrated_db_path: Path) -> None:
    """A goal is keyed by its journey and version, and survives only as long as that journey."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_principal(connection, OTHER_OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_journey(connection, OTHER_JOURNEY_ID, OTHER_OWNER)
            _insert_goal(connection, version=1)
            _insert_goal(connection, version=2)
            connection.commit()
            stored = [
                (str(journey_id), int(version))
                for journey_id, version in connection.execute(
                    select(GOALS.c.journey_id, GOALS.c.version).order_by(
                        GOALS.c.journey_id, GOALS.c.version
                    )
                ).all()
            ]

        # The primary key is exactly the two columns the card states, in that order.
        inspector = sa.inspect(engine)
        assert tuple(inspector.get_pk_constraint("goals")["constrained_columns"]) == (
            "journey_id",
            "version",
        )
        # The same version twice for one journey is one row, so a version cannot be written twice.
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            _insert_goal(connection, version=1)

    assert stored == [(JOURNEY_ID, 1), (JOURNEY_ID, 2)]

    # A goal of another journey may use the same version number: the journey scopes the history.
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            connection.execute(
                insert(GOALS).values(
                    journey_id=OTHER_JOURNEY_ID,
                    version=1,
                    owner_id=OTHER_OWNER,
                    payload={"schema_version": 1, "type": "project", "title": "Synthetic"},
                    created_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()
            counts = dict(
                connection.execute(
                    select(GOALS.c.journey_id, func.count()).group_by(GOALS.c.journey_id)
                ).all()
            )
        # Deleting one journey removes its goals and leaves the other journey's goals alone.
        with connection_scope(engine) as connection:
            connection.execute(delete(JOURNEYS).where(JOURNEYS.c.journey_id == JOURNEY_ID))
            connection.commit()
            remaining = [
                (str(row[0]), int(row[1]))
                for row in connection.execute(
                    select(GOALS.c.journey_id, GOALS.c.version).order_by(GOALS.c.version)
                ).all()
            ]

    assert counts == {JOURNEY_ID: 2, OTHER_JOURNEY_ID: 1}
    assert remaining == [(OTHER_JOURNEY_ID, 1)]


def test_the_skill_profiles_table_is_keyed_by_owner_and_version(migrated_db_path: Path) -> None:
    """A profile is keyed by its owner and version, and a journey deletion never removes it."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_principal(connection, OTHER_OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_profile(connection, version=1)
            _insert_profile(connection, version=2)
            connection.commit()

        inspector = sa.inspect(engine)
        assert tuple(inspector.get_pk_constraint("skill_profiles")["constrained_columns"]) == (
            "owner_id",
            "version",
        )
        # No journey column exists at all: a profile is not journey data.
        assert "journey_id" not in _column_names(migrated_db_path, "skill_profiles")
        with (
            connection_scope(engine) as connection,
            pytest.raises(IntegrityError, match="UNIQUE"),
        ):
            _insert_profile(connection, version=1)

        # Another owner keeps its own version history, and deleting a journey leaves the owner's
        # profile exactly where it was: the profile outlives any single goal (ADR-015 §3).
        with connection_scope(engine) as connection:
            _insert_profile(connection, version=1, owner_id=OTHER_OWNER)
            connection.commit()
            connection.execute(delete(JOURNEYS).where(JOURNEYS.c.journey_id == JOURNEY_ID))
            connection.commit()
            stored = [
                (str(owner_id), int(version))
                for owner_id, version in connection.execute(
                    select(SKILL_PROFILES.c.owner_id, SKILL_PROFILES.c.version).order_by(
                        SKILL_PROFILES.c.owner_id, SKILL_PROFILES.c.version
                    )
                ).all()
            ]

    assert stored == [(OWNER, 1), (OWNER, 2), (OTHER_OWNER, 1)]


def test_a_goal_version_and_a_profile_version_are_immutable_rows(
    migrated_db_path: Path,
) -> None:
    """A stored version keeps its payload: a later version is a new row and never an edit."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            _insert_goal(connection, version=1)
            _insert_profile(connection, version=1)
            connection.commit()
            # The second version is appended beside the first and both stay readable, which is what
            # lets a path or gap keep reading the versions it pinned.
            connection.execute(
                insert(GOALS).values(
                    journey_id=JOURNEY_ID,
                    version=2,
                    owner_id=OWNER,
                    payload={"schema_version": 1, "type": "role", "title": "Revised goal"},
                    created_at=FIXED_TIMESTAMP,
                )
            )
            _insert_profile(connection, version=2)
            connection.commit()
            titles = dict(
                connection.execute(
                    select(GOALS.c.version, GOALS.c.payload["title"].as_string()).order_by(
                        GOALS.c.version
                    )
                ).all()
            )
            profiles = [
                int(row[0])
                for row in connection.execute(
                    select(SKILL_PROFILES.c.version).order_by(SKILL_PROFILES.c.version)
                ).all()
            ]
            # A zero or negative version is refused by the check rather than stored as "no version".
            with pytest.raises(IntegrityError, match="CHECK constraint failed"):
                _insert_goal(connection, version=0)
            with pytest.raises(IntegrityError, match="CHECK constraint failed"):
                _insert_profile(connection, version=0)

    assert titles == {1: "Synthetic goal", 2: "Revised goal"}
    assert profiles == [1, 2]


def test_the_journey_pointers_are_nullable(migrated_db_path: Path) -> None:
    """A journey starts before a goal or a profile exists, so both pointers read as absent."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            connection.commit()
            # The row written without either pointer keeps NULL rather than an invented version.
            absent = connection.execute(
                select(JOURNEYS.c.goal_version, JOURNEYS.c.skill_profile_version).where(
                    JOURNEYS.c.journey_id == JOURNEY_ID
                )
            ).one()
            _insert_goal(connection, version=1)
            _insert_profile(connection, version=1)
            connection.execute(
                sa.update(JOURNEYS)
                .where(JOURNEYS.c.journey_id == JOURNEY_ID)
                .values(goal_version=1, skill_profile_version=1)
            )
            connection.commit()
            present = connection.execute(
                select(JOURNEYS.c.goal_version, JOURNEYS.c.skill_profile_version).where(
                    JOURNEYS.c.journey_id == JOURNEY_ID
                )
            ).one()

    with _engine(migrated_db_path) as engine:
        columns = {
            str(column["name"]): column for column in sa.inspect(engine).get_columns("journeys")
        }
    for pointer in JOURNEY_POINTERS:
        assert bool(columns[pointer]["nullable"]) is True, pointer

    assert tuple(absent) == (None, None)
    assert tuple(present) == (1, 1)


def test_the_three_projection_kinds_are_accepted_and_others_refused(
    migrated_db_path: Path,
) -> None:
    """The closed kind vocabulary accepts the I5 rows, every earlier kind, and nothing else."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            _insert_journey(connection, JOURNEY_ID, OWNER)
            connection.commit()
            for kind in PROJECTION_KINDS:
                connection.execute(
                    insert(PROJECTIONS).values(
                        owner_id=OWNER,
                        journey_id=JOURNEY_ID,
                        kind=kind,
                        key="plan-version-1",
                        watermark=0,
                        payload={"synthetic": True},
                        content_hash="d" * 64,
                        updated_at=FIXED_TIMESTAMP,
                    )
                )
            connection.commit()
            stored = {
                str(kind) for kind in connection.execute(select(PROJECTIONS.c.kind)).scalars().all()
            }

            # A kind outside the closed set is refused by the database, not only by an adapter, so
            # no writer can file a derived row that no rebuild knows how to read.
            with pytest.raises(IntegrityError, match="CHECK constraint failed"):
                connection.execute(
                    insert(PROJECTIONS).values(
                        owner_id=OWNER,
                        journey_id=JOURNEY_ID,
                        kind=INVENTED_PROJECTION_KIND,
                        key="plan-version-1",
                        watermark=0,
                        payload={"synthetic": True},
                        content_hash="e" * 64,
                        updated_at=FIXED_TIMESTAMP,
                    )
                )

    # The four I2–I4 families keep their meaning and the three I5 kinds joined them: no second
    # projection table was created, so one rebuild still reads every derived view of a journey.
    assert stored == set(PROJECTION_KINDS)
    assert set(I5_PROJECTION_KINDS) <= stored
    # No second projection table exists: the three kinds are values of the one `kind` column.
    assert not {kind for kind in _table_names(migrated_db_path) if kind in I5_PROJECTION_KINDS}


def test_the_deletion_receipt_counts_default_to_zero(migrated_db_path: Path) -> None:
    """A receipt written before the I5 families still reads, with every count at zero."""
    with _engine(migrated_db_path) as engine:
        with connection_scope(engine) as connection:
            _insert_principal(connection, OWNER)
            connection.execute(
                insert(DELETION_RECEIPTS).values(
                    owner_id=OWNER,
                    receipt_hash="b" * 64,
                    target="journey",
                    journey_id="journey:0190f3a0-0000-7000-8000-000000000103",
                    counts=[{"table": "records", "rows": 0}],
                    deleted_at=FIXED_TIMESTAMP,
                )
            )
            connection.commit()
            # The row was written without naming a count, and each one reads as a real zero rather
            # than as an absent value or as a NULL the caller has to branch on.
            stored = connection.execute(
                select(
                    DELETION_RECEIPTS.c.goal_count,
                    DELETION_RECEIPTS.c.skill_profile_count,
                    DELETION_RECEIPTS.c.path_count,
                    DELETION_RECEIPTS.c.progress_count,
                )
            ).one()

    assert tuple(stored) == (0, 0, 0, 0)
    with _engine(migrated_db_path) as engine:
        columns = {
            str(column["name"]): column
            for column in sa.inspect(engine).get_columns("deletion_receipts")
        }
    for column in RECEIPT_COUNTS:
        assert bool(columns[column]["nullable"]) is False, column


def test_the_migration_is_additive_and_moves_no_v1_to_v5_byte() -> None:
    """Every earlier revision file keeps its recorded hash, and `0006` is the only new one."""
    manifest = cli.check_revision_manifest()

    assert manifest.problems == ()
    # Six released revisions plus `0007_analysis_work_items`, which this additivity proof covers.
    assert manifest.checked == 7
    versions_directory = cli.MIGRATIONS_DIRECTORY / "versions"
    digests = {
        name: hashlib.sha256(
            (versions_directory / name).read_bytes().replace(b"\r\n", b"\n")
        ).hexdigest()
        for name in (
            "0001_init.py",
            "0002_accounts_and_sessions.py",
            "0003_one_active_journey.py",
            "0004_i1_records.py",
            "0005_i2_i4_derived.py",
        )
    }
    # The five released revisions keep the bytes they were released with, so this revision moved no
    # earlier schema: each digest is the value the manifest recorded when that revision shipped.
    released_digests = {
        "0001_init.py": ("1e39df74b0fc7e2751872ae3ae1eb8c135691e532d58f726cf6b53222c41c850"),
        "0002_accounts_and_sessions.py": (
            "6a4018fea20bd9c37f7c105e976a25a664c46c06e4f8d8fa549a88bf30f50d66"
        ),
        "0003_one_active_journey.py": (
            "deee607da6af83c523ce146689a9007e1a90ddd6ead8a63f5dc1aab5ec46c717"
        ),
        "0004_i1_records.py": ("0103aed66ddee1ead394fcd810ea9b4d84a92d66576c85024a10cb0e9db87971"),
        "0005_i2_i4_derived.py": (
            "70952d6e4c88119e0b8c8b28f55dfa2dd9c499a923e5a3ea030031db46cf3d49"
        ),
    }
    assert digests == released_digests
    # The new revision is the only addition, and it names `0005` as the revision it builds on.
    new_revision = versions_directory / "0006_goal_layer.py"
    assert new_revision.is_file()
    declared = new_revision.read_text(encoding="utf-8")
    assert re.search(r'^revision: str = "0006"$', declared, re.MULTILINE) is not None
    assert re.search(r'^down_revision: str \| None = "0005"$', declared, re.MULTILINE) is not None
