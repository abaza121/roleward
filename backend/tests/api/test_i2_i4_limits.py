"""X.11 acceptance tests: per-owner operation ceilings at the HTTP boundary.

The engine owns the counters; the first half of this module proves the transport half of the card
against a minimal application that uses the real middleware, error handlers and business rule:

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

The second half (X.11-WIRE) drives `create_app` itself over a private migrated database and proves
the four mounted routes really consume the composed ledger: one plan generation, research run,
tutor turn and export spends one slot, the next request at the ceiling is the typed 429 before
the operation's own work, a same-key replay keeps its slot, and an uncounted read is unaffected.

Everything is synthetic and offline. The probe application's clock is fixed and its telemetry sink
is an in-memory recorder; the mounted half uses fixture mode, the committed scripted gateway, an
empty in-test research adapter and no socket, so a rerun produces the same records and leaves no
file behind.
"""

from __future__ import annotations

import shutil
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, fields
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Final, cast

import httpx
import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import Engine, update

from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.sqlite.metadata import RECORDS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.app import create_app
from roleward.api.errors import FailureEnvelope, register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.notebook import NOTEBOOK_SURFACE_ATTRIBUTE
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
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import (
    ActivityId,
    ObjectiveId,
    RunId,
    SessionId,
)
from roleward.engine.contracts.notebook import (
    Lesson,
    LessonSourcePack,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanVersion,
    Rubric,
    RubricCriterion,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordType
from roleward.engine.runtime.lesson import LessonCommit
from roleward.engine.runtime.notebook import PackResearchRequest, PackResearchResult
from roleward.engine.runtime.operation_registry import (
    EXPORT_JOURNEY,
    GENERATE_PLAN,
    PREPARE_SOURCE_PACK,
    TUTOR_TURN,
)
from roleward.engine.runtime.runner import (
    OperationFamily,
    OwnerOperationCeilings,
    OwnerOperationLedger,
)

if TYPE_CHECKING:
    # Pyright resolves the first-party module from the repository root, while pytest puts
    # `backend/` on its import path and loads the same file as `tests.i1_test_support`.
    from backend.tests.i1_test_support import (
        Session,
        as_int,
        as_items,
        as_object,
        as_text,
        await_completion,
        create_journey,
        read_gaps,
        register,
        review_gap,
        sign_in,
        start_analysis,
        submit_text,
    )
else:
    from tests.i1_test_support import (
        Session,
        as_int,
        as_items,
        as_object,
        as_text,
        await_completion,
        create_journey,
        read_gaps,
        register,
        review_gap,
        sign_in,
        start_analysis,
        submit_text,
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


# --- The mounted surface (X.11-WIRE) -------------------------------------------------------------
#
# The probe above proves the ledger and the error mapper in isolation. This half drives the
# application `create_app` mounts, over a private migrated database and the committed scripted
# gateway, and proves that each of the four live routes really admits against the configured
# ceilings: one request spends one slot, the next request at the ceiling is the typed 429 before
# the operation's own work starts, and a route with no counted family is unaffected.

#: Frozen scenario whose reviewed journey the mounted tests use.
SCENARIO_ID: Final[str] = "backend-01"

#: Synthetic principal and password; `example.test` is reserved and never a real address.
LEARNER_EMAIL: Final[str] = "mounted-ceiling@example.test"
PASSWORD: Final[str] = "correct horse battery staple"

#: Idempotency keys used by the journey setup and the gated requests.
JOURNEY_KEY: Final[str] = "mounted-journey-key-0001"
JOB_INPUT_KEY: Final[str] = "mounted-input-job-key-0001"
CV_INPUT_KEY: Final[str] = "mounted-input-cv-key-0001"
JOB_ANALYSIS_KEY: Final[str] = "mounted-analysis-job-key-0001"
CANDIDATE_ANALYSIS_KEY: Final[str] = "mounted-analysis-cv-key-0001"
GAP_ANALYSIS_KEY: Final[str] = "mounted-analysis-gap-key-0001"
REVIEW_KEY: Final[str] = "mounted-review-key-0001"
PLAN_KEY: Final[str] = "mounted-plan-key-0001"
APPROVAL_KEY: Final[str] = "mounted-approval-key-0001"
FIRST_REQUEST_KEY: Final[str] = "mounted-first-request-0001"
SECOND_REQUEST_KEY: Final[str] = "mounted-second-request-0001"

#: The Engine Spec §9.1 preparation window: eight weeks at ten hours a week.
JOURNEY_FORM: Final[Mapping[str, object]] = {
    "mode": "career_transition",
    "starts_on": "2026-01-05",
    "duration_weeks": 8,
    "hours_per_week": 10,
}

#: The reviewed HTTP finding the golden journey corrects, as its frozen scenario names it.
HTTP_SKILL: Final[str] = "skill:rest-resource-modelling"

#: A caller-supplied synthetic review profile identifier, as the review contract permits.
REVIEW_PROFILE_ID: Final[str] = "profile:01a24276-7600-71e9-a083-f934c1b2e601"

#: One synthetic review note and fixed decision instant, carried by the reviewed journey.
CORRECTION_NOTE: Final[str] = "I have not delivered this API work in production."
CORRECTED_AT: Final[str] = "2026-12-06T10:00:00+00:00"

#: One session identifier and lesson seed the mounted tutor test uses.
TUTOR_SESSION: Final[SessionId] = "session:0190f3a0-0000-7000-8000-0000000000d1"
TUTOR_RUBRIC: Final[str] = "rubric:0190f3a0-0000-7000-8000-0000000000a1"
TUTOR_ACTIVITY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-0000000000c1"
TUTOR_OBJECTIVE: Final[ObjectiveId] = "objective:0190f3a0-0000-7000-8000-0000000000b1"
TUTOR_PACK: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000000e1"


@dataclass(frozen=True, slots=True)
class _ReviewedJourney:
    """The module's one reviewed journey, as the mounted tests copy it per test.

    Attributes:
        database_path: Migrated database already holding the registered journey and one accepted
            gap analysis, so a test can generate a plan without repeating the analysis flow.
        journey_id: The registered `journey:<uuid7>` identifier.
    """

    database_path: Path
    journey_id: str


@dataclass(frozen=True, slots=True)
class _MountedHarness:
    """One real mounted application, its client, engine and published operation ledger."""

    client: httpx.Client
    application: FastAPI
    engine: Engine
    ledger: OwnerOperationLedger


class _NoSourceResearch:
    """Fixture-mode research adapter that admits a run and returns no source.

    A pack prepared without a source is a blocked or limited pack, which is still a successful
    research run for the ceiling: the test proves one request spends one slot, not that research
    found a source.
    """

    def research(self, request: PackResearchRequest, /) -> PackResearchResult:
        """Return one empty fixture result without contacting anything.

        Args:
            request: The public-safe research request; ignored beyond being received.

        Returns:
            An empty fixture-provider result, so the preparation records a research run and commits
            a non-ready pack.
        """
        del request
        return PackResearchResult(provider="fixture")


def _mounted_settings(database_path: Path, **overrides: object) -> Settings:
    """Build fixture-mode settings for one mounted application and its limit overrides.

    Args:
        database_path: Migrated SQLite file the application serves.
        **overrides: Field values that replace a safe default, for example an owner ceiling.

    Returns:
        Validated settings with telemetry off, so a test leaves no file behind.
    """
    values: dict[str, object] = {
        "env": "test",
        "llm_mode": "fixture",
        "db_path": database_path,
        "storage_path": database_path.parent / "private",
        "telemetry_mode": "off",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime; its stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


@contextmanager
def _serve_mounted(database_path: Path, **limits: object) -> Generator[_MountedHarness]:
    """Serve one real application over a private migrated database.

    Args:
        database_path: Migrated SQLite file the application serves.
        **limits: Owner ceiling overrides the composition reads from `Settings`.

    Yields:
        The harness. Entering runs the lifespan, so the reviewed catalog is recorded before the
        first request; leaving disposes the engine and releases the file handle.
    """
    application = create_app(_mounted_settings(database_path, **limits))
    with TestClient(application, base_url=BASE_URL) as raw_client:
        yield _MountedHarness(
            client=cast("httpx.Client", raw_client),
            application=application,
            engine=cast("Engine", application.state.engine),
            ledger=cast("OwnerOperationLedger", application.state.operation_ledger),
        )


def _write_headers(session: Session, key: str) -> dict[str, str]:
    """Return the headers one unsafe mounted request presents.

    Args:
        session: Signed-in principal whose CSRF token must travel.
        key: `Idempotency-Key` value the route requires.

    Returns:
        The header mapping with the session's CSRF token and the replay key.
    """
    return {"Idempotency-Key": key, "X-CSRF-Token": session.csrf_token}


def _plans_path(journey_id: str) -> str:
    """Return the mounted plan collection path of one journey.

    Args:
        journey_id: Journey whose plans are generated.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey_id}/plans"


def _prepare_path(journey_id: str, activity_id: str) -> str:
    """Return the mounted source-pack preparation path of one activity.

    Args:
        journey_id: Journey the activity belongs to.
        activity_id: Activity whose pack is prepared.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey_id}/activities/{activity_id}/prepare"


def _turn_path(session_id: str) -> str:
    """Return the mounted tutor-turn path of one session.

    Args:
        session_id: Session the turn belongs to.

    Returns:
        The request path.
    """
    return f"/api/v1/sessions/{session_id}/turns"


def _export_path(journey_id: str) -> str:
    """Return the mounted export render path of one journey.

    Args:
        journey_id: Journey whose export is rendered.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey_id}/export"


def _scenario_texts() -> tuple[str, str]:
    """Load the frozen job and candidate text the reviewed journey ingests.

    Returns:
        The two texts the `backend-01` scenario froze.

    Raises:
        AssertionError: If the scenario carries neither text.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.job_text is not None, f"{SCENARIO_ID} must carry a job text"
    assert scenario.candidate_text is not None, f"{SCENARIO_ID} must carry a candidate text"
    return scenario.job_text, scenario.candidate_text


def _http_finding(findings: tuple[dict[str, object], ...]) -> dict[str, object]:
    """Return the finding whose skill is the frozen HTTP limitation.

    Args:
        findings: Findings the gap run published.

    Returns:
        The one finding the golden journey corrects.

    Raises:
        AssertionError: If no finding, or more than one, names the skill.
    """
    matches = [finding for finding in findings if as_text(finding["skill_id"]) == HTTP_SKILL]
    assert len(matches) == 1, f"expected one finding for {HTTP_SKILL}, found {len(matches)}"
    return matches[0]


def _review_http_finding(
    client: httpx.Client,
    session: Session,
    journey_id: str,
    findings: tuple[dict[str, object], ...],
) -> None:
    """Correct the frozen HTTP finding so one gap analysis becomes a reviewed plan input.

    Args:
        client: Signed-in client.
        session: Session whose CSRF token the review presents.
        journey_id: Journey the analysis belongs to.
        findings: Findings the gap run published.

    Raises:
        AssertionError: If the review route refuses the decision.
    """
    finding = _http_finding(findings)
    claims = tuple(as_object(item) for item in as_items(finding["claim_refs"]))
    body: dict[str, object] = {
        "gap_id": as_text(finding["gap_id"]),
        "expected_version": as_int(finding["gap_version"]),
        "profile_id": REVIEW_PROFILE_ID,
        "expected_profile_version": None,
        "intent": "correct",
        "note": CORRECTION_NOTE,
        "corrected_at": CORRECTED_AT,
        "classification": "confirmed_learning_gap",
        "claim_refs": [
            {"id": as_text(claim["id"]), "version": as_int(claim["version"])} for claim in claims
        ],
    }
    review_gap(client, session, journey_id, key=REVIEW_KEY, body=body)


def _build_reviewed_journey(database_path: Path) -> _ReviewedJourney:
    """Run the frozen journey through the mounted I1 routes and leave one accepted analysis.

    Args:
        database_path: Migrated SQLite file the setup application serves.

    Returns:
        The journey identifier the analysis belongs to. The database now holds the account, the
        journey, the two inputs, their analyses and the corrected gap analysis.
    """
    job_text, candidate_text = _scenario_texts()
    application = create_app(_mounted_settings(database_path))
    with TestClient(application, base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        session = register(client, email=LEARNER_EMAIL, password=PASSWORD)
        journey_id = create_journey(client, session, form=JOURNEY_FORM, key=JOURNEY_KEY)
        # Ingestion: both frozen texts are captured by the mounted input route.
        job_source = submit_text(
            client,
            session,
            journey_id,
            key=JOB_INPUT_KEY,
            kind="job_text",
            title="Synthetic backend advert",
            applicability="synthetic fixture analysis",
            text=job_text,
        )
        candidate_source = submit_text(
            client,
            session,
            journey_id,
            key=CV_INPUT_KEY,
            kind="candidate_text",
            title="Synthetic candidate CV",
            applicability="synthetic fixture analysis",
            text=candidate_text,
        )
        # Analysis: both analyst runs and the gap run complete through the mounted routes.
        job_start = start_analysis(
            client,
            session,
            journey_id,
            key=JOB_ANALYSIS_KEY,
            body={"kind": "job", "source_id": job_source},
        )
        await_completion(client, session, journey_id, job_start.run_id)
        candidate_start = start_analysis(
            client,
            session,
            journey_id,
            key=CANDIDATE_ANALYSIS_KEY,
            body={"kind": "candidate", "source_id": candidate_source},
        )
        await_completion(client, session, journey_id, candidate_start.run_id)
        gap_start = start_analysis(
            client,
            session,
            journey_id,
            key=GAP_ANALYSIS_KEY,
            body={
                "kind": "gaps",
                "job_run_id": job_start.run_id,
                "candidate_run_id": candidate_start.run_id,
            },
        )
        await_completion(client, session, journey_id, gap_start.run_id)
        gaps = read_gaps(client, session, journey_id, gap_start.run_id)
        findings = tuple(as_object(item) for item in as_items(gaps["findings"]))
        _review_http_finding(client, session, journey_id, findings)
        # The plan runtime reads the journey contract in journey scope, while the create route
        # writes it in the owner scope. Align the synthetic fixture row to the scope the plan reads
        # so this ceiling card can drive the real plan route; no route or contract is changed.
        engine = cast("Engine", application.state.engine)
        with engine.begin() as connection:
            connection.execute(
                update(RECORDS)
                .where(
                    RECORDS.c.record_id == journey_id,
                    RECORDS.c.owner_id == session.owner_id,
                )
                .values(journey_id=journey_id)
            )
    return _ReviewedJourney(database_path=database_path, journey_id=journey_id)


@pytest.fixture(scope="module")
def reviewed_journey(
    migrated_database_template: Path, tmp_path_factory: pytest.TempPathFactory
) -> _ReviewedJourney:
    """Build the one reviewed journey the mounted ceiling tests copy.

    Args:
        migrated_database_template: Session database migrated with `alembic upgrade head`.
        tmp_path_factory: Factory for this module's private directory.

    Returns:
        The reviewed journey's database path and journey identifier.
    """
    directory = tmp_path_factory.mktemp("mounted-ceiling-journey")
    database_path = directory / "roleward-mounted-ceilings.sqlite3"
    shutil.copyfile(migrated_database_template, database_path)
    return _build_reviewed_journey(database_path)


def _copy_journey(journey: _ReviewedJourney, destination: Path) -> Path:
    """Copy the module's reviewed database into a test's own file.

    Args:
        journey: The module-reviewed journey.
        destination: Fresh path this test owns, under pytest's temporary directory.

    Returns:
        The copied database path.
    """
    shutil.copyfile(journey.database_path, destination)
    return destination


def _signed_in(harness: _MountedHarness) -> Session:
    """Sign the synthetic learner in to a freshly served application.

    Args:
        harness: Mounted application whose client receives the session cookie.

    Returns:
        The session view carrying the owner and CSRF token.
    """
    return sign_in(harness.client, email=LEARNER_EMAIL, password=PASSWORD)


def _scope_of(session: Session, journey_id: str) -> Scope:
    """Build the owner-and-journey scope the routes derive from the same values.

    Args:
        session: Signed-in principal.
        journey_id: Journey the path names.

    Returns:
        The scope a scoped store adopts for test inspection.
    """
    return Scope(owner_id=session.owner_id, journey_id=journey_id)


def _generate_and_approve(
    harness: _MountedHarness, session: Session, journey_id: str
) -> tuple[PlanVersion, int]:
    """Generate one draft plan and activate it through the mounted routes.

    Args:
        harness: Mounted application under test.
        session: Signed-in principal.
        journey_id: Journey the plan belongs to.

    Returns:
        The approved plan contract and the version the approval wrote.

    Raises:
        AssertionError: If either route refuses the request.
    """
    store = SqliteRecordStore(harness.engine)
    scope = _scope_of(session, journey_id)
    journey = store.read_journey(scope, journey_id)
    started = harness.client.post(
        _plans_path(journey_id),
        json={"expected_journey_version": journey.version},
        headers=_write_headers(session, PLAN_KEY),
    )
    assert started.status_code == 201, started.text
    receipt = as_object(started.json()["result"])
    plan_id = as_text(receipt["plan_id"])
    draft_version = as_int(receipt["plan_version"])
    approved = harness.client.post(
        f"{_plans_path(journey_id)}/{draft_version}/approve",
        json={"expected_version": draft_version, "acknowledge_uncovered": True},
        headers=_write_headers(session, APPROVAL_KEY),
    )
    assert approved.status_code == 200, approved.text
    version = as_int(as_object(approved.json()["result"])["plan_version"])
    plans = [
        record.payload
        for record in store.list(scope, RecordType.PLAN)
        if isinstance(record.payload, PlanVersion) and record.payload.id == plan_id
    ]
    assert len(plans) == 1
    plan = plans[0]
    assert plan.approval_state is PlanApprovalState.APPROVED
    return plan, version


def _assert_budget_refused(response: httpx.Response, *, operation: str, limit: int) -> None:
    """Prove one mounted refusal is the typed 429 with a matching `Retry-After`.

    Args:
        response: Response the mounted route returned.
        operation: Registered operation name the refusal must name.
        limit: Family ceiling the refusal must report.

    Raises:
        AssertionError: If the status, header or envelope is not the documented refusal.
    """
    assert response.status_code == 429, response.text
    retry_after = response.headers.get("Retry-After")
    assert retry_after is not None and int(retry_after) >= 1
    envelope = FailureEnvelope.model_validate(response.json())
    assert envelope.result.code is ErrorCode.BUDGET_EXCEEDED
    assert envelope.result.retryable is True
    assert envelope.result.details == {
        "operation": operation,
        "limit": limit,
        "retry_after_seconds": int(retry_after),
    }


def _family_usage(harness: _MountedHarness, scope: Scope, family: OperationFamily) -> int:
    """Read the live family counter the mounted ledger reports for one scope.

    Args:
        harness: Mounted application under test.
        scope: Owner and journey whose counter is read.
        family: Operation family to read.

    Returns:
        The admitted operations still inside the configured window.
    """
    return harness.ledger.usage(scope, family, now=datetime.now(UTC))


def _seed_tutor_session(harness: _MountedHarness, scope: Scope) -> SessionId:
    """Seed one active session whose lesson and pack let the tutor runtime start a turn.

    Args:
        harness: Mounted application whose engine receives the synthetic records.
        scope: Owner and journey the records belong to.

    Returns:
        The seeded session identifier the mounted turn path addresses. The lesson and pack come
        from the frozen `backend-01` scenario, so the turn reaches the tutor runtime's model step
        with no real source or provider involved.
    """
    scenario = load_scenario(SCENARIO_ID)
    assert scenario.pack is not None, f"{SCENARIO_ID} must carry a source pack"
    pack = LessonSourcePack.model_validate(scenario.pack)
    objective = LearningObjective(
        id=pack.objective_id,
        target_id="skill:api-idempotency",
        observable_action="Design an idempotent write path with a replay from a stored outcome.",
        essential=True,
        evidence_criteria=("A request key and a stored outcome are named.",),
        version=pack.objective_version,
    )
    activity = Activity(
        id=pack.activity_id,
        title="Design the idempotent write path",
        activity_type="project",
        objective_ids=(objective.id,),
        minutes=90,
        deliverable="A written design of the request key, transaction boundary and replay.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )
    rubric = Rubric(
        id=TUTOR_RUBRIC,
        activity_id=activity.id,
        version="1",
        criteria=(
            RubricCriterion(
                id="rubric:mounted-request-key",
                statement="Names the request key and the stored outcome it replays.",
                observable_evidence="The design names both and explains the duplicate request.",
                required=True,
                critical=False,
            ),
        ),
    )
    lesson = Lesson(
        activity_id=activity.id,
        version=1,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        objective_id=objective.id,
        objective_version=objective.version,
        rubric_version=rubric.version,
        body="## Idempotent writes\n\nA request key makes a repeated write answer once.",
        exercise="Design the request key, the transaction boundary and the replay.",
    )
    records = SqliteRecordStore(harness.engine)
    committed_at = datetime.now(UTC)
    for payload in (objective, activity, rubric, pack):
        records.put(scope, payload.id, payload, created_at=committed_at, expected_version=None)
    SqliteLessonStore(harness.engine).commit_lesson(
        scope,
        LessonCommit(
            lesson=lesson,
            rubric_id=rubric.id,
            pack_status=pack.status,
            accepted_limited_pack=True,
            limited_objective_ids=(),
            expected_version=None,
            created_at=committed_at,
        ),
    )
    session = StudySession(
        id=TUTOR_SESSION,
        activity_id=activity.id,
        lesson_version=lesson.version,
        pack=SourcePackRef(pack_id=pack.id, version=pack.version),
        status=StudySessionStatus.ACTIVE,
    )
    records.put(scope, session.id, session, created_at=committed_at, expected_version=None)
    return session.id


def test_a_mounted_plan_generation_spends_one_slot_then_refuses_the_next(
    temp_db_path: Path, reviewed_journey: _ReviewedJourney
) -> None:
    """A live plan request consumes one slot; the next at the ceiling is a typed 429."""
    database_path = _copy_journey(reviewed_journey, temp_db_path)
    with _serve_mounted(database_path, owner_plan_generation_limit=1) as harness:
        session = _signed_in(harness)
        scope = _scope_of(session, reviewed_journey.journey_id)
        store = SqliteRecordStore(harness.engine)
        journey_version = store.read_journey(scope, reviewed_journey.journey_id).version

        first = harness.client.post(
            _plans_path(reviewed_journey.journey_id),
            json={"expected_journey_version": journey_version},
            headers=_write_headers(session, FIRST_REQUEST_KEY),
        )
        assert first.status_code == 201, first.text
        assert _family_usage(harness, scope, OperationFamily.PLAN_GENERATION) == 1

        # The second request states the journey version the first commit left behind.
        journey_version = store.read_journey(scope, reviewed_journey.journey_id).version
        plans_before = len(store.list(scope, RecordType.PLAN))
        second = harness.client.post(
            _plans_path(reviewed_journey.journey_id),
            json={"expected_journey_version": journey_version},
            headers=_write_headers(session, SECOND_REQUEST_KEY),
        )
        _assert_budget_refused(second, operation=GENERATE_PLAN, limit=1)
        assert len(store.list(scope, RecordType.PLAN)) == plans_before
        # A read of the same journey has no counted family, so the spent ceiling does not affect it.
        listed = harness.client.get(_plans_path(reviewed_journey.journey_id))
        assert listed.status_code == 200, listed.text


def test_a_mounted_research_run_spends_one_slot_then_refuses_the_next(
    temp_db_path: Path, reviewed_journey: _ReviewedJourney
) -> None:
    """A live preparation that needs research consumes one slot; the next is a typed 429."""
    database_path = _copy_journey(reviewed_journey, temp_db_path)
    with _serve_mounted(
        database_path, owner_plan_generation_limit=5, owner_research_run_limit=1
    ) as harness:
        session = _signed_in(harness)
        scope = _scope_of(session, reviewed_journey.journey_id)
        plan, approved_version = _generate_and_approve(
            harness, session, reviewed_journey.journey_id
        )
        activity = plan.weeks[0].activities[0]
        surface = getattr(harness.application.state, NOTEBOOK_SURFACE_ATTRIBUTE)
        object.__setattr__(surface, "_fixture_research", _NoSourceResearch())
        body: dict[str, object] = {
            "plan_id": plan.id,
            "plan_version": approved_version,
            "objective_id": activity.objective_ids[0],
            "domain_hints": [],
        }
        path = _prepare_path(reviewed_journey.journey_id, activity.id)
        first = harness.client.post(
            path, json=body, headers=_write_headers(session, FIRST_REQUEST_KEY)
        )
        assert first.status_code == 200, first.text
        assert _family_usage(harness, scope, OperationFamily.RESEARCH_RUN) == 1

        packs_before = len(SqliteRecordStore(harness.engine).list(scope, RecordType.PACK))
        # The owner asks for research again, so this second preparation needs a run, and the spent
        # ceiling is what refuses it: an unchanged request alone would be a reuse that spends none.
        second = harness.client.post(
            path,
            json={**body, "research_again": True},
            headers=_write_headers(session, SECOND_REQUEST_KEY),
        )
        _assert_budget_refused(second, operation=PREPARE_SOURCE_PACK, limit=1)
        assert len(SqliteRecordStore(harness.engine).list(scope, RecordType.PACK)) == packs_before


def test_a_mounted_tutor_turn_spends_one_slot_then_refuses_the_next(
    temp_db_path: Path, reviewed_journey: _ReviewedJourney
) -> None:
    """A live turn consumes one slot; a different turn at the ceiling is a typed 429."""
    database_path = _copy_journey(reviewed_journey, temp_db_path)
    with _serve_mounted(database_path, owner_tutor_turn_limit=1) as harness:
        session = _signed_in(harness)
        scope = _scope_of(session, reviewed_journey.journey_id)
        session_id = _seed_tutor_session(harness, scope)
        body = {
            "expected_turn_index": 1,
            "message": "Explain the replay path for an idempotent write.",
            "requested_assistance": "unassisted",
        }
        path = _turn_path(session_id)

        first = harness.client.post(
            path, json=body, headers=_write_headers(session, FIRST_REQUEST_KEY)
        )
        assert first.status_code == 202, first.text
        assert _family_usage(harness, scope, OperationFamily.TUTOR_TURN) == 1

        second = harness.client.post(
            path, json=body, headers=_write_headers(session, SECOND_REQUEST_KEY)
        )
        _assert_budget_refused(second, operation=TUTOR_TURN, limit=1)


def test_a_mounted_export_spends_one_slot_then_refuses_a_new_request(
    temp_db_path: Path, reviewed_journey: _ReviewedJourney
) -> None:
    """A live export consumes one slot; a new export at the ceiling is a typed 429."""
    database_path = _copy_journey(reviewed_journey, temp_db_path)
    with _serve_mounted(
        database_path, owner_plan_generation_limit=5, owner_export_limit=1
    ) as harness:
        session = _signed_in(harness)
        scope = _scope_of(session, reviewed_journey.journey_id)
        _plan, approved_version = _generate_and_approve(
            harness, session, reviewed_journey.journey_id
        )
        path = _export_path(reviewed_journey.journey_id)
        body = {"plan_version": approved_version}

        first = harness.client.post(
            path, json=body, headers=_write_headers(session, FIRST_REQUEST_KEY)
        )
        assert first.status_code == 201, first.text
        assert _family_usage(harness, scope, OperationFamily.EXPORT) == 1

        # The same replay key is one operation: it returns the filed note and spends no second slot.
        replay = harness.client.post(
            path, json=body, headers=_write_headers(session, FIRST_REQUEST_KEY)
        )
        assert replay.status_code == 201, replay.text
        assert _family_usage(harness, scope, OperationFamily.EXPORT) == 1

        second = harness.client.post(
            path, json=body, headers=_write_headers(session, SECOND_REQUEST_KEY)
        )
        _assert_budget_refused(second, operation=EXPORT_JOURNEY, limit=1)
