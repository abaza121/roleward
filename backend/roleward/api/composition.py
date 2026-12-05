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
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from types import MappingProxyType
from typing import Final, Protocol

from pydantic import SecretStr

from roleward.api.settings import LlmMode, SearchMode, SearchProvider, Settings
from roleward.api.telemetry import TelemetrySink, build_sink
from roleward.engine.contracts.ids import RunId
from roleward.engine.ports.model_gateway import ModelGateway
from roleward.engine.runtime.facade import OperationFacade
from roleward.engine.runtime.operation_registry import (
    I2_I4_OPERATIONS,
    INTERNAL_OPERATIONS,
    OperationHandler,
    OperationRegistry,
    bind_i2_i4_operations,
)
from roleward.engine.runtime.runner import (
    OperationPolicy,
    OperationRunner,
    OwnerBudget,
    RunRepository,
)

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
        gateway_factory: ModelGatewayFactory | None = None,
    ) -> None:
        """Compose the engine from one validated configuration and its collaborators.

        Args:
            settings: Frozen settings; the only configuration read here.
            new_run_id: Source of `run:<uuid7>` identifiers the facade mints per call. D-04 requires
                an injected authority, so the composition never generates one itself.
            handlers: Handler per I2–I4 catalogue name. A partial mapping is accepted: an entry
                without a handler stays unregistered, and `unbound_operations` names it.
            gateway_factory: Factory for the mode's gateway. It is required in live mode, so a live
                deployment cannot start without an adapter, and optional in fixture mode, where a
                read-only composition may serve no gateway yet.

        Raises:
            CompositionError: If the mode is live and no gateway factory was supplied.
            ValueError: If a handler names an operation no catalogue entry declares. Both are
                startup defects, so they fail while composing rather than on a learner request.
        """
        self._limits: RuntimeLimits = RuntimeLimits.from_settings(settings)
        self._live_model: LiveModelConfig | None = (
            LiveModelConfig.from_settings(settings) if settings.llm_mode is LlmMode.LIVE else None
        )
        if settings.llm_mode is LlmMode.LIVE and gateway_factory is None:
            raise CompositionError(
                "ROLEWARD_LLM_MODE=live needs a model gateway factory; supply the live adapter "
                "factory or use ROLEWARD_LLM_MODE=fixture"
            )
        bound = bind_i2_i4_operations(handlers)
        self._registry: OperationRegistry = INTERNAL_OPERATIONS.with_operations(bound)
        self._facade: OperationFacade = OperationFacade(
            new_run_id=new_run_id, registry=self._registry
        )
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
            The probe first, then the bound I2–I4 entries in catalogue order.
        """
        return self._registry.names()

    def unbound_operations(self) -> tuple[str, ...]:
        """Return the catalogue names this composition has no handler for.

        Returns:
            Names in catalogue order. Each is a `POLICY_REJECTED` until its vertical registers a
            handler; X.10 can assert this is empty before mounting a surface that claims to serve
            them.
        """
        return tuple(name for name in I2_I4_OPERATIONS if name not in self._registry)

    def runner_policy(self, *, budget: OwnerBudget | None = None) -> OperationPolicy:
        """Derive the durable runner's bounded policy from this composition's limits.

        Args:
            budget: Per-owner run ceiling to apply. `None` leaves the owner-wide gate unset until
                X.11 supplies the operation-family ceilings; the attempt cap and lease still
                bound every run.

        Returns:
            The policy whose lease and attempt cap are the two facts X.05 derived from `Settings`.
            No setting is read twice and no new configuration is introduced here.
        """
        return OperationPolicy(
            lease_seconds=self._limits.operation_lease_seconds,
            max_attempts=self._limits.operation_max_attempts,
            budget=budget,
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
            A runner bounded by this composition's lease and attempt cap.
        """
        return OperationRunner(
            repository=repository,
            policy=self.runner_policy(budget=budget),
            clock=clock,
        )
