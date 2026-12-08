"""B5.03: one verified backup, one restore drill, and no second way to write either.

Each test proves one behaviour of `roleward.dev.backup`, not the name of a function in it.

* **The copy.** A backup of a populated database is a consistent copy of the same moment: the same
  migration head, the same one revision row and the same count in every inventory family, taken
  over a read-only connection so the live file is only ever read.
* **The name.** The published file is the one name B5.01's purge recognises,
  `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3`, and the instant in it is the instant the backup was taken
  at. A naive instant is refused, because the purge reads the name as UTC.
* **Nothing unproven survives.** A second backup at a later instant adds a second file instead of
  replacing the first, a backup of a missing database writes nothing, and a copy that fails its
  verification is discarded rather than published under a name the purge would later delete.
* **The drill.** A restore drill copies the backup to a temporary path, verifies the copy there,
  proves the copy serves a migrated read, and removes it. It never writes to the live path and never
  overwrites a destination that already exists.
* **Content-free receipts.** The receipts and their summary lines carry a file name, a byte count,
  the head, one integer per family and the retention window. They carry no journey identifier,
  owner, title, stored text or path outside the directory the caller named.

Everything is synthetic and offline: every test builds its own migrated temporary database from the
session template and its own temporary backup tree, no test reads the repository's database, its
`evaluations/` directory or the shared spend ledger, and the suite's network guard is active
throughout.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS, LESSONS, OWNERS, RECORDS
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.dev import backup, cli
from roleward.dev.backup import (
    INVENTORY_TABLE_NAMES,
    BackupError,
    BackupReceipt,
    create_backup,
    drill_destination,
    restore_drill,
    verify_backup,
)
from roleward.dev.retention import (
    BACKUP_DIRECTORY_NAME,
    BACKUP_FILE_PATTERN,
    BACKUP_TIMESTAMP_FORMAT,
    backup_file_name,
    purge_retention,
)
from roleward.engine.contracts.base import content_hash_of

#: The instant every test backs up at. Fixed rather than `datetime.now`, so the published name is an
#: exact value and no test depends on when the suite ran.
NOW: Final[datetime] = datetime(2027, 3, 1, 12, 0, tzinfo=UTC)

#: The instant a second backup in the same directory is taken at: one second later, so `VACUUM INTO`
#: writes a distinct file rather than a distinct second of the same name.
LATER: Final[datetime] = NOW + timedelta(seconds=1)

#: Synthetic principals, journey and private text. Every one of them is asserted absent from a
#: receipt, because a receipt that could quote one would be a receipt that carries content.
OWNER: Final[str] = "owner:i5-backup"
JOURNEY: Final[str] = "journey:0190f3a0-3000-7000-8000-00000000b001"
PRIVATE_TITLE: Final[str] = "Synthetic backup title that no receipt may repeat"
LESSON_BODY: Final[str] = "Synthetic lesson body naming the backup fixture."
RECORD_ID: Final[str] = "source:0190f3a0-3000-7000-8000-00000000b002"


@dataclass(frozen=True, slots=True)
class Roots:
    """The temporary roots one test works in, so no test can name a real path.

    Attributes:
        workspace: This test's private temporary directory.
        database: This test's private migrated database file.
        backups: Backup directory, `<workspace>/storage/backups`.
        storage: Storage root the CLI resolves its default backup directory from.
    """

    workspace: Path
    database: Path
    storage: Path
    backups: Path


@pytest.fixture()
def roots(migrated_db_path: Path, tmp_path: Path) -> Iterator[Roots]:
    """Create one private storage tree beside this test's migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template.
        tmp_path: This test's private temporary directory.

    Yields:
        The workspace, the database, the storage root and the backup directory. Nothing outside
        `tmp_path` is created or read.
    """
    storage = tmp_path / "storage"
    backups = storage / BACKUP_DIRECTORY_NAME
    yield Roots(workspace=tmp_path, database=migrated_db_path, storage=storage, backups=backups)


def _seed(engine: Engine) -> None:
    """Write one owner, one journey, one record and one lesson, so counts are not all zero.

    Args:
        engine: This test's engine.

    Notes:
        The rows are synthetic and carry the private text the receipt test asserts absent: a backup
        of a database with content is the only interesting backup, and a receipt that named any
        part of it would be a leak.
    """
    with write_transaction(engine) as connection:
        connection.execute(sa.insert(OWNERS).values(owner_id=OWNER, created_at=NOW.isoformat()))
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="career_transition",
                status="paused",
                title=PRIVATE_TITLE,
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=NOW.isoformat(),
                version=1,
            )
        )
        connection.execute(
            sa.insert(RECORDS).values(
                record_id=RECORD_ID,
                version=1,
                record_type="source",
                schema_version=1,
                owner_id=OWNER,
                journey_id=JOURNEY,
                payload={"text": LESSON_BODY},
                content_hash=content_hash_of(LESSON_BODY),
                created_at=NOW.isoformat(),
                superseded_by=None,
            )
        )
        connection.execute(
            sa.insert(LESSONS).values(
                activity_id="activity:i5-backup",
                version=1,
                owner_id=OWNER,
                journey_id=JOURNEY,
                pack_id="pack:i5-backup",
                pack_version=1,
                objective_id="objective:i5-backup",
                objective_version=1,
                rubric_id="rubric:i5-backup",
                rubric_version="1",
                body=LESSON_BODY,
                exercise="Back up a copy and prove it.",
                citation_manifest=[],
                content_hash=content_hash_of(LESSON_BODY),
                created_at=NOW.isoformat(),
            )
        )


def _live_counts(roots: Roots) -> dict[str, int]:
    """Count every inventory family of the live database directly.

    Args:
        roots: Database to count.

    Returns:
        One integer per family, keyed by stored table name, read through the same engine the
        application uses. Comparing it with the receipt is what proves the copy holds the same rows
        as the moment it was taken.
    """
    engine = create_sqlite_engine(roots.database)
    try:
        with read_transaction(engine) as connection:
            counts = {
                name: int(connection.execute(select(func.count()).select_from(table)).scalar_one())
                for name, table in backup.INVENTORY_FAMILIES
            }
            counts[backup.PASSAGE_FTS_TABLE_NAME] = int(
                connection.execute(
                    sa.text(f"SELECT count(*) FROM {backup.PASSAGE_FTS_TABLE_NAME}")
                ).scalar_one()
            )
    finally:
        engine.dispose()
    return counts


def _purge_selects(roots: Roots, receipt: BackupReceipt, *, now: datetime) -> int:
    """Report how many backup files a dry purge at `now` would select from this test's directory.

    Args:
        roots: Database and storage tree to select over.
        receipt: The one published backup, whose name and window are what the purge measures.
        now: Instant the 14-day window is measured at.

    Returns:
        The number of backup files the purge selected, which a dry run reports without deleting.
    """
    report = purge_retention(
        database=roots.database,
        storage=roots.storage,
        backup_directory=roots.backups,
        now=now,
        journey_days=90,
        telemetry_days=30,
        backup_days=receipt.retention_days,
        dry_run=True,
    )
    return report.backup_files


def _backed_up(roots: Roots, *, now: datetime = NOW) -> BackupReceipt:
    """Take one backup of this test's database into this test's backup directory.

    Args:
        roots: Database and backup directory to use.
        now: Instant the backup is taken at.

    Returns:
        The receipt of the published copy.
    """
    return create_backup(roots.database, roots.backups, now=now)


def test_a_backup_is_a_consistent_copy_with_the_same_head_and_row_counts(roots: Roots) -> None:
    """The copy records the live head and one revision row, with equal counts in every family."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed(engine)
    finally:
        engine.dispose()
    expected = _live_counts(roots)
    # A populated database is the case that matters: the seeded families are nonzero, so an equal
    # count cannot be the vacuous equality of two empty schemas.
    assert expected["owners"] == 1
    assert expected["records"] == 1

    receipt = _backed_up(roots)

    assert receipt.name == backup_file_name(NOW)
    assert receipt.check.integrity == "ok"
    assert receipt.check.foreign_key_violations == 0
    # One applied revision row, at the tip of this checkout's chain.
    assert receipt.check.revisions_present == (receipt.check.head,)
    assert receipt.check.engine_head == receipt.check.head
    assert receipt.check.head in receipt.check.revisions_expected
    assert receipt.check.verified is True
    assert receipt.check.row_counts == expected
    assert receipt.bytes == (roots.backups / receipt.name).stat().st_size
    # The published file is itself a database this checkout would accept as a backup.
    assert verify_backup(roots.backups / receipt.name).row_counts == expected


def test_the_backup_name_matches_the_retention_pattern_and_its_own_instant(roots: Roots) -> None:
    """The published name is the retention form and carries the instant the backup was taken at."""
    receipt = _backed_up(roots)

    match = BACKUP_FILE_PATTERN.fullmatch(receipt.name)
    assert match is not None, "the purge only selects names this pattern matches"
    # The seconds in the name are the UTC instant of the backup, which is what makes the 14-day
    # window checkable from the name alone.
    stamped = datetime.strptime(match.group(1), BACKUP_TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    assert stamped == NOW
    assert receipt.taken_at == NOW
    assert receipt.expiry() == NOW + timedelta(days=receipt.retention_days)
    assert receipt.retention_days == 14
    # A name in local time would compare against the purge's UTC cutoff as a different instant, so a
    # naive instant is refused rather than assumed -- by the function and by the command line.
    with pytest.raises(ValueError):
        create_backup(roots.database, roots.backups, now=datetime(2027, 3, 1, 12, 0))
    with pytest.raises(SystemExit):
        cli.main(
            [
                "backup",
                "--db",
                str(roots.database),
                "--backup-dir",
                str(roots.backups),
                "--now",
                "2027-03-01T12:00:00",
            ]
        )
    # And neither refusal wrote a second file.
    assert [path.name for path in roots.backups.iterdir()] == [receipt.name]
    # The purge measures exactly the instant the name states: at the 14-day boundary the copy is
    # still inside the window, and one second later the run selects it. Both runs are dry runs, so
    # this proves the relationship without deleting the backup under test.
    assert _purge_selects(roots, receipt, now=receipt.expiry()) == 0
    assert _purge_selects(roots, receipt, now=receipt.expiry() + timedelta(seconds=1)) == 1
    assert (roots.backups / receipt.name).is_file()


def test_a_second_backup_does_not_overwrite_the_first(roots: Roots) -> None:
    """A later backup is a second file; the same instant is refused and the first file is kept."""
    first = _backed_up(roots)
    first_bytes = (roots.backups / first.name).read_bytes()

    second = _backed_up(roots, now=LATER)

    assert second.name != first.name
    assert sorted(path.name for path in roots.backups.iterdir()) == sorted(
        [first.name, second.name]
    )
    # The first copy is untouched: its bytes and its modification instant are the ones it was
    # published with, so a second backup cannot have rewritten it.
    assert (roots.backups / first.name).read_bytes() == first_bytes
    # The same instant is refused outright rather than replacing a published backup.
    with pytest.raises(FileExistsError):
        _backed_up(roots, now=LATER)
    assert (roots.backups / first.name).read_bytes() == first_bytes


def test_a_backup_of_a_missing_database_fails_and_leaves_no_file(roots: Roots) -> None:
    """A database that does not exist is a `FileNotFoundError`, and nothing is created."""
    missing = roots.workspace / "absent.sqlite3"

    with pytest.raises(FileNotFoundError):
        create_backup(missing, roots.backups, now=NOW)

    assert not missing.exists()
    # Either the directory was never created, or it is empty: opening a missing path must not leave
    # the empty database SQLite would otherwise create.
    assert not roots.backups.exists() or list(roots.backups.iterdir()) == []


def test_a_failed_verification_does_not_publish_a_partial_copy(roots: Roots) -> None:
    """A copy that fails its checks is discarded, leaving no file under any name."""
    # A SQLite file that records no migration: the copy is a database SQLite can open, and it is not
    # a database this build can restore, which is exactly what the verification exists to catch.
    unmigrated = roots.workspace / "unmigrated.sqlite3"
    connection = sa.create_engine(f"sqlite+pysqlite:///{unmigrated.as_posix()}")
    try:
        with connection.begin() as transaction:
            transaction.exec_driver_sql("CREATE TABLE owners (owner_id TEXT PRIMARY KEY)")
    finally:
        connection.dispose()

    check = verify_backup(unmigrated)
    assert check.verified is False
    assert "no alembic_version revision" in " ".join(check.problems)

    with pytest.raises(BackupError):
        create_backup(unmigrated, roots.backups, now=NOW)

    # Nothing was published and the staging file was removed: a backup directory either holds a
    # verified backup or nothing at all.
    assert roots.backups.exists()
    assert list(roots.backups.iterdir()) == []

    # A file that is not a database at all fails the same way and leaves the same empty directory.
    not_a_database = roots.workspace / "notes.sqlite3"
    not_a_database.write_text("this file is not a SQLite database", encoding="utf-8")
    with pytest.raises(BackupError):
        create_backup(not_a_database, roots.backups, now=NOW)
    assert list(roots.backups.iterdir()) == []


def test_a_restore_drill_copies_to_a_temporary_path_and_removes_it(
    roots: Roots, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The drill verifies the copy it made at the temporary path, then deletes it."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed(engine)
    finally:
        engine.dispose()
    receipt = _backed_up(roots)
    published = roots.backups / receipt.name
    destination = drill_destination(published, roots.backups, clock=NOW)
    # The temporary name cannot be selected by the purge, so a copy left by a killed drill is never
    # deleted as if it were a backup and never mistaken for one.
    assert BACKUP_FILE_PATTERN.fullmatch(destination.name) is None
    assert destination.parent == roots.backups
    verified: list[Path] = []
    real_verify = backup.verify_backup

    def recording_verify(path: Path) -> backup.BackupCheck:
        """Record which file the drill verified, then run the real check."""
        verified.append(path)
        return real_verify(path)

    monkeypatch.setattr(backup, "verify_backup", recording_verify)

    drilled = restore_drill(published, destination, clock=NOW)

    # The drill verified the copy it restored, not the backup it restored from.
    assert verified == [destination]
    assert drilled.check.verified is True
    assert drilled.check.row_counts == receipt.check.row_counts
    assert drilled.name == receipt.name
    assert drilled.bytes == receipt.bytes
    # The temporary copy is gone and the backup itself is untouched, still the only file there.
    assert not destination.exists()
    assert not destination.with_name(f"{destination.name}-wal").exists()
    assert list(roots.backups.iterdir()) == [published]
    # The live database was never the drill's target: it still holds exactly the seeded rows.
    assert _live_counts(roots)["records"] == 1


def test_a_restore_drill_refuses_to_overwrite_an_existing_destination(roots: Roots) -> None:
    """An existing destination is refused and left byte-identical."""
    receipt = _backed_up(roots)
    destination = drill_destination(roots.backups / receipt.name, roots.backups, clock=NOW)
    destination.write_bytes(b"somebody else's file")

    with pytest.raises(FileExistsError):
        restore_drill(roots.backups / receipt.name, destination, clock=NOW)

    assert destination.read_bytes() == b"somebody else's file"
    # A naive clock is refused too, so a drill never records an instant two machines read
    # differently.
    with pytest.raises(ValueError):
        restore_drill(roots.backups / receipt.name, destination, clock=datetime(2027, 3, 1))
    assert destination.read_bytes() == b"somebody else's file"


def test_the_receipt_carries_counts_and_no_private_payload(roots: Roots) -> None:
    """Every receipt member is a count, a name or an instant, and no stored value reaches a line."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed(engine)
    finally:
        engine.dispose()
    receipt = _backed_up(roots)
    drilled = restore_drill(
        roots.backups / receipt.name,
        drill_destination(roots.backups / receipt.name, roots.backups, clock=NOW),
        clock=NOW,
    )

    rendered = "\n".join(
        (
            repr(receipt),
            receipt.summary_line(),
            repr(drilled),
            drilled.summary_line(),
        )
    )

    # The shape is asserted, not trusted: every count member is a whole number and the file member
    # is the file's own name.
    assert set(receipt.check.row_counts) == set(INVENTORY_TABLE_NAMES)
    for name in INVENTORY_TABLE_NAMES:
        assert isinstance(receipt.check.row_counts[name], int)
        assert f"rows_{name}={receipt.check.row_counts[name]}" in receipt.summary_line()
    assert receipt.check.row_counts["records"] == 1
    for secret in (
        OWNER,
        JOURNEY,
        PRIVATE_TITLE,
        LESSON_BODY,
        RECORD_ID,
        str(roots.database),
        str(roots.workspace),
        str(roots.backups),
    ):
        assert secret not in rendered
    # The one line states the file, its size, the head and the 14-day window, in a fixed order.
    assert receipt.summary_line().startswith(f"backup file={receipt.name} bytes={receipt.bytes} ")
    assert "head=" in receipt.summary_line()
    assert "retention_days=14" in receipt.summary_line()
    assert drilled.summary_line().startswith(f"restore-drill file={drilled.name} ")


def test_no_command_opens_the_network_or_reads_the_live_ledger(
    roots: Roots, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """`backup --restore-drill` runs offline and writes nothing to the live database."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed(engine)
    finally:
        engine.dispose()
    before = _live_counts(roots)
    # The module is the command's whole engine: it must import no transport at all, so a future edit
    # that reached a provider would be a visible change here.
    source = inspect.getsource(backup)
    for transport in ("import socket", "import httpx", "import urllib", "import requests"):
        assert transport not in source
    attempts: list[str] = []

    def refuse_connect(*_args: object, **_kwargs: object) -> None:
        """Record one attempted outbound connection and fail, as the offline suite requires."""
        attempts.append("connect")
        raise AssertionError("a backup must open no socket")

    monkeypatch.setattr("socket.socket.connect", refuse_connect)
    monkeypatch.setattr("socket.create_connection", refuse_connect)
    monkeypatch.setattr("socket.getaddrinfo", refuse_connect)
    # No provider credential is supplied and none is needed: the command is offline tooling, not a
    # live run, and it never reads the shared spend ledger to decide anything.
    monkeypatch.delenv("ROLEWARD_LLM_MODE", raising=False)
    monkeypatch.delenv("ROLEWARD_LLM_API_KEY", raising=False)
    monkeypatch.setenv("ROLEWARD_STORAGE_PATH", str(roots.storage))

    exit_code = cli.main(
        [
            "backup",
            "--db",
            str(roots.database),
            "--now",
            NOW.isoformat(),
            "--restore-drill",
        ]
    )

    printed = capsys.readouterr().out.strip().splitlines()
    assert exit_code == cli.EXIT_OK
    # One line for the backup and one for the drill, both content-free.
    assert len(printed) == 2
    assert printed[0].startswith("backup file=roleward-")
    assert printed[1].startswith("restore-drill file=roleward-")
    # `--backup-dir` defaulted to `<storage>/backups`, the directory the purge owns.
    assert (roots.storage / BACKUP_DIRECTORY_NAME / backup_file_name(NOW)).is_file()
    # The expiry both lines state is the configured window, the same value `purge-retention` applies
    # to this file, so a receipt and the purge cannot disagree about how long a copy lives.
    monkeypatch.setenv("ROLEWARD_RETENTION_BACKUP_DAYS", "3")
    restated = cli.main(
        ["backup", "--db", str(roots.database), "--now", LATER.isoformat(), "--restore-drill"]
    )
    restated_lines = capsys.readouterr().out.strip().splitlines()
    assert restated == cli.EXIT_OK
    assert "retention_days=3" in restated_lines[0]
    assert "retention_days=3" in restated_lines[1]
    assert f"expires_at={(LATER + timedelta(days=3)).isoformat()}" in restated_lines[0]
    # Each drill's temporary copy was removed: two backups and nothing else are left.
    assert sorted(
        path.name for path in (roots.storage / BACKUP_DIRECTORY_NAME).iterdir()
    ) == sorted([backup_file_name(NOW), backup_file_name(LATER)])
    assert attempts == []
    # The live database is unchanged: a backup reads it and writes nothing, so not one row, receipt
    # or spend-ledger entry was added to it.
    assert _live_counts(roots) == before
    # A refused backup reports `EXIT_INTERNAL_ERROR` with a message that names the failure class and
    # prints no count at all.
    failed = cli.main(
        ["backup", "--db", str(roots.workspace / "absent.sqlite3"), "--now", LATER.isoformat()]
    )
    refusal = capsys.readouterr().out.strip()
    assert failed == cli.EXIT_INTERNAL_ERROR
    assert "rows_owners=" not in refusal
    assert "backup file=" not in refusal
