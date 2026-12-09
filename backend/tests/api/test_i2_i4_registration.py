"""The mounted I2–I4 surface (card X.10b): registration, document and boundary proofs.

`backend/openapi.json` is generated from the application factory, so a route that exists in a router
but is not mounted here is invisible to every client. These tests therefore prove five things about
the mounted surface rather than the routers in isolation:

* every operation the mounted routers declare is published exactly once in the document, and no
  operation is published that no mounted router declares — that is the route table check;
* every one of those operations is resolved by the application: an unauthenticated request answers
  `401`, never the `404` an unmounted path or the `405` a missing method would produce;
* an unsafe mounted request without the session's `X-CSRF-Token` is refused before any body is
  read, on every router this card adds;
* a journey of another account and a journey that never existed answer the identical `NOT_FOUND`
  document, so mounting did not weaken the owner/journey rule H2 established;
* the document carries no provider credential, prompt text, and no private marker, while the
  journey and input operations that were mounted before this card keep their identifiers and
  status codes.

Everything is synthetic and offline: the migrated SQLite fixture, fixture-mode settings and the
committed scripted gateway. No test reaches a provider, a search host or another process's database.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Final, cast

import httpx
from fastapi import APIRouter
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from roleward.api.app import LIVE_TASK_PROMPT_VERSIONS, create_app
from roleward.api.routes import (
    analysis,
    analysis_operations,
    assessment,
    auth,
    catalog,
    deletion,
    export,
    goal,
    health,
    inputs,
    journeys,
    notebook,
    plans,
    profile,
    readiness,
    review,
    sessions,
)
from roleward.api.settings import Settings
from roleward.dev import cli
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.runtime.planning import PLANNER_TASK

#: Environment the mounted surface is built under; `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the test client builds requests against.
BASE_URL: Final[str] = "https://testserver"

#: One synthetic learner and one synthetic stranger, both fixture accounts.
LEARNER_EMAIL: Final[str] = "learner@example.test"
STRANGER_EMAIL: Final[str] = "stranger@example.test"
LEARNER_PASSWORD: Final[str] = "correct horse battery staple"

#: Path parameter values in the documented identifier grammars.
A_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000a1"
B_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000b1"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"
AN_ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-0000000000c1"
A_SESSION: Final[str] = "session:0190f3a0-0000-7000-8000-0000000000d1"
A_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000e1"
AN_ATTEMPT: Final[str] = "attempt:0190f3a0-0000-7000-8000-0000000000f1"
AN_EVALUATION: Final[str] = "evaluation:0190f3a0-0000-7000-8000-0000000000a2"
A_GAP: Final[str] = "gap:0190f3a0-0000-7000-8000-0000000000b2"
AN_INPUT: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000c2"

#: Idempotency key an unsafe request carries; inside the documented 8..128 URL-safe set.
IDEMPOTENCY_KEY: Final[str] = "registration-key-0001"

#: The create-journey form one test submission uses.
JOURNEY_FORM: Final[Mapping[str, object]] = {
    "mode": "interview_sprint",
    "starts_on": "2026-01-05",
    "duration_weeks": 4,
    "hours_per_week": 10,
}

#: Synthetic provider credential planted in the environment and in live-mode settings.
SECRET: Final[str] = "sk-live-registration-do-not-publish-0001"

#: A sentence from the committed planner prompt, which no document may carry.
PROMPT_PHRASE: Final[str] = "Turn the frozen planning inputs into a reviewable proposal"

#: Field names that would mean a secret-bearing schema reached the document.
FORBIDDEN_FIELD_NAMES: Final[tuple[str, ...]] = (
    "api_key",
    "llm_api_key",
    "llm_base_url",
    "provider_key",
    "SecretStr",
)

#: Markers that would mean a private value or a fixture account reached the document.
PRIVATE_MARKERS: Final[tuple[str, ...]] = (
    SECRET,
    PROMPT_PHRASE,
    LEARNER_EMAIL,
    STRANGER_EMAIL,
    "synthetic-private",
    "PRIVATE_SOURCE_SENTINEL",
)

#: Routers the mounted table declares, including the three the I5 mount card adds.
#:
#: The meta route is built inline by `create_app` rather than declared by a router module, so it is
#: added to the expected table explicitly below.
MOUNTED_ROUTERS: Final[tuple[APIRouter, ...]] = (
    health.router,
    auth.router,
    journeys.router,
    inputs.router,
    analysis.router,
    analysis_operations.router,
    review.router,
    plans.router,
    notebook.router,
    sessions.router,
    assessment.router,
    readiness.router,
    export.router,
    deletion.router,
    profile.router,
    goal.router,
    catalog.router,
)

#: Routers whose every operation is authenticated and journey-bound.
PROTECTED_ROUTERS: Final[tuple[APIRouter, ...]] = (
    journeys.router,
    inputs.router,
    analysis.router,
    analysis_operations.router,
    review.router,
    plans.router,
    notebook.router,
    sessions.router,
    assessment.router,
    readiness.router,
    export.router,
    deletion.router,
    # The I5 routers resolve the session through the same dependency every other mounted router
    # uses, so an unauthenticated request reaches each route and is refused there.
    profile.router,
    goal.router,
    catalog.router,
)

#: Substitute value per path parameter, so a probe request reaches the route rather than failing
#: validation on a malformed identifier.
PATH_SUBSTITUTIONS: Final[Mapping[str, str]] = {
    "journey_id": A_JOURNEY,
    "activity_id": AN_ACTIVITY,
    "session_id": A_SESSION,
    "run_id": A_RUN,
    "attempt_id": AN_ATTEMPT,
    "evaluation_id": AN_EVALUATION,
    "gap_id": A_GAP,
    "input_id": AN_INPUT,
    "plan_version": "1",
    "scenario_id": "backend-default",
}

#: Unsafe operations this card mounts, one per router, each carrying a usable replay key.
UNSAFE_MOUNTED_PATHS: Final[tuple[tuple[str, str], ...]] = (
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/plans"),
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/activities/{AN_ACTIVITY}/prepare"),
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/activities/{AN_ACTIVITY}/lessons"),
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/notebook/sources"),
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/analysis-operations"),
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/attempts"),
    ("POST", f"/api/v1/journeys/{A_JOURNEY}/export"),
    ("DELETE", f"/api/v1/journeys/{A_JOURNEY}"),
    ("DELETE", "/api/v1/account"),
    ("POST", f"/api/v1/sessions/{A_SESSION}/exposures"),
    ("POST", f"/api/v1/sessions/{A_SESSION}/turns"),
)


def _settings(
    database_path: Path, *, llm_mode: str = "fixture", api_key: str | None = None
) -> Settings:
    """Build settings that read no `.env` file and point at one test database.

    Args:
        database_path: SQLite file the application should serve.
        llm_mode: Closed mode the application composes; `fixture` reaches no provider.
        api_key: Synthetic provider credential for a live-mode application, or `None`.

    Returns:
        Validated settings for one test. Telemetry is off, so no test leaves a file behind.
    """
    values: dict[str, object] = {
        "env": TEST_ENVIRONMENT,
        "llm_mode": llm_mode,
        "db_path": database_path,
        "storage_path": database_path.parent / "private",
        "telemetry_mode": "off",
    }
    if api_key is not None:
        values.update(
            llm_base_url="https://provider.example/v1",
            llm_model="example-model",
            llm_api_key=api_key,
        )
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


@contextmanager
def _client(database_path: Path) -> Generator[httpx.Client]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: SQLite file the application should serve.

    Yields:
        A client whose cookie jar follows the `Secure`/`SameSite` rules a browser would apply. The
        context manager runs the lifespan, so the engine's file handle is released on exit.
    """
    with TestClient(create_app(_settings(database_path)), base_url=BASE_URL) as client:
        yield cast("httpx.Client", client)


def _register(client: httpx.Client, email: str) -> Mapping[str, object]:
    """Register one synthetic account and return the session view the response carried.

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
    return cast("Mapping[str, object]", result)


def _login(client: httpx.Client, email: str) -> Mapping[str, object]:
    """Sign one already-registered synthetic account in again.

    Args:
        client: Client whose cookie jar receives the new session cookie.
        email: Address to sign in.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": LEARNER_PASSWORD}
    )
    assert response.status_code in {200, 201}, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    return cast("Mapping[str, object]", result)


def _csrf(view: Mapping[str, object]) -> str:
    """Return the CSRF token an unsafe request must echo.

    Args:
        view: Session view a registration or sign-in returned.

    Returns:
        The session's `csrf_token`.
    """
    token = view["csrf_token"]
    assert isinstance(token, str)
    return token


def _create_journey(client: httpx.Client, csrf: str, *, key: str) -> str:
    """Create one journey through the mounted transport and return its identifier.

    Args:
        client: Signed-in client.
        csrf: Session CSRF token.
        key: Idempotency key to present.

    Returns:
        The `journey:<uuid7>` identifier the response names.
    """
    response = client.post(
        "/api/v1/journeys",
        json=dict(JOURNEY_FORM),
        headers={"Idempotency-Key": key, "X-CSRF-Token": csrf},
    )
    assert response.status_code == 201, response.text
    result = response.json()["result"]
    assert isinstance(result, dict)
    journey_id = cast("Mapping[str, object]", result)["journey_id"]
    assert isinstance(journey_id, str)
    return journey_id


def _operation_pairs() -> set[tuple[str, str]]:
    """Return every published `(method, path)` operation a mounted router declares.

    Returns:
        The expected route table, in lowercase methods, including the inline meta route. A duplicate
        pair is kept distinguishable by `_declared_operation_count`, which counts occurrences
        rather than the set.
    """
    pairs: set[tuple[str, str]] = set()
    for router in MOUNTED_ROUTERS:
        for route in router.routes:
            if isinstance(route, APIRoute):
                pairs |= {(method.lower(), route.path) for method in route.methods or set()}
    pairs.add(("get", "/api/v1/meta"))
    return pairs


def _declared_operation_count() -> int:
    """Count every route operation a mounted router declares, duplicates included.

    Returns:
        The number of declared operations, one per route and method, including the meta route.
    """
    count = 1  # the inline meta route
    for router in MOUNTED_ROUTERS:
        count += sum(
            len(route.methods or set[str]())
            for route in router.routes
            if isinstance(route, APIRoute)
        )
    return count


def test_the_mounted_route_table_has_no_duplicate_path_and_method(
    temp_db_path: Path,
) -> None:
    """Every mounted operation is declared once and the document publishes exactly that table."""
    application = create_app(_settings(temp_db_path))
    document = application.openapi()
    published = {
        (method.lower(), path)
        for path, item in cast("dict[str, object]", document["paths"]).items()
        for method in cast("dict[str, object]", item)
    }
    expected = _operation_pairs()

    assert len(expected) == _declared_operation_count()
    assert published == expected
    # Each router contributes its own paths; none is shadowed by another router's pattern.
    for router in PROTECTED_ROUTERS:
        declared = {
            (method.lower(), route.path)
            for route in router.routes
            if isinstance(route, APIRoute)
            for method in route.methods or set()
        }
        assert declared <= published


def test_every_mounted_operation_is_resolved_before_authentication(temp_db_path: Path) -> None:
    """An unauthenticated request reaches every mounted route and is refused with 401."""
    with _client(temp_db_path) as client:
        for router in PROTECTED_ROUTERS:
            for route in router.routes:
                if not isinstance(route, APIRoute):
                    continue
                path = route.path
                for parameter, value in PATH_SUBSTITUTIONS.items():
                    path = path.replace(f"{{{parameter}}}", value)
                method = sorted(route.methods or {"GET"})[0]
                response = client.request(
                    method,
                    path,
                    headers={
                        "Content-Type": "application/json",
                        "Idempotency-Key": IDEMPOTENCY_KEY,
                    },
                )
                assert response.status_code == 401, (method, path, response.text)
                assert response.json()["result"]["code"] == ErrorCode.UNAUTHENTICATED.value


def test_an_unsafe_mounted_request_without_csrf_is_refused_before_its_body(
    migrated_db_path: Path,
) -> None:
    """A signed-in unsafe request without `X-CSRF-Token` is 403 on every router this card adds."""
    with _client(migrated_db_path) as client:
        view = _register(client, LEARNER_EMAIL)
        del view
        for method, path in UNSAFE_MOUNTED_PATHS:
            response = client.request(
                method,
                path,
                content=b"not-json",
                headers={
                    "Content-Type": "application/json",
                    "Idempotency-Key": IDEMPOTENCY_KEY,
                },
            )
            assert response.status_code == 403, (method, path, response.text)
            assert response.json()["result"]["code"] == ErrorCode.ACCESS_DENIED.value


def test_a_foreign_journey_is_denied_identically_to_a_missing_one(
    migrated_db_path: Path,
) -> None:
    """Another account's journey and an unknown one answer the same NOT_FOUND document."""
    with _client(migrated_db_path) as client:
        learner = _register(client, LEARNER_EMAIL)
        learner_journey = _create_journey(client, _csrf(learner), key="journey-create-learner")
        stranger = _register(client, STRANGER_EMAIL)
        stranger_journey = _create_journey(client, _csrf(stranger), key="journey-create-stranger")
        # Sign the learner back in so the following reads act under the learner's scope.
        _login(client, LEARNER_EMAIL)
        foreign = client.get(f"/api/v1/journeys/{stranger_journey}/plans")
        missing = client.get(f"/api/v1/journeys/{UNKNOWN_JOURNEY}/plans")

        assert foreign.status_code == 404, foreign.text
        assert missing.status_code == 404, missing.text
        assert foreign.json()["result"] == missing.json()["result"]
        assert foreign.json()["result"]["code"] == ErrorCode.NOT_FOUND.value
        assert learner_journey.startswith("journey:")


def test_the_committed_document_lists_the_mounted_surface_and_carries_no_private_value(
    migrated_db_path: Path,
) -> None:
    """The committed document is the fresh export and carries no private value or credential."""
    committed = cli.OPENAPI_PATH.read_text(encoding="utf-8")
    document = create_app(_settings(migrated_db_path)).openapi()
    served = json.dumps(document, sort_keys=True)
    schema_properties: set[str] = set()
    for schema in cast(
        "dict[str, object]", cast("dict[str, object]", document["components"])["schemas"]
    ).values():
        properties = cast("dict[str, object]", schema).get("properties")
        if isinstance(properties, dict):
            schema_properties |= set(cast("dict[str, object]", properties))

    assert cli.openapi_drift() == ()
    assert _operation_pairs() <= set(
        (method.lower(), path)
        for path, item in cast("dict[str, object]", document["paths"]).items()
        for method in cast("dict[str, object]", item)
    )
    for marker in PRIVATE_MARKERS:
        assert marker not in served
        assert marker not in committed
    assert schema_properties.isdisjoint(FORBIDDEN_FIELD_NAMES)

    # A live-mode configuration is built without contacting a provider, and its credential is
    # unreachable from the document it publishes.
    live_application = create_app(_settings(migrated_db_path, llm_mode="live", api_key=SECRET))
    try:
        live_served = json.dumps(live_application.openapi(), sort_keys=True)
    finally:
        live_application.state.engine.dispose()
    assert SECRET not in live_served


def test_the_previously_mounted_journey_and_input_operations_are_unchanged(
    migrated_db_path: Path,
) -> None:
    """The journey and input operations keep their identifiers and documented status codes."""
    document = create_app(_settings(migrated_db_path)).openapi()
    paths = cast("dict[str, object]", document["paths"])

    expected: Final[Mapping[str, tuple[str, str]]] = {
        "createJourney": ("post", "/api/v1/journeys"),
        "listJourneys": ("get", "/api/v1/journeys"),
        "readJourney": ("get", "/api/v1/journeys/{journey_id}"),
        "updateJourney": ("patch", "/api/v1/journeys/{journey_id}"),
        "createJourneyInput": ("post", "/api/v1/journeys/{journey_id}/inputs"),
        "listJourneyInputs": ("get", "/api/v1/journeys/{journey_id}/inputs"),
        "readJourneyInput": ("get", "/api/v1/journeys/{journey_id}/inputs/{input_id}"),
        "previewJourneyInputPdf": (
            "post",
            "/api/v1/journeys/{journey_id}/inputs/pdf-preview",
        ),
    }
    status_codes: Final[Mapping[str, str]] = {
        "createJourney": "201",
        "createJourneyInput": "201",
    }
    for operation_id, (method, path) in expected.items():
        operation = cast("dict[str, object]", cast("dict[str, object]", paths[path])[method])
        assert operation["operationId"] == operation_id
        responses = cast("dict[str, object]", operation["responses"])
        assert status_codes.get(operation_id, "200") in responses


def test_the_application_selects_the_taught_objective_planner_prompt() -> None:
    """The live task map pins the planner to the prompt version that reads taught objectives."""
    assert LIVE_TASK_PROMPT_VERSIONS[PLANNER_TASK] == "v5"
