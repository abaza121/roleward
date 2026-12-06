"""I4.08 acceptance tests for the unmounted progress and readiness routes.

These tests build a minimal authenticated application around
`roleward.api.routes.readiness.router` and a `ReadinessSurface` implementation that returns
synthetic
folded views. Nothing here needs the storage adapter behind the readiness port, a model gateway or a
sign-in. Each test proves one item of the card:

* **Unmounted but complete.** The router serves both paths on a locally constructed application,
each
  route publishes its own operation identifier and response model, and importing the real factory
  exposes no progress or readiness path.
* **Scope before the read.** A journey of another account, an unknown journey and a request without
a
  session are refused without the surface being asked anything, and a foreign journey and an unknown
  one are answered identically.
* **What the report says.** The readiness report carries one row per explicit requirement with
  `adequate`, `partial` or `missing` coverage, the evidence behind it and a review flag, and the
  progress read carries the recommended activity with its reason. Neither carries a percentage, a
  score or a hiring probability.
* **An exact plan version.** A stated `plan_version` reaches the surface unchanged, so a caller
reports
  on the version they read; a version that is not a positive integer is `INVALID_DOCUMENT`; a
  version
  still in draft is `POLICY_REJECTED`; a movement under the cache is `STALE_VERSION`.
* **No private content in a log or a failure.** A log capture over both reads carries no requirement
  reason text and no private marker, and a failure carries no submitted value.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`,
the identifiers, journeys and views are invented, and no test opens a socket or calls a provider.
The
suite's autouse network guard stays in force.
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import ACCOUNTS, JOURNEYS, OWNERS, SESSIONS
from roleward.adapters.persistence.sqlite.store import write_transaction
from roleward.api.app import create_app
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.readiness import READINESS_SURFACE_ATTRIBUTE
from roleward.api.routes import readiness as readiness_routes
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.assessment import (
    NextAction,
    ReadinessCoverage,
    ReadinessItem,
    ReadinessReport,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import ActivityId, EvidenceId, ObjectiveId, RequirementId
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure, ValidationFailure
from roleward.engine.runtime.operation_registry import NextActionReport

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 7, 10, 30, tzinfo=UTC)

#: Expiry of every seeded session. It sits at the end of the representable clock rather than at a
#: finite pin: the fixture proves API behaviour, not session expiry, so it must outlive any clock
#: the suite runs under. A finite pin rots and turns every authenticated request into a 401.
SEEDED_EXPIRY: Final[datetime] = datetime(9999, 12, 31, tzinfo=UTC)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "readiness@example.test"
STRANGER_EMAIL: Final[str] = "outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000501"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000502"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000005ff"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000511"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000512"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000521"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000522"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-readiness-workspace-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-readiness-workspace-csrf"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf"

#: The plan, requirement, activity, objective and evidence identifiers these views name.
PLAN: Final[str] = "plan:0190f3a0-9000-7000-8000-000000000531"
ACTIVITY: Final[ActivityId] = "activity:0190f3a0-9000-7000-8000-000000000532"
OBJECTIVE: Final[ObjectiveId] = "objective:synthetic-readiness"
REQUIREMENT: Final[RequirementId] = "requirement:0190f3a0-9000-7000-8000-000000000533"
EVIDENCE: Final[EvidenceId] = "evidence:0190f3a0-9000-7000-8000-000000000534"

#: Approved plan version the views are pinned to, and the draft version a report must refuse.
APPROVED_VERSION: Final[int] = 2
DRAFT_VERSION: Final[int] = 3

#: A sentinel that would appear in a log if a requirement reason leaked.
REASON_SENTINEL: Final[str] = "synthetic-readiness-reason-never-logged"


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
            csrf: Whether to include the session's CSRF header. The readiness reads are safe, so it
                is irrelevant to them; the flag keeps the fixture symmetric with the write tests.

        Returns:
            The `Cookie` header, plus `X-CSRF-Token` when asked for.
        """
        headers = {"Cookie": f"{SESSION_COOKIE_NAME}={self.token}"}
        if csrf:
            headers[CSRF_HEADER_NAME] = self.csrf
        return headers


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


def _item() -> ReadinessItem:
    """Build one synthetic readiness row for an essential requirement.

    Returns:
        The coverage row, adequate and resting on the synthetic evidence record.
    """
    return ReadinessItem(
        requirement_id=REQUIREMENT,
        priority=RequirementPriority.ESSENTIAL,
        coverage=ReadinessCoverage.ADEQUATE,
        evidence_ids=(EVIDENCE,),
        objective_ids=(OBJECTIVE,),
        reason=f"The demonstrable criterion was met at scope. {REASON_SENTINEL}",
        needs_review=False,
    )


def _next_action() -> NextAction:
    """Build the one recommended activity.

    Returns:
        The recommendation with its exact minutes and evidence-linked reason.
    """
    return NextAction(
        activity_id=ACTIVITY,
        title="Practise idempotent planning",
        minutes=45,
        reason=f"The essential requirement is only partially covered. {REASON_SENTINEL}",
        objective_ids=(OBJECTIVE,),
        evidence_ids=(EVIDENCE,),
    )


def _report(*, plan_version: int = APPROVED_VERSION) -> ReadinessReport:
    """Build one synthetic readiness report.

    Args:
        plan_version: Approved plan version the report covers.

    Returns:
        A one-requirement report with the recommended next action.
    """
    return ReadinessReport(
        plan_id=PLAN,
        plan_version=plan_version,
        policy_version="evidence-policy/v1",
        watermark=7,
        items=(_item(),),
        next_action=_next_action(),
        narration=None,
    )


def _progress(*, plan_version: int = APPROVED_VERSION) -> NextActionReport:
    """Build one synthetic next-action report.

    Args:
        plan_version: Approved plan version the recommendation was selected in.

    Returns:
        The recommendation pinned to that version and the synthetic watermark.
    """
    return NextActionReport(
        plan_id=PLAN,
        plan_version=plan_version,
        watermark=7,
        next_action=_next_action(),
    )


@dataclass
class _Surface:
    """A scripted `ReadinessSurface` that answers from synthetic documents.

    Attributes:
        calls: One `(method, scope, plan_version)` triple per method the routes reached.
        readiness_error: Optional typed refusal the report read answers with.
        progress_error: Optional typed refusal the recommendation read answers with.
        empty_progress: True to answer that nothing in the plan is schedulable.
    """

    calls: list[tuple[str, Scope, int | None]] = field(
        default_factory=list[tuple[str, Scope, int | None]]
    )
    readiness_error: ValidationFailure | ConflictFailure | NotFoundFailure | None = None
    progress_error: ValidationFailure | ConflictFailure | NotFoundFailure | None = None
    empty_progress: bool = False

    def next_action(self, scope: Scope, plan_version: int | None) -> NextActionReport:
        """Answer the progress read inside the caller's scope.

        Args:
            scope: Caller's owner and journey scope.
            plan_version: Exact approved plan version the caller asked for.

        Returns:
            The recommendation report, or an honest empty one.

        Raises:
            ValidationFailure: The scripted refusal, when a test set one.
            ConflictFailure: The scripted refusal, when a test set one.
            NotFoundFailure: If the scope names a journey this fake does not hold.
        """
        self.calls.append(("next_action", scope, plan_version))
        self._require_journey(scope)
        if self.progress_error is not None:
            raise self.progress_error
        report = _progress()
        if self.empty_progress:
            return NextActionReport.model_validate({**report.model_dump(), "next_action": None})
        return report

    def readiness(self, scope: Scope, plan_version: int | None) -> ReadinessReport:
        """Answer the readiness read inside the caller's scope.

        Args:
            scope: Caller's owner and journey scope.
            plan_version: Exact approved plan version the caller asked for.

        Returns:
            The coverage report.

        Raises:
            ValidationFailure: The scripted refusal, when a test set one.
            ConflictFailure: The scripted refusal, when a test set one.
            NotFoundFailure: If the scope names a journey this fake does not hold.
        """
        self.calls.append(("readiness", scope, plan_version))
        self._require_journey(scope)
        if self.readiness_error is not None:
            raise self.readiness_error
        return _report()

    def _require_journey(self, scope: Scope) -> None:
        """Refuse a scope that names no journey this principal owns.

        Args:
            scope: Caller's scope.

        Raises:
            NotFoundFailure: If the scope names another journey, identical to an unknown one.
            ValueError: If the scope names no journey, which is a caller defect.
        """
        if scope.journey_id is None:
            raise ValueError("a synthetic readiness surface needs a journey-scoped call")
        if scope.journey_id != LEARNER_JOURNEY:
            raise NotFoundFailure()


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its surface and the principals."""

    client: httpx.Client
    engine: Engine
    app: FastAPI
    surface: _Surface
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


def _build_app(engine: Engine, settings: Settings, surface: _Surface) -> FastAPI:
    """Build the minimal application these tests drive.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle and sink are derived from.
        surface: The readiness surface the application serves.

    Returns:
        The configured application with the readiness router and the shared middleware.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, READINESS_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(readiness_routes.router)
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
                title="Synthetic readiness journey",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600],
                updated_at=issued_at,
                version=1,
            )
        )


@contextmanager
def _serve(database_path: Path) -> Generator[_Harness]:
    """Serve one application over `database_path` and dispose it on exit.

    Args:
        database_path: Migrated SQLite file the application should use.

    Yields:
        The harness. The context manager releases the engine's file handle, so the temporary
        directory
        can be removed when the block exits.
    """
    settings = _settings(database_path)
    engine = create_sqlite_engine(database_path)
    surface = _Surface()
    application = _build_app(engine, settings, surface)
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
                surface=surface,
                learner=LEARNER,
                stranger=STRANGER,
            )
    finally:
        engine.dispose()


@pytest.fixture()
def harness(migrated_db_path: Path) -> Iterator[_Harness]:
    """Serve the readiness routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _progress_path(journey: str) -> str:
    """Build the progress path of one journey.

    Args:
        journey: Journey whose next action is read.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/progress"


def _readiness_path(journey: str) -> str:
    """Build the readiness path of one journey.

    Args:
        journey: Journey whose readiness report is read.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/readiness"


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


def test_router_is_complete_and_the_factory_mounts_every_readiness_path(
    tmp_path: Path,
) -> None:
    """Prove the router serves every path and that the real factory mounts all of them."""
    route_paths = sorted(
        route.path for route in readiness_routes.router.routes if isinstance(route, APIRoute)
    )
    assert route_paths == sorted([_progress_path("{journey_id}"), _readiness_path("{journey_id}")])
    for route in readiness_routes.router.routes:
        if isinstance(route, APIRoute):
            assert route.operation_id is not None
            assert route.response_model is not None
            assert route.methods == {"GET"}

    settings = _settings(tmp_path / "readiness-mounted.sqlite3")
    application = create_app(settings)
    try:
        document = application.openapi()
        published = set(cast("dict[str, object]", document["paths"]))
        expected = {
            route.path for route in readiness_routes.router.routes if isinstance(route, APIRoute)
        }
        assert published & expected == expected
    finally:
        application.state.engine.dispose()


def test_a_foreign_and_an_unknown_journey_are_denied_before_the_surface(
    harness: _Harness,
) -> None:
    """Prove a foreign journey, an unknown journey and no session are one refusal."""
    foreign = harness.client.get(_readiness_path(LEARNER_JOURNEY), headers=STRANGER.headers())
    unknown = harness.client.get(_readiness_path(UNKNOWN_JOURNEY), headers=LEARNER.headers())
    assert _comparison(foreign) == _comparison(unknown)
    assert foreign.status_code == 404
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.surface.calls == []

    anonymous = harness.client.get(_readiness_path(LEARNER_JOURNEY))
    assert anonymous.status_code == 401
    assert _error_code(anonymous) is ErrorCode.UNAUTHENTICATED
    assert harness.surface.calls == []


def test_the_progress_read_returns_the_recommendation(harness: _Harness) -> None:
    """Prove the progress route returns the recommended activity with its evidence-linked reason."""
    response = harness.client.get(_progress_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    result = response.json()["result"]
    assert result["plan_id"] == PLAN
    assert result["plan_version"] == APPROVED_VERSION
    assert result["watermark"] == 7
    action = result["next_action"]
    assert action["activity_id"] == ACTIVITY
    assert action["minutes"] == 45
    assert action["evidence_ids"] == [EVIDENCE]
    assert REASON_SENTINEL in action["reason"]
    assert harness.surface.calls[-1][0] == "next_action"
    assert harness.surface.calls[-1][2] is None


def test_the_progress_read_states_when_nothing_is_schedulable(harness: _Harness) -> None:
    """Prove an empty recommendation is an absent action rather than an invented task."""
    harness.surface.empty_progress = True
    response = harness.client.get(_progress_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert response.status_code == 200
    assert response.json()["result"]["next_action"] is None


def test_the_readiness_report_carries_coverage_without_a_percentage(harness: _Harness) -> None:
    """Prove the report states coverage, evidence and a review flag, and no score."""
    response = harness.client.get(_readiness_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    result = body["result"]
    assert result["plan_id"] == PLAN
    assert result["plan_version"] == APPROVED_VERSION
    assert result["policy_version"] == "evidence-policy/v1"
    assert result["narration"] is None
    assert len(result["items"]) == 1
    item = result["items"][0]
    assert item["requirement_id"] == REQUIREMENT
    assert item["priority"] == RequirementPriority.ESSENTIAL.value
    assert item["coverage"] == ReadinessCoverage.ADEQUATE.value
    assert item["evidence_ids"] == [EVIDENCE]
    assert item["objective_ids"] == [OBJECTIVE]
    assert item["needs_review"] is False
    assert result["next_action"]["activity_id"] == ACTIVITY

    # The report publishes counts and closed states only: no percentage, score or probability
    # field exists anywhere in it, which is what IDD §7.3 and PRD US-15 require.
    rendered = response.text.lower()
    for forbidden in ("percentage", "score", "probability"):
        assert forbidden not in rendered


def test_a_stated_plan_version_reaches_the_surface_unchanged(harness: _Harness) -> None:
    """Prove the pinned version is the one the caller asked for, not the active pointer."""
    response = harness.client.get(
        _readiness_path(LEARNER_JOURNEY),
        params={"plan_version": APPROVED_VERSION},
        headers=LEARNER.headers(),
    )
    assert response.status_code == 200
    assert harness.surface.calls[-1][0] == "readiness"
    assert harness.surface.calls[-1][2] == APPROVED_VERSION

    refused = harness.client.get(
        _readiness_path(LEARNER_JOURNEY),
        params={"plan_version": 0},
        headers=LEARNER.headers(),
    )
    assert refused.status_code == 422
    assert _error_code(refused) is ErrorCode.INVALID_DOCUMENT
    assert refused.json()["result"]["details"]["field"] == "query.plan_version"
    assert len(harness.surface.calls) == 1


def test_a_draft_version_is_a_policy_refusal_and_a_moved_cache_is_stale(
    harness: _Harness,
) -> None:
    """Prove a draft version and a newer cached fold are the typed refusals the mapper assigns."""
    harness.surface.readiness_error = ValidationFailure(
        ErrorCode.POLICY_REJECTED,
        "the named plan version is not approved.",
        details={"field": "plan_version", "operation": "get_readiness"},
    )
    draft = harness.client.get(
        _readiness_path(LEARNER_JOURNEY),
        params={"plan_version": DRAFT_VERSION},
        headers=LEARNER.headers(),
    )
    assert draft.status_code == 422
    assert _error_code(draft) is ErrorCode.POLICY_REJECTED
    assert draft.json()["result"]["details"]["operation"] == "get_readiness"

    harness.surface.readiness_error = None
    harness.surface.progress_error = ConflictFailure(
        ErrorCode.STALE_VERSION,
        "the recommendation cache already holds a newer watermark.",
        details={"expected_version": 6, "actual_version": 7},
    )
    stale = harness.client.get(_progress_path(LEARNER_JOURNEY), headers=LEARNER.headers())
    assert stale.status_code == 409
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    assert stale.json()["result"]["details"]["actual_version"] == 7


def test_no_private_content_reaches_a_log_or_a_failure(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove no requirement reason reaches a log record or a refusal body."""
    with caplog.at_level(logging.DEBUG):
        progress = harness.client.get(_progress_path(LEARNER_JOURNEY), headers=LEARNER.headers())
        assert progress.status_code == 200
        assert REASON_SENTINEL in progress.text

        report = harness.client.get(_readiness_path(LEARNER_JOURNEY), headers=LEARNER.headers())
        assert report.status_code == 200
        assert REASON_SENTINEL in report.text

        harness.surface.readiness_error = ValidationFailure(
            ErrorCode.POLICY_REJECTED,
            "the named plan version is not approved.",
            details={"field": "plan_version", "operation": "get_readiness"},
        )
        refused = harness.client.get(
            _readiness_path(LEARNER_JOURNEY),
            params={"plan_version": DRAFT_VERSION},
            headers=LEARNER.headers(),
        )
        assert refused.status_code == 422
        assert REASON_SENTINEL not in refused.text

    rendered = chr(10).join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    assert REASON_SENTINEL not in rendered
