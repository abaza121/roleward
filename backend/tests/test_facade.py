"""Facade tests: the entry point, the scope rule, error mapping and the D-06 error model.

These tests prove the seam every later operation uses, against synthetic operations only — no model,
no database and no network:

* `describe_contracts` returns a complete `OperationResult` envelope with the contract version, the
  manifest's contract names, the injected run identifier, no warnings and unknown usage.
* An unregistered operation is a `PermissionFailure` with `POLICY_REJECTED`: never a `KeyError` and
  never an unhandled 500.
* Scope is a required argument that is never read from the payload; a payload carrying `owner_id` or
  `journey_id` is rejected as an unknown field before the handler runs.
* A model-gateway refusal becomes a `ProviderFailure`, while `MissingFixtureError` propagates as the
  defect it is and a domain error from a handler travels unchanged.
* The error model's families, allowlist and no-oracle rule hold, and the store and gateway errors
  are members of those families rather than private copies.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Final, cast

import pytest
from pydantic import ValidationError

from roleward.adapters.llm.scripted import MissingFixtureError
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.schema_manifest import SCHEMA_EXPORTS
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports import store as store_port
from roleward.engine.ports.model_gateway import ModelGatewayError
from roleward.engine.runtime import errors
from roleward.engine.runtime.errors import (
    D06_ERROR_DETAIL_KEYS,
    NOT_FOUND_MESSAGE,
    STALE_VERSION_MESSAGE,
    BudgetFailure,
    ConflictFailure,
    ErrorDetailValue,
    NotFoundFailure,
    PermissionFailure,
    ProviderFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.operation_registry import (
    DESCRIBE_CONTRACTS,
    INTERNAL_OPERATIONS,
    DescribeContractsPayload,
    Operation,
    OperationRegistry,
    OperationRequest,
)

#: Authenticated owner used by every synthetic scope.
OWNER_ID: Final[str] = "owner-fixture-a"

#: A second owner, used to prove the scope argument is what the handler sees.
OTHER_OWNER_ID: Final[str] = "owner-fixture-b"

#: Journey identifier used by the scope and by the payload-smuggling test.
JOURNEY_ID: Final[str] = "journey:0190f3a0-5555-7000-8000-abcdefabcdef"

#: First run identifier the deterministic source mints.
FIRST_RUN_ID: Final[str] = "run:0190f3a0-2222-7000-8000-000000000001"

#: A payload detail value for every D-06 allowlisted key, mirroring ADR-004's table.
D06_DETAIL_EXAMPLES: Final[Mapping[str, ErrorDetailValue]] = {
    "field": "label",
    "record_id": JOURNEY_ID,
    "operation": DESCRIBE_CONTRACTS,
    "expected_version": 2,
    "actual_version": 3,
    "limit": 500,
    "retry_after_seconds": 30,
    "usage": {"input_tokens": 120, "output_tokens": None, "cost": None, "unknown": True},
}

#: One representative code per family, used to build a member of each.
FAMILY_CODES: Final[tuple[tuple[type[RolewardError], ErrorCode], ...]] = (
    (ValidationFailure, ErrorCode.INVALID_DOCUMENT),
    (PermissionFailure, ErrorCode.ACCESS_DENIED),
    (ConflictFailure, ErrorCode.STALE_VERSION),
    (ProviderFailure, ErrorCode.PROVIDER_UNAVAILABLE),
    (BudgetFailure, ErrorCode.BUDGET_EXCEEDED),
)


class SequenceRunIds:
    """Deterministic run-identifier source, standing in for the adapter-backed factory.

    D-04 requires run identifiers to come from an injected authority, so the facade never mints one
    itself. This source counts calls, which is also how a test proves one identifier is minted per
    `execute` call rather than once per facade.
    """

    def __init__(self) -> None:
        """Start the sequence at zero."""
        self.issued: int = 0

    def __call__(self) -> str:
        """Return the next identifier in the sequence.

        Returns:
            A valid `run:<uuid7>` string with a monotonically increasing trailing counter.
        """
        self.issued += 1
        return f"run:0190f3a0-2222-7000-8000-{self.issued:012x}"


class ProbePayload(StrictModel):
    """Synthetic payload with one field, used to prove validation and scope handling.

    Attributes:
        label: Arbitrary text the probe handler echoes back.
    """

    label: str


class ProbeResult(StrictModel):
    """Synthetic result echoing what the probe handler saw.

    Attributes:
        label: Text the handler received in its validated payload.
    """

    label: str


def _scope(owner_id: str = OWNER_ID) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner for the scope.

    Returns:
        The immutable scope, bound to `JOURNEY_ID`.
    """
    return Scope(owner_id=owner_id, journey_id=JOURNEY_ID)


def _facade(
    registry: OperationRegistry = INTERNAL_OPERATIONS,
    new_run_id: Callable[[], str] | None = None,
) -> OperationFacade:
    """Build a facade over a registry and a deterministic run-identifier source.

    Args:
        registry: Operation catalogue to serve; defaults to the internal catalogue.
        new_run_id: Explicit identifier source, or `None` for a fresh `SequenceRunIds`.

    Returns:
        The facade under test.
    """
    return OperationFacade(new_run_id=new_run_id or SequenceRunIds(), registry=registry)


def _recording_registry() -> tuple[OperationRegistry, list[OperationRequest]]:
    """Build a registry whose one probe operation records the requests it receives.

    Returns:
        The registry and the list the handler appends each request to. The list proves both which
        scope the handler saw and whether a rejected payload reached the handler at all.
    """
    seen: list[OperationRequest] = []

    def handler(request: OperationRequest) -> StrictModel:
        """Record the request and echo its validated label.

        Args:
            request: Validated invocation built by the facade.

        Returns:
            A result carrying the label the handler received.

        Raises:
            TypeError: If the facade did not validate the payload with the registered model.
        """
        seen.append(request)
        payload = request.payload
        if not isinstance(payload, ProbePayload):
            raise TypeError("the facade must validate the payload with the registered model")
        return ProbeResult(label=payload.label)

    operation = Operation(
        name="probe_echo",
        payload_model=ProbePayload,
        result_model=ProbeResult,
        handler=handler,
    )
    return OperationRegistry((operation,)), seen


def _raising_registry(error: Exception) -> OperationRegistry:
    """Build a registry whose probe handler raises one fixed error.

    Args:
        error: Error instance the handler raises.

    Returns:
        A registry with a single `probe_echo` operation.
    """

    def handler(request: OperationRequest) -> StrictModel:
        """Raise the configured error instead of returning a result.

        Args:
            request: Validated invocation; unused.

        Raises:
            Exception: The configured error, unchanged.
        """
        raise error

    operation = Operation(
        name="probe_echo",
        payload_model=ProbePayload,
        result_model=ProbeResult,
        handler=handler,
    )
    return OperationRegistry((operation,))


def _defective_registry() -> OperationRegistry:
    """Build a registry whose handler returns a model the result model does not accept.

    Returns:
        A registry with a single `probe_echo` operation whose handler returns `ProbePayload`, which
        is a valid strict model but the wrong one for the registered result model.
    """

    def handler(request: OperationRequest) -> StrictModel:
        """Return the wrong model class, standing in for an engine defect.

        Args:
            request: Validated invocation; unused.

        Returns:
            A payload model where the registered result model was expected.
        """
        return ProbePayload(label="defective")

    operation = Operation(
        name="probe_echo",
        payload_model=ProbePayload,
        result_model=ProbeResult,
        handler=handler,
    )
    return OperationRegistry((operation,))


def test_describe_contracts_returns_a_complete_envelope() -> None:
    """The internal operation reports the contract version and manifest names in one envelope."""
    result = _facade().execute(DESCRIBE_CONTRACTS, _scope(), {}, OperationOptions())

    assert result.operation == DESCRIBE_CONTRACTS
    assert result.run_id == FIRST_RUN_ID
    assert result.status is OperationStatus.COMPLETE
    assert result.warnings == ()
    assert result.refs.source_ids == ()
    assert result.refs.evidence_ids == ()
    assert result.refs.commit is None
    # No model was called, so every usage figure is absent rather than zero.
    assert result.usage.input_tokens is None
    assert result.usage.output_tokens is None
    assert result.usage.cost is None
    assert result.usage.unknown is True
    assert result.result == {
        "schema_version": CONTRACT_SCHEMA_VERSION,
        "contract_schema_version": CONTRACT_SCHEMA_VERSION,
        "exported_models": [target.__name__ for target in SCHEMA_EXPORTS],
    }


def test_each_call_mints_its_own_run_id() -> None:
    """The injected source is consulted once per call, so two envelopes never share a run ID."""
    source = SequenceRunIds()
    facade = _facade(new_run_id=source)

    first = facade.execute(DESCRIBE_CONTRACTS, _scope(), {}, OperationOptions())
    second = facade.execute(DESCRIBE_CONTRACTS, _scope(), {}, OperationOptions())

    assert source.issued == 2
    assert first.run_id == FIRST_RUN_ID
    assert second.run_id != first.run_id


def test_a_payload_may_be_given_as_its_own_model() -> None:
    """A caller holding an already validated payload model is accepted without a second shape."""
    facade = _facade()

    result = facade.execute(
        DESCRIBE_CONTRACTS, _scope(), DescribeContractsPayload(), OperationOptions()
    )

    assert result.status is OperationStatus.COMPLETE


def test_an_unregistered_operation_is_a_policy_rejection() -> None:
    """An unknown operation name is a typed 422-shaped failure, not a KeyError or a 500."""
    facade = _facade()

    with pytest.raises(PermissionFailure) as caught:
        facade.execute("no_such_operation", _scope(), {}, OperationOptions())

    error = caught.value
    assert error.code is ErrorCode.POLICY_REJECTED
    assert not isinstance(error, KeyError)
    assert dict(error.details) == {"operation": "no_such_operation"}
    assert error.retryable is False
    assert "no_such_operation" not in error.message


def test_a_name_that_does_not_look_like_an_operation_is_not_echoed() -> None:
    """The rejection echoes the caller's own name only when it is identifier-shaped."""
    facade = _facade()

    with pytest.raises(PermissionFailure) as caught:
        facade.execute("<script>alert(1)</script>", _scope(), {}, OperationOptions())

    assert caught.value.code is ErrorCode.POLICY_REJECTED
    assert dict(caught.value.details) == {}


def test_scope_is_required_and_has_no_default() -> None:
    """`scope` is a required parameter, so no call can omit it or inherit a default."""
    parameters = inspect.signature(OperationFacade.execute).parameters

    assert "scope" in parameters
    assert parameters["scope"].default is inspect.Parameter.empty
    # `scope` precedes the untrusted inputs, so a caller cannot pass a payload first by accident.
    assert list(parameters).index("scope") < list(parameters).index("payload")
    with pytest.raises(TypeError, match="scope"):
        inspect.signature(OperationFacade.execute).bind(
            object(), operation=DESCRIBE_CONTRACTS, payload={}, options=OperationOptions()
        )


def test_a_payload_cannot_supply_an_owner_or_a_journey() -> None:
    """An owner or journey key in the payload is an unknown field, and the handler never runs."""
    registry, seen = _recording_registry()
    facade = _facade(registry)

    for key, value in (("owner_id", OTHER_OWNER_ID), ("journey_id", JOURNEY_ID)):
        with pytest.raises(ValidationFailure) as caught:
            facade.execute("probe_echo", _scope(), {"label": "ok", key: value}, OperationOptions())
        assert caught.value.code is ErrorCode.INVALID_DOCUMENT
        assert dict(caught.value.details) == {"field": key}

    assert seen == []


def test_the_handler_receives_the_supplied_scope_and_the_validated_payload() -> None:
    """The scope the caller passed is the scope the handler sees, with the payload validated."""
    registry, seen = _recording_registry()
    facade = _facade(registry)
    scope = _scope(OTHER_OWNER_ID)

    facade.execute("probe_echo", scope, {"label": "synthetic"}, OperationOptions())

    assert len(seen) == 1
    request = seen[0]
    assert request.scope is scope
    assert request.scope.owner_id == OTHER_OWNER_ID
    assert request.scope.journey_id == JOURNEY_ID
    assert request.operation == "probe_echo"
    assert request.run_id == FIRST_RUN_ID
    assert type(request.payload) is ProbePayload
    assert request.payload.label == "synthetic"
    assert type(request.options) is OperationOptions


def test_options_are_closed() -> None:
    """An option no operation declares is rejected as an unknown field."""
    facade = _facade()

    with pytest.raises(ValidationFailure) as caught:
        facade.execute(DESCRIBE_CONTRACTS, _scope(), {}, {"offline": True})

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert dict(caught.value.details) == {"field": "offline"}


def test_a_gateway_refusal_becomes_a_provider_failure() -> None:
    """Model output the engine refuses is translated, keeping its code, message and retryability."""
    gateway_error = ModelGatewayError(
        ErrorCode.INVALID_MODEL_OUTPUT,
        "model output for task 'probe' did not satisfy ProbeResult after 2 attempt(s)",
        details={"task": "probe", "attempts": 2, "failure_kind": "schema"},
    )
    facade = _facade(_raising_registry(gateway_error))

    with pytest.raises(ProviderFailure) as caught:
        facade.execute("probe_echo", _scope(), {"label": "ok"}, OperationOptions())

    translated = caught.value
    assert isinstance(translated, RolewardError)
    assert not isinstance(translated, ModelGatewayError)
    assert translated.code is ErrorCode.INVALID_MODEL_OUTPUT
    assert translated.message == gateway_error.message
    assert translated.retryable is False
    # The gateway's own detail keys are not on the D-06 allowlist, so only the operation travels.
    assert dict(translated.details) == {"operation": "probe_echo"}
    assert translated.__cause__ is gateway_error


def test_a_missing_fixture_is_not_treated_as_a_model_failure() -> None:
    """A broken fixture set is a defect in the harness, so it propagates untouched."""
    fixture_error = MissingFixtureError("no response fixture for ('probe', 'v1', 'ProbeResult', 0)")
    facade = _facade(_raising_registry(fixture_error))

    with pytest.raises(MissingFixtureError) as caught:
        facade.execute("probe_echo", _scope(), {"label": "ok"}, OperationOptions())

    assert caught.value is fixture_error
    assert not isinstance(caught.value, ProviderFailure)


def test_a_domain_error_from_the_handler_travels_unchanged() -> None:
    """A typed failure the handler raised is not re-wrapped or re-coded by the facade."""
    not_found = NotFoundFailure()
    facade = _facade(_raising_registry(not_found))

    with pytest.raises(NotFoundFailure) as caught:
        facade.execute("probe_echo", _scope(), {"label": "ok"}, OperationOptions())

    assert caught.value is not_found


def test_a_defective_result_is_not_disguised_as_a_domain_error() -> None:
    """A handler returning the wrong model is an engine defect, so pydantic's error propagates."""
    facade = _facade(_defective_registry())

    with pytest.raises(ValidationError):
        facade.execute("probe_echo", _scope(), {"label": "ok"}, OperationOptions())


def test_a_registry_refuses_a_duplicate_operation_name() -> None:
    """Registering one name twice is a programmer error, not a silent shadowing."""
    operation = Operation(
        name="probe_echo",
        payload_model=ProbePayload,
        result_model=ProbeResult,
        handler=_raising_registry(RuntimeError("unused")).require("probe_echo").handler,
    )

    with pytest.raises(ValueError, match="registered twice"):
        OperationRegistry((operation, operation))


def test_the_internal_catalogue_registers_only_the_contract_operation() -> None:
    """The catalogue is closed and enumerable, which is what makes an unknown name a rejection."""
    assert INTERNAL_OPERATIONS.names() == (DESCRIBE_CONTRACTS,)
    assert DESCRIBE_CONTRACTS in INTERNAL_OPERATIONS
    assert "not_registered" not in INTERNAL_OPERATIONS


# --- D-06 error model -------------------------------------------------------------------------


def test_the_base_error_carries_the_code_message_details_and_retryable() -> None:
    """Every field D-06 names is present on the base class and reachable without parsing text."""
    error = RolewardError(
        ErrorCode.SOURCE_UNAVAILABLE,
        "  The source could not be read.  ",
        details={"record_id": JOURNEY_ID},
        retryable=True,
    )

    assert isinstance(error, Exception)
    assert error.code is ErrorCode.SOURCE_UNAVAILABLE
    assert error.message == "The source could not be read."
    assert str(error) == "The source could not be read."
    assert dict(error.details) == {"record_id": JOURNEY_ID}
    assert error.retryable is True


def test_every_family_is_catchable_without_comparing_codes() -> None:
    """The six families are distinct classes, each a `RolewardError` and not a built-in."""
    failures: tuple[RolewardError, ...] = (
        ValidationFailure(ErrorCode.INVALID_DOCUMENT, "safe text"),
        NotFoundFailure(),
        PermissionFailure(ErrorCode.ACCESS_DENIED, "safe text"),
        ConflictFailure(
            ErrorCode.STALE_VERSION,
            "safe text",
            details={"expected_version": 1, "actual_version": 2},
            retryable=True,
        ),
        ProviderFailure(ErrorCode.PROVIDER_UNAVAILABLE, "safe text", retryable=True),
        BudgetFailure(ErrorCode.BUDGET_EXCEEDED, "safe text", details={"limit": 10}),
    )

    assert len({type(failure) for failure in failures}) == 6
    for failure in failures:
        assert isinstance(failure, RolewardError)
        assert not isinstance(failure, (ValueError, KeyError, AssertionError))
        assert failure.message in str(failure)


def test_every_d06_detail_key_is_accepted() -> None:
    """The allowlist is exactly ADR-004's eight keys, and every one of them validates."""
    assert set(D06_DETAIL_EXAMPLES) == D06_ERROR_DETAIL_KEYS

    for key, value in D06_DETAIL_EXAMPLES.items():
        error = RolewardError(ErrorCode.INVALID_DOCUMENT, "safe text", details={key: value})
        assert dict(error.details) == {key: value}


def test_details_reject_a_key_outside_the_d06_allowlist() -> None:
    """An unallowlisted detail key is a raising-site defect in every family and in the base."""
    with pytest.raises(ValueError, match="not allowlisted"):
        RolewardError(
            ErrorCode.INVALID_DOCUMENT, "safe text", details={"prompt_text": "untrusted text"}
        )

    for family, code in FAMILY_CODES:
        with pytest.raises(ValueError, match="not allowlisted"):
            family(code, "safe text", details={"prompt_text": "untrusted text"})


def test_details_reject_a_value_no_error_may_carry() -> None:
    """A nested structure, a boolean or a negative count is a defect, not an error detail."""
    # `cast` supplies a value of the right static type but the wrong runtime shape: this test exists
    # to prove the constructor's runtime guard, not the type checker's.
    wrong_shape = cast(ErrorDetailValue, ["a"])
    with pytest.raises(ValueError, match="string, an integer or a mapping"):
        RolewardError(ErrorCode.INVALID_DOCUMENT, "safe text", details={"limit": wrong_shape})
    with pytest.raises(ValueError, match="string, an integer or a mapping"):
        RolewardError(ErrorCode.INVALID_DOCUMENT, "safe text", details={"limit": True})
    with pytest.raises(ValueError, match="must not be negative"):
        RolewardError(ErrorCode.INVALID_DOCUMENT, "safe text", details={"limit": -1})
    with pytest.raises(ValueError, match="not allowlisted"):
        RolewardError(
            ErrorCode.INVALID_DOCUMENT, "safe text", details={"usage": {"prompt": "untrusted"}}
        )


def test_an_empty_message_is_a_programmer_error() -> None:
    """A blank message is a defect at the raising site, not a learner-facing failure."""
    with pytest.raises(ValueError, match="non-empty safe message"):
        RolewardError(ErrorCode.INVALID_DOCUMENT, "   ")


def test_not_found_carries_nothing_an_observer_could_use_as_an_oracle() -> None:
    """Two not-found failures are indistinguishable, and the constructor takes no arguments."""
    first = NotFoundFailure()
    second = NotFoundFailure()

    assert type(first) is type(second)
    assert first.code is ErrorCode.NOT_FOUND
    assert str(first) == NOT_FOUND_MESSAGE
    assert str(second) == NOT_FOUND_MESSAGE
    assert dict(first.details) == {}
    assert first.retryable is False
    not_found_arguments = [
        name for name in inspect.signature(NotFoundFailure.__init__).parameters if name != "self"
    ]
    assert not_found_arguments == []


def test_the_port_errors_are_the_runtime_families() -> None:
    """The store and gateway failures are family members, not private copies of the model."""
    assert store_port.NotFoundFailure is NotFoundFailure
    assert issubclass(store_port.ConflictFailure, ConflictFailure)
    assert issubclass(store_port.InvalidDocumentFailure, ValidationFailure)
    assert issubclass(ModelGatewayError, ProviderFailure)

    stale = store_port.ConflictFailure(expected_version=1, actual_version=2)
    assert stale.code is ErrorCode.STALE_VERSION
    assert stale.message == STALE_VERSION_MESSAGE
    assert dict(stale.details) == {"expected_version": 1, "actual_version": 2}
    assert stale.retryable is True

    document = store_port.InvalidDocumentFailure(
        "the stored payload no longer matches its contract model",
        record_id=JOURNEY_ID,
        field="payload",
    )
    assert document.code is ErrorCode.INVALID_DOCUMENT
    assert dict(document.details) == {"field": "payload", "record_id": JOURNEY_ID}
    assert document.retryable is False
    assert "no longer matches" in document.message


def test_the_engine_does_not_know_http_status_codes() -> None:
    """No status mapping or numeric status constant lives in the error model; F1 owns that table."""
    assert not hasattr(errors, "CODE_TO_STATUS")
    numeric_constants = [
        name
        for name, value in vars(errors).items()
        if isinstance(value, int) and not isinstance(value, bool) and not name.startswith("__")
    ]
    assert numeric_constants == []
