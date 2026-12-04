"""Developer command line for Roleward build artefacts.

Usage:
    uv run python -m roleward.dev export-schemas [--check]
    uv run python -m roleward.dev check-migrations
    uv run python -m roleward.dev check-fixtures [--evaluations-root PATH]

`export-schemas` regenerates `roleward/engine/contracts/schema/v1/` from the authoritative manifest;
`--check` writes nothing and exits non-zero when a committed file is missing, stale or unexpected.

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

This is developer tooling only: it is not a learner interface, it opens no database and it never
contacts a provider.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final, cast

from roleward.dev.fixtures import check_fixtures
from roleward.engine.contracts import schema_manifest

#: Exit code a `--check`-style command returns when a committed artefact is stale.
EXIT_STALE = 1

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
    return parser


def _export_schemas(check: bool) -> int:
    """Run the `export-schemas` subcommand and print its machine-readable summary.

    Args:
        check: When true, compare instead of writing and fail on drift.

    Returns:
        `0` on success, `EXIT_STALE` when `check` finds a stale or unexpected schema file.
    """
    if check:
        problems = schema_manifest.schema_drift()
        summary = {
            "command": "export-schemas",
            "mode": "check",
            "problems": list(problems),
            "status": "stale" if problems else "clean",
        }
        print(json.dumps(summary, sort_keys=True))
        return EXIT_STALE if problems else 0
    report = schema_manifest.write_schema_set()
    summary = {
        "command": "export-schemas",
        "mode": "write",
        "removed": list(report.removed),
        "status": "exported",
        "unchanged": list(report.unchanged),
        "written": list(report.written),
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
    if arguments.command == "check-migrations":
        return _check_migrations()
    if arguments.command == "check-fixtures":
        return _check_fixtures(cast("Path | None", arguments.evaluations_root))
    # `required=True` on the subparsers means no other command can reach this branch.
    raise AssertionError(f"unhandled developer command {arguments.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
