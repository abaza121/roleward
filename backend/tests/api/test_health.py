"""Liveness and meta route tests.

F1 ships four API test modules, so the two I0 routes share one file: `GET /healthz` proves liveness
without a database, a filesystem path or a provider credential, and `GET /api/v1/meta` proves that
the contract, prompt, policy, build, mode and feature facts are reported from the facade and the
settings without any secret reaching the response.

The meta route is the only route that reaches the engine, so its contract section is checked against
the same `SCHEMA_EXPORTS` manifest the engine's `describe_contracts` operation returns.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import httpx
from fastapi.testclient import TestClient

from roleward.api.app import create_app
from roleward.api.settings import Settings
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION
from roleward.engine.contracts.evidence import EVIDENCE_POLICY_VERSION
from roleward.engine.contracts.notebook import SOURCE_POLICY_VERSION
from roleward.engine.contracts.schema_manifest import SCHEMA_EXPORTS

#: Synthetic credential used to prove no route or document can expose it.
SECRET = "sk-live-do-not-expose-0001"


def _settings(**overrides: object) -> Settings:
    """Build settings that read no `.env` file and touch no shared path.

    Args:
        **overrides: Field values that replace the fixture-mode defaults.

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


def test_health_reports_liveness_while_the_database_and_storage_are_absent(tmp_path: Path) -> None:
    """`GET /healthz` answers even when the configured database and storage paths do not exist."""
    database_path = tmp_path / "absent-db" / "roleward.sqlite3"
    storage_path = tmp_path / "absent-storage"
    client = _client(db_path=database_path, storage_path=storage_path)

    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"schema_version": 1, "status": "ok"}
    # Liveness opened nothing: the probe must not create the files it was configured with.
    assert not database_path.parent.exists()
    assert not storage_path.exists()


def test_health_carries_the_strict_security_headers_and_a_request_id() -> None:
    """Every liveness response carries the API security header set and a correlation identifier."""
    response = _client().get("/healthz")

    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "frame-ancestors 'none'" in policy
    assert "unsafe-inline" not in policy
    assert response.headers["X-Request-ID"]


def test_meta_reports_contract_prompt_policy_build_mode_and_flags(tmp_path: Path) -> None:
    """The meta document is composed from the facade result and non-secret settings facts."""
    client = _client(env="test", db_path=tmp_path / "absent" / "roleward.sqlite3")

    response = client.get("/api/v1/meta")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    document = response.json()
    assert document["schema_version"] == CONTRACT_SCHEMA_VERSION
    # The contract section is the engine operation's result, not a second reading of the manifest.
    assert document["contract"]["contract_schema_version"] == CONTRACT_SCHEMA_VERSION
    assert tuple(document["contract"]["exported_models"]) == tuple(
        target.__name__ for target in SCHEMA_EXPORTS
    )
    assert document["prompts"]["prompt_manifest_version"] == 1
    assert document["policies"] == {
        "schema_version": 1,
        "evidence_policy_version": EVIDENCE_POLICY_VERSION,
        "source_policy_version": SOURCE_POLICY_VERSION,
    }
    assert document["build_id"].startswith("roleward/")
    assert document["mode"] == "fixture"
    assert document["environment"] == "test"
    assert document["feature_flags"] == {
        "schema_version": 1,
        "dev_fixtures": False,
        "live_provider": False,
        "streaming_chat": True,
    }
    # The flag is published with the stream that honours it, not as a reserved slot: the document
    # names the SSE operation, its validated terminal frame and the polling fallback.
    flags = client.get("/openapi.json").json()["components"]["schemas"]["FeatureFlags"]
    description = flags["description"]
    assert "GET /api/v1/operations/{run_id}/events" in description
    assert "validated `completed` frame" in description
    assert "polling fallback" in description
    assert "no streaming route exists" not in description
    assert "Reserved for S4-02" not in description
    # The route opened no database: the configured file must still be absent.
    assert not (tmp_path / "absent").exists()


def test_meta_enables_dev_fixtures_only_in_the_dev_environment() -> None:
    """The dev-fixture flag is on for exactly `dev`, so an unknown environment fails closed."""
    assert _client(env="dev").get("/api/v1/meta").json()["feature_flags"]["dev_fixtures"] is True
    assert (
        _client(env="staging").get("/api/v1/meta").json()["feature_flags"]["dev_fixtures"] is False
    )


def test_meta_reports_live_mode_when_a_provider_endpoint_is_configured() -> None:
    """Live settings are reflected in the mode badge without contacting the provider."""
    client = _client(
        llm_mode="live",
        llm_base_url="https://provider.example/v1",
        llm_model="example-model",
    )

    document = client.get("/api/v1/meta").json()

    assert document["mode"] == "live"
    assert document["feature_flags"]["live_provider"] is True
    assert document["feature_flags"]["streaming_chat"] is True


def test_meta_and_health_never_expose_the_provider_key(tmp_path: Path) -> None:
    """A configured credential cannot reach a route body, a header or the OpenAPI document."""
    client = _client(
        llm_api_key=SECRET,
        llm_base_url="https://provider.example/v1",
        llm_model="example-model",
        db_path=tmp_path / "absent" / "roleward.sqlite3",
    )

    meta = client.get("/api/v1/meta")
    health = client.get("/healthz")
    openapi = client.get("/openapi.json")

    for response in (meta, health):
        assert SECRET not in response.text
        assert "llm_api_key" not in response.text
        for header_value in response.headers.values():
            assert SECRET not in header_value
    assert openapi.status_code == 200
    assert SECRET not in openapi.text
    # The key is not a documented request or response property of any route.
    assert "llm_api_key" not in openapi.text
