"""F-11 and F-12 security proof: a bounded sign-in throttle and an origin-bound session cookie.

Two findings from the H1 review are closed here, and each test proves a property rather than a code
path.

* **Guessing stops paying.** `SignInThrottle` counts failed sign-ins per normalised address and
  refuses a further attempt with `BUDGET_EXCEEDED`/429, a `Retry-After` header and the shared
  failure envelope. A successful sign-in clears the address's failures, failures older than the
  window stop counting, and an address may try again once its cooling-off has been served.
* **No existence oracle.** A registered and an unregistered address accumulate and are refused
  identically, answered with byte-identical bodies and the same `Retry-After`, because the counter
  is keyed on the submitted address and never on whether an account exists. A refused attempt enters
  no password verification at all.
* **The cookie is origin-bound.** The session cookie is `__Host-roleward_session` with `Secure`,
  `Path=/`, no `Domain`, `HttpOnly` and `SameSite=Lax` — exactly the set the `__Host-` prefix
  requires — and logout expires that same cookie.
* **The budget is configuration, not a constant.** The three typed settings carry documented
  implementation defaults (five failures inside fifteen minutes, refused for fifteen minutes); an
  operator can change them through the environment, and the application built from those settings is
  what throttles, so the values are not merely declared.

Time is driven by an injected clock through a `SignInThrottle` the test owns or overrides on the
application, so no test sleeps. Fixtures are synthetic `@example.test` addresses and fixed
passphrases; nothing here is a real person's data and no test reaches the network.
"""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient

from roleward.api import auth as auth_module
from roleward.api.app import create_app
from roleward.api.auth import (
    MISSING_THROTTLE_MESSAGE,
    SESSION_COOKIE_NAME,
    SIGN_IN_THROTTLED_MESSAGE,
    SignInThrottle,
    sign_in_throttle,
)
from roleward.api.errors import INTERNAL_MESSAGE
from roleward.api.settings import (
    DEFAULT_AUTH_FAILURE_WINDOW_SECONDS,
    DEFAULT_AUTH_LOCKOUT_SECONDS,
    DEFAULT_AUTH_MAX_FAILURES,
    Settings,
)

#: Environment name these applications report; `test` is not `dev`, so the dev routes stay off.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure`, and a standards-
#: respecting cookie jar declines to return a secure cookie over plain HTTP.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic registered address and password. `example.test` is reserved and never routable.
LEARNER_EMAIL: Final[str] = "learner@example.test"
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: Synthetic address with no account, used to prove the throttle treats it exactly like a real one.
UNKNOWN_EMAIL: Final[str] = "nobody@example.test"

#: A submitted password that matches nothing. It is long enough to reach the comparison, because a
#: sign-in body is never validated against the registration policy.
WRONG_PASSWORD: Final[str] = "definitely not the stored passphrase"

#: Session lifetime the cookie's `Max-Age` mirrors, in seconds.
SESSION_MAX_AGE_SECONDS: Final[int] = 43200

#: Instant the fake clock starts at. A fixed value keeps every assertion reproducible.
START: Final[datetime] = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)


class _FakeClock:
    """A settable clock, so a cooling-off period is exercised without sleeping.

    Attributes:
        _now: The instant the test last set.
    """

    def __init__(self, start: datetime) -> None:
        """Start the clock at one instant.

        Args:
            start: Timezone-aware instant the first reading returns.
        """
        self._now = start

    def __call__(self) -> datetime:
        """Return the instant the test last set.

        Returns:
            The current fake instant, which only `advance` changes.
        """
        return self._now

    def advance(self, seconds: float) -> None:
        """Move the clock forward.

        Args:
            seconds: Interval to add; fractional values exercise the round-up of a partial second.
        """
        self._now += timedelta(seconds=seconds)


def _settings(
    database_path: Path,
    *,
    max_failures: int = DEFAULT_AUTH_MAX_FAILURES,
    window_seconds: int = DEFAULT_AUTH_FAILURE_WINDOW_SECONDS,
    lockout_seconds: int = DEFAULT_AUTH_LOCKOUT_SECONDS,
) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; normally the migrated fixture copy.
        max_failures: Failed sign-ins one address may make before it is refused.
        window_seconds: Span those failures must fall inside to count together.
        lockout_seconds: Cooling-off a refused address serves.

    Returns:
        Validated settings for one test. The three throttle values are passed explicitly so a
        developer's exported `ROLEWARD_AUTH_*` values cannot change an expected result.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        auth_max_failures=max_failures,
        auth_failure_window_seconds=window_seconds,
        auth_lockout_seconds=lockout_seconds,
    )


def _throttle(
    clock: _FakeClock,
    *,
    max_failures: int = DEFAULT_AUTH_MAX_FAILURES,
    window_seconds: int = DEFAULT_AUTH_FAILURE_WINDOW_SECONDS,
    lockout_seconds: int = DEFAULT_AUTH_LOCKOUT_SECONDS,
) -> SignInThrottle:
    """Build a throttle driven by a fake clock.

    Args:
        clock: Settable clock the throttle reads instead of the process clock.
        max_failures: Failed sign-ins one address may make before it is refused.
        window_seconds: Span those failures must fall inside to count together.
        lockout_seconds: Cooling-off a refused address serves.

    Returns:
        The throttle, built exactly as the application builds its own apart from the clock.
    """
    return SignInThrottle(
        max_failures=max_failures,
        failure_window=timedelta(seconds=window_seconds),
        lockout=timedelta(seconds=lockout_seconds),
        clock=clock,
    )


@contextmanager
def _client(
    database_path: Path,
    *,
    throttle: SignInThrottle | None = None,
    raise_server_exceptions: bool = True,
) -> Generator[httpx.Client]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: SQLite file the application should use.
        throttle: Optional budget to substitute for the application's own, so a test can drive the
            clock. It replaces the `sign_in_throttle` dependency, which is how the real
            `auth_service` and the real routes stay under test.
        raise_server_exceptions: Whether the client re-raises an unhandled exception after the
            catch-all handler has produced its 500 envelope.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply. The
        context manager runs the application lifespan, so the engine's file handle is released when
        the block exits.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install; the
        cast restores the base its response members come from, exactly as the other API tests do.
    """
    application = create_app(_settings(database_path))
    if throttle is not None:
        application.dependency_overrides[sign_in_throttle] = lambda: throttle
    with TestClient(
        application, base_url=BASE_URL, raise_server_exceptions=raise_server_exceptions
    ) as client:
        yield cast("httpx.Client", client)


def _register(client: httpx.Client, *, email: str = LEARNER_EMAIL) -> None:
    """Register one synthetic account, leaving its session cookie in the jar.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Address to register; the default is the module's synthetic learner.
    """
    response = client.post(
        "/api/v1/auth/register", json={"email": email, "password": LEARNER_PASSWORD}
    )
    assert response.status_code == 201, response.text


def _login(client: httpx.Client, email: str, password: str) -> httpx.Response:
    """Attempt one sign-in and return the raw response.

    Args:
        client: Client presenting the attempt; its cookie jar is not consulted by the route.
        email: Address to sign in with.
        password: Password to submit, correct or not.

    Returns:
        The response, so a test can assert its status, body and headers together.
    """
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_the_throttle_refuses_after_the_default_budget(migrated_db_path: Path) -> None:
    """After the documented five failures the refusal is a 429 with the wait and the envelope."""
    clock = _FakeClock(START)
    with _client(migrated_db_path, throttle=_throttle(clock)) as client:
        _register(client)
        for attempt in range(DEFAULT_AUTH_MAX_FAILURES):
            rejected = _login(client, LEARNER_EMAIL, WRONG_PASSWORD)
            assert rejected.status_code == 401, (attempt, rejected.text)
            assert rejected.json()["result"]["code"] == "UNAUTHENTICATED"

        # Even the correct password is refused: the decision is taken before any verification.
        refused = _login(client, LEARNER_EMAIL, LEARNER_PASSWORD)

    assert refused.status_code == 429
    assert refused.headers["Retry-After"] == str(DEFAULT_AUTH_LOCKOUT_SECONDS)
    assert "WWW-Authenticate" not in refused.headers
    body = refused.json()
    assert body["status"] == "failed"
    assert body["result"] == {
        "code": "BUDGET_EXCEEDED",
        "message": SIGN_IN_THROTTLED_MESSAGE,
        "details": {"retry_after_seconds": DEFAULT_AUTH_LOCKOUT_SECONDS},
        "retryable": False,
        "schema_version": 1,
    }
    assert body["schema_version"] == 1
    # The refusal is the documented envelope, never a bare string, a traceback or a driver message.
    assert LEARNER_PASSWORD not in refused.text
    assert WRONG_PASSWORD not in refused.text
    assert "Traceback" not in refused.text
    assert "sqlite" not in refused.text.lower()


def test_a_registered_and_an_unregistered_address_are_refused_identically(
    migrated_db_path: Path,
) -> None:
    """Two addresses with the same failures get the same status, body bytes and `Retry-After`."""
    clock = _FakeClock(START)
    throttle = _throttle(clock, max_failures=2, lockout_seconds=600)
    with _client(migrated_db_path, throttle=throttle) as client:
        _register(client)
        refused: dict[str, httpx.Response] = {}
        for email in (LEARNER_EMAIL, UNKNOWN_EMAIL):
            for _ in range(2):
                assert _login(client, email, WRONG_PASSWORD).status_code == 401, email
            refused[email] = _login(client, email, WRONG_PASSWORD)

    known = refused[LEARNER_EMAIL]
    unknown = refused[UNKNOWN_EMAIL]
    assert known.status_code == unknown.status_code == 429
    assert known.content == unknown.content, "an unknown address must not be distinguishable"
    assert known.headers["Retry-After"] == unknown.headers["Retry-After"] == "600"
    assert known.json()["result"]["message"] == SIGN_IN_THROTTLED_MESSAGE
    assert known.json()["result"]["details"] == {"retry_after_seconds": 600}
    assert UNKNOWN_EMAIL not in known.text
    assert LEARNER_EMAIL not in known.text


def test_a_successful_sign_in_clears_the_addresses_failures(migrated_db_path: Path) -> None:
    """A correct password resets the counter, so two later failures are not a third and fourth."""
    clock = _FakeClock(START)
    throttle = _throttle(clock, max_failures=3, lockout_seconds=600)
    with _client(migrated_db_path, throttle=throttle) as client:
        _register(client)
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        accepted = _login(client, LEARNER_EMAIL, LEARNER_PASSWORD)
        assert accepted.status_code == 200, accepted.text

        # Without the reset, the first of these would already be the third counted failure.
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        # The third failure of the new run reaches the limit; the next attempt is refused.
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 429


def test_the_cooling_off_ends_when_the_configured_lockout_elapses(migrated_db_path: Path) -> None:
    """The refusal reports the remaining whole seconds and stops exactly when the lockout ends."""
    clock = _FakeClock(START)
    throttle = _throttle(clock, max_failures=2, lockout_seconds=600)
    with _client(migrated_db_path, throttle=throttle) as client:
        _register(client)
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401

        clock.advance(599)
        refused = _login(client, LEARNER_EMAIL, LEARNER_PASSWORD)
        assert refused.status_code == 429
        assert refused.headers["Retry-After"] == "1"
        assert refused.json()["result"]["details"] == {"retry_after_seconds": 1}

        clock.advance(1)
        allowed = _login(client, LEARNER_EMAIL, LEARNER_PASSWORD)
        assert allowed.status_code == 200, "an address may sign in once its cooling-off is served"


def test_failures_outside_the_window_stop_counting(migrated_db_path: Path) -> None:
    """A failure older than the window is forgotten, so it cannot combine with a later one."""
    clock = _FakeClock(START)
    throttle = _throttle(clock, max_failures=2, window_seconds=900, lockout_seconds=600)
    with _client(migrated_db_path, throttle=throttle) as client:
        _register(client)
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401

        clock.advance(901)
        # Without the window, the first of these would be the second counted failure and lock.
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 429


def test_a_refused_attempt_spends_no_password_verification(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request the throttle refuses never runs Argon2, so refusing costs no derivation."""
    attempts = {"count": 0}

    def counting_verify(password: str, password_hash: str) -> bool:
        """Record one verification attempt instead of paying for the key derivation.

        Args:
            password: Submitted password; unused, because this test only counts calls.
            password_hash: Stored hash; unused for the same reason.

        Returns:
            Always False, so every attempt is a failed sign-in.
        """
        del password, password_hash
        attempts["count"] += 1
        return False

    monkeypatch.setattr(auth_module, "verify_password", counting_verify)
    clock = _FakeClock(START)
    throttle = _throttle(clock, max_failures=2, lockout_seconds=600)
    with _client(migrated_db_path, throttle=throttle) as client:
        _register(client)
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        verified_before_refusal = attempts["count"]
        refused = _login(client, LEARNER_EMAIL, WRONG_PASSWORD)

    assert verified_before_refusal == 2
    assert refused.status_code == 429
    assert attempts["count"] == verified_before_refusal, (
        "a refused attempt must not verify a password"
    )


def test_the_session_cookie_is_origin_bound(migrated_db_path: Path) -> None:
    """The cookie carries the `__Host-` name and exactly the attributes that prefix requires."""
    with _client(migrated_db_path) as client:
        response = client.post(
            "/api/v1/auth/register",
            json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD},
        )

    assert response.status_code == 201
    set_cookie = response.headers["set-cookie"]
    attributes = {attribute.strip() for attribute in set_cookie.split(";")[1:]}
    value = set_cookie.split(";", 1)[0].partition("=")[2]

    assert SESSION_COOKIE_NAME == "__Host-roleward_session"
    assert SESSION_COOKIE_NAME.startswith("__Host-")
    assert set_cookie.startswith(f"{SESSION_COOKIE_NAME}=")
    assert value, "registration must set a session token"
    # The three attributes the `__Host-` prefix requires, plus the two the cookie keeps for privacy.
    assert "Secure" in attributes
    assert "Path=/" in attributes
    assert not any(attribute.lower().startswith("domain=") for attribute in attributes)
    assert "HttpOnly" in attributes
    assert "SameSite=lax" in attributes
    assert f"Max-Age={SESSION_MAX_AGE_SECONDS}" in attributes
    assert "csrf_token" not in set_cookie


def test_logout_expires_the_origin_bound_cookie(migrated_db_path: Path) -> None:
    """Logout clears the prefixed cookie with the same name, path and attributes that set it."""
    with _client(migrated_db_path) as client:
        registered = client.post(
            "/api/v1/auth/register",
            json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD},
        )
        assert registered.status_code == 201
        token = client.cookies.get(SESSION_COOKIE_NAME)
        assert token
        csrf = registered.json()["result"]["csrf_token"]
        response = client.post("/api/v1/auth/logout", json={}, headers={"X-CSRF-Token": csrf})
        replayed = client.get(
            "/api/v1/auth/session", headers={"Cookie": f"{SESSION_COOKIE_NAME}={token}"}
        )

    assert response.status_code == 200
    set_cookie = response.headers["set-cookie"]
    attributes = {attribute.strip() for attribute in set_cookie.split(";")[1:]}
    assert set_cookie.startswith(f'{SESSION_COOKIE_NAME}="";')
    assert "Max-Age=0" in attributes
    assert "Path=/" in attributes
    assert "Secure" in attributes
    assert "HttpOnly" in attributes
    assert "SameSite=lax" in attributes
    assert not any(attribute.lower().startswith("domain=") for attribute in attributes)
    assert replayed.status_code == 401


def test_each_application_keeps_its_own_failure_state(migrated_db_path: Path) -> None:
    """The counter lives in process memory: one application's refusals do not lock another's."""
    with _client(migrated_db_path) as first:
        _register(first)
        for _ in range(DEFAULT_AUTH_MAX_FAILURES):
            assert _login(first, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(first, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 429

    # A second application over the same database starts with an empty counter, which is exactly why
    # a restart or a second worker clears a lockout and why S4-04 has to own shared rate limiting.
    with _client(migrated_db_path) as second:
        assert _login(second, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401


def test_an_operator_can_change_the_throttle_through_the_environment(
    migrated_db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The typed settings are read from the environment and the application honours them."""
    monkeypatch.setenv("ROLEWARD_AUTH_MAX_FAILURES", "2")
    monkeypatch.setenv("ROLEWARD_AUTH_FAILURE_WINDOW_SECONDS", "60")
    monkeypatch.setenv("ROLEWARD_AUTH_LOCKOUT_SECONDS", "120")
    settings = Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=migrated_db_path,
        storage_path=migrated_db_path.parent / "private",
    )
    assert settings.auth_max_failures == 2
    assert settings.auth_failure_window_seconds == 60
    assert settings.auth_lockout_seconds == 120

    with TestClient(create_app(settings), base_url=BASE_URL) as raw_client:
        client = cast("httpx.Client", raw_client)
        _register(client)
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        assert _login(client, LEARNER_EMAIL, WRONG_PASSWORD).status_code == 401
        refused = _login(client, LEARNER_EMAIL, WRONG_PASSWORD)

    assert refused.status_code == 429
    assert refused.headers["Retry-After"] == "120"


def test_the_documented_defaults_are_implementation_values() -> None:
    """The defaults are five failures inside fifteen minutes, refused for fifteen minutes."""
    settings = Settings(_env_file=None)  # pyright: ignore[reportCallIssue]

    assert settings.auth_max_failures == 5
    assert settings.auth_failure_window_seconds == 900
    assert settings.auth_lockout_seconds == 900


def test_an_application_without_a_throttle_fails_loudly(migrated_db_path: Path) -> None:
    """A missing throttle is a wiring defect reported as `INTERNAL`, never a silent default."""
    application = create_app(_settings(migrated_db_path))
    del application.state.sign_in_throttle

    with TestClient(application, base_url=BASE_URL, raise_server_exceptions=False) as raw_client:
        client = cast("httpx.Client", raw_client)
        response = client.post(
            "/api/v1/auth/login", json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD}
        )

    assert response.status_code == 500
    body = response.json()
    assert body["result"]["code"] == "INTERNAL"
    assert body["result"]["message"] == INTERNAL_MESSAGE
    assert body["result"]["details"] == {}
    assert MISSING_THROTTLE_MESSAGE not in response.text
