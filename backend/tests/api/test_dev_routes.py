"""Dev-only fixture route tests: the environment gate, metadata-only listing and typed reads.

Acceptance items covered here: both routes answer with the standard failure envelope and `NOT_FOUND`
when `ROLEWARD_ENV != dev`, and the paths are not even registered, so a response cannot hint that a
hidden route exists; the list carries identities, manifest digests and the synthetic marker and no
fixture text; the fetch-one route returns the loader's typed inputs and rejects an unknown scenario
with the same not-found payload as any other missing record.

Two properties are deliberately asserted against the real frozen tree rather than against literals.
The scenario identifiers are checked for presence, not for an exact list, and the manifest digest is
recomputed from the loader's validated manifest instead of being pinned, so adding a scenario or
changing a fixture's reviewed content updates this file in one place — the loader — rather than
breaking a test that restated it.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import cast

import httpx
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from roleward.api.app import create_app
from roleward.api.routes import dev_fixtures
from roleward.api.settings import Settings
from roleward.dev.fixtures import ManifestFile, ScenarioManifest, load_scenario

#: Environment in which the dev routes are registered.
DEV_ENVIRONMENT_NAME = "dev"

#: Environments in which neither dev route may exist.
NON_DEV_ENVIRONMENTS = ("test", "staging", "production")

#: A scenario that the frozen tree carries and this module reads end to end.
GOLDEN_SCENARIO_ID = "backend-01"

#: The deliberately minimal scenario: job, candidate and constraints only.
MINIMAL_SCENARIO_ID = "gameplay-01"

#: A digest shape, so a test proves the reported hash is a SHA-256 without pinning its value.
SHA256_TEXT = re.compile(r"^[0-9a-f]{64}$")

#: Members the list route may report per scenario, and nothing else.
LIST_ENTRY_MEMBERS = {"schema_version", "scenario_id", "manifest_sha256", "synthetic"}


def _settings(**overrides: object) -> Settings:
    """Build settings that read no `.env` file and touch no shared path.

    Args:
        **overrides: Field values that replace the fixture-mode defaults, normally `env`.

    Returns:
        Validated settings for one test.
    """
    values: dict[str, object] = {
        "env": "test",
        "llm_mode": "fixture",
        "llm_base_url": "",
        "llm_api_key": "",
        "llm_model": "",
        "llm_timeout_seconds": 5,
        "llm_max_retries": 0,
        "db_path": Path("data") / "absent.sqlite3",
        "storage_path": Path("data") / "absent-private",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def _typed_client(client: TestClient) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        client: Client built by `TestClient` over the application under test.

    Returns:
        The same client, typed through the httpx base its response members come from, so strict
        pyright can type a returned status, header, text and JSON document.

    Notes:
        Starlette 1.10 types `TestClient` against `httpx2`, which this project does not install: the
        client falls back to the pinned `httpx` at runtime. The cast restores that base without
        wrapping, copying or otherwise changing the client.
    """
    return cast("httpx.Client", client)


def _client(**overrides: object) -> httpx.Client:
    """Build a test client over an application created from fixture settings.

    Args:
        **overrides: Settings field values for this client.

    Returns:
        A test client for the created application.
    """
    return _typed_client(TestClient(create_app(_settings(**overrides))))


def test_the_dev_routes_are_not_registered_outside_the_dev_environment() -> None:
    """No dev path exists in a non-dev application, so nothing advertises the route."""
    for environment in NON_DEV_ENVIRONMENTS:
        application = create_app(_settings(env=environment))
        dev_paths = [
            route.path
            for route in application.routes
            if isinstance(route, APIRoute) and route.path.startswith(dev_fixtures.ROUTER_PREFIX)
        ]
        assert dev_paths == [], f"{environment} registered {dev_paths}"


def test_both_dev_routes_answer_with_the_not_found_failure_envelope_outside_dev() -> None:
    """Outside dev each dev path returns the same payload as a route that does not exist."""
    client = _client(env="staging")
    unknown_route = client.get("/api/v1/no-such-route")

    for path in ("/api/v1/dev/fixtures", f"/api/v1/dev/fixtures/{GOLDEN_SCENARIO_ID}"):
        response = client.get(path)
        assert response.status_code == 404, path
        assert response.json() == unknown_route.json(), path
        assert response.headers["content-type"] == unknown_route.headers["content-type"]

    body = unknown_route.json()
    assert body["status"] == "failed"
    assert body["result"]["code"] == "NOT_FOUND"
    assert body["result"]["details"] == {}
    assert body["result"]["retryable"] is False


def test_an_application_built_without_an_explicit_environment_serves_the_dev_routes() -> None:
    """The settings default is `dev`, so an unset environment is the development case."""
    default_environment = _typed_client(
        TestClient(create_app(Settings(_env_file=None)))  # pyright: ignore[reportCallIssue]
    )

    response = default_environment.get("/api/v1/dev/fixtures")

    # The gate reads the configured value, and `ROLEWARD_ENV` defaults to `dev` (plan section 7):
    # an unset variable must keep a development checkout working, while any other value hides the
    # routes as the tests above prove.
    assert response.status_code == 200
    assert response.json()["status"] == "complete"


def test_the_list_route_reports_identities_hashes_and_the_synthetic_marker_only() -> None:
    """The list body carries metadata per scenario and none of the scenario's content."""
    client = _client(env=DEV_ENVIRONMENT_NAME)

    response = client.get("/api/v1/dev/fixtures")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"schema_version", "status", "result"}
    assert body["status"] == "complete"
    assert set(body["result"]) == {"schema_version", "scenarios"}
    identities = [entry["scenario_id"] for entry in body["result"]["scenarios"]]
    assert identities == sorted(identities)
    # Presence, not an exact list: a reviewed scenario added to the frozen tree must appear here
    # without this test restating the directory listing.
    assert GOLDEN_SCENARIO_ID in identities
    assert MINIMAL_SCENARIO_ID in identities
    for entry in body["result"]["scenarios"]:
        assert set(entry) == LIST_ENTRY_MEMBERS
        assert SHA256_TEXT.fullmatch(entry["manifest_sha256"]), entry
        assert entry["synthetic"] is True


def test_the_list_body_contains_no_fixture_text_and_no_filesystem_path() -> None:
    """No advert, candidate claim, answer or path leaks into a metadata response."""
    inputs = load_scenario(GOLDEN_SCENARIO_ID)
    client = _client(env=DEV_ENVIRONMENT_NAME)

    text = client.get("/api/v1/dev/fixtures").text

    assert inputs.job_text is not None
    assert inputs.candidate_text is not None
    # A 40-character slice of each untrusted text is distinctive enough that its presence would
    # mean the content was copied, and it survives any JSON escaping the route applies.
    assert inputs.job_text[:40] not in text
    assert inputs.candidate_text[:40] not in text
    for answer in inputs.answers.values():
        assert answer[:40] not in text
    assert str(inputs.directory) not in text
    assert "evaluations" not in text


def test_the_list_route_is_stable_across_two_applications() -> None:
    """The reported digests depend on the frozen manifests, not on the process that read them."""
    first = _client(env=DEV_ENVIRONMENT_NAME).get("/api/v1/dev/fixtures")
    second = _client(env=DEV_ENVIRONMENT_NAME).get("/api/v1/dev/fixtures")

    assert first.json() == second.json()


def test_the_manifest_digest_is_one_algorithm_over_the_recorded_identities() -> None:
    """The digest is canonical JSON over path/bytes/sha256 and the marker, and nothing else."""
    manifest = ScenarioManifest(
        created_at=datetime(2026, 12, 4, 19, 0, tzinfo=UTC),
        files={"job.txt": ManifestFile(bytes=3, sha256="a" * 64)},
        notes="a note that must not change the digest",
        synthetic=True,
    )
    # Spelled out here rather than built from the implementation, so the algorithm is reviewable:
    # sorted keys, no insignificant whitespace, and no `notes` or `created_at`.
    canonical = b'{"files":{"job.txt":{"bytes":3,"sha256":"' + b"a" * 64 + b'"}},"synthetic":true}'

    assert dev_fixtures.manifest_identity_sha256(manifest) == hashlib.sha256(canonical).hexdigest()


def test_each_listed_digest_is_the_digest_of_that_scenario_manifest() -> None:
    """The route reports the digest of the validated manifest it loaded, not an invented value."""
    reported = {
        entry["scenario_id"]: entry["manifest_sha256"]
        for entry in _client(env=DEV_ENVIRONMENT_NAME)
        .get("/api/v1/dev/fixtures")
        .json()["result"]["scenarios"]
    }

    for scenario_id, digest in reported.items():
        expected = dev_fixtures.manifest_identity_sha256(load_scenario(scenario_id).manifest)
        assert digest == expected


def test_the_fetch_route_returns_the_loader_typed_inputs() -> None:
    """One scenario's body is the loader's verified view, including its file set."""
    inputs = load_scenario(GOLDEN_SCENARIO_ID)
    client = _client(env=DEV_ENVIRONMENT_NAME)

    response = client.get(f"/api/v1/dev/fixtures/{GOLDEN_SCENARIO_ID}")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "complete"
    result = body["result"]
    assert result["scenario_id"] == GOLDEN_SCENARIO_ID
    assert result["synthetic"] is True
    assert result["manifest_sha256"] == dev_fixtures.manifest_identity_sha256(inputs.manifest)
    assert result["job_text"] == inputs.job_text
    assert result["candidate_text"] == inputs.candidate_text
    assert set(result["answers"]) == set(inputs.answers)
    assert set(result["sources"]) == set(inputs.sources)
    # The file set is the manifest's, so a file added to a reviewed manifest is reported without a
    # code change and a file the manifest does not list cannot appear.
    assert [entry["path"] for entry in result["files"]] == sorted(inputs.manifest.files)
    for entry in result["files"]:
        recorded = inputs.manifest.files[entry["path"]]
        assert entry["sha256"] == recorded.sha256
        assert entry["bytes"] == recorded.bytes
    if inputs.constraints is None:
        assert result["constraints"] is None
    else:
        assert result["constraints"]["duration_weeks"] == inputs.constraints.duration_weeks
        assert result["constraints"]["mode"] == inputs.constraints.mode


def test_the_fetch_route_serves_a_scenario_with_only_the_required_inputs() -> None:
    """A minimal scenario answers with null and empty typed inputs instead of failing."""
    inputs = load_scenario(MINIMAL_SCENARIO_ID)

    response = _client(env=DEV_ENVIRONMENT_NAME).get(f"/api/v1/dev/fixtures/{MINIMAL_SCENARIO_ID}")

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["scenario_id"] == MINIMAL_SCENARIO_ID
    assert result["job_text"] == inputs.job_text
    assert set(result["answers"]) == set(inputs.answers)
    assert isinstance(result["unknown_entries"], list)


def test_an_unknown_scenario_gets_the_same_not_found_payload_as_an_unknown_route() -> None:
    """A missing scenario is indistinguishable from a path that never existed."""
    client = _client(env=DEV_ENVIRONMENT_NAME)
    unknown_scenario = client.get("/api/v1/dev/fixtures/no-such-scenario")
    unknown_route = client.get("/api/v1/dev/fixtures-no-such-route")

    assert unknown_scenario.status_code == 404
    assert unknown_scenario.json() == unknown_route.json()
    payload = unknown_scenario.json()["result"]
    assert payload == {
        "schema_version": 1,
        "code": "NOT_FOUND",
        "message": "The requested record is not available.",
        "details": {},
        "retryable": False,
    }


def test_a_malformed_scenario_identifier_is_rejected_as_an_invalid_document() -> None:
    """An identifier outside the documented pattern is a request rejection with a field detail."""
    response = _client(env=DEV_ENVIRONMENT_NAME).get("/api/v1/dev/fixtures/Backend_01")

    assert response.status_code == 422
    body = response.json()
    assert body["status"] == "failed"
    assert body["result"]["code"] == "INVALID_DOCUMENT"
    assert body["result"]["details"] == {"field": "path.scenario_id"}


def test_the_dev_paths_are_documented_only_in_the_dev_openapi_document() -> None:
    """The document of another environment does not name the routes either."""
    dev_paths = create_app(_settings(env=DEV_ENVIRONMENT_NAME)).openapi()["paths"]
    other_paths = create_app(_settings(env="staging")).openapi()["paths"]

    assert "/api/v1/dev/fixtures" in dev_paths
    assert "/api/v1/dev/fixtures/{scenario_id}" in dev_paths
    assert "/api/v1/dev/fixtures" not in other_paths
    assert "/api/v1/dev/fixtures/{scenario_id}" not in other_paths


@pytest.mark.parametrize("scenario_id", [GOLDEN_SCENARIO_ID, MINIMAL_SCENARIO_ID])
def test_the_fetch_body_is_serialisable_and_carries_the_contract_version(scenario_id: str) -> None:
    """Every response carries the wire version and round-trips as plain JSON."""
    body = _client(env=DEV_ENVIRONMENT_NAME).get(f"/api/v1/dev/fixtures/{scenario_id}").json()

    assert body["schema_version"] == 1
    assert body["result"]["schema_version"] == 1
    # A strict re-serialisation proves no value escaped pydantic's JSON mode.
    assert json.loads(json.dumps(body, sort_keys=True)) == body
