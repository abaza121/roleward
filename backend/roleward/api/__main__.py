"""Package entry point: serve the API for local development on a loopback address.

`cd backend && uv run python -m roleward.api` starts this service. It is a local development
server, not a production deployment: there is no TLS, one process serves the application, and
nothing stands in front of it as a reverse proxy. Production authentication and hosting are still
open decisions.

Three runner rules are deliberate.

* **No migration and no database creation.** A start builds the application and nothing else.
  Migrations stay the explicit `alembic upgrade head` step the architecture requires, so a process
  that starts against an unmigrated database still answers `/healthz`, and a developer meets schema
  drift as a request failure rather than as a silent schema change at startup.
* **uvicorn's own access log is off.** `roleward.api.middleware` already writes one redacted access
  record per request and deliberately never reads the query string. uvicorn's default access line
  would duplicate that record and print the full request target, including any token a caller put
  in a query string.
* **`--check` builds and stops.** It constructs the application from the configured settings,
  prints one line and exits `0` without binding a socket, so a CI job can prove the wiring without
  opening a port.

Neither `build_application` nor `main` runs at import time: importing this module reads no
environment variable and constructs no application, which is what keeps `python -m roleward.api`
itself the only thing that reads settings.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from typing import Final, cast

import uvicorn
from fastapi import FastAPI

from roleward.api.app import create_app
from roleward.api.settings import load_settings

#: Loopback default: the browser proxy in `frontend/vite.config.ts` targets this address.
DEFAULT_HOST: Final[str] = "127.0.0.1"

#: Default port, matching the Vite proxy target and `.env.example`.
DEFAULT_PORT: Final[int] = 8000

#: Smallest accepted TCP port. Port 0 would ask the kernel for an ephemeral port, which a developer
#: cannot predict and the Vite proxy does not follow, so it is refused rather than served.
MIN_PORT: Final[int] = 1

#: Largest accepted TCP port.
MAX_PORT: Final[int] = 65535

#: The one line `--check` prints. It names no path, host or setting, so it is safe in a CI log.
CHECK_MESSAGE: Final[str] = (
    "Roleward API application constructed from the configured settings; no server was started"
)


def build_application() -> FastAPI:
    """Build the servable application from the process configuration.

    Returns:
        The application `create_app` composed from the settings `load_settings` read. Building it
        opens no database connection, creates no file or directory and contacts no provider.

    Raises:
        roleward.api.settings.SettingsError: If the configured settings cannot start a process. The
            message names the setting and never restates a configured value.
    """
    return create_app(load_settings())


def _port(value: str) -> int:
    """Parse and bound one `--port` argument.

    Args:
        value: The raw command-line value.

    Returns:
        The port as an integer in `MIN_PORT` to `MAX_PORT`.

    Raises:
        argparse.ArgumentTypeError: When the value is not a whole number or is outside the range.
            argparse turns it into a usage message and exit status 2.
    """
    try:
        port = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"port must be a whole number, not {value!r}") from None
    if not MIN_PORT <= port <= MAX_PORT:
        raise argparse.ArgumentTypeError(
            f"port must be between {MIN_PORT} and {MAX_PORT}, not {port}"
        )
    return port


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser for the local server.

    Returns:
        Parser documenting the bind address and the construct-only check.
    """
    parser = argparse.ArgumentParser(
        prog="python -m roleward.api",
        description=(
            "Serve the Roleward API for local development on a loopback address. The database must "
            "already be migrated; this command runs no migration."
        ),
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        metavar="HOST",
        help=f"interface to bind; defaults to the loopback address {DEFAULT_HOST}",
    )
    parser.add_argument(
        "--port",
        default=DEFAULT_PORT,
        type=_port,
        metavar="PORT",
        help=f"TCP port to bind, 1-65535; defaults to {DEFAULT_PORT}",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="construct the application from the configured settings and exit without binding",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Construct the application and either report it or serve it.

    Args:
        argv: Arguments after the module name, or `None` to read `sys.argv[1:]`.

    Returns:
        `0` after a successful `--check`, and `0` if uvicorn returns after serving.

    Raises:
        SystemExit: For an invalid command line, including `--help`; argparse raises it before this
            function returns, with status 2 for a rejected option and 0 for help.
        roleward.api.settings.SettingsError: If the settings cannot start a process.
    """
    arguments = _build_parser().parse_args(argv)
    application = build_application()
    if bool(arguments.check):
        # The one permitted print: the CLI's own machine-readable confirmation, naming no setting.
        print(CHECK_MESSAGE)
        return 0
    # `access_log=False` is a security and de-duplication decision, not a verbosity preference: the
    # application's own middleware logs the path and status with a redacted record, while uvicorn's
    # default line repeats it and includes the query string a token could travel in.
    uvicorn.run(
        application,
        host=cast("str", arguments.host),
        port=cast("int", arguments.port),
        log_level="info",
        access_log=False,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
