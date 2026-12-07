"""One explicit, dry-runnable retention purge over journeys, telemetry files and backups (B5.01).

D-09 and ADR-007 promise that journey content is removed 90 days after its last activity, telemetry
event files after 30 days and database backups after 14 days, and X5.07 published those three
values as `Settings.retention_*_days`. Nothing applied them. This module is that mechanism and
nothing more:

* **No scheduler.** There is no thread, timer, cron entry, background task or startup action here,
  and adding one is a different decision. One command runs the purge exactly once, so a deployment
  that has not invoked it has purged nothing and the learner-facing page's wording stays true.
* **An injected clock and injected roots.** Every collaborator is a parameter: the database file,
  the storage root, the backup directory, the three windows and the instant the purge is measured
  at. The module reads no environment, opens no settings model and consults no wall clock, so a test
  can purge a temporary tree at a fixed instant and prove the selection is exactly the one the
  configured values ask for.
* **One deletion path.** A journey past its window is removed by the existing journey-deletion
  runtime (`roleward.engine.runtime.deletion.delete_journey`) over the one transactional SQLite
  adapter, which already removes every journey-scoped family in foreign-key order and writes the
  hashed receipt. This module does not enumerate tables, does not run its own cascade and does not
  write a second kind of evidence.
* **A content-free report.** `RetentionReport` carries counts, the three window values, the instant
  and the mode. It carries no journey identifier, no owner, no title, no stored text, no path
  outside the two configured roots and no exception message.
* **Dry run means dry.** `dry_run=True` computes the identical selection and the identical report
  and deletes nothing: it opens the database read-only, never calls the deletion runtime, never
  takes the write lock and writes no receipt.

The three targets and their boundary
------------------------------------
Every target is measured as *strictly older than* its window at `now`, so a value exactly at the
boundary survives. That is the same inclusive side `LocalJsonlSink.purge_expired` already documents,
and it is what makes "90 days after the last activity" and "on day 91" agree.

* **Journeys.** The last-activity fact is `journeys.updated_at`, which every committed operation
  bumps. A journey whose stored instant is older than `journey_days` at `now` is selected with its
  owner and stored version, then deleted in its own short transaction. One failing journey rolls
  back only its own transaction and is counted in `journeys_failed`; the others still purge, because
  a single unreadable journey must not keep every other expired journey alive.
* **Telemetry files.** The purge is delegated to `LocalJsonlSink.purge_expired` with the configured
  window, so the `telemetry/events-YYYY-MM-DD.jsonl` convention stays in the one module that writes
  it. A missing directory is an empty result.
* **Backups.** B5.03 reuses the convention fixed here: `backups/` under the storage root, holding
  `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3` files, one per backup taken with its UTC instant in the
  name. Only a name this module can read as that form is ever considered; every other file in the
  directory is left alone, and so is anything outside the directory.

The journey window is a bound on the journey row, not on every owner-scoped row: a skill profile, an
account, a session, a deletion receipt and an owner-scoped source stay, exactly as the journey
deletion inventory already excludes them.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final

from sqlalchemy import Engine, select
from sqlalchemy.exc import SQLAlchemyError

from roleward.adapters.persistence.deletion import SqliteJourneyDeletionStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import JOURNEYS
from roleward.adapters.persistence.sqlite.store import read_transaction
from roleward.api.settings import Settings
from roleward.api.telemetry import (
    EVENT_FILE_PATTERN,
    EVENT_FILE_PREFIX,
    EVENT_FILE_SUFFIX,
    TELEMETRY_DIRECTORY_NAME,
    LocalJsonlSink,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.deletion import delete_journey
from roleward.engine.runtime.errors import RolewardError

#: Logger this module writes its one structured warning to. The command prints the summary line;
#: the service logs only what a summary cannot say without carrying content.
RETENTION_LOGGER_NAME: Final[str] = "roleward.dev.retention"

#: Fixed text of one failed journey purge. The journey identifier, its owner and the exception text
#: stay out of the record; `code` names the failure instead.
JOURNEY_PURGE_FAILED_MESSAGE: Final[str] = "retention_journey_purge_failed"

#: Directory, relative to the storage root, that holds database backups (fixed here for B5.03).
BACKUP_DIRECTORY_NAME: Final[str] = "backups"

#: The one backup file name this card fixes and B5.03 writes:
#: `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3`, with the backup's UTC instant between the prefix and the
#: suffix. Seconds resolution keeps the name sortable and unambiguous without a local-time offset.
BACKUP_FILE_PREFIX: Final[str] = "roleward-"
BACKUP_FILE_SUFFIX: Final[str] = ".sqlite3"
BACKUP_TIMESTAMP_FORMAT: Final[str] = "%Y-%m-%dT%H%M%SZ"

#: Pattern a backup name must match before it is considered at all. A file whose name does not match
#: is never deleted, so an operator's note or a differently named copy survives every purge.
BACKUP_FILE_PATTERN: Final[re.Pattern[str]] = re.compile(
    rf"^{re.escape(BACKUP_FILE_PREFIX)}(\d{{4}}-\d{{2}}-\d{{2}}T\d{{6}}Z)"
    rf"{re.escape(BACKUP_FILE_SUFFIX)}$"
)

#: Smallest window the service accepts, matching `MIN_RETENTION_DAYS`: one day, so a mistyped zero
#: window cannot turn one run into "delete everything written today".
MIN_RETENTION_DAYS: Final[int] = 1

_LOGGER: Final[logging.Logger] = logging.getLogger(RETENTION_LOGGER_NAME)


@dataclass(frozen=True, slots=True)
class RetentionReport:
    """What one purge selected and did, as counts a log line may carry unchanged.

    The report is deliberately not a payload: every member is a whole number, one of the three
    configured windows, the instant the run was measured at or the mode flag. There is no member for
    a journey identifier, an owner, a title, a stored excerpt, a file path or an exception message,
    so no rendering of this value can leak one.

    Attributes:
        now: Timezone-aware instant the run was measured at, normalised to UTC.
        journey_days: Journey window the run applied, in whole days.
        telemetry_days: Telemetry window the run applied, in whole days.
        backup_days: Backup window the run applied, in whole days.
        dry_run: True when the run selected and reported without deleting anything.
        journeys_purged: Journeys the run selected for deletion (removed, or reported by a dry run).
        journeys_failed: Journeys whose own deletion transaction rolled back.
        telemetry_files: Event files the run removed, or would remove in a dry run.
        backup_files: Backup files the run removed, or would remove in a dry run.
    """

    now: datetime
    journey_days: int
    telemetry_days: int
    backup_days: int
    dry_run: bool
    journeys_purged: int
    journeys_failed: int
    telemetry_files: int
    backup_files: int

    def summary_line(self) -> str:
        """Render the report as the one line the command prints.

        Returns:
            A single line of `key=value` pairs in a fixed order: the mode, the instant, then each
            target's window and counts. Two runs of the same selection produce the same text.
        """
        mode = "dry-run" if self.dry_run else "purge"
        return (
            f"retention-{mode} now={self.now.astimezone(UTC).isoformat()} "
            f"journey_days={self.journey_days} journeys_purged={self.journeys_purged} "
            f"journeys_failed={self.journeys_failed} telemetry_days={self.telemetry_days} "
            f"telemetry_files={self.telemetry_files} backup_days={self.backup_days} "
            f"backup_files={self.backup_files}"
        )


@dataclass(frozen=True, slots=True)
class _StaleJourney:
    """One journey the purge selected, carrying only what its deletion call needs.

    Attributes:
        owner_id: Owner the journey belongs to, taken from the stored row so the deletion is scoped
            to the same owner the journey was stored under.
        journey_id: Journey to delete.
        version: Stored optimistic version the deletion compares under its write lock.
    """

    owner_id: str
    journey_id: str
    version: int


def purge_retention(
    *,
    database: Path,
    storage: Path,
    backup_directory: Path,
    now: datetime,
    journey_days: int,
    telemetry_days: int,
    backup_days: int,
    dry_run: bool = False,
) -> RetentionReport:
    """Purge every record past its retention window, or report what that would remove.

    Args:
        database: SQLite file holding the migrated schema. It is opened read-only for the selection
            and, unless `dry_run`, written through the one journey-deletion adapter.
        storage: Storage root private artefacts live under. Its `telemetry` subdirectory holds the
            event files; it is never created by this function.
        backup_directory: Directory holding the backup files, normally `storage/backups`. A missing
            directory is an empty result.
        now: Instant the windows are measured at. It must carry a timezone; it is normalised to UTC
            so a caller's local instant and the stored UTC text compare correctly.
        journey_days: Journey window in whole days; a journey older than this at `now` is purged.
        telemetry_days: Telemetry window in whole days, passed to the sink's own purge.
        backup_days: Backup window in whole days; a backup older than this at `now` is removed.
        dry_run: When true, select and report without deleting, without a write transaction and
            without a receipt.

    Returns:
        The content-free report of what the run selected and did.

    Raises:
        FileNotFoundError: If the database file does not exist. Opening it would otherwise make
            SQLite create an empty file, which is a write a purge of nothing must not cause.
        ValueError: If `now` carries no timezone or a window is below one day. Both are caller
            errors: a naive instant would compare as local time on one machine and UTC on another,
            and a zero window would delete what was written a moment ago.

    Notes:
        A journey whose own deletion fails is counted in `journeys_failed` and logged once with its
        typed error code; it does not stop the other journeys, and nothing of it was written. A
        journey whose stored instant cannot be read is not older than anything, so it is kept rather
        than guessed at. A dry run reports the selection itself, so it names a journey the real run
        might then be refused for; that is deliberate, because the selection is what a dry run is
        asked to describe.
    """
    instant = _aware_instant(now)
    for window in (journey_days, telemetry_days, backup_days):
        if window < MIN_RETENTION_DAYS:
            raise ValueError(
                f"a retention window is at least {MIN_RETENTION_DAYS} day; refusing {window}"
            )
    engine = create_sqlite_engine(database)
    try:
        stale = _stale_journeys(engine, instant, journey_days)
        if dry_run:
            purged, failed = len(stale), 0
        else:
            purged, failed = _purge_journeys(engine, stale, instant)
    finally:
        engine.dispose()
    telemetry_files = _purge_telemetry_files(
        storage / TELEMETRY_DIRECTORY_NAME, instant, telemetry_days, dry_run=dry_run
    )
    backup_files = _purge_backup_files(backup_directory, instant, backup_days, dry_run=dry_run)
    return RetentionReport(
        now=instant,
        journey_days=journey_days,
        telemetry_days=telemetry_days,
        backup_days=backup_days,
        dry_run=dry_run,
        journeys_purged=purged,
        journeys_failed=failed,
        telemetry_files=telemetry_files,
        backup_files=backup_files,
    )


def backup_file_name(instant: datetime) -> str:
    """Return the one name a backup of `instant` carries.

    Args:
        instant: Timezone-aware instant the backup was taken at.

    Returns:
        `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3`, the form `purge_retention` recognises and B5.03
        writes. The seconds are the instant in UTC, so the name sorts in the order backups were
        taken whatever the writing machine's local zone was.

    Raises:
        ValueError: If `instant` carries no timezone.
    """
    stamp = _aware_instant(instant).strftime(BACKUP_TIMESTAMP_FORMAT)
    return f"{BACKUP_FILE_PREFIX}{stamp}{BACKUP_FILE_SUFFIX}"


def _aware_instant(value: datetime) -> datetime:
    """Normalise one instant to UTC and refuse a naive one.

    Args:
        value: Instant a caller supplied.

    Returns:
        The same instant with a UTC `tzinfo`.

    Raises:
        ValueError: If the value carries no timezone.
    """
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("a retention purge needs a timezone-aware instant")
    return value.astimezone(UTC)


def _stale_journeys(engine: Engine, now: datetime, journey_days: int) -> tuple[_StaleJourney, ...]:
    """Select the journeys whose last activity is older than the journey window.

    Args:
        engine: Engine over the database being purged.
        now: Instant the window is measured at, already normalised to UTC.
        journey_days: Journey window in whole days.

    Returns:
        The selected journeys with their owner and stored version, in stored `updated_at` order. A
        journey whose last activity is exactly the cutoff instant is inside the window and is not
        returned, and a row whose timestamp text cannot be read is kept rather than guessed at.

    Notes:
        The whole journey row set is read once, before any deletion, on a deferred read transaction:
        no write lock is taken, and a journey deleted during the run cannot disturb the iteration.
    """
    cutoff = now - timedelta(days=journey_days)
    selectable = select(
        JOURNEYS.c.owner_id, JOURNEYS.c.journey_id, JOURNEYS.c.version, JOURNEYS.c.updated_at
    ).order_by(JOURNEYS.c.updated_at, JOURNEYS.c.journey_id)
    selected: list[_StaleJourney] = []
    with read_transaction(engine) as connection:
        for owner_id, journey_id, version, updated_at in connection.execute(selectable).all():
            last_activity = _stored_instant(str(updated_at))
            if last_activity is None or last_activity >= cutoff:
                continue
            selected.append(
                _StaleJourney(
                    owner_id=str(owner_id), journey_id=str(journey_id), version=int(version)
                )
            )
    return tuple(selected)


def _stored_instant(text: str) -> datetime | None:
    """Read one stored `updated_at` value as a timezone-aware instant.

    Args:
        text: ISO-8601 text a timestamp column holds.

    Returns:
        The instant with a timezone, or `None` when the text is not an ISO-8601 instant or carries
        no offset. The caller keeps such a row rather than treating an unreadable date as ancient.
    """
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(UTC)


def _purge_journeys(
    engine: Engine, journeys: tuple[_StaleJourney, ...], now: datetime
) -> tuple[int, int]:
    """Delete every selected journey, each in its own transaction, and count the outcomes.

    Args:
        engine: Engine the deletion adapter opens one write transaction on per journey.
        journeys: Journeys the selection returned.
        now: Commit instant every receipt records, already normalised to UTC.

    Returns:
        The number of journeys purged and the number whose own transaction rolled back.

    Notes:
        One journey failing is local: the adapter's transaction has already rolled back, so nothing
        of that journey was written and the remaining journeys are still purged. The warning carries
        the typed error code and nothing else, because a journey identifier or a driver message can
        name a person or quote stored content.
    """
    store = SqliteJourneyDeletionStore(engine)
    purged = failed = 0
    for journey in journeys:
        try:
            delete_journey(
                Scope(owner_id=journey.owner_id, journey_id=journey.journey_id),
                journey.version,
                store=store,
                deleted_at=now,
            )
        except (RolewardError, SQLAlchemyError, ValueError) as error:
            # `ValueError` is here for a stored row the runtime refuses before storage is reached: a
            # `Scope` field that does not match its contract, or a version the adapter rejects. Such
            # a journey cannot be purged, but it is one journey, so it is counted and skipped rather
            # than stopping every other expired journey.
            failed += 1
            _LOGGER.warning(JOURNEY_PURGE_FAILED_MESSAGE, extra={"code": _failure_code(error)})
            continue
        purged += 1
    return purged, failed


def _failure_code(error: RolewardError | SQLAlchemyError | ValueError) -> str:
    """Name one failed journey deletion without quoting any stored value.

    Args:
        error: The failure that escaped one journey's deletion transaction.

    Returns:
        The typed `ErrorCode` value for a domain failure, or the exception class name for anything
        else. A class name carries no message, so a driver statement, a stored identifier quoted by
        a validation error or any stored text stays out of the log line.
    """
    if isinstance(error, RolewardError):
        return error.code.value
    return type(error).__name__


def _purge_telemetry_files(directory: Path, now: datetime, days: int, *, dry_run: bool) -> int:
    """Remove the telemetry event files older than the telemetry window.

    Args:
        directory: `<storage>/telemetry`; a missing directory is an empty result.
        now: Instant the window is measured at.
        days: Telemetry window in whole days.
        dry_run: When true, count the selection instead of deleting it.

    Returns:
        The number of event files removed, or the number a dry run selected.
    """
    if dry_run:
        return len(_expired_telemetry_files(directory, now, days))
    return len(LocalJsonlSink(directory).purge_expired(now, retention_days=days))


def _expired_telemetry_files(directory: Path, now: datetime, days: int) -> tuple[Path, ...]:
    """Select the event files a purge at `now` would remove, without removing them.

    Args:
        directory: Directory holding the event files.
        now: Instant the window is measured at, already normalised to UTC.
        days: Telemetry window in whole days.

    Returns:
        The event files whose UTC day is older than the cutoff, in name order. A missing directory
        yields an empty tuple.

    Notes:
        The selection reads this repository's exported `EVENT_FILE_PATTERN` and applies the same
        `day < cutoff` boundary `LocalJsonlSink.purge_expired` applies, so a dry run reports exactly
        what the real run deletes. It has to exist because the sink's purge deletes as it goes: a
        dry run must not delete, and making the sink take a second flag would widen the one module
        change B5.01 is allowed to make.
    """
    cutoff = now.astimezone(UTC).date() - timedelta(days=days)
    selected: list[Path] = []
    for path in sorted(directory.glob(f"{EVENT_FILE_PREFIX}*{EVENT_FILE_SUFFIX}")):
        match = EVENT_FILE_PATTERN.fullmatch(path.name)
        if match is None:
            continue
        try:
            day = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if day < cutoff:
            selected.append(path)
    return tuple(selected)


def _purge_backup_files(directory: Path, now: datetime, days: int, *, dry_run: bool) -> int:
    """Remove the backup files older than the backup window.

    Args:
        directory: Backup directory, normally `<storage>/backups`.
        now: Instant the window is measured at.
        days: Backup window in whole days.
        dry_run: When true, count the selection instead of deleting it.

    Returns:
        The number of backup files removed, or the number a dry run selected.
    """
    selected = _expired_backup_files(directory, now, days)
    if dry_run:
        return len(selected)
    removed = 0
    for path in selected:
        try:
            path.unlink()
        except FileNotFoundError:
            # Another run removed it between the listing and the unlink; the window is still met.
            continue
        removed += 1
    return removed


def _expired_backup_files(directory: Path, now: datetime, days: int) -> tuple[Path, ...]:
    """Select the backup files older than the backup window, matched by their own name.

    Args:
        directory: Backup directory; a missing directory yields an empty tuple.
        now: Instant the window is measured at, already normalised to UTC.
        days: Backup window in whole days.

    Returns:
        The `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3` files whose embedded instant is strictly older
        than the cutoff, in name order. A file whose name does not match is never selected, so an
        operator's own file in the same directory is left alone by every purge.
    """
    cutoff = now.astimezone(UTC) - timedelta(days=days)
    selected: list[Path] = []
    for path in sorted(directory.glob(f"{BACKUP_FILE_PREFIX}*{BACKUP_FILE_SUFFIX}")):
        # Files are matched by name only: the caller names a directory, never a file, so no path
        # outside `directory` can be reached through this listing.
        if not path.is_file():
            continue
        match = BACKUP_FILE_PATTERN.fullmatch(path.name)
        if match is None:
            continue
        try:
            taken_at = datetime.strptime(match.group(1), BACKUP_TIMESTAMP_FORMAT).replace(
                tzinfo=UTC
            )
        except ValueError:
            continue
        if taken_at < cutoff:
            selected.append(path)
    return tuple(selected)


def settings_windows(settings: Settings) -> tuple[int, int, int]:
    """Read the three configured retention windows from one settings model.

    Args:
        settings: The process's validated settings.

    Returns:
        The journey, telemetry and backup windows in whole days. This is the only place a caller
        learns which field holds which window, so the command cannot pass them in the wrong order.
    """
    return (
        settings.retention_journey_days,
        settings.retention_telemetry_days,
        settings.retention_backup_days,
    )
