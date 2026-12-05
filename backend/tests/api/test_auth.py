"""H1 acceptance tests for local accounts, server-side sessions and the principal dependency.

Each test proves one acceptance item of task H1:

* registration writes exactly one owner, one account and one session, with an Argon2id hash and a
  token digest rather than anything replayable;
* a successful sign-in mints a fresh cookie, and a wrong password fails byte-identically to an
  unknown address;
* the session read reports the same owner and CSRF token, is not cacheable, and resolves
  `Scope(owner_id=<session owner>, journey_id=None)` through its dependency;
* logout with the session's CSRF token deletes the row, expires the cookie and leaves the old cookie
  refused, while a missing or wrong token is a 403 that leaves the session usable;
* an expired session is refused and removed, and a session survives a new application over the same
  database file (a simulated process restart);
* the cookie carries `HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`, no `Domain` and the session's
  `Max-Age`;
* a repeated registration conflicts without writing a second row;
* the credential bodies are validated into the normal failure envelope, with the email normalised
  to trimmed lowercase and the password never trimmed.

The database is a real file copied from the migrated session template, and every client is entered
as a context manager so the application lifespan disposes its engine and Windows releases the file.
Nothing here reaches the network: the suite's autouse guard would fail the test if it did.
"""

from __future__ import annotations

import hashlib
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Final, cast

import httpx
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select, update

from roleward.adapters.persistence.sqlite.engine import connection_scope, create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, OWNERS, SESSIONS
from roleward.api.app import create_app
from roleward.api.auth import (
    SESSION_COOKIE_NAME,
    SessionPrincipal,
    principal_scope,
    require_session,
)
from roleward.api.settings import Settings
from roleward.engine.contracts.scope import Scope

#: Environment name the suite's applications report. `test` is not `dev`, so the dev routes stay
#: off.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure`, and a standards-
#: respecting cookie jar declines to return a secure cookie over plain HTTP.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic address every account in this module uses. `example.test` is reserved, not routable
#: and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"

#: Synthetic password. It has spaces on purpose: the policy allows them and the value is never
#: trimmed, so a trimmed comparison would fail this test.
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: A second synthetic password, used where a different credential is needed.
OTHER_PASSWORD: Final[str] = "another long passphrase 01"


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; normally the migrated fixture copy.

    Returns:
        Validated settings for one test.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
    )


@contextmanager
def _client(database_path: Path) -> Generator[httpx.Client]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: SQLite file the application should use.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply. The
        context manager is what runs the application lifespan, so the engine's file handle is
        released when the block exits.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install; the
        cast restores the base its response members come from, exactly as the other API tests do.
    """
    with TestClient(create_app(_settings(database_path)), base_url=BASE_URL) as client:
        yield cast("httpx.Client", client)


@contextmanager
def _engine(database_path: Path) -> Generator[Engine]:
    """Yield a production-shaped engine for one database and dispose it afterwards.

    Args:
        database_path: Database file to open; the pragma listener is attached by the factory.

    Yields:
        The engine. Disposal releases the file handle and checkpoints the WAL sidecar.
    """
    engine = create_sqlite_engine(database_path)
    try:
        yield engine
    finally:
        engine.dispose()


def _register(client: httpx.Client, *, email: str = LEARNER_EMAIL) -> dict[str, object]:
    """Register the synthetic account and return the session view the response carried.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Address to register; the default is the module's synthetic learner.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post(
        "/api/v1/auth/register", json={"email": email, "password": LEARNER_PASSWORD}
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("dict[str, object]", result)


def _counts(database_path: Path) -> dict[str, int]:
    """Count the rows of the three tables registration writes.

    Args:
        database_path: Database file to read.

    Returns:
        The number of `owners`, `accounts` and `sessions` rows.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        return {
            "owners": int(
                connection.execute(select(func.count()).select_from(OWNERS)).scalar_one()
            ),
            "accounts": int(
                connection.execute(select(func.count()).select_from(ACCOUNTS)).scalar_one()
            ),
            "sessions": int(
                connection.execute(select(func.count()).select_from(SESSIONS)).scalar_one()
            ),
        }


def _stored_session(database_path: Path) -> tuple[str, str, str, str]:
    """Read the one stored session's token digest, CSRF token and timestamps.

    Args:
        database_path: Database file to read.

    Returns:
        The stored `token_hash`, `csrf_token`, `issued_at` and `expires_at` of the single row.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        row = connection.execute(
            select(
                SESSIONS.c.token_hash,
                SESSIONS.c.csrf_token,
                SESSIONS.c.issued_at,
                SESSIONS.c.expires_at,
            )
        ).one()
    return (row.token_hash, row.csrf_token, row.issued_at, row.expires_at)


def _expire_the_only_session(database_path: Path, *, expired_at: datetime) -> None:
    """Move the one stored session into the past so a lookup must refuse and delete it.

    Args:
        database_path: Database file to update.
        expired_at: New issue time; the expiry is set one hour later, so the check constraint's
            `expires_at > issued_at` invariant still holds and only the clock has moved.

    Notes:
        This is a deliberate direct write rather than a back door in the service: an expiry that
        needs twelve hours to prove would never be tested otherwise, and the row is the same row the
        service wrote.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        connection.execute(
            update(SESSIONS).values(
                issued_at=expired_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
                expires_at=(expired_at + timedelta(hours=1))
                .astimezone(UTC)
                .strftime("%Y-%m-%dT%H:%M:%S.%fZ"),
            )
        )
        connection.commit()


def _session_count(database_path: Path) -> int:
    """Count the session rows in one database.

    Args:
        database_path: Database file to read.

    Returns:
        The number of session rows.
    """
    with _engine(database_path) as engine, connection_scope(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(SESSIONS)).scalar_one())


def test_register_writes_one_owner_account_and_session_with_no_replayable_secret(
    migrated_db_path: Path,
) -> None:
    """Registration writes exactly three rows, an Argon2id hash and a token digest, not a token."""
    with _client(migrated_db_path) as client:
        view = _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)

    assert token, "registration must set the session cookie"
    assert _counts(migrated_db_path) == {"owners": 1, "accounts": 1, "sessions": 1}
    token_hash, csrf_token, issued_at, expires_at = _stored_session(migrated_db_path)

    with _engine(migrated_db_path) as engine, connection_scope(engine) as connection:
        password_hash = connection.execute(select(ACCOUNTS.c.password_hash)).scalar_one()
        email = connection.execute(select(ACCOUNTS.c.email)).scalar_one()

    assert password_hash.startswith("$argon2id$")
    assert password_hash != LEARNER_PASSWORD
    assert LEARNER_PASSWORD not in password_hash
    assert email == LEARNER_EMAIL
    assert token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert token_hash != token
    assert token not in token_hash
    # The CSRF token is stored in the clear on purpose: the session view returns it to its owner and
    # the header comparison needs the value, not a digest.
    assert csrf_token == view["csrf_token"]
    assert issued_at < expires_at
    assert view["owner_id"] == f"owner:{str(view['owner_id']).removeprefix('owner:')}"
    assert str(view["owner_id"]).startswith("owner:")


def test_login_mints_a_fresh_token_and_fails_identically_for_both_credential_errors(
    migrated_db_path: Path,
) -> None:
    """A sign-in never reuses a supplied cookie, and both credential failures are one answer."""
    with _client(migrated_db_path) as client:
        _register(client)
        first_token = client.cookies.get(SESSION_COOKIE_NAME)
        # Presenting a made-up cookie must not influence the sign-in at all.
        forged = "forged-token-that-is-not-a-session"
        response = client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL.upper(), "password": LEARNER_PASSWORD},
            headers={"Cookie": f"{SESSION_COOKIE_NAME}={forged}"},
        )
        login_token = response.json()["result"]
        assert isinstance(login_token, dict)
        cookie_after_login = response.headers.get("set-cookie", "")

    assert response.status_code == 200
    assert first_token
    assert f"{SESSION_COOKIE_NAME}={first_token}" not in cookie_after_login
    assert f"{SESSION_COOKIE_NAME}=" in cookie_after_login
    assert forged not in cookie_after_login
    # A sign-in opens one new session beside the one registration created: it neither reuses the
    # supplied cookie nor revokes a session another device may still be using.
    assert _session_count(migrated_db_path) == 2
    with _engine(migrated_db_path) as engine, connection_scope(engine) as connection:
        digests = set(connection.execute(select(SESSIONS.c.token_hash)).scalars().all())
    assert len(digests) == 2

    with _client(migrated_db_path) as client:
        unknown = client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@example.test", "password": LEARNER_PASSWORD},
            headers={"X-Request-ID": "identical-failure-probe"},
        )
        wrong = client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": "wrong horse battery staple"},
            headers={"X-Request-ID": "identical-failure-probe"},
        )

    assert unknown.status_code == wrong.status_code == 401
    assert unknown.content == wrong.content
    assert unknown.json()["result"] == {
        "code": "UNAUTHENTICATED",
        "message": "Authentication is required.",
        "details": {},
        "retryable": False,
        "schema_version": 1,
    }
    # The same request identifier is supplied to both calls, so every remaining header must match.
    assert {name: value for name, value in unknown.headers.items() if name.lower() != "date"} == {
        name: value for name, value in wrong.headers.items() if name.lower() != "date"
    }
    assert unknown.headers["WWW-Authenticate"] == "Session"


def test_the_session_route_reports_the_principal_and_resolves_its_scope(
    migrated_db_path: Path,
) -> None:
    """The session read returns the same session, is uncached, and resolves the documented scope."""
    application = create_app(_settings(migrated_db_path))
    captured: list[Scope] = []
    original_scope = principal_scope

    def capture_scope(
        principal: Annotated[SessionPrincipal, Depends(require_session)],
    ) -> Scope:
        """Delegate to the real dependency and keep the scope it built for the assertion."""
        scope = original_scope(principal)
        captured.append(scope)
        return scope

    application.dependency_overrides[principal_scope] = capture_scope
    try:
        with TestClient(application, base_url=BASE_URL) as raw_client:
            client = cast("httpx.Client", raw_client)
            registered = _register(client)
            response = client.get("/api/v1/auth/session")
    finally:
        application.dependency_overrides.clear()

    assert response.status_code == 200
    view = response.json()["result"]
    assert view["owner_id"] == registered["owner_id"]
    assert view["csrf_token"] == registered["csrf_token"]
    assert view["email"] == LEARNER_EMAIL
    assert response.headers["Cache-Control"] == "no-store"
    assert captured == [Scope(owner_id=str(registered["owner_id"]), journey_id=None)]


def test_logout_deletes_the_session_expires_the_cookie_and_replay_is_refused(
    migrated_db_path: Path,
) -> None:
    """A CSRF-protected logout ends the session; the cookie it expires no longer authenticates."""
    with _client(migrated_db_path) as client:
        view = _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)
        assert token

        refused = client.post("/api/v1/auth/logout", json={})
        assert refused.status_code == 403
        assert refused.json()["result"]["code"] == "ACCESS_DENIED"
        assert refused.json()["result"]["message"] == "The request could not be verified."
        # The refusal left the session usable, which the next call proves.
        assert client.get("/api/v1/auth/session").status_code == 200

        wrong = client.post(
            "/api/v1/auth/logout",
            json={},
            headers={"X-CSRF-Token": "not-the-session-token"},
        )
        assert wrong.status_code == 403
        assert wrong.json()["result"]["code"] == "ACCESS_DENIED"

        response = client.post(
            "/api/v1/auth/logout",
            json={},
            headers={"X-CSRF-Token": str(view["csrf_token"])},
        )

    assert response.status_code == 200
    assert response.json()["result"]["logged_out"] is True
    assert response.headers["Cache-Control"] == "no-store"
    set_cookie = response.headers["set-cookie"]
    assert set_cookie.startswith(f'{SESSION_COOKIE_NAME}="";')
    assert "Max-Age=0" in set_cookie
    assert _session_count(migrated_db_path) == 0

    with _client(migrated_db_path) as client:
        replay = client.get(
            "/api/v1/auth/session", headers={"Cookie": f"{SESSION_COOKIE_NAME}={token}"}
        )

    assert replay.status_code == 401
    assert replay.json()["result"]["code"] == "UNAUTHENTICATED"


def test_an_expired_session_is_refused_and_removed(migrated_db_path: Path) -> None:
    """A row whose expiry has passed is deleted by the lookup and answered as unauthenticated."""
    with _client(migrated_db_path) as client:
        _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)
        assert token
        _expire_the_only_session(migrated_db_path, expired_at=datetime(2020, 1, 1, tzinfo=UTC))

        response = client.get("/api/v1/auth/session")

    assert response.status_code == 401
    assert response.json()["result"]["code"] == "UNAUTHENTICATED"
    assert _session_count(migrated_db_path) == 0, "an expired row is removed on lookup"


def test_a_session_survives_a_new_application_over_the_same_database(
    migrated_db_path: Path,
) -> None:
    """A cookie stays valid across a restart: the session lives in SQLite, not process memory."""
    with _client(migrated_db_path) as first:
        registered = _register(first)
        token = first.cookies.get(SESSION_COOKIE_NAME)
        assert token

    # The first application's lifespan disposed its engine; this one opens the same file again.
    with _client(migrated_db_path) as second:
        response = second.get(
            "/api/v1/auth/session", headers={"Cookie": f"{SESSION_COOKIE_NAME}={token}"}
        )

    assert response.status_code == 200
    assert response.json()["result"]["owner_id"] == registered["owner_id"]
    assert response.json()["result"]["csrf_token"] == registered["csrf_token"]


def test_the_session_cookie_carries_the_documented_attributes(migrated_db_path: Path) -> None:
    """The cookie is HttpOnly, Secure, SameSite=Lax and path-scoped, with the lifetime as
    `Max-Age`."""
    with _client(migrated_db_path) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD},
        )

    assert response.status_code == 201
    set_cookie = response.headers["set-cookie"]
    attributes = {attribute.strip() for attribute in set_cookie.split(";")[1:]}

    assert set_cookie.startswith(f"{SESSION_COOKIE_NAME}=")
    assert "HttpOnly" in attributes
    assert "Secure" in attributes
    assert "SameSite=lax" in attributes
    assert "Path=/" in attributes
    assert "Max-Age=43200" in attributes
    assert not any(attribute.lower().startswith("domain=") for attribute in attributes)
    assert "csrf_token" not in set_cookie


def test_a_duplicate_registration_conflicts_without_writing_a_second_row(
    migrated_db_path: Path,
) -> None:
    """A repeated address is a 409 with a generic message and no second account or session."""
    with _client(migrated_db_path) as client:
        _register(client)
        first_token = client.cookies.get(SESSION_COOKIE_NAME)
        assert first_token
        response = client.post(
            "/api/v1/auth/register",
            json={"email": LEARNER_EMAIL.upper(), "password": OTHER_PASSWORD},
        )

    assert response.status_code == 409
    failure = response.json()["result"]
    assert failure["code"] == "IDEMPOTENCY_CONFLICT"
    assert failure["details"] == {}
    assert failure["retryable"] is False
    assert LEARNER_EMAIL not in response.text
    assert first_token not in response.text
    assert _counts(migrated_db_path) == {"owners": 1, "accounts": 1, "sessions": 1}


def test_the_credential_bodies_are_validated_into_the_failure_envelope(
    migrated_db_path: Path,
) -> None:
    """A rejected address or password is a 422 naming the field and never echoing the value."""
    with _client(migrated_db_path) as client:
        rejected = [
            ("email", {"email": "no-at-sign.example.test", "password": LEARNER_PASSWORD}),
            ("email", {"email": "two@at@example.test", "password": LEARNER_PASSWORD}),
            ("email", {"email": "no-dot@example", "password": LEARNER_PASSWORD}),
            ("email", {"email": "spaces in@example.test", "password": LEARNER_PASSWORD}),
            ("email", {"email": f"{'a' * 250}@example.test", "password": LEARNER_PASSWORD}),
            ("password", {"email": LEARNER_EMAIL, "password": "too short"}),
            ("password", {"email": LEARNER_EMAIL, "password": " " * 12}),
            ("password", {"email": LEARNER_EMAIL, "password": "a" * 129}),
        ]
        for field, body in rejected:
            response = client.post("/api/v1/auth/register", json=body)
            assert response.status_code == 422, body
            failure = response.json()["result"]
            assert failure["code"] == "INVALID_DOCUMENT"
            assert failure["details"] == {"field": f"body.{field}"}
            assert str(body["password"]) not in response.text

        # An owner or journey field in the body can never become a principal.
        invented = client.post(
            "/api/v1/auth/register",
            json={
                "email": LEARNER_EMAIL,
                "password": LEARNER_PASSWORD,
                "owner_id": "owner:0190f3a0-1111-7000-8000-abcdefabcdef",
            },
        )

    assert invented.status_code == 422
    assert invented.json()["result"]["details"] == {"field": "body.owner_id"}
    assert _counts(migrated_db_path) == {"owners": 0, "accounts": 0, "sessions": 0}


def test_the_email_is_normalised_and_the_password_is_not(migrated_db_path: Path) -> None:
    """A padded, mixed-case address registers as its trimmed lowercase form; a password is exact."""
    with _client(migrated_db_path) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={"email": f"  {LEARNER_EMAIL.upper()}  ", "password": LEARNER_PASSWORD},
        )
        assert response.status_code == 201
        assert response.json()["result"]["email"] == LEARNER_EMAIL

        # The same credential with different leading whitespace is a different password, so it is
        # refused rather than trimmed into a match.
        padded = client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": f" {LEARNER_PASSWORD}"},
        )
        exact = client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD},
        )

    assert padded.status_code == 401
    assert exact.status_code == 200


@pytest.mark.parametrize("path", ["/register", "/login"])
def test_a_credential_success_is_never_cached(migrated_db_path: Path, path: str) -> None:
    """Registering and signing in both answer with `Cache-Control: no-store`."""
    with _client(migrated_db_path) as client:
        if path == "/login":
            _register(client)
        response = client.post(
            f"/api/v1/auth{path}", json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD}
        )

    assert response.status_code in {200, 201}
    assert response.headers["Cache-Control"] == "no-store"
