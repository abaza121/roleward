"""HTTP middleware: correlation ID, redacted access log, telemetry and the strict security headers.

Four rules shape this module:

* **Everything is correlated.** Every request carries an `X-Request-ID`: a well-formed inbound value
  is propagated, anything else is replaced with a fresh random identifier. The identifier is stored
  on the ASGI scope (so a route, an error handler and a log line all read the same value) and echoed
  in the response.
* **The access log is redacted by construction.** It records only the method, the path, the final
  status, the duration and the request identifier. Bodies, headers and the query string are never
  read, so a token in a query string or an `Authorization` header cannot reach a log record. The
  path is the URL path alone: `url.query` is deliberately not consulted.
* **Telemetry is a closed vocabulary of server-chosen facts.** The same moment that produces the
  access record produces one `request_completed` or `request_failed` event through
  `roleward.api.telemetry`. That event carries the *matched route template* — never the requested
  path — the method, the status, the rounded duration and the typed error code a failure handler
  recorded; it carries no header, query, body, message or traceback. The sink is `off` unless the
  configuration enables a local file, so this adds no side effect to a default deployment.
  A `BUDGET_EXCEEDED` request additionally emits one `budget_refused` record naming the matched
  route, the 429 status, the typed code and — when the route performs one of the four counted
  operations — the registered operation name. That record carries no ceiling, owner, journey, run,
  query or operation input; the ceiling and the decision are structured budget-log fields.
* **The API origin is locked down.** `X-Content-Type-Options: nosniff`, `Referrer-Policy:
  no-referrer` and a CSP that allows no resource at all are applied to every response this
  application produces, including the one an unhandled exception generates. The policy is for a
  JSON API origin; a later milestone that serves the browser shell from the same origin must give
  its document responses their own policy rather than weaken this one.

Registration order matters. Starlette wraps in reverse order of `add_middleware` calls, so the last
middleware added is the outermost; `add_http_middleware` states the intended nesting in one place.
An unhandled exception is answered by Starlette's outermost error middleware, outside this stack, so
`apply_security_headers` and `ensure_request_id` exist for handlers that build a response there.
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from types import MappingProxyType
from typing import Final

from fastapi import FastAPI
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from roleward.api.telemetry import (
    TelemetryEvent,
    TelemetryRecord,
    emit,
    recorded_error_code,
    request_event,
    route_template,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.runtime.operation_registry import (
    EXPORT_JOURNEY,
    GENERATE_PLAN,
    PREPARE_SOURCE_PACK,
    TUTOR_TURN,
)

#: Correlation header the API accepts and echoes.
REQUEST_ID_HEADER: Final[str] = "X-Request-ID"

#: Shape an inbound correlation identifier must have before it may be echoed into a header or a log
#: record. Restricting it to URL-safe identifier characters bounds the length and stops a caller
#: from smuggling newlines or log fields through the header.
REQUEST_ID_PATTERN: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")

#: Headers every API response carries. The CSP admits no script, style, image or frame, which is
#: correct for a JSON origin and is why the interactive OpenAPI documentation pages are disabled.
SECURITY_HEADERS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": (
            "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        ),
    }
)

#: Logger carrying one redacted record per HTTP request.
ACCESS_LOGGER_NAME: Final[str] = "roleward.api.access"

#: Method and matched route template of each operation a per-owner ceiling counts.
#:
#: The middleware sees the template the router matched, not a requested path, so this table maps
#: the four counted operations to the exact template and method that perform them. A budget refusal
#: on any other route is still counted as a refusal, with no operation name because the closed
#: catalogue has none for it.
OPERATION_ROUTES: Final[Mapping[tuple[str, str], str]] = MappingProxyType(
    {
        ("POST", "/api/v1/journeys/{journey_id}/plans"): GENERATE_PLAN,
        (
            "POST",
            "/api/v1/journeys/{journey_id}/activities/{activity_id}/prepare",
        ): PREPARE_SOURCE_PACK,
        ("POST", "/api/v1/sessions/{session_id}/turns"): TUTOR_TURN,
        ("POST", "/api/v1/journeys/{journey_id}/export"): EXPORT_JOURNEY,
    }
)

#: Longest request method the access log records; the HTTP grammar is far shorter.
LOGGED_METHOD_MAX_LENGTH: Final[int] = 16

#: Longest request path the access log records, so one crafted target cannot flood a log.
LOGGED_PATH_MAX_LENGTH: Final[int] = 512

_ACCESS_LOGGER: Final[logging.Logger] = logging.getLogger(ACCESS_LOGGER_NAME)


def sanitise_log_text(value: str, limit: int) -> str:
    """Return request text safe for one structured log field.

    The request target and method are caller-controlled. Starlette drops tabs and newlines
    from a URL but other control characters survive, so an ANSI escape or a NUL byte would
    otherwise reach a log sink verbatim. Unprintable characters become `?` and the result is
    bounded, so a crafted request cannot forge or flood a log line.

    Args:
        value: Raw field value, for example `scope["path"]`.
        limit: Maximum number of characters to keep.

    Returns:
        The printable, truncated text. Ordinary path characters are unchanged.
    """
    printable = "".join(char if char.isprintable() else "?" for char in value)
    return printable[:limit]


def budget_operation(method: str, route: str) -> str | None:
    """Return the counted operation a matched route performs, when it is one of the four.

    Args:
        method: Sanitised, bounded request method.
        route: Matched route template from the router, never a requested path.

    Returns:
        A registered operation name from the closed catalogue, or `None` for a route no per-owner
        operation ceiling covers. No requested path, parameter or query is consulted.
    """
    return OPERATION_ROUTES.get((method.upper(), route))


def budget_refused_event(
    *,
    request_id: str,
    route: str,
    status_code: int,
    operation: str | None,
    occurred_at: datetime | None = None,
) -> TelemetryRecord:
    """Build the one content-free telemetry record a budget refusal emits.

    Args:
        request_id: Correlation identifier the request middleware assigned.
        route: Matched route template, or `<unmatched>`.
        status_code: Final HTTP status the client received; a refusal is always 429.
        operation: Registered operation name when the route performs a counted operation.
        occurred_at: Instant to record; defaults to now.

    Returns:
        A `budget_refused` record carrying exactly the facts its allowlist row permits: route,
        status, operation and typed code. There is no message, ceiling, owner, journey, run or
        input field, so the record can be counted without carrying content. The ceiling and the
        decision travel in the engine's structured budget log instead.

    Raises:
        pydantic.ValidationError: If a fact outside the event's allowlist row is supplied, which is
            a programmer error this model refuses before a sink writes it.
    """
    return TelemetryRecord(
        event=TelemetryEvent.BUDGET_REFUSED,
        occurred_at=occurred_at if occurred_at is not None else datetime.now(UTC),
        request_id=request_id,
        route=route,
        status_code=status_code,
        operation=operation,
        error_code=ErrorCode.BUDGET_EXCEEDED,
    )


def new_request_id() -> str:
    """Mint a fresh correlation identifier.

    Returns:
        A random 32-character hexadecimal value. It is not a D-04 record identifier and is never
        persisted; it is only a correlation token for one request.
    """
    return uuid.uuid4().hex


def ensure_request_id(scope: Scope) -> str:
    """Return the request's correlation identifier, minting one if none has been assigned yet.

    Args:
        scope: ASGI scope of the request. Starlette keeps per-request state in `scope["state"]`, so
            the middleware, a route and an error handler all see the same value.

    Returns:
        The existing identifier, or a fresh one stored in the scope before it is returned.
    """
    state: dict[str, object] = scope.setdefault("state", {})
    existing = state.get("request_id")
    if isinstance(existing, str):
        return existing
    request_id = new_request_id()
    state["request_id"] = request_id
    return request_id


def apply_security_headers(response: Response) -> None:
    """Apply the API security header set to a response built outside the middleware stack.

    Args:
        response: Response produced by Starlette's outermost error middleware, which bypasses the
            user middleware chain; also safe to call for any other response.

    Notes:
        The values are overwritten rather than defaulted, so a route cannot weaken the policy on
        its own response.
    """
    for name, value in SECURITY_HEADERS.items():
        response.headers[name] = value


def _inbound_request_id(request: Request) -> str | None:
    """Return the caller's correlation identifier only when it is safe to echo.

    Args:
        request: Incoming request whose header is untrusted.

    Returns:
        The header value when it matches `REQUEST_ID_PATTERN`, otherwise `None` so the caller mints
        a fresh identifier rather than propagating an unsafe one.
    """
    candidate = request.headers.get(REQUEST_ID_HEADER, "")
    return candidate if REQUEST_ID_PATTERN.fullmatch(candidate) else None


class RequestIdMiddleware:
    """Assign or propagate one correlation identifier per request and echo it in the response."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped application.

        Args:
            app: Next ASGI application in the chain.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Run the request with a correlation identifier in scope and on the response.

        Args:
            scope: ASGI scope; non-HTTP scopes pass through untouched.
            receive: ASGI receive channel.
            send: ASGI send channel, wrapped to add the response header.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        request_id = _inbound_request_id(request) or new_request_id()
        state: dict[str, object] = scope.setdefault("state", {})
        state["request_id"] = request_id

        async def send_with_request_id(message: Message) -> None:
            """Add the correlation header as the response starts, then forward the message."""
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        await self.app(scope, receive, send_with_request_id)


class AccessLogMiddleware:
    """Emit one redacted access record and one allowlisted telemetry event per request."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped application.

        Args:
            app: Next ASGI application in the chain.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Time the request and record its outcome without reading a body, header or query string.

        Args:
            scope: ASGI scope; non-HTTP scopes pass through untouched.
            receive: ASGI receive channel.
            send: ASGI send channel, wrapped to observe the response status.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request = Request(scope)
        method = sanitise_log_text(request.method, LOGGED_METHOD_MAX_LENGTH)
        path = sanitise_log_text(request.url.path, LOGGED_PATH_MAX_LENGTH)
        started = time.perf_counter()
        status = 500
        escaped_error: ErrorCode | None = None

        async def send_with_status(message: Message) -> None:
            """Record the response status as it starts, then forward the message."""
            nonlocal status
            if message["type"] == "http.response.start":
                status = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_with_status)
        except Exception:
            # An unhandled exception is rendered by the catch-all handler, which Starlette runs in
            # its outermost error middleware, *after* this one unwinds and after the access record
            # is written. The typed code it records would therefore arrive too late for the event
            # below, so the one code that path can produce is set here instead.
            escaped_error = ErrorCode.INTERNAL
            raise
        finally:
            # Logged in `finally` so a request that raised still produces an access record; the
            # recorded status then stays 500, which is what the client receives.
            duration_ms = (time.perf_counter() - started) * 1000
            _ACCESS_LOGGER.info(
                "http_request",
                extra={
                    "request_id": ensure_request_id(scope),
                    "method": method,
                    "path": path,
                    "status": status,
                    "duration_ms": round(duration_ms, 1),
                },
            )
            request_id = ensure_request_id(scope)
            route = route_template(scope)
            error_code = escaped_error or recorded_error_code(request)
            emit(
                request_event(
                    request_id=request_id,
                    method=method,
                    route=route,
                    status_code=status,
                    duration_ms=duration_ms,
                    error_code=error_code,
                ),
                app=request.app,
            )
            if error_code is ErrorCode.BUDGET_EXCEEDED:
                # One refusal, one count. The event names the matched template and the server-side
                # operation, never the requested path or any identifier from the refusal.
                emit(
                    budget_refused_event(
                        request_id=request_id,
                        route=route,
                        status_code=status,
                        operation=budget_operation(method, route),
                    ),
                    app=request.app,
                )


class SecurityHeadersMiddleware:
    """Apply the strict API security header set to every HTTP response."""

    def __init__(self, app: ASGIApp) -> None:
        """Store the wrapped application.

        Args:
            app: Next ASGI application in the chain.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Add the security headers as each response starts, then forward the messages.

        Args:
            scope: ASGI scope; non-HTTP scopes pass through untouched.
            receive: ASGI receive channel.
            send: ASGI send channel, wrapped to add the headers.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_security_headers(message: Message) -> None:
            """Add the security header set as the response starts, then forward the message."""
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    headers[name] = value
            await send(message)

        await self.app(scope, receive, send_with_security_headers)


def add_http_middleware(app: FastAPI) -> None:
    """Install the HTTP middleware stack on an application.

    Args:
        app: Application created by `create_app`, before it starts serving.

    Notes:
        Starlette wraps in reverse registration order: the last middleware added is the outermost.
        The intended nesting is `RequestIdMiddleware` (outermost, so every response, log line and
        telemetry record has an identifier), then `AccessLogMiddleware`, then
        `SecurityHeadersMiddleware`. `AccessLogMiddleware` reads the sink from the application
        state `create_app` sets, so no middleware needs the settings object.
    """
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)
