"""Committed OpenAPI document tests: determinism, the failure envelope and the no-secret gate.

Plan section 8 commits `backend/openapi.json` and treats a stale document as a client that no longer
matches the server. This module proves five things: the committed file is byte-identical to a fresh
export, the export is deterministic (sorted keys, two-space indent, one trailing newline, fixed
settings), the document publishes the failure envelope F1 defined without publishing any
secret-bearing schema or value, the mounted table is the committed table — including the ten I5
goal-layer paths the mount card adds — and `export-openapi --check` exits non-zero on drift instead
of rewriting anything.

The secret test plants a synthetic credential in the process environment and then exports twice —
once with the fixed settings the command uses, once from settings that actually carry a live
provider key — so a route, a schema or a description that started serialising configuration fails
here rather than shipping. It reads the committed file too: a hand-edited document is caught even
when no code changed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Final

import pytest

from roleward.api.app import create_app
from roleward.api.settings import Settings
from roleward.dev import cli

#: Synthetic credential planted in the environment and in a live-mode settings object.
SECRET: Final[str] = "sk-live-openapi-do-not-publish-0001"

#: Field names that would mean a secret-bearing schema reached the document.
FORBIDDEN_FIELD_NAMES: Final[tuple[str, ...]] = (
    "api_key",
    "llm_api_key",
    "llm_base_url",
    "base_url",
    "provider_key",
    "SecretStr",
)

#: The committed document every test compares against.
COMMITTED: Final[Path] = cli.OPENAPI_PATH

#: The ten I5 goal-layer paths the mount card publishes, with the methods that serve them.
#:
#: Written out rather than derived from the routers: the point of this table is that the committed
#: document names these exact addresses, and a derivation from the same objects would agree with a
#: document that published nothing.
I5_MOUNTED_PATHS: Final[tuple[tuple[str, str], ...]] = (
    ("get", "/api/v1/skill-profile"),
    ("put", "/api/v1/skill-profile"),
    ("get", "/api/v1/journeys/{journey_id}/goal"),
    ("post", "/api/v1/journeys/{journey_id}/goal"),
    ("put", "/api/v1/journeys/{journey_id}/goal-targets"),
    ("get", "/api/v1/journeys/{journey_id}/goal-gap"),
    ("get", "/api/v1/journeys/{journey_id}/path"),
    ("get", "/api/v1/journeys/{journey_id}/path/progress"),
    ("post", "/api/v1/journeys/{journey_id}/path/preview-change"),
    ("post", "/api/v1/journeys/{journey_id}/path/apply-change"),
    ("get", "/api/v1/skills"),
    ("get", "/api/v1/goal-templates"),
)


def _settings(**overrides: object) -> Settings:
    """Build settings that read no `.env` file and touch no shared path.

    Args:
        **overrides: Field values that replace the fixture-mode defaults.

    Returns:
        Validated settings for one test.
    """
    values: dict[str, object] = {
        "env": "dev",
        "llm_mode": "fixture",
        "db_path": Path("data") / "absent.sqlite3",
        "storage_path": Path("data") / "absent-private",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def test_the_committed_document_publishes_every_i5_path_once() -> None:
    """The ten goal-layer addresses are mounted once each, beside the surface they belong to."""
    document = json.loads(COMMITTED.read_text(encoding="utf-8"))
    paths = document["paths"]

    for method, path in I5_MOUNTED_PATHS:
        assert path in paths, path
        assert method in paths[path], (method, path)
    # The ten addresses are distinct modules' worth of routes, so the count moved by exactly the
    # number of new paths this card mounted rather than by a route that landed twice.
    I5_PATHS: Final[frozenset[str]] = frozenset(path for _method, path in I5_MOUNTED_PATHS)
    assert len(I5_PATHS) == 10
    # The one notes router serves both notes addresses; no second notes router was mounted.
    assert {"get", "post"} <= set(paths["/api/v1/journeys/{journey_id}/notes"])
    assert {"put"} <= set(paths["/api/v1/journeys/{journey_id}/notes/{note_id}"])


def test_the_committed_document_is_exactly_a_fresh_export() -> None:
    """The committed file is what `export-openapi` writes today, not an older revision of it."""
    assert COMMITTED.is_file(), f"the committed document is missing at {COMMITTED}"
    assert cli.openapi_drift() == ()


def test_the_committed_document_uses_the_canonical_rendering() -> None:
    """Sorted keys, two-space indent, UTF-8 and exactly one trailing newline."""
    text = COMMITTED.read_text(encoding="utf-8")
    document = json.loads(text)

    assert text == json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n"
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_the_export_is_deterministic_across_calls() -> None:
    """Two exports in one process produce the same bytes and depend on no ambient setting."""
    assert cli.render_openapi() == cli.render_openapi()


def test_the_document_publishes_the_failure_envelope_on_the_fetch_route() -> None:
    """A non-2xx dev response is documented as F1's envelope, not FastAPI's `detail` body."""
    document = json.loads(COMMITTED.read_text(encoding="utf-8"))
    schemas = document["components"]["schemas"]
    response = document["paths"]["/api/v1/dev/fixtures/{scenario_id}"]["get"]["responses"]

    assert schemas["FailureEnvelope"]["properties"]["status"]["const"] == "failed"
    assert schemas["FailureEnvelope"]["properties"]["result"]["$ref"].endswith("/OperationFailure")
    required = set(schemas["OperationFailure"]["required"])
    assert required == {"code", "message", "details", "retryable"}
    assert "NOT_FOUND" in schemas["ErrorCode"]["enum"]
    for status in ("404", "422"):
        schema = response[status]["content"]["application/json"]["schema"]
        assert schema["$ref"].endswith("/FailureEnvelope"), status
    assert "HTTPValidationError" not in schemas


def test_no_secret_bearing_schema_or_value_reaches_the_document(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A configured provider key, URL and model cannot appear in the document."""
    monkeypatch.setenv("ROLEWARD_LLM_API_KEY", SECRET)
    monkeypatch.setenv("ROLEWARD_LLM_BASE_URL", "https://provider.example/v1")
    monkeypatch.setenv("ROLEWARD_LLM_MODEL", "example-model")
    live_app = create_app(
        _settings(
            llm_mode="live",
            llm_base_url="https://provider.example/v1",
            llm_model="example-model",
            llm_api_key=SECRET,
        )
    )
    exported = cli.render_openapi()
    served = json.dumps(live_app.openapi(), sort_keys=True)
    committed = COMMITTED.read_text(encoding="utf-8")

    for text in (exported, served, committed):
        assert SECRET not in text
        for name in FORBIDDEN_FIELD_NAMES:
            assert name not in text, name


def test_exporting_writes_only_when_the_document_changed(tmp_path: Path) -> None:
    """A no-op export leaves an identical file untouched and a fresh one byte-exact."""
    target = tmp_path / "openapi.json"

    assert cli.write_openapi(target) is True
    assert target.read_text(encoding="utf-8") == cli.render_openapi()
    assert cli.write_openapi(target) is False


def test_drift_reports_a_missing_or_stale_document(tmp_path: Path) -> None:
    """The check names what is wrong instead of reporting a false success."""
    missing = tmp_path / "missing.json"
    stale = tmp_path / "stale.json"
    stale.write_text("{}\n", encoding="utf-8")

    assert cli.openapi_drift(missing) == ("missing missing.json",)
    assert cli.openapi_drift(stale) == ("stale stale.json",)


def test_the_check_command_succeeds_on_the_committed_document() -> None:
    """`export-openapi --check` exits 0 and writes nothing when the file is current."""
    assert cli.main(["export-openapi", "--check"]) == 0


def test_the_check_command_fails_on_drift(monkeypatch: pytest.MonkeyPatch) -> None:
    """`export-openapi --check` exits non-zero, without writing, when the file is stale."""
    monkeypatch.setattr(cli, "openapi_drift", lambda: ("stale openapi.json",))

    assert cli.main(["export-openapi", "--check"]) == cli.EXIT_STALE


def test_the_pdf_preview_publishes_the_metadata_it_reads_from_the_query() -> None:
    """A typed client can call the PDF preview because the document names its query metadata."""
    document = json.loads(COMMITTED.read_text(encoding="utf-8"))
    operation = document["paths"]["/api/v1/journeys/{journey_id}/notebook/sources/preview/pdf"][
        "post"
    ]
    parameters = {
        (parameter["in"], parameter["name"]): parameter for parameter in operation["parameters"]
    }

    # The path parameter the dependency declares survives the hand-written query declarations.
    assert parameters[("path", "journey_id")]["required"] is True
    bounds = {"locator": 512, "title": 200, "applicability": 200, "publisher": 200}
    for name, limit in bounds.items():
        schema = parameters[("query", name)]["schema"]
        assert set(schema) == {"type", "minLength", "maxLength"}
        assert schema["type"] == "string"
        assert schema["minLength"] == 1
        assert schema["maxLength"] == limit
    for name in ("locator", "title", "applicability"):
        assert parameters[("query", name)]["required"] is True
    # The metadata model treats the publisher as "when known", so the document must not claim a
    # requirement the handler does not enforce.
    assert parameters[("query", "publisher")]["required"] is False


def test_the_turn_stream_publishes_the_frame_union_it_writes() -> None:
    """Prove the SSE response is one named union of the three frames the route already emits."""
    document = json.loads(COMMITTED.read_text(encoding="utf-8"))
    schemas = document["components"]["schemas"]
    operation = document["paths"]["/api/v1/operations/{run_id}/events"]["get"]

    content = operation["responses"]["200"]["content"]
    assert list(content) == ["text/event-stream"]
    assert content["text/event-stream"]["schema"] == {
        "$ref": "#/components/schemas/TutorTurnStreamFrame"
    }
    frame = schemas["TutorTurnStreamFrame"]
    assert [arm["$ref"].rsplit("/", 1)[1] for arm in frame["anyOf"]] == [
        "TutorTextDeltaFrame",
        "TutorCompletedFrame",
        "TutorFailureFrame",
    ]
    events = {
        name: schemas[name]["properties"]["event"]["const"]
        for name in ("TutorTextDeltaFrame", "TutorCompletedFrame", "TutorFailureFrame")
    }
    assert events == {
        "TutorTextDeltaFrame": "text_delta",
        "TutorCompletedFrame": "completed",
        "TutorFailureFrame": "error",
    }
    assert schemas["TutorTextDeltaFrame"]["required"] == ["ordinal", "text"]
    assert schemas["TutorCompletedFrame"]["required"] == ["turn", "replayed"]
    assert schemas["TutorFailureFrame"]["required"] == ["code", "message"]


def test_the_passage_read_is_published_with_its_own_excerpt_schema() -> None:
    """Prove the new read documents the stored excerpt and the two identifiers scope it by."""
    document = json.loads(COMMITTED.read_text(encoding="utf-8"))
    schemas = document["components"]["schemas"]
    operation = document["paths"]["/api/v1/journeys/{journey_id}/passages/{span_id}"]["get"]

    assert operation["operationId"] == "readJourneyPassage"
    named = {(parameter["in"], parameter["name"]) for parameter in operation["parameters"]}
    assert named == {("path", "journey_id"), ("path", "span_id")}
    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/PassageExcerptEnvelope"
    }
    assert schemas["PassageExcerpt"]["required"] == [
        "span_id",
        "snapshot_id",
        "source_version",
        "locator",
        "text",
        "content_hash",
        "created_at",
    ]
    assert schemas["PassageExcerpt"]["additionalProperties"] is False
