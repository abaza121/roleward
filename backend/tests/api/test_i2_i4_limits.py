"""X.11 acceptance tests: per-owner operation ceilings at the HTTP boundary.

The engine owns the counters; this module proves the transport half of the card against a minimal
application that uses the real middleware, error handlers and business rule:

* a family ceiling spent under the same owner and journey is a typed `BUDGET_EXCEEDED` 429 with a
  `Retry-After` that says when the oldest admitted operation leaves the window; the route's work
  marker is not reached, so the refusal happens before any handler work or write;
* sending the same admitted run twice, as a retry or a replay, leaves the counter at one slot;
* the middleware emits exactly one content-free `budget_refused` telemetry record per refusal, with
  the matched route template and the registered operation, and no owner, journey, run or input text;
* the four ceilings come from validated `Settings`, not from a client header; a lower configured
  value is honoured and a missing setting falls back to the documented default;
* the operation counters are counts, not USD: they do not read, change or mirror the $30 live-model
  ledger, which remains the only spend authority.

Everything is synthetic and offline. No database, model, search host or network is used; the probe
application's clock is fixed and its telemetry sink is an in-memory recorder, so a rerun produces
the same records and leaves no file behind.
"""

from __future__ import annotations

from dataclasses import fields
from datetime import UTC, datetime
from typing import Final

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from roleward.api.errors import FailureEnvelope, register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.settings import (
    DEFAULT_OWNER_EXPORT_LIMIT,
    DEFAULT_OWNER_PLAN_GENERATION_LIMIT,
    DEFAULT_OWNER_RESEARCH_RUN_LIMIT,
    DEFAULT_OWNER_TUTOR_TURN_LIMIT,
    MAX_OWNER_OPERATION_LIMIT,
    OWNER_OPERATION_WINDOW_SECONDS,
    SETTING_NAMES,
    Settings,
)
from roleward.api.telemetry import TelemetryEvent, TelemetryRecord, TelemetrySink, canonical_json
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.operation_registry import GENERATE_PLAN
from roleward.engine.runtime.runner import (
    OperationFamily,
    OwnerOperationCeilings,
    OwnerOperationLedger,
)

#: Fixed decision instant; no test reads the wall clock.
START: Final[datetime] = datetime(2026, 12, 6, 9, 0, 0, tzinfo=UTC)

#: Owner and journey the probe's admission is charged to.
OWNER: Final[str] = "owner:limits-0001"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000d1"

#: Three distinct run identifiers; one admitted, one replayed and one refused.
RUN_ONE: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000e1"
RUN_TWO: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000e2"
RUN_THREE: Final[RunId] = "run:0190f3a0-0000-7000-8000-0000000000e3"

#: Header the probe reads to bind one request to one run; not a production transport header.
RUN_HEADER: Final[str] = "X-Run-Id"

#: Header a client might try to use to raise its own ceiling; the probe ignores it.
CEILING_HEADER: Final[str] = "X-Owner-Plan-Limit"

#: Base URL the client uses; `https` keeps the synthetic application on one origin.
BASE_URL: Final[str] = "https://testserver"

#: The exact matched template of the counted plan-generation operation.
PLAN_ROUTE: Final[str] = "/api/v1/journeys/{journey_id}/plans"


class RecordingSink(TelemetrySink):
    """In-memory telemetry sink a test can inspect without touching the filesystem."""

    def __init__(self) -> None:
        """Start with no records."""
        self.records: list[TelemetryRecord] = []

    def write(self, record: TelemetryRecord) -> None:
        """Store one validated record.

        Args:
            record: Record the middleware produced.
        """
        self.records.append(record)


def _settings(**overrides: object) -> Settings:
    """Build fixture-mode settings that read no `.env` file and touch no database.

    Args:
        **overrides: Field values replacing a safe default.

    Returns:
        Validated settings for one test.
    """
    values: dict[str, object] = {
        "env": "test",
        "llm_mode": "fixture",
        "db_path": "data/absent-limits.sqlite3",
        "storage_path": "data/absent-limits-private",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime; its stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def _probe_app(*, ceilings: OwnerOperationCeilings) -> tuple[FastAPI, RecordingSink, list[str]]:
    """Build a minimal application whose plan route passes the real family gate.

    Args:
        ceilings: Family ceilings the application's ledger applies.

    Returns:
        The application, its recording sink and the list of work markers it appends after an
        admission. A refusal raises before the marker, so an empty or short list is the proof that
        no handler work happened.
    """
    app = FastAPI()
    sink = RecordingSink()
    admitted: list[str] = []
    app.state.telemetry_sink = sink
    app.state.operation_ledger = OwnerOperationLedger(ceilings)
    add_http_middleware(app)
    register_error_handlers(app)

    @app.post(PLAN_ROUTE)
    def probe_plan_generation(journey_id: str, request: Request) -> dict[str, object]:
        """Exercise one plan-generation admission without calling a model or writing a row.

        Args:
            journey_id: Journey named by the path, used only as the ledger key.
            request: Request whose header binds one run and whose body is deliberately unread.

        Returns:
            A synthetic success document naming the admitted run.

        Raises:
            OwnerOperationBudgetFailure: When the configured ceiling is already spent.
        """
        del journey_id
        run_id = request.headers[RUN_HEADER]
        ledger: OwnerOperationLedger = request.app.state.operation_ledger
        admission = ledger.admit(
            Scope(owner_id=OWNER, journey_id=JOURNEY),
            operation=GENERATE_PLAN,
            run_id=run_id,
            now=START,
        )
        if not admission.replayed:
            admitted.append(run_id)
        return {"run_id": run_id, "count": admission.count}

    return app, sink, admitted


def _client(app: FastAPI) -> httpx.Client:
    """Build a typed test client over the probe application.

    Args:
        app: Probe application under test.

    Returns:
        The client as the `httpx.Client` it is at runtime.
    """
    return TestClient(app, base_url=BASE_URL)


def test_a_spent_family_ceiling_is_a_typed_429_with_retry_after_and_no_work() -> None:
    """The second plan run is refused before the handler, and the header matches the body."""
    ceilings = OwnerOperationCeilings(
        plan_generation_limit=1,
        research_run_limit=1,
        tutor_turn_limit=1,
        export_limit=1,
        window_seconds=60,
    )
    app, _sink, admitted = _probe_app(ceilings=ceilings)
    client = _client(app)

    first = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_ONE})
    assert first.status_code == 200, first.text
    assert admitted == [RUN_ONE]

    refused = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_TWO})

    assert refused.status_code == 429
    assert refused.headers["Retry-After"] == "60"
    envelope = FailureEnvelope.model_validate(refused.json())
    assert envelope.result.code is ErrorCode.BUDGET_EXCEEDED
    assert envelope.result.retryable is True
    assert envelope.result.details == {
        "operation": GENERATE_PLAN,
        "limit": 1,
        "retry_after_seconds": 60,
    }
    # The work marker never ran, so the refusal happened before any handler work.
    assert admitted == [RUN_ONE]


def test_a_retried_or_replayed_run_consumes_one_slot() -> None:
    """The same admitted run keeps its slot, and only a fresh run can exhaust the ceiling."""
    ceilings = OwnerOperationCeilings(
        plan_generation_limit=1,
        research_run_limit=1,
        tutor_turn_limit=1,
        export_limit=1,
        window_seconds=60,
    )
    app, _sink, admitted = _probe_app(ceilings=ceilings)
    client = _client(app)

    first = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_ONE})
    replay = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_ONE})

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.json()["count"] == 1
    assert admitted == [RUN_ONE]

    refused = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_TWO})

    assert refused.status_code == 429
    assert admitted == [RUN_ONE]


def test_one_refusal_emits_one_content_free_budget_event() -> None:
    """Telemetry counts the refusal with the operation, route, status and code, and nothing else."""
    ceilings = OwnerOperationCeilings(
        plan_generation_limit=1,
        research_run_limit=1,
        tutor_turn_limit=1,
        export_limit=1,
        window_seconds=60,
    )
    app, sink, _admitted = _probe_app(ceilings=ceilings)
    client = _client(app)
    client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_ONE})

    refused = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: RUN_TWO})
    assert refused.status_code == 429

    budget_records = [
        record for record in sink.records if record.event is TelemetryEvent.BUDGET_REFUSED
    ]
    assert len(budget_records) == 1
    record = budget_records[0]
    assert record.operation == GENERATE_PLAN
    assert record.route == PLAN_ROUTE
    assert record.status_code == 429
    assert record.error_code is ErrorCode.BUDGET_EXCEEDED
    # The event's allowlist admits no message, ceiling, owner, journey, run or input field.
    assert set(record.model_dump(exclude_none=True)) == {
        "event",
        "occurred_at",
        "request_id",
        "route",
        "status_code",
        "operation",
        "error_code",
    }
    rendered = canonical_json(record)
    for private_value in (OWNER, JOURNEY, RUN_ONE, RUN_TWO):
        assert private_value not in rendered
    assert "payload" not in rendered
    assert "query" not in rendered


def test_a_client_header_cannot_raise_the_server_side_ceiling(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A configured lower ceiling is honoured even when the caller sends a larger one."""
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)
    settings = _settings(owner_plan_generation_limit=2)
    assert settings.owner_operation_ceilings.plan_generation_limit == 2
    app, _sink, admitted = _probe_app(ceilings=settings.owner_operation_ceilings)
    client = _client(app)

    for run_id in (RUN_ONE, RUN_TWO):
        accepted = client.post(f"/api/v1/journeys/{JOURNEY}/plans", headers={RUN_HEADER: run_id})
        assert accepted.status_code == 200
    refused = client.post(
        f"/api/v1/journeys/{JOURNEY}/plans",
        headers={
            RUN_HEADER: RUN_THREE,
            CEILING_HEADER: str(MAX_OWNER_OPERATION_LIMIT),
        },
    )

    assert refused.status_code == 429
    assert admitted == [RUN_ONE, RUN_TWO]


def test_a_missing_setting_falls_back_to_the_documented_operation_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without configuration, the four ceilings are the documented defaults and the window fixed."""
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)

    settings = _settings()
    ceilings = settings.owner_operation_ceilings

    assert ceilings.plan_generation_limit == DEFAULT_OWNER_PLAN_GENERATION_LIMIT
    assert ceilings.research_run_limit == DEFAULT_OWNER_RESEARCH_RUN_LIMIT
    assert ceilings.tutor_turn_limit == DEFAULT_OWNER_TUTOR_TURN_LIMIT
    assert ceilings.export_limit == DEFAULT_OWNER_EXPORT_LIMIT
    assert ceilings.window_seconds == OWNER_OPERATION_WINDOW_SECONDS
    assert ceilings.window_seconds == 86_400


def test_a_ceiling_cannot_be_raised_past_the_documented_bound() -> None:
    """Settings refuse a ceiling above the bound, so a configuration cannot deny the product."""
    with pytest.raises(ValidationError):
        _settings(owner_plan_generation_limit=MAX_OWNER_OPERATION_LIMIT + 1)
    with pytest.raises(ValidationError):
        _settings(owner_tutor_turn_limit=0)


def test_operation_counters_are_not_the_live_model_ledger() -> None:
    """The operation ledger counts slots; the $30 ledger remains the only money authority."""
    settings = _settings()
    ceilings = settings.owner_operation_ceilings
    assert settings.live_budget_micro_usd == 30_000_000
    assert settings.live_ledger_cap_micro_usd == 30_000_000

    ledger = OwnerOperationLedger(ceilings)
    scope = Scope(owner_id=OWNER, journey_id=JOURNEY)
    ledger.admit(scope, operation=GENERATE_PLAN, run_id=RUN_ONE, now=START)

    assert ledger.usage(scope, OperationFamily.PLAN_GENERATION, now=START) == 1
    assert settings.live_budget_micro_usd == 30_000_000
    assert settings.live_ledger_cap_micro_usd == 30_000_000
    assert set(field.name for field in fields(OwnerOperationCeilings)) == {
        "plan_generation_limit",
        "research_run_limit",
        "tutor_turn_limit",
        "export_limit",
        "window_seconds",
    }
