"""INF-A04 acceptance tests: the one bounded executor that runs a queued analysis job.

INF-A03 admits durable work and answers `202`; `roleward.api.analysis_worker` claims exactly one
such row per tick and executes it through the typed analysis service. Each test proves one clause of
the card against a real migrated SQLite file, the committed synthetic fixtures and a scripted model:

* two claimants cannot both dispatch: while the first is inside its provider call the second takes
  nothing, calls nothing and does not block;
* a live lease is left alone and an expired one is reclaimed with an advanced generation;
* a restart runs only the work nobody dispatched and keeps the result that was already committed;
* a run that already holds its `analysis_committed` checkpoint is re-rendered with no model call;
* a claimant that lost its lease mid-call publishes nothing — not a phase, not an error, not a
  completed work item;
* a deletion mid-flight leaves no completed work item, because the cascade removed the row;
* status reads answer while the scripted provider call is in flight, inside the same thread, and the
  phases published are the boundaries the attempt really crossed;
* a failed run publishes its closed error code and stores no result;
* a dispatch marker without a committed receipt reports `interrupted` and calls nothing;
* a review parent is claimed and executed: one tick appends its three stage children, calls the
  scripted model once per stage and leaves the parent in its terminal state;
* the worker is off by default and, when enabled, stops inside the lifespan's join bound;
* an enabled application composes that worker with the aggregate reservation port over its own
  engine, a disabled one builds neither the worker nor the port, and one tick of the composed worker
  holds spend before its scripted call and settles the hold once after it;
* the composition hands the worker the review strategy the published two-way flag selects, and a
  default deployment composes the serial chain;
* the typed service's pinned entry point accepts the operation name the admission recorded and
  refuses pins that are not the run's own;
* a queued job the worker completes is readable through the requirements route with the same
  document the synchronous path returns, while a review parent stays refused and a run of another
  account stays invisible.

INF-A05 adds the dispatch transaction and the explicit retry's evidence: the spend hold is taken and
the dispatch marker stamped before the provider call and the hold is settled once after it; an
expired dispatch with no receipt is recovered as `interrupted` with the unknown charge recorded at
the hold's ceiling; a status poll after that recovery calls nothing; a budget refusal publishes a
closed failure with no call and no marker; and a second settlement of one hold answers `unknown` and
never recharges.

INF-A05R2 closes the budget-safety gap that settlement left: a settled dispatch also appends one
spend-ledger row for its run, priced from the usage that run recorded or `unknown` with no figure
when it recorded none, so recorded spend is what the next admission counts. These tests read the
`spend_ledger` rows a tick wrote: a known settlement appends one priced row, an unreported one an
`unknown` row that is never zero, a repeated settlement appends nothing, and two sequential
dispatches can no longer both spend the final allocation because the first one's charge is visible.

INF-A06R leaves the review coverage with the executor that now runs it: the worker claims a review
parent, appends its stages and calls the scripted model, so nothing an admission queues is left
unclaimed. The same repair composes `ReviewOptions` from the published two-way setting, which is why
the last two tests read the strategy the application actually built.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the advert and CV text is the frozen `backend-01` scenario, the gateway is the
committed scripted adapter behind a recorder, and no test sleeps, opens a socket or calls a real
provider. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, select, update

from roleward.adapters.persistence.spend import SqliteSpendLedger
from roleward.adapters.persistence.spend_reservations import (
    Reservation,
    ReservationRequest,
    SpendReservationPort,
    SqliteSpendReservations,
)
from roleward.adapters.persistence.sqlite.analysis_runs import (
    AnalysisRunStage,
    SqliteAnalysisRuns,
    StoredAnalysisRun,
)
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    RETRYABLE_WORK_STATES,
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    WorkItemPhase,
    WorkItemStage,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    ANALYSIS_WORK_ITEMS,
    JOURNEYS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    SESSIONS,
    SPEND_LEDGER,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.analysis import (
    NO_RESULT_MESSAGE,
    AnalysisService,
    build_analysis_service,
    fixture_gateway,
)
from roleward.api.analysis_operations import (
    AdmissionRequest,
    AdmittedOperation,
    AnalysisOperationAdmission,
)
from roleward.api.analysis_worker import (
    UNREPORTED_MODEL,
    AnalysisWorker,
    DispatchBudget,
    ReviewOptions,
    WorkerLimits,
    WorkerTick,
)
from roleward.api.app import (
    ANALYSIS_WORKER_JOIN_SECONDS,
    ANALYSIS_WORKER_THREAD_NAME,
    create_app,
)
from roleward.api.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME, hash_session_token
from roleward.api.settings import Settings, TelemetryMode
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.live import SpendBasis
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.model_gateway import (
    MAX_ANALYSIS_CALLS,
    MAX_EXTRACTION_CONTEXT_TOKENS,
    MAX_EXTRACTION_OUTPUT_TOKENS,
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime.errors import ProviderFailure, ValidationFailure
from roleward.engine.runtime.ingestion import mint_run_id
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.live_budget import CallCeiling
from roleward.engine.runtime.llm_pricing import price_micro_usd

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the served application answers on; `https` keeps the session cookie's `Secure` scope.
BASE_URL: Final[str] = "https://testserver"

#: The one synthetic principal and the journey everything is scoped to.
OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-0000000000a1"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000a2"
EMAIL: Final[str] = "synthetic-worker-learner@example.test"
SESSION_ID: Final[str] = "session:0190f3a0-0000-7000-8000-0000000000a3"
SESSION_TOKEN: Final[str] = "synthetic-worker-session-token"
CSRF_TOKEN: Final[str] = "synthetic-worker-csrf-token"

#: The immutable scope every admission, read and worker tick of this module acts under.
SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=JOURNEY)

#: The frozen scenario and the three saved inputs the tests admit work over.
SCENARIO: Final[str] = "backend-01"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"
JOB_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"
OTHER_JOB_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000b1"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000b2"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
JOB_KEY: Final[str] = "infer-worker-job-0001"
SECOND_JOB_KEY: Final[str] = "infer-worker-job-0002"
REVIEW_KEY: Final[str] = "infer-worker-review-0001"
SYNC_JOB_KEY: Final[str] = "infer-worker-sync-0001"
FOREIGN_KEY: Final[str] = "infer-worker-foreign-0001"
RETRY_JOB_KEY: Final[str] = "infer-worker-retry-0001"

#: A second owner, and its one active journey, that this module's reads never address.
FOREIGN_OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-0000000000b3"
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000b4"
FOREIGN_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000b5"

#: That owner's scope: deliberately another account whose run this module's learner never sees.
FOREIGN_SCOPE: Final[Scope] = Scope(owner_id=FOREIGN_OWNER, journey_id=FOREIGN_JOURNEY)

#: The instant the seeded rows and the injected clock start from.
START: Final[datetime] = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

#: Session timestamps; the fixture session never expires inside these tests.
SEEDED_AT: Final[datetime] = START - timedelta(hours=1)
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Lease every worker of this module claims under, in whole seconds.
LEASE_SECONDS: Final[int] = 30

#: Bound on every intra-test wait: a wrong turn fails the test instead of hanging the suite.
WAIT_SECONDS: Final[float] = 10.0


@dataclass(frozen=True, slots=True)
class _Clock:
    """Injected clock the worker, the store and the service read their instants from.

    Attributes:
        now: The instant every read returns; tests move it by hand so no test sleeps.
    """

    now: datetime = START

    def __call__(self) -> datetime:
        """Return the current instant of this test.

        Returns:
            The instant the clock was last set to.
        """
        return self.now

    def plus(self, seconds: int) -> _Clock:
        """Return a sibling clock moved forward, leaving this one untouched.

        Args:
            seconds: How far ahead the sibling starts.

        Returns:
            A new clock at `now + seconds`.
        """
        return _Clock(now=self.now + timedelta(seconds=seconds))


class _RecordingGateway:
    """Model gateway double that records every call and can run a hook inside one.

    The hook runs while the model call is in flight — after the call is recorded and before the
    scripted response is resolved — which is what lets a test observe the queue from inside the one
    place a provider call occupies.

    Attributes:
        calls: Task slug of every generation, in call order.
        on_generate: Hook run at the start of each generation, or `None`.
        failure: Typed failure to raise instead of answering, or `None` to answer normally.
        reported_usage: Usage the answer should report instead of the scripted one, or `None` to
            report exactly what the fixture recorded.
    """

    def __init__(self, inner: ModelGateway) -> None:
        """Bind the double to the scripted gateway that performs the real fixture work.

        Args:
            inner: Gateway answering the committed fixture responses.
        """
        self._inner = inner
        self.calls: list[str] = []
        self.on_generate: Callable[[], None] | None = None
        self.failure: ProviderFailure | None = None
        self.reported_usage: Usage | None = None

    def capabilities(self) -> Capabilities:
        """Return the capability record the scripted gateway reports.

        Returns:
            The static fixture capability record.
        """
        return self._inner.capabilities()

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Record the call, run the hook, then answer or raise as configured.

        Args:
            task: Task slug selecting the prompt and the scripted response.
            context: Prompt-ready engine context.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget.

        Returns:
            The scripted gateway's validated result, reported with the usage a test asked for when
            it set one: a fixture records no usage, so a test that proves a priced ledger row
            supplies the figures itself.

        Raises:
            ProviderFailure: The configured failure, when one was set.
        """
        self.calls.append(task)
        if self.on_generate is not None:
            self.on_generate()
        if self.failure is not None:
            raise self.failure
        result = self._inner.generate(task, context, output_schema, limits)
        if self.reported_usage is None:
            return result
        return replace(result, usage=self.reported_usage)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse to stream, because no fixture analysis streams.

        Args:
            task: Task slug; unused.
            context: Prompt-ready context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always.
        """
        del task, context, limits
        raise NotImplementedError("the fixture analysis service does not stream")


class _RecordingWorkItems(AnalysisWorkItemStore):
    """Registry double that records the phase every published write left behind.

    The worker publishes phases through this one accessor, so recording its results is the cheapest
    way to prove the boundaries a tick crossed without adding an observation seam to the worker.

    Attributes:
        phases: Execution marker of each stored write, in publish order.
        states: State of each stored write, in publish order.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the recorder to the engine the worker claims over.

        Args:
            engine: Engine over this test's migrated database.
        """
        super().__init__(engine)
        self.phases: list[WorkItemPhase | None] = []
        self.states: list[WorkItemState] = []

    def publish(
        self,
        item: AnalysisWorkItem,
        *,
        holder: str,
        generation: int,
        now: datetime,
        state: WorkItemState | None = None,
        phase: WorkItemPhase | None = None,
        error_code: ErrorCode | None = None,
    ) -> AnalysisWorkItem:
        """Publish one write and record what it left on the row.

        Args:
            item: The claimed row this write is fenced by.
            holder: Claimant identity the row's token must name.
            generation: Attempt generation the caller believes it holds.
            now: Publication instant supplied by the caller's clock.
            state: State to publish, or `None` to leave the stored one.
            phase: Execution marker to publish, or `None` to leave the stored one.
            error_code: Closed failure code to record, or `None` to leave the stored one.

        Returns:
            The stored row, decoded.
        """
        written = super().publish(
            item,
            holder=holder,
            generation=generation,
            now=now,
            state=state,
            phase=phase,
            error_code=error_code,
        )
        self.phases.append(written.phase)
        self.states.append(written.state)
        return written


@dataclass(frozen=True, slots=True)
class _Harness:
    """One migrated database with its stores, admission boundary, gateway and clock.

    Attributes:
        engine: This test's migrated SQLite engine.
        store: Scope-filtered record store over it.
        catalog: Reviewed catalog, already seeded by the fixture.
        runs: Durable analysis-run store.
        work_items: Work-item registry (the plain one, for staging and reading rows).
        admission: Admission boundary the tests start operations through.
        gateway: Recording gateway every worker of this test resolves.
        clock: Injected clock all three components read.
        scope: The immutable owner-and-journey scope.
    """

    engine: Engine
    store: SqliteRecordStore
    catalog: SqliteKnowledgeCatalog
    runs: SqliteAnalysisRuns
    work_items: AnalysisWorkItemStore
    admission: AnalysisOperationAdmission
    gateway: _RecordingGateway
    clock: _Clock
    scope: Scope


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def harness(engine: Engine) -> _Harness:
    """Seed one principal, its saved inputs and the reviewed catalog.

    Args:
        engine: This test's migrated engine.

    Returns:
        The composed harness, whose gateway records every generation and calls nothing outside the
        committed fixtures.
    """
    _seed(engine)
    _store_source(engine, source_id=JOB_SOURCE_ID, kind=JOB_TEXT_KIND, title="Synthetic advert")
    _store_source(
        engine, source_id=OTHER_JOB_SOURCE_ID, kind=JOB_TEXT_KIND, title="Synthetic second advert"
    )
    _store_source(engine, source_id=CV_SOURCE_ID, kind=CANDIDATE_TEXT_KIND, title="Synthetic CV")
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: START)
    catalog.seed_committed_catalog()
    gateway = _RecordingGateway(fixture_gateway(catalog))
    return _Harness(
        engine=engine,
        store=SqliteRecordStore(engine),
        catalog=catalog,
        runs=SqliteAnalysisRuns(engine),
        work_items=AnalysisWorkItemStore(engine),
        admission=AnalysisOperationAdmission(engine),
        gateway=gateway,
        clock=_Clock(),
        scope=SCOPE,
    )


def _settings(
    database_path: Path, *, worker_enabled: bool, two_way_enabled: bool = False
) -> Settings:
    """Build fixture-mode settings pointing at one migrated database.

    Args:
        database_path: SQLite file the application should use.
        worker_enabled: Whether this configuration starts the queued-analysis executor.
        two_way_enabled: Whether this configuration opts a claimed review into the two-extraction
            overlap, off by default exactly as the published setting is.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
        analysis_worker_enabled=worker_enabled,
        analysis_review_two_way_enabled=two_way_enabled,
    )


def _service(harness: _Harness) -> AnalysisService:
    """Compose one analysis service over this harness, as a request or a worker would.

    Args:
        harness: Engine, stores, catalog and gateway of this test.

    Returns:
        A service whose facade never mints a run identifier on the pinned path, because the run
        identifier is the one the admission reserved.
    """
    return build_analysis_service(
        store=harness.store,
        runs=SqliteAnalysisRuns(harness.engine),
        catalog=harness.catalog,
        new_run_id=mint_run_id,
        clock=harness.clock,
        gateway=harness.gateway,
    )


def _worker(
    harness: _Harness,
    *,
    holder: str,
    clock: _Clock | None = None,
    work_items: AnalysisWorkItemStore | None = None,
    budget: DispatchBudget | None = None,
) -> AnalysisWorker:
    """Build one worker with fresh stores, which is what a restarted process has.

    Args:
        harness: Engine, gateway and clock of this test.
        holder: Claimant identity the worker claims under.
        clock: Clock the worker and its service read, or this harness's clock.
        work_items: Registry to claim through, or a fresh one over the harness engine.
        budget: Spend port and worst-case ceiling the worker reserves before its call, or `None`
            for a worker with no budget admission.

    Returns:
        The composed worker. Nothing is running until `run_once` or `run` is called.
    """
    return AnalysisWorker(
        work_items=AnalysisWorkItemStore(harness.engine) if work_items is None else work_items,
        runs=SqliteAnalysisRuns(harness.engine),
        service=_service(harness),
        clock=harness.clock if clock is None else clock,
        holder=holder,
        limits=WorkerLimits(lease_seconds=LEASE_SECONDS),
        budget=budget,
    )


def _seed(engine: Engine) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(sa.insert(OWNERS).values(owner_id=OWNER, created_at=issued_at))
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=OWNER,
                email=EMAIL,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=SESSION_ID,
                owner_id=OWNER,
                token_hash=hash_session_token(SESSION_TOKEN),
                csrf_token=CSRF_TOKEN,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=JOURNEY,
                owner_id=OWNER,
                mode="interview_sprint",
                status="active",
                title="Synthetic worker sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=issued_at,
                version=1,
            )
        )


def _seed_foreign_journey(engine: Engine) -> None:
    """Seed another owner and its one active journey, which this module's requests never address.

    Args:
        engine: This test's engine. The owner row carries no credential or session, because no
            request signs in as it: the run is admitted directly. `0003` allows one active journey
            per owner, so the second owner is what lets a second journey exist.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(sa.insert(OWNERS).values(owner_id=FOREIGN_OWNER, created_at=issued_at))
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=FOREIGN_JOURNEY,
                owner_id=FOREIGN_OWNER,
                mode="interview_sprint",
                status="active",
                title="Synthetic foreign sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=issued_at,
                version=1,
            )
        )


def _scenario_text(kind: str) -> str:
    """Return one frozen synthetic text of the committed scenario.

    Args:
        kind: `job_text` or `candidate_text`.

    Returns:
        The scenario text at its frozen version.

    Raises:
        AssertionError: If the scenario does not carry that text.
    """
    scenario = load_scenario(SCENARIO)
    text = scenario.job_text if kind == JOB_TEXT_KIND else scenario.candidate_text
    assert text is not None, f"{SCENARIO} must carry a {kind} fixture"
    return text


def _store_source(
    engine: Engine, *, source_id: str, kind: str, title: str, scope: Scope = SCOPE
) -> None:
    """Store one captured synthetic text in a fixture journey.

    Args:
        engine: This test's engine.
        source_id: Snapshot identifier.
        kind: Snapshot kind, `job_text` or `candidate_text`.
        title: Human-readable title.
        scope: Journey the snapshot belongs to; the module's own journey unless a test stages a
            foreign one.
    """
    normalised = NormalisedText(_scenario_text(kind))
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind=kind,
            title=title,
            locator="private://synthetic-worker-fixture",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=START,
            applicability="synthetic worker fixture",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(scope, source_id, record, created_at=START, expected_version=None)


def _start_job(
    harness: _Harness, *, source_id: str = JOB_SOURCE_ID, key: str = JOB_KEY
) -> AdmittedOperation:
    """Admit one queued job operation over a saved advert.

    Args:
        harness: Harness whose admission boundary and clock the start uses.
        source_id: Saved advert the work analyses.
        key: Replay key the admission is recorded under.

    Returns:
        The reserved run and its queue membership.
    """
    return harness.admission.start(
        harness.scope,
        AdmissionRequest(
            kind="job",
            source_id=source_id,
            job_source_id=None,
            candidate_source_id=None,
        ),
        key,
        now=harness.clock.now,
    )


def _start_review(harness: _Harness, *, key: str = REVIEW_KEY) -> AdmittedOperation:
    """Admit one queued review operation over a saved advert and candidate.

    Args:
        harness: Harness whose admission boundary and clock the start uses.
        key: Replay key the admission is recorded under.

    Returns:
        The reserved review parent and its queue membership.
    """
    return harness.admission.start(
        harness.scope,
        AdmissionRequest(
            kind="review",
            source_id=None,
            job_source_id=JOB_SOURCE_ID,
            candidate_source_id=CV_SOURCE_ID,
        ),
        key,
        now=harness.clock.now,
    )


def _work_item(harness: _Harness, run_id: str) -> AnalysisWorkItem:
    """Read the queue row one reserved run was admitted for.

    Args:
        harness: Harness whose registry is read.
        run_id: Reserved run identifier.

    Returns:
        The stored queue row.
    """
    return harness.work_items.for_run(harness.scope, run_id)


def _stored_run(harness: _Harness, run_id: str) -> StoredAnalysisRun:
    """Read one run and its checkpoints through a fresh run store.

    Args:
        harness: Harness whose engine the read borrows.
        run_id: Run identifier to read.

    Returns:
        The stored run with its checkpoints, oldest first.
    """
    return SqliteAnalysisRuns(harness.engine).stored_run(harness.scope, run_id)


def _result_document(harness: _Harness, run_id: str) -> dict[str, object]:
    """Return the rendered result document one run stored at `result_ready`.

    Args:
        harness: Harness whose engine the read borrows.
        run_id: Run identifier to read.

    Returns:
        The stored result document, as JSON-shaped values.

    Raises:
        AssertionError: If the run never stored a result document.
    """
    checkpoint = _stored_run(harness, run_id).checkpoint_at(AnalysisRunStage.RESULT_READY)
    assert checkpoint is not None, f"{run_id} stored no result document"
    return dict(checkpoint.payload)


def _work_rows(engine: Engine) -> list[sa.Row[tuple[object, ...]]]:
    """Read every queue row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        The raw rows.
    """
    with read_transaction(engine) as connection:
        return list(
            connection.execute(
                select(ANALYSIS_WORK_ITEMS).order_by(ANALYSIS_WORK_ITEMS.c.work_item_id)
            ).all()
        )


def _run_rows(engine: Engine) -> list[sa.Row[tuple[object, ...]]]:
    """Read every operation-run row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        The raw rows.
    """
    with read_transaction(engine) as connection:
        return list(
            connection.execute(select(OPERATION_RUNS).order_by(OPERATION_RUNS.c.run_id)).all()
        )


def _checkpoint_count(engine: Engine) -> int:
    """Count the checkpoint rows this test's database holds.

    Args:
        engine: This test's engine.

    Returns:
        The row count.
    """
    with read_transaction(engine) as connection:
        return int(
            connection.execute(
                select(func.count()).select_from(OPERATION_RUN_CHECKPOINTS)
            ).scalar_one()
        )


def _rewind_to_committed_analysis(harness: _Harness, run_id: str) -> None:
    """Put one run back into the state a process killed before rendering leaves behind.

    The attempt committed its analysis and then stopped before the result document was written. The
    fixture reproduces that state directly — the result checkpoint is removed and the queue row is
    queued again — because this card adds no way to stop the typed commit halfway, and inventing one
    would be test-only product code.

    Args:
        harness: Harness whose engine is written.
        run_id: Run whose rendered result is removed and whose queue row is requeued.
    """
    with write_transaction(harness.engine) as connection:
        connection.execute(
            delete(OPERATION_RUN_CHECKPOINTS).where(
                OPERATION_RUN_CHECKPOINTS.c.run_id == run_id,
                OPERATION_RUN_CHECKPOINTS.c.stage == AnalysisRunStage.RESULT_READY.value,
            )
        )
        connection.execute(
            update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.run_id == run_id)
            .values(
                state=WorkItemState.QUEUED.value,
                phase=WorkItemPhase.QUEUED.value,
                revision=ANALYSIS_WORK_ITEMS.c.revision + 1,
                lease_token=None,
                lease_expires_at=None,
                error_code=None,
            )
        )


def _worker_threads() -> list[threading.Thread]:
    """Return every live thread carrying the executor's documented name.

    Returns:
        The matching threads, which is exactly one while an enabled deployment serves requests.
    """
    return [
        thread for thread in threading.enumerate() if thread.name == ANALYSIS_WORKER_THREAD_NAME
    ]


def _expected_dispatch_ceiling() -> int:
    """Price the documented worst case of one queued dispatch, in integer micro-USD.

    The composition's hold has to cover every call the run's budget permits at the Engine Spec
    token ceilings, so the expected figure is derived from the published constants rather than
    from a provider reply. It is the contract a composed budget must not sit below.

    Returns:
        The conservative cost of one dispatch, in integer micro-USD.
    """
    return CallCeiling(
        context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
        output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
        calls=MAX_ANALYSIS_CALLS,
    ).estimate_micro_usd


def _await_work_state(
    harness: _Harness, run_id: str, *, expected: WorkItemState = WorkItemState.COMPLETE
) -> WorkItemState:
    """Wait for the serving application's worker to leave one row in the expected state.

    Args:
        harness: Harness whose registry is polled for the row.
        run_id: Reserved run identifier whose queue row is watched.
        expected: State one tick publishes when it finishes the row.

    Returns:
        The state the row held when the wait succeeded.

    Raises:
        AssertionError: If the row never reaches the state inside `WAIT_SECONDS`, so a wrong turn
            fails the test instead of hanging the suite.
    """
    deadline = time.monotonic() + WAIT_SECONDS
    state = _work_item(harness, run_id).state
    while state is not expected and time.monotonic() < deadline:
        time.sleep(0.01)
        state = _work_item(harness, run_id).state
    assert state is expected, f"the worker left {run_id} in {state.value}"
    return state


def test_two_claimants_produce_at_most_one_active_dispatch(harness: _Harness) -> None:
    """While one claim is inside its provider call, a second claimant dispatches nothing."""
    admitted = _start_job(harness)
    entered = threading.Event()
    release = threading.Event()

    def hold() -> None:
        """Signal that the call was entered and wait for the test to release it."""
        entered.set()
        assert release.wait(timeout=WAIT_SECONDS), "the scripted call was never released"

    harness.gateway.on_generate = hold
    first_ticks: list[WorkerTick] = []

    def run_first() -> None:
        """Run one tick of the first claimant on its own thread."""
        first_ticks.append(_worker(harness, holder="worker:one").run_once(now=harness.clock.now))

    thread = threading.Thread(target=run_first, name="infer-worker-one", daemon=True)
    thread.start()
    try:
        assert entered.wait(timeout=WAIT_SECONDS), "the first claimant never reached the provider"
        # The second claimant polls while the first is inside the call. It must take nothing, and it
        # must not block or raise: the first holds no write transaction across the call.
        second = _worker(harness, holder="worker:two").run_once(now=harness.clock.now)
    finally:
        release.set()
        thread.join(timeout=WAIT_SECONDS)

    assert not thread.is_alive()
    assert second == WorkerTick(claimed=None, state=None, called_provider=False)
    assert len(first_ticks) == 1
    assert first_ticks[0].claimed == admitted.work_item_id
    assert first_ticks[0].state is WorkItemState.COMPLETE
    assert first_ticks[0].called_provider is True
    # Exactly one dispatch: one recorded generation and one committed analysis.
    assert len(harness.gateway.calls) == 1
    run = _stored_run(harness, admitted.run_id)
    assert [checkpoint.stage for checkpoint in run.checkpoints] == [
        AnalysisRunStage.ANALYSIS_COMMITTED,
        AnalysisRunStage.RESULT_READY,
    ]
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.COMPLETE
    assert item.attempt_generation == 1


def test_a_live_lease_is_refused_and_an_expired_one_is_reclaimed(harness: _Harness) -> None:
    """A live claim is left alone; once it has lapsed, the next claimant takes and runs it."""
    admitted = _start_job(harness)
    staged = harness.work_items.claim_next(
        holder="worker:one", now=harness.clock.now, lease_seconds=LEASE_SECONDS
    )
    assert staged is not None
    assert staged.work_item_id == admitted.work_item_id

    blocked = _worker(harness, holder="worker:two").run_once(now=harness.clock.now)

    assert blocked == WorkerTick(claimed=None, state=None, called_provider=False)
    assert harness.gateway.calls == []
    live = _work_item(harness, admitted.run_id)
    assert live.attempt_generation == staged.attempt_generation
    assert live.lease_token == staged.lease_token
    assert live.state is WorkItemState.RUNNING

    lapsed = harness.clock.plus(LEASE_SECONDS + 1)
    tick = _worker(harness, holder="worker:two", clock=lapsed).run_once(now=lapsed.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.COMPLETE
    assert tick.called_provider is True
    assert len(harness.gateway.calls) == 1
    reclaimed = _work_item(harness, admitted.run_id)
    assert reclaimed.attempt_generation == staged.attempt_generation + 1
    assert reclaimed.lease_token is None
    assert reclaimed.lease_expires_at is None


def test_a_restart_runs_only_unsent_work_and_keeps_the_committed_result(
    harness: _Harness,
) -> None:
    """A fresh process picks up undispatched work once, and never pays for a committed result."""
    first = _start_job(harness)
    second = _start_job(harness, source_id=OTHER_JOB_SOURCE_ID, key=SECOND_JOB_KEY)
    # A previous process claimed the first row and died before dispatching it: the queue row is
    # `running` with a lease nobody renews, and no provider call was made.
    killed = harness.work_items.claim_next(
        holder="worker:killed", now=harness.clock.now, lease_seconds=LEASE_SECONDS
    )
    assert killed is not None
    assert killed.work_item_id == first.work_item_id
    assert harness.gateway.calls == []

    later = harness.clock.plus(LEASE_SECONDS + 1)
    restarted = _worker(harness, holder="worker:restarted", clock=later)
    recovered = restarted.run_once(now=later.now)

    assert recovered.claimed == first.work_item_id
    assert recovered.state is WorkItemState.COMPLETE
    assert len(harness.gateway.calls) == 1
    # The second admission was never dispatched: it is still the queued work a restart runs.
    waiting = _work_item(harness, second.run_id)
    assert waiting.state is WorkItemState.QUEUED
    assert waiting.attempt_generation == 0
    committed = _result_document(harness, first.run_id)

    following = restarted.run_once(now=later.plus(1).now)
    idle = restarted.run_once(now=later.plus(2).now)

    assert following.claimed == second.work_item_id
    assert following.state is WorkItemState.COMPLETE
    assert len(harness.gateway.calls) == 2
    assert idle == WorkerTick(claimed=None, state=None, called_provider=False)
    assert len(harness.gateway.calls) == 2
    # The recovered attempt's result is exactly what it rendered: nothing was regenerated for it.
    assert _result_document(harness, first.run_id) == committed


def test_an_analysis_committed_checkpoint_renders_with_no_new_model_call(
    harness: _Harness,
) -> None:
    """A run stranded after its analysis re-renders its result without contacting a provider."""
    admitted = _start_job(harness)
    completed = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
    assert completed.state is WorkItemState.COMPLETE
    rendered = _result_document(harness, admitted.run_id)
    calls_before = len(harness.gateway.calls)

    _rewind_to_committed_analysis(harness, admitted.run_id)
    reraised = _work_item(harness, admitted.run_id)
    assert reraised.state is WorkItemState.QUEUED

    later = harness.clock.plus(LEASE_SECONDS + 1)
    tick = _worker(harness, holder="worker:two", clock=later).run_once(now=later.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.COMPLETE
    assert tick.called_provider is False
    assert len(harness.gateway.calls) == calls_before
    run = _stored_run(harness, admitted.run_id)
    assert [checkpoint.stage for checkpoint in run.checkpoints] == [
        AnalysisRunStage.ANALYSIS_COMMITTED,
        AnalysisRunStage.RESULT_READY,
    ]
    assert _result_document(harness, admitted.run_id) == rendered


def test_an_old_generation_cannot_publish_after_lease_loss(harness: _Harness) -> None:
    """A claimant whose lease was taken mid-call publishes nothing, not even a failure."""
    admitted = _start_job(harness)

    def steal() -> None:
        """Reclaim the row for a second claimant while the first is inside its call."""
        stolen = harness.work_items.claim_next(
            holder="worker:two",
            now=harness.clock.plus(LEASE_SECONDS + 1).now,
            lease_seconds=LEASE_SECONDS,
        )
        assert stolen is not None
        assert stolen.work_item_id == admitted.work_item_id

    harness.gateway.on_generate = steal
    loser = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)

    # The call happened, so the tick reports that it dispatched; nothing else it could report is
    # true of a row it no longer owns.
    assert loser.claimed == admitted.work_item_id
    assert loser.state is None
    assert loser.called_provider is True
    assert len(harness.gateway.calls) == 1
    current = _work_item(harness, admitted.run_id)
    assert current.state is WorkItemState.RUNNING
    assert current.attempt_generation == 2
    assert current.lease_token is not None
    assert current.lease_token.startswith("worker:two:claim:")
    # Not one publish of the losing claim reached the row.
    assert current.phase is WorkItemPhase.QUEUED
    assert current.error_code is None
    run = _stored_run(harness, admitted.run_id)
    assert run.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED) is None
    assert run.checkpoint_at(AnalysisRunStage.RESULT_READY) is None


def test_a_deletion_mid_flight_leaves_no_completed_work_item(harness: _Harness) -> None:
    """A journey deleted during the call leaves no queue row, no run and no completed item."""
    admitted = _start_job(harness)

    def delete_journey() -> None:
        """Delete the journey the attempt is scoped to, cascading its queue row and run."""
        with write_transaction(harness.engine) as connection:
            connection.execute(delete(JOURNEYS).where(JOURNEYS.c.journey_id == JOURNEY))

    harness.gateway.on_generate = delete_journey
    tick = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is None
    assert len(harness.gateway.calls) == 1
    assert _work_rows(harness.engine) == []
    assert _run_rows(harness.engine) == []
    assert _checkpoint_count(harness.engine) == 0


def test_status_reads_answer_while_the_scripted_call_is_in_flight(harness: _Harness) -> None:
    """A status read answers inside the provider call, so polling is never blocked by a tick."""
    admitted = _start_job(harness)
    observed: list[tuple[WorkItemState, WorkItemPhase | None]] = []

    def read_status() -> None:
        """Read the operation's status through the admission boundary, inside the call."""
        summary = harness.admission.read(harness.scope, admitted.run_id).summary
        observed.append((summary.state, summary.phase))

    harness.gateway.on_generate = read_status
    work_items = _RecordingWorkItems(harness.engine)
    tick = _worker(harness, holder="worker:one", work_items=work_items).run_once(
        now=harness.clock.now
    )

    assert observed == [(WorkItemState.RUNNING, WorkItemPhase.REQUESTING_MODEL)]
    # The phases published are the boundaries the attempt crossed, in the documented order.
    assert work_items.phases == [
        WorkItemPhase.LOADING_INPUTS,
        WorkItemPhase.REQUESTING_MODEL,
        WorkItemPhase.VALIDATING,
        WorkItemPhase.COMMITTING,
        WorkItemPhase.READY,
    ]
    assert tick.state is WorkItemState.COMPLETE
    final = harness.admission.read(harness.scope, admitted.run_id).summary
    assert final.state is WorkItemState.COMPLETE
    assert final.phase is WorkItemPhase.READY


def test_a_failed_run_publishes_its_closed_error_code_and_no_result(harness: _Harness) -> None:
    """A typed provider refusal becomes a closed `failed` report with no result behind it."""
    admitted = _start_job(harness)
    harness.gateway.failure = ProviderFailure(
        ErrorCode.PROVIDER_UNAVAILABLE, "synthetic provider refusal", retryable=False
    )

    tick = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.FAILED
    assert tick.called_provider is True
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.FAILED
    assert item.error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert item.lease_token is None
    assert item.lease_expires_at is None
    run = _stored_run(harness, admitted.run_id)
    assert run.status is OperationStatus.FAILED
    assert run.error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert run.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED) is None
    assert run.checkpoint_at(AnalysisRunStage.RESULT_READY) is None
    summary = harness.admission.read(harness.scope, admitted.run_id).summary
    assert summary.state is WorkItemState.FAILED
    assert summary.error_code is ErrorCode.PROVIDER_UNAVAILABLE


def test_a_review_item_is_claimed_and_executed(harness: _Harness) -> None:
    """A claimed review parent runs its three stages and reaches a terminal state."""
    # The parent is started through the same admission the additive operation route calls, so the
    # row this tick claims is the one an owner's `202` really queued.
    admitted = _start_review(harness)

    tick = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.COMPLETE
    assert tick.called_provider is True
    # Every stage the parent owes is a durable child row: nothing the admission queued is left
    # unclaimed, and each row was claimed, dispatched and settled by this one tick.
    stages = harness.work_items.children(SCOPE, admitted.work_item_id)
    assert [child.stage for child in stages] == [
        WorkItemStage.JOB,
        WorkItemStage.CANDIDATE,
        WorkItemStage.GAPS,
    ]
    assert all(child.parent_work_item_id == admitted.work_item_id for child in stages)
    assert all(child.state is WorkItemState.COMPLETE for child in stages)
    assert all(child.run_id is not None for child in stages)
    assert all(child.lease_token is None for child in stages)
    # The default composition is serial, so one scripted call per stage follows in stage order.
    assert len(harness.gateway.calls) == 3
    parent = _work_item(harness, admitted.run_id)
    assert parent.state is WorkItemState.COMPLETE
    assert parent.phase is WorkItemPhase.READY
    assert parent.lease_token is None
    assert parent.lease_expires_at is None


def test_the_worker_is_off_by_default_and_stops_within_the_lifespan_timeout(
    migrated_db_path: Path,
) -> None:
    """No worker starts with the default settings, and an enabled one stops at shutdown."""
    assert 0 < ANALYSIS_WORKER_JOIN_SECONDS <= 30
    default_app = create_app(_settings(migrated_db_path, worker_enabled=False))
    with TestClient(default_app, base_url=BASE_URL):
        assert cast("AnalysisWorker | None", default_app.state.analysis_worker) is None
        assert _worker_threads() == []

    enabled_app = create_app(_settings(migrated_db_path, worker_enabled=True))
    with TestClient(enabled_app, base_url=BASE_URL):
        serving = _worker_threads()
        assert len(serving) == 1
        assert serving[0].is_alive()
        assert cast("AnalysisWorker | None", enabled_app.state.analysis_worker) is not None
    # The lifespan set the stop event and joined the thread inside its documented bound.
    assert _worker_threads() == []


def test_the_pinned_entry_point_executes_the_admission_operation_and_refuses_foreign_pins(
    harness: _Harness,
) -> None:
    """The service accepts the admission's operation name and only the run's own pinned inputs."""
    admitted = _start_job(harness)
    service = _service(harness)
    run = harness.runs.stored_run(harness.scope, admitted.run_id)
    # The admission records its own operation name on the reserved run; the pinned entry point
    # accepts it, which is what keeps the queued run and the synchronous handler on one composition.
    assert run.operation == "analysis_operation:job"
    assert len(run.inputs) == 1

    with pytest.raises(ValidationFailure) as refused:
        service.run_pinned_job(harness.scope, run_id=admitted.run_id, inputs=())

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert harness.gateway.calls == []
    document = service.run_pinned_job(harness.scope, run_id=admitted.run_id, inputs=run.inputs)
    assert document.analysis_run_id == admitted.run_id
    assert len(harness.gateway.calls) == 1
    stored = _stored_run(harness, admitted.run_id)
    assert stored.checkpoint_at(AnalysisRunStage.RESULT_READY) is not None


def test_a_marked_dispatch_without_a_receipt_reports_interrupted(harness: _Harness) -> None:
    """A dispatch marker with no committed analysis is reported as interrupted, not re-run."""
    admitted = _start_job(harness)
    # INF-A05 writes this marker before a provider call; this card only honours it, so the test
    # stages the state the earlier dispatch left behind.
    with write_transaction(harness.engine) as connection:
        connection.execute(
            update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.run_id == admitted.run_id)
            .values(dispatch_started_at=START.isoformat())
        )

    tick = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.INTERRUPTED
    assert tick.called_provider is False
    assert harness.gateway.calls == []
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.INTERRUPTED
    assert item.lease_token is None
    assert item.lease_expires_at is None
    assert _stored_run(harness, admitted.run_id).checkpoints == ()


def test_a_committed_queued_job_is_readable_through_the_requirements_route(
    harness: _Harness, migrated_db_path: Path
) -> None:
    """A worker-completed queued job is readable as requirements; review and foreign runs refuse."""
    application = create_app(_settings(migrated_db_path, worker_enabled=False))
    cookie = {"Cookie": f"{SESSION_COOKIE_NAME}={SESSION_TOKEN}"}
    mutation_headers = {**cookie, CSRF_HEADER_NAME: CSRF_TOKEN}
    operations_path = f"/api/v1/journeys/{JOURNEY}/analysis-operations"
    analyses_path = f"/api/v1/journeys/{JOURNEY}/analyses"

    with TestClient(application, base_url=BASE_URL) as raw_client:
        # Starlette types `TestClient` against `httpx2`, which this project does not install: the
        # client falls back to the pinned `httpx` at runtime, and the cast restores that base.
        client = cast("httpx.Client", raw_client)
        queued = client.post(
            operations_path,
            json={"schema_version": 1, "kind": "job", "source_id": JOB_SOURCE_ID},
            headers={**mutation_headers, "Idempotency-Key": JOB_KEY},
        )
        assert queued.status_code == 202, queued.text
        queued_run = str(queued.json()["result"]["run_id"])

        tick = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
        assert tick.claimed is not None
        assert tick.state is WorkItemState.COMPLETE
        assert tick.called_provider is True
        assert len(harness.gateway.calls) == 1

        queued_read = client.get(f"{analyses_path}/{queued_run}/requirements", headers=cookie)
        assert queued_read.status_code == 200, queued_read.text
        assert queued_read.headers["Cache-Control"] == "no-store"
        queued_document = cast("dict[str, object]", queued_read.json()["result"])
        assert queued_document["analysis_run_id"] == queued_run
        assert queued_document["replayed"] is True

        synchronous = client.post(
            analyses_path,
            json={"kind": "job", "source_id": JOB_SOURCE_ID},
            headers={**mutation_headers, "Idempotency-Key": SYNC_JOB_KEY},
        )
        assert synchronous.status_code == 201, synchronous.text
        sync_run = str(synchronous.json()["run_id"])
        sync_read = client.get(f"{analyses_path}/{sync_run}/requirements", headers=cookie)
        assert sync_read.status_code == 200, sync_read.text
        sync_document = cast("dict[str, object]", sync_read.json()["result"])

        # The published fields are one document; only the run identity and the measured timing
        # belong to the attempt that produced it.
        assert set(queued_document) == set(sync_document)
        compared = (
            "source_id",
            "source_version",
            "content_hash",
            "policy_version",
            "prompt_version",
            "model",
            "output_schema_name",
            "output_schema_version",
            "repairs",
            "requirements",
            "unknowns",
        )
        assert {field: queued_document[field] for field in compared} == {
            field: sync_document[field] for field in compared
        }

        review = client.post(
            operations_path,
            json={
                "schema_version": 1,
                "kind": "review",
                "job_source_id": JOB_SOURCE_ID,
                "candidate_source_id": CV_SOURCE_ID,
            },
            headers={**mutation_headers, "Idempotency-Key": REVIEW_KEY},
        )
        assert review.status_code == 202, review.text
        review_run = str(review.json()["result"]["run_id"])
        review_read = client.get(f"{analyses_path}/{review_run}/requirements", headers=cookie)
        assert review_read.status_code == 422
        review_refusal = cast("dict[str, object]", review_read.json()["result"])
        assert review_refusal["code"] == ErrorCode.INVALID_DOCUMENT.value
        assert review_refusal["message"] == NO_RESULT_MESSAGE

        # A run admitted in another account is invisible here, exactly like an unknown identifier:
        # the scope filter answers before the result type is considered.
        _seed_foreign_journey(harness.engine)
        _store_source(
            harness.engine,
            source_id=FOREIGN_SOURCE_ID,
            kind=JOB_TEXT_KIND,
            title="Synthetic foreign advert",
            scope=FOREIGN_SCOPE,
        )
        foreign = harness.admission.start(
            FOREIGN_SCOPE,
            AdmissionRequest(
                kind="job",
                source_id=FOREIGN_SOURCE_ID,
                job_source_id=None,
                candidate_source_id=None,
            ),
            FOREIGN_KEY,
            now=harness.clock.now,
        )
        foreign_read = client.get(f"{analyses_path}/{foreign.run_id}/requirements", headers=cookie)
        assert foreign_read.status_code == 404
        foreign_refusal = cast("dict[str, object]", foreign_read.json()["result"])
        assert foreign_refusal["code"] == ErrorCode.NOT_FOUND.value


class _RecordingReservations:
    """Reservation port double that records every admission and settlement a tick makes.

    It wraps the real aggregate port so the figures a test asserts on are the ones the port actually
    stored, and it records the calls in one ordered list with the gateway hook, which is what proves
    the hold was taken before the provider call and settled once after it.

    Attributes:
        events: `(action, reason)` pairs, in call order, where action is `reserve`, `settle` or
            `generate` and reason is the port's closed answer (or `call` for the gateway).
        holds: Reservation identifiers the port admitted, in admission order.
    """

    def __init__(self, inner: SpendReservationPort) -> None:
        """Bind the double to the port that performs the real admission.

        Args:
            inner: Aggregate port over this test's engine and budget.
        """
        self._inner = inner
        self.events: list[tuple[str, str]] = []
        self.holds: list[str] = []

    def reserve(self, request: ReservationRequest, *, now: datetime) -> Reservation:
        """Record one admission and answer as the real port does.

        Args:
            request: Owner, journey, run, work item, ceiling and call kind to hold.
            now: Admission instant.

        Returns:
            The port's answer, unchanged.
        """
        answer = self._inner.reserve(request, now=now)
        self.events.append(("reserve", answer.reason))
        if answer.admitted:
            self.holds.append(answer.reservation_id)
        return answer

    def settle(
        self,
        reservation_id: str,
        *,
        usage_known: bool,
        spent_micros: int | None,
        now: datetime,
    ) -> Reservation:
        """Record one settlement and answer as the real port does.

        Args:
            reservation_id: Hold to close.
            usage_known: Whether the caller holds a charge or measured a zero.
            spent_micros: The known charge, or `None` when usage is unknown.
            now: Settlement instant.

        Returns:
            The port's answer, unchanged; `unknown` means the hold was already closed.
        """
        answer = self._inner.settle(
            reservation_id, usage_known=usage_known, spent_micros=spent_micros, now=now
        )
        self.events.append(("settle", answer.reason))
        return answer


def _aggregate_port(
    harness: _Harness,
    *,
    cap_micro_usd: int,
    opening: int = 0,
    per_call_ceiling: int = 0,
) -> SpendReservationPort:
    """Build the aggregate reservation port over this test's engine.

    Args:
        harness: Engine and scope of this test.
        cap_micro_usd: The owner's cap for the budget scope.
        opening: Spend that predates the ledger, so a call can be refused without a ledger write.
        per_call_ceiling: Micro-USD the port charges for one `unknown` ledger row, which is how an
            unreported call becomes spend rather than a free call.

    Returns:
        The atomic port a worker reserves through.
    """
    return SqliteSpendReservations(
        harness.engine,
        cap_micro_usd=cap_micro_usd,
        per_call_ceiling_micro_usd=per_call_ceiling,
        opening_charge_micro_usd=opening,
    )


def _budget(
    harness: _Harness,
    reservations: SpendReservationPort,
    max_cost_micros: int,
) -> DispatchBudget:
    """Build one dispatch budget over this harness's own spend ledger.

    Args:
        harness: Engine the ledger is built over.
        reservations: Port the hold is taken and settled through.
        max_cost_micros: Worst-case cost of one dispatch in integer micro-USD.

    Returns:
        The budget a worker reserves, settles and records through. Its ledger is the production
        SQLite one over the same engine, so a recorded charge is the spend the next admission reads.
    """
    return DispatchBudget(
        reservations=reservations,
        max_cost_micros=max_cost_micros,
        ledger=SqliteSpendLedger(harness.engine),
    )


def _ledger_rows(harness: _Harness) -> list[dict[str, object]]:
    """Read every spend row this harness's owner recorded, oldest first.

    Args:
        harness: Engine whose ledger is read.

    Returns:
        One mapping per row, carrying exactly the columns a charge is judged on: the run it belongs
        to, the model, the basis and its figures, the cost and the instant it was recorded.
    """
    with read_transaction(harness.engine) as connection:
        rows = (
            connection.execute(
                select(
                    SPEND_LEDGER.c.run_id,
                    SPEND_LEDGER.c.model,
                    SPEND_LEDGER.c.basis,
                    SPEND_LEDGER.c.input_tokens,
                    SPEND_LEDGER.c.output_tokens,
                    SPEND_LEDGER.c.cached_input_tokens,
                    SPEND_LEDGER.c.cost_micro_usd,
                    SPEND_LEDGER.c.recorded_at,
                )
                .where(SPEND_LEDGER.c.owner_id == OWNER)
                .order_by(SPEND_LEDGER.c.ledger_seq)
            )
            .mappings()
            .all()
        )
    return [dict(row) for row in rows]


def _ledger_totals(harness: _Harness) -> tuple[int, int, int]:
    """Read the owner-wide figures the cap decision is made from.

    Args:
        harness: Engine whose ledger is totalled through the production ledger seam.

    Returns:
        `(records, recorded_cost_micro_usd, unknown_calls)` exactly as admission reads them.
    """
    totals = SqliteSpendLedger(harness.engine).totals(Scope(owner_id=OWNER, journey_id=None))
    return (totals.records, totals.recorded_cost_micro_usd, totals.unknown_calls)


def _dispatch_request(
    harness: _Harness, item: AnalysisWorkItem, ceiling: int
) -> ReservationRequest:
    """Build the hold one dispatch of this row reserves.

    Args:
        harness: Harness whose scope the request is scoped to.
        item: Claimed row about to be dispatched.
        ceiling: Worst-case cost of the call in integer micro-USD.

    Returns:
        The reservation request.
    """
    assert item.run_id is not None, "a dispatchable row names its run"
    return ReservationRequest(
        owner_id=item.owner_id,
        journey_id=item.journey_id,
        run_id=item.run_id,
        work_item_id=item.work_item_id,
        max_cost_micros=ceiling,
        call_kind="job",
    )


def _stage_dispatch(
    harness: _Harness,
    *,
    holder: str,
    ceiling: int,
) -> tuple[AnalysisWorkItem, str]:
    """Leave behind exactly what a process killed after its dispatch would leave.

    The claim, the hold and the marker are written the way a tick writes them, and then nothing: no
    provider call, no settlement and no published outcome. A later tick has to recover it.

    Args:
        harness: Harness whose stores are written.
        holder: Claimant identity the staged claim is recorded under.
        ceiling: Worst-case cost of the call the marker records.

    Returns:
        The claimed row as the marker left it, and the open hold's identifier.
    """
    claimed = harness.work_items.claim_next(
        holder=holder, now=harness.clock.now, lease_seconds=LEASE_SECONDS
    )
    assert claimed is not None
    port = _aggregate_port(harness, cap_micro_usd=10_000)
    held = port.reserve(_dispatch_request(harness, claimed, ceiling), now=harness.clock.now)
    assert held.admitted
    marked = harness.work_items.begin_dispatch(
        claimed,
        holder=holder,
        generation=claimed.attempt_generation,
        now=harness.clock.now,
        reservation_id=held.reservation_id,
    )
    return marked, held.reservation_id


def test_a_dispatch_marker_and_hold_are_written_before_the_provider_call(
    harness: _Harness,
) -> None:
    """The hold and the marker precede the call, and exactly one settlement follows it."""
    admitted = _start_job(harness)
    reservations = _RecordingReservations(_aggregate_port(harness, cap_micro_usd=10_000))
    observed: list[tuple[datetime | None, str | None]] = []

    def observe() -> None:
        """Record what the row says at the instant the provider call is entered."""
        reservations.events.append(("generate", "call"))
        item = _work_item(harness, admitted.run_id)
        observed.append((item.dispatch_started_at, item.reservation_id))

    harness.gateway.on_generate = observe
    worker = _worker(harness, holder="worker:one", budget=_budget(harness, reservations, 900))

    tick = worker.run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.COMPLETE
    assert tick.called_provider is True
    assert [action for action, _reason in reservations.events] == [
        "reserve",
        "generate",
        "settle",
    ]
    assert reservations.events[0] == ("reserve", "admitted")
    assert reservations.events[2] == ("settle", "admitted")
    # At the moment of the call both the marker and the open hold are already durable.
    assert observed == [(START, reservations.holds[0])]
    # The settlement is the conservative one: this worker holds no recorded charge, so the call is
    # recorded at its ceiling rather than as free.
    item = _work_item(harness, admitted.run_id)
    assert item.dispatch_started_at == START
    assert item.reservation_id is None
    assert item.reserved_cost_micros == 900
    assert len(harness.gateway.calls) == 1


def test_an_expired_dispatch_without_a_receipt_reads_interrupted_with_unknown_usage(
    harness: _Harness,
) -> None:
    """A killed dispatch is recovered as interrupted and its hold settles at the ceiling."""
    admitted = _start_job(harness)
    _stage_dispatch(harness, holder="worker:killed", ceiling=900)
    assert harness.gateway.calls == []
    later = harness.clock.plus(LEASE_SECONDS + 1)

    recovery = _worker(
        harness,
        holder="worker:recovery",
        clock=later,
        budget=_budget(harness, _aggregate_port(harness, cap_micro_usd=10_000), 900),
    )
    tick = recovery.run_once(now=later.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.INTERRUPTED
    assert tick.called_provider is False
    assert harness.gateway.calls == []
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.INTERRUPTED
    assert item.lease_token is None
    assert item.lease_expires_at is None
    # The unknown outcome is never free: the hold closed at its own ceiling, not at zero.
    assert item.reservation_id is None
    assert item.reserved_cost_micros == 900
    # And the interrupted dispatch recorded its charge once, as an `unknown` row with no figure.
    rows = _ledger_rows(harness)
    assert len(rows) == 1
    assert rows[0]["basis"] == SpendBasis.UNKNOWN.value
    assert rows[0]["run_id"] == admitted.run_id
    assert rows[0]["cost_micro_usd"] is None
    # The evidence says the attempt has no committed analysis, so the A03 summary is retryable.
    assert _stored_run(harness, admitted.run_id).checkpoints == ()
    summary = harness.admission.read(harness.scope, admitted.run_id).summary
    assert summary.state is WorkItemState.INTERRUPTED
    assert summary.error_code is None
    assert summary.state in RETRYABLE_WORK_STATES


def test_a_status_poll_after_interruption_initiates_no_provider_call(harness: _Harness) -> None:
    """After the recovery tick, reading or polling the operation never calls a provider."""
    admitted = _start_job(harness)
    _stage_dispatch(harness, holder="worker:killed", ceiling=900)
    later = harness.clock.plus(LEASE_SECONDS + 1)
    worker = _worker(
        harness,
        holder="worker:recovery",
        clock=later,
        budget=_budget(harness, _aggregate_port(harness, cap_micro_usd=10_000), 900),
    )
    recovered = worker.run_once(now=later.now)
    assert recovered.state is WorkItemState.INTERRUPTED
    generation = _work_item(harness, admitted.run_id).attempt_generation

    # Every read a reload or a poll performs: the status read, the newest-by-kind reattachment and a
    # second tick of the same worker.
    summary = harness.admission.read(harness.scope, admitted.run_id).summary
    latest = harness.admission.latest(harness.scope, "job")
    idle = worker.run_once(now=later.plus(1).now)

    assert summary.state is WorkItemState.INTERRUPTED
    assert latest is not None
    assert latest.summary.state is WorkItemState.INTERRUPTED
    assert idle == WorkerTick(claimed=None, state=None, called_provider=False)
    assert harness.gateway.calls == []
    unchanged = _work_item(harness, admitted.run_id)
    assert unchanged.state is WorkItemState.INTERRUPTED
    # Reading does not re-claim: the generation only moves when a claimant takes the row.
    assert unchanged.attempt_generation == generation


def test_a_budget_refusal_publishes_a_closed_failure_and_makes_no_call(harness: _Harness) -> None:
    """A refused hold publishes `failed` with the closed budget code and no call or marker."""
    admitted = _start_job(harness)
    # One micro-USD of pre-existing spend leaves no room for a 900 micro-USD call inside the cap.
    port = _aggregate_port(harness, cap_micro_usd=1_000, opening=200)

    tick = _worker(harness, holder="worker:one", budget=_budget(harness, port, 900)).run_once(
        now=harness.clock.now
    )

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.FAILED
    assert tick.called_provider is False
    assert harness.gateway.calls == []
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.FAILED
    assert item.error_code is ErrorCode.BUDGET_EXCEEDED
    # A refused dispatch marks nothing and holds nothing, so a later tick can still run the row.
    assert item.dispatch_started_at is None
    assert item.reservation_id is None
    assert item.reserved_cost_micros is None
    assert item.lease_token is None
    assert _stored_run(harness, admitted.run_id).checkpoints == ()
    assert item.state in RETRYABLE_WORK_STATES


def test_a_second_settlement_answers_unknown_and_never_recharges(harness: _Harness) -> None:
    """A hold closes once: settling it again answers `unknown` and writes nothing."""
    admitted = _start_job(harness)
    reservations = _RecordingReservations(_aggregate_port(harness, cap_micro_usd=10_000))
    tick = _worker(
        harness, holder="worker:one", budget=_budget(harness, reservations, 900)
    ).run_once(now=harness.clock.now)
    assert tick.state is WorkItemState.COMPLETE
    hold = reservations.holds[0]
    settled = _work_item(harness, admitted.run_id)
    assert settled.reserved_cost_micros == 900
    assert settled.updated_at is not None

    later = harness.clock.plus(60)
    second = reservations.settle(hold, usage_known=True, spent_micros=0, now=later.now)

    assert second.admitted is False
    assert second.reason == "unknown"
    # The stored disposition is the first settlement's: a repeated settlement cannot re-open,
    # re-charge or release anything.
    unchanged = _work_item(harness, admitted.run_id)
    assert unchanged.reservation_id is None
    assert unchanged.reserved_cost_micros == 900
    assert unchanged.updated_at == settled.updated_at
    assert len(harness.gateway.calls) == 1


# --- INF-A05R2: a settled dispatch records its charge in the spend ledger -----------------------
#
# Settlement closed the hold on the work item but wrote no `spend_ledger` row, and the reservation
# port reads recorded spend from that ledger: the next sequential dispatch saw the budget as unspent
# and could take an allocation the first one had already used. These tests read the ledger the tick
# wrote, and the budget decision the following dispatch makes against it.


def test_a_known_settlement_appends_one_ledger_row(harness: _Harness) -> None:
    """A dispatch whose provider reported usage records exactly one priced ledger row."""
    first = _start_job(harness)
    second = _start_job(harness, source_id=OTHER_JOB_SOURCE_ID, key=SECOND_JOB_KEY)
    worker = _worker(
        harness,
        holder="worker:one",
        budget=_budget(harness, _aggregate_port(harness, cap_micro_usd=10_000), 900),
    )

    # Token counts without a cost: the row is an estimate at the published rates, rounded up.
    harness.gateway.reported_usage = Usage(input_tokens=1_000, output_tokens=200, unknown=True)
    assert worker.run_once(now=harness.clock.now).state is WorkItemState.COMPLETE
    # A reported cost: the row states that amount instead of pricing the counts.
    harness.gateway.reported_usage = Usage(
        input_tokens=1_000, output_tokens=200, cost=Decimal("0.000123"), unknown=False
    )
    assert worker.run_once(now=harness.clock.now).state is WorkItemState.COMPLETE

    rows = _ledger_rows(harness)
    # One settlement, one row: the second dispatch records its own charge and no row is duplicated.
    assert len(rows) == 2
    estimated, reported = rows
    assert estimated["basis"] == SpendBasis.ESTIMATED.value
    assert estimated["run_id"] == first.run_id
    assert (estimated["input_tokens"], estimated["output_tokens"]) == (1_000, 200)
    assert estimated["cached_input_tokens"] is None
    # 1 000 prompt tokens at 0.05/M plus 200 completion tokens at 0.17/M, rounded up per component.
    assert estimated["cost_micro_usd"] == price_micro_usd(input_tokens=1_000, output_tokens=200)
    assert estimated["model"] == _stored_run(harness, first.run_id).model
    assert reported["basis"] == SpendBasis.REPORTED.value
    assert reported["run_id"] == second.run_id
    # $0.000123 is 123 whole micro-USD, recorded exactly rather than repriced from the counts.
    assert reported["cost_micro_usd"] == 123
    assert reported["recorded_at"] == START.isoformat()


def test_an_unknown_settlement_appends_an_unknown_row_and_is_never_zero(
    harness: _Harness,
) -> None:
    """A dispatch that reported nothing records an `unknown` row, and is still charged."""
    admitted = _start_job(harness)
    refused = _start_job(harness, source_id=OTHER_JOB_SOURCE_ID, key=SECOND_JOB_KEY)
    port = _aggregate_port(harness, cap_micro_usd=1_000, per_call_ceiling=600)

    tick = _worker(harness, holder="worker:one", budget=_budget(harness, port, 600)).run_once(
        now=harness.clock.now
    )

    assert tick.state is WorkItemState.COMPLETE
    rows = _ledger_rows(harness)
    assert len(rows) == 1
    (row,) = rows
    assert row["basis"] == SpendBasis.UNKNOWN.value
    assert row["run_id"] == admitted.run_id
    assert row["cost_micro_usd"] is None
    assert (row["input_tokens"], row["output_tokens"]) == (None, None)
    assert _ledger_totals(harness) == (1, 0, 1)
    # Absent figures are not a zero charge: the port charges the unreported call at its per-call
    # ceiling, so a 600 micro-USD call no longer fits beside it and is refused instead of admitted.
    second = port.reserve(
        _dispatch_request(harness, _work_item(harness, refused.run_id), 600),
        now=harness.clock.now,
    )
    assert second.admitted is False
    assert second.reason == "insufficient_budget"


def test_a_repeated_settlement_does_not_append_a_second_row(harness: _Harness) -> None:
    """A closed hold records once: settling it again writes no second ledger row."""
    admitted = _start_job(harness)
    reservations = _RecordingReservations(_aggregate_port(harness, cap_micro_usd=10_000))
    worker = _worker(harness, holder="worker:one", budget=_budget(harness, reservations, 900))
    assert worker.run_once(now=harness.clock.now).state is WorkItemState.COMPLETE

    hold = reservations.holds[0]
    recorded = _ledger_rows(harness)
    assert len(recorded) == 1
    later = harness.clock.plus(60)
    # The identifier no longer names an open hold, which is exactly the fact the recording rule
    # keys on: a repeated settlement of a closed hold answered `unknown`, so it writes nothing.
    repeated = reservations.settle(hold, usage_known=False, spent_micros=None, now=later.now)
    assert repeated.admitted is False
    assert repeated.reason == "unknown"
    # A later tick of a fresh worker claims nothing and appends nothing either.
    idle = _worker(
        harness, holder="worker:two", clock=later, budget=_budget(harness, reservations, 900)
    ).run_once(now=later.now)

    assert idle == WorkerTick(claimed=None, state=None, called_provider=False)
    assert _ledger_rows(harness) == recorded
    assert _ledger_totals(harness) == (1, 0, 1)
    settled = _work_item(harness, admitted.run_id)
    assert settled.reservation_id is None
    assert settled.reserved_cost_micros == 900


def test_the_next_dispatch_sees_the_recorded_spend_and_refuses_when_the_cap_is_reached(
    harness: _Harness,
) -> None:
    """The charge one settlement recorded is spend the next admission counts."""
    first = _start_job(harness)
    second = _start_job(harness, source_id=OTHER_JOB_SOURCE_ID, key=SECOND_JOB_KEY)
    # A 300 micro-USD charge leaves 300 of this 600 micro-USD cap, so a second 400 micro-USD hold
    # no longer fits even though the port has held nothing since: the first hold was settled.
    port = _aggregate_port(harness, cap_micro_usd=600, per_call_ceiling=400)
    worker = _worker(harness, holder="worker:one", budget=_budget(harness, port, 400))
    harness.gateway.reported_usage = Usage(
        input_tokens=1_000, output_tokens=200, cost=Decimal("0.0003"), unknown=False
    )

    assert worker.run_once(now=harness.clock.now).state is WorkItemState.COMPLETE
    assert _ledger_totals(harness) == (1, 300, 0)

    refused = worker.run_once(now=harness.clock.now)

    assert refused.claimed == second.work_item_id
    assert refused.state is WorkItemState.FAILED
    assert refused.called_provider is False
    # Exactly one provider call was made: the refused dispatch wrote no marker and took no hold.
    assert len(harness.gateway.calls) == 1
    blocked = _work_item(harness, second.run_id)
    assert blocked.error_code is ErrorCode.BUDGET_EXCEEDED
    assert blocked.dispatch_started_at is None
    assert blocked.reservation_id is None
    assert blocked.reserved_cost_micros is None
    assert _ledger_totals(harness) == (1, 300, 0)
    assert _work_item(harness, first.run_id).state is WorkItemState.COMPLETE


def test_two_sequential_dispatches_cannot_both_spend_the_final_allocation(
    harness: _Harness,
) -> None:
    """Two sequential dispatches cannot both spend the last allocation of the cap."""
    first = _start_job(harness)
    second = _start_job(harness, source_id=OTHER_JOB_SOURCE_ID, key=SECOND_JOB_KEY)
    # Two unreported calls at 600 micro-USD do not fit 1 000, so only the first may be dispatched.
    # Without the row the first settlement wrote, the second admission would have read the budget as
    # unspent and spent the same allocation again, which is the A05/A05R gap this card repairs.
    port = _aggregate_port(harness, cap_micro_usd=1_000, per_call_ceiling=600)
    worker = _worker(harness, holder="worker:one", budget=_budget(harness, port, 600))

    allowed = worker.run_once(now=harness.clock.now)
    assert allowed.claimed == first.work_item_id
    assert allowed.state is WorkItemState.COMPLETE
    assert _ledger_totals(harness) == (1, 0, 1)

    blocked = worker.run_once(now=harness.clock.now)

    assert blocked.claimed == second.work_item_id
    assert blocked.state is WorkItemState.FAILED
    assert blocked.called_provider is False
    assert len(harness.gateway.calls) == 1
    assert _work_item(harness, second.run_id).error_code is ErrorCode.BUDGET_EXCEEDED
    assert _work_item(harness, second.run_id).state in RETRYABLE_WORK_STATES
    # One row, one call: the refused dispatch added neither.
    assert _ledger_totals(harness) == (1, 0, 1)
    assert [row["run_id"] for row in _ledger_rows(harness)] == [first.run_id]


def test_a_failed_after_dispatch_attempt_settles_and_records_conservatively(
    harness: _Harness,
) -> None:
    """A provider failure after the dispatch settles at the ceiling and records `unknown`."""
    admitted = _start_job(harness)
    harness.gateway.failure = ProviderFailure(
        ErrorCode.PROVIDER_UNAVAILABLE, "synthetic provider refusal", retryable=False
    )
    reservations = _RecordingReservations(
        _aggregate_port(harness, cap_micro_usd=10_000, per_call_ceiling=900)
    )

    tick = _worker(
        harness, holder="worker:one", budget=_budget(harness, reservations, 900)
    ).run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.FAILED
    assert tick.called_provider is True
    # The call crossed the request boundary, so the hold settles at its own ceiling, never at zero.
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.FAILED
    assert item.reservation_id is None
    assert item.reserved_cost_micros == 900
    rows = _ledger_rows(harness)
    assert len(rows) == 1
    (row,) = rows
    assert row["basis"] == SpendBasis.UNKNOWN.value
    assert row["run_id"] == admitted.run_id
    assert row["cost_micro_usd"] is None
    assert (row["input_tokens"], row["output_tokens"]) == (None, None)
    # A failed attempt named no model, which the row states instead of inventing one.
    assert row["model"] == UNREPORTED_MODEL
    assert _ledger_totals(harness) == (1, 0, 1)


def test_a_retried_operation_is_executable_by_the_worker(harness: _Harness) -> None:
    """The attempt an explicit retry queues is claimed and executed by the same pinned path."""
    admitted = _start_job(harness)
    # A previous attempt failed on a provider refusal: the state an explicit retry continues.
    with write_transaction(harness.engine) as connection:
        connection.execute(
            update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.run_id == admitted.run_id)
            .values(
                state=WorkItemState.FAILED.value,
                phase=None,
                revision=2,
                error_code=ErrorCode.PROVIDER_UNAVAILABLE.value,
                lease_token=None,
                lease_expires_at=None,
            )
        )

    retried = harness.admission.retry(
        harness.scope, admitted.run_id, RETRY_JOB_KEY, now=harness.clock.now
    )

    assert retried.run_id != admitted.run_id
    assert retried.summary.state is WorkItemState.QUEUED
    assert _stored_run(harness, retried.run_id).operation == "analysis_operation:retry"
    tick = _worker(harness, holder="worker:retry").run_once(now=harness.clock.now)
    assert tick.claimed == retried.work_item_id
    assert tick.state is WorkItemState.COMPLETE
    assert tick.called_provider is True
    assert len(harness.gateway.calls) == 1
    # The retried attempt committed its own result, under its own reserved run identifier.
    document = _result_document(harness, retried.run_id)
    assert document["analysis_run_id"] == retried.run_id
    assert _stored_run(harness, admitted.run_id).checkpoints == ()


# --- INF-A05R: the lifespan composes the dispatch budget ---------------------------------------
#
# A05 built the worker's optional `DispatchBudget` seam but left the composition without a port, so
# an enabled application wrote a dispatch marker with no hold and settled nothing. These tests prove
# the repair from the application's side: the lifespan passes the aggregate port over its own engine
# with the documented worst-case ceiling, a disabled application constructs no port at all, and one
# tick of the serving worker reserves before its scripted call and settles the hold exactly once.


def test_an_enabled_application_composes_the_worker_with_the_reservation_port(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An enabled application gives its worker the aggregate port over its own engine."""
    settings = _settings(migrated_db_path, worker_enabled=True)
    composed: list[tuple[Engine, int, int, SpendReservationPort]] = []

    def recording_port(
        engine: Engine, *, cap_micro_usd: int, per_call_ceiling_micro_usd: int
    ) -> SpendReservationPort:
        """Build the production port and record what the composition asked it for.

        Args:
            engine: Engine the composition built the port over.
            cap_micro_usd: Budget the port admits holds against.
            per_call_ceiling_micro_usd: Conservative charge for one unreported call.

        Returns:
            The production aggregate port, recorded with its construction arguments.
        """
        port = SqliteSpendReservations(
            engine,
            cap_micro_usd=cap_micro_usd,
            per_call_ceiling_micro_usd=per_call_ceiling_micro_usd,
        )
        composed.append((engine, cap_micro_usd, per_call_ceiling_micro_usd, port))
        return port

    monkeypatch.setattr("roleward.api.app.SqliteSpendReservations", recording_port)
    application = create_app(settings)

    with TestClient(application, base_url=BASE_URL):
        worker = cast("AnalysisWorker", application.state.analysis_worker)
        budget = worker._budget  # pyright: ignore[reportPrivateUsage]
        assert isinstance(budget, DispatchBudget)
        assert len(composed) == 1
        engine, cap_micro_usd, per_call_ceiling_micro_usd, port = composed[0]
        # The port is the production one over the application's own engine, not a second database.
        assert engine is application.state.engine
        assert isinstance(port, SqliteSpendReservations)
        # The cap is the configured live budget, and the unknown-call charge is one documented call.
        assert cap_micro_usd == settings.live_budget_micro_usd
        assert per_call_ceiling_micro_usd == (
            CallCeiling(
                context_tokens=MAX_EXTRACTION_CONTEXT_TOKENS,
                output_tokens=MAX_EXTRACTION_OUTPUT_TOKENS,
            ).per_call_micro_usd
        )
        # The worker holds exactly that port and a ceiling covering the run's whole call budget.
        assert budget.reservations is port
        assert budget.max_cost_micros == _expected_dispatch_ceiling()
        # Its charges are recorded in the same application's spend ledger, which is the spend the
        # next admission reads: a port without one would settle a hold and record nothing.
        assert isinstance(budget.ledger, SqliteSpendLedger)


def test_a_disabled_application_constructs_no_worker_and_no_reservation_port(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the executor off, the lifespan builds neither a worker nor a spend port."""
    constructions: list[Engine] = []

    def recording_port(
        engine: Engine, *, cap_micro_usd: int, per_call_ceiling_micro_usd: int
    ) -> SpendReservationPort:
        """Record a construction and build the port this test expects never to exist.

        Args:
            engine: Engine a composition would have built the port over.
            cap_micro_usd: Budget a composition would have admitted against.
            per_call_ceiling_micro_usd: Conservative charge for one unreported call.

        Returns:
            The production aggregate port, though the disabled gate must never ask for it.
        """
        constructions.append(engine)
        return SqliteSpendReservations(
            engine,
            cap_micro_usd=cap_micro_usd,
            per_call_ceiling_micro_usd=per_call_ceiling_micro_usd,
        )

    monkeypatch.setattr("roleward.api.app.SqliteSpendReservations", recording_port)
    application = create_app(_settings(migrated_db_path, worker_enabled=False))

    with TestClient(application, base_url=BASE_URL):
        assert cast("AnalysisWorker | None", application.state.analysis_worker) is None
        assert _worker_threads() == []
        # The migrated queue is readable through the application's engine, so the absent port is the
        # setting's decision and not a missing schema or engine.
        assert _work_rows(application.state.engine) == []

    assert constructions == []


def test_the_lifespan_worker_settles_after_one_tick(
    harness: _Harness, migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The serving worker reserves before its scripted call and settles the hold once after it."""
    admitted = _start_job(harness)
    recordings: list[_RecordingReservations] = []

    def recording_port(
        engine: Engine, *, cap_micro_usd: int, per_call_ceiling_micro_usd: int
    ) -> SpendReservationPort:
        """Wrap the production port so the serving worker's reserve and settle calls are recorded.

        Args:
            engine: Engine the composition built the port over.
            cap_micro_usd: Budget the port admits holds against.
            per_call_ceiling_micro_usd: Conservative charge for one unreported call.

        Returns:
            The recording double over the production aggregate port.
        """
        port = _RecordingReservations(
            SqliteSpendReservations(
                engine,
                cap_micro_usd=cap_micro_usd,
                per_call_ceiling_micro_usd=per_call_ceiling_micro_usd,
            )
        )
        recordings.append(port)
        return port

    monkeypatch.setattr("roleward.api.app.SqliteSpendReservations", recording_port)
    application = create_app(_settings(migrated_db_path, worker_enabled=True))

    with TestClient(application, base_url=BASE_URL):
        assert _await_work_state(harness, admitted.run_id) is WorkItemState.COMPLETE

    assert len(recordings) == 1
    # One tick, one hold, one settlement: no dispatch can write its marker without the hold and no
    # completed call is left open.
    assert recordings[0].events == [("reserve", "admitted"), ("settle", "admitted")]
    item = _work_item(harness, admitted.run_id)
    assert item.dispatch_started_at is not None
    assert item.reservation_id is None
    assert item.reserved_cost_micros == _expected_dispatch_ceiling()
    assert (
        _stored_run(harness, admitted.run_id).checkpoint_at(AnalysisRunStage.RESULT_READY)
        is not None
    )


# --- INF-A06R: the lifespan composes the review strategy ---------------------------------------
#
# A06 built the worker's optional `ReviewOptions` seam but left the composition at the constructor's
# serial default, so an operator who set `ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED` still got the
# serial chain. These tests read the strategy the application actually built: the default deployment
# composes serial, and the published flag reaches the worker when it is on. Nothing is queued, so no
# tick claims work and no provider call or clock wait is needed to state either fact.


def test_the_default_composition_is_serial(migrated_db_path: Path) -> None:
    """The shipped setting composes the serial chain, so a default deployment is unchanged."""
    settings = _settings(migrated_db_path, worker_enabled=True)
    # The flag is off unless an operator sets it: the composed strategy is what ships.
    assert settings.analysis_review_two_way_enabled is False
    application = create_app(settings)

    with TestClient(application, base_url=BASE_URL):
        worker = cast("AnalysisWorker", application.state.analysis_worker)
        review = worker._review  # pyright: ignore[reportPrivateUsage]
        assert review == ReviewOptions()
        assert review.two_way_enabled is False
        assert review.strategy().value == "serial"
    assert _worker_threads() == []


def test_an_enabled_two_way_setting_is_composed_into_the_worker(migrated_db_path: Path) -> None:
    """A set two-way flag reaches the worker, which then asks the split for the overlap."""
    settings = _settings(migrated_db_path, worker_enabled=True, two_way_enabled=True)
    application = create_app(settings)

    with TestClient(application, base_url=BASE_URL):
        worker = cast("AnalysisWorker", application.state.analysis_worker)
        review = worker._review  # pyright: ignore[reportPrivateUsage]
        assert review == ReviewOptions(two_way_enabled=True)
        assert review.two_way_enabled is True
        assert review.strategy().value == "two_way"
    assert _worker_threads() == []
