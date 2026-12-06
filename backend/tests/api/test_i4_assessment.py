"""I4.08 acceptance tests for the unmounted attempt, assessment, feedback and dispute routes.

These tests build a minimal authenticated application around `roleward.api.routes.assessment.router`
and an `AssessmentSurface` implementation that behaves like the engine contract over synthetic
documents: it commits one immutable attempt per replay key, replayed a retry instead of writing a
second record, refuses a stale lesson version and returns a scripted judgement. Nothing here needs
the mount card's storage adapters, a model gateway or a sign-in. Each test proves one item of the
card:

* **Unmounted but complete.** The router serves all four paths on a locally constructed application,
  every route publishes its own operation identifier and response model, and importing the real
  factory exposes no attempt, assessment, feedback or review path.
* **Scope and CSRF before body.** A foreign journey, an unknown journey, a missing session and a
  missing CSRF token are refused for a body that is not even JSON, and the surface records no call
  for them. The same bytes on the caller's own journey are `INVALID_DOCUMENT`, the positive control
  proving the body gate runs after scope.
* **Bounded bodies.** A submission, an assessment request and a review past their caps, and a body
  of another declared media type, are the typed `PAYLOAD_TOO_LARGE` / `UNSUPPORTED_MEDIA_TYPE`
  refusals, and none reaches the surface.
* **Expected versions and an idempotent submit.** A replayed key returns the original attempt with
  `replayed` set and no second record; a changed answer under one key is `IDEMPOTENCY_CONFLICT`; a
  superseded lesson version is `STALE_VERSION` with both versions and nothing written.
* **Typed errors only.** `INVALID_MODEL_OUTPUT`, `NOT_FOUND` and `STALE_VERSION` reach the client
  with the statuses the central mapper assigns, in the shared failure envelope, with no route-local
  body and no stack trace.
* **No private content in a log or a failure.** A log capture over the whole loop carries no attempt
  text, no criterion excerpt and no private marker, and no failure body echoes the submitted answer.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`,
the identifiers, journeys and documents are invented, and no test opens a socket, calls a provider
or touches a real CV. The suite's autouse network guard stays in force.
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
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
from roleward.api.assessment import (
    ASSESSMENT_SURFACE_ATTRIBUTE,
    MAX_ASSESSMENT_BODY_BYTES,
    MAX_ATTEMPT_BODY_BYTES,
    MAX_REVIEW_BODY_BYTES,
    AttemptAssessmentResult,
    AttemptFeedback,
    AttemptSubmissionBody,
    AttemptSubmissionResult,
    EvaluationReviewBody,
    EvaluationReviewFiling,
)
from roleward.api.auth import (
    CSRF_HEADER_NAME,
    SESSION_COOKIE_NAME,
    SignInThrottle,
    hash_session_token,
)
from roleward.api.errors import register_error_handlers
from roleward.api.middleware import add_http_middleware
from roleward.api.routes import assessment as assessment_routes
from roleward.api.settings import LlmMode, Settings, TelemetryMode
from roleward.api.telemetry import build_sink
from roleward.engine.contracts.assessment import (
    Attempt,
    CriterionResult,
    Evaluation,
    EvaluationReview,
    EvaluationReviewKind,
    EvaluatorProvenance,
    ResponseExcerpt,
)
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome
from roleward.engine.contracts.evidence import AssistanceLevel, EvidenceMethod
from roleward.engine.contracts.ids import ActivityId, AttemptId, EvaluationId, RubricId, RunId
from roleward.engine.contracts.planning import RubricCriterionId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.assessment import AssistanceClassification
from roleward.engine.runtime.errors import (
    ConflictFailure,
    NotFoundFailure,
    ProviderFailure,
)

#: Environment the fixture application reports. `test` is not `dev`, so no dev route is mounted.
TEST_ENVIRONMENT: Final[str] = "test"

#: Base URL the clients use. `https` matters: the session cookie is `Secure` and `__Host-` scoped.
BASE_URL: Final[str] = "https://testserver"

#: One fixed instant for every seeded row, so a rerun cannot change a stored timestamp.
SEEDED_AT: Final[datetime] = datetime(2026, 12, 7, 9, 30, tzinfo=UTC)

#: Expiry of every seeded session: far enough out that the suite never races a clock.
SEEDED_EXPIRY: Final[datetime] = SEEDED_AT + timedelta(hours=12)

#: Synthetic addresses; `example.test` is reserved, unroutable and never a real person's address.
LEARNER_EMAIL: Final[str] = "assessment@example.test"
STRANGER_EMAIL: Final[str] = "outsider@example.test"

#: Journey identifiers, each a D-04 prefix plus a lowercase UUIDv7.
LEARNER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000401"
STRANGER_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-000000000402"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-9000-7000-8000-0000000004ff"

#: Owner and authentication-session identifiers of the two seeded principals.
LEARNER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000411"
STRANGER_OWNER: Final[str] = "owner:0190f3a0-9000-7000-8000-000000000412"
LEARNER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000421"
STRANGER_AUTH_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000422"

#: Opaque cookie tokens and CSRF tokens; synthetic, URL-safe and never a real credential.
LEARNER_TOKEN: Final[str] = "synthetic-assessment-workspace-token"
STRANGER_TOKEN: Final[str] = "synthetic-outsider-session-token"
LEARNER_CSRF: Final[str] = "synthetic-assessment-workspace-csrf"
STRANGER_CSRF: Final[str] = "synthetic-outsider-csrf"

#: The activity, session, rubric and run identifiers these fixtures pin.
ACTIVITY: Final[ActivityId] = "activity:0190f3a0-9000-7000-8000-000000000431"
STUDY_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000432"
STRANGER_STUDY_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-000000000433"
UNKNOWN_STUDY_SESSION: Final[str] = "session:0190f3a0-9000-7000-8000-0000000004fd"
RUBRIC: Final[RubricId] = "rubric:synthetic-assessment"
RUBRIC_CRITERION: Final[RubricCriterionId] = "rubric:synthetic-assessment-criterion"
RUBRIC_VERSION: Final[str] = "rubric-v1"
RUN: Final[RunId] = "run:0190f3a0-9000-7000-8000-000000000451"

#: The two attempts this suite submits, one per replay key.
FIRST_ATTEMPT: Final[AttemptId] = "attempt:0190f3a0-9000-7000-8000-000000000441"
SECOND_ATTEMPT: Final[AttemptId] = "attempt:0190f3a0-9000-7000-8000-000000000442"
EVALUATION: Final[EvaluationId] = "evaluation:0190f3a0-9000-7000-8000-000000000461"

#: An attempt identifier nobody holds.
UNKNOWN_ATTEMPT: Final[AttemptId] = "attempt:0190f3a0-9000-7000-8000-0000000004ff"

#: Replay keys inside the documented 8..128 character URL-safe set.
SUBMIT_KEY: Final[str] = "synthetic.assessment.submit.1"
SECOND_SUBMIT_KEY: Final[str] = "synthetic.assessment.submit.2"
ASSESS_KEY: Final[str] = "synthetic.assessment.assess.1"
REVIEW_KEY: Final[str] = "synthetic.assessment.review.1"

#: A body the transport must not parse for a refused request: not JSON at all.
MALFORMED_BODY: Final[bytes] = b'{"response": '

#: Body members a request must never be able to set, used to prove the models refuse unknown keys.
FORBIDDEN_MEMBER: Final[str] = "owner_id"

#: Sentinels that would appear in a log or a failure if private content leaked.
ATTEMPT_SENTINEL: Final[str] = "synthetic-attempt-response-never-logged"
EXCERPT_SENTINEL: Final[str] = "synthetic-excerpt-never-logged"
RATIONALE_SENTINEL: Final[str] = "synthetic-rationale-never-logged"

#: Request header a replayable write must carry.
IDEMPOTENCY_HEADER: Final[str] = "Idempotency-Key"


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


def _attempt(
    *,
    attempt_id: AttemptId = FIRST_ATTEMPT,
    response: str = f"A plan-first answer. {ATTEMPT_SENTINEL}",
    ordinal: int = 1,
) -> Attempt:
    """Build one immutable synthetic attempt.

    Args:
        attempt_id: Identifier the attempt carries.
        response: Submitted answer text.
        ordinal: One-based ordinal within the activity.

    Returns:
        An attempt pinned to the synthetic lesson and rubric versions.
    """
    return Attempt(
        id=attempt_id,
        activity_id=ACTIVITY,
        session_id=STUDY_SESSION,
        lesson_version=1,
        rubric_id=RUBRIC,
        rubric_version=RUBRIC_VERSION,
        attempt_number=ordinal,
        response=response,
        assistance=AssistanceLevel.UNASSISTED,
        submitted_at=SEEDED_AT,
    )


def _evaluation(attempt: Attempt) -> Evaluation:
    """Build one synthetic judgement of an attempt.

    Args:
        attempt: The stored attempt the judgement is about.

    Returns:
        An evaluation with one criterion result whose excerpt is the exact stored slice.
    """
    return Evaluation(
        id=EVALUATION,
        attempt_id=attempt.id,
        activity_id=ACTIVITY,
        rubric_id=RUBRIC,
        rubric_version=RUBRIC_VERSION,
        criterion_results=(
            CriterionResult(
                criterion_id=RUBRIC_CRITERION,
                outcome=RubricOutcome.MET,
                response_excerpt=ResponseExcerpt.build(
                    response_text=attempt.response, start=0, end=len(EXCERPT_SENTINEL)
                ),
                rationale=f"The answer states the plan first. {EXCERPT_SENTINEL}",
            ),
        ),
        aggregate=RubricOutcome.MET,
        feedback=f"The explanation meets the criterion. {EXCERPT_SENTINEL}",
        provenance=EvaluatorProvenance(
            prompt_version="assessor/v1", model="fixture-assessor", run_id=RUN
        ),
        evaluated_at=SEEDED_AT,
    )


def _review(kind: EvaluationReviewKind = EvaluationReviewKind.DISPUTE) -> EvaluationReview:
    """Build one synthetic filing against the judgement.

    Args:
        kind: Whether the learner disputes the judgement or supplies a correction.

    Returns:
        The review as the engine would record it, with its rationale.
    """
    return EvaluationReview(
        evaluation_id=EVALUATION,
        attempt_id=FIRST_ATTEMPT,
        kind=kind,
        rationale=f"I read the criterion differently. {RATIONALE_SENTINEL}",
        material=True,
        requested_at=SEEDED_AT,
    )


def _submission(
    *, response: str = f"A plan-first answer. {ATTEMPT_SENTINEL}", lesson: int = 1
) -> dict[str, object]:
    """Build one attempt-submission body.

    Args:
        response: Submitted answer text.
        lesson: Lesson version the submission states.

    Returns:
        The JSON-shaped body.
    """
    return {
        "activity_id": ACTIVITY,
        "session_id": STUDY_SESSION,
        "lesson_version": lesson,
        "rubric_id": RUBRIC,
        "rubric_version": RUBRIC_VERSION,
        "response": response,
        "assistance": AssistanceLevel.UNASSISTED.value,
    }


def _review_body(**overrides: object) -> dict[str, object]:
    """Build one dispute body.

    Args:
        **overrides: Members to replace in the default body.

    Returns:
        The JSON-shaped body.
    """
    body: dict[str, object] = {
        "kind": EvaluationReviewKind.DISPUTE.value,
        "rationale": f"I read the criterion differently. {RATIONALE_SENTINEL}",
        "material": True,
        "expected_version": 0,
    }
    body.update(overrides)
    return body


def _request_fingerprint(submission: AttemptSubmissionBody) -> tuple[object, ...]:
    """Return the facts a replay key is bound to, as the engine's digest covers them.

    Args:
        submission: The submitted answer and its pinned versions.

    Returns:
        A comparable tuple of the submission's own facts.
    """
    return (
        submission.activity_id,
        submission.session_id,
        submission.lesson_version,
        submission.rubric_id,
        submission.rubric_version,
        submission.response,
        submission.assistance,
    )


@dataclass
class _Surface:
    """A scripted `AssessmentSurface` that behaves like the engine's own attempt contract.

    The fake keeps one record per replay key and compares the facts a key is bound to, so a replayed
    submission returns the original attempt, a changed one under the same key is an idempotency
    conflict and a stale lesson version is refused before anything is written. It stores no
    observation of private content beyond the attempt it was asked to save.

    Attributes:
        calls: One `(method, scope)` pair per surface method the routes reached.
        attempts: The attempts this surface committed, keyed by replay key.
        fingerprints: The submission facts each key committed.
        judged: The judgements it produced, keyed by attempt identifier.
        filed: The reviews it recorded, keyed by `(evaluation, kind)`.
        stale_lesson: Scripted current lesson version; a submission naming another one is stale.
        visible_sessions: Sessions this fake can see inside the caller's journey.
        assessor_failure: Optional provider refusal the assessment route answers with.
    """

    calls: list[tuple[str, Scope]] = field(default_factory=list)
    attempts: dict[str, Attempt] = field(default_factory=dict)
    fingerprints: dict[str, tuple[object, ...]] = field(default_factory=dict)
    judged: dict[str, Evaluation] = field(default_factory=dict)
    filed: dict[tuple[str, EvaluationReviewKind], EvaluationReview] = field(default_factory=dict)
    stale_lesson: int = 1
    visible_sessions: frozenset[str] = frozenset({STUDY_SESSION})
    assessor_failure: ProviderFailure | None = None

    def submit_attempt(
        self, scope: Scope, *, replay_key: str, submission: AttemptSubmissionBody
    ) -> AttemptSubmissionResult:
        """Save one attempt, or return the attempt the key already committed.

        Args:
            scope: Caller's owner and journey scope.
            replay_key: Replay key the submission is committed under.
            submission: The learner's answer and its pinned versions.

        Returns:
            The stored attempt with its derived provenance.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` for a changed answer under a used key, or
                `STALE_VERSION` when the stated lesson version is not the current one.
            NotFoundFailure: If the named session is not visible in the scope, identical to an
                unknown session identifier.
        """
        self.calls.append(("submit_attempt", scope))
        self._require_journey(scope)
        if submission.session_id is not None and submission.session_id not in self.visible_sessions:
            raise NotFoundFailure()
        fingerprint = _request_fingerprint(submission)
        previous = self.attempts.get(replay_key)
        if previous is not None:
            if self.fingerprints[replay_key] != fingerprint:
                raise ConflictFailure(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    "replay key already committed a different submission.",
                    details={"operation": "submit_attempt", "field": "replay_key"},
                )
            return AttemptSubmissionResult(
                run_id=RUN,
                attempt=previous,
                method=EvidenceMethod.WRITTEN_EXPLANATION,
                assistance=AssistanceClassification.NONE,
                replayed=True,
            )
        if submission.lesson_version != self.stale_lesson:
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "the lesson moved on from the version this submission states.",
                details={
                    "expected_version": submission.lesson_version,
                    "actual_version": self.stale_lesson,
                },
                retryable=True,
            )
        attempt = _attempt(attempt_id=FIRST_ATTEMPT, response=submission.response)
        self.attempts[replay_key] = attempt
        self.fingerprints[replay_key] = fingerprint
        return AttemptSubmissionResult(
            run_id=RUN,
            attempt=attempt,
            method=EvidenceMethod.WRITTEN_EXPLANATION,
            assistance=AssistanceClassification.NONE,
            replayed=False,
        )

    def assess_attempt(
        self, scope: Scope, *, attempt_id: AttemptId, replay_key: str
    ) -> AttemptAssessmentResult:
        """Judge one saved attempt, or replay the judgement already made.

        Args:
            scope: Caller's owner and journey scope.
            attempt_id: Attempt to judge.
            replay_key: Replay key the assessment was requested under.

        Returns:
            The committed judgement.

        Raises:
            NotFoundFailure: If no attempt with that identifier was committed.
            ProviderFailure: The scripted refusal, when a test set one.
        """
        del replay_key
        self.calls.append(("assess_attempt", scope))
        self._require_journey(scope)
        attempt = self._stored(attempt_id)
        if self.assessor_failure is not None:
            raise self.assessor_failure
        evaluation = _evaluation(attempt)
        self.judged[evaluation.id] = evaluation
        return AttemptAssessmentResult(run_id=RUN, evaluation=evaluation)

    def feedback(self, scope: Scope, attempt_id: AttemptId) -> AttemptFeedback:
        """Read one attempt with the judgement and reviews filed against it.

        Args:
            scope: Caller's owner and journey scope.
            attempt_id: Attempt whose feedback is read.

        Returns:
            The attempt, its provenance and the judgement and reviews that stand for it.
        """
        self.calls.append(("feedback", scope))
        self._require_journey(scope)
        attempt = self._stored(attempt_id)
        evaluation = self.judged.get(EVALUATION)
        reviews = tuple(review for key, review in self.filed.items() if key[0] == EVALUATION)
        return AttemptFeedback(
            attempt=attempt,
            method=EvidenceMethod.WRITTEN_EXPLANATION,
            assistance=AssistanceClassification.NONE,
            evaluation=evaluation,
            reviews=reviews,
        )

    def review_evaluation(
        self,
        scope: Scope,
        *,
        evaluation_id: EvaluationId,
        replay_key: str,
        review: EvaluationReviewBody,
    ) -> EvaluationReviewFiling:
        """File one dispute or correction, replaying an identical filing.

        Args:
            scope: Caller's owner and journey scope.
            evaluation_id: Judgement under review.
            replay_key: Replay key the review is committed under.
            review: The learner's kind, rationale, materiality claim and expected version.

        Returns:
            The filing, or the already-filed review when this request repeats it.

        Raises:
            NotFoundFailure: If the judgement is not one this surface committed.
            ConflictFailure: `STALE_VERSION` when a review of this judgement and kind is already
                filed with a different rationale or a different expected version.
        """
        del replay_key
        self.calls.append(("review_evaluation", scope))
        self._require_journey(scope)
        if evaluation_id not in self.judged:
            raise NotFoundFailure()
        key = (evaluation_id, review.kind)
        filed = self.filed.get(key)
        if filed is not None:
            expected = 1
            if review.expected_version != expected or (
                filed.rationale != review.rationale or filed.material is not review.material
            ):
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION,
                    "a review of this judgement and kind is already filed.",
                    details={
                        "expected_version": review.expected_version,
                        "actual_version": expected,
                    },
                )
            return EvaluationReviewFiling(run_id=RUN, review=filed, replayed=True)
        if review.expected_version != 0:
            raise ConflictFailure(
                ErrorCode.STALE_VERSION,
                "no review of this judgement holds the version this request asserts.",
                details={"expected_version": review.expected_version, "actual_version": 0},
            )
        created = EvaluationReview(
            evaluation_id=evaluation_id,
            attempt_id=FIRST_ATTEMPT,
            kind=review.kind,
            rationale=review.rationale,
            material=review.material,
            requested_at=SEEDED_AT,
        )
        self.filed[key] = created
        return EvaluationReviewFiling(run_id=RUN, review=created, replayed=False)

    def _stored(self, attempt_id: AttemptId) -> Attempt:
        """Return the attempt one replay key committed under that identifier.

        Args:
            attempt_id: Attempt to read.

        Returns:
            The committed attempt.

        Raises:
            NotFoundFailure: If no attempt with that identifier was committed. It is the identical
                failure a foreign identifier raises, because this fake holds one scope.
        """
        for attempt in self.attempts.values():
            if attempt.id == attempt_id:
                return attempt
        raise NotFoundFailure()

    def _require_journey(self, scope: Scope) -> None:
        """Refuse a scope that names no journey this principal owns.

        Args:
            scope: Caller's scope.

        Raises:
            NotFoundFailure: If the scope names a journey other than the learner's, identical to an
                unknown journey.
            ValueError: If the scope names no journey, which is a caller defect.
        """
        if scope.journey_id is None:
            raise ValueError("a synthetic assessment surface needs a journey-scoped call")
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
        _env_file=None,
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
        settings: Validated settings the telemetry sink is derived from.
        surface: The assessment surface the application serves.

    Returns:
        The configured application with the assessment router and the shared middleware.
    """
    application = FastAPI(docs_url=None, redoc_url=None, debug=False)
    application.state.engine = engine
    application.state.sign_in_throttle = SignInThrottle.from_settings(settings)
    application.state.telemetry_sink = build_sink(settings.telemetry_mode, settings.storage_path)
    setattr(application.state, ASSESSMENT_SURFACE_ATTRIBUTE, surface)
    add_http_middleware(application)
    register_error_handlers(application)
    application.include_router(assessment_routes.router)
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
                title="Synthetic assessment journey",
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
    """Serve the assessment routes over this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The harness the test drives.
    """
    with _serve(migrated_db_path) as served:
        yield served


def _attempts_path(journey: str) -> str:
    """Build the submission path of one journey.

    Args:
        journey: Journey the attempt belongs to.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/attempts"


def _assessment_path(journey: str, attempt: str) -> str:
    """Build the assessment path of one attempt.

    Args:
        journey: Journey the attempt belongs to.
        attempt: Attempt to judge.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/attempts/{attempt}/assessment"


def _feedback_path(journey: str, attempt: str) -> str:
    """Build the feedback path of one attempt.

    Args:
        journey: Journey the attempt belongs to.
        attempt: Attempt whose feedback is read.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/attempts/{attempt}/feedback"


def _reviews_path(journey: str, evaluation: str) -> str:
    """Build the review path of one judgement.

    Args:
        journey: Journey the judgement belongs to.
        evaluation: Judgement under review.

    Returns:
        The request path.
    """
    return f"/api/v1/journeys/{journey}/evaluations/{evaluation}/reviews"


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


def test_router_is_complete_and_the_factory_exposes_no_assessment_path(tmp_path: Path) -> None:
    """Prove the router serves every path and that the real factory mounts none of them."""
    route_paths = sorted(
        route.path for route in assessment_routes.router.routes if isinstance(route, APIRoute)
    )
    assert route_paths == sorted(
        [
            _attempts_path("{journey_id}"),
            _assessment_path("{journey_id}", "{attempt_id}"),
            _feedback_path("{journey_id}", "{attempt_id}"),
            _reviews_path("{journey_id}", "{evaluation_id}"),
        ]
    )
    for route in assessment_routes.router.routes:
        if isinstance(route, APIRoute):
            assert route.operation_id is not None
            assert route.response_model is not None

    settings = _settings(tmp_path / "assessment-unmounted.sqlite3")
    application = create_app(settings)
    try:
        mounted = {route.path for route in application.routes if hasattr(route, "path")}
        assert not any(
            marker in path
            for path in mounted
            for marker in ("/attempts", "/evaluations", "/feedback")
        )
        document = application.openapi()
        assert not any(
            marker in path
            for path in cast("dict[str, object]", document["paths"])
            for marker in ("/attempts", "/evaluations", "/feedback")
        )
    finally:
        application.state.engine.dispose()


def test_foreign_and_unknown_journeys_are_denied_before_the_body_is_decoded(
    harness: _Harness,
) -> None:
    """Prove scope precedes the body for a foreign, an unknown and an unauthenticated request."""
    foreign = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=STRANGER.write_headers(SUBMIT_KEY),
    )
    unknown = harness.client.post(
        _attempts_path(UNKNOWN_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert _comparison(foreign) == _comparison(unknown)
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.surface.calls == []

    missing = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", IDEMPOTENCY_HEADER: SUBMIT_KEY},
    )
    assert missing.status_code == 401
    assert _error_code(missing) is ErrorCode.UNAUTHENTICATED
    assert harness.surface.calls == []

    # The session dependency is solved before the header rules, so a malformed key on a request
    # with no session is the same 401 rather than a header rejection that would confirm nothing.
    missing_with_bad_key = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={"Content-Type": "application/json", IDEMPOTENCY_HEADER: "short"},
    )
    assert missing_with_bad_key.status_code == 401
    assert _error_code(missing_with_bad_key) is ErrorCode.UNAUTHENTICATED
    assert harness.surface.calls == []

    no_csrf = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers={
            "Content-Type": "application/json",
            IDEMPOTENCY_HEADER: SUBMIT_KEY,
            **LEARNER.headers(csrf=False),
        },
    )
    assert no_csrf.status_code == 403
    assert _error_code(no_csrf) is ErrorCode.ACCESS_DENIED
    assert harness.surface.calls == []

    malformed = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=MALFORMED_BODY,
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert malformed.status_code == 422
    assert _error_code(malformed) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []


def test_a_submission_is_saved_once_and_a_replay_returns_the_original(harness: _Harness) -> None:
    """Prove one submission commits one attempt and a replayed key returns it unchanged."""
    stored = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert stored.status_code == 201
    assert stored.headers["cache-control"] == "no-store"
    body = stored.json()
    assert body["operation"] == "submit_attempt"
    assert body["run_id"] == RUN
    assert body["status"] == "complete"
    result = body["result"]
    assert result["replayed"] is False
    assert result["attempt"]["id"] == FIRST_ATTEMPT
    assert result["attempt"]["attempt_number"] == 1
    assert result["attempt"]["assistance"] == AssistanceLevel.UNASSISTED.value
    assert result["method"] == EvidenceMethod.WRITTEN_EXPLANATION.value
    assert result["assistance"] == AssistanceClassification.NONE.value
    assert len(harness.surface.attempts) == 1

    replayed = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert replayed.status_code == 201
    assert replayed.json()["result"] == {**result, "replayed": True}
    assert len(harness.surface.attempts) == 1

    changed = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(response="A different answer entirely."),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert changed.status_code == 409
    assert _error_code(changed) is ErrorCode.IDEMPOTENCY_CONFLICT
    assert changed.json()["result"]["details"]["operation"] == "submit_attempt"
    assert len(harness.surface.attempts) == 1


def test_a_stale_lesson_version_is_refused_with_both_versions(harness: _Harness) -> None:
    """Prove a superseded lesson version is `STALE_VERSION` and writes nothing."""
    harness.surface.stale_lesson = 2
    refused = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SECOND_SUBMIT_KEY),
    )
    assert refused.status_code == 409
    assert _error_code(refused) is ErrorCode.STALE_VERSION
    details = refused.json()["result"]["details"]
    assert details["expected_version"] == 1
    assert details["actual_version"] == 2
    assert refused.json()["result"]["retryable"] is True
    assert harness.surface.attempts == {}


def test_a_foreign_and_an_unknown_session_are_denied_identically(harness: _Harness) -> None:
    """Prove a session outside the caller's scope is refused exactly like an unknown one."""
    foreign = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json={**_submission(), "session_id": STRANGER_STUDY_SESSION},
        headers=LEARNER.write_headers(SECOND_SUBMIT_KEY),
    )
    unknown = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json={**_submission(), "session_id": UNKNOWN_STUDY_SESSION},
        headers=LEARNER.write_headers(SECOND_SUBMIT_KEY),
    )
    assert _comparison(foreign) == _comparison(unknown)
    assert foreign.status_code == 404
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.surface.attempts == {}


def test_the_assessment_route_judges_the_attempt_and_the_feedback_read_returns_it(
    harness: _Harness,
) -> None:
    """Prove the assessment commits a judgement the feedback read returns with its attempt."""
    submitted = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert submitted.status_code == 201

    assessed = harness.client.post(
        _assessment_path(LEARNER_JOURNEY, FIRST_ATTEMPT),
        json={},
        headers=LEARNER.write_headers(ASSESS_KEY),
    )
    assert assessed.status_code == 200
    body = assessed.json()
    assert body["operation"] == "assess_attempt"
    assert body["run_id"] == RUN
    evaluation = body["result"]["evaluation"]
    assert evaluation["id"] == EVALUATION
    assert evaluation["attempt_id"] == FIRST_ATTEMPT
    assert evaluation["aggregate"] == RubricOutcome.MET.value
    assert evaluation["criterion_results"][0]["criterion_id"] == RUBRIC_CRITERION
    assert evaluation["provenance"]["prompt_version"] == "assessor/v1"
    assert evaluation["provenance"]["model"] == "fixture-assessor"
    assert EXCERPT_SENTINEL in evaluation["feedback"]

    feedback = harness.client.get(
        _feedback_path(LEARNER_JOURNEY, FIRST_ATTEMPT), headers=LEARNER.headers()
    )
    assert feedback.status_code == 200
    assert feedback.headers["cache-control"] == "no-store"
    result = feedback.json()["result"]
    assert result["attempt"]["id"] == FIRST_ATTEMPT
    assert result["attempt"]["assistance"] == AssistanceLevel.UNASSISTED.value
    assert result["evaluation"]["id"] == EVALUATION
    assert result["reviews"] == []


def test_an_unjudged_attempt_states_the_absent_judgement(harness: _Harness) -> None:
    """Prove the feedback read reports `null` rather than inventing a provisional verdict."""
    submitted = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert submitted.status_code == 201

    feedback = harness.client.get(
        _feedback_path(LEARNER_JOURNEY, FIRST_ATTEMPT), headers=LEARNER.headers()
    )
    assert feedback.status_code == 200
    result = feedback.json()["result"]
    assert result["attempt"]["id"] == FIRST_ATTEMPT
    assert result["evaluation"] is None
    assert result["reviews"] == []


def test_an_unknown_attempt_is_not_found_and_a_foreign_one_is_identical(
    harness: _Harness,
) -> None:
    """Prove an unknown and a foreign attempt identifier are one answer."""
    foreign = harness.client.get(
        _feedback_path(STRANGER_JOURNEY, FIRST_ATTEMPT), headers=LEARNER.headers()
    )
    # The foreign journey is refused by the transport's scope filter, so the surface is never asked
    # about it and cannot report whether that attempt exists.
    assert foreign.status_code == 404
    assert _error_code(foreign) is ErrorCode.NOT_FOUND
    assert harness.surface.calls == []

    unknown = harness.client.get(
        _feedback_path(LEARNER_JOURNEY, UNKNOWN_ATTEMPT), headers=LEARNER.headers()
    )
    assert unknown.status_code == 404
    assert _error_code(unknown) is ErrorCode.NOT_FOUND
    # An unknown attempt inside the caller's own journey is refused by the scoped read, and the two
    # answers are byte-identical because neither names which identifier the caller does not hold.
    assert _comparison(foreign) == _comparison(unknown)


def test_a_review_is_filed_once_and_a_second_one_is_stale(harness: _Harness) -> None:
    """Prove a dispute is recorded, replays identically and refuses a changed second review."""
    submitted = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert submitted.status_code == 201
    assessed = harness.client.post(
        _assessment_path(LEARNER_JOURNEY, FIRST_ATTEMPT),
        json={},
        headers=LEARNER.write_headers(ASSESS_KEY),
    )
    assert assessed.status_code == 200

    filed = harness.client.post(
        _reviews_path(LEARNER_JOURNEY, EVALUATION),
        json=_review_body(),
        headers=LEARNER.write_headers(REVIEW_KEY),
    )
    assert filed.status_code == 200
    body = filed.json()
    assert body["operation"] == "review_evaluation"
    review = body["result"]["review"]
    assert review["evaluation_id"] == EVALUATION
    assert review["kind"] == EvaluationReviewKind.DISPUTE.value
    assert review["material"] is True
    assert body["result"]["superseding_evaluation"] is None
    assert body["result"]["replayed"] is False
    assert len(harness.surface.filed) == 1

    replayed = harness.client.post(
        _reviews_path(LEARNER_JOURNEY, EVALUATION),
        json=_review_body(expected_version=1),
        headers=LEARNER.write_headers(REVIEW_KEY),
    )
    assert replayed.status_code == 200
    assert replayed.json()["result"]["replayed"] is True
    assert len(harness.surface.filed) == 1

    changed = harness.client.post(
        _reviews_path(LEARNER_JOURNEY, EVALUATION),
        json=_review_body(rationale="A different dispute.", expected_version=1),
        headers=LEARNER.write_headers(REVIEW_KEY),
    )
    assert changed.status_code == 409
    assert _error_code(changed) is ErrorCode.STALE_VERSION
    assert changed.json()["result"]["details"]["actual_version"] == 1
    assert len(harness.surface.filed) == 1

    wrong_version = harness.client.post(
        _reviews_path(LEARNER_JOURNEY, EVALUATION),
        json=_review_body(expected_version=0),
        headers=LEARNER.write_headers(REVIEW_KEY),
    )
    assert wrong_version.status_code == 409
    assert _error_code(wrong_version) is ErrorCode.STALE_VERSION
    assert len(harness.surface.filed) == 1


def test_a_model_refusal_reaches_the_client_as_a_typed_failure(harness: _Harness) -> None:
    """Prove the assessor's refusal is the shared envelope's typed code, with no verdict written."""
    submitted = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert submitted.status_code == 201

    harness.surface.assessor_failure = ProviderFailure(
        ErrorCode.INVALID_MODEL_OUTPUT,
        "the assessor proposal omitted a criterion.",
        details={"field": "criterion_results"},
        retryable=False,
    )
    refused = harness.client.post(
        _assessment_path(LEARNER_JOURNEY, FIRST_ATTEMPT),
        json={},
        headers=LEARNER.write_headers(ASSESS_KEY),
    )
    assert refused.status_code == 502
    assert _error_code(refused) is ErrorCode.INVALID_MODEL_OUTPUT
    assert refused.json()["result"]["details"]["field"] == "criterion_results"
    assert refused.json()["result"]["retryable"] is False
    assert harness.surface.judged == {}


def test_every_write_body_has_a_bound_and_a_typed_refusal(harness: _Harness) -> None:
    """Prove an oversize or wrongly declared write body never reaches the surface."""
    submitted = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json=_submission(),
        headers=LEARNER.write_headers(SUBMIT_KEY),
    )
    assert submitted.status_code == 201
    assessed = harness.client.post(
        _assessment_path(LEARNER_JOURNEY, FIRST_ATTEMPT),
        json={},
        headers=LEARNER.write_headers(ASSESS_KEY),
    )
    assert assessed.status_code == 200
    del harness.surface.calls[:]

    oversized_submission = b"{" + b"a" * (MAX_ATTEMPT_BODY_BYTES + 1) + b"}"
    submission = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=oversized_submission,
        headers=LEARNER.write_headers(SECOND_SUBMIT_KEY),
    )
    assert submission.status_code == 413
    assert _error_code(submission) is ErrorCode.PAYLOAD_TOO_LARGE
    assert submission.json()["result"]["details"]["limit"] == MAX_ATTEMPT_BODY_BYTES

    oversized_assessment = b"{" + b"a" * (MAX_ASSESSMENT_BODY_BYTES + 1) + b"}"
    assessment = harness.client.post(
        _assessment_path(LEARNER_JOURNEY, FIRST_ATTEMPT),
        content=oversized_assessment,
        headers=LEARNER.write_headers(ASSESS_KEY),
    )
    assert assessment.status_code == 413
    assert _error_code(assessment) is ErrorCode.PAYLOAD_TOO_LARGE
    assert assessment.json()["result"]["details"]["limit"] == MAX_ASSESSMENT_BODY_BYTES

    oversized_review = b"{" + b"a" * (MAX_REVIEW_BODY_BYTES + 1) + b"}"
    review = harness.client.post(
        _reviews_path(LEARNER_JOURNEY, EVALUATION),
        content=oversized_review,
        headers=LEARNER.write_headers(REVIEW_KEY),
    )
    assert review.status_code == 413
    assert _error_code(review) is ErrorCode.PAYLOAD_TOO_LARGE
    assert review.json()["result"]["details"]["limit"] == MAX_REVIEW_BODY_BYTES

    wrong_type = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        content=b"anything",
        headers={
            "Content-Type": "text/plain",
            IDEMPOTENCY_HEADER: SECOND_SUBMIT_KEY,
            **LEARNER.headers(),
        },
    )
    assert wrong_type.status_code == 415
    assert _error_code(wrong_type) is ErrorCode.UNSUPPORTED_MEDIA_TYPE
    assert harness.surface.calls == []

    unknown_member = harness.client.post(
        _attempts_path(LEARNER_JOURNEY),
        json={**_submission(), FORBIDDEN_MEMBER: LEARNER_OWNER},
        headers=LEARNER.write_headers(SECOND_SUBMIT_KEY),
    )
    assert unknown_member.status_code == 422
    assert _error_code(unknown_member) is ErrorCode.INVALID_DOCUMENT
    assert harness.surface.calls == []


def test_no_private_content_reaches_a_log_or_a_failure(
    harness: _Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """Prove no answer text, excerpt or rationale reaches a log record or a failure body."""
    with caplog.at_level(logging.DEBUG):
        submitted = harness.client.post(
            _attempts_path(LEARNER_JOURNEY),
            json=_submission(),
            headers=LEARNER.write_headers(SUBMIT_KEY),
        )
        assert submitted.status_code == 201
        assert ATTEMPT_SENTINEL in submitted.text

        assessed = harness.client.post(
            _assessment_path(LEARNER_JOURNEY, FIRST_ATTEMPT),
            json={},
            headers=LEARNER.write_headers(ASSESS_KEY),
        )
        assert assessed.status_code == 200
        assert EXCERPT_SENTINEL in assessed.text

        feedback = harness.client.get(
            _feedback_path(LEARNER_JOURNEY, FIRST_ATTEMPT), headers=LEARNER.headers()
        )
        assert feedback.status_code == 200

        filed = harness.client.post(
            _reviews_path(LEARNER_JOURNEY, EVALUATION),
            json=_review_body(),
            headers=LEARNER.write_headers(REVIEW_KEY),
        )
        assert filed.status_code == 200
        assert RATIONALE_SENTINEL in filed.text

        failed = harness.client.post(
            _attempts_path(LEARNER_JOURNEY),
            json=_submission(response=f"Refused answer. {ATTEMPT_SENTINEL}", lesson=9),
            headers=LEARNER.write_headers(SECOND_SUBMIT_KEY),
        )
        assert failed.status_code == 409
        assert ATTEMPT_SENTINEL not in failed.text

    rendered = chr(10).join(f"{record.getMessage()} {record.__dict__}" for record in caplog.records)
    for sentinel in (ATTEMPT_SENTINEL, EXCERPT_SENTINEL, RATIONALE_SENTINEL):
        assert sentinel not in rendered
