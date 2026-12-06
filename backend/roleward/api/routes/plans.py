"""Unmounted plan routes: generate, list, read, read activities, approve, revise, status.

Seven paths under `/api/v1/journeys`, the transport mapping plan §4 and the technical design propose
for the plan operation (`POST /api/v1/journeys/{id}/plans`, `/{id}/plans/{version}`,
`/{id}/plans/{version}/approve`, `/{id}/plans/{version}/revisions`):

* **`POST /{journey_id}/plans`** starts one curriculum generation and requires an
  `Idempotency-Key`, so a retried start replays the draft the first attempt committed instead of
  generating a second one. The body states the journey version the caller planned from and nothing
  else; a journey that moved on is `STALE_VERSION` with both versions and no generation is started.
* **`GET /{journey_id}/plans`** lists the current plan versions the journey holds.
* **`GET /{journey_id}/plans/{plan_version}`** reads one version with the eight-section document
  filed for it. A superseded version is read exactly as it was stored.
* **`GET /{journey_id}/plans/{plan_version}/activities`** reads the version's scheduled activities
  in plan order with the rubric frozen for each, which is what lets a client offer an activity the
  lesson route will accept: an activity with no frozen rubric carries `null` for both rubric
  members and is unassessable by design, never given an invented one.
* **`POST /{journey_id}/plans/{plan_version}/approve`** activates one reviewed draft version and
  requires an `Idempotency-Key`. The version is stated in the path and in the body, and the two
  must agree, so an approval cannot land on a version the learner did not open.
* **`POST /{journey_id}/plans/{plan_version}/revisions`** proposes one revision of an approved
  version and requires an `Idempotency-Key`. The body carries the revised content and the learner's
  reason and nothing else: the plan identifier, the version the revision writes, the approval state
  and the frozen input pin all come from the base version the path names. The response is the
  committed proposal, the engine's own diff and the version the journey still works through, so a
  client can prove the proposal activated nothing. Approving the revision is the approval route's
  job, on a version that is still `PROPOSED`.
* **`GET /{journey_id}/plans/runs/{run_id}/status`** reads one run's persisted state, which is what
  a client polls after a start or a restart.

This router is mounted by `create_app` (X.10), which binds a `PlanSurface` onto the application and
regenerates `openapi.json` and the browser client from the routes below. Its acceptance suite also
drives it on a minimal authenticated application, so a transport property can be proven without the
whole composition.

Scope and CSRF are resolved before a byte of the body is read
-------------------------------------------------------------
Every route depends on `journey_scope`, which reads the authenticated principal from the session
cookie — and, for an unsafe method, checks `X-CSRF-Token` — through H1's dependency and then binds
the path's journey to that owner. That dependency is reused from the input and analysis routes
rather than re-spelled, so the API keeps one construction of a path-to-scope binding.

No route declares a body parameter. FastAPI reads and decodes a declared body *before* it solves the
dependencies, which would make a malformed body a `422` for a caller with no session; reading the
body by hand inside the handler reverses that. The two unsafe routes therefore prove the journey
first and read the body only after it, so a foreign journey, a missing session and a missing CSRF
token are answered without parsing anything the caller sent, and a body over its cap or of another
media type never reaches the plan surface at all. FastAPI still validates the `Idempotency-Key`
header after the scope dependencies, so a request with no session is a `401` even when its key is
malformed.

A plan version is named by its version, not its identifier
-----------------------------------------------------------
The card's paths carry one segment for a plan version, so the surface resolves the version inside
the caller's journey and every summary and receipt reports the plan's own identifier. The transport
never invents that identifier from a path segment it was not given, and the surface refuses a
version it cannot resolve to exactly one body of plan records rather than choosing one (see
`PlanSurface`).

A foreign journey and an unknown one are one answer
---------------------------------------------------
`_require_journey` reads the journey through the scope-filtered projection before anything else, and
the surface filters on the same scope inside every statement it runs. A journey belonging to another
owner, a journey that does not exist and a journey this owner does not hold therefore produce the
identical `NOT_FOUND` body, status and headers for every body alike (D-06/T22). The status read adds
the same rule for a run: another actor's run and an unknown one are indistinguishable.

Typed refusals, one renderer
----------------------------
Nothing here builds a failure body. `STALE_VERSION`, `INVALID_MODEL_OUTPUT`, `BUDGET_EXCEEDED`,
`POLICY_REJECTED`, `NOT_FOUND` and `IDEMPOTENCY_CONFLICT` are raised by the engine and by the plan
surface as typed `RolewardError`s, and the one central error mapper turns each code into its
documented status, retryability and correlation headers. A body that fails its model, a body over
the cap, a wrong declared media type and a path value outside its grammar are the same mapper's
`INVALID_DOCUMENT`, `PAYLOAD_TOO_LARGE` and `UNSUPPORTED_MEDIA_TYPE` rows, so a route adds no second
envelope and no failure echoes a submitted value.

Success is never cached
-----------------------
A plan is private preparation state, so every success carries `Cache-Control: no-store`. The status
document is written from an allowlist — identifiers, versions, counts, closed states and instants —
so a run's state is readable without its pinned payloads, the plan's text or the lease holder. The
activities document is written from the same kind of allowlist: the stored activity fields, the
week that schedules each one and the identifier and version of the rubric frozen for it — never the
rubric's criteria, the plan's Markdown, a prompt or a model answer.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import aclosing
from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Path, Request, Response, status
from pydantic import StringConstraints, ValidationError
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.auth import application_engine
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.plans import (
    PlanActivitiesDocument,
    PlanApprovalDecision,
    PlanApprovalReceipt,
    PlanCollection,
    PlanGenerationReceipt,
    PlanGenerationRequest,
    PlanRevisionRequest,
    PlanRevisionResult,
    PlanRunStatusDocument,
    PlanSurface,
    PlanVersionRead,
    application_plan_surface,
    approval_receipt,
    generation_receipt,
    plan_activities,
    plan_read,
    revision_result,
    run_status_document,
    summarise_plan,
)
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import JourneyId, RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import JourneyRecord, RecordStore
from roleward.engine.runtime.errors import ConflictFailure, ErrorDetails, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.planning import (
    APPROVE_PLAN_OPERATION,
    PLAN_GENERATION_OPERATION,
    PROPOSE_PLAN_REVISION_OPERATION,
)

#: Prefix every plan route carries. The plan paths are a sub-resource of the journey rather than a
#: second `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag every plan route shares in the OpenAPI document.
ROUTER_TAG: Final[str] = "plans"

#: Media type the unsafe plan routes must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Name of the header that makes a start or an approval replayable.
IDEMPOTENCY_KEY_HEADER: Final[str] = "Idempotency-Key"

#: Largest plan body the transport reads.
#:
#: A generation states one journey version and an approval one plan version plus a boolean, so 4 KiB
#: covers both envelopes with room to spare. A revision states the revised plan itself — every week
#: and every scheduled activity — which is a document rather than a single value, so it carries its
#: own cap below and the two are never conflated: a revision body would be truncated by the small
#: gate and a generation body has no reason to reach the large one.
MAX_PLAN_BODY_BYTES: Final[int] = 4 * 1024

#: Largest revision body the transport reads.
#:
#: A revision carries the whole proposed content: up to twelve weeks of activities, each with a
#: title, objectives, minutes, deliverable and rationale. 256 KiB is generous for that document
#: and still a hard bound, so an oversized submission is refused before a byte of it reaches the
#: surface.
MAX_REVISION_BODY_BYTES: Final[int] = 256 * 1024

#: Status a generation start answers with, because it committed (or replayed) a durable draft.
GENERATED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Status an approval answers with, because it committed or replayed an activation.
APPROVED_STATUS: Final[int] = status.HTTP_200_OK

#: Status a revision answers with, because it committed (or replayed) a proposed version.
REVISION_STATUS: Final[int] = status.HTTP_201_CREATED

#: Safe message the unsafe routes carry when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "a plan request must be submitted as application/json; the request declared another media type"
)

#: Safe message the unsafe routes carry when the body is over its cap; it names the ceiling only.
OVERSIZE_MESSAGE: Final[str] = (
    f"the plan request is larger than the {MAX_PLAN_BODY_BYTES}-byte body limit; shorten it and "
    "submit again"
)

#: Safe message a revision carries when its body is over the revision cap.
REVISION_OVERSIZE_MESSAGE: Final[str] = (
    f"the revision is larger than the {MAX_REVISION_BODY_BYTES}-byte body limit; a revision states "
    "the plan it proposes, so shorten it and submit again"
)

#: Safe message an approval carries when its path and body disagree about the version.
VERSION_DISAGREEMENT_MESSAGE: Final[str] = (
    "the approval names the reviewed draft version in the path and in the body, and the two "
    "disagree; submit the version the learner actually opened"
)

#: Safe message a generation carries when the journey moved on from the stated version.
STALE_JOURNEY_MESSAGE: Final[str] = (
    "the journey changed since the version this generation states; a plan is scheduled against the "
    "constraints of the version it read, so nothing was generated. Reload the journey and submit "
    "the version you now hold."
)

#: Description of the 401 every plan route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the two unsafe routes document.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 every plan route documents.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, plan version or run with that identifier is visible to the caller. An identifier "
    "of another account or journey and an unknown identifier are answered identically."
)

#: Description of the 409 the two unsafe routes document.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The journey or the reviewed draft moved on from the version the request states, so the code "
    "is `STALE_VERSION` with both versions in its details, or the idempotency key already "
    "committed a different request; nothing was written either way."
)

#: Description of the 413 the two unsafe routes document.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)

#: Description of the 415 the two unsafe routes document.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)

#: Description of the 422 the two unsafe routes document.
REJECTED_WRITE_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the request contract, or the request cannot be "
    "applied to this plan: an unknown member, a version that is not a positive integer, a path and "
    "body that disagree, a version that is not a draft, or an unacknowledged essential omission. "
    "Nothing was written and the rejected value is never echoed."
)

#: Description of the 422 the three read routes document.
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path does not satisfy the identifier grammar, or a stored plan, document or run no longer "
    "decodes; no content is returned."
)

#: Description of the 422 the revision route documents.
REJECTED_REVISION_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the revision contract, or the revision cannot be proposed as it "
    "stands: an unknown member, a reason that is blank or too long, a version that is not the "
    "base's successor, a revision that changes nothing, a dropped objective with no stated reason, "
    "content that exceeds the budget it declares, or a base version that is not approved. Nothing "
    "is written and the rejected value is never echoed."
)

#: Description of the 201 the revision route documents.
REVISION_RESPONSE_DESCRIPTION: Final[str] = (
    "The proposed plan version, the recorded diff of the two versions, the revision receipt and "
    "the version the journey still works through. A revision is a proposal: the active plan does "
    "not move until the learner approves the new version."
)

#: Description of the 429 a generation documents.
BUDGET_RESPONSE_DESCRIPTION: Final[str] = (
    "The pinned budget cannot serve the attempt, so the run was refused before any model call and "
    "its closed `BUDGET_EXCEEDED` code stays readable from the status route."
)

#: Description of the 502 a generation documents.
MODEL_OUTPUT_RESPONSE_DESCRIPTION: Final[str] = (
    "The planner's proposal and its single permitted repair both failed validation. The failed run "
    "keeps its pinned inputs and its closed `INVALID_MODEL_OUTPUT` code, and a retry opens a fresh "
    "run under the same key."
)

#: Description of the 503 a generation documents.
PROVIDER_RESPONSE_DESCRIPTION: Final[str] = (
    "The model gateway could not answer within the pinned attempt. The failed run keeps its pinned "
    "inputs and a retry can start again."
)

#: One non-blank response string; every rendered operation name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class PlanStartEnvelope(StrictModel):
    """Success envelope of one generation start.

    Attributes:
        operation: Registered operation that produced the draft, `generate_plan`.
        run_id: Operation run identifier of the attempt that committed the draft, or of the
            original attempt on a replay.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The run, the plan and its version, with the counts the draft schedules.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanGenerationReceipt


class PlanCollectionEnvelope(StrictModel):
    """Success envelope of the plan collection read.

    Attributes:
        status: Always `complete`.
        result: The current plan versions the journey holds, in identifier order.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanCollection


class PlanReadEnvelope(StrictModel):
    """Success envelope of one plan version read.

    Attributes:
        status: Always `complete`.
        result: The version's summary and the document filed for it, when one is filed.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanVersionRead


class PlanActivitiesEnvelope(StrictModel):
    """Success envelope of one plan version's activities read.

    Attributes:
        status: Always `complete`.
        result: The plan identity and version with one entry per scheduled activity in plan order,
            each carrying the rubric frozen for it when one exists.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanActivitiesDocument


class PlanApprovalEnvelope(StrictModel):
    """Success envelope of one activation.

    Attributes:
        operation: Registered operation that activated the version, `approve_plan`.
        run_id: Operation run identifier of the attempt that committed the activation, or of the
            original attempt on a replay.
        status: Always `complete`.
        result: The approved and superseded versions with the recorded acknowledgement.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanApprovalReceipt


class PlanRevisionEnvelope(StrictModel):
    """Success envelope of one proposed revision.

    Attributes:
        operation: Always `propose_plan_revision`, the operation the route serves.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The committed proposal, the engine's recorded diff, the receipt and the version the
            journey still works through.
    """

    operation: NonBlankText
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanRevisionResult


class PlanStatusEnvelope(StrictModel):
    """Success envelope of one run status read.

    Attributes:
        status: Always `complete`; the run's own state is `result.status`.
        result: The allowlisted status document.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PlanRunStatusDocument


#: Request body the generation route publishes.
#:
#: The route reads its body by hand so scope resolves first, which means no body parameter exists
#: for FastAPI to describe. Declaring the same model's schema here keeps the published document
#: truthful and lets the mount card regenerate the client mechanically.
GENERATION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The journey version the caller planned from. The replay key travels in the "
        "`Idempotency-Key` header, and no member names an owner, a journey, a plan or a run."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": PlanGenerationRequest.model_json_schema()}},
}

#: Request body the approval route publishes.
APPROVAL_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The draft version the learner reviewed — the same value the path names — and whether they "
        "acknowledged the plan's uncovered essential objectives. The replay key travels in the "
        "`Idempotency-Key` header, and no member names an owner or a journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": PlanApprovalDecision.model_json_schema()}},
}

#: Request body the revision route publishes.
#:
#: The route reads its body by hand so scope resolves first, which means no body parameter exists
#: for FastAPI to describe. Declaring the same model's schema here keeps the published document
#: truthful and lets the client regenerate mechanically.
REVISION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The revised plan content and the learner's reason for changing it. The base version is "
        "the path segment and the replay key travels in the `Idempotency-Key` header, so no member "
        "names an owner, a journey, a plan, a version, an approval state or a frozen input."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": PlanRevisionRequest.model_json_schema()}},
}


def plan_record_store(engine: Annotated[Engine, Depends(application_engine)]) -> RecordStore:
    """Provide the scope-filtered store the journey guard reads.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A store over that engine. Constructing it opens no connection, so a request refused for a
        missing session never creates a database file.
    """
    return SqliteRecordStore(engine)


def _bound_journey(scope: Scope) -> JourneyId:
    """Return the journey a bound scope names.

    Args:
        scope: Scope built by `journey_scope`, which always binds a journey.

    Returns:
        The journey identifier.

    Raises:
        ValueError: If the scope carries no journey. That is a composition defect — this router
            binds one on every route — so it is not disguised as a learner outcome.
    """
    journey = scope.journey_id
    if journey is None:
        raise ValueError("a plan route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> JourneyRecord:
    """Prove the journey exists in the caller's scope before a read or a write.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Returns:
        The journey as the typed `journeys` read model reports it, whose `version` is the version
        generation states it planned from.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    return store.read_journey(scope, _bound_journey(scope))


def _require_stated_journey_version(journey: JourneyRecord, expected: int) -> None:
    """Refuse a generation whose stated journey version is not the stored one.

    The plan pins the journey record's version as its frozen constraint input, so a version that
    moved on means the capacity the caller read is not the capacity the plan would be scheduled
    against. Refusing here — before the surface is called — is what keeps a stale start from pinning
    a run, calling the planner or writing anything.

    The version compared is the `journeys` projection's, which the commit path writes from the
    authoritative `Journey` record's own version, so the two cannot disagree for a journey created
    through the API.

    Args:
        journey: The journey read in the caller's scope, which carries the current version.
        expected: Version the request states it planned from.

    Raises:
        ConflictFailure: `STALE_VERSION` with both versions in the allowlisted details, retryable
            because a reload and a resubmission may succeed. Nothing was read beyond the journey,
            dispatched or written.
    """
    if journey.version == expected:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        STALE_JOURNEY_MESSAGE,
        details={
            "record_id": journey.journey_id,
            "expected_version": expected,
            "actual_version": journey.version,
        },
        retryable=True,
    )


def _require_matching_version(plan_version: int, decision: PlanApprovalDecision) -> None:
    """Refuse an approval whose path and body name different draft versions.

    Args:
        plan_version: Version the path names, validated as a positive integer.
        decision: The submitted decision, which states the version the learner reviewed.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` with the `expected_version` field detail, so the
            caller learns which member disagreed without any value being echoed. Nothing is read or
            written.
    """
    if plan_version == decision.expected_version:
        return
    raise ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        VERSION_DISAGREEMENT_MESSAGE,
        details={"field": "expected_version"},
    )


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
        request: Request whose body is read once. It declares no body parameter, so this is the
            only read and it happens after the session, the CSRF check and the journey's ownership
            were resolved.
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


async def _read_json_body(
    request: Request, *, limit: int = MAX_PLAN_BODY_BYTES, oversize_message: str = OVERSIZE_MESSAGE
) -> bytes:
    """Read one bounded JSON body, refusing another declared type or an oversize one.

    Every unsafe route states this gate once: the media type is checked before a byte is read, the
    stream is capped while it is read, and neither refusal parses anything. It runs only after the
    session, the CSRF check and the journey's ownership resolved, which is what keeps a foreign
    journey from learning anything about its body.

    Args:
        request: Request whose body is read once and never logged or echoed.
        limit: Largest body this route accepts, in bytes. A revision states a whole plan and carries
            a larger cap than the single-version bodies the other unsafe routes accept.
        oversize_message: Safe text the `PAYLOAD_TOO_LARGE` refusal carries, naming its own ceiling.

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


def _generation_request(body: bytes) -> PlanGenerationRequest:
    """Validate one bounded generation body into its request document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated start document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not match
            the model. The details carry the rejected field's name when it is identifier-shaped and
            never the submitted value.
    """
    try:
        return PlanGenerationRequest.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


def _approval_decision(body: bytes) -> PlanApprovalDecision:
    """Validate one bounded approval body into its decision document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated decision.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not match
            the model, with the same identifier-shaped field detail a rejected start carries.
    """
    try:
        return PlanApprovalDecision.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


def _revision_request(body: bytes) -> PlanRevisionRequest:
    """Validate one bounded revision body into its request document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated revision request.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not match
            the model, with the same identifier-shaped field detail every other body refusal
            carries. Nothing is read from storage and nothing is written.
    """
    try:
        return PlanRevisionRequest.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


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


@router.post(
    "/{journey_id}/plans",
    response_model=PlanStartEnvelope,
    status_code=GENERATED_STATUS,
    operation_id="generateJourneyPlan",
    summary="Generate a draft plan for the journey",
    description=(
        "Generate one curriculum draft from the journey's reviewed inputs and commit it with its "
        "operation run and replay receipt. The request states the journey version it planned from: "
        "a version that moved on is refused as stale, with both versions and nothing generated. A "
        "repeated request with the same Idempotency-Key returns the draft the first attempt "
        "committed; the same key with a different body is a conflict. The response names the run, "
        "the plan and its version, and the eight-section document is read from the version route."
    ),
    openapi_extra={"requestBody": GENERATION_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
        429: {"model": FailureEnvelope, "description": BUDGET_RESPONSE_DESCRIPTION},
        502: {"model": FailureEnvelope, "description": MODEL_OUTPUT_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": PROVIDER_RESPONSE_DESCRIPTION},
    },
)
async def generate_journey_plan(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
) -> PlanStartEnvelope:
    """Generate one draft plan for the authenticated owner's journey.

    The journey is proved first, then the body is read here — one bounded chunk at a time — and its
    stated version is compared with the stored one. Only then is the plan surface called, on the
    threadpool, because generation pins a run, calls the model gateway synchronously and commits.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the start replayable. It is taken only
            from the header, so the body cannot choose the key a retry is compared with.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.

    Returns:
        The success envelope naming the run, the plan and its version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope,
            identical to an unknown identifier.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) for another declared type,
            `PAYLOAD_TOO_LARGE` (413) past the cap — both before the body is parsed — or
            `INVALID_DOCUMENT` (422) for a body that does not satisfy the model. Nothing is
            generated in every one of those cases.
        ConflictFailure: `STALE_VERSION` (409) when the journey moved on from the stated version,
            with both versions and nothing dispatched, or `IDEMPOTENCY_CONFLICT` (409) when the key
            already committed a different request.
        BudgetFailure: `BUDGET_EXCEEDED` (429) when the pinned budget cannot serve the attempt.
        ProviderFailure: `INVALID_MODEL_OUTPUT` (502) or `PROVIDER_UNAVAILABLE` (503) when the
            gateway refused the proposal and its repair.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    # Ownership first: a foreign or unknown journey is one NOT_FOUND for every body alike, and no
    # byte of the request is decoded for it.
    journey = _require_journey(store, scope)
    document = _generation_request(await _read_json_body(request))
    # The stated version is checked against the row just read, so a stale start never pins a run.
    _require_stated_journey_version(journey, document.expected_journey_version)
    # Generation calls the model gateway and commits; the threadpool keeps the loop serving.
    draft = await run_in_threadpool(surface.start_generation, scope, replay_key=idempotency_key)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanStartEnvelope(
        operation=PLAN_GENERATION_OPERATION,
        run_id=draft.receipt.run_id,
        result=generation_receipt(draft),
    )


@router.get(
    "/{journey_id}/plans",
    response_model=PlanCollectionEnvelope,
    operation_id="listJourneyPlans",
    summary="List the journey's plan versions",
    description=(
        "Read the current plan versions the journey holds, each with its approval state, frozen "
        "input versions, week and activity counts, scheduled minutes and declared uncovered "
        "objectives. The list carries no Markdown, so a client shows the versions it may open and "
        "reads one from the version route. A journey of another account and an unknown journey are "
        "answered identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def list_journey_plans(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
) -> PlanCollectionEnvelope:
    """List the plan versions inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.

    Returns:
        The success envelope with one summary per current plan version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored row no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    plans = surface.plan_versions(scope)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanCollectionEnvelope(
        result=PlanCollection(plans=tuple(summarise_plan(plan) for plan in plans))
    )


@router.get(
    "/{journey_id}/plans/runs/{run_id}/status",
    response_model=PlanStatusEnvelope,
    operation_id="readJourneyPlanStatus",
    summary="Read one plan run's persisted status",
    description=(
        "Read the persisted state of one plan operation run: its identifier, the operation, the "
        "closed status, the attempt and checkpoint counts, the last committed stage, the closed "
        "error code when it failed, the instants, whether it can still resume and whether it "
        "committed a result. The status never carries the plan document, a proposal, a pinned "
        "payload, a prompt, a provider message or the process holding the lease. Another actor's "
        "run and an unknown run are answered identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_plan_status(
    run_id: RunId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
) -> PlanStatusEnvelope:
    """Read one plan run's persisted status inside the caller's scope.

    Args:
        run_id: Run to read, from the path, validated as a `run:<uuid7>` value.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.

    Returns:
        The success envelope with the allowlisted status document, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the run is not visible in this owner
            and journey, identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored run row cannot be decoded.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    snapshot = surface.run_status(scope, run_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanStatusEnvelope(result=run_status_document(snapshot))


@router.get(
    "/{journey_id}/plans/{plan_version}",
    response_model=PlanReadEnvelope,
    operation_id="readJourneyPlanVersion",
    summary="Read one plan version with its document",
    description=(
        "Read one exact plan version of the journey: its approval state, frozen input versions, "
        "weekly capacities, scheduled minutes and declared uncovered objectives, with the "
        "eight-section document filed for that version. A superseded version is read exactly as it "
        "was stored, and a version with no document filed reports that honestly instead of being "
        "re-rendered. A version of another account or journey and an unknown version are answered "
        "identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_plan_version(
    plan_version: Annotated[int, Path(ge=1)],
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
) -> PlanReadEnvelope:
    """Read one plan version and its document inside the caller's scope.

    Args:
        plan_version: Exact version to read, from the path, a positive integer.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.

    Returns:
        The success envelope with the version's summary and document, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the version is not visible in this owner and journey,
            identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored plan or document no longer
            decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    stored = surface.read_plan(scope, plan_version)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanReadEnvelope(result=plan_read(stored))


@router.get(
    "/{journey_id}/plans/{plan_version}/activities",
    response_model=PlanActivitiesEnvelope,
    operation_id="readJourneyPlanActivities",
    summary="Read the activities one plan version schedules",
    description=(
        "Read every activity the exact plan version schedules, in plan order: the one-based week "
        "that schedules it, its identifier, title, stored activity type, objectives, minutes, "
        "deliverable, rationale and dependencies, with the rubric the plan generation froze for it "
        "as an identifier and a version. An activity with no frozen rubric — a reading activity, "
        "for example — carries null for both rubric members rather than an invented rubric, and "
        "the rubric's criteria are never published here: they are read from the rubric record by "
        "the lesson and assessment paths. A version of another account or journey and a version "
        "that never existed are answered identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_plan_activities(
    plan_version: Annotated[int, Path(ge=1)],
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
) -> PlanActivitiesEnvelope:
    """Read one plan version's scheduled activities inside the caller's scope.

    The route resolves the scope and the journey first, then asks the same surface the version
    read asks for the exact version, so a foreign journey, a foreign version and a version that
    never existed are the one not-found failure. The rubric join happens inside the surface's
    scoped read, never here: the transport only renders the document it was handed.

    Args:
        plan_version: Exact version to read, from the path, a positive integer.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.

    Returns:
        The success envelope with the version's activities and their rubric references,
        uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the version is not visible in this
            owner and journey, identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored plan or rubric row no longer
            decodes, or one activity is judged by two current rubrics.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    stored = surface.read_activities(scope, plan_version)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanActivitiesEnvelope(result=plan_activities(stored))


@router.post(
    "/{journey_id}/plans/{plan_version}/approve",
    response_model=PlanApprovalEnvelope,
    status_code=APPROVED_STATUS,
    operation_id="approveJourneyPlan",
    summary="Approve one reviewed draft plan version",
    description=(
        "Activate the draft version the learner reviewed: the approved content is written at the "
        "next record version, the journey's active plan pointer moves to it in the same "
        "transaction, and the replay receipt records the decision. The version is stated in the "
        "path and in the body and must agree. A draft whose reviewed inputs or version moved on is "
        "refused as stale with both versions and nothing written; an incomplete plan is only "
        "activated when the learner explicitly acknowledges its uncovered essential objectives. A "
        "repeated request with the same Idempotency-Key returns the stored receipt."
    ),
    openapi_extra={"requestBody": APPROVAL_REQUEST_BODY},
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
async def approve_journey_plan(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
    plan_version: Annotated[int, Path(ge=1)],
) -> PlanApprovalEnvelope:
    """Activate one reviewed draft version of the authenticated owner's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the decision replayable.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.
        plan_version: Draft version the path names, a positive integer; it must equal the version
            the body states.

    Returns:
        The success envelope with the approved and superseded versions, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the version is not visible in the
            caller's scope, identical to an unknown identifier.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a body that fails its contract or a path and body that
            disagree; nothing is written.
        ConflictFailure: `STALE_VERSION` (409) with both versions when the draft or a pinned input
            moved on, or `IDEMPOTENCY_CONFLICT` (409) when the key already recorded another
            decision; nothing is written.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`, or `POLICY_REJECTED` (422) when the version is not
            a draft or an essential omission was not acknowledged.
    """
    _require_journey(store, scope)
    decision = _approval_decision(await _read_json_body(request))
    _require_matching_version(plan_version, decision)
    # Approval reads the exact draft, rebuilds it and commits; it runs off the event loop so a
    # concurrent status read is still served while the commit path works.
    approval = await run_in_threadpool(
        surface.approve,
        scope,
        version=plan_version,
        acknowledge_uncovered=decision.acknowledge_uncovered,
        replay_key=idempotency_key,
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanApprovalEnvelope(
        operation=APPROVE_PLAN_OPERATION,
        run_id=approval.receipt.run_id,
        result=approval_receipt(approval),
    )


@router.post(
    "/{journey_id}/plans/{plan_version}/revisions",
    response_model=PlanRevisionEnvelope,
    status_code=REVISION_STATUS,
    operation_id="proposeJourneyPlanRevision",
    summary="Propose a revision of one approved plan version",
    description=(
        "Propose one revision of the approved plan version the path names: the revised content is "
        "validated as a schedule, written as the base version's next version in the `proposed` "
        "state, and returned with the recorded diff of the two versions and the learner's stated "
        "reason. The body states the revised content and the reason and nothing else, so the plan "
        "identifier, the version written, the approval state and the frozen input pin all come "
        "from the version the learner read. Proposing never activates: the journey's active plan "
        "stays where it was until the learner approves the new version through the approval route. "
        "A base version that moved on is refused as stale with both versions and nothing written, "
        "and a repeated request with the same Idempotency-Key returns the stored receipt."
    ),
    openapi_extra={"requestBody": REVISION_REQUEST_BODY},
    responses={
        201: {"model": PlanRevisionEnvelope, "description": REVISION_RESPONSE_DESCRIPTION},
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REVISION_RESPONSE_DESCRIPTION},
    },
)
async def propose_journey_plan_revision(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[PlanSurface, Depends(application_plan_surface)],
    plan_version: Annotated[int, Path(ge=1)],
) -> PlanRevisionEnvelope:
    """Propose one revision of an approved version of the journey's plan.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the proposal replayable. It is taken
            only from the header, so the body cannot choose the key a retry is compared with.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed plan surface this application serves.
        plan_version: Approved version the learner is revising, a positive integer. A version that
            is unknown, foreign or not approved is refused by the surface and by the engine's own
            `POLICY_REJECTED` check rather than converted into anything here.

    Returns:
        The success envelope with the committed proposal, its diff and the version the journey
        still works through, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the version is not visible in the
            caller's scope, identical to an unknown identifier.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a body that fails its contract, or `INVALID_DOCUMENT` when
            the revision changes nothing or drops an objective without a reason; nothing is
            written.
        ConflictFailure: `STALE_VERSION` (409) with both versions when the base moved on, or
            `IDEMPOTENCY_CONFLICT` (409) when the key already recorded another revision; nothing is
            written.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`, or `POLICY_REJECTED` (422) when the base is not
            approved or the revised content is not schedulable.
    """
    _require_journey(store, scope)
    revision = _revision_request(
        await _read_json_body(
            request, limit=MAX_REVISION_BODY_BYTES, oversize_message=REVISION_OVERSIZE_MESSAGE
        )
    )
    # A revision validates a schedule and commits one version; it runs off the event loop so a
    # concurrent read is still served while the commit path works.
    stored = await run_in_threadpool(
        surface.propose_revision,
        scope,
        version=plan_version,
        revised=revision.revised,
        reason=revision.reason,
        replay_key=idempotency_key,
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PlanRevisionEnvelope(
        operation=PROPOSE_PLAN_REVISION_OPERATION,
        result=revision_result(stored),
    )


__all__ = [
    "APPROVAL_REQUEST_BODY",
    "GENERATION_REQUEST_BODY",
    "MAX_REVISION_BODY_BYTES",
    "REVISION_REQUEST_BODY",
    "router",
]
