"""I5.14 acceptance: the three note routes on the already-mounted notebook router.

The router is mounted, so these tests drive the **real factory** over a migrated database: the
session dependency, the CSRF check, the bounded-body gate, the shared failure envelope, the composed
notebook surface and the SQLite storage are all the production ones. What is synthetic is the data —
two accounts, two journeys and the note texts are literals.

Each test proves one item of the card:

* **The routes require a session.** A listing read and every write answer `401` with the shared
  envelope before the body is read.
* **A create without CSRF is refused and stores nothing.** The `403` is the session's own refusal,
  the row count is unchanged and the surface is never called.
* **A create returns `201` with its version.** The create mints the identifier, stores the text
  exactly as submitted and answers version 1; the listing then reads it newest first.
* **An update with the wrong version is `409` and keeps the stored text.** The stale-version
  refusal names both versions and the stored note is unchanged.
* **A note body over the bound is refused without reaching the surface.** The `413`/`422` answer is
  the transport's own gate, so nothing was parsed and nothing was stored.
* **The routes are mounted on the existing notebook router.** There is no second router: the three
  paths belong to the same `APIRouter` object as the pack, notebook, selection and passage paths,
  and the committed document publishes them.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    JOURNEYS,
    NOTEBOOKS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME, SESSION_COOKIE_NAME, hash_session_token
from roleward.api.notebook import MAX_NOTE_BODY_BYTES
from roleward.api.routes import notebook as notebook_routes
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.ports.store import RecordType
from roleward.engine.runtime.notebook import MAX_NOTE_TEXT_BYTES

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)

#: Expiry of every seeded session, far enough out that no clock the suite runs under can reach it.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "notes@example.test"
STRANGER_EMAIL: Final[str] = "notes-outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-0000000006a1"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-0000000006a2"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-4000-7000-8000-0000000006ff"

#: Owner, account and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-4000-7000-8000-0000000006b1"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-4000-7000-8000-0000000006b2"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-4000-7000-8000-0000000006c1"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-4000-7000-8000-0000000006c2"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-notes-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-notes-outsider-token"
LEARNER_CSRF: Final[str] = "synthetic-notes-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-notes-outsider-csrf-token"

#: The plan pin every seeded notebook row carries.
PLAN: Final[str] = "plan:0190f3a0-4000-7000-8000-0000000006d1"

#: Note identity and text. The identifier is written so a preview call is never needed to mint one.
NOTE: Final[str] = "note:0190f3a0-4000-7000-8000-0000000006e1"
UNKNOWN_NOTE: Final[str] = "note:0190f3a0-4000-7000-8000-0000000006ff"
NOTE_TEXT: Final[str] = "Re-read the container lifetime section before the next exercise."
UPDATED_TEXT: Final[str] = "The breaker example needs a second pass before the review."

#: The stranger's own note text, so the foreign identifier names a note that genuinely exists.
STRANGER_TEXT: Final[str] = "A note only the other journey holds."

#: A body that no route may parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"text": '


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns."""

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers

    def write_headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one JSON write.

        Args:
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        return {"Content-Type": "application/json", **self.headers(csrf=csrf)}


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_AUTH_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_AUTH_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine and the principals."""

    client: httpx.Client
    engine: Engine
    app: FastAPI
    learner: _Account
    stranger: _Account


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its stub does not declare it.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _seed_notebook(engine: Engine, account: _Account) -> None:
    """Seed the one notebook row a journey holds after its first selection revision.

    A note save references the note from the journey's notebook row in the same commit that writes
    the note, so the row has to exist for that reference to be observable. A journey reaches this
    state by any selection revision, and the invariant suite proves the note is still stored and
    listed on a journey that has no notebook row yet.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(NOTEBOOKS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                plan_id=PLAN,
                plan_version=1,
                selected_snapshot_ids=[],
                excluded_snapshot_ids=[],
                active_packs=[],
                note_ids=[],
                updated_at=SEEDED_AT.isoformat(),
                version=1,
            )
        )


def _seed_account(engine: Engine, account: _Account) -> None:
    """Seed one owner, its credential, its live session and its journey.

    Args:
        engine: This test's engine.
        account: Principal to insert, with the journey it owns.
    """
    issued_at = SEEDED_AT.isoformat()
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=account.owner_id, created_at=issued_at)
        )
        connection.execute(
            sa.insert(ACCOUNTS).values(
                owner_id=account.owner_id,
                email=account.email,
                password_hash="synthetic-not-a-password-hash",
                created_at=issued_at,
            )
        )
        connection.execute(
            sa.insert(SESSIONS).values(
                session_id=account.session_id,
                owner_id=account.owner_id,
                token_hash=hash_session_token(account.token),
                csrf_token=account.csrf,
                issued_at=issued_at,
                expires_at=SEEDED_EXPIRY.isoformat(),
            )
        )
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=account.journey,
                owner_id=account.owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic notes journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve the real application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager runs the lifespan, so the engine's file handle is released
        and on Windows the temporary directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    _seed_notebook(engine, LEARNER)
    application = create_app(settings)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        application.state.engine.dispose()
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the real application over this test's migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _notes_path(journey: str = LEARNER_JOURNEY) -> str:
    """Build the note collection path of one journey.

    Args:
        journey: Journey whose notes are read or created.

    Returns:
        The request path of the listing read and the create write.
    """
    return f"/api/v1/journeys/{journey}/notes"


def _note_path(note: str = NOTE, journey: str = LEARNER_JOURNEY) -> str:
    """Build the note path of one journey and one note.

    Args:
        note: `note:<uuid7>` note the path names.
        journey: Journey the note belongs to.

    Returns:
        The request path of the update write.
    """
    return f"/api/v1/journeys/{journey}/notes/{note}"


def _create(
    harness: _Harness,
    *,
    text: str = NOTE_TEXT,
    csrf: bool = True,
    account: _Account | None = None,
) -> httpx.Response:
    """Send one note create as the learner.

    Args:
        harness: The served application.
        text: Note text to submit.
        csrf: Whether to include the session's CSRF header.
        account: Principal to act as; the learner when omitted.

    Returns:
        The response the route answered.
    """
    acting = harness.learner if account is None else account
    return harness.client.post(
        _notes_path(acting.journey),
        json={"text": text},
        headers=acting.write_headers(csrf=csrf),
    )


def _update(
    harness: _Harness,
    *,
    version: int,
    text: str = UPDATED_TEXT,
    note: str = NOTE,
    account: _Account | None = None,
) -> httpx.Response:
    """Send one note update at an expected version.

    Args:
        harness: The served application.
        version: Version the client asserts it read.
        text: Replacement note text.
        note: `note:<uuid7>` note the path names.
        account: Principal to act as; the learner when omitted.

    Returns:
        The response the route answered.
    """
    acting = harness.learner if account is None else account
    return harness.client.put(
        _note_path(note, acting.journey),
        json={"text": text, "expected_version": version},
        headers=acting.write_headers(),
    )


def _note_rows(engine: Engine) -> tuple[str, ...]:
    """Return the identifiers of every stored `note` row, in identifier and version order.

    Args:
        engine: This test's engine.

    Returns:
        The stored note record identifiers, one entry per row version.
    """
    statement = (
        select(RECORDS.c.record_id)
        .where(RECORDS.c.record_type == RecordType.NOTE.value)
        .order_by(RECORDS.c.record_id, RECORDS.c.version)
    )
    with read_transaction(engine) as connection:
        return tuple(str(row[0]) for row in connection.execute(statement).all())


def _count(engine: Engine, table: sa.Table) -> int:
    """Count every row of one table.

    Args:
        engine: This test's engine.
        table: Table whose rows are counted.

    Returns:
        The row count as an integer.
    """
    statement = select(func.count()).select_from(table)
    with read_transaction(engine) as connection:
        return int(connection.execute(statement).scalar_one())


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure envelope.

    Args:
        response: A response the central mapper rendered.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(response.json()["result"]["code"])


def _result(response: httpx.Response) -> Mapping[str, object]:
    """Return the `result` member of one success envelope.

    Args:
        response: A success response in the shared envelope.

    Returns:
        The result document as a mapping.
    """
    body = cast("Mapping[str, object]", json.loads(response.text))
    document = body["result"]
    assert isinstance(document, dict)
    return cast("Mapping[str, object]", document)


def test_the_notes_routes_require_a_session(harness: _Harness) -> None:
    """Prove every note path answers `401` before the body is read."""
    for method, path in (
        ("GET", _notes_path()),
        ("POST", _notes_path()),
        ("PUT", _note_path()),
    ):
        response = harness.client.request(
            method,
            path,
            content=MALFORMED_BODY,
            headers={"Content-Type": "application/json"},
        )
        assert response.status_code == 401, (method, path, response.text)
        assert _error_code(response) is ErrorCode.UNAUTHENTICATED
    # No session meant no write, so the note family stayed empty.
    assert _note_rows(harness.engine) == ()


def test_creating_a_note_without_csrf_is_refused_and_stores_nothing(harness: _Harness) -> None:
    """Prove the create is refused for a missing CSRF token and writes nothing."""
    response = _create(harness, csrf=False)

    assert response.status_code == 403, response.text
    assert _error_code(response) is ErrorCode.ACCESS_DENIED
    assert _note_rows(harness.engine) == ()
    assert _count(harness.engine, NOTEBOOKS) == 1


def test_creating_a_note_returns_201_with_its_version(harness: _Harness) -> None:
    """Prove a create answers `201` with the minted identifier, the stored text and version 1."""
    response = _create(harness)

    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "no-store"
    created = _result(response)
    identifier = cast(str, created["id"])
    assert identifier.startswith("note:")
    assert created["text"] == NOTE_TEXT
    assert created["version"] == 1
    assert created["source_id"] is None
    assert created["objective_id"] is None
    # The identifier was minted by the server, not chosen by the body.
    assert identifier != NOTE
    assert _note_rows(harness.engine) == (identifier,)

    # The listing then reads it back, and the note is referenced from the notebook row exactly once.
    listing = harness.client.get(_notes_path(), headers=harness.learner.headers())
    assert listing.status_code == 200, listing.text
    document = _result(listing)
    notes = cast("list[Mapping[str, object]]", document["notes"])
    assert [note["id"] for note in notes] == [identifier]
    assert notes[0]["text"] == NOTE_TEXT
    assert notes[0]["version"] == 1
    assert document["document_version"] == 1

    statement = select(NOTEBOOKS.c.note_ids)
    with read_transaction(harness.engine) as connection:
        stored = connection.execute(statement).scalar_one()
    assert stored == [identifier]


def test_updating_a_note_with_the_wrong_version_is_409_and_keeps_the_stored_text(
    harness: _Harness,
) -> None:
    """Prove a stale version is `409` with both versions and the stored text is unchanged."""
    created = _create(harness)
    assert created.status_code == 201, created.text
    identifier = cast(str, _result(created)["id"])

    response = _update(harness, version=2, note=identifier)

    assert response.status_code == 409, response.text
    assert _error_code(response) is ErrorCode.STALE_VERSION
    details = response.json()["result"]["details"]
    assert details == {"expected_version": 2, "actual_version": 1}
    # The stored note keeps its text, and there is still only one version of it.
    assert _note_rows(harness.engine) == (identifier,)
    listing = harness.client.get(_notes_path(), headers=harness.learner.headers())
    notes = cast("list[Mapping[str, object]]", _result(listing)["notes"])
    assert notes[0]["text"] == NOTE_TEXT
    assert notes[0]["version"] == 1

    # The version the learner actually read is accepted and advances the note.
    accepted = _update(harness, version=1, note=identifier)
    assert accepted.status_code == 200, accepted.text
    assert _result(accepted)["version"] == 2
    assert _result(accepted)["text"] == UPDATED_TEXT
    # Advancing the note did not append a second notebook reference.
    statement = select(NOTEBOOKS.c.note_ids)
    with read_transaction(harness.engine) as connection:
        assert connection.execute(statement).scalar_one() == [identifier]


def test_a_note_body_over_the_bound_is_refused_without_reaching_the_surface(
    harness: _Harness,
) -> None:
    """Prove an oversize note is refused while the engine's own bound still guards the text."""
    # One byte past the transport cap is refused before the body is parsed at all.
    oversize = b'{"text": "' + b"x" * (MAX_NOTE_BODY_BYTES + 1) + b'"}'
    refused = harness.client.post(
        _notes_path(),
        content=oversize,
        headers=harness.learner.write_headers(),
    )
    assert refused.status_code == 413, refused.text
    assert _error_code(refused) is ErrorCode.PAYLOAD_TOO_LARGE

    # A body inside the transport cap but over the engine's byte bound is the engine's refusal,
    # which proves the two bounds are separate rules rather than one widened cap.
    over_engine_bound = "x" * (MAX_NOTE_TEXT_BYTES + 1)
    assert len(over_engine_bound.encode("utf-8")) < MAX_NOTE_BODY_BYTES
    engine_refusal = _create(harness, text=over_engine_bound)
    assert engine_refusal.status_code == 422, engine_refusal.text
    assert _error_code(engine_refusal) is ErrorCode.INVALID_DOCUMENT

    # Neither refusal stored anything, in any version.
    assert _note_rows(harness.engine) == ()
    statement = select(NOTEBOOKS.c.note_ids)
    with read_transaction(harness.engine) as connection:
        assert connection.execute(statement).scalar_one() == []


def test_a_payload_cannot_create_a_note_under_a_client_chosen_identifier(
    harness: _Harness,
) -> None:
    """Prove a caller-supplied `note:` id can address a stored note and can never create one.

    The catalogue's identifier rule allows `save_note` to name a note, because an update has to say
    which note it rewrites and the path segment carries that value. This test closes the hole that
    allowance could open: the runtime mints every identifier a note is *created* under, so a
    client-chosen value is only ever an address. Two halves prove it:

    * A `PUT` naming an identifier nothing holds is refused with the same `NOT_FOUND` body, status
      and headers as a foreign one, and nothing is stored — so the payload cannot conjure a record
      at a chosen identifier.
    * A `POST` create answers with an identifier the caller never sent, and the stored row was
      written from that minted value, so identity stays engine-owned.
    """
    # The caller's own chosen identifier is never accepted as a create target.
    unchosen = _create(harness)
    assert unchosen.status_code == 201, unchosen.text
    created_id = cast(str, _result(unchosen)["id"])
    assert created_id != NOTE
    assert created_id.startswith("note:")
    # The store holds the minted identifier and no row under the value the test could have supplied.
    assert _note_rows(harness.engine) == (created_id,)

    # The stranger first stores a real note under their own journey, so one identifier genuinely
    # exists and must not be addressable from the learner's scope.
    stranger_created = _create(harness, account=harness.stranger, text=STRANGER_TEXT)
    assert stranger_created.status_code == 201, stranger_created.text
    foreign_id = cast(str, _result(stranger_created)["id"])
    assert _note_rows(harness.engine) == tuple(sorted((created_id, foreign_id)))

    def _put(note: str) -> httpx.Response:
        """Attempt to rewrite one note from the learner's own journey.

        Args:
            note: Identifier the path names.

        Returns:
            The response the route answered.
        """
        return harness.client.put(
            _note_path(note),
            json={"text": UPDATED_TEXT, "expected_version": 1},
            headers=harness.learner.write_headers(),
        )

    unknown = _put(UNKNOWN_NOTE)
    foreign = _put(foreign_id)

    # An identifier nothing holds and an identifier that exists in another journey are one answer:
    # the same status, the same code and the same body, so the write is not an existence oracle.
    assert unknown.status_code == 404, unknown.text
    assert _error_code(unknown) is ErrorCode.NOT_FOUND
    assert foreign.status_code == unknown.status_code
    assert foreign.json() == unknown.json()

    # Neither refusal created or rewrote anything: the stranger's note still holds its own text.
    assert _note_rows(harness.engine) == tuple(sorted((created_id, foreign_id)))
    stranger_listing = harness.client.get(
        _notes_path(harness.stranger.journey), headers=harness.stranger.headers()
    )
    assert stranger_listing.status_code == 200, stranger_listing.text
    stranger_notes = cast("list[Mapping[str, object]]", _result(stranger_listing)["notes"])
    assert stranger_notes[0]["id"] == foreign_id
    assert stranger_notes[0]["text"] == STRANGER_TEXT
    assert stranger_notes[0]["version"] == 1


def test_the_notes_routes_are_mounted_on_the_existing_notebook_router() -> None:
    """Prove the three paths belong to the one notebook router and are published in the document."""
    declared = {
        (method, route.path)
        for route in notebook_routes.router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or set())
    }
    assert ("GET", "/api/v1/journeys/{journey_id}/notes") in declared
    assert ("POST", "/api/v1/journeys/{journey_id}/notes") in declared
    assert ("PUT", "/api/v1/journeys/{journey_id}/notes/{note_id}") in declared
    # There is no second notes router: the pack, notebook, selection and passage paths are declared
    # by the same one object, so the notebook keeps a single router.
    assert ("GET", "/api/v1/journeys/{journey_id}/notebook") in declared
    assert ("PUT", "/api/v1/journeys/{journey_id}/notebook/selection") in declared
    assert ("GET", "/api/v1/journeys/{journey_id}/passages/{span_id}") in declared

    committed = Path(cli.__file__).resolve().parents[2] / "openapi.json"
    document = cast("Mapping[str, object]", json.loads(committed.read_text(encoding="utf-8")))
    published = cast("Mapping[str, object]", document["paths"])
    for path in (
        "/api/v1/journeys/{journey_id}/notes",
        "/api/v1/journeys/{journey_id}/notes/{note_id}",
    ):
        assert path in published, path
    # The create is a 201 and the update documents the 409 the version rule produces.
    collection = cast("Mapping[str, object]", published["/api/v1/journeys/{journey_id}/notes"])
    create = cast("Mapping[str, object]", collection["post"])
    assert create["operationId"] == "createJourneyNote"
    assert "201" in cast("Mapping[str, object]", create["responses"])
    single = cast(
        "Mapping[str, object]", published["/api/v1/journeys/{journey_id}/notes/{note_id}"]
    )
    update = cast("Mapping[str, object]", single["put"])
    assert update["operationId"] == "updateJourneyNote"
    assert "409" in cast("Mapping[str, object]", update["responses"])
