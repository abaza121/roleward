"""An unverified write to the I5 profile, goal and note routes is refused before any work happens.

The feature routers the goal layer added are unmounted today, so the H1 CSRF guard — checked once in
`require_session`, per ADR-004 D-05 — has never been exercised through them. This module states the
security property their membership implies, once for every unsafe route they declare rather than
duplicating the two-actor invariant suite. The three note paths on the mounted notebook router are
included beside them: the router is mounted, but the guard is one dependency and an unverified write
to a mounted path is the case a hostile origin actually reaches.

* **The verification gate is first.** A request with a live session but no `X-CSRF-Token`, or with a
  token that is not the session's, is `403` with `ACCESS_DENIED` and the fixed verification message.
  A request with no session at all is `401` with `UNAUTHENTICATED`. In both cases the operation
  surface is never reached — proved by a stub that fails the test if any method is called — so an
  unverified request cannot read a stored version, parse a body or derive anything.
* **The gate precedes the journey and the body.** A CSRF-less write aimed at another owner's journey
  is `403`, not `404`, so the verification gate cannot be used to learn whether a journey exists. A
  CSRF-less write whose body is past the route's byte cap is `403`, not `413`, so the gate is not
  bypassed by submitting something the body gate would refuse. Every note path is probed both ways:
  a create and an update against another owner's journey, and an update against a note identifier
  that owner does not hold.
* **Nothing is written.** Every table the routers could write is counted before and after, and the
  session remains valid afterwards, so a refusal leaves no row, no run, no projection and no replay
  key behind. The note paths are covered by the same count, which is what proves an unverified
  create or update stored no note version and no notebook reference.

The application is the same minimal authenticated one the API tests build: the routers, the
application's own middleware, error handlers and throttle, and a migrated database copy. Everything
is synthetic and offline; no test opens a socket or reaches a provider.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    EVENTS,
    GOALS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    NOTEBOOKS,
    OPERATION_RUNS,
    OWNERS,
    PROJECTIONS,
    RECORDS,
    SESSIONS,
    SKILL_PROFILES,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.goal import GOAL_SURFACE_ATTRIBUTE
from roleward.api.middleware import REQUEST_ID_HEADER, add_http_middleware
from roleward.api.notebook import MAX_NOTE_BODY_BYTES, NOTEBOOK_SURFACE_ATTRIBUTE
from roleward.api.profile import PROFILE_SURFACE_ATTRIBUTE
from roleward.api.routes.goal import MAX_GOAL_BODY_BYTES
from roleward.api.routes.goal import router as goal_router
from roleward.api.routes.notebook import router as notebook_router
from roleward.api.routes.profile import MAX_PROFILE_BODY_BYTES
from roleward.api.routes.profile import router as profile_router
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.enums import ErrorCode

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the client uses. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)

#: Expiry of the seeded session, at the end of the representable clock so it cannot rot.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic address; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "i5-write-verification@example.test"

#: The principal, its session and the two journeys, one of which the caller does not own.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-e000-7000-8000-000000001001"
LEARNER_SESSION: Final[str] = "session:0190f3a0-e000-7000-8000-000000001002"
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-e000-7000-8000-000000001003"
FOREIGN_OWNER: Final[str] = "owner:0190f3a0-e000-7000-8000-000000001011"
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-e000-7000-8000-000000001013"

#: Opaque cookie token and CSRF token; synthetic and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-i5-write-verification-token"
LEARNER_CSRF: Final[str] = "synthetic-i5-write-verification-csrf"

#: A token that is not the session's, so a caller cannot satisfy the check by sending any header.
PLANTED_CSRF: Final[str] = "synthetic-i5-write-verification-planted-csrf"

#: The profile address, which carries no journey segment.
PROFILE_ADDRESS: Final[str] = "/api/v1/skill-profile"

#: A note identifier this module's fixture writes into a path, so an unverified update names a real
#: note shape rather than an arbitrary string. No row holds it, which is the point: the gate must
#: answer before the note is looked up at all.
NOTE_ID: Final[str] = "note:0190f3a0-e000-7000-8000-000000001021"

#: Status an unverified unsafe request answers with, and the closed code it carries.
CSRF_REFUSED_STATUS: Final[int] = 403
ACCESS_DENIED_CODE: Final[str] = ErrorCode.ACCESS_DENIED.value

#: Status a session-less request answers with, and the closed code it carries.
UNAUTHENTICATED_STATUS: Final[int] = 401
UNAUTHENTICATED_CODE: Final[str] = ErrorCode.UNAUTHENTICATED.value

#: Request correlation identifier every probe pins, so two responses differ only in what the
#: boundary under test caused.
PROBE_REQUEST_ID: Final[str] = "i5-write-verification-probe"

#: Every table an unverified write could reach, counted before and after each refusal. The notebook
#: family is the one the note routes add: a note save writes the note record and, when the journey's
#: notebook does not yet reference it, a new notebook version, so a refusal that reached the surface
#: would move one or both.
COUNTED_TABLES: Final[tuple[Table, ...]] = (
    OWNERS,
    SESSIONS,
    JOURNEYS,
    RECORDS,
    EVENTS,
    PROJECTIONS,
    SKILL_PROFILES,
    GOALS,
    OPERATION_RUNS,
    IDEMPOTENCY_KEYS,
    NOTEBOOKS,
)


@dataclass(slots=True)
class RecordingSurface:
    """A surface stand-in that fails the test if a route reaches it.

    The security property is that the verification gate runs before the operation surface, so the
    proof is that no method here is ever called. Every attribute access raises, which means a route
    that dispatched would fail loudly rather than answering a scripted document and passing.

    Attributes:
        calls: Names of the members that were reached, which must stay empty.
    """

    calls: list[str] = field(default_factory=list[str])

    def __getattr__(self, name: str) -> object:
        """Record the reached member and fail, so a dispatched request is a test failure.

        Args:
            name: Attribute the route asked for.

        Raises:
            AssertionError: Always. An unverified request must never reach the surface.
        """
        self.calls.append(name)
        raise AssertionError(f"an unverified write reached the operation surface: {name!r}")


@dataclass(frozen=True, slots=True)
class Harness:
    """The served application, its engine and the recording surfaces.

    Attributes:
        client: Client whose requests the fixture application answers.
        engine: Engine over this test's migrated database.
        surface: The surface stand-in both routers were given.
    """

    client: httpx.Client
    engine: Engine
    surface: RecordingSurface


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point one application at the test database.

    Args:
        database_path: Migrated SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so the run leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its pinned stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(engine: Engine, settings: Settings, surface: object) -> FastAPI:
    """Build the minimal authenticated application these probes drive.

    The goal and profile routers are included here and nowhere else: `create_app` mounts neither.
    The notebook router is included because it is mounted in a deployment, which is what makes an
    unverified note write a case a hostile origin really reaches. The middleware, the error
    handlers and the throttle are the application's own, so a refusal is rendered by the one mapper
    rather than by FastAPI's default.

    Args:
        engine: Engine over this test's migrated database, so session lookup works.
        settings: Validated settings the throttle and telemetry sink are derived from.
        surface: Surface to bind on `app.state` under every attribute name; it is a stand-in that
            fails if any of them is reached, so one object serves all three.

    Returns:
        The configured application with every router included.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, GOAL_SURFACE_ATTRIBUTE, surface)
    setattr(application.state, PROFILE_SURFACE_ATTRIBUTE, surface)
    setattr(application.state, NOTEBOOK_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(goal_router)
    application.include_router(profile_router)
    application.include_router(notebook_router)
    return application


def _seed(engine: Engine) -> None:
    """Seed the caller's account, session and journey, and a second owner's journey.

    Args:
        engine: This test's engine.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        for owner_id in (LEARNER_OWNER, FOREIGN_OWNER):
            connection.execute(sa.insert(OWNERS).values(owner_id=owner_id, created_at=issued_at))
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=LEARNER_OWNER,
                email=LEARNER_EMAIL,
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=LEARNER_SESSION,
                owner_id=LEARNER_OWNER,
                token_hash=hash_session_token(LEARNER_TOKEN),
                csrf_token=LEARNER_CSRF,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        for journey_id, owner_id, title in (
            (LEARNER_JOURNEY, LEARNER_OWNER, "Synthetic verification journey"),
            (FOREIGN_JOURNEY, FOREIGN_OWNER, "Synthetic foreign journey"),
        ):
            connection.execute(
                sa.insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="active",
                    title=title,
                    target_date=None,
                    hours_per_week=10,
                    capacity_minutes=[600],
                    updated_at=issued_at,
                    version=1,
                )
            )


def _row_counts(engine: Engine) -> dict[str, int]:
    """Count the rows of every table an unverified write could reach.

    Args:
        engine: This test's engine.

    Returns:
        The row count of each counted family, read in one transaction.
    """
    with read_transaction(engine) as connection:
        return {
            table.name: int(
                connection.execute(select(func.count()).select_from(table)).scalar_one()
            )
            for table in COUNTED_TABLES
        }


def _failure(response: httpx.Response) -> dict[str, object]:
    """Return one failure response's `result` document.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        Its `result` member, which is a mapping for every failure this module asserts on.
    """
    result = response.json()["result"]
    assert isinstance(result, dict), result
    return cast("dict[str, object]", result)


def _journey_address(journey: str, suffix: str) -> str:
    """Build one journey-scoped address.

    Args:
        journey: Journey the address names.
        suffix: Resource segment after the journey.

    Returns:
        The absolute path the route serves.
    """
    return f"/api/v1/journeys/{journey}{suffix}"


def _headers(*, csrf: str | None) -> dict[str, str]:
    """Build one request's headers, with or without a CSRF token.

    Args:
        csrf: Token to present, or `None` to present none at all.

    Returns:
        The cookie, the declared JSON media type, the pinned correlation identifier and — when one
        was given — the CSRF header.
    """
    headers = {
        "Cookie": f"{SESSION_COOKIE_NAME}={LEARNER_TOKEN}",
        "Content-Type": "application/json",
        REQUEST_ID_HEADER: PROBE_REQUEST_ID,
    }
    if csrf is not None:
        headers[CSRF_HEADER_NAME] = csrf
    return headers


def _notes_address(journey: str) -> str:
    """Build the note collection address of one journey.

    Args:
        journey: Journey the create write names.

    Returns:
        The request path of the listing read and the create write.
    """
    return _journey_address(journey, "/notes")


def _note_address(journey: str, note: str) -> str:
    """Build the update address of one note of one journey.

    Args:
        journey: Journey the note belongs to.
        note: `note:<uuid7>` identifier the path names.

    Returns:
        The request path of the update write.
    """
    return _journey_address(journey, "/notes") + f"/{note}"


def _unsafe_routes() -> tuple[tuple[str, str, Mapping[str, object]], ...]:
    """Return every unsafe route these routers declare, with a body it would accept.

    Returns:
        One `(method, address, body)` triple per route. The bodies are well-formed, so a refusal can
        only be the verification gate rather than a body-contract rejection. The three note paths
        are here because they are the newest unsafe additions: a create, an update, and a second
        update whose identifier names another owner's journey, which is the shape that would
        otherwise let an unverified caller probe whether a note exists.
    """
    return (
        (
            "PUT",
            PROFILE_ADDRESS,
            {"skills": [], "corrections": [], "expected_version": None},
        ),
        (
            "POST",
            _journey_address(LEARNER_JOURNEY, "/goal"),
            {
                "type": "role",
                "title": "Ship a retry-safe API",
                "outcome": "An API whose repeated request produces exactly one effect.",
                "expected_version": None,
            },
        ),
        (
            "PUT",
            _journey_address(LEARNER_JOURNEY, "/goal-targets"),
            {
                "add_skill_ids": ["skill:api-idempotency"],
                "remove_skill_ids": [],
                "learner_action": None,
                "expected_version": 1,
            },
        ),
        (
            "POST",
            _journey_address(LEARNER_JOURNEY, "/path/preview-change"),
            {"expected_path_version": 1, "goal_version": 1, "profile_version": 1},
        ),
        (
            "POST",
            _journey_address(LEARNER_JOURNEY, "/path/apply-change"),
            {
                "preview": {
                    "expected_path_version": 1,
                    "added": [],
                    "removed": [],
                    "reordered": [],
                    "minutes_delta": None,
                    "affected_evidence_ids": [],
                    "affected_rubric_ids": [],
                },
                "expected_path_version": 1,
                "approved": True,
            },
        ),
        (
            "POST",
            _notes_address(LEARNER_JOURNEY),
            {"text": "An unverified note that must never be stored."},
        ),
        (
            "PUT",
            _note_address(LEARNER_JOURNEY, NOTE_ID),
            {"text": "An unverified rewrite that must never be stored.", "expected_version": 1},
        ),
        (
            "PUT",
            _note_address(FOREIGN_JOURNEY, NOTE_ID),
            {"text": "An unverified rewrite of another journey's note.", "expected_version": 1},
        ),
    )


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[Harness]:
    """Serve both routers over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness. The context manager disposes the engine, so Windows releases the file.
    """
    settings = _settings(migrated_db_path)
    engine = create_sqlite_engine(migrated_db_path)
    surface = RecordingSurface()
    application = _build_app(engine, settings, surface)
    _seed(engine)
    try:
        with TestClient(application, base_url=BASE_URL) as raw_client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as other API tests do.
            yield Harness(client=cast("httpx.Client", raw_client), engine=engine, surface=surface)
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("method", "address", "body"),
    _unsafe_routes(),
    ids=lambda value: value if isinstance(value, str) else "",
)
def test_an_unverified_unsafe_request_is_refused_before_the_surface(
    harness: Harness, method: str, address: str, body: Mapping[str, object]
) -> None:
    """A missing or planted CSRF token is `403` and no operation is reached or written.

    Args:
        harness: The served application and the recording surfaces.
        method: Unsafe HTTP method the route serves.
        address: Request path.
        body: Well-formed body the route would accept with a verified session.
    """
    before = _row_counts(harness.engine)
    content = json.dumps(body, sort_keys=True).encode("utf-8")

    for csrf in (None, PLANTED_CSRF):
        refused = harness.client.request(
            method, address, content=content, headers=_headers(csrf=csrf)
        )
        assert refused.status_code == CSRF_REFUSED_STATUS, (address, csrf, refused.text)
        failure = _failure(refused)
        assert failure["code"] == ACCESS_DENIED_CODE, (address, csrf)
        # The refusal states nothing about the session, the journey or the body it was sent.
        assert failure["details"] == {}, (address, csrf)
        assert failure["retryable"] is False, (address, csrf)
        assert PLANTED_CSRF not in refused.text
        assert LEARNER_CSRF not in refused.text

    # No operation was reached, so nothing was read, derived or parsed.
    assert harness.surface.calls == []
    assert _row_counts(harness.engine) == before


def test_an_unverified_write_to_a_foreign_journey_is_refused_before_the_journey(
    harness: Harness,
) -> None:
    """A CSRF-less write aimed at another owner's journey is `403`, not the `404` of a scope miss.

    Args:
        harness: The served application and the recording surfaces.
    """
    before = _row_counts(harness.engine)
    body = {
        "type": "role",
        "title": "Ship a retry-safe API",
        "outcome": "An API whose repeated request produces exactly one effect.",
        "expected_version": None,
    }
    foreign = harness.client.post(
        _journey_address(FOREIGN_JOURNEY, "/goal"),
        content=json.dumps(body).encode("utf-8"),
        headers=_headers(csrf=None),
    )
    # A hostile origin cannot use a CSRF-less request to test whether a journey exists: both
    # answers are the gate's, so the journey is never looked up.
    assert foreign.status_code == CSRF_REFUSED_STATUS, foreign.text
    assert _failure(foreign)["code"] == ACCESS_DENIED_CODE
    assert harness.surface.calls == []
    assert _row_counts(harness.engine) == before


def test_an_unverified_note_write_is_refused_before_the_note_is_looked_up(
    harness: Harness,
) -> None:
    """A CSRF-less note write cannot tell an existing note from an absent one.

    The three note routes are the newest unsafe surface, and the update path is the one an
    unverified caller could otherwise use as an existence oracle: it names a note identifier. Every
    half is refused by the verification gate before the note is read, the body is decoded or the
    journey guard runs, so the answers are the same response whatever the identifier names. The
    stored note rows are compared, which is what proves an unverified create or update wrote nothing
    at all.

    Args:
        harness: The served application and the recording surfaces.
    """
    before = _row_counts(harness.engine)
    note_rows_before = _stored_note_rows(harness.engine)
    body = json.dumps({"text": "An unverified rewrite.", "expected_version": 1}).encode("utf-8")

    refusals = [
        harness.client.put(
            _note_address(LEARNER_JOURNEY, note_id), content=body, headers=_headers(csrf=None)
        )
        for note_id in (NOTE_ID, "note:0190f3a0-e000-7000-8000-0000000010ff")
    ]
    refusals.append(
        harness.client.put(
            _note_address(FOREIGN_JOURNEY, NOTE_ID), content=body, headers=_headers(csrf=None)
        )
    )
    refusals.append(
        harness.client.post(
            _notes_address(FOREIGN_JOURNEY),
            content=json.dumps({"text": "An unverified note."}).encode("utf-8"),
            headers=_headers(csrf=None),
        )
    )

    # Every half is the same refusal: the gate answers before the journey or the note is resolved.
    for refused in refusals:
        assert refused.status_code == CSRF_REFUSED_STATUS, refused.text
        assert _failure(refused)["code"] == ACCESS_DENIED_CODE
        assert _failure(refused)["details"] == {}
        assert "set-cookie" not in refused.headers
    assert len({refused.content for refused in refusals}) == 1
    # The operation surface was never reached and no note version was written.
    assert harness.surface.calls == []
    assert _stored_note_rows(harness.engine) == note_rows_before
    assert _row_counts(harness.engine) == before


def _stored_note_rows(engine: Engine) -> tuple[str, ...]:
    """Return every stored note version as `<note id>@<version>`, in a fixed order.

    Args:
        engine: This test's engine.

    Returns:
        One entry per stored note row, ordered by identifier and version. A note row only exists if
        the operation surface was reached, so an unchanged tuple is the write half of the proof.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            select(RECORDS.c.record_id, RECORDS.c.version)
            .where(RECORDS.c.record_type == "note")
            .order_by(RECORDS.c.record_id, RECORDS.c.version)
        ).all()
    return tuple(f"{row[0]}@{row[1]}" for row in rows)


def test_an_unverified_oversize_write_is_refused_by_the_gate_before_the_body_cap(
    harness: Harness,
) -> None:
    """A CSRF-less body past the route's byte cap is `403`, so the gate cannot be skipped.

    Args:
        harness: The served application and the recording surfaces.
    """
    before = _row_counts(harness.engine)
    profile_body = b'{"skills": [' + b"x" * (MAX_PROFILE_BODY_BYTES + 1024) + b"]}"
    goal_body = b'{"note": "' + b"x" * (MAX_GOAL_BODY_BYTES + 1024) + b'"}'
    note_body = b'{"text": "' + b"x" * (MAX_NOTE_BODY_BYTES + 1024) + b'"}'
    for method, address, content in (
        ("PUT", PROFILE_ADDRESS, profile_body),
        ("POST", _journey_address(LEARNER_JOURNEY, "/goal"), goal_body),
        ("POST", _journey_address(LEARNER_JOURNEY, "/path/preview-change"), goal_body),
        # The note paths carry their own cap, so an oversize note is the body gate a hostile origin
        # would try to reach first: the verification gate must answer instead of the 413.
        ("POST", _notes_address(LEARNER_JOURNEY), note_body),
        ("PUT", _note_address(LEARNER_JOURNEY, NOTE_ID), note_body),
        ("PUT", _note_address(FOREIGN_JOURNEY, NOTE_ID), note_body),
    ):
        refused = harness.client.request(
            method,
            address,
            content=content,
            headers={**_headers(csrf=None), "Content-Length": str(len(content))},
        )
        assert refused.status_code == CSRF_REFUSED_STATUS, (address, refused.text)
        assert _failure(refused)["code"] == ACCESS_DENIED_CODE, address
        # The body gate would have answered 413; the verification gate answered first.
        assert ErrorCode.PAYLOAD_TOO_LARGE.value not in refused.text, address
    assert harness.surface.calls == []
    assert _row_counts(harness.engine) == before


def test_a_session_less_unsafe_request_is_unauthenticated_on_every_router(
    harness: Harness,
) -> None:
    """A request with no session cookie is `401`, so the gate has two independent halves.

    Args:
        harness: The served application and the recording surfaces.
    """
    before = _row_counts(harness.engine)
    for method, address, body in _unsafe_routes():
        anonymous = harness.client.request(
            method,
            address,
            content=json.dumps(body).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                REQUEST_ID_HEADER: PROBE_REQUEST_ID,
                # A JSESSION-shaped cookie that names no live row is refused identically, because
                # the row is the authorisation rather than the cookie's presence.
                "Cookie": f"{SESSION_COOKIE_NAME}=synthetic-i5-verification-unknown",
            },
        )
        assert anonymous.status_code == UNAUTHENTICATED_STATUS, (address, anonymous.text)
        assert _failure(anonymous)["code"] == UNAUTHENTICATED_CODE, address
    assert harness.surface.calls == []
    assert _row_counts(harness.engine) == before


def test_the_session_stays_valid_after_a_refused_write(harness: Harness) -> None:
    """Only the refused request is rejected; the session it presented is untouched.

    The two refusals prove it without reading a route the minimal application does not mount: a
    request presenting this session's cookie but no token is `403` because the session *was*
    resolved, while the same request with no cookie at all is `401` because it was not. The stored
    session row is then compared with itself, so the refusal deleted and rewrote nothing.

    Args:
        harness: The served application and the recording surfaces.
    """
    sessions = SESSIONS
    with read_transaction(harness.engine) as connection:
        stored_before = [
            dict(row)
            for row in connection.execute(
                select(sessions).where(sessions.c.session_id == LEARNER_SESSION)
            ).mappings()
        ]
    content = json.dumps({"skills": [], "corrections": [], "expected_version": None}).encode(
        "utf-8"
    )

    refused = harness.client.put(PROFILE_ADDRESS, content=content, headers=_headers(csrf=None))
    assert refused.status_code == CSRF_REFUSED_STATUS, refused.text
    assert "set-cookie" not in refused.headers
    # The same cookie with no session behind it is a different refusal, so the `403` above means the
    # session was found and only the verification failed.
    unverifiable = harness.client.put(
        PROFILE_ADDRESS,
        content=content,
        headers={
            "Cookie": f"{SESSION_COOKIE_NAME}=synthetic-i5-verification-unknown",
            "Content-Type": "application/json",
            REQUEST_ID_HEADER: PROBE_REQUEST_ID,
        },
    )
    assert unverifiable.status_code == UNAUTHENTICATED_STATUS, unverifiable.text

    with read_transaction(harness.engine) as connection:
        stored_after = [
            dict(row)
            for row in connection.execute(
                select(sessions).where(sessions.c.session_id == LEARNER_SESSION)
            ).mappings()
        ]
    assert stored_after == stored_before
    assert harness.surface.calls == []
