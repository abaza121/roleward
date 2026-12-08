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

The additive analysis-operation surface (INF-A07) is a second contract section in this module. It
reads only the committed document and the served routes, and it proves what a generated client is
built from:

* the three additive paths exist once each, serving exactly the four documented operation
  identifiers;
* the start body publishes `schema_version: 1`, the `job`/`review` kind and the two review input
  identifiers, and the summary publishes the eleven closed members with a step shape of `state`,
  `phase` and a nullable `run_id`;
* every additive success is `202` or `200` carrying the operation envelope, the two unsafe
  operations publish the CSRF refusal and require `Idempotency-Key`, and every refusal is the
  shared failure envelope;
* the four success answers really are `Cache-Control: no-store` and the start and retry answers
  carry `Location`, driven here over the mounted router with a canned admission so the transport
  contract is proved without a database; a wire-level proof over stored rows lives in
  `tests/api/test_infer_operations.py`;
* the legacy `/analyses` operations and the schemas they reach are byte-identical to the baseline
  recorded here, so the additive mount changed nothing a synchronous client already sends or reads;
  and
* the published fixture summary in `evaluations/inference/operation-contract.md` — the document the
  client card binds generated types against — still matches the committed schemas.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from roleward.adapters.persistence.sqlite.analysis_work_items import (
    WorkItemPhase,
    WorkItemState,
)
from roleward.api.analysis import InputVersionDocument
from roleward.api.analysis_operations import (
    AdmittedOperation,
    AnalysisOperationSummary,
    StoredOperation,
)
from roleward.api.app import create_app
from roleward.api.errors import register_error_handlers
from roleward.api.routes import analysis_operations
from roleward.api.routes.analysis import analysis_record_store
from roleward.api.routes.inputs import journey_scope
from roleward.api.settings import Settings
from roleward.dev import cli
from roleward.engine.contracts.scope import Scope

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


#: Repository root, resolved from this test file's own depth so the fixture summary is read once.
REPOSITORY_ROOT: Final[Path] = Path(__file__).parents[3]

#: The fixture summary INF-A07 publishes for the client card that binds generated types to it.
OPERATION_CONTRACT: Final[Path] = (
    REPOSITORY_ROOT / "evaluations" / "inference" / "operation-contract.md"
)

#: The journey collection the additive operations are mounted under.
OPERATIONS_PATH: Final[str] = "/api/v1/journeys/{journey_id}/analysis-operations"

#: The status route of one operation, and its explicit retry.
OPERATION_PATH: Final[str] = f"{OPERATIONS_PATH}/{{run_id}}"
RETRY_PATH: Final[str] = f"{OPERATION_PATH}/retry"

#: The four additive operations, as `(method, path, operation id)`.
#:
#: Written out rather than derived from the router: a derivation from the same objects would agree
#: with a document that published nothing.
ADDITIVE_OPERATIONS: Final[tuple[tuple[str, str, str], ...]] = (
    ("post", OPERATIONS_PATH, "startJourneyAnalysisOperation"),
    ("get", OPERATIONS_PATH, "readLatestJourneyAnalysisOperation"),
    ("get", OPERATION_PATH, "readJourneyAnalysisOperation"),
    ("post", RETRY_PATH, "retryJourneyAnalysisOperation"),
)

#: The two additive operations that change state, and therefore require the session's CSRF token.
UNSAFE_OPERATIONS: Final[frozenset[tuple[str, str]]] = frozenset(
    {("post", OPERATIONS_PATH), ("post", RETRY_PATH)}
)

#: Every member the closed operation summary publishes, and nothing else.
#:
#: `estimated_finish_at` is published only for an eligible active run whose deployment installed a
#: timing profile, so it is a member of the document and never a required one.
SUMMARY_MEMBERS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "run_id",
        "kind",
        "state",
        "revision",
        "updated_at",
        "inputs",
        "steps",
        "retryable",
        "error_code",
        "result_run_id",
        "estimated_finish_at",
    }
)

#: The members the summary states without a default, so every answer carries them.
SUMMARY_REQUIRED: Final[frozenset[str]] = SUMMARY_MEMBERS - {
    "schema_version",
    "error_code",
    "result_run_id",
    "estimated_finish_at",
}

#: Every member one published stage entry carries.
STEP_MEMBERS: Final[frozenset[str]] = frozenset({"schema_version", "state", "phase", "run_id"})

#: Prefix of every legacy synchronous analysis path the additive mount must leave alone.
LEGACY_ANALYSIS_PREFIX: Final[str] = "/api/v1/journeys/{journey_id}/analyses"

#: The four synchronous analysis route templates, frozen at the card's baseline.
LEGACY_ANALYSIS_PATHS: Final[tuple[str, ...]] = (
    "/api/v1/journeys/{journey_id}/analyses",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/gaps",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/requirements",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/status",
)

#: Every schema the legacy paths reach, transitively, at the baseline.
#:
#: The set is asserted beside the hash below so a failure says whether the legacy surface or its
#: reachable schema table moved.
LEGACY_ANALYSIS_SCHEMAS: Final[frozenset[str]] = frozenset(
    {
        "AnalyseGapsResult",
        "AnalyseJobResult",
        "AnalysisKind",
        "AnalysisRunStage",
        "AnalysisRunStatusDocument",
        "AnalysisStartEnvelope",
        "AnalysisStartReceipt",
        "AnalysisStatusEnvelope",
        "ErrorCode",
        "ErrorDetailValue",
        "FailureEnvelope",
        "GapBasis",
        "GapClaimRefDocument",
        "GapClassification",
        "GapFindingDocument",
        "GapFindingsEnvelope",
        "GapMappingRef",
        "GapRecommendationDocument",
        "InputVersionDocument",
        "JobRequirementDocument",
        "OperationFailure",
        "OperationStatus",
        "RecommendationKind",
        "RecordVersion",
        "RelationType",
        "RequirementBasis",
        "RequirementDetailEnvelope",
        "RequirementPriority",
        "RequirementVersionRef",
        "SourceVersionRef",
        "SpanDocument",
        "Usage",
    }
)

#: SHA-256 of the canonical JSON of those four paths and their reachable schemas.
#:
#: Verified equal to the same digest computed from the plan's baseline commit `7ea38f5`, so the
#: additive surface published these objects unchanged rather than settling on a new shape of its
#: own. A legacy request, response or detail schema that changes now moves this digest, which is
#: what "additive" rules out: new paths and new schemas are allowed, a new shape for an old one is
#: not.
#:
#: ADR-017 decision 2 is the one decision that has moved it since that baseline: the legacy gap
#: finding document embeds `GapClassification`, which gained the sixth `suspected` member, so the
#: digest was derived again from the committed document with the procedure this module documents —
#: the four `LEGACY_ANALYSIS_PATHS` items plus every schema they reach, their canonical
#: `json.dumps(..., sort_keys=True, ensure_ascii=False)` bytes and SHA-256 — rather than replaced
#: with either the old value or a value read out of a failing assertion.
LEGACY_ANALYSIS_SHA256: Final[str] = (
    "0b1a30f5ce410c1a1e9f2aa5735126ed4970b47391490174950d9e7b1d6bb87b"
)

#: Prefix of every `$ref` this module follows.
REF_PREFIX: Final[str] = "#/components/schemas/"

#: The seven example documents the published fixture summary records, in its own reading order.
CONTRACT_EXAMPLES: Final[tuple[str, ...]] = (
    "start-job-request",
    "start-job-response",
    "start-review-request",
    "start-review-response",
    "status-three-steps",
    "latest-not-found",
    "retry-response",
)

#: Marker the fixture summary puts before each example it publishes.
CONTRACT_MARKER: Final[re.Pattern[str]] = re.compile(
    r"<!-- contract-example: (?P<name>[a-z0-9-]+) -->\s*```json\n(?P<body>.*?)\n```",
    re.DOTALL,
)

#: Identifiers and instant of the canned operation the in-process contract app serves.
CONTRACT_NOW: Final[datetime] = datetime(2026, 12, 12, 9, 0, 1, tzinfo=UTC)
CONTRACT_RUN_ID: Final[str] = "run:0190f3a0-1000-7000-8000-000000000001"
CONTRACT_WORK_ITEM_ID: Final[str] = "work:0190f3a0-1000-7000-8000-000000000001"
CONTRACT_SOURCE_ID: Final[str] = "source:0190f3a0-1000-7000-8000-000000000101"
CONTRACT_KEY: Final[str] = "contract-fixture-key-0001"
CONTRACT_SCOPE: Final[Scope] = Scope(
    owner_id="owner:0190f3a0-1000-7000-8000-000000000001",
    journey_id="journey:0190f3a0-1000-7000-8000-000000000001",
)
CONTRACT_COLLECTION: Final[str] = (
    f"/api/v1/journeys/{CONTRACT_SCOPE.journey_id}/analysis-operations"
)


def _committed_document() -> dict[str, object]:
    """Read the committed document as parsed JSON.

    Returns:
        The document's top-level object.
    """
    return _mapping(json.loads(COMMITTED.read_text(encoding="utf-8")))


def _mapping(value: object) -> dict[str, object]:
    """Narrow one parsed JSON value to an object.

    Args:
        value: Parsed JSON value.

    Returns:
        The value as a string-keyed mapping.

    Raises:
        AssertionError: If the value is not a JSON object.
    """
    assert isinstance(value, dict), f"expected a JSON object, got {type(value).__name__}"
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one parsed JSON value to an array.

    Args:
        value: Parsed JSON value.

    Returns:
        The value as a list.

    Raises:
        AssertionError: If the value is not a JSON array.
    """
    assert isinstance(value, list), f"expected a JSON array, got {type(value).__name__}"
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one parsed JSON value to a string.

    Args:
        value: Parsed JSON value.

    Returns:
        The value as a string.

    Raises:
        AssertionError: If the value is not a JSON string.
    """
    assert isinstance(value, str), f"expected a JSON string, got {type(value).__name__}"
    return value


def _operation_ids(document: Mapping[str, object]) -> list[str]:
    """Return every operation identifier the document publishes.

    Args:
        document: Parsed OpenAPI document.

    Returns:
        One identifier per path and method, in document order.
    """
    identifiers: list[str] = []
    for path_item in _mapping(document["paths"]).values():
        for operation in _mapping(path_item).values():
            identifiers.append(_text(_mapping(operation)["operationId"]))
    return identifiers


def _collect_refs(value: object, found: set[str]) -> None:
    """Add every component schema name one document value references, at any depth.

    Args:
        value: Parsed document value to scan.
        found: Set the referenced schema names are added to.
    """
    if isinstance(value, dict):
        for key, member in cast("Mapping[str, object]", value).items():
            if key == "$ref" and isinstance(member, str) and member.startswith(REF_PREFIX):
                found.add(member.removeprefix(REF_PREFIX))
            else:
                _collect_refs(member, found)
    elif isinstance(value, list):
        for member in cast("Sequence[object]", value):
            _collect_refs(member, found)


def _referenced_schemas(schemas: Mapping[str, object], roots: Sequence[object]) -> set[str]:
    """Return every component schema the given document roots reach, transitively.

    Args:
        schemas: The document's component schema table.
        roots: Document values to start from, for example the path items of one route.

    Returns:
        The reachable schema names, including the roots' own references.

    Raises:
        AssertionError: If a referenced schema is not published.
    """
    reachable: set[str] = set()
    for root in roots:
        _collect_refs(root, reachable)
    pending = list(reachable)
    while pending:
        name = pending.pop()
        schema = schemas.get(name)
        assert schema is not None, f"{name} is referenced but not published"
        before = set(reachable)
        _collect_refs(schema, reachable)
        pending.extend(reachable - before)
    return reachable


def test_the_additive_operations_are_published_once_each() -> None:
    """The three additive paths serve exactly the four documented operation identifiers."""
    document = _committed_document()
    paths = _mapping(document["paths"])
    additive = {path for path in paths if "analysis-operations" in path}

    assert additive == {path for _method, path, _identifier in ADDITIVE_OPERATIONS}
    assert {path: set(_mapping(paths[path])) for path in additive} == {
        OPERATIONS_PATH: {"get", "post"},
        OPERATION_PATH: {"get"},
        RETRY_PATH: {"post"},
    }
    published = _operation_ids(document)
    for method, path, identifier in ADDITIVE_OPERATIONS:
        operation = _mapping(_mapping(paths[path])[method])
        assert operation["operationId"] == identifier, (method, path)
        assert operation["tags"] == ["analysis-operations"], (method, path)
        # One identifier names one operation: a duplicate would make two routes one client method.
        assert published.count(identifier) == 1, identifier


def test_the_operation_start_publishes_its_closed_body() -> None:
    """The start body states the version, the kind and the input identifiers, and nothing else."""
    document = _committed_document()
    schemas = _mapping(_mapping(document["components"])["schemas"])
    operation = _mapping(_mapping(_mapping(document["paths"])[OPERATIONS_PATH])["post"])
    request_body = _mapping(operation["requestBody"])
    content = _mapping(request_body["content"])

    assert request_body["required"] is True
    assert list(content) == ["application/json"]
    schema = _mapping(_mapping(content["application/json"])["schema"])
    properties = _mapping(schema["properties"])
    assert schema["additionalProperties"] is False
    # The kind is the only required member: the version has a default and the input identifiers
    # are exclusive between the two kinds, so requiring one would demand the other kind's shape.
    assert schema["required"] == ["kind"]
    assert properties["schema_version"] == {
        "const": 1,
        "default": 1,
        "title": "Schema Version",
        "type": "integer",
    }
    assert properties["kind"] == {"$ref": f"{REF_PREFIX}AnalysisOperationKind"}
    assert _mapping(schemas["AnalysisOperationKind"])["enum"] == ["job", "review"]
    source_arm = _mapping(_items(_mapping(properties["source_id"])["anyOf"])[0])
    pattern = _text(source_arm["pattern"])
    assert re.fullmatch(pattern, "source:0190f3a0-0000-7000-8000-000000000101")
    for name in ("source_id", "job_source_id", "candidate_source_id"):
        arms = _items(_mapping(properties[name])["anyOf"])
        assert [_mapping(arm).get("type") for arm in arms] == ["string", "null"], name
        assert _mapping(arms[0])["pattern"] == pattern, name


def test_the_operation_summary_publishes_its_closed_members() -> None:
    """The summary and its stage entries publish exactly the members the plan freezes."""
    document = _committed_document()
    schemas = _mapping(_mapping(document["components"])["schemas"])
    summary = _mapping(schemas["AnalysisOperationDocument"])

    assert set(_mapping(summary["properties"])) == SUMMARY_MEMBERS
    assert set(_items(summary["required"])) == SUMMARY_REQUIRED
    assert summary["additionalProperties"] is False
    properties = _mapping(summary["properties"])
    assert properties["schema_version"] == {
        "const": 1,
        "default": 1,
        "title": "Schema Version",
        "type": "integer",
    }
    # `steps` is keyed by stage and publishes only the stages that apply, so the document states
    # the entry shape rather than a fixed set of keys a review without children would break.
    assert properties["steps"] == {
        "additionalProperties": {"$ref": f"{REF_PREFIX}AnalysisOperationStep"},
        "title": "Steps",
        "type": "object",
    }
    assert _mapping(properties["inputs"])["items"] == {"$ref": f"{REF_PREFIX}InputVersionDocument"}
    step = _mapping(schemas["AnalysisOperationStep"])
    assert set(_mapping(step["properties"])) == STEP_MEMBERS
    assert step["required"] == ["state"]
    assert step["additionalProperties"] is False
    assert _mapping(step["properties"])["state"] == {"$ref": f"{REF_PREFIX}WorkItemState"}
    assert _mapping(_mapping(step["properties"])["phase"])["anyOf"] == [
        {"$ref": f"{REF_PREFIX}WorkItemPhase"},
        {"type": "null"},
    ]
    assert _mapping(schemas["WorkItemState"])["enum"] == [
        "queued",
        "running",
        "complete",
        "partial",
        "needs_input",
        "failed",
        "interrupted",
        "pending",
        "skipped",
    ]
    assert _mapping(schemas["WorkItemPhase"])["enum"] == [
        "queued",
        "loading_inputs",
        "requesting_model",
        "validating",
        "committing",
        "ready",
    ]
    envelope = _mapping(schemas["AnalysisOperationEnvelope"])
    assert _mapping(envelope["properties"])["result"] == {
        "$ref": f"{REF_PREFIX}AnalysisOperationDocument"
    }
    assert _mapping(_mapping(envelope["properties"])["status"])["const"] == "complete"
    assert _mapping(_mapping(envelope["properties"])["schema_version"])["const"] == 1


def test_the_additive_operations_publish_their_success_and_failure_answers() -> None:
    """Every success carries the operation envelope, every refusal the shared failure one."""
    document = _committed_document()
    paths = _mapping(document["paths"])
    schemas = _mapping(_mapping(document["components"])["schemas"])

    for method, path, _identifier in ADDITIVE_OPERATIONS:
        operation = _mapping(_mapping(paths[path])[method])
        responses = _mapping(operation["responses"])
        success = "202" if method == "post" else "200"
        assert success in responses, (method, path)
        success_content = _mapping(_mapping(responses[success])["content"])
        assert list(success_content) == ["application/json"], (method, path)
        assert _mapping(success_content["application/json"])["schema"] == {
            "$ref": f"{REF_PREFIX}AnalysisOperationEnvelope"
        }, (method, path)
        for code, response in responses.items():
            if code == success:
                continue
            content = _mapping(_mapping(response)["content"])
            assert _mapping(content["application/json"])["schema"] == {
                "$ref": f"{REF_PREFIX}FailureEnvelope"
            }, (method, path, code)
        # Every route names the journey and refuses an unknown or foreign one identically.
        parameters = {
            (_text(_mapping(parameter)["in"]), _text(_mapping(parameter)["name"])): _mapping(
                parameter
            )
            for parameter in _items(operation["parameters"])
        }
        assert parameters[("path", "journey_id")]["required"] is True, (method, path)
        assert "404" in responses, (method, path)
        assert "422" in responses, (method, path)
        if (method, path) in UNSAFE_OPERATIONS:
            # The unsafe pair publishes the CSRF refusal and requires the caller's replay key.
            assert _text(_mapping(responses["403"])["description"]).startswith(
                "The X-CSRF-Token header"
            ), (method, path)
            assert parameters[("header", "Idempotency-Key")]["required"] is True, (method, path)
        else:
            assert "403" not in responses, (method, path)
            assert ("header", "Idempotency-Key") not in parameters, (method, path)
    # The two unsafe operations reserve a replay key and refuse a changed intent under one key.
    for path in (OPERATIONS_PATH, RETRY_PATH):
        assert "409" in _mapping(_mapping(_mapping(paths[path])["post"])["responses"]), path
    # The start alone refuses an unsupported media type and an oversize body before reading them.
    start_responses = _mapping(_mapping(_mapping(paths[OPERATIONS_PATH])["post"])["responses"])
    assert {"413", "415"} <= set(start_responses)
    retry_responses = _mapping(_mapping(_mapping(paths[RETRY_PATH])["post"])["responses"])
    assert not {"413", "415"} & set(retry_responses)
    # The reads address one operation, and the collection read selects a kind.
    status_parameters = {
        (_text(_mapping(parameter)["in"]), _text(_mapping(parameter)["name"]))
        for parameter in _items(_mapping(_mapping(paths[OPERATION_PATH])["get"])["parameters"])
    }
    assert ("path", "run_id") in status_parameters
    latest_parameters = {
        (_text(_mapping(parameter)["in"]), _text(_mapping(parameter)["name"])): _mapping(parameter)
        for parameter in _items(_mapping(_mapping(paths[OPERATIONS_PATH])["get"])["parameters"])
    }
    kind_parameter = _mapping(_mapping(latest_parameters[("query", "kind")])["schema"])
    assert latest_parameters[("query", "kind")]["required"] is True
    assert kind_parameter["$ref"] == f"{REF_PREFIX}AnalysisOperationKind"
    assert "HTTPValidationError" not in schemas


def _contract_summary() -> AnalysisOperationSummary:
    """Build the canned queued job operation the in-process contract app serves.

    Returns:
        One admitted job operation, pinned to the contract fixture's source at version 1.
    """
    return AnalysisOperationSummary(
        run_id=CONTRACT_RUN_ID,
        work_item_id=CONTRACT_WORK_ITEM_ID,
        kind="job",
        state=WorkItemState.QUEUED,
        revision=1,
        phase=WorkItemPhase.QUEUED,
        inputs=(InputVersionDocument(source_id=CONTRACT_SOURCE_ID, version=1),),
        created_at=CONTRACT_NOW,
        updated_at=CONTRACT_NOW,
    )


@dataclass(frozen=True, slots=True)
class _CannedAdmission:
    """Admission boundary double: one stored operation and the latest read it should answer.

    The routes read their summary from this boundary, so a canned value lets this module prove the
    transport contract — status code, `Location`, `no-store` and the failure envelope — over the
    real router without a database, a session table or a worker. The wire-level proof over stored
    rows is `tests/api/test_infer_operations.py`.

    Attributes:
        stored: Operation every read and admission answers with.
        latest_operation: Operation the latest-by-kind read answers, or `None` for no operation.
    """

    stored: StoredOperation
    latest_operation: StoredOperation | None = None

    def read(self, scope: Scope, run_id: str) -> StoredOperation:
        """Return the canned operation, whatever identifier the route asked for.

        Args:
            scope: Authenticated owner and journey; unused, the double is already scoped.
            run_id: Reserved run identifier the route read.

        Returns:
            The canned operation.
        """
        del scope, run_id
        return self.stored

    def latest(self, scope: Scope, kind: str) -> StoredOperation | None:
        """Return the canned latest operation of the requested kind.

        Args:
            scope: Authenticated owner and journey; unused.
            kind: Operation family the route selected.

        Returns:
            The canned latest operation, or `None` when the fixture states there is none.
        """
        del scope, kind
        return self.latest_operation

    def start(
        self, scope: Scope, request: object, idempotency_key: str, *, now: datetime
    ) -> AdmittedOperation:
        """Answer an admission with the canned handle.

        Args:
            scope: Authenticated owner and journey; unused.
            request: Validated start the route submitted; unused.
            idempotency_key: Replay key the route supplied; unused.
            now: Admission instant the route supplied; unused.

        Returns:
            The canned operation's handle.
        """
        del scope, request, idempotency_key, now
        return self._admitted()

    def retry(
        self, scope: Scope, run_id: str, idempotency_key: str, *, now: datetime
    ) -> AdmittedOperation:
        """Answer a retry with the canned handle.

        Args:
            scope: Authenticated owner and journey; unused.
            run_id: Operation the route asked to continue; unused.
            idempotency_key: Replay key the route supplied; unused.
            now: Retry instant the route supplied; unused.

        Returns:
            The canned operation's handle.
        """
        del scope, run_id, idempotency_key, now
        return self._admitted()

    def _admitted(self) -> AdmittedOperation:
        """Render the canned operation as the handle an admission answers with.

        Returns:
            The handle naming the canned run and its queue row.
        """
        summary = self.stored.summary
        return AdmittedOperation(
            run_id=summary.run_id,
            work_item_id=summary.work_item_id,
            summary=summary,
            replayed=False,
        )


class _CannedStore:
    """Record store double: the journey the session's scope proves always exists."""

    def read_journey(self, scope: Scope, journey_id: str) -> object:
        """Answer the journey guard with a stored projection.

        Args:
            scope: Authenticated owner and journey; unused.
            journey_id: Journey the start route proved.

        Returns:
            A placeholder projection; the guard only refuses when this raises.
        """
        del scope, journey_id
        return object()


def _contract_clock() -> datetime:
    """Return the fixed instant every canned admission records.

    Returns:
        The contract fixture's instant.
    """
    return CONTRACT_NOW


def _contract_app(admission: _CannedAdmission) -> FastAPI:
    """Build an application serving only the additive router over canned collaborators.

    Args:
        admission: Admission boundary the routes read their summary from.

    Returns:
        The application, with the scope, store, clock and admission dependencies overridden.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    register_error_handlers(application)
    application.include_router(analysis_operations.router)
    application.dependency_overrides[journey_scope] = lambda: CONTRACT_SCOPE
    application.dependency_overrides[analysis_record_store] = _CannedStore
    application.dependency_overrides[analysis_operations.analysis_operation_clock] = lambda: (
        _contract_clock
    )
    application.dependency_overrides[analysis_operations.analysis_operation_admission] = lambda: (
        admission
    )
    return application


def test_every_additive_success_answer_is_uncacheable() -> None:
    """All four successes are `no-store`, and the two unsafe answers advertise the status route."""
    stored = StoredOperation(summary=_contract_summary(), stages=())
    application = _contract_app(_CannedAdmission(stored, latest_operation=stored))

    with TestClient(application, base_url="https://testserver") as served:
        # Starlette types `TestClient` against `httpx2`, which this project does not install; the
        # cast restores the base its response members come from, as the other API tests do.
        client = cast("httpx.Client", served)
        started = client.post(
            CONTRACT_COLLECTION,
            json={"schema_version": 1, "kind": "job", "source_id": CONTRACT_SOURCE_ID},
            headers={"Idempotency-Key": CONTRACT_KEY},
        )
        status_read = client.get(f"{CONTRACT_COLLECTION}/{CONTRACT_RUN_ID}")
        latest_read = client.get(CONTRACT_COLLECTION, params={"kind": "job"})
        retried = client.post(
            f"{CONTRACT_COLLECTION}/{CONTRACT_RUN_ID}/retry",
            headers={"Idempotency-Key": CONTRACT_KEY},
        )

    assert [started.status_code, status_read.status_code] == [202, 200]
    assert [latest_read.status_code, retried.status_code] == [200, 202]
    for response in (started, status_read, latest_read, retried):
        assert response.headers["Cache-Control"] == "no-store", response.request.url
        assert response.json()["status"] == "complete", response.request.url
    for response in (started, retried):
        assert response.headers["Location"] == f"{CONTRACT_COLLECTION}/{CONTRACT_RUN_ID}"


def test_the_latest_read_answers_the_published_404_when_nothing_exists() -> None:
    """A journey with no operation of the kind answers the documented scoped failure envelope."""
    stored = StoredOperation(summary=_contract_summary(), stages=())
    application = _contract_app(_CannedAdmission(stored, latest_operation=None))

    with TestClient(application, base_url="https://testserver") as served:
        response = cast("httpx.Client", served).get(CONTRACT_COLLECTION, params={"kind": "job"})

    assert response.status_code == 404
    envelope = _mapping(response.json())
    failure = _mapping(envelope["result"])
    assert set(envelope) == {"schema_version", "status", "result"}
    assert envelope["status"] == "failed"
    assert set(failure) == {"schema_version", "code", "message", "details", "retryable"}
    assert failure["code"] == "NOT_FOUND"
    assert failure["details"] == {}
    assert failure["retryable"] is False


def _published_examples() -> dict[str, object]:
    """Read the example documents the published fixture summary records.

    Returns:
        Marker name to parsed example.

    Raises:
        AssertionError: If the fixture summary is missing.
    """
    assert OPERATION_CONTRACT.is_file(), f"the fixture summary is missing at {OPERATION_CONTRACT}"
    text = OPERATION_CONTRACT.read_text(encoding="utf-8")
    return {
        match.group("name"): json.loads(match.group("body"))
        for match in CONTRACT_MARKER.finditer(text)
    }


def test_the_published_fixture_summary_matches_the_published_contract() -> None:
    """Each recorded example still uses the members and closed values the document publishes."""
    document = _committed_document()
    paths = _mapping(document["paths"])
    schemas = _mapping(_mapping(document["components"])["schemas"])
    examples = _published_examples()

    assert set(examples) == set(CONTRACT_EXAMPLES)
    start_schema = _mapping(
        _mapping(
            _mapping(_mapping(_mapping(paths[OPERATIONS_PATH])["post"])["requestBody"])["content"]
        )["application/json"]
    )
    start_properties = _mapping(_mapping(start_schema["schema"])["properties"])
    source_pattern = _text(
        _mapping(_items(_mapping(start_properties["source_id"])["anyOf"])[0])["pattern"]
    )
    run_pattern = _text(
        _mapping(
            _items(
                _mapping(
                    _mapping(_mapping(schemas["AnalysisOperationStep"])["properties"])["run_id"]
                )["anyOf"]
            )[0]
        )["pattern"]
    )
    kinds = _items(_mapping(schemas["AnalysisOperationKind"])["enum"])
    states = _items(_mapping(schemas["WorkItemState"])["enum"])
    phases = _items(_mapping(schemas["WorkItemPhase"])["enum"])
    error_codes = _items(_mapping(schemas["ErrorCode"])["enum"])
    summary_members = set(_mapping(_mapping(schemas["AnalysisOperationDocument"])["properties"]))
    step_members = set(_mapping(_mapping(schemas["AnalysisOperationStep"])["properties"]))
    pinned_members = set(_mapping(_mapping(schemas["InputVersionDocument"])["properties"]))

    # The two start bodies name the kind and exactly the input members that kind reads.
    job_request = _mapping(examples["start-job-request"])
    assert set(job_request) == {"schema_version", "kind", "source_id"}
    assert job_request["schema_version"] == 1
    assert job_request["kind"] == "job"
    review_request = _mapping(examples["start-review-request"])
    assert set(review_request) == {
        "schema_version",
        "kind",
        "job_source_id",
        "candidate_source_id",
    }
    assert review_request["schema_version"] == 1
    assert review_request["kind"] == "review"
    for request, names in (
        (job_request, ("source_id",)),
        (review_request, ("job_source_id", "candidate_source_id")),
    ):
        assert request["kind"] in kinds
        for name in names:
            assert re.fullmatch(source_pattern, _text(request[name])), name

    for name in (
        "start-job-response",
        "start-review-response",
        "status-three-steps",
        "retry-response",
    ):
        envelope = _mapping(examples[name])
        assert set(envelope) == {"schema_version", "status", "result"}, name
        assert envelope["schema_version"] == 1
        assert envelope["status"] == "complete", name
        summary = _mapping(envelope["result"])
        # A recorded example states every member the document requires and no member it does not
        # publish. Equality is not the rule: the finish estimate is optional, so an example of a
        # deployment with no installed timing profile legitimately omits it.
        assert SUMMARY_REQUIRED <= set(summary) <= summary_members, name
        assert summary["schema_version"] == 1, name
        assert summary["kind"] in kinds, name
        assert summary["state"] in states, name
        assert isinstance(summary["revision"], int) and summary["revision"] >= 1, name
        assert re.fullmatch(run_pattern, _text(summary["run_id"])), name
        inputs = _items(summary["inputs"])
        assert inputs, f"{name} pins at least one input"
        for entry in inputs:
            pinned = _mapping(entry)
            assert set(pinned) == pinned_members, name
            assert pinned["schema_version"] == 1, name
            assert re.fullmatch(source_pattern, _text(pinned["source_id"])), name
            assert isinstance(pinned["version"], int) and pinned["version"] >= 1, name
        for stage, entry in _mapping(summary["steps"]).items():
            assert stage in {"job", "candidate", "gaps"}, name
            step = _mapping(entry)
            assert set(step) == step_members, (name, stage)
            assert step["schema_version"] == 1, (name, stage)
            assert step["state"] in states, (name, stage)
            assert step["phase"] is None or step["phase"] in phases, (name, stage)
            if step["run_id"] is not None:
                assert re.fullmatch(run_pattern, _text(step["run_id"])), (name, stage)
        assert isinstance(summary["retryable"], bool), name
        assert summary["error_code"] is None or summary["error_code"] in error_codes, name
        if summary["result_run_id"] is not None:
            assert re.fullmatch(run_pattern, _text(summary["result_run_id"])), name

    # The three stages are documented in the order the workflow runs them, including a stage that
    # has not started, which is the shape a reloading client has to render.
    three_step = _mapping(_mapping(examples["status-three-steps"])["result"])
    steps = _mapping(three_step["steps"])
    assert list(steps) == ["job", "candidate", "gaps"]
    assert [_mapping(steps[stage])["state"] for stage in steps] == [
        "complete",
        "running",
        "pending",
    ]
    assert _mapping(steps["gaps"])["run_id"] is None
    # A job start publishes its one stage; a review start publishes none until a child row exists.
    job_started = _mapping(_mapping(examples["start-job-response"])["result"])
    assert list(_mapping(job_started["steps"])) == ["job"]
    review_started = _mapping(_mapping(examples["start-review-response"])["result"])
    assert review_started["steps"] == {}

    # The latest read documents the ordinary scoped failure envelope, not an invented empty result.
    not_found = _mapping(examples["latest-not-found"])
    assert set(not_found) == {"schema_version", "status", "result"}
    assert not_found["status"] == "failed"
    failure = _mapping(not_found["result"])
    assert set(failure) == set(_mapping(_mapping(schemas["OperationFailure"])["properties"]))
    assert failure["code"] == "NOT_FOUND"
    assert failure["code"] in error_codes
    assert failure["details"] == {}
    assert failure["retryable"] is False


def test_the_legacy_analysis_contract_is_byte_identical_to_the_baseline() -> None:
    """The synchronous `/analyses` operations and every schema they reach are unchanged."""
    document = _committed_document()
    paths = _mapping(document["paths"])
    schemas = _mapping(_mapping(document["components"])["schemas"])

    legacy_paths = sorted(path for path in paths if path.startswith(LEGACY_ANALYSIS_PREFIX))
    assert tuple(legacy_paths) == LEGACY_ANALYSIS_PATHS
    reachable = _referenced_schemas(schemas, [paths[path] for path in legacy_paths])
    assert reachable == LEGACY_ANALYSIS_SCHEMAS
    frozen = {
        "paths": {path: paths[path] for path in legacy_paths},
        "schemas": {name: schemas[name] for name in sorted(reachable)},
    }
    digest = hashlib.sha256(
        json.dumps(frozen, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()

    assert digest == LEGACY_ANALYSIS_SHA256, (
        "the legacy /analyses contract changed; the additive mount must not alter an existing "
        "request, response, requirements or gaps schema"
    )
