"""INF-A03 acceptance tests: the additive analysis-operation routes over real stored rows.

`roleward.api.routes.analysis_operations` mounts three additive paths over the admission boundary
INF-A02 built. These tests drive them through a served application and a migrated SQLite file, with
the frozen synthetic fixtures and no worker anywhere in the process. Each test proves one clause of
the card:

* a start answers `202` with the closed summary and a `Location` header while the queue row is
  `queued`, and the status route is readable before any generation: the model gateway is latched
  and records no call at all;
* the status document carries exactly the documented members, with the `job` stage rendered from the
  operation's own row and the pinned input versions the admission recorded;
* a row advanced through the registry is read back as `queued` → `running` → `complete`, which is
  the seam INF-A04 fills: a test-owned helper moves the stored row, and no thread, timer or poll
  loop is started by the application;
* a replay under the same key answers `202` with the same handle and the operation's *current*
  state, and writes nothing;
* the same key with a changed intent keeps the admission's `IDEMPOTENCY_CONFLICT` and writes
  nothing;
* `?kind=` reattaches the newest operation of that family and answers the documented `404` when the
  journey holds none;
* a foreign or unknown run identifier is the identical scoped `NOT_FOUND`;
* every successful response is `no-store` and the unsafe start requires the session's CSRF token;
* the status document carries no source text, prompt, model answer or provider payload;
* the synchronous `/analyses` routes keep their operation identifiers, status codes, envelope and
  error behaviour, because this card adds paths beside them rather than a flag that switches them.

Every fixture is synthetic: the database is a copy of the session's migrated template, the advert
and CV text is the frozen `backend-01` scenario, the gateway is the committed scripted adapter and
the suite's autouse network guard stays in force. Nothing here opens a socket or calls a provider.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select, update

from roleward.adapters.persistence.sqlite.analysis_work_items import (
    WorkItemPhase,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    ANALYSIS_WORK_ITEMS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.analysis import fixture_gateway
from roleward.api.analysis_operations import AnalysisOperationAdmission, operation_name
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import analysis, analysis_operations
from roleward.api.settings import Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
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
from roleward.engine.runtime.input_text import NormalisedText

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000001"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000002"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"

#: Owner and session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-000000000011"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-0000-7000-8000-000000000012"
LEARNER_SESSION: Final[str] = "session:0190f3a0-0000-7000-8000-000000000021"
STRANGER_SESSION: Final[str] = "session:0190f3a0-0000-7000-8000-000000000022"

#: Account addresses; no test signs in, so no password verification is paid.
LEARNER_EMAIL: Final[str] = "synthetic-operations-learner@example.test"
STRANGER_EMAIL: Final[str] = "synthetic-operations-stranger@example.test"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-operations-learner-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-operations-stranger-session-token"
LEARNER_CSRF: Final[str] = "synthetic-operations-learner-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-operations-stranger-csrf-token"

#: The snapshot identifier the committed `analyse-job` response quotes; the job text is stored here.
JOB_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"

#: A second saved advert, used to prove that a changed intent under one key conflicts.
OTHER_JOB_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000111"

#: A synthetic saved candidate, so one application serves both operation kinds.
CV_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000101"

#: An identifier no stored operation uses, so a read can prove the unknown case.
UNKNOWN_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000ff"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
JOB_KEY: Final[str] = "infer-operations-job-0001"
SECOND_JOB_KEY: Final[str] = "infer-operations-job-0002"
REVIEW_KEY: Final[str] = "infer-operations-review-0001"
CONFLICT_KEY: Final[str] = "infer-operations-conflict-0001"
SYNC_JOB_KEY: Final[str] = "infer-operations-sync-job-0001"

#: The frozen scenario, the two snapshot kinds and a private sentence from each stored text.
SCENARIO: Final[str] = "backend-01"
JOB_TEXT_KIND: Final[str] = "job_text"
CANDIDATE_TEXT_KIND: Final[str] = "candidate_text"
JOB_PRIVATE_NEEDLE: Final[str] = "Design reliable HTTP APIs that other teams can depend on."
CV_PRIVATE_NEEDLE: Final[str] = "Owned the netcode for a squad-based shooter"

#: The instant the seeded rows and the injected clocks start from.
START: Final[datetime] = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

#: Session timestamps; the fixture session is live for the whole test.
SEEDED_AT: Final[datetime] = START - timedelta(hours=1)
#: The fixture proves operation behaviour, not session expiry, so its session must outlive any clock
#: the suite is run under: a finite pin rots the day the wall clock passes it.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: How many identifiers each sequence can hand out in one test.
ANALYSIS_RUN_ID_COUNT: Final[int] = 20
OPERATION_ID_COUNT: Final[int] = 40

#: Timing bounds of the latched gateway. A generation this module never requests cannot hang the
#: test, and one it wrongly requested fails it rather than stalling the suite.
GATEWAY_BLOCK_SECONDS: Final[float] = 10.0

#: Every member the closed operation summary publishes, and nothing else.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "run_id",
        "kind",
        "state",
        "revision",
        "updated_at",
        "inputs",
        "steps",
        "retryable",
        "error_code",
        "result_run_id",
    }
)

#: Every member one published stage entry carries, and nothing else.
STEP_KEYS: Final[frozenset[str]] = frozenset({"schema_version", "state", "phase", "run_id"})

#: Member names a closed metadata document must never publish, at any depth.
FORBIDDEN_MEMBERS: Final[tuple[str, ...]] = (
    "model",
    "usage",
    "prompt",
    "prompt_version",
    "text",
    "content",
    "excerpt",
    "response",
    "payload",
    "message",
)

#: Tables a refused or replayed request must leave exactly as it found them.
TRACKED_TABLES: Final[tuple[Table, ...]] = (
    RECORDS,
    IDEMPOTENCY_KEYS,
    OPERATION_RUNS,
    ANALYSIS_WORK_ITEMS,
)

#: The two additive route templates this card mounts, with their parameters unfilled.
#:
#: The explicit retry template is INF-A05's and is deliberately absent: this card queues work and
#: reads it, and a route it does not serve must not be registered by it.
OPERATION_PATHS: Final[tuple[str, str]] = (
    "/api/v1/journeys/{journey_id}/analysis-operations",
    "/api/v1/journeys/{journey_id}/analysis-operations/{run_id}",
)

#: Operation identifiers the additive router publishes.
OPERATION_IDS: Final[frozenset[str]] = frozenset(
    {
        "startJourneyAnalysisOperation",
        "readJourneyAnalysisOperation",
        "readLatestJourneyAnalysisOperation",
    }
)

#: The four synchronous analysis route templates, which this card must leave untouched.
SYNCHRONOUS_PATHS: Final[tuple[str, ...]] = (
    "/api/v1/journeys/{journey_id}/analyses",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/status",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/gaps",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/requirements",
)

#: Operation identifiers the synchronous analysis router publishes.
SYNCHRONOUS_IDS: Final[frozenset[str]] = frozenset(
    {
        "startJourneyAnalysis",
        "readJourneyAnalysisStatus",
        "readJourneyAnalysisGaps",
        "readJourneyAnalysisRequirements",
    }
)


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns.

    Attributes:
        email: Address the account was seeded with; never used to sign in.
        owner_id: Principal identifier every scoped row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token an unsafe request must echo in `X-CSRF-Token`.
        journey: Journey the principal owns.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header. A test that omits it proves the
                start route's refusal.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers

    def start_headers(self, key: str, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one operation start request.

        Args:
            key: `Idempotency-Key` value.
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared media type and the replay key.
        """
        return {
            **self.headers(csrf=csrf),
            "Content-Type": "application/json",
            "Idempotency-Key": key,
        }


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


class _SequenceIds:
    """Callable identifier source returning one increasing sequence and counting its calls.

    Attributes:
        calls: How many identifiers have been handed out.
    """

    def __init__(self, prefix: str, count: int, *, group: str = "2000") -> None:
        """Start one increasing sequence of identifiers under one prefix.

        Args:
            prefix: Identifier prefix the contract grammar requires, for example `run`.
            count: How many identifiers the sequence can hand out.
            group: Third UUID group both sequences keep distinct. The synchronous facade and the
                operation admission mint run identifiers from separate sources here, so they need
                separate namespaces; a deployment mints random UUIDv7 values for both.
        """
        self._prefix = prefix
        self._count = count
        self._group = group
        self.calls = 0

    def __call__(self) -> str:
        """Return the next identifier and count the call.

        Returns:
            One `<prefix>:<uuid7>` value.

        Raises:
            IndexError: If more identifiers were asked for than the sequence holds.
        """
        if self.calls >= self._count:
            raise IndexError(f"the {self._prefix} sequence is exhausted")
        self.calls += 1
        return f"{self._prefix}:0190f3a0-{self._group}-7000-8000-{self.calls:012d}"


class _MovingClock:
    """Clock that advances one second per read, so two attempts cannot share one instant."""

    def __init__(self) -> None:
        """Start the clock at the module's fixed instant."""
        self.reads = 0

    def __call__(self) -> datetime:
        """Return the next instant.

        Returns:
            A timezone-aware instant one second later than the previous read.
        """
        self.reads += 1
        return START + timedelta(seconds=self.reads)


class _LatchedGateway:
    """Model gateway double that records every generation and can hold one open.

    The operation routes must never reach a model: a start reserves work and answers, and a status
    read renders stored rows. Setting `block` makes any accidental generation wait for `release`,
    which no test of the additive routes ever sets, so the mistake fails loudly instead of silently
    spending a call. The synchronous route tests read the same recorder with `block` off.

    Attributes:
        calls: Task slug of every generation, in call order.
        entered: Event set when a blocked generation was reached.
        block: Whether the next generation waits for `release` before answering.
    """

    def __init__(self, inner: ModelGateway) -> None:
        """Bind the double to the scripted gateway that performs real fixture work.

        Args:
            inner: Gateway answering the committed fixture responses.
        """
        self._inner = inner
        self.calls: list[str] = []
        self.entered = threading.Event()
        self.release = threading.Event()
        self.block = False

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
        """Record the call, optionally block it, and delegate one generation.

        Args:
            task: Task slug selecting the prompt and the scripted response.
            context: Prompt-ready engine context.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget.

        Returns:
            The scripted gateway's validated result.

        Raises:
            AssertionError: If a blocked generation was never released. The additive routes must not
                reach a gateway, so reaching one is the defect this double reports.
        """
        self.calls.append(task)
        if self.block:
            self.entered.set()
            if not self.release.wait(timeout=GATEWAY_BLOCK_SECONDS):
                raise AssertionError("the operation routes reached the model gateway")
        return self._inner.generate(task, context, output_schema, limits)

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
    """One served application, its engine and the principals the tests act as.

    Attributes:
        client: Client whose requests the in-process application answers.
        engine: This test's migrated database engine.
        app: The application the client drives.
        gateway: Gateway the synchronous route was given, recording every call.
        admission: The admission boundary the additive routes resolve.
        learner: The principal the journey-scoped tests act as.
        stranger: A second principal owning the other journey.
    """

    client: httpx.Client
    engine: Engine
    app: FastAPI
    gateway: _LatchedGateway
    admission: AnalysisOperationAdmission
    learner: _Account
    stranger: _Account


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; the migrated fixture copy.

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
    )


def _build_app(
    engine: Engine,
    settings: Settings,
    *,
    gateway: ModelGateway,
    admission: AnalysisOperationAdmission,
    run_ids: Callable[[], str],
    clock: Callable[[], datetime],
) -> FastAPI:
    """Build the minimal application these tests drive.

    The application carries exactly what the two routers depend on — the engine, the sign-in
    throttle the session dependency requires, a request-ID/logging/telemetry stack, the
    failure-envelope handlers, the synchronous analysis router and the additive operation router.
    The real factory is not used, so this module drives the routes without the sign-in flow; one
    test asks the mounted application about its own route table.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle is derived from.
        gateway: Model gateway the synchronous analysis service must resolve.
        admission: Admission boundary the operation routes must resolve.
        run_ids: Source of synchronous facade run identifiers.
        clock: Source of every persisted instant, for both routers.

    Returns:
        The configured application.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(analysis.router)
    application.include_router(analysis_operations.router)
    # The replaceable collaborators are overridden rather than replaced, so each router still
    # builds its service through the same dependency a deployment uses.
    application.dependency_overrides[analysis.analysis_gateway] = lambda: gateway
    application.dependency_overrides[analysis.analysis_run_ids] = lambda: run_ids
    application.dependency_overrides[analysis.analysis_clock] = lambda: clock
    application.dependency_overrides[analysis_operations.analysis_operation_admission] = lambda: (
        admission
    )
    application.dependency_overrides[analysis_operations.analysis_operation_clock] = lambda: clock
    return application


def _seed(engine: Engine, account: _Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey it owns.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=account.owner_id, created_at=issued_at)
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=account.owner_id,
                email=account.email,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=account.session_id,
                owner_id=account.owner_id,
                token_hash=hash_session_token(account.token),
                csrf_token=account.csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic operations sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=issued_at,
                version=1,
            )
        )


def _scope(account: _Account) -> Scope:
    """Build one journey-bound scope for a seeded principal.

    Args:
        account: Principal whose journey the scope names.

    Returns:
        The immutable owner-and-journey scope.
    """
    return Scope(owner_id=account.owner_id, journey_id=account.journey)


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
    engine: Engine, account: _Account, *, source_id: str, kind: str, title: str
) -> None:
    """Store one captured synthetic text in one principal's journey.

    Args:
        engine: This test's engine.
        account: Principal whose journey the snapshot belongs to.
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
            locator="private://synthetic-operations-fixture",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=START,
            applicability="synthetic operations fixture",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(
        _scope(account), source_id, record, created_at=START, expected_version=None
    )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness with both principals, their journeys and the frozen inputs seeded. The context
        manager is what releases the engine's file handle, so on Windows the temporary directory
        can be removed when the block exits.
    """
    engine = create_sqlite_engine(database_path)
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: START)
    catalog.seed_committed_catalog()
    gateway = _LatchedGateway(fixture_gateway(catalog))
    admission = AnalysisOperationAdmission(
        engine,
        new_run_id=_SequenceIds("run", OPERATION_ID_COUNT),
        new_work_item_id=_SequenceIds("work", OPERATION_ID_COUNT),
    )
    run_ids = _SequenceIds("run", ANALYSIS_RUN_ID_COUNT, group="0000")
    clock = _MovingClock()
    application = _build_app(
        engine,
        _settings(database_path),
        gateway=gateway,
        admission=admission,
        run_ids=run_ids,
        clock=clock,
    )
    _seed(engine, LEARNER)
    _seed(engine, STRANGER)
    _store_source(
        engine, LEARNER, source_id=JOB_SOURCE_ID, kind=JOB_TEXT_KIND, title="Synthetic advert"
    )
    _store_source(
        engine,
        LEARNER,
        source_id=OTHER_JOB_SOURCE_ID,
        kind=JOB_TEXT_KIND,
        title="Synthetic second advert",
    )
    _store_source(engine, LEARNER, source_id=CV_SOURCE_ID, kind=CANDIDATE_TEXT_KIND, title="CV")
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                gateway=gateway,
                admission=admission,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the analysis and operation routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness with both principals and the frozen inputs seeded.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _operations_path(journey: str) -> str:
    """Return the collection path of one journey's analysis operations.

    Args:
        journey: Journey identifier.

    Returns:
        The request path, without a trailing slash so no redirect is answered.
    """
    return f"/api/v1/journeys/{journey}/analysis-operations"


def _operation_path(journey: str, run_id: str) -> str:
    """Return the status path of one analysis operation.

    Args:
        journey: Journey identifier the operation belongs to.
        run_id: Operation run identifier.

    Returns:
        The request path.
    """
    return f"{_operations_path(journey)}/{run_id}"


def _job_body(source_id: str = JOB_SOURCE_ID) -> bytes:
    """Build one job start body, member for member as the contract states it.

    Args:
        source_id: Saved advert the operation analyses.

    Returns:
        The encoded JSON body.
    """
    return json.dumps({"schema_version": 1, "kind": "job", "source_id": source_id}).encode()


def _review_body(
    job_source_id: str = JOB_SOURCE_ID, candidate_source_id: str = CV_SOURCE_ID
) -> bytes:
    """Build one review start body, member for member as the contract states it.

    Args:
        job_source_id: Saved advert the review reads.
        candidate_source_id: Saved candidate the review reads.

    Returns:
        The encoded JSON body.
    """
    return json.dumps(
        {
            "schema_version": 1,
            "kind": "review",
            "job_source_id": job_source_id,
            "candidate_source_id": candidate_source_id,
        }
    ).encode()


def _counts(engine: Engine) -> dict[str, int]:
    """Count the rows of every table one admission touches.

    Args:
        engine: This test's engine.

    Returns:
        Table name to row count, so a refusal or a replay can be proved to have written nothing.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in TRACKED_TABLES
        }


def _work_rows(engine: Engine) -> list[sa.Row[tuple[object, ...]]]:
    """Read every queue row in a stable order.

    Args:
        engine: This test's engine.

    Returns:
        The raw rows, so a test can inspect a column the decoded record does not publish.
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


def _advance(
    engine: Engine,
    run_id: str,
    state: WorkItemState,
    *,
    phase: WorkItemPhase | None = None,
    revision: int,
    error_code: ErrorCode | None = None,
) -> None:
    """Move one stored queue row to another state through the registry's transaction helper.

    This is the worker seam INF-A04 fills, standing in for it: the card has no worker, so a
    test-owned helper writes the row a worker would and the routes are proved to read whatever the
    registry holds. The write goes through the same `write_transaction` helper the registry uses and
    names the row by its run, so the operation under test is the one that moves.

    Args:
        engine: This test's engine.
        run_id: Run identifier of the operation whose row is moved.
        state: State to store.
        phase: Execution marker to store, or `None` to clear it.
        revision: Optimistic revision the row records after the write; it must increase, because a
            client compares it to order two answers.
        error_code: Closed failure code to store, or `None` to clear it.
    """
    values: dict[str, object] = {
        "state": state.value,
        "phase": None if phase is None else phase.value,
        "revision": revision,
        "error_code": None if error_code is None else error_code.value,
    }
    with write_transaction(engine) as connection:
        changed = connection.execute(
            update(ANALYSIS_WORK_ITEMS)
            .where(ANALYSIS_WORK_ITEMS.c.run_id == run_id)
            .values(**values)
        ).rowcount
    assert changed == 1, f"expected exactly one queue row for {run_id}, changed {changed}"


def _started(harness: _Harness, body: bytes, key: str) -> tuple[dict[str, object], str]:
    """Start one operation and return its summary and the `Location` header it advertised.

    Args:
        harness: Served application and principals.
        body: Validated start body to submit.
        key: Idempotency key the start is recorded under.

    Returns:
        The summary document and the status path.

    Raises:
        AssertionError: If the start did not answer `202`.
    """
    response = harness.client.post(
        _operations_path(harness.learner.journey),
        content=body,
        headers=harness.learner.start_headers(key),
    )
    assert response.status_code == 202, response.text
    document = _document_of(response)
    return document, response.headers["Location"]


def _document_of(response: httpx.Response) -> dict[str, object]:
    """Reduce one success envelope to its operation summary.

    Args:
        response: Response whose envelope is read.

    Returns:
        The summary document as parsed JSON.

    Raises:
        AssertionError: If the envelope is not the documented success shape.
    """
    body = _object(response.json())
    assert body["status"] == "complete"
    return _object(body["result"])


def _status(harness: _Harness, run_id: str) -> dict[str, object]:
    """Read one operation's status and return its summary.

    Args:
        harness: Served application and principals.
        run_id: Operation to read.

    Returns:
        The summary document.

    Raises:
        AssertionError: If the status route did not answer `200`.
    """
    response = harness.client.get(
        _operation_path(harness.learner.journey, run_id), headers=harness.learner.headers()
    )
    assert response.status_code == 200, response.text
    return _document_of(response)


def _latest(harness: _Harness, kind: str) -> httpx.Response:
    """Read the newest operation of one kind as the learner.

    Args:
        harness: Served application and principals.
        kind: Operation family the query selects.

    Returns:
        The response, which the caller asserts on.
    """
    return harness.client.get(
        _operations_path(harness.learner.journey), params={"kind": kind}, headers=LEARNER.headers()
    )


def _object(value: object) -> dict[str, object]:
    """Narrow one untrusted JSON value to an object.

    Args:
        value: Parsed JSON value.

    Returns:
        The value as a mapping.

    Raises:
        AssertionError: If the value is not a JSON object.
    """
    assert isinstance(value, dict), value
    return cast("dict[str, object]", value)


def _failure_code(response: httpx.Response) -> str:
    """Return the closed code of one failure envelope.

    Args:
        response: Response whose body is read.

    Returns:
        The `result.code` value.

    Raises:
        AssertionError: If the body is not the shared failure envelope.
    """
    body = _object(response.json())
    assert body["status"] == "failed", body
    return str(_object(body["result"])["code"])


def _members(value: object) -> set[str]:
    """Collect every object key in one parsed JSON document, at any depth.

    Args:
        value: Parsed JSON value to walk.

    Returns:
        The set of member names the document publishes.
    """
    names: set[str] = set()
    if isinstance(value, dict):
        for key, nested in cast("Mapping[str, object]", value).items():
            names.add(key)
            names |= _members(nested)
    elif isinstance(value, list):
        for nested in cast("list[object]", value):
            names |= _members(nested)
    return names


def test_a_latched_provider_answers_202_and_a_readable_queued_status_before_any_generation(
    harness: _Harness,
) -> None:
    """The start answers 202 and its status is readable while no generation has been requested."""
    harness.gateway.block = True

    document, _location = _started(harness, _job_body(), JOB_KEY)

    assert document["state"] == "queued"
    assert document["revision"] == 1
    # The provider is latched: a generation would set `entered` and wait for a release no test
    # sets. Nothing reached it, which is what "queued before any generation" means.
    assert harness.gateway.calls == []
    assert not harness.gateway.entered.is_set()
    # The reserved run records no provider provenance at all: it has not been executed.
    run = _run_rows(harness.engine)[0]
    assert run.model is None
    assert run.prompt_version is None
    assert run.usage is None
    # The reserved status is readable immediately, from the same row.
    queued = _status(harness, str(document["run_id"]))
    assert queued == document
    # A worker's report is what moves the row, and the route reads it as it is; the gateway is
    # still untouched, so nothing ran behind the response.
    _advance(
        harness.engine,
        str(document["run_id"]),
        WorkItemState.RUNNING,
        phase=WorkItemPhase.LOADING_INPUTS,
        revision=2,
    )
    running = _status(harness, str(document["run_id"]))
    assert running["state"] == "running"
    assert running["revision"] == 2
    assert running["steps"] == {
        "job": {
            "schema_version": 1,
            "state": "running",
            "phase": "loading_inputs",
            "run_id": document["run_id"],
        }
    }
    # The terminal report is readable too, and it is what publishes the result link: the run the
    # existing detail route serves is the reserved run the admission answered with.
    _advance(
        harness.engine,
        str(document["run_id"]),
        WorkItemState.COMPLETE,
        phase=WorkItemPhase.READY,
        revision=3,
    )
    complete = _status(harness, str(document["run_id"]))
    assert complete["state"] == "complete"
    assert complete["revision"] == 3
    assert complete["result_run_id"] == document["run_id"]
    assert _object(complete["steps"])["job"] == {
        "schema_version": 1,
        "state": "complete",
        "phase": "ready",
        "run_id": document["run_id"],
    }
    assert harness.gateway.calls == []
    assert not harness.gateway.entered.is_set()


def test_the_status_route_answers_the_documented_summary_with_a_location_header(
    harness: _Harness,
) -> None:
    """The start advertises the status path, which answers exactly the documented summary."""
    document, location = _started(harness, _job_body(), JOB_KEY)

    assert location == _operation_path(harness.learner.journey, str(document["run_id"]))
    response = harness.client.get(location, headers=harness.learner.headers())
    assert response.status_code == 200, response.text
    assert response.headers["Cache-Control"] == "no-store"
    summary = _document_of(response)

    assert set(summary) == DOCUMENT_KEYS
    assert summary["schema_version"] == 1
    assert summary["kind"] == "job"
    assert summary["state"] == "queued"
    assert summary["revision"] == 1
    assert isinstance(summary["updated_at"], str)
    assert summary["retryable"] is False
    assert summary["error_code"] is None
    assert summary["result_run_id"] is None
    # Pinned inputs are identifier-and-version pairs, in the order the start stated them.
    inputs = cast("list[Mapping[str, object]]", summary["inputs"])
    assert [(input["source_id"], input["version"]) for input in inputs] == [(JOB_SOURCE_ID, 1)]
    # The one applicable stage is the job stage, and its run is the run the start reserved.
    steps = _object(summary["steps"])
    assert set(steps) == {"job"}
    assert set(_object(steps["job"])) == STEP_KEYS
    assert steps["job"] == {
        "schema_version": 1,
        "state": "queued",
        "phase": "queued",
        "run_id": summary["run_id"],
    }


def test_the_same_replay_answers_202_with_the_same_handle(harness: _Harness) -> None:
    """A repeated key answers 202 with the original handle and the operation's current state."""
    first, first_location = _started(harness, _job_body(), JOB_KEY)
    run_id = str(first["run_id"])
    _advance(
        harness.engine,
        run_id,
        WorkItemState.RUNNING,
        phase=WorkItemPhase.REQUESTING_MODEL,
        revision=3,
    )
    before = _counts(harness.engine)

    replay, replay_location = _started(harness, _job_body(), JOB_KEY)

    assert replay["run_id"] == run_id
    assert replay_location == first_location
    # The answer is the row as it is now, not the receipt the first start wrote.
    assert replay["state"] == "running"
    assert replay["revision"] == 3
    assert _object(replay["steps"])["job"] == {
        "schema_version": 1,
        "state": "running",
        "phase": "requesting_model",
        "run_id": run_id,
    }
    # A replay reads its reservation and writes nothing at all.
    assert _counts(harness.engine) == before
    assert len(_run_rows(harness.engine)) == 1
    assert len(_work_rows(harness.engine)) == 1


def test_a_changed_intent_under_one_key_keeps_the_conflict(harness: _Harness) -> None:
    """One key reserved a different advert is the typed conflict, and nothing is written."""
    _started(harness, _job_body(), CONFLICT_KEY)
    before = _counts(harness.engine)

    response = harness.client.post(
        _operations_path(harness.learner.journey),
        content=_job_body(OTHER_JOB_SOURCE_ID),
        headers=harness.learner.start_headers(CONFLICT_KEY),
    )

    assert response.status_code == 409, response.text
    assert _failure_code(response) == "IDEMPOTENCY_CONFLICT"
    failure = _object(_object(response.json())["result"])
    assert failure["details"] == {"operation": operation_name("job")}
    assert failure["retryable"] is False
    assert _counts(harness.engine) == before
    # The original reservation still answers its own intent.
    replay, _location = _started(harness, _job_body(), CONFLICT_KEY)
    assert replay["kind"] == "job"
    inputs = cast("list[Mapping[str, object]]", replay["inputs"])
    assert [input["source_id"] for input in inputs] == [JOB_SOURCE_ID]


def test_latest_by_kind_reattaches_the_same_operation(harness: _Harness) -> None:
    """The collection read answers the newest operation of the kind, as its status read does."""
    first, _first_location = _started(harness, _job_body(), JOB_KEY)
    # A terminal row is not joined, so the second key reserves its own job operation.
    _advance(
        harness.engine,
        str(first["run_id"]),
        WorkItemState.COMPLETE,
        phase=WorkItemPhase.READY,
        revision=4,
    )
    second, _second_location = _started(harness, _job_body(), SECOND_JOB_KEY)
    _advance(
        harness.engine,
        str(second["run_id"]),
        WorkItemState.RUNNING,
        phase=WorkItemPhase.REQUESTING_MODEL,
        revision=2,
    )
    review, _review_location = _started(harness, _review_body(), REVIEW_KEY)

    latest_job = _latest(harness, "job")

    assert latest_job.status_code == 200, latest_job.text
    assert latest_job.headers["Cache-Control"] == "no-store"
    reattached = _document_of(latest_job)
    assert reattached["run_id"] == second["run_id"]
    assert reattached["state"] == "running"
    # The reattachment read is the status read: one document, whichever address served it.
    assert reattached == _status(harness, str(second["run_id"]))
    # The kind narrows the answer, so a review operation is never returned by a job read.
    latest_review = _latest(harness, "review")
    assert latest_review.status_code == 200, latest_review.text
    reviewed = _document_of(latest_review)
    assert reviewed["run_id"] == review["run_id"]
    assert reviewed["kind"] == "review"
    inputs = cast("list[Mapping[str, object]]", reviewed["inputs"])
    assert [input["source_id"] for input in inputs] == [JOB_SOURCE_ID, CV_SOURCE_ID]


def test_latest_by_kind_answers_the_documented_404_when_none_exists(harness: _Harness) -> None:
    """A journey with no operation of the kind answers the identical scoped not-found."""
    absent = _latest(harness, "job")
    reviewed_absent = _latest(harness, "review")
    unknown_journey = harness.client.get(
        _operations_path(UNKNOWN_JOURNEY), params={"kind": "job"}, headers=LEARNER.headers()
    )

    for response in (absent, reviewed_absent, unknown_journey):
        assert response.status_code == 404, response.text
        assert _failure_code(response) == "NOT_FOUND"
        assert _object(_object(response.json())["result"])["details"] == {}
    # Nothing to reattach to is not an oracle: the empty journey and the unknown one are one body.
    assert absent.json() == unknown_journey.json()


def test_a_foreign_or_unknown_run_id_is_a_scoped_404(harness: _Harness) -> None:
    """A foreign journey, a foreign operation and an unknown identifier answer one scoped 404."""
    document, _location = _started(harness, _job_body(), JOB_KEY)
    run_id = str(document["run_id"])

    foreign_run = harness.client.get(
        _operation_path(STRANGER.journey, run_id), headers=STRANGER.headers()
    )
    foreign_journey = harness.client.get(
        _operation_path(LEARNER.journey, run_id), headers=STRANGER.headers()
    )
    unknown_run = harness.client.get(
        _operation_path(LEARNER.journey, UNKNOWN_RUN_ID), headers=LEARNER.headers()
    )

    for response in (foreign_run, foreign_journey, unknown_run):
        assert response.status_code == 404, response.text
        assert _failure_code(response) == "NOT_FOUND"
        assert _object(_object(response.json())["result"])["details"] == {}
    assert foreign_run.json() == foreign_journey.json() == unknown_run.json()


def test_every_response_is_no_store_and_the_start_requires_csrf(harness: _Harness) -> None:
    """Every successful answer is uncacheable, and an unsafe start without the CSRF token is 403."""
    before = _counts(harness.engine)

    refused = harness.client.post(
        _operations_path(harness.learner.journey),
        content=_job_body(),
        headers=harness.learner.start_headers(JOB_KEY, csrf=False),
    )

    assert refused.status_code == 403, refused.text
    assert _failure_code(refused) == "ACCESS_DENIED"
    assert _counts(harness.engine) == before

    started = harness.client.post(
        _operations_path(harness.learner.journey),
        content=_job_body(),
        headers=harness.learner.start_headers(JOB_KEY),
    )
    assert started.status_code == 202, started.text
    run_id = str(_document_of(started)["run_id"])
    status = harness.client.get(
        _operation_path(harness.learner.journey, run_id), headers=LEARNER.headers()
    )
    latest = _latest(harness, "job")

    for response in (started, status, latest):
        assert response.status_code < 300, response.text
        assert response.headers["Cache-Control"] == "no-store", response.request.url


def test_a_failed_row_publishes_its_closed_code_and_retry_statement(
    harness: _Harness,
) -> None:
    """A failed queue row publishes the closed code it recorded and its retry statement."""
    document, _location = _started(harness, _job_body(), JOB_KEY)
    run_id = str(document["run_id"])

    _advance(
        harness.engine,
        run_id,
        WorkItemState.FAILED,
        revision=2,
        error_code=ErrorCode.PROVIDER_UNAVAILABLE,
    )
    failed = _status(harness, run_id)

    assert failed["state"] == "failed"
    assert failed["error_code"] == "PROVIDER_UNAVAILABLE"
    assert failed["retryable"] is True
    # A failed operation has no readable result, so no identifier is advertised for one.
    assert failed["result_run_id"] is None
    assert _object(failed["steps"])["job"] == {
        "schema_version": 1,
        "state": "failed",
        "phase": None,
        "run_id": run_id,
    }


def test_the_status_document_carries_no_source_prompt_or_model_text(harness: _Harness) -> None:
    """The published summary and its stored rows hold identifiers, states and versions only."""
    document, _location = _started(harness, _review_body(), REVIEW_KEY)

    response = harness.client.get(
        _operation_path(harness.learner.journey, str(document["run_id"])),
        headers=harness.learner.headers(),
    )
    assert response.status_code == 200, response.text
    published = response.text
    summary = _document_of(response)
    # No member of the summary, at any depth, names a content-bearing field.
    members = _members(summary)
    for forbidden in FORBIDDEN_MEMBERS:
        assert forbidden not in members, forbidden
    # Neither private sentence of the frozen scenario can appear in the response or in the rows.
    stored = json.dumps(
        {
            "work_items": [
                # `Row._mapping` is SQLAlchemy's documented accessor for a row as a mapping.
                {str(column): str(value) for column, value in row._mapping.items()}  # pyright: ignore[reportPrivateUsage]
                for row in _work_rows(harness.engine)
            ],
            "runs": [
                # `Row._mapping` is SQLAlchemy's documented accessor for a row as a mapping.
                {str(column): str(value) for column, value in row._mapping.items()}  # pyright: ignore[reportPrivateUsage]
                for row in _run_rows(harness.engine)
            ],
        }
    )
    for needle in (JOB_PRIVATE_NEEDLE, CV_PRIVATE_NEEDLE):
        assert needle not in published
        assert needle not in stored
    # The pinned inputs are the two identifiers and their versions, with no hash and no kind.
    inputs = cast("list[Mapping[str, object]]", summary["inputs"])
    assert [set(input) for input in inputs] == [
        {"schema_version", "source_id", "version"},
        {"schema_version", "source_id", "version"},
    ]


def test_the_synchronous_analysis_routes_keep_their_contract(harness: _Harness) -> None:
    """The synchronous start, status and conflict behaviour are exactly what they were."""
    analyses = f"/api/v1/journeys/{LEARNER.journey}/analyses"
    body = json.dumps({"kind": "job", "source_id": JOB_SOURCE_ID}).encode()

    started = harness.client.post(
        analyses, content=body, headers=LEARNER.start_headers(SYNC_JOB_KEY)
    )

    assert started.status_code == 201, started.text
    envelope = _object(started.json())
    assert set(envelope) == {"schema_version", "operation", "run_id", "status", "result"}
    assert envelope["operation"] == "analyse_job"
    assert envelope["status"] == "complete"
    receipt = _object(envelope["result"])
    assert set(receipt) == {
        "schema_version",
        "source_id",
        "source_version",
        "job_run_id",
        "candidate_run_id",
        "replayed",
    }
    assert receipt["source_id"] == JOB_SOURCE_ID
    assert receipt["source_version"] == 1
    assert receipt["replayed"] is False
    # The synchronous route still commits an analysis, and still answers no Location header.
    assert "Location" not in started.headers
    assert harness.gateway.calls == ["analyse-job"]
    run_id = str(envelope["run_id"])

    replay = harness.client.post(
        analyses, content=body, headers=LEARNER.start_headers(SYNC_JOB_KEY)
    )
    assert replay.status_code == 201, replay.text
    assert _object(replay.json())["run_id"] == run_id
    assert _object(_object(replay.json())["result"])["replayed"] is True
    assert harness.gateway.calls == ["analyse-job"]

    conflict = harness.client.post(
        analyses,
        content=json.dumps({"kind": "job", "source_id": OTHER_JOB_SOURCE_ID}).encode(),
        headers=LEARNER.start_headers(SYNC_JOB_KEY),
    )
    assert conflict.status_code == 409, conflict.text
    assert _failure_code(conflict) == "IDEMPOTENCY_CONFLICT"

    refused = harness.client.post(
        analyses, content=body, headers=LEARNER.start_headers(SYNC_JOB_KEY, csrf=False)
    )
    assert refused.status_code == 403, refused.text
    assert _failure_code(refused) == "ACCESS_DENIED"

    status = harness.client.get(f"{analyses}/{run_id}/status", headers=LEARNER.headers())
    assert status.status_code == 200, status.text
    persisted = _object(_object(status.json())["result"])
    assert persisted["status"] == "complete"
    assert persisted["result_available"] is True
    assert (
        harness.client.get(
            f"{analyses}/{UNKNOWN_RUN_ID}/status", headers=LEARNER.headers()
        ).status_code
        == 404
    )

    # The additive route is a second address, not a mode of the old one: the same intent answers
    # 202 with a Location while the legacy route answered 201 with a committed result.
    additive = harness.client.post(
        _operations_path(LEARNER.journey),
        content=_job_body(),
        headers=LEARNER.start_headers(JOB_KEY),
    )
    assert additive.status_code == 202, additive.text
    assert "Location" in additive.headers

    # Both routers are mounted, and neither replaces the other: the four synchronous operations keep
    # their identifiers beside the three additive ones, and the start codes stay distinct.
    routes = [
        route
        for route in (*analysis.router.routes, *analysis_operations.router.routes)
        if isinstance(route, APIRoute) and route.operation_id is not None
    ]
    by_id = {route.operation_id: route for route in routes if route.operation_id is not None}
    assert set(by_id) == set(SYNCHRONOUS_IDS) | set(OPERATION_IDS)
    assert by_id["startJourneyAnalysis"].status_code == 201
    assert by_id["startJourneyAnalysisOperation"].status_code == 202
    synchronous_start = "/api/v1/journeys/{journey_id}/analyses"
    additive_start = "/api/v1/journeys/{journey_id}/analysis-operations"
    assert by_id["startJourneyAnalysis"].path == synchronous_start
    assert by_id["startJourneyAnalysisOperation"].path == additive_start
    # The start routes are the only unsafe ones; every read is a GET with the framework default 200.
    for operation, route in by_id.items():
        expected = ("POST",) if operation.startswith("start") else ("GET",)
        assert tuple(sorted(route.methods or ())) == expected, operation
