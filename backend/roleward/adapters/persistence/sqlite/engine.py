"""SQLite engine factory, per-connection pragmas and the single connection scope.

Every connection Roleward opens comes from :func:`create_sqlite_engine`, so Alembic, the store and
the tests all see the same pragmas applied in the same order. The engine is SQLAlchemy 2.1 **Core**
over the stdlib `sqlite3` driver: synchronous, no async driver, no `greenlet` and no ORM identity
map (ADR-002, plan section 6.1).

Pragma choices:

* ``foreign_keys=ON``: SQLite ignores foreign keys unless asked, and the setting is per connection.
  Without it the documented orphan insert would silently succeed.
* ``busy_timeout=5000``: a writer that finds the file locked waits five seconds instead of failing
  immediately with ``SQLITE_BUSY``. It mirrors the five-second DBAPI ``timeout`` in ``connect_args``
  so a single-writer deployment degrades into a bounded wait, never an unbounded one.
* ``synchronous=NORMAL``: the documented pairing for WAL on local disk. A committed transaction
  survives an application crash; only an operating-system crash or power loss can lose the most
  recent commit, which is acceptable for a local demo database.
* ``journal_mode=WAL``: file databases only. WAL is recorded in the database header and lets
  readers proceed while the single writer commits. An in-memory database has no WAL journal at all,
  so asking it for one is a silent no-op at best and is deliberately skipped.

Importing this module opens no connection, creates no file and runs no migration: C1 requires that
no application import path can apply a migration. ``BEGIN IMMEDIATE`` is also deliberately absent;
the one write-transaction recipe belongs to the commit path (C2/C4), not to the engine.
"""

from __future__ import annotations

import os
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL, Connection
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry

#: Environment variable that selects the SQLite database file (plan section 6.1).
DATABASE_PATH_ENV: Final[str] = "ROLEWARD_DB_PATH"

#: Default database path, relative to the process working directory. `data/` and `*.sqlite3` are
#: both gitignored, so the documented local default can never be committed.
DEFAULT_DATABASE_PATH: Final[Path] = Path("data") / "roleward.sqlite3"

#: SQLite sentinel for a private in-memory database; used by unit tests, never by the application.
IN_MEMORY_DATABASE: Final[str] = ":memory:"

#: SQLAlchemy dialect name for the stdlib synchronous driver pinned by D-02.
DIALECT: Final[str] = "sqlite+pysqlite"

#: Seconds the DBAPI waits for a locked database before raising ``sqlite3.OperationalError``.
CONNECTION_TIMEOUT_SECONDS: Final[int] = 5

#: Milliseconds SQLite waits for a lock before returning ``SQLITE_BUSY`` on a statement.
BUSY_TIMEOUT_MILLISECONDS: Final[int] = 5000

#: Journal mode switch, applied only to a file database.
WAL_PRAGMA: Final[str] = "PRAGMA journal_mode=WAL"

#: Pragmas that are per connection and apply to in-memory and file databases alike.
CONNECTION_PRAGMAS: Final[tuple[str, ...]] = (
    "PRAGMA foreign_keys=ON",
    f"PRAGMA busy_timeout={BUSY_TIMEOUT_MILLISECONDS}",
    "PRAGMA synchronous=NORMAL",
)


def database_path_from_env(environ: Mapping[str, str] | None = None) -> Path:
    """Resolve the configured database path from ``ROLEWARD_DB_PATH``.

    Args:
        environ: Environment mapping to read. Defaults to ``os.environ``; tests pass a literal
            mapping so no process-wide mutation is needed.

    Returns:
        The configured path, or :data:`DEFAULT_DATABASE_PATH` when the variable is unset or blank.
        A relative value stays relative, so it resolves against the working directory of the
        process that opened the database.

    Notes:
        A blank value counts as unset rather than as "the current directory": an exported but empty
        shell variable would otherwise hand SQLite a path that cannot name a database file.
    """
    source = os.environ if environ is None else environ
    configured = source.get(DATABASE_PATH_ENV, "").strip()
    return Path(configured) if configured else DEFAULT_DATABASE_PATH


def is_in_memory_database(database_path: str | Path) -> bool:
    """Report whether a database path names SQLite's private in-memory database.

    Args:
        database_path: Configured path or the ``:memory:`` sentinel.

    Returns:
        True only for ``:memory:``. Other URI-like spellings are intentionally not special-cased:
        Roleward is configured with a filesystem path, so an unexpected URI shape fails as a file
        name instead of quietly becoming an in-memory database with no durability.
    """
    return str(database_path) == IN_MEMORY_DATABASE


def database_url(database_path: str | Path) -> URL:
    """Build the SQLAlchemy URL for one SQLite database.

    Args:
        database_path: File path, or ``:memory:`` for an in-memory database.

    Returns:
        A ``sqlite+pysqlite`` URL. ``URL.create`` percent-encodes the path, so a Windows drive
        letter, a space or a non-ASCII character cannot corrupt the URL; the dialect decodes it
        back to the same file path.

    Raises:
        ValueError: If SQLAlchemy rejects the driver name or the database value. Neither can happen
            for this module's fixed inputs.
    """
    return URL.create(DIALECT, database=str(database_path))


def create_sqlite_engine(database_path: str | Path, *, echo: bool = False) -> Engine:
    """Create the one engine shape Roleward uses, with its pragma listener attached.

    Args:
        database_path: SQLite file path, or ``:memory:`` for a throwaway database.
        echo: When true, log every statement to the ``sqlalchemy.engine`` logger. False everywhere
            except a local debugging session; echoed SQL can carry payload values.

    Returns:
        A synchronous SQLAlchemy engine. The caller owns it and must call ``dispose()`` so the file
        handle and any WAL sidecar are released.

    Notes:
        ``connect_args`` repeats the two documented settings. The DBAPI ``timeout`` bounds how long
        opening or locking the file may block, and ``check_same_thread=False`` allows one pooled
        connection to be used from a thread other than the one that created it — the pool still
        hands a connection to one thread at a time. For ``:memory:`` SQLAlchemy keeps one database
        per thread, so it is only suitable for a single-threaded test.
    """
    supports_wal = not is_in_memory_database(database_path)
    engine = create_engine(
        database_url(database_path),
        connect_args={"timeout": CONNECTION_TIMEOUT_SECONDS, "check_same_thread": False},
        echo=echo,
    )
    event.listen(engine, "connect", partial(_apply_connection_pragmas, supports_wal=supports_wal))
    return engine


def _apply_connection_pragmas(
    dbapi_connection: DBAPIConnection,
    connection_record: ConnectionPoolEntry,
    *,
    supports_wal: bool,
) -> None:
    """Apply the documented pragmas to one freshly created DBAPI connection.

    Args:
        dbapi_connection: Raw DBAPI connection handed over by the pool, before SQLAlchemy wraps it.
        connection_record: Pool entry that owns the connection. Unused; the ``connect`` event passes
            it and the listener signature must accept it.
        supports_wal: False for an in-memory database, which has no WAL journal to switch to.

    Notes:
        The listener runs on every physical connect, so a reopened or recreated connection is
        configured exactly like the first one. ``journal_mode`` is persistent in the database file
        while the other three pragmas are per connection, which is why all of them are applied on
        every connect rather than once. WAL is switched first: journal mode may not change inside a
        transaction, and a connection that has just opened has none.
    """
    cursor = dbapi_connection.cursor()
    try:
        if supports_wal:
            cursor.execute(WAL_PRAGMA)
        for statement in CONNECTION_PRAGMAS:
            cursor.execute(statement)
    finally:
        cursor.close()


@contextmanager
def connection_scope(engine: Engine) -> Generator[Connection]:
    """Yield one pooled connection for the duration of a ``with`` block.

    Args:
        engine: Engine returned by :func:`create_sqlite_engine`.

    Yields:
        A SQLAlchemy ``Connection``. Statements run inside SQLAlchemy's implicit transaction;
        nothing is committed here.

    Notes:
        Committing is deliberately not this helper's job: the only place that commits is the store's
        commit path (C2/C4), which opens ``BEGIN IMMEDIATE`` itself. On exit the connection is
        closed even after an exception, which rolls back an uncommitted implicit transaction and
        returns the connection to the pool.
    """
    with engine.connect() as connection:
        yield connection
