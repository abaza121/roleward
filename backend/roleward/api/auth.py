"""Local authentication: credentials, server-side sessions, CSRF and the principal dependency.

H1 replaces the I0 development principal with a person who can register, sign in, reload the page,
restart the server and still be signed in. This module is the service behind that: it owns the
credential rules, the Argon2id hashing parameters, the session lifetime, the opaque cookie token and
the CSRF token, and it turns a presented cookie into the `Scope` every future engine call needs.

Five rules are load-bearing.

* **The cookie is the only principal source.** No route, dependency or model here reads an owner,
  journey or session identifier from a body, a query parameter or a header. `Scope` is built from
  the session row alone (`principal_scope`), so a caller cannot widen the scope it is authorised
  for.
* **The session cookie carries a token, never the session identifier.** The token is 256 bits from
  `secrets.token_urlsafe` and is stored only as its lowercase hex SHA-256, so a database read cannot
  be replayed as a session and the cookie value never appears in a table, a log or an error.
* **The password never leaves the request in any form.** It is hashed with Argon2id at RFC 9106's
  second recommended parameter set before any transaction opens, and no path here stores, logs,
  echoes or exports it. Verification is constant-cost in the sense that matters for privacy: an
  unknown address still runs one verify against a cached dummy hash, so the failure does not
  short-circuit on whether the account exists.
* **A failed sign-in is one failure.** An unknown address and a wrong password produce the same
  `None` and therefore the same 401 body, headers and message; nothing reports which condition
  failed.
* **Failures fail closed and cheaply.** A request with no cookie raises before a database connection
  is opened or created, which is what lets `/api/v1/auth/session` and `/api/v1/auth/logout` answer
  401 on a host where the configured database file does not exist.

Layering: this module imports FastAPI because it is the transport-side service and owns the
dependencies; the SQL lives in `roleward.adapters.persistence.sqlite.accounts`, and the routes live
in `roleward.api.routes.auth`. `roleward.engine` imports neither FastAPI nor SQLAlchemy.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from typing import Annotated, Final

from argon2 import PasswordHasher, Type
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import Engine
from starlette.responses import Response

from roleward.adapters.persistence.sqlite.accounts import (
    AccountRecord,
    EmailAlreadyRegisteredError,
    NewAccount,
    NewSession,
    SessionRecord,
    SqliteAccountStore,
    timestamp_text,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import SessionId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import PermissionFailure

#: Name of the session cookie. The token it carries is the only credential a safe request presents.
SESSION_COOKIE_NAME: Final[str] = "roleward_session"

#: Header an authenticated unsafe request must echo the session's CSRF token in.
CSRF_HEADER_NAME: Final[str] = "X-CSRF-Token"

#: Absolute session lifetime. There is no sliding renewal: a session expires twelve hours after it
#: was issued however active it was, which is what makes the expiry a rule rather than a hint.
SESSION_LIFETIME: Final[timedelta] = timedelta(hours=12)

#: `Max-Age` the cookie carries, derived from the one lifetime so the two can never disagree.
SESSION_MAX_AGE_SECONDS: Final[int] = int(SESSION_LIFETIME.total_seconds())

#: Methods that change state. They require a matching CSRF token; `GET` and `HEAD` are safe.
UNSAFE_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Argon2id parameters: RFC 9106's second recommended option (t=3, m=64 MiB, p=4) with a 32-byte tag
#: and a 16-byte salt. They are stated explicitly rather than left to the library's defaults so a
#: future library release cannot change the work factor silently.
ARGON2_TIME_COST: Final[int] = 3
ARGON2_MEMORY_COST_KIB: Final[int] = 65536
ARGON2_PARALLELISM: Final[int] = 4
ARGON2_HASH_LEN: Final[int] = 32
ARGON2_SALT_LEN: Final[int] = 16

#: Bytes of entropy in a session token: `secrets.token_urlsafe(32)` is 256 bits.
SESSION_TOKEN_BYTES: Final[int] = 32

#: Bytes of entropy in a CSRF token. It is not a bearer credential (it only proves the request was
#: sent by the holder of the cookie), so it needs no more than this.
CSRF_TOKEN_BYTES: Final[int] = 32

#: Shortest and longest accepted password, in characters. Spaces and any Unicode script are allowed
#: inside those bounds; nothing is trimmed.
PASSWORD_MIN_LENGTH: Final[int] = 12
PASSWORD_MAX_LENGTH: Final[int] = 128

#: Longest accepted email address, from the practical SMTP limit (RFC 5321 section 4.5.3.1.3).
EMAIL_MAX_LENGTH: Final[int] = 254

#: Prefix of a principal identifier (`owner:<lowercase uuid7>`). D-04 fixes no grammar for an owner;
#: H1 fixes this one so a stored `owners.owner_id` is recognisable as an account's principal.
OWNER_ID_PREFIX: Final[str] = "owner:"

#: Prefix of a session identifier, which is the `SessionId` grammar from `engine.contracts.ids`.
SESSION_ID_PREFIX: Final[str] = "session:"

#: Generic text every authentication failure carries. It never says whether an address exists,
#: whether the password was close or which condition failed.
AUTHENTICATION_REQUIRED_MESSAGE: Final[str] = "Authentication is required."

#: Fixed text a request without a matching CSRF token carries. The session stays valid: the request
#: was refused, not the sign-in.
CSRF_REJECTED_MESSAGE: Final[str] = "The request could not be verified."

#: Generic text a repeated registration carries. The 409 already reports the conflict; the message
#: adds no address, hash or row identity.
REGISTRATION_CONFLICT_MESSAGE: Final[str] = "An account already exists for those details."

#: Failure text reported when the application does not hold an engine. `create_app` always sets one,
#: so reaching this is a wiring defect rather than a request outcome.
MISSING_ENGINE_MESSAGE: Final[str] = (
    "the application holds no database engine; it was not created by create_app"
)


def _utc_now() -> datetime:
    """Return the current instant from the process clock.

    Returns:
        The current timezone-aware UTC instant. Every session timestamp is derived from this one
        reading, so issue and expiry cannot disagree about the clock.
    """
    return datetime.now(UTC)


@cache
def _password_hasher() -> PasswordHasher:
    """Return the process's one Argon2id hasher, built with the explicit RFC 9106 parameters.

    Returns:
        The cached hasher. Building it is cheap and stateless; caching keeps the parameters in one
        place and guarantees that hashing and verification can never use different settings.
    """
    return PasswordHasher(
        time_cost=ARGON2_TIME_COST,
        memory_cost=ARGON2_MEMORY_COST_KIB,
        parallelism=ARGON2_PARALLELISM,
        hash_len=ARGON2_HASH_LEN,
        salt_len=ARGON2_SALT_LEN,
        type=Type.ID,
    )


@cache
def _dummy_password_hash() -> str:
    """Return a cached hash of a throwaway random password, used to equalise a failed sign-in.

    Returns:
        A valid Argon2id hash of a value nobody knows. An unknown email is verified against it so
        the failure performs exactly one Argon2 verification, like a known email with a wrong
        password, instead of returning early on account existence.

    Notes:
        It is computed on first use and cached, so only the first unknown-email sign-in of a process
        pays to build it. The value is not a secret and cannot match any submitted password.
    """
    return _password_hasher().hash(secrets.token_urlsafe(SESSION_TOKEN_BYTES))


def hash_password(password: str) -> str:
    """Hash one password with the process's Argon2id parameters.

    Args:
        password: Submitted password. It is not trimmed, truncated or normalised: the characters a
            caller typed are the characters that are hashed.

    Returns:
        The PHC-formatted Argon2id string the database stores. It is never returned to a client,
        logged or exported.

    Raises:
        ValueError: If the library refuses the parameters or the input. That is a configuration
            defect, not a request outcome.
    """
    return _password_hasher().hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify one submitted password against a stored hash.

    Args:
        password: Submitted password; subject to no trimming or comparison rule of its own.
        password_hash: Stored PHC string, or the cached dummy hash for an unknown account.

    Returns:
        True only when the library verifies the password. A mismatch and an unusable stored hash are
        both reported as False: a corrupted row fails closed, and neither outcome tells a client
        anything it did not already send.

    Notes:
        Only the two documented library failures are caught. A `ValueError` from unsupported
        parameters is a configuration defect and propagates to the catch-all handler, so a broken
        hash configuration cannot quietly become a rejected sign-in.
    """
    try:
        return _password_hasher().verify(password_hash, password)
    except Argon2Error, InvalidHashError:
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Report whether a stored hash was produced with weaker parameters than the current ones.

    Args:
        password_hash: Stored PHC string that has just been verified.

    Returns:
        True when the library would hash the same password differently today, in which case the
        caller replaces the stored row after a successful sign-in.
    """
    return _password_hasher().check_needs_rehash(password_hash)


def mint_session_token() -> str:
    """Mint one opaque session token.

    Returns:
        256 bits of randomness as URL-safe text. It is the cookie's value and is never stored: the
        database keeps only `hash_session_token` of it.
    """
    return secrets.token_urlsafe(SESSION_TOKEN_BYTES)


def hash_session_token(token: str) -> str:
    """Return the lowercase hex SHA-256 digest a session row stores in place of the token.

    Args:
        token: Cookie value exactly as presented.

    Returns:
        64 lowercase hex characters. The token itself is not reversible from it, and the digest is
        what the lookup is filtered on.
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint_owner_id() -> str:
    """Mint one principal identifier.

    Returns:
        `owner:` followed by a lowercase UUIDv7, for example `owner:0190f3a0-1111-7000-8000-...`.
        It is the owner every row this account writes is scoped to.
    """
    return f"{OWNER_ID_PREFIX}{uuid.uuid7()}"


def mint_session_id() -> SessionId:
    """Mint one session identifier in D-04's instance grammar.

    Returns:
        `session:` followed by a lowercase UUIDv7. The cookie never carries this value; it names the
        row, so a logout deletes exactly one session.
    """
    return f"{SESSION_ID_PREFIX}{uuid.uuid7()}"


def mint_csrf_token() -> str:
    """Mint one CSRF token for a new session.

    Returns:
        256 bits of URL-safe randomness. It is stored on the session row, returned in the session
        view and compared with the `X-CSRF-Token` header; it is never put in a cookie, because a
        cookie is exactly what a cross-site request would carry.
    """
    return secrets.token_urlsafe(CSRF_TOKEN_BYTES)


def normalise_email(value: str) -> str:
    """Trim and lowercase one submitted email address.

    Args:
        value: Address exactly as submitted.

    Returns:
        The value with surrounding whitespace removed and ASCII-lowercased, which is the form the
        database stores and the only form a lookup compares against.

    Notes:
        Normalisation happens before validation so a trailing newline from a form field cannot
        reject an otherwise valid address, while an address with whitespace *inside* it is still
        refused by `require_valid_email`. A password is deliberately never normalised this way.
    """
    return value.strip().lower()


def require_valid_email(value: str) -> str:
    """Refuse an address that is not a plausible stored email.

    Args:
        value: Already normalised address.

    Returns:
        The address, unchanged.

    Raises:
        ValueError: If the value is longer than 254 characters, does not contain exactly one `@`,
            has an empty local part or domain, contains any whitespace, or has a domain without a
            dot. The message names the rule, never the submitted value.

    Notes:
        Deliberately a shape rule, not a full RFC 5322 grammar: the address is a sign-in label for a
        local account, not an address this service delivers mail to, so the check only rejects
        values that could never be one (`learner@example`, `a@b@c`, an embedded newline).
    """
    if len(value) > EMAIL_MAX_LENGTH:
        raise ValueError(f"an email address may not exceed {EMAIL_MAX_LENGTH} characters")
    if value.count("@") != 1:
        raise ValueError("an email address must contain exactly one at sign")
    local_part, _, domain = value.partition("@")
    if not local_part or not domain:
        raise ValueError("an email address needs a local part and a domain")
    if any(character.isspace() for character in value):
        raise ValueError("an email address may not contain whitespace")
    if "." not in domain:
        raise ValueError("an email address domain must contain a dot")
    return value


def require_valid_password(value: str) -> str:
    """Refuse a password outside the documented policy.

    Args:
        value: Password exactly as submitted; never trimmed.

    Returns:
        The password, unchanged.

    Raises:
        ValueError: If it is shorter than 12 characters, longer than 128, or entirely whitespace.
            There is deliberately no composition rule and no trimming: any character a person can
            type is allowed, and the spaces in a passphrase are part of it. The message never
            restates the submitted value.

    Notes:
        Length is counted in characters, so a Unicode password is measured in what a person typed
        rather than in bytes.
    """
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"a password must be at least {PASSWORD_MIN_LENGTH} characters")
    if len(value) > PASSWORD_MAX_LENGTH:
        raise ValueError(f"a password may not exceed {PASSWORD_MAX_LENGTH} characters")
    if not value.strip():
        raise ValueError("a password may not be entirely whitespace")
    return value


class _CredentialRequest(BaseModel):
    """Base of the two credential bodies: closed to unknown fields and immutable.

    A request model that accepted an extra member would let a caller send `owner_id` or
    `journey_id`; `extra="forbid"` makes that a validation failure, which is the body half of "the
    session cookie is the only principal source".

    Attributes:
        email: Address the credential belongs to; normalised before validation.
        password: Submitted password, never trimmed.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    email: Annotated[str, Field(max_length=EMAIL_MAX_LENGTH)]
    password: str

    @field_validator("email", mode="before")
    @classmethod
    def _normalise_email(cls, value: object) -> object:
        """Trim and lowercase the submitted address before the length rule runs.

        Args:
            value: Raw submitted value; typed `object` because the body is untrusted.

        Returns:
            The normalised address for text input, otherwise the original value so the string type
            check reports the failure instead of this validator.
        """
        if not isinstance(value, str):
            return value
        return normalise_email(value)


class RegisterRequest(_CredentialRequest):
    """Body of `POST /api/v1/auth/register`: a new address and a password meeting the policy.

    Attributes:
        email: Address to register; normalised to trimmed lowercase before the shape rule.
        password: Password that must satisfy `require_valid_password`. Spaces and Unicode are
            allowed inside it; it is never trimmed.
    """

    email: Annotated[str, Field(max_length=EMAIL_MAX_LENGTH)]
    password: Annotated[str, Field(max_length=PASSWORD_MAX_LENGTH)]

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        """Apply the storeable-address rule to the normalised value.

        Args:
            value: Normalised address.

        Returns:
            The address, unchanged.

        Raises:
            ValueError: If the address does not satisfy `require_valid_email`.
        """
        return require_valid_email(value)

    @field_validator("password")
    @classmethod
    def _check_password(cls, value: str) -> str:
        """Apply the password policy.

        Args:
            value: Submitted password.

        Returns:
            The password, unchanged.

        Raises:
            ValueError: If the password does not satisfy `require_valid_password`.
        """
        return require_valid_password(value)


class LoginRequest(_CredentialRequest):
    """Body of `POST /api/v1/auth/login`: the credential shapes a sign-in may present.

    Deliberately looser than `RegisterRequest`. A sign-in validates nothing but the types and one
    upper bound, so any credential-shaped submission reaches the same comparison and produces the
    same 401. A stricter rule here would answer 422 for a short or malformed guess while answering
    401 for a well-formed one, and that difference is a hint about the account rather than about the
    request.

    Attributes:
        email: Address to sign in with; normalised but not required to be registrable, because an
            address that could never be registered simply matches no account.
        password: Submitted password, bounded only to keep one body from being unbounded. It is
            never required to satisfy the registration policy.
    """

    email: Annotated[str, Field(max_length=EMAIL_MAX_LENGTH)]
    password: Annotated[str, Field(max_length=PASSWORD_MAX_LENGTH)]


@dataclass(frozen=True, slots=True)
class SessionPrincipal:
    """The authenticated principal one request acts as.

    Attributes:
        session_id: Row identifier of the session, used only to delete it on logout.
        owner_id: Principal the session was issued for; the only source of an authorisation scope.
        email: Owning account's address, reported in the session view.
        csrf_token: Token an unsafe request must echo in `X-CSRF-Token`.
        expires_at: Stored ISO-8601 UTC expiry, reported unchanged in the session view so a client
            can tell when it must sign in again.
    """

    session_id: SessionId
    owner_id: str
    email: str
    csrf_token: str
    expires_at: str


@dataclass(frozen=True, slots=True)
class IssuedSession:
    """A session that has just been created, together with the cookie token for it.

    Attributes:
        token: Opaque cookie value. It exists only in this value and the response header; the row
            holds its digest.
        principal: The session facts the route reports and later requests act as.
    """

    token: str
    principal: SessionPrincipal


class AuthService:
    """Registration, sign-in, session resolution and logout over one database engine.

    One instance wraps one engine for the duration of one request-shaped unit of work and holds
    no state beyond that, so it may be constructed per request while the engine and its pool are
    shared.

    Attributes:
        _store: SQLite account store the service delegates every statement to.
    """

    def __init__(self, engine: Engine) -> None:
        """Bind the service to one engine.

        Args:
            engine: Engine returned by `create_sqlite_engine`. Building the store opens no
                connection, so a caller may construct the service before it knows whether a request
                presents a cookie.
        """
        self._store = SqliteAccountStore(engine)

    def register(self, email: str, password: str) -> IssuedSession | None:
        """Create an account and its first session.

        Args:
            email: Already validated, trimmed and lowercase address.
            password: Already validated password.

        Returns:
            The issued session with its cookie token, or `None` when the address already has an
            account. `None` means nothing was written: the registration transaction rolled back.

        Notes:
            The password is hashed before the transaction opens, so the write lock is held for three
            inserts rather than for a 64 MiB key derivation.
        """
        now = _utc_now()
        token = mint_session_token()
        session = NewSession(
            session_id=mint_session_id(),
            token_hash=hash_session_token(token),
            csrf_token=mint_csrf_token(),
            issued_at=now,
            expires_at=now + SESSION_LIFETIME,
        )
        account = NewAccount(
            owner_id=mint_owner_id(),
            email=email,
            password_hash=hash_password(password),
            created_at=now,
        )
        try:
            self._store.register_account(account, session)
        except EmailAlreadyRegisteredError:
            return None
        return IssuedSession(
            token=token,
            principal=_principal(account.owner_id, account.email, session),
        )

    def login(self, email: str, password: str) -> IssuedSession | None:
        """Verify a credential and open a new session for it.

        Args:
            email: Normalised address to sign in with.
            password: Submitted password, verified exactly as written.

        Returns:
            The issued session with its cookie token, or `None` for an unknown address, a wrong
            password or an unusable stored hash. All three are the same `None` on purpose: the route
            renders one 401 for every case.

        Notes:
            An unknown address still costs one Argon2 verification against the cached dummy hash, so
            the two paths cannot be told apart by whether a hash was computed. A successful sign-in
            whose stored hash uses older parameters is rehashed and rewritten in its own short
            transaction before the session is opened.
        """
        account = self._store.account_by_email(email)
        if account is None:
            verify_password(password, _dummy_password_hash())
            return None
        if not verify_password(password, account.password_hash):
            return None
        self._rehash_if_needed(account, password)
        session = self._open_session(account.owner_id)
        return IssuedSession(
            token=session[0],
            principal=_principal(account.owner_id, account.email, session[1]),
        )

    def resolve(self, token: str) -> SessionPrincipal | None:
        """Resolve a presented cookie token to the principal it authenticates.

        Args:
            token: Cookie value exactly as presented; it is digested here and never stored.

        Returns:
            The session's principal, or `None` when the token matches no live session. An expired
            row is removed by the store before this returns, so a stale cookie is unauthenticated
            and leaves nothing behind.
        """
        record = self._store.session_by_token_hash(hash_session_token(token), now=_utc_now())
        if record is None:
            return None
        return _principal_record(record)

    def logout(self, session_id: SessionId) -> bool:
        """Delete one session row.

        Args:
            session_id: Identifier of the authenticated session; it comes from the principal and
                never from the request body.

        Returns:
            True when a row was deleted, False when the session was already gone. A logout reports
            success either way: the cookie is expired and the session is no longer valid.
        """
        return self._store.close_session(session_id)

    def _rehash_if_needed(self, account: AccountRecord, password: str) -> None:
        """Rewrite a stored hash that the current parameters would produce differently.

        Args:
            account: Credential that has just verified.
            password: Password the caller submitted, hashed again only when a rehash is due.

        Notes:
            Hashing happens before the update, so the short write transaction contains one
            statement and no key derivation.
        """
        if not password_needs_rehash(account.password_hash):
            return
        self._store.replace_password_hash(account.owner_id, hash_password(password))

    def _open_session(self, owner_id: str) -> tuple[str, NewSession]:
        """Mint and store one fresh session for an account.

        Args:
            owner_id: Owner the session is issued for.

        Returns:
            The cookie token and the row that was written. A fresh token, session identifier and
            CSRF token are minted every time, so a session presented on the request is never reused
            (session-fixation defence) and two sign-ins never share a row.
        """
        now = _utc_now()
        token = mint_session_token()
        session = NewSession(
            session_id=mint_session_id(),
            token_hash=hash_session_token(token),
            csrf_token=mint_csrf_token(),
            issued_at=now,
            expires_at=now + SESSION_LIFETIME,
        )
        self._store.open_session(owner_id, session)
        return token, session


def _principal(owner_id: str, email: str, session: NewSession) -> SessionPrincipal:
    """Build the principal of a session that has just been written.

    Args:
        owner_id: Owner the session belongs to.
        email: Owning account's address.
        session: Session that was written.

    Returns:
        The principal, with the stored expiry rendered exactly as the row holds it.
    """
    return SessionPrincipal(
        session_id=session.session_id,
        owner_id=owner_id,
        email=email,
        csrf_token=session.csrf_token,
        expires_at=timestamp_text(session.expires_at),
    )


def _principal_record(record: SessionRecord) -> SessionPrincipal:
    """Build the principal of a session read back from storage.

    Args:
        record: Session row joined with the owning account's email.

    Returns:
        The principal the request acts as. It is derived only from the stored row, so a client
        cannot influence its owner.
    """
    return SessionPrincipal(
        session_id=record.session_id,
        owner_id=record.owner_id,
        email=record.email,
        csrf_token=record.csrf_token,
        expires_at=record.expires_at,
    )


def csrf_token_matches(provided: str | None, expected: str) -> bool:
    """Compare a presented CSRF token with the session's token in constant time.

    Args:
        provided: Value of the `X-CSRF-Token` header, or `None` when it was absent.
        expected: The session row's `csrf_token`.

    Returns:
        True only when the header was present and equal. Both sides are compared as bytes, because
        `hmac.compare_digest` refuses non-ASCII text and a caller-controlled header may hold any
        byte the transport accepted.
    """
    if provided is None:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def unauthenticated_failure() -> PermissionFailure:
    """Build the one failure a request without a valid session receives.

    Returns:
        `UNAUTHENTICATED` with the fixed message. It carries no detail, so a caller cannot tell a
        missing cookie, an unknown token and an expired session apart.
    """
    return PermissionFailure(ErrorCode.UNAUTHENTICATED, AUTHENTICATION_REQUIRED_MESSAGE)


def csrf_failure() -> PermissionFailure:
    """Build the failure a request whose CSRF token does not match receives.

    Returns:
        `ACCESS_DENIED` with the fixed verification message. The session itself stays valid: only
        this request was refused, so a client that re-sends it with the right header succeeds.
    """
    return PermissionFailure(ErrorCode.ACCESS_DENIED, CSRF_REJECTED_MESSAGE)


def application_engine(request: Request) -> Engine:
    """Return the engine the application holds.

    Args:
        request: Request being handled. `create_app` stores the engine on `app.state` and disposes
            it in the application's lifespan, so no module-level engine exists.

    Returns:
        The application's engine. Building it opens no connection: a connection is opened by the
        first statement a route or the session lookup runs.

    Raises:
        RuntimeError: If the application holds no engine, which means the request reached a route
            through an application `create_app` did not build. That is a defect, reported as
            `INTERNAL` rather than as an authentication outcome.
    """
    engine = getattr(request.app.state, "engine", None)
    if not isinstance(engine, Engine):
        raise RuntimeError(MISSING_ENGINE_MESSAGE)
    return engine


def auth_service(engine: Annotated[Engine, Depends(application_engine)]) -> AuthService:
    """Provide one authentication service per request.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A service bound to that engine. Constructing it opens no connection.
    """
    return AuthService(engine)


def require_session(
    request: Request,
    engine: Annotated[Engine, Depends(application_engine)],
) -> SessionPrincipal:
    """Resolve the authenticated principal, or refuse the request.

    Args:
        request: Request being handled; its cookie and, for an unsafe method, its CSRF header are
            the only inputs read.
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        The principal the request acts as, derived only from the session row its cookie names.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) when the cookie is absent, unknown or expired —
            raised before any statement runs, so a request with no cookie cannot create a
            database file — or `ACCESS_DENIED` (403) when an unsafe request's `X-CSRF-Token`
            header does not match the session. The session stays valid in the CSRF case; only the
            request is refused.

    Notes:
        CSRF is checked here rather than in each route, so a route cannot forget it: every route
        that needs a principal gets the check for its unsafe methods automatically, and
        `GET`/`HEAD` stay token-free.
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        # Fail closed before the store is even asked: no cookie means no statement and no file.
        raise unauthenticated_failure()
    principal = AuthService(engine).resolve(token)
    if principal is None:
        raise unauthenticated_failure()
    if request.method in UNSAFE_METHODS:
        if not csrf_token_matches(request.headers.get(CSRF_HEADER_NAME), principal.csrf_token):
            raise csrf_failure()
    return principal


def owner_scope(principal: SessionPrincipal) -> Scope:
    """Build the authorisation scope of one authenticated principal.

    Args:
        principal: Session principal the request acts as.

    Returns:
        `Scope(owner_id=<principal owner>, journey_id=None)`. H1 has no journey-bound operation yet,
        so the journey is the explicit `None` the contract requires rather than an absent field; H2
        adds the journey-scoped dependency beside this one.

    Notes:
        This is the only construction of a `Scope` in the authentication module, so a route that
        issues a session and a route that resolves one report the same owner for the same session.
    """
    return Scope(owner_id=principal.owner_id, journey_id=None)


def principal_scope(principal: Annotated[SessionPrincipal, Depends(require_session)]) -> Scope:
    """Build the authorisation scope of the authenticated session.

    Args:
        principal: The session's principal, resolved by `require_session`.

    Returns:
        The scope `owner_scope` derives from that principal.

    Notes:
        This function is the principal-to-scope plumbing the engine will use: a route depends on it
        and passes the result to an operation, so no handler ever builds a scope from request data.
        FastAPI caches the `require_session` dependency per request, so a route that also depends on
        the principal resolves the session once.
    """
    return owner_scope(principal)


def set_session_cookie(response: Response, token: str) -> None:
    """Attach the session cookie to a response.

    Args:
        response: Response being built for a register or login success.
        token: Opaque session token; the value the browser stores and presents.

    Notes:
        `HttpOnly` keeps the value from script, `Secure` keeps it off a plain-HTTP connection,
        `SameSite=Lax` keeps a cross-site POST from carrying it, and `Path=/` scopes it to the whole
        origin with no `Domain` attribute, so it is a host cookie rather than a subdomain-wide one.
        `Max-Age` is the session lifetime, so the browser expires it in step with the row.
    """
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )


def expire_session_cookie(response: Response) -> None:
    """Expire the session cookie on a logout response.

    Args:
        response: Response being built for a logout success.

    Notes:
        The same name, path and attributes as `set_session_cookie` with an empty value and
        `Max-Age=0`; a browser matches the cookie on its name, path and domain, so reusing them is
        what makes the deletion apply to the cookie that was set.
    """
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=True,
        httponly=True,
        samesite="lax",
    )
