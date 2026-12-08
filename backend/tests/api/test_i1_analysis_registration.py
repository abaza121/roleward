"""I1.30 acceptance tests: the analysis and review routes on the real application.

`create_app` mounts the I1.28 analysis router and the I1.27 review router, so these tests never
build a router or an application of their own and never override a dependency: every request goes
through the real session, CSRF, journey-scope, analysis and review wiring the deployed process
serves, including the committed scripted gateway the analysis service resolves.

Each test proves one acceptance item of the card:

* a fresh real application registers an account, reads its session, creates a journey, starts a
  fixture job analysis, polls its persisted status, reads the committed requirements with their
  exact verified spans, applies a gap-review decision and reads the reviewed version back — the
  whole fixture execution path, reachable through the real application;
* a foreign journey answers the identical `NOT_FOUND` body, status and headers as an unknown one for
  every one of the five routes, so owner and journey scope are resolved before any data access;
* the five routes are registered and documented in every environment, answered with `401` without a
  session, and absent from the dev-only gate: only `ROLEWARD_ENV=dev` adds the fixture routes;
* the published document names the five paths, their operations, their strict request bodies and
  the shared failure envelope, hoists every inline definition, resolves every reference, and
  exposes no credential, private text or internal adapter type;
* the committed `backend/openapi.json` and `frontend/src/api/generated.d.ts` are the fresh exports
  of the mounted application rather than older revisions of it.

Every value is synthetic: `example.test` addresses, the frozen `backend-01` scenario text the
scripted gateway answers for, invented claim wording, a migrated copy of the session's database
template and telemetry switched off. Nothing here opens a socket, calls a provider or reads a real
document; the suite's autouse network guard stays in force.
"""

from __future__ import annotations

import json
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.knowledge_catalog import SqliteKnowledgeCatalog
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.app import create_app
from roleward.api.auth import CSRF_HEADER_NAME
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.dev import cli
from roleward.dev.fixtures import load_scenario
from roleward.engine.contracts.claim import ClaimBasis, CompetencyClaim
from roleward.engine.contracts.enums import RelationType
from roleward.engine.contracts.gap_analysis import (
    ClaimVersionRef,
    GapAnalysis,
    GapBasis,
    GapMappingRef,
    RequirementVersionRef,
    SourceVersionRef,
)
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.contracts.profile import CandidateProfileVersion
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.store import CapturedSourceRecord
from roleward.engine.runtime.input_text import NormalisedText

#: Environment the walkthrough application reports. `test` is not `dev`, so no fixture route is
#: mounted and the walkthrough proves the analysis and review routes are not behind the dev flag.
TEST_ENVIRONMENT: Final[str] = "test"

#: Every environment the mounted routes must serve. `dev` is included to prove the routes are not
#: added by the same flag that adds the dev fixture routes.
ENVIRONMENTS: Final[tuple[str, ...]] = ("dev", "test", "staging", "production")

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"
OTHER_EMAIL: Final[str] = "other@example.test"

#: Synthetic password; it is never trimmed, so the shortest policy-clearing passphrase is used.
PASSWORD: Final[str] = "correct horse battery staple"

#: Idempotency keys, each inside the documented 8..128 character URL-safe set.
JOURNEY_KEY: Final[str] = "registration-journey-key-0001"
ANALYSIS_KEY: Final[str] = "registration-analysis-key-0001"
REVIEW_KEY: Final[str] = "registration-review-key-0001"
STALE_REVIEW_KEY: Final[str] = "registration-review-key-0002"

#: The US-04 form every journey create submits: a four-week interview sprint at ten hours a week.
JOURNEY_FORM: Final[Mapping[str, object]] = {
    "mode": "interview_sprint",
    "starts_on": "2026-01-05",
    "duration_weeks": 4,
    "hours_per_week": 10,
}

#: The frozen synthetic scenario whose job text the committed scripted response quotes.
SCENARIO: Final[str] = "backend-01"

#: The snapshot identifier the committed `analyse-job` response names, so the stored snapshot must
#: carry this identifier for the proposal's spans to verify against the text the run pinned.
JOB_SOURCE_ID: Final[str] = "source:01a24276-7600-71e9-a083-f934c1b2d4e5"

#: Title and applicability the stored synthetic snapshot records.
JOB_TITLE: Final[str] = "Synthetic backend advert"
JOB_APPLICABILITY: Final[str] = "synthetic fixture analysis"

#: The requirement whose offsets this module asserts exactly, and its frozen span.
CSHARP_REQUIREMENT: Final[str] = "C# experience required: our services are written in C# on .NET."
CSHARP_SPAN: Final[tuple[int, int, str]] = (799, 821, "C# experience required")

#: The inferred requirement, which carries no span at all.
INFERRED_BASIS: Final[str] = "inferred"

#: Identifiers of the stored subjects the review reads: a gap analysis, its profile and the claim
#: the analysis cites. Each is a D-04 prefix plus a lowercase UUIDv7 and none is a real record.
GAP_ID: Final[str] = "gap:0190f3a0-0000-7000-8000-000000000101"
PROFILE_ID: Final[str] = "profile:0190f3a0-0000-7000-8000-000000000201"
CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-000000000301"
REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-000000000501"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-000000000401"
SKILL_ID: Final[str] = "skill:api-idempotency"

#: The learner's own review note; synthetic and short.
CONFIRM_NOTE: Final[str] = "Confirmed as written."

#: Fixed instants: the stored fixture rows and the learner's decision.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)
REVIEWED_AT: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

#: A journey and the identifiers nobody holds, each in the grammar the paths accept.
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"
UNKNOWN_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-0000000000ff"
UNKNOWN_GAP: Final[str] = "gap:0190f3a0-0000-7000-8000-0000000001ff"
UNKNOWN_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000ff"

#: The six mounted route templates, with their parameters unfilled, as the document spells them.
ANALYSIS_PATHS: Final[tuple[str, ...]] = (
    "/api/v1/journeys/{journey_id}/analyses",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/status",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/gaps",
    "/api/v1/journeys/{journey_id}/analyses/{run_id}/requirements",
)
REVIEW_PATHS: Final[tuple[str, ...]] = (
    "/api/v1/journeys/{journey_id}/gap-review",
    "/api/v1/journeys/{journey_id}/gap-review/{gap_id}",
)
MOUNTED_PATHS: Final[tuple[str, ...]] = (*ANALYSIS_PATHS, *REVIEW_PATHS)

#: Operations the six paths publish, so a rename or a dropped route fails here.
EXPECTED_OPERATIONS: Final[frozenset[str]] = frozenset(
    {
        "startJourneyAnalysis",
        "readJourneyAnalysisStatus",
        "readJourneyAnalysisGaps",
        "readJourneyAnalysisRequirements",
        "reviewJourneyGap",
        "readJourneyGapReview",
    }
)

#: Reference shape the generated client must be able to resolve: everything local.
LOCAL_REFERENCE_PREFIX: Final[str] = "#/"

#: Prefix a reference to a published component schema carries.
COMPONENT_SCHEMA_PREFIX: Final[str] = "#/components/schemas/"

#: Name of the JSON-Schema definitions block an inline fragment carries, which a published document
#: must not contain because its pointers cannot be resolved from a path item.
INLINE_DEFINITIONS_KEY: Final[str] = "$defs"

#: Members the published review body may carry. The replay key is not one of them: it travels in
#: the `Idempotency-Key` header, and no member names an owner, a journey or a run.
REVIEW_MEMBERS: Final[frozenset[str]] = frozenset(
    {
        "gap_id",
        "expected_version",
        "profile_id",
        "expected_profile_version",
        "intent",
        "note",
        "corrected_at",
        "classification",
        "claim_refs",
    }
)

#: Request header a probe pins to one value, so two responses differ only by their own payload.
REQUEST_ID_HEADER: Final[str] = "X-Request-ID"

#: The pinned correlation value of a foreign/unknown comparison pair.
PROBE_REQUEST_ID: Final[str] = "analysis-registration-scope-probe"

#: Names that would mean a credential, a raw document or an internal adapter type was published.
FORBIDDEN_CONTRACT_TEXT: Final[tuple[str, ...]] = (
    "llm_api_key",
    "api_key",
    "SecretStr",
    "password",
    "owner_id",
    "ScriptedGateway",
    "FixtureTopicAcquisition",
    "SqliteAnalysisRuns",
)

#: The TypeScript client the committed document is generated into, beside this backend checkout.
GENERATED_TYPES_PATH: Final[Path] = (
    Path(__file__).resolve().parents[3] / "frontend" / "src" / "api" / "generated.d.ts"
)


@dataclass(frozen=True, slots=True)
class _Harness:
    """One real application, the client driving it and the engine it serves.

    Attributes:
        client: Signed-in-capable client whose cookie jar follows the `Secure`/`SameSite` rules a
            browser would apply.
        engine: The application's own engine, used only to store the synthetic subjects the review
            routes read; no route is bypassed by it.
        app: The application under test.
    """

    client: httpx.Client
    engine: Engine
    app: FastAPI


def _settings(database_path: Path, *, environment: str = TEST_ENVIRONMENT) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; the migrated fixture copy for the
            walkthrough, an absent path for the session sweep.
        environment: Environment name the application reports; `dev` mounts the fixture routes.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=environment,
        llm_mode=LlmMode.FIXTURE,
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


@contextmanager
def _serve(database_path: Path, *, environment: str = TEST_ENVIRONMENT) -> Generator[_Harness]:
    """Serve one real application over `database_path` and dispose it on exit.

    Args:
        database_path: SQLite file the application should use.
        environment: Environment name the application reports.

    Yields:
        The harness. The context manager runs the lifespan, so the engine's file handle is released
        on every platform when the block exits.

    Notes:
        Starlette types `TestClient` against `httpx2`, which this project does not install; the cast
        restores the base its response members come from, as the other API tests do.
    """
    application = create_app(_settings(database_path, environment=environment))
    with TestClient(application, base_url=BASE_URL) as raw_client:
        engine = cast("Engine", application.state.engine)
        # The analyst operations map every requirement to a reviewed skill, so this harness stores
        # the committed reviewed catalog the way a seeded deployment has it. Application start-up
        # seeding is its own card; until it lands, an unseeded catalog refuses every analysis. A
        # harness pointed at a database that must not exist is left alone, because that probe proves
        # a refused request writes nothing at all.
        if database_path.is_file():
            SqliteKnowledgeCatalog(engine).seed_committed_catalog()
        yield _Harness(
            client=cast("httpx.Client", raw_client),
            engine=engine,
            app=application,
        )


def _register(client: httpx.Client, *, email: str = LEARNER_EMAIL) -> dict[str, object]:
    """Register the synthetic account and return the session view it received.

    Args:
        client: Client whose cookie jar receives the session cookie.
        email: Address to register; the default is the module's synthetic learner.

    Returns:
        The `result` document of the success envelope.
    """
    response = client.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return _result(response)


def _create_journey(
    client: httpx.Client, csrf: str, *, key: str = JOURNEY_KEY
) -> dict[str, object]:
    """Create the synthetic account's journey through the real route.

    Args:
        client: Signed-in client.
        csrf: Session's CSRF token, which the unsafe request must present.
        key: `Idempotency-Key` value for the create.

    Returns:
        The created journey document.
    """
    response = client.post(
        "/api/v1/journeys",
        json=dict(JOURNEY_FORM),
        headers={"Idempotency-Key": key, CSRF_HEADER_NAME: csrf},
    )
    assert response.status_code == 201, response.text
    return _result(response)


def _scenario_job_text() -> str:
    """Return the frozen job text the committed scripted response quotes.

    Returns:
        The scenario's job text at its frozen version.

    Raises:
        AssertionError: If the scenario does not carry a job text.
    """
    text = load_scenario(SCENARIO).job_text
    assert text is not None, f"{SCENARIO} must carry a job-text fixture"
    return text


def _documented_analysis() -> GapAnalysis:
    """Build one stored version-2 gap analysis resting on documented experience.

    Returns:
        A validated documented proposal the confirm intent can accept as it stands.
    """
    return GapAnalysis(
        id=GAP_ID,
        requirement=RequirementVersionRef(id=REQUIREMENT_ID, version=1),
        skill_id=SKILL_ID,
        classification=GapClassification.SUPPORTED,
        basis=GapBasis.DOCUMENTED,
        rationale=(
            f"Claim {CLAIM_ID} states {SKILL_ID} and the stored source snapshot {CV_SOURCE_ID} "
            "documents it."
        ),
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=REQUIREMENT_ID,
            to_id=SKILL_ID,
        ),
        claim_refs=(ClaimVersionRef(id=CLAIM_ID, version=1),),
        source_refs=(SourceVersionRef(id=CV_SOURCE_ID, version=1),),
        review_status=KnowledgeStatus.PROPOSED,
    )


def _documented_claim() -> CompetencyClaim:
    """Build the source-backed claim the stored analysis rests on.

    Returns:
        A documented claim about the requirement's skill, backed by the synthetic CV snapshot.
    """
    return CompetencyClaim(
        id=CLAIM_ID,
        skill_id=SKILL_ID,
        scope="Internal services handling retried writes",
        asserted_level="Working depth",
        basis=ClaimBasis.SOURCE_BACKED,
        source_ids=(CV_SOURCE_ID,),
        asserted_at=SEEDED_AT,
    )


def _profile() -> CandidateProfileVersion:
    """Build the reviewed candidate profile version the confirm records its correction on.

    Returns:
        A reviewed baseline the contract permits to have no corrections yet.
    """
    return CandidateProfileVersion(
        id=PROFILE_ID,
        version=1,
        source_ids=(CV_SOURCE_ID,),
        claimed_skill_ids=(SKILL_ID,),
        reviewed_at=SEEDED_AT,
    )


def _seed_subjects(engine: Engine, scope: Scope) -> None:
    """Store the frozen job snapshot and the subjects the review routes read, in one scope.

    The snapshot carries the identifier the committed scripted response names, so the proposal's
    spans verify against the text the analysis run pinned. The gap analysis, its profile and the
    claim it cites are written through the same scoped store the routes read, which is the only
    state no route in this card creates.

    Args:
        engine: The application's engine.
        scope: Owner and journey the rows belong to, resolved from the session and the path the
            route used, never from a request body.
    """
    store = SqliteRecordStore(engine)
    normalised = NormalisedText(_scenario_job_text())
    store.put(
        scope,
        JOB_SOURCE_ID,
        CapturedSourceRecord(
            snapshot=SourceSnapshot(
                id=JOB_SOURCE_ID,
                version=1,
                kind="job_text",
                title=JOB_TITLE,
                locator="private://i1-30-fixture",
                access_state=SourceAccessState.AVAILABLE,
                reuse_policy=SourceReusePolicy.PERMITTED,
                extraction_status="indexed",
                content_hash=normalised.content_hash,
                fetched_at=SEEDED_AT,
                applicability=JOB_APPLICABILITY,
                visibility=SourceVisibility.JOURNEY_PRIVATE,
            ),
            text=normalised.text,
        ),
        created_at=SEEDED_AT,
        expected_version=None,
    )
    store.put(scope, GAP_ID, _documented_analysis(), created_at=SEEDED_AT, expected_version=None)
    store.put(scope, PROFILE_ID, _profile(), created_at=SEEDED_AT, expected_version=None)
    store.put(scope, CLAIM_ID, _documented_claim(), created_at=SEEDED_AT, expected_version=None)


def _analyses_path(journey: str) -> str:
    """Return the collection path of one journey's analyses.

    Args:
        journey: Journey identifier.

    Returns:
        The request path, without a trailing slash so no redirect is answered.
    """
    return f"/api/v1/journeys/{journey}/analyses"


def _status_path(journey: str, run_id: str) -> str:
    """Return the persisted status path of one analysis run.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/status"


def _requirements_path(journey: str, run_id: str) -> str:
    """Return the requirements detail path of one analysis run.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/requirements"


def _gaps_path(journey: str, run_id: str) -> str:
    """Return the gap-findings path of one analysis run.

    Args:
        journey: Journey identifier.
        run_id: Run identifier.

    Returns:
        The request path.
    """
    return f"{_analyses_path(journey)}/{run_id}/gaps"


def _review_path(journey: str) -> str:
    """Return the decision path of one journey's gap review.

    Args:
        journey: Journey identifier.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/gap-review"


def _review_read_path(journey: str, gap_id: str = GAP_ID) -> str:
    """Return the read path of one reviewed analysis.

    Args:
        journey: Journey identifier.
        gap_id: Analysis identifier.

    Returns:
        The request path.
    """
    return f"{_review_path(journey)}/{gap_id}"


def _start_body(*, source_id: str = JOB_SOURCE_ID) -> bytes:
    """Serialise one job analysis start.

    Args:
        source_id: Snapshot the analysis should read.

    Returns:
        The UTF-8 encoded JSON body, which carries no text.
    """
    return json.dumps({"kind": "job", "source_id": source_id}).encode("utf-8")


def _confirm_body() -> bytes:
    """Serialise one confirm decision against the stored analysis version.

    Returns:
        The UTF-8 encoded JSON body the review route validates.
    """
    return json.dumps(
        {
            "gap_id": GAP_ID,
            "expected_version": 1,
            "profile_id": PROFILE_ID,
            "expected_profile_version": 1,
            "intent": "confirm",
            "note": CONFIRM_NOTE,
            "corrected_at": REVIEWED_AT.isoformat(),
        }
    ).encode("utf-8")


def _json(response: httpx.Response) -> dict[str, object]:
    """Return one response body as a JSON object.

    Args:
        response: Response to read.

    Returns:
        The parsed body.
    """
    parsed: object = response.json()
    assert isinstance(parsed, dict)
    return cast("dict[str, object]", parsed)


def _object(value: object) -> dict[str, object]:
    """Narrow one JSON value to an object.

    Args:
        value: Value read from a document or a response body.

    Returns:
        The value as a JSON object.
    """
    assert isinstance(value, dict), value
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a document or a response body.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list), value
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one JSON value to a string.

    Args:
        value: Value read from a document or a response body.

    Returns:
        The value as text.
    """
    assert isinstance(value, str), value
    return value


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result document.
    """
    return _object(_json(response)["result"])


def _failure_code(response: httpx.Response) -> str:
    """Return the typed code of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The closed error code as text.
    """
    return _text(_result(response)["code"])


def _walk(value: object) -> Generator[object]:
    """Yield one JSON value and every value nested inside it, depth first.

    Args:
        value: Any JSON value.

    Yields:
        The value itself, then the values it contains.
    """
    yield value
    if isinstance(value, dict):
        for child in cast("dict[str, object]", value).values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in cast("list[object]", value):
            yield from _walk(child)


def _references(value: object) -> set[str]:
    """Collect every local JSON pointer one document contains.

    Args:
        value: Any JSON value, normally the whole OpenAPI document.

    Returns:
        The `#/...` references, with external references excluded because they point elsewhere.
    """
    found: set[str] = set()
    for nested in _walk(value):
        if isinstance(nested, dict):
            reference = cast("dict[str, object]", nested).get("$ref")
            if isinstance(reference, str) and reference.startswith(LOCAL_REFERENCE_PREFIX):
                found.add(reference)
    return found


def _resolves(document: object, reference: str) -> bool:
    """Report whether one local JSON pointer addresses a value in the document.

    Args:
        document: Whole OpenAPI document.
        reference: `#/...` pointer to resolve.

    Returns:
        True when every token of the pointer exists, so the pinned client generator can bundle it.
    """
    current = document
    for raw_token in reference.removeprefix(LOCAL_REFERENCE_PREFIX).split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            mapping = cast("dict[str, object]", current)
            if token not in mapping:
                return False
            current = mapping[token]
        elif isinstance(current, list) and token.isdigit():
            sequence = cast("list[object]", current)
            if int(token) >= len(sequence):
                return False
            current = sequence[int(token)]
        else:
            return False
    return True


def _reachable_schemas(fragments: list[object], schemas: Mapping[str, object]) -> dict[str, object]:
    """Collect the component schemas a part of the document reaches, transitively.

    Args:
        fragments: Document fragments to start from, normally the analysis and review path items.
        schemas: Every published component schema, keyed by name.

    Returns:
        The reached schemas by name, including the ones the reached schemas reference.
    """
    reached: dict[str, object] = {}
    pending = list(fragments)
    while pending:
        fragment = pending.pop()
        for reference in _references(fragment):
            if not reference.startswith(COMPONENT_SCHEMA_PREFIX):
                continue
            name = reference.removeprefix(COMPONENT_SCHEMA_PREFIX)
            if name in reached or name not in schemas:
                continue
            reached[name] = schemas[name]
            pending.append(schemas[name])
    return reached


def _document() -> dict[str, object]:
    """Return the document a fresh real application publishes.

    Returns:
        The OpenAPI document of an application built with fixture-mode settings, so the assertion
        reads the same routes a deployment serves.
    """
    return create_app(_settings(Path("data") / "absent.sqlite3")).openapi()


def _responses(operation: Mapping[str, object]) -> Mapping[str, object]:
    """Return one operation's documented responses.

    Args:
        operation: Path operation object.

    Returns:
        The responses object, keyed by status code.
    """
    return _object(operation["responses"])


def _documented_failure(operation: Mapping[str, object], status: str) -> Mapping[str, object]:
    """Return one documented failure response body schema.

    Args:
        operation: Path operation object.
        status: Status code key to read.

    Returns:
        The response's JSON schema, which must be the shared failure envelope.
    """
    response = _object(_responses(operation)[status])
    return _object(_object(_object(response["content"])["application/json"])["schema"])


def test_the_real_app_analyses_and_reviews_one_journey_for_its_owner(
    migrated_db_path: Path,
) -> None:
    """A new account walks auth, journeys, analysis, requirements and the review, end to end."""
    with _serve(migrated_db_path) as harness:
        session = _register(harness.client)
        csrf = _text(session["csrf_token"])
        journey_id = _text(_create_journey(harness.client, csrf)["journey_id"])
        _seed_subjects(
            harness.engine, Scope(owner_id=_text(session["owner_id"]), journey_id=journey_id)
        )

        started = harness.client.post(
            _analyses_path(journey_id),
            content=_start_body(),
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": ANALYSIS_KEY,
                CSRF_HEADER_NAME: csrf,
            },
        )
        assert started.status_code == 201, started.text
        assert started.headers["Cache-Control"] == "no-store"
        envelope = _json(started)
        receipt = _object(envelope["result"])
        run_id = _text(envelope["run_id"])
        assert envelope["operation"] == "analyse_job"
        assert (receipt["source_id"], receipt["source_version"], receipt["replayed"]) == (
            JOB_SOURCE_ID,
            1,
            False,
        )

        status = harness.client.get(_status_path(journey_id, run_id))
        assert status.status_code == 200, status.text
        assert status.headers["Cache-Control"] == "no-store"
        document = _result(status)
        assert (document["run_id"], document["operation"]) == (run_id, "analyse_job")
        assert document["status"] == "complete"
        assert document["resumable"] is False
        # The status read says only that a result exists; the document stays on the detail read.
        assert document["result_available"] is True
        assert "result" not in document

        requirements = harness.client.get(_requirements_path(journey_id, run_id))
        assert requirements.status_code == 200, requirements.text
        assert requirements.headers["Cache-Control"] == "no-store"
        analysis = _result(requirements)
        assert (analysis["analysis_run_id"], analysis["source_id"]) == (run_id, JOB_SOURCE_ID)
        findings = [_object(item) for item in _items(analysis["requirements"])]
        csharp = next(item for item in findings if item["text"] == CSHARP_REQUIREMENT)
        span = _object(_items(csharp["spans"])[0])
        start, end, excerpt = CSHARP_SPAN
        assert (_offset(span, "start"), _offset(span, "end")) == (start, end)
        assert _text(span["excerpt"]) == excerpt
        # The span is the exact half-open slice of the text the run pinned, not a re-typed quote.
        assert _scenario_job_text()[start:end] == excerpt
        assert all(_items(item["spans"]) for item in findings if item["basis"] != INFERRED_BASIS)
        inferred = [item for item in findings if item["basis"] == INFERRED_BASIS]
        assert inferred and all(_items(item["spans"]) == [] for item in inferred)

        # The gap findings read serves only a run that committed a gap analysis. This job run is
        # refused with the typed rule and no content, so the policy is never re-run to answer it.
        gaps = harness.client.get(_gaps_path(journey_id, run_id))
        assert gaps.status_code == 422, gaps.text
        assert _failure_code(gaps) == "INVALID_DOCUMENT"
        assert "findings" not in json.dumps(_json(gaps))

        decided = harness.client.put(
            _review_path(journey_id),
            content=_confirm_body(),
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": REVIEW_KEY,
                CSRF_HEADER_NAME: csrf,
            },
        )
        assert decided.status_code == 200, decided.text
        assert decided.headers["Cache-Control"] == "no-store"
        reviewed = _result(decided)
        assert _json(decided)["operation"] == "review_analysis"
        assert (reviewed["intent"], reviewed["replayed"]) == ("confirm", False)
        assert (reviewed["analysis_version"], reviewed["profile_version"]) == (2, 2)
        assert _object(reviewed["analysis"])["review_status"] == KnowledgeStatus.ACCEPTED.value
        assert _object(reviewed["correction"])["note"] == CONFIRM_NOTE
        assert [_object(ref)["record_id"] for ref in _items(reviewed["changed_input_refs"])] == [
            GAP_ID,
            PROFILE_ID,
        ]

        # A replay of the same key returns the stored receipt and writes no third version.
        replayed = harness.client.put(
            _review_path(journey_id),
            content=_confirm_body(),
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": REVIEW_KEY,
                CSRF_HEADER_NAME: csrf,
            },
        )
        assert replayed.status_code == 200, replayed.text
        assert (_result(replayed)["replayed"], _result(replayed)["analysis_version"]) == (True, 2)

        # The same decision stated again at the version it already superseded writes nothing.
        stale = harness.client.put(
            _review_path(journey_id),
            content=_confirm_body(),
            headers={
                "Content-Type": "application/json",
                "Idempotency-Key": STALE_REVIEW_KEY,
                CSRF_HEADER_NAME: csrf,
            },
        )
        assert stale.status_code == 409, stale.text
        assert _failure_code(stale) == "STALE_VERSION"

        current = harness.client.get(_review_read_path(journey_id))
        assert current.status_code == 200, current.text
        held = _result(current)
        assert (held["gap_id"], held["version"], held["is_current"]) == (GAP_ID, 2, True)
        assert _object(held["analysis"])["review_status"] == KnowledgeStatus.ACCEPTED.value

        # The version before the review is still readable exactly as it was stored.
        superseded = harness.client.get(_review_read_path(journey_id), params={"version": 1})
        assert superseded.status_code == 200, superseded.text
        history = _result(superseded)
        assert (history["version"], history["is_current"]) == (1, False)
        assert _object(history["analysis"])["review_status"] == KnowledgeStatus.PROPOSED.value


def test_a_foreign_or_unknown_identifier_is_the_identical_denial_before_any_data_access(
    migrated_db_path: Path,
) -> None:
    """Another account's journey answers every route exactly like an identifier nobody holds."""
    with _serve(migrated_db_path) as owner:
        owner_csrf = _text(_register(owner.client)["csrf_token"])
        foreign_journey = _text(_create_journey(owner.client, owner_csrf)["journey_id"])

    with _serve(migrated_db_path) as stranger:
        stranger_csrf = _text(_register(stranger.client, email=OTHER_EMAIL)["csrf_token"])
        pinned = {REQUEST_ID_HEADER: PROBE_REQUEST_ID}
        headers = {"Content-Type": "application/json", CSRF_HEADER_NAME: stranger_csrf, **pinned}
        pairs = (
            (
                stranger.client.get(_status_path(foreign_journey, UNKNOWN_RUN), headers=pinned),
                stranger.client.get(_status_path(UNKNOWN_JOURNEY, UNKNOWN_RUN), headers=pinned),
            ),
            (
                stranger.client.get(
                    _requirements_path(foreign_journey, UNKNOWN_RUN), headers=pinned
                ),
                stranger.client.get(
                    _requirements_path(UNKNOWN_JOURNEY, UNKNOWN_RUN), headers=pinned
                ),
            ),
            (
                stranger.client.get(_gaps_path(foreign_journey, UNKNOWN_RUN), headers=pinned),
                stranger.client.get(_gaps_path(UNKNOWN_JOURNEY, UNKNOWN_RUN), headers=pinned),
            ),
            (
                stranger.client.post(
                    _analyses_path(foreign_journey),
                    content=_start_body(source_id=UNKNOWN_SOURCE),
                    headers={**headers, "Idempotency-Key": ANALYSIS_KEY},
                ),
                stranger.client.post(
                    _analyses_path(UNKNOWN_JOURNEY),
                    content=_start_body(source_id=UNKNOWN_SOURCE),
                    headers={**headers, "Idempotency-Key": ANALYSIS_KEY},
                ),
            ),
            (
                stranger.client.put(
                    _review_path(foreign_journey),
                    content=_confirm_body(),
                    headers={**headers, "Idempotency-Key": REVIEW_KEY},
                ),
                stranger.client.put(
                    _review_path(UNKNOWN_JOURNEY),
                    content=_confirm_body(),
                    headers={**headers, "Idempotency-Key": REVIEW_KEY},
                ),
            ),
            (
                stranger.client.get(
                    _review_read_path(foreign_journey, UNKNOWN_GAP), headers=pinned
                ),
                stranger.client.get(
                    _review_read_path(UNKNOWN_JOURNEY, UNKNOWN_GAP), headers=pinned
                ),
            ),
        )

    for foreign, unknown in pairs:
        assert foreign.status_code == unknown.status_code == 404, foreign.text
        assert foreign.content == unknown.content
        assert foreign.json()["result"]["code"] == "NOT_FOUND"
        assert foreign.json()["result"]["details"] == {}
        assert {name: value for name, value in foreign.headers.items() if name != "date"} == {
            name: value for name, value in unknown.headers.items() if name != "date"
        }


@pytest.mark.parametrize("environment", ENVIRONMENTS)
def test_the_analysis_and_review_routes_are_mounted_scoped_in_every_environment(
    tmp_path: Path, environment: str
) -> None:
    """Every environment serves the five routes; only `dev` adds the fixture routes."""
    absent = tmp_path / "absent" / "roleward.sqlite3"
    paths = _object(_document_for(absent, environment)["paths"])

    assert set(MOUNTED_PATHS) <= set(paths)
    assert ("/api/v1/dev/fixtures" in paths) is (environment == "dev")

    with _serve(absent, environment=environment) as harness:
        journey_id = UNKNOWN_JOURNEY
        headers = {"Content-Type": "application/json", "Idempotency-Key": ANALYSIS_KEY}
        probes = (
            harness.client.get(_status_path(journey_id, UNKNOWN_RUN)),
            harness.client.get(_gaps_path(journey_id, UNKNOWN_RUN)),
            harness.client.get(_requirements_path(journey_id, UNKNOWN_RUN)),
            harness.client.post(_analyses_path(journey_id), content=_start_body(), headers=headers),
            harness.client.put(_review_path(journey_id), content=_confirm_body(), headers=headers),
            harness.client.get(_review_read_path(journey_id, UNKNOWN_GAP)),
        )

    for response in probes:
        assert response.status_code == 401, (environment, response.text)
        assert _failure_code(response) == "UNAUTHENTICATED"
        assert response.headers["WWW-Authenticate"] == "Session"
    assert not absent.exists(), "a refused request must not create the database file"


def _document_for(database_path: Path, environment: str) -> dict[str, object]:
    """Return the document one environment's application publishes.

    Args:
        database_path: Database path the application is configured with; never created.
        environment: Environment name the application reports.

    Returns:
        The application's OpenAPI document, with every schema definition hoisted.
    """
    return create_app(_settings(database_path, environment=environment)).openapi()


def test_the_published_contract_documents_the_analysis_and_review_operations() -> None:
    """The real document names the five operations, their bodies and the shared failure envelope."""
    document = _document()
    paths = _object(document["paths"])
    schemas = _object(_object(document["components"])["schemas"])
    operations = {
        _text(_object(_object(paths[path])[method])["operationId"])
        for path in MOUNTED_PATHS
        for method in _object(paths[path])
        if method in {"get", "post", "put"}
    }
    assert operations == set(EXPECTED_OPERATIONS)

    # Every operation documents the same scope and validation refusals the routes answer, as the
    # shared failure envelope rather than FastAPI's own error body.
    for path in MOUNTED_PATHS:
        for method in _object(paths[path]):
            if method not in {"get", "post", "put"}:
                continue
            operation = _object(_object(paths[path])[method])
            assert {"401", "404", "422"} <= set(_responses(operation)), (path, method)
            for status in ("401", "404", "422"):
                assert _documented_failure(operation, status)["$ref"] == (
                    "#/components/schemas/FailureEnvelope"
                )

    start = _object(_object(paths["/api/v1/journeys/{journey_id}/analyses"])["post"])
    assert {"403", "409", "413", "415", "429", "502", "503"} <= set(_responses(start))
    decide = _object(_object(paths["/api/v1/journeys/{journey_id}/gap-review"])["put"])
    assert {"403", "409"} <= set(_responses(decide))

    # The start route reads its bounded body by hand after the session, CSRF and journey ownership
    # are resolved, so the document states the body it validates rather than declaring a parameter:
    # the kind plus the input members each kind reads, the replay key in the header, and no owner,
    # journey or text. Which member pairs with which kind is the model's own rule; the schema states
    # the closed set of members and the one every start must carry.
    start_body = _object(
        _object(_object(_object(start["requestBody"])["content"])["application/json"])["schema"]
    )
    assert _object(start["requestBody"])["required"] is True
    assert set(_object(start_body["properties"])) == {
        "kind",
        "source_id",
        "job_run_id",
        "candidate_run_id",
        "schema_version",
    }
    assert _items(start_body["required"]) == ["kind"]
    assert start_body["additionalProperties"] is False
    assert _object(_object(start_body["properties"])["kind"])["$ref"] == (
        "#/components/schemas/AnalysisKind"
    )
    assert {_text(item) for item in _items(_object(schemas["AnalysisKind"])["enum"])} == {
        "job",
        "candidate",
        "gaps",
    }
    start_result = _object(_object(schemas["AnalysisStartEnvelope"])["properties"])["result"]
    assert _text(_object(start_result)["$ref"]).endswith("/AnalysisStartReceipt")
    # A snapshot start reports the snapshot it pinned; a gap start reports the two runs it read, so
    # exactly one of the two shapes is filled and the receipt names both kinds of input.
    assert set(_object(_object(schemas["AnalysisStartReceipt"])["properties"])) == {
        "schema_version",
        "source_id",
        "source_version",
        "job_run_id",
        "candidate_run_id",
        "replayed",
    }
    decide_body = _object(
        _object(_object(_object(decide["requestBody"])["content"])["application/json"])["schema"]
    )
    assert _text(_object(decide_body)["$ref"]) == "#/components/schemas/GapReviewRequest"
    decide_model = _object(schemas["GapReviewRequest"])
    assert set(_object(decide_model["properties"])) == REVIEW_MEMBERS | {"schema_version"}
    # A strict model refuses every unknown key, so the published body does too.
    assert decide_model["additionalProperties"] is False

    # The read publishes the record version and whether it is current, which is what a reload of
    # the review panel needs, the reviewed profile a correction must extend, and the analysis
    # document it carries rather than a summary.
    read_schema = _object(schemas["GapReviewReadResult"])["properties"]
    assert set(_object(read_schema)) >= {
        "gap_id",
        "version",
        "is_current",
        "profile",
        "analysis",
    }
    profile_member = _object(_object(read_schema)["profile"])
    assert [_object(item).get("$ref") for item in _items(profile_member["anyOf"])] == [
        "#/components/schemas/ProfileRefDocument",
        None,
    ]
    assert set(_object(_object(schemas["ProfileRefDocument"])["properties"])) == {
        "profile_id",
        "profile_version",
        "schema_version",
    }

    # A gap result names the stored analysis each finding minted, so the review read and the review
    # route can address it: the identifier and the version are published beside the lineage the
    # finding already carried, and both are required rather than optional defaults.
    finding_schema = _object(schemas["GapFindingDocument"])
    assert set(_object(finding_schema["properties"])) >= {"gap_id", "gap_version"}
    assert {"gap_id", "gap_version"} <= set(_items(finding_schema["required"]))

    for nested in _walk(document):
        if isinstance(nested, dict):
            assert INLINE_DEFINITIONS_KEY not in nested
    assert [
        reference for reference in _references(document) if not _resolves(document, reference)
    ] == []
    serialised = json.dumps(
        {
            "paths": {path: paths[path] for path in MOUNTED_PATHS},
            "components": {
                "schemas": _reachable_schemas([paths[path] for path in MOUNTED_PATHS], schemas)
            },
        },
        sort_keys=True,
    )
    for forbidden in FORBIDDEN_CONTRACT_TEXT:
        assert forbidden not in serialised, forbidden
    # The frozen job text is private input, so no excerpt of it is published with the contract.
    assert CSHARP_SPAN[2] not in serialised


def test_the_committed_artifacts_are_the_fresh_exports_of_the_mounted_routes() -> None:
    """The committed document and generated client already carry the mounted routes."""
    assert cli.openapi_drift() == ()
    committed = _object(json.loads(cli.OPENAPI_PATH.read_text(encoding="utf-8")))
    paths = _object(committed["paths"])

    assert set(MOUNTED_PATHS) <= set(paths)
    assert {
        _text(_object(_object(paths[path])[method])["operationId"])
        for path in MOUNTED_PATHS
        for method in _object(paths[path])
        if method in {"get", "post", "put"}
    } == set(EXPECTED_OPERATIONS)

    generated = GENERATED_TYPES_PATH.read_text(encoding="utf-8")
    for path in MOUNTED_PATHS:
        assert f'"{path}"' in generated, path
    for operation in EXPECTED_OPERATIONS:
        assert operation in generated, operation


def _offset(document: Mapping[str, object], field: str) -> int:
    """Return one documented offset as an integer.

    Args:
        document: Object holding the offset.
        field: Name of the offset field.

    Returns:
        The offset, which the contract bounds to a non-negative integer.
    """
    value = document[field]
    assert isinstance(value, int), value
    return value
