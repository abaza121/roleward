"""Migration tests for the schema baseline, its additive revisions, its pragmas and its manifest.

Each test proves one acceptance criterion of tasks C1 and H1 (plan section 12):

* `alembic upgrade head` on an empty file creates every documented table and index, including the
  `0002` account and session tables and the `0003` one-active-journey index;
* `alembic check` reports no pending metadata diff, so `metadata.py` and the revision set agree;
* `downgrade base` then `upgrade head` reproduces the same schema;
* the account and session tables carry the documented keys, unique constraints and expiry check;
* foreign keys are enforced on a real connection, so an orphan insert fails;
* the connection reports WAL, the busy timeout, `foreign_keys` and `synchronous=NORMAL`;
* deleting a journey cascades to its journey-scoped rows and leaves the owner alone;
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
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy import (
    CheckConstraint,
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

from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    connection_scope,
    create_sqlite_engine,
)
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    METADATA,
    NAMING_CONVENTION,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.dev import cli

#: Alembic configuration for this checkout: `backend/tests/persistence/` -> `backend/`.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: Application tables revision `0001_init` and revision `0002_accounts_and_sessions` must create
#: (plan section 6.2 plus H1's two auth tables).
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
    }
)

#: The five documented query-path indexes plus the one-active-journey rule, with the columns each
#: one covers (plan section 6.2, the session-expiry index H1 adds and the partial unique index H2
#: adds). The last entry is partial (`WHERE status = 'active'`), which is why `0003` names it
#: explicitly instead of letting the naming convention derive an `ix_` name.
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
}

#: Head revision the whole revision set produces; H2 appends `0003` to `0002`.
EXPECTED_HEAD: Final[str] = "0003"

#: Tables owned by Alembic or SQLite rather than by a revision, so a downgrade leaves them.
SYSTEM_TABLES: Final[frozenset[str]] = frozenset({"alembic_version", "sqlite_sequence"})

#: Indexes named deliberately instead of by the `ix_` convention, with the prefix each carries.
#:
#: A uniqueness rule is named `uq_` so the name states the rule; `metadata.JOURNEYS` and
#: `0003_one_active_journey` agree on this name, which is what keeps `alembic check` clean. Every
#: other index still follows the derived `ix_<table>_<columns>` form.
EXPLICIT_INDEX_NAMES: Final[dict[str, str]] = {"uq_journeys_one_active": "uq"}

#: Expected name prefix per constraint type; the naming convention is what batch rebuilds rely on.
CONSTRAINT_PREFIXES: Final[dict[type[object], str]] = {
    PrimaryKeyConstraint: "pk_",
    ForeignKeyConstraint: "fk_",
    UniqueConstraint: "uq_",
    CheckConstraint: "ck_",
}

#: A stable ISO-8601 timestamp: every column is TEXT and no fixture depends on wall-clock time.
FIXED_TIMESTAMP: Final[str] = "2026-12-04T00:00:00Z"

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


def _application_tables(database_path: Path) -> frozenset[str]:
    """Return the application table names present in a database.

    Args:
        database_path: Database file to inspect.

    Returns:
        Table names excluding the Alembic version table and SQLite's own bookkeeping table.
    """
    with _engine(database_path) as engine:
        inspector = sa.inspect(engine)
        return frozenset(inspector.get_table_names()) - SYSTEM_TABLES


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
        `sqlite_*` bookkeeping objects.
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

    assert baseline_tables == EXPECTED_TABLES - {"accounts", "sessions"}
    assert _application_tables(database_path) == EXPECTED_TABLES
    upgraded_ddl = _stored_ddl(database_path)
    # Additive means additive: `0002` adds two tables and one index, `0003` adds the one-active
    # index, and neither recreates any of `0001`'s tables or indexes.
    assert set(upgraded_ddl) - set(baseline_ddl) == {
        "table:accounts",
        "table:sessions",
        "index:ix_sessions_expires_at",
        "index:uq_journeys_one_active",
    }
    assert {node: sql for node, sql in upgraded_ddl.items() if node in baseline_ddl} == baseline_ddl
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        assert (
            str(connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar_one())
            == EXPECTED_HEAD
        )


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
    assert "events,idempotency_keys,journeys,operation_runs,owners,records" in completed.stdout
    assert not intended.exists()
    assert not (tmp_path / "data").exists()
