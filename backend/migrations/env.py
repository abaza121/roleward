"""Synchronous Alembic environment for the Roleward SQLite schema.

Alembic reads three things from here: the metadata it diffs against, the connection it migrates, and
the batch/type-comparison flags. The connection comes from the application's own engine factory
(`create_sqlite_engine`), so a migration runs with the same pragmas as the application: foreign keys
enforced, a bounded busy timeout, ``synchronous=NORMAL`` and WAL on a file database.

Settings and why:

* ``render_as_batch=True`` — SQLite cannot ``ALTER`` a table, so Alembic re-creates it. Batch mode
  is what makes a later column or constraint change possible at all, and it is the reason every
  constraint in ``metadata.py`` is named.
* ``compare_type=True`` — a changed column type must appear as a diff. Without it a type change
  would silently pass ``alembic check``.
* ``ROLEWARD_DB_PATH`` — the only database selector, read through the engine module so the
  documented default (``./data/roleward.sqlite3``) lives in one place.

Nothing runs automatically: the application never imports this module and never calls
``upgrade``/``downgrade``; a developer (or CI) invokes Alembic explicitly.
"""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from roleward.adapters.persistence.sqlite.engine import (
    create_sqlite_engine,
    database_path_from_env,
    database_url,
    is_in_memory_database,
)
from roleward.adapters.persistence.sqlite.metadata import METADATA

#: Alembic's per-invocation configuration, loaded from `backend/alembic.ini`.
config = context.config

# Configure logging only when Alembic was started from the command line. A programmatic run (the
# test fixture calls `command.upgrade`) leaves the application's logging setup alone.
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

#: The single schema truth every revision is compared with.
target_metadata = METADATA


def run_migrations_offline() -> None:
    """Emit migration SQL without opening a database.

    Returns:
        None. The SQL is written to the configured output stream by Alembic.

    Notes:
        Offline mode exists for review and for a hand-run DDL script; nothing in this repository
        uses it. The URL is still built from `ROLEWARD_DB_PATH` so the emitted SQL names the same
        database that an online run would migrate.
    """
    database_path = database_path_from_env()
    context.configure(
        url=str(database_url(database_path)),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Apply the pending revisions on one connection from the application engine.

    Returns:
        None. Alembic runs the revision scripts and commits them in one transaction.

    Notes:
        The parent directory of a file database is created first, so the documented default path
        works on a fresh checkout without a manual ``mkdir``. The engine is disposed in a
        ``finally`` block, which releases the file handle and checkpoints the WAL sidecar.
    """
    database_path = database_path_from_env()
    if not is_in_memory_database(database_path):
        database_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_sqlite_engine(database_path)
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                # A migration that needs an ALTER gets a table rebuild on SQLite.
                render_as_batch=True,
                # A changed column type is a diff, not a silent no-op.
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
