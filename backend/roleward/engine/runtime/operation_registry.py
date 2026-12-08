"""The engine's closed operation catalogue and the one internal operation it registers.

Every operation the engine exposes is registered here by name, together with the strict payload
model that validates its input, the strict result model that validates its output and the handler
that does the work. The facade is the only caller: it looks the name up, validates both models and
builds the envelope, so a handler cannot widen the surface, invent an input field or return an
unvalidated result.

Registration is deliberately not open at import time. `INTERNAL_OPERATIONS` is the whole catalogue
this module itself ships, an unregistered name is a policy rejection (never a `KeyError` and never
a 500), and a duplicate name is refused when the registry is built rather than silently shadowing
an earlier operation.

An application composition adds the operations whose handlers need injected collaborators — a
store, a fixture adapter — without editing this module and without a global registry: it builds one
new registry from this catalogue plus its own triples through `OperationRegistry.with_operations`
and gives that instance to its own `OperationFacade`. `INTERNAL_OPERATIONS` therefore stays exactly
what an import of this module provides, which is what keeps the probe usable from a test with no
database and no adapter.

The analysis surface the I1 application composition registers is named here, once, even though the
catalogue above does not hold it. A name is the one thing a handler module, a registry, a route and
a status document all have to agree on, and five of the seven handlers already spell theirs in their
own module. Stating the closed tuple here gives the composition one import to register from and the
tests one place to compare against, so a handler renamed in its own module cannot silently leave an
operation unreachable: `tests/api/test_i1_analysis_service.py` pins each name to the handler's own
constant.

`describe_contracts` is the probe operation that proves the seam: it takes no input, reads the
versioned contract manifest and returns the schema version with the exported contract names. It
performs no I/O, opens no connection, reads no file and calls no gateway; it is pure data read from
`roleward.engine.contracts`, which is also what makes it safe to expose before any model or storage
adapter exists.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final, Literal

from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.schema_manifest import SCHEMA_EXPORTS
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import PermissionFailure

#: Registered name of the read-only contract description operation.
DESCRIBE_CONTRACTS: Final[str] = "describe_contracts"

#: Registered name of the job-requirement extraction operation (Engine Spec §4.2 `analyse_job`).
ANALYSE_JOB: Final[str] = "analyse_job"

#: Registered name of the candidate claim and experience extraction operation.
ANALYSE_CANDIDATE: Final[str] = "analyse_candidate"

#: Registered name of the reviewed-catalog mention resolution operation.
RESOLVE_ENTITY: Final[str] = "resolve_entity"

#: Registered name of the proposed graph-change validation operation.
VALIDATE_GRAPH_CHANGES: Final[str] = "validate_graph_changes"

#: Registered name of the bounded public-topic research operation.
RESEARCH_TOPIC: Final[str] = "research_topic"

#: Registered name of the review-only knowledge extraction operation.
EXTRACT_KNOWLEDGE: Final[str] = "extract_knowledge"

#: Registered name of the deterministic requirement-to-candidate gap operation.
ANALYSE_GAPS: Final[str] = "analyse_gaps"

#: The closed analysis surface an I1 application composition registers, in registration order.
#:
#: The tuple is the analysis half of the catalogue and deliberately excludes `describe_contracts`,
#: which the instance registry already carries from `INTERNAL_OPERATIONS`. It is data, not a second
#: registry: the composition still registers each triple with `Operation`, so the facade stays the
#: only dispatch path and an unregistered name stays a policy rejection.
ANALYSIS_OPERATIONS: Final[tuple[str, ...]] = (
    ANALYSE_JOB,
    ANALYSE_CANDIDATE,
    RESOLVE_ENTITY,
    VALIDATE_GRAPH_CHANGES,
    RESEARCH_TOPIC,
    EXTRACT_KNOWLEDGE,
    ANALYSE_GAPS,
)

#: Safe text an unregistered operation reports. It names no caller-supplied text and no server
#: state: the name the caller asked for travels separately in the allowlisted `operation` detail.
UNREGISTERED_OPERATION_MESSAGE: Final[str] = "The requested operation is not available."

#: Shape a requested name must have before the rejection may echo it back.
#:
#: A registered name is a lowercase identifier, so anything else cannot name an operation and is
#: dropped rather than restated. The rule keeps the detail to identifiers and codes (D-06) even
#: though the value is the caller's own input.
OPERATION_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

#: A handler receives one already-validated request and returns its operation's result model.
#:
#: The facade validated `request.payload` with `Operation.payload_model` before calling, so a
#: handler that reads a field narrows the payload with an `isinstance` check against its own model.
#: Handlers raise `roleward.engine.runtime.errors.RolewardError` subclasses for documented outcomes;
#: the facade owns the envelope, the run identifier and the status.
type OperationHandler = Callable[["OperationRequest"], StrictModel]


@dataclass(frozen=True, slots=True)
class OperationRequest:
    """One validated invocation handed to a handler.

    A plain frozen dataclass, not a contract model: this value never crosses the wire, carries no
    `schema_version` and is never serialised, so it cannot coerce the payload into another model.

    Attributes:
        operation: Registered operation name the caller executed.
        run_id: Envelope run identifier, minted by the injected ID source before the handler runs so
            a handler can record it on an event or a log line.
        scope: Authorisation scope supplied by the runtime as its own argument, never read from the
            payload. A payload carrying an owner or journey field fails validation before arrival.
        payload: The caller's payload already validated by the registered payload model. Its class
            is the operation's own payload model, which is what makes narrowing safe.
        options: The caller's options already validated by the closed
            `roleward.engine.runtime.facade.OperationOptions` model. It has no fields at this
            milestone, so a handler cannot read an option an operation has not declared.
    """

    operation: str
    run_id: RunId
    scope: Scope
    payload: StrictModel
    options: StrictModel


@dataclass(frozen=True, slots=True)
class Operation:
    """One registered operation: its name, its two strict models and its handler.

    Attributes:
        name: Registered operation name; unique within a registry.
        payload_model: Strict model the facade validates the caller's input with. It has no owner or
            journey field, so a scope smuggled into the payload is an unknown field and rejected.
        result_model: Strict model the facade validates the handler's return value with before the
            envelope is built.
        handler: Pure engine function implementing the operation.
    """

    name: str
    payload_model: type[StrictModel]
    result_model: type[StrictModel]
    handler: OperationHandler


class OperationRegistry:
    """Immutable name-to-operation table with one typed, closed rejection path.

    The registry is built once from a frozen tuple, so an operation cannot be added after the
    facade has started serving traffic and two registry instances in one process cannot disagree.
    Looking up an unknown name raises `PermissionFailure` with `POLICY_REJECTED`, which is the D-06
    rejection for a request the operation catalogue refuses: the API maps it to a 422 rather than a
    500, and no caller ever sees a bare `KeyError`.
    """

    def __init__(self, operations: Iterable[Operation]) -> None:
        """Build a registry from a fixed set of operations.

        Args:
            operations: Operations to register; the order is preserved for `names`.

        Raises:
            ValueError: If an operation name is blank or registered twice. Both are programmer
                errors: a duplicate name would silently shadow the earlier operation.
        """
        registered: dict[str, Operation] = {}
        for operation in operations:
            if not operation.name.strip():
                raise ValueError("an operation needs a non-empty registered name")
            if operation.name in registered:
                raise ValueError(f"operation {operation.name!r} is registered twice")
            registered[operation.name] = operation
        self._operations: MappingProxyType[str, Operation] = MappingProxyType(registered)

    def __contains__(self, name: object) -> bool:
        """Report whether a name is registered, without raising.

        Args:
            name: Candidate name; any object is accepted so `in` never raises.

        Returns:
            True when the name is a registered operation.
        """
        return name in self._operations

    def names(self) -> tuple[str, ...]:
        """Return the registered operation names in registration order.

        Returns:
            A tuple of names, suitable for a deterministic catalogue listing.
        """
        return tuple(self._operations)

    def with_operations(self, operations: Iterable[Operation]) -> OperationRegistry:
        """Return a new registry holding this catalogue plus these operations, in order.

        The method is how an application composition registers the operations whose handlers need
        its injected ports (`I1.17`'s intake service is the first). The receiver is unchanged, so
        `INTERNAL_OPERATIONS` remains the catalogue an import of this module provides and a second
        composition cannot widen another caller's surface. Handlers are bound to the composing
        instance, so no global registry and no module-level handler table is involved.

        Args:
            operations: Triples to append after the registered ones; the order is preserved for
                `names`.

        Returns:
            A separate registry. Its names are this catalogue's names followed by the added ones.

        Raises:
            ValueError: If an added operation repeats a name already registered here. A duplicate
                would silently shadow the earlier operation, so it is refused while the registry
                is built rather than when a call happens to reach it.
        """
        return OperationRegistry((*self._operations.values(), *operations))

    def require(self, name: str) -> Operation:
        """Return one registered operation, or raise the typed policy rejection.

        Args:
            name: Registered operation name.

        Returns:
            The registered operation entry.

        Raises:
            PermissionFailure: With `POLICY_REJECTED` when the name is not registered. This is the
                documented outcome for an unknown operation; it is deliberately not a `KeyError`,
                which would surface as an unhandled 500.
        """
        try:
            return self._operations[name]
        except KeyError:
            details = {"operation": name} if OPERATION_NAME_PATTERN.fullmatch(name) else None
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                UNREGISTERED_OPERATION_MESSAGE,
                details=details,
            ) from None


class DescribeContractsPayload(StrictModel):
    """Input of `describe_contracts`: no fields, because the operation reads the manifest only.

    An empty `StrictModel` still rejects unknown fields, so a payload that adds `owner_id`,
    `journey_id` or anything else fails validation before the handler runs. That is the scope rule
    made structural: the operation cannot be told whose data to describe.
    """


class DescribeContractsResult(StrictModel):
    """Output of `describe_contracts`: the contract version and the exported contract names.

    Attributes:
        contract_schema_version: The single wire-contract version this build speaks.
        exported_models: Contract names in `SCHEMA_EXPORTS` order — every model and closed enum the
            committed `schema/v1/` set contains, so a caller can verify it holds the same set.
    """

    contract_schema_version: Literal[1] = CONTRACT_SCHEMA_VERSION
    exported_models: tuple[str, ...]


def describe_contracts(request: OperationRequest) -> DescribeContractsResult:
    """Report the contract schema version and the names in the committed schema manifest.

    The operation is read-only and pure: it reads module data from
    `roleward.engine.contracts.schema_manifest`, opens no connection, reads no fixture, calls no
    gateway and writes nothing, so it can run with no adapter configured at all. It ignores the
    request's scope because the contract set is shared knowledge, identical for every owner.

    Args:
        request: The validated invocation; unused, because the payload carries no input.

    Returns:
        The contract version and the exported contract names in manifest order.
    """
    return DescribeContractsResult(
        contract_schema_version=CONTRACT_SCHEMA_VERSION,
        exported_models=tuple(target.__name__ for target in SCHEMA_EXPORTS),
    )


#: The closed catalogue of internal operations this module registers.
#:
#: An operation whose handler needs injected collaborators is registered by the application
#: composition that owns those collaborators, through `with_operations`; it is not added here,
#: because a module-level handler would need module-level state to reach a store or an adapter.
#: Either way the facade, the API and the tests address an operation by name without a second
#: entry point.
INTERNAL_OPERATIONS: Final[OperationRegistry] = OperationRegistry(
    (
        Operation(
            name=DESCRIBE_CONTRACTS,
            payload_model=DescribeContractsPayload,
            result_model=DescribeContractsResult,
            handler=describe_contracts,
        ),
    )
)
