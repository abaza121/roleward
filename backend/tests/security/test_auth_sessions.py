"""H1 security proof: fail-closed sessions, CSRF, and no credential on any outward surface.

Four properties are proven here, and each one closes a way the authentication layer could leak or
be bypassed rather than merely a way it could be wrong.

* **Fail closed without a database.** A request with no session cookie is answered 401 before any
  statement runs, so `/api/v1/auth/session` and `/api/v1/auth/logout` work on a host whose
  configured database file does not exist and do not create it. That is what keeps the
  documented-route secret sweep in `tests/security/test_secret_handling.py` green with its
  deliberately absent database path: its sweep now includes the auth routes.
* **No credential on an outward surface.** The password, the plaintext session token and the CSRF
  token are searched for in every log record a full register/sign-in/read/logout sequence produces,
  in the raw bytes of the database file and its WAL sidecar, in the exported OpenAPI document and
  in the generated TypeScript client. The database keeps the Argon2id hash and the token digest,
  and the CSRF token only because the session view deliberately returns it to its owner.
* **CSRF is required, and its failure is harmless.** An unsafe request without the session's
  `X-CSRF-Token` is a 403 with the fixed verification message, and the session remains valid
  afterwards.
* **The cookie is the only principal source.** Owner, journey and session identifiers sent in a
  query string or a header change nothing, and one owner's logout deletes that owner's row and no
  other.

Fixtures are synthetic (`@example.test` addresses and fixed passphrases); nothing here is a real
person's data and no test reaches the network.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from roleward.adapters.persistence.sqlite.engine import connection_scope, create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, SESSIONS
from roleward.api.app import create_app
from roleward.api.auth import SESSION_COOKIE_NAME, require_session
from roleward.api.settings import Settings
from roleward.dev import cli

#: Environment name these applications report; `test` keeps the dev-only routes out of the sweep.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use, so the `Secure` session cookie is returned by the cookie jar.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic address and password: reserved domain, no real person, no real credential.
LEARNER_EMAIL: Final[str] = "learner@example.test"
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: A second synthetic account, used to prove one logout cannot delete another owner's session.
OTHER_EMAIL: Final[str] = "second.learner@example.test"

#: Distinctive strings planted in rejected requests. Each is unique enough that finding it anywhere
#: but the request it was sent in would be a leak, which is what keeps the searches below honest.
PLANTED_PASSWORD: Final[str] = "planted-password-canary-0001"
PLANTED_CSRF: Final[str] = "planted-csrf-canary-0002"

#: Committed generated browser client, resolved from this file so the check works from any cwd.
GENERATED_CLIENT_PATH: Final[Path] = (
    Path(__file__).resolve().parents[3] / "frontend" / "src" / "api" / "generated.d.ts"
)


def _settings(db_path: Path) -> Settings:
    """Build fixture-mode settings that point at one database path.

    Args:
        db_path: SQLite path the application should use. It may not exist, which is the point of the
            fail-closed tests.

    Returns:
        Validated settings for one test.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=db_path,
        storage_path=db_path.parent / "private",
    )


@contextmanager
def _client(db_path: Path) -> Generator[httpx.Client]:
    """Serve one application over `db_path` and dispose it on exit.

    Args:
        db_path: SQLite path the application should use.

    Yields:
        A client whose cookie jar applies the browser's `Secure`/`SameSite` rules. Entering the
        client runs the lifespan, so the engine's file handle is released when the block exits.
    """
    with TestClient(create_app(_settings(db_path)), base_url=BASE_URL) as client:
        yield cast("httpx.Client", client)


@contextmanager
def _engine(database_path: Path) -> Generator[Engine]:
    """Yield a production-shaped engine for one database and dispose it afterwards.

    Args:
        database_path: Database file to open.

    Yields:
        The engine. Disposal releases the file handle and checkpoints the WAL sidecar.
    """
    engine = create_sqlite_engine(database_path)
    try:
        yield engine
    finally:
        engine.dispose()


def _register(client: httpx.Client, *, email: str = LEARNER_EMAIL) -> dict[str, object]:
    """Register one synthetic account and return the session view.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Address to register.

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


def _log_record_text(record: logging.LogRecord) -> str:
    """Render every field of one log record, so no part of it can hide a value.

    Args:
        record: Captured record.

    Returns:
        What a log sink would receive (formatted message and traceback) followed by every field the
        record holds, its `extra` members included.
    """
    formatted = logging.Formatter().format(record)
    fields = "\n".join(f"{name}={value!r}" for name, value in sorted(record.__dict__.items()))
    return f"{formatted}\n{fields}"


def _database_bytes(database_path: Path) -> bytes:
    """Read the database file and its SQLite sidecars as raw bytes.

    Args:
        database_path: Migrated database file.

    Returns:
        The concatenated bytes of the main file and of `-wal`/`-shm` when they exist. Searching raw
        storage catches a credential in any table, index, freelist page or uncheckpointed WAL frame,
        which a column-by-column query would miss.
    """
    contents: list[bytes] = []
    for suffix in ("", "-wal", "-shm"):
        path = database_path.with_name(database_path.name + suffix)
        if path.is_file():
            contents.append(path.read_bytes())
    return b"".join(contents)


def test_a_request_without_a_cookie_is_refused_without_creating_the_database(
    temp_db_path: Path,
) -> None:
    """A protected route answers 401 with no database file, and creates neither file nor dir."""
    absent = temp_db_path.parent / "absent" / "roleward.sqlite3"
    assert not absent.exists()

    with TestClient(create_app(_settings(absent)), base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        session = client.get("/api/v1/auth/session")
        logout = client.post("/api/v1/auth/logout", json={})
        health = client.get("/healthz")
        meta = client.get("/api/v1/meta")

    for response in (session, logout):
        assert response.status_code == 401
        assert response.json()["result"]["code"] == "UNAUTHENTICATED"
        assert response.json()["result"]["message"] == "Authentication is required."
        assert response.json()["result"]["details"] == {}
        assert response.headers["WWW-Authenticate"] == "Session"
    assert health.status_code == 200
    assert meta.status_code == 200
    assert not absent.exists(), "a request with no cookie must not create the database file"
    assert not absent.parent.exists(), "a request with no cookie must not create the directory"


def test_every_documented_route_answers_without_a_database_when_it_has_no_cookie(
    temp_db_path: Path,
) -> None:
    """Every documented route is reachable with no database file, which the sweep depends on."""
    absent = temp_db_path.parent / "swept" / "roleward.sqlite3"
    application = create_app(_settings(absent))
    paths = tuple(sorted(cast("dict[str, object]", application.openapi()["paths"])))
    assert "/api/v1/auth/session" in paths

    with TestClient(application, base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        statuses = {path: client.get(path).status_code for path in paths if "{" not in path}

    assert all(status < 500 for status in statuses.values()), statuses
    assert not absent.exists()
    assert not absent.parent.exists()


def test_no_log_record_field_carries_a_password_session_token_or_csrf_token(
    migrated_db_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A full auth sequence logs method, path and status only, never a credential or a token."""
    caplog.set_level(logging.DEBUG)
    with _client(migrated_db_path) as client:
        registered = _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)
        assert token
        client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": PLANTED_PASSWORD},
        )
        client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD},
        )
        client.get("/api/v1/auth/session")
        client.post("/api/v1/auth/logout", json={}, headers={"X-CSRF-Token": PLANTED_CSRF})
        client.post(
            "/api/v1/auth/logout",
            json={},
            headers={"X-CSRF-Token": str(registered["csrf_token"])},
        )

    secrets: tuple[str, ...] = (
        LEARNER_PASSWORD,
        PLANTED_PASSWORD,
        token,
        str(registered["csrf_token"]),
        PLANTED_CSRF,
    )
    assert caplog.records, "the sequence must produce log records for this sweep to mean anything"
    assert any(record.name == "roleward.api.access" for record in caplog.records)
    for record in caplog.records:
        text = _log_record_text(record)
        for value in secrets:
            assert value not in text, f"{record.name} leaked a credential"


def test_the_database_holds_no_plaintext_password_or_session_token(
    migrated_db_path: Path,
) -> None:
    """The file stores an Argon2id hash and a token digest; the password and token are absent."""
    with _client(migrated_db_path) as client:
        _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)
        assert token

    stored = _database_bytes(migrated_db_path)

    assert LEARNER_PASSWORD.encode("utf-8") not in stored
    assert token.encode("utf-8") not in stored
    with _engine(migrated_db_path) as engine, connection_scope(engine) as connection:
        password_hash = connection.execute(select(ACCOUNTS.c.password_hash)).scalar_one()
        token_hash = connection.execute(select(SESSIONS.c.token_hash)).scalar_one()

    assert password_hash.startswith("$argon2id$")
    assert token_hash == hashlib.sha256(token.encode("utf-8")).hexdigest()
    assert token_hash.encode("utf-8") in stored, "the digest is what the file is expected to hold"


def test_a_state_changing_session_route_requires_the_sessions_csrf_token(
    migrated_db_path: Path,
) -> None:
    """Logout without, or with a wrong, CSRF token is a 403 that leaves the session usable."""
    with _client(migrated_db_path) as client:
        registered = _register(client)
        missing = client.post("/api/v1/auth/logout", json={})
        wrong = client.post("/api/v1/auth/logout", json={}, headers={"X-CSRF-Token": PLANTED_CSRF})
        still_valid = client.get("/api/v1/auth/session")
        accepted = client.post(
            "/api/v1/auth/logout",
            json={},
            headers={"X-CSRF-Token": str(registered["csrf_token"])},
        )

    for refused in (missing, wrong):
        assert refused.status_code == 403
        assert refused.json()["result"]["code"] == "ACCESS_DENIED"
        assert refused.json()["result"]["message"] == "The request could not be verified."
        assert refused.json()["result"]["details"] == {}
        assert PLANTED_CSRF not in refused.text
    assert still_valid.status_code == 200
    assert accepted.status_code == 200


def test_every_state_changing_method_requires_the_sessions_csrf_token(
    migrated_db_path: Path,
) -> None:
    """PUT, PATCH, DELETE and POST need the token; GET and HEAD need none, on probe routes.

    No such route exists yet, so the check is proved against probe routes that depend on
    `require_session` exactly as a real one will. Without this, the guard would only be exercised by
    the one `POST` route H1 ships, and a later route could be added to the safe set by accident.
    """
    application = create_app(_settings(migrated_db_path))

    def probe() -> dict[str, bool]:
        """Answer a probe request that needs nothing but an authenticated principal."""
        return {"ok": True}

    methods = ("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE")
    for method in methods:
        application.add_api_route(
            f"/probe/{method.lower()}",
            probe,
            methods=[method],
            dependencies=[Depends(require_session)],
        )
    with TestClient(application, base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        registered = _register(client)
        csrf = str(registered["csrf_token"])
        results = {
            method: (
                client.request(method, f"/probe/{method.lower()}").status_code,
                client.request(
                    method, f"/probe/{method.lower()}", headers={"X-CSRF-Token": csrf}
                ).status_code,
            )
            for method in methods
        }

    assert results["GET"] == (200, 200)
    assert results["HEAD"] == (200, 200)
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert results[method] == (403, 200), (method, results[method])


def test_the_cookie_is_the_only_principal_source(migrated_db_path: Path) -> None:
    """Owner, journey and session identifiers in a query or a header change nothing at all."""
    with _client(migrated_db_path) as client:
        registered = _register(client)
        invented = "owner:0190f3a0-1111-7000-8000-abcdefabcdef"
        response = client.get(
            "/api/v1/auth/session",
            params={"owner_id": invented, "journey_id": "journey:0190f3a0-2222-7000-8000-abcdef"},
            headers={
                "X-Owner-Id": invented,
                "X-Journey-Id": "journey:0190f3a0-3333-7000-8000-abcdef",
                "X-Session-Id": "session:0190f3a0-4444-7000-8000-abcdef",
            },
        )

    assert response.status_code == 200
    view = response.json()["result"]
    assert view["owner_id"] == registered["owner_id"]
    assert invented not in response.text
    assert "journey_id" not in view


def test_one_owners_logout_leaves_another_owners_session_alone(migrated_db_path: Path) -> None:
    """Two accounts never share a session row, and deleting one leaves the other usable."""
    with _client(migrated_db_path) as first, _client(migrated_db_path) as second:
        first_view = _register(first)
        second_view = _register(second, email=OTHER_EMAIL)

        assert first_view["owner_id"] != second_view["owner_id"]
        logout = first.post(
            "/api/v1/auth/logout",
            json={},
            headers={"X-CSRF-Token": str(first_view["csrf_token"])},
        )
        survivor = second.get("/api/v1/auth/session")
        gone = first.get("/api/v1/auth/session")

    assert logout.status_code == 200
    assert survivor.status_code == 200
    assert survivor.json()["result"]["owner_id"] == second_view["owner_id"]
    assert gone.status_code == 401

    with _engine(migrated_db_path) as engine, connection_scope(engine) as connection:
        remaining = int(connection.execute(select(func.count()).select_from(SESSIONS)).scalar_one())
    assert remaining == 1


def test_no_auth_failure_echoes_a_submitted_credential(migrated_db_path: Path) -> None:
    """A rejected sign-in and a rejected CSRF header answer fixed text and never the input."""
    with _client(migrated_db_path) as client:
        _register(client)
        rejected_login = client.post(
            "/api/v1/auth/login",
            json={"email": LEARNER_EMAIL, "password": PLANTED_PASSWORD},
        )
        rejected_csrf = client.post(
            "/api/v1/auth/logout",
            json={},
            headers={"X-CSRF-Token": PLANTED_CSRF},
        )

    assert rejected_login.status_code == 401
    assert rejected_login.json()["result"]["message"] == "Authentication is required."
    assert PLANTED_PASSWORD not in rejected_login.text
    assert rejected_csrf.status_code == 403
    assert PLANTED_CSRF not in rejected_csrf.text


def test_the_exported_document_and_generated_client_carry_no_credential_value(
    migrated_db_path: Path,
) -> None:
    """OpenAPI and the generated client describe the fields and contain no issued value."""
    with _client(migrated_db_path) as client:
        registered = _register(client)
        token = client.cookies.get(SESSION_COOKIE_NAME)
        assert token

    exported = cli.render_openapi()

    # The search is not vacuous: the document names the field the value would be found under.
    assert '"csrf_token"' in exported
    assert "/api/v1/auth/session" in exported
    for value in (LEARNER_PASSWORD, token, str(registered["csrf_token"])):
        assert value not in exported
    if GENERATED_CLIENT_PATH.is_file():
        generated = GENERATED_CLIENT_PATH.read_text(encoding="utf-8")
        assert "csrf_token" in generated
        for value in (LEARNER_PASSWORD, token, str(registered["csrf_token"])):
            assert value not in generated
