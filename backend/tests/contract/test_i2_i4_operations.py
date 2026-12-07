"""The I2–I4 operation catalogue, its composition seam, telemetry and settings (card X.05).

These tests pin what four lanes code against before any vertical exists:

* The catalogue is exactly plan §7.3's sixteen operations, in order, each with one strict payload
  model and one strict result model. No payload can name the owner or the journey, no payload can
  mint an identifier, and no provisional model proposal is a result.
* Binding is closed: a handler for a name the catalogue does not declare is refused, an entry
  without a handler stays unregistered, and the facade validates a bound handler's result before it
  becomes an envelope.
* The error vocabulary is the existing closed set: no `ErrorCode` was added for this milestone.
* Telemetry's domain vocabulary has one allowlist row per event and no event can carry content.
* Settings are validated, server-side and defaulted, the live budget cannot exceed the owner's $30
  ledger cap, and no secret is rendered.
* The composition derives the limits, selects the sink and calls the injected gateway factory with
  the live facts in live mode and no factory requirement in fixture mode.

Everything here is synthetic and offline: no database, no provider, no search host and no file the
tests did not write themselves other than the committed `.env.example`.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import SecretStr, ValidationError

from roleward.api.composition import (
    CompositionError,
    EngineComposition,
    LiveModelConfig,
    RuntimeLimits,
)
from roleward.api.settings import (
    MAX_LIVE_BUDGET_USD,
    SETTING_NAMES,
    SearchMode,
    SearchProvider,
    Settings,
    SettingsError,
    load_settings,
)
from roleward.api.telemetry import (
    ALLOWED_FIELDS,
    DOMAIN_EVENTS,
    NullSink,
    TelemetryEvent,
    TelemetryRecord,
    canonical_json,
)
from roleward.engine.contracts.assessment import (
    AssessorProposal,
    EvaluationReviewKind,
    ObservationProposal,
)
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.notebook import TutorProposal
from roleward.engine.contracts.planning import PlanProposal
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import ModelGateway
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.operation_registry import (
    APPROVE_PLAN,
    ASSESS_ATTEMPT,
    DELETE_JOURNEY,
    DESCRIBE_CONTRACTS,
    EXPORT_JOURNEY,
    GENERATE_PLAN,
    GET_NEXT_ACTION,
    GET_READINESS,
    I2_I4_OPERATION_SPECS,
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
    NextActionReport,
    OperationHandler,
    OperationRequest,
    OperationSpec,
    bind_i2_i4_operations,
)

#: Authenticated owner used by every synthetic scope.
OWNER_ID: Final[str] = "owner-fixture-a"

#: Synthetic journey identifier; never a stored row.
JOURNEY_ID: Final[str] = "journey:0190f3a0-5555-7000-8000-abcdefabcdef"

#: Synthetic instance identifiers for the reference fields of the payloads.
PLAN_ID: Final[str] = "plan:0190f3a0-5555-7000-8000-abcdefabcdef"
ACTIVITY_ID: Final[str] = "activity:0190f3a0-5555-7000-8000-abcdefabcdef"
SESSION_ID: Final[str] = "session:0190f3a0-5555-7000-8000-abcdefabcdef"
ATTEMPT_ID: Final[str] = "attempt:0190f3a0-5555-7000-8000-abcdefabcdef"
EVALUATION_ID: Final[str] = "evaluation:0190f3a0-5555-7000-8000-abcdefabcdef"
PACK_ID: Final[str] = "pack:0190f3a0-5555-7000-8000-abcdefabcdef"
SOURCE_ID: Final[str] = "source:0190f3a0-5555-7000-8000-abcdefabcdef"

#: Synthetic canonical identifiers for the shared-vocabulary reference fields.
OBJECTIVE_ID: Final[str] = "objective:api-idempotency"
RUBRIC_ID: Final[str] = "rubric:api-idempotency"

#: A synthetic provider credential used only to prove masking.
SECRET: Final[str] = "sk-live-do-not-expose-0001"

#: A synthetic search credential used only to prove masking and the Brave rule.
SEARCH_SECRET: Final[str] = "brave-search-do-not-expose-0002"

#: One valid payload per catalogue entry, covering every operation with synthetic values.
#:
#: The mapping is the catalogue's executable example: a test validates each payload, and the scope
#: tests reuse it so no payload is checked in a shape its own model would already refuse.
PAYLOAD_EXAMPLES: Final[Mapping[str, Mapping[str, object]]] = {
    GENERATE_PLAN: {"replay_key": "replay-key-0001"},
    APPROVE_PLAN: {
        "replay_key": "replay-key-0002",
        "plan_id": PLAN_ID,
        "plan_version": 1,
        "acknowledge_uncovered": True,
    },
    PREPARE_SOURCE_PACK: {
        "replay_key": "replay-key-0003",
        "plan_id": PLAN_ID,
        "plan_version": 1,
        "activity_id": ACTIVITY_ID,
    },
    SELECT_NOTEBOOK_SOURCES: {
        "replay_key": "replay-key-0004",
        "plan_id": PLAN_ID,
        "plan_version": 1,
        "selected_snapshot_ids": (SOURCE_ID,),
        "reason": "Added the official API guide to the notebook.",
    },
    RETRIEVE_PASSAGES: {
        "activity_id": ACTIVITY_ID,
        "lesson_version": 1,
        "pack": {"pack_id": PACK_ID, "version": 1},
        "query": "idempotency key",
    },
    MATERIALISE_LESSON: {
        "replay_key": "replay-key-0005",
        "activity_id": ACTIVITY_ID,
        "pack": {"pack_id": PACK_ID, "version": 1},
    },
    START_SESSION: {
        "replay_key": "replay-key-0006",
        "activity_id": ACTIVITY_ID,
        "lesson_version": 1,
        "pack": {"pack_id": PACK_ID, "version": 1},
    },
    TUTOR_TURN: {
        "replay_key": "replay-key-0007",
        "session_id": SESSION_ID,
        "expected_turn_index": 1,
        "message": "Why does an idempotency key make a retry safe?",
    },
    SUBMIT_ATTEMPT: {
        "replay_key": "replay-key-0008",
        "activity_id": ACTIVITY_ID,
        "lesson_version": 1,
        "rubric_id": RUBRIC_ID,
        "rubric_version": "rubric/v1",
        "response": (
            "An idempotency key identifies one request so the server reuses the first result "
            "instead of repeating its effect."
        ),
        "assistance": "unassisted",
    },
    ASSESS_ATTEMPT: {"replay_key": "replay-key-0009", "attempt_id": ATTEMPT_ID},
    REVIEW_EVALUATION: {
        "replay_key": "replay-key-0010",
        "evaluation_id": EVALUATION_ID,
        "kind": EvaluationReviewKind.DISPUTE,
        "rationale": "The second criterion cites a paragraph about caching, not idempotency.",
        "material": False,
    },
    GET_NEXT_ACTION: {},
    GET_READINESS: {},
    EXPORT_JOURNEY: {"replay_key": "replay-key-0011"},
    DELETE_JOURNEY: {"expected_version": 1, "confirmed": True},
    RECORD_EXPOSURE: {
        "replay_key": "replay-key-0012",
        "objective_id": OBJECTIVE_ID,
        "source_ids": (SOURCE_ID,),
    },
}

#: A fixed timezone-aware instant, so a telemetry record is reproducible.
OCCURRED_AT: Final[datetime] = datetime(2026, 12, 5, tzinfo=UTC)

#: Models a handler must never be able to commit as a result: every one is a model proposal.
PROPOSAL_MODELS: Final[tuple[type[StrictModel], ...]] = (
    PlanProposal,
    TutorProposal,
    AssessorProposal,
    ObservationProposal,
)

#: Field names no telemetry row may carry, whatever the event: each would be content or identity.
CONTENT_FIELD_NAMES: Final[frozenset[str]] = frozenset(
    {
        "text",
        "message",
        "answer",
        "query",
        "title",
        "rationale",
        "email",
        "owner_id",
        "journey_id",
        "record_id",
        "source_id",
        "session_id",
        "prompt",
        "response",
        "excerpt",
    }
)


class SequenceRunIds:
    """Deterministic run-identifier source, standing in for the application's UUIDv7 factory."""

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self.issued: int = 0

    def __call__(self) -> str:
        """Return the next syntactically valid `run:<uuid7>` identifier.

        Returns:
            A run identifier with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-2222-7000-8000-{self.issued:012x}"


def _scope() -> Scope:
    """Build one synthetic authorisation scope.

    Returns:
        The immutable scope bound to the fixture owner and journey.
    """
    return Scope(owner_id=OWNER_ID, journey_id=JOURNEY_ID)


def _settings(**values: object) -> Settings:
    """Build settings from explicit values only, never from a developer's `.env` file.

    Args:
        **values: Field values to construct the settings with; the environment still applies.

    Returns:
        Validated settings for one test.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def _live_settings() -> Settings:
    """Build a complete live-mode configuration with a synthetic credential.

    Returns:
        Settings that satisfy every live-mode rule, so composition can derive the provider facts.
    """
    return _settings(
        llm_mode="live",
        llm_base_url="https://api-cdn.deploy.com/api/v1",
        llm_model="zai-org/glm-5.3-flash",
        llm_api_key=SECRET,
    )


def _facade(handlers: Mapping[str, OperationHandler]) -> OperationFacade:
    """Build a facade over the probe plus the catalogue entries with a handler.

    Args:
        handlers: Handler per catalogue name to bind.

    Returns:
        A facade with a deterministic run-identifier source.
    """
    registry = INTERNAL_OPERATIONS.with_operations(bind_i2_i4_operations(handlers))
    return OperationFacade(new_run_id=SequenceRunIds(), registry=registry)


def _next_action_handler(request: OperationRequest) -> StrictModel:
    """Return a synthetic next-action result pinned to the fixture plan.

    Args:
        request: Validated invocation; unused.

    Returns:
        A `NextActionReport` with no recommendation, which is a valid result.
    """
    del request
    return NextActionReport(plan_id=PLAN_ID, plan_version=1, watermark=0)


def _clear_roleward_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove every `ROLEWARD_*` setting from the process environment.

    Args:
        monkeypatch: pytest patcher that restores the environment after the test.
    """
    for name in SETTING_NAMES:
        monkeypatch.delenv(name, raising=False)


# --- The catalogue -----------------------------------------------------------------------------


def test_the_catalogue_is_exactly_plan_section_7_3_in_order() -> None:
    """The closed surface is the sixteen operations plan §7.3 froze, once each, in order."""
    assert I2_I4_OPERATIONS == (
        "generate_plan",
        "approve_plan",
        "prepare_source_pack",
        "select_notebook_sources",
        "retrieve_passages",
        "materialise_lesson",
        "start_session",
        "tutor_turn",
        "submit_attempt",
        "assess_attempt",
        "review_evaluation",
        "get_next_action",
        "get_readiness",
        "export_journey",
        "delete_journey",
        "record_exposure",
    )
    assert len(set(I2_I4_OPERATIONS)) == len(I2_I4_OPERATIONS)
    assert tuple(spec.name for spec in I2_I4_OPERATION_SPECS) == I2_I4_OPERATIONS


@pytest.mark.parametrize("spec", I2_I4_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_every_catalogue_entry_has_one_valid_synthetic_payload(spec: OperationSpec) -> None:
    """Each entry's own payload model accepts the catalogue's synthetic example."""
    payload = spec.payload_model.model_validate(PAYLOAD_EXAMPLES[spec.name])

    assert isinstance(payload, spec.payload_model)
    assert payload.schema_version == CONTRACT_SCHEMA_VERSION


@pytest.mark.parametrize("spec", I2_I4_OPERATION_SPECS, ids=lambda spec: spec.name)
def test_a_payload_cannot_name_the_owner_or_the_journey(spec: OperationSpec) -> None:
    """An owner or journey key is an unknown field in every catalogue payload."""
    fields = set(spec.payload_model.model_fields)

    assert "owner_id" not in fields
    assert "journey_id" not in fields
    with pytest.raises(ValidationError):
        spec.payload_model.model_validate(
            {**PAYLOAD_EXAMPLES[spec.name], "owner_id": OWNER_ID, "journey_id": JOURNEY_ID}
        )


def test_no_payload_can_mint_a_record_identifier_or_attempt_ordinal() -> None:
    """Identifiers and ordinals are runtime-owned, so no payload declares one."""
    for spec in I2_I4_OPERATION_SPECS:
        fields = set(spec.payload_model.model_fields)
        assert "id" not in fields
        assert "attempt_number" not in fields


def test_no_provisional_model_proposal_is_a_result_model() -> None:
    """A result names an authoritative record or derived document, never a model proposal."""
    result_models = {spec.result_model for spec in I2_I4_OPERATION_SPECS}

    for proposal in PROPOSAL_MODELS:
        assert proposal not in result_models


def test_tutor_turn_has_one_final_result_model() -> None:
    """`tutor_turn` resolves to the committed turn, not to a proposal or a draft."""
    spec = next(entry for entry in I2_I4_OPERATION_SPECS if entry.name == TUTOR_TURN)

    assert spec.result_model.__name__ == "TutorTurn"
    assert spec.result_model not in PROPOSAL_MODELS
    assert "draft" not in spec.result_model.model_fields


def test_the_error_codes_are_the_existing_closed_set() -> None:
    """Every documented refusal is an existing code, and this card added no `ErrorCode` member."""
    documented = {
        ErrorCode.STALE_VERSION,
        ErrorCode.INVALID_MODEL_OUTPUT,
        ErrorCode.UNKNOWN_REFERENCE,
        ErrorCode.POLICY_REJECTED,
        ErrorCode.BUDGET_EXCEEDED,
        ErrorCode.PROVIDER_UNAVAILABLE,
        ErrorCode.ACCESS_DENIED,
        ErrorCode.NOT_FOUND,
        ErrorCode.INVALID_DOCUMENT,
    }

    assert documented <= set(ErrorCode)
    # The closed vocabulary has sixteen members; a seventeenth would be the v3 this card forbids.
    assert len(ErrorCode) == 16
    assert CONTRACT_SCHEMA_VERSION == 1


# --- Binding and dispatch ----------------------------------------------------------------------


def test_binding_refuses_a_handler_no_catalogue_entry_declares() -> None:
    """A name outside plan §7.3 would widen the surface, so binding refuses it."""
    with pytest.raises(ValueError, match="no I2–I4 catalogue entry"):
        bind_i2_i4_operations({"invent_operation": _next_action_handler})


def test_binding_registers_only_the_entries_with_a_handler() -> None:
    """Partial binding is the visible gap: an entry with no handler stays unregistered."""
    bound = bind_i2_i4_operations(
        {GET_NEXT_ACTION: _next_action_handler, GET_READINESS: _next_action_handler}
    )

    assert tuple(operation.name for operation in bound) == (
        GET_NEXT_ACTION,
        GET_READINESS,
    )


def test_the_facade_validates_a_bound_handler_result_against_its_result_model() -> None:
    """A bound entry runs through the one facade and its result becomes the envelope document."""

    def handler(request: OperationRequest) -> StrictModel:
        """Return the catalogue's next-action result.

        Args:
            request: Validated invocation; unused.

        Returns:
            A synthetic recommendation pinned to the fixture plan.
        """
        del request
        return NextActionReport(plan_id=PLAN_ID, plan_version=1, watermark=4)

    envelope = _facade({GET_NEXT_ACTION: handler}).execute(
        GET_NEXT_ACTION, _scope(), {}, OperationOptions()
    )

    assert envelope.operation == GET_NEXT_ACTION
    assert envelope.status is OperationStatus.COMPLETE
    assert envelope.result is not None
    assert envelope.result["plan_id"] == PLAN_ID
    assert envelope.result["plan_version"] == 1
    assert envelope.result["next_action"] is None


def test_a_provisional_model_proposal_is_not_a_committable_result() -> None:
    """A handler returning a proposal fails result validation, so it cannot commit."""

    def handler(request: OperationRequest) -> StrictModel:
        """Return a model proposal where the committed turn is expected.

        Args:
            request: Validated invocation; unused.

        Returns:
            A proposed answer with no verified citation and no retrieval manifest.
        """
        del request
        return TutorProposal(answer_text="An idempotency key makes a retry safe.")

    with pytest.raises(ValidationError):
        _facade({TUTOR_TURN: handler}).execute(
            TUTOR_TURN, _scope(), PAYLOAD_EXAMPLES[TUTOR_TURN], OperationOptions()
        )


def test_a_payload_cannot_smuggle_the_scope_past_the_facade() -> None:
    """An owner key in a catalogue payload is rejected before the handler runs."""
    seen: list[OperationRequest] = []

    def handler(request: OperationRequest) -> StrictModel:
        """Record the invocation that should never happen.

        Args:
            request: Validated invocation; appended if the facade dispatches.

        Raises:
            AssertionError: Always. A rejected payload reaching the handler is the failure this
                test exists to catch.
        """
        seen.append(request)
        raise AssertionError("a rejected payload must not reach the handler")

    facade = _facade({DELETE_JOURNEY: handler})
    payload = {**PAYLOAD_EXAMPLES[DELETE_JOURNEY], "owner_id": OWNER_ID}

    with pytest.raises(ValidationFailure) as caught:
        facade.execute(DELETE_JOURNEY, _scope(), payload, OperationOptions())

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details) == {"field": "owner_id"}
    assert seen == []


def test_the_composed_registry_still_carries_the_probe_operation() -> None:
    """Binding the catalogue extends the internal registry instead of replacing it."""
    registry = INTERNAL_OPERATIONS.with_operations(bind_i2_i4_operations({}))

    assert registry.names() == (DESCRIBE_CONTRACTS,)
    assert I2_I4_OPERATIONS[0] not in registry


# --- Telemetry ---------------------------------------------------------------------------------


def test_the_domain_vocabulary_covers_every_i2_i4_committing_action() -> None:
    """Each operation that commits a record or a budget refusal has one closed domain event."""
    expected = {
        TelemetryEvent.PLAN_GENERATED,
        TelemetryEvent.PLAN_APPROVED,
        TelemetryEvent.SOURCE_PACK_PREPARED,
        TelemetryEvent.NOTEBOOK_SOURCES_SELECTED,
        TelemetryEvent.RETRIEVAL_COMPLETED,
        TelemetryEvent.LESSON_MATERIALISED,
        TelemetryEvent.STUDY_SESSION_STARTED,
        TelemetryEvent.TUTOR_TURN_COMMITTED,
        TelemetryEvent.ATTEMPT_SUBMITTED,
        TelemetryEvent.ATTEMPT_ASSESSED,
        TelemetryEvent.EVALUATION_REVIEWED,
        TelemetryEvent.EXPOSURE_RECORDED,
        TelemetryEvent.JOURNEY_EXPORTED,
        TelemetryEvent.JOURNEY_DELETED,
        TelemetryEvent.BUDGET_REFUSED,
    }

    assert expected <= set(TelemetryEvent)
    assert expected <= DOMAIN_EVENTS


def test_no_event_row_allows_a_content_or_identity_field() -> None:
    """The closed allowlist never admits text, an excerpt or an owner/journey identifier."""
    for event, allowed in ALLOWED_FIELDS.items():
        assert allowed.isdisjoint(CONTENT_FIELD_NAMES), event


def test_an_operation_event_carries_only_its_route_status_and_name() -> None:
    """A committing operation event adds no count; only retrieval does."""
    assert ALLOWED_FIELDS[TelemetryEvent.PLAN_GENERATED] == {
        "route",
        "status_code",
        "operation",
    }
    assert ALLOWED_FIELDS[TelemetryEvent.RETRIEVAL_COMPLETED] == {
        "route",
        "status_code",
        "operation",
        "count",
    }
    assert ALLOWED_FIELDS[TelemetryEvent.BUDGET_REFUSED] == {
        "route",
        "status_code",
        "operation",
        "error_code",
    }


def test_a_record_refuses_a_fact_its_event_does_not_carry() -> None:
    """Telemetry validates the event's row, so an over-carrying record never sinks."""
    with pytest.raises(ValidationError):
        TelemetryRecord(
            event=TelemetryEvent.PLAN_GENERATED,
            occurred_at=OCCURRED_AT,
            request_id="request-fixture-1",
            route="/api/v1/journeys/{journey_id}/plan",
            status_code=201,
            operation=GENERATE_PLAN,
            count=4,
        )


def test_a_record_refuses_an_operation_name_that_is_not_an_identifier() -> None:
    """An operation name is server vocabulary under the catalogue grammar, never caller text."""
    with pytest.raises(ValidationError):
        TelemetryRecord(
            event=TelemetryEvent.PLAN_GENERATED,
            occurred_at=OCCURRED_AT,
            request_id="request-fixture-1",
            route="/api/v1/journeys/{journey_id}/plan",
            status_code=201,
            operation="Generate Plan ../etc",
        )


def test_a_retrieval_event_counts_its_passages_without_content() -> None:
    """The one counted operation event stores a bounded integer and no passage text."""
    record = TelemetryRecord(
        event=TelemetryEvent.RETRIEVAL_COMPLETED,
        occurred_at=OCCURRED_AT,
        request_id="request-fixture-1",
        route="/api/v1/journeys/{journey_id}/notebook/passages",
        status_code=200,
        operation=RETRIEVE_PASSAGES,
        count=7,
    )

    assert '"count":7' in canonical_json(record)
    assert '"operation":"retrieve_passages"' in canonical_json(record)


# --- Settings ----------------------------------------------------------------------------------


def test_the_runtime_defaults_are_the_documented_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lease, attempt cap, retrieval ceiling, ceilings, budget and D-24's caps default safely."""
    _clear_roleward_environment(monkeypatch)

    settings = _settings()

    assert settings.operation_lease_seconds == 300
    assert settings.operation_max_attempts == 3
    assert settings.retrieval_ceiling == 12
    assert settings.owner_plan_generation_limit == 10
    assert settings.owner_research_run_limit == 20
    assert settings.owner_tutor_turn_limit == 200
    assert settings.owner_export_limit == 20
    assert settings.live_budget_usd == MAX_LIVE_BUDGET_USD
    assert settings.search_mode is SearchMode.FIXTURE
    assert settings.search_provider is SearchProvider.FREE
    assert settings.search_api_key.get_secret_value() == ""
    assert settings.search_timeout_seconds == 30
    assert settings.search_max_queries_per_run == 9
    assert settings.search_max_results_per_query == 10
    assert settings.search_max_sources_per_topic == 5
    assert settings.search_max_source_bytes == 2 * 1024 * 1024
    assert settings.search_max_retries == 1


def test_every_new_setting_is_read_through_the_roleward_prefix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Each documented variable maps to one field; no module reads the environment itself."""
    _clear_roleward_environment(monkeypatch)
    monkeypatch.setenv("ROLEWARD_OPERATION_LEASE_SECONDS", "120")
    monkeypatch.setenv("ROLEWARD_OPERATION_MAX_ATTEMPTS", "4")
    monkeypatch.setenv("ROLEWARD_RETRIEVAL_CEILING", "6")
    monkeypatch.setenv("ROLEWARD_OWNER_PLAN_GENERATION_LIMIT", "3")
    monkeypatch.setenv("ROLEWARD_OWNER_RESEARCH_RUN_LIMIT", "4")
    monkeypatch.setenv("ROLEWARD_OWNER_TUTOR_TURN_LIMIT", "5")
    monkeypatch.setenv("ROLEWARD_OWNER_EXPORT_LIMIT", "6")
    monkeypatch.setenv("ROLEWARD_LIVE_BUDGET_USD", "12.5")
    monkeypatch.setenv("ROLEWARD_SEARCH_MODE", "live")
    monkeypatch.setenv("ROLEWARD_SEARCH_PROVIDER", "free")
    monkeypatch.setenv("ROLEWARD_SEARCH_API_KEY", SEARCH_SECRET)
    monkeypatch.setenv("ROLEWARD_SEARCH_TIMEOUT_SECONDS", "20")
    monkeypatch.setenv("ROLEWARD_SEARCH_MAX_QUERIES_PER_RUN", "4")
    monkeypatch.setenv("ROLEWARD_SEARCH_MAX_RESULTS_PER_QUERY", "5")
    monkeypatch.setenv("ROLEWARD_SEARCH_MAX_SOURCES_PER_TOPIC", "3")
    monkeypatch.setenv("ROLEWARD_SEARCH_MAX_SOURCE_BYTES", "1024")
    monkeypatch.setenv("ROLEWARD_SEARCH_MAX_RETRIES", "0")

    settings = _settings()

    assert settings.operation_lease_seconds == 120
    assert settings.operation_max_attempts == 4
    assert settings.retrieval_ceiling == 6
    assert settings.owner_plan_generation_limit == 3
    assert settings.owner_research_run_limit == 4
    assert settings.owner_tutor_turn_limit == 5
    assert settings.owner_export_limit == 6
    assert settings.live_budget_micro_usd == 12_500_000
    assert settings.search_mode is SearchMode.LIVE
    assert settings.search_provider is SearchProvider.FREE
    assert settings.search_api_key.get_secret_value() == SEARCH_SECRET
    assert settings.search_timeout_seconds == 20
    assert settings.search_max_queries_per_run == 4
    assert settings.search_max_results_per_query == 5
    assert settings.search_max_sources_per_topic == 3
    assert settings.search_max_source_bytes == 1024
    assert settings.search_max_retries == 0


def test_the_live_budget_cannot_exceed_the_thirty_dollar_ledger_cap() -> None:
    """The setting may lower the owner's $30 budget but never raise it."""
    with pytest.raises(ValidationError):
        _settings(live_budget_usd="30.01")
    with pytest.raises(ValidationError):
        _settings(live_budget_usd="0")


def test_the_live_budget_failure_names_the_setting_and_not_the_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A startup failure from the environment is reduced to the setting name."""
    _clear_roleward_environment(monkeypatch)
    monkeypatch.setenv("ROLEWARD_LIVE_BUDGET_USD", "31.5")

    with pytest.raises(SettingsError) as raised:
        load_settings(env_file=None)

    message = str(raised.value)
    assert "ROLEWARD_LIVE_BUDGET_USD" in message
    assert "31.5" not in message


def test_the_ledger_cap_and_the_budget_convert_exactly_to_micro_usd() -> None:
    """$30 is 30,000,000 micro-USD, and the two figures are distinct fields."""
    settings = _settings(live_budget_usd="7.25")

    assert settings.live_budget_micro_usd == 7_250_000
    assert settings.live_ledger_cap_micro_usd == 30_000_000
    assert settings.live_ledger_cap_micro_usd == MAX_LIVE_BUDGET_USD * 1_000_000


def test_a_live_brave_search_needs_a_key_and_names_the_missing_setting() -> None:
    """Free live search needs no key; live Brave search without one fails fast and safely."""
    free = _settings(search_mode="live", search_provider="free")
    assert free.search_api_key.get_secret_value() == ""

    with pytest.raises(SettingsError) as raised:
        _settings(search_mode="live", search_provider="brave")

    message = str(raised.value)
    assert "ROLEWARD_SEARCH_API_KEY" in message
    assert "ROLEWARD_SEARCH_PROVIDER=free" in message

    brave = _settings(
        search_mode="live",
        search_provider="brave",
        search_api_key=SEARCH_SECRET,
    )
    assert brave.search_provider is SearchProvider.BRAVE


def test_the_search_key_and_the_provider_key_are_masked_by_every_rendering() -> None:
    """Neither credential appears in `repr`, `str` or JSON, whatever the mode."""
    settings = _settings(
        llm_api_key=SECRET,
        search_api_key=SEARCH_SECRET,
    )

    assert SECRET not in repr(settings)
    assert SEARCH_SECRET not in repr(settings)
    assert SECRET not in settings.model_dump_json()
    assert SEARCH_SECRET not in settings.model_dump_json()
    assert settings.model_dump(mode="json")["search_api_key"] == "**********"
    assert settings.search_api_key == SecretStr(SEARCH_SECRET)


#: Compose interpolation variables `.env.example` documents beside the application settings.
#:
#: `deploy/compose.yaml` reads these three from the shell or a gitignored `deploy/.env`; they are
#: not `Settings` fields and the application never reads them, so the drift check names them
#: explicitly instead of pretending they belong to `SETTING_NAMES`. Adding a fourth is a reviewed
#: change to this set and to the compose file together.
DEPLOYMENT_VARIABLES: Final[frozenset[str]] = frozenset(
    {
        "ROLEWARD_DEPLOY_DB_PATH",
        "ROLEWARD_DEPLOY_API_PORT",
        "ROLEWARD_DEPLOY_WEB_PORT",
    }
)


def test_the_environment_example_documents_every_setting_and_no_other() -> None:
    """`.env.example` carries names and safe defaults only, and drifts with the settings module."""
    example = Path(__file__).resolve().parents[3] / ".env.example"
    content = example.read_text(encoding="utf-8")
    lines = [line for line in content.splitlines() if line and not line.startswith("#")]
    documented = dict(line.split("=", 1) for line in lines)

    assert set(documented) == set(SETTING_NAMES) | DEPLOYMENT_VARIABLES
    # The two sets are disjoint: a deployment variable that collided with a setting name would be
    # read by the application under one meaning and by compose under another.
    assert not DEPLOYMENT_VARIABLES & set(SETTING_NAMES)
    # Names and safe defaults only: the credential slots stay empty, so a copied template never
    # carries a value a later command could mistake for a real key.
    assert documented["ROLEWARD_LLM_API_KEY"] == ""
    assert documented["ROLEWARD_SEARCH_API_KEY"] == ""
    assert SECRET not in content
    assert SEARCH_SECRET not in content


def test_the_compose_file_interpolates_only_the_documented_deployment_variables() -> None:
    """The three names `.env.example` documents are exactly the ones compose reads."""
    compose = Path(__file__).resolve().parents[3] / "deploy" / "compose.yaml"
    pattern = re.compile(r"\$\{(ROLEWARD_DEPLOY_[A-Z0-9_]+)")
    interpolated = set(pattern.findall(compose.read_text(encoding="utf-8")))

    assert interpolated == set(DEPLOYMENT_VARIABLES)


# --- Composition -------------------------------------------------------------------------------


def test_an_empty_composition_serves_the_probe_and_names_the_gap() -> None:
    """With no handlers the composition registers the probe and reports every unbound entry."""
    composition = EngineComposition(settings=_settings(), new_run_id=SequenceRunIds())

    assert composition.operation_names() == (DESCRIBE_CONTRACTS,)
    assert composition.unbound_operations() == (*I2_I4_OPERATIONS, *I5_OPERATIONS)
    assert composition.live_model is None


def test_a_composition_binds_the_handlers_it_is_given_and_leaves_the_rest_unbound() -> None:
    """The registry carries exactly the bound handlers; every other entry stays a rejection."""
    composition = EngineComposition(
        settings=_settings(),
        new_run_id=SequenceRunIds(),
        handlers={GET_NEXT_ACTION: _next_action_handler},
    )

    assert composition.operation_names() == (DESCRIBE_CONTRACTS, GET_NEXT_ACTION)
    assert GET_NEXT_ACTION not in composition.unbound_operations()
    assert set(composition.unbound_operations()) == (
        set(I2_I4_OPERATIONS) - {GET_NEXT_ACTION}
    ) | set(I5_OPERATIONS)


def test_live_mode_without_a_gateway_factory_is_refused_at_composition_time() -> None:
    """A live deployment cannot start without an adapter, and the message never echoes the key."""
    with pytest.raises(CompositionError) as raised:
        EngineComposition(settings=_live_settings(), new_run_id=SequenceRunIds())

    message = str(raised.value)
    assert "ROLEWARD_LLM_MODE" in message
    assert SECRET not in message


def test_the_gateway_factory_receives_the_live_facts_and_the_limits() -> None:
    """Live mode passes one `LiveModelConfig` with the masked key and the derived limits."""
    calls: list[tuple[LiveModelConfig | None, RuntimeLimits]] = []
    sentinel = object()

    def factory(*, live_model: LiveModelConfig | None, limits: RuntimeLimits) -> ModelGateway:
        """Record the facts the composition supplies.

        Args:
            live_model: Provider facts; must be present in live mode.
            limits: Secret-free runtime limits.

        Returns:
            A sentinel cast to the gateway protocol; this test never calls a model.
        """
        calls.append((live_model, limits))
        return cast(ModelGateway, sentinel)

    composition = EngineComposition(
        settings=_live_settings(),
        new_run_id=SequenceRunIds(),
        gateway_factory=factory,
    )

    assert composition.gateway is sentinel
    assert len(calls) == 1
    live_model, limits = calls[0]
    assert live_model is not None
    assert live_model.base_url == "https://api-cdn.deploy.com/api/v1"
    assert live_model.model == "zai-org/glm-5.3-flash"
    assert live_model.api_key.get_secret_value() == SECRET
    assert SECRET not in repr(live_model)
    assert live_model.budget_micro_usd == 30_000_000
    assert live_model.ledger_cap_micro_usd == 30_000_000
    assert limits.operation_lease_seconds == 300
    assert limits.search_mode is SearchMode.FIXTURE


def test_fixture_mode_passes_no_live_facts_and_needs_no_factory() -> None:
    """The fixture composition may serve no gateway; asking for one is a deployment defect."""
    composition = EngineComposition(settings=_settings(), new_run_id=SequenceRunIds())

    with pytest.raises(CompositionError):
        _ = composition.gateway

    calls: list[LiveModelConfig | None] = []

    def factory(*, live_model: LiveModelConfig | None, limits: RuntimeLimits) -> ModelGateway:
        """Record the fixture mode's provider facts.

        Args:
            live_model: Must be `None` in fixture mode.
            limits: Secret-free runtime limits; unused here.

        Returns:
            A sentinel cast to the gateway protocol.
        """
        del limits
        calls.append(live_model)
        return cast(ModelGateway, object())

    EngineComposition(
        settings=_settings(),
        new_run_id=SequenceRunIds(),
        gateway_factory=factory,
    )

    assert calls == [None]


def test_the_composition_derives_the_runtime_limits_from_settings() -> None:
    """The limits object is a frozen, secret-free view of the numeric settings."""
    limits = RuntimeLimits.from_settings(
        _settings(
            operation_lease_seconds=120,
            operation_max_attempts=4,
            retrieval_ceiling=6,
            owner_plan_generation_limit=3,
            owner_research_run_limit=4,
            owner_tutor_turn_limit=5,
            owner_export_limit=6,
            live_budget_usd="9.5",
        )
    )

    assert limits.operation_lease_seconds == 120
    assert limits.operation_max_attempts == 4
    assert limits.retrieval_ceiling == 6
    assert limits.owner_plan_generation_limit == 3
    assert limits.owner_research_run_limit == 4
    assert limits.owner_tutor_turn_limit == 5
    assert limits.owner_export_limit == 6
    assert limits.live_budget_micro_usd == 9_500_000
    assert limits.live_ledger_cap_micro_usd == 30_000_000
    assert SECRET not in repr(limits)


def test_the_composition_selects_the_configured_telemetry_sink_without_creating_it(
    tmp_path: Path,
) -> None:
    """`off` is inert; `local` defers the directory and the file until the first event."""
    storage = tmp_path / "private"
    off = EngineComposition(settings=_settings(), new_run_id=SequenceRunIds())
    local = EngineComposition(
        settings=_settings(storage_path=storage, telemetry_mode="local"),
        new_run_id=SequenceRunIds(),
    )

    assert isinstance(off.telemetry_sink, NullSink)
    assert not storage.exists()
    assert local.telemetry_sink is not None
    assert not storage.exists()
