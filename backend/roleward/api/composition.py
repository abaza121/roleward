"""The application's one engine composition: limits, gateway, registry, facade and sink.

`roleward.api.app.create_app` builds the transport; this module builds what the transport and the
durable runner call. It exists so a lane adds a handler in one place instead of editing the
application factory, the registry module and a route, and so the facts a later card needs — the
operation-run lease, the attempt cap, the retrieval ceiling, the per-owner ceilings, the live-model
budget and the search budget — have exactly one derivation from validated `Settings`.

Three rules keep it a composition rather than a second configuration layer:

* **Settings stay server-side and unrewritten.** `RuntimeLimits` is a frozen, secret-free view of
  the numeric settings; it is the object an engine service may hold. The only secret that leaves
  `Settings` is the live provider key inside `LiveModelConfig`, which holds it as `SecretStr` and is
  never serialised, logged or rendered unmasked. No route receives either value.
* **The catalogue is closed.** `bind_i2_i4_operations` accepts a handler only for a name plan §7.3
  declares and refuses an unknown one, so this module cannot widen the operation surface. A
  catalogue entry with no handler stays unregistered and is a `POLICY_REJECTED`, which
  `unbound_operations` names for the card that closes the gap.
* **Nothing is opened while composing.** Building the object reads the already-validated settings,
  binds callables, selects the telemetry sink and — when a factory is supplied — asks it for a
  gateway. It opens no database, creates no directory, reads no prompt tree and contacts no
  provider. The sink is inert until the first event, and the gateway is whatever factory the caller
  passed: the committed scripted adapter in fixture mode, the live adapter in live mode.

The model gateway seam is one injected factory, called with the derived facts and never with
`Settings` itself. LIVE.01 implements that factory behind the existing `ModelGateway` port and reads
`LiveModelConfig` for the Deploy endpoint, model, `SecretStr` key, timeout, retries and the integer
micro-USD budget; the scripted fixture deployment supplies its own factory with the prompt tree it
pins. Selecting between them by `ROLEWARD_LLM_MODE` is this module's decision, and live mode without
a factory is refused at composition time rather than at the first learner request.

The durable runner seam is `build_operation_runner`: it derives `OperationPolicy` from the same
validated limits and binds it to a caller-supplied `RunRepository` and clock. It opens no database
and imports no storage adapter, so the lease length and attempt cap have one derivation from
`Settings` and X.09 adds no second configuration layer; X.11 supplies the per-owner run budget
through the same method.

The I5 goal layer adds three composition members and no handler (card X5.05). `goal_catalog` is the
merged L5.03 `load_goal_catalog()` result, built once per composition and read lazily so composing
still opens no file; `list_skill_catalog`, `list_goal_templates`, `derive_goal_gap` and
`derive_learning_path` read it from here rather than parsing a committed JSON document themselves.
The mount card (W5.09a) supplies that catalogue to `compose_i2_i4` instead of leaving it lazy, so
the handlers the application binds and the `CatalogService` it publishes project the one loaded
document rather than two parses of the same committed bytes.
`I2I4Stores` gains protocol-typed `profiles` and `goals` members, so I5.01 and I5.02 supply the two
SQL adapters without editing this module again; both default to `None` because composing here binds
no goal-layer handler of its own, and a placeholder adapter is exactly the silent default this
codebase refuses. The mount card (W5.09a) fills both with the SQL adapters before composing, which
is what gives the I5 handlers one store set shared with every mounted surface.

**Where a write commits, and where a model call sits.** No operation is ever dispatched inside a
write transaction. A handler prepares its validated payload, its timestamp and its expected version
first; the adapter that owns the commit (`store.write_transaction`, the plan draft committer, the
profile and goal stores) then opens the one short transaction that checks the expected version and
writes the row, and closes it again. A model call therefore sits strictly *between* two
transactions: read and prepare, call the model outside any transaction, validate the proposal, then
commit. Holding a write transaction across a provider or search round trip would pin the database's
single writer for the whole network latency (ADR-002; plan §6.6), which is the rule every handler
below keeps and the goal-layer handlers must keep too.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final, Protocol, cast

from pydantic import SecretStr
from sqlalchemy import Engine, select

from roleward.adapters.extract.html import SafeHtmlExtractor
from roleward.adapters.persistence.assessment import SqliteAttemptStore
from roleward.adapters.persistence.deletion import (
    SqliteAccountDeletionStore,
    SqliteJourneyDeletionStore,
)
from roleward.adapters.persistence.evaluations import (
    EvaluationReceiptCommit,
    SqliteEvaluationStore,
    evaluation_request_document,
)
from roleward.adapters.persistence.exports import SqliteExportStore
from roleward.adapters.persistence.lessons import SqliteLessonStore
from roleward.adapters.persistence.memory import SqliteTutorMemory
from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.plans import (
    SqliteJourneyPointers,
    SqlitePlanApprovalStore,
    SqlitePlanDocumentStore,
    SqlitePlanDraftCommitter,
    SqlitePlanRunPins,
)
from roleward.adapters.persistence.projections import (
    SqliteProjectionStore,
    SqliteReadinessStore,
)
from roleward.adapters.persistence.runs import SqliteRunRepository
from roleward.adapters.persistence.sessions import SqliteSessionStore
from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.metadata import OPERATION_RUNS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, read_transaction
from roleward.adapters.search.composite import build_search_provider
from roleward.api.settings import LlmMode, SearchMode, SearchProvider, Settings
from roleward.api.telemetry import TelemetrySink, build_sink
from roleward.dev.fixtures import SEED_CORPUS_SCENARIO, FixtureError, research_corpus
from roleward.engine.contracts.assessment import Attempt, Evaluation, ReadinessReport
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.deletion import DeletionReceipt
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import (
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.export import JourneyExport, SourceManifestEntry
from roleward.engine.contracts.ids import (
    ActivityId,
    EvaluationId,
    EventId,
    EvidenceId,
    ObjectiveId,
    PackId,
    PlanId,
    RunId,
    SkillId,
)
from roleward.engine.contracts.notebook import (
    Lesson,
    LessonSourcePack,
    NotebookSelectionRevision,
    ResearchBudget,
    RetrievalManifest,
    SourceEvaluationDecision,
    StudySession,
    TutorTurn,
)
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanGenerationResult,
    PlanVersion,
    Rubric,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
)
from roleward.engine.ports.model_gateway import ModelGateway
from roleward.engine.ports.store import (
    GoalStore,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    SkillProfileStore,
    payload_content_hash,
)
from roleward.engine.runtime.assessment import assess_attempt, submit_attempt
from roleward.engine.runtime.deletion import delete_journey
from roleward.engine.runtime.errors import (
    ConflictFailure,
    PermissionFailure,
    ProviderFailure,
)
from roleward.engine.runtime.evidence import (
    EvaluationReviewRequest,
    project_skill_state,
    record_evaluation_evidence,
    review_evaluation,
)
from roleward.engine.runtime.export import export_journey
from roleward.engine.runtime.facade import OperationFacade
from roleward.engine.runtime.goal_catalog import GoalCatalog, load_goal_catalog
from roleward.engine.runtime.knowledge_seed import load_committed_seed
from roleward.engine.runtime.lesson import LessonMaterialisationRequest, materialise_lesson
from roleward.engine.runtime.notebook import (
    FixturePackResearch,
    LivePackResearch,
    NotebookSelectionRequest,
    PackPreparationRequest,
    PackResearch,
    PackSearchMode,
    RetrievalBudget,
    RetrievalRequest,
    prepare_source_pack,
    resolve_pack_search_mode,
    retrieve_passages,
    select_notebook_sources,
)
from roleward.engine.runtime.operation_registry import (
    APPROVE_PLAN,
    ASSESS_ATTEMPT,
    DELETE_JOURNEY,
    EXPORT_JOURNEY,
    GENERATE_PLAN,
    GET_NEXT_ACTION,
    GET_READINESS,
    I2_I4_OPERATIONS,
    I5_OPERATIONS,
    INTERNAL_OPERATIONS,
    MATERIALISE_LESSON,
    PREPARE_SOURCE_PACK,
    RECORD_EXPOSURE,
    RETRIEVE_PASSAGES,
    REVIEW_EVALUATION,
    SELECT_NOTEBOOK_SOURCES,
    START_SESSION,
    SUBMIT_ATTEMPT,
    TUTOR_TURN,
    ApprovePlanPayload,
    AssessAttemptPayload,
    DeleteJourneyPayload,
    ExportJourneyPayload,
    GeneratePlanPayload,
    GetNextActionPayload,
    GetReadinessPayload,
    MaterialiseLessonPayload,
    NextActionReport,
    OperationHandler,
    OperationRegistry,
    OperationRequest,
    PrepareSourcePackPayload,
    RecordExposurePayload,
    RetrievePassagesPayload,
    ReviewEvaluationPayload,
    SelectNotebookSourcesPayload,
    StartSessionPayload,
    SubmitAttemptPayload,
    TutorTurnPayload,
    bind_i2_i4_operations,
    bind_i5_operations,
)
from roleward.engine.runtime.plan_projection import persist_plan_document
from roleward.engine.runtime.planning import (
    CatalogueEntry,
    GeneratePlanRequest,
    PlanApprovalRequest,
    PlanGenerator,
    ReviewedCatalogue,
    approve_plan,
    mint_generated_id,
)
from roleward.engine.runtime.readiness import get_next_action, get_readiness
from roleward.engine.runtime.runner import (
    RESULT_STAGE,
    OperationPolicy,
    OperationRunner,
    OwnerBudget,
    OwnerOperationLedger,
    RunCheckpoint,
    RunRepository,
)
from roleward.engine.runtime.session import (
    ASSISTANCE_STRENGTH,
    ExposureKind,
    ExposureRequest,
    StartSessionRequest,
    assistance_for_next_attempt,
    record_exposure,
    start_session,
)
from roleward.engine.runtime.tutor import (
    TutorTurnCommitted,
    _contract_manifest,  # pyright: ignore[reportPrivateUsage]
    tutor_turn,
)

#: Clock every engine service in this composition reads; it returns a timezone-aware instant.
type Clock = Callable[[], datetime]

#: No handlers yet: a composition built without a vertical serves only the probe operation.
NO_HANDLERS: Final[Mapping[str, OperationHandler]] = MappingProxyType({})


class CompositionError(RuntimeError):
    """Raised when the composition cannot serve what it was asked to serve.

    It is a startup/configuration defect, never a learner-facing failure: no D-06 code describes it
    and the API's error handlers never see it. The message names the setting or the missing factory
    and never a configured value, so it is safe in a startup log.
    """


@dataclass(frozen=True, slots=True)
class RuntimeLimits:
    """Secret-free numeric limits one engine service reads, derived once from `Settings`.

    Attributes:
        operation_lease_seconds: How long a claimed run is fenced without a heartbeat (X.09).
        operation_max_attempts: Attempts one run may make, including the first (X.09).
        retrieval_ceiling: Most passages one retrieval manifest may keep.
        owner_plan_generation_limit: Per-owner ceiling on plan generations (X.11).
        owner_research_run_limit: Per-owner ceiling on bounded research runs (X.11).
        owner_tutor_turn_limit: Per-owner ceiling on tutor turns (X.11).
        owner_export_limit: Per-owner ceiling on journey exports (X.11).
        live_budget_micro_usd: Configured live-model budget, in integer micro-USD.
        live_ledger_cap_micro_usd: The owner's hard $30 cap, in integer micro-USD.
        search_mode: Closed search mode; `fixture` reaches no network.
        search_provider: Free composite or the optional Brave provider.
        search_timeout_seconds: Per-fetch timeout (D-24).
        search_max_queries_per_run: Queries one research run may issue (D-24).
        search_max_results_per_query: Results requested per query (D-24).
        search_max_sources_per_topic: Sources fetched per topic (D-24).
        search_max_source_bytes: Byte ceiling of one fetched source (D-24).
        search_max_retries: Transient retries of one fetch (D-24).
    """

    operation_lease_seconds: int
    operation_max_attempts: int
    retrieval_ceiling: int
    owner_plan_generation_limit: int
    owner_research_run_limit: int
    owner_tutor_turn_limit: int
    owner_export_limit: int
    live_budget_micro_usd: int
    live_ledger_cap_micro_usd: int
    search_mode: SearchMode
    search_provider: SearchProvider
    search_timeout_seconds: int
    search_max_queries_per_run: int
    search_max_results_per_query: int
    search_max_sources_per_topic: int
    search_max_source_bytes: int
    search_max_retries: int

    @classmethod
    def from_settings(cls, settings: Settings) -> RuntimeLimits:
        """Derive the limits from one validated configuration.

        Args:
            settings: Frozen settings built by `roleward.api.settings.load_settings`.

        Returns:
            The limits with every money figure converted exactly to integer micro-USD. The object
            holds no secret and no path, so an engine service may keep it.
        """
        return cls(
            operation_lease_seconds=settings.operation_lease_seconds,
            operation_max_attempts=settings.operation_max_attempts,
            retrieval_ceiling=settings.retrieval_ceiling,
            owner_plan_generation_limit=settings.owner_plan_generation_limit,
            owner_research_run_limit=settings.owner_research_run_limit,
            owner_tutor_turn_limit=settings.owner_tutor_turn_limit,
            owner_export_limit=settings.owner_export_limit,
            live_budget_micro_usd=settings.live_budget_micro_usd,
            live_ledger_cap_micro_usd=settings.live_ledger_cap_micro_usd,
            search_mode=settings.search_mode,
            search_provider=settings.search_provider,
            search_timeout_seconds=settings.search_timeout_seconds,
            search_max_queries_per_run=settings.search_max_queries_per_run,
            search_max_results_per_query=settings.search_max_results_per_query,
            search_max_sources_per_topic=settings.search_max_sources_per_topic,
            search_max_source_bytes=settings.search_max_source_bytes,
            search_max_retries=settings.search_max_retries,
        )


@dataclass(frozen=True, slots=True)
class LiveModelConfig:
    """The live provider facts LIVE.01 needs, with the key held as `SecretStr`.

    It exists so the live adapter never receives `Settings`: it gets the endpoint, model, masked
    credential and bounded timeout/retry/budget values and nothing else. The default `repr` renders
    the key as `**********`; this object is never serialised, logged or handed to a route, and the
    only deliberate read is `api_key.get_secret_value()` inside the live adapter.

    Attributes:
        base_url: Absolute OpenAI-compatible base URL, including the provider's version path.
        model: Provider model identifier; never used to select a record at runtime.
        api_key: Provider credential held as `SecretStr`.
        timeout_seconds: Per-call provider timeout.
        max_retries: Transient retries for one call.
        budget_micro_usd: Configured live budget, in integer micro-USD.
        ledger_cap_micro_usd: The hard $30 ledger cap, in integer micro-USD.
    """

    base_url: str
    model: str
    api_key: SecretStr
    timeout_seconds: int
    max_retries: int
    budget_micro_usd: int
    ledger_cap_micro_usd: int

    @classmethod
    def from_settings(cls, settings: Settings) -> LiveModelConfig:
        """Derive the live provider facts from a live-mode configuration.

        Args:
            settings: Frozen settings. It must already satisfy the live-mode rules, which require
                a base URL and a model; `Settings` refuses the configuration otherwise.

        Returns:
            The provider facts, with the key still masked by `SecretStr`.

        Raises:
            CompositionError: If the mode is not `live`. Asking for a live configuration in fixture
                mode is a caller defect; inventing an endpoint or an empty model would be worse.
        """
        if settings.llm_mode is not LlmMode.LIVE:
            raise CompositionError(
                "the live model configuration is only available when ROLEWARD_LLM_MODE=live"
            )
        return cls(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key=settings.llm_api_key,
            timeout_seconds=settings.llm_timeout_seconds,
            max_retries=settings.llm_max_retries,
            budget_micro_usd=settings.live_budget_micro_usd,
            ledger_cap_micro_usd=settings.live_ledger_cap_micro_usd,
        )


class ModelGatewayFactory(Protocol):
    """Builds the model gateway one mode serves, from facts rather than from `Settings`."""

    def __call__(
        self, *, live_model: LiveModelConfig | None, limits: RuntimeLimits
    ) -> ModelGateway:
        """Return the gateway this composition serves.

        Args:
            live_model: Provider facts in live mode, or `None` in fixture mode.
            limits: Secret-free runtime limits; a factory that prices calls reads the budget here.

        Returns:
            A gateway behind the existing `ModelGateway` port.
        """
        ...


class EngineComposition:
    """One process's engine seam: derived limits, the operation registry, the facade and the sink.

    The composition is immutable after construction. It holds the operation registry (the closed
    internal catalogue plus the handlers it was given), the one facade every caller dispatches
    through, the limits and — when the mode asks for it — the live provider facts and the gateway a
    factory returned. It holds no `Settings` object, so a service cannot read a credential or a
    storage path it was never given.
    """

    def __init__(
        self,
        *,
        settings: Settings,
        new_run_id: Callable[[], RunId],
        handlers: Mapping[str, OperationHandler] = NO_HANDLERS,
        i5_handlers: Mapping[str, OperationHandler] = NO_HANDLERS,
        gateway_factory: ModelGatewayFactory | None = None,
        goal_catalog: GoalCatalog | None = None,
    ) -> None:
        """Compose the engine from one validated configuration and its collaborators.

        Args:
            settings: Frozen settings; the only configuration read here.
            new_run_id: Source of `run:<uuid7>` identifiers the facade mints per call. D-04 requires
                an injected authority, so the composition never generates one itself.
            handlers: Handler per I2–I4 catalogue name. A partial mapping is accepted: an entry
                without a handler stays unregistered, and `unbound_operations` names it.
            i5_handlers: Handler per I5 goal-layer catalogue name. The two catalogues are bound
                separately so a goal-layer handler cannot be passed under an I2–I4 name, and a
                partial mapping leaves the remaining I5 entries unregistered for their own cards.
            gateway_factory: Factory for the mode's gateway. It is required in live mode, so a live
                deployment cannot start without an adapter, and optional in fixture mode, where a
                read-only composition may serve no gateway yet.
            goal_catalog: The already-loaded reviewed catalogue this composition serves, or `None`
                to load it on first use. A caller that binds goal-layer handlers supplies the
                instance those handlers were built over, so one composition cannot serve one
                catalogue to its handlers and parse a second one for a reader. Supplying it does
                not change the lazy default: composing opens no file either way.

        Raises:
            CompositionError: If the mode is live and no gateway factory was supplied.
            ValueError: If a handler names an operation no catalogue entry declares. Both are
                startup defects, so they fail while composing rather than on a learner request.
        """
        self._limits: RuntimeLimits = RuntimeLimits.from_settings(settings)
        # One process-wide family ledger per composition. The mounted surfaces and the runner
        # share this instance, so a plan generation and a research run of one owner and journey
        # cannot each count against a different copy of the configured ceilings.
        self._operations: OwnerOperationLedger = OwnerOperationLedger(
            settings.owner_operation_ceilings
        )
        self._live_model: LiveModelConfig | None = (
            LiveModelConfig.from_settings(settings) if settings.llm_mode is LlmMode.LIVE else None
        )
        if settings.llm_mode is LlmMode.LIVE and gateway_factory is None:
            raise CompositionError(
                "ROLEWARD_LLM_MODE=live needs a model gateway factory; supply the live adapter "
                "factory or use ROLEWARD_LLM_MODE=fixture"
            )
        bound = bind_i2_i4_operations(handlers)
        bound_i5 = bind_i5_operations(i5_handlers)
        self._registry: OperationRegistry = INTERNAL_OPERATIONS.with_operations((*bound, *bound_i5))
        self._facade: OperationFacade = OperationFacade(
            new_run_id=new_run_id, registry=self._registry
        )
        # The goal catalogue is read on first use unless the caller supplied the instance its own
        # handlers were built over: composing still opens no file, and a composition that never
        # serves a goal-layer read never parses a document (X5.05; W5.09a).
        self._goal_catalog: GoalCatalog | None = goal_catalog
        self._gateway: ModelGateway | None = (
            gateway_factory(live_model=self._live_model, limits=self._limits)
            if gateway_factory is not None
            else None
        )
        # Selecting the sink opens no file and creates no directory; `off` is the inert default.
        self._telemetry_sink: TelemetrySink = build_sink(
            settings.telemetry_mode, settings.storage_path
        )

    @property
    def limits(self) -> RuntimeLimits:
        """Return the secret-free numeric limits every engine service reads.

        Returns:
            The derived limits; safe to hold and to log.
        """
        return self._limits

    @property
    def live_model(self) -> LiveModelConfig | None:
        """Return the live provider facts, or `None` in fixture mode.

        Returns:
            The endpoint/model/credential facts for LIVE.01, with the key masked.
        """
        return self._live_model

    @property
    def registry(self) -> OperationRegistry:
        """Return the composed registry: the probe plus the bound catalogue operations.

        Returns:
            The immutable registry. Callers dispatch through `facade`, not by invoking a handler.
        """
        return self._registry

    @property
    def facade(self) -> OperationFacade:
        """Return the one facade every operation call goes through.

        Returns:
            The facade over this composition's registry and run-identifier source.
        """
        return self._facade

    @property
    def gateway(self) -> ModelGateway:
        """Return the model gateway a factory supplied.

        Returns:
            The gateway for this composition's mode.

        Raises:
            CompositionError: If composition was built without a factory. The missing adapter is a
                deployment defect and must fail where it is used, not return a silent null object.
        """
        if self._gateway is None:
            raise CompositionError(
                "this composition has no model gateway; supply a gateway factory when composing"
            )
        return self._gateway

    @property
    def telemetry_sink(self) -> TelemetrySink:
        """Return the sink the configured telemetry mode selects.

        Returns:
            The inert `off` sink or the local JSONL sink. It has created nothing yet.
        """
        return self._telemetry_sink

    def operation_names(self) -> tuple[str, ...]:
        """Return every registered operation name, in registration order.

        Returns:
            The probe first, then the bound I2–I4 entries in catalogue order, then the bound I5
            entries in theirs.
        """
        return self._registry.names()

    @property
    def goal_catalog(self) -> GoalCatalog:
        """Return the composed, read-only goal catalogue this build serves.

        One instance per composition and one parse on first use. The four operations that read it —
        `list_skill_catalog`, `list_goal_templates`, `derive_goal_gap` and `derive_learning_path` —
        therefore answer from the merged L5.03 loader's view rather than from a second read of the
        committed JSON documents.

        Returns:
            The seed, graph and template documents composed by `load_goal_catalog()`, carrying the
            versions and digests `describe`-style reads report.

        Raises:
            KnowledgeSeedError: If the committed seed is missing, unreadable or invalid.
            KnowledgeGraphError: If the committed graph is missing, unreadable or invalid.
            GoalTemplatesError: If the committed templates are missing, unreadable or invalid.
            GoalCatalogError: If the graph or the templates declare another seed version. Every one
                of these is a defect in this repository, so it surfaces rather than being
                defaulted: a half-composed catalogue would serve one document's identifiers to
                another document's rules.
        """
        if self._goal_catalog is None:
            self._goal_catalog = load_goal_catalog()
        return self._goal_catalog

    def unbound_operations(self) -> tuple[str, ...]:
        """Return the catalogue names this composition has no handler for.

        Both catalogues are reported, in their own registration order, so the goal layer's gap is
        as visible as the I2–I4 gap was: an I5 name stays a `POLICY_REJECTED` until I5.01–I5.08 and
        I5.13 register its handler.

        Returns:
            The unbound I2–I4 names followed by the unbound I5 names. A composition with every
            handler of both catalogues returns an empty tuple.
        """
        return tuple(
            name for name in (*I2_I4_OPERATIONS, *I5_OPERATIONS) if name not in self._registry
        )

    @property
    def operation_ledger(self) -> OwnerOperationLedger:
        """Return the one per-owner operation-family ledger this composition derived.

        Returns:
            The ledger over the validated `Settings.owner_operation_ceilings`. The mounted
            surfaces and every runner built here share it, so an admission spent on one route is
            visible to the next one of the same owner and journey.
        """
        return self._operations

    def runner_policy(self, *, budget: OwnerBudget | None = None) -> OperationPolicy:
        """Derive the durable runner's bounded policy from this composition's limits.

        Args:
            budget: Optional per-owner run ceiling. `None` leaves the owner-wide run gate unset;
                the attempt cap, lease and the four operation-family ceilings still bound every
                run.

        Returns:
            The policy whose lease and attempt cap are the two facts X.05 derived from `Settings`,
            with this composition's one operation-family ledger. No setting is read twice and no
            new configuration is introduced here.
        """
        return OperationPolicy(
            lease_seconds=self._limits.operation_lease_seconds,
            max_attempts=self._limits.operation_max_attempts,
            budget=budget,
            operations=self._operations,
        )

    def build_operation_runner(
        self,
        *,
        repository: RunRepository,
        clock: Callable[[], datetime],
        budget: OwnerBudget | None = None,
    ) -> OperationRunner:
        """Build the durable runner over a caller-supplied repository and clock.

        The composition owns the policy derivation and the adapter owns the transactions, so this
        method imports neither SQLite nor a model: the caller supplies the repository it opened
        and the clock its tests or process use. Nothing is opened, read or written here.

        Args:
            repository: Storage port over `operation_runs` and its checkpoints.
            clock: Injected instant source the runner and its steps read.
            budget: Optional per-owner run ceiling; see `runner_policy`.

        Returns:
            A runner bounded by this composition's lease, attempt cap and operation-family
            ledger, which every runner built here shares.
        """
        return OperationRunner(
            repository=repository,
            policy=self.runner_policy(budget=budget),
            clock=clock,
        )


# --- The I2–I4 operation wiring (card X.10a) -------------------------------------------------
#
# Everything below is the one place the sixteen catalogue operations are bound to their services.
# The stores are the SQLite adapters beside this module; the services are the engine runtimes,
# called with their collaborators and nothing else. No route is mounted and no transport artifact
# is regenerated here: the composition answers with handler callables and with the stores a later
# card publishes on `app.state`.
#
# Three facts stay in this module rather than in the engine, because they are composition
# decisions:
#
# * the model's proposals never become authoritative state — each handler calls the engine service,
#   which commits through the record store or its own committer, and returns the record it read;
# * the exposure payload cannot identify a session, a lesson or an exposure kind, so its handler
#   maps it to the one exposure the frozen payload describes (a completed reading) in the session
#   working through the objective's activity, and returns the completion evidence the exposure
#   supports, capped at `familiar` by the evidence policy (see `_record_exposure`);
# * `start_session`'s registered result stays the authoritative `StudySession` record. The wider
#   `StartedSession` document is a runtime value a route projection may read; publishing it as the
#   catalogue result would change a frozen contract this card may not edit.

#: Evidence scope the assessment composition states for the records it mints.
#:
#: The frozen `SubmitAttemptPayload` and `AssessAttemptPayload` carry no scope field, so a
#: projection scope has to be stated by the composition. It is the journey's objective scope: one
#: value for every objective of one journey, which is what makes a readiness fold over several
#: objectives comparable.
DEFAULT_EVIDENCE_SCOPE: Final[str] = "objective"

#: Lease holder the composition claims plan runs under; a process identity, never an owner value.
DEFAULT_OPERATION_HOLDER: Final[str] = "roleward-api"

#: Fixed text a fixture-mode pack preparation is refused with when no adapter was supplied.
FIXTURE_RESEARCH_MISSING_MESSAGE: Final[str] = (
    "fixture-mode source research needs the committed fixture research adapter; this composition "
    "was given none, so the unresolved facets are not researched and no source is invented. Build "
    "one with `build_fixture_research()` and supply it explicitly."
)

#: Fixed text a live-mode pack preparation reports when the configured family has no credential.
LIVE_RESEARCH_UNAVAILABLE_MESSAGE: Final[str] = (
    "live source research is configured without a usable provider credential, so no public search "
    "runs; configure the key or use fixture search mode."
)

#: Fixed text an exposure of a concept-targeted objective reports, because `Evidence` names a skill.
CONCEPT_EXPOSURE_MESSAGE: Final[str] = (
    "the registered exposure result is an Evidence record, which names a skill; the objective "
    "targets a concept, so the exposure is recorded as an activity event and no skill evidence is "
    "claimed."
)

#: Fixed text a journey-bound operation reports when the scope names no journey.
JOURNEY_SCOPE_MESSAGE: Final[str] = (
    "this operation belongs to one journey and the authorisation scope names none, so the request "
    "is refused rather than answered against another journey."
)


def _mint(prefix: str) -> str:
    """Mint one application-issued instance identifier in D-04's grammar.

    Args:
        prefix: Type prefix the contract grammar requires, for example `run` or `pack`.

    Returns:
        One lowercase ``"<prefix>:<uuid7>"`` value.
    """
    return f"{prefix}:{uuid.uuid7()}"


def _journey_scope(scope: Scope, operation: str) -> Scope:
    """Require a journey-scoped authorisation value for a journey-bound operation.

    Args:
        scope: Authorisation value the facade supplied.
        operation: Registered operation name, for the refusal detail.

    Returns:
        The scope unchanged.

    Raises:
        PermissionFailure: `ACCESS_DENIED` when the scope names no journey. That is an application
            defect at the call site rather than a learner outcome, and it is typed so the central
            error mapper renders it instead of an unhandled 500.
    """
    if scope.journey_id is None:
        raise PermissionFailure(
            ErrorCode.ACCESS_DENIED, JOURNEY_SCOPE_MESSAGE, details={"operation": operation}
        )
    return scope


@dataclass(frozen=True, slots=True)
class I2I4Stores:
    """The SQLite adapters the sixteen operations are bound through, built from one engine.

    Attributes:
        engine: The SQLAlchemy engine every store was built over.
        records: Scope-filtered authoritative record store.
        runs: Durable operation-run repository the X.09 runner claims.
        plans: The plan draft committer.
        approvals: The plan approval reads and activation commit.
        documents: The filed plan documents.
        pointers: The journey's approved-plan pointer read.
        pins: The run pinning write before a generation dispatches.
        lessons: Lesson rows, permitted passages and captured sources.
        sessions: Session rows, committed turns and the exposure events.
        notebook: Captured sources, packs and the notebook selection.
        passages: The derived passage index.
        projections: Skill-state projections.
        readiness: The readiness and next-action cache.
        attempts: Immutable attempts and their replay guard.
        evaluations: The assessment replay guard.
        memory: The tutor's learner memory.
        exports: Filed export notes.
        deletions: Journey deletion.
        accounts: Account deletion.
        profiles: The owner-scoped, versioned skill-profile store, or `None` until I5.01 supplies
            its SQL adapter. It is typed as the engine protocol, so this module names no class the
            card has not written yet.
        goals: The journey-scoped, versioned goal store, or `None` until I5.02 supplies its SQL
            adapter, for the same reason and under the same protocol.
    """

    engine: Engine
    records: SqliteRecordStore
    runs: SqliteRunRepository
    plans: SqlitePlanDraftCommitter
    approvals: SqlitePlanApprovalStore
    documents: SqlitePlanDocumentStore
    pointers: SqliteJourneyPointers
    pins: SqlitePlanRunPins
    lessons: SqliteLessonStore
    sessions: SqliteSessionStore
    notebook: SqliteNotebookLibrary
    passages: SqlitePassageIndex
    projections: SqliteProjectionStore
    readiness: SqliteReadinessStore
    attempts: SqliteAttemptStore
    evaluations: SqliteEvaluationStore
    memory: SqliteTutorMemory
    exports: SqliteExportStore
    deletions: SqliteJourneyDeletionStore
    accounts: SqliteAccountDeletionStore
    # The two I5 stores are protocol-typed and default to `None`: X5.04 froze the ports and the
    # tables, while I5.01 and I5.02 own the adapters, so nothing here can name a class that does not
    # exist yet and no placeholder adapter silently answers for one. A handler needing one refuses
    # with a typed composition failure rather than an `AttributeError`, exactly as `gateway` does.
    profiles: SkillProfileStore | None = None
    goals: GoalStore | None = None

    @classmethod
    def over(cls, engine: Engine, *, clock: Clock) -> I2I4Stores:
        """Build every store over one SQLAlchemy engine.

        Args:
            engine: Engine over the migrated database; building the stores opens no connection.
            clock: Clock the document store stamps filed documents with.

        Returns:
            The store set, ready for the service wiring.
        """
        return cls(
            engine=engine,
            records=SqliteRecordStore(engine),
            runs=SqliteRunRepository(engine),
            plans=SqlitePlanDraftCommitter(engine),
            approvals=SqlitePlanApprovalStore(engine),
            documents=SqlitePlanDocumentStore(engine, clock=clock),
            pointers=SqliteJourneyPointers(engine),
            pins=SqlitePlanRunPins(engine),
            lessons=SqliteLessonStore(engine),
            sessions=SqliteSessionStore(engine),
            notebook=SqliteNotebookLibrary(engine),
            passages=SqlitePassageIndex(engine),
            projections=SqliteProjectionStore(engine),
            readiness=SqliteReadinessStore(engine),
            attempts=SqliteAttemptStore(engine),
            evaluations=SqliteEvaluationStore(engine),
            memory=SqliteTutorMemory(engine),
            exports=SqliteExportStore(engine),
            deletions=SqliteJourneyDeletionStore(engine),
            accounts=SqliteAccountDeletionStore(engine),
        )


class I2I4Services:
    """The sixteen I2–I4 operations over one store set, one gateway, one clock and one runner.

    The service holds no per-call state. Every handler narrows the facade-validated payload to its
    own model, calls the engine runtime with the collaborators that operation needs, and returns the
    authoritative record the runtime read back. Nothing here opens a write transaction across a
    model, search or HTTP call: the engine's commit boundaries own their own short transactions and
    the model call happens between them.
    """

    def __init__(
        self,
        *,
        stores: I2I4Stores,
        gateway: ModelGateway,
        clock: Clock,
        limits: RuntimeLimits,
        search_api_key: SecretStr | None = None,
        fixture_research: PackResearch | None = None,
        holder: str = DEFAULT_OPERATION_HOLDER,
    ) -> None:
        """Bind the operations to their collaborators.

        Args:
            stores: The SQLite adapters built over the application's engine.
            gateway: The model gateway the mode serves; the committed scripted adapter in fixture
                mode.
            clock: Injected instant source; the composition and the runner read it, never inside a
                write transaction.
            limits: Secret-free limits derived from the same validated settings.
            search_api_key: Optional live search credential, held as `SecretStr` and only read when
                the live adapter is built. It never reaches a route or a log line.
            fixture_research: The committed fixture research adapter for `fixture` search mode. When
                absent, a preparation that needs research is refused with a typed policy failure
                rather than inventing a source.
            holder: Lease holder identity the runner claims plan runs under.
        """
        if not holder.strip():
            raise CompositionError("the operation holder must be a non-empty process identity")
        self._stores = stores
        self._gateway = gateway
        self._clock: Clock = clock
        self._limits = limits
        self._search_api_key = search_api_key
        self._fixture_research = fixture_research
        self._holder = holder
        self._runner: OperationRunner | None = None
        self._catalogue: ReviewedCatalogue | None = None
        self._live_research: LivePackResearch | None = None

    def attach_runner(self, runner: OperationRunner) -> None:
        """Attach the durable runner the composition derived its policy from.

        Args:
            runner: The runner the composition built over the run repository and this clock.

        Raises:
            CompositionError: If the runner was attached twice. A second runner would be a second
                policy derivation, which is the configuration layer X.09 exists to prevent.
        """
        if self._runner is not None:
            raise CompositionError("the operation runner is attached once per service")
        self._runner = runner

    @property
    def stores(self) -> I2I4Stores:
        """Return the store set the operations read and write through.

        Returns:
            The SQLite adapters; a later card publishes them on `app.state` for the route surfaces.
        """
        return self._stores

    @property
    def fixture_research(self) -> PackResearch | None:
        """Return the fixture research adapter this composition was given.

        Returns:
            The adapter, or `None` when the caller supplied none. The transport's notebook surface
            reads this one value in fixture search mode, so the route and the composed operation
            answer from the same committed corpus rather than two adapters built independently.
        """
        return self._fixture_research

    @property
    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return one handler per catalogue operation, in catalogue order.

        Returns:
            A read-only mapping of the sixteen registered names to the bound methods that implement
            them.
        """
        return MappingProxyType(
            {
                GENERATE_PLAN: self._generate_plan,
                APPROVE_PLAN: self._approve_plan,
                PREPARE_SOURCE_PACK: self._prepare_source_pack,
                SELECT_NOTEBOOK_SOURCES: self._select_notebook_sources,
                RETRIEVE_PASSAGES: self._retrieve_passages,
                MATERIALISE_LESSON: self._materialise_lesson,
                START_SESSION: self._start_session,
                TUTOR_TURN: self._tutor_turn,
                SUBMIT_ATTEMPT: self._submit_attempt,
                ASSESS_ATTEMPT: self._assess_attempt,
                REVIEW_EVALUATION: self._review_evaluation,
                GET_NEXT_ACTION: self._get_next_action,
                GET_READINESS: self._get_readiness,
                EXPORT_JOURNEY: self._export_journey,
                DELETE_JOURNEY: self._delete_journey,
                RECORD_EXPOSURE: self._record_exposure,
            }
        )

    # -- Planning ----------------------------------------------------------------------------

    def _generate_plan(self, request: OperationRequest) -> PlanGenerationResult:
        """Generate and commit one draft plan version for the request's journey.

        Returns the typed `PlanGenerationResult` the catalogue registers for `generate_plan`, not
        the bare draft: the facade validates a handler's answer against the declared result model,
        so a `PlanVersion` here would be refused on every call and the operation could only ever be
        driven around the facade. The result is read back from the run the handler pinned before
        dispatch, whose completed `result_ready` checkpoint holds the document the generation
        itself returned. Reading it there rather than rebuilding it here keeps the answer the
        operation publishes identical to the one the model call produced, and keeps a replay
        identical too: a retried request replays the run and reads the same bytes.

        Args:
            request: The facade invocation, whose payload is a `GeneratePlanPayload`.

        Returns:
            The plan, the validated proposal it was scheduled from, the frozen rubrics, the
            eight-section document and the schedule verdict of the committed draft version.

        Raises:
            NotFoundFailure: If the journey or a reviewed input is not visible in the scope.
            CompositionError: If no runner was attached or no reviewed catalogue is stored.
            InvalidDocumentFailure: If the pinned run holds no `result_ready` checkpoint, or its
                payload no longer decodes as a `PlanGenerationResult`.
            RolewardError: Whatever the generation runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, GENERATE_PLAN)
        payload = cast("GeneratePlanPayload", request.payload)
        runner = self._require_runner()
        run_id = request.run_id
        if self._stores.plans.stored_draft(scope, GENERATE_PLAN, payload.replay_key) is None:
            # A stored receipt needs no run row: the generator returns it before it claims anything.
            self._stores.pins.pin_run(
                scope,
                run_id=run_id,
                operation=GENERATE_PLAN,
                idempotency_key=payload.replay_key,
                started_at=self._clock(),
            )
        generator = PlanGenerator(
            store=self._stores.records,
            committer=self._stores.plans,
            gateway=self._gateway,
            lessons=self._stores.lessons,
            runner=runner,
            clock=self._clock,
            new_run_id=self._mint_run_id,
            record_ids=mint_generated_id,
        )
        draft = generator.generate_plan(
            GeneratePlanRequest(
                scope=scope,
                replay_key=payload.replay_key,
                run_id=run_id,
                holder=self._holder,
                catalogue=self._reviewed_catalogue(),
            )
        )
        # The draft's own version gets a filed document too, so the review page and the export read
        # the same bytes. A replay returns the identical stored document from the port.
        persist_plan_document(
            self._stores.documents,
            scope,
            draft.plan,
            objectives=draft.objectives,
        )
        # The result is read from the run this generation completed, located by the replay key it
        # was pinned under: the facade mints a fresh envelope identifier per call, so only the key
        # names the pinned run on a retry.
        return self._generation_result(scope, replay_key=payload.replay_key)

    def _generation_result(self, scope: Scope, *, replay_key: str) -> PlanGenerationResult:
        """Read the result document one generation committed under its replay key.

        The run pinned before dispatch is the one the runner completes, and it is pinned under this
        operation and replay key, so its completed `result_ready` checkpoint is the operation's own
        result rather than a second rendering of it. The lookup is by key because the facade mints
        a fresh envelope identifier for every call: on a retry the identifier is new, while the
        pinned run still carries the document the first attempt produced. Reading the checkpoint
        rather than rebuilding the document keeps the published answer byte-identical across a
        retry, which is what makes the operation replayable through the facade.

        Args:
            scope: Owner and journey the generation ran in; every run is read inside it.
            replay_key: Replay key the generation was pinned under.

        Returns:
            The validated `PlanGenerationResult` the generation committed.

        Raises:
            InvalidDocumentFailure: If no completed run carries a `result_ready` checkpoint, or a
                stored payload is not a `PlanGenerationResult`.
        """
        stored = self._stored_result(scope, replay_key=replay_key)
        if stored is None:
            raise InvalidDocumentFailure(
                f"no generate_plan run for this replay key holds a {RESULT_STAGE} checkpoint, so "
                "the operation has no result document to publish for the plan it committed",
                field="result",
            )
        try:
            return PlanGenerationResult.model_validate(dict(stored.payload))
        except ValueError as error:
            raise InvalidDocumentFailure(
                "the stored generate_plan result document no longer decodes as the "
                "PlanGenerationResult the catalogue declares, so it cannot be published",
                field="result",
            ) from error

    def _stored_result(self, scope: Scope, *, replay_key: str) -> RunCheckpoint | None:
        """Return the result checkpoint the generation pinned under one replay key, if any.

        Candidates are tried newest first and the one carrying a `result_ready` checkpoint wins.
        That order is not the decision: the draft committer records its own run under the same key
        and never writes a checkpoint, so a run without one is skipped rather than read as a
        generation that produced no result.

        Args:
            scope: Owner and journey the runs belong to; a foreign run reads as absent.
            replay_key: Replay key the generation was pinned under.

        Returns:
            The completed result checkpoint, or `None` when this scope holds no run for the key or
            none of them completed.

        Raises:
            InvalidDocumentFailure: If a stored checkpoint no longer decodes.
        """
        predicates = [
            OPERATION_RUNS.c.owner_id == scope.owner_id,
            OPERATION_RUNS.c.operation == GENERATE_PLAN,
            OPERATION_RUNS.c.idempotency_key == replay_key,
        ]
        if scope.journey_id is not None:
            predicates.append(OPERATION_RUNS.c.journey_id == scope.journey_id)
        statement = (
            select(OPERATION_RUNS.c.run_id)
            .where(*predicates)
            .order_by(OPERATION_RUNS.c.started_at.desc(), OPERATION_RUNS.c.run_id.desc())
        )
        with read_transaction(self._engine()) as connection:
            candidates = [str(row[0]) for row in connection.execute(statement).all()]
        for candidate in candidates:
            try:
                snapshot = self._stores.runs.snapshot(scope, candidate)
            except NotFoundFailure:
                continue
            result = snapshot.checkpoint_at(RESULT_STAGE)
            if result is not None:
                return result
        return None

    def _approve_plan(self, request: OperationRequest) -> PlanVersion:
        """Activate one reviewed draft plan version.

        Args:
            request: The facade invocation, whose payload is an `ApprovePlanPayload`.

        Returns:
            The approved `PlanVersion` read back from the record its receipt names.

        Raises:
            RolewardError: Whatever the approval runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, APPROVE_PLAN)
        payload = cast("ApprovePlanPayload", request.payload)
        started_at = self._clock()
        approval = approve_plan(
            scope,
            PlanApprovalRequest(
                plan_id=payload.plan_id,
                plan_version=payload.plan_version,
                acknowledge_uncovered=payload.acknowledge_uncovered,
            ),
            approvals=self._stores.approvals,
            idempotency_key=payload.replay_key,
            run_id=request.run_id,
            started_at=started_at,
            finished_at=self._clock(),
        )
        # The approved version gets its own filed document: an export or a read of the working plan
        # names that version, so the projection is rendered from the plan the learner activated.
        persist_plan_document(
            self._stores.documents,
            scope,
            approval.plan,
            objectives=tuple(
                self._objective(scope, objective_id) for objective_id in approval.plan.objective_ids
            ),
        )
        return approval.plan

    def _reviewed_catalogue(self) -> ReviewedCatalogue:
        """Read the stored reviewed catalogue as the value a generation validates against.

        Returns:
            The catalogue with its stored version and the committed seed's entries.

        Raises:
            InvalidDocumentFailure: If no reviewed catalogue is stored, or the stored version is not
                the committed seed's. A generation must not validate a proposal against a vocabulary
                another process reviewed.
        """
        if self._catalogue is not None:
            return self._catalogue
        version = SqliteKnowledgeCatalog(self._engine()).current_version()
        if version is None:
            raise InvalidDocumentFailure(
                "this database holds no reviewed catalogue version, so a plan cannot be validated "
                "against a vocabulary nobody reviewed.",
                field="catalog_version",
            )
        seed = load_committed_seed()
        if seed.version != version:
            raise InvalidDocumentFailure(
                "the stored reviewed catalogue version is not the committed seed's, so a proposal "
                "would be validated against a different vocabulary than the one this build ships.",
                field="catalog_version",
            )
        self._catalogue = ReviewedCatalogue(
            version=version,
            entries=tuple(
                CatalogueEntry(
                    id=entry.id,
                    label=entry.label,
                    definition=entry.definition,
                    status=seed.review_status,
                )
                for entry in seed.entries
            ),
        )
        return self._catalogue

    # -- Sources -----------------------------------------------------------------------------

    def _prepare_source_pack(self, request: OperationRequest) -> LessonSourcePack:
        """Prepare or reuse one immutable source pack for one approved activity.

        Args:
            request: The facade invocation, whose payload is a `PrepareSourcePackPayload`.

        Returns:
            The committed or reused `LessonSourcePack` version.

        Raises:
            NotFoundFailure: If the plan version, activity or objective is not visible in the scope.
            PermissionFailure: `POLICY_REJECTED` when the activity declares more than one objective,
                when the configured search mode has no adapter, or when the mode is not documented.
            RolewardError: Whatever the preparation runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, PREPARE_SOURCE_PACK)
        payload = cast("PrepareSourcePackPayload", request.payload)
        plan = self._approved_plan(scope, payload.plan_id, payload.plan_version)
        activity = _activity_of(plan, payload.activity_id)
        if len(activity.objective_ids) != 1:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                "this source pack is prepared for one objective, and the activity declares "
                f"{len(activity.objective_ids)}; the registered payload names none, so the pack "
                "cannot say which objective it serves.",
                details={"field": "activity_id"},
            )
        objective = self._objective(scope, activity.objective_ids[0])
        rubric = self._rubric_for_activity(scope, activity.id)
        mode = resolve_pack_search_mode(self._limits.search_mode.value)
        research = self._fixture_adapter() if mode is PackSearchMode.FIXTURE else None
        live = self._live_adapter() if mode is PackSearchMode.LIVE else None
        preparation = prepare_source_pack(
            scope,
            PackPreparationRequest(
                plan_id=plan.id,
                plan_version=plan.version,
                activity_id=activity.id,
                objective=objective,
                rubric=rubric,
                budget=self._research_budget(),
            ),
            library=self._stores.notebook,
            index=self._stores.passages,
            research=research,
            clock=self._clock,
            new_pack_id=lambda: _mint("pack"),
            new_run_id=self._mint_run_id,
            search_mode=mode,
            live_research=live,
        )
        return preparation.pack

    def _select_notebook_sources(self, request: OperationRequest) -> NotebookSelectionRevision:
        """Write one new version of the journey's notebook selection.

        Args:
            request: The facade invocation, whose payload is a `SelectNotebookSourcesPayload`.

        Returns:
            The committed `NotebookSelectionRevision`.

        Raises:
            RolewardError: Whatever the selection runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, SELECT_NOTEBOOK_SOURCES)
        payload = cast("SelectNotebookSourcesPayload", request.payload)
        return select_notebook_sources(
            scope,
            NotebookSelectionRequest(
                plan_id=payload.plan_id,
                plan_version=payload.plan_version,
                reason=payload.reason,
                expected_notebook_version=payload.expected_notebook_version,
                selected_snapshot_ids=payload.selected_snapshot_ids,
                excluded_snapshot_ids=payload.excluded_snapshot_ids,
            ),
            library=self._stores.notebook,
            clock=self._clock,
        )

    def _retrieve_passages(self, request: OperationRequest) -> RetrievalManifest:
        """Search the scope for one turn's context and return its retrieval manifest.

        Args:
            request: The facade invocation, whose payload is a `RetrievePassagesPayload`.

        Returns:
            The contract `RetrievalManifest` the context was built from.

        Raises:
            NotFoundFailure: If the lesson version or the pack version is not visible in the scope.
            RolewardError: Whatever the retrieval runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, RETRIEVE_PASSAGES)
        payload = cast("RetrievePassagesPayload", request.payload)
        lesson = self._stores.lessons.stored_lesson(
            scope, payload.activity_id, payload.lesson_version
        )
        pack = self._pack(scope, payload.pack.pack_id, payload.pack.version)
        notebook = self._stores.notebook.current_notebook(scope)
        snapshots = {
            record.snapshot.id: record.snapshot
            for record in self._stores.lessons.source_records(scope)
        }
        context = retrieve_passages(
            scope,
            RetrievalRequest(
                query=payload.query,
                pack=pack,
                notebook=None if notebook is None else notebook.notebook,
                budget=self._retrieval_budget(),
            ),
            index=self._stores.passages,
            snapshots=snapshots,
        )
        del lesson
        return _contract_manifest(context)

    # -- Teaching ----------------------------------------------------------------------------

    def _materialise_lesson(self, request: OperationRequest) -> Lesson:
        """Materialise or replay one frozen lesson version.

        Args:
            request: The facade invocation, whose payload is a `MaterialiseLessonPayload`.

        Returns:
            The committed `Lesson` record, at the version the runtime read back.

        Raises:
            RolewardError: Whatever the lesson runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, MATERIALISE_LESSON)
        payload = cast("MaterialiseLessonPayload", request.payload)
        materialised = materialise_lesson(
            scope,
            LessonMaterialisationRequest(
                activity_id=payload.activity_id,
                pack=payload.pack,
                accept_limited_pack=payload.accept_limited_pack,
            ),
            records=self._stores.records,
            lessons=self._stores.lessons,
            gateway=self._gateway,
            clock=self._clock,
        )
        return materialised.lesson

    def _start_session(self, request: OperationRequest) -> StudySession:
        """Start or resume the session of one activity through one lesson version.

        Args:
            request: The facade invocation, whose payload is a `StartSessionPayload`.

        Returns:
            The authoritative `StudySession` record the runtime returned. The wider `StartedSession`
            document is a runtime value a route projection may read; the catalogue's frozen result
            stays the session record.

        Raises:
            RolewardError: Whatever the session runtime raises, unchanged.

        Notes:
            The payload's `replay_key` is validated but deliberately not consumed: this operation
            is idempotent by resumption, so a retried start finds the session it created and
            returns it rather than filing a receipt. Recording the key would add a second
            idempotency rule beside the resumption rule without changing what a retry does.
        """
        scope = _journey_scope(request.scope, START_SESSION)
        payload = cast("StartSessionPayload", request.payload)
        started = start_session(
            scope,
            StartSessionRequest(
                activity_id=payload.activity_id,
                lesson_version=payload.lesson_version,
                pack=payload.pack,
            ),
            records=self._stores.records,
            lessons=self._stores.lessons,
            sessions=self._stores.sessions,
            clock=self._clock,
            new_session_id=lambda: _mint("session"),
        )
        return started.session

    def _tutor_turn(self, request: OperationRequest) -> TutorTurn:
        """Answer one learner turn and return its committed, validated turn.

        Args:
            request: The facade invocation, whose payload is a `TutorTurnPayload`.

        Returns:
            The committed tutor `TutorTurn`, which the runtime wrote when the stream reached its
            validated terminal event.

        Raises:
            ProviderFailure: `INVALID_MODEL_OUTPUT` when the stream ended without a validated turn.
            RolewardError: Whatever the tutor runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, TUTOR_TURN)
        payload = cast("TutorTurnPayload", request.payload)
        stream = tutor_turn(
            scope,
            payload,
            records=self._stores.records,
            lessons=self._stores.lessons,
            sessions=self._stores.sessions,
            library=self._stores.notebook,
            passages=self._stores.passages,
            memory=self._stores.memory,
            gateway=self._gateway,
            clock=self._clock,
            new_event_id=self._mint_event_id,
            new_run_id=self._mint_run_id,
        )
        committed: TutorTurn | None = None
        for event in stream:
            if isinstance(event, TutorTurnCommitted):
                committed = event.turn
        if committed is None:
            raise ProviderFailure(
                ErrorCode.INVALID_MODEL_OUTPUT,
                "the tutor stream ended without a validated turn, so the interrupted text stays a "
                "draft and no turn is returned.",
                details={"field": "stream"},
            )
        return committed

    # -- Evidence ----------------------------------------------------------------------------

    def _submit_attempt(self, request: OperationRequest) -> Attempt:
        """Submit one immutable attempt, carrying any assistance already received.

        Args:
            request: The facade invocation, whose payload is a `SubmitAttemptPayload`.

        Returns:
            The immutable `Attempt` record the runtime committed.

        Raises:
            RolewardError: Whatever the attempt runtime raises, unchanged.

        Notes:
            `assistance_for_next_attempt` is read before the submission: a viewed hint or solution
            is assistance the learner already received, so the attempt carries it even when the body
            claims an independent answer (Engine Spec §5.3).
        """
        scope = _journey_scope(request.scope, SUBMIT_ATTEMPT)
        payload = cast("SubmitAttemptPayload", request.payload)
        received = assistance_for_next_attempt(
            scope, payload.activity_id, exposures=self._stores.sessions
        )
        if received is not None and ASSISTANCE_STRENGTH.index(received) > ASSISTANCE_STRENGTH.index(
            payload.assistance
        ):
            payload = payload.model_copy(update={"assistance": received})
        submitted = submit_attempt(
            scope,
            payload,
            run_id=request.run_id,
            records=self._stores.records,
            lessons=self._stores.lessons,
            attempts=self._stores.attempts,
            clock=self._clock,
            new_attempt_id=lambda: _mint("attempt"),
        )
        return submitted.attempt

    def _assess_attempt(self, request: OperationRequest) -> Evaluation:
        """Judge one stored attempt and record the evidence its judgement supports.

        Args:
            request: The facade invocation, whose payload is an `AssessAttemptPayload`.

        Returns:
            The committed `Evaluation`, at the version the record store read back.

        Raises:
            RolewardError: Whatever the assessment runtime raises, unchanged.

        Notes:
            The replay key is consumed here, beside the existing attempt adapter: the engine has no
            evaluation receipt port yet, so this handler reads the receipt before the model call
            and files it after the judgement. A crash between the two writes leaves the evaluation
            stored and the retry reuses it under a fresh receipt rather than rewriting a record.
        """
        scope = _journey_scope(request.scope, ASSESS_ATTEMPT)
        payload = cast("AssessAttemptPayload", request.payload)
        request_hash = payload_content_hash(
            evaluation_request_document(
                scope=scope,
                operation=ASSESS_ATTEMPT,
                attempt_id=payload.attempt_id,
                replay_key=payload.replay_key,
            )
        )
        receipt = self._stores.evaluations.stored_receipt(scope, ASSESS_ATTEMPT, payload.replay_key)
        if receipt is not None:
            if receipt.request_hash != request_hash:
                raise ConflictFailure(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    "this replay key already committed a judgement of another attempt, so nothing "
                    "is judged again; a key names one assessment.",
                    details={"operation": ASSESS_ATTEMPT},
                )
            return self._stored_evaluation(scope, receipt.evaluation_id)
        started_at = self._clock()
        evaluation = assess_attempt(
            scope,
            payload,
            run_id=request.run_id,
            records=self._stores.records,
            lessons=self._stores.lessons,
            attempts=self._stores.attempts,
            gateway=self._gateway,
            clock=self._clock,
            new_evaluation_id=lambda: _mint("evaluation"),
            # The judgement, the suspected observations it mints and the suspicions a `met`
            # aggregate resolves are one transaction, so a judgement never names a row that was
            # never stored (Q-I5-014).
            evaluations=self._stores.evaluations,
            new_observation_id=lambda: _mint("observation"),
        )
        instant = self._clock()
        self._record_evaluation_evidence(scope, evaluation, instant)
        self._stores.evaluations.commit_receipt(
            scope,
            EvaluationReceiptCommit(
                operation=ASSESS_ATTEMPT,
                replay_key=payload.replay_key,
                request_hash=request_hash,
                run_id=request.run_id,
                evaluation_id=evaluation.id,
                started_at=started_at,
                finished_at=self._clock(),
            ),
        )
        return evaluation

    def _record_evaluation_evidence(
        self, scope: Scope, evaluation: Evaluation, instant: datetime
    ) -> None:
        """Mint the evidence and reproject the skill states one judgement supports.

        Args:
            scope: Owner and journey the records are scoped to.
            evaluation: The committed judgement.
            instant: Commit instant from the caller's clock.

        Raises:
            RolewardError: Whatever the evidence policy raises, unchanged, so a projection defect
                fails the assessment rather than leaving evidence unfiled.
        """
        attempt = self._stores.attempts.stored_attempt(scope, evaluation.attempt_id)
        activity = self._activity(scope, attempt.activity_id)
        objectives = tuple(
            self._objective(scope, objective_id) for objective_id in activity.objective_ids
        )
        record_evaluation_evidence(
            records=self._stores.records,
            scope=scope,
            evaluation=evaluation,
            attempt=attempt,
            objectives=objectives,
            projection_scope=DEFAULT_EVIDENCE_SCOPE,
            new_evidence_id=lambda: _mint("evidence"),
            recorded_at=instant,
        )
        for skill_id in _distinct_targets(objectives):
            required = tuple(
                objective.id for objective in objectives if objective.target_id == skill_id
            )
            project_skill_state(
                self._stores.projections,
                scope,
                skill_id=skill_id,
                projection_scope=DEFAULT_EVIDENCE_SCOPE,
                required_objective_ids=required,
                stored_at=instant,
            )

    def _review_evaluation(self, request: OperationRequest) -> StrictModel:
        """Record one learner dispute or correction against one stored judgement.

        Args:
            request: The facade invocation, whose payload is a `ReviewEvaluationPayload`.

        Returns:
            The `ReviewEvaluationResult` the evidence policy built.

        Raises:
            RolewardError: Whatever the review runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, REVIEW_EVALUATION)
        payload = cast("ReviewEvaluationPayload", request.payload)
        result = review_evaluation(
            scope,
            EvaluationReviewRequest(
                replay_key=payload.replay_key,
                evaluation_id=payload.evaluation_id,
                kind=payload.kind,
                rationale=payload.rationale,
                material=payload.material,
                expected_version=0,
            ),
            records=self._stores.records,
            attempts=self._stores.attempts,
            projections=self._stores.projections,
            clock=self._clock,
            new_evidence_id=lambda: _mint("evidence"),
            new_observation_id=lambda: _mint("observation"),
        )
        return cast("StrictModel", result)

    def _get_next_action(self, request: OperationRequest) -> NextActionReport:
        """Fold and cache the one activity the learner should work on next.

        Args:
            request: The facade invocation, whose payload is a `GetNextActionPayload`.

        Returns:
            The recommendation pinned to its plan version and journal watermark.

        Raises:
            RolewardError: Whatever the readiness runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, GET_NEXT_ACTION)
        payload = cast("GetNextActionPayload", request.payload)
        return get_next_action(scope, payload, store=self._stores.readiness, clock=self._clock)

    def _get_readiness(self, request: OperationRequest) -> ReadinessReport:
        """Fold and cache one deterministic readiness report.

        Args:
            request: The facade invocation, whose payload is a `GetReadinessPayload`.

        Returns:
            The readiness report for the requested or active approved plan version.

        Raises:
            RolewardError: Whatever the readiness runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, GET_READINESS)
        payload = cast("GetReadinessPayload", request.payload)
        return get_readiness(scope, payload, store=self._stores.readiness, clock=self._clock)

    # -- Export and deletion ------------------------------------------------------------------

    def _export_journey(self, request: OperationRequest) -> JourneyExport:
        """Render one approved journey and file the note under its plan version.

        Args:
            request: The facade invocation, whose payload is an `ExportJourneyPayload`.

        Returns:
            The rendered `JourneyExport`, which is also what storage now holds.

        Raises:
            NotFoundFailure: If the journey, the plan version or its filed document is not visible
                in the scope.
            RolewardError: Whatever the export runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, EXPORT_JOURNEY)
        payload = cast("ExportJourneyPayload", request.payload)
        plan = self._plan_for_version(scope, payload.plan_version)
        document = self._stores.documents.stored_document(scope, plan.id, plan.version)
        if document is None:
            raise NotFoundFailure()
        export = export_journey(
            document,
            plan,
            clock=self._clock,
            source_manifest=self._source_manifest(scope),
            evidence=self._evidence_records(scope),
            attempts=self._attempt_records(scope),
        )
        self._stores.exports.store_export(scope, export, stored_at=self._clock())
        return export

    def _delete_journey(self, request: OperationRequest) -> DeletionReceipt:
        """Delete one journey, its derived data and its receipt in one transaction.

        Args:
            request: The facade invocation, whose payload is a `DeleteJourneyPayload`.

        Returns:
            The hashed `DeletionReceipt` the transaction wrote.

        Raises:
            RolewardError: Whatever the deletion runtime raises, unchanged.
        """
        scope = _journey_scope(request.scope, DELETE_JOURNEY)
        payload = cast("DeleteJourneyPayload", request.payload)
        return delete_journey(
            scope,
            payload.expected_version,
            store=self._stores.deletions,
            deleted_at=self._clock(),
        )

    # -- Exposure ------------------------------------------------------------------------------

    def _record_exposure(self, request: OperationRequest) -> StrictModel:
        """Record one reading-completion exposure and return the evidence it supports.

        The frozen `RecordExposurePayload` names one objective and the sources or resources seen;
        it has no session, lesson version or kind. That is the reading-completion case its own
        docstring states, so this handler resolves the session working through the activity the
        approved plan schedules for the objective, records one `READING_COMPLETED` exposure against
        the lesson it pins, and returns the completion `Evidence` the exposure establishes.

        The returned record is persisted and can never demonstrate mastery: its method is the
        IDD §5.1 reading/lesson method, whose published ceiling is `familiar`, and it carries no
        rubric, no attempt and no evaluation. The exposure event itself grades nothing: a hint or a
        viewed solution is still recorded by the session surface, not by this payload.

        Args:
            request: The facade invocation, whose payload is a `RecordExposurePayload`.

        Returns:
            The stored completion `Evidence` record.

        Raises:
            NotFoundFailure: If the objective, the approved plan activity or the working session is
                not visible in the scope.
            PermissionFailure: `POLICY_REJECTED` when the objective targets a concept, because the
                frozen result model names a skill and the composition does not invent one.
            RolewardError: Whatever the exposure runtime raises, unchanged.

        Notes:
            The evidence identifier is derived from the exposure event's own UUID under the
            `evidence:` prefix, because the frozen `Evidence` model has no field that points back at
            the exposure event and a fresh identifier on a retry would file a second record for one
            event. A derived value keeps "one exposure, one evidence record" true across a replay
            and across a crash between the two writes.
        """
        scope = _journey_scope(request.scope, RECORD_EXPOSURE)
        payload = cast("RecordExposurePayload", request.payload)
        objective = self._objective(scope, payload.objective_id)
        if not objective.target_id.startswith("skill:"):
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                CONCEPT_EXPOSURE_MESSAGE,
                details={"record_id": objective.id, "field": "target_id"},
            )
        activity = self._activity_for_objective(scope, objective.id)
        session = self._stores.sessions.resumable_session(scope, activity.id)
        if session is None:
            raise NotFoundFailure()
        recorded = record_exposure(
            scope,
            ExposureRequest(
                session_id=session.session.id,
                lesson_version=session.session.lesson_version,
                objective_id=objective.id,
                kind=ExposureKind.READING_COMPLETED,
                replay_key=payload.replay_key,
                source_ids=payload.source_ids,
                resource_ids=payload.resource_ids,
            ),
            lessons=self._stores.lessons,
            exposures=self._stores.sessions,
            clock=self._clock,
            new_event_id=self._mint_event_id,
            new_run_id=self._mint_run_id,
        )
        evidence_id = _evidence_id_of(recorded.stored.event_id)
        stored = self._stored_evidence_or_none(scope, evidence_id)
        if stored is not None:
            return stored
        evidence = Evidence(
            id=evidence_id,
            skill_id=objective.target_id,
            objective_id=objective.id,
            scope=DEFAULT_EVIDENCE_SCOPE,
            method=EvidenceMethod.READING_OR_LESSON_COMPLETION,
            claim_direction=EvidenceClaimDirection.SUPPORTS,
            assistance_level=recorded.stored.payload.assistance,
            source_ids=payload.source_ids,
            resource_ids=payload.resource_ids,
            observed_at=recorded.stored.occurred_at,
        )
        self._stores.records.put(
            scope,
            evidence.id,
            evidence,
            created_at=recorded.stored.occurred_at,
            expected_version=None,
        )
        return evidence

    # -- Read helpers -------------------------------------------------------------------------

    def _engine(self) -> Engine:
        """Return the engine the store set was built over.

        Returns:
            The engine; the catalogue read needs it and the store set holds it from construction.
        """
        return self._stores.engine

    def _require_runner(self) -> OperationRunner:
        """Return the attached durable runner.

        Returns:
            The runner the composition built.

        Raises:
            CompositionError: If no runner was attached, which is a composition defect: a
                generation without a runner would bypass the lease and the attempt cap.
        """
        if self._runner is None:
            raise CompositionError(
                "no operation runner is attached, so a plan generation cannot be leased; build the "
                "runner from the same composition this service was built with"
            )
        return self._runner

    def _fixture_adapter(self) -> PackResearch:
        """Return the configured fixture research adapter.

        Returns:
            The adapter supplied at construction.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when none was configured, because a fixture
                preparation that needs research cannot invent a source.
        """
        if self._fixture_research is None:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                FIXTURE_RESEARCH_MISSING_MESSAGE,
                details={"field": "search_mode"},
            )
        return self._fixture_research

    def _live_adapter(self) -> LivePackResearch:
        """Build or return the live research adapter the configuration selects.

        Returns:
            The adapter over the configured search family and the safe extractor.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when the configured family has no credential, so a
                live run would contact nobody and report a fixture result as live.
        """
        if self._live_research is not None:
            return self._live_research
        provider = build_search_provider(
            self._limits.search_provider.value,
            api_key=self._search_api_key,
            timeout_seconds=self._limits.search_timeout_seconds,
        )
        if provider is None:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                LIVE_RESEARCH_UNAVAILABLE_MESSAGE,
                details={"field": "search_provider"},
            )
        extractor = SafeHtmlExtractor(
            timeout_seconds=float(self._limits.search_timeout_seconds),
            max_source_bytes=self._limits.search_max_source_bytes,
            max_retries=self._limits.search_max_retries,
            allow_brave=self._limits.search_provider is SearchProvider.BRAVE,
        )
        self._live_research = LivePackResearch(
            provider=provider,
            extractor=extractor,
            new_source_id=lambda: _mint("source"),
        )
        return self._live_research

    def _research_budget(self) -> ResearchBudget:
        """Derive one bounded research run's budget from the operator's settings.

        Returns:
            The budget narrowed by `RuntimeLimits`; no value can exceed the published default.
        """
        return ResearchBudget(
            max_queries=min(3, self._limits.search_max_queries_per_run),
            max_fetched_sources=min(5, self._limits.search_max_sources_per_topic),
            max_missing_topics=min(3, self._limits.search_max_queries_per_run),
            max_results_per_query=min(10, self._limits.search_max_results_per_query),
            max_extracted_bytes_per_source=min(
                2 * 1024 * 1024, self._limits.search_max_source_bytes
            ),
            max_fetch_seconds=min(30, self._limits.search_timeout_seconds),
        )

    def _retrieval_budget(self) -> RetrievalBudget:
        """Derive one retrieval's allotments from the operator's ceiling.

        Returns:
            The budget whose passage count is the configured retrieval ceiling.
        """
        return RetrievalBudget(max_passages=self._limits.retrieval_ceiling)

    def _mint_run_id(self) -> RunId:
        """Mint one operation run identifier.

        Returns:
            A lowercase `run:<uuid7>` value, the same authority the facade uses.
        """
        return _mint("run")

    def _mint_event_id(self) -> EventId:
        """Mint one journal event identifier.

        Returns:
            A lowercase `event:<uuid7>` value.
        """
        return _mint("event")

    def _plan(self, scope: Scope, plan_id: PlanId, version: RecordVersion) -> PlanVersion:
        """Read one exact plan version and require it to be a `PlanVersion`.

        Args:
            scope: Owner and journey the plan belongs to.
            plan_id: Identifier to read.
            version: Exact version to read.

        Returns:
            The stored plan version.

        Raises:
            NotFoundFailure: If the version is not visible in the scope.
            InvalidDocumentFailure: If the stored record is not a plan version.
        """
        stored = self._stores.records.read(scope, plan_id, version)
        if not isinstance(stored.payload, PlanVersion):
            raise InvalidDocumentFailure(
                "the stored plan payload is not a PlanVersion",
                record_id=plan_id,
                field="payload",
            )
        return stored.payload

    def _approved_plan(self, scope: Scope, plan_id: PlanId, version: RecordVersion) -> PlanVersion:
        """Read one exact plan version and require it to be approved.

        Args:
            scope: Owner and journey the plan belongs to.
            plan_id: Identifier to read.
            version: Exact version to read.

        Returns:
            The approved plan version.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when the version is still a proposal.
            NotFoundFailure: If the version is not visible in the scope.
        """
        plan = self._plan(scope, plan_id, version)
        if plan.approval_state is not PlanApprovalState.APPROVED:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                f"plan {plan.id} version {plan.version} is not approved, so it cannot serve an "
                "activity until the learner activates it.",
                details={"record_id": plan.id, "field": "approval_state"},
            )
        return plan

    def _plan_for_version(self, scope: Scope, version: RecordVersion | None) -> PlanVersion:
        """Read the requested approved plan version, or the journey's active one.

        Args:
            scope: Owner and journey-scoped authorisation.
            version: Exact approved version, or `None` for the journey's active pointer.

        Returns:
            The approved plan version.

        Raises:
            NotFoundFailure: If the journey holds no active plan, or the requested version is not
                visible.
            InvalidDocumentFailure: If the pointer or the stored plan cannot be decoded.
        """
        if version is None:
            pointer = self._stores.pointers.active_plan(scope)
            if pointer is None:
                raise NotFoundFailure()
            plan = self._plan(scope, pointer[0], pointer[1])
        else:
            plan = self._in_scope_plan(scope, version)
        if plan.approval_state is not PlanApprovalState.APPROVED:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                f"plan {plan.id} version {plan.version} is not approved, so it cannot be read as "
                "the journey's working plan.",
                details={"record_id": plan.id, "field": "approval_state"},
            )
        return plan

    def _in_scope_plan(self, scope: Scope, version: RecordVersion) -> PlanVersion:
        """Find the one current plan version of a journey that carries the requested version.

        Args:
            scope: Owner and journey-scoped authorisation.
            version: Exact version to read.

        Returns:
            The stored plan version.

        Raises:
            NotFoundFailure: If no plan record of the journey carries that version.
            InvalidDocumentFailure: If more than one plan does, or a stored payload is not a plan.
        """
        candidates: list[PlanVersion] = []
        for record in self._stores.records.list(scope, RecordType.PLAN):
            if not isinstance(record.payload, PlanVersion):
                raise InvalidDocumentFailure(
                    "the stored plan payload is not a PlanVersion",
                    record_id=record.record_id,
                    field="payload",
                )
            if record.payload.version == version:
                candidates.append(record.payload)
        if not candidates:
            raise NotFoundFailure()
        if len(candidates) > 1:
            raise InvalidDocumentFailure(
                "more than one plan of this journey carries the requested version, so the read "
                "cannot say which lineage the caller meant.",
                field="version",
            )
        return candidates[0]

    def _activity(self, scope: Scope, activity_id: ActivityId) -> Activity:
        """Read one activity record and require it to be an `Activity`.

        Args:
            scope: Owner and journey the activity belongs to.
            activity_id: Identifier to read.

        Returns:
            The stored activity.

        Raises:
            NotFoundFailure: If the activity is not visible in the scope.
            InvalidDocumentFailure: If the stored payload is not an `Activity`.
        """
        stored = self._stores.records.read(scope, activity_id)
        if not isinstance(stored.payload, Activity):
            raise InvalidDocumentFailure(
                "the stored activity payload is not an Activity",
                record_id=activity_id,
                field="payload",
            )
        return stored.payload

    def _objective(self, scope: Scope, objective_id: ObjectiveId) -> LearningObjective:
        """Read one objective record and require it to be a `LearningObjective`.

        Args:
            scope: Owner and journey the objective belongs to.
            objective_id: Identifier to read.

        Returns:
            The stored objective.

        Raises:
            NotFoundFailure: If the objective is not visible in the scope.
            InvalidDocumentFailure: If the stored payload is not a `LearningObjective`.
        """
        stored = self._stores.records.read(scope, objective_id)
        if not isinstance(stored.payload, LearningObjective):
            raise InvalidDocumentFailure(
                "the stored objective payload is not a LearningObjective",
                record_id=objective_id,
                field="payload",
            )
        return stored.payload

    def _rubric_for_activity(self, scope: Scope, activity_id: ActivityId) -> Rubric | None:
        """Read the frozen rubric of one activity, when one is stored.

        Args:
            scope: Owner and journey the rubric belongs to.
            activity_id: Activity whose rubric is wanted.

        Returns:
            The stored rubric, or `None` when no rubric is frozen for the activity yet.

        Raises:
            InvalidDocumentFailure: If a stored rubric payload is not a `Rubric`.
        """
        for record in self._stores.records.list(scope, RecordType.RUBRIC):
            if not isinstance(record.payload, Rubric):
                raise InvalidDocumentFailure(
                    "the stored rubric payload is not a Rubric",
                    record_id=record.record_id,
                    field="payload",
                )
            if record.payload.activity_id == activity_id:
                return record.payload
        return None

    def _pack(self, scope: Scope, pack_id: PackId, version: RecordVersion) -> LessonSourcePack:
        """Read one exact stored pack version.

        Args:
            scope: Owner and journey the pack belongs to.
            pack_id: Identifier to read.
            version: Exact version to read.

        Returns:
            The stored pack version.

        Raises:
            NotFoundFailure: If the pack or the version is not visible in the scope.
        """
        for pack in self._stores.notebook.packs(scope):
            if pack.id == pack_id and pack.version == version:
                return pack
        raise NotFoundFailure()

    def _activity_for_objective(self, scope: Scope, objective_id: ObjectiveId) -> Activity:
        """Find the approved plan activity that advances one objective.

        Args:
            scope: Owner and journey-scoped authorisation.
            objective_id: Objective the exposure is for.

        Returns:
            The first activity of the active approved plan that names the objective.

        Raises:
            NotFoundFailure: If the journey holds no active plan or no activity names the objective.
        """
        plan = self._plan_for_version(scope, None)
        for week in plan.weeks:
            for activity in week.activities:
                if objective_id in activity.objective_ids:
                    return activity
        raise NotFoundFailure()

    def _stored_evaluation(self, scope: Scope, evaluation_id: EvaluationId) -> Evaluation:
        """Read one stored judgement and require it to be an `Evaluation`.

        Args:
            scope: Owner and journey the judgement belongs to.
            evaluation_id: Identifier to read.

        Returns:
            The stored evaluation.

        Raises:
            NotFoundFailure: If the judgement is not visible in the scope.
            InvalidDocumentFailure: If the stored payload is not an `Evaluation`.
        """
        stored = self._stores.records.read(scope, evaluation_id)
        if not isinstance(stored.payload, Evaluation):
            raise InvalidDocumentFailure(
                "the stored evaluation payload is not an Evaluation",
                record_id=evaluation_id,
                field="payload",
            )
        return stored.payload

    def _stored_evidence_or_none(self, scope: Scope, evidence_id: EvidenceId) -> Evidence | None:
        """Read one stored evidence record, or report that it is absent.

        Args:
            scope: Owner and journey the record belongs to.
            evidence_id: Identifier to read.

        Returns:
            The stored evidence, or `None` when the scope holds no record with that identifier.

        Raises:
            InvalidDocumentFailure: If a stored payload is not an `Evidence` record.
        """
        try:
            stored = self._stores.records.read(scope, evidence_id)
        except NotFoundFailure:
            return None
        if not isinstance(stored.payload, Evidence):
            raise InvalidDocumentFailure(
                "the stored completion evidence is not an Evidence record",
                record_id=evidence_id,
                field="payload",
            )
        return stored.payload

    def _evidence_records(self, scope: Scope) -> tuple[Evidence, ...]:
        """List the journey's current evidence records for the export.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The current evidence records with their verified hashes.

        Raises:
            InvalidDocumentFailure: If a stored evidence payload does not decode.
        """
        records: list[Evidence] = []
        for record in self._stores.records.list(scope, RecordType.EVIDENCE):
            if not isinstance(record.payload, Evidence):
                raise InvalidDocumentFailure(
                    "the stored evidence payload is not an Evidence record",
                    record_id=record.record_id,
                    field="payload",
                )
            records.append(record.payload)
        return tuple(records)

    def _attempt_records(self, scope: Scope) -> tuple[Attempt, ...]:
        """List the journey's current attempts for the export.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The current attempts with their verified hashes.

        Raises:
            InvalidDocumentFailure: If a stored attempt payload does not decode.
        """
        records: list[Attempt] = []
        for record in self._stores.records.list(scope, RecordType.ATTEMPT):
            if not isinstance(record.payload, Attempt):
                raise InvalidDocumentFailure(
                    "the stored attempt payload is not an Attempt record",
                    record_id=record.record_id,
                    field="payload",
                )
            records.append(record.payload)
        return tuple(records)

    def _source_manifest(self, scope: Scope) -> tuple[SourceManifestEntry, ...]:
        """Derive the metadata-only source manifest one export publishes.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            One entry per captured source, naming every pack that selected it. A source no pack
            selected keeps empty `objective_ids`, which the export omits with a warning rather than
            printing a private snapshot's subject.

        Raises:
            InvalidDocumentFailure: If a stored source record does not decode.
        """
        packs = self._stores.notebook.packs(scope)
        entries: list[SourceManifestEntry] = []
        for record in self._stores.lessons.source_records(scope):
            snapshot = record.snapshot
            selecting = tuple(pack for pack in packs if snapshot.id in pack.selected_snapshot_ids)
            entries.append(
                SourceManifestEntry(
                    snapshot_id=snapshot.id,
                    version=snapshot.version,
                    title=snapshot.title,
                    publisher=snapshot.publisher,
                    locator=snapshot.locator,
                    fetched_at=snapshot.fetched_at,
                    access_state=snapshot.access_state,
                    reuse_policy=snapshot.reuse_policy,
                    review=_review_decision(snapshot),
                    pack_ids=tuple(pack.id for pack in selecting),
                    objective_ids=tuple(pack.objective_id for pack in selecting),
                    unresolved_facets=tuple(
                        facet for pack in selecting for facet in pack.unresolved_facets
                    ),
                )
            )
        return tuple(entries)


def _distinct_targets(objectives: Sequence[LearningObjective]) -> tuple[SkillId, ...]:
    """Return the distinct skill targets of a set of objectives.

    Args:
        objectives: Objectives of one activity.

    Returns:
        The skill identifiers, in identifier order. A concept target is not a skill and contributes
        no projection, because a skill state is reported per skill.
    """
    return tuple(
        sorted(
            {
                objective.target_id
                for objective in objectives
                if objective.target_id.startswith("skill:")
            }
        )
    )


def _activity_of(plan: PlanVersion, activity_id: ActivityId) -> Activity:
    """Find one activity in a plan version.

    Args:
        plan: The plan version to search.
        activity_id: Activity the caller named.

    Returns:
        The scheduled activity.

    Raises:
        NotFoundFailure: If the plan schedules no activity with that identifier. A foreign activity
            and an unscheduled one answer identically.
    """
    for week in plan.weeks:
        for activity in week.activities:
            if activity.id == activity_id:
                return activity
    raise NotFoundFailure()


def _review_decision(snapshot: SourceSnapshot) -> SourceEvaluationDecision:
    """Derive the reviewed decision an export manifest states for one snapshot.

    Args:
        snapshot: The captured snapshot the entry describes.

    Returns:
        `REJECTED` for unreadable content, `LIMITED` for metadata-only reuse and `ACCEPTED` for a
        readable, reusable snapshot. This module stores no source evaluation (I3.01 derives one
        during preparation and does not persist it), so the manifest states the decision the
        snapshot's own access and reuse state supports rather than inventing a review.
    """
    if snapshot.access_state is SourceAccessState.UNAVAILABLE:
        return SourceEvaluationDecision.REJECTED
    if snapshot.reuse_policy is not SourceReusePolicy.PERMITTED:
        return SourceEvaluationDecision.LIMITED
    return SourceEvaluationDecision.ACCEPTED


def _evidence_id_of(event_id: EventId) -> EvidenceId:
    """Derive the evidence identifier one exposure event owns.

    Args:
        event_id: `event:<uuid7>` identifier of the committed exposure.

    Returns:
        `evidence:<uuid7>` with the event's own UUID, so one exposure files one evidence record
        across a replay and across a crash between the two writes.

    Raises:
        ValueError: If the event identifier is not its own contract value. That is a composition
            defect, never a stored learner value.
    """
    # `type(...) is not str` rather than `isinstance`: `EventId` is already declared as text, so
    # narrowing it would be a redundant check, while the identity test still refuses a runtime value
    # that is not the contract's own plain string.
    if type(event_id) is not str or not event_id.startswith("event:"):
        raise ValueError("an exposure evidence identifier is derived from one event identifier")
    return f"evidence:{event_id.removeprefix('event:')}"


def build_fixture_research(
    *, scenario_id: str = SEED_CORPUS_SCENARIO, root: Path | None = None
) -> FixturePackResearch:
    """Build the committed fixture research adapter from the reviewed seed corpus.

    Fixture-mode pack preparation needs an adapter that answers from the frozen `i2-i4` objective
    corpus, and no other module may read that corpus into a request. This builder performs the one
    read through the read-only fixture loader and returns the immutable adapter, so the composition
    root supplies it once and every later research run is socket-free and file-free.

    Args:
        scenario_id: Scenario directory name; the committed X.07 seed corpus by default.
        root: Evaluations root to read; `None` for this checkout's `evaluations/`.

    Returns:
        The adapter over every source the corpus packs pin, carrying their exact versions and text.

    Raises:
        CompositionError: If the frozen corpus cannot be verified or read. A fixture preparation
            must answer from the committed corpus, so a broken corpus fails while composing rather
            than fabricating a source or falling back to live search.
    """
    try:
        sources = research_corpus(scenario_id, root=root)
    except FixtureError as error:
        raise CompositionError(
            "the committed fixture research corpus is not the frozen fixture set its manifest "
            "describes, so fixture-mode research cannot answer from it; run `python -m "
            "roleward.dev check-fixtures`"
        ) from error
    return FixturePackResearch(sources=sources)


@dataclass(frozen=True, slots=True)
class BoundI2I4Composition:
    """One composed engine and the service wiring behind its handlers.

    Attributes:
        composition: The engine composition whose registry holds the sixteen handlers.
        services: The service object the handlers belong to; a later card reads its stores for the
            route surfaces.
    """

    composition: EngineComposition
    services: I2I4Services

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return the bound handler mapping.

        Returns:
            The same mapping the composition registered.
        """
        return self.services.handlers


def compose_i2_i4(
    *,
    settings: Settings,
    engine: Engine,
    gateway: ModelGateway,
    clock: Clock,
    new_run_id: Callable[[], RunId],
    fixture_research: PackResearch | None = None,
    i5_handlers: Mapping[str, OperationHandler] = NO_HANDLERS,
    goal_catalog: GoalCatalog | None = None,
    stores: I2I4Stores | None = None,
) -> BoundI2I4Composition:
    """Compose the engine and bind every I2–I4 catalogue operation over the SQLite stores.

    Args:
        settings: Validated settings the limits, search mode and search credential are read from.
        engine: The application's engine; the stores are built over it and it opens no connection
            before the first call.
        gateway: The model gateway this mode serves.
        clock: Injected instant source.
        new_run_id: The facade's run-identifier authority; the service mints its own run identifiers
            through the same UUIDv7 source.
        fixture_research: The committed fixture research adapter supplied explicitly for fixture
            search mode, for example `build_fixture_research()`. It is never built implicitly here:
            a composition without one still refuses a fixture preparation with a typed policy
            failure, so a caller decides where its corpus comes from.
        i5_handlers: Handler per I5 goal-layer catalogue name. They are threaded into the engine
            composition unchanged, so a goal-layer handler — `delete_source` is the first — reaches
            the live facade through this one seam. A partial mapping leaves the remaining I5 entries
            unregistered for their own cards.
        goal_catalog: The reviewed catalogue the supplied I5 handlers were built over. It is
            published on the composition so `CatalogService` and the handlers project the same
            loaded document, and `None` keeps the lazy default of a composition that serves the
            goal layer from a document it loads itself.
        stores: The store set the supplied I5 handlers were built over, or `None` to build one
            here. The application supplies its own set — the two X5.04 protocol members filled with
            the SQL profile and goal adapters — so one adapter set serves both catalogues and a
            handler cannot read a different view of the same database than the mounted surfaces.

    Returns:
        The composed engine and the services behind its handlers. The runner the generation claims
        through is derived from this composition's own policy, so no second configuration layer
        exists.

    Raises:
        CompositionError: If live mode is configured without a gateway, which the composition
            refuses at construction.
    """
    services = I2I4Services(
        stores=I2I4Stores.over(engine, clock=clock) if stores is None else stores,
        gateway=gateway,
        clock=clock,
        limits=RuntimeLimits.from_settings(settings),
        search_api_key=settings.search_api_key
        if settings.search_api_key.get_secret_value()
        else None,
        fixture_research=fixture_research,
    )

    def gateway_factory(
        *, live_model: LiveModelConfig | None, limits: RuntimeLimits
    ) -> ModelGateway:
        """Answer the gateway this composition already serves.

        Args:
            live_model: Provider facts the composition derived; unused, because the caller built the
                gateway before asking this mode to compose over it.
            limits: Secret-free runtime limits; unused for the same reason.

        Returns:
            The gateway passed to `compose_i2_i4`, so the composition and its services share one
            adapter instead of building a second one behind the caller's back.
        """
        del live_model, limits
        return gateway

    composition = EngineComposition(
        settings=settings,
        new_run_id=new_run_id,
        handlers=services.handlers,
        i5_handlers=i5_handlers,
        gateway_factory=gateway_factory,
        goal_catalog=goal_catalog,
    )
    services.attach_runner(
        composition.build_operation_runner(
            repository=services.stores.runs,
            clock=clock,
        )
    )
    return BoundI2I4Composition(composition=composition, services=services)
