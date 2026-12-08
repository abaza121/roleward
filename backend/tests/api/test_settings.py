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
from typing import cast

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from roleward.api.app import create_app
from roleward.api.settings import (
    DEFAULT_DB_PATH,
    DEFAULT_LIVE_SMOKE_TIMEOUT_SECONDS,
    DEFAULT_RETENTION_BACKUP_DAYS,
    DEFAULT_RETENTION_JOURNEY_DAYS,
    DEFAULT_RETENTION_TELEMETRY_DAYS,
    DEFAULT_STORAGE_PATH,
    MAX_LIVE_SMOKE_TIMEOUT_SECONDS,
    MAX_RETENTION_DAYS,
    MIN_LIVE_SMOKE_TIMEOUT_SECONDS,
    MIN_RETENTION_DAYS,
    SETTING_NAMES,
    LlmMode,
    SearchProvider,
    Settings,
    SettingsError,
    TelemetryMode,
    default_env_file,
    load_settings,
)

#: Synthetic credential used to prove the mask, the fail-fast messages and the resolved `.env` read.
SECRET = "sk-live-do-not-expose-0001"

#: Synthetic search credential. It is deliberately unlike `SECRET` so a test can prove which value a
#: rendering or a message carried.
SEARCH_SECRET = "search-do-not-expose-0002"

#: Test the module's own repository-root resolver against an unrelated temporary tree.
RESOLVER_TEST_MARKER = "default-env-file"


def _settings(**values: object) -> Settings:
    """Build settings from explicit values only, never from a `.env` file.

    Args:
        **values: Field values to construct the settings with; the environment still applies.

    Returns:
        Validated settings for one test.

    Notes:
        `_env_file=None` is what makes a test independent of a developer's local `.env`; keeping the
        call in one place means no test can forget it.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def _typed_client(client: TestClient) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        client: Client built by `TestClient` over the application under test.

    Returns:
        The same client, typed through the httpx base its response members come from, so strict
        pyright can type a returned status and body.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install: the
        client falls back to the pinned `httpx` at runtime. The cast restores that base without
        wrapping, copying or otherwise changing the client.
    """
    return cast("httpx.Client", client)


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

    settings = _settings()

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
    # H5's closed mode defaults to off: no sink, no file, no directory and no new log line.
    assert settings.telemetry_mode is TelemetryMode.OFF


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
    monkeypatch.setenv("ROLEWARD_TELEMETRY_MODE", "local")

    settings = _settings()

    assert settings.env == "staging"
    assert settings.llm_mode is LlmMode.LIVE
    assert settings.llm_base_url == "https://provider.example/v1"
    assert settings.llm_api_key.get_secret_value() == SECRET
    assert settings.llm_model == "example-model"
    assert settings.llm_timeout_seconds == 12
    assert settings.llm_max_retries == 3
    assert settings.db_path == Path("tmp/roleward.sqlite3")
    assert settings.storage_path == Path("tmp/private")
    assert settings.telemetry_mode is TelemetryMode.LOCAL


def test_the_secret_is_masked_by_every_rendering() -> None:
    """`repr`, `str` and JSON rendering never contain the provider key."""
    settings = _settings(llm_api_key=SECRET)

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
        _settings(llm_mode="live", llm_api_key=SECRET)

    message = str(raised.value)
    assert "ROLEWARD_LLM_BASE_URL" in message
    assert "ROLEWARD_LLM_MODEL" in message
    assert "fixture" in message
    assert SECRET not in message


def test_live_mode_without_a_model_names_the_missing_model_only() -> None:
    """A configured base URL is not restated when the model is the setting that is missing."""
    with pytest.raises(SettingsError) as raised:
        _settings(
            llm_mode="live",
            llm_base_url="https://provider.example/v1",
            llm_api_key=SECRET,
        )

    message = str(raised.value)
    assert "ROLEWARD_LLM_MODEL" in message
    assert "ROLEWARD_LLM_BASE_URL" not in message
    assert "provider.example" not in message
    assert SECRET not in message


def test_deploy_live_mode_defaults_to_the_verified_deepseek_model() -> None:
    """Use the measured model and timeout only when Deploy live mode is selected."""
    settings = _settings(llm_mode="live", llm_base_url="https://api-cdn.deploy.com/api/v1")

    assert settings.llm_model == "deepseek-ai/deepseek-v4.1-flash-1017"
    assert settings.llm_timeout_seconds == 300


def test_explicit_live_model_and_timeout_override_deploy_defaults() -> None:
    """Keep the operator's explicit model and timeout on the Deploy endpoint."""
    settings = _settings(
        llm_mode="live",
        llm_base_url="https://api-va1.deploy.com/api/v1",
        llm_model="zai-org/glm-5.3-flash",
        llm_timeout_seconds=90,
    )

    assert settings.llm_model == "zai-org/glm-5.3-flash"
    assert settings.llm_timeout_seconds == 90


def test_live_mode_with_a_base_url_and_model_is_accepted() -> None:
    """A complete live configuration validates and keeps the closed mode value."""
    settings = _settings(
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
        _settings(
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
    settings = _settings()

    with pytest.raises(ValidationError, match="frozen"):
        settings.llm_mode = LlmMode.LIVE


def test_constructing_settings_opens_no_database_and_creates_no_directory(tmp_path: Path) -> None:
    """Settings are configuration only; the database file and storage directory stay untouched."""
    database_path = tmp_path / "absent-db" / "roleward.sqlite3"
    storage_path = tmp_path / "absent-storage"

    _settings(db_path=database_path, storage_path=storage_path)

    assert not database_path.exists()
    assert not database_path.parent.exists()
    assert not storage_path.exists()


def test_meta_health_openapi_and_logs_never_contain_the_secret(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The secret rule holds end to end, including the access log and the OpenAPI document."""
    caplog.set_level(logging.INFO)
    settings = _settings(
        env="test",
        llm_mode="live",
        llm_base_url="https://provider.example/v1",
        llm_model="example-model",
        llm_api_key=SECRET,
    )
    client = _typed_client(TestClient(create_app(settings)))

    for path in ("/healthz", "/api/v1/meta", "/openapi.json"):
        response = client.get(path)
        assert response.status_code == 200
        assert SECRET not in response.text
        assert "**********" not in response.text
    not_found = client.get("/missing")
    assert not_found.status_code == 404
    assert SECRET not in not_found.text
    assert SECRET not in caplog.text


# --- Retention, the smoke budget and the resolved `.env` (card X5.07) ---------------------------


def test_the_retention_windows_have_their_documented_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing configured means the 90/30/14-day windows and a two-minute smoke budget."""
    _clear_roleward_environment(monkeypatch)

    settings = _settings()

    assert settings.retention_journey_days == DEFAULT_RETENTION_JOURNEY_DAYS == 90
    assert settings.retention_telemetry_days == DEFAULT_RETENTION_TELEMETRY_DAYS == 30
    # The backup window is the shortest of the three by design: a copy must not outlive its source.
    assert settings.retention_backup_days == DEFAULT_RETENTION_BACKUP_DAYS == 14
    assert settings.retention_backup_days < settings.retention_telemetry_days
    assert settings.retention_telemetry_days < settings.retention_journey_days
    assert settings.live_smoke_timeout_seconds == DEFAULT_LIVE_SMOKE_TIMEOUT_SECONDS == 120.0
    assert isinstance(settings.live_smoke_timeout_seconds, float)
    # Every field keeps its documented bounds and no other setting moved.
    assert settings.llm_timeout_seconds == 60
    assert settings.search_timeout_seconds == 30


def test_a_backup_window_longer_than_the_journey_window_is_refused() -> None:
    """A backup that outlives the journeys it copies is refused, naming both settings only."""
    with pytest.raises(SettingsError) as raised:
        _settings(retention_journey_days=30, retention_backup_days=31)

    message = str(raised.value)
    assert "ROLEWARD_RETENTION_BACKUP_DAYS" in message
    assert "ROLEWARD_RETENTION_JOURNEY_DAYS" in message
    # Neither a value nor a path from the environment is restated.
    assert "31" not in message
    assert "30" not in message
    assert str(Path.cwd()) not in message
    # Equality is accepted, because a copy kept exactly as long as its source is still inside it.
    equal = _settings(retention_journey_days=30, retention_backup_days=30)
    assert equal.retention_backup_days == equal.retention_journey_days == 30


def test_a_retention_window_outside_its_bounds_is_refused() -> None:
    """Each window is bounded, so neither a zero nor an effectively infinite window validates."""
    for field in (
        "retention_journey_days",
        "retention_telemetry_days",
        "retention_backup_days",
    ):
        with pytest.raises(ValidationError):
            _settings(**{field: MIN_RETENTION_DAYS - 1})
        with pytest.raises(ValidationError):
            _settings(**{field: MAX_RETENTION_DAYS + 1})
    # The boundary values themselves are accepted, so the refusals above are not vacuous.
    bounds = _settings(
        retention_journey_days=MAX_RETENTION_DAYS,
        retention_telemetry_days=MIN_RETENTION_DAYS,
        retention_backup_days=MIN_RETENTION_DAYS,
    )
    assert bounds.retention_journey_days == 3_650
    assert bounds.retention_telemetry_days == 1


def test_the_live_smoke_timeout_is_bounded() -> None:
    """The smoke budget is a float inside one second and fifteen minutes."""
    assert MIN_LIVE_SMOKE_TIMEOUT_SECONDS == 1.0
    assert MAX_LIVE_SMOKE_TIMEOUT_SECONDS == 900.0
    with pytest.raises(ValidationError):
        _settings(live_smoke_timeout_seconds=MIN_LIVE_SMOKE_TIMEOUT_SECONDS - 0.5)
    with pytest.raises(ValidationError):
        _settings(live_smoke_timeout_seconds=MAX_LIVE_SMOKE_TIMEOUT_SECONDS + 0.5)

    inside = _settings(live_smoke_timeout_seconds=2.5)
    assert inside.live_smoke_timeout_seconds == 2.5


def _repository_shaped_tree(tmp_path: Path) -> Path:
    """Build a temporary `repo/` with a root `.env` and a `backend/` start directory.

    Args:
        tmp_path: Test directory the tree is created in.

    Returns:
        The `repo/backend` directory, which is where the documented start runs from.

    Notes:
        The only value written is synthetic: it proves the file is read without this suite ever
        holding a real credential. The file lives one level above the start directory, exactly as
        the repository's own root `.env` does.
    """
    repository = tmp_path / RESOLVER_TEST_MARKER
    backend = repository / "backend"
    backend.mkdir(parents=True)
    (repository / "pyproject.toml").write_text("[project]\nname = 'probe'\n", encoding="utf-8")
    (repository / ".env").write_text(
        f"ROLEWARD_SEARCH_PROVIDER=brave\nROLEWARD_SEARCH_API_KEY={SEARCH_SECRET}\n",
        encoding="utf-8",
    )
    return backend


def test_the_documented_start_reads_the_repository_root_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """From `repo/backend`, `load_settings()` reads `repo/.env` and keeps the key masked."""
    caplog.set_level(logging.DEBUG)
    _clear_roleward_environment(monkeypatch)
    backend = _repository_shaped_tree(tmp_path)
    monkeypatch.chdir(backend)

    # The resolver looks in the start directory first and then in the nearest project root.
    assert default_env_file() == backend.parent / ".env"
    assert default_env_file(backend) == backend.parent / ".env"

    settings = load_settings()

    assert settings.search_provider is SearchProvider.BRAVE
    assert settings.search_api_key.get_secret_value() == SEARCH_SECRET
    # The key is held, never shown: no rendering and no log record carries it.
    assert SEARCH_SECRET not in repr(settings)
    assert SEARCH_SECRET not in str(settings)
    assert SEARCH_SECRET not in settings.model_dump_json()
    assert SEARCH_SECRET not in caplog.text
    assert not [
        record
        for record in caplog.records
        if SEARCH_SECRET in f"{record.getMessage()}{record.__dict__}"
    ]


def test_a_missing_env_file_is_not_an_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An absent `.env` resolves to `None`, and a start without one still validates."""
    _clear_roleward_environment(monkeypatch)
    bare = tmp_path / RESOLVER_TEST_MARKER / "backend"
    bare.mkdir(parents=True)
    (bare.parent / "pyproject.toml").write_text("[project]\nname = 'probe'\n", encoding="utf-8")
    monkeypatch.chdir(bare)

    # A start directory with no file and a root with none either: no file, no exception.
    assert default_env_file() is None
    # A sibling outside the start directory still walks to the project root and finds no file, so
    # the search never leaves the ancestor chain.
    sibling = bare.parent / "frontend"
    sibling.mkdir()
    assert default_env_file(sibling) is None

    settings = load_settings()
    assert settings.search_provider is SearchProvider.FREE
    assert settings.search_api_key.get_secret_value() == ""
    # An explicit `None` still means "read no file", which is what the other tests rely on.
    assert load_settings(env_file=None).search_provider is SearchProvider.FREE
    # A start inside a project root whose own `.env` exists wins over the ancestor's file.
    (bare / ".env").write_text("ROLEWARD_ENV=staging\n", encoding="utf-8")
    assert default_env_file() == bare / ".env"
    assert load_settings().env == "staging"


def test_no_settings_view_carries_the_search_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither a rendering, a dump, a failure message nor a log record shows the search key."""
    _clear_roleward_environment(monkeypatch)
    settings = _settings(search_mode="live", search_provider="brave", search_api_key=SEARCH_SECRET)

    assert SEARCH_SECRET not in repr(settings)
    assert SEARCH_SECRET not in str(settings)
    assert SEARCH_SECRET not in repr(settings.model_dump())
    assert SEARCH_SECRET not in settings.model_dump_json()
    assert settings.model_dump(mode="json")["search_api_key"] == "**********"
    assert settings.search_api_key.get_secret_value() == SEARCH_SECRET

    # A refused configuration reports names only, and the search key is one of the settings that
    # must survive a failure rendering without appearing in it.
    with pytest.raises(SettingsError) as raised:
        _settings(
            search_mode="live",
            search_provider="brave",
            search_api_key=SEARCH_SECRET,
            retention_journey_days=10,
            retention_backup_days=11,
        )
    message = str(raised.value)
    assert "ROLEWARD_RETENTION_BACKUP_DAYS" in message
    assert SEARCH_SECRET not in message
    assert str(tmp_path) not in message

    # The environment-dump path is guarded the same way: a rejected numeric setting is named, and
    # the values it was submitted with are not restated.
    monkeypatch.setenv("ROLEWARD_SEARCH_PROVIDER", "brave")
    monkeypatch.setenv("ROLEWARD_SEARCH_API_KEY", SEARCH_SECRET)
    monkeypatch.setenv("ROLEWARD_RETENTION_TELEMETRY_DAYS", "0")
    with pytest.raises(SettingsError) as raised_env:
        load_settings(env_file=None)
    assert "ROLEWARD_RETENTION_TELEMETRY_DAYS" in str(raised_env.value)
    assert SEARCH_SECRET not in str(raised_env.value)
