"""Package entry point so `python -m roleward.dev` resolves to the developer CLI.

Delegates in one line: argument parsing, behaviour and the machine-readable summary all live in
`roleward.dev.cli`, so this module adds no logic of its own.
"""

from __future__ import annotations

from roleward.dev.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
