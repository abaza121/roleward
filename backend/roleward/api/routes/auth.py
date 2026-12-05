"""Authentication routes: register, sign in, read the session and sign out.

Four paths under `/api/v1/auth`, and the boundaries between them are the point of the module.

* **Two routes act on no session, and they are the only two.** `register` and `login` create a
  session; they ignore any cookie the request happens to carry and mint a fresh token, which is the
  session-fixation defence. They need no CSRF token because they act on no existing session, and
  `SameSite=Lax` keeps a cross-site POST from carrying a cookie at all.
* **Two routes act on the session, and they resolve it once.** `GET /session` and `POST /logout`
  depend on `require_session`, so the cookie is the only principal source and an unsafe request also
  has its `X-CSRF-Token` checked before the handler runs.
* **The scope is a dependency, not a field.** `GET /session` also depends on `principal_scope`, and
  the owner it reports comes from that `Scope` rather than from the principal directly. That is the
  plumbing H2 hands to journey operations: the route proves the dependency resolves to the session's
  owner as `Scope(owner_id=<session owner>, journey_id=None)`, and a test asserts the two agree.
* **A success is a document about a credential, so it is never cached.** Every success response
  carries `Cache-Control: no-store`.

The wire shapes follow the rest of the API: a success is `{status: "complete", result,
schema_version}` and a failure is the shared failure envelope. Failures are raised as typed
`RolewardError`s and rendered by the one error handler, so a 401 carries `WWW-Authenticate: Session`
and a 409 carries `IDEMPOTENCY_CONFLICT` without either route building a body of its own.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import StringConstraints

from roleward.api.auth import (
    REGISTRATION_CONFLICT_MESSAGE,
    AuthService,
    IssuedSession,
    LoginRequest,
    RegisterRequest,
    SessionPrincipal,
    auth_service,
    expire_session_cookie,
    owner_scope,
    principal_scope,
    require_session,
    set_session_cookie,
    unauthenticated_failure,
)
from roleward.api.errors import FailureEnvelope
from roleward.api.telemetry import TelemetryEvent, emit_domain_event
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import ConflictFailure

#: Prefix every authentication route carries.
ROUTER_PREFIX: Final[str] = "/api/v1/auth"

#: Response header that keeps a credential-bearing success out of every cache on the path.
CACHE_CONTROL_HEADER: Final[str] = "Cache-Control"

#: Value of that header. `no-store` is the strongest directive: the response may not be written to
#: any storage, which is what a session view and a `Set-Cookie` need.
NO_STORE: Final[str] = "no-store"

#: Status a registration answers with, because it created an account.
CREATED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Tag the four routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "auth"

#: Description of the 401 every session-bound route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 a state-changing session route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 422 the credential routes document.
REJECTED_CREDENTIAL_RESPONSE_DESCRIPTION: Final[str] = (
    "The submitted credential does not satisfy the documented shape."
)

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class SessionResult(StrictModel):
    """The session view: what a client needs to act as itself and to prove an unsafe request.

    It is deliberately the same document for registration, sign-in and the session read, so a
    reload reports exactly what the sign-in did.

    Attributes:
        owner_id: Authenticated principal identifier, taken from the request's authorisation scope.
            A client may display it; it is not a credential and cannot be presented in place of the
            cookie.
        email: Address the account signs in with, already trimmed and lowercase.
        csrf_token: Token the client must echo in `X-CSRF-Token` on a state-changing request. It is
            returned here rather than set as a cookie, because a cookie would be sent by a
            cross-site request and would therefore prove nothing.
        expires_at: ISO-8601 UTC instant the session stops being valid. There is no sliding
            renewal, so this value never moves.
    """

    owner_id: Annotated[str, StringConstraints(min_length=1)]
    email: Annotated[str, StringConstraints(min_length=1)]
    csrf_token: Annotated[str, StringConstraints(min_length=1)]
    expires_at: Annotated[str, StringConstraints(min_length=1)]


class AuthSuccessEnvelope(StrictModel):
    """Shared discriminant of the authentication routes' success documents.

    Attributes:
        status: Always `complete`. A client reads one field to decide between this shape and the
            failure envelope, whose `status` is `failed`.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE


class SessionEnvelope(AuthSuccessEnvelope):
    """Success document of register, login and the session read.

    Attributes:
        result: The session view.
    """

    result: SessionResult


class LogoutResult(StrictModel):
    """Payload of the logout route.

    Attributes:
        logged_out: Always `true`. The route answers after the session row is deleted and the cookie
            expired, so a `false` here would have to describe a failure as a success.
    """

    logged_out: Literal[True] = True


class LogoutEnvelope(AuthSuccessEnvelope):
    """Success document of the logout route.

    Attributes:
        result: The logout acknowledgement.
    """

    result: LogoutResult


def _session_result(principal: SessionPrincipal, scope: Scope) -> SessionResult:
    """Build the session view from the resolved principal and its authorisation scope.

    Args:
        principal: The session the request was authenticated by.
        scope: The scope `principal_scope` derived from that session.

    Returns:
        The session view. The owner comes from the scope, not from a principal field read directly,
        so the document a client receives is the scope the engine would be called with; the test
        asserts the two are the same owner.
    """
    return SessionResult(
        owner_id=scope.owner_id,
        email=principal.email,
        csrf_token=principal.csrf_token,
        expires_at=principal.expires_at,
    )


def _issue(response: Response, issued: IssuedSession, scope: Scope) -> SessionEnvelope:
    """Attach the new session cookie and the no-store header, then build the success document.

    Args:
        response: Response FastAPI merges this handler's headers from.
        issued: Session the service just created, with its cookie token.
        scope: Scope derived from the new session's principal.

    Returns:
        The success envelope carrying the session view.
    """
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    set_session_cookie(response, issued.token)
    return SessionEnvelope(result=_session_result(issued.principal, scope))


@router.post(
    "/register",
    response_model=SessionEnvelope,
    status_code=CREATED_STATUS,
    operation_id="registerAccount",
    summary="Register a local account and sign in",
    description=(
        "Create the owner, the credential and the first server-side session in one transaction. "
        "The response sets the session cookie and returns the same session view a reload reports."
    ),
    responses={
        409: {
            "model": FailureEnvelope,
            "description": "The address already has an account; nothing was written.",
        },
        422: {
            "model": FailureEnvelope,
            "description": REJECTED_CREDENTIAL_RESPONSE_DESCRIPTION,
        },
    },
)
def register(
    payload: RegisterRequest,
    response: Response,
    request: Request,
    service: Annotated[AuthService, Depends(auth_service)],
) -> SessionEnvelope:
    """Register one account and its first session.

    Args:
        payload: Validated address and password. The address is already trimmed and lowercase.
        response: Response the session cookie is attached to.
        request: Request the domain event is correlated by; it carries no account detail.
        service: Authentication service bound to the application's engine.

    Returns:
        The success envelope with the session view, and a session cookie on the response.

    Raises:
        ConflictFailure: `IDEMPOTENCY_CONFLICT` (409) when the address already has an account. The
            registration transaction rolled back, so no owner, account or session row was written
            and the existing account is untouched.
        PermissionFailure: `UNAUTHENTICATED` is never raised here; authentication is not required to
            register. The route's only other failures are the 422 request rejection and the
            catch-all `INTERNAL`.
    """
    issued = service.register(payload.email, payload.password)
    if issued is None:
        raise ConflictFailure(ErrorCode.IDEMPOTENCY_CONFLICT, REGISTRATION_CONFLICT_MESSAGE)
    envelope = _issue(response, issued, owner_scope(issued.principal))
    # Emitted after the transaction committed, so a refused registration writes no account event.
    emit_domain_event(request, TelemetryEvent.ACCOUNT_REGISTERED, status_code=CREATED_STATUS)
    return envelope


@router.post(
    "/login",
    response_model=SessionEnvelope,
    operation_id="signIn",
    summary="Sign in and open a new session",
    description=(
        "Verify a stored credential and mint a fresh server-side session. An unknown address and a "
        "wrong password are answered by the identical 401 body, headers and message."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": "The submitted credentials match no account.",
        },
        422: {
            "model": FailureEnvelope,
            "description": REJECTED_CREDENTIAL_RESPONSE_DESCRIPTION,
        },
    },
)
def login(
    payload: LoginRequest,
    response: Response,
    request: Request,
    service: Annotated[AuthService, Depends(auth_service)],
) -> SessionEnvelope:
    """Verify one credential and open a session for it.

    Args:
        payload: Submitted address and password; the address is normalised, the password is not.
        response: Response the session cookie is attached to.
        request: Request the domain event is correlated by; it carries no credential.
        service: Authentication service bound to the application's engine.

    Returns:
        The success envelope with the session view, and a fresh session cookie on the response. Any
        cookie the client presented is ignored: the token is always newly minted.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) with the generic message when no account matches
            the address, the password does not verify, or the stored hash is unusable. The three
            cases are indistinguishable by design.
    """
    issued = service.login(payload.email, payload.password)
    if issued is None:
        raise unauthenticated_failure()
    envelope = _issue(response, issued, owner_scope(issued.principal))
    # Emitted after the session row committed, so a refused sign-in writes no session event.
    emit_domain_event(request, TelemetryEvent.SESSION_STARTED, status_code=status.HTTP_200_OK)
    return envelope


@router.get(
    "/session",
    response_model=SessionEnvelope,
    operation_id="readSession",
    summary="Read the current session",
    description=(
        "Resolve the session cookie to its principal and report the session view. This is the safe "
        "route that proves principal-to-scope plumbing: it answers with the owner of the request's "
        "own authorisation scope."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION,
        },
    },
)
def read_session(
    principal: Annotated[SessionPrincipal, Depends(require_session)],
    scope: Annotated[Scope, Depends(principal_scope)],
    response: Response,
) -> SessionEnvelope:
    """Report the session the request is authenticated by.

    Args:
        principal: Principal resolved from the session cookie.
        scope: Authorisation scope derived from that principal.
        response: Response the no-store header is attached to.

    Returns:
        The success envelope with the same session view registration or sign-in reported.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) when the cookie is absent, unknown or expired.
            Both the absent and the expired case are decided without opening a database connection,
            or by deleting the expired row before answering.
    """
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return SessionEnvelope(result=_session_result(principal, scope))


@router.post(
    "/logout",
    response_model=LogoutEnvelope,
    operation_id="signOut",
    summary="Sign out and delete the session",
    description=(
        "Delete the session row and expire the cookie. Requires the session's X-CSRF-Token header; "
        "the old cookie is refused from then on."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION,
        },
        403: {
            "model": FailureEnvelope,
            "description": CSRF_RESPONSE_DESCRIPTION,
        },
    },
)
def logout(
    principal: Annotated[SessionPrincipal, Depends(require_session)],
    response: Response,
    request: Request,
    service: Annotated[AuthService, Depends(auth_service)],
) -> LogoutEnvelope:
    """Delete the requesting session and expire its cookie.

    Args:
        principal: Principal resolved from the session cookie, already CSRF-checked for `POST`.
        response: Response the expired cookie and no-store header are attached to.
        request: Request the domain event is correlated by; it carries no session or CSRF value.
        service: Authentication service bound to the application's engine.

    Returns:
        The success envelope with `{logged_out: true}`, an expired session cookie and `no-store`.
        Replaying the old cookie afterwards resolves no session and receives a 401.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) when no valid session is presented, or
            `ACCESS_DENIED` (403) when `X-CSRF-Token` is absent or does not match. In the 403 case
            nothing is deleted and the session stays usable.
    """
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    service.logout(principal.session_id)
    expire_session_cookie(response)
    # Emitted after the row was deleted, so a refused sign-out writes no session event.
    emit_domain_event(request, TelemetryEvent.SESSION_ENDED, status_code=status.HTTP_200_OK)
    return LogoutEnvelope(result=LogoutResult())
