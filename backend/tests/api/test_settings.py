"""Settings tests: defaults, prefix mapping, the secret rule and fail-fast startup.

Plan section 7 makes `roleward/api/settings.py` the single typed source and gives it two hard rules
this module proves: the provider key is held in a `SecretStr` and never rendered, logged or
exported, and a live configuration without a base URL or model stops the process at startup with a
message that names the missing setting and never a configured value.

The end-to-end half of the secret rule is checked here too: an application built with a key
configured must not expose it through `/api/v1/meta`, `/healthz` or the OpenAPI document.
"""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from roleward.api.app import create_app
from roleward.api.settings import (
    DEFAULT_DB_PATH,
    DEFAULT_STORAGE_PATH,
    SETTING_NAMES,
    LlmMode,
    Settings,
    SettingsError,
    load_settings,
)

#: Synthetic credential used to prove the mask and the fail-fast messages.
SECRET = "sk-live-do-not-expose-0001"


def _clear_roleward_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every `ROLEWARD_*` setting from the process environment.

    Args:
        monkeypatch: pytest patcher that restores the environment after the test.
    """
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_defaults_match_the_plan_and_the_environment_example(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With nothing configured, the service starts in offline fixture mode."""
    _clear_roleward_environment(monkeypatch)

    settings = Settings(_env_file=None)

    assert settings.env == "dev"
    assert settings.is_dev is True
    assert settings.llm_mode is LlmMode.FIXTURE
    assert settings.llm_base_url == ""
    assert settings.llm_api_key.get_secret_value() == ""
    assert settings.llm_model == ""
    assert settings.llm_timeout_seconds == 60
    assert settings.llm_max_retries == 1
    assert settings.db_path == DEFAULT_DB_PATH
    assert settings.storage_path == DEFAULT_STORAGE_PATH


def test_every_documented_setting_is_read_through_the_roleward_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each plan section 7 variable maps to one field; nothing else reads the environment."""
    _clear_roleward_environment(monkeypatch)
    monkeypatch.setenv("ROLEWARD_ENV", "staging")
    monkeypatch.setenv("ROLEWARD_LLM_MODE", "live")
    monkeypatch.setenv("ROLEWARD_LLM_BASE_URL", "https://provider.example/v1")
    monkeypatch.setenv("ROLEWARD_LLM_API_KEY", SECRET)
    monkeypatch.setenv("ROLEWARD_LLM_MODEL", "example-model")
    monkeypatch.setenv("ROLEWARD_LLM_TIMEOUT_SECONDS", "12")
    monkeypatch.setenv("ROLEWARD_LLM_MAX_RETRIES", "3")
    monkeypatch.setenv("ROLEWARD_DB_PATH", "tmp/roleward.sqlite3")
    monkeypatch.setenv("ROLEWARD_STORAGE_PATH", "tmp/private")

    settings = Settings(_env_file=None)

    assert settings.env == "staging"
    assert settings.llm_mode is LlmMode.LIVE
    assert settings.llm_base_url == "https://provider.example/v1"
    assert settings.llm_api_key.get_secret_value() == SECRET
    assert settings.llm_model == "example-model"
    assert settings.llm_timeout_seconds == 12
    assert settings.llm_max_retries == 3
    assert settings.db_path == Path("tmp/roleward.sqlite3")
    assert settings.storage_path == Path("tmp/private")


def test_the_secret_is_masked_by_every_rendering() -> None:
    """`repr`, `str` and JSON rendering never contain the provider key."""
    settings = Settings(_env_file=None, llm_api_key=SECRET)

    assert SECRET not in repr(settings)
    assert SECRET not in str(settings)
    assert SECRET not in settings.model_dump_json()
    assert settings.model_dump(mode="json")["llm_api_key"] == "**********"
    assert SECRET not in repr(settings.model_dump())
    # The one deliberate read is available to the future live adapter alone.
    assert settings.llm_api_key.get_secret_value() == SECRET


def test_live_mode_without_a_base_url_or_model_fails_fast_with_a_safe_message() -> None:
    """Live mode needs its endpoint facts and names them without echoing any value."""
    with pytest.raises(SettingsError) as raised:
        Settings(_env_file=None, llm_mode="live", llm_api_key=SECRET)

    message = str(raised.value)
    assert "ROLEWARD_LLM_BASE_URL" in message
    assert "ROLEWARD_LLM_MODEL" in message
    assert "fixture" in message
    assert SECRET not in message


def test_live_mode_without_a_model_names_the_missing_model_only() -> None:
    """A configured base URL is not restated when the model is the setting that is missing."""
    with pytest.raises(SettingsError) as raised:
        Settings(
            _env_file=None,
            llm_mode="live",
            llm_base_url="https://provider.example/v1",
            llm_api_key=SECRET,
        )

    message = str(raised.value)
    assert "ROLEWARD_LLM_MODEL" in message
    assert "ROLEWARD_LLM_BASE_URL" not in message
    assert "provider.example" not in message
    assert SECRET not in message


def test_live_mode_with_a_base_url_and_model_is_accepted() -> None:
    """A complete live configuration validates and keeps the closed mode value."""
    settings = Settings(
        _env_file=None,
        llm_mode="live",
        llm_base_url="https://provider.example/v1",
        llm_model="example-model",
        llm_api_key=SECRET,
    )

    assert settings.llm_mode is LlmMode.LIVE
    assert settings.llm_model == "example-model"


def test_load_settings_reports_live_mode_failure_without_the_environment_values(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The startup seam turns the environment into a safe failure, as a process start sees it."""
    _clear_roleward_environment(monkeypatch)
    monkeypatch.setenv("ROLEWARD_LLM_MODE", "live")
    monkeypatch.setenv("ROLEWARD_LLM_API_KEY", SECRET)

    with pytest.raises(SettingsError) as raised:
        load_settings(env_file=None)

    message = str(raised.value)
    assert "ROLEWARD_LLM_BASE_URL" in message
    assert "ROLEWARD_LLM_MODEL" in message
    assert SECRET not in message


def test_a_base_url_with_embedded_credentials_is_refused_without_echoing_it() -> None:
    """A URL that hides a credential in its user-information is rejected and not restated."""
    with pytest.raises(SettingsError) as raised:
        Settings(
            _env_file=None,
            llm_base_url="ftp://operator:hunter2@provider.example/v1",
        )

    message = str(raised.value)
    assert "ROLEWARD_LLM_BASE_URL" in message
    assert "hunter2" not in message
    assert "provider.example" not in message


def test_a_field_failure_is_reduced_to_the_rejected_setting_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`load_settings` never formats pydantic's error, which would print the submitted input."""
    _clear_roleward_environment(monkeypatch)
    monkeypatch.setenv("ROLEWARD_LLM_TIMEOUT_SECONDS", "sixty")
    monkeypatch.setenv("ROLEWARD_LLM_API_KEY", SECRET)

    with pytest.raises(SettingsError) as raised:
        load_settings(env_file=None)

    message = str(raised.value)
    assert "ROLEWARD_LLM_TIMEOUT_SECONDS" in message
    assert "sixty" not in message
    assert SECRET not in message


def test_settings_are_frozen_after_startup() -> None:
    """A request handler cannot reinterpret a setting that startup already validated."""
    settings = Settings(_env_file=None)

    with pytest.raises(ValidationError, match="frozen"):
        settings.llm_mode = LlmMode.LIVE


def test_constructing_settings_opens_no_database_and_creates_no_directory(tmp_path: Path) -> None:
    """Settings are configuration only; the database file and storage directory stay untouched."""
    database_path = tmp_path / "absent-db" / "roleward.sqlite3"
    storage_path = tmp_path / "absent-storage"

    Settings(_env_file=None, db_path=database_path, storage_path=storage_path)

    assert not database_path.exists()
    assert not database_path.parent.exists()
    assert not storage_path.exists()


def test_meta_health_openapi_and_logs_never_contain_the_secret(
    caplog: logging.LogRecordCaptureFixture,
) -> None:
    """The secret rule holds end to end, including the access log and the OpenAPI document."""
    caplog.set_level(logging.INFO)
    settings = Settings(
        _env_file=None,
        env="test",
        llm_mode="live",
        llm_base_url="https://provider.example/v1",
        llm_model="example-model",
        llm_api_key=SECRET,
    )
    client = TestClient(create_app(settings))

    for path in ("/healthz", "/api/v1/meta", "/openapi.json"):
        response = client.get(path)
        assert response.status_code == 200
        assert SECRET not in response.text
        assert "**********" not in response.text
    not_found = client.get("/missing")
    assert not_found.status_code == 404
    assert SECRET not in not_found.text
    assert SECRET not in caplog.text
