"""Committed OpenAPI document tests: determinism, the failure envelope and the no-secret gate.

Plan section 8 commits `backend/openapi.json` and treats a stale document as a client that no longer
matches the server. This module proves four things: the committed file is byte-identical to a fresh
export, the export is deterministic (sorted keys, two-space indent, one trailing newline, fixed
settings), the document publishes the failure envelope F1 defined without publishing any
secret-bearing schema or value, and `export-openapi --check` exits non-zero on drift instead of
rewriting anything.

The secret test plants a synthetic credential in the process environment and then exports twice —
once with the fixed settings the command uses, once from settings that actually carry a live
provider key — so a route, a schema or a description that started serialising configuration fails
here rather than shipping. It reads the committed file too: a hand-edited document is caught even
when no code changed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import pytest

from roleward.api.app import create_app
from roleward.api.settings import Settings
from roleward.dev import cli

#: Synthetic credential planted in the environment and in a live-mode settings object.
SECRET: Final[str] = "sk-live-openapi-do-not-publish-0001"

#: Field names that would mean a secret-bearing schema reached the document.
FORBIDDEN_FIELD_NAMES: Final[tuple[str, ...]] = (
    "api_key",
    "llm_api_key",
    "llm_base_url",
    "base_url",
    "provider_key",
    "SecretStr",
)

#: The committed document every test compares against.
COMMITTED: Final[Path] = cli.OPENAPI_PATH


def _settings(**overrides: object) -> Settings:
    """Build settings that read no `.env` file and touch no shared path.

    Args:
        **overrides: Field values that replace the fixture-mode defaults.

    Returns:
        Validated settings for one test.
    """
    values: dict[str, object] = {
        "env": "dev",
        "llm_mode": "fixture",
        "db_path": Path("data") / "absent.sqlite3",
        "storage_path": Path("data") / "absent-private",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def test_the_committed_document_is_exactly_a_fresh_export() -> None:
    """The committed file is what `export-openapi` writes today, not an older revision of it."""
    assert COMMITTED.is_file(), f"the committed document is missing at {COMMITTED}"
    assert cli.openapi_drift() == ()


def test_the_committed_document_uses_the_canonical_rendering() -> None:
    """Sorted keys, two-space indent, UTF-8 and exactly one trailing newline."""
    text = COMMITTED.read_text(encoding="utf-8")
    document = json.loads(text)

    assert text == json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_the_export_is_deterministic_across_calls() -> None:
    """Two exports in one process produce the same bytes and depend on no ambient setting."""
    assert cli.render_openapi() == cli.render_openapi()


def test_the_document_publishes_the_failure_envelope_on_the_fetch_route() -> None:
    """A non-2xx dev response is documented as F1's envelope, not FastAPI's `detail` body."""
    document = json.loads(COMMITTED.read_text(encoding="utf-8"))
    schemas = document["components"]["schemas"]
    response = document["paths"]["/api/v1/dev/fixtures/{scenario_id}"]["get"]["responses"]

    assert schemas["FailureEnvelope"]["properties"]["status"]["const"] == "failed"
    assert schemas["FailureEnvelope"]["properties"]["result"]["$ref"].endswith("/OperationFailure")
    required = set(schemas["OperationFailure"]["required"])
    assert required == {"code", "message", "details", "retryable"}
    assert "NOT_FOUND" in schemas["ErrorCode"]["enum"]
    for status in ("404", "422"):
        schema = response[status]["content"]["application/json"]["schema"]
        assert schema["$ref"].endswith("/FailureEnvelope"), status
    assert "HTTPValidationError" not in schemas


def test_no_secret_bearing_schema_or_value_reaches_the_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A configured provider key, URL and model cannot appear in the document."""
    monkeypatch.setenv("ROLEWARD_LLM_API_KEY", SECRET)
    monkeypatch.setenv("ROLEWARD_LLM_BASE_URL", "https://provider.example/v1")
    monkeypatch.setenv("ROLEWARD_LLM_MODEL", "example-model")
    live_app = create_app(
        _settings(
            llm_mode="live",
            llm_base_url="https://provider.example/v1",
            llm_model="example-model",
            llm_api_key=SECRET,
        )
    )
    exported = cli.render_openapi()
    served = json.dumps(live_app.openapi(), sort_keys=True)
    committed = COMMITTED.read_text(encoding="utf-8")

    for text in (exported, served, committed):
        assert SECRET not in text
        for name in FORBIDDEN_FIELD_NAMES:
            assert name not in text, name


def test_exporting_writes_only_when_the_document_changed(tmp_path: Path) -> None:
    """A no-op export leaves an identical file untouched and a fresh one byte-exact."""
    target = tmp_path / "openapi.json"

    assert cli.write_openapi(target) is True
    assert target.read_text(encoding="utf-8") == cli.render_openapi()
    assert cli.write_openapi(target) is False


def test_drift_reports_a_missing_or_stale_document(tmp_path: Path) -> None:
    """The check names what is wrong instead of reporting a false success."""
    missing = tmp_path / "missing.json"
    stale = tmp_path / "stale.json"
    stale.write_text("{}\n", encoding="utf-8")

    assert cli.openapi_drift(missing) == ("missing missing.json",)
    assert cli.openapi_drift(stale) == ("stale stale.json",)


def test_the_check_command_succeeds_on_the_committed_document() -> None:
    """`export-openapi --check` exits 0 and writes nothing when the file is current."""
    assert cli.main(["export-openapi", "--check"]) == 0


def test_the_check_command_fails_on_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    """`export-openapi --check` exits non-zero, without writing, when the file is stale."""
    monkeypatch.setattr(cli, "openapi_drift", lambda: ("stale openapi.json",))

    assert cli.main(["export-openapi", "--check"]) == cli.EXIT_STALE
