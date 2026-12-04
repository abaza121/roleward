"""Developer command line for Roleward build artefacts.

Usage:
    uv run python -m roleward.dev export-schemas [--check]

`export-schemas` regenerates `roleward/engine/contracts/schema/v1/` from the authoritative manifest;
`--check` writes nothing and exits non-zero when a committed file is missing, stale or unexpected.
This is developer tooling only: it is not a learner interface and it never contacts a provider.
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Sequence

from roleward.engine.contracts import schema_manifest

#: Exit code `--check` returns when the committed schema set is stale; a shell gate reads it.
EXIT_STALE = 1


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


def main(argv: Sequence[str] | None = None) -> int:
    """Run one developer command and return its process exit code.

    Args:
        argv: Arguments after the module name, or `None` to read `sys.argv[1:]`.

    Returns:
        `0` on success, `EXIT_STALE` when `--check` finds drift, or argparse's own exit status for
        an invalid command line (argparse raises `SystemExit` before this function returns).
    """
    arguments = _build_parser().parse_args(argv)
    if arguments.command == "export-schemas":
        return _export_schemas(check=bool(arguments.check))
    # `required=True` on the subparsers means no other command can reach this branch.
    raise AssertionError(f"unhandled developer command {arguments.command!r}")


if __name__ == "__main__":
    raise SystemExit(main())
