"""B5.01: the retention purge removes what is past its window and nothing else.

Each test proves one behaviour of `roleward.dev.retention.purge_retention`, not the name of a
function in it.

* **Journeys.** A journey whose last activity is older than the journey window at the injected
  instant is purged through the product's own deletion path, so its every family is gone and a
  hashed receipt records the removal. A journey inside the window is untouched, and a journey whose
  last activity is exactly the cutoff instant survives, because the window is "older than".
* **Failure isolation.** A journey whose own deletion transaction rolls back writes nothing for
  itself — no delete, no receipt — and the other expired journeys still purge. The report counts it
  in `journeys_failed` and names nothing.
* **Telemetry and backups.** Event files older than the telemetry window are removed and newer ones
  are kept; a missing telemetry directory is an empty result. Backup files older than the backup
  window are removed, and a file whose name is not `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3` is never
  deleted.
* **Dry run and idempotence.** A dry run reports the same selection as the real run and writes
  nothing: no row disappears, no receipt is added and no file is unlinked. A second real run at the
  same instant reports zeros.
* **A content-free report.** The report and its summary line carry counts, windows and the instant,
  and no journey identifier, owner, title, stored text or path outside the configured roots.

Everything is synthetic and offline: every test builds its own migrated temporary database from the
session template and its own temporary storage tree, no test sleeps and none touches the
repository's data directory, `evaluations/` or the live ledger.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    DELETION_RECEIPTS,
    JOURNEYS,
    LESSONS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.dev import cli, retention
from roleward.dev.retention import (
    BACKUP_DIRECTORY_NAME,
    RETENTION_LOGGER_NAME,
    RetentionReport,
    backup_file_name,
    purge_retention,
)
from roleward.engine.contracts.base import content_hash_of

#: The instant every test measures at. It is fixed rather than `datetime.now`, so a window boundary
#: is an exact date and no test depends on when the suite ran.
NOW: Final[datetime] = datetime(2027, 3, 1, 12, 0, tzinfo=UTC)

#: The windows these tests pass, distinct from each other so a mix-up would be visible.
JOURNEY_DAYS: Final[int] = 90
TELEMETRY_DAYS: Final[int] = 30
BACKUP_DAYS: Final[int] = 14

#: Synthetic principals and their journeys.
OWNER: Final[str] = "owner:i5-retention"
JOURNEY_STALE: Final[str] = "journey:0190f3a0-2000-7000-8000-00000000a001"
JOURNEY_RECENT: Final[str] = "journey:0190f3a0-2000-7000-8000-00000000a002"
JOURNEY_BOUNDARY: Final[str] = "journey:0190f3a0-2000-7000-8000-00000000a003"
JOURNEY_ALSO_STALE: Final[str] = "journey:0190f3a0-2000-7000-8000-00000000a004"

#: One stored title, used to prove no report member can quote it.
PRIVATE_TITLE: Final[str] = "Synthetic retention title that no summary line may repeat"

#: A lesson body, so a purged journey's derived family is provably gone.
LESSON_BODY: Final[str] = "Synthetic lesson body naming the retention fixture."

#: The telemetry and backup file names each test writes.
EXPIRED_EVENT_DAY_OFFSET: Final[int] = TELEMETRY_DAYS + 5
FRESH_EVENT_DAY_OFFSET: Final[int] = TELEMETRY_DAYS - 5
EXPIRED_BACKUP_OFFSET: Final[timedelta] = timedelta(days=BACKUP_DAYS + 2)
FRESH_BACKUP_OFFSET: Final[timedelta] = timedelta(days=BACKUP_DAYS - 2)


@dataclass(frozen=True, slots=True)
class Roots:
    """The temporary roots one test purges, so no test can name a real path.

    Attributes:
        database: This test's private migrated database file.
        storage: Storage root whose `telemetry` and `backups` children hold the files.
        backups: Backup directory, `storage/backups`.
    """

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
        The database, the storage root and its backup directory. Nothing outside `tmp_path` is
        created or read.
    """
    storage = tmp_path / "storage"
    backups = storage / BACKUP_DIRECTORY_NAME
    backups.mkdir(parents=True)
    yield Roots(database=migrated_db_path, storage=storage, backups=backups)


def _instant(days_ago: int) -> datetime:
    """Return the instant one whole number of days before the fixed `NOW`.

    Args:
        days_ago: Days to subtract; zero is `NOW` itself.

    Returns:
        A timezone-aware instant, so a stored timestamp has the offset the schema expects.
    """
    return NOW - timedelta(days=days_ago)


def _insert_journey(
    engine: Engine, journey_id: str, *, updated_at: datetime, version: int = 1
) -> None:
    """Insert one journey row with a chosen last-activity instant.

    Args:
        engine: This test's engine.
        journey_id: Journey identifier to store.
        updated_at: Instant the row records as its last activity.
        version: Optimistic version the row reports.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=OWNER,
                mode="career_transition",
                status="paused",
                title=PRIVATE_TITLE,
                target_date=None,
                hours_per_week=6,
                capacity_minutes=[360, 360],
                updated_at=updated_at.isoformat(),
                version=version,
            )
        )


def _insert_lesson(engine: Engine, journey_id: str, activity_id: str) -> None:
    """Insert one frozen lesson of a journey, so its derived family has a row to lose.

    Args:
        engine: This test's engine.
        journey_id: Journey the lesson is scoped to.
        activity_id: Activity the lesson freezes.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(LESSONS).values(
                activity_id=activity_id,
                version=1,
                owner_id=OWNER,
                journey_id=journey_id,
                pack_id="pack:i5-retention",
                pack_version=1,
                objective_id="objective:i5-retention",
                objective_version=1,
                rubric_id="rubric:i5-retention",
                rubric_version="1",
                body=LESSON_BODY,
                exercise="Purge only what the window names.",
                citation_manifest=[],
                content_hash=content_hash_of(LESSON_BODY),
                created_at=_instant(200).isoformat(),
            )
        )


def _insert_run(engine: Engine, run_id: str, journey_id: str) -> None:
    """Insert one completed operation run of a journey.

    Args:
        engine: This test's engine.
        run_id: Run identifier to store.
        journey_id: Journey the run is scoped to.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OPERATION_RUNS).values(
                run_id=run_id,
                operation="generate_plan",
                owner_id=OWNER,
                journey_id=journey_id,
                idempotency_key=f"replay-{run_id[-4:]}",
                input_versions={"expected_versions": {}},
                status="complete",
                attempt_count=0,
                lease_owner=None,
                lease_expires_at=None,
                started_at=_instant(200).isoformat(),
                finished_at=_instant(200).isoformat(),
            )
        )


def _seed_owner(engine: Engine) -> None:
    """Insert the synthetic owner anchor every journey row references.

    Args:
        engine: This test's engine.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=OWNER, created_at=_instant(400).isoformat())
        )


def _write_event_file(directory: Path, name: str) -> Path:
    """Write one telemetry event file with a chosen name.

    Args:
        directory: Telemetry directory; it is created when absent.
        name: Exact file name, normally `events-YYYY-MM-DD.jsonl`.

    Returns:
        The file that was written.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text("{}\n", encoding="utf-8")
    return path


def _write_backup_file(directory: Path, name: str) -> Path:
    """Write one synthetic backup file with a chosen name.

    Args:
        directory: Backup directory.
        name: Exact file name.

    Returns:
        The file that was written. It holds no real database bytes: the purge reads a name, never a
        file's content.
    """
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_bytes(b"synthetic-backup-not-a-database")
    return path


def _journey_count(engine: Engine, journey_id: str) -> int:
    """Count the stored journey rows of one identifier.

    Args:
        engine: This test's engine.
        journey_id: Journey whose rows are counted.

    Returns:
        One, or zero when the journey is gone.
    """
    with read_transaction(engine) as connection:
        statement = (
            select(func.count()).select_from(JOURNEYS).where(JOURNEYS.c.journey_id == journey_id)
        )
        return int(connection.execute(statement).scalar_one())


def _count(engine: Engine, table: sa.Table, **equalities: object) -> int:
    """Count the rows of one table matching the given column equalities.

    Args:
        engine: This test's engine.
        table: Table whose rows are counted.
        **equalities: Column name to expected value.

    Returns:
        The number of matching rows.
    """
    predicates = [table.c[name] == value for name, value in equalities.items()]
    with read_transaction(engine) as connection:
        statement = select(func.count()).select_from(table).where(*predicates)
        return int(connection.execute(statement).scalar_one())


def _purge(roots: Roots, *, dry_run: bool, now: datetime = NOW) -> RetentionReport:
    """Run one purge against this test's roots with the three windows this file fixes.

    Args:
        roots: Database and storage tree to purge.
        dry_run: Whether the run may delete anything.
        now: Instant the windows are measured at.

    Returns:
        The report the run produced.
    """
    return purge_retention(
        database=roots.database,
        storage=roots.storage,
        backup_directory=roots.backups,
        now=now,
        journey_days=JOURNEY_DAYS,
        telemetry_days=TELEMETRY_DAYS,
        backup_days=BACKUP_DAYS,
        dry_run=dry_run,
    )


def test_a_journey_inactive_past_the_window_is_purged_at_the_injected_instant(
    roots: Roots,
) -> None:
    """A journey last active longer ago than the window is deleted with its own families."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed_owner(engine)
        _insert_journey(engine, JOURNEY_STALE, updated_at=_instant(JOURNEY_DAYS + 1))
        _insert_lesson(engine, JOURNEY_STALE, "activity:i5-retention-stale")
        _insert_run(engine, "run:i5-retention-stale", JOURNEY_STALE)
        assert _journey_count(engine, JOURNEY_STALE) == 1

        report = _purge(roots, dry_run=False)

        assert report.journeys_purged == 1
        assert report.journeys_failed == 0
        assert _journey_count(engine, JOURNEY_STALE) == 0
        # The derived families go with the journey, so a purge is the whole deletion inventory.
        assert _count(engine, LESSONS, journey_id=JOURNEY_STALE) == 0
        assert _count(engine, OPERATION_RUNS, journey_id=JOURNEY_STALE) == 0
        # The deletion wrote its own hashed receipt, so the purge leaves the same evidence a
        # learner's delete does and no second kind of record.
        assert _count(engine, DELETION_RECEIPTS, journey_id=JOURNEY_STALE) == 1
        assert _count(engine, OWNERS, owner_id=OWNER) == 1
    finally:
        engine.dispose()


def test_a_journey_inside_the_window_is_untouched(roots: Roots) -> None:
    """A journey active more recently than the window keeps every row it has."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed_owner(engine)
        _insert_journey(engine, JOURNEY_RECENT, updated_at=_instant(JOURNEY_DAYS - 1))
        _insert_lesson(engine, JOURNEY_RECENT, "activity:i5-retention-recent")

        report = _purge(roots, dry_run=False)

        assert report.journeys_purged == 0
        assert report.journeys_failed == 0
        assert _journey_count(engine, JOURNEY_RECENT) == 1
        assert _count(engine, LESSONS, journey_id=JOURNEY_RECENT) == 1
        assert _count(engine, DELETION_RECEIPTS, journey_id=JOURNEY_RECENT) == 0
        # A journey created today with no build activity at all is likewise inside the window.
        _insert_journey(engine, JOURNEY_ALSO_STALE, updated_at=NOW)
        assert _purge(roots, dry_run=False).journeys_purged == 0
        assert _journey_count(engine, JOURNEY_ALSO_STALE) == 1
    finally:
        engine.dispose()


def test_the_window_boundary_is_strictly_older_than(roots: Roots) -> None:
    """A journey last active exactly at the cutoff is kept; one instant earlier is purged."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed_owner(engine)
        cutoff = NOW - timedelta(days=JOURNEY_DAYS)
        _insert_journey(engine, JOURNEY_BOUNDARY, updated_at=cutoff)
        _insert_journey(engine, JOURNEY_STALE, updated_at=cutoff - timedelta(microseconds=1))

        report = _purge(roots, dry_run=False)

        assert report.journeys_purged == 1
        # The boundary row survives: the window is "older than", never "at least as old as".
        assert _journey_count(engine, JOURNEY_BOUNDARY) == 1
        assert _journey_count(engine, JOURNEY_STALE) == 0
    finally:
        engine.dispose()


def test_one_failing_journey_writes_nothing_for_it_and_the_others_still_purge(
    roots: Roots, caplog: pytest.LogCaptureFixture
) -> None:
    """A journey whose deletion rolls back is counted, named by no identifier, and isolated."""
    caplog.set_level(logging.WARNING, logger=RETENTION_LOGGER_NAME)
    engine = create_sqlite_engine(roots.database)
    try:
        _seed_owner(engine)
        _insert_journey(engine, JOURNEY_STALE, updated_at=_instant(JOURNEY_DAYS + 5))
        _insert_lesson(engine, JOURNEY_STALE, "activity:i5-retention-stale")
        _insert_journey(engine, JOURNEY_ALSO_STALE, updated_at=_instant(JOURNEY_DAYS + 6))
        _insert_lesson(engine, JOURNEY_ALSO_STALE, "activity:i5-retention-also-stale")
        # A trigger in this test's own temporary database makes the real adapter's deletion of one
        # journey abort: the transaction rolls back exactly as a driver refusal would, so the proof
        # is of the production path and not of a stubbed store.
        with write_transaction(engine) as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER synthetic_retention_refusal BEFORE DELETE ON journeys "
                f"WHEN OLD.journey_id = '{JOURNEY_STALE}' "
                "BEGIN SELECT RAISE(ABORT, 'synthetic retention refusal'); END"
            )

        report = _purge(roots, dry_run=False)

        assert report.journeys_failed == 1
        assert report.journeys_purged == 1
        # The refused journey keeps its row, its lesson and its run: nothing of it was written, so
        # its rolled-back transaction left no partial deletion and no receipt behind.
        assert _journey_count(engine, JOURNEY_STALE) == 1
        assert _count(engine, LESSONS, journey_id=JOURNEY_STALE) == 1
        assert _count(engine, DELETION_RECEIPTS, journey_id=JOURNEY_STALE) == 0
        # The other expired journey purged in full, so one failure did not stop the run.
        assert _journey_count(engine, JOURNEY_ALSO_STALE) == 0
        assert _count(engine, LESSONS, journey_id=JOURNEY_ALSO_STALE) == 0
        assert _count(engine, DELETION_RECEIPTS, journey_id=JOURNEY_ALSO_STALE) == 1
        # The warning names a typed code and nothing else: no identifier, owner, title or driver
        # message may reach a log line.
        messages = [
            record.getMessage() for record in caplog.records if record.name == RETENTION_LOGGER_NAME
        ]
        assert messages == [retention.JOURNEY_PURGE_FAILED_MESSAGE]
        assert JOURNEY_STALE not in caplog.text
        assert PRIVATE_TITLE not in caplog.text
    finally:
        engine.dispose()


def test_a_journey_whose_stored_identity_is_refused_is_counted_not_fatal(
    roots: Roots, caplog: pytest.LogCaptureFixture
) -> None:
    """A stored row the runtime refuses before storage is a counted failure, not a dead run."""
    caplog.set_level(logging.WARNING, logger=RETENTION_LOGGER_NAME)
    engine = create_sqlite_engine(roots.database)
    try:
        _seed_owner(engine)
        # A row written by an older build, a migration or by hand can carry an identifier the
        # `Scope` contract refuses. Finding one must not abort the purge, because that would leave
        # every other expired journey alive over a single unusable row.
        _insert_journey(engine, "journey:not-a-uuid7", updated_at=_instant(JOURNEY_DAYS + 7))
        _insert_journey(engine, JOURNEY_ALSO_STALE, updated_at=_instant(JOURNEY_DAYS + 8))

        report = _purge(roots, dry_run=False)

        assert report.journeys_failed == 1
        assert report.journeys_purged == 1
        assert _journey_count(engine, "journey:not-a-uuid7") == 1
        assert _journey_count(engine, JOURNEY_ALSO_STALE) == 0
        # The refusal's own message quotes the identifier, so it must not reach the log line.
        assert "journey:not-a-uuid7" not in caplog.text
        assert [
            record.getMessage() for record in caplog.records if record.name == RETENTION_LOGGER_NAME
        ] == [retention.JOURNEY_PURGE_FAILED_MESSAGE]
    finally:
        engine.dispose()


def test_telemetry_files_older_than_the_window_are_removed_and_newer_are_kept(
    roots: Roots,
) -> None:
    """Only event files past the telemetry window are removed; a foreign name is left alone."""
    engine = create_sqlite_engine(roots.database)
    directory = roots.storage / "telemetry"
    try:
        expired = _write_event_file(
            directory, f"events-{_instant(EXPIRED_EVENT_DAY_OFFSET).date().isoformat()}.jsonl"
        )
        kept = _write_event_file(
            directory, f"events-{_instant(FRESH_EVENT_DAY_OFFSET).date().isoformat()}.jsonl"
        )
        # A file whose name this module did not write is never guessed at or deleted.
        foreign = directory / "operator-notes.txt"
        foreign.write_text("kept by hand\n", encoding="utf-8")

        report = _purge(roots, dry_run=False)

        assert report.telemetry_files == 1
        assert not expired.exists()
        assert kept.exists()
        assert foreign.exists()
        assert report.journeys_purged == 0
    finally:
        engine.dispose()


def test_a_missing_telemetry_directory_is_an_empty_result(roots: Roots) -> None:
    """A storage root with no telemetry directory is a zero, not a failure."""
    engine = create_sqlite_engine(roots.database)
    try:
        assert not (roots.storage / "telemetry").exists()

        report = _purge(roots, dry_run=False)

        assert report.telemetry_files == 0
        assert report.backup_files == 0
        assert report.journeys_purged == 0
        # The purge never creates the directory it was looking for.
        assert not (roots.storage / "telemetry").exists()
    finally:
        engine.dispose()


def test_backup_files_older_than_the_window_are_removed_and_a_foreign_file_is_never_deleted(
    roots: Roots,
) -> None:
    """Only `roleward-<instant>.sqlite3` files past the backup window are removed."""
    engine = create_sqlite_engine(roots.database)
    try:
        expired = _write_backup_file(roots.backups, backup_file_name(NOW - EXPIRED_BACKUP_OFFSET))
        kept = _write_backup_file(roots.backups, backup_file_name(NOW - FRESH_BACKUP_OFFSET))
        boundary = _write_backup_file(roots.backups, backup_file_name(NOW - timedelta(days=14)))
        # Names the convention does not produce: a rename, a foreign suffix and a stray note.
        renamed = _write_backup_file(roots.backups, "roleward-latest.sqlite3")
        foreign_suffix = _write_backup_file(roots.backups, "notes.txt")
        other_prefix = _write_backup_file(roots.backups, f"elsewhere{backup_file_name(NOW)}")

        report = _purge(roots, dry_run=False)

        assert report.backup_files == 1
        assert not expired.exists()
        assert kept.exists()
        assert boundary.exists()
        assert renamed.exists()
        assert foreign_suffix.exists()
        assert other_prefix.exists()
    finally:
        engine.dispose()


def test_a_dry_run_reports_the_same_selection_and_writes_nothing(roots: Roots) -> None:
    """A dry run selects what the real run removes and leaves every row and file in place."""
    engine = create_sqlite_engine(roots.database)
    directory = roots.storage / "telemetry"
    try:
        _seed_owner(engine)
        _insert_journey(engine, JOURNEY_STALE, updated_at=_instant(JOURNEY_DAYS + 2))
        _insert_lesson(engine, JOURNEY_STALE, "activity:i5-retention-dry-run")
        event = _write_event_file(
            directory, f"events-{_instant(EXPIRED_EVENT_DAY_OFFSET).date().isoformat()}.jsonl"
        )
        backup = _write_backup_file(roots.backups, backup_file_name(NOW - EXPIRED_BACKUP_OFFSET))
        records_before = _count(engine, RECORDS, journey_id=JOURNEY_STALE)

        report = _purge(roots, dry_run=True)

        assert report.dry_run is True
        assert (report.journeys_purged, report.telemetry_files, report.backup_files) == (1, 1, 1)
        assert "retention-dry-run" in report.summary_line()
        # Nothing was written: the journey, its lesson, its receipts and both files remain.
        assert _journey_count(engine, JOURNEY_STALE) == 1
        assert _count(engine, LESSONS, journey_id=JOURNEY_STALE) == 1
        assert _count(engine, RECORDS, journey_id=JOURNEY_STALE) == records_before
        assert _count(engine, DELETION_RECEIPTS, owner_id=OWNER) == 0
        assert event.exists()
        assert backup.exists()

        # The real run at the same instant then removes exactly what the dry run named.
        real = _purge(roots, dry_run=False)
        assert (real.journeys_purged, real.telemetry_files, real.backup_files) == (1, 1, 1)
        assert _journey_count(engine, JOURNEY_STALE) == 0
        assert not event.exists()
        assert not backup.exists()
    finally:
        engine.dispose()


def test_a_second_run_is_idempotent(roots: Roots) -> None:
    """A second purge at the same instant purges nothing and reports zeros."""
    engine = create_sqlite_engine(roots.database)
    directory = roots.storage / "telemetry"
    try:
        _seed_owner(engine)
        _insert_journey(engine, JOURNEY_STALE, updated_at=_instant(JOURNEY_DAYS + 3))
        _write_event_file(
            directory, f"events-{_instant(EXPIRED_EVENT_DAY_OFFSET).date().isoformat()}.jsonl"
        )
        _write_backup_file(roots.backups, backup_file_name(NOW - EXPIRED_BACKUP_OFFSET))

        first = _purge(roots, dry_run=False)
        second = _purge(roots, dry_run=False)

        assert (first.journeys_purged, first.telemetry_files, first.backup_files) == (1, 1, 1)
        assert (second.journeys_purged, second.telemetry_files, second.backup_files) == (0, 0, 0)
        assert second.journeys_failed == 0
        assert _journey_count(engine, JOURNEY_STALE) == 0
    finally:
        engine.dispose()


def test_the_report_carries_no_private_payload_or_journey_identifier(roots: Roots) -> None:
    """The report's members and its summary line carry counts, windows and the instant only."""
    engine = create_sqlite_engine(roots.database)
    directory = roots.storage / "telemetry"
    try:
        _seed_owner(engine)
        _insert_journey(engine, JOURNEY_STALE, updated_at=_instant(JOURNEY_DAYS + 1))
        expired_event = _write_event_file(
            directory, f"events-{_instant(EXPIRED_EVENT_DAY_OFFSET).date().isoformat()}.jsonl"
        )
        _write_backup_file(roots.backups, backup_file_name(NOW - EXPIRED_BACKUP_OFFSET))

        report = _purge(roots, dry_run=False)
        line = report.summary_line()
        rendered = repr(report) + line

        # Every member is a number, a boolean or the instant: there is no member a known fact could
        # be stored in, and this asserts that shape rather than trusting the comment above it.
        for member in (
            "journeys_purged",
            "journeys_failed",
            "telemetry_files",
            "backup_files",
            "journey_days",
            "telemetry_days",
            "backup_days",
        ):
            assert isinstance(getattr(report, member), int)
        assert report.dry_run is False
        assert report.now == NOW
        # No identifier, owner, title, stored text or path outside the configured roots appears.
        for secret in (
            JOURNEY_STALE,
            OWNER,
            PRIVATE_TITLE,
            LESSON_BODY,
            str(roots.database),
            str(roots.storage),
            str(roots.backups),
            expired_event.name,
        ):
            assert secret not in rendered
        # The line states exactly the counts, the windows and the instant, and nothing else.
        assert line.startswith("retention-purge ")
        assert f"now={NOW.isoformat()}" in line
        assert f"journey_days={JOURNEY_DAYS}" in line
        assert f"telemetry_days={TELEMETRY_DAYS}" in line
        assert f"backup_days={BACKUP_DAYS}" in line
        assert line.count("=") == 8
    finally:
        engine.dispose()


def test_the_command_reads_the_windows_from_settings_and_prints_one_line(
    roots: Roots,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`purge-retention` takes the configured windows, prints one line and exits `EXIT_OK`."""
    engine = create_sqlite_engine(roots.database)
    try:
        _seed_owner(engine)
    finally:
        engine.dispose()
    # The command reads the documented environment; this test supplies it literally rather than
    # depending on a developer's `.env` file.
    monkeypatch.setenv("ROLEWARD_RETENTION_JOURNEY_DAYS", "45")
    monkeypatch.setenv("ROLEWARD_RETENTION_TELEMETRY_DAYS", "20")
    monkeypatch.setenv("ROLEWARD_RETENTION_BACKUP_DAYS", "10")
    monkeypatch.setenv("ROLEWARD_STORAGE_PATH", str(roots.storage))

    exit_code = cli.main(["purge-retention", "--db", str(roots.database), "--now", NOW.isoformat()])

    printed = capsys.readouterr().out.strip().splitlines()
    assert exit_code == cli.EXIT_OK
    assert len(printed) == 1
    assert "journey_days=45" in printed[0]
    assert "telemetry_days=20" in printed[0]
    assert "backup_days=10" in printed[0]
    # `--backup-dir` defaulted to `<storage>/backups`, the convention this card fixes.
    assert "backup_files=0" in printed[0]


def test_the_command_answers_internally_on_an_unreadable_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unreadable database is `EXIT_INTERNAL_ERROR` with a message naming no stored value."""
    unreadable = tmp_path / "not-a-database.sqlite3"
    unreadable.write_text("this file is not a SQLite database", encoding="utf-8")

    exit_code = cli.main(["purge-retention", "--db", str(unreadable), "--now", NOW.isoformat()])

    printed = capsys.readouterr().out.strip()
    assert exit_code == cli.EXIT_INTERNAL_ERROR
    assert "not-a-database.sqlite3" in printed
    # A refused run prints no counts at all, so no stored value can ride out on a summary line.
    assert "journeys_purged=" not in printed
    assert "backup_files=" not in printed
