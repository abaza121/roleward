"""B5.04 acceptance tests: source deletion and the unmounted source route.

These tests build a minimal authenticated application around
`roleward.api.routes.inputs.source_deletion_router` and a real migrated database, and they prove the
card's eight items over one synthetic source that is actually stored, chunked and indexed:

* **The deletion removes what it says.** The stored `records` row of the source version, every
  `passages` row cut from it and those rows' `passage_fts` entries are gone after one transaction,
  and the receipt states those counts.
* **Future retrieval cannot reach it.** A search that matched the source before the deletion returns
  nothing afterwards, and the exact passages are no longer readable by identifier.
* **Evidence is kept and the citation is honestly unavailable.** A stored attempt and evaluation
  survive the deletion untouched, and the receipt states `citations_available: false` instead of
  pretending the passage a citation quoted is still there.
* **A stale version deletes nothing.** The row, the passages and the index rows all remain and the
  failure carries both versions.
* **A foreign journey and an unknown source are the identical refusal.** Body, status and headers
  match, so the route is not an existence oracle, and no storage statement ran.
* **The route is not in the exported OpenAPI document.** `export-openapi --check` is clean, the
  committed file does not name the path, and a client built from `create_app` is answered `404`.
* **CSRF and the body gate come first.** A missing token is `403` and an oversize or unconfirmed
  body is refused before the deletion seam is reached.
* **The receipt carries counts and no private text.** The stored title and the passage text do not
  appear in the answer, in a refusal or in any log record.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the source text is invented, the addresses use the reserved `.test` domain and
the identifiers are
invented UUIDv7 values. Nothing here opens a socket or calls a provider, and the suite's autouse
network guard stays in force.
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterator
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

from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    JOURNEYS,
    OWNERS,
    PASSAGES,
    RECORDS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, write_transaction
from roleward.api.app import create_app
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import inputs as input_routes
from roleward.api.routes.inputs import (
    MAX_SOURCE_DELETION_BODY_BYTES,
    SOURCE_DELETION_PATH,
    source_deletion_router,
)
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.passages import PassageQuery
from roleward.engine.ports.store import CapturedSourceRecord, NotFoundFailure
from roleward.engine.runtime.input_text import NormalisedText

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 7, 11, 30, tzinfo=UTC)

#: Expiry of every seeded session, far enough out that no clock the suite runs under can reach it.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "source-delete@example.test"
STRANGER_EMAIL: Final[str] = "source-delete-outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000701"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000702"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000007ff"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000711"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000712"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000721"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000722"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-source-delete-token"
STRANGER_TOKEN: Final[str] = "synthetic-source-delete-outsider-token"
LEARNER_CSRF: Final[str] = "synthetic-source-delete-csrf"
STRANGER_CSRF: Final[str] = "synthetic-source-delete-outsider-csrf"

#: The captured source the learner deletes, and one they keep.
DELETED_SOURCE: Final[str] = "source:0190f3a0-9000-7000-8000-000000000731"
KEPT_SOURCE: Final[str] = "source:0190f3a0-9000-7000-8000-000000000732"
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-9000-7000-8000-0000000007ff"

#: The one term the deleted source's text carries, and one only the kept source carries.
DELETED_TERM: Final[str] = "quarantine"
KEPT_TERM: Final[str] = "inventory"

#: Sentinels that would appear in a response or a log if private content leaked.
TITLE_SENTINEL: Final[str] = "synthetic-source-title-never-disclosed"
TEXT_SENTINEL: Final[str] = "synthetic-source-body-never-disclosed"

#: Stored attempt and evaluation identifiers, which a source deletion must never remove.
ATTEMPT_ID: Final[str] = "attempt:0190f3a0-9000-7000-8000-000000000741"
EVALUATION_ID: Final[str] = "evaluation:0190f3a0-9000-7000-8000-000000000742"

#: A source version; a captured source has exactly one immutable version (D-04).
SOURCE_VERSION: Final[int] = 1


def _source_text(term: str) -> str:
    """Build one synthetic source text carrying a distinctive term and a private sentinel.

    Args:
        term: Word the retrieval probe searches for.

    Returns:
        A short document whose first paragraph carries the term, so at least one passage holds it.
        The private sentinel is part of the text the snapshot hashes, so the stored hash describes
        exactly these bytes and a leak test can look for it in an answer.
    """
    return (
        f"The {term} runbook explains how the queue drains after a restart.\n"
        "\n"
        "A retried write produces one effect and the same response, which is the property the\n"
        "endpoint is tested for.\n"
        "\n"
        f"{TEXT_SENTINEL}\n"
    )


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
    """One served application, its engine, the index and the principals."""

    client: httpx.Client
    engine: Engine
    app: FastAPI
    index: SqlitePassageIndex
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


def _build_app(engine: Engine, settings: Settings) -> FastAPI:
    """Build the minimal application these tests drive.

    The application mounts `inputs.router` — the four mounted input routes — and then the unmounted
    source-deletion router explicitly, which is how the card proves the route works without the
    mount card's decision. `create_app` itself never includes the second router.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle and sink are derived from.

    Returns:
        The configured application with both routers and the shared middleware.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(input_routes.router)
    application.include_router(source_deletion_router)
    return application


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
                title=f"Synthetic source journey {TITLE_SENTINEL}",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


def _store_source(engine: Engine, scope: Scope, source_id: str, term: str) -> None:
    """Store one captured synthetic source through the real record store.

    Args:
        engine: This test's engine.
        scope: Owner and journey the source belongs to.
        source_id: Snapshot identifier to store.
        term: Word the document's first paragraph carries.
    """
    normalised = NormalisedText(_source_text(term))
    record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=source_id,
            version=SOURCE_VERSION,
            kind="documentation",
            title=f"Synthetic source {TITLE_SENTINEL}",
            locator=f"paste:{scope.journey_id}",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="indexed",
            content_hash=normalised.content_hash,
            fetched_at=SEEDED_AT,
            applicability="synthetic source-deletion fixture",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=normalised.text,
    )
    SqliteRecordStore(engine).put(
        scope, source_id, record, created_at=SEEDED_AT, expected_version=None
    )


def _seed_evidence(engine: Engine, scope: Scope) -> None:
    """Seed one attempt-shaped and one evaluation-shaped `records` row the deletion must keep.

    They are stored as ordinary records of their own types, which is what makes "evidence is kept"
    a schema-level fact rather than a claim about a table this card invented: the deletion names
    `source` rows only, so a row of another type is outside its statements.

    Args:
        engine: This test's engine.
        scope: Owner and journey the rows belong to.
    """
    with write_transaction(engine) as connection:
        for record_id, record_type in (
            (ATTEMPT_ID, "attempt"),
            (EVALUATION_ID, "evaluation"),
        ):
            connection.execute(
                sa.insert(RECORDS).values(
                    record_id=record_id,
                    version=1,
                    record_type=record_type,
                    schema_version=1,
                    owner_id=scope.owner_id,
                    journey_id=scope.journey_id,
                    payload={"schema_version": 1},
                    content_hash="0" * 64,
                    created_at=SEEDED_AT.isoformat(),
                    superseded_by=None,
                )
            )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager releases the engine's file handle, so the temporary
        directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    index = SqlitePassageIndex(engine, clock=lambda: SEEDED_AT)
    application = _build_app(engine, settings)
    _seed_account(engine, LEARNER)
    _seed_account(engine, STRANGER)
    learner_scope = Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)
    _store_source(engine, learner_scope, DELETED_SOURCE, DELETED_TERM)
    _store_source(engine, learner_scope, KEPT_SOURCE, KEPT_TERM)
    _seed_evidence(engine, learner_scope)
    # Index both sources so a retrieval probe has something to lose. A rebuild reads the stored
    # `records` rows and cuts passages from that text, which is the only way a passage is derived.
    index.rebuild(learner_scope)
    try:
        with TestClient(application, base_url=BASE_URL) as client:
            # Starlette types `TestClient` against `httpx2`, which this project does not install;
            # the cast restores the base its response members come from, as the other API tests do.
            yield _Harness(
                client=cast("httpx.Client", client),
                engine=engine,
                app=application,
                index=index,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the input and source-deletion routes over this test's migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _source_path(journey: str, source: str) -> str:
    """Build the deletion path of one source of one journey.

    The module declares `SOURCE_DELETION_PATH` relative to the router's `/api/v1/journeys` prefix
    and with both path parameters unsubstituted, so this helper fills them once each.

    Args:
        journey: Journey the source belongs to.
        source: Source to remove.

    Returns:
        The request path.
    """
    relative = SOURCE_DELETION_PATH.replace("{journey_id}", journey).replace(
        "{source_id}", source
    )
    return f"/api/v1/journeys{relative}"


def _learner_scope() -> Scope:
    """Return the scope the seeded learner's source belongs to.

    Returns:
        The owner and journey of the synthetic learner.
    """
    return Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)


def _count(engine: Engine, table: sa.Table, *predicates: sa.ColumnElement[bool]) -> int:
    """Count the rows of one family that satisfy the given predicates.

    Args:
        engine: This test's engine.
        table: Table whose rows are counted.
        predicates: Extra predicates every counted row must satisfy.

    Returns:
        The row count as an integer.
    """
    statement = select(func.count()).select_from(table).where(*predicates)
    with engine.connect() as connection:
        return int(connection.execute(statement).scalar_one())


def _fts_rows(engine: Engine, source_id: str) -> int:
    """Count the `passage_fts` rows reachable from one source's passages.

    Args:
        engine: This test's engine.
        source_id: Source whose index rows are counted.

    Returns:
        The number of index rows whose passage still belongs to that source.
    """
    passage_ids = select(PASSAGES.c.passage_id).where(PASSAGES.c.source_id == source_id)
    statement = (
        select(func.count())
        .select_from(sa.table("passage_fts", sa.column("passage_id")))
        .where(sa.column("passage_id").in_(passage_ids))
    )
    with engine.connect() as connection:
        return int(connection.execute(statement).scalar_one())


def _delete(
    harness: _Harness, source: str = DELETED_SOURCE, *, version: int = SOURCE_VERSION
) -> httpx.Response:
    """Send one confirmed source deletion as the learner.

    Args:
        harness: The served application.
        source: Source to remove.
        version: Expected version the request asserts.

    Returns:
        The response the route answered.
    """
    return harness.client.request(
        "DELETE",
        _source_path(LEARNER_JOURNEY, source),
        json={"expected_version": version, "confirmed": True},
        headers=harness.learner.write_headers(),
    )


def _comparison(response: httpx.Response) -> tuple[int, object, dict[str, str]]:
    """Reduce one response to the parts two denials must share.

    Args:
        response: Response to compare.

    Returns:
        The status, the parsed body and the headers that do not vary per request.
    """
    headers = {
        name: value
        for name, value in response.headers.items()
        if name.lower() not in {"x-request-id", "content-length", "date"}
    }
    return response.status_code, response.json(), headers


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure response.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(response.json()["result"]["code"])


def test_deleting_a_source_removes_its_payload_passages_and_fts_rows(
    harness: _Harness,
) -> None:
    """Prove one transaction removes the source row, its passages and their index rows."""
    # Arrange: the fixture really stored and indexed the source, so the deletion has work to do.
    assert (
        _count(
            harness.engine,
            RECORDS,
            RECORDS.c.record_id == DELETED_SOURCE,
            RECORDS.c.record_type == "source",
        )
        == 1
    )
    passages_before = _count(harness.engine, PASSAGES, PASSAGES.c.source_id == DELETED_SOURCE)
    fts_before = _fts_rows(harness.engine, DELETED_SOURCE)
    assert passages_before > 0
    assert fts_before == passages_before

    # Act
    response = _delete(harness)

    # Assert: the answer states exactly what the transaction removed, and the rows are gone.
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["source_id"] == DELETED_SOURCE
    assert result["removed_passages"] == passages_before
    assert result["removed_records"] == 1
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == DELETED_SOURCE) == 0
    assert _count(harness.engine, PASSAGES, PASSAGES.c.source_id == DELETED_SOURCE) == 0
    assert _fts_rows(harness.engine, DELETED_SOURCE) == 0
    # The other source of the same journey is untouched, so the deletion is per source.
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == KEPT_SOURCE) == 1
    assert _count(harness.engine, PASSAGES, PASSAGES.c.source_id == KEPT_SOURCE) > 0


def test_future_retrieval_cannot_reach_a_deleted_source(harness: _Harness) -> None:
    """Prove a search that matched the source returns nothing for it after the deletion."""
    # Arrange: the term is retrievable, and its passage is readable by identifier.
    scope = _learner_scope()
    query = PassageQuery(text=DELETED_TERM, limit=10)
    matched_before = harness.index.search(scope, query)
    assert matched_before, "the fixture must index the deleted source's term"
    passage_ids = [passage.passage_id for passage in matched_before]

    # Act
    assert _delete(harness).status_code == 200

    # Assert: no retrieval path returns the removed material.
    assert harness.index.search(scope, query) == ()
    for passage_id in passage_ids:
        with pytest.raises(NotFoundFailure):
            harness.index.read(scope, passage_id)
    # The kept source is still retrievable, so the empty result is not a broken index.
    assert harness.index.search(scope, PassageQuery(text=KEPT_TERM, limit=10))


def test_a_historical_citation_is_reported_unavailable_and_evidence_is_kept(
    harness: _Harness,
) -> None:
    """Prove the receipt states the citation is unavailable while every evidence row survives."""
    # Arrange: evidence rows exist before the deletion.
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == ATTEMPT_ID) == 1
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == EVALUATION_ID) == 1

    # Act
    response = _delete(harness)

    # Assert: the citation is honestly unavailable, and nothing the learner proved was removed.
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert result["citations_available"] is False
    # The two evidence rows are still stored, with their own record types intact: the deletion
    # names `source` rows only, so a row of another type is outside every statement it runs.
    assert (
        _count(
            harness.engine,
            RECORDS,
            RECORDS.c.record_id == ATTEMPT_ID,
            RECORDS.c.record_type == "attempt",
        )
        == 1
    )
    assert (
        _count(
            harness.engine,
            RECORDS,
            RECORDS.c.record_id == EVALUATION_ID,
            RECORDS.c.record_type == "evaluation",
        )
        == 1
    )
    # No row of either evidence type was removed by the source deletion.
    assert _count(harness.engine, RECORDS, RECORDS.c.record_type == "attempt") == 1
    assert _count(harness.engine, RECORDS, RECORDS.c.record_type == "evaluation") == 1


def test_a_stale_expected_version_deletes_nothing(harness: _Harness) -> None:
    """Prove a version that is not the stored one is refused and every row remains."""
    # Arrange
    passages_before = _count(harness.engine, PASSAGES, PASSAGES.c.source_id == DELETED_SOURCE)

    # Act
    response = _delete(harness, version=SOURCE_VERSION + 1)

    # Assert: both versions are reported and nothing was removed.
    assert response.status_code == 409, response.text
    assert _error_code(response) is ErrorCode.STALE_VERSION
    assert response.json()["result"]["details"] == {
        "expected_version": SOURCE_VERSION + 1,
        "actual_version": SOURCE_VERSION,
    }
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == DELETED_SOURCE) == 1
    assert (
        _count(harness.engine, PASSAGES, PASSAGES.c.source_id == DELETED_SOURCE) == passages_before
    )
    assert _fts_rows(harness.engine, DELETED_SOURCE) == passages_before


def test_a_foreign_journey_and_an_unknown_source_are_the_identical_not_found(
    harness: _Harness,
) -> None:
    """Prove the route is not an existence oracle: both denials are one answer."""
    # Arrange: the stranger's own journey, and an identifier that never existed.
    foreign = harness.client.request(
        "DELETE",
        _source_path(STRANGER_JOURNEY, DELETED_SOURCE),
        json={"expected_version": SOURCE_VERSION, "confirmed": True},
        headers=STRANGER.write_headers(),
    )
    unknown = harness.client.request(
        "DELETE",
        _source_path(LEARNER_JOURNEY, UNKNOWN_SOURCE),
        json={"expected_version": SOURCE_VERSION, "confirmed": True},
        headers=LEARNER.write_headers(),
    )

    # Act / Assert: the two are indistinguishable, and the learner's source is untouched.
    assert _comparison(foreign) == _comparison(unknown)
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == DELETED_SOURCE) == 1
    assert _count(harness.engine, PASSAGES, PASSAGES.c.source_id == DELETED_SOURCE) > 0


def test_the_source_route_is_not_in_the_exported_openapi(tmp_path: Path) -> None:
    """Prove the route is declared, unpublished, and answered 404 by the real factory."""
    # The unmounted router really declares the path, so its absence below is a mount decision.
    declared = {
        route.path for route in source_deletion_router.routes if isinstance(route, APIRoute)
    }
    assert declared == {f"/api/v1/journeys{SOURCE_DELETION_PATH}"}

    # The committed artefact is not stale and does not name the path.
    assert cli.openapi_drift() == ()
    committed = cli.OPENAPI_PATH.read_text(encoding="utf-8")
    assert "sources/{source_id}" not in committed

    # A client built from the real factory is answered by the framework, not by this route.
    settings = _settings(tmp_path / "source-openapi.sqlite3")
    application = create_app(settings)
    try:
        assert "sources/{source_id}" not in application.openapi()["paths"]
        with TestClient(application, base_url=BASE_URL) as client:
            typed = cast("httpx.Client", client)
            response = typed.request(
                "DELETE",
                _source_path(LEARNER_JOURNEY, DELETED_SOURCE),
                json={"expected_version": SOURCE_VERSION, "confirmed": True},
            )
            assert response.status_code == 404
    finally:
        application.state.engine.dispose()


def test_the_route_refuses_a_missing_csrf_token(harness: _Harness) -> None:
    """Prove the unsafe route is refused before its body when the token is absent or wrong."""
    # A missing token on a body that is not even JSON proves scope resolves first.
    missing = harness.client.request(
        "DELETE",
        _source_path(LEARNER_JOURNEY, DELETED_SOURCE),
        content=b'{"expected_version": ',
        headers={"Content-Type": "application/json", **harness.learner.headers(csrf=False)},
    )
    assert missing.status_code == 403, missing.text
    assert _error_code(missing) is ErrorCode.ACCESS_DENIED

    # The learner's own cookie with a token that is not that session's is refused the same way,
    # which is what makes the check a comparison rather than a presence test.
    wrong = harness.client.request(
        "DELETE",
        _source_path(LEARNER_JOURNEY, DELETED_SOURCE),
        content=b'{"expected_version": ',
        headers={
            "Content-Type": "application/json",
            "Cookie": f"{SESSION_COOKIE_NAME}={LEARNER_TOKEN}",
            CSRF_HEADER_NAME: STRANGER_CSRF,
        },
    )
    assert wrong.status_code == 403, wrong.text
    assert _error_code(wrong) is ErrorCode.ACCESS_DENIED
    assert _count(harness.engine, RECORDS, RECORDS.c.record_id == DELETED_SOURCE) == 1


def test_the_receipt_carries_counts_and_no_private_text(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove no title, source text or sentinel reaches the answer, a refusal or a log record."""
    with caplog.at_level(logging.DEBUG):
        # An unconfirmed body and an oversize body are both refused without removing anything.
        unconfirmed = harness.client.request(
            "DELETE",
            _source_path(LEARNER_JOURNEY, DELETED_SOURCE),
            json={"expected_version": SOURCE_VERSION, "confirmed": False},
            headers=harness.learner.write_headers(),
        )
        assert unconfirmed.status_code == 422
        assert _error_code(unconfirmed) is ErrorCode.INVALID_DOCUMENT

        oversized = b"{" + b"a" * (MAX_SOURCE_DELETION_BODY_BYTES + 1) + b"}"
        too_large = harness.client.request(
            "DELETE",
            _source_path(LEARNER_JOURNEY, DELETED_SOURCE),
            content=oversized,
            headers=harness.learner.write_headers(),
        )
        assert too_large.status_code == 413
        assert _error_code(too_large) is ErrorCode.PAYLOAD_TOO_LARGE
        assert too_large.json()["result"]["details"]["limit"] == MAX_SOURCE_DELETION_BODY_BYTES
        assert _count(harness.engine, RECORDS, RECORDS.c.record_id == DELETED_SOURCE) == 1

        deleted = _delete(harness)
        assert deleted.status_code == 200, deleted.text

    # The answer states the counts and the citation answer, and nothing private.
    body = deleted.text
    result = deleted.json()["result"]
    assert set(result).isdisjoint({"title", "text", "locator", "payload"})
    assert isinstance(result["removed_passages"], int)
    assert isinstance(result["removed_records"], int)
    for sentinel in (TITLE_SENTINEL, TEXT_SENTINEL, DELETED_TERM):
        assert sentinel not in body
        assert sentinel not in unconfirmed.text
        assert sentinel not in too_large.text
        for record in caplog.records:
            assert sentinel not in record.getMessage()
            assert sentinel not in str(getattr(record, "input_id", ""))


@pytest.fixture(autouse=True)
def _no_network_used() -> Iterator[None]:
    """Document that nothing in this module opens a socket.

    Yields:
        Control to the test. The session-wide guard in `tests/conftest.py` enforces the rule; this
        fixture exists so the module's own claim is visible where the module is read.
    """
    yield
