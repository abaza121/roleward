"""Entry-point tests: the server wiring, the construct-only check and import-time freedom.

The module under test is `roleward.api.__main__`, the only place that turns the application
factory into a running process. Four properties are proved here, each without binding a socket.

* **The factory wiring answers.** `build_application()` returns a FastAPI application whose
  `/healthz` answers 200 through `TestClient`, and constructing it creates neither the configured
  database nor its directory.
* **`--check` is inert.** It reports the constructed application, returns `0` and never reaches
  uvicorn, which is what makes it safe in CI.
* **A serve start passes the requested address and the access-log decision.** A monkeypatched
  `uvicorn.run` records the application, host, port, `access_log=False` and a non-empty log level;
  a rejected port exits through argparse with status 2 before any of that happens.
* **Importing the module is not a startup event.** A subprocess imports the module with a
  configuration that makes `load_settings()` fail, so a passing import proves that no settings were
  read; the probe also reports that no module-level application was constructed.

Every test runs with `ROLEWARD_*` variables removed and in an empty working directory, so a
developer's `.env` cannot decide an expected result. No test in this module binds a port: uvicorn is
replaced by a recorder and the TestClient speaks ASGI in process.
"""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

import roleward.api.__main__ as entry
from roleward.api.settings import ENV_PREFIX

#: Configuration that makes `load_settings()` raise: live mode without an endpoint or a model.
#: Importing the module under it therefore proves the import read no settings.
FIXTURE_BREAKING_ENVIRONMENT: Final[dict[str, str]] = {
    f"{ENV_PREFIX}LLM_MODE": "live",
    f"{ENV_PREFIX}LLM_BASE_URL": "",
    f"{ENV_PREFIX}LLM_MODEL": "",
}

#: Probe run in a subprocess: import the entry point, then report what the import produced. The
#: first line is the absence of a module-level application; the other two are the public callables.
IMPORT_PROBE: Final[str] = """
import roleward.api.__main__ as entry

print("app" if hasattr(entry, "app") else "no-module-level-app")
print(callable(entry.build_application))
print(callable(entry.main))
"""


class RunRecorder:
    """Stand-in for `uvicorn.run` that records a serve request instead of binding a socket.

    Attributes:
        calls: One mapping per invocation, holding the application under `application` and the
            keyword options uvicorn was given beside it.
    """

    def __init__(self) -> None:
        """Start with no recorded invocation."""
        self.calls: list[dict[str, object]] = []

    def __call__(self, application: object, **options: object) -> None:
        """Record one `uvicorn.run(application, **options)` call.

        Args:
            application: The ASGI application the entry point asked to serve.
            **options: The keyword options the entry point passed to uvicorn.
        """
        self.calls.append({"application": application, **options})


@pytest.fixture
def empty_configuration(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    """Run one test in an empty directory with no inherited Roleward setting.

    Args:
        monkeypatch: pytest patcher; the environment and working directory are restored afterwards.
        tmp_path: Empty directory the test runs in, so no `.env` file is found.

    Yields:
        The empty working directory, which is also where the default database path resolves.
    """
    for name in tuple(os.environ):
        if name.startswith(ENV_PREFIX):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    yield tmp_path


def _typed_client(application: FastAPI) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        application: Application the client should speak to in process.

    Returns:
        The test client, typed through the httpx base its response members come from, so strict
        pyright can type a returned status and JSON document.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install: the
        client falls back to the pinned `httpx` at runtime. The cast restores that base without
        wrapping, copying or otherwise changing the client.
    """
    return cast("httpx.Client", TestClient(application))


def test_build_application_answers_health_without_opening_a_database(
    empty_configuration: Path,
) -> None:
    """`build_application()` composes an application whose `/healthz` answers with no database."""
    application = entry.build_application()

    assert isinstance(application, FastAPI)
    response = _typed_client(application).get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"schema_version": 1, "status": "ok"}
    # The default configuration names `data/roleward.sqlite3` under this working directory, so an
    # absent directory is the proof that building and probing it opened nothing.
    assert not (empty_configuration / "data").exists()


def test_check_reports_the_application_without_starting_a_server(
    empty_configuration: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--check` returns 0, prints the one confirmation line and never reaches uvicorn."""
    del empty_configuration
    recorder = RunRecorder()
    monkeypatch.setattr(uvicorn, "run", recorder)

    status = entry.main(["--check"])

    assert status == 0
    assert recorder.calls == []
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.splitlines() == [entry.CHECK_MESSAGE]
    assert "application" in entry.CHECK_MESSAGE


def test_main_serves_the_application_on_the_requested_address(
    empty_configuration: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A serve start hands the requested host and port to uvicorn and disables its access log."""
    del empty_configuration
    recorder = RunRecorder()
    monkeypatch.setattr(uvicorn, "run", recorder)

    status = entry.main(["--port", "8123", "--host", "127.0.0.1"])

    assert status == 0
    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    assert isinstance(call["application"], FastAPI)
    assert call["host"] == "127.0.0.1"
    assert call["port"] == 8123
    # The application logs a redacted record that omits the query string; uvicorn's default access
    # line would duplicate it and print the full target, so its access log must stay off.
    assert call["access_log"] is False
    assert call["log_level"] == "info"


@pytest.mark.parametrize("port", ["0", "65536", "abc"])
def test_an_unusable_port_is_refused_before_any_server_starts(
    port: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A port outside 1-65535 or not a number exits through argparse and starts nothing."""
    recorder = RunRecorder()
    monkeypatch.setattr(uvicorn, "run", recorder)

    with pytest.raises(SystemExit) as raised:
        entry.main(["--port", port])

    assert raised.value.code == 2
    assert recorder.calls == []
    assert "port" in capsys.readouterr().err.lower()


def test_help_documents_the_bind_address_and_the_construct_only_check(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--help` lists both bind options and `--check` without constructing an application."""
    with pytest.raises(SystemExit) as raised:
        entry.main(["--help"])

    assert raised.value.code == 0
    help_text = capsys.readouterr().out
    for option in ("--host", "--port", "--check"):
        assert option in help_text


def test_importing_the_entry_point_reads_no_environment_and_builds_no_application(
    tmp_path: Path,
) -> None:
    """Importing the module reads no settings and constructs no application, in a fresh process."""
    assert not hasattr(entry, "app")
    assert callable(entry.build_application)

    environment = {
        name: value for name, value in os.environ.items() if not name.startswith(ENV_PREFIX)
    }
    environment.update(FIXTURE_BREAKING_ENVIRONMENT)

    completed = subprocess.run(
        [sys.executable, "-c", IMPORT_PROBE],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
    )

    # A settings read at import time would fail under this environment, so a clean exit is the
    # proof that the import read none; the probe also reports the absent module-level application.
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["no-module-level-app", "True", "True"]
    assert not (tmp_path / "data").exists()
