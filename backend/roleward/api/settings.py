"""Typed, fail-fast server settings, read once from the environment.

Plan section 7 fixes the settings this service reads and the rules that make them safe; H5 adds
one closed mode to them:

* **One typed source.** Every server-side setting is a field of `Settings`; no module reads
  `os.environ` on its own, and the API, the developer CLI and a later worker all construct the same
  model.
* **The secret is held, never shown.** `llm_api_key` is a `SecretStr`: its `repr`, `str` and JSON
  rendering are masked, and this module never logs, prints or returns the configured value. Only a
  deliberate `get_secret_value()` call inside the future live adapter may read it.
* **Fail fast, safely.** A configuration that cannot work must stop the process at startup, not
  degrade at request time. Live mode without a base URL or a model raises `SettingsError` whose
  message names the missing setting and never restates a configured value; a malformed base URL or
  a non-positive timeout is refused the same way.
* **No side effects.** Constructing settings opens no database, creates no directory, reads no
  prompt asset and contacts no provider, so `GET /healthz` can answer while the configured database
  file does not exist.

`ROLEWARD_ENV` is deliberately not a closed enum: plan section 7 fixes only the `dev` value that
enables the dev-only routes, and inventing a production vocabulary here would be a decision nobody
recorded. Any lowercase token is accepted; only `dev` turns the dev feature flag on, so a typo fails
closed rather than exposing the fixture routes.

The three `ROLEWARD_AUTH_*` values bound the failed-sign-in throttle. No specification fixes a
sign-in budget: they are implementation defaults chosen to be conservative (five failures inside
fifteen minutes, refused for fifteen minutes), not a policy decision, and they are settings rather
than constants so an operator can change them without a code edit. They carry no secret, and S4-04
owns global rate limiting, which this per-address counter is not.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Self
from urllib.parse import urlsplit

from pydantic import (
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Prefix every environment variable carries (plan section 7).
ENV_PREFIX: Final[str] = "ROLEWARD_"

#: Environment name that enables the dev-only fixture routes (plan section 8; F2 gates them).
DEV_ENVIRONMENT: Final[str] = "dev"

#: Default environment when `ROLEWARD_ENV` is unset, matching `.env.example`.
DEFAULT_ENVIRONMENT: Final[str] = DEV_ENVIRONMENT

#: Default SQLite path, matching `.env.example`; `data/` and `*.sqlite3` are gitignored.
DEFAULT_DB_PATH: Final[Path] = Path("data") / "roleward.sqlite3"

#: Default directory for private stored artefacts, matching `.env.example`.
DEFAULT_STORAGE_PATH: Final[Path] = Path("data") / "private"

#: Default provider timeout in seconds.
DEFAULT_LLM_TIMEOUT_SECONDS: Final[int] = 60

#: Default number of provider retries for a transient failure.
DEFAULT_LLM_MAX_RETRIES: Final[int] = 1

#: Upper bound on the provider timeout, so a typo cannot pin a request for hours.
MAX_LLM_TIMEOUT_SECONDS: Final[int] = 600

#: Upper bound on provider retries, so a typo cannot multiply spend silently.
MAX_LLM_RETRIES: Final[int] = 10

#: Default failures one address may make inside the sign-in failure window. No specification fixes a
#: sign-in budget, so this is an implementation default rather than a policy decision: enough room
#: for an ordinary person to mistype a passphrase, too few for sustained guessing.
DEFAULT_AUTH_MAX_FAILURES: Final[int] = 5

#: Default window those failures must fall inside to count together: fifteen minutes.
DEFAULT_AUTH_FAILURE_WINDOW_SECONDS: Final[int] = 15 * 60

#: Default cooling-off a refused address must serve: fifteen minutes, so a guessing run costs wall
#: clock time rather than request count.
DEFAULT_AUTH_LOCKOUT_SECONDS: Final[int] = 15 * 60

#: Upper bound on the failure count, so a typo cannot turn the throttle into a permanent lockout.
MAX_AUTH_MAX_FAILURES: Final[int] = 100

#: Upper bound on the failure window and the cooling-off: one day, so neither can be set to a value
#: that outlives the session lifetime by orders of magnitude.
MAX_AUTH_DURATION_SECONDS: Final[int] = 24 * 60 * 60

#: File `load_settings` reads in addition to the process environment, relative to the working
#: directory. It is gitignored; `.env.example` documents the variables with placeholders only.
DEFAULT_ENV_FILE: Final[Path] = Path(".env")

#: Setting variables in the order plan section 7 lists them, with H5's telemetry mode last, used
#: in failure messages and documentation. The secret's value is never part of any message built
#: from this tuple.
SETTING_NAMES: Final[tuple[str, ...]] = (
    "ROLEWARD_ENV",
    "ROLEWARD_LLM_MODE",
    "ROLEWARD_LLM_BASE_URL",
    "ROLEWARD_LLM_API_KEY",
    "ROLEWARD_LLM_MODEL",
    "ROLEWARD_LLM_TIMEOUT_SECONDS",
    "ROLEWARD_LLM_MAX_RETRIES",
    "ROLEWARD_DB_PATH",
    "ROLEWARD_STORAGE_PATH",
    "ROLEWARD_TELEMETRY_MODE",
    "ROLEWARD_AUTH_MAX_FAILURES",
    "ROLEWARD_AUTH_FAILURE_WINDOW_SECONDS",
    "ROLEWARD_AUTH_LOCKOUT_SECONDS",
)

#: Text setting that is trimmed before use, so a trailing space in a `.env` file is not a value.
type SettingText = Annotated[str, StringConstraints(strip_whitespace=True)]

#: Environment name: a lowercase token. `dev` is the only value with behaviour at I0; a typo keeps
#: the dev routes disabled, which is the safe direction.
type EnvironmentName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, pattern=r"^[a-z][a-z0-9_-]{0,31}$")
]


class SettingsError(RuntimeError):
    """Raised when the configured settings cannot start this process.

    The message names the offending setting and never restates a configured value, so a startup log
    line is safe to keep. `Settings` raises it for a cross-field or URL rule that pydantic cannot
    report without echoing the submitted input; `load_settings` raises it for any other validation
    failure, reduced to the setting names.
    """


class LlmMode(StrEnum):
    """How the engine reaches model output (plan section 7)."""

    FIXTURE = "fixture"  # Offline scripted gateway; the default and the only mode CI runs.
    LIVE = "live"  # A real OpenAI-compatible endpoint; needs a base URL and a model.


class TelemetryMode(StrEnum):
    """Where this process writes its allowlisted telemetry (ADR-007; backlog S1-05).

    It is closed on purpose: a typo must fail at startup rather than silently select a sink nobody
    reviewed. `off` is the default and writes nothing at all, so no deployment gains a file by
    upgrading; `local` appends to a file under the configured storage path and reaches no network.
    """

    OFF = "off"  # No sink, no file, no directory and no new log line; the default.
    LOCAL = "local"  # One canonical JSON line per event under `storage_path/telemetry`.


class Settings(BaseSettings):
    """The one typed configuration of a Roleward server process.

    Field names map to environment variables through `ENV_PREFIX`, so `llm_mode` is read from
    `ROLEWARD_LLM_MODE` and `db_path` from `ROLEWARD_DB_PATH`. The model is frozen: settings are
    read once at startup and a request handler cannot reinterpret them.

    Attributes:
        env: Environment name; `dev` enables the dev-only routes (F2).
        llm_mode: Closed provider mode; `fixture` needs no key and makes no HTTP call.
        llm_base_url: OpenAI-compatible base URL, including the provider's version path. Empty in
            fixture mode; required and absolute without credentials in live mode.
        llm_api_key: Provider credential held as `SecretStr`. It is optional because a local
            no-key endpoint is explicitly configurable (Technical Design section 5), and it is
            masked by every rendering this model offers.
        llm_model: Provider model identifier; required in live mode.
        llm_timeout_seconds: Per-call provider timeout in whole seconds; bounded to keep a typo
            from pinning a request.
        llm_max_retries: Provider retries for a transient failure; bounded against silent spend.
        db_path: SQLite database file. It is not opened here: liveness must answer while it is
            absent.
        storage_path: Directory for private stored artefacts. It is not created or read here; the
            local telemetry sink writes its event files inside it once an event is emitted.
        telemetry_mode: Closed telemetry mode. `off` installs a sink that writes nothing; `local`
            appends one allowlisted JSON line per event under `storage_path`. Neither creates a
            file or a directory at startup.
        auth_max_failures: Failed sign-ins one address may make inside the window before it is
            refused. An implementation default, not a policy decision.
        auth_failure_window_seconds: Longest span those failures may be apart and still add up,
            measured from the first counted failure.
        auth_lockout_seconds: Cooling-off a refused address serves before it may try again.
    """

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=DEFAULT_ENV_FILE,
        env_file_encoding="utf-8",
        extra="forbid",
        frozen=True,
    )

    env: EnvironmentName = DEFAULT_ENVIRONMENT
    llm_mode: LlmMode = LlmMode.FIXTURE
    llm_base_url: SettingText = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: SettingText = ""
    llm_timeout_seconds: int = Field(
        default=DEFAULT_LLM_TIMEOUT_SECONDS, ge=1, le=MAX_LLM_TIMEOUT_SECONDS
    )
    llm_max_retries: int = Field(default=DEFAULT_LLM_MAX_RETRIES, ge=0, le=MAX_LLM_RETRIES)
    db_path: Path = DEFAULT_DB_PATH
    storage_path: Path = DEFAULT_STORAGE_PATH
    telemetry_mode: TelemetryMode = TelemetryMode.OFF
    auth_max_failures: int = Field(
        default=DEFAULT_AUTH_MAX_FAILURES, ge=1, le=MAX_AUTH_MAX_FAILURES
    )
    auth_failure_window_seconds: int = Field(
        default=DEFAULT_AUTH_FAILURE_WINDOW_SECONDS, ge=1, le=MAX_AUTH_DURATION_SECONDS
    )
    auth_lockout_seconds: int = Field(
        default=DEFAULT_AUTH_LOCKOUT_SECONDS, ge=1, le=MAX_AUTH_DURATION_SECONDS
    )

    @field_validator("llm_base_url")
    @classmethod
    def _check_base_url(cls, value: str) -> str:
        """Refuse a base URL that is not an absolute `http(s)` endpoint or embeds credentials.

        Args:
            value: Trimmed `ROLEWARD_LLM_BASE_URL`. An empty value stays valid because fixture mode
                needs no endpoint.

        Returns:
            The unchanged value when it is empty or an acceptable absolute URL.

        Raises:
            SettingsError: When the value is not absolute, uses another scheme, or carries
                user-information. The message names the setting and the rule but never the value,
                so a URL that mistook a credential for its user-information is not echoed into a
                startup log. Raising a non-`ValueError` deliberately bypasses pydantic's
                validation-error rendering, which would print the submitted input.
        """
        if not value:
            return value
        parts = urlsplit(value)
        if parts.scheme not in {"http", "https"} or not parts.netloc or "@" in parts.netloc:
            raise SettingsError(
                f"{ENV_PREFIX}LLM_BASE_URL must be an absolute http or https URL without "
                "embedded credentials"
            )
        return value

    @model_validator(mode="after")
    def _require_live_endpoint(self) -> Self:
        """Refuse a live configuration without the endpoint facts it needs.

        Returns:
            This validated model when the configuration can work.

        Raises:
            SettingsError: When `ROLEWARD_LLM_MODE=live` and the base URL or the model is blank.
                The message names every missing setting and never a configured value. A credential
                is not required: a local endpoint may need no key. Raising a non-`ValueError`
                keeps pydantic from echoing the submitted settings, which include the secret.
        """
        if self.llm_mode is not LlmMode.LIVE:
            return self
        missing = [
            name
            for name, value in (
                (f"{ENV_PREFIX}LLM_BASE_URL", self.llm_base_url),
                (f"{ENV_PREFIX}LLM_MODEL", self.llm_model),
            )
            if not value
        ]
        if missing:
            raise SettingsError(
                f"{ENV_PREFIX}LLM_MODE=live requires {' and '.join(missing)}; "
                f"set them or use {ENV_PREFIX}LLM_MODE=fixture"
            )
        return self

    @property
    def is_dev(self) -> bool:
        """Report whether the dev-only routes may be served (plan section 8; F2 gate).

        Returns:
            True only when `ROLEWARD_ENV` is exactly `dev`, so an unknown environment keeps the
            fixture routes disabled.
        """
        return self.env == DEV_ENVIRONMENT


def _invalid_settings_message(error: ValidationError) -> str:
    """Reduce a settings validation failure to the names of the rejected settings.

    Args:
        error: Validation failure raised while constructing `Settings`. Its rendering can include
            the submitted input, which may contain the provider key, so only the locations are
            kept.

    Returns:
        One sentence naming the rejected environment variables and pointing at `.env.example`.
    """
    locations = sorted(
        {
            ENV_PREFIX + ".".join(str(part) for part in failure["loc"]).upper()
            for failure in error.errors()
            if failure["loc"]
        }
    )
    if not locations:
        return f"invalid {ENV_PREFIX} settings; see .env.example"
    return f"invalid {ENV_PREFIX} settings: {', '.join(locations)}; see .env.example"


def load_settings(*, env_file: Path | str | None = DEFAULT_ENV_FILE) -> Settings:
    """Build the process's settings, failing with a safe message when they are unusable.

    Args:
        env_file: Optional `.env` file to read after the process environment, resolved against the
            working directory. Pass `None` to read only exported variables, which is what tests do
            so a developer's local file cannot change an expected result.

    Returns:
        The validated, frozen settings.

    Raises:
        SettingsError: For the live-mode and base-URL rules, and for any field pydantic rejects.
            Field failures are reduced to setting names, so no configured value — and in particular
            no credential — can reach a startup log through this path.
    """
    try:
        # pydantic-settings reads `_env_file` at runtime, but mypy synthesises `__init__` from the
        # declared fields and omits the settings-specific keywords, so the argument needs the one
        # documented suppression in this package.
        return Settings(_env_file=env_file)  # type: ignore[call-arg]
    except ValidationError as error:
        raise SettingsError(_invalid_settings_message(error)) from None
