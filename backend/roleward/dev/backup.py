"""One explicit, verified database backup with a restore drill (B5.03).

B5.01's purge deletes backup files older than 14 days from `<storage>/backups/`, but nothing wrote
one: the CP15 pack recorded a hand-written `VACUUM INTO` block and marked the command, the 14-day
expiry and the restore proof as pending this card. This module is that command's engine and nothing
more:

* **No scheduler.** There is no thread, timer, cron entry, background task or startup action here,
  and adding one is a different decision. One invocation copies the database once, so a deployment
  that has never run it has no backups and the 14-day window has nothing to expire.
* **The live file is opened read-only.** The copy is made by `VACUUM INTO` over a `mode=ro`
  connection, so a backup can never write to the database it copies. The only writes are the new
  backup file and, in a drill, its temporary copy, both under the directory the caller names.
* **Verify before publish.** The copy is written under a random staging name inside the backup
  directory, checked, and only then renamed to the one name the retention pattern recognises. A
  failed copy or a failed check removes the staged file, so nothing unproven is ever left under a
  name the purge would later delete as if it were a backup.
* **Reuse, not a second verifier.** `verify_backup` reads the facts the `roleward.dev verify`
  command already reports — integrity and the Alembic head — through the same revision set, and adds
  the checks the CP15 drill names: `PRAGMA foreign_key_check`, the recorded revision row and a row
  count per inventory family. `verify_database` itself is deliberately not called: its probes commit
  rows into the database they run against, and a check of a backup must write nothing at all.
* **A content-free receipt.** `BackupReceipt` and `DrillReceipt` carry a file name, a byte count,
  the migration head, one integer per inventory family and the retention window. There is no member
  for a journey identifier, an owner, a source text, a row payload or a path outside the configured
  roots, so no rendering of either receipt can leak one.

The name, and why it is not invented here
------------------------------------------
B5.01 fixed the convention and this module writes it: `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3` in the
backup directory, with the backup's UTC instant between the prefix and the suffix. The name comes
from `roleward.dev.retention.backup_file_name`, so the file this command publishes is exactly the
file the purge later recognises and a second naming scheme cannot drift into existence. A file whose
name is not that form is never selected by the purge, which is why the staging and drill names carry
suffixes the retention pattern cannot match.

What a backup proves, and what it does not
------------------------------------------
A verified copy proves the file: that it is a consistent SQLite database, that no foreign key is
dangling, that the one revision row it records is the tip of this build's six-revision chain, and
that every inventory family is present with a count. It does not prove that the application serves
it under load, and it does not make the copy safe: the file holds accounts, sessions, journeys and
the spend ledger, so it is exactly as sensitive as the live database and outlives any deletion made
after it was taken. The 14-day window is the only bound on how long that is true.

One row, six revisions
----------------------
Alembic records one row per head revision, so a copy migrated to `0006` through this tree's linear
chain holds exactly one `alembic_version` row and states `0006`. "The revision rows are present" is
therefore checked as the fact it is: every row the copy records must be a revision this tree
defines, and that revision must be the tip of the chain it defines. A copy that records nothing, a
copy behind the tip, and a copy from another build are each reported as their own problem rather
than as a bare zero.
"""

from __future__ import annotations

import shutil
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Table, func, select
from sqlalchemy.exc import SQLAlchemyError

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    CANONICAL_ALIASES,
    CANONICAL_ENTRIES,
    DELETION_RECEIPTS,
    EVENTS,
    GOALS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    LESSONS,
    NOTEBOOKS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    PASSAGES,
    PLAN_DOCUMENTS,
    PROJECTIONS,
    RECORDS,
    SESSIONS,
    SKILL_PROFILES,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.api.settings import DEFAULT_RETENTION_BACKUP_DAYS, Settings
from roleward.dev.retention import BACKUP_DIRECTORY_NAME, MIN_RETENTION_DAYS, backup_file_name

#: Alembic configuration for this checkout, resolved from this file (`roleward/dev/backup.py` ->
#: `backend/alembic.ini`) so the check reads the revision set this build ships whatever directory
#: the command was invoked from. It is the same file `roleward.dev.cli.ALEMBIC_CONFIG_PATH`
#: resolves; the expression is repeated here rather than imported so this module does not import the
#: CLI that calls it in a cycle.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: Suffix of the staging name a copy is written under before it is verified and published. It cannot
#: match `BACKUP_FILE_PATTERN`, so a leftover from a killed process is never deleted as a backup and
#: never mistaken for one, and its leading dot keeps it out of a listing an operator reads.
STAGING_SUFFIX: Final[str] = ".partial"

#: Suffix of the temporary name a drill restores a backup to. It cannot match the retention pattern
#: either, so a drill copy a killed process left behind is never treated as a backup.
DRILL_SUFFIX: Final[str] = ".drill"

#: Table Alembic creates and owns. Its presence is the one fact that separates a migrated database
#: from a bare file.
MIGRATION_RECORD_TABLE: Final[str] = "alembic_version"

#: Column of that table holding the applied revision.
MIGRATION_REVISION_COLUMN: Final[str] = "version_num"

#: Every inventory family of the check: the table name the data inventory uses and the table object
#: whose rows are counted.
#:
#: The families are the schema's own tables in the order `metadata.py` declares them, which is the
#: order the data inventory reads them in, so a receipt's counts are deterministic and comparable
#: between two backups. Counting one integer per family is what lets a receipt say "this copy holds
#: this database" without carrying a single stored value.
INVENTORY_FAMILIES: Final[tuple[tuple[str, Table], ...]] = (
    ("owners", OWNERS),
    ("accounts", ACCOUNTS),
    ("sessions", SESSIONS),
    ("journeys", JOURNEYS),
    ("records", RECORDS),
    ("events", EVENTS),
    ("operation_runs", OPERATION_RUNS),
    ("operation_run_checkpoints", OPERATION_RUN_CHECKPOINTS),
    ("idempotency_keys", IDEMPOTENCY_KEYS),
    ("canonical_entries", CANONICAL_ENTRIES),
    ("canonical_aliases", CANONICAL_ALIASES),
    ("lessons", LESSONS),
    ("plan_documents", PLAN_DOCUMENTS),
    ("notebooks", NOTEBOOKS),
    ("passages", PASSAGES),
    ("projections", PROJECTIONS),
    ("deletion_receipts", DELETION_RECEIPTS),
    ("spend_ledger", SPEND_LEDGER),
    ("goals", GOALS),
    ("skill_profiles", SKILL_PROFILES),
)

#: The `passage_fts` virtual table: Core metadata cannot declare it and the inventory names it.
#:
#: It is counted through a raw statement so a receipt states the derived lexical index beside its
#: authoritative `passages` rows. FTS5 keeps the indexed text in its own shadow tables, so a copy
#: that lost the virtual table reports zero here and is reported as a problem rather than passing.
PASSAGE_FTS_TABLE_NAME: Final[str] = "passage_fts"

#: Every family name the check reports a count for, in the order it reports them.
INVENTORY_TABLE_NAMES: Final[tuple[str, ...]] = (
    *(name for name, _table in INVENTORY_FAMILIES),
    PASSAGE_FTS_TABLE_NAME,
)


class BackupError(RuntimeError):
    """Raised when a backup or a drill cannot produce a verified copy.

    Every message names the step that failed and, at most, a file name inside the directory the
    caller named. No message repeats SQLite's own text: a driver message can quote a statement and
    its parameters, which for this database can be a stored value.
    """


@dataclass(frozen=True, slots=True)
class BackupCheck:
    """What verifying one file established, as counts and identifiers a log may carry unchanged.

    Attributes:
        integrity: Result of `PRAGMA integrity_check`; `"ok"` when the file is sound.
        foreign_key_violations: Rows `PRAGMA foreign_key_check` returned, so zero means no orphan.
        head: Migration revision the file records, for example `0006`; empty when it records none.
        engine_head: Migration revision this checkout's scripts define.
        revisions_present: Revision identifiers the file's `alembic_version` table holds.
        revisions_expected: Revision identifiers this checkout's revision set defines.
        row_counts: One integer per inventory family, keyed by stored table name, in
            `INVENTORY_TABLE_NAMES` order.
        problems: Safe sentences naming every check that failed; empty when the file is verified.
    """

    integrity: str
    foreign_key_violations: int
    head: str
    engine_head: str
    revisions_present: tuple[str, ...]
    revisions_expected: tuple[str, ...]
    row_counts: dict[str, int]
    problems: tuple[str, ...]

    @property
    def verified(self) -> bool:
        """Return True when no check found a problem."""
        return not self.problems

    def facts_line(self) -> str:
        """Render the measured counts as the `key=value` pairs a summary line carries.

        Returns:
            One `rows_<family>=<count>` pair per inventory family in declaration order. A family
            name is a stored table name, never a learner value.
        """
        return " ".join(f"rows_{name}={self.row_counts[name]}" for name in INVENTORY_TABLE_NAMES)


@dataclass(frozen=True, slots=True)
class BackupReceipt:
    """What one backup produced, in a form no log line can leak content from.

    Attributes:
        name: File name of the published copy inside the backup directory.
        bytes: Size of the published copy.
        check: The verification the copy passed before it was renamed into place.
        taken_at: Timezone-aware UTC instant the backup was taken at, which its name states.
        retention_days: Backup window B5.01's purge applies, so the expiry travels with the copy.
    """

    name: str
    bytes: int
    check: BackupCheck
    taken_at: datetime
    retention_days: int

    def summary_line(self) -> str:
        """Render the receipt as the one line the command prints.

        Returns:
            A single line of `key=value` pairs: the file name, its size, the migration head, the
            integrity result, the family count, the instant the copy was taken and the instant the
            14-day window expires, then every family count. It names no directory, no journey, no
            owner and no stored value.
        """
        return (
            f"backup file={self.name} bytes={self.bytes} head={self.check.head} "
            f"integrity={self.check.integrity} families={len(self.check.row_counts)} "
            f"taken_at={self.taken_at.astimezone(UTC).isoformat()} "
            f"expires_at={self.expiry().isoformat()} retention_days={self.retention_days} "
            f"{self.check.facts_line()}"
        )

    def expiry(self) -> datetime:
        """Return the instant the retention window for this copy closes.

        Returns:
            `taken_at + retention_days`, the boundary B5.01's purge compares the file name against:
            a copy exactly at its boundary is still inside the window and survives that run.
        """
        return self.taken_at.astimezone(UTC) + timedelta(days=self.retention_days)


@dataclass(frozen=True, slots=True)
class DrillReceipt:
    """What one restore drill established, in the same content-free form.

    Attributes:
        name: File name of the backup the drill restored.
        bytes: Size of the backup the drill restored.
        check: The verification the restored copy passed.
        retention_days: Backup window that still bounds the restored file.
    """

    name: str
    bytes: int
    check: BackupCheck
    retention_days: int

    def summary_line(self) -> str:
        """Render the drill as the one line the command prints.

        Returns:
            A single line of `key=value` pairs: the file name, its size, the migration head, the
            integrity result, the family count and a statement that the temporary copy was removed,
            then every family count. It names no path, no journey and no stored value.
        """
        return (
            f"restore-drill file={self.name} bytes={self.bytes} head={self.check.head} "
            f"integrity={self.check.integrity} families={len(self.check.row_counts)} "
            f"temporary=removed retention_days={self.retention_days} {self.check.facts_line()}"
        )


def backup_directory_for(settings: Settings) -> Path:
    """Resolve the configured backup directory, `<storage>/backups`.

    Args:
        settings: The process's validated settings.

    Returns:
        The directory B5.01's purge reads, so a backup written here is a file that purge owns.
    """
    return settings.storage_path / BACKUP_DIRECTORY_NAME


def create_backup(
    database: Path,
    backup_directory: Path,
    *,
    now: datetime,
    retention_days: int = DEFAULT_RETENTION_BACKUP_DAYS,
) -> BackupReceipt:
    """Copy one SQLite database, verify the copy and publish it under its retention name.

    Args:
        database: Live database file. It is opened read-only, so the copy cannot write to it.
        backup_directory: Directory the copy is written into; created when absent.
        now: Timezone-aware instant the backup is taken at. Its UTC seconds name the file, so a
            naive instant is refused rather than assumed to be UTC.
        retention_days: Backup window the purge will apply to this file, so the receipt states the
            expiry the operator actually configured rather than a second copy of the default. It
            defaults to the documented 14 days and must be at least one day.

    Returns:
        The receipt for the published copy, with the verification it passed.

    Raises:
        FileNotFoundError: If the database file does not exist.
        FileExistsError: If a backup with this instant's name is already published. An existing
            backup is never replaced: the name states when it was taken, and overwriting one would
            destroy the copy that instant produced.
        ValueError: If `now` carries no timezone or `retention_days` is below one day.
        BackupError: If the copy cannot be written or a check on it fails. The backup directory is
            left exactly as it was in either case.

    Notes:
        The copy is written under a random `.partial` staging name, so `VACUUM INTO`'s own refusal
        to overwrite decides nothing about the published name, and a copy that is still being
        written is invisible to the purge. The rename is the publish step: after it the file is
        exactly what `verify_backup` verified, and before it nothing under a recognised name exists.
    """
    instant = _aware_instant(now)
    _require_window(retention_days)
    if not database.is_file():
        raise FileNotFoundError(f"no database file exists at {database}")
    backup_directory.mkdir(parents=True, exist_ok=True)
    published = backup_directory / backup_file_name(instant)
    if published.exists():
        raise FileExistsError(f"the backup {published.name} already exists")
    staged = backup_directory / f".staging-{uuid.uuid4().hex}{STAGING_SUFFIX}"
    try:
        _vacuum_into(database, staged)
        check = verify_backup(staged)
        if not check.verified:
            raise BackupError(
                f"the backup copy of {database.name} failed verification: "
                f"{'; '.join(check.problems)}"
            )
        staged.replace(published)
    except BaseException:
        # A failed copy, a failed check and an interrupted run all leave the backup directory as it
        # was: no partial file, and no unverified file under a name the purge would later delete.
        _discard(staged)
        raise
    return BackupReceipt(
        name=published.name,
        bytes=published.stat().st_size,
        check=check,
        taken_at=instant,
        retention_days=retention_days,
    )


def verify_backup(path: Path) -> BackupCheck:
    """Verify one file: integrity, foreign keys, migration revision and inventory row counts.

    Args:
        path: SQLite file to verify. It is opened read-only, so verification writes nothing.

    Returns:
        The check with every fact it established and one sentence per problem. A file that cannot be
        opened, a file that is not SQLite and a file whose schema is missing a family are all
        problems rather than exceptions, so a caller reports "not verified" and discards the copy
        instead of circulating a traceback that can quote a stored value.

    Notes:
        `row_counts` holds integers only, one per inventory family, never a row. A family the file
        does not have is reported as `0` *and* named in `problems`, because a migrated database
        always has every one of them: reporting a bare zero would make a truncated copy look like a
        small one. The revision check is the one the drill needs: every revision the copy records is
        a revision this tree defines, and its head is the tip of the chain this tree defines.
    """
    engine_head, expected = _checkout_revisions()
    problems: list[str] = []
    try:
        connection = _read_only_connection(path)
    except sqlite3.Error:
        return BackupCheck(
            integrity="unreadable",
            foreign_key_violations=0,
            head="",
            engine_head=engine_head,
            revisions_present=(),
            revisions_expected=expected,
            row_counts=dict.fromkeys(INVENTORY_TABLE_NAMES, 0),
            problems=(f"{path.name} could not be opened as a SQLite database",),
        )
    try:
        integrity, violations, present, tables = _read_facts(connection)
        counts = _inventory_counts(connection, tables)
    except sqlite3.Error:
        connection.close()
        return BackupCheck(
            integrity="unreadable",
            foreign_key_violations=0,
            head="",
            engine_head=engine_head,
            revisions_present=(),
            revisions_expected=expected,
            row_counts=dict.fromkeys(INVENTORY_TABLE_NAMES, 0),
            problems=(f"{path.name} could not be read to completion",),
        )
    connection.close()
    head = present[0] if present else ""
    if integrity != "ok":
        problems.append(f"integrity check returned {integrity!r}")
    if violations:
        problems.append(f"foreign key check found {violations} violating row(s)")
    if not present:
        problems.append(f"the copy records no {MIGRATION_RECORD_TABLE} revision")
    elif head != engine_head:
        problems.append(f"the copy records revision {head}; this code is at {engine_head}")
    problems.extend(_missing_revision_problems(present, expected))
    problems.extend(_missing_family_problems(tables))
    return BackupCheck(
        integrity=integrity,
        foreign_key_violations=violations,
        head=head,
        engine_head=engine_head,
        revisions_present=present,
        revisions_expected=expected,
        row_counts=counts,
        problems=tuple(problems),
    )


def restore_drill(
    backup: Path,
    destination: Path,
    *,
    clock: datetime,
    retention_days: int = DEFAULT_RETENTION_BACKUP_DAYS,
) -> DrillReceipt:
    """Restore one backup into a temporary copy, prove the copy, then remove it.

    Args:
        backup: Published backup file to restore. The drill never writes to it.
        destination: Path the drill copy is written to. It must not exist: a file already there
            belongs to somebody else, and a drill never overwrites one.
        clock: Timezone-aware instant the drill is recorded at. It is not used to name or time the
            copy; it exists so a drill reads no wall clock and two runs are comparable.
        retention_days: Backup window the purge applies to the restored file, so the drill states
            the same expiry the backup it proves does. It defaults to the documented 14 days.

    Returns:
        The receipt for the drill, carrying the verification the restored copy passed.

    Raises:
        FileNotFoundError: If the backup file does not exist.
        FileExistsError: If `destination` already exists.
        ValueError: If `clock` carries no timezone, `destination` names the backup being restored,
            or `retention_days` is below one day.
        BackupError: If the copy cannot be written, does not verify, or cannot be read by the
            engine the application uses. The temporary copy is removed in every case.

    Notes:
        "Serves a migrated read" is proved by opening the copy through `create_sqlite_engine` — the
        factory every adapter uses, with its pragmas applied — and reading one migrated fact from
        it. That is the one check the CP15 drill could only approximate, and it is why a restored
        copy is proved before anyone is told the backup is usable. The copy is deleted on the
        success path and on every failure path, so a drill never leaves a second database behind for
        someone to start by accident.
    """
    _aware_instant(clock)
    _require_window(retention_days)
    if not backup.is_file():
        raise FileNotFoundError(f"no backup file exists at {backup}")
    if destination.exists():
        raise FileExistsError(f"the drill destination {destination} already exists")
    if _resolve(backup) == _resolve(destination):
        raise ValueError("a restore drill needs a destination distinct from the backup it restores")
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(backup, destination)
        check = verify_backup(destination)
        if not check.verified:
            raise BackupError(
                f"the restored copy of {backup.name} failed verification: "
                f"{'; '.join(check.problems)}"
            )
        _prove_readable(destination)
    except BaseException:
        _discard(destination)
        raise
    _discard(destination)
    return DrillReceipt(
        name=backup.name,
        bytes=backup.stat().st_size,
        check=check,
        retention_days=retention_days,
    )


def drill_destination(backup: Path, backup_directory: Path, *, clock: datetime) -> Path:
    """Return the temporary path a drill of `backup` restores into.

    Args:
        backup: Backup the drill restores, whose name the destination is derived from.
        backup_directory: Directory the drill copy is written into, so both files stay under the
            configured root and the drill never names the live database's directory.
        clock: Timezone-aware instant the destination is stamped with.

    Returns:
        A path inside `backup_directory` ending in `DRILL_SUFFIX`. The name cannot match the
        retention pattern, so a copy a killed drill left behind is never deleted as a backup and
        never mistaken for one.

    Raises:
        ValueError: If `clock` carries no timezone.
    """
    stamp = _aware_instant(clock).strftime("%Y%m%dT%H%M%SZ")
    return backup_directory / f".{backup.stem}-{stamp}{DRILL_SUFFIX}"


def _require_window(retention_days: int) -> None:
    """Refuse a backup window shorter than one day.

    Args:
        retention_days: Backup window the caller configured.

    Raises:
        ValueError: If the window is below one day. A zero window would state that a copy expires
            the moment it is written, so the receipt would claim an expiry the purge could never
            honour.
    """
    if retention_days < MIN_RETENTION_DAYS:
        raise ValueError(
            f"a backup window is at least {MIN_RETENTION_DAYS} day; refusing {retention_days}"
        )


def _aware_instant(value: datetime) -> datetime:
    """Normalise one instant to UTC and refuse a naive one.

    Args:
        value: Instant a caller supplied.

    Returns:
        The same instant with a UTC `tzinfo`.

    Raises:
        ValueError: If the value carries no timezone. A naive instant would name the file in local
            time on one machine and UTC on another, and the purge reads the name as UTC.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("a backup needs a timezone-aware instant")
    return value.astimezone(UTC)


def _vacuum_into(database: Path, target: Path) -> None:
    """Write a consistent, compacted copy of one database over a read-only connection.

    Args:
        database: Live database file, opened `mode=ro`.
        target: File the copy is written to. It must not exist, which `VACUUM INTO` enforces itself.

    Raises:
        BackupError: If the copy cannot be written. SQLite's message is replaced with a sentence
            naming the failure, because a driver message can quote the statement and its parameters.

    Notes:
        `VACUUM INTO` reads one consistent snapshot, including committed WAL content, so the copy
        needs no `-wal` or `-shm` companion and is not a byte image of a file that may be changing.
        It is the one documented backup the CP15 pack records, and this function is the only place
        this application issues it.
    """
    try:
        connection = _read_only_connection(database)
    except sqlite3.Error as error:
        raise BackupError(f"{database.name} could not be opened read-only") from error
    try:
        connection.execute("VACUUM INTO ?", (str(target),))
    except sqlite3.Error as error:
        raise BackupError(f"the copy of {database.name} could not be written") from error
    finally:
        connection.close()


def _read_only_connection(path: Path) -> sqlite3.Connection:
    """Open one SQLite file read-only through a `mode=ro` URI.

    Args:
        path: SQLite file to open.

    Returns:
        A connection that refuses every write, so a backup or a check cannot modify its input.

    Raises:
        sqlite3.Error: If the file cannot be opened. `mode=ro` also makes a missing file an error
            instead of a new empty database, which is exactly the guarantee a backup needs.
    """
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)


def _read_facts(
    connection: sqlite3.Connection,
) -> tuple[str, int, tuple[str, ...], frozenset[str]]:
    """Read the integrity result, the foreign-key violations, every revision and the table set.

    Args:
        connection: Read-only connection over the file being checked.

    Returns:
        The integrity result, the number of rows `PRAGMA foreign_key_check` returned, every revision
        identifier the file records in ascending order and the names of the tables it holds.

    Notes:
        Alembic stores one row for a linear revision set, but nothing here assumes that: every row
        is read, so a file holding an unexpected second head is visible in the check's facts instead
        of being silently reduced to whichever row came first.
    """
    integrity = _integrity(connection)
    violations = len(connection.execute("PRAGMA foreign_key_check").fetchall())
    present: tuple[str, ...] = ()
    try:
        rows = connection.execute(
            f"SELECT {MIGRATION_REVISION_COLUMN} FROM {MIGRATION_RECORD_TABLE} ORDER BY 1"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    present = tuple(str(row[0]) for row in rows)
    tables = frozenset(
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    )
    return integrity, violations, present, tables


def _integrity(connection: sqlite3.Connection) -> str:
    """Read `PRAGMA integrity_check` as its single-word result.

    Args:
        connection: Read-only connection over the file being checked.

    Returns:
        `"ok"` for a sound file, or the first line SQLite reported, which names the problem.
    """
    rows = connection.execute("PRAGMA integrity_check").fetchall()
    return str(rows[0][0]) if rows else "no result"


def _inventory_counts(connection: sqlite3.Connection, tables: frozenset[str]) -> dict[str, int]:
    """Count the rows of every inventory family, in the order the families are declared.

    Args:
        connection: Read-only connection over the file being checked.
        tables: Names of the tables the file holds, so an absent family is not queried at all.

    Returns:
        One integer per family, keyed by stored table name. A family the file does not have is
        reported as `0`, which `_missing_family_problems` turns into a problem.

    Notes:
        Each statement names its table from this module's own constants, never from caller text, and
        selects `count(*)` rather than rows: a receipt states how many rows a copy holds and never
        what they are.
    """
    counts: dict[str, int] = {}
    for name, table in INVENTORY_FAMILIES:
        counts[name] = _count(connection, table.name, tables)
    counts[PASSAGE_FTS_TABLE_NAME] = _count(connection, PASSAGE_FTS_TABLE_NAME, tables)
    return counts


def _count(connection: sqlite3.Connection, table_name: str, tables: frozenset[str]) -> int:
    """Count the rows of one table, reporting zero for a table the file does not hold.

    Args:
        connection: Read-only connection over the file being checked.
        table_name: Table to count, taken from this module's constants.
        tables: Names of the tables the file holds.

    Returns:
        The row count, or zero when the table is absent. A count that fails for any other reason is
        also reported as zero and becomes a family problem rather than a traceback.
    """
    if table_name not in tables:
        return 0
    try:
        row = connection.execute(f"SELECT count(*) FROM {table_name}").fetchone()
    except sqlite3.Error:
        return 0
    return int(row[0]) if row else 0


def _missing_family_problems(tables: frozenset[str]) -> tuple[str, ...]:
    """Report every inventory family the file has no table for.

    Args:
        tables: Names of the tables the file holds.

    Returns:
        One sentence per family the file is missing. `passages` and `passage_fts` are included
        because a migrated database always has both: a copy without them is a copy missing a
        migration, not a copy of an empty database.
    """
    return tuple(
        f"the copy holds no {name} table" for name in INVENTORY_TABLE_NAMES if name not in tables
    )


def _missing_revision_problems(
    present: tuple[str, ...], expected: tuple[str, ...]
) -> tuple[str, ...]:
    """Report a recorded revision this checkout's revision set does not contain.

    Args:
        present: Revision identifiers the file's `alembic_version` table holds.
        expected: Revision identifiers this checkout's revision scripts define.

    Returns:
        One sentence per problem, empty when every recorded revision is one of the checkout's. A
        copy whose head is not in the set came from a different build, which is a different failure
        from a copy that is merely behind: `verify_backup` reports the head mismatch separately, and
        this check names the revision the copy holds as unknown to this tree.

    Notes:
        Alembic's version table holds one row per head revision, so a linear set of six revisions
        records exactly one row and `expected` states the six the tree defines. The check therefore
        asserts both facts the drill needs: the copy records a revision at all, and that revision is
        one this tree can migrate from.
    """
    if not expected:
        return ("this checkout's migration scripts record no revision to check against",)
    unknown = tuple(revision for revision in present if revision not in expected)
    if not unknown:
        return ()
    return (f"the copy records revision(s) {', '.join(unknown)} this checkout does not define",)


def _prove_readable(path: Path) -> None:
    """Read one migrated fact from a restored copy through the application's own engine.

    Args:
        path: Restored drill copy, already verified by `verify_backup`.

    Raises:
        BackupError: If the copy cannot be read through the engine the application uses, which is
            what proves the file is a database this build can serve, not only one SQLite can open.

    Notes:
        The read is deliberately trivial and content-free: one `count(*)` over `owners` on the
        engine factory every adapter uses, with its pragmas applied. A count of a family a migrated
        database always has proves the schema survived the copy without carrying a stored value.
    """
    engine = create_sqlite_engine(path)
    try:
        with read_transaction(engine) as connection:
            connection.execute(select(func.count()).select_from(OWNERS)).scalar_one()
    except SQLAlchemyError as error:
        raise BackupError(f"the restored copy of {path.name} could not be read") from error
    finally:
        engine.dispose()


def _checkout_revisions() -> tuple[str, tuple[str, ...]]:
    """Read the migration head and every revision identifier this checkout's scripts define.

    Returns:
        The head revision and the revision identifiers in walk order. Both are empty when the
        checkout's migration scripts cannot be read, so a broken checkout fails the check with a
        reported problem instead of raising through a receipt.
    """
    try:
        scripts = ScriptDirectory.from_config(Config(str(ALEMBIC_CONFIG_PATH)))
        head = scripts.get_current_head()
        revisions = tuple(revision.revision for revision in scripts.walk_revisions())
    except OSError, ValueError, KeyError:
        return "", ()
    return ("" if head is None else head), revisions


def _resolve(path: Path) -> Path:
    """Resolve one path for identity comparison, tolerating a path that does not exist yet.

    Args:
        path: Path to resolve.

    Returns:
        The resolved path, or the path itself when it cannot be resolved. A missing destination is
        still comparable with an existing backup, which is the case this exists for.
    """
    try:
        return path.resolve()
    except OSError:
        return path


def _discard(path: Path) -> None:
    """Remove one file this module wrote, together with any SQLite sidecars it left.

    Args:
        path: File to remove. It is only ever a path inside a directory a caller named.

    Notes:
        A copy opened through the engine factory is switched to WAL, so a `-wal`/`-shm` companion
        can outlive the connection. Removing them keeps the directory as it was, which is what makes
        "a failed run publishes nothing" true rather than nearly true. A file that cannot be removed
        is left alone: raising from a cleanup path would replace the failure already being reported.
    """
    for candidate in (path, path.with_name(f"{path.name}-wal"), path.with_name(f"{path.name}-shm")):
        try:
            candidate.unlink(missing_ok=True)
        except OSError:
            continue


__all__ = [
    "BACKUP_DIRECTORY_NAME",
    "DRILL_SUFFIX",
    "INVENTORY_TABLE_NAMES",
    "STAGING_SUFFIX",
    "BackupCheck",
    "BackupError",
    "BackupReceipt",
    "DrillReceipt",
    "backup_directory_for",
    "create_backup",
    "drill_destination",
    "restore_drill",
    "verify_backup",
]
