"""I1.27 acceptance tests for the mounted gap review router and its composition.

These tests build a minimal authenticated application around
`roleward.api.routes.review.router` and seed two synthetic principals, their sessions, their
journeys and the records a review reads, so nothing here needs the real factory or a sign-in. The
real factory mounts the router in every environment: one test proves it publishes both review paths,
which is why the committed document and the generated client carry them.

Each test proves one acceptance item of the card:

* the decision is committed through the facade: the response names `review_analysis`, carries the
  run identifier the facade minted and reports the reviewed analysis and profile versions with the
  changed input references a later plan approval compares;
* all three intents do what the contract says — `confirm` accepts the proposal without rewriting
  its basis, `correct` records the learner's stated classification as a self-report over the claim
  they cited while the requirement-to-skill mapping stays a resolver decision, and `remove` marks
  the mapping `rejected` while keeping its content;
* the reviewed version survives a reload: a second application over the same database file reads
  the current reviewed version and the superseded original exactly as it was stored;
* a stale expected version is the typed `STALE_VERSION` with both versions and writes nothing, a
  replay of one key returns the stored receipt, and a changed body under one key is the existing
  `IDEMPOTENCY_CONFLICT`;
* scope comes from the session and the path only: a foreign and an unknown journey are the identical
  `NOT_FOUND`, a foreign and an unknown mapping are the identical `STALE_VERSION` with stored
  version `0`, a request with no session is `401` and the unsafe decision without the session's CSRF
  token is `403`, with no row written in any of those cases;
* an unknown intent, a missing field, a version that is not a positive integer and an identifier
  outside its grammar are refused through the shared failure envelope, and no refusal echoes a
  submitted value;
* the two published paths declare the failure statuses the refusal paths answer.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the identifiers, notes and claims are invented, and no code here opens a
socket, calls a provider or touches a real CV. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import json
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
from fastapi.testclient import TestClient
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    ACCOUNTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
    SESSIONS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.api.app import create_app
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.review import REVIEW_OPERATION, GapReviewService
from roleward.api.routes import review
from roleward.api.settings import Settings, TelemetryMode
from roleward.api.telemetry import build_sink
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
from roleward.engine.contracts.profile import CandidateProfileVersion, CorrectionKind
from roleward.engine.contracts.requirements import GapClassification
from roleward.engine.contracts.scope import Scope

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: The learner's decision instant; part of the reviewed profile version and of the request hash.
CORRECTED_AT: Final[datetime] = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "learner@example.test"
STRANGER_EMAIL: Final[str] = "stranger@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000001"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000002"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000000ff"

#: Owner and session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000011"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000012"
LEARNER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000021"
STRANGER_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000022"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-learner-session-token"
STRANGER_TOKEN: Final[str] = "synthetic-stranger-session-token"
LEARNER_CSRF: Final[str] = "synthetic-learner-csrf-token"
STRANGER_CSRF: Final[str] = "synthetic-stranger-csrf-token"

#: The analysis, profile and claim identifiers the review fixtures pin.
GAP_ID: Final[str] = "gap:0190f3a0-9000-7000-8000-000000000101"
STRANGER_GAP_ID: Final[str] = "gap:0190f3a0-9000-7000-8000-000000000102"
UNKNOWN_GAP: Final[str] = "gap:0190f3a0-9000-7000-8000-0000000001ff"
PROFILE_ID: Final[str] = "profile:0190f3a0-9000-7000-8000-000000000201"
STRANGER_PROFILE_ID: Final[str] = "profile:0190f3a0-9000-7000-8000-000000000202"
DOCUMENTED_CLAIM_ID: Final[str] = "claim:0190f3a0-9000-7000-8000-000000000301"
SELF_REPORTED_CLAIM_ID: Final[str] = "claim:0190f3a0-9000-7000-8000-000000000302"
STRANGER_CLAIM_ID: Final[str] = "claim:0190f3a0-9000-7000-8000-000000000303"
CV_SOURCE_ID: Final[str] = "source:0190f3a0-9000-7000-8000-000000000401"
REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-9000-7000-8000-000000000501"

#: Canonical skill the fixture requirement maps to, from the reviewed seed's own vocabulary.
IDEMPOTENCY_SKILL: Final[str] = "skill:api-idempotency"

#: Versions the stored fixtures pin: a requirement read at version 3 over a version-2 snapshot.
REQUIREMENT_VERSION: Final[int] = 3
SOURCE_VERSION: Final[int] = 2

#: Replay keys inside the documented 8..128 character URL-safe set.
REVIEW_KEY: Final[str] = "synthetic-review.confirm.1"
REPLAY_KEY: Final[str] = "synthetic-review.confirm.2"
CORRECT_KEY: Final[str] = "synthetic-review.correct.1"
REMOVE_KEY: Final[str] = "synthetic-review.remove.1"
STALE_KEY: Final[str] = "synthetic-review.stale.1"
CHANGED_KEY: Final[str] = "synthetic-review.changed.1"

#: The three intents' own words, invented for this fixture and searched for in every refusal body.
CONFIRM_NOTE: Final[str] = "The CV states this and the requirement is the one I read."
CORRECTION_NOTE: Final[str] = (
    "I have delivered two internal HTTP services with idempotent retry handling, though the CV "
    "does not say so."
)
REMOVAL_NOTE: Final[str] = (
    "This posting does not ask for C# at all, so the mapping should not count."
)

#: One note that is distinctive enough that a substring search cannot match fixed text by accident.
SENTINEL_NOTE: Final[str] = "synthetic-sentinel-note-never-echoed"

#: Every synthetic value a refusal body must never echo.
SECRETS: Final[tuple[str, ...]] = (CONFIRM_NOTE, CORRECTION_NOTE, REMOVAL_NOTE, SENTINEL_NOTE)

#: Statuses the two routes document for the refusals they can answer.
DOCUMENTED_STATUSES: Final[frozenset[int]] = frozenset({401, 403, 404, 409, 422})

#: Message a request with no session is answered with, fixed by the authentication boundary.
UNAUTHENTICATED_CODE: Final[str] = "UNAUTHENTICATED"

#: Header a 401 carries, per the error mapper's one challenge.
WWW_AUTHENTICATE_HEADER: Final[str] = "WWW-Authenticate"

#: Correlation header the failure renderer always sets; it differs per request, so a comparison of
#: two refusals excludes it while comparing every other header.
REQUEST_ID_HEADER: Final[str] = "X-Request-Id"


@dataclass(frozen=True, slots=True)
class _Account:
    """One synthetic signed-in principal with the journey it owns.

    Attributes:
        email: Address the account was seeded with; never used to sign in.
        owner_id: Principal identifier every scoped row hangs off.
        session_id: Session row identifier.
        token: Cookie token presented as `__Host-roleward_session`.
        csrf: Token an unsafe request must echo in `X-CSRF-Token`.
        journey: Journey the principal owns.
    """

    email: str
    owner_id: str
    session_id: str
    token: str
    csrf: str
    journey: str

    def headers(self, *, csrf: bool = True) -> dict[str, str]:
        """Build the request headers this principal presents.

        Args:
            csrf: Whether to include the session's CSRF header. A test that omits it proves the
                unsafe route's refusal.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers

    def json_headers(self, key: str = REVIEW_KEY, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one JSON decision request.

        Args:
            key: `Idempotency-Key` value the decision is committed under.
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers.
        """
        headers = {"Content-Type": "application/json", **self.headers(csrf=csrf)}
        headers["Idempotency-Key"] = key
        return headers


LEARNER = _Account(
    email=LEARNER_EMAIL,
    owner_id=LEARNER_OWNER,
    session_id=LEARNER_SESSION,
    token=LEARNER_TOKEN,
    csrf=LEARNER_CSRF,
    journey=LEARNER_JOURNEY,
)

STRANGER = _Account(
    email=STRANGER_EMAIL,
    owner_id=STRANGER_OWNER,
    session_id=STRANGER_SESSION,
    token=STRANGER_TOKEN,
    csrf=STRANGER_CSRF,
    journey=STRANGER_JOURNEY,
)


@dataclass(frozen=True, slots=True)
class _Counts:
    """Row counts of the three tables a refused or replayed review must leave untouched."""

    records: int
    keys: int
    runs: int


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine and the principals the tests act as.

    Attributes:
        client: Client whose requests the in-process application answers.
        engine: This test's migrated database engine.
        app: The application the client drives.
        learner: The principal that owns the fixture analysis.
        stranger: A second principal owning the other journey.
    """

    client: httpx.Client
    engine: Engine
    app: FastAPI
    learner: _Account
    stranger: _Account


def _settings(database_path: Path) -> Settings:
    """Build fixture-mode settings that point at one test database.

    Args:
        database_path: SQLite file the application should use; the migrated fixture copy.

    Returns:
        Validated settings with telemetry off, so a test leaves no telemetry file behind.
    """
    # pydantic-settings accepts `_env_file` at runtime, but its 2.16 stub does not declare it.
    return Settings(
        _env_file=None,  # pyright: ignore[reportCallIssue]
        env=TEST_ENVIRONMENT,
        llm_mode="fixture",
        db_path=database_path,
        storage_path=database_path.parent / "private",
        telemetry_mode=TelemetryMode.OFF,
    )


def _build_app(engine: Engine, settings: Settings) -> FastAPI:
    """Build the minimal application these tests drive.

    The application carries exactly what the router depends on — the engine, the sign-in throttle
    the session dependency requires, a request-ID/logging/telemetry stack and the failure-envelope
    handlers — and the review router alone. The real factory is deliberately not used: it mounts the
    router in every environment, and this minimal application exercises the acceptance without the
    sign-in flow.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle is derived from.

    Returns:
        The configured application.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(review.router)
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
                # No test signs in, so no password hash is needed and no Argon2 work is paid.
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
                title="Synthetic review journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path, *, seed: bool = True) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.
        seed: Whether to insert the two synthetic principals. A reload test passes `False` so the
            second application reads the state the first one wrote.

    Yields:
        The harness. The context manager is what releases the engine's file handle, so on Windows
        the temporary directory can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    application = _build_app(engine, settings)
    if seed:
        _seed_account(engine, LEARNER)
        _seed_account(engine, STRANGER)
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
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the review routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness with both principals and the review subjects seeded.
    """
    with _serve(migrated_db_path) as served:
        _seed_subjects(served.engine)
        yield served


def _documented_analysis(identifier: str, claim_id: str = DOCUMENTED_CLAIM_ID) -> GapAnalysis:
    """Build one stored version-2 gap analysis resting on documented experience.

    Args:
        identifier: `gap:<uuid7>` identifier of the analysis.
        claim_id: `claim:<uuid7>` identifier of the documented claim it cites. A record identifier
            is unique across scopes, so a second journey's fixture names its own claim.

    Returns:
        A validated documented proposal over the CV snapshot and the documented claim.
    """
    return GapAnalysis(
        id=identifier,
        requirement=RequirementVersionRef(id=REQUIREMENT_ID, version=REQUIREMENT_VERSION),
        skill_id=IDEMPOTENCY_SKILL,
        classification=GapClassification.SUPPORTED,
        basis=GapBasis.DOCUMENTED,
        rationale=(
            f"Claim {claim_id} states {IDEMPOTENCY_SKILL} and the stored source snapshot "
            f"{CV_SOURCE_ID} documents it."
        ),
        mapping=GapMappingRef(
            relation_type=RelationType.MAPS_TO_SKILL,
            from_id=REQUIREMENT_ID,
            to_id=IDEMPOTENCY_SKILL,
        ),
        claim_refs=(ClaimVersionRef(id=claim_id, version=1),),
        source_refs=(SourceVersionRef(id=CV_SOURCE_ID, version=SOURCE_VERSION),),
        review_status=KnowledgeStatus.PROPOSED,
    )


def _documented_claim(identifier: str = DOCUMENTED_CLAIM_ID) -> CompetencyClaim:
    """Build the source-backed claim the stored analysis rests on.

    Args:
        identifier: `claim:<uuid7>` identifier of the claim.

    Returns:
        A documented claim about the requirement's skill, backed by the CV snapshot.
    """
    return CompetencyClaim(
        id=identifier,
        skill_id=IDEMPOTENCY_SKILL,
        scope="Internal services handling retried writes",
        asserted_level="Working depth",
        basis=ClaimBasis.SOURCE_BACKED,
        source_ids=(CV_SOURCE_ID,),
        asserted_at=SEEDED_AT,
    )


def _self_reported_claim() -> CompetencyClaim:
    """Build the self-reported claim a correction cites.

    Returns:
        A claim the learner stated themselves, with no source record and about the same skill.
    """
    return CompetencyClaim(
        id=SELF_REPORTED_CLAIM_ID,
        skill_id=IDEMPOTENCY_SKILL,
        scope="Two internal HTTP services",
        asserted_level="Working depth",
        basis=ClaimBasis.SELF_REPORTED,
        asserted_at=CORRECTED_AT,
    )


def _profile(identifier: str) -> CandidateProfileVersion:
    """Build one reviewed candidate profile version with no corrections yet.

    Args:
        identifier: `profile:<uuid7>` identifier of the profile.

    Returns:
        A reviewed baseline the contract permits to have no claims.
    """
    return CandidateProfileVersion(
        id=identifier,
        version=1,
        source_ids=(CV_SOURCE_ID,),
        claimed_skill_ids=(IDEMPOTENCY_SKILL,),
        reviewed_at=SEEDED_AT,
    )


def _seed_subjects(engine: Engine) -> None:
    """Store the records one review reads, in both journeys.

    The learner's journey holds one proposed documented analysis, its profile, the claim the
    analysis cites and the self-reported claim a correction cites. The stranger's journey holds the
    same shape under its own identifiers, so a test can prove that a real mapping in another
    journey is refused exactly like a mapping that does not exist.

    Args:
        engine: This test's engine.
    """
    store = SqliteRecordStore(engine)
    learner = Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)
    stranger = Scope(owner_id=STRANGER_OWNER, journey_id=STRANGER_JOURNEY)
    for scope, gap_id, profile_id, claim_id in (
        (learner, GAP_ID, PROFILE_ID, DOCUMENTED_CLAIM_ID),
        (stranger, STRANGER_GAP_ID, STRANGER_PROFILE_ID, STRANGER_CLAIM_ID),
    ):
        analysis = _documented_analysis(gap_id, claim_id)
        store.put(scope, gap_id, analysis, created_at=SEEDED_AT, expected_version=None)
        store.put(
            scope, profile_id, _profile(profile_id), created_at=SEEDED_AT, expected_version=None
        )
        store.put(
            scope,
            claim_id,
            _documented_claim(claim_id),
            created_at=SEEDED_AT,
            expected_version=None,
        )
    store.put(
        learner,
        SELF_REPORTED_CLAIM_ID,
        _self_reported_claim(),
        created_at=SEEDED_AT,
        expected_version=None,
    )


def _review_path(journey: str) -> str:
    """Return the decision path of one journey.

    Args:
        journey: Journey identifier.

    Returns:
        The request path, without a trailing slash so no redirect is answered.
    """
    return f"/api/v1/journeys/{journey}/gap-review"


def _read_path(journey: str, gap_id: str = GAP_ID) -> str:
    """Return the read path of one journey's analysis.

    Args:
        journey: Journey identifier.
        gap_id: Analysis identifier.

    Returns:
        The request path.
    """
    return f"{_review_path(journey)}/{gap_id}"


def _decision(**overrides: object) -> dict[str, object]:
    """Build one decision body with the fields every intent shares.

    Args:
        overrides: Fields to replace or add, for example the intent or the corrected fields.

    Returns:
        The decision document, ready to be serialised as JSON.
    """
    body: dict[str, object] = {
        "gap_id": GAP_ID,
        "expected_version": 1,
        "profile_id": PROFILE_ID,
        "expected_profile_version": 1,
        "intent": CorrectionKind.CONFIRM.value,
        "note": CONFIRM_NOTE,
        "corrected_at": CORRECTED_AT.isoformat(),
    }
    body.update(overrides)
    return body


def _without(body: dict[str, object], field: str) -> dict[str, object]:
    """Return one decision body with a field removed, to prove a missing field is refused.

    Args:
        body: Decision document to copy.
        field: Field to drop.

    Returns:
        The document without that field.
    """
    return {name: value for name, value in body.items() if name != field}


def _correction(**overrides: object) -> dict[str, object]:
    """Build one correction body: the learner's own statement over the claim they cite.

    Args:
        overrides: Fields to replace or add.

    Returns:
        The decision document for a `correct` intent.
    """
    fields: dict[str, object] = {
        "intent": CorrectionKind.CORRECT.value,
        "note": CORRECTION_NOTE,
        "classification": GapClassification.PARTIALLY_SUPPORTED.value,
        "claim_refs": [{"id": SELF_REPORTED_CLAIM_ID, "version": 1}],
    }
    fields.update(overrides)
    body = _decision()
    body.update(fields)
    return body


def _removal(**overrides: object) -> dict[str, object]:
    """Build one removal body.

    Args:
        overrides: Fields to replace or add.

    Returns:
        The decision document for a `remove` intent.
    """
    fields: dict[str, object] = {
        "intent": CorrectionKind.REMOVE.value,
        "note": REMOVAL_NOTE,
    }
    fields.update(overrides)
    body = _decision()
    body.update(fields)
    return body


def _decide(
    harness: _Harness,
    body: dict[str, object],
    *,
    key: str = REVIEW_KEY,
    account: _Account | None = None,
    journey: str | None = None,
    csrf: bool = True,
) -> httpx.Response:
    """Submit one decision through the route.

    Args:
        harness: Served application and principals.
        body: Decision document to submit.
        key: `Idempotency-Key` value.
        account: Principal presenting the session; the learner by default.
        journey: Journey to decide about; the principal's own by default.
        csrf: Whether to include the session's CSRF header.

    Returns:
        The response.
    """
    principal = harness.learner if account is None else account
    target = principal.journey if journey is None else journey
    return harness.client.put(
        _review_path(target),
        content=json.dumps(body).encode("utf-8"),
        headers=principal.json_headers(key, csrf=csrf),
    )


def _read(
    harness: _Harness,
    *,
    gap_id: str = GAP_ID,
    version: int | None = None,
    account: _Account | None = None,
    journey: str | None = None,
) -> httpx.Response:
    """Read one stored analysis through the route.

    Args:
        harness: Served application and principals.
        gap_id: Analysis to read.
        version: Exact record version to read, or `None` for the current one.
        account: Principal presenting the session; the learner by default.
        journey: Journey to read from; the principal's own by default.

    Returns:
        The response.
    """
    principal = harness.learner if account is None else account
    target = principal.journey if journey is None else journey
    params = {} if version is None else {"version": version}
    return harness.client.get(
        _read_path(target, gap_id), headers=principal.headers(), params=params
    )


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
        value: Value read from a response body.

    Returns:
        The value as a JSON object.
    """
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def _items(value: object) -> list[object]:
    """Narrow one JSON value to an array.

    Args:
        value: Value read from a response body.

    Returns:
        The value as a list.
    """
    assert isinstance(value, list)
    return cast("list[object]", value)


def _text(value: object) -> str:
    """Narrow one JSON value to a string.

    Args:
        value: Value read from a response body.

    Returns:
        The value as text.
    """
    assert isinstance(value, str)
    return value


def _integer(value: object) -> int:
    """Narrow one JSON value to an integer.

    Args:
        value: Value read from a response body.

    Returns:
        The value as an integer.
    """
    assert isinstance(value, int) and not isinstance(value, bool)
    return value


def _result(response: httpx.Response) -> dict[str, object]:
    """Return the `result` document of one envelope.

    Args:
        response: Response to read.

    Returns:
        The envelope's result document.
    """
    return _object(_json(response)["result"])


def _details(response: httpx.Response) -> dict[str, object]:
    """Return the allowlisted details of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The failure's details mapping.
    """
    return _object(_result(response)["details"])


def _failure_code(response: httpx.Response) -> str:
    """Return the typed code of one failure envelope.

    Args:
        response: Response to read.

    Returns:
        The closed error code as text.
    """
    return _text(_result(response)["code"])


def _count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The number of stored rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _counts(engine: Engine) -> _Counts:
    """Count the tables a refused or replayed review must leave untouched.

    Args:
        engine: This test's engine.

    Returns:
        Record, idempotency-key and operation-run row counts.
    """
    return _Counts(
        records=_count(engine, RECORDS),
        keys=_count(engine, IDEMPOTENCY_KEYS),
        runs=_count(engine, OPERATION_RUNS),
    )


def _stored_versions(engine: Engine, record_id: str) -> tuple[int, ...]:
    """Read the stored version numbers of one record, ascending.

    Args:
        engine: This test's engine.
        record_id: Record whose versions are listed.

    Returns:
        The version numbers, or an empty tuple when nothing is stored.
    """
    with read_transaction(engine) as connection:
        rows = connection.execute(
            sa.select(RECORDS.c.version)
            .where(RECORDS.c.record_id == record_id)
            .order_by(RECORDS.c.version)
        ).all()
    return tuple(_integer(row[0]) for row in rows)


def _comparison_headers(response: httpx.Response) -> dict[str, str]:
    """Return the headers of one refusal, excluding the per-request correlation header.

    Args:
        response: Response to read.

    Returns:
        The headers a caller can compare across two refusals.
    """
    return {
        name: value
        for name, value in response.headers.items()
        if name.lower() != REQUEST_ID_HEADER.lower()
    }


def _run_row(engine: Engine, run_id: str) -> dict[str, object]:
    """Read the provenance one committed review recorded on its operation run.

    Args:
        engine: This test's engine.
        run_id: Run identifier the result document names.

    Returns:
        The operation name, status, policy version and replay key the run row carries.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            sa.select(
                OPERATION_RUNS.c.operation,
                OPERATION_RUNS.c.status,
                OPERATION_RUNS.c.policy_version,
                OPERATION_RUNS.c.idempotency_key,
            ).where(OPERATION_RUNS.c.run_id == run_id)
        ).one()
    return {
        "operation": _text(row[0]),
        "status": _text(row[1]),
        "policy_version": _text(row[2]),
        "idempotency_key": _text(row[3]),
    }


# --------------------------------------------------------------------------------------------
# Unmounted, authenticated and CSRF-protected
# --------------------------------------------------------------------------------------------


def test_the_real_application_publishes_the_review_routes(
    harness: _Harness, tmp_path: Path
) -> None:
    """The router is mounted by this harness and by the real factory the application builds."""
    application = create_app(_settings(tmp_path / "published.sqlite3"))
    with TestClient(application):
        published = set(_object(application.openapi()["paths"]))

    assert "/api/v1/journeys/{journey_id}/gap-review" in published
    assert "/api/v1/journeys/{journey_id}/gap-review/{gap_id}" in published

    mounted = set(_object(harness.app.openapi()["paths"]))
    assert "/api/v1/journeys/{journey_id}/gap-review" in mounted
    assert "/api/v1/journeys/{journey_id}/gap-review/{gap_id}" in mounted

    # The composition registers the engine's own operation beside the internal probe, so the name
    # the transport answers with is the name the runtime commits under.
    service: GapReviewService = review.gap_review_service(harness.engine)
    assert service.operation_names() == ("describe_contracts", REVIEW_OPERATION)


def test_every_route_refuses_a_request_without_a_session(harness: _Harness) -> None:
    """No route runs a statement for a request that presented no session cookie."""
    before = _counts(harness.engine)

    decided = harness.client.put(
        _review_path(LEARNER_JOURNEY),
        content=json.dumps(_decision()).encode("utf-8"),
        headers={"Content-Type": "application/json", "Idempotency-Key": REVIEW_KEY},
    )
    read = harness.client.get(_read_path(LEARNER_JOURNEY), params={"version": 1})

    for response in (decided, read):
        assert response.status_code == 401
        assert _failure_code(response) == UNAUTHENTICATED_CODE
        assert response.headers[WWW_AUTHENTICATE_HEADER] == "Session"

    assert _counts(harness.engine) == before


def test_the_decision_requires_the_session_csrf_token(harness: _Harness) -> None:
    """The unsafe route refuses a request whose CSRF header is missing, and a read needs none."""
    before = _counts(harness.engine)

    refused = _decide(harness, _decision(), csrf=False)

    assert refused.status_code == 403
    assert _failure_code(refused) == "ACCESS_DENIED"
    assert _counts(harness.engine) == before

    # A read is token-free, which is what keeps a reload of the review panel loadable.
    allowed = harness.client.get(
        _read_path(LEARNER_JOURNEY), headers={"Cookie": f"{SESSION_COOKIE_NAME}={LEARNER_TOKEN}"}
    )
    assert allowed.status_code == 200


# --------------------------------------------------------------------------------------------
# The three intents
# --------------------------------------------------------------------------------------------


def test_confirm_commits_a_reviewed_version_through_the_facade(harness: _Harness) -> None:
    """A confirm accepts the proposal and reports the versions the commit assigned."""
    response = _decide(harness, _decision())

    assert response.status_code == 200
    envelope = _json(response)
    result = _object(envelope["result"])
    assert _text(envelope["operation"]) == REVIEW_OPERATION
    assert _text(envelope["run_id"]).startswith("run:")
    assert envelope["status"] == "complete"
    assert result["replayed"] is False
    assert _integer(result["analysis_version"]) == 2
    assert _integer(result["profile_version"]) == 2
    assert result["intent"] == CorrectionKind.CONFIRM.value
    assert _text(result["policy_version"]) == "review-policy-v1"

    analysis = _object(result["analysis"])
    assert analysis["review_status"] == KnowledgeStatus.ACCEPTED.value
    # Confirming a proposal is not re-deriving it: the basis and lineage are untouched.
    assert analysis["basis"] == GapBasis.DOCUMENTED.value
    assert analysis["classification"] == GapClassification.SUPPORTED.value

    correction = _object(result["correction"])
    assert correction["kind"] == CorrectionKind.CONFIRM.value
    assert correction["target_id"] == GAP_ID
    assert correction["note"] == CONFIRM_NOTE
    # The learner's own decision time is what the reviewed version and the correction record.
    assert _text(correction["corrected_at"]).startswith("2026-12-06T10:00:00")
    assert _text(_object(result["profile"])["reviewed_at"]).startswith("2026-12-06T10:00:00")

    changed = {
        _text(_object(item)["record_id"]): _integer(_object(item)["version"])
        for item in _items(result["changed_input_refs"])
    }
    assert changed == {GAP_ID: 2, PROFILE_ID: 2}

    # The commit path records the run the result names, under the operation name the transport
    # answered with, so the review really went through the facade and one atomic commit.
    assert _run_row(harness.engine, _text(result["run_id"])) == {
        "operation": REVIEW_OPERATION,
        "status": "complete",
        "policy_version": "review-policy-v1",
        "idempotency_key": REVIEW_KEY,
    }

    # The reviewed versions are the committed ones, and the original stays readable beside them.
    assert _stored_versions(harness.engine, GAP_ID) == (1, 2)
    assert _stored_versions(harness.engine, PROFILE_ID) == (1, 2)


def test_correct_records_the_learners_statement_as_a_self_report(harness: _Harness) -> None:
    """A correction changes the candidate-side statement and keeps the requirement's mapping."""
    response = _decide(harness, _correction(), key=CORRECT_KEY)

    assert response.status_code == 200
    result = _object(_json(response)["result"])
    analysis = _object(result["analysis"])
    assert analysis["basis"] == GapBasis.SELF_REPORTED.value
    assert analysis["classification"] == GapClassification.PARTIALLY_SUPPORTED.value
    assert analysis["review_status"] == KnowledgeStatus.ACCEPTED.value
    # A correction is self-report: it never keeps a source, a transfer scope or a rationale that
    # quoted one, and it names the claim the learner cited.
    assert analysis["source_refs"] == []
    assert analysis["transfer_scope"] is None
    assert [_text(_object(ref)["id"]) for ref in _items(analysis["claim_refs"])] == [
        SELF_REPORTED_CLAIM_ID
    ]
    # The mapping edge is the resolver's decision, not the learner's, so it does not move.
    mapping = _object(analysis["mapping"])
    assert mapping["relation_type"] == RelationType.MAPS_TO_SKILL.value
    assert mapping["from_id"] == REQUIREMENT_ID
    assert mapping["to_id"] == IDEMPOTENCY_SKILL

    correction = _object(result["correction"])
    assert correction["kind"] == CorrectionKind.CORRECT.value
    assert correction["note"] == CORRECTION_NOTE
    # The learner's words live in the correction, never in the analysis rationale.
    assert CORRECTION_NOTE not in _text(analysis["rationale"])


def test_remove_keeps_the_analysis_and_marks_it_rejected(harness: _Harness) -> None:
    """A removal rejects the mapping without deleting the reason it was proposed."""
    response = _decide(harness, _removal(), key=REMOVE_KEY)

    assert response.status_code == 200
    result = _object(_json(response)["result"])
    analysis = _object(result["analysis"])
    assert analysis["review_status"] == KnowledgeStatus.REJECTED.value
    assert analysis["basis"] == GapBasis.DOCUMENTED.value
    assert analysis["classification"] == GapClassification.SUPPORTED.value
    assert [_text(_object(ref)["id"]) for ref in _items(analysis["claim_refs"])] == [
        DOCUMENTED_CLAIM_ID
    ]
    assert _object(result["correction"])["kind"] == CorrectionKind.REMOVE.value

    # The superseded proposal is still stored exactly as the policy wrote it.
    original = _read(harness, version=1)
    assert original.status_code == 200
    assert _object(_json(original)["result"])["version"] == 1


# --------------------------------------------------------------------------------------------
# Stale versions, replays and conflicts
# --------------------------------------------------------------------------------------------


def test_a_stale_expected_version_is_typed_and_writes_nothing(harness: _Harness) -> None:
    """A decision stated against a superseded version answers both versions and writes no row."""
    first = _decide(harness, _decision())
    assert first.status_code == 200
    before = _counts(harness.engine)

    stale = _decide(harness, _decision(), key=STALE_KEY)

    assert stale.status_code == 409
    assert _failure_code(stale) == "STALE_VERSION"
    details = _details(stale)
    assert _integer(details["expected_version"]) == 1
    assert _integer(details["actual_version"]) == 2
    assert _details(stale)["expected_version"] != _details(stale)["actual_version"]
    assert _counts(harness.engine) == before
    assert _stored_versions(harness.engine, GAP_ID) == (1, 2)
    assert _stored_versions(harness.engine, PROFILE_ID) == (1, 2)


def test_a_replay_returns_the_stored_receipt(harness: _Harness) -> None:
    """The same key and body answer the first attempt's receipt instead of a second version."""
    first = _decide(harness, _decision())
    assert first.status_code == 200
    before = _counts(harness.engine)

    replayed = _decide(harness, _decision(), key=REVIEW_KEY)

    assert replayed.status_code == 200
    original = _json(first)
    receipt = _json(replayed)
    # The envelope names the attempt this request made; the result names the attempt that
    # committed the review, which on a replay is the original one.
    assert receipt["run_id"] != original["run_id"]
    assert _object(receipt["result"])["run_id"] == _object(original["result"])["run_id"]
    assert _object(receipt["result"])["replayed"] is True
    assert _object(original["result"])["replayed"] is False
    assert _object(receipt["result"])["analysis_version"] == 2
    assert _counts(harness.engine) == before
    assert _stored_versions(harness.engine, GAP_ID) == (1, 2)


def test_a_changed_body_under_one_key_is_an_idempotency_conflict(
    harness: _Harness,
) -> None:
    """One key bound to one request: a different body is the conflict and writes nothing."""
    first = _decide(harness, _decision())
    assert first.status_code == 200
    before = _counts(harness.engine)

    changed = _decide(harness, _decision(note=REMOVAL_NOTE), key=REVIEW_KEY)

    assert changed.status_code == 409
    assert _failure_code(changed) == "IDEMPOTENCY_CONFLICT"
    assert _counts(harness.engine) == before


def test_a_second_decision_carries_the_earlier_correction_forward(harness: _Harness) -> None:
    """Reviewing the reviewed version keeps the first correction and appends the second."""
    first = _decide(harness, _correction(), key=CORRECT_KEY)
    assert first.status_code == 200
    analysed = _object(_object(_json(first)["result"])["analysis"])
    assert analysed["basis"] == GapBasis.SELF_REPORTED.value

    second = _decide(
        harness,
        _removal(expected_version=2, expected_profile_version=2),
        key=REMOVE_KEY,
    )

    assert second.status_code == 200
    result = _object(_json(second)["result"])
    assert _integer(result["analysis_version"]) == 3
    assert _integer(result["profile_version"]) == 3
    profile = _object(result["profile"])
    kinds = [_text(_object(item)["kind"]) for item in _items(profile["corrections"])]
    assert kinds == [CorrectionKind.CORRECT.value, CorrectionKind.REMOVE.value]


# --------------------------------------------------------------------------------------------
# Scope: a uniform denial for a foreign or unknown identifier
# --------------------------------------------------------------------------------------------


def test_a_foreign_or_unknown_journey_is_the_identical_not_found(harness: _Harness) -> None:
    """A journey of another account and an identifier nobody holds answer one identical 404."""
    before = _counts(harness.engine)

    foreign = _decide(harness, _decision(), journey=STRANGER_JOURNEY)
    unknown = _decide(harness, _decision(), journey=UNKNOWN_JOURNEY)

    assert foreign.status_code == 404
    assert _failure_code(foreign) == "NOT_FOUND"
    assert (foreign.status_code, foreign.json()) == (unknown.status_code, unknown.json())
    assert _comparison_headers(foreign) == _comparison_headers(unknown)

    # The owner reading its own journey id through the stranger's path is the same refusal.
    crossed = _read(harness, account=harness.stranger, journey=LEARNER_JOURNEY)
    crossed_unknown = _read(harness, account=harness.stranger, journey=UNKNOWN_JOURNEY)
    assert crossed.status_code == 404
    assert (crossed.status_code, crossed.json()) == (
        crossed_unknown.status_code,
        crossed_unknown.json(),
    )

    assert _counts(harness.engine) == before


def test_a_foreign_or_unknown_mapping_is_the_same_stale_version(harness: _Harness) -> None:
    """A mapping in another journey is refused exactly like one that does not exist."""
    before = _counts(harness.engine)

    foreign = _decide(
        harness,
        _decision(gap_id=STRANGER_GAP_ID, profile_id=STRANGER_PROFILE_ID),
        journey=LEARNER_JOURNEY,
    )
    unknown = _decide(
        harness,
        _decision(gap_id=UNKNOWN_GAP, profile_id=STRANGER_PROFILE_ID),
        journey=LEARNER_JOURNEY,
    )

    assert foreign.status_code == 409
    assert _failure_code(foreign) == "STALE_VERSION"
    assert _integer(_details(foreign)["actual_version"]) == 0
    assert (foreign.status_code, foreign.json()) == (unknown.status_code, unknown.json())
    assert _counts(harness.engine) == before

    # The same holds for a read, which is the other statement the route runs inside the scope.
    assert _read(harness, gap_id=STRANGER_GAP_ID).status_code == 404
    assert _read(harness, gap_id=UNKNOWN_GAP).status_code == 404


def test_an_out_of_scope_profile_is_refused_without_writing(harness: _Harness) -> None:
    """A profile version the caller cannot see is the same stale conflict as a missing one."""
    before = _counts(harness.engine)

    response = _decide(harness, _decision(profile_id=STRANGER_PROFILE_ID))

    assert response.status_code == 409
    assert _failure_code(response) == "STALE_VERSION"
    assert _integer(_details(response)["actual_version"]) == 0
    assert _counts(harness.engine) == before


# --------------------------------------------------------------------------------------------
# Persistence across a reload
# --------------------------------------------------------------------------------------------


def test_the_read_reports_the_reviewed_profile_a_correction_must_extend(
    harness: _Harness,
) -> None:
    """The read names the profile and current version a further correction has to state."""
    before = _read(harness)
    assert before.status_code == 200
    assert _object(_json(before)["result"])["profile"] is None

    first = _decide(harness, _decision(), key=REVIEW_KEY)
    assert first.status_code == 200
    after_first = _object(_json(_read(harness))["result"])
    assert _object(after_first["profile"]) == {
        "schema_version": 1,
        "profile_id": PROFILE_ID,
        "profile_version": 2,
    }

    second = _decide(
        harness,
        _removal(expected_version=2, expected_profile_version=2),
        key=REMOVE_KEY,
    )
    assert second.status_code == 200
    after_second = _object(_json(_read(harness))["result"])
    assert _object(after_second["profile"])["profile_version"] == 3
    # A superseded analysis version reports the same current profile, so a stale copy still sends a
    # version the store will accept rather than a superseded one.
    superseded = _object(_json(_read(harness, version=1))["result"])
    assert _object(superseded["profile"])["profile_version"] == 3


def test_a_reload_reads_the_reviewed_version_and_keeps_the_original(migrated_db_path: Path) -> None:
    """A second application over the same file reads the decision and the superseded version."""
    with _serve(migrated_db_path) as first:
        _seed_subjects(first.engine)
        decided = _decide(first, _correction(), key=CORRECT_KEY)
        assert decided.status_code == 200

    with _serve(migrated_db_path, seed=False) as second:
        reloaded = _read(second)
        original = _read(second, version=1)

    assert reloaded.status_code == 200
    current = _object(_json(reloaded)["result"])
    assert current["version"] == 2
    assert current["is_current"] is True
    assert current["gap_id"] == GAP_ID
    # The reviewed profile the correction wrote, with the version a further correction extends.
    assert (
        _text(_object(current["profile"])["profile_id"]),
        _integer(_object(current["profile"])["profile_version"]),
    ) == (PROFILE_ID, 2)
    analysis = _object(current["analysis"])
    assert analysis["review_status"] == KnowledgeStatus.ACCEPTED.value
    assert analysis["basis"] == GapBasis.SELF_REPORTED.value
    assert analysis["classification"] == GapClassification.PARTIALLY_SUPPORTED.value

    assert original.status_code == 200
    stored = _object(_json(original)["result"])
    assert stored["version"] == 1
    assert stored["is_current"] is False
    superseded = _object(stored["analysis"])
    assert superseded["review_status"] == KnowledgeStatus.PROPOSED.value
    assert superseded["basis"] == GapBasis.DOCUMENTED.value
    assert [_text(_object(ref)["id"]) for ref in _items(superseded["source_refs"])] == [
        CV_SOURCE_ID
    ]


# --------------------------------------------------------------------------------------------
# Validation through the shared failure envelope
# --------------------------------------------------------------------------------------------


def test_refused_requests_use_the_shared_envelope_without_echoing_content(
    harness: _Harness,
) -> None:
    """An unknown intent, a missing field and a bad version are refused with no content echo."""
    before = _counts(harness.engine)
    attempts: tuple[tuple[str, dict[str, object]], ...] = (
        ("unknown intent", _decision(intent="approve")),
        ("missing version", _without(_decision(), "expected_version")),
        ("zero version", _decision(expected_version=0)),
        ("boolean version", _decision(expected_version=True)),
        ("fractional version", _decision(expected_version=1.5)),
        ("text version", _decision(expected_version="second")),
        ("blank note", _decision(note="   ")),
        ("unknown key", _decision(kind="confirm")),
        ("classification on confirm", _decision(classification="supported")),
        ("correction without claims", _correction(claim_refs=[])),
        (
            "too many cited claims",
            _correction(claim_refs=[{"id": SELF_REPORTED_CLAIM_ID, "version": 1}] * 33),
        ),
        ("identifier outside its grammar", _decision(gap_id="gap:not-a-uuid7")),
        ("naive decision time", _decision(corrected_at="2026-12-06T10:00:00")),
        ("sentinel note", _decision(note=SENTINEL_NOTE, expected_version=0)),
    )

    for label, body in attempts:
        response = _decide(harness, body, key=f"synthetic-review.invalid.{len(label)}")
        assert response.status_code == 422, label
        assert _failure_code(response) == "INVALID_DOCUMENT", label
        assert _json(response)["status"] == "failed", label
        echoed = response.text
        for secret in SECRETS:
            assert secret not in echoed, label

    assert _counts(harness.engine) == before


def test_a_version_query_must_be_a_positive_integer(harness: _Harness) -> None:
    """The read's optional version is bounded by the same rule the record version obeys."""
    refused = harness.client.get(
        _read_path(LEARNER_JOURNEY), headers=harness.learner.headers(), params={"version": 0}
    )

    assert refused.status_code == 422
    assert _failure_code(refused) == "INVALID_DOCUMENT"
    assert _details(refused) == {"field": "query.version"}


# --------------------------------------------------------------------------------------------
# The published contract these two routes will contribute
# --------------------------------------------------------------------------------------------


def test_the_routes_declare_the_statuses_their_refusals_answer(harness: _Harness) -> None:
    """Both published paths declare the failure statuses the refusal paths actually answer."""
    document = harness.app.openapi()
    paths = _object(document["paths"])
    decision = _object(_object(paths["/api/v1/journeys/{journey_id}/gap-review"])["put"])
    read = _object(_object(paths["/api/v1/journeys/{journey_id}/gap-review/{gap_id}"])["get"])

    assert _text(decision["operationId"]) == "reviewJourneyGap"
    assert _text(read["operationId"]) == "readJourneyGapReview"

    decision_responses = _object(decision["responses"])
    assert DOCUMENTED_STATUSES <= {int(status) for status in decision_responses}
    for status in DOCUMENTED_STATUSES:
        refusal = _object(decision_responses[str(status)])
        assert _text(refusal["description"])
        schema = _object(_object(_object(refusal["content"])["application/json"])["schema"])
        assert _text(schema["$ref"]).startswith("#/components/schemas/")

    # A read is token-free and has no replay key, so it documents neither the CSRF refusal nor the
    # idempotency conflict the unsafe decision answers.
    read_responses = _object(read["responses"])
    assert {int(status) for status in read_responses} == {200, 401, 404, 422}

    media = _object(_object(_object(decision["requestBody"])["content"])["application/json"])
    schema = _object(media["schema"])
    # FastAPI publishes a named model as a component, so the body schema is a reference to it.
    reference = _text(schema["$ref"]).rsplit("/", 1)[-1]
    component = _object(_object(_object(document["components"])["schemas"])[reference])
    required = {_text(name) for name in _items(component["required"])}
    assert {
        "gap_id",
        "expected_version",
        "profile_id",
        "intent",
        "note",
        "corrected_at",
    } <= required
    # The body cannot choose an identity or a replay key: both come from the session and the header.
    assert not {"owner_id", "journey_id", "run_id", "idempotency_key"} & required
