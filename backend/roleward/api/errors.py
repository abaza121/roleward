"""The API's failure envelope and its one error-code to HTTP mapping.

Plan section 6.6 and ADR-004 (D-06) put the transport mapping at the boundary: the engine raises
`RolewardError` with a closed `ErrorCode`, and this module is the only place that turns a code into
an HTTP status and a retryability flag. `CODE_TO_STATUS` holds exactly one mapping per enum member,
and `tests/api/test_error_mapping.py` iterates `ErrorCode` so a code added without a row fails the
build instead of surfacing as an unhandled 500.

**The failure envelope.** The success envelope
(`roleward.engine.contracts.envelope.OperationResult`, Engine Spec section 4.1) has no error
member, so a failed HTTP request has its own stable, strict shape. It is deliberately minimal:
a transport failure has no engine run, operation name, refs or usage to report::

    {
      "status": "failed",
      "result": {
        "code": "NOT_FOUND",
        "message": "The requested record is not available.",
        "details": {},
        "retryable": false,
        "schema_version": 1
      },
      "schema_version": 1
    }

`FailureEnvelope` fixes that shape and `OperationFailure` validates the `result` payload. F2 exports
both through OpenAPI and the browser client recognises a failure by `status`, so adding or renaming
a member is a contract change. `details` is always an object (empty when there is nothing safe to
say) and its keys are the engine's D-06 allowlist:

    field, record_id, operation, expected_version, actual_version,
    limit, retry_after_seconds, usage

**Retryability.** The table's `retryable` is the per-code floor from plan section 6.6. A raising
site may widen it for one failure — a `ConflictFailure` that asks the caller to reload, for example
— so the wire value is `table.retryable or error.retryable`. It is never narrowed: a code the plan
marks transient is always reported retryable.

**One additive code.** H1 adds `UNAUTHENTICATED` (401) beside the D-06 set rather than reusing
`ACCESS_DENIED`, because "no session" and "this session may not" are different answers a client acts
on differently. Adding a member is additive, like F1's `INTERNAL`; renaming or removing one is a
contract version bump. A 401 is also the only status here that carries `WWW-Authenticate`, which
names the one scheme this API accepts. A 429 is the only status that carries `Retry-After`: the
failure's allowlisted `retry_after_seconds` detail is echoed as the header, so a client or a proxy
that never reads the body still learns how long to wait, and the body keeps the same value.

**Two transport codes.** CP9 (owner decision 2026-12-05, recorded in `docs/decisions/index.md`)
adds `PAYLOAD_TOO_LARGE` (413) and `UNSUPPORTED_MEDIA_TYPE` (415) so the input boundary's body gates
have the same one-code-one-status rule as every other refusal. `INVALID_DOCUMENT` keeps its single
422 row and its meaning: a document whose content is malformed or unsupported. These two codes
describe the *request*, not the document — a body past its byte cap, or one declared as a media type
the route does not read — and their safe message names the rule and the limit or expected type, so
the allowlisted `details` stay `field` and `limit` exactly as D-06 lists them. Both are final rather
than retryable: the same bytes cannot succeed unchanged. The input routes raise them through
`ValidationFailure` and render them here, so a 413/415 is built by the same function as every other
failure, with the same correlation header, security headers and typed-code telemetry, and no
route-local envelope copy remains.

**Safe text.** A `RolewardError` message is safe by construction (B5); a request-validation failure
is reduced to an identifier-shaped `field` detail and never echoes the submitted value, which may
be a secret or another actor's content. An unhandled exception is logged with its traceback
server-side and answered with `INTERNAL`, a generic message, no details and a 500; the traceback
never reaches the client. Details are never logged with the request body, and the access log is
owned by the middleware module.

**The typed code is what leaves this module's boundary.** `failure_response` records the code it is
about to render on the request state, and the request middleware copies it into that request's one
telemetry event. Only the closed code travels: the message, the details, the rejected values and the
traceback stay in the response and the logs, so a failure record says *which* failure happened and
nothing about what it touched.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from types import MappingProxyType
from typing import Annotated, Final, Literal, TypedDict, cast

from fastapi import FastAPI
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from pydantic import StringConstraints
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from roleward.api.middleware import (
    LOGGED_METHOD_MAX_LENGTH,
    LOGGED_PATH_MAX_LENGTH,
    REQUEST_ID_HEADER,
    apply_security_headers,
    ensure_request_id,
    sanitise_log_text,
)
from roleward.api.telemetry import record_error_code
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.runtime.errors import (
    ErrorDetails,
    ErrorDetailValue,
    NotFoundFailure,
    RolewardError,
    ValidationFailure,
)
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN

#: Generic text an unhandled failure returns. It names no internal detail, no exception text and no
#: server state, so a client cannot learn anything from a 500 body (D-06 rule 6).
INTERNAL_MESSAGE: Final[str] = "An unexpected error occurred; the request was not completed."

#: Safe text a rejected request body, path or query carries. The rejected field travels in
#: `details`; the submitted value never does.
INVALID_REQUEST_MESSAGE: Final[str] = "The request does not satisfy the API contract."

#: Logger carrying server-side defects, including the traceback a client never sees.
ERROR_LOGGER_NAME: Final[str] = "roleward.api.error"

#: Challenge header a 401 carries, per RFC 9110 section 11.6.1. Without it a client cannot tell
#: which scheme the server would accept, and the value is deliberately the bare scheme name: the
#: session scheme has no parameter to publish, and nothing in it names an account or a token.
WWW_AUTHENTICATE_HEADER: Final[str] = "WWW-Authenticate"

#: Authentication scheme a 401 challenges for. `Session` names the cookie the API actually uses;
#: `Basic` or `Bearer` would advertise a scheme no route here implements.
SESSION_AUTH_SCHEME: Final[str] = "Session"

#: Header a throttled response carries, per RFC 9110 section 10.2.3: the wait in whole seconds
#: before the caller may try again. It is set only for `BUDGET_EXCEEDED`, whose raise site supplies
#: the wait as the allowlisted `retry_after_seconds` detail.
RETRY_AFTER_HEADER: Final[str] = "Retry-After"

_ERROR_LOGGER: Final[logging.Logger] = logging.getLogger(ERROR_LOGGER_NAME)


@dataclass(frozen=True, slots=True)
class ErrorMapping:
    """One code's HTTP status and retryability floor.

    Attributes:
        status_code: HTTP status the API returns for this code, per plan section 6.6.
        retryable: Whether an unchanged retry may succeed for this code by default. `False` for a
            conditional code means the caller must reload or change the request first; the raising
            site may still mark one failure retryable.
    """

    status_code: int
    retryable: bool


#: The single code to HTTP mapping (plan section 6.6; ADR-004). Exactly one row per `ErrorCode`.
#:
#: `STALE_VERSION` and `IDEMPOTENCY_CONFLICT` are "conditional" in the plan, so the table records
#: `False` (an unchanged retry does not help) while a raising site may set `retryable=True` to
#: signal that a reload-and-retry may succeed. The two unavailable codes are transient and their
#: row is the floor that always reports retryable. The two CP9 transport codes are final for the
#: same reason: an unchanged retry resends a body the route already refused.
CODE_TO_STATUS: Final[Mapping[ErrorCode, ErrorMapping]] = MappingProxyType(
    {
        ErrorCode.INVALID_DOCUMENT: ErrorMapping(HTTPStatus.UNPROCESSABLE_CONTENT, False),
        ErrorCode.UNKNOWN_REFERENCE: ErrorMapping(HTTPStatus.UNPROCESSABLE_CONTENT, False),
        ErrorCode.AMBIGUOUS_ENTITY: ErrorMapping(HTTPStatus.UNPROCESSABLE_CONTENT, False),
        ErrorCode.POLICY_REJECTED: ErrorMapping(HTTPStatus.UNPROCESSABLE_CONTENT, False),
        ErrorCode.NOT_FOUND: ErrorMapping(HTTPStatus.NOT_FOUND, False),
        ErrorCode.ACCESS_DENIED: ErrorMapping(HTTPStatus.FORBIDDEN, False),
        ErrorCode.UNAUTHENTICATED: ErrorMapping(HTTPStatus.UNAUTHORIZED, False),
        ErrorCode.STALE_VERSION: ErrorMapping(HTTPStatus.CONFLICT, False),
        ErrorCode.IDEMPOTENCY_CONFLICT: ErrorMapping(HTTPStatus.CONFLICT, False),
        ErrorCode.BUDGET_EXCEEDED: ErrorMapping(HTTPStatus.TOO_MANY_REQUESTS, False),
        ErrorCode.INVALID_MODEL_OUTPUT: ErrorMapping(HTTPStatus.BAD_GATEWAY, False),
        ErrorCode.PROVIDER_UNAVAILABLE: ErrorMapping(HTTPStatus.SERVICE_UNAVAILABLE, True),
        ErrorCode.SOURCE_UNAVAILABLE: ErrorMapping(HTTPStatus.SERVICE_UNAVAILABLE, True),
        ErrorCode.INTERNAL: ErrorMapping(HTTPStatus.INTERNAL_SERVER_ERROR, False),
        ErrorCode.PAYLOAD_TOO_LARGE: ErrorMapping(HTTPStatus.CONTENT_TOO_LARGE, False),
        ErrorCode.UNSUPPORTED_MEDIA_TYPE: ErrorMapping(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, False),
    }
)


class OperationFailure(StrictModel):
    """The error document a failed request carries in the envelope's `result`.

    Attributes:
        code: Closed `ErrorCode` the API mapped to a status; the one value a client switches on.
        message: Safe human-readable text. It contains no payload, prompt, provider or other-actor
            text, and for `INTERNAL` it is a fixed generic sentence.
        details: Allowlisted structured facts (D-06), always an object and empty when the failure
            has nothing safe to add. Keys are limited to the engine's `D06_ERROR_DETAIL_KEYS`.
        retryable: Whether retrying may succeed; the table floor widened by the raising site.
    """

    code: ErrorCode
    message: Annotated[str, StringConstraints(min_length=1)]
    details: dict[str, ErrorDetailValue]
    retryable: bool


class FailureEnvelope(StrictModel):
    """Stable failure shape of every non-2xx response, including unknown routes.

    The success envelope is `OperationResult`, which has no error member; this model is the
    failure counterpart and shares only the `status` and `result` vocabulary. A client recognises a
    failure by `status == "failed"` and reads `result.code` for the typed reason.

    Attributes:
        status: Always `failed`; the envelope never claims a partial or complete result on failure.
        result: The validated error document.
    """

    status: Literal[OperationStatus.FAILED] = OperationStatus.FAILED
    result: OperationFailure


class _RejectionEntry(TypedDict, total=False):
    """The subset of one FastAPI request-validation entry this module reads.

    FastAPI types `RequestValidationError.errors()` as `Sequence[Any]`, and each entry carries more
    than the accepted location: `input` holds the submitted value, which may be a secret or another
    actor's content. Declaring the one key the handler reads keeps that untrusted shape out of the
    typing of the rest of the function.

    Attributes:
        loc: Location of the rejected value, as pydantic reports it (for example
            `("body", "title")`). Its parts are validated at runtime before any is formatted.
    """

    loc: Sequence[object]


def _retryable(error: RolewardError, mapping: ErrorMapping) -> bool:
    """Report whether a client may retry, using the code's floor and the failure's own advice.

    Args:
        error: Typed failure the handler is about to render.
        mapping: The code's row from `CODE_TO_STATUS`.

    Returns:
        True when the plan marks the code retryable or the raising site widened it for this
        failure; never narrowed below the code's floor.
    """
    return mapping.retryable or error.retryable


def _retry_after_seconds(error: RolewardError) -> int | None:
    """Return the wait a refused request must advertise as `Retry-After`.

    Args:
        error: Typed failure about to be rendered.

    Returns:
        The allowlisted `retry_after_seconds` detail as a whole number of seconds, or `None` when
        the code cannot carry a wait or the detail is absent, not an integer or not positive. An
        invalid value omits the header rather than publishing a `Retry-After` a client would
        misread; the body still reports the failure through the same envelope.

    Notes:
        Only `BUDGET_EXCEEDED` advertises a wait: every other code's retry is decided by the request
        or the payload, not by a clock, so emitting the header elsewhere would invent advice no
        handler computed.
    """
    if error.code is not ErrorCode.BUDGET_EXCEEDED:
        return None
    value = error.details.get("retry_after_seconds")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def failure_response(error: RolewardError, request: Request) -> JSONResponse:
    """Render one typed failure as the failure envelope with its mapped status and headers.

    Args:
        error: Domain failure to render; its message and details are already safe by construction.
        request: Request being answered, used for the correlation header and the security headers.

    Returns:
        A JSON response carrying `FailureEnvelope` and the HTTP status `CODE_TO_STATUS` maps the
        code to, with the correlation header and the strict API headers applied explicitly. The
        headers are set here because an unhandled failure is rendered by Starlette's outermost error
        middleware, outside the user middleware chain. A 401 additionally carries
        `WWW-Authenticate: Session`, the challenge a client needs before it can present a cookie.

    Notes:
        The typed code is recorded on the request state before the response is built, so the one
        telemetry event of this request can report it. Every failure path that builds a body here —
        a typed `RolewardError`, a request rejection, the unknown-route mapping and the catch-all —
        reaches this function, which is the single place the code is recorded.
    """
    record_error_code(request, error.code)
    mapping = CODE_TO_STATUS[error.code]
    envelope = FailureEnvelope(
        result=OperationFailure(
            code=error.code,
            message=error.message,
            details=dict(error.details),
            retryable=_retryable(error, mapping),
        )
    )
    response = JSONResponse(
        status_code=mapping.status_code,
        content=envelope.model_dump(mode="json"),
    )
    response.headers[REQUEST_ID_HEADER] = ensure_request_id(request.scope)
    if mapping.status_code == HTTPStatus.UNAUTHORIZED:
        # Added here rather than at the raising site so every 401 challenge is the same one line and
        # no other status gains a header it never carried.
        response.headers[WWW_AUTHENTICATE_HEADER] = SESSION_AUTH_SCHEME
    retry_after = _retry_after_seconds(error)
    if retry_after is not None:
        # The wait goes in the header as well as the body, because a proxy or a client that stops at
        # the status still needs it; both values come from the one allowlisted detail.
        response.headers[RETRY_AFTER_HEADER] = str(retry_after)
    apply_security_headers(response)
    return response


def _rejected_field(error: RequestValidationError) -> ErrorDetails | None:
    """Reduce a request-validation failure to one allowlisted `field` detail.

    Args:
        error: FastAPI's rejection of a body, path or query value. Its error list also carries the
            submitted input, which may be a secret or another actor's content, so only the location
            is read.

    Returns:
        A one-entry mapping naming the rejected location when it is identifier-shaped, otherwise
        `None`. The same identifier rule the facade applies to a payload rejection is reused, so an
        unknown key that does not look like a field name is dropped rather than echoed.
    """
    failures = error.errors()
    if not failures:
        return None
    first = failures[0]
    # FastAPI types its error list as `Sequence[Any]`; narrow it here rather than trust it.
    if not isinstance(first, Mapping):
        return None
    location = cast("_RejectionEntry", first).get("loc")
    if not isinstance(location, Sequence) or isinstance(location, str):
        return None
    text = ".".join(str(part) for part in location)
    if not SAFE_FIELD_PATTERN.fullmatch(text):
        return None
    return {"field": text}


async def _handle_domain_error(request: Request, exc: Exception) -> Response:
    """Render a typed engine failure with its mapped status, or re-raise a non-domain exception.

    Args:
        request: Request being answered.
        exc: Exception dispatched by Starlette. It is typed `Exception` because that is the
            registered handler shape; the dispatch already guarantees the class.

    Returns:
        The failure envelope response.

    Raises:
        Exception: The original exception when it is not a `RolewardError`, so a dispatch mistake
            reaches the catch-all instead of being mislabelled as a domain failure.
    """
    if not isinstance(exc, RolewardError):
        raise exc
    return failure_response(exc, request)


async def _handle_request_validation_error(request: Request, exc: Exception) -> Response:
    """Render FastAPI's request rejection as `INVALID_DOCUMENT` without echoing the input.

    Args:
        request: Request being answered.
        exc: Exception dispatched by Starlette; a `RequestValidationError` in this branch.

    Returns:
        The failure envelope response with a 422 status and at most a `field` detail.

    Raises:
        Exception: The original exception when the class is not the one this handler is registered
            for, so a dispatch mistake is not disguised as a validation failure.
    """
    if not isinstance(exc, RequestValidationError):
        raise exc
    failure = ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        INVALID_REQUEST_MESSAGE,
        details=_rejected_field(exc),
    )
    return failure_response(failure, request)


async def _handle_http_exception(request: Request, exc: Exception) -> Response:
    """Envelope a framework 404 and keep the framework's response for other statuses.

    Args:
        request: Request being answered.
        exc: Exception dispatched by Starlette; a `StarletteHTTPException` in this branch.

    Returns:
        `NOT_FOUND` in the failure envelope for an unknown route, or the framework's own safe
        response (for example 405) for a status no D-06 code describes.

    Raises:
        Exception: The original exception when it is not a `StarletteHTTPException`.
    """
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    if exc.status_code == HTTPStatus.NOT_FOUND:
        return failure_response(NotFoundFailure(), request)
    # No D-06 code maps to another framework status, and inventing a row would break the single
    # mapping table; the framework response is safe text and keeps its documented status.
    return await http_exception_handler(request, exc)


async def _handle_unexpected_error(request: Request, exc: Exception) -> Response:
    """Log an unhandled defect with its traceback and answer with a generic `INTERNAL` failure.

    Args:
        request: Request being answered; only its method, path and correlation ID are logged,
            with the caller-controlled text sanitised exactly as the access log does it.
        exc: The unhandled exception. It is not inspected and never rendered to the client.

    Returns:
        The failure envelope with `INTERNAL` and a 500 status, no details and a fixed message.

    Notes:
        Starlette runs this handler in its outermost error middleware, after the access-log and
        telemetry middleware have already unwound, so the middleware records `INTERNAL` for an
        escaped exception itself. Nothing here writes telemetry: the traceback and the exception
        text stay in the server log.
    """
    request_id = ensure_request_id(request.scope)
    _ERROR_LOGGER.exception(
        "unhandled_api_exception",
        extra={
            "request_id": request_id,
            "method": sanitise_log_text(request.method, LOGGED_METHOD_MAX_LENGTH),
            "path": sanitise_log_text(request.url.path, LOGGED_PATH_MAX_LENGTH),
        },
    )
    return failure_response(RolewardError(ErrorCode.INTERNAL, INTERNAL_MESSAGE), request)


def register_error_handlers(app: FastAPI) -> None:
    """Install the exception to envelope mapping on an application.

    Args:
        app: Application created by `create_app`, before it starts serving.

    Notes:
        `Exception` must be registered as the catch-all: Starlette routes it to its outermost error
        middleware, which is what makes an unhandled defect a 500 envelope and a server-side
        traceback rather than a leaked traceback or a bare `{"detail": ...}` body.
    """
    app.add_exception_handler(RolewardError, _handle_domain_error)
    app.add_exception_handler(RequestValidationError, _handle_request_validation_error)
    app.add_exception_handler(StarletteHTTPException, _handle_http_exception)
    app.add_exception_handler(Exception, _handle_unexpected_error)
