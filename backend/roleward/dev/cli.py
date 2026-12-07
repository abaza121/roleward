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
    uv run python -m roleward.dev purge-retention --db PATH [--storage PATH] [--backup-dir PATH]
        [--now ISO-8601] [--dry-run]
    uv run python -m roleward.dev backup --db PATH [--backup-dir PATH] [--now ISO-8601]
        [--restore-drill]
    uv run python -m roleward.dev live-smoke [--budget-usd AMOUNT] [--db PATH] [--report PATH]
    uv run python -m roleward.dev probe-provider --db PATH
    uv run python -m roleward.dev optimize-prompts --report PATH --decision TEXT
        [--budget-usd AMOUNT] [--cases-root PATH] [--db PATH] [--baseline LABEL]
        [--candidate LABEL] [--promote LABEL] [--live]
    uv run python -m roleward.dev benchmark-inference [--scenario analysis|learning]
        [--mode scripted|live] [--variant baseline|streaming|two_way]
        [--transport buffered|diagnostic] [--report PATH] [--max-calls N]
        [--max-spend-micros N] [--i-approve-live-spend]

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

`live-smoke` performs the bounded live run LIVE.02 gates
behind the shared spend ledger, refuses to start in fixture mode, and logs one structured JSON
record as its report. It reads `ROLEWARD_LLM_*` and `ROLEWARD_LIVE_BUDGET_USD` from the server
environment, never echoes the credential and writes no prompt text; a `--report` path turns the same
record into a file. Offline commands never consult the ledger.

`probe-provider` measures completion ceilings on two synthetic tasks. It uses the existing shared
ledger, applies a $1 investigation cap, and reports usage and response lengths as JSON lines.

`optimize-prompts` runs the prompt-optimisation harness LIVE.03 built: it loads the labelled
case set under `evaluations/live`, scores every selected variant with the six deterministic scorers
and writes one `PromptOptimizationReport`. `--budget-usd` is optional and defaults to the owner's
**$5.00** optimization cap (ADR-013 amendment, 2026-12-06; LIVE.04 is the run that spends it): the
amount is exact decimal dollars converted once to integer micro-USD, never a float. The shared
milestone ledger cap stays $30 and is unchanged, so this default is narrower than the ledger and
never wider. The run stops at whichever is lower, the admitted amount or the shared ledger's
remaining balance; an explicit amount above the balance is refused rather than clamped, and a pass
whose worst-case envelope does not fit refuses with `BUDGET_EXCEEDED` before any call and writes no
report. Without `--live` the command replays the set's recorded responses through the same gateway
seam and uses an in-process ledger, so it opens no socket, reads no key and touches no database.
With `--live` it refuses to start unless the server settings are in live mode with a credential,
then probes the provider and reads the shared ledger before every call. `--baseline` and
`--candidate` select variants from the set's manifest, `--promote` names the variant the run
promotes and `--decision` is the paragraph recording why a variant was or was not promoted. The
command prints one content-free JSON summary line and writes no key, prompt text or response text.

`benchmark-inference` runs one inference arm over the labelled cases under
`evaluations/inference/` and emits the report contract's rows through
`roleward.dev.inference_report`. Without `--mode` the run is scripted: it replays the reviewed
expectation entries through the gateway seam and the adapter's own validation path, so every row is
`scripted` and `unmeasured` and no figure is a provider measurement. `--mode live` is refused before
any call unless `--i-approve-live-spend` is given with positive `--max-calls` and
`--max-spend-micros` ceilings, and an approved live run is itself refused at this base because the
benchmark has no provider-bound task asset yet, so this command makes no live call. Without
`--report` it writes nothing and prints one summary line of counts; `--report PATH` writes the
canonical document atomically and refuses a path inside `.git`, a test fixture or an existing
directory.

`purge-retention` applies the three retention windows X5.07 published, once, and nothing schedules
it: there is no cron entry, timer, thread or startup action behind it, and this card adds none. One
run deletes every journey whose `updated_at` is older than `ROLEWARD_RETENTION_JOURNEY_DAYS`
through the product's own journey-deletion path — the same one-transaction cascade and hashed
receipt a learner's delete writes — then removes telemetry event files older than
`ROLEWARD_RETENTION_TELEMETRY_DAYS` and backup files older than `ROLEWARD_RETENTION_BACKUP_DAYS`.
Every window is "older than", so a record exactly at its boundary is kept, and a backup is the file
`backup` writes: `<storage>/backups/roleward-YYYY-MM-DDTHHMMSSZ.sqlite3`. The command prints one
summary line of counts and windows, never a journey identifier or stored text, and is safe to run
repeatedly: a second run at the same instant purges nothing and reports zeros. `--dry-run` selects
and reports exactly what a real run would remove and writes nothing at all, and `--now` fixes the
instant so a dry run and the run that follows it describe the same selection.

`backup` writes one verified backup and, with `--restore-drill`, proves it can be restored. It opens
the live database read-only, so a backup can never write to the file it copies: `VACUUM INTO` writes
the copy under a staging name inside the backup directory, `verify_backup` checks integrity, foreign
keys, the recorded Alembic revision and one row count per inventory family, and only then is the
file renamed to `roleward-YYYY-MM-DDTHHMMSSZ.sqlite3` — the name `purge-retention` recognises, so
the 14-day window applies to it. A failed copy or a failed check leaves no file behind under any
name. `--restore-drill` copies the new backup to a temporary path inside the backup directory,
verifies the copy, reads one migrated fact from it through the engine the application uses, then
deletes it; a drill never restores over the live path and never overwrites an existing file. `--now`
fixes the name so a test can pin it, and a naive instant is refused. Both commands print one summary
line of a file name, byte counts and row counts, never a path outside the configured root and never
a stored value, and neither schedules anything.

This is developer tooling only: it is not a learner interface. Only `verify`, the two passage
commands, `live-smoke`, `probe-provider`, `purge-retention`, `backup` and a live `optimize-prompts`
open a database.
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

from roleward.adapters.llm.live import LiveGateway
from roleward.adapters.llm.scripted import PROMPTS_ROOT
from roleward.adapters.persistence.spend import SqliteSpendLedger, ensure_ledger_run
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
from roleward.dev import benchmark_inference, optimize, packs
from roleward.dev.backup import (
    backup_directory_for,
    create_backup,
    drill_destination,
    restore_drill,
)
from roleward.dev.fixtures import check_fixtures
from roleward.dev.live import (
    SMOKE_PROBE_CALLS,
    LiveSmokeConfig,
    SmokeOutcome,
    run_live_smoke,
    write_report,
)
from roleward.dev.optimize import (
    EVALUATION_MODEL,
    EVALUATION_OWNER,
    OPTIMIZATION_BUDGET_DEFAULT_MICRO_USD,
    EvaluationSetError,
    MemorySpendLedger,
    OptimizationRequest,
    OptimizationRun,
    PromotionDecision,
    ReplayGateway,
    admitted_budget_micro_usd,
    load_case_set,
    micro_usd_from_usd,
    run_optimization,
)
from roleward.dev.passages import reindex_passages, verify_passages
from roleward.dev.provider_probe import probe_provider
from roleward.dev.retention import (
    BACKUP_DIRECTORY_NAME,
    purge_retention,
)
from roleward.engine.contracts import schema_manifest
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.live import PromptOptimizationReport, PromptVariant
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure, InvalidDocumentFailure, NotFoundFailure
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.live_budget import (
    LIVE_BUDGET_CAP_MICRO_USD,
    OPENING_BALANCE,
    BudgetRefusedFailure,
    CallCeiling,
    LiveBudgetGuard,
    utc_now,
)
from roleward.engine.runtime.projection import JourneyMilestone

#: Exit codes of a command that answers normally, and of one that could not resolve its inputs.
#:
#: `purge-retention` reports a completed purge — even one that failed on a single journey and named
#: it in the counts — as `EXIT_OK`, because the command itself did what it was asked. Only an
#: unreadable database or an unresolvable path stops it, and that is `EXIT_INTERNAL_ERROR`.
EXIT_OK: Final[int] = 0
EXIT_INTERNAL_ERROR: Final[int] = 1

#: Exit code a `--check`-style command returns when a committed artefact is stale.
EXIT_STALE = 1

#: Exit code `live-smoke` returns when the live run failed or was refused rather than completing.
EXIT_LIVE_UNSUCCESSFUL = 1

#: Operation name a live `optimize-prompts` pass records on its run row.
OPTIMIZE_OPERATION: Final[str] = "prompt_optimization"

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
    benchmark_parser = subcommands.add_parser(
        "benchmark-inference",
        help="run one inference arm over the labelled cases and emit redacted rows",
        description=(
            "Run one arm over the labelled cases under evaluations/inference/ and emit the report "
            "contract's rows. Without --mode the run is scripted: it replays the reviewed "
            "expectation entries through the gateway seam and the adapter's own validation path, "
            "so every row is scripted and unmeasured and no configuration can be promoted from it. "
            "--mode live is refused before any call unless --i-approve-live-spend is given with "
            "positive --max-calls and --max-spend-micros ceilings. Without --report nothing is "
            "written; --report PATH writes the canonical document atomically and refuses a path "
            "inside .git, a test fixture or an existing directory."
        ),
    )
    benchmark_inference.add_arguments(benchmark_parser)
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
    probe_parser = subcommands.add_parser(
        "probe-provider",
        help="measure Deploy completion ceilings under the shared spend ledger",
        description="Run the fixed synthetic matrix with a $1 cap and emit structure-only JSON.",
    )
    probe_parser.add_argument("--db", type=Path, required=True, help="existing shared spend ledger")
    optimize_parser = subcommands.add_parser(
        "optimize-prompts",
        help="score labelled prompt variants deterministically and report their cost",
        description=(
            "Load the labelled case set under evaluations/live, score every selected variant with "
            "every deterministic scorer and write one PromptOptimizationReport. --budget-usd "
            "defaults to the owner's $5.00 optimization cap and the run stops at whichever is "
            "lower, that amount or the shared ledger's remaining balance. An explicit amount "
            "above the balance, or a pass whose envelope cannot fit, refuses with BUDGET_EXCEEDED "
            "before any call and writes no report. Without --live it replays the set's recorded "
            "responses and never opens a socket or a database."
        ),
    )
    optimize_parser.add_argument(
        "--budget-usd",
        metavar="AMOUNT",
        type=_decimal_amount,
        default=None,
        help=(
            "spend ceiling of this pass as an exact decimal dollar amount; defaults to the owner's "
            "$5.00 optimization cap (ADR-013 amendment, 2026-12-06) that LIVE.04 spends. It is "
            "converted once to integer micro-USD and is lowered by the shared ledger's remaining "
            "balance; the $30 milestone ledger cap is unchanged, and an explicit amount above the "
            "balance is refused with BUDGET_EXCEEDED"
        ),
    )
    optimize_parser.add_argument(
        "--report",
        metavar="PATH",
        type=Path,
        required=True,
        help="file to write the PromptOptimizationReport to; a refused pass writes no report",
    )
    optimize_parser.add_argument(
        "--decision",
        metavar="TEXT",
        default=None,
        required=True,
        help=(
            "one paragraph recording why a variant was or was not promoted; the harness never "
            "infers a promotion from a pass count"
        ),
    )
    optimize_parser.add_argument(
        "--cases-root",
        metavar="PATH",
        type=Path,
        default=None,
        help="evaluations root to read; defaults to this checkout's evaluations directory",
    )
    optimize_parser.add_argument(
        "--baseline",
        metavar="LABEL",
        default=None,
        help="variant label to compare against; defaults to the first variant of the set manifest",
    )
    optimize_parser.add_argument(
        "--candidate",
        metavar="LABEL",
        action="append",
        default=None,
        help=(
            "variant label to evaluate; repeatable, defaulting to every other variant of the set "
            "manifest"
        ),
    )
    optimize_parser.add_argument(
        "--promote",
        metavar="LABEL",
        default=None,
        help="candidate label the run promotes, or omitted when the run promotes nothing",
    )
    optimize_parser.add_argument(
        "--live",
        action="store_true",
        help=(
            "run against the configured provider and the shared spend ledger; without it the set's "
            "recorded responses are replayed and no database or socket is used"
        ),
    )
    optimize_parser.add_argument(
        "--db",
        metavar="PATH",
        type=Path,
        default=None,
        help="database file holding the spend ledger for a live run; defaults to ROLEWARD_DB_PATH",
    )
    retention_parser = subcommands.add_parser(
        "purge-retention",
        help="delete journeys, telemetry files and backups older than their retention window",
        description=(
            "Apply the three configured retention windows once: delete every journey whose last "
            "activity is older than ROLEWARD_RETENTION_JOURNEY_DAYS through the product's own "
            "journey-deletion path, delete telemetry event files older than "
            "ROLEWARD_RETENTION_TELEMETRY_DAYS and delete backup files older than "
            "ROLEWARD_RETENTION_BACKUP_DAYS. Nothing schedules this command and it adds no job: "
            "run it explicitly, and run it as often as you like, because a second run at the same "
            "instant purges nothing and reports zeros. --dry-run selects and reports exactly what "
            "a real run would remove without deleting, without a write transaction and without a "
            "receipt."
        ),
    )
    retention_parser.add_argument(
        "--db",
        metavar="PATH",
        type=Path,
        required=True,
        help="database file to purge; required, so no configured path is purged by accident",
    )
    retention_parser.add_argument(
        "--storage",
        metavar="PATH",
        type=Path,
        default=None,
        help=("storage root holding the telemetry event files; defaults to ROLEWARD_STORAGE_PATH"),
    )
    retention_parser.add_argument(
        "--backup-dir",
        metavar="PATH",
        type=Path,
        default=None,
        help=(
            "directory holding roleward-YYYY-MM-DDTHHMMSSZ.sqlite3 backup files; defaults to "
            "<storage>/backups. A file whose name is not that form is never deleted"
        ),
    )
    retention_parser.add_argument(
        "--now",
        metavar="ISO-8601",
        type=_instant,
        default=None,
        help=(
            "timezone-aware instant the windows are measured at; defaults to the current UTC "
            "instant. A window is 'older than', so a record exactly at the boundary is kept"
        ),
    )
    retention_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="select and report exactly what a real run would remove, and delete nothing",
    )
    backup_parser = subcommands.add_parser(
        "backup",
        help="write one verified backup and optionally prove it can be restored",
        description=(
            "Copy the database with VACUUM INTO over a read-only connection, verify the copy "
            "(integrity, foreign keys, the recorded Alembic revision and one row count per "
            "inventory family) and publish it as "
            "roleward-YYYY-MM-DDTHHMMSSZ.sqlite3 in the backup directory. Nothing schedules this "
            "command. --restore-drill restores the new copy to a temporary path, verifies it, "
            "reads one migrated fact from it and deletes it; the live database is never the target "
            "and an existing file is never overwritten."
        ),
    )
    backup_parser.add_argument(
        "--db",
        metavar="PATH",
        type=Path,
        required=True,
        help="database file to back up; required, so no configured path is copied by accident",
    )
    backup_parser.add_argument(
        "--backup-dir",
        metavar="PATH",
        type=Path,
        default=None,
        help=(
            "directory the backup is written into; defaults to <storage>/backups, the directory "
            "purge-retention reads. It is created when absent"
        ),
    )
    backup_parser.add_argument(
        "--now",
        metavar="ISO-8601",
        type=_instant,
        default=None,
        help=(
            "timezone-aware instant the backup is taken at, whose UTC seconds name the file; "
            "defaults to the current UTC instant. A naive instant is refused"
        ),
    )
    backup_parser.add_argument(
        "--restore-drill",
        action="store_true",
        help=(
            "restore the new backup to a temporary path, verify it, read one migrated fact from "
            "it and delete it; the live database is never the target"
        ),
    )
    return parser


def _instant(value: str) -> datetime:
    """Parse one timezone-aware ISO-8601 instant for a command-line option.

    Args:
        value: Argument text, for example `2026-12-07T09:30:00Z`.

    Returns:
        The instant as given; `purge_retention` normalises it to UTC.

    Raises:
        argparse.ArgumentTypeError: When the text is not an ISO-8601 instant or carries no offset.
            argparse turns that into the command's usage error rather than a traceback, and a naive
            value is refused here because it would compare as local time on one machine and UTC on
            another.
    """
    try:
        instant = datetime.fromisoformat(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value!r} is not an ISO-8601 instant") from error
    if instant.tzinfo is None or instant.utcoffset() is None:
        raise argparse.ArgumentTypeError(f"{value!r} carries no timezone offset")
    return instant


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


def _purge_retention(
    database: Path,
    storage: Path | None,
    backup_directory: Path | None,
    now: datetime | None,
    *,
    dry_run: bool,
) -> int:
    """Run the `purge-retention` subcommand and print its one summary line.

    Args:
        database: Database file to purge. It is required, so no configured path is written by
            accident.
        storage: Storage root holding the telemetry event files, or `None` for the configured
            `ROLEWARD_STORAGE_PATH`.
        backup_directory: Directory holding the backup files, or `None` for `<storage>/backups`.
        now: Instant the windows are measured at, or `None` for the current UTC instant.
        dry_run: When true, select and report without deleting anything.

    Returns:
        `EXIT_OK` when the purge ran, whatever the counts say, and `EXIT_INTERNAL_ERROR` when the
        database or a directory could not be read. A single journey whose deletion rolled back is
        reported in `journeys_failed` and is not a command failure: the others still purged.

    Notes:
        The three windows come from `Settings`, which is the documented environment, so the command
        applies the configured values rather than its own copy of 90/30/14. The failure message
        names the path the caller supplied and nothing read from the database or a stored row.
    """
    try:
        settings = load_settings()
    except SettingsError as error:
        # The settings message names settings and never a configured value, so it is safe to print.
        print(
            json.dumps(
                {
                    "command": "purge-retention",
                    "problems": [str(error)],
                    "status": "configuration",
                },
                sort_keys=True,
            )
        )
        return EXIT_INTERNAL_ERROR
    storage_root = settings.storage_path if storage is None else storage
    backups = storage_root / BACKUP_DIRECTORY_NAME if backup_directory is None else backup_directory
    try:
        report = purge_retention(
            database=database,
            storage=storage_root,
            backup_directory=backups,
            now=utc_now() if now is None else now,
            journey_days=settings.retention_journey_days,
            telemetry_days=settings.retention_telemetry_days,
            backup_days=settings.retention_backup_days,
            dry_run=dry_run,
        )
    except (OSError, SQLAlchemyError, ValueError) as error:
        print(
            json.dumps(
                {
                    "command": "purge-retention",
                    "problems": [_retention_problem(database, error)],
                    "status": "unreadable",
                },
                sort_keys=True,
            )
        )
        return EXIT_INTERNAL_ERROR
    print(report.summary_line())
    return EXIT_OK


def _backup(
    database: Path, backup_directory: Path | None, now: datetime | None, *, drill: bool
) -> int:
    """Run the `backup` subcommand and print its one or two summary lines.

    Args:
        database: Database file to back up. It is required, so no configured path is copied by
            accident.
        backup_directory: Directory the backup is written into, or `None` for `<storage>/backups`
            from the configured settings.
        now: Instant the backup is taken at, or `None` for the current UTC instant.
        drill: Whether to prove the new backup by restoring it to a temporary path.

    Returns:
        `EXIT_OK` when the backup was published and, if asked, its drill passed, and
        `EXIT_INTERNAL_ERROR` when the copy, the check or the drill failed.

    Notes:
        The failure message names the step and the path the caller supplied, never a value read from
        the database or a stored row: a backup failure is exactly the moment a driver message could
        quote content. Nothing is scheduled here and no thread is started; one invocation writes one
        copy and, when asked, proves it. The expiry both receipts state is
        `ROLEWARD_RETENTION_BACKUP_DAYS`, the same value `purge-retention` applies to the file, so a
        receipt and the purge cannot disagree about how long a copy lives.
    """
    try:
        settings = load_settings()
    except SettingsError as error:
        # The settings message names settings and never a configured value, so it is safe to print.
        print(
            json.dumps(
                {"command": "backup", "problems": [str(error)], "status": "configuration"},
                sort_keys=True,
            )
        )
        return EXIT_INTERNAL_ERROR
    directory = backup_directory_for(settings) if backup_directory is None else backup_directory
    instant = utc_now() if now is None else now
    try:
        receipt = create_backup(
            database, directory, now=instant, retention_days=settings.retention_backup_days
        )
    except (OSError, SQLAlchemyError, ValueError) as error:
        print(json.dumps(_backup_problem("backup", database, error), sort_keys=True))
        return EXIT_INTERNAL_ERROR
    print(receipt.summary_line())
    if not drill:
        return EXIT_OK
    try:
        proved = restore_drill(
            directory / receipt.name,
            drill_destination(directory / receipt.name, directory, clock=instant),
            clock=instant,
            retention_days=receipt.retention_days,
        )
    except (OSError, SQLAlchemyError, ValueError) as error:
        print(json.dumps(_backup_problem("restore-drill", database, error), sort_keys=True))
        return EXIT_INTERNAL_ERROR
    print(proved.summary_line())
    return EXIT_OK


def _backup_problem(command: str, database: Path, error: BaseException) -> dict[str, object]:
    """Build the refusal a failed backup or drill prints instead of a summary line.

    Args:
        command: The step that failed, `backup` or `restore-drill`.
        database: Database the caller named, so the message points at the input rather than a row.
        error: The failure that stopped the step.

    Returns:
        One JSON object naming the command, the database and the failure class, and nothing else. A
        driver message can quote a statement and its parameters and a validation message can quote a
        stored identifier, so no exception text is repeated; the class name says which step failed
        without carrying a value.
    """
    return {
        "command": command,
        "problems": [
            f"the {command} could not complete against {database}: {type(error).__name__}, so no "
            "unverified copy was published"
        ],
        "status": "incomplete",
    }


def _retention_problem(database: Path, error: BaseException) -> str:
    """Name a refused retention run without quoting any stored value.

    Args:
        database: Database the caller named, so the message points at the input rather than at a
            row.
        error: The failure that stopped the run.

    Returns:
        One sentence naming the database and the failure class only. A driver message can quote a
        statement and its parameters, and even a validation message can quote a stored identifier,
        so no exception text is repeated here: the runtime already refuses an invalid command line
        before this point, so an operator loses nothing a class name does not say.
    """
    return (
        f"the retention purge could not complete against {database}: {type(error).__name__}, so "
        "nothing further was purged"
    )


@dataclass(frozen=True, slots=True)
class _OptimizePromptsOptions:
    """The flags one `optimize-prompts` invocation carries.

    Attributes:
        budget_usd: Spend ceiling the command line gave as an exact decimal, or `None` when it
            omitted the flag and the owner's default applies.
        report_path: File the report is written to.
        decision: One paragraph recording the promotion decision.
        cases_root: Evaluations root to read, or `None` for this checkout's.
        database: Database holding the shared ledger for a live run, or `None` for the configured
            `ROLEWARD_DB_PATH`.
        baseline_label: Variant label to compare against, or `None` for the manifest's first.
        candidate_labels: Variant labels to evaluate, empty for every other manifest variant.
        promote_label: Candidate label the run promotes, or `None` to promote nothing.
        live: Whether the run calls the configured provider and reads the shared ledger.
    """

    budget_usd: Decimal | None
    report_path: Path
    decision: str
    cases_root: Path | None
    database: Path | None
    baseline_label: str | None
    candidate_labels: tuple[str, ...]
    promote_label: str | None
    live: bool


def _optimize_prompts(options: _OptimizePromptsOptions) -> int:
    """Run the `optimize-prompts` subcommand, write its report and print one summary line.

    Args:
        options: The command's flags.

    Returns:
        `0` when the pass scored and wrote its report, `EXIT_LIVE_UNSUCCESSFUL` when a budget, a
        configuration or an argument refusal stopped it before writing one, and `EXIT_STALE` when a
        live run finds the database at a revision this code is not at.

    Notes:
        Nothing this command prints carries a key, a prompt, a response or a case input text: the
        summary holds variant labels, integer case counts and integer micro-USD, and the report is
        the contract model's own fields.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    logger = logging.getLogger(DEV_LOGGER)
    try:
        requested_micro_usd = _requested_budget_micro_usd(options.budget_usd)
        case_set = load_case_set(options.cases_root)
        baseline, candidates = _selected_variants(
            case_set, options.baseline_label, options.candidate_labels
        )
        decision = _promotion_decision(case_set, options.promote_label, options.decision)
        logger.info(
            "optimize_prompts.start mode=%s variants=%d cases=%d requested_micro_usd=%d",
            "live" if options.live else "scripted",
            len(candidates) + 1,
            len(case_set.cases),
            requested_micro_usd,
        )
        if options.live:
            return _live_optimization(
                options, case_set, baseline, candidates, decision, requested_micro_usd
            )
        return _scripted_optimization(
            options, case_set, baseline, candidates, decision, requested_micro_usd
        )
    except BudgetRefusedFailure as refusal:
        logger.error("optimize_prompts.refused code=%s", refusal.code.value)
        return EXIT_LIVE_UNSUCCESSFUL
    except RolewardError as failure:
        # A provider or policy failure mid-pass stops the run: the closed code is reported and the
        # safety message carries no content, so no report is written from an incomplete comparison.
        logger.error("optimize_prompts.failed code=%s", failure.code.value)
        return EXIT_LIVE_UNSUCCESSFUL
    except (EvaluationSetError, ValueError) as error:
        # A malformed set or an impossible flag is a safe refusal: it names the rule, never content.
        logger.error(
            "optimize_prompts.refused code=%s reason=%s",
            ErrorCode.POLICY_REJECTED.value,
            str(error),
        )
        return EXIT_LIVE_UNSUCCESSFUL


def _selected_variants(
    case_set: optimize.CaseSet, baseline_label: str | None, candidate_labels: Sequence[str]
) -> tuple[PromptVariant, tuple[PromptVariant, ...]]:
    """Resolve the baseline and candidate variants the pass evaluates.

    Args:
        case_set: Loaded labelled set whose manifest lists the variants.
        baseline_label: Variant label to compare against, or `None` for the manifest's first.
        candidate_labels: Variant labels to evaluate, empty for every other manifest variant.

    Returns:
        The baseline variant and the candidate variants, at least one.

    Raises:
        EvaluationSetError: If a label names no manifest variant, a candidate repeats the baseline,
            or the selection leaves no candidate to compare.
    """
    baseline = case_set.variants[0] if baseline_label is None else case_set.variant(baseline_label)
    if candidate_labels:
        candidates = tuple(case_set.variant(label) for label in candidate_labels)
    else:
        candidates = tuple(
            variant for variant in case_set.variants if variant.version != baseline.version
        )
    if not candidates:
        raise EvaluationSetError(
            "the selection leaves no candidate variant, so the pass has nothing to compare"
        )
    if any(candidate.version == baseline.version for candidate in candidates):
        raise EvaluationSetError(
            "a prompt-optimisation report evaluates each prompt version once, so no candidate may "
            "repeat the baseline version"
        )
    return baseline, candidates


def _promotion_decision(
    case_set: optimize.CaseSet, promote_label: str | None, decision: str
) -> PromotionDecision:
    """Build the recorded promotion decision from the command-line flags.

    Args:
        case_set: Loaded labelled set the promoted label resolves against.
        promote_label: Candidate label the run promotes, or `None` for no promotion.
        decision: The paragraph recording why a variant was or was not promoted.

    Returns:
        The decision the report carries.

    Raises:
        EvaluationSetError: If a promoted label names no manifest variant.
    """
    promoted = None if promote_label is None else case_set.variant(promote_label)
    return PromotionDecision(promoted=promoted, decision=decision)


def _scripted_optimization(
    options: _OptimizePromptsOptions,
    case_set: optimize.CaseSet,
    baseline: PromptVariant,
    candidates: tuple[PromptVariant, ...],
    decision: PromotionDecision,
    requested_micro_usd: int,
) -> int:
    """Score the variants against the set's recorded responses with an in-process ledger.

    Args:
        options: The command's flags.
        case_set: Loaded labelled set.
        baseline: Variant the run compares against.
        candidates: Variants the run evaluates.
        decision: The promotion decision the report records.
        requested_micro_usd: The amount the command line asked for, or the owner's default.

    Returns:
        `0` when the report was written; a budget refusal propagates to the caller's handler.

    Raises:
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the pass's envelope exceeds the admitted
            amount.
    """
    # An offline pass has no shared balance to respect: a recorded response costs nothing, so the
    # in-process ledger's delta is the conservative per-call ceiling the guard charges, and the
    # owner's default is admitted whole.
    admitted = admitted_budget_micro_usd(
        requested_micro_usd=requested_micro_usd,
        remaining_micro_usd=None,
        explicit=options.budget_usd is not None,
    )
    request = OptimizationRequest(
        cases=case_set,
        baseline=baseline,
        candidates=candidates,
        decision=decision,
        cap_micro_usd=admitted,
    )
    run = run_optimization(
        request,
        gateway_for=lambda variant, _guard: ReplayGateway(case_set, prompt_version=variant.version),
        ledger=MemorySpendLedger(),
        scope=Scope(owner_id=EVALUATION_OWNER, journey_id=None),
        model=EVALUATION_MODEL,
    )
    return _finish_optimization(
        run, options.report_path, mode="scripted", admitted_micro_usd=admitted
    )


def _live_optimization(
    options: _OptimizePromptsOptions,
    case_set: optimize.CaseSet,
    baseline: PromptVariant,
    candidates: tuple[PromptVariant, ...],
    decision: PromotionDecision,
    requested_micro_usd: int,
) -> int:
    """Score the variants against the configured provider under the shared spend ledger.

    Args:
        options: The command's flags.
        case_set: Loaded labelled set.
        baseline: Variant the run compares against.
        candidates: Variants the run evaluates.
        decision: The promotion decision the report records.
        requested_micro_usd: The amount the command line asked for, or the owner's default.

    Returns:
        `0` when the report was written, `EXIT_STALE` when the database is at another revision, and
        `EXIT_LIVE_UNSUCCESSFUL` when the configuration refuses the pass.

    Raises:
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when an explicit amount exceeds the ledger's
            remaining balance, or when the pass cannot fit what remains.

    Notes:
        The command refuses to start without a live credential, so a live pass can never silently
        fall back to fixture responses or to another endpoint.
    """
    try:
        settings = load_settings()
    except SettingsError as error:
        # The settings message names settings, never a configured value, so it is safe to log.
        logging.getLogger(DEV_LOGGER).error("optimize_prompts.configuration problem=%s", str(error))
        return EXIT_LIVE_UNSUCCESSFUL
    logger = logging.getLogger(DEV_LOGGER)
    if settings.llm_mode is not LlmMode.LIVE:
        logger.error(
            "optimize_prompts.refused code=%s reason=fixture_mode", ErrorCode.POLICY_REJECTED.value
        )
        return EXIT_LIVE_UNSUCCESSFUL
    if not settings.llm_api_key.get_secret_value().strip():
        logger.error(
            "optimize_prompts.refused code=%s reason=no_credential",
            ErrorCode.POLICY_REJECTED.value,
        )
        return EXIT_LIVE_UNSUCCESSFUL
    database_path = database_path_from_env() if options.database is None else options.database
    check, _ = _migration_check(database_path)
    if check.problems:
        logger.error("optimize_prompts.migration problems=%s", "; ".join(check.problems))
        return EXIT_STALE
    variants = (baseline, *candidates)
    engine = create_sqlite_engine(database_path)
    try:
        ledger = SqliteSpendLedger(engine)
        scope = Scope(owner_id=EVALUATION_OWNER, journey_id=None)
        cap_micro_usd, admitted, remaining = _live_cap(
            ledger,
            scope,
            settings.llm_model,
            requested_micro_usd,
            explicit=options.budget_usd is not None,
        )
        logger.info(
            "optimize_prompts.budget requested_micro_usd=%d admitted_micro_usd=%d "
            "remaining_micro_usd=%d cap_micro_usd=%d",
            requested_micro_usd,
            admitted,
            remaining,
            cap_micro_usd,
        )
        request = OptimizationRequest(
            cases=case_set,
            baseline=baseline,
            candidates=candidates,
            decision=decision,
            cap_micro_usd=cap_micro_usd,
            # A probe is real spend the adapter returns in aggregate, so the reservation must cover
            # one probe per variant on top of every scored case.
            reserve_calls=SMOKE_PROBE_CALLS * len(variants),
        )
        gateways = _LiveGatewayFactory(settings)
        try:
            run = run_optimization(
                request,
                gateway_for=gateways.__call__,
                ledger=ledger,
                scope=scope,
                model=settings.llm_model,
                opening=OPENING_BALANCE,
                prepare_run=lambda: _prepare_optimization_run(engine, scope, request.run_id),
            )
        finally:
            gateways.close()
    finally:
        engine.dispose()
    return _finish_optimization(run, options.report_path, mode="live", admitted_micro_usd=admitted)


def _prepare_optimization_run(engine: Engine, scope: Scope, run_id: RunId) -> None:
    """Seed the owner and operation-run rows a live pass's spend rows reference.

    Args:
        engine: Migrated SQLite engine holding the ledger.
        scope: Owner the pass is scoped to.
        run_id: Operation run the spend rows name.

    Returns:
        None. The rows are seeded only after the reservation succeeded, so a refused pass writes
        nothing at all (LIVE.02's rule).
    """
    ensure_ledger_run(
        engine,
        scope=scope,
        run_id=run_id,
        operation=OPTIMIZE_OPERATION,
        started_at=utc_now(),
    )


def _requested_budget_micro_usd(budget_usd: Decimal | None) -> int:
    """Return the amount the command line asked for, or the owner's $5 default.

    Args:
        budget_usd: Exact decimal the command line gave, or `None` when the flag was omitted.

    Returns:
        The requested amount in integer micro-USD: the owner's default
        `OPTIMIZATION_BUDGET_DEFAULT_MICRO_USD` when no flag was given, otherwise the flag's value
        converted once.

    Raises:
        ValueError: If the explicit amount is not a positive finite decimal that fits six decimal
            places.
    """
    if budget_usd is None:
        return OPTIMIZATION_BUDGET_DEFAULT_MICRO_USD
    return micro_usd_from_usd(budget_usd)


def _live_cap(
    ledger: SqliteSpendLedger, scope: Scope, model: str, requested_micro_usd: int, *, explicit: bool
) -> tuple[int, int, int]:
    """Compute a live pass's cumulative spend ceiling, admitted amount and remaining balance.

    Args:
        ledger: The shared spend ledger.
        scope: Owner the ledger is read for.
        model: Provider model identifier the guard records.
        requested_micro_usd: The amount the command line asked for, or the owner's default.
        explicit: Whether the command line stated the amount.

    Returns:
        The cumulative ceiling (`ledger spend at start + admitted amount`), the admitted amount and
        the ledger's remaining balance, all in integer micro-USD.

    Raises:
        BudgetRefusedFailure: With `BUDGET_EXCEEDED` when the ledger's recorded spend already
            exceeds the owner's cap, or when an explicit amount exceeds the remaining balance.
    """
    ceiling = CallCeiling(
        context_tokens=optimize.EVALUATION_LIMITS.max_context_tokens,
        output_tokens=optimize.EVALUATION_LIMITS.max_output_tokens,
        calls=1,
    )
    # One read of the ledger decides the admitted amount; the guard the pass builds re-reads the
    # balance before every call, so this figure is a ceiling rather than a cached balance.
    probe = LiveBudgetGuard(
        ledger=ledger,
        scope=scope,
        model=model,
        cap_micro_usd=LIVE_BUDGET_CAP_MICRO_USD,
        ceiling=ceiling,
        opening=OPENING_BALANCE,
    )
    account = probe.account()
    if account.over_cap:
        raise BudgetRefusedFailure(
            limit_micro_usd=account.cap_micro_usd,
            spent_micro_usd=account.spent_micro_usd,
            estimate_micro_usd=ceiling.per_call_micro_usd,
        )
    admitted = admitted_budget_micro_usd(
        requested_micro_usd=requested_micro_usd,
        remaining_micro_usd=account.remaining_micro_usd,
        explicit=explicit,
    )
    return account.spent_micro_usd + admitted, admitted, account.remaining_micro_usd


class _LiveGatewayFactory:
    """Build one LIVE.01 gateway per variant and record the capability probe's own spend.

    The harness records the usage of every scored generation, so a gateway built here must not
    notify a listener of its own. The probe is different: it is real spend the adapter returns in
    aggregate and never notifies, so this factory records it once, exactly as `live-smoke` does.

    Attributes:
        The validated live settings and the gateways built so far are constructor and instance
        facts; the credential is only ever handed to the adapter.
    """

    def __init__(self, settings: Settings) -> None:
        """Bind the factory to the validated live settings.

        Args:
            settings: Server settings already proven to be in live mode with a credential.
        """
        self._settings = settings
        self._gateways: list[LiveGateway] = []

    def __call__(self, variant: PromptVariant, guard: LiveBudgetGuard) -> LiveGateway:
        """Build one live gateway for a variant, probe once and record the probe's usage.

        Args:
            variant: Variant whose prompt version the gateway pins.
            guard: The pass's reserved guard, which checks the ledger before the probe.

        Returns:
            A probed gateway that answers every case of this variant.

        Raises:
            LiveProviderError: When the provider cannot be probed, so the pass stops before scoring
                a case against a mismatch (ADR-013 decision 1).
            RolewardError: A budget refusal from the guard before the probe.
        """
        gateway = LiveGateway(
            base_url=self._settings.llm_base_url,
            model=self._settings.llm_model,
            api_key=self._settings.llm_api_key,
            timeout_seconds=self._settings.llm_timeout_seconds,
            max_retries=self._settings.llm_max_retries,
            prompts_root=PROMPTS_ROOT,
            prompt_version=variant.version,
            before_call=guard.before_call,
        )
        self._gateways.append(gateway)
        # The probe is real spend: the ledger is checked first and the aggregate recorded once.
        guard.before_call()
        probe = gateway.probe()
        guard.record_usage(
            input_tokens=probe.usage.input_tokens,
            output_tokens=probe.usage.output_tokens,
            reported_cost=probe.usage.cost,
        )
        return gateway

    def close(self) -> None:
        """Close every gateway this factory built, releasing each provider connection."""
        for gateway in self._gateways:
            gateway.close()
        self._gateways.clear()


def _finish_optimization(
    run: OptimizationRun, report_path: Path, *, mode: str, admitted_micro_usd: int
) -> int:
    """Write the contract report and print the command's one content-free summary line.

    Args:
        run: The scored pass.
        report_path: File the report is written to.
        mode: `scripted` or `live`, so the summary says how the responses were obtained.
        admitted_micro_usd: The amount the pass was admitted to spend, in integer micro-USD.

    Returns:
        `0`; the caller owns the process's success code.
    """
    _write_optimization_report(run.report, report_path)
    print(
        json.dumps(
            _optimization_summary(
                run, report_path, mode=mode, admitted_micro_usd=admitted_micro_usd
            ),
            sort_keys=True,
        )
    )
    return 0


def _write_optimization_report(report: PromptOptimizationReport, path: Path) -> None:
    """Write one `PromptOptimizationReport` as canonical JSON evidence.

    Args:
        report: The validated contract report.
        path: Destination file; its parent directory is created.

    Returns:
        None. The file is UTF-8 with sorted keys and exactly one trailing newline, so two runs with
        the same figures produce the same bytes.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _optimization_summary(
    run: OptimizationRun, report_path: Path, *, mode: str, admitted_micro_usd: int
) -> dict[str, object]:
    """Render the command's summary as the JSON object it prints.

    Args:
        run: The scored pass.
        report_path: File the report was written to.
        mode: `scripted` or `live`.
        admitted_micro_usd: The amount the pass was admitted to spend, in integer micro-USD.

    Returns:
        Variant labels, integer case counts, per-scorer counts and integer micro-USD figures. No
        prompt text, response text, case input, credential or endpoint is present.
    """
    scorers: dict[str, dict[str, int]] = {}
    for outcome in run.outcomes:
        for score in outcome.scores:
            counts = scorers.setdefault(score.scorer.value, {"cases": 0, "passed": 0})
            counts["cases"] += 1
            counts["passed"] += 1 if score.passed else 0
    budget = run.report.budget
    return {
        "budget": {
            "admitted_micro_usd": admitted_micro_usd,
            "cap_micro_usd": budget.cap_micro_usd,
            "remaining_micro_usd": budget.remaining_micro_usd,
            "spent_micro_usd": budget.spent_micro_usd,
        },
        "case_counts": dict(run.case_counts),
        "command": "optimize-prompts",
        "mode": mode,
        "promoted": None if run.report.promoted is None else run.report.promoted.label,
        "report": str(report_path),
        "scorers": scorers,
        "status": "scored",
        "variants": [
            {
                "cases": outcome.result.cases,
                "label": outcome.variant.label,
                "passed": outcome.result.passed,
                "spend_micro_usd": outcome.result.spend_micro_usd,
                "version": outcome.variant.version,
            }
            for outcome in run.outcomes
        ],
    }


def _command_arguments(argv: Sequence[str] | None, command: str) -> list[str]:
    """Return the arguments that follow one subcommand's name.

    Args:
        argv: Arguments this process was called with, or `None` to read `sys.argv[1:]`.
        command: Subcommand whose options are wanted.

    Returns:
        Everything after the first occurrence of `command`. The benchmark registers its options on
        this parser so one function defines them, and parses them itself, so the dispatch hands it
        the same argument vector rather than translating a namespace into a request.
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        index = arguments.index(command)
    except ValueError:
        # argparse already matched the subcommand, so this branch is unreachable in practice.
        return arguments
    return arguments[index + 1 :]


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
    if arguments.command == "benchmark-inference":
        return benchmark_inference.main(_command_arguments(argv, "benchmark-inference"))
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
    if arguments.command == "probe-provider":
        return probe_provider(cast("Path", arguments.db))
    if arguments.command == "optimize-prompts":
        return _optimize_prompts(
            _OptimizePromptsOptions(
                budget_usd=cast("Decimal | None", arguments.budget_usd),
                report_path=cast("Path", arguments.report),
                decision=cast("str", arguments.decision),
                cases_root=cast("Path | None", arguments.cases_root),
                database=cast("Path | None", arguments.db),
                baseline_label=cast("str | None", arguments.baseline),
                candidate_labels=tuple(cast("list[str] | None", arguments.candidate) or ()),
                promote_label=cast("str | None", arguments.promote),
                live=bool(arguments.live),
            )
        )
    if arguments.command == "purge-retention":
        return _purge_retention(
            cast("Path", arguments.db),
            cast("Path | None", arguments.storage),
            cast("Path | None", arguments.backup_dir),
            cast("datetime | None", arguments.now),
            dry_run=bool(arguments.dry_run),
        )
    if arguments.command == "backup":
        return _backup(
            cast("Path", arguments.db),
            cast("Path | None", arguments.backup_dir),
            cast("datetime | None", arguments.now),
            drill=bool(arguments.restore_drill),
        )
    # `required=True` on the subparsers means no other command can reach this branch.
    raise AssertionError(f"unhandled developer command {arguments.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
