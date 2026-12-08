"""I1.25 acceptance tests for the composed analysis service and its durable runs.

The card composes seven handlers into one closed registry and gives the three operations that leave
the process a durable, resumable run. Each test proves one part of that contract against a real
migrated SQLite file and the committed fixtures:

* the instance registry is the internal catalogue plus exactly the seven analysis operations, each
  name pinned to the handler module that spells it, and `describe_contracts` still answers;
* a fixture run pins its persisted snapshot, the analysis policy literal the committed prompt
  manifest records, the prompt and output-schema identity and a small budget **before** the model
  call, and a status read reports the run identifier, the input versions, the budget and the policy;
* a replay returns the stored result without a second model call, a changed request under the same
  key is `IDEMPOTENCY_CONFLICT` and writes nothing, and a restart over the same file replays the
  stored result;
* a run stranded after its analysis re-renders its result document without a model call, and a run
  stranded at its pins resumes under the run identifier the pin already stored;
* a refused model output persists a **failed** run with no analysis, on a real temporary SQLite
  file,
  which is the I1.08 finding this card closes; a retry opens a fresh run and keeps the failure;
* the authenticated scope is proved before the store or the gateway is reached, a foreign and an
  unknown snapshot, run or cited record produce the identical `NOT_FOUND`, and a stale requirement
  version is `STALE_VERSION`;
* status reads carry identifiers, versions, counts, closed codes and a `result_available` flag —
  no job or CV text, no prompt, no provider message and no result document;
* the resolver, graph validator, fixture research, extraction and gap policy run through the same
  facade: a reviewed surface is reused, `DI` defers, an invalid edge leaves the graph version
  unchanged, a known research topic reuses canonical knowledge with no acquisition, extraction
  proposes only from the passages the pinned run committed, and classification keeps documented and
  unknown bases visibly apart.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`,
the job and CV text is the frozen `backend-01` scenario, the catalog is the committed reviewed seed
and the passages come from the committed `.test` corpus. Nothing here opens a socket, calls a
provider or touches a real CV: the suite's autouse network guard stays in force.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import pytest
import sqlalchemy as sa
from sqlalchemy import Engine, Table, func, select, update

from roleward.adapters.llm.capabilities import SCRIPTED_CAPABILITIES
from roleward.adapters.llm.scripted import ScriptedGateway
from roleward.adapters.persistence.sqlite.analysis_runs import (
    ANALYSIS_KEY,
    REQUEST_KEY,
    AnalysisRunPhase,
    AnalysisRunPin,
    AnalysisRunStage,
    SqliteAnalysisRuns,
)
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUN_CHECKPOINTS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.adapters.topic_fixtures import FixtureTopicAcquisition
from roleward.api.analysis import (
    CANDIDATE_PROMPT_VERSION,
    ANALYST_PROMPT_VERSION,
    GAP_MAPPING_MESSAGE,
    GAP_PROMPT_VERSION,
    GAP_RECORD_MESSAGE,
    GAP_SOURCE_KIND_MESSAGE,
    NO_RESULT_MESSAGE,
    UNSEEDED_CATALOG_MESSAGE,
    UNSTATED_ASSERTED_LEVEL,
    WRONG_OPERATION_MESSAGE,
    AnalyseGapsPayload,
    AnalyseGapsResult,
    AnalyseJobResult,
    AnalyseSnapshotPayload,
    AnalysisRunStatusDocument,
    AnalysisService,
    CandidateInputsDocument,
    ClaimFindingDocument,
    ClaimFindingInput,
    EntityResolutionDocument,
    ExpectedVersionDocument,
    ExtractKnowledgePayload,
    GapClaimRefDocument,
    GapFindingDocument,
    GapRecommendationDocument,
    PinnedClaimInput,
    RequirementFindingInput,
    ResearchTopicPayload,
    ResolutionCandidateDocument,
    ResolveEntityPayload,
    SpanDocument,
    TaskPinnedGateway,
    TopicRequestDocument,
    TransferHypothesisInput,
    ValidateGraphChangesPayload,
    VisibleEndpointDocument,
    analyst_business_rules,
    build_analysis_service,
    fixture_gateway,
)
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import ErrorCode, OperationStatus, RelationType
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.gap_analysis import (
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.ids import JourneyId, PersistedId, RunId
from roleward.engine.contracts.knowledge import (
    KnowledgeStatus,
    RelationBasis,
    RelationV2,
)
from roleward.engine.contracts.requirements import (
    GapClassification,
    Requirement,
    RequirementBasis,
    RequirementPriority,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.knowledge_catalog import AliasClaimKind, normalise_alias_key
from roleward.engine.ports.model_gateway import (
    Capabilities,
    GenerationLimits,
    ModelGateway,
    ModelGatewayError,
    ModelResult,
    TutorStream,
)
from roleward.engine.ports.store import (
    NOT_FOUND_MESSAGE,
    CapturedSourceRecord,
    InvalidDocumentFailure,
    JourneyRecord,
    RecordStore,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime import (
    candidate_analysis,
    gap_analysis,
    graph_changes,
    job_analysis,
    topic_research,
)
from roleward.engine.runtime.entity_resolver import ResolutionOutcome
from roleward.engine.runtime.errors import (
    ConflictFailure,
    ErrorDetailValue,
    NotFoundFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.extraction import (
    ExtractionCommitRequest,
    ExtractionRun,
    InputPin,
)
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.gap_proposal import GapAnalystProposal
from roleward.engine.runtime.graph_changes import EndpointVisibility, GraphTarget
from roleward.engine.runtime.input_text import NormalisedText
from roleward.engine.runtime.job_analysis import (
    OUTPUT_SCHEMA_NAME,
    OUTPUT_SCHEMA_VERSION,
    POLICY_VERSION,
    JobAnalystProposal,
)
from roleward.engine.runtime.knowledge_seed import load_committed_seed
from roleward.engine.runtime.operation_registry import (
    ANALYSE_CANDIDATE,
    ANALYSE_GAPS,
    ANALYSE_JOB,
    ANALYSIS_OPERATIONS,
    DESCRIBE_CONTRACTS,
    EXTRACT_KNOWLEDGE,
    INTERNAL_OPERATIONS,
    RESEARCH_TOPIC,
    RESOLVE_ENTITY,
    VALIDATE_GRAPH_CHANGES,
)
from roleward.engine.runtime.topic_research import TopicOutcomeKind

#: Two synthetic principals; neither may see the other's rows.
OWNER_A: Final[str] = "owner-analysis-a"
OWNER_B: Final[str] = "owner-analysis-b"

#: Journey-scoped fixtures, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000001"
JOURNEY_B: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000002"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"

#: The snapshot identifier the committed `analyse-job` response quotes; the job text is stored here.
JOB_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"

#: A synthetic CV snapshot identifier; the extractor pins every quote to it.
CV_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000101"

#: Synthetic requirement and claim identifiers used by the gap test.
REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000201"
CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-000000000301"

#: A committed gap-analysis run, one pinned without a result, and the CV quote they cite.
GAP_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000e1"
UNFINISHED_GAP_RUN_ID: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000e2"
GAP_SPAN_EXCERPT: Final[str] = "Owned the netcode for a squad-based shooter"

#: The gap record the seeded result document names, which the review read addresses.
GAP_RECORD_ID: Final[str] = "gap:0190f3a0-0000-7000-8000-0000000000e4"

#: Canonical skill the reviewed seed publishes and both the requirement and the claim map to.
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"

#: Public label the reviewed seed resolves to that skill.
IDEMPOTENCY_SURFACE: Final[str] = "API idempotency"

#: A surface two reviewed entries claim, so the resolver must defer it without context.
AMBIGUOUS_SURFACE: Final[str] = "DI"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
JOB_KEY: Final[str] = "synthetic-analysis-job-1"
CANDIDATE_KEY: Final[str] = "synthetic-analysis-cv-1"
RESEARCH_KEY: Final[str] = "synthetic-research-run-1"
GAP_START_KEY: Final[str] = "synthetic-gap-start-1"

#: Instants the injected clock hands out; one second per read keeps durations exact.
START: Final[datetime] = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)

#: The frozen scenario this module reads its synthetic texts from.
SCENARIO: Final[str] = "backend-01"

#: A private sentence in the job text and in the CV text, used to prove redaction.
JOB_PRIVATE_NEEDLE: Final[str] = "Design reliable HTTP APIs that other teams can depend on."
CV_PRIVATE_NEEDLE: Final[str] = "Owned the netcode for a squad-based shooter"

#: Fixture research topics: one the reviewed catalog answers and one the corpus must research.
KNOWN_TOPIC: Final[str] = "Game loop timing"
RESEARCHED_TOPIC: Final[str] = "Python async tasks"

#: Canonical skill the known research topic reuses.
TIMING_SKILL: Final[str] = "skill:game-loop-timing"

#: Canonical skill two candidate claim findings map to, so one skill stays two records.
SKILL_NETWORK_STATE: Final[str] = "skill:network-state-synchronisation"

#: A second job snapshot and a requirement record already minted against it, so the reuse lookup
#: has to tell two postings apart.
OTHER_JOB_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000102"
OTHER_SNAPSHOT_REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000202"
CSHARP_REQUIREMENT: Final[str] = "C# experience required: our services are written in C# on .NET."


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
def seeded(engine: Engine) -> SqliteKnowledgeCatalog:
    """Seed the committed reviewed catalog and return the adapter over it.

    Args:
        engine: Migrated engine this test owns.

    Returns:
        The catalog adapter, with the committed version stored once.
    """
    catalog = SqliteKnowledgeCatalog(engine, clock=lambda: START)
    catalog.seed_committed_catalog()
    return catalog


class _SequenceIds:
    """Callable identifier source returning a fixed sequence and counting every call.

    Attributes:
        calls: How many identifiers have been handed out.
    """

    def __init__(self, values: Sequence[str]) -> None:
        """Store the sequence the source will hand out.

        Args:
            values: Identifiers to return, in call order.
        """
        self._values = list(values)
        self.calls = 0

    def __call__(self) -> str:
        """Return the next identifier and count the call.

        Returns:
            The next value in the configured sequence.

        Raises:
            IndexError: If more identifiers were asked for than the test supplied.
        """
        value = self._values[self.calls]
        self.calls += 1
        return value


class _RecordIds:
    """Callable identifier source that mints deterministic record identifiers.

    The application mints the identifier of every record an analysis writes, so the service asks
    this source for one per record; returning a sequence makes the minted identifier stable enough
    for a test to name it, which the default UUIDv7 source deliberately is not.

    Attributes:
        calls: How many identifiers have been handed out.
    """

    def __init__(self) -> None:
        """Start the sequence at its first identifier."""
        self.calls = 0

    def __call__(self, prefix: str) -> str:
        """Return the next identifier for one record type and count the call.

        Args:
            prefix: Type prefix the contract grammar requires, for example `requirement`.

        Returns:
            One `<prefix>:<uuid7>` value the contract alias accepts.
        """
        self.calls += 1
        return f"{prefix}:0190f3a0-0000-7000-8000-{self.calls:012d}"


class _RecordingStore:
    """`RecordStore` decorator that logs the scope of every call.

    The service promises that the authenticated scope reaches every read unchanged and that the
    journey guard runs before a gateway or a parser. Recording the call names is what makes both
    observable.

    Attributes:
        calls: Every call, as its method name and the scope argument, in call order.
    """

    def __init__(self, inner: RecordStore, log: list[str]) -> None:
        """Bind the decorator to one store and one shared event log.

        Args:
            inner: Store that performs the work.
            log: Shared log every double appends its method name to.
        """
        self._inner = inner
        self._log = log
        self.calls: list[tuple[str, Scope]] = []

    def read(
        self, scope: Scope, record_id: PersistedId, version: int | None = None
    ) -> StoredRecord[StrictModel]:
        """Record and delegate one scoped read.

        Args:
            scope: Authorisation scope the caller passed.
            record_id: Record to read.
            version: Exact version to read, or `None` for the current one.

        Returns:
            The stored record.
        """
        self._log.append("read")
        self.calls.append(("read", scope))
        return self._inner.read(scope, record_id, version)

    def list(self, scope: Scope, record_type: RecordType) -> tuple[StoredRecord[StrictModel], ...]:
        """Record and delegate one scoped list.

        Args:
            scope: Authorisation scope the caller passed.
            record_type: Type to list.

        Returns:
            The current versions of that type inside the scope.
        """
        self._log.append("list")
        self.calls.append(("list", scope))
        return self._inner.list(scope, record_type)

    def put(
        self,
        scope: Scope,
        record_id: PersistedId,
        payload: StrictModel,
        *,
        created_at: datetime,
        expected_version: int | None,
    ) -> int:
        """Record and delegate one scoped put.

        Args:
            scope: Authorisation scope the caller passed.
            record_id: Record to create or supersede.
            payload: Validated contract model to store.
            created_at: Commit timestamp.
            expected_version: Version the caller last read, or `None` for a create.

        Returns:
            The new record version.
        """
        self._log.append("put")
        self.calls.append(("put", scope))
        return self._inner.put(
            scope,
            record_id,
            payload,
            created_at=created_at,
            expected_version=expected_version,
        )

    def read_journey(self, scope: Scope, journey_id: JourneyId) -> JourneyRecord:
        """Record and delegate one scoped journey read.

        Args:
            scope: Authorisation scope the caller passed.
            journey_id: Journey to read.

        Returns:
            The typed journey projection row.
        """
        self._log.append("read_journey")
        self.calls.append(("read_journey", scope))
        return self._inner.read_journey(scope, journey_id)

    def list_journeys(self, scope: Scope) -> tuple[JourneyRecord, ...]:
        """Record and delegate one scoped journey list.

        Args:
            scope: Authorisation scope the caller passed.

        Returns:
            The journeys visible in that scope.
        """
        self._log.append("list_journeys")
        self.calls.append(("list_journeys", scope))
        return self._inner.list_journeys(scope)


class _RecordingGateway:
    """Model gateway decorator that records every call and what the run store held at the time.

    Attributes:
        calls: Task slug and the run-store counts observed before the delegated call, per call.
        refusals: The refusal to raise instead of generating, or `None`.
        capabilities_override: Capability record to report instead of the inner gateway's.
    """

    def __init__(self, inner: ModelGateway, probe: Callable[[], tuple[int, int]]) -> None:
        """Bind the decorator to one gateway and one run-store probe.

        Args:
            inner: Gateway that performs the work.
            probe: Callable returning the operation-run and checkpoint row counts observed now.
        """
        self._inner = inner
        self._probe = probe
        self.calls: list[tuple[str, tuple[int, int]]] = []
        self.refusals: RolewardError | None = None
        self.capabilities_override: Capabilities | None = None

    def capabilities(self) -> Capabilities:
        """Return the capability record this gateway reports.

        Returns:
            The override when one is set, otherwise the inner gateway's own record.
        """
        if self.capabilities_override is not None:
            return self.capabilities_override
        return self._inner.capabilities()

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Record the call, refuse when told to, or delegate one generation.

        Args:
            task: Task slug selecting the prompt and the response.
            context: Prompt-ready engine context.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget.

        Returns:
            The inner gateway's validated result.

        Raises:
            RolewardError: The configured refusal, before any proposal is produced.
        """
        self.calls.append((task, self._probe()))
        if self.refusals is not None:
            raise self.refusals
        return self._inner.generate(task, context, output_schema, limits)

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse to stream, because no fixture operation streams.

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
    """The composed service plus the doubles that make its ordering observable.

    Attributes:
        service: Service under test.
        runs: Durable run store the test also reads back through.
        store: Recording store the handlers read through.
        gateway: Recording gateway the analyst operations call.
        facade_runs: Identifier source the facade mints run identifiers from.
        record_ids: Identifier source the service mints requirement and claim identifiers from.
        log: Shared event log the doubles append to.
    """

    service: AnalysisService
    runs: SqliteAnalysisRuns
    store: _RecordingStore
    gateway: _RecordingGateway
    facade_runs: _SequenceIds
    record_ids: _RecordIds
    log: list[str]


class _MovingClock:
    """Clock that advances one second per read, so two attempts cannot share one instant.

    Attributes:
        reads: How many instants the clock has handed out.
    """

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


def _fixed_clock() -> datetime:
    """Return one fixed instant, so a run's timings never depend on the wall clock.

    Returns:
        The fixed UTC start instant.
    """
    return START


def _run_counts(engine: Engine) -> tuple[int, int]:
    """Count the durable run rows and checkpoint rows a probe observes.

    Args:
        engine: Engine to read through.

    Returns:
        The operation-run and checkpoint row counts.
    """
    with read_transaction(engine) as connection:
        runs = int(
            connection.execute(select(func.count()).select_from(OPERATION_RUNS)).scalar_one()
        )
        checkpoints = int(
            connection.execute(
                select(func.count()).select_from(OPERATION_RUN_CHECKPOINTS)
            ).scalar_one()
        )
    return runs, checkpoints


def _harness(
    engine: Engine,
    *,
    catalog: SqliteKnowledgeCatalog,
    acquisition: FixtureTopicAcquisition | None = None,
    gateway: ModelGateway | None = None,
    log: list[str] | None = None,
    run_ids: Sequence[str] | None = None,
    clock: Callable[[], datetime] | None = None,
    record_ids: _RecordIds | None = None,
) -> _Harness:
    """Compose the analysis service the way the application and a route caller both will.

    Args:
        engine: This test's engine.
        catalog: Reviewed catalog the resolver and research read.
        acquisition: Passage acquisition port to inject; `None` uses the frozen corpus.
        gateway: Model gateway to inject; `None` uses the committed scripted manifest.
        log: Shared event log the doubles append to; `None` starts an empty one.
        run_ids: Facade run identifiers to mint; `None` uses one increasing sequence.
        clock: Clock the service records instants from; `None` uses one fixed instant.
        record_ids: Identifier source the minted records come from; `None` uses one deterministic
            sequence.

    Returns:
        The service with its recording collaborators.
    """
    log = [] if log is None else log
    store = _RecordingStore(SqliteRecordStore(engine), log)
    runs = SqliteAnalysisRuns(engine)
    facade_runs = _SequenceIds(
        tuple(run_ids) if run_ids is not None else _deterministic_run_ids(60)
    )
    minted_ids = _RecordIds() if record_ids is None else record_ids
    recorder = _RecordingGateway(
        fixture_gateway(catalog) if gateway is None else gateway,
        lambda: _run_counts(engine),
    )
    service = build_analysis_service(
        store=store,
        runs=runs,
        catalog=catalog,
        new_run_id=facade_runs,
        clock=_fixed_clock if clock is None else clock,
        acquisition=FixtureTopicAcquisition() if acquisition is None else acquisition,
        gateway=recorder,
        record_ids=minted_ids,
    )
    return _Harness(
        service=service,
        runs=runs,
        store=store,
        gateway=recorder,
        facade_runs=facade_runs,
        record_ids=minted_ids,
        log=log,
    )


def _deterministic_run_ids(count: int) -> tuple[str, ...]:
    """Build one increasing sequence of D-04 run identifiers.

    Args:
        count: How many identifiers to build.

    Returns:
        `run:<uuid7>` values whose ordering matches the call order.
    """
    return tuple(f"run:0190f3a0-0000-7000-8000-{index:012d}" for index in range(1, count + 1))


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.

    Returns:
        The immutable scope, always stating the journey explicitly.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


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
    text = scenario.job_text if kind == "job_text" else scenario.candidate_text
    assert text is not None, f"{SCENARIO} must carry a {kind} fixture"
    return text


def _snapshot(source_id: str, *, kind: str, title: str, text: str) -> CapturedSourceRecord:
    """Build one stored captured source over a frozen synthetic text.

    Args:
        source_id: Snapshot identifier the record is stored under.
        kind: Snapshot kind, for example `job_text` or `candidate_text`.
        title: Human-readable title.
        text: Exact text of the snapshot.

    Returns:
        The captured source record, with the text's own hash.
    """
    normalised = NormalisedText(text)
    return CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=1,
            kind=kind,
            title=title,
            locator="private://synthetic-analysis-fixture",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=START,
            applicability="synthetic fixture analysis",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=START.isoformat())
        )


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row so a journey-bound scope names a real journey of that owner.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic analysis sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=START.isoformat(),
                version=1,
            )
        )


def _store_source(
    engine: Engine, scope: Scope, *, source_id: str, kind: str, title: str, text: str
) -> CapturedSourceRecord:
    """Store one captured synthetic text in one scope.

    Args:
        engine: This test's engine.
        scope: Owner and journey the snapshot belongs to.
        source_id: Snapshot identifier.
        kind: Snapshot kind.
        title: Human-readable title.
        text: Exact text of the snapshot.

    Returns:
        The stored record.
    """
    record = _snapshot(source_id, kind=kind, title=title, text=text)
    SqliteRecordStore(engine).put(scope, source_id, record, created_at=START, expected_version=None)
    return record


def _job_payload(key: str = JOB_KEY) -> AnalyseSnapshotPayload:
    """Build one job-analysis payload.

    Args:
        key: Replay key.

    Returns:
        The payload.
    """
    return AnalyseSnapshotPayload(idempotency_key=key, source_id=JOB_SOURCE_ID)


def _candidate_payload(key: str = CANDIDATE_KEY) -> AnalyseSnapshotPayload:
    """Build one candidate-analysis payload.

    Args:
        key: Replay key.

    Returns:
        The payload.
    """
    return AnalyseSnapshotPayload(idempotency_key=key, source_id=CV_SOURCE_ID)


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The number of stored rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _counts(engine: Engine) -> tuple[int, int, int, int, int]:
    """Count every table a denied or replay call must leave untouched.

    Args:
        engine: This test's engine.

    Returns:
        Record, idempotency-key, operation-run, checkpoint and journal row counts.
    """
    return (
        _row_count(engine, RECORDS),
        _row_count(engine, IDEMPOTENCY_KEYS),
        _row_count(engine, OPERATION_RUNS),
        _row_count(engine, OPERATION_RUN_CHECKPOINTS),
        _row_count(engine, EVENTS),
    )


def _failure_shape(
    failure: NotFoundFailure,
) -> tuple[str, str, dict[str, ErrorDetailValue], bool]:
    """Reduce one failure to the values an observer could compare.

    Args:
        failure: Failure to reduce.

    Returns:
        Code, message, details and retryability: everything a caller can observe about it.
    """
    return (str(failure.code), str(failure), dict(failure.details), failure.retryable)


#: What a foreign and an unknown identifier must both look like, exactly as D-06 states it.
NOT_FOUND_SHAPE: Final[tuple[str, str, dict[str, ErrorDetailValue], bool]] = (
    str(ErrorCode.NOT_FOUND),
    NOT_FOUND_MESSAGE,
    {},
    False,
)


def _without_replay_marker(document: StrictModel) -> dict[str, object]:
    """Return one result document without the per-call `replayed` marker.

    Args:
        document: Result document to reduce.

    Returns:
        Its JSON fields, with `replayed` removed so a first attempt and a replay compare equal on
        everything the run committed.
    """
    return document.model_dump(mode="json", exclude={"replayed"})


def _stored_run_id(engine: Engine) -> RunId:
    """Return the only operation-run identifier one test's database holds.

    Args:
        engine: This test's engine.

    Returns:
        The run identifier.

    Raises:
        AssertionError: If the database does not hold exactly one run.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(select(OPERATION_RUNS.c.run_id)).scalars().all()
    assert len(rows) == 1, f"expected exactly one run, got {rows}"
    return str(rows[0])


def _run_row(engine: Engine, run_id: RunId) -> tuple[str, str | None]:
    """Return one run row's status and error code.

    Args:
        engine: This test's engine.
        run_id: Run to read.

    Returns:
        The stored status and error code.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            select(OPERATION_RUNS.c.status, OPERATION_RUNS.c.error_code).where(
                OPERATION_RUNS.c.run_id == run_id
            )
        ).one()
        return (str(row[0]), None if row[1] is None else str(row[1]))


def _delete_checkpoint_stage(engine: Engine, run_id: RunId, stage: AnalysisRunStage) -> None:
    """Remove one checkpoint row, simulating a restart between two commit stages.

    Args:
        engine: This test's engine.
        run_id: Run whose checkpoint is removed.
        stage: Stage to remove.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.delete(OPERATION_RUN_CHECKPOINTS).where(
                OPERATION_RUN_CHECKPOINTS.c.run_id == run_id,
                OPERATION_RUN_CHECKPOINTS.c.stage == stage.value,
            )
        )


def _prepare_job(engine: Engine, scope: Scope) -> None:
    """Seed the owner, journey and frozen job snapshot one job-analysis test needs.

    Args:
        engine: This test's engine.
        scope: Owner and journey to seed.
    """
    owner = scope.owner_id
    journey = scope.journey_id
    assert journey is not None
    _seed_owner(engine, owner)
    _seed_journey(engine, owner, journey)
    _store_source(
        engine,
        scope,
        source_id=JOB_SOURCE_ID,
        kind="job_text",
        title="Synthetic backend advert",
        text=_scenario_text("job_text"),
    )


def _prepare_candidate(engine: Engine, scope: Scope) -> None:
    """Seed the owner, journey and frozen CV snapshot one candidate-analysis test needs.

    Args:
        engine: This test's engine.
        scope: Owner and journey to seed.
    """
    owner = scope.owner_id
    journey = scope.journey_id
    assert journey is not None
    _seed_owner(engine, owner)
    _seed_journey(engine, owner, journey)
    _store_source(
        engine,
        scope,
        source_id=CV_SOURCE_ID,
        kind="candidate_text",
        title="Synthetic candidate CV",
        text=_scenario_text("candidate_text"),
    )


def _prepare_pair(engine: Engine, scope: Scope) -> None:
    """Seed one owner and journey with both frozen inputs a gap start reads.

    Args:
        engine: This test's engine.
        scope: Owner and journey to seed.
    """
    owner = scope.owner_id
    journey = scope.journey_id
    assert journey is not None
    _seed_owner(engine, owner)
    _seed_journey(engine, owner, journey)
    _store_source(
        engine,
        scope,
        source_id=JOB_SOURCE_ID,
        kind="job_text",
        title="Synthetic backend advert",
        text=_scenario_text("job_text"),
    )
    _store_source(
        engine,
        scope,
        source_id=CV_SOURCE_ID,
        kind="candidate_text",
        title="Synthetic candidate CV",
        text=_scenario_text("candidate_text"),
    )


def _started_pair(harness: _Harness, scope: Scope) -> tuple[str, str]:
    """Run one job analysis and one candidate analysis through the service.

    Args:
        harness: Composed service under test.
        scope: Owner and journey both analyses belong to.

    Returns:
        The two committed run identifiers, job first.
    """
    job_run = harness.service.analyse_job(scope, _job_payload()).document.analysis_run_id
    candidate_run = harness.service.analyse_candidate(
        scope, _candidate_payload()
    ).document.analysis_run_id
    return job_run, candidate_run


def test_the_registry_is_the_closed_analysis_surface_plus_the_probe(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """One registry holds the probe and exactly the seven analysis operations."""
    harness = _harness(engine, catalog=seeded)

    assert harness.service.operation_names() == (DESCRIBE_CONTRACTS, *ANALYSIS_OPERATIONS)
    assert INTERNAL_OPERATIONS.names() == (DESCRIBE_CONTRACTS,)

    probe = OperationFacade(
        new_run_id=_SequenceIds(_deterministic_run_ids(1)), registry=INTERNAL_OPERATIONS
    ).execute(DESCRIBE_CONTRACTS, _scope(OWNER_A, None), {}, OperationOptions())

    assert probe.result is not None
    assert probe.result["contract_schema_version"] == 1
    assert probe.result["exported_models"]
    assert probe.status is OperationStatus.COMPLETE


def test_every_registered_name_matches_the_handler_module_that_spells_it() -> None:
    """The catalogue's names and the handlers' own names cannot drift apart."""
    assert ANALYSE_JOB == job_analysis.OPERATION
    assert ANALYSE_CANDIDATE == candidate_analysis.ANALYSE_CANDIDATE
    assert VALIDATE_GRAPH_CHANGES == graph_changes.VALIDATE_GRAPH_CHANGES
    assert RESEARCH_TOPIC == topic_research.RESEARCH_TOPIC
    assert EXTRACT_KNOWLEDGE == topic_research.EXTRACT_KNOWLEDGE
    # The resolver and the gap policy name their operations in their documentation only, so the
    # catalogue is the one place those two names are spelled.
    assert RESOLVE_ENTITY == "resolve_entity"
    assert ANALYSE_GAPS == "analyse_gaps"
    assert ANALYSIS_OPERATIONS == (
        ANALYSE_JOB,
        ANALYSE_CANDIDATE,
        RESOLVE_ENTITY,
        VALIDATE_GRAPH_CHANGES,
        RESEARCH_TOPIC,
        EXTRACT_KNOWLEDGE,
        ANALYSE_GAPS,
    )


def test_a_job_analysis_pins_the_snapshot_policy_and_budget_before_the_model_call(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The run row and its pin checkpoint exist before the gateway is called."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    served = harness.service.analyse_job(scope, _job_payload())

    assert len(harness.gateway.calls) == 1
    _, (runs_at_call, checkpoints_at_call) = harness.gateway.calls[0]
    assert (runs_at_call, checkpoints_at_call) == (1, 1)
    status = harness.service.run_status(scope, served.document.analysis_run_id)
    assert status.status is OperationStatus.COMPLETE
    assert status.inputs[0].source_id == JOB_SOURCE_ID
    assert status.inputs[0].version == 1
    assert status.policy_version == "analysis-policy-v1"
    assert status.budget == {
        "max_calls": 3,
        "max_context_tokens": 4_000,
        "max_output_tokens": 1_000,
        "max_repairs": 1,
        "max_transient_retries": 0,
    }
    pinned = harness.runs.stored_run(scope, served.document.analysis_run_id).checkpoints[0]
    assert pinned.stage is AnalysisRunStage.INPUTS_PINNED
    assert set(pinned.payload) == {
        "operation",
        "inputs",
        "policy_version",
        "prompt_version",
        "output_schema",
        "budget",
        "request",
        "request_digest",
    }
    assert JOB_PRIVATE_NEEDLE not in json.dumps(dict(pinned.payload))
    # The pinned request carries the reviewed catalog version the attempt mapped against, so a
    # later version is a different request rather than a replay of an older vocabulary.
    request_document = pinned.payload["request"]
    assert isinstance(request_document, dict)
    pinned_request = cast("Mapping[str, object]", request_document)
    assert pinned_request["catalog_version"] == seeded.current_version() == 1
    assert pinned.payload["prompt_version"] == ANALYST_PROMPT_VERSION


def test_a_later_catalog_version_cannot_replay_an_earlier_mapping(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A catalog version is part of the request, so a newer one is a conflict, never a replay.

    The pinned request is what the run store compares, so recording a second reviewed version makes
    the same idempotency key and the same snapshot a different request: the earlier analysis mapped
    against the earlier vocabulary is not returned as if it had been mapped against the new one.
    """
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    first = harness.service.analyse_job(scope, _job_payload())

    seeded.record_catalog(dataclasses.replace(load_committed_seed(), version=2))

    with pytest.raises(ConflictFailure) as refused:
        harness.service.analyse_job(scope, _job_payload())

    assert str(refused.value.code) == str(ErrorCode.IDEMPOTENCY_CONFLICT)
    assert len(harness.gateway.calls) == 1
    assert first.document.replayed is False
    assert seeded.current_version() == 2


def test_an_analysis_with_no_reviewed_catalog_is_refused_before_any_run_or_call(
    engine: Engine,
) -> None:
    """An unseeded catalog cannot name a vocabulary, so the attempt answers `INVALID_DOCUMENT`."""
    catalog = SqliteKnowledgeCatalog(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    _store_source(
        engine,
        scope,
        source_id=CV_SOURCE_ID,
        kind="candidate_text",
        title="Synthetic CV",
        text=_scenario_text("candidate_text"),
    )
    harness = _harness(engine, catalog=catalog)
    counts = _counts(engine)

    with pytest.raises(InvalidDocumentFailure) as refused:
        harness.service.analyse_job(scope, _job_payload())
    with pytest.raises(InvalidDocumentFailure) as candidate_refused:
        harness.service.analyse_candidate(scope, _candidate_payload())

    assert refused.value.message == UNSEEDED_CATALOG_MESSAGE
    assert candidate_refused.value.message == UNSEEDED_CATALOG_MESSAGE
    assert dict(refused.value.details) == {"field": "catalog_version"}
    # No run row, no checkpoint and no model call: a failed row would claim an attempt that never
    # had a vocabulary to map against.
    assert _counts(engine) == counts
    assert harness.gateway.calls == []


def test_a_completed_job_analysis_reports_run_identity_policy_and_provenance(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A finished run is complete, keeps its stage history and reports committed provenance."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    served = harness.service.analyse_job(scope, _job_payload())

    document = served.document
    assert isinstance(document, AnalyseJobResult)
    assert served.envelope.operation == ANALYSE_JOB
    assert served.envelope.status is OperationStatus.COMPLETE
    assert document.replayed is False
    assert document.source_id == JOB_SOURCE_ID
    assert document.content_hash
    assert document.policy_version == "analysis-policy-v1"
    assert document.prompt_version == ANALYST_PROMPT_VERSION == "v4"
    assert document.output_schema_name == OUTPUT_SCHEMA_NAME
    assert document.output_schema_version == OUTPUT_SCHEMA_VERSION
    assert document.requirements
    assert document.duration_ms >= 0

    status = harness.service.run_status(scope, document.analysis_run_id)
    assert status.status is OperationStatus.COMPLETE
    assert status.stage is AnalysisRunStage.RESULT_READY
    assert status.checkpoints == 3
    assert status.resumable is False
    assert status.result_available is True
    assert "result" not in AnalysisRunStatusDocument.model_fields


def test_a_candidate_analysis_pins_the_cv_and_projects_its_proposal_set(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The candidate handler runs through the same facade, pins the CV and stays pending review."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_candidate(engine, scope)
    harness = _harness(engine, catalog=seeded)

    served = harness.service.analyse_candidate(scope, _candidate_payload())

    assert len(harness.gateway.calls) == 1
    task, (runs_at_call, checkpoints_at_call) = harness.gateway.calls[0]
    assert (task, runs_at_call, checkpoints_at_call) == ("analyse-candidate", 1, 1)
    document = served.document
    assert document.source_id == CV_SOURCE_ID
    assert document.policy_version == candidate_analysis.ANALYSIS_POLICY_VERSION
    assert document.policy_version == "analysis-policy-v1"
    assert document.model
    assert document.duration_ms >= 0
    assert document.review_status is KnowledgeStatus.PENDING_REVIEW
    assert document.experiences
    assert document.claims
    assert document.transfers
    assert document.experiences[0].span.snapshot_id == CV_SOURCE_ID
    # Every candidate span is the pinned CV's own half-open slice, not a re-typed quote.
    cv_text = _scenario_text("candidate_text")
    span = document.experiences[0].span
    assert cv_text[span.start : span.end] == span.excerpt
    status = harness.service.run_status(scope, document.analysis_run_id)
    assert status.status is OperationStatus.COMPLETE
    assert status.stage is AnalysisRunStage.RESULT_READY
    assert status.policy_version == document.policy_version


def test_a_replay_returns_the_stored_result_without_another_model_call(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A repeat of the same key and request is the receipt of the first attempt."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    first = harness.service.analyse_job(scope, _job_payload())
    counts = _counts(engine)
    second = harness.service.analyse_job(scope, _job_payload())

    assert len(harness.gateway.calls) == 1
    assert _without_replay_marker(second.document) == _without_replay_marker(first.document)
    assert second.document.replayed is True
    assert _counts(engine) == counts
    assert harness.facade_runs.calls == 2


def test_a_changed_request_under_the_same_key_is_an_idempotency_conflict(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The same key with a different pinned snapshot is refused and writes nothing."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    _store_source(
        engine,
        scope,
        source_id="source:0190f3a0-0000-7000-8000-000000000102",
        kind="job_text",
        title="Synthetic second advert",
        text=_scenario_text("job_text").replace("Design", "Build", 1),
    )
    harness = _harness(engine, catalog=seeded)

    first = harness.service.analyse_job(scope, _job_payload())
    counts = _counts(engine)
    with pytest.raises(ConflictFailure) as refused:
        harness.service.analyse_job(
            scope,
            AnalyseSnapshotPayload(
                idempotency_key=JOB_KEY,
                source_id="source:0190f3a0-0000-7000-8000-000000000102",
            ),
        )

    assert str(refused.value.code) == str(ErrorCode.IDEMPOTENCY_CONFLICT)
    assert refused.value.retryable is False
    assert dict(refused.value.details) == {"operation": ANALYSE_JOB}
    assert _counts(engine) == counts
    assert len(harness.gateway.calls) == 1
    assert first.document.replayed is False


def test_a_restart_replays_the_stored_result_over_the_same_file(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A second process over the same SQLite file replays instead of calling the model again."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    first = harness.service.analyse_job(scope, _job_payload())
    counts = _counts(engine)

    restarted_engine = create_sqlite_engine(engine.url.database)  # type: ignore[arg-type]
    try:
        restarted = _harness(restarted_engine, catalog=seeded)
        status = restarted.service.run_status(scope, first.document.analysis_run_id)
        replayed = restarted.service.analyse_job(scope, _job_payload())
        typed = restarted.service.job_result(scope, first.document.analysis_run_id)
        assert status.status is OperationStatus.COMPLETE
        assert len(restarted.gateway.calls) == 0
        assert replayed.document.replayed is True
        assert _without_replay_marker(replayed.document) == _without_replay_marker(first.document)
        assert _without_replay_marker(typed) == _without_replay_marker(first.document)
        assert _counts(restarted_engine) == counts
    finally:
        restarted_engine.dispose()


def test_a_run_stranded_after_its_analysis_re_renders_without_a_model_call(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The result document is re-derived from the committed analysis, not by calling a model."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    first = harness.service.analyse_job(scope, _job_payload())
    run_id = first.document.analysis_run_id
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.RESULT_READY)

    stranded = harness.service.run_status(scope, run_id)
    rendered = harness.service.analyse_job(scope, _job_payload())

    assert stranded.stage is AnalysisRunStage.ANALYSIS_COMMITTED
    assert stranded.result_available is False
    assert len(harness.gateway.calls) == 1
    assert rendered.document.replayed is False
    assert _without_replay_marker(rendered.document) == _without_replay_marker(first.document)
    assert harness.service.run_status(scope, run_id).stage is AnalysisRunStage.RESULT_READY


def test_a_re_render_keeps_the_first_attempts_provenance(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Re-deriving the result document never rewrites the committed attempt's row."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded, clock=_MovingClock())
    first = harness.service.analyse_job(scope, _job_payload())
    run_id = first.document.analysis_run_id
    before = harness.runs.stored_run(scope, run_id)
    assert before.duration_ms is not None and before.duration_ms > 0
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.RESULT_READY)

    rendered = harness.service.analyse_job(scope, _job_payload())
    after = harness.runs.stored_run(scope, run_id)

    assert len(harness.gateway.calls) == 1
    assert after.finished_at == before.finished_at
    assert after.duration_ms == before.duration_ms
    assert after.usage == before.usage
    assert after.prompt_version == before.prompt_version
    assert _without_replay_marker(rendered.document) == _without_replay_marker(first.document)


def test_a_run_stranded_at_its_pins_resumes_under_the_stored_run_identifier(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A run that never reached the model keeps its pins and resumes with the same identity."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    first = harness.service.analyse_job(scope, _job_payload())
    run_id = first.document.analysis_run_id
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.RESULT_READY)
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.ANALYSIS_COMMITTED)
    with write_transaction(engine) as connection:
        connection.execute(
            update(OPERATION_RUNS)
            .where(OPERATION_RUNS.c.run_id == run_id)
            .values(status=OperationStatus.NEEDS_INPUT.value, error_code=None, finished_at=None)
        )

    pinned = harness.service.run_status(scope, run_id)
    resumed = harness.service.analyse_job(scope, _job_payload())

    assert pinned.status is OperationStatus.NEEDS_INPUT
    assert pinned.resumable is True
    assert pinned.stage is AnalysisRunStage.INPUTS_PINNED
    assert len(harness.gateway.calls) == 2
    assert _row_count(engine, OPERATION_RUNS) == 1
    assert resumed.document.analysis_run_id == run_id
    assert resumed.document.requirements


def test_a_refused_model_output_persists_a_failed_run_with_no_analysis(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The I1.08 finding is closed: a failed attempt stores a failed run and no analysis."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    harness.gateway.refusals = ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT,
        "the response and its single permitted repair both failed validation.",
        details={"task": "analyse-job"},
    )

    with pytest.raises(ProviderFailure):
        harness.service.analyse_job(scope, _job_payload())

    run_id = _stored_run_id(engine)
    status, error_code = _run_row(engine, run_id)
    assert status == OperationStatus.FAILED.value
    assert error_code == ErrorCode.INVALID_MODEL_OUTPUT.value
    document = harness.service.run_status(scope, run_id)
    assert document.status is OperationStatus.FAILED
    assert document.error_code is ErrorCode.INVALID_MODEL_OUTPUT
    assert document.result_available is False
    assert document.resumable is True
    assert document.finished_at is not None
    checkpoints = harness.runs.stored_run(scope, run_id).checkpoints
    assert [checkpoint.stage for checkpoint in checkpoints] == [AnalysisRunStage.INPUTS_PINNED]
    assert all(ANALYSIS_KEY not in checkpoint.payload for checkpoint in checkpoints)
    # Only the seeded job snapshot is stored: a failed attempt writes no analysis record.
    assert _row_count(engine, RECORDS) == 1


def test_a_retry_after_a_failed_run_opens_a_new_run_and_keeps_the_failure(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A failed run is terminal for its row; a retry records a second, successful attempt."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    harness.gateway.refusals = ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT, "the response failed validation."
    )
    with pytest.raises(ProviderFailure):
        harness.service.analyse_job(scope, _job_payload())
    failed_run = _stored_run_id(engine)

    harness.gateway.refusals = None
    retried = harness.service.analyse_job(scope, _job_payload())

    assert retried.document.analysis_run_id != failed_run
    assert _row_count(engine, OPERATION_RUNS) == 2
    assert _run_row(engine, failed_run) == (
        OperationStatus.FAILED.value,
        ErrorCode.INVALID_MODEL_OUTPUT.value,
    )
    assert harness.service.run_status(scope, retried.document.analysis_run_id).status is (
        OperationStatus.COMPLETE
    )


def test_a_too_small_context_window_fails_the_pinned_run_before_any_call(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A budget the backend cannot serve is a redacted, resumable failure on the pinned run."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    harness.gateway.capabilities_override = Capabilities(
        provider="fixture",
        model="scripted-fixture-v1",
        supports_streaming=False,
        supports_native_json_schema=False,
        supports_json_mode=False,
        supports_tool_calls=False,
        reports_token_usage=False,
        context_window_tokens=16,
        max_output_tokens=None,
        probed=False,
    )

    with pytest.raises(RolewardError) as refused:
        harness.service.analyse_job(scope, _job_payload())

    assert str(refused.value.code) == str(ErrorCode.BUDGET_EXCEEDED)
    assert len(harness.gateway.calls) == 0
    run_id = _stored_run_id(engine)
    document = harness.service.run_status(scope, run_id)
    assert document.status is OperationStatus.FAILED
    assert document.error_code is ErrorCode.BUDGET_EXCEEDED
    assert document.resumable is True
    assert document.finished_at is not None
    assert document.budget is not None


def test_the_status_read_carries_no_result_private_text_prompt_or_provider_message(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A status read reports identifiers, versions, counts and a flag, and no text beside them."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    served = harness.service.analyse_job(scope, _job_payload())

    completed = harness.service.run_status(scope, served.document.analysis_run_id)
    # The result document is the one text-bearing document of the run, and the status does not
    # carry it: the field is absent, so the scan below covers every field a status does report.
    assert "result" not in AnalysisRunStatusDocument.model_fields
    assert completed.result_available is True
    rendered = json.dumps(completed.model_dump(mode="json"))
    for needle in (JOB_PRIVATE_NEEDLE, "untrusted data", "ignore previous instructions"):
        assert needle not in rendered
    assert not {"message", "prompt", "context", "detail"} & set(
        AnalysisRunStatusDocument.model_fields
    )

    harness.gateway.refusals = ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT,
        "the response quoted a passage the provider labelled plan the secret roadmap.",
    )
    with pytest.raises(ProviderFailure):
        harness.service.analyse_job(
            scope,
            AnalyseSnapshotPayload(
                idempotency_key="synthetic-failed-run-2", source_id=JOB_SOURCE_ID
            ),
        )
    failed = harness.service.run_status(scope, "run:0190f3a0-0000-7000-8000-000000000002")
    rendered = json.dumps(failed.model_dump(mode="json"))
    for needle in (
        JOB_PRIVATE_NEEDLE,
        CV_PRIVATE_NEEDLE,
        "plan the secret roadmap",
        "untrusted data",
    ):
        assert needle not in rendered
    assert failed.result_available is False


def test_a_foreign_or_unknown_snapshot_is_the_identical_not_found_before_any_call(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Scope is proved before the store read, and a foreign snapshot is not an oracle."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    _store_source(
        engine,
        _scope(OWNER_B, JOURNEY_B),
        source_id=JOB_SOURCE_ID,
        kind="job_text",
        title="Synthetic backend advert",
        text=_scenario_text("job_text"),
    )
    harness = _harness(engine, catalog=seeded)
    counts = _counts(engine)

    with pytest.raises(NotFoundFailure) as foreign:
        harness.service.analyse_job(_scope(OWNER_A, JOURNEY_A), _job_payload())
    with pytest.raises(NotFoundFailure) as unknown:
        harness.service.analyse_job(
            _scope(OWNER_A, JOURNEY_A),
            AnalyseSnapshotPayload(
                idempotency_key=JOB_KEY,
                source_id="source:0190f3a0-0000-7000-8000-0000000000aa",
            ),
        )
    with pytest.raises(NotFoundFailure) as foreign_journey:
        harness.service.analyse_job(_scope(OWNER_A, UNKNOWN_JOURNEY), _job_payload())

    assert _failure_shape(foreign.value) == NOT_FOUND_SHAPE
    assert _failure_shape(unknown.value) == NOT_FOUND_SHAPE
    assert _failure_shape(foreign_journey.value) == NOT_FOUND_SHAPE
    assert harness.gateway.calls == []
    assert _counts(engine) == counts
    # Each call proves the journey before reading the snapshot, so the refused journey never
    # reaches the record read at all.
    assert [name for name, _ in harness.store.calls] == [
        "read_journey",
        "read",
        "read_journey",
        "read",
        "read_journey",
    ]


def test_a_foreign_or_unknown_run_status_and_result_are_the_identical_not_found(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A run of another owner and a run that does not exist cannot be told apart."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    served = harness.service.analyse_job(scope, _job_payload())

    with pytest.raises(NotFoundFailure) as foreign:
        harness.service.run_status(_scope(OWNER_B, JOURNEY_A), served.document.analysis_run_id)
    with pytest.raises(NotFoundFailure) as unknown:
        harness.service.job_result(scope, "run:0190f3a0-0000-7000-8000-0000000000ff")

    assert _failure_shape(foreign.value) == NOT_FOUND_SHAPE
    assert _failure_shape(unknown.value) == NOT_FOUND_SHAPE


def test_the_resolver_reuses_a_reviewed_surface_and_defers_an_ambiguous_one(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Resolution reads the reviewed catalog and never collapses a shared surface."""
    harness = _harness(engine, catalog=seeded)
    scope = _scope(OWNER_A, None)

    reused = harness.service.resolve_entity(
        scope, ResolveEntityPayload(surface=IDEMPOTENCY_SURFACE)
    )
    deferred = harness.service.resolve_entity(
        scope, ResolveEntityPayload(surface=AMBIGUOUS_SURFACE)
    )

    assert reused.document.outcome is ResolutionOutcome.REUSE
    assert reused.document.canonical_id == IDEMPOTENCY_SKILL
    assert reused.document.catalog_version == 1
    assert deferred.document.outcome in (
        ResolutionOutcome.AMBIGUOUS,
        ResolutionOutcome.SPLIT,
    )
    assert deferred.document.canonical_id is None
    assert len({item.canonical_id for item in deferred.document.shortlist}) >= 2
    assert reused.envelope.usage.unknown is True


def test_a_valid_graph_change_is_accepted_and_an_invalid_one_leaves_the_version_unchanged(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The graph validator runs through the facade and refuses a private shared-catalog edge."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine, catalog=seeded)
    scope = _scope(OWNER_A, JOURNEY_A)
    shared_relation = RelationV2(
        type=RelationType.HAS_PREREQUISITE,
        from_id="skill:game-loop-timing",
        to_id="skill:frame-budget-profiling",
        basis=RelationBasis.EXPLICIT,
        status=KnowledgeStatus.ACCEPTED,
    )
    shared = (
        VisibleEndpointDocument(
            id="skill:game-loop-timing",
            visibility=EndpointVisibility.SHARED,
            version=1,
        ),
        VisibleEndpointDocument(
            id="skill:frame-budget-profiling",
            visibility=EndpointVisibility.SHARED,
            version=1,
        ),
    )
    accepted = harness.service.validate_graph_changes(
        scope,
        ValidateGraphChangesPayload(
            target=GraphTarget.SHARED_CATALOG,
            expected_graph_version=1,
            current_graph_version=1,
            visible=shared,
            expected_versions=(
                ExpectedVersionDocument(id="skill:game-loop-timing", version=1),
                ExpectedVersionDocument(id="skill:frame-budget-profiling", version=1),
            ),
            relations=(shared_relation,),
        ),
    )
    assert accepted.document.graph_version == 1
    assert accepted.document.accepted == (shared_relation,)
    assert accepted.document.review_required == ()

    private_requirement = VisibleEndpointDocument(
        id=REQUIREMENT_ID,
        visibility=EndpointVisibility.PRIVATE,
        version=1,
        scope=scope,
    )
    with pytest.raises(RolewardError) as refused:
        harness.service.validate_graph_changes(
            scope,
            ValidateGraphChangesPayload(
                target=GraphTarget.SHARED_CATALOG,
                expected_graph_version=1,
                current_graph_version=1,
                visible=(*shared, private_requirement),
                expected_versions=(
                    ExpectedVersionDocument(id="skill:game-loop-timing", version=1),
                    ExpectedVersionDocument(id=REQUIREMENT_ID, version=1),
                ),
                relations=(
                    RelationV2(
                        type=RelationType.MAPS_TO_SKILL,
                        from_id=REQUIREMENT_ID,
                        to_id="skill:game-loop-timing",
                        basis=RelationBasis.EXPLICIT,
                        status=KnowledgeStatus.ACCEPTED,
                    ),
                ),
            ),
        )

    assert str(refused.value.code) == str(ErrorCode.POLICY_REJECTED)
    assert accepted.document.graph_version == 1


def test_fixture_research_reuses_a_known_skill_and_proposes_from_pinned_passages(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A reviewed topic costs no acquisition; an unknown one proposes quote-backed knowledge."""
    _seed_owner(engine, OWNER_A)
    harness = _harness(engine, catalog=seeded)
    scope = _scope(OWNER_A, None)

    served = harness.service.research_topic(
        scope,
        ResearchTopicPayload(
            idempotency_key=RESEARCH_KEY,
            topics=(
                TopicRequestDocument(topic=KNOWN_TOPIC),
                TopicRequestDocument(topic=RESEARCHED_TOPIC),
            ),
        ),
    )

    outcomes = {item.topic: item for item in served.document.outcomes}
    assert outcomes[KNOWN_TOPIC].outcome is TopicOutcomeKind.REUSED
    assert outcomes[KNOWN_TOPIC].canonical_id == TIMING_SKILL
    assert outcomes[KNOWN_TOPIC].citations == ()
    proposed = outcomes[RESEARCHED_TOPIC]
    assert proposed.outcome is TopicOutcomeKind.PROPOSED
    assert proposed.citations
    assert proposed.citations[0].excerpt_code_points is not None
    assert served.document.usage is not None
    assert served.document.usage.topics >= 1
    assert served.document.report_digest

    replayed = harness.service.research_topic(
        scope,
        ResearchTopicPayload(
            idempotency_key=RESEARCH_KEY,
            topics=(
                TopicRequestDocument(topic=KNOWN_TOPIC),
                TopicRequestDocument(topic=RESEARCHED_TOPIC),
            ),
        ),
    )
    assert replayed.document.replayed is True
    assert replayed.document.report_digest == served.document.report_digest


def test_extraction_proposes_only_from_the_pinned_report_and_refuses_a_diverged_one(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Extraction reads one research run, and a changed pinned report is refused."""
    _seed_owner(engine, OWNER_A)
    harness = _harness(engine, catalog=seeded)
    scope = _scope(OWNER_A, None)
    research = harness.service.research_topic(
        scope,
        ResearchTopicPayload(
            idempotency_key=RESEARCH_KEY,
            topics=(TopicRequestDocument(topic=RESEARCHED_TOPIC),),
        ),
    )

    extracted = harness.service.extract_knowledge(
        scope, ExtractKnowledgePayload(research_run_id=research.document.analysis_run_id)
    )

    assert extracted.envelope.operation == EXTRACT_KNOWLEDGE
    assert extracted.document.proposal_count >= 1
    topic = extracted.document.topics[0]
    assert topic.outcome is TopicOutcomeKind.PROPOSED
    citation = topic.proposals[0].citation
    assert citation.source_title
    assert citation.excerpt == citation.excerpt.strip()
    assert citation.end > citation.start

    with write_transaction(engine) as connection:
        connection.execute(
            update(OPERATION_RUN_CHECKPOINTS)
            .where(
                OPERATION_RUN_CHECKPOINTS.c.run_id == research.document.analysis_run_id,
                OPERATION_RUN_CHECKPOINTS.c.stage == AnalysisRunStage.RESULT_READY.value,
            )
            .values(payload={"tampered": True})
        )
    with pytest.raises(ValidationFailure) as refused:
        harness.service.extract_knowledge(
            scope, ExtractKnowledgePayload(research_run_id=research.document.analysis_run_id)
        )
    assert str(refused.value.code) == str(ErrorCode.INVALID_DOCUMENT)


def _gap_document(run_id: str) -> AnalyseGapsResult:
    """Build one gap-analysis result document whose span is the frozen CV text's own slice.

    Args:
        run_id: Run identifier the document names, which its run is pinned under.

    Returns:
        A one-finding document with a documented basis, an exact mapping edge and pinned lineage.
    """
    text = _scenario_text("candidate_text")
    start = text.index(GAP_SPAN_EXCERPT)
    return AnalyseGapsResult(
        analysis_run_id=run_id,
        policy_version="gap-policy-v1",
        findings=(
            GapFindingDocument(
                gap_id=GAP_RECORD_ID,
                gap_version=1,
                requirement=RequirementVersionRef(id=REQUIREMENT_ID, version=1),
                skill_id=IDEMPOTENCY_SKILL,
                priority=RequirementPriority.ESSENTIAL,
                classification=GapClassification.SUPPORTED,
                basis=GapBasis.DOCUMENTED,
                rationale=f"The stored claim {CLAIM_ID} quotes the experience.",
                uncertainty="The claim states the work, not how deeply it was owned.",
                mapping=GapMappingRef(
                    relation_type=RelationType.MAPS_TO_SKILL,
                    from_id=REQUIREMENT_ID,
                    to_id=IDEMPOTENCY_SKILL,
                ),
                claim_refs=(
                    GapClaimRefDocument(id=CLAIM_ID, version=1, skill_id=IDEMPOTENCY_SKILL),
                ),
                source_refs=(SourceVersionRef(id=CV_SOURCE_ID, version=1),),
                evidence_refs=(),
                spans=(
                    SpanDocument(
                        snapshot_id=CV_SOURCE_ID,
                        start=start,
                        end=start + len(GAP_SPAN_EXCERPT),
                        excerpt=GAP_SPAN_EXCERPT,
                    ),
                ),
                recommendation=GapRecommendationDocument(
                    kind=gap_analysis.RecommendationKind.DIAGNOSTIC,
                    text="Ask for one design walkthrough of the idempotency work.",
                ),
            ),
        ),
    )


def _pin_gap_run(engine: Engine, scope: Scope, *, run_id: str, key: str) -> None:
    """Pin one gap-analysis run without committing its result.

    Args:
        engine: This test's engine.
        scope: Owner and journey the run belongs to.
        run_id: Run identifier to write.
        key: Replay key the run is pinned under.
    """
    SqliteAnalysisRuns(engine).open_run(
        scope,
        AnalysisRunPin(
            run_id=run_id,
            operation=ANALYSE_GAPS,
            idempotency_key=key,
            request={"requirement_id": REQUIREMENT_ID},
            inputs=(InputPin(source_id=CV_SOURCE_ID, version=1),),
            policy_version="gap-policy-v1",
            prompt_version=None,
            output_schema_name="AnalyseGapsResult",
            output_schema_version=1,
            budget={"max_calls": 0},
            started_at=START,
        ),
    )


def _commit_gap_run(engine: Engine, scope: Scope, *, run_id: str) -> AnalyseGapsResult:
    """Pin one gap-analysis run and commit its result document, as a producer would.

    Args:
        engine: This test's engine.
        scope: Owner and journey the run belongs to.
        run_id: Run identifier to write.

    Returns:
        The document the run stored.
    """
    document = _gap_document(run_id)
    _pin_gap_run(engine, scope, run_id=run_id, key="seeded-gap-run")
    SqliteAnalysisRuns(engine).commit_result(
        scope,
        run_id,
        stage=AnalysisRunStage.RESULT_READY,
        payload=document.model_dump(mode="json"),
        finished_at=START,
    )
    return document


def test_a_gap_analysis_refuses_a_foreign_or_stale_cited_record(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A cited record the caller does not hold is not-found; a moved-on version is stale."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    store = SqliteRecordStore(engine)
    harness = _harness(engine, catalog=seeded)
    job = store.read(scope, JOB_SOURCE_ID).payload
    assert isinstance(job, CapturedSourceRecord)
    requirement = _stored_requirement(engine, scope, store, job.snapshot)
    resolution = harness.service.resolve_entity(
        _scope(OWNER_A, None), ResolveEntityPayload(surface=IDEMPOTENCY_SURFACE)
    ).document
    payload = AnalyseGapsPayload(
        idempotency_key=GAP_KEY,
        findings=(
            RequirementFindingInput(requirement_id=requirement, version=1, resolution=resolution),
        ),
        candidate=CandidateInputsDocument(resolutions=(resolution,)),
    )

    with pytest.raises(ConflictFailure) as stale:
        harness.service.analyse_gaps(
            scope,
            payload.model_copy(
                update={
                    "findings": (
                        RequirementFindingInput(
                            requirement_id=requirement, version=2, resolution=resolution
                        ),
                    )
                }
            ),
        )
    with pytest.raises(NotFoundFailure) as foreign:
        harness.service.analyse_gaps(
            _scope(OWNER_B, JOURNEY_A),
            payload,
        )

    assert stale.value.code is ErrorCode.STALE_VERSION
    assert dict(stale.value.details) == {"expected_version": 2, "actual_version": 1}
    assert _failure_shape(foreign.value) == NOT_FOUND_SHAPE


def test_the_gap_findings_read_returns_the_committed_document_without_running_the_policy(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The read serves the stored findings and reads no record, so the policy cannot re-run."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    committed = _commit_gap_run(engine, scope, run_id=GAP_RUN_ID)

    served = harness.service.gap_result(scope, GAP_RUN_ID)

    assert served == committed
    assert served.analysis_run_id == GAP_RUN_ID
    assert served.policy_version == "gap-policy-v1"
    span = served.findings[0].spans[0]
    assert span.excerpt == GAP_SPAN_EXCERPT
    # The policy reads requirements, claims and sources; a read that touched no record and made no
    # model call is the proof that this route returns the stored document instead of recomputing.
    assert harness.store.calls == []
    assert harness.gateway.calls == []


def test_the_gap_findings_read_refuses_other_operations_and_unfinished_runs(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A job run and a gap run without a result are typed refusals, with no document."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job = harness.service.analyse_job(scope, _job_payload())
    _pin_gap_run(engine, scope, run_id=UNFINISHED_GAP_RUN_ID, key="seeded-gap-unfinished")

    with pytest.raises(ValidationFailure) as wrong_operation:
        harness.service.gap_result(scope, job.document.analysis_run_id)
    with pytest.raises(ValidationFailure) as unfinished:
        harness.service.gap_result(scope, UNFINISHED_GAP_RUN_ID)

    assert wrong_operation.value.code is ErrorCode.INVALID_DOCUMENT
    assert str(wrong_operation.value) == WRONG_OPERATION_MESSAGE
    assert unfinished.value.code is ErrorCode.INVALID_DOCUMENT
    assert str(unfinished.value) == NO_RESULT_MESSAGE


def test_a_foreign_or_unknown_gap_run_is_the_identical_not_found(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A gap run of another owner and a run nobody holds raise the one not-found."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    _commit_gap_run(engine, scope, run_id=GAP_RUN_ID)

    with pytest.raises(NotFoundFailure) as foreign:
        harness.service.gap_result(_scope(OWNER_B, JOURNEY_A), GAP_RUN_ID)
    with pytest.raises(NotFoundFailure) as unknown:
        harness.service.gap_result(scope, "run:0190f3a0-0000-7000-8000-0000000000ff")

    assert _failure_shape(foreign.value) == NOT_FOUND_SHAPE
    assert _failure_shape(unknown.value) == NOT_FOUND_SHAPE


def test_the_run_store_refuses_a_policy_identity_the_pin_did_not_state(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A committed attempt must apply the policy the run pinned before its call."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    served = harness.service.analyse_job(scope, _job_payload())
    run_id = served.document.analysis_run_id
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.RESULT_READY)
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.ANALYSIS_COMMITTED)
    with write_transaction(engine) as connection:
        connection.execute(
            update(OPERATION_RUNS)
            .where(OPERATION_RUNS.c.run_id == run_id)
            .values(status=OperationStatus.NEEDS_INPUT.value, error_code=None)
        )

    with pytest.raises(InvalidDocumentFailure) as refused:
        harness.runs.commit_extraction(scope, _extraction_request(scope, run_id))

    assert str(refused.value.code) == str(ErrorCode.INVALID_DOCUMENT)
    assert dict(refused.value.details) == {"field": "policy_version"}
    assert _run_row(engine, run_id)[0] == OperationStatus.NEEDS_INPUT.value


def test_the_analysis_policy_literal_is_the_one_the_prompt_manifest_records(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Job, candidate and gap runs name the policy versions their modules and the manifest state."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)
    manifest = json.loads(
        (Path(__file__).resolve().parents[2] / "roleward" / "prompts" / "manifest.json").read_text(
            encoding="utf-8"
        )
    )

    served = harness.service.analyse_job(scope, _job_payload())
    status = harness.service.run_status(scope, served.document.analysis_run_id)

    assert POLICY_VERSION == "analysis-policy-v1"
    assert status.policy_version == POLICY_VERSION
    assert POLICY_VERSION in manifest["description"]
    assert served.document.policy_version == POLICY_VERSION


def test_a_job_analysis_mints_one_pending_requirement_per_logical_item(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Every mapped requirement becomes a private record with its stored span and reviewed slug."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    served = harness.service.analyse_job(scope, _job_payload())

    records = _requirement_records(engine, scope)
    assert len(records) == len(served.document.requirements) == 4
    job_text = _scenario_text("job_text")
    by_text = {record.text: record for record in records}
    for document in served.document.requirements:
        stored = by_text[document.text]
        assert stored.id.startswith("requirement:")
        assert _record_versions(engine, stored.id) == (1,)
        assert stored.snapshot_id == JOB_SOURCE_ID
        assert stored.priority is document.priority
        assert stored.basis is document.basis
        assert stored.review_status is KnowledgeStatus.PENDING_REVIEW
        # One catalog-validated slug per record: the analyst's mapping is the record's mapping.
        assert len(stored.mapped_skill_ids) == 1
        if not document.spans:
            # An inferred requirement cites nothing, exactly as the contract demands.
            assert stored.basis is RequirementBasis.INFERRED
            assert stored.span is None
            continue
        span = document.spans[0]
        assert stored.span is not None
        assert stored.span.snapshot_id == JOB_SOURCE_ID
        assert (stored.span.start, stored.span.end) == (span.start, span.end)
        assert stored.span.excerpt == span.excerpt
        assert stored.span.excerpt == job_text[span.start : span.end]

    assert {record.mapped_skill_ids[0] for record in records} == {
        "skill:rest-resource-modelling",
        "skill:csharp",
        "skill:distributed-systems",
        "skill:api-idempotency",
    }


def test_a_candidate_analysis_mints_claims_with_basis_sources_and_levels(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Every claim finding becomes a private record, and an unstated level is named honestly."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_candidate(engine, scope)
    harness = _harness(engine, catalog=seeded)

    served = harness.service.analyse_candidate(scope, _candidate_payload())

    records = _claim_records(engine, scope)
    assert len(records) == len(served.document.claims) == 7
    assert all(record.id.startswith("claim:") for record in records)
    assert all(_record_versions(engine, record.id) == (1,) for record in records)
    assert all(record.skill_id.startswith("skill:") for record in records)
    assert all(record.asserted_at == START for record in records)
    source_backed = [record for record in records if record.basis is ClaimBasis.SOURCE_BACKED]
    self_reported = [record for record in records if record.basis is ClaimBasis.SELF_REPORTED]
    # The basis decides the source links: the saved CV snapshot, or nothing at all.
    assert len(source_backed) == 3
    assert all(claim.source_ids == (CV_SOURCE_ID,) for claim in source_backed)
    assert len(self_reported) == 4
    assert all(claim.source_ids == () for claim in self_reported)
    # Two findings about one skill remain two claims, not one collapsed record.
    assert len([claim for claim in source_backed if claim.skill_id == SKILL_NETWORK_STATE]) == 2
    # The learner's own words where the CV states a level, the fixed sentence where it does not.
    levels = {claim.asserted_level for claim in (*source_backed, *self_reported)}
    assert "comfortable" in levels
    assert "less comfortable" in levels
    assert all(claim.asserted_level == UNSTATED_ASSERTED_LEVEL for claim in source_backed)


def test_an_item_the_analyst_could_not_map_mints_no_record(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """An unresolved item stays on the analysis document and mints no invented skill."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    served = harness.service.analyse_job(scope, _job_payload())

    records = _requirement_records(engine, scope)
    assert served.document.unknowns == (
        "The advert does not state the interview format.",
        "The advert names .NET but not the .NET version.",
    )
    # Nothing unmapped is minted away: no record states an empty or guessed mapping.
    assert all(record.mapped_skill_ids for record in records)
    assert all(len(record.mapped_skill_ids) == 1 for record in records)
    # The unknowns are not requirements, so they wrote no requirement record of their own.
    assert not {record.text for record in records} & set(served.document.unknowns)
    assert len(records) == len(served.document.requirements)


def test_a_requirement_minted_for_another_snapshot_is_not_reused(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """One wording over two postings is two logical items, so the mint does not reuse the other."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    SqliteRecordStore(engine).put(
        scope,
        OTHER_SNAPSHOT_REQUIREMENT_ID,
        Requirement(
            id=OTHER_SNAPSHOT_REQUIREMENT_ID,
            snapshot_id=OTHER_JOB_SOURCE_ID,
            text=CSHARP_REQUIREMENT,
            priority=RequirementPriority.UNCERTAIN,
            basis=RequirementBasis.INFERRED,
            span=None,
            target_depth=None,
            mapped_skill_ids=(IDEMPOTENCY_SKILL,),
            review_status=KnowledgeStatus.ACCEPTED,
        ),
        created_at=START,
        expected_version=None,
    )
    harness = _harness(engine, catalog=seeded)

    harness.service.analyse_job(scope, _job_payload())

    records = _requirement_records(engine, scope)
    assert len(records) == 5
    assert {record.snapshot_id for record in records} == {JOB_SOURCE_ID, OTHER_JOB_SOURCE_ID}
    # The stored record for the other posting kept its identifier and its review state; the
    # analysis minted its own record for the same wording over its own snapshot.
    other = next(record for record in records if record.id == OTHER_SNAPSHOT_REQUIREMENT_ID)
    assert other.review_status is KnowledgeStatus.ACCEPTED
    same_wording = [record for record in records if record.text == CSHARP_REQUIREMENT]
    assert len(same_wording) == 2
    assert {record.snapshot_id for record in same_wording} == {JOB_SOURCE_ID, OTHER_JOB_SOURCE_ID}


def test_a_second_analysis_of_one_snapshot_reuses_the_records_it_minted(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A new key over the same snapshot keeps the identifiers and mints no duplicate."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    first = harness.service.analyse_job(scope, _job_payload("synthetic-analysis-job-1"))
    minted = {record.id for record in _requirement_records(engine, scope)}
    record_rows = _row_count(engine, RECORDS)

    second = harness.service.analyse_job(scope, _job_payload("synthetic-analysis-job-2"))

    assert second.document.replayed is False
    assert second.document.analysis_run_id != first.document.analysis_run_id
    assert {record.id for record in _requirement_records(engine, scope)} == minted
    assert _row_count(engine, RECORDS) == record_rows
    assert all(_record_versions(engine, record_id) == (1,) for record_id in minted)


def test_a_second_candidate_analysis_reuses_the_claims_it_minted(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Re-analysing one CV with a new key keeps every claim identifier stable."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_candidate(engine, scope)
    harness = _harness(engine, catalog=seeded)

    harness.service.analyse_candidate(scope, _candidate_payload("synthetic-analysis-cv-1"))
    minted = {record.id for record in _claim_records(engine, scope)}
    record_rows = _row_count(engine, RECORDS)

    harness.service.analyse_candidate(scope, _candidate_payload("synthetic-analysis-cv-2"))

    assert {record.id for record in _claim_records(engine, scope)} == minted
    assert _row_count(engine, RECORDS) == record_rows


def test_a_replay_and_a_refused_attempt_write_no_record_at_all(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A stored receipt is returned unchanged and a refused attempt mints nothing."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    harness.service.analyse_job(scope, _job_payload())
    minted = {record.id for record in _requirement_records(engine, scope)}
    counts = _counts(engine)

    replay = harness.service.analyse_job(scope, _job_payload())

    assert replay.document.replayed is True
    assert _counts(engine) == counts
    assert {record.id for record in _requirement_records(engine, scope)} == minted

    harness.gateway.refusals = ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT, "the response failed validation."
    )
    with pytest.raises(ProviderFailure):
        harness.service.analyse_job(scope, _job_payload("synthetic-analysis-job-3"))

    # The failed attempt is recorded and derives nothing: the minted records are exactly as they
    # were, with no second version and no record carrying the refused attempt.
    assert {record.id for record in _requirement_records(engine, scope)} == minted
    assert all(_record_versions(engine, record_id) == (1,) for record_id in minted)


def test_a_minted_requirement_is_unreadable_in_another_actors_scope(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """Two synthetic actors: the mint belongs to one owner and journey only."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_job(engine, scope)
    harness = _harness(engine, catalog=seeded)

    harness.service.analyse_job(scope, _job_payload())
    minted = _requirement_records(engine, scope)
    assert minted

    foreign_owner = _scope(OWNER_B, JOURNEY_A)
    foreign_journey = _scope(OWNER_A, JOURNEY_B)
    assert harness.store.list(foreign_owner, RecordType.REQUIREMENT) == ()
    assert harness.store.list(foreign_journey, RecordType.REQUIREMENT) == ()

    with pytest.raises(NotFoundFailure) as foreign:
        harness.store.read(foreign_owner, minted[0].id)
    with pytest.raises(NotFoundFailure) as unknown:
        harness.store.read(scope, "requirement:0190f3a0-0000-7000-8000-0000000000ff")

    assert _failure_shape(foreign.value) == NOT_FOUND_SHAPE
    assert _failure_shape(unknown.value) == NOT_FOUND_SHAPE


def _extraction_request(scope: Scope, run_id: RunId) -> ExtractionCommitRequest:
    """Build one commit request for a run whose pinned policy the caller has changed.

    Args:
        scope: Authorisation scope the run belongs to.
        run_id: Run to commit against.

    Returns:
        A prepared request with a complete attempt and the frozen job proposal.
    """
    del scope
    return ExtractionCommitRequest(
        run=ExtractionRun(
            run_id=run_id,
            operation=ANALYSE_JOB,
            idempotency_key=JOB_KEY,
            status="complete",
            inputs=(InputPin(source_id=JOB_SOURCE_ID, version=1),),
            prompt_version=ANALYST_PROMPT_VERSION,
            model="scripted-fixture-v1",
            policy_version="analysis-policy-v2",
            output_schema_name=OUTPUT_SCHEMA_NAME,
            output_schema_version=OUTPUT_SCHEMA_VERSION,
            usage=Usage(unknown=True),
            repairs=0,
            error_code=None,
            started_at=START,
            finished_at=START + timedelta(seconds=1),
            duration_ms=1_000,
        ),
        analysis=_job_proposal(),
    )


def _record_versions(engine: Engine, record_id: str) -> tuple[int, ...]:
    """Return the stored versions of one record identifier, ascending.

    Args:
        engine: This test's engine.
        record_id: Record whose history is wanted.

    Returns:
        The stored versions; a single `(1,)` is a record written exactly once.
    """
    with read_transaction(engine) as connection:
        rows = (
            connection.execute(
                select(RECORDS.c.version)
                .where(RECORDS.c.record_id == record_id)
                .order_by(RECORDS.c.version)
            )
            .scalars()
            .all()
        )
    return tuple(int(row) for row in rows)


#: Replay key of the composed gap analysis these service tests run.
GAP_KEY: Final[str] = "synthetic-analysis-gap-1"

#: The offsets one minted claim's scope records, so its finding can be paired back to the record.
_QUOTED_AT: Final[re.Pattern[str]] = re.compile(r"quoted at (\d+)-(\d+) of the saved CV$")


#: Prompt version registering the gap analyst's repair tripwire.
#:
#: The false document the single permitted repair reads is registered only at `v1`, while the
#: deployment pins `GAP_PROMPT_VERSION`; a test exercising the repair therefore reads its gateway
#: and its tripwire from the tree that recorded one.
TRIPWIRE_PROMPT_VERSION: Final[str] = "v1"


def _gap_response_path(name: str) -> Path:
    """Return the one committed gap prompt tree that registers a response file.

    The truthful document is registered at both pinned versions, so the pin decides that read; the
    repair tripwire is registered only at `v1`, so the file name — not the pin — decides the
    remaining one and no tree is guessed at.

    Args:
        name: Response file name inside a gap prompt version directory.

    Returns:
        The path of the registered file with that name.

    Raises:
        AssertionError: If no gap prompt version registers the file, which would mean a fixture this
            suite needs has been removed.
    """
    root = Path(__file__).resolve().parents[2] / "roleward" / "prompts" / "tasks" / "analyse-gaps"
    versions = sorted(child.name for child in root.iterdir() if child.is_dir())
    for version in dict.fromkeys((GAP_PROMPT_VERSION, *versions)):
        candidate = root / version / name
        if candidate.is_file():
            return candidate
    raise AssertionError(f"no gap prompt version registers {name}")


def _committed_gap_proposal(name: str) -> GapAnalystProposal:
    """Return one committed `analyse-gaps` response document, re-validated.

    Args:
        name: Response file name inside a gap prompt version directory.

    Returns:
        The proposal the committed fixture records.
    """
    document = json.loads(_gap_response_path(name).read_text(encoding="utf-8"))
    return GapAnalystProposal.model_validate(document)


def _tripwire_gateway(catalog: SqliteKnowledgeCatalog) -> TaskPinnedGateway:
    """Compose the fixture gateway with the gap member on the tripwire's prompt tree.

    The fixture composition pins the gap task at the version the deployment calls, whose recorded
    responses are the truthful document only. A test that proves the bounded repair ends in a failed
    run needs the tree that also registers the false document, so it composes the same three members
    with that one version changed and nothing else.

    Args:
        catalog: Reviewed catalog the analyst and gap membership rules are proved against.

    Returns:
        The task-pinned gateway whose gap member resolves `TRIPWIRE_PROMPT_VERSION`.
    """
    rules = analyst_business_rules(catalog)
    return TaskPinnedGateway(
        {
            job_analysis.TASK: ScriptedGateway(
                prompt_version=ANALYST_PROMPT_VERSION, business_rules=rules
            ),
            candidate_analysis.CANDIDATE_TASK: ScriptedGateway(
                prompt_version=CANDIDATE_PROMPT_VERSION, business_rules=rules
            ),
            gap_analysis.GAP_ANALYST_TASK.name: ScriptedGateway(
                prompt_version=TRIPWIRE_PROMPT_VERSION, business_rules=rules
            ),
        }
    )


class _RepairingGapGateway:
    """Gateway double that answers the gap task falsely once, so its repair is exercised.

    The scripted adapter resolves one response per task key and call index, so it cannot answer a
    truthful first attempt and a truthful repair at the same time. This double therefore wraps it:
    the gap task receives the committed false document on the first consultation and the committed
    truthful one on the repair, while every other task is delegated unchanged. It applies
    `gap_proposal_rule` itself, exactly as the adapter does, so the repair the runner records is the
    gateway's own single permitted one and the budget it was given is the budget it honoured.

    Attributes:
        gap_calls: How many times the gap task was consulted.
        repairs: The repair index the accepted answer carried.
        max_repairs: The repair budget the runner handed the last gap call.
    """

    def __init__(self, inner: ModelGateway, *, responses: tuple[StrictModel, StrictModel]) -> None:
        """Bind the double to the gateway it delegates to and the two documents it answers with.

        Args:
            inner: Gateway that serves every other task.
            responses: The first attempt's document and the repair's document, in call-index order.
        """
        self._inner = inner
        self._responses = responses
        self.gap_calls = 0
        self.repairs = 0
        self.max_repairs = 0

    def capabilities(self) -> Capabilities:
        """Return the capability record the delegated gateway reports.

        Returns:
            The inner gateway's own capability record.
        """
        return self._inner.capabilities()

    def generate[ProposalT: StrictModel](
        self,
        task: str,
        context: str,
        output_schema: type[ProposalT],
        limits: GenerationLimits,
    ) -> ModelResult[ProposalT]:
        """Answer the gap task from the two documents, or delegate one generation.

        Args:
            task: Task slug selecting the prompt and the response.
            context: Prompt-ready engine context, passed through as untrusted data.
            output_schema: Strict model the response must satisfy.
            limits: Generation budget, whose repair allowance bounds the consultations.

        Returns:
            The first response the bound gap rule accepts, with the repair index it used.

        Raises:
            ModelGatewayError: `INVALID_MODEL_OUTPUT` when the first attempt and the permitted
                repair are both refused by the gap rule.
        """
        if task != gap_analysis.GAP_ANALYST_TASK.name:
            return self._inner.generate(task, context, output_schema, limits)
        self.gap_calls += 1
        self.max_repairs = limits.max_repairs
        for index, document in enumerate(self._responses):
            proposal = output_schema.model_validate(document.model_dump(mode="json"))
            try:
                gap_analysis.gap_proposal_rule(proposal)
            except ValueError:
                if index == 0 and limits.max_repairs >= 1:
                    continue
                raise ModelGatewayError(
                    ErrorCode.INVALID_MODEL_OUTPUT,
                    "the gap proposal and its permitted repair were both refused",
                    details={"attempts": index + 1},
                ) from None
            self.repairs = index
            return ModelResult(
                output=proposal,
                prompt_version=GAP_PROMPT_VERSION,
                model_version=SCRIPTED_CAPABILITIES.model,
                usage=Usage(unknown=True),
                repairs=index,
            )
        raise ModelGatewayError(ErrorCode.INVALID_MODEL_OUTPUT, "no gap response answered the call")

    def stream(self, task: str, context: str, limits: GenerationLimits) -> TutorStream:
        """Refuse to stream, because no fixture operation streams.

        Args:
            task: Task slug; unused.
            context: Prompt-ready context; unused.
            limits: Generation budget; unused.

        Raises:
            NotImplementedError: Always.
        """
        del task, context, limits
        raise NotImplementedError("the fixture analysis service does not stream")


def _claim_passage(claim: CompetencyClaim) -> tuple[str, int, int, str]:
    """Return the passage a minted claim's own scope records, as the candidate result indexes it.

    Args:
        claim: Stored competency claim, whose scope ends with the quoted passage's offsets.

    Returns:
        The claim's source snapshot identifier, the half-open offsets of its passage and the level
        the learner stated, which together name one claim finding: two claims may quote one sentence
        (the concurrency assertion and the HTTP API limitation do), and only the stated level tells
        them apart.

    Raises:
        AssertionError: If the claim's scope records no passage, which would mean a claim these
            fixtures minted was rewritten.
    """
    match = _QUOTED_AT.search(claim.scope)
    assert match is not None, f"claim {claim.id} records the passage it quotes"
    # A self-reported claim names no source by contract, because a self-report is not
    # documentation; every claim this scenario mints quotes the saved CV, so the passage's own
    # snapshot is the CV when the record names none.
    snapshot = claim.source_ids[0] if claim.source_ids else CV_SOURCE_ID
    return (snapshot, int(match.group(1)), int(match.group(2)), claim.asserted_level)


def _claim_finding_input(finding: ClaimFindingDocument) -> ClaimFindingInput:
    """Rebuild one claim finding input from the committed candidate result document.

    Args:
        finding: Claim finding the candidate analysis published.

    Returns:
        The input document the gap payload carries.
    """
    return ClaimFindingInput(
        logical_key=finding.logical_key,
        reference="c1",
        skill=finding.skill,
        basis=finding.basis,
        uncertainty=finding.uncertainty,
        asserted_level=finding.asserted_level,
        span=finding.span,
    )


def _reviewed_surface_decision(
    surface: str, skill_id: str, *, catalog_version: int
) -> EntityResolutionDocument:
    """Build the reviewed reuse decision a caller holds for one candidate surface.

    The candidate analyst proposed a canonical skill for every claim and every transfer endpoint and
    the membership rule accepted it against the reviewed catalog, so the decision a reviewer holds
    for that surface is a reuse of that entry. This is the document the review step records, not a
    resolver prediction: the resolver answers catalog surfaces, while a CV phrase is a candidate
    surface an analyst mapped.

    Args:
        surface: Ability label the candidate finding used.
        skill_id: Reviewed canonical entry the analyst mapped it to.
        catalog_version: Reviewed catalog version the decision was made against.

    Returns:
        The reuse decision document the gap payload carries.
    """
    return EntityResolutionDocument(
        surface_key=normalise_alias_key(surface),
        outcome=ResolutionOutcome.REUSE,
        canonical_id=skill_id,
        kind="skill",
        status=KnowledgeStatus.ACCEPTED,
        shortlist=(
            ResolutionCandidateDocument(
                canonical_id=skill_id,
                kind="skill",
                label=surface,
                domain="backend-engineering",
                status=KnowledgeStatus.ACCEPTED,
                claim=AliasClaimKind.LABEL,
                text=surface,
                context_supported=False,
            ),
        ),
        rationale=f"Reviewed reuse of {skill_id} for this candidate surface.",
        catalog_version=catalog_version,
    )


def _gap_payload(
    engine: Engine, harness: _Harness, scope: Scope, *, key: str = GAP_KEY
) -> AnalyseGapsPayload:
    """Build the gap request the frozen `backend-01` analyses' own records support.

    The two extractions mint the four requirements and seven claims this scenario produces, and the
    reviewed catalog supplies one decision per surface the request names: each requirement's mapped
    skill, each candidate claim's skill surface and both endpoints of the transfer hypothesis.
    Nothing here is written by hand except the transfer's call-local reference, which never leaves
    the attempt: the candidate analysis already publishes its transfer endpoints as reviewed labels.

    Args:
        engine: This test's engine.
        harness: Composed service under test.
        scope: Owner and journey to analyse in.
        key: Replay key prefix the two extractions and the gap analysis use.

    Returns:
        The validated payload, with one finding input per stored requirement, in identifier order.
    """
    seed = load_committed_seed()
    _store_source(
        engine,
        scope,
        source_id=JOB_SOURCE_ID,
        kind="job_text",
        title="Synthetic backend advert",
        text=_scenario_text("job_text"),
    )
    _store_source(
        engine,
        scope,
        source_id=CV_SOURCE_ID,
        kind="candidate_text",
        title="Synthetic candidate CV",
        text=_scenario_text("candidate_text"),
    )
    harness.service.analyse_job(
        scope, AnalyseSnapshotPayload(idempotency_key=f"{key}-job", source_id=JOB_SOURCE_ID)
    )
    candidate_run = harness.service.analyse_candidate(
        scope, AnalyseSnapshotPayload(idempotency_key=f"{key}-cv", source_id=CV_SOURCE_ID)
    )
    candidate = harness.service.candidate_result(scope, candidate_run.document.analysis_run_id)
    finding_by_passage = {
        (
            finding.span.snapshot_id,
            finding.span.start,
            finding.span.end,
            finding.asserted_level or UNSTATED_ASSERTED_LEVEL,
        ): finding
        for finding in candidate.claims
    }
    transfers = tuple(
        TransferHypothesisInput(
            logical_key=transfer.logical_key,
            reference=f"h{index}",
            status="hypothesis",
            from_skill=transfer.from_skill,
            to_skill=transfer.to_skill,
            condition=transfer.condition,
            span=transfer.span,
        )
        for index, transfer in enumerate(candidate.transfers, start=1)
    )
    records = SqliteRecordStore(engine)
    requirements = tuple(
        stored.payload
        for stored in records.list(scope, RecordType.REQUIREMENT)
        if isinstance(stored.payload, Requirement)
    )
    claims = tuple(
        stored.payload
        for stored in records.list(scope, RecordType.CLAIM)
        if isinstance(stored.payload, CompetencyClaim)
    )
    findings = tuple(finding_by_passage[_claim_passage(claim)] for claim in claims)
    # A requirement is a reviewed record whose mapping the resolver decided, so its decision is the
    # resolver's own; a claim or transfer surface is the analyst's phrase, so its decision is the
    # reviewed reuse the analyst's accepted mapping records.
    decisions: dict[str, EntityResolutionDocument] = {
        seed.by_id[record.mapped_skill_ids[0]].label: harness.service.resolve_entity(
            scope, ResolveEntityPayload(surface=seed.by_id[record.mapped_skill_ids[0]].label)
        ).document
        for record in requirements
    }
    for claim, finding in zip(claims, findings, strict=True):
        decisions[finding.skill] = _reviewed_surface_decision(
            finding.skill, claim.skill_id, catalog_version=seed.version
        )
    for transfer in transfers:
        decisions[transfer.from_skill] = _reviewed_surface_decision(
            transfer.from_skill, SKILL_NETWORK_STATE, catalog_version=seed.version
        )
        decisions[transfer.to_skill] = _reviewed_surface_decision(
            transfer.to_skill, "skill:distributed-systems", catalog_version=seed.version
        )
    sources: list[SourceSnapshot] = []
    for source_id in (JOB_SOURCE_ID, CV_SOURCE_ID):
        stored = records.read(scope, source_id).payload
        assert isinstance(stored, CapturedSourceRecord), "both fixtures are captured sources"
        sources.append(stored.snapshot)
    return AnalyseGapsPayload(
        idempotency_key=key,
        findings=tuple(
            RequirementFindingInput(
                requirement_id=record.id,
                version=1,
                resolution=decisions[seed.by_id[record.mapped_skill_ids[0]].label],
            )
            for record in requirements
        ),
        candidate=CandidateInputsDocument(
            sources=tuple(sources),
            claims=tuple(
                PinnedClaimInput(
                    claim=claim,
                    version=1,
                    finding=_claim_finding_input(finding_by_passage[_claim_passage(claim)]),
                )
                for claim in claims
            ),
            transfers=transfers,
            resolutions=tuple(decisions.values()),
        ),
    )


def test_gap_analysis_composes_the_frozen_classifications_and_replays_them(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The frozen scenario composes all four bases, pins their lineage and replays the receipt."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine, catalog=seeded)
    payload = _gap_payload(engine, harness, scope)

    served = harness.service.analyse_gaps(scope, payload)

    assert served.envelope.operation == ANALYSE_GAPS
    assert served.document.policy_version == gap_analysis.POLICY_VERSION
    findings = {finding.skill_id: finding for finding in served.document.findings}
    assert set(findings) == {
        "skill:rest-resource-modelling",
        "skill:csharp",
        "skill:distributed-systems",
        "skill:api-idempotency",
    }
    documented = findings["skill:csharp"]
    assert documented.basis is GapBasis.DOCUMENTED
    assert documented.classification is GapClassification.SUPPORTED
    rest = findings["skill:rest-resource-modelling"]
    assert rest.basis is GapBasis.SELF_REPORTED
    assert rest.classification is GapClassification.CONFIRMED_LEARNING_GAP
    transfer = findings["skill:distributed-systems"]
    assert transfer.basis is GapBasis.INFERRED_TRANSFER
    assert transfer.classification is GapClassification.TRANSFERABLE_NEEDS_VALIDATION
    assert transfer.mapping.relation_type is RelationType.TRANSFERABLE_TO
    assert transfer.mapping.from_id == SKILL_NETWORK_STATE
    assert transfer.transfer_scope is not None
    unknown = findings["skill:api-idempotency"]
    assert unknown.basis is GapBasis.UNKNOWN
    assert unknown.classification is GapClassification.UNKNOWN
    assert unknown.claim_refs == () and unknown.spans == ()

    # Every stored value is the record's: one pinned version per claim, its source, and the exact
    # stored slice of the frozen CV text.
    cv_text = _scenario_text("candidate_text")
    assert documented.claim_refs[0].version == 1
    assert documented.source_refs == (SourceVersionRef(id=CV_SOURCE_ID, version=1),)
    for span in (*documented.spans, *transfer.spans):
        assert span.snapshot_id == CV_SOURCE_ID
        assert cv_text[span.start : span.end] == span.excerpt

    run = harness.runs.stored_run(scope, served.document.analysis_run_id)
    assert run.operation == ANALYSE_GAPS
    assert run.prompt_version == GAP_PROMPT_VERSION
    assert run.output_schema_name == gap_analysis.GAP_ANALYST_TASK.output_schema_name
    status = harness.service.run_status(scope, served.document.analysis_run_id)
    assert status.result_available is True
    assert status.inputs == ()

    replayed = harness.service.analyse_gaps(scope, payload)

    assert replayed.document == served.document
    gap_task = gap_analysis.GAP_ANALYST_TASK.name
    assert [task for task, _ in harness.gateway.calls].count(gap_task) == 1
    assert harness.service.gap_result(scope, served.document.analysis_run_id) == served.document


def test_a_changed_gap_request_under_one_key_conflicts(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A repeat under the same key with a different pinned set is a conflict, not a receipt."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine, catalog=seeded)
    payload = _gap_payload(engine, harness, scope)
    harness.service.analyse_gaps(scope, payload)

    narrowed = payload.model_copy(update={"findings": payload.findings[:-1]})
    with pytest.raises(ConflictFailure) as conflicted:
        harness.service.analyse_gaps(scope, narrowed)

    assert conflicted.value.code is ErrorCode.IDEMPOTENCY_CONFLICT


def test_a_refused_gap_proposal_is_repaired_once_then_fails_with_a_failed_run(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A proposal the pinned records contradict is re-asked once, then fails with no analysis."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine, catalog=seeded, gateway=_tripwire_gateway(seeded))
    payload = _gap_payload(engine, harness, scope)
    # The fourth pinned requirement is left out, so the committed response's `r4` finding names a
    # requirement this attempt never pinned: the first attempt is refused for coverage, and so is
    # the tripwire the single permitted repair reads.
    narrowed = payload.model_copy(update={"findings": payload.findings[:-1]})

    with pytest.raises(ProviderFailure) as refused:
        harness.service.analyse_gaps(scope, narrowed)

    # The facade maps the gateway's refusal to the transport family, keeping the closed code: the
    # first attempt and its tripwire repair were both refused, so the attempt ended unanalysed.
    assert refused.value.code is ErrorCode.INVALID_MODEL_OUTPUT
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(OPERATION_RUNS.c.run_id, OPERATION_RUNS.c.status, OPERATION_RUNS.c.error_code)
            .where(OPERATION_RUNS.c.operation == ANALYSE_GAPS)
            .order_by(OPERATION_RUNS.c.started_at)
        ).all()
    assert len(rows) == 1, "one attempt is one run"
    run_id, status, error_code = rows[0]
    assert status == OperationStatus.FAILED.value
    assert error_code == ErrorCode.INVALID_MODEL_OUTPUT.value
    with pytest.raises(ValidationFailure):
        harness.service.gap_result(scope, run_id)


def test_a_refused_gap_proposal_costs_one_repair_and_then_composes(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A false first proposal is repaired once, and the repaired response is what is stored."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    double = _RepairingGapGateway(
        ScriptedGateway(
            prompt_version=ANALYST_PROMPT_VERSION,
            business_rules=analyst_business_rules(seeded),
        ),
        responses=(
            _committed_gap_proposal("response-backend-01-false.json"),
            _committed_gap_proposal("response-backend-01.json"),
        ),
    )
    harness = _harness(engine, catalog=seeded, gateway=double)
    payload = _gap_payload(engine, harness, scope)

    served = harness.service.analyse_gaps(scope, payload)

    assert double.gap_calls == 1, "one gap generation, whose own repair is the second response"
    assert double.repairs == 1, "the accepted answer is the repaired one"
    assert double.max_repairs == 1, "the attempt was given exactly the one documented repair"
    findings = {finding.skill_id: finding.basis for finding in served.document.findings}
    assert findings["skill:csharp"] is GapBasis.DOCUMENTED
    assert findings["skill:api-idempotency"] is GapBasis.UNKNOWN


def test_a_gap_start_pins_the_records_two_completed_runs_minted(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """The payload names each stored record and version, and the runs it was read from."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_pair(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job_run, candidate_run = _started_pair(harness, scope)
    calls_before = list(harness.gateway.calls)

    payload = harness.service.gap_inputs(
        scope,
        idempotency_key=GAP_START_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )

    # Composition reads the records and the catalog only: neither analyst is asked again.
    assert harness.gateway.calls == calls_before
    store = SqliteRecordStore(engine)
    requirements = store.list(scope, RecordType.REQUIREMENT)
    claims = store.list(scope, RecordType.CLAIM)
    assert {(item.requirement_id, item.version) for item in payload.findings} == {
        (record.record_id, record.version) for record in requirements
    }
    # Every mapping decision is the resolver's own reuse of the entry the record validated, at the
    # one catalog version the run pins.
    catalog_version = seeded.current_version()
    assert catalog_version is not None
    for item in payload.findings:
        record = next(record for record in requirements if record.record_id == item.requirement_id)
        assert isinstance(record.payload, Requirement)
        assert item.resolution.outcome is ResolutionOutcome.REUSE
        assert item.resolution.canonical_id in record.payload.mapped_skill_ids
        assert item.resolution.catalog_version == catalog_version

    assert {(item.claim.id, item.version) for item in payload.candidate.claims} == {
        (record.record_id, record.version) for record in claims
    }
    assert all(item.finding.skill for item in payload.candidate.claims)
    assert {item.finding.basis for item in payload.candidate.claims} == {
        ClaimBasis.SOURCE_BACKED,
        ClaimBasis.SELF_REPORTED,
    }
    # The CV snapshot is pinned as the candidate source, and the transfers travel as findings.
    stored_cv = store.read(scope, CV_SOURCE_ID).payload
    assert isinstance(stored_cv, CapturedSourceRecord)
    assert payload.candidate.sources == (stored_cv.snapshot,)
    assert [item.logical_key for item in payload.candidate.transfers] == [
        document.logical_key
        for document in harness.service.candidate_result(scope, candidate_run).transfers
    ]
    # One decision per surface, covering every requirement, claim and transfer endpoint.
    surfaces = {decision.surface_key for decision in payload.candidate.resolutions}
    assert len(surfaces) == len(payload.candidate.resolutions)
    assert all(item.resolution.surface_key in surfaces for item in payload.findings)
    assert all(
        normalise_alias_key(item.finding.skill) in surfaces for item in payload.candidate.claims
    )
    for transfer in payload.candidate.transfers:
        assert normalise_alias_key(transfer.from_skill) in surfaces
        assert normalise_alias_key(transfer.to_skill) in surfaces
    assert payload.evidence_ids == ()
    assert (payload.job_run_id, payload.candidate_run_id) == (job_run, candidate_run)

    served = harness.service.start_gaps(
        scope,
        idempotency_key=GAP_START_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )

    # The run row records both input runs, the catalog version and every pinned record version, so
    # a replay after a restart compares the same request and cannot answer for another pair.
    run = harness.runs.stored_run(scope, served.document.analysis_run_id)
    assert run.operation == ANALYSE_GAPS
    assert run.policy_version == gap_analysis.POLICY_VERSION
    pinned = run.checkpoint_at(AnalysisRunStage.INPUTS_PINNED)
    assert pinned is not None
    pinned_request = cast("Mapping[str, object]", pinned.payload[REQUEST_KEY])
    assert pinned_request["catalog_version"] == catalog_version
    request = cast("Mapping[str, object]", pinned_request["request"])
    assert (request["job_run_id"], request["candidate_run_id"]) == (job_run, candidate_run)
    assert {
        (item["requirement_id"], item["version"])
        for item in cast("list[Mapping[str, object]]", request["findings"])
    } == {(record.record_id, record.version) for record in requirements}


def test_a_gap_start_refuses_a_mapping_the_reviewed_catalog_does_not_answer(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A requirement the catalog never mapped is refused rather than given an invented decision."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_pair(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job_run, candidate_run = _started_pair(harness, scope)
    invented_id = "requirement:0190f3a0-0000-7000-8000-0000000000ab"
    SqliteRecordStore(engine).put(
        scope,
        invented_id,
        Requirement(
            id=invented_id,
            snapshot_id=JOB_SOURCE_ID,
            text="Operate a quarterly capacity review across two teams.",
            priority=RequirementPriority.UNCERTAIN,
            basis=RequirementBasis.INFERRED,
            span=None,
            target_depth=None,
            mapped_skill_ids=("skill:invented-mapping",),
            review_status=KnowledgeStatus.PENDING_REVIEW,
        ),
        created_at=START,
        expected_version=None,
    )

    with pytest.raises(ValidationFailure) as refused:
        harness.service.gap_inputs(
            scope,
            idempotency_key=GAP_START_KEY,
            job_run_id=job_run,
            candidate_run_id=candidate_run,
        )

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert str(refused.value) == GAP_MAPPING_MESSAGE
    assert _gap_run_ids(engine) == [], "a refused pair starts nothing"


def test_a_gap_start_refuses_a_claim_identity_two_records_answer(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """One logical claim held twice has no single record to pin, so the start refuses it."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_pair(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job_run, candidate_run = _started_pair(harness, scope)
    store = SqliteRecordStore(engine)
    minted = store.list(scope, RecordType.CLAIM)[0].payload
    assert isinstance(minted, CompetencyClaim)
    second_id = "claim:0190f3a0-0000-7000-8000-0000000000ac"
    store.put(
        scope,
        second_id,
        minted.model_copy(update={"id": second_id}),
        created_at=START,
        expected_version=None,
    )

    with pytest.raises(ValidationFailure) as refused:
        harness.service.start_gaps(
            scope,
            idempotency_key=GAP_START_KEY,
            job_run_id=job_run,
            candidate_run_id=candidate_run,
        )

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert str(refused.value) == GAP_RECORD_MESSAGE
    assert _gap_run_ids(engine) == [], "a refused pair starts nothing"


def test_a_gap_start_refuses_a_run_pinned_to_another_input_kind(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A job run over a candidate snapshot is a mismatched pair, and the kinds are proved."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_pair(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job_run, candidate_run = _started_pair(harness, scope)
    job_document = harness.service.job_result(scope, job_run)
    mismatched_id = "run:0190f3a0-0000-7000-8000-0000000000d1"
    runs = SqliteAnalysisRuns(engine)
    opened = runs.open_run(
        scope,
        AnalysisRunPin(
            run_id=mismatched_id,
            operation=ANALYSE_JOB,
            idempotency_key="seeded-mismatched-job-run",
            request={"source_id": CV_SOURCE_ID},
            inputs=(InputPin(source_id=CV_SOURCE_ID, version=1),),
            policy_version=job_analysis.POLICY_VERSION,
            prompt_version=ANALYST_PROMPT_VERSION,
            output_schema_name=job_analysis.OUTPUT_SCHEMA_NAME,
            output_schema_version=job_analysis.OUTPUT_SCHEMA_VERSION,
            budget={"max_calls": 0},
            started_at=START,
        ),
    )
    assert opened.phase is AnalysisRunPhase.START
    runs.commit_result(
        scope,
        mismatched_id,
        stage=AnalysisRunStage.RESULT_READY,
        payload=job_document.model_copy(
            update={
                "analysis_run_id": mismatched_id,
                "source_id": CV_SOURCE_ID,
                "source_version": 1,
                "replayed": False,
            }
        ).model_dump(mode="json"),
        finished_at=START,
    )

    with pytest.raises(ValidationFailure) as refused:
        harness.service.start_gaps(
            scope,
            idempotency_key=GAP_START_KEY,
            job_run_id=mismatched_id,
            candidate_run_id=candidate_run,
        )

    assert refused.value.code is ErrorCode.INVALID_DOCUMENT
    assert str(refused.value) == GAP_SOURCE_KIND_MESSAGE
    assert _gap_run_ids(engine) == [], "a mismatched pair starts nothing"


def test_a_gap_start_persists_its_run_and_result_across_a_restart(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A second service over the same file serves the status and the gaps read, then replays."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_pair(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job_run, candidate_run = _started_pair(harness, scope)
    served = harness.service.start_gaps(
        scope,
        idempotency_key=GAP_START_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )

    restarted = _harness(engine, catalog=seeded)
    status = restarted.service.run_status(scope, served.document.analysis_run_id)

    assert status.status is OperationStatus.COMPLETE
    assert status.operation == ANALYSE_GAPS
    assert status.result_available is True
    assert status.policy_version == gap_analysis.POLICY_VERSION
    assert status.error_code is None
    assert restarted.service.gap_result(scope, served.document.analysis_run_id) == served.document

    replayed = restarted.service.start_gaps(
        scope,
        idempotency_key=GAP_START_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )

    assert replayed.document == served.document
    # A replay mints a fresh call identifier and returns the first attempt's stored document; that
    # difference is what the start route's receipt reports as `replayed`.
    assert replayed.envelope.run_id != served.envelope.run_id
    assert restarted.gateway.calls == [], "a replay re-asks the model nothing"


def test_a_stranded_gap_run_re_renders_a_result_whose_identifiers_all_resolve(
    engine: Engine, seeded: SqliteKnowledgeCatalog
) -> None:
    """A gap run stranded after its analysis re-renders without a model call, ids included."""
    scope = _scope(OWNER_A, JOURNEY_A)
    _prepare_pair(engine, scope)
    harness = _harness(engine, catalog=seeded)
    job_run, candidate_run = _started_pair(harness, scope)
    first = harness.service.start_gaps(
        scope,
        idempotency_key=GAP_START_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )
    run_id = first.document.analysis_run_id
    _delete_checkpoint_stage(engine, run_id, AnalysisRunStage.RESULT_READY)

    rendered = harness.service.start_gaps(
        scope,
        idempotency_key=GAP_START_KEY,
        job_run_id=job_run,
        candidate_run_id=candidate_run,
    )

    # The re-render replays the committed proposal, so the gap analyst is not asked a second time.
    gap_task = gap_analysis.GAP_ANALYST_TASK.name
    assert [task for task, _ in harness.gateway.calls].count(gap_task) == 1
    assert rendered.document.analysis_run_id == run_id
    stored = {record.id for record in _gap_records(engine, scope)}
    # Every identifier the recovered document publishes addresses a stored analysis. Recovery mints
    # a fresh set because a gap record carries no link back to the run that minted it, so publishing
    # an identifier nothing answers would leave the learner unable to review what the run composed.
    assert {finding.gap_id for finding in rendered.document.findings} <= stored
    assert all(finding.gap_version == 1 for finding in rendered.document.findings)
    assert harness.service.run_status(scope, run_id).stage is AnalysisRunStage.RESULT_READY


def _gap_run_ids(engine: Engine) -> list[str]:
    """Return every run identifier one gap analysis recorded.

    Args:
        engine: This test's engine.

    Returns:
        The gap runs' identifiers in start order, empty when nothing was composed.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(OPERATION_RUNS.c.run_id)
            .where(OPERATION_RUNS.c.operation == ANALYSE_GAPS)
            .order_by(OPERATION_RUNS.c.started_at)
        ).all()
    return [str(row[0]) for row in rows]


def _gap_records(engine: Engine, scope: Scope) -> tuple[GapAnalysis, ...]:
    """List the gap-analysis payloads one scope holds, through the scoped store.

    Args:
        engine: This test's engine.
        scope: Authorisation scope to list in.

    Returns:
        The current version-2 gap analyses, ordered by identifier.
    """
    return tuple(
        record.payload
        for record in SqliteRecordStore(engine).list(scope, RecordType.GAP)
        if isinstance(record.payload, GapAnalysis)
    )


def _requirement_records(engine: Engine, scope: Scope) -> tuple[Requirement, ...]:
    """List the requirement record payloads one scope holds, through the scoped store.

    Args:
        engine: This test's engine.
        scope: Authorisation scope to list in.

    Returns:
        The current requirement records, ordered by identifier. Listing is the scoped statement the
        application's own reuse lookup reads, so a foreign scope comes back empty here too.
    """
    return tuple(
        record.payload
        for record in SqliteRecordStore(engine).list(scope, RecordType.REQUIREMENT)
        if isinstance(record.payload, Requirement)
    )


def _claim_records(engine: Engine, scope: Scope) -> tuple[CompetencyClaim, ...]:
    """List the competency claim payloads one scope holds, through the scoped store.

    Args:
        engine: This test's engine.
        scope: Authorisation scope to list in.

    Returns:
        The current claim records, ordered by identifier.
    """
    return tuple(
        record.payload
        for record in SqliteRecordStore(engine).list(scope, RecordType.CLAIM)
        if isinstance(record.payload, CompetencyClaim)
    )


def _job_proposal() -> JobAnalystProposal:
    """Return the frozen `backend-01` job proposal document, re-validated.

    Returns:
        The committed proposal the response fixture records.
    """
    document = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "roleward"
            / "prompts"
            / "tasks"
            / "analyse-job"
            / ANALYST_PROMPT_VERSION
            / "response-backend-01.json"
        ).read_text(encoding="utf-8")
    )
    return JobAnalystProposal.model_validate(document)


def _stored_requirement(
    engine: Engine, scope: Scope, store: SqliteRecordStore, snapshot: SourceSnapshot
) -> str:
    """Store one inferred requirement over a job snapshot.

    Args:
        engine: This test's engine.
        scope: Authorisation scope.
        store: Record store to write through.
        snapshot: Job snapshot the requirement belongs to.

    Returns:
        The stored requirement identifier.
    """
    del engine
    requirement = Requirement(
        id=REQUIREMENT_ID,
        snapshot_id=snapshot.id,
        text="Design and operate idempotent request handling for a public API.",
        priority=RequirementPriority.UNCERTAIN,
        basis=RequirementBasis.INFERRED,
        span=None,
        target_depth=None,
        mapped_skill_ids=(IDEMPOTENCY_SKILL,),
        review_status=KnowledgeStatus.ACCEPTED,
    )
    store.put(scope, REQUIREMENT_ID, requirement, created_at=START, expected_version=None)
    return REQUIREMENT_ID
