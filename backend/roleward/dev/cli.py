"""Developer command line for Roleward build artefacts.

Usage:
    uv run python -m roleward.dev export-schemas [--check]
    uv run python -m roleward.dev export-openapi [--check]
    uv run python -m roleward.dev check-migrations
    uv run python -m roleward.dev check-fixtures [--evaluations-root PATH]
    uv run python -m roleward.dev hash-pack --scenario ID [--evaluations-root PATH]
    uv run python -m roleward.dev reindex-passages [--db PATH] [--owner ID] [--journey ID]
    uv run python -m roleward.dev verify-passages [--db PATH] [--owner ID] [--journey ID]
    uv run python -m roleward.dev verify [--db PATH]
    uv run python -m roleward.dev live-smoke [--budget-usd AMOUNT] [--db PATH] [--report PATH]

`export-schemas` regenerates `roleward/engine/contracts/schema/v1/` and
`roleward/engine/contracts/schema/v2/` from the authoritative manifest; `--check` writes nothing and
exits non-zero when a committed file is missing, stale or unexpected in either directory. v1 is
frozen and v2 is additive, so a clean check proves the committed documents still match the contracts
that declare them without rewriting a v1 file.

`export-openapi` regenerates the committed `backend/openapi.json` from the application the dev
environment serves; `--check` writes nothing and exits non-zero when the committed document is
missing or stale. The rendering is byte-deterministic — sorted keys, two-space indent, UTF-8 and
exactly one trailing newline — and the document is built from fixed settings rather than this
shell's environment, so two runs on two machines produce the same bytes. The committed file is what
`npm run gen:api` reads, so a stale document is a client that no longer matches the server.

`check-migrations` verifies `backend/migrations/manifest.json`: it records the SHA-256 of every
Alembic revision file, and the command exits non-zero when a revision changed or disappeared or when
a revision file is not recorded. Alembic tracks revision identifiers, not file contents, so this
manifest is what makes an edit to an already-released revision visible. The manifest is updated by
hand with the revision that changes it, so approving a changed hash stays a reviewed decision rather
than a command anyone can run.

`check-fixtures` verifies every frozen evaluation scenario with the read-only loader in
`roleward.dev.fixtures`: manifest shape first, then path safety, the file set and the hashes. It
writes nothing — a changed fixture hash stays a reviewed decision — and `--evaluations-root` points
it at a copy so a reviewer can inspect a candidate change.

`hash-pack` reprints one scenario's deterministic source-pack hash and checks the stored copies of
it. The hash is `roleward.dev.packs.pack_hash`: C2's canonical JSON bytes over the validated
`LessonSourcePack` payload, so the value does not depend on the process, the platform, the order the
content was read in, or any timestamp or path. The command also compares the stored `pack.json` and
the `sha256`/`bytes` the scenario manifest records for it with the canonical serialisation, prints
one machine-readable JSON summary line and exits non-zero on drift. It writes nothing: after an
approved fixture change a reviewer recomputes the value here and records it in `manifest.json` by
hand, exactly as `check-migrations` keeps a changed revision a reviewed decision.

`verify` proves one SQLite database still behaves as C4's commit path requires, in this order:
the migration head, a stale-version commit, and a double replay of one committed request. It prints
one machine-readable JSON summary line and exits non-zero when any probe fails, so a stale or
tampered database fails the command instead of passing quietly. A database with no recorded revision
is migrated to head first and the summary says so; a database that records a revision other than the
code's head is reported as a problem and left untouched. The probes write into the `owner-verify`
namespace only, keyed by fixed idempotency keys, so a second run against the same file replays its
first receipt and adds no record version, event, receipt or operation run.

`reindex-passages` rebuilds the derived passage index from the authoritative source records of one
database (`roleward.dev.passages`). A passage identifier is allocated once and reused, so a second
run writes nothing, and a chunk whose source text changed is rewritten in place. `verify-passages`
recomputes the plan, reports every missing, extra and stale-text chunk with the two index digests,
and writes nothing. Both print one machine-readable JSON summary line and exit non-zero on drift;
both are developer tooling, and the adapter they drive is not reachable from a learner route.

`live-smoke` is the one exception to "no provider": it performs the bounded live run LIVE.02 gates
behind the shared spend ledger, refuses to start in fixture mode, and logs one structured JSON
record as its report. It reads `ROLEWARD_LLM_*` and `ROLEWARD_LIVE_BUDGET_USD` from the server
environment, never echoes the credential and writes no prompt text; a `--report` path turns the same
record into a file. Offline commands never consult the ledger.

This is developer tooling only: it is not a learner interface. Only `verify`, the two passage
commands and `live-smoke` open a database; the export and hash commands read files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import sys
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final, cast

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import Engine, func, insert, select
from sqlalchemy.exc import SQLAlchemyError

from roleward.adapters.persistence.sqlite.commit import (
    ChangeSet,
    CommitReceipt,
    EventChange,
    OperationRun,
    RecordChange,
    SqliteCommitter,
)
from roleward.adapters.persistence.sqlite.engine import (
    DATABASE_PATH_ENV,
    create_sqlite_engine,
    database_path_from_env,
)
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.app import create_app
from roleward.api.settings import (
    DEFAULT_DB_PATH,
    DEFAULT_LLM_MAX_RETRIES,
    DEFAULT_LLM_TIMEOUT_SECONDS,
    DEFAULT_STORAGE_PATH,
    DEV_ENVIRONMENT,
    LlmMode,
    Settings,
    SettingsError,
    load_settings,
)
from roleward.dev import packs
from roleward.dev.fixtures import check_fixtures
from roleward.dev.live import (
    LiveSmokeConfig,
    SmokeOutcome,
    run_live_smoke,
    write_report,
)
from roleward.dev.passages import reindex_passages, verify_passages
from roleward.engine.contracts import schema_manifest
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, InvalidDocumentFailure, NotFoundFailure
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.projection import JourneyMilestone

#: Exit code a `--check`-style command returns when a committed artefact is stale.
EXIT_STALE = 1

#: Exit code `live-smoke` returns when the live run failed or was refused rather than completing.
EXIT_LIVE_UNSUCCESSFUL = 1

#: Logger the developer CLI writes its structured report records to.
DEV_LOGGER = "roleward.dev"

#: Directory holding the Alembic environment and revisions, resolved from this module's location
#: (`roleward/dev/cli.py` -> `backend/`). Anchoring to the file keeps the command working from any
#: working directory.
MIGRATIONS_DIRECTORY: Final[Path] = Path(__file__).resolve().parents[2] / "migrations"

#: Name of the revision checksum manifest inside :data:`MIGRATIONS_DIRECTORY`.
MANIFEST_FILENAME: Final[str] = "manifest.json"

#: Subdirectory of :data:`MIGRATIONS_DIRECTORY` that holds the revision files.
REVISIONS_DIRECTORY: Final[str] = "versions"

#: Digest algorithm the manifest must declare. Only SHA-256 is accepted.
MANIFEST_ALGORITHM: Final[str] = "sha256"

#: Alembic configuration for this checkout, resolved from this file so no working directory is
#: assumed (`roleward/dev/cli.py` -> `backend/alembic.ini`), as the test fixture also resolves it.
ALEMBIC_CONFIG_PATH: Final[Path] = Path(__file__).resolve().parents[2] / "alembic.ini"

#: Name of the committed OpenAPI document inside `backend/`.
OPENAPI_FILENAME: Final[str] = "openapi.json"

#: Committed OpenAPI document, resolved from this file so the command works from any working
#: directory and `npm run gen:api` reads exactly the file an export writes.
OPENAPI_PATH: Final[Path] = Path(__file__).resolve().parents[2] / OPENAPI_FILENAME

#: Owner the `verify` probes write as; a dedicated namespace keeps them out of any real principal.
VERIFY_OWNER: Final[str] = "owner-verify"

#: Identifier of the profile version the `verify` probes commit. It is a fixed D-04 identifier so a
#: second run finds the same record and replays its receipt instead of writing another version.
VERIFY_PROFILE_ID: Final[str] = "profile:0190f3a0-0000-7000-8000-0000000000f1"

#: Identifier of the plan the probe event approves; the projection folds it from the event payload.
VERIFY_PLAN_ID: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000000f2"

#: Identifier of the probe event, fixed so the replay path is the only path that can append it.
VERIFY_EVENT_ID: Final[str] = "event:0190f3a0-0000-7000-8000-0000000000f3"

#: Run identifiers of the probe commit, its replay and the deliberately stale attempt.
VERIFY_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000f4"
VERIFY_REPLAY_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000f5"
VERIFY_STALE_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000f6"

#: Idempotency keys of the probe commit and of the attempt that must be refused as stale.
VERIFY_COMMIT_KEY: Final[str] = "verify-commit-probe"
VERIFY_STALE_KEY: Final[str] = "verify-stale-probe"

#: Registered operation name the probes commit under, kept distinct from every real operation.
VERIFY_OPERATION: Final[str] = "verify_database_probe"

#: Fixed timestamps: a probe must not read the wall clock, so a rerun hashes identically.
VERIFY_COMMIT_TIME: Final[datetime] = datetime(2026, 12, 4, 9, 30, tzinfo=UTC)
VERIFY_STARTED_TIME: Final[datetime] = datetime(2026, 12, 4, 9, 29, 58, tzinfo=UTC)


class ManifestError(RuntimeError):
    """Raised when the revision manifest is missing or does not describe a digest set."""


@dataclass(frozen=True, slots=True)
class MigrationCheck:
    """Outcome of comparing the recorded revision hashes with the files on disk.

    Attributes:
        checked: Number of revision files the manifest records.
        problems: Sorted, human-readable problems; empty when every revision is unchanged.
    """

    checked: int
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return `"clean"` or `"stale"` for the machine-readable summary line."""
        return "stale" if self.problems else "clean"


@dataclass(frozen=True, slots=True)
class VerifyCheck:
    """One probe of the `verify` command and whether it passed.

    Attributes:
        name: Stable probe name: `migration`, `commit`, `stale_version` or `double_replay`.
        facts: JSON-shaped observations, for example the two versions a stale probe compared.
        problems: Human-readable problems; empty when the probe passed. Every message names a check
            or a revision, never a payload value or a driver statement.
    """

    name: str
    facts: Mapping[str, object]
    problems: tuple[str, ...]

    @property
    def status(self) -> str:
        """Return `"pass"` or `"fail"` for the machine-readable summary line."""
        return "fail" if self.problems else "pass"

    def as_summary(self) -> dict[str, object]:
        """Render this check as the JSON object the summary line carries.

        Returns:
            The name, status, facts in sorted key order and the problems, all JSON primitives.
        """
        return {
            "facts": {key: self.facts[key] for key in sorted(self.facts)},
            "name": self.name,
            "problems": list(self.problems),
            "status": self.status,
        }


@dataclass(frozen=True, slots=True)
class VerifyReport:
    """Outcome of verifying one database file.

    Attributes:
        database: Database the probes ran against, as the caller named it.
        migrated: True when the command migrated a database that recorded no revision first.
        checks: The probes in the order they ran.
    """

    database: str
    migrated: bool
    checks: tuple[VerifyCheck, ...]

    @property
    def problems(self) -> tuple[str, ...]:
        """Return every problem of every check, prefixed with the probe name."""
        return tuple(
            f"{check.name}: {problem}" for check in self.checks for problem in check.problems
        )

    @property
    def status(self) -> str:
        """Return `"clean"` or `"stale"` for the machine-readable summary line."""
        return "stale" if self.problems else "clean"


def revision_digest(path: Path) -> str:
    """Return the SHA-256 a revision file has in the committed tree.

    Args:
        path: Revision file under `migrations/versions/`.

    Returns:
        Lowercase hex digest of the file bytes, with CRLF normalised to LF first.

    Notes:
        A Windows checkout with `core.autocrlf=true` materialises CRLF where the committed bytes use
        LF, so hashing the raw working file would disagree with CI on Linux. Normalising first is
        what lets one manifest verify on every checkout, exactly as the JSON Schema drift test
        normalises before comparing. Any content edit — one character or one added line — still
        changes the digest.
    """
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _load_revision_manifest(directory: Path) -> dict[str, str]:
    """Read the manifest and return the revision hashes it records.

    Args:
        directory: Migration directory containing `manifest.json`.

    Returns:
        Mapping of revision file name to its recorded lowercase SHA-256.

    Raises:
        ManifestError: If the manifest is absent, is not a JSON object, does not declare the SHA-256
            algorithm, or does not map file names to digest strings.
    """
    path = directory / MANIFEST_FILENAME
    try:
        loaded: object = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as error:
        raise ManifestError(f"{MANIFEST_FILENAME} is missing from {directory}") from error
    except json.JSONDecodeError as error:
        raise ManifestError(f"{MANIFEST_FILENAME} is not valid JSON: {error}") from error

    if not isinstance(loaded, dict):
        raise ManifestError(f"{MANIFEST_FILENAME} must be a JSON object")
    # `json.loads` is dynamically typed at the boundary. This cast records the one shape the format
    # allows — a JSON object — and every member below is narrowed before it is used, so no untrusted
    # value reaches the checker with a type the parser merely guessed.
    document = cast("dict[object, object]", loaded)

    if document.get("algorithm") != MANIFEST_ALGORITHM:
        raise ManifestError(f"{MANIFEST_FILENAME} must declare algorithm {MANIFEST_ALGORITHM!r}")
    revisions = document.get("revisions")
    if not isinstance(revisions, dict):
        raise ManifestError(f"{MANIFEST_FILENAME} must map revision file names to hex digests")
    recorded: dict[str, str] = {}
    for name, digest in cast("dict[object, object]", revisions).items():
        if not isinstance(name, str) or not isinstance(digest, str):
            raise ManifestError(f"{MANIFEST_FILENAME} must map revision file names to hex digests")
        recorded[name] = digest
    return recorded


def _revision_files(directory: Path) -> dict[str, Path]:
    """Map every revision file in the versions directory to its path.

    Args:
        directory: Migration directory that holds the versions subdirectory.

    Returns:
        File name to path for every `*.py` revision, or an empty mapping when the versions
        directory does not exist (which the caller reports as a missing revision).
    """
    versions_directory = directory / REVISIONS_DIRECTORY
    if not versions_directory.is_dir():
        return {}
    return {path.name: path for path in sorted(versions_directory.glob("*.py"))}


def check_revision_manifest(directory: Path | None = None) -> MigrationCheck:
    """Compare the recorded revision hashes with the revision files on disk.

    Args:
        directory: Migration directory holding `manifest.json` and `versions/`. Defaults to this
            checkout's `backend/migrations`; a test may pass a copy.

    Returns:
        The number of recorded revisions and every problem found. An empty `problems` tuple means
        each recorded revision is byte-identical to what was released and no unrecorded revision
        file exists.

    Notes:
        Both directions are checked. A recorded revision that is missing or edited is a problem,
        and so is a revision file the manifest does not record, because a new revision belongs in
        the manifest in the same change. Problems are sorted so the printed summary is stable.
    """
    target = MIGRATIONS_DIRECTORY if directory is None else directory
    files = _revision_files(target)
    try:
        recorded = _load_revision_manifest(target)
    except ManifestError as error:
        return MigrationCheck(checked=0, problems=(str(error),))

    problems: list[str] = []
    for name in sorted(recorded):
        path = files.get(name)
        if path is None:
            problems.append(f"{name}: recorded revision file is missing")
        elif revision_digest(path) != recorded[name]:
            problems.append(
                f"{name}: revision bytes changed since {MANIFEST_FILENAME} was recorded"
            )
    for name in sorted(set(files) - set(recorded)):
        problems.append(f"{name}: revision file is not recorded in {MANIFEST_FILENAME}")
    return MigrationCheck(checked=len(recorded), problems=tuple(problems))


def _engine_head() -> str:
    """Return the head revision this checkout's migration scripts define.

    Returns:
        The head revision identifier of `backend/migrations`.

    Raises:
        ManifestError: If the migration directory records no head, which means the checkout is
            broken rather than the database under test.
    """
    head = ScriptDirectory.from_config(Config(str(ALEMBIC_CONFIG_PATH))).get_current_head()
    if head is None:
        raise ManifestError("the migration directory has no head revision to verify against")
    return head


def _recorded_revision(database_path: Path) -> str | None:
    """Return the revision one database records, or `None` when it records none.

    Args:
        database_path: Database file; opening it creates an empty file when it does not exist.

    Returns:
        The `alembic_version` value, or `None` for a database that has never been migrated.
    """
    engine = create_sqlite_engine(database_path)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


@contextmanager
def _database_selected(database_path: Path) -> Generator[None]:
    """Point the Alembic environment at one database for the duration of a call.

    Args:
        database_path: Database the migration should run against.

    Yields:
        Control while `ROLEWARD_DB_PATH` names `database_path`. The variable is restored afterwards,
        including when the migration raises, so a developer's exported path is never left pointing
        at a probe database.
    """
    previous = os.environ.get(DATABASE_PATH_ENV)
    os.environ[DATABASE_PATH_ENV] = str(database_path)
    try:
        yield
    finally:
        if previous is None:
            del os.environ[DATABASE_PATH_ENV]
        else:
            os.environ[DATABASE_PATH_ENV] = previous


def _migrate_to_head(database_path: Path) -> None:
    """Apply every migration to one fresh database.

    Args:
        database_path: Database file to migrate; its parent directory is created first.
    """
    config = Config(str(ALEMBIC_CONFIG_PATH))
    with _database_selected(database_path):
        command.upgrade(config, "head")


def _migration_check(database_path: Path) -> tuple[VerifyCheck, bool]:
    """Probe the recorded migration revision against this checkout's head.

    Args:
        database_path: Database file to inspect.

    Returns:
        The check and whether the file was migrated to head first. A database that records no
        revision is a fresh file, not a stale one, so it is migrated and the summary says so; a
        database that records a different revision is a problem and is left untouched, because
        silently upgrading a schema someone else owns would hide the drift.

    Raises:
        ManifestError: If this checkout's migration directory records no head.
        SQLAlchemyError: If the database cannot be read, for example because it is not SQLite.
    """
    head = _engine_head()
    recorded = _recorded_revision(database_path)
    if recorded is not None:
        problems: tuple[str, ...] = ()
        if recorded != head:
            problems = (
                f"the database records revision {recorded}; this code is at {head}, so run "
                "alembic upgrade head before verifying",
            )
        return VerifyCheck("migration", {"current": recorded, "head": head}, problems), False
    _migrate_to_head(database_path)
    migrated = _recorded_revision(database_path)
    problems = (
        ()
        if migrated == head
        else (f"the database records revision {migrated} after migrating to {head}",)
    )
    return VerifyCheck("migration", {"current": migrated, "head": head}, problems), True


def _probe_change_set(run_id: str, *, profile_version: int = 1) -> ChangeSet:
    """Build the fixed change set every verify probe commits.

    Args:
        run_id: Run identifier of the probe attempt.
        profile_version: Record version the probe payload records. The commit path assigns the
            stored version; this value only has to satisfy the contract.

    Returns:
        One profile version and one plan-approval event, both with fixed identifiers and timestamps
        so a second run replays instead of writing another version.
    """
    return ChangeSet(
        run=OperationRun(
            run_id=run_id,
            operation=VERIFY_OPERATION,
            started_at=VERIFY_STARTED_TIME,
            finished_at=VERIFY_COMMIT_TIME,
            duration_ms=2000,
        ),
        records=(
            RecordChange(
                record_id=VERIFY_PROFILE_ID,
                payload=CandidateProfileVersion(
                    id=VERIFY_PROFILE_ID,
                    version=profile_version,
                    reviewed_at=VERIFY_COMMIT_TIME,
                ),
            ),
        ),
        events=(
            EventChange(
                event_id=VERIFY_EVENT_ID,
                event_type=JourneyMilestone.PLAN_APPROVED,
                aggregate_type="plan",
                aggregate_id=VERIFY_PLAN_ID,
                payload={"plan_id": VERIFY_PLAN_ID},
                aggregate_version=1,
            ),
        ),
    )


def _seed_verify_owner(engine: Engine) -> None:
    """Insert the probe namespace's owner row when the database does not hold it yet.

    Args:
        engine: Engine over the database being verified.

    Notes:
        The row is written only when absent, so a second run adds nothing. It exists so the probe
        rows satisfy the owner foreign keys; no real principal is touched.
    """
    with write_transaction(engine) as connection:
        present = connection.execute(
            select(OWNERS.c.owner_id).where(OWNERS.c.owner_id == VERIFY_OWNER)
        ).scalar_one_or_none()
        if present is None:
            connection.execute(
                insert(OWNERS).values(
                    owner_id=VERIFY_OWNER, created_at=VERIFY_COMMIT_TIME.isoformat()
                )
            )


def _probe_row_counts(engine: Engine) -> dict[str, int]:
    """Count every row of the four tables a probe commit could touch.

    Args:
        engine: Engine over the database being verified.

    Returns:
        Table name to row count, so a probe can prove a refused or replayed commit wrote nothing.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: connection.execute(select(func.count()).select_from(table)).scalar_one()
            for table in (RECORDS, EVENTS, IDEMPOTENCY_KEYS, OPERATION_RUNS)
        }


def _int_detail(error: RolewardError, key: str) -> int | None:
    """Read one integer detail of a typed failure for the JSON summary.

    Args:
        error: The typed failure whose details are read.
        key: Allowlisted detail key, for example `actual_version`.

    Returns:
        The integer, or `None` when the detail is absent or not an integer.
    """
    value = error.details.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _stale_version_check(engine: Engine, committer: SqliteCommitter, scope: Scope) -> VerifyCheck:
    """Probe that a commit expecting a future version is refused without writing anything.

    Args:
        engine: Engine over the database being verified.
        committer: Commit path under test.
        scope: Probe namespace scope.

    Returns:
        The check, with the expected and actual versions in its facts and a problem when the stale
        commit was accepted or changed a row.
    """
    before = _probe_row_counts(engine)
    stale_version = 2
    try:
        committer.commit(
            scope,
            _probe_change_set(VERIFY_STALE_RUN_ID, profile_version=stale_version),
            {VERIFY_PROFILE_ID: stale_version},
            VERIFY_STALE_KEY,
        )
    except ConflictFailure as stale:
        after = _probe_row_counts(engine)
        expected = _int_detail(stale, "expected_version")
        actual = _int_detail(stale, "actual_version")
        facts: dict[str, object] = {
            "actual_version": actual,
            "code": stale.code.value,
            "expected_version": expected,
        }
        problems: list[str] = []
        if stale.code is not ErrorCode.STALE_VERSION:
            problems.append(f"the refused commit reported {stale.code.value}, not STALE_VERSION")
        if (expected, actual) != (stale_version, 1):
            problems.append(f"the refusal reported versions {expected} and {actual}, not 2 and 1")
        if after != before:
            problems.append(f"the refused commit changed rows: {before} became {after}")
        return VerifyCheck("stale_version", facts, tuple(problems))
    return VerifyCheck(
        "stale_version",
        {"code": None},
        (
            "a commit whose expected version is ahead of the stored one was accepted; the database "
            "does not reject stale writes",
        ),
    )


def _replay_check(
    engine: Engine,
    committer: SqliteCommitter,
    store: SqliteRecordStore,
    scope: Scope,
    first: CommitReceipt,
) -> VerifyCheck:
    """Probe that replaying the probe request returns the identical receipt and writes nothing.

    Args:
        engine: Engine over the database being verified.
        committer: Commit path under test.
        store: Record store used to read every committed version back, which re-verifies its
            content hash and therefore detects a tampered payload.
        scope: Probe namespace scope.
        first: Receipt the probe commit returned earlier in this run.

    Returns:
        The check, with the receipt's values in its facts and a problem when the replay differs,
        wrote a row, or the committed record no longer decodes.
    """
    before = _probe_row_counts(engine)
    second = committer.commit(
        scope,
        _probe_change_set(VERIFY_REPLAY_RUN_ID),
        {VERIFY_PROFILE_ID: None},
        VERIFY_COMMIT_KEY,
    )
    after = _probe_row_counts(engine)
    problems: list[str] = []
    if second != first:
        problems.append("the replayed receipt differs from the receipt of the first commit")
    if after != before:
        problems.append(f"the replay wrote rows: {before} became {after}")
    content_hashes: dict[str, str] = {}
    for record_id, version in sorted(second.record_versions.items()):
        try:
            stored = store.read(scope, record_id, version)
        except InvalidDocumentFailure as tampered:
            problems.append(
                f"the committed version {version} of {record_id} does not decode: "
                f"{tampered.message}"
            )
            break
        except NotFoundFailure:
            problems.append(f"the committed version {version} of {record_id} is missing")
            break
        content_hashes[record_id] = stored.content_hash
    facts: dict[str, object] = {
        "content_hashes": content_hashes,
        "event_ids": list(second.event_ids),
        "record_versions": dict(second.record_versions),
        "run_id": second.run_id,
    }
    return VerifyCheck("double_replay", facts, tuple(problems))


def _probe_failure(name: str, error: Exception) -> VerifyCheck:
    """Turn an unexpected probe failure into a check that reports a safe problem.

    Args:
        name: Probe the failure belongs to.
        error: The failure that escaped the probe.

    Returns:
        A failing check. A typed domain failure reports its code and safe message; anything else
        reports only its type, because a driver message can quote a statement and its parameters.
    """
    if isinstance(error, RolewardError):
        detail = f"{error.code.value}: {error.message}"
    else:
        detail = f"{type(error).__name__}: the database could not complete the probe"
    return VerifyCheck(name, {}, (detail,))


def verify_database(database_path: Path) -> VerifyReport:
    """Verify one database: migration head, stale-version rejection and a double replay.

    Args:
        database_path: Database file to verify. A file that records no revision is migrated to head
            first; a file that records another revision is reported and left untouched.

    Returns:
        The report of every probe that ran, in order. A probe that fails does not stop the following
        probes unless its result is needed by them.

    Notes:
        The probes write into the dedicated `owner-verify` namespace with fixed identifiers and
        keys, so the first run creates one record version, one event, one receipt and one operation
        run, and every later run replays instead of adding more.
    """
    database_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        migration, migrated = _migration_check(database_path)
    except (RolewardError, SQLAlchemyError, RuntimeError, ValueError) as error:
        return VerifyReport(str(database_path), False, (_probe_failure("migration", error),))
    if migration.problems:
        return VerifyReport(str(database_path), migrated, (migration,))
    engine = create_sqlite_engine(database_path)
    try:
        scope = Scope(owner_id=VERIFY_OWNER, journey_id=None)
        committer = SqliteCommitter(engine)
        store = SqliteRecordStore(engine)
        try:
            _seed_verify_owner(engine)
            first = committer.commit(
                scope,
                _probe_change_set(VERIFY_RUN_ID),
                {VERIFY_PROFILE_ID: None},
                VERIFY_COMMIT_KEY,
            )
        except (RolewardError, SQLAlchemyError, RuntimeError, ValueError) as error:
            return VerifyReport(
                str(database_path), migrated, (migration, _probe_failure("commit", error))
            )
        checks: list[VerifyCheck] = [migration]
        probes: tuple[tuple[str, Callable[[], VerifyCheck]], ...] = (
            ("stale_version", lambda: _stale_version_check(engine, committer, scope)),
            ("double_replay", lambda: _replay_check(engine, committer, store, scope, first)),
        )
        for name, probe in probes:
            try:
                checks.append(probe())
            except (RolewardError, SQLAlchemyError, RuntimeError, ValueError) as error:
                checks.append(_probe_failure(name, error))
    finally:
        engine.dispose()
    return VerifyReport(str(database_path), migrated, tuple(checks))


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the developer CLI.

    Returns:
        Parser with every supported subcommand registered.
    """
    parser = argparse.ArgumentParser(
        prog="roleward.dev",
        description="Developer build and verification commands; not a learner interface.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    export_parser = subcommands.add_parser(
        "export-schemas",
        help="regenerate the committed JSON Schema set",
        description="Regenerate the committed JSON Schema set from the contract manifest.",
    )
    export_parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero when a committed schema file is missing, stale or unexpected",
    )
    openapi_parser = subcommands.add_parser(
        "export-openapi",
        help="regenerate the committed OpenAPI document",
        description="Regenerate the committed OpenAPI document from the dev application.",
    )
    openapi_parser.add_argument(
        "--check",
        action="store_true",
        help="exit non-zero when the committed document is missing or stale",
    )
    subcommands.add_parser(
        "check-migrations",
        help="verify the recorded SHA-256 of every Alembic revision",
        description="Verify that no Alembic revision file changed since its SHA-256 was recorded.",
    )
    fixtures_parser = subcommands.add_parser(
        "check-fixtures",
        help="verify every frozen evaluation scenario against its manifest",
        description="Recompute the manifest hash of every scenario and exit non-zero on drift.",
    )
    fixtures_parser.add_argument(
        "--evaluations-root",
        metavar="PATH",
        type=Path,
        default=None,
        help="evaluations root to check; defaults to this checkout's evaluations directory",
    )
    pack_parser = subcommands.add_parser(
        "hash-pack",
        help="reprint a scenario's deterministic pack hash and check its frozen copies",
        description=(
            "Recompute the canonical pack hash, compare the stored pack.json and its manifest "
            "entry, print one JSON summary line and exit non-zero on drift."
        ),
    )
    pack_parser.add_argument(
        "--scenario",
        metavar="ID",
        required=True,
        help="scenario directory name under evaluations/scenarios, for example backend-01",
    )
    pack_parser.add_argument(
        "--evaluations-root",
        metavar="PATH",
        type=Path,
        default=None,
        help="evaluations root to read; defaults to this checkout's evaluations directory",
    )
    verify_parser = subcommands.add_parser(
        "verify",
        help="probe migration head, stale-version rejection and receipt replay",
        description=(
            "Verify one database: migration head, a stale-version commit and a double replay, then "
            "print one JSON summary line and exit non-zero when a probe fails."
        ),
    )
    verify_parser.add_argument(
        "--db",
        metavar="PATH",
        type=Path,
        default=None,
        help="database file to verify; defaults to ROLEWARD_DB_PATH",
    )
    reindex_parser = subcommands.add_parser(
        "reindex-passages",
        help="rebuild the derived passage index from the authoritative sources",
        description=(
            "Rebuild every passage of the source records a database holds, reusing the identifiers "
            "of boundaries that are already indexed, then print one JSON summary line."
        ),
    )
    _add_passage_scope_arguments(reindex_parser)
    passage_verify_parser = subcommands.add_parser(
        "verify-passages",
        help="report passage-index drift without writing",
        description=(
            "Recompute the passage plan from the stored source text, report every missing, extra "
            "and stale-text chunk with both index digests, and exit non-zero on drift."
        ),
    )
    _add_passage_scope_arguments(passage_verify_parser)
    smoke_parser = subcommands.add_parser(
        "live-smoke",
        help="run one bounded live call under the shared spend ledger",
        description=(
            "Reserve the run's worst-case estimate against the shared $30 ledger, refuse with "
            "BUDGET_EXCEEDED when the remaining balance cannot cover it, probe the provider, make "
            "one bounded generation and log one structured JSON report with no key or prompt text."
        ),
    )
    smoke_parser.add_argument(
        "--budget-usd",
        metavar="AMOUNT",
        type=_decimal_amount,
        default=None,
        help=(
            "budget to check the run against, at most the owner's $30 cap; defaults to the "
            "server-configured ROLEWARD_LIVE_BUDGET_USD"
        ),
    )
    smoke_parser.add_argument(
        "--db",
        metavar="PATH",
        type=Path,
        default=None,
        help="database file holding the spend ledger; defaults to ROLEWARD_DB_PATH",
    )
    smoke_parser.add_argument(
        "--report",
        metavar="PATH",
        type=Path,
        default=None,
        help="optional file to write the JSON report to; the report is always logged as well",
    )
    return parser


def _decimal_amount(value: str) -> Decimal:
    """Parse one exact dollar amount for a command-line option.

    Args:
        value: Argument text, for example `30` or `0.50`.

    Returns:
        The amount as an exact decimal, so no command-line money figure is ever a float.

    Raises:
        argparse.ArgumentTypeError: When the text is not a finite decimal amount. argparse turns it
            into the command's usage error rather than a traceback.
    """
    try:
        amount = Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError(f"{value!r} is not a decimal amount") from error
    if not amount.is_finite():
        raise argparse.ArgumentTypeError(f"{value!r} is not a finite amount")
    return amount


def _add_passage_scope_arguments(parser: argparse.ArgumentParser) -> None:
    """Register the database and scope options the two passage commands share.

    Args:
        parser: Subcommand parser receiving the options.

    Notes:
        Both options are optional: without them the command visits every owner that stores a source
        record, which is what a developer rerunning a local demo database wants. `--journey` needs
        `--owner`, which the command itself checks so the refusal carries a sentence rather than
        argparse's exit status.
    """
    parser.add_argument(
        "--db",
        metavar="PATH",
        type=Path,
        default=None,
        help="database file to work on; defaults to ROLEWARD_DB_PATH",
    )
    parser.add_argument(
        "--owner",
        metavar="ID",
        default=None,
        help="owner whose passages are rebuilt or verified; defaults to every owner with a source",
    )
    parser.add_argument(
        "--journey",
        metavar="ID",
        default=None,
        help="journey of that owner; requires --owner",
    )


def _openapi_settings() -> Settings:
    """Build the fixed settings the OpenAPI document is exported from.

    Returns:
        Fixture-mode settings in the `dev` environment with every field supplied explicitly, so the
        document depends on neither this shell's environment nor a `.env` file: a configured key
        cannot leave a trace in it, and two machines render the same bytes.

    Notes:
        The document always describes the dev build, because that is the build whose routes the
        generated client calls. Exporting under whatever `ROLEWARD_ENV` happens to be set would make
        the committed file depend on the exporting machine and drop the dev routes on a CI runner,
        which is the drift the snapshot test could never explain.
    """
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        env=DEV_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        llm_base_url="",
        llm_api_key=SecretStr(""),
        llm_model="",
        llm_timeout_seconds=DEFAULT_LLM_TIMEOUT_SECONDS,
        llm_max_retries=DEFAULT_LLM_MAX_RETRIES,
        db_path=DEFAULT_DB_PATH,
        storage_path=DEFAULT_STORAGE_PATH,
    )


def render_openapi() -> str:
    """Render the committed OpenAPI document to its canonical text.

    Returns:
        Sorted-key, two-space-indented UTF-8 JSON ending in exactly one newline. The document is
        built from `create_app`, so it describes every route and schema the dev application mounts
        and cannot drift from the routing it documents.
    """
    document = create_app(_openapi_settings()).openapi()
    return (
        json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )


def openapi_drift(path: Path = OPENAPI_PATH) -> tuple[str, ...]:
    """Compare a committed OpenAPI document with a fresh in-memory export.

    Args:
        path: Committed document to compare; defaults to this checkout's `backend/openapi.json`.

    Returns:
        One problem description when the file is missing or differs from a fresh export, and an
        empty tuple when it is exactly what an export writes. A CRLF checkout of the same content
        is not drift: Git's line-ending policy is not a schema change.
    """
    if not path.is_file():
        return (f"missing {path.name}",)
    committed = path.read_bytes().replace(b"\r\n", b"\n")
    if committed != render_openapi().encode("utf-8"):
        return (f"stale {path.name}",)
    return ()


def write_openapi(path: Path = OPENAPI_PATH) -> bool:
    """Write the fresh document when it differs from the committed one.

    Args:
        path: Document to write; its parent directory is created when absent.

    Returns:
        True when the file was rewritten, False when it already held the fresh bytes. Skipping the
        write keeps a no-op export from touching the working tree.

    Raises:
        OSError: If the file cannot be written; the caller lets it propagate so the command exits
            non-zero instead of reporting a successful export of nothing.
    """
    content = render_openapi().encode("utf-8")
    if path.is_file() and path.read_bytes() == content:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return True


def _export_schemas(check: bool) -> int:
    """Run the `export-schemas` subcommand and print its machine-readable summary.

    Args:
        check: When true, compare every committed version instead of writing and fail on drift.

    Returns:
        `0` on success, `EXIT_STALE` when `check` finds a missing, stale or unexpected schema file
        in any version directory.
    """
    summary: dict[str, object]
    if check:
        problems = schema_manifest.schema_sets_drift()
        summary = {
            "command": "export-schemas",
            "mode": "check",
            "problems": list(problems),
            "status": "stale" if problems else "clean",
        }
        print(json.dumps(summary, sort_keys=True))
        return EXIT_STALE if problems else 0
    summaries = schema_manifest.write_schema_sets()
    summary = {
        "command": "export-schemas",
        "mode": "write",
        "sets": {
            label: {
                "removed": list(report.removed),
                "unchanged": list(report.unchanged),
                "written": list(report.written),
            }
            for label, report in sorted(summaries.items())
        },
        "status": "exported",
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


def _export_openapi(check: bool) -> int:
    """Run the `export-openapi` subcommand and print its machine-readable summary.

    Args:
        check: When true, compare instead of writing and fail on drift.

    Returns:
        `0` on success, `EXIT_STALE` when `check` finds the committed document missing or stale.
    """
    summary: dict[str, object]
    if check:
        problems = openapi_drift()
        summary = {
            "command": "export-openapi",
            "file": OPENAPI_FILENAME,
            "mode": "check",
            "problems": list(problems),
            "status": "stale" if problems else "clean",
        }
        print(json.dumps(summary, sort_keys=True))
        return EXIT_STALE if problems else 0
    written = write_openapi()
    summary = {
        "command": "export-openapi",
        "file": OPENAPI_FILENAME,
        "mode": "write",
        "status": "exported",
        "written": written,
    }
    print(json.dumps(summary, sort_keys=True))
    return 0


def _check_migrations() -> int:
    """Run the `check-migrations` subcommand and print its machine-readable summary.

    Returns:
        `0` when every recorded revision is unchanged and recorded, `EXIT_STALE` otherwise.
    """
    outcome = check_revision_manifest()
    summary = {
        "checked": outcome.checked,
        "command": "check-migrations",
        "manifest": MANIFEST_FILENAME,
        "problems": list(outcome.problems),
        "status": outcome.status,
    }
    print(json.dumps(summary, sort_keys=True))
    return EXIT_STALE if outcome.problems else 0


def _check_fixtures(evaluations_root: Path | None) -> int:
    """Run the `check-fixtures` subcommand and print its machine-readable summary.

    Args:
        evaluations_root: Evaluations root to verify, or `None` for this checkout's fixtures.

    Returns:
        `0` when every scenario is frozen and intact, `EXIT_STALE` when one drifted.
    """
    outcome = check_fixtures(evaluations_root)
    summary = {
        "command": "check-fixtures",
        "problems": list(outcome.problems),
        "scenarios": outcome.scenarios,
        "status": outcome.status,
    }
    print(json.dumps(summary, sort_keys=True))
    return EXIT_STALE if outcome.problems else 0


def _hash_pack(scenario_id: str, evaluations_root: Path | None) -> int:
    """Run the `hash-pack` subcommand and print its machine-readable summary.

    Args:
        scenario_id: Scenario directory name under `evaluations/scenarios`.
        evaluations_root: Evaluations root to read, or `None` for this checkout's fixtures, so a
            reviewer can inspect a copy without touching the repository.

    Returns:
        `0` when the pack is stored as its canonical serialisation and the manifest records it,
        `EXIT_STALE` on drift or when the pack cannot be read as a valid `LessonSourcePack`.
    """
    try:
        report = packs.hash_pack(scenario_id, evaluations_root=evaluations_root)
    except packs.PackManifestError as error:
        summary = {
            "command": "hash-pack",
            "hash": "",
            "pack": "",
            "problems": [str(error)],
            "status": "drift",
        }
        print(json.dumps(summary, sort_keys=True))
        return EXIT_STALE
    summary = {
        "command": "hash-pack",
        "hash": report.hash,
        "pack": report.pack_id,
        "problems": list(report.problems),
        "status": report.status,
    }
    print(json.dumps(summary, sort_keys=True))
    return EXIT_STALE if report.problems else 0


def _verify(database: Path | None) -> int:
    """Run the `verify` subcommand and print its machine-readable summary.

    Args:
        database: Database file to verify, or `None` for the configured `ROLEWARD_DB_PATH`.

    Returns:
        `0` when every probe passed, `EXIT_STALE` when one failed.
    """
    report = verify_database(database_path_from_env() if database is None else database)
    summary = {
        "checks": [check.as_summary() for check in report.checks],
        "command": "verify",
        "database": report.database,
        "migrated": report.migrated,
        "problems": list(report.problems),
        "status": report.status,
    }
    print(json.dumps(summary, sort_keys=True))
    return EXIT_STALE if report.problems else 0


def _reindex_passages(database: Path | None, owner_id: str | None, journey_id: str | None) -> int:
    """Run the `reindex-passages` subcommand and print its machine-readable summary.

    Args:
        database: Database file to reindex, or `None` for the configured `ROLEWARD_DB_PATH`.
        owner_id: Owner to reindex, or `None` for every owner with a source record.
        journey_id: Journey to reindex, or `None` for the whole owner.

    Returns:
        `0` when every scope rebuilt, `EXIT_STALE` when one failed or could not be reached.
    """
    try:
        report = reindex_passages(
            database_path_from_env() if database is None else database,
            owner_id=owner_id,
            journey_id=journey_id,
        )
    except ValueError as error:
        print(
            json.dumps(
                {
                    "command": "reindex-passages",
                    "problems": [str(error)],
                    "status": "drift",
                },
                sort_keys=True,
            )
        )
        return EXIT_STALE
    print(json.dumps(report.as_summary(), sort_keys=True))
    return EXIT_STALE if report.problems else 0


def _verify_passages(database: Path | None, owner_id: str | None, journey_id: str | None) -> int:
    """Run the `verify-passages` subcommand and print its machine-readable summary.

    Args:
        database: Database file to verify, or `None` for the configured `ROLEWARD_DB_PATH`.
        owner_id: Owner to verify, or `None` for every owner with a source record.
        journey_id: Journey to verify, or `None` for the whole owner.

    Returns:
        `0` when nothing drifted, `EXIT_STALE` when a scope failed or an index is stale.
    """
    try:
        report = verify_passages(
            database_path_from_env() if database is None else database,
            owner_id=owner_id,
            journey_id=journey_id,
        )
    except ValueError as error:
        print(
            json.dumps(
                {
                    "command": "verify-passages",
                    "problems": [str(error)],
                    "status": "drift",
                },
                sort_keys=True,
            )
        )
        return EXIT_STALE
    print(json.dumps(report.as_summary(), sort_keys=True))
    return EXIT_STALE if report.status != "clean" else 0


def _live_smoke(budget_usd: Decimal | None, database: Path | None, report_path: Path | None) -> int:
    """Run the `live-smoke` subcommand and log its structured report.

    Args:
        budget_usd: Budget the run is checked against, or `None` for the server-configured value.
        database: Database file holding the spend ledger, or `None` for `ROLEWARD_DB_PATH`.
        report_path: File to write the JSON report to, or `None` to log it only.

    Returns:
        `0` when the live run completed, `EXIT_LIVE_UNSUCCESSFUL` when it failed or was refused or
        the configuration is unusable, and `EXIT_STALE` when the database records a revision this
        code is not at.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    try:
        settings = load_settings()
    except SettingsError as error:
        # The settings message names settings, never a configured value, so it is safe to log.
        logging.getLogger(DEV_LOGGER).error("live_smoke.configuration problem=%s", str(error))
        return EXIT_LIVE_UNSUCCESSFUL
    if settings.llm_mode is not LlmMode.LIVE:
        logging.getLogger(DEV_LOGGER).error(
            "live_smoke.refused code=%s reason=fixture_mode",
            ErrorCode.POLICY_REJECTED.value,
        )
        return EXIT_LIVE_UNSUCCESSFUL
    database_path = database_path_from_env() if database is None else database
    check, _ = _migration_check(database_path)
    if check.problems:
        logging.getLogger(DEV_LOGGER).error(
            "live_smoke.migration problems=%s", "; ".join(check.problems)
        )
        return EXIT_STALE
    amount = settings.live_budget_usd if budget_usd is None else budget_usd
    config = LiveSmokeConfig(
        base_url=settings.llm_base_url,
        model=settings.llm_model,
        api_key=settings.llm_api_key,
        timeout_seconds=settings.llm_timeout_seconds,
        max_retries=settings.llm_max_retries,
    )
    try:
        report = run_live_smoke(database_path, config=config, budget_usd=amount)
    except ValueError as error:
        logging.getLogger(DEV_LOGGER).error("live_smoke.refused reason=%s", str(error))
        return EXIT_LIVE_UNSUCCESSFUL
    if report_path is not None:
        write_report(report, report_path)
    return 0 if report.outcome is SmokeOutcome.COMPLETE else EXIT_LIVE_UNSUCCESSFUL


def main(argv: Sequence[str] | None = None) -> int:
    """Run one developer command and return its process exit code.

    Args:
        argv: Arguments after the module name, or `None` to read `sys.argv[1:]`.

    Returns:
        `0` on success, `EXIT_STALE` when a check finds drift or a changed revision, or argparse's
        own exit status for an invalid command line (argparse raises `SystemExit` before this
        function returns).
    """
    arguments = _build_parser().parse_args(argv)
    if arguments.command == "export-schemas":
        return _export_schemas(check=bool(arguments.check))
    if arguments.command == "export-openapi":
        return _export_openapi(check=bool(arguments.check))
    if arguments.command == "check-migrations":
        return _check_migrations()
    if arguments.command == "check-fixtures":
        return _check_fixtures(cast("Path | None", arguments.evaluations_root))
    if arguments.command == "hash-pack":
        return _hash_pack(
            cast("str", arguments.scenario), cast("Path | None", arguments.evaluations_root)
        )
    if arguments.command == "verify":
        return _verify(cast("Path | None", arguments.db))
    if arguments.command == "reindex-passages":
        return _reindex_passages(
            cast("Path | None", arguments.db),
            cast("str | None", arguments.owner),
            cast("str | None", arguments.journey),
        )
    if arguments.command == "verify-passages":
        return _verify_passages(
            cast("Path | None", arguments.db),
            cast("str | None", arguments.owner),
            cast("str | None", arguments.journey),
        )
    if arguments.command == "live-smoke":
        return _live_smoke(
            cast("Decimal | None", arguments.budget_usd),
            cast("Path | None", arguments.db),
            cast("Path | None", arguments.report),
        )
    # `required=True` on the subparsers means no other command can reach this branch.
    raise AssertionError(f"unhandled developer command {arguments.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
