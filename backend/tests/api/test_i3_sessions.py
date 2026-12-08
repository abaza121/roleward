"""I3.09 acceptance tests for the unmounted lesson, session, exposure and tutor routes.

These tests build a minimal authenticated application around `roleward.api.routes.sessions.router`
and a `SessionSurface` implementation that answers from synthetic documents and one addressable
`TutorTurnOperation`. Nothing here needs the mount card's storage adapters, the real factory or a
sign-in. Each test proves one item of the card:

* **Unmounted but complete.** The router serves all six paths on a locally constructed application,
  every route publishes its own response model (the SSE route publishes its frame description), and
  importing the real factory exposes no lesson, session, exposure, tutor or operation path.
* **Scope and CSRF before body.** A foreign session, an unknown session and a missing CSRF token
  are refused for a body that is not even JSON, and neither the session-scope read nor the turn
  operation records a call for them. The same bytes on the caller's own session are
  `INVALID_DOCUMENT`, the positive control proving the body gate runs after scope.
* **Bounded bodies.** A lesson, session-start, exposure or turn body past its cap and a body of
  another declared media type are the typed `PAYLOAD_TOO_LARGE`/`UNSUPPORTED_MEDIA_TYPE` refusals,
  and none reaches the surface.
* **Typed errors only.** `POLICY_REJECTED`, `BUDGET_EXCEEDED`, `NOT_FOUND` and
  `IDEMPOTENCY_CONFLICT` reach the client with the statuses the central mapper assigns, in the
  shared failure envelope, with no route-local body, provider text or stack trace.
* **Stream and fallback equivalence.** The SSE route emits provisional `text_delta` frames and
  exactly one terminal `completed` frame, and the polling fallback returns the same committed turn.
* **Disconnect.** Closing the SSE generator calls the operation's `close`, which retains an
  interrupted draft and commits no turn; the polling fallback reports `interrupted` with the draft
  and no turn.
* **No private content in logs.** A log capture over the lesson, session, exposure, turn, stream
  and poll routes carries no private source text, no tutor answer text and no citation sentinel.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the identifiers, journeys and documents are invented, and no test opens a
socket, calls a provider or touches a real CV. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Generator, Iterator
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
from roleward.api.routes import sessions as session_routes

# The disconnect test drives the route's own SSE generator, which is the only code that calls
# `TutorTurnOperation.close` on a dropped connection. The public surface exposes the route, not its
# generator, so this test imports the private generator instead of adding a test-only hook to it.
from roleward.api.routes.sessions import _event_stream  # pyright: ignore[reportPrivateUsage]
from roleward.api.sessions import (
    MAX_SESSION_BODY_BYTES,
    MAX_TURN_BODY_BYTES,
    SESSION_SURFACE_ATTRIBUTE,
    ExposureRecordBody,
    ExposureResult,
    LessonMaterialisationBody,
    LessonMaterialisationResult,
    SessionStartBody,
    SessionStartResult,
    SessionSurface,
    TurnOperationState,
    TurnStartBody,
    TutorTurnOperation,
)
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import (
    ActivityId,
    EventId,
    ObjectiveId,
    RunId,
    SessionId,
    SourceId,
    SpanId,
)
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    Lesson,
    LessonSourcePackStatus,
    RetrievalManifest,
    SessionDraft,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TurnRole,
    TutorTurn,
)
from roleward.engine.contracts.planning import Activity, Rubric, RubricCriterion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import TutorTextDelta
from roleward.engine.runtime.errors import (
    BudgetFailure,
    ConflictFailure,
    NotFoundFailure,
    PermissionFailure,
    RolewardError,
)
from roleward.engine.runtime.session import (
    ExposureKind,
    SessionLessonState,
    SessionResumption,
)
from roleward.engine.runtime.tutor import (
    TutorContextReport,
    TutorTurnCommitted,
    TutorTurnEvent,
)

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

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "sessions@example.test"
STRANGER_EMAIL: Final[str] = "outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000301"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000302"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000003ff"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000311"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000312"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000321"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000322"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-session-workspace-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-session-workspace-csrf"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf"

#: The study session, activity, objective, pack and run identifiers these fixtures pin.
STUDY_SESSION: Final[SessionId] = "session:0190f3a0-9000-7000-8000-000000000331"
STRANGER_STUDY_SESSION: Final[SessionId] = "session:0190f3a0-9000-7000-8000-000000000332"
UNKNOWN_STUDY_SESSION: Final[SessionId] = "session:0190f3a0-9000-7000-8000-0000000003ff"
ACTIVITY: Final[ActivityId] = "activity:0190f3a0-9000-7000-8000-000000000341"
OBJECTIVE: Final[ObjectiveId] = "objective:synthetic-session"
PACK: Final[str] = "pack:0190f3a0-9000-7000-8000-000000000342"
RUBRIC: Final[str] = "rubric:synthetic-session"
RUBRIC_CRITERION: Final[str] = "rubric:synthetic-session-criterion"
SOURCE: Final[SourceId] = "source:0190f3a0-9000-7000-8000-000000000343"
SPAN: Final[SpanId] = "span:0190f3a0-9000-7000-8000-000000000344"
RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-000000000351"
EVENT: Final[EventId] = "event:0190f3a0-9000-7000-8000-000000000352"

#: Replay keys inside the documented 8..128 character URL-safe set.
EXPOSURE_KEY: Final[str] = "synthetic-session.exposure.1"
TURN_KEY: Final[str] = "synthetic-session.turn.1"

#: A body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"message": '

#: A body member a request must never be able to set, used to prove the models refuse unknown keys.
FORBIDDEN_MEMBER: Final[str] = "owner_id"

#: Sentinels that would appear in a log if private content leaked.
PRIVATE_SOURCE_SENTINEL: Final[str] = "synthetic-private-source-never-logged"
ANSWER_SENTINEL: Final[str] = "synthetic-tutor-answer-never-logged"
CITATION_SENTINEL: Final[str] = "synthetic-citation-locator-never-logged"
MESSAGE_SENTINEL: Final[str] = "synthetic-learner-message-never-logged"

#: Request header a replayable write must carry.
IDEMPOTENCY_HEADER: Final[str] = "Idempotency-Key"

#: Correlation header the failure renderer always sets; it differs per request.
REQUEST_ID_HEADER: Final[str] = "X-Request-Id"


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

    def write_headers(self, key: str, *, csrf: bool = True) -> dict[str, str]:
        """Build the headers of one replayable JSON write.

        Args:
            key: `Idempotency-Key` value the request is committed under.
            csrf: Whether to include the session's CSRF header.

        Returns:
            The request headers, including the declared JSON media type.
        """
        return {
            "Content-Type": "application/json",
            **self.headers(csrf=csrf),
            IDEMPOTENCY_HEADER: key,
        }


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


def _pack_ref() -> SourcePackRef:
    """Build one exact pack reference.

    Returns:
        The pack identifier and version the lesson and session pin.
    """
    return SourcePackRef(pack_id=PACK, version=1)


def _lesson(*, version: int = 1) -> Lesson:
    """Build one frozen synthetic lesson.

    Args:
        version: Lesson version this record carries.

    Returns:
        A one-citation lesson pinned to the synthetic pack and objective version.
    """
    return Lesson(
        activity_id=ACTIVITY,
        version=version,
        pack=_pack_ref(),
        objective_id=OBJECTIVE,
        objective_version=1,
        rubric_version="rubric-v1",
        body=f"Read the synthetic note and {PRIVATE_SOURCE_SENTINEL}.",
        exercise="Explain the synthetic note in one sentence.",
        citations=(
            Citation(
                pack_id=PACK,
                pack_version=1,
                snapshot_id=SOURCE,
                span_id=SPAN,
                claim_start=0,
                claim_end=4,
                display_locator=CITATION_SENTINEL,
                validation=CitationValidationState.VALIDATED,
            ),
        ),
    )


def _activity() -> Activity:
    """Build the synthetic activity the session serves.

    Returns:
        A 60-minute project with the synthetic objective.
    """
    return Activity(
        id=ACTIVITY,
        title="Explain the synthetic note",
        activity_type="project",
        objective_ids=(OBJECTIVE,),
        minutes=60,
        deliverable="One honest explanation.",
        rationale="The objective is the synthetic gap the fixture records.",
    )


def _rubric() -> Rubric:
    """Build the activity's frozen synthetic rubric.

    Returns:
        One visible required criterion.
    """
    return Rubric(
        id=RUBRIC,
        activity_id=ACTIVITY,
        version="rubric-v1",
        criteria=(
            RubricCriterion(
                id=RUBRIC_CRITERION,
                statement="The answer explains the note.",
                observable_evidence="One sentence names the note's claim.",
                required=True,
                critical=False,
            ),
        ),
    )


def _session(*, draft: SessionDraft | None = None) -> StudySession:
    """Build the synthetic study session.

    Args:
        draft: Optional saved draft the session carries.

    Returns:
        An active session pinned to lesson version 1 and the synthetic pack.
    """
    return StudySession(
        id=STUDY_SESSION,
        activity_id=ACTIVITY,
        lesson_version=1,
        pack=_pack_ref(),
        status=StudySessionStatus.ACTIVE,
        draft=draft,
    )


def _lesson_result(*, replayed: bool = False) -> LessonMaterialisationResult:
    """Build one materialised lesson result.

    Args:
        replayed: Whether the fixture reports the stored version.

    Returns:
        The frozen lesson with its provenance.
    """
    return LessonMaterialisationResult(
        lesson=_lesson(),
        rubric_id=RUBRIC,
        pack_status=LessonSourcePackStatus.READY,
        accepted_limited_pack=False,
        usage=Usage(unknown=True),
        replayed=replayed,
        prompt_version=None if replayed else "lesson-materialiser/v1",
        model_version=None if replayed else "fixture-tutor",
    )


def _session_result(*, resumed: bool = False) -> SessionStartResult:
    """Build one started or resumed session result.

    Args:
        resumed: Whether the fixture reports an existing session.

    Returns:
        The session with its lesson, rubric and resumption reason.
    """
    return SessionStartResult(
        session=_session(),
        version=1,
        activity=_activity(),
        lesson=_lesson(),
        rubric=_rubric(),
        resumed=resumed,
        resumption=SessionResumption.OPEN if resumed else SessionResumption.NEW,
        lesson_state=SessionLessonState.CURRENT,
        latest_lesson_version=1,
    )


def _exposure(*, replayed: bool = False) -> ExposureResult:
    """Build one recorded exposure result.

    Args:
        replayed: Whether the fixture reports the original event.

    Returns:
        The event with the assistance the next attempt carries.
    """
    return ExposureResult(
        event_id=EVENT,
        session_id=STUDY_SESSION,
        activity_id=ACTIVITY,
        lesson_version=1,
        objective_id=OBJECTIVE,
        objective_version=1,
        kind=ExposureKind.HINT_VIEWED,
        assistance=AssistanceLevel.HINTS,
        next_attempt_assistance=AssistanceLevel.HINTS,
        observed_at=SEEDED_AT,
        replayed=replayed,
    )


def _turn(*, text: str = ANSWER_SENTINEL) -> TutorTurn:
    """Build one committed synthetic tutor turn.

    Args:
        text: Answer text the turn carries.

    Returns:
        A tutor turn with its exact retrieval manifest and one citation.
    """
    return TutorTurn(
        session_id=STUDY_SESSION,
        index=2,
        role=TurnRole.TUTOR,
        text=text,
        assistance=AssistanceLevel.UNASSISTED,
        citations=_lesson().citations,
        manifest=RetrievalManifest(
            query="the synthetic learner question",
            retrieval_policy_version="retrieval-v1",
        ),
    )


def _context() -> TutorContextReport:
    """Build one bounded-context report.

    Returns:
        A small fully-fitted context that is not limited.
    """
    return TutorContextReport(
        input_tokens=100,
        budget_tokens=6_100,
        passage_tokens=0,
        evidence_tokens=0,
        recent_turn_tokens=0,
        limited=False,
    )


class _Operation:
    """One in-memory `TutorTurnOperation` both read routes consume.

    Attributes:
        run_id: The operation's run identifier.
        session_id: The study session the turn belongs to.
        owner_id: Owner that may read this operation.
        state: Current closed state.
        committed: The terminal validated result, or `None`.
        draft: The retained interrupted draft, or `None`.
        failure: The typed refusal the stream ended in, or `None`.
        scripted_failure: Error `events` raises after its deltas, when set.
        closed: True once `close` was called.
    """

    def __init__(self, *, owner_id: str, failure: RolewardError | None = None) -> None:
        """Seed the operation with its owner, deltas and optional failure.

        Args:
            owner_id: Owner the operation belongs to.
            failure: Typed refusal the stream raises after its deltas, when set.
        """
        self._owner_id = owner_id
        self._session_id: SessionId = STUDY_SESSION
        self._run_id: RunId = RUN
        self._deltas: tuple[TutorTextDelta, ...] = (
            TutorTextDelta(ordinal=1, text="The synthetic "),
            TutorTextDelta(ordinal=2, text="answer."),
        )
        self._collector: list[str] = []
        self._committed: TutorTurnCommitted | None = None
        self.draft: SessionDraft | None = None
        self.failure: RolewardError | None = None
        self.state: TurnOperationState = TurnOperationState.RUNNING
        self.closed: bool = False
        self.scripted_failure: RolewardError | None = failure

    @property
    def run_id(self) -> RunId:
        """Return the operation's run identifier."""
        return self._run_id

    @property
    def session_id(self) -> SessionId:
        """Return the session the turn belongs to."""
        return self._session_id

    @property
    def committed(self) -> TutorTurnCommitted | None:
        """Return the committed terminal result, or `None`."""
        return self._committed

    @property
    def owner_id(self) -> str:
        """Return the owner that may read this operation."""
        return self._owner_id

    def events(self) -> Iterator[TutorTurnEvent]:
        """Yield the provisional deltas and the terminal result or typed failure.

        Yields:
            The two synthetic deltas, then either the committed turn, no value after a close, or
            the typed failure.

        Raises:
            RolewardError: The scripted failure after its deltas.
        """
        for delta in self._deltas:
            if self.closed:
                return
            self._collector.append(delta.text)
            yield delta
        if self.closed:
            return
        if self.scripted_failure is not None:
            self.failure = self.scripted_failure
            self.state = TurnOperationState.FAILED
            raise self.scripted_failure
        self._committed = TutorTurnCommitted(
            turn=_turn(),
            replayed=False,
            context=_context(),
            repairs=0,
        )
        self.state = TurnOperationState.COMPLETE
        yield self._committed

    def close(self) -> None:
        """Retain the collected text as an interrupted draft and commit no turn."""
        self.closed = True
        if self.state in (TurnOperationState.COMPLETE, TurnOperationState.FAILED):
            return
        self.draft = SessionDraft(
            role=TurnRole.TUTOR,
            text="".join(self._collector) or "Interrupted before the first delta.",
            interrupted=True,
        )
        self.state = TurnOperationState.INTERRUPTED


class _Surface:
    """A `SessionSurface` over synthetic documents and one operation registry.

    Attributes:
        calls: Port calls the transport made, in order, with the scope it passed.
        operations: Operations this surface has started, keyed by run identifier.
        lesson_error: Error `materialise_lesson` raises instead of answering, when set.
        session_error: Error `start_session` raises instead of answering, when set.
        exposure_error: Error `record_exposure` raises instead of answering, when set.
        turn_error: Error `start_turn` raises instead of answering, when set.
        turn_failure: Typed refusal the started operation raises after its deltas, when set.
    """

    def __init__(self) -> None:
        """Seed the surface with the owner's synthetic documents and no operation."""
        self.calls: list[tuple[str, Scope]] = []
        self.operations: dict[RunId, _Operation] = {}
        self.lesson_error: Exception | None = None
        self.session_error: Exception | None = None
        self.exposure_error: Exception | None = None
        self.turn_error: Exception | None = None
        self.turn_failure: RolewardError | None = None
        self.started_sessions: list[SessionStartBody] = []

    def _require(self, scope: Scope) -> None:
        """Refuse a scope that names another journey.

        Args:
            scope: Owner and journey the request proved.

        Raises:
            NotFoundFailure: If the scope names another journey.
        """
        if scope.journey_id != LEARNER_JOURNEY:
            raise NotFoundFailure()

    def session_scope(self, scope: Scope, session_id: SessionId) -> Scope:
        """Resolve one synthetic study session to its journey.

        Args:
            scope: Owner scope the cookie proves.
            session_id: Session identifier named by the path.

        Returns:
            The journey-scoped scope the stored session belongs to.

        Raises:
            NotFoundFailure: If the session belongs to another owner or does not exist.
        """
        self.calls.append(("session_scope", scope))
        if session_id == STUDY_SESSION and scope.owner_id == LEARNER_OWNER:
            return Scope(owner_id=LEARNER_OWNER, journey_id=LEARNER_JOURNEY)
        if session_id == STRANGER_STUDY_SESSION and scope.owner_id == STRANGER_OWNER:
            return Scope(owner_id=STRANGER_OWNER, journey_id=STRANGER_JOURNEY)
        raise NotFoundFailure()

    def materialise_lesson(
        self, scope: Scope, activity_id: ActivityId, request: LessonMaterialisationBody
    ) -> LessonMaterialisationResult:
        """Answer one lesson materialisation.

        Args:
            scope: Owner and journey the lesson belongs to.
            activity_id: Activity the path names.
            request: The validated materialisation request.

        Returns:
            The synthetic lesson result.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        del request
        self.calls.append(("materialise_lesson", scope))
        self._require(scope)
        if self.lesson_error is not None:
            raise self.lesson_error
        if activity_id != ACTIVITY:
            raise NotFoundFailure()
        return _lesson_result()

    def start_session(self, scope: Scope, request: SessionStartBody) -> SessionStartResult:
        """Answer one session start or resume.

        Args:
            scope: Owner and journey the session belongs to.
            request: The validated session start.

        Returns:
            The synthetic session result.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        self.calls.append(("start_session", scope))
        self._require(scope)
        self.started_sessions.append(request)
        if self.session_error is not None:
            raise self.session_error
        return _session_result(resumed=True)

    def record_exposure(
        self, scope: Scope, request: ExposureRecordBody, *, replay_key: str
    ) -> ExposureResult:
        """Answer one exposure append.

        Args:
            scope: Owner and journey the session belongs to.
            request: The validated exposure.
            replay_key: The replay key from the header.

        Returns:
            The synthetic exposure result.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        del request, replay_key
        self.calls.append(("record_exposure", scope))
        self._require(scope)
        if self.exposure_error is not None:
            raise self.exposure_error
        return _exposure()

    def start_turn(
        self, scope: Scope, request: TurnStartBody, *, replay_key: str
    ) -> TutorTurnOperation:
        """Accept one tutor turn and register its operation.

        Args:
            scope: Owner and journey the session belongs to.
            request: The validated turn start.
            replay_key: The replay key from the header.

        Returns:
            The addressable operation.

        Raises:
            Exception: The error a test scripted, when one is set.
        """
        del request, replay_key
        self.calls.append(("start_turn", scope))
        self._require(scope)
        if self.turn_error is not None:
            raise self.turn_error
        operation = _Operation(owner_id=scope.owner_id, failure=self.turn_failure)
        self.operations[operation.run_id] = operation
        return operation

    def operation(self, scope: Scope, run_id: RunId) -> TutorTurnOperation:
        """Resolve one operation inside the caller's owner scope.

        Args:
            scope: Owner scope the cookie proves.
            run_id: Operation identifier named by the path.

        Returns:
            The registered operation.

        Raises:
            NotFoundFailure: If the run is unknown or belongs to another owner.
        """
        self.calls.append(("operation", scope))
        operation = self.operations.get(run_id)
        if operation is None or operation.owner_id != scope.owner_id:
            raise NotFoundFailure()
        return operation


@dataclass(frozen=True, slots=True)
class _Harness:
    """One served application, its engine, its surface, its operations and the principals."""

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


def _build_app(engine: Engine, settings: Settings, surface: SessionSurface) -> FastAPI:
    """Build the minimal application these tests drive.

    Args:
        engine: Engine over this test's migrated database.
        settings: Validated settings the throttle is derived from.
        surface: The session surface the application serves.

    Returns:
        The configured application with the session router and the shared middleware.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, SESSION_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(session_routes.router)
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
                title="Synthetic session journey",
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
        directory can be removed when the block exits.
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
    """Serve the session routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _lesson_path(journey: str, activity: str = ACTIVITY) -> str:
    """Build the lesson path of one journey and activity.

    Args:
        journey: Journey the activity belongs to.
        activity: Activity the path names.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/activities/{activity}/lessons"


def _start_path(journey: str) -> str:
    """Build the session-start path of one journey.

    Args:
        journey: Journey the session belongs to.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/sessions"


def _exposure_path(session_id: str) -> str:
    """Build the exposure path of one study session.

    Args:
        session_id: Study session the exposure belongs to.

    Returns:
        The request path.
    """
    return f"/api/v1/sessions/{session_id}/exposures"


def _turn_path(session_id: str) -> str:
    """Build the tutor-turn path of one study session.

    Args:
        session_id: Study session the turn belongs to.

    Returns:
        The request path.
    """
    return f"/api/v1/sessions/{session_id}/turns"


def _operation_path(run_id: str) -> str:
    """Build the polling path of one operation.

    Args:
        run_id: Operation to read.

    Returns:
        The request path.
    """
    return f"/api/v1/operations/{run_id}"


def _events_path(run_id: str) -> str:
    """Build the SSE path of one operation.

    Args:
        run_id: Operation to stream.

    Returns:
        The request path.
    """
    return f"{_operation_path(run_id)}/events"


def _lesson_body(**overrides: object) -> dict[str, object]:
    """Build one lesson-materialisation body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "pack": {"pack_id": PACK, "version": 1},
        "accept_limited_pack": False,
    }
    body.update(overrides)
    return body


def _session_body(**overrides: object) -> dict[str, object]:
    """Build one session-start body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "activity_id": ACTIVITY,
        "lesson_version": 1,
        "pack": {"pack_id": PACK, "version": 1},
    }
    body.update(overrides)
    return body


def _exposure_body(**overrides: object) -> dict[str, object]:
    """Build one exposure body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "lesson_version": 1,
        "objective_id": OBJECTIVE,
        "kind": ExposureKind.HINT_VIEWED.value,
    }
    body.update(overrides)
    return body


def _turn_body(**overrides: object) -> dict[str, object]:
    """Build one tutor-turn body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "expected_turn_index": 1,
        "message": MESSAGE_SENTINEL,
        "requested_assistance": AssistanceLevel.UNASSISTED.value,
    }
    body.update(overrides)
    return body


def _comparison(response: httpx.Response) -> tuple[int, object, dict[str, str]]:
    """Return what two refusals must agree on: status, envelope and headers but the request ID.

    Args:
        response: One refusal to compare.

    Returns:
        The status, the parsed envelope and the headers with the per-request correlation value
        removed.
    """
    headers = {
        name.lower(): value
        for name, value in response.headers.items()
        if name.lower() != REQUEST_ID_HEADER.lower()
    }
    return response.status_code, response.json(), headers


def _error_code(response: httpx.Response) -> ErrorCode:
    """Return the typed code of one failure envelope.

    Args:
        response: A response the central mapper rendered.

    Returns:
        The code its `result.code` member carries.
    """
    return ErrorCode(response.json()["result"]["code"])


def _sse_frames(text: str) -> list[tuple[str, dict[str, object]]]:
    """Parse an SSE body into its named JSON frames.

    Args:
        text: The complete response body the stream route produced.

    Returns:
        One `(event, data)` pair per frame, in order.
    """
    frames: list[tuple[str, dict[str, object]]] = []
    for block in text.split("\n\n"):
        if not block.strip():
            continue
        lines = [line for line in block.split("\n") if line]
        event = next(line.removeprefix("event: ") for line in lines if line.startswith("event: "))
        data = next(line.removeprefix("data: ") for line in lines if line.startswith("data: "))
        frames.append((event, cast("dict[str, object]", json.loads(data))))
    return frames


def test_router_is_complete_and_the_factory_mounts_every_session_path(
    tmp_path: Path,
) -> None:
    """Prove the router serves every path and that the real factory mounts all of them."""
    route_paths = sorted(
        route.path for route in session_routes.router.routes if isinstance(route, APIRoute)
    )
    assert route_paths == sorted(
        [
            _lesson_path("{journey_id}", "{activity_id}"),
            _start_path("{journey_id}"),
            _exposure_path("{session_id}"),
            _turn_path("{session_id}"),
            _events_path("{run_id}"),
            _operation_path("{run_id}"),
        ]
    )
    for route in session_routes.router.routes:
        if isinstance(route, APIRoute):
            assert route.operation_id is not None
            if route.path != _events_path("{run_id}"):
                assert route.response_model is not None

    settings = _settings(tmp_path / "sessions-mounted.sqlite3")
    application = create_app(settings)
    try:
        document = application.openapi()
        published = set(cast("dict[str, object]", document["paths"]))
        expected = {
            route.path for route in session_routes.router.routes if isinstance(route, APIRoute)
        }
        assert published & expected == expected
    finally:
        application.state.engine.dispose()


def test_foreign_and_unknown_sessions_are_denied_before_the_body_is_decoded(
    harness: _Harness,
) -> None:
    """Prove scope precedes the body for a foreign, an unknown and a missing session."""
    foreign = harness.client.post(
        _turn_path(STUDY_SESSION),
        content=MALFORMED_BODY,
        headers=STRANGER.write_headers("synthetic.turn.foreign.1"),
    )
    unknown = harness.client.post(
        _turn_path(UNKNOWN_STUDY_SESSION),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers("synthetic.turn.unknown.1"),
    )
    assert _comparison(foreign) == _comparison(unknown)
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.surface.operations == {}

    missing = harness.client.post(
        _turn_path(STUDY_SESSION),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", IDEMPOTENCY_HEADER: "synthetic.turn.1"},
    )
    assert missing.status_code == 401
    assert _error_code(missing) is ErrorCode.UNAUTHENTICATED
    assert harness.surface.operations == {}

    no_csrf = harness.client.post(
        _turn_path(STUDY_SESSION),
        content=MALFORMED_BODY,
        headers={
            "Content-Type": "application/json",
            IDEMPOTENCY_HEADER: "synthetic.turn.1",
            **LEARNER.headers(csrf=False),
        },
    )
    assert no_csrf.status_code == 403
    assert _error_code(no_csrf) is ErrorCode.ACCESS_DENIED
    assert harness.surface.operations == {}

    malformed = harness.client.post(
        _turn_path(STUDY_SESSION),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers("synthetic.turn.1"),
    )
    assert malformed.status_code == 422
    assert _error_code(malformed) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.operations == {}


def test_write_body_bounds_and_media_type_are_typed_refusals(harness: _Harness) -> None:
    """Prove an oversize or wrongly declared write body never reaches the surface."""
    oversized = b"{" + b"a" * (MAX_SESSION_BODY_BYTES + 1) + b"}"
    lesson = harness.client.post(
        _lesson_path(LEARNER_JOURNEY),
        content=oversized,
        headers=LEARNER.write_headers("synthetic.lesson.1"),
    )
    assert lesson.status_code == 413
    assert _error_code(lesson) is ErrorCode.PAYLOAD_TOO_LARGE
    assert lesson.json()["result"]["details"]["limit"] == MAX_SESSION_BODY_BYTES
    assert harness.surface.calls == []

    wrong_type = harness.client.post(
        _start_path(LEARNER_JOURNEY),
        content=b"anything",
        headers={"Content-Type": "text/plain", **LEARNER.headers()},
    )
    assert wrong_type.status_code == 415
    assert _error_code(wrong_type) is ErrorCode.UNSUPPORTED_MEDIA_TYPE
    assert harness.surface.calls == []

    oversized_start = b"{" + b"a" * (MAX_SESSION_BODY_BYTES + 1) + b"}"
    start = harness.client.post(
        _start_path(LEARNER_JOURNEY),
        content=oversized_start,
        headers=LEARNER.write_headers("synthetic.session.1"),
    )
    assert start.status_code == 413
    assert _error_code(start) is ErrorCode.PAYLOAD_TOO_LARGE
    assert harness.surface.calls == []

    oversized_exposure = b"{" + b"a" * (MAX_SESSION_BODY_BYTES + 1) + b"}"
    exposure = harness.client.post(
        _exposure_path(STUDY_SESSION),
        content=oversized_exposure,
        headers=LEARNER.write_headers(EXPOSURE_KEY),
    )
    assert exposure.status_code == 413
    assert _error_code(exposure) is ErrorCode.PAYLOAD_TOO_LARGE
    assert [name for name, _ in harness.surface.calls] == ["session_scope"]

    oversized_turn = b"{" + b"a" * (MAX_TURN_BODY_BYTES + 1) + b"}"
    turn = harness.client.post(
        _turn_path(STUDY_SESSION),
        content=oversized_turn,
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert turn.status_code == 413
    assert _error_code(turn) is ErrorCode.PAYLOAD_TOO_LARGE
    assert turn.json()["result"]["details"]["limit"] == MAX_TURN_BODY_BYTES
    assert [name for name, _ in harness.surface.calls] == [
        "session_scope",
        "session_scope",
    ]


def test_lesson_materialisation_returns_the_frozen_pins(harness: _Harness) -> None:
    """Prove the lesson route publishes the pins, body, exercise and validated citations."""
    response = harness.client.post(
        _lesson_path(LEARNER_JOURNEY),
        json=_lesson_body(),
        headers=LEARNER.write_headers("synthetic.lesson.1"),
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["operation"] == "materialise_lesson"
    assert body["status"] == OperationStatus.COMPLETE.value
    result = body["result"]
    assert result["lesson"]["activity_id"] == ACTIVITY
    assert result["lesson"]["version"] == 1
    assert result["lesson"]["pack"]["pack_id"] == PACK
    assert result["lesson"]["objective_version"] == 1
    assert result["lesson"]["rubric_version"] == "rubric-v1"
    assert result["lesson"]["exercise"].startswith("Explain")
    assert result["lesson"]["citations"][0]["validation"] == "validated"
    assert result["replayed"] is False
    assert result["prompt_version"] == "lesson-materialiser/v1"
    assert harness.surface.calls[-1][0] == "materialise_lesson"

    forbidden = harness.client.post(
        _lesson_path(LEARNER_JOURNEY),
        json={**_lesson_body(), FORBIDDEN_MEMBER: LEARNER_OWNER},
        headers=LEARNER.write_headers("synthetic.lesson.2"),
    )
    assert forbidden.status_code == 422
    assert _error_code(forbidden) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.surface.calls) == 1


def test_session_start_reports_resumption_and_the_pinned_lesson(harness: _Harness) -> None:
    """Prove the session route reports why a session is resumable and which lesson it pins."""
    response = harness.client.post(
        _start_path(LEARNER_JOURNEY),
        json=_session_body(),
        headers=LEARNER.write_headers("synthetic.session.1"),
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["operation"] == "start_session"
    result = body["result"]
    assert result["session"]["id"] == STUDY_SESSION
    assert result["session"]["status"] == StudySessionStatus.ACTIVE.value
    assert result["session"]["lesson_version"] == 1
    assert result["lesson"]["version"] == 1
    assert result["rubric"]["id"] == RUBRIC
    assert result["resumed"] is True
    assert result["resumption"] == SessionResumption.OPEN.value
    assert result["lesson_state"] == SessionLessonState.CURRENT.value
    assert result["latest_lesson_version"] == 1
    assert harness.surface.started_sessions[-1].activity_id == ACTIVITY

    harness.surface.session_error = ConflictFailure(
        ErrorCode.STALE_VERSION,
        "the lesson moved on; nothing was replaced.",
        details={"expected_version": 1, "actual_version": 2},
    )
    stale = harness.client.post(
        _start_path(LEARNER_JOURNEY),
        json=_session_body(lesson_version=2),
        headers=LEARNER.write_headers("synthetic.session.2"),
    )
    assert stale.status_code == 409
    assert _error_code(stale) is ErrorCode.STALE_VERSION
    assert stale.json()["result"]["details"]["expected_version"] == 1


def test_exposure_records_the_next_attempt_assistance(harness: _Harness) -> None:
    """Prove the exposure route appends one event and reports the assistance it leaves."""
    response = harness.client.post(
        _exposure_path(STUDY_SESSION),
        json=_exposure_body(),
        headers=LEARNER.write_headers(EXPOSURE_KEY),
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["operation"] == "record_exposure"
    result = body["result"]
    assert result["event_id"] == EVENT
    assert result["session_id"] == STUDY_SESSION
    assert result["kind"] == ExposureKind.HINT_VIEWED.value
    assert result["assistance"] == AssistanceLevel.HINTS.value
    assert result["next_attempt_assistance"] == AssistanceLevel.HINTS.value
    assert result["replayed"] is False

    missing_key = harness.client.post(
        _exposure_path(STUDY_SESSION),
        json=_exposure_body(),
        headers={"Content-Type": "application/json", **LEARNER.headers()},
    )
    assert missing_key.status_code == 422
    assert _error_code(missing_key) is ErrorCode.INVALID_DOCUMENT
    assert [name for name, _ in harness.surface.calls] == [
        "session_scope",
        "record_exposure",
        "session_scope",
    ]

    harness.surface.exposure_error = PermissionFailure(
        ErrorCode.POLICY_REJECTED,
        "the session is complete and accepts no further exposure.",
        details={"field": "session_id"},
    )
    refused = harness.client.post(
        _exposure_path(STUDY_SESSION),
        json=_exposure_body(),
        headers=LEARNER.write_headers(EXPOSURE_KEY + ".2"),
    )
    assert refused.status_code == 422
    assert _error_code(refused) is ErrorCode.POLICY_REJECTED
    assert "Traceback" not in refused.text


def test_tutor_turn_is_accepted_without_spending_a_generation(harness: _Harness) -> None:
    """Prove the write route returns an operation handle and does not consume the stream."""
    response = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert response.status_code == 202
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == OperationStatus.COMPLETE.value
    result = body["result"]
    assert result["run_id"] == RUN
    assert result["session_id"] == STUDY_SESSION
    assert result["state"] == "running"
    assert result["events_path"] == _events_path(RUN)
    assert result["status_path"] == _operation_path(RUN)
    operation = harness.surface.operations[RUN]
    assert operation.state is TurnOperationState.RUNNING
    assert operation.committed is None
    assert operation.draft is None

    missing_key = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers={"Content-Type": "application/json", **LEARNER.headers()},
    )
    assert missing_key.status_code == 422
    assert _error_code(missing_key) is ErrorCode.INVALID_DOCUMENT
    assert len(harness.surface.operations) == 1


def test_stream_emits_deltas_then_one_terminal_event_and_polling_agrees(
    harness: _Harness,
) -> None:
    """Prove one provisional stream and that the poll returns the same committed turn."""
    accepted = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert accepted.status_code == 202

    stream = harness.client.get(_events_path(RUN), headers=LEARNER.headers())
    assert stream.status_code == 200
    assert stream.headers["content-type"].startswith("text/event-stream")
    assert stream.headers["cache-control"] == "no-store"
    frames = _sse_frames(stream.text)
    assert [event for event, _ in frames] == ["text_delta", "text_delta", "completed"]
    assert [data["ordinal"] for event, data in frames if event == "text_delta"] == [1, 2]
    completed = frames[-1][1]
    assert completed["event"] == "completed"
    assert completed["replayed"] is False
    assert cast("dict[str, object]", completed["turn"])["text"] == ANSWER_SENTINEL

    polled = harness.client.get(_operation_path(RUN), headers=LEARNER.headers())
    assert polled.status_code == 200
    assert polled.headers["cache-control"] == "no-store"
    result = polled.json()["result"]
    assert result["state"] == TurnOperationState.COMPLETE.value
    assert result["replayed"] is False
    assert result["turn"] == completed["turn"]
    assert result["context"] == completed["context"]
    assert result["repairs"] == completed["repairs"]
    assert result["draft"] is None
    assert result["error_code"] is None


def test_closing_the_stream_retains_an_interrupted_draft_and_no_turn(
    harness: _Harness,
) -> None:
    """Prove an early close stores the collected text as a draft and commits no turn."""
    accepted = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert accepted.status_code == 202
    operation = harness.surface.operations[RUN]

    async def scenario() -> None:
        """Consume one frame and close the route's stream generator."""
        # `_event_stream` is an async generator function, so the iterator it returns always
        # supports `aclose`; the route declares the wider `AsyncIterator` its caller consumes.
        stream = cast("AsyncGenerator[str]", _event_stream(operation))
        first = await anext(stream)
        assert "event: text_delta" in first
        await stream.aclose()

    asyncio.run(scenario())
    assert operation.state is TurnOperationState.INTERRUPTED
    assert operation.committed is None
    assert operation.draft is not None
    assert operation.draft.interrupted is True
    assert operation.draft.text == "The synthetic "

    polled = harness.client.get(_operation_path(RUN), headers=LEARNER.headers())
    assert polled.status_code == 200
    result = polled.json()["result"]
    assert result["state"] == TurnOperationState.INTERRUPTED.value
    assert result["turn"] is None
    assert result["replayed"] is False
    assert result["draft"]["interrupted"] is True
    assert result["draft"]["text"] == "The synthetic "
    assert result["error_code"] is None


def test_stream_refusal_becomes_one_typed_error_frame_and_the_poll_reports_it(
    harness: _Harness,
) -> None:
    """Prove a refusal after the stream starts is one typed event and no committed turn."""
    harness.surface.turn_failure = BudgetFailure(
        ErrorCode.BUDGET_EXCEEDED,
        "the mandatory context cannot fit the synthetic turn budget.",
        details={"limit": 10},
    )
    accepted = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert accepted.status_code == 202

    stream = harness.client.get(_events_path(RUN), headers=LEARNER.headers())
    frames = _sse_frames(stream.text)
    events = [event for event, _ in frames]
    assert events.count("completed") == 0
    assert events.count("error") == 1
    error = next(data for event, data in frames if event == "error")
    assert error["code"] == ErrorCode.BUDGET_EXCEEDED.value
    assert "Traceback" not in json.dumps(error)

    polled = harness.client.get(_operation_path(RUN), headers=LEARNER.headers())
    result = polled.json()["result"]
    assert result["state"] == TurnOperationState.FAILED.value
    assert result["error_code"] == ErrorCode.BUDGET_EXCEEDED.value
    assert result["turn"] is None
    assert result["draft"] is None


def test_operation_reads_are_owner_scoped_and_typed(harness: _Harness) -> None:
    """Prove another owner's run and an unknown one are one not-found answer."""
    unknown = harness.client.get(_operation_path(RUN), headers=LEARNER.headers())
    foreign = harness.client.get(_operation_path(RUN), headers=STRANGER.headers())
    assert _comparison(unknown) == _comparison(foreign)
    assert _error_code(unknown) is ErrorCode.NOT_FOUND


def test_start_refusals_stay_in_the_shared_envelope(harness: _Harness) -> None:
    """Prove a start refusal is rendered once by the central mapper with no route text."""
    harness.surface.lesson_error = PermissionFailure(
        ErrorCode.POLICY_REJECTED,
        "the synthetic pack is limited and was not accepted.",
        details={"field": "accept_limited_pack"},
    )
    lesson = harness.client.post(
        _lesson_path(LEARNER_JOURNEY),
        json=_lesson_body(),
        headers=LEARNER.write_headers("synthetic.lesson.1"),
    )
    assert lesson.status_code == 422
    body = lesson.json()
    assert body["status"] == "failed"
    assert body["result"]["code"] == ErrorCode.POLICY_REJECTED.value
    assert body["result"]["details"] == {"field": "accept_limited_pack"}
    assert "Traceback" not in lesson.text

    harness.surface.turn_error = BudgetFailure(
        ErrorCode.BUDGET_EXCEEDED,
        "the synthetic turn budget cannot serve this message.",
        details={"limit": 10},
    )
    turn = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert turn.status_code == 429
    assert _error_code(turn) is ErrorCode.BUDGET_EXCEEDED
    assert "synthetic-learner-message-never-logged" not in turn.text


def test_no_private_content_reaches_a_log_record(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove no private source, tutor answer, citation locator or message reaches a log."""
    with caplog.at_level(logging.DEBUG):
        lesson = harness.client.post(
            _lesson_path(LEARNER_JOURNEY),
            json=_lesson_body(),
            headers=LEARNER.write_headers("synthetic.lesson.1"),
        )
        assert lesson.status_code == 201
        assert PRIVATE_SOURCE_SENTINEL in lesson.text
        assert CITATION_SENTINEL in lesson.text

        session = harness.client.post(
            _start_path(LEARNER_JOURNEY),
            json=_session_body(),
            headers=LEARNER.write_headers("synthetic.session.1"),
        )
        assert session.status_code == 200

        exposure = harness.client.post(
            _exposure_path(STUDY_SESSION),
            json=_exposure_body(),
            headers=LEARNER.write_headers(EXPOSURE_KEY),
        )
        assert exposure.status_code == 201

        accepted = harness.client.post(
            _turn_path(STUDY_SESSION),
            json=_turn_body(message=MESSAGE_SENTINEL),
            headers=LEARNER.write_headers(TURN_KEY),
        )
        assert accepted.status_code == 202

        stream = harness.client.get(_events_path(RUN), headers=LEARNER.headers())
        assert stream.status_code == 200
        assert ANSWER_SENTINEL in stream.text

        polled = harness.client.get(_operation_path(RUN), headers=LEARNER.headers())
        assert polled.status_code == 200
        assert ANSWER_SENTINEL in polled.text
        assert CITATION_SENTINEL in polled.text

    rendered = chr(10).join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    for sentinel in (
        PRIVATE_SOURCE_SENTINEL,
        ANSWER_SENTINEL,
        CITATION_SENTINEL,
        MESSAGE_SENTINEL,
    ):
        assert sentinel not in rendered


def test_the_published_frame_union_leaves_the_wire_bytes_unchanged(harness: _Harness) -> None:
    """Prove publishing the frame union changed no byte of the stream the route already wrote."""
    accepted = harness.client.post(
        _turn_path(STUDY_SESSION),
        json=_turn_body(),
        headers=LEARNER.write_headers(TURN_KEY),
    )
    assert accepted.status_code == 202

    stream = harness.client.get(_events_path(RUN), headers=LEARNER.headers())
    assert stream.headers["content-type"] == "text/event-stream; charset=utf-8"
    assert stream.headers["cache-control"] == "no-store"
    frames = _sse_frames(stream.text)
    # One `event:` line, one `data:` line and one blank line per frame, and nothing else: the union
    # is a published type, not a reserialisation of the stream.
    rebuilt = "".join(
        f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"
        for event, data in frames
    )
    assert rebuilt == stream.text
    assert [event for event, _ in frames] == ["text_delta", "text_delta", "completed"]
