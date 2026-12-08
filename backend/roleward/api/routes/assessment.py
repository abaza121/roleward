"""Unmounted assessment routes: submit an attempt, judge it, read feedback and file a review.

Four paths under `/api/v1/journeys`, the transport mapping plan §4 and the technical design propose
for the assessment loop (`POST /api/v1/sessions/{id}/attempts` in that document, expressed here as a
journey sub-resource so the session is an optional pin rather than the address):

* **`POST /{journey_id}/attempts`** saves one immutable attempt and requires an
  `Idempotency-Key`, so a retried submission returns the attempt the first attempt committed instead
  of writing a second one. The body states the exact lesson and rubric versions the learner saw; a
  version that moved on is `STALE_VERSION` with both versions and nothing is written.
* **`POST /{journey_id}/attempts/{attempt_id}/assessment`** judges one stored attempt against the
  frozen rubric it names and requires an `Idempotency-Key`. The request declares no member: the
  attempt is the path, the key is the header, and the rubric and its version are read from the
  attempt rather than supplied again, so a caller cannot re-judge an answer against another rubric.
* **`GET /{journey_id}/attempts/{attempt_id}/feedback`** reads the stored attempt with the judgement
  and reviews that stand for it, which is what a reload of the feedback panel shows.
* **`POST /{journey_id}/evaluations/{evaluation_id}/reviews`** files one dispute or correction and
  requires an `Idempotency-Key`. A review already filed for this judgement and kind is returned when
  the request repeats it and is `STALE_VERSION` when it does not; the original judgement and the
  attempt it judged are never rewritten (IDD §5.2).

This router is **unmounted**. `create_app` does not include it and `api/routes/__init__.py` does not
name it, so importing the application exposes no assessment path and the committed `openapi.json` is
unchanged by this module. Mounting is one decision the mount card (X.10) makes, together with the
composition that binds `AssessmentSurface` onto the application and the regeneration of
`openapi.json` and of the browser client. The acceptance suite includes this router on a minimal
authenticated application, which is how the card is proven without that decision.

Scope and CSRF are resolved before a byte of the body is read
-------------------------------------------------------------
Every route depends on `journey_scope`, which reads the authenticated principal from the session
cookie — and, for an unsafe method, checks `X-CSRF-Token` — through H1's dependency and then binds
the path's journey to that owner. That dependency is reused from the input routes rather than
re-spelled, so the API keeps one construction of a path-to-scope binding.

No route declares a body parameter. FastAPI reads and decodes a declared body *before* it solves the
dependencies, which would make a malformed body a `422` for a caller with no session; reading the
body by hand inside the handler reverses that. The three unsafe routes therefore prove the journey
first — `require_journey` reads it through the scope-filtered projection — and read the body only
after it, so a foreign journey, a missing session and a missing CSRF token are answered without
parsing anything the caller sent. FastAPI still validates the `Idempotency-Key` header after the
scope dependencies, so a request with no session is a `401` even when its key is malformed.

A foreign journey and an unknown one are one answer
---------------------------------------------------
`require_journey` filters on the caller's scope inside its statement, and the surface filters on the
same scope inside every statement it runs, so a journey belonging to another owner, a journey that
does not exist and a journey this owner does not hold produce the identical `NOT_FOUND` body, status
and headers for every body alike (D-06/T22). The same rule covers an attempt or a judgement: another
actor's record and an unknown one are indistinguishable, because no read here decides existence
before the scoped statement does.

Typed refusals, one renderer
----------------------------
Nothing here builds a failure body. `STALE_VERSION`, `IDEMPOTENCY_CONFLICT`, `NOT_FOUND`,
`INVALID_DOCUMENT`, `PAYLOAD_TOO_LARGE`, `UNSUPPORTED_MEDIA_TYPE`, `INVALID_MODEL_OUTPUT` and
`PROVIDER_UNAVAILABLE` are raised by the store, the engine and the surface as typed
`RolewardError`s, and the one central error mapper turns each code into its documented status,
retryability and correlation headers. A body that fails its model, a body over the cap and a wrong
declared media type are the same mapper's rows, so a route adds no second envelope and no failure
echoes a submitted value — including the submitted answer, which never appears in a refusal.

Success is never cached, and no content reaches telemetry
---------------------------------------------------------
An attempt, a judgement and a review are private preparation state, so every success carries
`Cache-Control: no-store`. The domain event each write emits after its commit names the closed
operation and the status only; the telemetry allowlist has no member for text, so no answer,
excerpt, rationale or record identifier can reach a telemetry record even by mistake.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import aclosing
from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import StringConstraints, ValidationError
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.api.assessment import (
    MAX_ASSESSMENT_BODY_BYTES,
    MAX_ATTEMPT_BODY_BYTES,
    MAX_REVIEW_BODY_BYTES,
    AssessmentSurface,
    AttemptAssessmentBody,
    AttemptAssessmentResult,
    AttemptFeedback,
    AttemptSubmissionBody,
    AttemptSubmissionResult,
    EvaluationReviewBody,
    EvaluationReviewFiling,
    application_assessment_surface,
)
from roleward.api.auth import application_engine
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.api.telemetry import TelemetryEvent, emit_domain_event
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import AttemptId, EvaluationId, JourneyId, RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import JourneyRecord, RecordStore
from roleward.engine.runtime.errors import ErrorDetails, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.operation_registry import (
    ASSESS_ATTEMPT,
    REVIEW_EVALUATION,
    SUBMIT_ATTEMPT,
)

#: Prefix every assessment route carries. The paths are a sub-resource of the journey rather than a
#: second `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag every assessment route shares in the OpenAPI document.
ROUTER_TAG: Final[str] = "assessment"

#: Media type the unsafe assessment routes must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Status a submission answers with, because it committed (or replayed) an immutable attempt.
SUBMITTED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Status an assessment answers with, because it committed a judgement.
ASSESSED_STATUS: Final[int] = status.HTTP_200_OK

#: Status a review answers with, because it committed or replayed a filing.
REVIEWED_STATUS: Final[int] = status.HTTP_200_OK

#: Safe message the unsafe routes carry when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "an assessment request must be submitted as application/json; the request declared another "
    "media type"
)

#: Safe message the submission route carries when the body is over its cap.
ATTEMPT_OVERSIZE_MESSAGE: Final[str] = (
    f"the attempt submission is larger than the {MAX_ATTEMPT_BODY_BYTES}-byte body limit; shorten "
    "it and submit again"
)

#: Safe message the assessment route carries when the body is over its cap.
ASSESSMENT_OVERSIZE_MESSAGE: Final[str] = (
    f"the assessment request is larger than the {MAX_ASSESSMENT_BODY_BYTES}-byte body limit; an "
    "assessment declares no member, so submit an empty JSON object"
)

#: Safe message the review route carries when the body is over its cap.
REVIEW_OVERSIZE_MESSAGE: Final[str] = (
    f"the review is larger than the {MAX_REVIEW_BODY_BYTES}-byte body limit; shorten the rationale "
    "and submit again"
)

#: Description of the 401 every assessment route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the three unsafe routes document.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 every assessment route documents.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, attempt or judgement with that identifier is visible to the caller. An identifier "
    "of another account or journey and an unknown identifier are answered identically."
)

#: Description of the 409 the three unsafe routes document.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The lesson, rubric or review version moved on from the version the request states, so the "
    "code "
    "is `STALE_VERSION` with both versions in its details, or the idempotency key already "
    "committed "
    "a different request; nothing was written either way."
)

#: Description of the 413 the three unsafe routes document.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)

#: Description of the 415 the three unsafe routes document.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)

#: Description of the 422 the three unsafe routes document.
REJECTED_WRITE_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the request contract, or the request cannot be "
    "applied to this attempt or knowledge state: an unknown member, a version that is not a "
    "positive "
    "integer, an unrecorded assistance level, an answer over the engine's ceiling or a review that "
    "disputes nothing. Nothing was written and the rejected value is never echoed."
)

#: Description of the 422 the feedback route documents.
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path does not satisfy the identifier grammar, or a stored record no longer decodes as its "
    "contract; no content is returned."
)

#: Description of the 502 the assessment route documents.
MODEL_OUTPUT_RESPONSE_DESCRIPTION: Final[str] = (
    "The assessor's proposal and its single permitted repair both failed validation against the "
    "frozen rubric, the stored response or the closed outcome vocabulary; no judgement was written."
)

#: Description of the 503 the assessment route documents.
PROVIDER_RESPONSE_DESCRIPTION: Final[str] = (
    "The model gateway could not answer within the pinned attempt; the attempt stays saved and a "
    "retry can assess it again."
)

#: One non-blank response string; every rendered operation name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

#: Request body the submission route publishes.
#:
#: The route reads its body by hand so scope resolves first, which means no body parameter exists
#: for FastAPI to describe. Declaring the same model's schema here keeps the published document
#: truthful and lets the mount card regenerate the client mechanically.
SUBMISSION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The answer and the exact lesson and rubric versions the learner saw. The replay key "
        "travels in the `Idempotency-Key` header, and no member names an owner, a journey, an "
        "attempt, a run or a replay key."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": AttemptSubmissionBody.model_json_schema()}},
}

#: Request body the assessment route publishes. It declares no member at all.
ASSESSMENT_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "An empty JSON object: the attempt is named by the path and the replay key by the "
        "`Idempotency-Key` header. The rubric and its version are read from the stored attempt, "
        "never supplied again."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": AttemptAssessmentBody.model_json_schema()}},
}

#: Request body the review route publishes.
REVIEW_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The closed review kind, one bounded rationale, the materiality claim and the review-note "
        "version the caller asserts. The judgement is named by the path and the replay key travels "
        "in the `Idempotency-Key` header; no member names an owner, a journey or a judgement."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": EvaluationReviewBody.model_json_schema()}},
}

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class AttemptSubmissionEnvelope(StrictModel):
    """Success envelope of one attempt submission.

    Attributes:
        operation: Registered operation that saved the attempt, `submit_attempt`.
        run_id: Operation run identifier of the attempt that committed the attempt, or of the
            original attempt on a replay.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The stored attempt, its derived provenance and whether this call replayed a commit.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AttemptSubmissionResult


class AttemptAssessmentEnvelope(StrictModel):
    """Success envelope of one assessment.

    Attributes:
        operation: Registered operation that judged the attempt, `assess_attempt`.
        run_id: Operation run identifier of the assessment, from the judgement's own provenance.
        status: Always `complete`.
        result: The committed judgement with its run.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AttemptAssessmentResult


class AttemptFeedbackEnvelope(StrictModel):
    """Success envelope of one feedback read.

    Attributes:
        status: Always `complete`.
        result: The stored attempt, the judgement that stands for it and every review filed against
            that judgement.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: AttemptFeedback


class EvaluationReviewEnvelope(StrictModel):
    """Success envelope of one filed review.

    Attributes:
        operation: Registered operation that recorded the review, `review_evaluation`.
        run_id: Operation run identifier of the filing, or of the original filing on a replay.
        status: Always `complete`.
        result: The committed review and the superseding judgement when an explicit resolution kept
            one.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: EvaluationReviewFiling


def assessment_record_store(
    engine: Annotated[Engine, Depends(application_engine)],
) -> RecordStore:
    """Provide the scope-filtered store the journey guard reads.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A store over that engine. Constructing it opens no connection, so a request refused for a
        missing session never creates a database file.
    """
    from roleward.adapters.persistence.sqlite.store import SqliteRecordStore  # noqa: PLC0415

    return SqliteRecordStore(engine)


def bound_journey(scope: Scope) -> JourneyId:
    """Return the journey a bound scope names.

    Args:
        scope: Scope built by `journey_scope`, which always binds a journey.

    Returns:
        The journey identifier.

    Raises:
        ValueError: If the scope carries no journey. That is a composition defect — every route
            here binds one — so it is not disguised as a learner outcome.
    """
    journey = scope.journey_id
    if journey is None:
        raise ValueError("an assessment route needs a journey-bound scope")
    return journey


def require_journey(store: RecordStore, scope: Scope) -> JourneyRecord:
    """Prove the journey exists in the caller's scope before a read or a write.

    Every route of the assessment, export and deletion routers guards the same way, so the three
    transports answer a foreign journey, an unknown one and one this owner does not hold with the
    identical failure instead of letting a body be parsed first. The statement filters on the
    caller's scope inside SQL, so this call is not an existence oracle.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Returns:
        The journey as the typed `journeys` read model reports it.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    return store.read_journey(scope, bound_journey(scope))


def _media_type(request: Request) -> str:
    """Return the request's declared media type, lowercased and without parameters.

    Args:
        request: Incoming request; only the `Content-Type` header is read and the body is untouched.

    Returns:
        The media type before any `;` parameter, lowercased, or an empty string when the header is
        absent, so a request without a declared type is refused as the wrong type.
    """
    return request.headers.get(CONTENT_TYPE_HEADER, "").split(";", 1)[0].strip().lower()


def _declared_length(request: Request) -> int | None:
    """Return the body size the client declared, when it declared a usable one.

    Args:
        request: Incoming request; only the `Content-Length` header is read.

    Returns:
        The declared size when it is a non-negative integer, otherwise `None`. A missing or
        unparsable value leaves the decision to the streaming cap, so a wrong declaration cannot
        widen the bound.
    """
    raw = request.headers.get(CONTENT_LENGTH_HEADER)
    if raw is None:
        return None
    try:
        declared = int(raw.strip())
    except ValueError:
        return None
    return declared if declared >= 0 else None


async def _bounded_body(request: Request, limit: int) -> bytes | None:
    """Read a request body, refusing to read past a byte cap.

    Args:
        request: Request whose body is read once. It declares no body parameter, so this is the only
            read and it happens after the session, the CSRF check and the journey's ownership were
            resolved.
        limit: Largest body the caller will accept, in bytes.

    Returns:
        The body, or `None` when the declared or the streamed size exceeded `limit`. On a refusal
        the stream is closed, so no further chunk is read and nothing partial reaches the surface.
    """
    declared = _declared_length(request)
    if declared is not None and declared > limit:
        return None
    chunks: list[bytes] = []
    total = 0
    # `aclosing` closes the receive stream on the early return, so a refused oversize body is not
    # drained chunk by chunk only to be discarded.
    async with aclosing(request.stream()) as stream:
        async for chunk in stream:
            total += len(chunk)
            if total > limit:
                return None
            chunks.append(chunk)
    return b"".join(chunks)


async def read_json_body(request: Request, *, limit: int, oversize_message: str) -> bytes:
    """Read one bounded JSON body, refusing another declared type or an oversize one.

    The assessment, export and deletion write routes state this gate once: the media type is
    checked before a byte is read, the stream is capped while it is read, and neither refusal parses
    anything. It runs only after the session, the CSRF check and the journey's ownership resolved,
    which is what keeps a foreign journey from learning anything about its body.

    Args:
        request: Request whose body is read once and never logged or echoed.
        limit: Largest body this route accepts, in bytes.
        oversize_message: Safe sentence the refusal carries, naming the ceiling but not the bytes.

    Returns:
        The body bytes, still untrusted; the caller validates them against its own model.

    Raises:
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) when the request declares another media
            type, or `PAYLOAD_TOO_LARGE` (413) when the declared or streamed size exceeds the cap.
            Nothing was parsed in either case.
    """
    if _media_type(request) != JSON_MEDIA_TYPE:
        raise ValidationFailure(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            MEDIA_TYPE_MESSAGE,
            details={"field": "content_type"},
        )
    body = await _bounded_body(request, limit)
    if body is None:
        raise ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            oversize_message,
            details={"field": "body", "limit": limit},
        )
    return body


def validate_body[ModelT: StrictModel](body: bytes, model: type[ModelT]) -> ModelT:
    """Validate one bounded body into its strict request document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.
        model: The closed request model this route declares.

    Returns:
        The validated request document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not match
            the model. The details carry the rejected field's name when it is identifier-shaped and
            never the submitted value, so a submitted answer cannot travel in a failure.
    """
    try:
        return model.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=rejected_field(error),
        ) from error


def rejected_field(error: ValidationError) -> ErrorDetails | None:
    """Reduce a body-validation failure to one allowlisted `field` detail.

    Args:
        error: Rejection of the body a route parsed.

    Returns:
        A one-entry mapping naming the rejected location when it is identifier-shaped, otherwise
        `None` so an unknown key is dropped rather than echoed. Pydantic's own message embeds the
        submitted value, so it is never used.
    """
    failures = error.errors()
    if not failures:
        return None
    entry = cast("Mapping[str, object]", failures[0])
    candidate = entry.get("loc")
    if not isinstance(candidate, Sequence) or isinstance(candidate, str):
        return None
    location = cast("Sequence[object]", candidate)
    text = ".".join(str(part) for part in location)
    if not text or not SAFE_FIELD_PATTERN.fullmatch(text):
        return None
    return {"field": text}


@router.post(
    "/{journey_id}/attempts",
    response_model=AttemptSubmissionEnvelope,
    status_code=SUBMITTED_STATUS,
    operation_id="submitJourneyAttempt",
    summary="Save one immutable attempt",
    description=(
        "Save the learner's work as one immutable attempt against the exact lesson and rubric "
        "versions they saw, with its assistance classification and its one-based ordinal. The "
        "answer is stored as data and never executed, fetched or sent to a shell; pasted code is "
        "reviewed statically and a link stays an unassessed artefact. A repeated request with the "
        "same Idempotency-Key returns the attempt the first attempt committed, so a retry writes "
        "no "
        "second record; the same key with a different answer is a conflict. A lesson or rubric "
        "version that moved on is refused as stale, with both versions and nothing written."
    ),
    openapi_extra={"requestBody": SUBMISSION_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
    },
)
async def submit_journey_attempt(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(assessment_record_store)],
    surface: Annotated[AssessmentSurface, Depends(application_assessment_surface)],
) -> AttemptSubmissionEnvelope:
    """Save one attempt for the authenticated owner's journey.

    The journey is proved first, then the body is read here — one bounded chunk at a time — and
    validated, and only then is the assessment surface called, on the threadpool, because a
    submission opens a write transaction.

    Args:
        request: Request whose body is read once, bounded and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the submission replayable. It is taken
            only from the header, so the body cannot choose the key a retry is compared with.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed assessment surface this application serves.

    Returns:
        The success envelope naming the run, the stored attempt and its provenance, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey, the activity, the session or the current
            lesson is not visible in the caller's scope, identical to an unknown identifier.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) for another declared type,
            `PAYLOAD_TOO_LARGE` (413) past the cap — both before the body is parsed — or
            `INVALID_DOCUMENT` (422) for a body that does not satisfy the model, an unrecorded
            assistance level or an answer over the engine's ceiling. Nothing is written in any of
            those cases.
        ConflictFailure: `STALE_VERSION` (409) when the lesson or rubric moved on from the stated
            version, with both versions, or `IDEMPOTENCY_CONFLICT` (409) when the key already
            committed a different submission.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    # Ownership first: a foreign or unknown journey is one NOT_FOUND for every body alike, and no
    # byte of the request is decoded for it.
    require_journey(store, scope)
    submission = validate_body(
        await read_json_body(
            request, limit=MAX_ATTEMPT_BODY_BYTES, oversize_message=ATTEMPT_OVERSIZE_MESSAGE
        ),
        AttemptSubmissionBody,
    )
    # A submission commits an immutable record; the threadpool keeps the loop serving.
    result = await run_in_threadpool(
        surface.submit_attempt, scope, replay_key=idempotency_key, submission=submission
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    emit_domain_event(
        request,
        TelemetryEvent.ATTEMPT_SUBMITTED,
        status_code=SUBMITTED_STATUS,
        replayed=result.replayed,
        operation=SUBMIT_ATTEMPT,
    )
    return AttemptSubmissionEnvelope(operation=SUBMIT_ATTEMPT, run_id=result.run_id, result=result)


@router.post(
    "/{journey_id}/attempts/{attempt_id}/assessment",
    response_model=AttemptAssessmentEnvelope,
    status_code=ASSESSED_STATUS,
    operation_id="assessJourneyAttempt",
    summary="Judge one saved attempt",
    description=(
        "Judge the stored attempt against the frozen rubric and lesson version it names, checking "
        "exactly one result per criterion, known criterion identifiers, the closed outcome "
        "vocabulary, an excerpt that is the exact response slice and observations that name only "
        "the activity's targets. The aggregate is computed by the runtime from the criterion "
        "results, never asserted by the model. The assessor sees the attempt, the rubric and the "
        "passages that lesson cites, never the tutor's suggestion or unrelated profile details. A "
        "repeated request with the same Idempotency-Key replays the committed judgement."
    ),
    openapi_extra={"requestBody": ASSESSMENT_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
        502: {"model": FailureEnvelope, "description": MODEL_OUTPUT_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": PROVIDER_RESPONSE_DESCRIPTION},
    },
)
async def assess_journey_attempt(
    attempt_id: AttemptId,
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(assessment_record_store)],
    surface: Annotated[AssessmentSurface, Depends(application_assessment_surface)],
) -> AttemptAssessmentEnvelope:
    """Judge one stored attempt inside the caller's owner and journey.

    Args:
        attempt_id: Attempt to judge, from the path, validated as an `attempt:<uuid7>` value.
        request: Request whose body is read once and bounded; it declares no member.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the assessment replayable.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed assessment surface this application serves.

    Returns:
        The success envelope with the committed judgement, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the attempt or a record it pins is not visible in
            the scope, identical to an unknown identifier.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a request that does not satisfy the contract. Nothing is
            judged in any of those cases.
        ConflictFailure: `STALE_VERSION` (409) when the rubric moved under the answered attempt.
        ProviderFailure: `INVALID_MODEL_OUTPUT` (502) or `PROVIDER_UNAVAILABLE` (503) when the
            gateway refused the proposal and its repair; nothing is written.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    require_journey(store, scope)
    # The body declares no member, but it is still read and bounded: an assessment request carries
    # the attempt in the path and the key in the header, and an unexpected document is refused.
    validate_body(
        await read_json_body(
            request, limit=MAX_ASSESSMENT_BODY_BYTES, oversize_message=ASSESSMENT_OVERSIZE_MESSAGE
        ),
        AttemptAssessmentBody,
    )
    # The assessor calls the model gateway and commits; the threadpool keeps the loop serving.
    result = await run_in_threadpool(
        surface.assess_attempt, scope, attempt_id=attempt_id, replay_key=idempotency_key
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    emit_domain_event(
        request,
        TelemetryEvent.ATTEMPT_ASSESSED,
        status_code=ASSESSED_STATUS,
        operation=ASSESS_ATTEMPT,
    )
    return AttemptAssessmentEnvelope(operation=ASSESS_ATTEMPT, run_id=result.run_id, result=result)


@router.get(
    "/{journey_id}/attempts/{attempt_id}/feedback",
    response_model=AttemptFeedbackEnvelope,
    operation_id="readJourneyAttemptFeedback",
    summary="Read an attempt with its feedback",
    description=(
        "Read the stored attempt with the judgement and reviews that stand for it. The attempt is "
        "included because the feedback points at exact excerpts of the learner's own text; the "
        "judgement carries its criterion results, its runtime-computed aggregate, its feedback "
        "paragraph and its provenance, and it is absent while the attempt has not been judged. "
        "Every dispute or correction filed against that judgement is listed with its own rationale "
        "and materiality, and the original judgement stays readable because IDD §5.2 preserves it. "
        "An attempt of another account, of another journey and an unknown identifier are answered "
        "identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_attempt_feedback(
    attempt_id: AttemptId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(assessment_record_store)],
    surface: Annotated[AssessmentSurface, Depends(application_assessment_surface)],
) -> AttemptFeedbackEnvelope:
    """Read one attempt's feedback inside the caller's owner and journey.

    The journey is proved through its scope-filtered projection before the surface is asked, the
    same guard the three write routes use, so a journey of another owner is refused without
    reaching the surface and without disclosing which attempt identifier the caller guessed.

    Args:
        attempt_id: Attempt to read, from the path, validated as an `attempt:<uuid7>` value.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed assessment surface this application serves.

    Returns:
        The success envelope with the attempt, its judgement and its reviews, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the attempt is not visible in this
            owner and journey, identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored record no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    require_journey(store, scope)
    result = surface.feedback(scope, attempt_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return AttemptFeedbackEnvelope(result=result)


@router.post(
    "/{journey_id}/evaluations/{evaluation_id}/reviews",
    response_model=EvaluationReviewEnvelope,
    status_code=REVIEWED_STATUS,
    operation_id="reviewJourneyEvaluation",
    summary="Dispute or correct one judgement",
    description=(
        "Record the learner's dispute or correction of one judgement. The original attempt and "
        "judgement are kept: a review is a second record beside them, and a material review adds a "
        "contradicting evidence record per judged objective so the affected projection goes to "
        "review rather than being silently upgraded or erased. The expected review-note version is "
        "asserted in the body: a review already filed for this judgement and kind is returned when "
        "this request repeats it and is refused as stale when it does not. IDD §5.2 forbids a "
        "dispute "
        "from erasing the judgement it challenges."
    ),
    openapi_extra={"requestBody": REVIEW_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
    },
)
async def review_journey_evaluation(
    evaluation_id: EvaluationId,
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(assessment_record_store)],
    surface: Annotated[AssessmentSurface, Depends(application_assessment_surface)],
) -> EvaluationReviewEnvelope:
    """File one dispute or correction inside the caller's owner and journey.

    Args:
        evaluation_id: Judgement under review, from the path, validated as an
            `evaluation:<uuid7>` value.
        request: Request whose body is read once, bounded and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the review replayable.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed assessment surface this application serves.

    Returns:
        The success envelope with the committed review, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the judgement or the attempt it judged is not visible
            in the scope, identical to an unknown identifier.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a request that does not satisfy the contract. Nothing is
            recorded in any of those cases.
        ConflictFailure: `STALE_VERSION` (409) when a review of this judgement and kind is already
            filed with a different version or a different request; nothing is overwritten.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    require_journey(store, scope)
    review = validate_body(
        await read_json_body(
            request, limit=MAX_REVIEW_BODY_BYTES, oversize_message=REVIEW_OVERSIZE_MESSAGE
        ),
        EvaluationReviewBody,
    )
    # A filing writes the review note — and the material contradictions — in one commit.
    result = await run_in_threadpool(
        surface.review_evaluation,
        scope,
        evaluation_id=evaluation_id,
        replay_key=idempotency_key,
        review=review,
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    emit_domain_event(
        request,
        TelemetryEvent.EVALUATION_REVIEWED,
        status_code=REVIEWED_STATUS,
        replayed=result.replayed,
        operation=REVIEW_EVALUATION,
    )
    return EvaluationReviewEnvelope(
        operation=REVIEW_EVALUATION, run_id=result.run_id, result=result
    )


__all__ = [
    "AttemptAssessmentEnvelope",
    "AttemptFeedbackEnvelope",
    "AttemptSubmissionEnvelope",
    "EvaluationReviewEnvelope",
    "require_journey",
    "rejected_field",
    "router",
    "validate_body",
    "read_json_body",
]
