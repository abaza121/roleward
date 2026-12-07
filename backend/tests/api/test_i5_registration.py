"""The mounted I5 surface (card W5.09a): registration, document, auth, CSRF and facade proofs.

`backend/openapi.json` is generated from the application factory, so a route that exists in a router
but is not mounted there is invisible to every client. These tests therefore prove eight things
about the mounted goal-layer surface rather than about the routers in isolation:

* the profile, goal and catalogue routers are mounted exactly once, so no path is served twice and
  no operation is shadowed by a second declaration;
* every I5 path in the committed document is routable on the application `create_app` builds — an
  unauthenticated request answers the shared `401`, never the `404` an unmounted path produces;
* a request without a session is `401` on every I5 path, so the mount did not weaken the session
  requirement the router modules state;
* an unsafe I5 request without the session's `X-CSRF-Token` is `403` and the table it would write is
  unchanged, so the refusal happens before any body is read or any row is stored;
* the five I5 writes that carry an expected version refuse a stale one with `409` and write nothing;
* the notes paths are served by the one `notebook` router, so no second notes router exists;
* the goal and profile routes answer the composed surface the factory published rather than a test
  double, proved by reading the published attributes and driving a real write through them;
* the facade dispatches `get_progress` through the live composition, so an operation a route reaches
  is the operation the catalogue bound rather than a service a test composed.

Everything is synthetic and offline: the migrated SQLite fixture from `tests/conftest.py`, fixture-
mode settings, the committed scripted gateway and the committed reviewed catalogue. No test reaches
a provider, a search host or another process's database.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.paths import SqliteSkillPathStore
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import GOALS, SKILL_PROFILES
from roleward.api.app import create_app
from roleward.api.goal import GOAL_SURFACE_ATTRIBUTE, GoalSurface
from roleward.api.profile import PROFILE_SURFACE_ATTRIBUTE, ProfileSurface
from roleward.api.routes import catalog as catalog_routes
from roleward.api.routes import goal as goal_routes
from roleward.api.routes import notebook as notebook_routes
from roleward.api.routes import profile as profile_routes
from roleward.api.routes.catalog import CATALOG_SERVICE_ATTRIBUTE
from roleward.api.settings import Settings
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.path import SkillPathVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.operation_registry import GET_PROGRESS

#: Environment the mounted surface is built under; `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the client builds requests against. `https` matters: the cookie is `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 9, 9, 30, tzinfo=UTC)

#: Expiry far enough out that no clock the suite runs under can reach it.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "i5-registration@example.test"
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: The ten I5 paths the mount card publishes, with the methods that serve them.
I5_ADDRESSES: Final[tuple[tuple[str, str], ...]] = (
    ("GET", "/api/v1/skill-profile"),
    ("PUT", "/api/v1/skill-profile"),
    ("GET", "/api/v1/journeys/{journey_id}/goal"),
    ("POST", "/api/v1/journeys/{journey_id}/goal"),
    ("PUT", "/api/v1/journeys/{journey_id}/goal-targets"),
    ("GET", "/api/v1/journeys/{journey_id}/goal-gap"),
    ("GET", "/api/v1/journeys/{journey_id}/path"),
    ("GET", "/api/v1/journeys/{journey_id}/path/progress"),
    ("POST", "/api/v1/journeys/{journey_id}/path/preview-change"),
    ("POST", "/api/v1/journeys/{journey_id}/path/apply-change"),
    ("GET", "/api/v1/skills"),
    ("GET", "/api/v1/goal-templates"),
)

#: The two notes addresses, served by the one already-mounted notebook router.
NOTES_ADDRESSES: Final[tuple[tuple[str, str], ...]] = (
    ("GET", "/api/v1/journeys/{journey_id}/notes"),
    ("POST", "/api/v1/journeys/{journey_id}/notes"),
    ("PUT", "/api/v1/journeys/{journey_id}/notes/{note_id}"),
)

#: Substitute value per path parameter, so a probe request reaches the route rather than failing
#: validation on a malformed identifier.
PATH_SUBSTITUTIONS: Final[Mapping[str, str]] = {
    "journey_id": "journey:0190f3a0-0000-7000-8000-0000000009a1",
    "note_id": "note:0190f3a0-0000-7000-8000-0000000009b1",
}

#: The stale expectation the five expected-version writes below state.
#:
#: `STALE_WRITES` is built by `stale_writes()` after the reviewed catalogue is read, because a goal
#: revision must add a skill the catalogue holds: an empty revision is `INVALID_DOCUMENT` before the
#: version is compared, so it would prove the wrong refusal.
STALE_PROFILE_VERSION: Final[int] = 99

#: Synthetic, catalogued skill the target revision adds so the version check is what refuses it.
CATALOGUED_SKILL: Final[str] = "skill:api-idempotency"


def _stale_writes() -> tuple[tuple[str, str, Mapping[str, object]], ...]:
    """Build the five I5 writes whose expected version is stale, with valid bodies.

    Returns:
        One `(method, template, body)` per expected-version write. Each body is otherwise valid, so
        the only reason the request can be refused is the stale expectation.
    """
    stale = STALE_PROFILE_VERSION
    return (
        (
            "PUT",
            "/api/v1/skill-profile",
            {"skills": [], "corrections": [], "expected_version": stale},
        ),
        (
            "POST",
            "/api/v1/journeys/{journey_id}/goal",
            {
                "type": "role",
                "title": "Ship a retry-safe API",
                "outcome": "An API whose repeated request produces exactly one effect.",
                "expected_version": stale,
            },
        ),
        (
            "PUT",
            "/api/v1/journeys/{journey_id}/goal-targets",
            {
                "add_skill_ids": [CATALOGUED_SKILL],
                "remove_skill_ids": [],
                "learner_action": None,
                "expected_version": stale,
            },
        ),
        (
            "POST",
            "/api/v1/journeys/{journey_id}/path/preview-change",
            {"expected_path_version": stale, "goal_version": 1, "profile_version": 1},
        ),
        (
            "POST",
            "/api/v1/journeys/{journey_id}/path/apply-change",
            {
                "preview": {
                    "expected_path_version": stale,
                    "added": [],
                    "removed": [],
                    "reordered": [],
                    "minutes_delta": None,
                    "affected_evidence_ids": [],
                    "affected_rubric_ids": [],
                },
                "expected_path_version": stale,
                "approved": True,
            },
        ),
    )


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that read no `.env` file and point at one test database.

    Args:
        database_path: SQLite file the application should serve.

    Returns:
        Validated settings with telemetry off, so no test leaves a file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(  # type: ignore[call-arg]
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode="off",
    )


@contextmanager
def _client(database_path: Path) -> Generator[httpx.Client]:
    """Serve one real application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should serve.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply. The
        context manager runs the lifespan, so the engine's file handle is released on exit.
    """
    with TestClient(create_app(_settings(database_path)), base_url=BASE_URL) as client:
        # Starlette types `TestClient` against `httpx2`, which this project does not install.
        yield cast("httpx.Client", client)


def _address(template: str) -> str:
    """Replace every path parameter of one route template with a submitted value.

    Args:
        template: Route path, for example `/api/v1/journeys/{journey_id}/goal`.

    Returns:
        The concrete address to request.
    """
    for parameter, value in PATH_SUBSTITUTIONS.items():
        template = template.replace(f"{{{parameter}}}", value)
    return template


def _register(client: httpx.Client) -> Mapping[str, object]:
    """Register one synthetic account and return the session view the response carried.

    Args:
        client: Client whose cookie jar receives the session cookie.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post(
        "/api/v1/auth/register", json={"email": LEARNER_EMAIL, "password": LEARNER_PASSWORD}
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _csrf(view: Mapping[str, object]) -> str:
    """Return the CSRF token an unsafe request must echo.

    Args:
        view: Session view a registration returned.

    Returns:
        The session's `csrf_token`.
    """
    token = view["csrf_token"]
    assert isinstance(token, str)
    return token


def _create_journey(client: httpx.Client, csrf: str) -> str:
    """Create one journey through the mounted transport and return its identifier.

    Args:
        client: Signed-in client.
        csrf: Session CSRF token.

    Returns:
        The `journey:<uuid7>` identifier the response names.
    """
    response = client.post(
        "/api/v1/journeys",
        json={
            "mode": "interview_sprint",
            "starts_on": "2026-01-05",
            "duration_weeks": 4,
            "hours_per_week": 10,
        },
        headers={"Idempotency-Key": "i5-registration-journey", "X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    journey_id = cast("Mapping[str, object]", result)["journey_id"]
    assert isinstance(journey_id, str)
    return journey_id


def _code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure response.

    Args:
        response: Failure response in the shared envelope.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(cast("str", response.json()["result"]["code"]))


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table of this database.

    Args:
        engine: Engine over this test's database.
        table: The table to count.

    Returns:
        The number of stored rows in that table.
    """
    statement = select(func.count()).select_from(table)
    with engine.connect() as connection:
        return connection.execute(statement).scalar_one()


def _declared(router: APIRouter) -> set[tuple[str, str]]:
    """Return every `(method, path)` one router declares.

    Args:
        router: The router to read; its `routes` tuple is the declaration table.

    Returns:
        The declared table, in lowercase methods.
    """
    return {
        (method.lower(), route.path)
        for route in router.routes
        if isinstance(route, APIRoute)
        for method in (route.methods or set[str]())
    }


def test_the_profile_goal_and_catalogue_routers_are_mounted_exactly_once(
    temp_db_path: Path,
) -> None:
    """Each I5 router is included once, so no path is served twice and none is shadowed."""
    application = create_app(_settings(temp_db_path))
    document = application.openapi()
    published = {
        (method.lower(), path)
        for path, item in cast("dict[str, object]", document["paths"]).items()
        for method in cast("dict[str, object]", item)
    }

    # Every declared I5 operation is published once: the union of the three routers' declarations is
    # compared with the document, and a repeated declaration is caught by the count below.
    declarations = [
        _declared(router)
        for router in (profile_routes.router, goal_routes.router, catalog_routes.router)
    ]
    for declared in declarations:
        assert declared <= published
    declared_i5 = [pair for declared in declarations for pair in declared]
    paths = cast("dict[str, object]", document["paths"])
    for method, path in I5_ADDRESSES:
        assert (method.lower(), path) in declared_i5, (method, path)
        assert declared_i5.count((method.lower(), path)) == 1, (method, path)
        assert path in paths, path

    # The factory includes each I5 router once: a second `include_router` call would appear as a
    # second included router over the same original module, which is the defect this card's own
    # rule forbids. The count is over the mounted table rather than over the declaration lists, so
    # a router whose module declares a route twice cannot hide behind a set.
    for module in (profile_routes, goal_routes, catalog_routes):
        included = sum(
            1
            for route in application.routes
            if getattr(route, "original_router", None) is module.router
        )
        assert included == 1, (module.__name__, included)


def test_every_i5_path_in_the_committed_document_is_routable(migrated_db_path: Path) -> None:
    """An unauthenticated request reaches every I5 route and is refused with the shared 401."""
    committed = json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8"))
    published = cast("dict[str, object]", committed["paths"])

    with _client(migrated_db_path) as client:
        for method, template in I5_ADDRESSES:
            assert template in published, template
            response = client.request(
                method,
                _address(template),
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 401, (method, template, response.text)
            assert _code(response) is ErrorCode.UNAUTHENTICATED


def test_a_request_without_a_session_is_401_on_every_i5_path(migrated_db_path: Path) -> None:
    """No cookie is `401` for every I5 method, so the mount kept the session requirement."""
    with _client(migrated_db_path) as client:
        for method, template in (*I5_ADDRESSES, *NOTES_ADDRESSES):
            response = client.request(
                method,
                _address(template),
                headers={"Content-Type": "application/json"},
            )
            assert response.status_code == 401, (method, template, response.text)
            assert _code(response) is ErrorCode.UNAUTHENTICATED


def test_a_write_without_csrf_is_403_and_stores_nothing(migrated_db_path: Path) -> None:
    """An unsafe I5 request without `X-CSRF-Token` is refused before its body and writes no row."""
    engine = create_sqlite_engine(migrated_db_path)
    try:
        before = (_row_count(engine, SKILL_PROFILES), _row_count(engine, GOALS))
        with _client(migrated_db_path) as client:
            view = _register(client)
            journey_id = _create_journey(client, _csrf(view))
            before = (_row_count(engine, SKILL_PROFILES), _row_count(engine, GOALS))
            for method, template in I5_ADDRESSES:
                if method == "GET":
                    continue
                response = client.request(
                    method,
                    _address(template).replace(PATH_SUBSTITUTIONS["journey_id"], journey_id),
                    content=b"not-json",
                    headers={
                        "Content-Type": "application/json",
                        "Idempotency-Key": "i5-registration-write",
                    },
                )
                assert response.status_code == 403, (method, template, response.text)
                assert _code(response) is ErrorCode.ACCESS_DENIED
        # Nothing was written by any refused request: the two I5 tables hold what they held.
        assert (_row_count(engine, SKILL_PROFILES), _row_count(engine, GOALS)) == before
    finally:
        engine.dispose()


def _store_a_path(client: httpx.Client, csrf: str, journey_id: str, engine: Engine) -> None:
    """State a goal and file the derived path, so a path-change write has a current version.

    A preview or an approval reads the stored path before it compares the expectation, so a journey
    with no path answers `NOT_FOUND` rather than `STALE_VERSION`. The goal and the profile are
    written through the mounted routes and the derived path is filed through the same adapter the
    composing stack uses, because no route in this build stores a first path version.

    Args:
        client: Signed-in client.
        csrf: Session CSRF token.
        journey_id: Journey the path belongs to.
        engine: This test's engine, which the path adapter reads and writes.
    """
    base = f"/api/v1/journeys/{journey_id}"
    writes: tuple[tuple[str, str, Mapping[str, object]], ...] = (
        (
            "PUT",
            "/api/v1/skill-profile",
            {
                "skills": [{"skill_id": CATALOGUED_SKILL, "level": "basics"}],
                "corrections": [],
                "expected_version": None,
            },
        ),
        (
            "POST",
            f"{base}/goal",
            {
                "type": "role",
                "title": "Ship a retry-safe API",
                "outcome": "An API whose repeated request produces exactly one effect.",
                "expected_version": None,
            },
        ),
        (
            "PUT",
            f"{base}/goal-targets",
            {
                "add_skill_ids": [CATALOGUED_SKILL],
                "remove_skill_ids": [],
                "learner_action": None,
                "expected_version": 1,
            },
        ),
    )
    for method, path, body in writes:
        response = client.request(
            method,
            path,
            json=dict(body),
            headers={"Content-Type": "application/json", "X-CSRF-Token": csrf},
        )
        assert response.status_code == 200, (method, path, response.text)
    # The gap has to be filed before the path can order it, and the derivation reads that document.
    gap = client.get(f"{base}/goal-gap")
    assert gap.status_code == 200, gap.text
    derived = client.get(f"{base}/path")
    assert derived.status_code == 200, derived.text
    document = SkillPathVersion.model_validate(derived.json()["result"])
    scope = Scope(owner_id=_owner_of(client), journey_id=journey_id)
    # Filed at version 1 so the preview and the approval below have a current path to compare with.
    SqliteSkillPathStore(engine).store_path(
        scope,
        SkillPathVersion(
            version=1,
            goal_version=document.goal_version,
            graph_version=document.graph_version,
            profile_version=document.profile_version,
            policy_version=document.policy_version,
            steps=document.steps,
            content_hash=document.content_hash,
        ),
        watermark=0,
        stored_at=SEEDED_AT,
    )


def _owner_of(client: httpx.Client) -> str:
    """Return the owner identifier of the signed-in session.

    Args:
        client: Signed-in client.

    Returns:
        The `owner:<uuid7>` identifier the session view names.
    """
    response = client.get("/api/v1/auth/session")
    assert response.status_code == 200, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    owner = cast("Mapping[str, object]", result)["owner_id"]
    assert isinstance(owner, str)
    return owner


def test_the_five_i5_writes_refuse_a_stale_version_with_409(migrated_db_path: Path) -> None:
    """Each expected-version write answers `409` for a stale expectation and stores nothing."""
    engine = create_sqlite_engine(migrated_db_path)
    try:
        with _client(migrated_db_path) as client:
            view = _register(client)
            csrf = _csrf(view)
            journey_id = _create_journey(client, csrf)
            # One stored goal, one stored profile and one stored path, so every stale expectation
            # below is genuinely stale rather than a first save.
            _store_a_path(client, csrf, journey_id, engine)
            before = (_row_count(engine, SKILL_PROFILES), _row_count(engine, GOALS))

            for method, template, body in _stale_writes():
                response = client.request(
                    method,
                    _address(template).replace(PATH_SUBSTITUTIONS["journey_id"], journey_id),
                    json=dict(body),
                    headers={
                        "Content-Type": "application/json",
                        "X-CSRF-Token": csrf,
                    },
                )
                assert response.status_code == 409, (method, template, response.text)
                assert _code(response) is ErrorCode.STALE_VERSION
            # A stale expectation writes nothing: the counts did not move for any of the five.
            assert (_row_count(engine, SKILL_PROFILES), _row_count(engine, GOALS)) == before
    finally:
        engine.dispose()


def test_the_notes_paths_are_served_by_the_one_notebook_router() -> None:
    """The two notes addresses are declared by `notebook.router` and by no other module."""
    declared = _declared(notebook_routes.router)
    for method, template in NOTES_ADDRESSES:
        assert (method.lower(), template) in declared, template
    # No I5 router declares a notes path, so mounting them added no second notes route.
    for router in (profile_routes.router, goal_routes.router, catalog_routes.router):
        assert not any("notes" in path for _method, path in _declared(router))


def test_the_goal_and_profile_routes_answer_the_composed_surface_not_a_test_double(
    migrated_db_path: Path,
) -> None:
    """The factory publishes the composed surfaces, and a real save answers through one."""
    application = create_app(_settings(migrated_db_path))
    try:
        profile = getattr(application.state, PROFILE_SURFACE_ATTRIBUTE, None)
        goal = getattr(application.state, GOAL_SURFACE_ATTRIBUTE, None)
        catalog = getattr(application.state, CATALOG_SERVICE_ATTRIBUTE, None)
        # The published objects are the surface classes, not a stand-in a route could drift from.
        assert isinstance(profile, ProfileSurface)
        assert isinstance(goal, GoalSurface)
        assert catalog is not None
        assert profile.facade is goal.facade
        with TestClient(application, base_url=BASE_URL) as raw:
            client = cast("httpx.Client", raw)
            view = _register(client)
            saved = client.put(
                "/api/v1/skill-profile",
                json={"skills": [], "corrections": [], "expected_version": None},
                headers={"Content-Type": "application/json", "X-CSRF-Token": _csrf(view)},
            )
            assert saved.status_code == 200, saved.text
            written = cast("Mapping[str, object]", saved.json()["result"])
            read = client.get("/api/v1/skill-profile")
            assert read.status_code == 200, read.text
        # The row the mounted route wrote is the row the composed surface's store holds.
        assert cast("Mapping[str, object]", read.json()["result"])["version"] == written["version"]
        assert _row_count(application.state.engine, SKILL_PROFILES) == 1
    finally:
        application.state.engine.dispose()


def test_the_i5_facade_dispatches_get_progress_through_the_live_composition(
    migrated_db_path: Path,
) -> None:
    """`get_progress` reaches the live facade, so an unseeded journey is a typed 404, not a 500."""
    application = create_app(_settings(migrated_db_path))
    try:
        with TestClient(application, base_url=BASE_URL) as raw:
            client = cast("httpx.Client", raw)
            view = _register(client)
            journey_id = _create_journey(client, _csrf(view))
            response = client.get(f"/api/v1/journeys/{journey_id}/path/progress")
        # A journey with no path is `NOT_FOUND` from the handler the composition bound. An
        # unbound operation answers `POLICY_REJECTED` instead, which is what proves the wiring.
        assert response.status_code == 404, response.text
        assert _code(response) is ErrorCode.NOT_FOUND
        # The goal surface dispatches through the composition's one facade, and that facade holds
        # the operation the I5 catalogue declares rather than a test-only registration.
        registry = application.state.goal_surface.facade._registry  # pyright: ignore[reportPrivateUsage]
        assert GET_PROGRESS in registry.names()
    finally:
        application.state.engine.dispose()
