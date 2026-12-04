"""The engine's single internal entry point: validate, run, wrap, or fail in the D-06 vocabulary.

`roleward.engine.runtime.facade.OperationFacade.execute` is the one seam the API, the developer CLI
and the evaluation harness call. It owns four responsibilities and delegates everything else:

1. **Look up the operation.** An unregistered name is a `PermissionFailure` with `POLICY_REJECTED`,
   never a `KeyError` and never an unhandled 500.
2. **Validate the caller's input.** The payload is validated by the registered payload model and the
   options by `OperationOptions`; both are strict, so a rejected field becomes a `ValidationFailure`
   with `INVALID_DOCUMENT` and an allowlisted `field` detail. A validation message never quotes the
   offending value, because pydantic's own rendering would.
3. **Run the handler.** A handler's documented failures travel as the typed error families:
   `ModelGatewayError` from the model port becomes a `ProviderFailure` keeping its code, message
   and retryability, while `MissingFixtureError` is deliberately *not* caught — a broken fixture
   set is a defect in the test harness, not a model failure a learner should see. Every other
   `RolewardError` propagates unchanged, so no family is flattened into a generic error.
4. **Build the envelope.** The result is validated by the registered result model and rendered into
   `OperationResult` with the injected run identifier, `status="complete"`, no warnings, empty refs
   and unknown usage: the milestone's operations call no model, so reporting zero tokens or a zero
   cost would be a lie (T30).

Scope is an explicit argument, typed `Scope`, with no default and no payload fallback. `execute`
never reads an owner or journey from `payload` or `options`, never validates a *candidate* scope
into existence, and hands the handler the scope it was given. `Scope` has no `from_payload` helper
for the same reason (B1), and every registered payload model is a `StrictModel`, so an `owner_id`
or `journey_id` key in a payload is an unknown field and fails before the handler runs.

Boundary contract: this module imports pydantic, `roleward.engine.contracts`, the model port it
translates and the runtime's own modules. It imports no web framework, no driver, no HTTP client,
no provider SDK and no `roleward.adapters`/`roleward.api`/`roleward.dev` module; the AST boundary
test in `tests/architecture/test_boundaries.py` fails the build if that ever changes. The engine
therefore stays usable from a test with no database and no network, and the API stays replaceable.

The facade raises typed errors rather than returning a `failed` envelope. D-06 keeps exceptions in
the engine and the mapping at the transport boundary, so a failure has one representation on the way
out and the API maps `code` to a status in one table (F1). `status="failed"` stays reserved for a
durable operation run that ended without an authoritative result. A defect — a handler returning a
value its result model refuses — is not a domain outcome, so it propagates and the API's own
catch-all reports `INTERNAL`; `ErrorCode` has no `INTERNAL` member for the engine to raise.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Final

from pydantic import ValidationError

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import (
    OperationPayload,
    OperationRefs,
    OperationResult,
    Usage,
)
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import ModelGatewayError
from roleward.engine.runtime.errors import (
    ErrorDetails,
    ProviderFailure,
    ValidationFailure,
)
from roleward.engine.runtime.operation_registry import (
    INTERNAL_OPERATIONS,
    Operation,
    OperationRegistry,
    OperationRequest,
)

#: Safe text a payload or options rejection carries as its summary. The offending value never
#: appears; the rejected field travels in the allowlisted `field` detail instead.
INVALID_INPUT_MESSAGE: Final[str] = "The operation input does not satisfy its contract."

#: Shape a value must have to appear in an error's `field` detail.
#:
#: A field name is usually schema vocabulary, but an *unknown* field is whatever key the caller
#: sent. Restating a caller's own key is safe in JSON and useful for debugging; restating arbitrary
#: text is not, so a key that does not look like an identifier is dropped rather than echoed
#: (D-06: details carry identifiers and codes only).
SAFE_FIELD_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")


class OperationOptions(StrictModel):
    """Options every operation accepts, closed and empty at this milestone.

    Options are validated like the payload so a caller cannot smuggle a setting an operation does
    not declare. No operation in this milestone takes one, so the model has no fields and the only
    accepted value is `OperationOptions()`; a later operation that needs an option adds a validated
    field here (or registers a richer options model) in its own change. An unknown option is a
    `ValidationFailure` with `INVALID_DOCUMENT`, exactly like an unknown payload field.
    """


class OperationFacade:
    """Validates, runs and wraps one registered operation; never touches storage or transport.

    The facade holds two collaborators, both injected: the registry of available operations and the
    ID source that mints each run identifier. Tests pass a deterministic source, so an envelope is
    reproducible; the API passes the adapter-backed factory. Neither collaborator is optional, so an
    instance cannot silently fall back to a global one.
    """

    def __init__(
        self,
        *,
        new_run_id: Callable[[], RunId],
        registry: OperationRegistry = INTERNAL_OPERATIONS,
    ) -> None:
        """Build a facade over one registry and one run-identifier source.

        Args:
            new_run_id: Callable returning a fresh `run:<uuid7>` identifier for each operation. D-04
                requires IDs to come from an injected authority, so this is never generated here.
            registry: Operation catalogue to serve; defaults to the internal catalogue. A test may
                pass a registry with a probe operation to prove the boundary behaviour.
        """
        self._new_run_id = new_run_id
        self._registry = registry

    def execute(
        self,
        operation: str,
        scope: Scope,
        payload: object,
        options: object,
    ) -> OperationResult:
        """Run one registered operation for one authorisation scope.

        Args:
            operation: Registered operation name; an unknown name is a `PermissionFailure`.
            scope: Authenticated owner and optional journey. It is required, has no default and is
                never read from `payload` or `options`; the handler receives exactly this scope.
            payload: Untrusted caller input, validated by the operation's own payload model. A model
                instance is accepted and must be an instance of that same model.
            options: Untrusted caller options, validated by `OperationOptions`. Typed `object`
                because this method is the boundary that validates it.

        Returns:
            The `OperationResult` envelope: the operation name, the injected run identifier,
            `status="complete"`, the validated result document, no warnings, empty refs and unknown
            usage.

        Raises:
            PermissionFailure: If the operation is not registered (`POLICY_REJECTED`).
            ValidationFailure: If the payload or the options fail their strict model
                (`INVALID_DOCUMENT`), with the rejected field in `details`.
            ProviderFailure: If the handler's model gateway refused model output; the gateway's
                code, message and retryability are preserved.
            RolewardError: Any typed failure the handler raised, unchanged.
            ValidationError: If the handler returned a value its result model refuses. That is a
                defect in the engine, not a learner-facing outcome, so it is not disguised as one.
        """
        entry = self._registry.require(operation)
        checked_payload = _validated_payload(entry, payload)
        checked_options = _validated_options(options)
        run_id = self._new_run_id()
        result = _invoke(entry, run_id, scope, checked_payload, checked_options)
        return OperationResult(
            operation=entry.name,
            run_id=run_id,
            status=OperationStatus.COMPLETE,
            result=_result_document(entry, result),
            warnings=(),
            refs=OperationRefs(source_ids=(), evidence_ids=(), commit=None),
            usage=Usage(unknown=True),
        )


def _field_details(error: ValidationError) -> ErrorDetails | None:
    """Reduce a pydantic validation error to the allowlisted `field` detail.

    Only the first rejected location is reported: the API returns one field summary per failure
    (plan section 6.6), and the full error list is a server-side debugging fact, not wire content.
    The pydantic message itself is never used, because it embeds the offending input value.

    Args:
        error: Validation error raised by a payload, options or result model.

    Returns:
        A one-entry mapping naming the rejected location, or `None` when pydantic reported no
        location or the location is not identifier-shaped and therefore must not be echoed.
    """
    failures = error.errors()
    if not failures:
        return None
    location = ".".join(str(part) for part in failures[0]["loc"])
    if not SAFE_FIELD_PATTERN.fullmatch(location):
        return None
    return {"field": location}


def _validated_payload(entry: Operation, payload: object) -> StrictModel:
    """Validate a caller payload with the registered operation's payload model.

    Args:
        entry: Registered operation whose payload model is authoritative.
        payload: Untrusted caller input, or a model instance of that same class.

    Returns:
        The validated payload model instance.

    Raises:
        ValidationFailure: With `INVALID_DOCUMENT` when the payload does not satisfy the model. The
            message names the operation and the field travels in `details`; no payload value is
            quoted, so a rejected secret never appears in the response.
    """
    try:
        return entry.payload_model.model_validate(payload)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            f"{INVALID_INPUT_MESSAGE} The payload of {entry.name!r} was rejected.",
            details=_field_details(error),
        ) from error


def _validated_options(options: object) -> OperationOptions:
    """Validate caller options with the closed options model.

    Args:
        options: Untrusted caller options, or an `OperationOptions` instance.

    Returns:
        The validated options model instance.

    Raises:
        ValidationFailure: With `INVALID_DOCUMENT` when the options are not the closed, empty shape
            this milestone accepts.
    """
    try:
        return OperationOptions.model_validate(options)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            f"{INVALID_INPUT_MESSAGE} The options were rejected.",
            details=_field_details(error),
        ) from error


def _invoke(
    entry: Operation,
    run_id: RunId,
    scope: Scope,
    payload: StrictModel,
    options: StrictModel,
) -> StrictModel:
    """Call one handler and translate the one port error the facade understands.

    Args:
        entry: Registered operation to run.
        run_id: Run identifier already minted for this call, so the handler can record it.
        scope: Authorisation scope exactly as the caller supplied it.
        payload: Payload already validated by `entry.payload_model`.
        options: Options already validated by `OperationOptions`.

    Returns:
        Whatever the handler returned; it is validated against the result model by the caller.

    Raises:
        ProviderFailure: When the model gateway refused model output, carrying the gateway's code,
            message and retryability and the registered operation name as its detail.
        RolewardError: Any other typed failure the handler raised, unchanged.
        MissingFixtureError: Deliberately not caught. A missing response fixture is a defect in the
            fixture set, not a model failure, and mapping it to a learner-facing error would hide a
            broken test harness.
    """
    try:
        return entry.handler(
            OperationRequest(
                operation=entry.name,
                run_id=run_id,
                scope=scope,
                payload=payload,
                options=options,
            )
        )
    except ModelGatewayError as error:
        # The gateway's own details are not on the D-06 allowlist, so the port's facts stay in the
        # adapter's log line; the wire sees the operation, the code, the safe message and whether
        # the caller may retry.
        raise ProviderFailure(
            error.code,
            error.message,
            details={"operation": entry.name},
            retryable=error.retryable,
        ) from error


def _result_document(entry: Operation, result: StrictModel) -> OperationPayload:
    """Validate one handler result against the registered result model and render it as JSON.

    Args:
        entry: Registered operation whose result model is authoritative.
        result: Value the handler returned.

    Returns:
        The result document the envelope carries, in JSON form so no Python-only type leaks out.

    Raises:
        ValidationError: If the returned value is not an instance of the registered result model.
            That is a defect in the engine, not a learner-facing outcome, so it is not reported as
            `INVALID_DOCUMENT`: it propagates to the API boundary, which logs it and reports
            `INTERNAL`.
    """
    return entry.result_model.model_validate(result).model_dump(mode="json")
