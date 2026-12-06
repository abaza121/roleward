"""Lesson, session, exposure and tutor routes.

Six paths: two under `/api/v1/journeys`, two under `/api/v1/sessions` and two under
`/api/v1/operations`:

* **`POST /api/v1/journeys/{journey_id}/activities/{activity_id}/lessons`** materialises or replays
  one frozen lesson version from one exact pack version. A later pack or objective revision creates
  a new lesson version and cannot change a prior attempt's references.
* **`POST /api/v1/journeys/{journey_id}/sessions`** starts or resumes the session of one activity.
  A finished session is not resumed; a complete-but-unrendered turn is returned to be rendered
  again; a stale lesson version is reported rather than silently replaced.
* **`POST /api/v1/sessions/{session_id}/exposures`** records one completed reading, viewed hint or
  viewed direct solution. Exposure never grades and never mints evidence; it records at most the
  assistance the next attempt must carry.
* **`POST /api/v1/sessions/{session_id}/turns`** accepts one learner turn and returns the
  operation handle its stream and its polling fallback are read from. The retrieval manifest and the
  bounded context are prepared before the handle is returned; the model call starts when the stream
  is consumed.
* **`GET /api/v1/operations/{run_id}/events`** is the SSE stream: zero or more provisional
  `text_delta` frames and exactly one terminal `completed` frame, or one terminal typed `error`
  frame. A dropped connection closes the stream, retains the collected text as an interrupted draft
  and commits no turn.
* **`GET /api/v1/operations/{run_id}`** is the polling fallback: it reports the same operation's
  closed state and, once complete, the same committed turn the stream emitted.

Mounted by `create_app`
-----------------------
The mount card (X.10) includes this router unconditionally and publishes the `SessionSurface` every
route resolves under `SESSION_SURFACE_ATTRIBUTE`, so every path below is served in every environment
and appears in the committed `openapi.json`. The acceptance suite still drives this router on a
minimal authenticated application, so one transport rule is provable without the whole composition.

Scope and CSRF are resolved before a byte of the body is read
------------------------------------------------------------
The two journey routes depend on `journey_scope`, which reads the authenticated principal from the
session cookie — and, for an unsafe method, checks `X-CSRF-Token` — through H1's dependency and then
binds the path's journey to that owner. The three session-only routes depend on `session_scope`,
which resolves the path's `session:<uuid7>` identifier to the journey-scoped `Scope` the stored
session belongs to, also through H1's principal dependency and therefore also after the CSRF check.
That resolution happens before the handler runs, so another owner's session, another journey's
session and an unknown identifier are refused identically and a malformed body is never decoded for
them.

No route declares a body parameter. FastAPI reads and decodes a declared body *before* it solves the
dependencies, which would make a malformed body a `422` for a caller with no session; reading the
body by hand inside the handler reverses that. Every unsafe handler therefore proves the journey or
the session's scope and validates the `Idempotency-Key` header's presence before it reads one byte
of the request, and only then applies the media-type, byte and model gates. The one sync write that
needs no replay key is the lesson: its idempotency is the identical pin set, so a retried
materialisation returns the stored version rather than minting a second one.

A foreign session and an unknown one are one answer
---------------------------------------------------
`SessionSurface.session_scope` reads the session through the owner-scoped store, and every write
proves the same scope again inside the statement it commits. A session or run belonging to another
owner, to another journey, or to no stored record therefore produces the identical `NOT_FOUND` body,
status and headers. The run read applies the same rule: a client cannot address a tutor turn of
another account by guessing its `run:<uuid7>`.

Bounded bodies
--------------
A lesson, session-start or exposure body is capped at `MAX_SESSION_BODY_BYTES`; a tutor-turn start
at `MAX_TURN_BODY_BYTES`, which covers the engine's 20,000-character message ceiling plus JSON
escaping. The cap is enforced while streaming and by a `Content-Length` pre-check, so an oversize
request is refused without reading a further byte. The refusal is the shared `PAYLOAD_TOO_LARGE`
(413) or `UNSUPPORTED_MEDIA_TYPE` (415) code, rendered by the central mapper; the route keeps no
envelope of its own.

One operation, two readers
--------------------------
The write route returns a handle and never iterates the stream, so no generation is spent before a
client opens the SSE path. The SSE route asks the surface for the same addressed operation and
consumes its single iterator; the polling route asks for the same operation and reads the state the
surface recorded. The operation is addressable after its stream ends, which is what lets a poller
retrieve the committed turn after reconnecting. The terminal `completed` frame and the polling
document carry the same `TutorTurn` value produced by the runtime's validated result, so the two
readers cannot drift.

The stream publishes the frames it writes
-----------------------------------------
The `text/event-stream` response documents its body as the `TutorTurnStreamFrame` union of the
three frame documents the generator already emits — `text_delta`, `completed` and `error` — so a
generated client can switch on `event` without hand-writing a type. Publishing the union changes
no byte: the response class, the `media_type`, the headers and the frame text are exactly what the
route wrote before, and the route still returns its own `StreamingResponse`.

A disconnect is an interrupted draft
-----------------------------------------------
The SSE response is a `StreamingResponse`, and its generator's `finally` calls
`TutorTurnOperation.close` whenever the response is closed — by a client disconnect, a proxy
timeout or an early consumer close. `close` is the runtime's documented dropped-connection call:
it stops the provider stream, stores the collected text as an interrupted `SessionDraft` and commits
no tutor turn. The polling fallback then reports `interrupted` with that draft and no turn, which is
the observable difference between a cut stream and a completed answer.

Typed refusals, one renderer
----------------------------
Every refusal before a response starts is a typed `RolewardError` rendered by
`roleward.api.errors`; no route builds a failure body, echoes a submitted message, returns provider
text or publishes a stack trace. A refusal raised while the SSE response already started is rendered
as the one terminal `error` frame carrying the typed code and the raising site's safe message, and
the connection is closed. `INTERNAL` remains the only unhandled case, and it is logged server-side
without the request body and answered with the generic message.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import aclosing
from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Path, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.auth import application_engine, principal_scope
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.api.sessions import (
    MAX_SESSION_BODY_BYTES,
    MAX_TURN_BODY_BYTES,
    MISSING_SESSION_SURFACE_MESSAGE,
    SESSION_SURFACE_ATTRIBUTE,
    ExposureRecordBody,
    ExposureResult,
    LessonMaterialisationBody,
    LessonMaterialisationResult,
    SessionStartBody,
    SessionStartResult,
    SessionSurface,
    TurnStartBody,
    TutorCompletedFrame,
    TutorContextDocument,
    TutorFailureFrame,
    TutorOperationDocument,
    TutorTextDeltaFrame,
    TutorTurnAccepted,
    TutorTurnOperation,
    TutorTurnStreamFrame,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import ActivityId, JourneyId, RunId, SessionId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.model_gateway import TutorTextDelta
from roleward.engine.ports.store import JourneyRecord, RecordStore
from roleward.engine.runtime.errors import ErrorDetails, RolewardError, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.tutor import TutorContextReport, TutorTurnCommitted, TutorTurnEvent

#: Prefix every journal-style session path carries.
JOURNEY_PREFIX: Final[str] = "/api/v1/journeys"

#: Prefix every session-only path carries.
SESSION_PREFIX: Final[str] = "/api/v1/sessions"

#: Prefix every operation read carries.
OPERATION_PREFIX: Final[str] = "/api/v1/operations"

#: Tag every session route shares in the OpenAPI document.
ROUTER_TAG: Final[str] = "sessions"

#: Media type every JSON session route must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: SSE media type the stream route serves.
SSE_MEDIA_TYPE: Final[str] = "text/event-stream"

#: Name of the provisional SSE event.
SSE_TEXT_DELTA_EVENT: Final[str] = "text_delta"

#: Name of the one validated terminal SSE event.
SSE_COMPLETED_EVENT: Final[str] = "completed"

#: Name of the terminal typed SSE event of a refused stream.
SSE_ERROR_EVENT: Final[str] = "error"

#: Header a buffering proxy honours, so SSE frames are not held back.
NO_BUFFER_HEADER: Final[str] = "X-Accel-Buffering"

#: Value of that header.
NO_BUFFER: Final[str] = "no"

#: Status a materialised lesson answers with, because it committed a version (or replayed one).
LESSON_STATUS: Final[int] = status.HTTP_201_CREATED

#: Status a recorded exposure answers with, because it appended an event.
EXPOSURE_STATUS: Final[int] = status.HTTP_201_CREATED

#: Status an accepted tutor turn answers with, because the stream is pending.
TURN_ACCEPTED_STATUS: Final[int] = status.HTTP_202_ACCEPTED

#: Safe message the JSON routes carry when the request declared another media type.
JSON_MEDIA_TYPE_MESSAGE: Final[str] = (
    "a session request must be submitted as application/json; the request declared another "
    "media type"
)

#: Safe message the lesson route carries when the body is over its cap.
LESSON_OVERSIZE_MESSAGE: Final[str] = (
    f"the lesson request is larger than the {MAX_SESSION_BODY_BYTES}-byte body limit"
)

#: Safe message the session-start route carries when the body is over its cap.
SESSION_OVERSIZE_MESSAGE: Final[str] = (
    f"the session request is larger than the {MAX_SESSION_BODY_BYTES}-byte body limit"
)

#: Safe message the exposure route carries when the body is over its cap.
EXPOSURE_OVERSIZE_MESSAGE: Final[str] = (
    f"the exposure is larger than the {MAX_SESSION_BODY_BYTES}-byte body limit"
)

#: Safe message the tutor-turn route carries when the body is over its cap.
TURN_OVERSIZE_MESSAGE: Final[str] = (
    f"the tutor turn is larger than the {MAX_TURN_BODY_BYTES}-byte body limit"
)

UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, activity, session, lesson, pack or run with that identifier is visible to the "
    "caller. An identifier of another account or journey and an unknown identifier are answered "
    "identically."
)
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The session or lesson moved on from the version the request states, so the code is "
    "`STALE_VERSION` with both versions in its details, or a key already committed a different "
    "request; nothing was written either way."
)
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)
REJECTED_WRITE_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the request contract, or the request cannot be "
    "applied to this session. An unknown member, a duplicate reference, an over-bound message and "
    "an objective the lesson does not teach are refused here. Nothing was written and the rejected "
    "value is never echoed."
)
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path does not satisfy the identifier grammar, or a stored lesson, session, operation or "
    "turn no longer decodes; no content is returned."
)
POLICY_RESPONSE_DESCRIPTION: Final[str] = (
    "The pack cannot support a lesson without explicit limited-mode acceptance, or the session is "
    "complete and accepts no further turn; nothing was written."
)
BUDGET_RESPONSE_DESCRIPTION: Final[str] = (
    "The pinned turn budget cannot hold the mandatory context without dropping contradicted "
    "evidence or a required record, so the run was refused before any model call."
)
MODEL_OUTPUT_RESPONSE_DESCRIPTION: Final[str] = (
    "The tutor's proposal and its single permitted repair both failed validation, so no turn was "
    "committed and the typed `INVALID_MODEL_OUTPUT` code stays readable."
)
PROVIDER_RESPONSE_DESCRIPTION: Final[str] = (
    "The model gateway could not answer within the pinned attempt; nothing was committed."
)

router = APIRouter(tags=[ROUTER_TAG])


class LessonEnvelope(StrictModel):
    """Success envelope of one lesson materialisation.

    Attributes:
        operation: Registered operation that produced the lesson, `materialise_lesson`.
        status: Always `complete`.
        result: The frozen lesson with its pins and generation provenance.
    """

    operation: Literal["materialise_lesson"] = "materialise_lesson"
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: LessonMaterialisationResult


class SessionEnvelope(StrictModel):
    """Success envelope of one session start or resume.

    Attributes:
        operation: Registered operation that produced the session, `start_session`.
        status: Always `complete`.
        result: The session, its lesson, rubric, draft and last completed turn.
    """

    operation: Literal["start_session"] = "start_session"
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: SessionStartResult


class ExposureEnvelope(StrictModel):
    """Success envelope of one recorded exposure.

    Attributes:
        operation: Registered operation that appended the event, `record_exposure`.
        status: Always `complete`.
        result: The event and the assistance the next attempt must carry.
    """

    operation: Literal["record_exposure"] = "record_exposure"
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: ExposureResult


class TurnAcceptedEnvelope(StrictModel):
    """Success envelope of one accepted tutor turn.

    Attributes:
        status: Always `complete`; the operation's own state is `result.state` (`running`).
        result: The operation handle the SSE and polling routes address.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: TutorTurnAccepted


class TurnOperationEnvelope(StrictModel):
    """Success envelope of one tutor-operation poll.

    Attributes:
        status: Always `complete`; the operation's own state is `result.state`.
        result: The operation's closed state and the turn, draft or refusal it holds.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: TutorOperationDocument


#: Request body the lesson route publishes.
LESSON_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The exact pack version the lesson must pin and whether the learner explicitly accepted a "
        "limited pack. No member names an owner, a journey, an activity, a lesson version or a "
        "model instruction."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": LessonMaterialisationBody.model_json_schema()}},
}

#: Request body the session-start route publishes.
SESSION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The activity, exact lesson version and pack version the session starts on. No member "
        "names an owner or a journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": SessionStartBody.model_json_schema()}},
}

#: Request body the exposure route publishes.
EXPOSURE_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The exact lesson version and objective the learner saw, the closed exposure kind and the "
        "source and resource references involved. The replay key travels in the `Idempotency-Key` "
        "header."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": ExposureRecordBody.model_json_schema()}},
}

#: Request body the tutor-turn route publishes.
TURN_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The turn index the learner expects, the message and the assistance requested. The replay "
        "key travels in the `Idempotency-Key` header, and no member carries an answer, a citation "
        "or a manifest."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": TurnStartBody.model_json_schema()}},
}

#: The 200 SSE response the stream route documents; its body is a sequence of named frames.
#:
#: The schema is the published union of the three frame documents the generator already writes
#: (`text_delta`, `completed`, `error`), so a client can type a provisional delta and both terminal
#: frames from the contract instead of hand-writing them. The wire bytes are unchanged: each frame's
#: `data` line is one JSON document of this union, exactly as before.
SSE_RESPONSE: Final[dict[str, object]] = {
    "description": (
        "Provisional `text_delta` frames followed by exactly one terminal `completed` frame, or "
        "one terminal typed `error` frame. Each frame's data is one JSON document of the published "
        "`TutorTurnStreamFrame` union."
    ),
    "content": {
        SSE_MEDIA_TYPE: {
            "schema": {"$ref": f"#/components/schemas/{TutorTurnStreamFrame.__name__}"}
        }
    },
}


def session_record_store(engine: Annotated[Engine, Depends(application_engine)]) -> RecordStore:
    """Provide the scope-filtered store the journey guard reads.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A store over that engine. Constructing it opens no connection, so a request refused for a
        missing session never creates a database file.
    """
    return SqliteRecordStore(engine)


def application_session_surface(request: Request) -> SessionSurface:
    """Return the session surface the application holds.

    Args:
        request: Request being handled. The mount card sets the surface on `app.state`.

    Returns:
        The composed surface.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by
            an application that did not compose it. That is a defect, reported as `INTERNAL` rather
            than as an empty session.
    """
    surface = getattr(request.app.state, SESSION_SURFACE_ATTRIBUTE, None)
    if surface is None or not isinstance(surface, SessionSurface):
        raise RuntimeError(MISSING_SESSION_SURFACE_MESSAGE)
    return surface


def session_scope(
    request: Request,
    scope: Annotated[Scope, Depends(principal_scope)],
    session_id: Annotated[SessionId, Path()],
) -> Scope:
    """Resolve one session identifier to the journey scope it belongs to.

    This is the scope-first dependency of the three session-only routes. It runs after H1's
    principal dependency, which has already checked the CSRF token of an unsafe method, and it asks
    the surface for the journey the stored session belongs to. It therefore runs before any request
    body is read.

    Args:
        request: Request being handled; the surface and its stored read are resolved from it.
        scope: Owner-scoped authorisation derived from the session cookie.
        session_id: `session:<uuid7>` identifier named by the path.

    Returns:
        `Scope(owner_id=<session owner>, journey_id=<session journey>)`.

    Raises:
        PermissionFailure: `UNAUTHENTICATED` (401) or `ACCESS_DENIED` (403), raised by H1.
        NotFoundFailure: `NOT_FOUND` (404) if the session is not visible in the caller's scope,
            identical to an unknown identifier.
        InvalidDocumentFailure: If the stored row is not a session record or no longer decodes.
    """
    return application_session_surface(request).session_scope(scope, session_id)


def _bound_journey(scope: Scope) -> JourneyId:
    """Return the journey a bound scope names.

    Args:
        scope: Scope built by `journey_scope`, which always binds a journey.

    Returns:
        The journey identifier.

    Raises:
        ValueError: If the scope carries no journey. That is a composition defect — the journey
            routes bind one — so it is not disguised as a learner outcome.
    """
    journey = scope.journey_id
    if journey is None:
        raise ValueError("a session route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> JourneyRecord:
    """Prove the journey exists in the caller's scope before a read or write.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Returns:
        The journey projection row the store read.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
            The guard runs before the body is read.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    return store.read_journey(scope, _bound_journey(scope))


def _media_type(request: Request) -> str:
    """Return the request's declared media type, lowercased and without parameters.

    Args:
        request: Incoming request; only the `Content-Type` header is read and the body is untouched.

    Returns:
        The media type before any `;` parameter, lowercased, or an empty string when absent.
    """
    return request.headers.get(CONTENT_TYPE_HEADER, "").split(";", 1)[0].strip().lower()


def _declared_length(request: Request) -> int | None:
    """Return the body size the client declared, when it declared a usable one.

    Args:
        request: Incoming request; only the `Content-Length` header is read.

    Returns:
        The declared size when it is a non-negative integer, otherwise `None`, so a missing or
        unparsable value leaves the decision to the streaming cap and cannot widen it.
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
        request: Request whose body is read once, after the session's or journey's scope resolved.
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


async def _read_json_body(request: Request, *, limit: int, oversize_message: str) -> bytes:
    """Read one bounded JSON body, refusing another declared type or an oversize one.

    Args:
        request: Request whose body is read once and never logged or echoed.
        limit: Largest body this route accepts, in bytes.
        oversize_message: Safe text naming the cap when the body is too large.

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
            JSON_MEDIA_TYPE_MESSAGE,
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


def _rejected_field(error: ValidationError) -> ErrorDetails | None:
    """Reduce a body-validation failure to one allowlisted `field` detail.

    Args:
        error: Rejection of the body this route parsed.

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


def _invalid_body(error: ValidationError) -> ValidationFailure:
    """Build the typed refusal of one body that does not satisfy its model.

    Args:
        error: Pydantic's rejection of the parsed body.

    Returns:
        `INVALID_DOCUMENT` with at most one identifier-shaped field detail.
    """
    return ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        INVALID_REQUEST_MESSAGE,
        details=_rejected_field(error),
    )


def _lesson_body(body: bytes) -> LessonMaterialisationBody:
    """Validate one bounded lesson-materialisation body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated lesson request.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return LessonMaterialisationBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _session_body(body: bytes) -> SessionStartBody:
    """Validate one bounded session-start body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated session start.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return SessionStartBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _exposure_body(body: bytes) -> ExposureRecordBody:
    """Validate one bounded exposure body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated exposure request.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return ExposureRecordBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _turn_body(body: bytes) -> TurnStartBody:
    """Validate one bounded tutor-turn body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated turn start.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return TurnStartBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _context_document(report: TutorContextReport) -> TutorContextDocument:
    """Render one bounded-context report as the metadata-only wire document.

    Args:
        report: The runtime's report of what the turn's context spent and dropped.

    Returns:
        The same figures and closed reasons, with identifiers rendered as their string values.
    """
    return TutorContextDocument(
        input_tokens=report.input_tokens,
        budget_tokens=report.budget_tokens,
        passage_tokens=report.passage_tokens,
        evidence_tokens=report.evidence_tokens,
        recent_turn_tokens=report.recent_turn_tokens,
        limited=report.limited,
        lesson_body_included=report.lesson_body_included,
        dropped_turn_indexes=report.dropped_turn_indexes,
        dropped_evidence_ids=tuple(str(identifier) for identifier in report.dropped_evidence_ids),
        dropped_observation_ids=tuple(
            str(identifier) for identifier in report.dropped_observation_ids
        ),
        omission_statements=report.omission_statements,
    )


def _operation_document(operation: TutorTurnOperation) -> TutorOperationDocument:
    """Render one addressed operation as the polling document.

    Args:
        operation: The operation the surface resolved for this scope.

    Returns:
        Its closed state and the one branch — turn, draft or typed refusal — that state carries.
    """
    committed = operation.committed
    failure = operation.failure
    return TutorOperationDocument(
        run_id=operation.run_id,
        session_id=operation.session_id,
        state=operation.state,
        turn=None if committed is None else committed.turn,
        replayed=False if committed is None else committed.replayed,
        draft=operation.draft,
        error_code=None if failure is None else failure.code,
        context=(
            None
            if committed is None or committed.context is None
            else _context_document(committed.context)
        ),
        repairs=None if committed is None else committed.repairs,
    )


def _frame(document: StrictModel, event: str) -> str:
    """Render one model as an SSE frame.

    Args:
        document: The frame document; it serialises to one JSON object.
        event: Closed event name the `event:` line carries.

    Returns:
        The frame text, with a blank line terminator so a consumer can split it.
    """
    return f"event: {event}\ndata: {document.model_dump_json()}\n\n"


def _next_event(iterator: Iterator[TutorTurnEvent]) -> TutorTurnEvent | None:
    """Return the next stream event, or `None` when the iterator finished.

    Args:
        iterator: The operation's event iterator.

    Returns:
        The next event, or `None` at exhaustion. This runs in the threadpool because the runtime
        stream is synchronous and its model call may block.
    """
    return next(iterator, None)


def _completed_frame(committed: TutorTurnCommitted) -> TutorCompletedFrame:
    """Render one terminal validated result as its SSE frame document.

    Args:
        committed: The runtime's committed turn and its context report.

    Returns:
        The terminal frame, with the context report as its wire document and no provider text.
    """
    return TutorCompletedFrame(
        turn=committed.turn,
        replayed=committed.replayed,
        context=None if committed.context is None else _context_document(committed.context),
        repairs=committed.repairs,
    )


async def _event_stream(operation: TutorTurnOperation) -> AsyncIterator[str]:
    """Consume one operation's stream and re-emit its events as SSE frames.

    The iterator is consumed in the threadpool because the runtime's stream is synchronous. A
    terminal committed result ends the loop immediately, so exactly one `completed` frame is ever
    emitted even if an implementation yields a value after it. A typed refusal raised by the stream
    becomes one terminal `error` frame. The `finally` block calls `operation.close`, which is what a
    dropped connection does: the collected text becomes an interrupted draft and no turn exists.

    Args:
        operation: The operation the surface resolved for this request.

    Yields:
        One frame per provisional delta and one terminal frame.
    """
    try:
        iterator = iter(operation.events())
        while True:
            event = await run_in_threadpool(_next_event, iterator)
            if event is None:
                return
            if isinstance(event, TutorTextDelta):
                yield _frame(
                    TutorTextDeltaFrame(ordinal=event.ordinal, text=event.text),
                    SSE_TEXT_DELTA_EVENT,
                )
                continue
            yield _frame(_completed_frame(event), SSE_COMPLETED_EVENT)
            return
    except RolewardError as error:
        yield _frame(TutorFailureFrame(code=error.code, message=error.message), SSE_ERROR_EVENT)
    finally:
        operation.close()


@router.post(
    f"{JOURNEY_PREFIX}/{{journey_id}}/activities/{{activity_id}}/lessons",
    response_model=LessonEnvelope,
    status_code=LESSON_STATUS,
    operation_id="materialiseActivityLesson",
    summary="Materialise or replay one frozen lesson",
    description=(
        "Materialise one lesson version from the activity's frozen objective and rubric and the "
        "exact pack version the body names. A blocked pack is never accepted and a limited pack "
        "requires the learner's explicit acceptance. An identical pin set returns the stored "
        "version without a model call; a later pack, objective or rubric revision creates a new "
        "version and leaves a prior attempt's references unchanged. The response is uncacheable."
    ),
    openapi_extra={"requestBody": LESSON_REQUEST_BODY},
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
async def materialise_activity_lesson(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(session_record_store)],
    surface: Annotated[SessionSurface, Depends(application_session_surface)],
    activity_id: Annotated[ActivityId, Path()],
) -> LessonEnvelope:
    """Materialise or replay one lesson inside the caller's journey.

    The journey is proved first, then the body is read bounded and its pack pin decoded. Only then
    is the surface called on the threadpool, because materialisation may call the model gateway
    synchronously and commit.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed session surface this application serves.
        activity_id: The activity the path names.

    Returns:
        The success envelope with the frozen lesson, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the activity
            holds no single frozen rubric.
        PermissionFailure: `POLICY_REJECTED` for a blocked or unaccepted limited pack.
        ConflictFailure: `STALE_VERSION` when the pack was built for another objective version.
        ProviderFailure: `INVALID_MODEL_OUTPUT` when the proposal and its repair both fail.
    """
    _require_journey(store, scope)
    document = _lesson_body(
        await _read_json_body(
            request, limit=MAX_SESSION_BODY_BYTES, oversize_message=LESSON_OVERSIZE_MESSAGE
        )
    )
    materialised = await run_in_threadpool(surface.materialise_lesson, scope, activity_id, document)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return LessonEnvelope(result=materialised)


@router.post(
    f"{JOURNEY_PREFIX}/{{journey_id}}/sessions",
    response_model=SessionEnvelope,
    operation_id="startOrResumeJourneySession",
    summary="Start or resume the activity's study session",
    description=(
        "Start or resume the study session of the activity the body names, through the exact "
        "lesson version and pack it pins. A finished session is not resumed and a new one is "
        "created instead; a complete-but-unrendered turn is returned so a reload can render it "
        "again; a lesson version newer than the pinned one is reported rather than silently "
        "replacing it. The response is uncacheable."
    ),
    openapi_extra={"requestBody": SESSION_REQUEST_BODY},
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
async def start_or_resume_journey_session(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(session_record_store)],
    surface: Annotated[SessionSurface, Depends(application_session_surface)],
) -> SessionEnvelope:
    """Start or resume one session inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed session surface this application serves.

    Returns:
        The success envelope with the resumable session, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey, activity, lesson version or pack is not
            visible in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the activity
            holds no single frozen rubric.
    """
    _require_journey(store, scope)
    document = _session_body(
        await _read_json_body(
            request, limit=MAX_SESSION_BODY_BYTES, oversize_message=SESSION_OVERSIZE_MESSAGE
        )
    )
    started = await run_in_threadpool(surface.start_session, scope, document)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return SessionEnvelope(result=started)


@router.post(
    f"{SESSION_PREFIX}/{{session_id}}/exposures",
    response_model=ExposureEnvelope,
    status_code=EXPOSURE_STATUS,
    operation_id="recordSessionExposure",
    summary="Record one completed reading, viewed hint or viewed solution",
    description=(
        "Append one scoped exposure event for the exact lesson version and objective the learner "
        "saw. The closed kind decides the assistance the next attempt must carry, so an exposure "
        "can never claim unassisted work after a revealed solution. Exposure never grades, mints "
        "evidence or demonstrates a skill. A repeated request with the same Idempotency-Key "
        "returns the original event; the same key with a different exposure is a conflict. The "
        "response is uncacheable."
    ),
    openapi_extra={"requestBody": EXPOSURE_REQUEST_BODY},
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
async def record_session_exposure(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(session_scope)],
    idempotency_key: IdempotencyKeyHeader,
    surface: Annotated[SessionSurface, Depends(application_session_surface)],
) -> ExposureEnvelope:
    """Record one exposure inside the caller's session scope.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session's stored record proves.
        idempotency_key: `Idempotency-Key` value that makes the append replayable.
        surface: The composed session surface this application serves.

    Returns:
        The success envelope with the recorded event, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the session or the requested lesson version is not
            visible in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the objective
            is not the lesson's.
        ConflictFailure: `STALE_VERSION` when the session works through another lesson version,
            or `IDEMPOTENCY_CONFLICT` when the key committed a different exposure.
    """
    document = _exposure_body(
        await _read_json_body(
            request, limit=MAX_SESSION_BODY_BYTES, oversize_message=EXPOSURE_OVERSIZE_MESSAGE
        )
    )
    recorded = await run_in_threadpool(
        surface.record_exposure, scope, document, replay_key=idempotency_key
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return ExposureEnvelope(result=recorded)


@router.post(
    f"{SESSION_PREFIX}/{{session_id}}/turns",
    response_model=TurnAcceptedEnvelope,
    status_code=TURN_ACCEPTED_STATUS,
    operation_id="startSessionTutorTurn",
    summary="Accept one learner turn and address its tutor stream",
    description=(
        "Accept one learner message and prepare the retrieval manifest, the bounded context and "
        "the provisional stream without calling the model yet. The response names the operation: "
        "the SSE route streams its provisional deltas and one terminal validated event, and the "
        "polling route returns the same committed turn. A replay key returns the original turn "
        "without a second generation; the same key with another message is a conflict. The "
        "response is uncacheable."
    ),
    openapi_extra={"requestBody": TURN_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
        429: {"model": FailureEnvelope, "description": BUDGET_RESPONSE_DESCRIPTION},
    },
)
async def start_session_tutor_turn(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(session_scope)],
    idempotency_key: IdempotencyKeyHeader,
    surface: Annotated[SessionSurface, Depends(application_session_surface)],
) -> TurnAcceptedEnvelope:
    """Accept one learner turn inside the caller's session scope.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session's stored record proves.
        idempotency_key: `Idempotency-Key` value that makes the turn replayable.
        surface: The composed session surface this application serves.

    Returns:
        The success envelope with the operation handle, its paths and the running state.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the session or a pinned record is not visible.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the message is
            past its bound or the activity holds no single frozen rubric.
        PermissionFailure: `POLICY_REJECTED` when the session is complete.
        ConflictFailure: `IDEMPOTENCY_CONFLICT` or `STALE_VERSION` from the turn guard.
        BudgetFailure: `BUDGET_EXCEEDED` when the mandatory context cannot fit the turn budget.
    """
    document = _turn_body(
        await _read_json_body(
            request, limit=MAX_TURN_BODY_BYTES, oversize_message=TURN_OVERSIZE_MESSAGE
        )
    )
    operation = await run_in_threadpool(
        surface.start_turn, scope, document, replay_key=idempotency_key
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return TurnAcceptedEnvelope(
        result=TutorTurnAccepted(
            run_id=operation.run_id,
            session_id=operation.session_id,
            state="running",
            events_path=f"{OPERATION_PREFIX}/{operation.run_id}/events",
            status_path=f"{OPERATION_PREFIX}/{operation.run_id}",
        )
    )


@router.get(
    f"{OPERATION_PREFIX}/{{run_id}}/events",
    response_class=StreamingResponse,
    response_model=TutorTurnStreamFrame,
    operation_id="streamTutorTurnOperation",
    summary="Stream one tutor turn as provisional deltas and one terminal event",
    description=(
        "Consume the operation's provisional stream. The response is a sequence of named SSE "
        "frames: zero or more `text_delta` frames carrying provisional text, then exactly one "
        "`completed` frame carrying the validated committed turn with its citations, manifest and "
        "context report. A typed refusal becomes one terminal `error` frame. A dropped connection "
        "closes the stream, saves the collected text as an interrupted draft and commits no turn; "
        "the polling fallback reports that state. The response is uncacheable."
    ),
    responses={
        200: SSE_RESPONSE,
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
async def stream_tutor_turn_operation(
    scope: Annotated[Scope, Depends(principal_scope)],
    surface: Annotated[SessionSurface, Depends(application_session_surface)],
    run_id: Annotated[RunId, Path()],
) -> StreamingResponse:
    """Stream one addressed tutor operation inside the caller's owner scope.

    The operation is resolved before the response starts, so an unknown run or another account's
    run is an ordinary `NOT_FOUND` envelope rather than a broken stream. The generator closes the
    operation when the response is closed, which is the dropped-connection path.

    Args:
        scope: Owner scope the session cookie proves.
        surface: The composed session surface this application serves.
        run_id: The operation the path names.

    Returns:
        The SSE response, with the correlation headers and no-store directive.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the run is not visible in the caller's owner scope.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    operation = surface.operation(scope, run_id)
    return StreamingResponse(
        _event_stream(operation),
        media_type=SSE_MEDIA_TYPE,
        headers={
            CACHE_CONTROL_HEADER: NO_STORE,
            NO_BUFFER_HEADER: NO_BUFFER,
        },
    )


@router.get(
    f"{OPERATION_PREFIX}/{{run_id}}",
    response_model=TurnOperationEnvelope,
    operation_id="readTutorTurnOperation",
    summary="Poll one tutor turn and read its committed turn",
    description=(
        "Read the operation's closed state. While it runs the state is `running`; after a "
        "completed stream it carries the same committed turn the `completed` SSE frame emitted; "
        "after a disconnect it carries the interrupted draft and no turn; after a refused stream "
        "it carries the typed code and no provider text. The response is uncacheable."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_tutor_turn_operation(
    response: Response,
    scope: Annotated[Scope, Depends(principal_scope)],
    surface: Annotated[SessionSurface, Depends(application_session_surface)],
    run_id: Annotated[RunId, Path()],
) -> TurnOperationEnvelope:
    """Read one addressed tutor operation inside the caller's owner scope.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner scope the session cookie proves.
        surface: The composed session surface this application serves.
        run_id: The operation the path names.

    Returns:
        The success envelope with the operation's closed state, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the run is not visible in the caller's owner scope.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    operation = surface.operation(scope, run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return TurnOperationEnvelope(result=_operation_document(operation))
