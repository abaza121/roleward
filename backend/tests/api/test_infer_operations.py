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
* a review's three child rows render as the three documented steps in workflow order, each with its
  own recorded state, phase and child run identifier;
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

The explicit retry (INF-A05) is proved against the same served application, with no worker in the
process:

* a retry of an interrupted or failed job queues exactly one new attempt, stores the link to the
  operation it continues and replays its own key without writing anything;
* two retry keys pressed for one operation create one attempt, because the second key is aliased to
  the first attempt's run;
* a retry adopts a complete, compatible result over the same pins instead of paying for another
  call: no run, no queue row and no key row is written;
* a deleted, moved or withdrawn pinned input is refused and creates no work item;
* a review parent is refused until its executor lands, and the retry route is scoped to the owner
  and journey exactly like the status read.

UX-13 adds one optional member to the same durable document, and its tests prove:

* a deployment with no installed profile states no estimate at all, and the reply is the documented
  member set byte for byte, so a legacy reply and an older client stay compatible;
* an eligible active run states the admitted instant its queue row recorded plus the expected
  duration its own fingerprint published, and a move to `running` leaves that instant where it was;
* two reads and a reattachment answer the same absolute instant, because the value comes from stored
  facts and never from the time the poll arrived;
* one changed fingerprint member — a moved prompt version, a review's group, another model — finds
  no estimate instead of a duration measured under other conditions;
* a terminal attempt states nothing, a retry states its own admitted instant, and a foreign, unknown
  or other-owner read states nothing at all.

Every fixture is synthetic: the database is a copy of the session's migrated template, the advert
and CV text is the frozen `backend-01` scenario, the gateway is the committed scripted adapter and
the suite's autouse network guard stays in force. Nothing here opens a socket or calls a provider.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, replace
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

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.persistence.sqlite.analysis_runs import (
    AnalysisRunPin,
    AnalysisRunStage,
    SqliteAnalysisRuns,
)
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    WorkItemKind,
    WorkItemPhase,
    WorkItemStage,
    WorkItemState,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    ANALYSIS_WORK_ITEMS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUN_CHECKPOINTS,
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
from roleward.api.analysis import (
    CANDIDATE_PROMPT_VERSION,
    ANALYSIS_GATEWAY_ATTRIBUTE,
    ANALYST_PROMPT_VERSION,
    GAP_PROMPT_VERSION,
    fixture_gateway,
)
from roleward.api.analysis_operations import AnalysisOperationAdmission, operation_name
from roleward.api.analysis_timing import (
    AnalysisTimingProfile,
    ExecutionMode,
    PromptPins,
    ThresholdStatus,
    TimingFingerprint,
    TimingOperationKind,
)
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
from roleward.engine.ports.store import CapturedSourceRecord, payload_content_hash
from roleward.engine.runtime import gap_analysis, job_analysis
from roleward.engine.runtime.analysis_split import Strategy
from roleward.engine.runtime.extraction import InputPin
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

#: Run identifiers of the two extraction stages one review publishes.
#:
#: They sit outside every identifier source this module mints from — the admission's `run` sequence
#: in group `2000` and the synchronous facade's in group `0000` — so a stage row can name a stored
#: run without a worker reserving one in this process.
CHILD_JOB_RUN_ID: Final[str] = "run:0190f3a0-3000-7000-8000-000000000001"
CHILD_CANDIDATE_RUN_ID: Final[str] = "run:0190f3a0-3000-7000-8000-000000000002"

#: Queue-row identifiers of the three stages a review records, one per stage.
CHILD_JOB_WORK_ITEM_ID: Final[str] = "work:0190f3a0-3000-7000-8000-000000000001"
CHILD_CANDIDATE_WORK_ITEM_ID: Final[str] = "work:0190f3a0-3000-7000-8000-000000000002"
CHILD_GAPS_WORK_ITEM_ID: Final[str] = "work:0190f3a0-3000-7000-8000-000000000003"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
JOB_KEY: Final[str] = "infer-operations-job-0001"
SECOND_JOB_KEY: Final[str] = "infer-operations-job-0002"
REVIEW_KEY: Final[str] = "infer-operations-review-0001"
CONFLICT_KEY: Final[str] = "infer-operations-conflict-0001"
SYNC_JOB_KEY: Final[str] = "infer-operations-sync-job-0001"

#: Replay keys the explicit retries of this module are recorded under.
RETRY_KEY: Final[str] = "infer-operations-retry-0001"
SECOND_RETRY_KEY: Final[str] = "infer-operations-retry-0002"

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

#: The optional member a deployment with an installed timing profile adds to the same document.
#:
#: It is asserted separately from `DOCUMENT_KEYS`, because an estimate is published only for an
#: eligible active run: every other reply is the documented set unchanged.
ESTIMATE_KEY: Final[str] = "estimated_finish_at"

#: Expected durations the fixture profile publishes, in seconds, one per operation kind.
JOB_DURATION_SECONDS: Final[float] = 790.0
REVIEW_DURATION_SECONDS: Final[float] = 1140.0

#: The execution fingerprint one job operation of this deployment runs under.
#:
#: It is the deployment's own identity rather than a run's: a queued attempt records no model or
#: prompt pin until it executes, so the fingerprint an estimate is matched against is composed from
#: the record the composition publishes and the versioned pins the analysis modules ship.
JOB_FINGERPRINT: Final[TimingFingerprint] = TimingFingerprint(
    kind=TimingOperationKind.JOB,
    execution_mode=ExecutionMode.QUEUED,
    model=SCRIPTED_CAPABILITIES.model,
    pins=PromptPins(
        policy_version=job_analysis.POLICY_VERSION,
        prompt_versions=(ANALYST_PROMPT_VERSION,),
        output_schema_version=job_analysis.OUTPUT_SCHEMA_VERSION,
    ),
    review_strategy=None,
)

#: The same for a review: two analyst extractions and one gap classification, run serially.
REVIEW_FINGERPRINT: Final[TimingFingerprint] = TimingFingerprint(
    kind=TimingOperationKind.REVIEW,
    execution_mode=ExecutionMode.QUEUED,
    model=SCRIPTED_CAPABILITIES.model,
    pins=PromptPins(
        policy_version=gap_analysis.POLICY_VERSION,
        prompt_versions=(ANALYST_PROMPT_VERSION, CANDIDATE_PROMPT_VERSION, GAP_PROMPT_VERSION),
        output_schema_version=gap_analysis.GAP_ANALYST_TASK.output_schema_version,
    ),
    review_strategy=Strategy.SERIAL,
)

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

#: The three additive route templates the operation router mounts, with their parameters unfilled.
OPERATION_PATHS: Final[tuple[str, ...]] = (
    "/api/v1/journeys/{journey_id}/analysis-operations",
    "/api/v1/journeys/{journey_id}/analysis-operations/{run_id}",
    "/api/v1/journeys/{journey_id}/analysis-operations/{run_id}/retry",
)

#: Operation identifiers the additive router publishes.
OPERATION_IDS: Final[frozenset[str]] = frozenset(
    {
        "startJourneyAnalysisOperation",
        "readJourneyAnalysisOperation",
        "readLatestJourneyAnalysisOperation",
        "retryJourneyAnalysisOperation",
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
class _DeclaredGateway:
    """Gateway double that states one capability record and generates nothing.

    The status route reads only the deployment's declared record, so this double is what proves an
    estimate is matched against the model the deployment's runs are recorded under rather than
    against whatever a profile happened to publish.

    Attributes:
        record: Capability record this deployment reports.
    """

    record: Capabilities

    def capabilities(self) -> Capabilities:
        """Return the record this double was composed with.

        Returns:
            The declared capability record, unmeasured and stating no usage.
        """
        return self.record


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
    engine: Engine,
    account: _Account,
    *,
    source_id: str,
    kind: str,
    title: str,
    access_state: SourceAccessState = SourceAccessState.AVAILABLE,
) -> None:
    """Store one captured synthetic text in one principal's journey.

    Args:
        engine: This test's engine.
        account: Principal whose journey the snapshot belongs to.
        source_id: Snapshot identifier.
        kind: Snapshot kind, `job_text` or `candidate_text`.
        title: Human-readable title.
        access_state: Whether the content could be read when it was captured; a test that stages a
            withdrawn source stores it unavailable from the start, because a captured source keeps
            exactly one immutable version.
    """
    normalised = NormalisedText(_scenario_text(kind))
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind=kind,
            title=title,
            locator="private://synthetic-operations-fixture",
            access_state=access_state,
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


def _open_child_run(harness: _Harness, *, run_id: str, operation: str, source_id: str) -> None:
    """Pin one review child's run through the store the workflow commits through.

    A review's children each open a run of their own, and only INF-A06's workflow does that in the
    product. This module runs no workflow, so the row those stages commit through is opened here
    with the same pin the analyst path writes; the queue rows a status read renders then name a
    stored run rather than an invented identifier.

    Args:
        harness: Served application and principals.
        run_id: Identifier the child attempt commits through.
        operation: Registered operation name the run belongs to.
        source_id: Saved input the child reads, at version 1.
    """
    SqliteAnalysisRuns(harness.engine).open_run(
        _scope(harness.learner),
        AnalysisRunPin(
            run_id=run_id,
            operation=operation,
            idempotency_key=f"synthetic-review-child-{run_id.rsplit('-', 1)[-1]}",
            request={"kind": "review"},
            inputs=(InputPin(source_id=source_id, version=1),),
            policy_version=None,
            prompt_version=None,
            output_schema_name=None,
            output_schema_version=None,
            budget={},
            started_at=START,
        ),
    )


def _append_stage(
    harness: _Harness,
    *,
    work_item_id: str,
    parent_work_item_id: str,
    stage: WorkItemStage,
    state: WorkItemState,
    phase: WorkItemPhase | None,
    run_id: str | None,
) -> None:
    """Append one review child row through the registry's own append path.

    Args:
        harness: Served application and principals.
        work_item_id: Identifier the child queue row holds.
        parent_work_item_id: Review parent the row is a step of.
        stage: Stage the child runs.
        state: Closed state the child reports.
        phase: Execution marker the child recorded, or `None` before one.
        run_id: Run the child commits through, or `None` while it has no attempt.
    """
    AnalysisWorkItemStore(harness.engine).append(
        AnalysisWorkItem(
            work_item_id=work_item_id,
            owner_id=harness.learner.owner_id,
            journey_id=harness.learner.journey,
            kind=WorkItemKind.REVIEW,
            stage=stage,
            parent_work_item_id=parent_work_item_id,
            retry_of_work_item_id=None,
            run_id=run_id,
            state=state,
            phase=phase,
            revision=1,
            attempt_generation=0,
            lease_token=None,
            lease_expires_at=None,
            dispatch_started_at=None,
            reservation_id=None,
            reserved_cost_micros=None,
            compatibility_digest=None,
            error_code=None,
            created_at=START,
            updated_at=START,
        ),
        now=START,
    )


def test_the_review_status_publishes_the_three_stages_it_recorded(harness: _Harness) -> None:
    """A review's recorded children render as the three documented steps, in workflow order."""
    document, _location = _started(harness, _review_body(), REVIEW_KEY)
    run_id = str(document["run_id"])
    # A review publishes no step until its workflow creates a child: the start names the stages it
    # will run, not stages whose rows do not exist.
    assert document["steps"] == {}
    parent = str(_work_item_of(harness, run_id)["work_item_id"])
    _advance(
        harness.engine,
        run_id,
        WorkItemState.RUNNING,
        phase=WorkItemPhase.REQUESTING_MODEL,
        revision=2,
    )
    _open_child_run(
        harness, run_id=CHILD_JOB_RUN_ID, operation="analyse-job", source_id=JOB_SOURCE_ID
    )
    _open_child_run(
        harness,
        run_id=CHILD_CANDIDATE_RUN_ID,
        operation="analyse-candidate",
        source_id=CV_SOURCE_ID,
    )
    _append_stage(
        harness,
        work_item_id=CHILD_JOB_WORK_ITEM_ID,
        parent_work_item_id=parent,
        stage=WorkItemStage.JOB,
        state=WorkItemState.COMPLETE,
        phase=WorkItemPhase.READY,
        run_id=CHILD_JOB_RUN_ID,
    )
    _append_stage(
        harness,
        work_item_id=CHILD_CANDIDATE_WORK_ITEM_ID,
        parent_work_item_id=parent,
        stage=WorkItemStage.CANDIDATE,
        state=WorkItemState.RUNNING,
        phase=WorkItemPhase.REQUESTING_MODEL,
        run_id=CHILD_CANDIDATE_RUN_ID,
    )
    _append_stage(
        harness,
        work_item_id=CHILD_GAPS_WORK_ITEM_ID,
        parent_work_item_id=parent,
        stage=WorkItemStage.GAPS,
        state=WorkItemState.PENDING,
        phase=None,
        run_id=None,
    )

    summary = _status(harness, run_id)

    assert set(summary) == DOCUMENT_KEYS
    assert summary["kind"] == "review"
    assert summary["state"] == "running"
    assert summary["revision"] == 2
    assert summary["retryable"] is False
    assert summary["error_code"] is None
    # The gap stage has published no result, so nothing is advertised for a client to read.
    assert summary["result_run_id"] is None
    assert summary["steps"] == {
        "job": {
            "schema_version": 1,
            "state": "complete",
            "phase": "ready",
            "run_id": CHILD_JOB_RUN_ID,
        },
        "candidate": {
            "schema_version": 1,
            "state": "running",
            "phase": "requesting_model",
            "run_id": CHILD_CANDIDATE_RUN_ID,
        },
        "gaps": {"schema_version": 1, "state": "pending", "phase": None, "run_id": None},
    }
    # The pinned inputs are the two saved documents the review reads, in the start's order.
    inputs = cast("list[Mapping[str, object]]", summary["inputs"])
    assert [(entry["source_id"], entry["version"]) for entry in inputs] == [
        (JOB_SOURCE_ID, 1),
        (CV_SOURCE_ID, 1),
    ]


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
    # The start and retry routes are the only unsafe ones; every read is a GET.
    for operation, route in by_id.items():
        unsafe = operation.startswith("start") or operation.startswith("retry")
        expected = ("POST",) if unsafe else ("GET",)
        assert tuple(sorted(route.methods or ())) == expected, operation


def _retry_path(journey: str, run_id: str) -> str:
    """Return the explicit retry path of one analysis operation.

    Args:
        journey: Journey identifier the operation belongs to.
        run_id: Operation run identifier to continue.

    Returns:
        The request path, without a trailing slash so no redirect is answered.
    """
    return f"{_operation_path(journey, run_id)}/retry"


def _retry_headers(account: _Account, key: str, *, csrf: bool = True) -> dict[str, str]:
    """Build the headers of one explicit retry request.

    The retry states nothing in a body — the prior operation's pins are the request — so the headers
    are the session, the CSRF token and the replay key alone.

    Args:
        account: Principal whose session the request presents.
        key: `Idempotency-Key` value the retry is recorded under.
        csrf: Whether to include the session's CSRF header.

    Returns:
        The request headers.
    """
    return {**account.headers(csrf=csrf), "Idempotency-Key": key}


def _retried(harness: _Harness, run_id: str, key: str) -> tuple[dict[str, object], httpx.Response]:
    """Submit one explicit retry as the learner and return its summary and response.

    Args:
        harness: Served application and principals.
        run_id: Operation to continue.
        key: Replay key the retry is recorded under.

    Returns:
        The summary document and the response that carried it.

    Raises:
        AssertionError: If the retry did not answer `202`.
    """
    response = harness.client.post(
        _retry_path(harness.learner.journey, run_id),
        headers=_retry_headers(harness.learner, key),
    )
    assert response.status_code == 202, response.text
    return _document_of(response), response


def _retry_failure(
    harness: _Harness, run_id: str, key: str, *, csrf: bool = True
) -> httpx.Response:
    """Submit one explicit retry the route is expected to refuse.

    Args:
        harness: Served application and principals.
        run_id: Operation to continue.
        key: Replay key the retry claims.
        csrf: Whether to include the session's CSRF header.

    Returns:
        The refusal response, which the caller asserts on.
    """
    return harness.client.post(
        _retry_path(harness.learner.journey, run_id),
        headers=_retry_headers(harness.learner, key, csrf=csrf),
    )


def _stop_operation(
    engine: Engine,
    run_id: str,
    state: WorkItemState = WorkItemState.FAILED,
    *,
    error_code: ErrorCode | None = ErrorCode.PROVIDER_UNAVAILABLE,
    revision: int = 2,
) -> None:
    """Move one stored operation into a terminal state an explicit retry may continue.

    This is the worker seam the retry stands on: nothing in this module runs a claim, so the row a
    failed or interrupted attempt leaves behind is written here through the same transaction helper
    the registry uses.

    Args:
        engine: This test's engine.
        run_id: Run identifier of the operation whose row is moved.
        state: Terminal state to store; `failed` or `interrupted`.
        error_code: Closed failure code to store, or `None`.
        revision: Revision the row records after the write.
    """
    _advance(engine, run_id, state, revision=revision, error_code=error_code)


def _mark_result_ready(engine: Engine, run_id: str) -> None:
    """Record the committed result document one adopted candidate must carry.

    The retry's adoption decision reads the run's own `result_ready` checkpoint, which a worker
    writes after the typed commit. No worker runs in this module, so the checkpoint is written here;
    the payload is empty because the decision reads the stage, never the document.

    Args:
        engine: This test's engine.
        run_id: Run whose result checkpoint is recorded.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OPERATION_RUN_CHECKPOINTS).values(
                run_id=run_id,
                checkpoint_seq=1,
                owner_id=LEARNER_OWNER,
                journey_id=LEARNER_JOURNEY,
                stage=AnalysisRunStage.RESULT_READY.value,
                payload={},
                created_at=START.isoformat(),
            )
        )


def _queue_rows_for(engine: Engine, retry_of: str) -> list[sa.Row[tuple[object, ...]]]:
    """Read every queue row that names one prior operation as the attempt it continues.

    Args:
        engine: This test's engine.
        retry_of: Work item identifier of the prior operation.

    Returns:
        The raw rows, oldest first.
    """
    with read_transaction(engine) as connection:
        return list(
            connection.execute(
                select(ANALYSIS_WORK_ITEMS)
                .where(ANALYSIS_WORK_ITEMS.c.retry_of_work_item_id == retry_of)
                .order_by(ANALYSIS_WORK_ITEMS.c.created_at)
            ).all()
        )


def _work_item_of(harness: _Harness, run_id: str) -> dict[str, object]:
    """Read one operation's queue row as the raw column mapping.

    Args:
        harness: Served application and principals.
        run_id: Run identifier the row names.

    Returns:
        Column name to stored value.

    Raises:
        AssertionError: If this database holds no such row.
    """
    for row in _work_rows(harness.engine):
        if row.run_id == run_id:
            # `Row._mapping` is SQLAlchemy's documented accessor for a row as a mapping.
            return {str(column): value for column, value in row._mapping.items()}  # pyright: ignore[reportPrivateUsage]
    raise AssertionError(f"no queue row names {run_id}")


def test_a_retry_creates_one_attempt_and_replays_its_key(harness: _Harness) -> None:
    """A retry of a failed job queues one linked attempt, and its key answers that attempt again."""
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    _stop_operation(harness.engine, prior_run)
    before = _counts(harness.engine)

    retried, _retry_location = _retried(harness, prior_run, RETRY_KEY)

    run_id = str(retried["run_id"])
    assert run_id != prior_run
    assert retried["state"] == "queued"
    assert retried["kind"] == "job"
    assert retried["retryable"] is False
    # The prior row is untouched: a retry continues it rather than rewriting it.
    prior = _work_item_of(harness, prior_run)
    assert prior["state"] == WorkItemState.FAILED.value
    assert prior["retry_of_work_item_id"] is None
    # Exactly one new attempt exists, and it names the operation it continues.
    attempts = _queue_rows_for(harness.engine, str(prior["work_item_id"]))
    assert [row.run_id for row in attempts] == [run_id]
    assert attempts[0].state == WorkItemState.QUEUED.value
    assert attempts[0].attempt_generation == 0
    assert attempts[0].dispatch_started_at is None
    assert attempts[0].reservation_id is None
    after = _counts(harness.engine)
    assert after["operation_runs"] == before["operation_runs"] + 1
    assert after["analysis_work_items"] == before["analysis_work_items"] + 1
    assert after["idempotency_keys"] == before["idempotency_keys"] + 1

    # The same key answers the attempt it already admitted and writes nothing at all.
    replayed, _same_location = _retried(harness, prior_run, RETRY_KEY)

    assert replayed["run_id"] == run_id
    assert _counts(harness.engine) == after
    # The retry's run carries the pins the prior attempt reserved, at their exact versions.
    inputs = cast("list[Mapping[str, object]]", replayed["inputs"])
    assert [(entry["source_id"], entry["version"]) for entry in inputs] == [(JOB_SOURCE_ID, 1)]

    # A replay answers before anything is resolved again: deleting the pinned input afterwards does
    # not turn the stored key into a refusal.
    with write_transaction(harness.engine) as connection:
        connection.execute(sa.delete(RECORDS).where(RECORDS.c.record_id == JOB_SOURCE_ID))
    after_deletion = _retried(harness, prior_run, RETRY_KEY)
    assert after_deletion[0]["run_id"] == run_id
    assert _work_counts(harness.engine) == _work_counts_of(after)


def test_two_retry_keys_for_one_interrupted_run_create_one_attempt(harness: _Harness) -> None:
    """Two keys pressed for one interrupted operation join one attempt instead of paying twice."""
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    _stop_operation(
        harness.engine, prior_run, WorkItemState.INTERRUPTED, error_code=None, revision=3
    )
    before = _counts(harness.engine)

    first, _first_location = _retried(harness, prior_run, RETRY_KEY)
    second, _second_location = _retried(harness, prior_run, SECOND_RETRY_KEY)

    assert first["run_id"] == second["run_id"]
    prior = _work_item_of(harness, prior_run)
    attempts = _queue_rows_for(harness.engine, str(prior["work_item_id"]))
    assert len(attempts) == 1
    after = _counts(harness.engine)
    assert after["operation_runs"] == before["operation_runs"] + 1
    assert after["analysis_work_items"] == before["analysis_work_items"] + 1
    # Both keys name the one attempt: the second was aliased, not reserved.
    assert after["idempotency_keys"] == before["idempotency_keys"] + 2
    replayed = _retried(harness, prior_run, SECOND_RETRY_KEY)
    assert replayed[0]["run_id"] == first["run_id"]
    assert _counts(harness.engine) == after


def test_a_retry_adopts_a_compatible_committed_child_without_a_new_run(harness: _Harness) -> None:
    """A complete, compatible result over the same pins is adopted instead of paid for again."""
    committed, _location = _started(harness, _job_body(), JOB_KEY)
    committed_run = str(committed["run_id"])
    _stop_operation(harness.engine, committed_run, WorkItemState.COMPLETE, error_code=None)
    _mark_result_ready(harness.engine, committed_run)
    # A second admission of the same pins reserves its own run because the first row is terminal;
    # that attempt fails, and its retry is the call under test.
    prior_document, _prior_location = _started(harness, _job_body(), SECOND_JOB_KEY)
    prior_run = str(prior_document["run_id"])
    _stop_operation(harness.engine, prior_run)
    before = _counts(harness.engine)

    adopted, response = _retried(harness, prior_run, RETRY_KEY)

    assert adopted["run_id"] == committed_run
    assert adopted["state"] == "complete"
    assert adopted["kind"] == "job"
    assert response.headers["Location"] == _operation_path(harness.learner.journey, committed_run)
    # Adoption is not a new attempt: no run, no queue row and no key row was written, and no
    # reservation was taken.
    assert _counts(harness.engine) == before
    prior_item = str(_work_item_of(harness, prior_run)["work_item_id"])
    assert _queue_rows_for(harness.engine, prior_item) == []
    assert harness.gateway.calls == []
    # The answer is deterministic: pressing again lands on the same committed run.
    assert _retried(harness, prior_run, SECOND_RETRY_KEY)[0]["run_id"] == committed_run
    assert _counts(harness.engine) == before


def _work_counts_of(counts: Mapping[str, int]) -> dict[str, int]:
    """Narrow one table-count mapping to the tables a retry writes.

    Args:
        counts: Table name to row count, as `_counts` returns it.

    Returns:
        The subset a queued attempt would change, so a test that edits a stored record can still
        compare the request's own writes.
    """
    return {
        name: counts[name] for name in ("idempotency_keys", "operation_runs", "analysis_work_items")
    }


def _work_counts(engine: Engine) -> dict[str, int]:
    """Count only the tables a retry writes when it queues an attempt.

    A record row is deliberately not counted here: a test that deletes or rewrites a saved input
    changes `records` on purpose, and the refusal under test is about the key, run and queue rows.

    Args:
        engine: This test's engine.

    Returns:
        Row count per table a retry would write, so a refusal can be proved to have written none.
    """
    return _work_counts_of(_counts(engine))


def _rewrite_stored_capture(
    engine: Engine,
    *,
    record_id: str,
    text: str | None = None,
    access_state: SourceAccessState | None = None,
) -> None:
    """Rewrite one stored capture's text or access state at the version it already holds.

    A captured source keeps exactly one immutable version, so neither "the pinned input went
    stale" nor "the pinned input was withdrawn" can be staged by writing version 2. Both are
    staged the way a finished extraction would leave the row: the same version whose content no
    longer hashes to the pin, or whose access state is no longer available.

    Args:
        engine: This test's engine.
        record_id: Stored capture to rewrite.
        text: Replacement text, or `None` to keep the stored text. Its hash is stored beside it, so
            a rewritten record stays self-consistent.
        access_state: Replacement access state, or `None` to keep the stored one.
    """
    with write_transaction(engine) as connection:
        row = connection.execute(
            select(RECORDS.c.payload).where(RECORDS.c.record_id == record_id)
        ).one()
        payload = dict(cast("Mapping[str, object]", row.payload))
        snapshot = dict(cast("Mapping[str, object]", payload["snapshot"]))
        if text is not None:
            normalised = NormalisedText(text)
            snapshot["content_hash"] = normalised.content_hash
            payload["text"] = normalised.text
        if access_state is not None:
            snapshot["access_state"] = access_state.value
        payload["snapshot"] = snapshot
        # The row's own hash is re-verified on every read, so a rewritten capture stores the hash of
        # the document it now holds: the record stays self-consistent and only its snapshot moved.
        connection.execute(
            sa.update(RECORDS)
            .where(RECORDS.c.record_id == record_id)
            .values(payload=payload, content_hash=payload_content_hash(payload))
        )


def test_a_deleted_or_stale_pinned_input_is_refused_and_creates_no_work_item(
    harness: _Harness,
) -> None:
    """A stale or deleted pin is a scoped refusal, and nothing is queued for either case."""
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    _stop_operation(harness.engine, prior_run)
    before = _work_counts(harness.engine)

    # The reserved version's content changed under its own version: the retry refuses to re-pin it
    # rather than analysing text the attempt never reserved.
    _rewrite_stored_capture(
        harness.engine, record_id=JOB_SOURCE_ID, text=f"{_scenario_text(JOB_TEXT_KIND)}\n"
    )
    stale = _retry_failure(harness, prior_run, RETRY_KEY)
    assert stale.status_code == 409, stale.text
    assert _failure_code(stale) == "STALE_VERSION"
    assert _object(_object(stale.json())["result"])["details"] == {"field": "source_id"}
    assert _work_counts(harness.engine) == before

    # The saved input was deleted after the attempt reserved it: the scoped not-found, no work item.
    with write_transaction(harness.engine) as connection:
        connection.execute(sa.delete(RECORDS).where(RECORDS.c.record_id == JOB_SOURCE_ID))
    deleted = _retry_failure(harness, prior_run, RETRY_KEY)
    assert deleted.status_code == 404, deleted.text
    assert _failure_code(deleted) == "NOT_FOUND"
    assert _object(_object(deleted.json())["result"])["details"] == {}
    assert _work_counts(harness.engine) == before
    # The prior row keeps the state it had and gains no continuation: a refusal writes nothing.
    prior = _work_item_of(harness, prior_run)
    assert prior["state"] == WorkItemState.FAILED.value
    assert _queue_rows_for(harness.engine, str(prior["work_item_id"])) == []


def test_a_withdrawn_pinned_input_is_refused_and_creates_no_work_item(harness: _Harness) -> None:
    """A pinned snapshot that is no longer available is refused instead of re-analysed."""
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    _stop_operation(harness.engine, prior_run)
    _rewrite_stored_capture(
        harness.engine, record_id=JOB_SOURCE_ID, access_state=SourceAccessState.UNAVAILABLE
    )
    before = _work_counts(harness.engine)

    refused = _retry_failure(harness, prior_run, RETRY_KEY)

    assert refused.status_code == 409, refused.text
    assert _failure_code(refused) == "STALE_VERSION"
    assert _object(_object(refused.json())["result"])["details"] == {"field": "source_id"}
    assert _work_counts(harness.engine) == before


def test_a_review_parent_retry_is_refused_until_its_executor_lands(harness: _Harness) -> None:
    """A review operation is refused with the typed failure, and no child work is invented."""
    started, _location = _started(harness, _review_body(), REVIEW_KEY)
    review_run = str(started["run_id"])
    # A review parent's own state does not matter: its children have no executor, so the refusal is
    # the kind's and happens before any pin or state is considered.
    before = _counts(harness.engine)

    refused = _retry_failure(harness, review_run, RETRY_KEY)

    assert refused.status_code == 422, refused.text
    assert _failure_code(refused) == "INVALID_DOCUMENT"
    assert _object(_object(refused.json())["result"])["details"] == {"field": "kind"}
    assert _counts(harness.engine) == before
    assert harness.gateway.calls == []


def test_a_queued_or_completed_operation_is_not_retryable(harness: _Harness) -> None:
    """Only failed and interrupted rows continue; a queued or finished one is a typed refusal."""
    queued, _location = _started(harness, _job_body(), JOB_KEY)
    queued_run = str(queued["run_id"])

    refused_queued = _retry_failure(harness, queued_run, RETRY_KEY)

    assert refused_queued.status_code == 422, refused_queued.text
    assert _object(_object(refused_queued.json())["result"])["details"] == {"field": "state"}

    _stop_operation(harness.engine, queued_run, WorkItemState.COMPLETE, error_code=None)
    before = _counts(harness.engine)
    refused_complete = _retry_failure(harness, queued_run, SECOND_RETRY_KEY)

    assert refused_complete.status_code == 422, refused_complete.text
    assert _counts(harness.engine) == before


def test_the_retry_route_answers_202_with_location_and_no_store(harness: _Harness) -> None:
    """The retry answers the documented success envelope, uncacheable and addressable."""
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    _stop_operation(harness.engine, prior_run)

    retried, response = _retried(harness, prior_run, RETRY_KEY)

    assert response.status_code == 202
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["Location"] == _operation_path(
        harness.learner.journey, str(retried["run_id"])
    )
    assert set(retried) == DOCUMENT_KEYS
    status = harness.client.get(response.headers["Location"], headers=harness.learner.headers())
    assert status.status_code == 200, status.text
    assert _document_of(status) == retried
    # The unsafe retry requires the session's CSRF token, and the refusal queues nothing.
    before = _counts(harness.engine)
    refused = _retry_failure(harness, prior_run, SECOND_RETRY_KEY, csrf=False)
    assert refused.status_code == 403, refused.text
    assert _failure_code(refused) == "ACCESS_DENIED"
    assert _counts(harness.engine) == before


def test_the_retry_route_is_scoped_to_the_owner_and_journey(harness: _Harness) -> None:
    """A foreign and an unknown operation answer the identical scoped 404 and queue nothing."""
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    _stop_operation(harness.engine, prior_run)
    before = _counts(harness.engine)

    foreign_journey = harness.client.post(
        _retry_path(STRANGER.journey, prior_run),
        headers=_retry_headers(STRANGER, RETRY_KEY),
    )
    own_journey_other_owner = harness.client.post(
        _retry_path(LEARNER.journey, prior_run),
        headers=_retry_headers(STRANGER, RETRY_KEY),
    )
    unknown = harness.client.post(
        _retry_path(LEARNER.journey, UNKNOWN_RUN_ID),
        headers=_retry_headers(LEARNER, RETRY_KEY),
    )

    for response in (foreign_journey, own_journey_other_owner, unknown):
        assert response.status_code == 404, response.text
        assert _failure_code(response) == "NOT_FOUND"
        assert _object(_object(response.json())["result"])["details"] == {}
    assert foreign_journey.json() == own_journey_other_owner.json() == unknown.json()
    assert _counts(harness.engine) == before


# --- UX-13 · the optional scoped finish estimate -----------------------------------------------
#
# The estimate is one optional member of the same durable status document: the run's own admitted
# instant plus the expected duration the deployment's installed timing profile publishes for that
# exactly matching execution fingerprint. Every test below drives the served application and reads
# the stored rows, so none of them rests on a request-time clock or on a provider.


def _published_profile(estimates: Mapping[TimingFingerprint, float]) -> AnalysisTimingProfile:
    """Compose the immutable estimate table a deployment would have loaded at startup.

    Args:
        estimates: Fingerprint to expected duration in seconds, as a calibration published them.

    Returns:
        The frozen profile composition would have published on the application.
    """
    return AnalysisTimingProfile(
        generated_at=START - timedelta(days=1),
        thresholds_status=ThresholdStatus.EXPERIMENTAL,
        _estimates=dict(estimates),
    )


def _publish(harness: _Harness, *estimates: tuple[TimingFingerprint, float]) -> None:
    """Install one timing profile on the served application, as composition does at startup.

    Args:
        harness: Served application and principals.
        estimates: Fingerprint and expected duration pairs the profile publishes.
    """
    harness.app.state.analysis_timing_profile = _published_profile(dict(estimates))


def _estimate_of(document: Mapping[str, object]) -> datetime | None:
    """Return the finish estimate one summary states, or `None` when it omits the member.

    Args:
        document: Parsed operation summary.

    Returns:
        The aware UTC instant, or `None` for an omitted estimate.
    """
    value = document.get(ESTIMATE_KEY)
    return None if value is None else datetime.fromisoformat(str(value))


def _admitted_at(harness: _Harness, run_id: str) -> datetime:
    """Return the admitted instant one queue row itself recorded.

    Args:
        harness: Served application and principals.
        run_id: Operation whose row is read.

    Returns:
        The persisted `created_at` instant, which is what an estimate is anchored on.
    """
    return datetime.fromisoformat(str(_work_item_of(harness, run_id)["created_at"]))


def test_a_deployment_without_a_timing_profile_states_no_estimate(harness: _Harness) -> None:
    """The documented default is no profile, so the member is absent rather than null."""
    document, _location = _started(harness, _job_body(), JOB_KEY)

    # Absent from the start answer and from both reads: an older client sees the reply it always
    # saw, and no `null` invites a client to invent a deadline of its own.
    assert ESTIMATE_KEY not in document
    assert ESTIMATE_KEY not in _status(harness, str(document["run_id"]))
    assert ESTIMATE_KEY not in _document_of(_latest(harness, "job"))
    assert set(document) == DOCUMENT_KEYS


def test_an_active_run_states_the_admitted_instant_plus_the_published_duration(
    harness: _Harness,
) -> None:
    """An eligible queued run states admitted time plus its own group's expected duration."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))

    document, _location = _started(harness, _job_body(), JOB_KEY)
    run_id = str(document["run_id"])

    estimate = _estimate_of(document)
    assert estimate == _admitted_at(harness, run_id) + timedelta(seconds=JOB_DURATION_SECONDS)
    # It describes admitted time through expected availability, so it is anchored on the stored
    # admitted instant and never on the moment the poll arrived.
    assert estimate is not None
    assert estimate > START
    # A move to `running` changes the state and the revision and leaves the deadline where it was:
    # the estimate never gives a stage, a dispatch or a completion a value to compare against.
    _advance(
        harness.engine,
        run_id,
        WorkItemState.RUNNING,
        phase=WorkItemPhase.LOADING_INPUTS,
        revision=2,
    )
    running = _status(harness, run_id)
    assert running["state"] == "running"
    assert running["revision"] == 2
    assert _estimate_of(running) == estimate
    assert set(running) == DOCUMENT_KEYS | {ESTIMATE_KEY}


def test_the_estimate_is_one_instant_across_reads_and_reattachment(harness: _Harness) -> None:
    """An unchanged run and profile answer the same absolute instant every time they are read."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))
    document, _location = _started(harness, _job_body(), JOB_KEY)
    run_id = str(document["run_id"])

    first = _status(harness, run_id)
    # The clock the application reads advances on every call, so a deadline computed from request
    # time would move between these two reads.
    second = _status(harness, run_id)
    reattached = _document_of(_latest(harness, "job"))

    assert first[ESTIMATE_KEY] == second[ESTIMATE_KEY] == reattached[ESTIMATE_KEY]
    assert first == second == reattached


def test_only_the_exact_execution_fingerprint_is_eligible(harness: _Harness) -> None:
    """One changed fingerprint member finds no estimate instead of a duration measured elsewhere."""
    # A group that differs in the prompt version alone, which is what a prompt move produces.
    moved_prompt = replace(
        JOB_FINGERPRINT,
        pins=replace(JOB_FINGERPRINT.pins, prompt_versions=("v2",)),
    )
    # A group measured for a review is not a job's group either.
    _publish(harness, (moved_prompt, JOB_DURATION_SECONDS), (REVIEW_FINGERPRINT, 1140.0))
    document, _location = _started(harness, _job_body(), JOB_KEY)

    assert ESTIMATE_KEY not in _status(harness, str(document["run_id"]))

    # The exact group publishes, and only for the run whose deployment states that model.
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))
    assert ESTIMATE_KEY in _status(harness, str(document["run_id"]))


def test_a_deployment_stating_another_model_states_no_estimate(harness: _Harness) -> None:
    """A profile measured under another model cannot describe this deployment's runs."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))
    # The composition publishes the record its runs are mapped through; another model identifier is
    # a different execution fingerprint, so the exact-match lookup finds nothing.
    setattr(
        harness.app.state,
        ANALYSIS_GATEWAY_ATTRIBUTE,
        _DeclaredGateway(record=replace(SCRIPTED_CAPABILITIES, model="synthetic/another-model")),
    )
    document, _location = _started(harness, _job_body(), JOB_KEY)

    assert ESTIMATE_KEY not in _status(harness, str(document["run_id"]))


def test_a_terminal_operation_states_no_estimate(harness: _Harness) -> None:
    """A finished or failed attempt has nothing left to wait for, so the member is absent."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))
    complete, _location = _started(harness, _job_body(), JOB_KEY)
    # A start over another advert is a different operation: one intent joins the attempt already
    # queued, so two states need two intents.
    failed, _second = _started(harness, _job_body(OTHER_JOB_SOURCE_ID), SECOND_JOB_KEY)

    _advance(
        harness.engine,
        str(complete["run_id"]),
        WorkItemState.COMPLETE,
        phase=WorkItemPhase.READY,
        revision=3,
    )
    _stop_operation(harness.engine, str(failed["run_id"]))

    finished = _status(harness, str(complete["run_id"]))
    stopped = _status(harness, str(failed["run_id"]))
    assert finished["state"] == "complete"
    assert stopped["state"] == "failed"
    assert ESTIMATE_KEY not in finished
    assert ESTIMATE_KEY not in stopped


def test_a_review_states_the_estimate_of_its_serial_children(harness: _Harness) -> None:
    """A review is one duration over three children, so its own group decides the deadline."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS), (REVIEW_FINGERPRINT, 1140.0))

    document, _location = _started(harness, _review_body(), REVIEW_KEY)

    assert document["kind"] == "review"
    assert _estimate_of(document) == _admitted_at(harness, str(document["run_id"])) + timedelta(
        seconds=1140.0
    )


def test_a_retry_states_its_own_admitted_instant(harness: _Harness) -> None:
    """A retry is a new attempt: its deadline comes from its own run and its own admitted time."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))
    started, _location = _started(harness, _job_body(), JOB_KEY)
    prior_run = str(started["run_id"])
    prior_estimate = _estimate_of(started)
    _stop_operation(harness.engine, prior_run)

    retried, _retry_location = _retried(harness, prior_run, RETRY_KEY)
    run_id = str(retried["run_id"])

    assert run_id != prior_run
    retried_estimate = _estimate_of(retried)
    assert retried_estimate == _admitted_at(harness, run_id) + timedelta(
        seconds=JOB_DURATION_SECONDS
    )
    # A new attempt is admitted later than the one it continues, so it never inherits a deadline
    # that has already partly elapsed; the prior row keeps its own and stays terminal.
    assert prior_estimate is not None and retried_estimate is not None
    assert retried_estimate > prior_estimate
    assert ESTIMATE_KEY not in _status(harness, prior_run)


def test_the_estimate_is_scoped_to_the_owner_and_journey(harness: _Harness) -> None:
    """A foreign or unknown read answers the identical 404 and states no estimate at all."""
    _publish(harness, (JOB_FINGERPRINT, JOB_DURATION_SECONDS))
    document, _location = _started(harness, _job_body(), JOB_KEY)
    run_id = str(document["run_id"])

    foreign = harness.client.get(
        _operation_path(STRANGER.journey, run_id), headers=STRANGER.headers()
    )
    other_owner = harness.client.get(
        _operation_path(LEARNER.journey, run_id), headers=STRANGER.headers()
    )
    unknown = harness.client.get(
        _operation_path(LEARNER.journey, UNKNOWN_RUN_ID), headers=LEARNER.headers()
    )

    for response in (foreign, other_owner, unknown):
        assert response.status_code == 404, response.text
        assert _failure_code(response) == "NOT_FOUND"
        assert ESTIMATE_KEY not in _members(_object(response.json()))
    assert foreign.json() == other_owner.json() == unknown.json()
