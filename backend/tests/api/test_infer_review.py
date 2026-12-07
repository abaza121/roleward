"""INF-A06 acceptance tests: the durable executor that runs one queued Review operation.

A review parent is admitted by INF-A03 and claimed by INF-A04's executor, but its work is three
child stages rather than one analysis. These tests prove the clauses of the card against a real
migrated SQLite file, the committed synthetic fixtures and a scripted model:

* a serial review commits the advert, the candidate and the gap in that order, and the gap run pins
  both committed child identifiers;
* the three child rows carry the states, phases and runs a status read renders as `steps`;
* an opted-in two-way review overlaps exactly the two extractions — two provider calls in flight at
  once, the gap alone after them, never a third together;
* a failed candidate prevents the gap call, and the parent reports the closed code and the skipped
  step truthfully;
* a restart after one committed child runs only what is missing, and a restart after the gap commit
  re-renders the stored result without a provider call;
* a reused child passes the identifier it committed then to the gap, and a child whose result was
  deleted is dispatched again under the authorised pin;
* a two-way request with no aggregate admission falls back to the serial chain;
* an explicit review retry adopts the committed children of the attempt it continues;
* the composed default is serial, and no status read starts a stage.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the advert and CV text is the frozen `backend-01` scenario, the gateway is the
committed scripted adapter behind a recorder, and no test sleeps, opens a socket or calls a real
provider. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, delete, select, update

from roleward.adapters.persistence.spend_reservations import (
    SpendReservationPort,
    sqlite_spend_ledger,
)
from roleward.adapters.persistence.spend_reservations import (
    SqliteSpendReservations as SqliteSpendReservationsPort,
)
from roleward.adapters.persistence.sqlite.analysis_runs import (
    REQUEST_KEY,
    AnalysisRunStage,
    SqliteAnalysisRuns,
    StoredAnalysisRun,
)
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    ANALYSIS_WORK_ITEMS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.analysis import AnalysisService, build_analysis_service, fixture_gateway
from roleward.api.analysis_operations import (
    AdmissionRequest,
    AdmittedOperation,
    AnalysisOperationAdmission,
    StoredOperation,
)
from roleward.api.analysis_worker import (
    AnalysisWorker,
    DispatchBudget,
    ReviewOptions,
    WorkerLimits,
)
from roleward.api.auth import hash_session_token
from roleward.api.settings import SETTING_NAMES, Settings, TelemetryMode
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime.analysis_split import ChildCall, ChildOutcome, SplitStage
from roleward.engine.runtime.errors import ProviderFailure
from roleward.engine.runtime.ingestion import mint_run_id
from roleward.engine.runtime.input_text import NormalisedText

#: Environment the fixture settings report. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: The one synthetic principal and the journey everything is scoped to.
OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-0000000000c1"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000c2"
EMAIL: Final[str] = "synthetic-review-learner@example.test"
SESSION_ID: Final[str] = "session:0190f3a0-0000-7000-8000-0000000000c3"
SESSION_TOKEN: Final[str] = "synthetic-review-session-token"
CSRF_TOKEN: Final[str] = "synthetic-review-csrf-token"

#: The immutable scope every admission, read and worker tick of this module acts under.
SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=JOURNEY)

#: The frozen scenario and the two saved inputs one review reads.
SCENARIO: Final[str] = "backend-01"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"
JOB_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000c4"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
REVIEW_KEY: Final[str] = "infer-review-0001"
SECOND_REVIEW_KEY: Final[str] = "infer-review-0002"
RETRY_KEY: Final[str] = "infer-review-retry-0001"

#: Task slugs the scripted gateway is called with, which is how a test reads the call order.
JOB_TASK: Final[str] = "analyse-job"
CANDIDATE_TASK: Final[str] = "analyse-candidate"
GAP_TASK: Final[str] = "analyse-gaps"

#: The instant the seeded rows and the injected clock start from.
START: Final[datetime] = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

#: Session expiry: the fixture session never expires inside these tests.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Lease every worker of this module claims under, in whole seconds.
LEASE_SECONDS: Final[int] = 30

#: Bound on every intra-test wait, so a wrong turn fails the test instead of hanging the suite.
WAIT_SECONDS: Final[float] = 10.0


@dataclass(frozen=True, slots=True)
class _Clock:
    """Injected clock the worker, the store and the service read their instants from.

    Attributes:
        now: The instant every read returns; tests move it by hand, so no test sleeps.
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
    """Model gateway double that records calls, runs a hook inside one and can fail on one task.

    The hook runs while the model call is in flight — after the call is recorded and before the
    scripted response is resolved — which is what lets a test observe the durable rows from inside
    the one place a provider call occupies, and observe how many calls overlap.

    Attributes:
        calls: Task slug of every generation, in call order.
        outstanding: Tasks generating right now, which is what proves two calls really overlap.
        peak_outstanding: Largest number of generations that were in flight at once.
        on_generate: Hook run at the start of each generation, or `None`.
        failures: Typed failure to raise for one task instead of answering, by task slug.
    """

    def __init__(self, inner: ModelGateway) -> None:
        """Bind the double to the scripted gateway that performs the real fixture work.

        Args:
            inner: Gateway answering the committed fixture responses.
        """
        self._inner = inner
        self._lock = threading.Lock()
        self.calls: list[str] = []
        self.outstanding: list[str] = []
        self.peak_outstanding = 0
        self.on_generate: Callable[[], None] | None = None
        self.failures: dict[str, ProviderFailure] = {}
        self._failed: set[str] = set()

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

        A configured failure fires once per task slug, so one failing stage can be retried by the
        attempt after it without the test clearing the failure between ticks.

        Args:
            task: Task slug selecting the prompt and the scripted response.
            context: Prompt-ready engine context.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget.

        Returns:
            The scripted gateway's validated result.

        Raises:
            ProviderFailure: The configured failure for this task, when one was set.
        """
        with self._lock:
            self.calls.append(task)
            self.outstanding.append(task)
            self.peak_outstanding = max(self.peak_outstanding, len(self.outstanding))
            failure = self.failures.get(task) if task not in self._failed else None
            if failure is not None:
                self._failed.add(task)
        try:
            if self.on_generate is not None:
                self.on_generate()
            if failure is not None:
                raise failure
            return self._inner.generate(task, context, output_schema, limits)
        finally:
            with self._lock:
                self.outstanding.remove(task)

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


@dataclass(frozen=True, slots=True)
class _Harness:
    """One migrated database with its stores, admission boundary, gateway and clock.

    Attributes:
        engine: This test's migrated SQLite engine.
        store: Scope-filtered record store over it.
        catalog: Reviewed catalog, already seeded by the fixture.
        runs: Durable analysis-run store.
        work_items: Work-item registry.
        admission: Admission boundary the tests start operations through.
        gateway: Recording gateway every worker of this test resolves.
        clock: Injected clock all components read.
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


def _seed(engine: Engine) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
    """
    issued_at = (START - timedelta(hours=1)).isoformat()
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
                title="Synthetic review sprint",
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


def _store_source(engine: Engine, *, source_id: str, kind: str, title: str) -> None:
    """Store one captured synthetic text in the fixture journey.

    Args:
        engine: This test's engine.
        source_id: Snapshot identifier.
        kind: Snapshot kind, `job_text` or `candidate_text`.
        title: Human-readable title.
    """
    normalised = NormalisedText(_scenario_text(kind))
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind=kind,
            title=title,
            locator="private://synthetic-review-fixture",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=START,
            applicability="synthetic review fixture",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(SCOPE, source_id, record, created_at=START, expected_version=None)


def _service(harness: _Harness) -> AnalysisService:
    """Compose one analysis service over this harness, as a worker would.

    Args:
        harness: Engine, stores, catalog and gateway of this test.

    Returns:
        The service the pinned entry points and the three child compositions run through.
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
    holder: str = "worker:review",
    clock: _Clock | None = None,
    review: ReviewOptions | None = None,
    budget: DispatchBudget | None = None,
    executor: Callable[[Sequence[ChildCall]], Sequence[ChildOutcome]] | None = None,
) -> AnalysisWorker:
    """Build one worker with fresh stores, which is what a restarted process has.

    Args:
        harness: Engine, gateway and clock of this test.
        holder: Claimant identity the worker claims under.
        clock: Clock the worker and its service read, or this harness's clock.
        review: Strategy configuration, or `None` for the serial default.
        budget: Spend port and worst-case ceiling one child call reserves, or `None`.
        executor: Injected child executor, or `None` for the worker's own.

    Returns:
        The composed worker. Nothing is running until `run_once` is called.
    """
    return AnalysisWorker(
        work_items=AnalysisWorkItemStore(harness.engine),
        runs=SqliteAnalysisRuns(harness.engine),
        service=_service(harness),
        clock=harness.clock if clock is None else clock,
        holder=holder,
        limits=WorkerLimits(lease_seconds=LEASE_SECONDS),
        budget=budget,
        review=review,
        executor=executor,
    )


def _start_review(harness: _Harness, *, key: str = REVIEW_KEY) -> AdmittedOperation:
    """Admit one queued review operation over the saved advert and candidate.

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


def _stages(harness: _Harness, parent_work_item_id: str) -> dict[SplitStage, AnalysisWorkItem]:
    """Read one parent's child rows, keyed by the stage they run.

    Args:
        harness: Harness whose registry is read.
        parent_work_item_id: Parent whose children are read.

    Returns:
        One stored child row per stage the parent published.
    """
    return {
        SplitStage(child.stage.value): child
        for child in harness.work_items.children(harness.scope, parent_work_item_id)
        if child.stage is not None
    }


def _stored_run(harness: _Harness, run_id: str) -> StoredAnalysisRun:
    """Read one run and its checkpoints through a fresh run store.

    Args:
        harness: Harness whose engine the read borrows.
        run_id: Run identifier to read.

    Returns:
        The stored run with its checkpoints, oldest first.
    """
    return SqliteAnalysisRuns(harness.engine).stored_run(harness.scope, run_id)


def _pinned_request(harness: _Harness, run_id: str) -> Mapping[str, object]:
    """Read the request document one run pinned before its call.

    Args:
        harness: Harness whose run store is read.
        run_id: Run whose `inputs_pinned` request is read.

    Returns:
        The pinned request document, as JSON-shaped values.

    Raises:
        AssertionError: If the run never pinned its inputs.
    """
    checkpoint = _stored_run(harness, run_id).checkpoint_at(AnalysisRunStage.INPUTS_PINNED)
    assert checkpoint is not None, f"{run_id} never pinned its inputs"
    return cast("Mapping[str, object]", checkpoint.payload[REQUEST_KEY])


def _gap_pair(harness: _Harness, gap_run_id: str) -> tuple[object, object]:
    """Return the two extraction run identifiers one gap run pinned.

    Args:
        harness: Harness whose run store is read.
        gap_run_id: Gap run whose request document is read.

    Returns:
        The pinned job run identifier and candidate run identifier.
    """
    document = cast("Mapping[str, object]", _pinned_request(harness, gap_run_id)["request"])
    return document["job_run_id"], document["candidate_run_id"]


def _requeue(harness: _Harness, work_item_id: str) -> None:
    """Put one finished parent row back in the queue, as a restart of that attempt leaves it.

    The fixture reproduces the state a process that died between two child stages leaves behind
    directly, because this card adds no way to stop the workflow halfway and inventing one would be
    test-only product code. The committed child rows are untouched, which is the whole point: the
    next attempt must recover them.

    Args:
        harness: Harness whose registry is written.
        work_item_id: Parent row to requeue.
    """
    with write_transaction(harness.engine) as connection:
        connection.execute(
            update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.work_item_id == work_item_id)
            .values(
                state=WorkItemState.QUEUED.value,
                phase=None,
                revision=ANALYSIS_WORK_ITEMS.c.revision + 1,
                lease_token=None,
                lease_expires_at=None,
                error_code=None,
            )
        )


def _delete_run(harness: _Harness, run_id: str) -> None:
    """Delete one committed run, which cascades the child row that names it.

    Args:
        harness: Harness whose run rows are written.
        run_id: Run to delete.
    """
    with write_transaction(harness.engine) as connection:
        connection.execute(delete(OPERATION_RUNS).where(OPERATION_RUNS.c.run_id == run_id))


def _run_count(engine: Engine) -> int:
    """Count the operation-run rows this test's database holds.

    Args:
        engine: This test's engine.

    Returns:
        The row count.
    """
    with read_transaction(engine) as connection:
        return len(connection.execute(select(OPERATION_RUNS.c.run_id)).all())


def _aggregate_port(
    harness: _Harness, *, cap_micro_usd: int, opening: int = 0
) -> SpendReservationPort:
    """Build the aggregate reservation port over this test's engine.

    Args:
        harness: Engine and scope of this test.
        cap_micro_usd: The owner's cap for the budget scope.
        opening: Spend that predates the ledger, so a call can be refused without a ledger write.

    Returns:
        The atomic port a review reserves its children through.
    """
    return SqliteSpendReservationsPort(
        harness.engine,
        cap_micro_usd=cap_micro_usd,
        per_call_ceiling_micro_usd=0,
        opening_charge_micro_usd=opening,
    )


def _review_budget(harness: _Harness, *, cap_micro_usd: int = 10_000) -> DispatchBudget:
    """Build the dispatch budget one review's children are held against.

    Args:
        harness: Engine and scope of this test.
        cap_micro_usd: The owner's cap for the budget scope.

    Returns:
        The budget value the worker admits and settles through, whose ledger is the production one
        over this harness's engine, so a settled child records its charge where the port reads it.
    """
    return DispatchBudget(
        reservations=_aggregate_port(harness, cap_micro_usd=cap_micro_usd),
        max_cost_micros=1_000,
        ledger=sqlite_spend_ledger(harness.engine),
    )


def _steps(harness: _Harness, run_id: str) -> dict[str, tuple[WorkItemState, object, object]]:
    """Read one operation's `steps` as the status route renders them.

    Args:
        harness: Harness whose admission boundary performs the read.
        run_id: Reserved run identifier of the operation.

    Returns:
        Stage key to `(state, phase, run_id)`, exactly as the transport document renders each one.
    """
    stored: StoredOperation = harness.admission.read(harness.scope, run_id)
    return {
        child.stage.value: (child.state, child.phase, child.run_id)
        for child in stored.stages
        if child.stage is not None
    }


def _failed_once(task: str) -> ProviderFailure:
    """Build the typed provider refusal one stage fails with the first time it runs.

    Args:
        task: Task slug the refusal is described for; the message names no content.

    Returns:
        A non-retryable provider failure the recording gateway raises once for that task.
    """
    return ProviderFailure(
        ErrorCode.PROVIDER_UNAVAILABLE, f"synthetic {task} refusal", retryable=False
    )


def test_a_serial_review_commits_job_candidate_and_gap_in_order(harness: _Harness) -> None:
    """One tick runs the three stages one at a time and joins both committed identifiers."""
    admitted = _start_review(harness)

    tick = _worker(harness).run_once(now=harness.clock.now)

    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.COMPLETE
    assert tick.called_provider is True
    # Serial: the advert, then the candidate, then the gap, each in its own call.
    assert harness.gateway.calls == [JOB_TASK, CANDIDATE_TASK, GAP_TASK]
    assert harness.gateway.peak_outstanding == 1
    stages = _stages(harness, admitted.work_item_id)
    assert list(stages) == [SplitStage.JOB, SplitStage.CANDIDATE, SplitStage.GAPS]
    assert {stage: row.state for stage, row in stages.items()} == {
        SplitStage.JOB: WorkItemState.COMPLETE,
        SplitStage.CANDIDATE: WorkItemState.COMPLETE,
        SplitStage.GAPS: WorkItemState.COMPLETE,
    }
    job_run = stages[SplitStage.JOB].run_id
    candidate_run = stages[SplitStage.CANDIDATE].run_id
    gap_run = stages[SplitStage.GAPS].run_id
    assert job_run is not None and candidate_run is not None and gap_run is not None
    # The gap call joined the two durable identifiers the children committed, not the parent's run.
    assert _gap_pair(harness, gap_run) == (job_run, candidate_run)
    for run_id in (job_run, candidate_run, gap_run):
        run = _stored_run(harness, run_id)
        assert run.status is OperationStatus.COMPLETE
        assert run.checkpoint_at(AnalysisRunStage.RESULT_READY) is not None
    parent = _work_item(harness, admitted.run_id)
    assert parent.state is WorkItemState.COMPLETE
    assert parent.phase is None or parent.lease_token is None


def test_the_three_step_states_are_persisted_and_readable_from_the_summary(
    harness: _Harness,
) -> None:
    """The child rows a review publishes are the steps a status read renders, during and after."""
    admitted = _start_review(harness)
    observed: list[dict[str, tuple[WorkItemState, object, object]]] = []

    def read_inside_the_candidate() -> None:
        """Read the steps while the candidate extraction is inside its provider call."""
        if harness.gateway.calls[-1] == CANDIDATE_TASK:
            observed.append(_steps(harness, admitted.run_id))

    harness.gateway.on_generate = read_inside_the_candidate
    tick = _worker(harness).run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.COMPLETE
    # Inside the candidate call the advert is already committed, the candidate is running and the
    # gap has not started: that is the durable progress a reload reattaches to.
    assert len(observed) == 1
    during = observed[0]
    assert during[SplitStage.JOB][0] is WorkItemState.COMPLETE
    assert during[SplitStage.JOB][1] is not None
    assert during[SplitStage.CANDIDATE][0] is WorkItemState.RUNNING
    assert during[SplitStage.CANDIDATE][1] is not None
    assert during[SplitStage.GAPS][0] is WorkItemState.PENDING
    assert during[SplitStage.GAPS][2] is None
    after = _steps(harness, admitted.run_id)
    assert {stage: entry[0] for stage, entry in after.items()} == {
        SplitStage.JOB: WorkItemState.COMPLETE,
        SplitStage.CANDIDATE: WorkItemState.COMPLETE,
        SplitStage.GAPS: WorkItemState.COMPLETE,
    }
    for stage in (SplitStage.JOB, SplitStage.CANDIDATE, SplitStage.GAPS):
        assert after[stage][1] is not None
        assert after[stage][2] is not None
    # The parent's own row reports the workflow's outcome, and the steps are its children.
    assert _work_item(harness, admitted.run_id).state is WorkItemState.COMPLETE


def test_a_two_way_review_overlaps_only_the_two_extractions_and_orders_the_gap(
    harness: _Harness,
) -> None:
    """The opt-in overlap dispatches two extractions together and the gap strictly after them."""
    admitted = _start_review(harness)
    barrier = threading.Barrier(2)
    observed: list[list[str]] = []

    def overlap() -> None:
        """Hold each extraction until both are in flight, and record what was in flight."""
        if harness.gateway.calls[-1] == GAP_TASK:
            observed.append(list(harness.gateway.outstanding))
            return
        observed.append(list(harness.gateway.outstanding))
        arrival = barrier.wait(timeout=WAIT_SECONDS)
        assert arrival >= 0, "the two extractions never overlapped"

    harness.gateway.on_generate = overlap
    tick = _worker(
        harness, review=ReviewOptions(two_way_enabled=True), budget=_review_budget(harness)
    ).run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.COMPLETE
    assert harness.gateway.peak_outstanding == 2
    # The gap call saw both extractions settled, and it was alone in flight.
    assert observed[-1] == [GAP_TASK]
    assert harness.gateway.calls.count(GAP_TASK) == 1
    assert sorted(harness.gateway.calls) == sorted([JOB_TASK, CANDIDATE_TASK, GAP_TASK])
    stages = _stages(harness, admitted.work_item_id)
    assert all(row.state is WorkItemState.COMPLETE for row in stages.values())


def test_a_failed_candidate_skips_the_gap_and_reports_it_truthfully(harness: _Harness) -> None:
    """A candidate that cannot settle prevents the gap call and names the closed code."""
    admitted = _start_review(harness)
    harness.gateway.failures[CANDIDATE_TASK] = _failed_once(CANDIDATE_TASK)

    tick = _worker(harness).run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.FAILED
    assert tick.called_provider is True
    assert harness.gateway.calls == [JOB_TASK, CANDIDATE_TASK]
    stages = _stages(harness, admitted.work_item_id)
    assert stages[SplitStage.JOB].state is WorkItemState.COMPLETE
    assert stages[SplitStage.CANDIDATE].state is WorkItemState.FAILED
    assert stages[SplitStage.CANDIDATE].error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert stages[SplitStage.GAPS].state is WorkItemState.SKIPPED
    assert stages[SplitStage.GAPS].run_id is None
    parent = _work_item(harness, admitted.run_id)
    assert parent.state is WorkItemState.FAILED
    assert parent.error_code is ErrorCode.PROVIDER_UNAVAILABLE
    assert harness.admission.read(harness.scope, admitted.run_id).summary.error_code is (
        ErrorCode.PROVIDER_UNAVAILABLE
    )


def test_a_restart_after_one_committed_child_runs_only_the_missing_work(
    harness: _Harness,
) -> None:
    """The next attempt adopts the committed advert and pays only for the stages that failed."""
    admitted = _start_review(harness)
    harness.gateway.failures[CANDIDATE_TASK] = _failed_once(CANDIDATE_TASK)
    first = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
    assert first.state is WorkItemState.FAILED
    committed = _stages(harness, admitted.work_item_id)[SplitStage.JOB].run_id
    assert committed is not None
    calls_before = list(harness.gateway.calls)
    _requeue(harness, admitted.work_item_id)
    later = harness.clock.plus(LEASE_SECONDS + 1)

    second = _worker(harness, holder="worker:two", clock=later).run_once(now=later.now)

    assert second.state is WorkItemState.COMPLETE
    # Only the two stages that had no committed result ran; the advert was adopted.
    assert harness.gateway.calls[len(calls_before) :] == [CANDIDATE_TASK, GAP_TASK]
    stages = _stages(harness, admitted.work_item_id)
    assert stages[SplitStage.JOB].run_id == committed
    assert stages[SplitStage.CANDIDATE].state is WorkItemState.COMPLETE
    assert stages[SplitStage.GAPS].state is WorkItemState.COMPLETE


def test_a_restart_after_the_gap_commit_re_renders_without_a_provider_call(
    harness: _Harness,
) -> None:
    """A review whose gap already committed re-renders its stored result with no new call."""
    admitted = _start_review(harness)
    first = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
    assert first.state is WorkItemState.COMPLETE
    stages = _stages(harness, admitted.work_item_id)
    gap_run = stages[SplitStage.GAPS].run_id
    assert gap_run is not None
    rendered = _stored_run(harness, gap_run).checkpoint_at(AnalysisRunStage.RESULT_READY)
    assert rendered is not None
    calls_before = list(harness.gateway.calls)
    _requeue(harness, admitted.work_item_id)
    later = harness.clock.plus(LEASE_SECONDS + 1)

    second = _worker(harness, holder="worker:two", clock=later).run_once(now=later.now)

    assert second.state is WorkItemState.COMPLETE, _work_item(harness, admitted.run_id).error_code
    assert harness.gateway.calls == calls_before
    assert second.called_provider is False
    replayed = _stages(harness, admitted.work_item_id)
    assert replayed[SplitStage.GAPS].run_id == gap_run
    again = _stored_run(harness, gap_run).checkpoint_at(AnalysisRunStage.RESULT_READY)
    assert again is not None
    assert dict(again.payload) == dict(rendered.payload)


def test_a_reused_child_passes_its_stored_identifier_to_the_gap(harness: _Harness) -> None:
    """A gap dispatched after a restart joins the identifiers the adopted children committed."""
    admitted = _start_review(harness)
    harness.gateway.failures[GAP_TASK] = _failed_once(GAP_TASK)
    first = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
    assert first.state is WorkItemState.FAILED
    committed = _stages(harness, admitted.work_item_id)
    job_run = committed[SplitStage.JOB].run_id
    candidate_run = committed[SplitStage.CANDIDATE].run_id
    assert job_run is not None and candidate_run is not None
    calls_before = list(harness.gateway.calls)
    _requeue(harness, admitted.work_item_id)
    later = harness.clock.plus(LEASE_SECONDS + 1)

    second = _worker(harness, holder="worker:two", clock=later).run_once(now=later.now)

    assert second.state is WorkItemState.COMPLETE
    # Both extractions were adopted, so the only call is the gap's.
    assert harness.gateway.calls[len(calls_before) :] == [GAP_TASK]
    gap_run = _stages(harness, admitted.work_item_id)[SplitStage.GAPS].run_id
    assert gap_run is not None
    # The stored identifiers of the reused children are exactly what the gap call joined on.
    assert _gap_pair(harness, gap_run) == (job_run, candidate_run)


def test_a_deleted_child_pin_is_not_reused_and_is_redispatched(harness: _Harness) -> None:
    """A child whose committed result was deleted is dispatched again under the review's pins."""
    admitted = _start_review(harness)
    first = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
    assert first.state is WorkItemState.COMPLETE
    stages = _stages(harness, admitted.work_item_id)
    job_run = stages[SplitStage.JOB].run_id
    candidate_run = stages[SplitStage.CANDIDATE].run_id
    assert job_run is not None and candidate_run is not None
    runs_before = _run_count(harness.engine)
    # Deleting the candidate's run cascades the child row that named it, so the resumed parent has
    # no candidate row at all: the stage is appended again and dispatched under the authorised pin.
    _delete_run(harness, candidate_run)
    calls_before = list(harness.gateway.calls)
    _requeue(harness, admitted.work_item_id)
    later = harness.clock.plus(LEASE_SECONDS + 1)

    second = _worker(harness, holder="worker:two", clock=later).run_once(now=later.now)

    assert second.state is WorkItemState.COMPLETE, _work_item(harness, admitted.run_id).error_code
    # The advert was adopted; the deleted candidate and the gap that joins it ran again.
    assert harness.gateway.calls[len(calls_before) :] == [CANDIDATE_TASK, GAP_TASK]
    resumed = _stages(harness, admitted.work_item_id)
    assert resumed[SplitStage.JOB].run_id == job_run
    replaced = resumed[SplitStage.CANDIDATE].run_id
    assert replaced is not None and replaced != candidate_run
    gap_run = resumed[SplitStage.GAPS].run_id
    assert gap_run is not None
    assert _gap_pair(harness, gap_run) == (job_run, replaced)
    assert _run_count(harness.engine) > runs_before - 1


def test_a_two_way_review_without_aggregate_budget_falls_back_to_serial(
    harness: _Harness,
) -> None:
    """The opt-in overlap needs the aggregate admission, so an uncomposed budget stays serial."""
    _start_review(harness)
    batch_sizes: list[int] = []
    recorded: list[ChildCall] = []

    def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Record the batch the strategy dispatched and run every callable inline.

        Args:
            children: Callables the strategy handed over.

        Returns:
            One outcome per call, in the order they ran.
        """
        batch_sizes.append(len(children))
        recorded.extend(children)
        return [call() for call in children]

    tick = _worker(
        harness,
        review=ReviewOptions(two_way_enabled=True),
        executor=execute,
    ).run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.COMPLETE
    # Serial fallback: every dispatch held exactly one call, so nothing overlapped.
    assert max(batch_sizes) == 1
    assert len(recorded) == 3
    assert harness.gateway.peak_outstanding == 1
    assert harness.gateway.calls == [JOB_TASK, CANDIDATE_TASK, GAP_TASK]


def test_a_review_retry_adopts_committed_children(harness: _Harness) -> None:
    """An explicit retry queues a new parent that adopts the children already committed."""
    admitted = _start_review(harness)
    harness.gateway.failures[CANDIDATE_TASK] = _failed_once(CANDIDATE_TASK)
    first = _worker(harness, holder="worker:one").run_once(now=harness.clock.now)
    assert first.state is WorkItemState.FAILED
    committed = _stages(harness, admitted.work_item_id)[SplitStage.JOB].run_id
    assert committed is not None
    calls_before = list(harness.gateway.calls)

    retried = harness.admission.retry(
        harness.scope, admitted.run_id, RETRY_KEY, now=harness.clock.now
    )
    assert retried.run_id != admitted.run_id
    assert retried.summary.state is WorkItemState.QUEUED
    assert retried.summary.kind == "review"
    later = harness.clock.plus(LEASE_SECONDS + 1)

    second = _worker(harness, holder="worker:two", clock=later).run_once(now=later.now)

    assert second.claimed == retried.work_item_id
    assert second.state is WorkItemState.COMPLETE
    # The new parent adopted the committed advert and paid only for the candidate and the gap.
    assert harness.gateway.calls[len(calls_before) :] == [CANDIDATE_TASK, GAP_TASK]
    adopted = _stages(harness, retried.work_item_id)
    assert adopted[SplitStage.JOB].run_id == committed
    assert adopted[SplitStage.JOB].state is WorkItemState.COMPLETE
    assert adopted[SplitStage.JOB].retry_of_work_item_id is not None
    assert adopted[SplitStage.CANDIDATE].state is WorkItemState.COMPLETE
    assert adopted[SplitStage.GAPS].state is WorkItemState.COMPLETE
    gap_run = adopted[SplitStage.GAPS].run_id
    assert gap_run is not None
    assert _gap_pair(harness, gap_run)[0] == committed


def test_the_default_review_strategy_is_serial(harness: _Harness) -> None:
    """The composed default asks for the serial chain; the setting is published off."""
    assert ReviewOptions().strategy().value == "serial"
    assert ReviewOptions(two_way_enabled=True).strategy().value == "two_way"
    assert "ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED" in SETTING_NAMES
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        telemetry_mode=TelemetryMode.OFF,
    )
    assert settings.analysis_review_two_way_enabled is False
    admitted = _start_review(harness)

    tick = _worker(harness).run_once(now=harness.clock.now)

    assert tick.state is WorkItemState.COMPLETE
    assert harness.gateway.peak_outstanding == 1
    assert harness.gateway.calls == [JOB_TASK, CANDIDATE_TASK, GAP_TASK]
    assert all(
        row.state is WorkItemState.COMPLETE
        for row in _stages(harness, admitted.work_item_id).values()
    )


def test_no_status_read_starts_a_review_stage(harness: _Harness) -> None:
    """Every read route answers a queued review without claiming, creating or calling anything."""
    admitted = _start_review(harness)

    stored = harness.admission.read(harness.scope, admitted.run_id)
    latest = harness.admission.latest(harness.scope, "review")
    status = _service(harness).run_status(harness.scope, admitted.run_id)

    assert stored.summary.state is WorkItemState.QUEUED
    assert stored.stages == ()
    assert latest is not None and latest.summary.run_id == admitted.run_id
    assert status.status is OperationStatus.NEEDS_INPUT
    # No read invented a child stage, called a provider, or claimed the parent.
    assert harness.gateway.calls == []
    assert _stages(harness, admitted.work_item_id) == {}
    item = _work_item(harness, admitted.run_id)
    assert item.state is WorkItemState.QUEUED
    assert item.attempt_generation == 0
    assert item.lease_token is None
    tick = _worker(harness).run_once(now=harness.clock.now)
    assert tick.claimed == admitted.work_item_id
    assert tick.state is WorkItemState.COMPLETE
