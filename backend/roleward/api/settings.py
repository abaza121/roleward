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

Card X.05 adds the I2–I4 runtime values. Three groups stay deliberately separate:

* **Runtime limits.** The operation-run lease and attempt cap (X.09), the per-turn retrieval
  ceiling and four per-owner operation ceilings (X.11). They are implementation defaults, bounded
  so a typo cannot turn a retry policy into a loop or a ceiling into a denial of the product. The
  four operation ceilings share the documented `OWNER_OPERATION_WINDOW_SECONDS` window and count
  admitted operations, never USD; `live_budget_usd` stays the only money setting.
* **The live model.** `ROLEWARD_LLM_MODE`, the Deploy endpoint and model, the `SecretStr` key and
  `ROLEWARD_LIVE_BUDGET_USD`. The owner authorised **$30** for this milestone, so 30 is both the
  default and the hard ceiling: a configuration asking for more is refused at startup rather than
  silently trusting a number nobody approved. `MAX_LIVE_BUDGET_USD` is that ledger cap and
  `live_ledger_cap_micro_usd` is its exact integer-micro-USD form for LIVE.02, which never does
  float arithmetic on money.
* **Search.** A closed mode (`fixture` by default, `live` explicit), a provider (`free` by default,
  `brave` optional), an optional `SecretStr` key, and D-24's request budget: nine queries per run,
  ten results per query, five fetched sources per topic, 2 MiB per source, a 30-second fetch and
  one transient retry. Search never needs a key on the free path.

Card B5.07 adds one thing to that search group and no setting name: the deployment environment this
project is actually configured with exports `BRAVE_API_KEY`, so `search_api_key` accepts that name
as a validation alias beside `ROLEWARD_SEARCH_API_KEY`. The two names populate one field, so
`SETTING_NAMES` and `.env.example` are unchanged; an unprefixed alias never becomes a second
setting, and neither name can be set to a value the other cannot read.

The Deploy endpoint and model are documented constants rather than non-empty defaults: live mode
still refuses to start without an explicitly configured base URL and model, which is the rule
`ROLEWARD_LLM_MODE=live` already proved and which keeps a fixture deployment from pointing at a
provider by accident.

Card X5.07 adds two things beyond that surface.

* **Retention and the smoke budget.** `ROLEWARD_RETENTION_JOURNEY_DAYS` (90),
  `ROLEWARD_RETENTION_TELEMETRY_DAYS` (30), `ROLEWARD_RETENTION_BACKUP_DAYS` (14) and
  `ROLEWARD_LIVE_SMOKE_TIMEOUT_SECONDS` (120) are the windows B5.01 and B5.03 purge and the budget
  B5.02 spends. The backup window is the shortest of the three by design and may never exceed the
  journey window, because a copy must not outlive the records it copies.
* **One resolved `.env`.** The documented start is `cd backend && uv run python -m roleward.api`, so
  a fixed `Path(".env")` looked inside `backend/` and never saw the repository root's file.
  `default_env_file` resolves the working directory's file first and then the nearest project
  root's, and `Settings.model_config` keeps `env_file=None` so `load_settings` alone decides what
  is read and a test can still inject its own file.

INF-A04 adds two settings that gate the queue executor and fence its claims:

* **`ROLEWARD_ANALYSIS_WORKER_ENABLED`** is `True` by default, because a single-process deployment
  is the only supported topology: the executor is one thread inside that process, and the lease
  still fences a claimed work item, so starting it adds no second writer and no second connection.
  With the flag off no thread is started and the existing routes keep their contracts.
* **`ROLEWARD_ANALYSIS_WORKER_LEASE_SECONDS`** fences one claimed work item. It is separate from
  `ROLEWARD_OPERATION_LEASE_SECONDS` because the two fence different rows.

Both names are published through `SETTING_NAMES` and `.env.example`, immediately after the
operation-lease pair: the worker's lease fences a claimed work item the way the run's lease fences a
claimed run, so an operator reads the two together, and the executor is on by default because one
process is the only supported topology and its one thread is what a queued review needs to run.

INF-A06 adds the one strategy setting, beside the two it relies on:

* **`ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED`** is `False` by default, because the application runs
  a review's three stages one at a time and the overlap is an experiment. Setting it alone does not
  start an overlap: the executor still needs the aggregate spend admission, so a deployment without
  a configured reservation port keeps the serial chain it already had.

UX-12 adds one optional setting to that analysis group:

* **`ROLEWARD_ANALYSIS_TIMING_PATH`** names an optional, versioned analysis timing profile. It is
  empty by default, and empty or unset means the service publishes no expected duration anywhere
  and reads no file. Only the *value* is bounded here: a blank path is the disabled configuration, a
  path longer than `MAX_ANALYSIS_TIMING_PATH_LENGTH` or one carrying a NUL is refused at startup.
  The document the path names is validated at composition instead, which fails closed to "no
  profile" rather than to a request-time exception, so a bad file degrades the countdown and never
  the request path. `roleward.api.analysis_timing` documents the file format and the rollback.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final, Self
from urllib.parse import urlsplit

from pydantic import (
    AliasChoices,
    Field,
    SecretStr,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from roleward.engine.runtime.llm_pricing import (
    DEPLOY_DEEPSEEK_ALIASES,
    DEPLOY_DEEPSEEK_MODEL,
    is_deploy_endpoint,
)
from roleward.engine.runtime.runner import (
    DEFAULT_OWNER_OPERATION_WINDOW_SECONDS,
    OwnerOperationCeilings,
)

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

#: File name `load_settings` looks for in addition to the process environment. It is gitignored;
#: `.env.example` documents the variables with placeholders only.
ENV_FILE_NAME: Final[str] = ".env"

#: Entries that mark a directory as the repository root when `default_env_file` walks upwards. A
#: checkout carries `.git` and a Python project root carries `pyproject.toml`; both are accepted
#: because this repository keeps its `pyproject.toml` one level down, in `backend/`, so the root
#: itself is marked by `.git` alone.
PROJECT_ROOT_MARKERS: Final[tuple[str, ...]] = ("pyproject.toml", ".git")

#: Default journey-retention window in days (B5.01 and B5.03 consume it).
DEFAULT_RETENTION_JOURNEY_DAYS: Final[int] = 90

#: Default telemetry-retention window in days, matching D-09's reviewed value.
DEFAULT_RETENTION_TELEMETRY_DAYS: Final[int] = 30

#: Default backup-retention window in days. It is the shortest of the three on purpose: a backup
#: outlives the journey it copies only until the next verified purge.
DEFAULT_RETENTION_BACKUP_DAYS: Final[int] = 14

#: Smallest retention window a configuration may set: one day, so nothing is purged eagerly.
MIN_RETENTION_DAYS: Final[int] = 1

#: Largest retention window a configuration may set: ten years, so a typo cannot mean "forever".
MAX_RETENTION_DAYS: Final[int] = 3_650

#: Default wall-clock budget of one live smoke run, in seconds (B5.02 and B5.03 consume it). It is
#: longer than one bounded provider call at the default timeout and far shorter than an hour.
DEFAULT_LIVE_SMOKE_TIMEOUT_SECONDS: Final[float] = 120.0

#: Bounds on that budget: at least one second, and at most fifteen minutes.
MIN_LIVE_SMOKE_TIMEOUT_SECONDS: Final[float] = 1.0
MAX_LIVE_SMOKE_TIMEOUT_SECONDS: Final[float] = 900.0

#: Default operation-run lease, in whole seconds (X.09).
#:
#: A borrowed run is recoverable after this long without a heartbeat. Five minutes is longer than
#: one bounded model call plus its one repair at the default provider timeout, and short enough that
#: a killed process is recovered before a learner retries from scratch. An implementation default,
#: not a policy decision.
DEFAULT_OPERATION_LEASE_SECONDS: Final[int] = 300

#: Upper bound on the lease, so a typo cannot keep a dead run fenced for a day.
MAX_OPERATION_LEASE_SECONDS: Final[int] = 3_600

#: Default attempts one operation run may make before it is reported failed (X.09).
#:
#: Includes the first attempt. Three leaves room for a transient provider failure without turning a
#: bounded run into a retry loop.
DEFAULT_OPERATION_MAX_ATTEMPTS: Final[int] = 3

#: Default lease of one claimed analysis work item, in whole seconds (INF-A04).
#:
#: It fences the claimant that executes a queued job: a claim that lapses may no longer publish, and
#: the next claimant may take the row. It is deliberately the work item's own value rather than
#: `operation_lease_seconds`, because the two fence different rows; a deployment whose provider call
#: is slower than the default raises this one without loosening the run's fence.
DEFAULT_ANALYSIS_WORKER_LEASE_SECONDS: Final[int] = 30

#: Longest `ROLEWARD_ANALYSIS_TIMING_PATH` this service accepts, in characters (UX-12).
#:
#: The profile is one operator-authored file beside the deployment, so the bound guards against a
#: value that could only be a paste or a generated string rather than a path; it is far longer than
#: any real file name and short enough that the value cannot become a payload of its own.
MAX_ANALYSIS_TIMING_PATH_LENGTH: Final[int] = 512

#: Upper bound on attempts, so a misconfiguration cannot multiply model spend.
MAX_OPERATION_MAX_ATTEMPTS: Final[int] = 10

#: Default passage ceiling for one retrieval manifest (LKRES §4; D-15).
#:
#: The seed corpus holds fifteen passages and one turn's context budget is 800 passage tokens, so
#: twelve is a ceiling that fits a turn without pretending to be a measured optimum. It is applied
#: before ranking, and the manifest records every passage it omits.
DEFAULT_RETRIEVAL_CEILING: Final[int] = 12

#: Upper bound on the retrieval ceiling, so a typo cannot ask for an unbounded context.
MAX_RETRIEVAL_CEILING: Final[int] = 50

#: Default per-owner ceiling on plan generations (X.11).
#:
#: X.11 turns these into counters; X.05 only states the ceilings so one card owns every numeric
#: bound. Each is generous for one learner and bounded against a scripted loop; they are
#: implementation defaults, not a policy decision.
DEFAULT_OWNER_PLAN_GENERATION_LIMIT: Final[int] = 10

#: Default per-owner ceiling on bounded research runs (X.11).
DEFAULT_OWNER_RESEARCH_RUN_LIMIT: Final[int] = 20

#: Default per-owner ceiling on tutor turns (X.11).
DEFAULT_OWNER_TUTOR_TURN_LIMIT: Final[int] = 200

#: Default per-owner ceiling on journey exports (X.11).
DEFAULT_OWNER_EXPORT_LIMIT: Final[int] = 20

#: Upper bound on any per-owner operation ceiling, so a typo cannot deny the product.
MAX_OWNER_OPERATION_LIMIT: Final[int] = 1_000

#: Rolling window the four per-owner operation ceilings count over.
#:
#: It is one documented server-side constant rather than a fifth environment variable: the plan
#: section 7 setting surface is frozen at X.05 and `.env.example` must stay in step with
#: `SETTING_NAMES`, so adding a variable would be a settings-surface change this card does not own.
#: A learner can reason about "per day" from this value; the ceilings remain the configurable part.
OWNER_OPERATION_WINDOW_SECONDS: Final[int] = DEFAULT_OWNER_OPERATION_WINDOW_SECONDS

#: Integer micro-USD in one US dollar; LIVE.02 keeps all money in this unit.
MICRO_USD_PER_USD: Final[int] = 1_000_000

#: Default live-model budget for this milestone, in whole US dollars (owner decision O-3).
DEFAULT_LIVE_BUDGET_USD: Final[Decimal] = Decimal("30")

#: Hard ledger cap the owner authorised for this milestone, in whole US dollars (D-20; O-3).
#:
#: It is also the field's upper bound: the setting exists so an operator can spend less than the
#: cap, never more, and LIVE.02 refuses a call the remaining balance cannot cover.
MAX_LIVE_BUDGET_USD: Final[Decimal] = Decimal("30")

#: The Deploy OpenAI-compatible endpoint the live adapter targets (D-19; LIVE.01).
#:
#: Documented rather than defaulted: live mode requires an explicit `ROLEWARD_LLM_BASE_URL`, so a
#: fixture deployment can never contact a provider because a default pointed at one.
DEPLOY_BASE_URL: Final[str] = "https://api-cdn.deploy.com/api/v1"

#: The default model for live requests to an official Deploy endpoint (D-19).
DEPLOY_MODEL: Final[str] = DEPLOY_DEEPSEEK_MODEL

#: DeepSeek reasoning exceeded the generic timeout in the measured synthetic journey.
DEPLOY_DEEPSEEK_TIMEOUT_SECONDS: Final[int] = 300

#: Default per-fetch search timeout, in whole seconds (D-24 "30 s/fetch").
DEFAULT_SEARCH_TIMEOUT_SECONDS: Final[int] = 30

#: Upper bound on the fetch timeout, so one slow host cannot pin a research run for minutes.
MAX_SEARCH_TIMEOUT_SECONDS: Final[int] = 60

#: Default queries one research run may issue (D-24 "at most 9 queries/run").
DEFAULT_SEARCH_MAX_QUERIES_PER_RUN: Final[int] = 9

#: Default results requested per query (D-24 "10 results/query").
DEFAULT_SEARCH_MAX_RESULTS_PER_QUERY: Final[int] = 10

#: Default sources fetched per topic (D-24 "5 fetched sources/topic").
DEFAULT_SEARCH_MAX_SOURCES_PER_TOPIC: Final[int] = 5

#: Default byte ceiling of one fetched source (D-24 "2 MiB/source").
DEFAULT_SEARCH_MAX_SOURCE_BYTES: Final[int] = 2 * 1024 * 1024

#: Default transient retries of one fetch (D-24 "one transient retry").
DEFAULT_SEARCH_MAX_RETRIES: Final[int] = 1

#: Upper bounds on the search budget, so a typo cannot turn a free tier into a scraping run.
MAX_SEARCH_MAX_QUERIES_PER_RUN: Final[int] = 50
MAX_SEARCH_MAX_RESULTS_PER_QUERY: Final[int] = 50
MAX_SEARCH_MAX_SOURCES_PER_TOPIC: Final[int] = 20
MAX_SEARCH_MAX_SOURCE_BYTES: Final[int] = 8 * 1024 * 1024
MAX_SEARCH_MAX_RETRIES: Final[int] = 3
MAX_SEARCH_API_KEY_LENGTH: Final[int] = 512

#: Setting variables in the order plan section 7 lists them, used in failure messages and
#: documentation. The analysis-worker pair follows the operation-lease pair because the two leases
#: fence a claim of a different row and an operator reads them together. The secret's value is never
#: part of any message built from this tuple.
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
    "ROLEWARD_OPERATION_LEASE_SECONDS",
    "ROLEWARD_OPERATION_MAX_ATTEMPTS",
    "ROLEWARD_ANALYSIS_WORKER_ENABLED",
    "ROLEWARD_ANALYSIS_WORKER_LEASE_SECONDS",
    "ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED",
    "ROLEWARD_ANALYSIS_TIMING_PATH",
    "ROLEWARD_RETRIEVAL_CEILING",
    "ROLEWARD_OWNER_PLAN_GENERATION_LIMIT",
    "ROLEWARD_OWNER_RESEARCH_RUN_LIMIT",
    "ROLEWARD_OWNER_TUTOR_TURN_LIMIT",
    "ROLEWARD_OWNER_EXPORT_LIMIT",
    "ROLEWARD_LIVE_BUDGET_USD",
    "ROLEWARD_SEARCH_MODE",
    "ROLEWARD_SEARCH_PROVIDER",
    "ROLEWARD_SEARCH_API_KEY",
    "ROLEWARD_SEARCH_TIMEOUT_SECONDS",
    "ROLEWARD_SEARCH_MAX_QUERIES_PER_RUN",
    "ROLEWARD_SEARCH_MAX_RESULTS_PER_QUERY",
    "ROLEWARD_SEARCH_MAX_SOURCES_PER_TOPIC",
    "ROLEWARD_SEARCH_MAX_SOURCE_BYTES",
    "ROLEWARD_SEARCH_MAX_RETRIES",
    "ROLEWARD_RETENTION_JOURNEY_DAYS",
    "ROLEWARD_RETENTION_TELEMETRY_DAYS",
    "ROLEWARD_RETENTION_BACKUP_DAYS",
    "ROLEWARD_LIVE_SMOKE_TIMEOUT_SECONDS",
)

#: Text setting that is trimmed before use, so a trailing space in a `.env` file is not a value.
type SettingText = Annotated[str, StringConstraints(strip_whitespace=True)]

#: Environment names that populate `search_api_key`, in precedence order: the prefixed setting the
#: project documents first, then the unprefixed `BRAVE_API_KEY` the deployment environment already
#: exports. They are names of one field, not two settings, so `SETTING_NAMES` still lists only
#: `ROLEWARD_SEARCH_API_KEY` and `.env.example` gains no line.
SEARCH_API_KEY_NAMES: Final[tuple[str, ...]] = (
    "ROLEWARD_SEARCH_API_KEY",
    "BRAVE_API_KEY",
)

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


class SearchMode(StrEnum):
    """How the engine reaches public sources (D-23; D-24; card X.05).

    Closed on purpose: the offline suite and CI must never contact a search host, so `fixture` is
    the default and `live` is an explicit deployment choice rather than an inference from a key.
    """

    FIXTURE = "fixture"  # Committed fixture corpus only; no network and no key.
    LIVE = "live"  # The configured provider; bounded by D-24's request budget.


class SearchProvider(StrEnum):
    """Which search provider family a live search mode uses (D-23; plan §7.6).

    `free` is the default composite of the allowlisted public providers and needs no key;
    `brave` is the optional broad-web provider and does need one.
    """

    FREE = "free"  # Microsoft Learn, MDN, Wikipedia and Stack Exchange; no key.
    BRAVE = "brave"  # Brave Web Search; needs `ROLEWARD_SEARCH_API_KEY` in live mode.


def _micro_usd(amount: Decimal) -> int:
    """Convert a whole-dollar amount to exact integer micro-USD.

    Args:
        amount: Non-negative US-dollar amount whose scale is at most six decimal places.

    Returns:
        The amount in micro-USD, exactly. LIVE.02 keeps money in integers, so a float conversion
        here would be the one place a rounding error could enter the ledger.

    Raises:
        ValueError: If the amount has more than six decimal places. A sub-micro-USD amount cannot
            be represented in the ledger's unit, so it is refused rather than rounded.
    """
    scaled = amount * MICRO_USD_PER_USD
    integral = scaled.to_integral_value()
    if scaled != integral:
        raise ValueError("a USD amount needs at most six decimal places to be exact in micro-USD")
    return int(integral)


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
        llm_model: Provider model identifier. Deploy live mode has a documented default.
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
        operation_lease_seconds: How long a claimed operation run is fenced without a heartbeat
            before X.09 may recover it. An implementation default.
        operation_max_attempts: Attempts one operation run may make, including the first, before it
            is reported failed.
        analysis_worker_enabled: Whether this process runs the one queued-analysis executor
            (INF-A04). `True` is the documented default, because a single-process deployment is the
            only supported topology: one thread starts in it and the lease fences a claimed item.
        analysis_worker_lease_seconds: How long one claimed work item is fenced, in whole seconds. A
            claim that lapses can no longer publish its phase or its result.
        analysis_review_two_way_enabled: Whether a claimed review asks its executor for the
            two-extraction overlap (INF-A06). `False` is the documented default: the review runs
            job, candidate and gap one at a time, which is the strategy plan section 3 ships until
            the offline comparison is measured.
        analysis_timing_path: Optional path of a versioned analysis timing profile (UX-12). Empty is
            the documented default and means no estimate is published anywhere. It is a path to an
            operator-authored file: no request value reaches it, nothing is read at validation
            time, and the document itself is loaded once at composition, which fails closed to no
            profile rather than to a request-time exception.
        retrieval_ceiling: Most passages one retrieval manifest may keep, applied before ranking.
        owner_plan_generation_limit: Per-owner ceiling on plan generations (X.11 enforces it).
        owner_research_run_limit: Per-owner ceiling on bounded research runs.
        owner_tutor_turn_limit: Per-owner ceiling on tutor turns.
        owner_export_limit: Per-owner ceiling on journey exports.
        live_budget_usd: Total live-model budget in whole US dollars, shared by smoke, prompt
            optimisation and any live regression. Its hard ceiling is the $30 ledger cap.
        search_mode: Closed search mode; `fixture` never opens a socket.
        search_provider: Free composite or the optional Brave provider.
        search_api_key: Optional search credential held as `SecretStr`, masked by every rendering.
            A local free-tier search needs no key, so the empty default is a real configuration.
            `ROLEWARD_SEARCH_API_KEY` wins when both names are set; when it is blank or unset the
            unprefixed `BRAVE_API_KEY` the deployment environment already exports is read into this
            same field, so one credential can reach Brave under either name.
        search_timeout_seconds: Per-fetch timeout in whole seconds (D-24).
        search_max_queries_per_run: Queries one research run may issue (D-24).
        search_max_results_per_query: Results requested per query (D-24).
        search_max_sources_per_topic: Sources fetched per topic (D-24).
        search_max_source_bytes: Byte ceiling of one fetched source (D-24).
        search_max_retries: Transient retries of one fetch (D-24).
        retention_journey_days: How long a journey's own records survive before B5.01's purge
            removes them. Ninety days is the documented default; the purge measures it in whole
            days against the journey's last activity.
        retention_telemetry_days: How long a telemetry event file survives before B5.01's purge
            removes it. Thirty days is D-09's reviewed window, and it is shorter than the journey
            window so diagnostic lines never outlive the actions they describe.
        retention_backup_days: How long a database backup survives before B5.03's purge removes it.
            Fourteen days is deliberate: the backup window is the shortest of the three, so a copy
            of a journey outlives the journey itself only until the next verified purge. It may
            never exceed `retention_journey_days`.
        live_smoke_timeout_seconds: Wall-clock budget of one live smoke run (B5.02), as a float so
            a sub-minute budget is expressible. Bounded to keep a stuck run from occupying the
            process.
    """

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=None,
        env_file_encoding="utf-8",
        extra="forbid",
        frozen=True,
        # An empty value names an unset variable rather than a value: `.env.example` ships every
        # credential slot empty, and an exported `BRAVE_API_KEY=` must not shadow a prefixed key.
        # Without this, an empty higher-precedence name would win over a configured lower one.
        env_ignore_empty=True,
        # `search_api_key` is populated by its alias choices below; this keeps the bare field name
        # accepted too, so `Settings(search_api_key=...)` still constructs one in a test without a
        # third environment name being consulted.
        populate_by_name=True,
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
    operation_lease_seconds: int = Field(
        default=DEFAULT_OPERATION_LEASE_SECONDS, ge=1, le=MAX_OPERATION_LEASE_SECONDS
    )
    operation_max_attempts: int = Field(
        default=DEFAULT_OPERATION_MAX_ATTEMPTS, ge=1, le=MAX_OPERATION_MAX_ATTEMPTS
    )
    analysis_worker_enabled: bool = True
    analysis_worker_lease_seconds: int = Field(
        default=DEFAULT_ANALYSIS_WORKER_LEASE_SECONDS, ge=1, le=MAX_OPERATION_LEASE_SECONDS
    )
    analysis_review_two_way_enabled: bool = False
    analysis_timing_path: SettingText = ""
    retrieval_ceiling: int = Field(
        default=DEFAULT_RETRIEVAL_CEILING, ge=1, le=MAX_RETRIEVAL_CEILING
    )
    owner_plan_generation_limit: int = Field(
        default=DEFAULT_OWNER_PLAN_GENERATION_LIMIT, ge=1, le=MAX_OWNER_OPERATION_LIMIT
    )
    owner_research_run_limit: int = Field(
        default=DEFAULT_OWNER_RESEARCH_RUN_LIMIT, ge=1, le=MAX_OWNER_OPERATION_LIMIT
    )
    owner_tutor_turn_limit: int = Field(
        default=DEFAULT_OWNER_TUTOR_TURN_LIMIT, ge=1, le=MAX_OWNER_OPERATION_LIMIT
    )
    owner_export_limit: int = Field(
        default=DEFAULT_OWNER_EXPORT_LIMIT, ge=1, le=MAX_OWNER_OPERATION_LIMIT
    )
    live_budget_usd: Decimal = Field(
        default=DEFAULT_LIVE_BUDGET_USD,
        gt=Decimal(0),
        le=MAX_LIVE_BUDGET_USD,
        decimal_places=6,
        max_digits=8,
    )
    search_mode: SearchMode = SearchMode.FIXTURE
    search_provider: SearchProvider = SearchProvider.FREE
    search_api_key: SecretStr = Field(
        default=SecretStr(""),
        # One field, several names. `ROLEWARD_SEARCH_API_KEY` is first so it wins when both are set;
        # the unprefixed `BRAVE_API_KEY` is the name the deployment environment already exports.
        validation_alias=AliasChoices(*SEARCH_API_KEY_NAMES),
    )
    search_timeout_seconds: int = Field(
        default=DEFAULT_SEARCH_TIMEOUT_SECONDS, ge=1, le=MAX_SEARCH_TIMEOUT_SECONDS
    )
    search_max_queries_per_run: int = Field(
        default=DEFAULT_SEARCH_MAX_QUERIES_PER_RUN, ge=1, le=MAX_SEARCH_MAX_QUERIES_PER_RUN
    )
    search_max_results_per_query: int = Field(
        default=DEFAULT_SEARCH_MAX_RESULTS_PER_QUERY, ge=1, le=MAX_SEARCH_MAX_RESULTS_PER_QUERY
    )
    search_max_sources_per_topic: int = Field(
        default=DEFAULT_SEARCH_MAX_SOURCES_PER_TOPIC, ge=1, le=MAX_SEARCH_MAX_SOURCES_PER_TOPIC
    )
    search_max_source_bytes: int = Field(
        default=DEFAULT_SEARCH_MAX_SOURCE_BYTES, ge=1, le=MAX_SEARCH_MAX_SOURCE_BYTES
    )
    search_max_retries: int = Field(
        default=DEFAULT_SEARCH_MAX_RETRIES, ge=0, le=MAX_SEARCH_MAX_RETRIES
    )
    retention_journey_days: int = Field(
        default=DEFAULT_RETENTION_JOURNEY_DAYS, ge=MIN_RETENTION_DAYS, le=MAX_RETENTION_DAYS
    )
    retention_telemetry_days: int = Field(
        default=DEFAULT_RETENTION_TELEMETRY_DAYS, ge=MIN_RETENTION_DAYS, le=MAX_RETENTION_DAYS
    )
    retention_backup_days: int = Field(
        default=DEFAULT_RETENTION_BACKUP_DAYS, ge=MIN_RETENTION_DAYS, le=MAX_RETENTION_DAYS
    )
    live_smoke_timeout_seconds: float = Field(
        default=DEFAULT_LIVE_SMOKE_TIMEOUT_SECONDS,
        ge=MIN_LIVE_SMOKE_TIMEOUT_SECONDS,
        le=MAX_LIVE_SMOKE_TIMEOUT_SECONDS,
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
        if is_deploy_endpoint(self.llm_base_url):
            # Resolve defaults during validation so consumers of the frozen settings agree.
            if not self.llm_model:
                object.__setattr__(self, "llm_model", DEPLOY_MODEL)
            if (
                self.llm_model in DEPLOY_DEEPSEEK_ALIASES
                and "llm_timeout_seconds" not in self.model_fields_set
            ):
                object.__setattr__(self, "llm_timeout_seconds", DEPLOY_DEEPSEEK_TIMEOUT_SECONDS)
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

    @field_validator("analysis_timing_path")
    @classmethod
    def _refuse_an_unbounded_timing_path(cls, value: str) -> str:
        """Refuse a timing-profile path no file on disk could need.

        The setting is optional, so the empty value — the disabled configuration — stays valid and
        is the documented way to publish no estimate. A NUL byte and a length beyond
        `MAX_ANALYSIS_TIMING_PATH_LENGTH` are the two shapes that cannot name a file, and refusing
        them here keeps them out of every later `Path` operation. The document the path names is not
        validated here: it is read once at composition, which fails closed instead of stopping the
        process.

        Args:
            value: Trimmed `ROLEWARD_ANALYSIS_TIMING_PATH`.

        Returns:
            The unchanged value when it is empty or a bounded path.

        Raises:
            SettingsError: When the value carries a NUL or exceeds the bound. The message names the
                setting and the rule but not the value, so a start-up log cannot echo a path a paste
                accident produced.
        """
        if "\x00" in value:
            raise SettingsError(
                f"{ENV_PREFIX}ANALYSIS_TIMING_PATH must not contain a NUL character"
            )
        if len(value) > MAX_ANALYSIS_TIMING_PATH_LENGTH:
            raise SettingsError(
                f"{ENV_PREFIX}ANALYSIS_TIMING_PATH must be at most "
                f"{MAX_ANALYSIS_TIMING_PATH_LENGTH} characters"
            )
        return value

    @field_validator("search_api_key")
    @classmethod
    def _refuse_an_oversized_search_key(cls, value: SecretStr) -> SecretStr:
        """Refuse a search credential longer than the documented ceiling.

        Args:
            value: Credential read from `ROLEWARD_SEARCH_API_KEY` or `BRAVE_API_KEY`.

        Returns:
            The credential unchanged when it is inside `MAX_SEARCH_API_KEY_LENGTH`.

        Raises:
            SettingsError: When the credential is longer than the ceiling. The message names the
                setting and the limit but never the value or its length, because a length is enough
                to narrow a guess at a credential.
        """
        if len(value.get_secret_value()) > MAX_SEARCH_API_KEY_LENGTH:
            raise SettingsError(
                f"{ENV_PREFIX}SEARCH_API_KEY must be at most {MAX_SEARCH_API_KEY_LENGTH} characters"
            )
        return value

    @model_validator(mode="after")
    def _require_a_brave_key_for_a_live_brave_search(self) -> Self:
        """Refuse a live Brave search that has no credential.

        The free provider is the default and needs no key, and fixture mode contacts nothing at
        all, so both stay valid with an empty key. Only the one combination that cannot work — live
        mode with the optional Brave provider and no credential — is refused, and the message names
        the missing setting without restating the provider's name or any configured value.

        Returns:
            This validated model when the search configuration can work.

        Raises:
            SettingsError: When the mode is live, the provider is Brave and
                `ROLEWARD_SEARCH_API_KEY` is blank.
        """
        if (
            self.search_mode is SearchMode.LIVE
            and self.search_provider is SearchProvider.BRAVE
            and not self.search_api_key.get_secret_value()
        ):
            raise SettingsError(
                f"{ENV_PREFIX}SEARCH_PROVIDER=brave needs {ENV_PREFIX}SEARCH_API_KEY in live "
                f"mode; set it or use {ENV_PREFIX}SEARCH_PROVIDER=free"
            )
        return self

    @model_validator(mode="after")
    def _keep_the_backup_window_inside_the_journey_window(self) -> Self:
        """Refuse a backup window longer than the journey window it copies.

        A backup is a copy of journeys, so keeping the copy after the source purge has removed the
        records it duplicates would defeat the deletion. The message names both settings and no
        path, no configured value and nothing read from the environment.

        Returns:
            This validated model when the windows are consistent.

        Raises:
            SettingsError: When `ROLEWARD_RETENTION_BACKUP_DAYS` exceeds
                `ROLEWARD_RETENTION_JOURNEY_DAYS`. Raising a non-`ValueError` keeps pydantic from
                rendering the submitted settings, which may carry a credential.
        """
        if self.retention_backup_days > self.retention_journey_days:
            raise SettingsError(
                f"{ENV_PREFIX}RETENTION_BACKUP_DAYS must not exceed "
                f"{ENV_PREFIX}RETENTION_JOURNEY_DAYS; the backup window is the shorter one"
            )
        return self

    @property
    def live_budget_micro_usd(self) -> int:
        """Return the configured live-model budget as exact integer micro-USD.

        Returns:
            `ROLEWARD_LIVE_BUDGET_USD` in micro-USD. The field's six-decimal bound makes the
            conversion exact, so LIVE.02 can compare a charge without a float or a round.
        """
        return _micro_usd(self.live_budget_usd)

    @property
    def owner_operation_ceilings(self) -> OwnerOperationCeilings:
        """Return the four per-owner operation ceilings as the ledger's typed value.

        The ceilings are the validated `ROLEWARD_OWNER_*_LIMIT` fields, read once from the process
        configuration. A client cannot raise one: nothing in this model is writable after
        validation, no request field feeds a ceiling, and the value is constructed only on the
        server. The shared window is the documented server-side constant above.

        Returns:
            The plan-generation, research-run, tutor-turn and export ceilings with their window.
        """
        return OwnerOperationCeilings(
            plan_generation_limit=self.owner_plan_generation_limit,
            research_run_limit=self.owner_research_run_limit,
            tutor_turn_limit=self.owner_tutor_turn_limit,
            export_limit=self.owner_export_limit,
            window_seconds=OWNER_OPERATION_WINDOW_SECONDS,
        )

    @property
    def live_ledger_cap_micro_usd(self) -> int:
        """Return the milestone's hard ledger cap as exact integer micro-USD.

        Returns:
            The owner-authorized $30 cap in micro-USD, independent of the configured budget. It is
            the ceiling a deployment may not exceed, not a second editable setting.
        """
        return _micro_usd(MAX_LIVE_BUDGET_USD)

    @property
    def analysis_timing_file(self) -> Path | None:
        """Return the configured timing-profile file, or `None` when the estimate is disabled.

        Returns:
            The path `ROLEWARD_ANALYSIS_TIMING_PATH` names, or `None` for the empty default. `None`
            is the whole configuration of the disabled feature: composition reads no file, so the
            service publishes no estimate and every countdown keeps its neutral display. The file is
            not opened here; validation touches no filesystem.
        """
        return Path(self.analysis_timing_path) if self.analysis_timing_path else None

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


class EnvFileSelection(StrEnum):
    """Which `.env` file `load_settings` reads when the caller names none.

    A sentinel rather than `None` as the default, because `None` already means "read no file at
    all": a test that passes it must keep that exact meaning while a process start, which passes
    nothing, gets the resolved repository file.
    """

    RESOLVE = "resolve"  # Resolve one with `default_env_file()`.


def default_env_file(start: Path | None = None) -> Path | None:
    """Resolve the `.env` file a process start should read, or `None` when there is none.

    The documented start is `cd backend && uv run python -m roleward.api`, so a fixed
    `Path(".env")` resolved against the working directory would look inside `backend/` and never
    see the repository root's file. The resolver therefore looks at the working directory first and
    then walks up the ancestor chain to the nearest project root, which is the only directory a
    file outside the start directory may come from.

    Args:
        start: Directory to begin the search in; defaults to the process working directory.

    Returns:
        `<start>/.env` when it is a regular file; otherwise `<project root>/.env` when the nearest
        ancestor carrying `pyproject.toml` or `.git` holds one; otherwise `None`. A missing file is
        a normal configuration, not an error, so nothing here raises.

    Notes:
        Every candidate is checked with `Path.is_file()`, which follows a symlink only to test it
        and never resolves a path outside the walked chain: the returned path is always the
        candidate inside `start` or one of its ancestors.
    """
    origin = (start if start is not None else Path.cwd()).resolve()
    candidate = origin / ENV_FILE_NAME
    if candidate.is_file():
        return candidate
    for ancestor in origin.parents:
        if not any((ancestor / marker).exists() for marker in PROJECT_ROOT_MARKERS):
            continue
        root_candidate = ancestor / ENV_FILE_NAME
        return root_candidate if root_candidate.is_file() else None
    return None


def load_settings(
    *, env_file: Path | str | None | EnvFileSelection = EnvFileSelection.RESOLVE
) -> Settings:
    """Build the process's settings, failing with a safe message when they are unusable.

    Args:
        env_file: Which `.env` file to read after the process environment. The default,
            `EnvFileSelection.RESOLVE`, resolves one with `default_env_file()`, so the documented
            start from `backend/` reads the repository root's file. An explicit path reads that
            file, and an explicit `None` reads exported variables only — which is what a test
            wants, because a developer's local file must not change an expected result.

    Returns:
        The validated, frozen settings.

    Raises:
        SettingsError: For the live-mode, base-URL and retention-window rules, and for any field
            pydantic rejects. Field failures are reduced to setting names, so no configured value
            — and in particular no credential — can reach a startup log through this path.
    """
    resolved: Path | str | None = (
        default_env_file() if isinstance(env_file, EnvFileSelection) else env_file
    )
    try:
        # pydantic-settings reads `_env_file` at runtime, but mypy synthesises `__init__` from the
        # declared fields and omits the settings-specific keywords, so the argument needs the one
        # documented suppression in this package.
        return Settings(_env_file=resolved)  # type: ignore[call-arg]
    except ValidationError as error:
        raise SettingsError(_invalid_settings_message(error)) from None
