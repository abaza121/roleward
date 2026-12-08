"""Unmounted goal-layer routes: the goal, its gap, the path, the progress fold, path changes and a
step skip.

Nine paths under `/api/v1/journeys`, the transport mapping plan §7.3 and the technical design
propose for the goal layer (ADR-014; ADR-015):

* **`GET /{journey_id}/goal`** reads the journey's current goal version with its labelled targets.
* **`POST /{journey_id}/goal`** states one goal and appends one immutable version at the version the
  learner expects, deriving its targets from reviewed material.
* **`PUT /{journey_id}/goal-targets`** applies one add-and-remove revision of the goal's targets.
* **`GET /{journey_id}/goal-gap`** derives and files the gap: what the goal needs, and how far
  accepted evidence covers it, at the depth and scope each target states.
* **`GET /{journey_id}/path`** derives the deterministic learning path from the ordered gap.
* **`GET /{journey_id}/path/progress`** folds the recorded step progress of one path version and
  names the next step.
* **`POST /{journey_id}/path/preview-change`** reports what a requested change would do, writing
  nothing.
* **`POST /{journey_id}/path/apply-change`** stores the path the approved preview describes.
* **`POST /{journey_id}/path/steps/{step_key}/skip`** records that the learner skipped one
  `validate` step, stating why, and answers the refreshed step fold.

The step skip is the write half of the skip the fold reads
----------------------------------------------------------
`POST .../path/steps/{step_key}/skip` appends one `path_step_skipped` journal event — the type
I5.07's progress fold already reads — and answers the refreshed `ProgressCheck`, so the page renders
the server's answer rather than patching its own copy. The step key is a path segment, validated
against the payload's own bounded text and then checked against the path the journey's current
version carries; a key no step has answers the identical `NOT_FOUND` a foreign journey does. The
body carries the path version the skip is recorded against and the learner's optional reason, and
the route refuses a body that names two different path versions before any read. One event per
accepted call is the engine's rule, and a repeat of the same path version and step key appends
nothing and answers the same document.

Scope is resolved from the session and the path before anything else
--------------------------------------------------------------------
Every route depends on `journey_scope`, reused from the input and plan routes rather than
re-spelled, so the API keeps one construction of a path-to-scope binding. It reads the authenticated
principal from the session cookie — and, for an unsafe method, checks `X-CSRF-Token` — through H1's
`principal_scope` and then binds the path's journey to that owner. No body field, query parameter or
header can name an owner or a journey: the request models refuse those fields outright, and the
scope is built from the session and the path only.

No route declares a body parameter
----------------------------------
FastAPI reads and decodes a declared body *before* it solves the dependencies, which would make a
malformed body a `422` for a caller with no session. The four unsafe routes therefore prove the
journey first — `_require_journey` reads it through the scope-filtered projection — and read the
body only after it, one bounded chunk at a time, with a declared media type. A foreign journey, a
missing session, a missing CSRF token, an oversize body and a wrong declared type are each refused
without parsing anything the caller sent, and nothing downstream sees a truncated document.

A foreign journey and an unknown one are one answer
--------------------------------------------------
`_require_journey` filters on the caller's scope inside the statement, and every surface method
filters on the same scope inside its own statements. A journey belonging to another owner, a journey
that does not exist and a journey this owner does not hold therefore produce the identical
`NOT_FOUND` body, status and headers for every body alike (D-06/T22).

The progress read publishes two documents, and they stay apart
-------------------------------------------------------------
`GET .../path/progress` answers `PathProgressResult` with two members. `progress_check` is the I5.07
fold: the pinned path and goal versions, the watermark, one state per step key, the next step and
its reason. `progress_report` is the US-14 read (I5.08): the learning minutes, the planned and
completed activity counts, the attempt and accepted-judgement counts, and one evidence-linked row
per stored skill state with its `demonstrated`, `needs_review` and `not_assessed` totals.

The two are separate members because a step state is not a skill state (D-29): `done` records that
the step's own kind of work happened, and it never demonstrates the skill the step teaches. No
member of this document therefore holds a step state and a skill state together, so a completed
step cannot be read as a promoted skill. The optional `path_version` thread pins the fold alone;
metrics always describe the journey's current path and approved plan, because they are a
whole-journey statement rather than a per-version diff.

The path-change pair is a preview and an approval
-------------------------------------------------
`preview-change` returns the diff and writes nothing. `apply-change` carries the frozen preview the
learner reviewed, so what is applied is exactly what was shown, and it states the path version the
approval was given against: a path that moved on is `STALE_VERSION` and nothing is written. The
engine compares the recomputed diff with the approved one, so a goal or profile that moved since the
preview cannot be approved by an old diff.

Typed refusals, one renderer
----------------------------
Nothing here builds a failure body. `STALE_VERSION`, `NOT_FOUND`, `UNKNOWN_REFERENCE`,
`POLICY_REJECTED` and `INVALID_DOCUMENT` are raised by the engine services as typed failures, and
the one central error mapper turns each code into its documented status, retryability and
correlation headers. A body that fails its model, a body over the cap, a wrong declared media type
and a path value outside its grammar are the same mapper's rows, so a route adds no second envelope
and no refusal echoes a submitted value.

Success is never cached
-----------------------
A goal, a gap, a path and its progress are private preparation state, so every success carries
`Cache-Control: no-store`.

This module adds no route to `api/routes/__init__.py`
----------------------------------------------------
`create_app` mounts none of these routes, so the committed `openapi.json` and the generated
TypeScript client are unchanged by this card. The mount card (W5.09a) binds the composed goal
surface on `app.state` under `GOAL_SURFACE_ATTRIBUTE`, includes this router and regenerates both
artefacts.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import aclosing
from typing import Annotated, Final, Literal, Self, cast

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import StringConstraints, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.goal import GoalSurface, PathProgressResult, application_goal_surface
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.plans import plan_record_store
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.goal import Goal
from roleward.engine.contracts.goal_gap import GoalGap
from roleward.engine.contracts.ids import JourneyId
from roleward.engine.contracts.path import (
    PathChangePreview,
    PathChangeRequest,
    ProgressCheck,
    SkillPathVersion,
    StepReason,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import JourneyRecord, RecordStore
from roleward.engine.runtime.errors import ErrorDetails, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.operation_registry import (
    ApplyPathChangePayload,
    DeriveGoalGapPayload,
    DeriveLearningPathPayload,
    EditGoalTargetsPayload,
    GetProgressPayload,
    SetGoalPayload,
    SkipPathStepPayload,
)

#: Prefix every goal-layer route carries. These are journey sub-resources rather than a second
#: `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag every goal-layer route shares in the OpenAPI document.
ROUTER_TAG: Final[str] = "goal"

#: Media type the four unsafe routes must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Largest goal-layer body the transport reads.
#:
#: A goal statement is a type, a title, an outcome and at most one provenance field; a target
#: revision is two identifier lists. Neither is a document, so 8 KiB — the bound the plan writes
#: use — is generous. The path-change preview carries versions and an optional note, and the apply
#: carries the frozen preview, so the same cap admits both with room to spare. Widening it would be
#: a decision, not an incident.
MAX_GOAL_BODY_BYTES: Final[int] = 8 * 1024

#: Status a read answers with, because it returned or derived the document.
READ_STATUS: Final[int] = status.HTTP_200_OK

#: Status a write answers with, because it committed or replayed a version.
WRITTEN_STATUS: Final[int] = status.HTTP_200_OK

#: Safe message the unsafe routes carry when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "a goal request must be submitted as application/json; the request declared another media type"
)

#: Safe message the unsafe routes carry when the body is over its cap; it names the ceiling only.
OVERSIZE_MESSAGE: Final[str] = (
    f"the goal request is larger than the {MAX_GOAL_BODY_BYTES}-byte body limit; shorten it and "
    "submit again"
)

#: Description of the 401 every route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the four unsafe routes document.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid and nothing was "
    "written."
)

#: Description of the 404 every route documents.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, goal, path or plan version with that identifier is visible to the caller. An "
    "identifier of another account or journey and an unknown identifier are answered identically."
)

#: Description of the 409 the four unsafe routes document.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The goal, the path or a pinned input moved on from the version the request states, so the "
    "code is `STALE_VERSION` with both versions in its details; nothing was written."
)

#: Description of the 413 the four unsafe routes document.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)

#: Description of the 415 the four unsafe routes document.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)

#: Description of the 422 the goal statement documents.
REJECTED_GOAL_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the goal contract, or the goal cannot be built from reviewed "
    "material: an unknown member, a missing title or outcome, a label that is not a reviewed "
    "template slug, or a provenance the stated goal type does not allow. Nothing was written and "
    "the rejected value is never echoed."
)

#: Description of the 422 the target revision documents.
REJECTED_TARGETS_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the revision contract, or the revision cannot be applied: an "
    "unknown member, an empty revision, one skill both added and removed, a repeated identifier, "
    "an uncatalogued added skill, or a removal of a target the goal does not carry. Nothing was "
    "written and the rejected value is never echoed."
)

#: Description of the 422 the three derived reads document.
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path does not satisfy the identifier grammar, or the derivation cannot answer: a target "
    "outside the reviewed catalogue, a cyclic prerequisite graph, a pinned version the journey "
    "does not hold, or a plan version that is not approved. Nothing was written."
)

#: Description of the 422 the preview and apply document.
REJECTED_CHANGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the change contract, or the change cannot be derived: an unknown "
    "member, a version that is not a positive integer, a preview whose stated path version differs "
    "from the approval's, or a gap the derivation cannot order. Nothing was written and the "
    "rejected value is never echoed."
)

#: Description of the 500 every route documents.
INTERNAL_RESPONSE_DESCRIPTION: Final[str] = (
    "The application holds no composed goal surface, or a stored row no longer decodes. Either is "
    "a start-up or data defect reported as a generic failure; no submitted value, goal text or "
    "path content is echoed."
)

#: One non-blank response string; every rendered document name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class GoalEnvelope(StrictModel):
    """Success envelope of a goal read or write.

    Attributes:
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The stored goal version with its labelled targets.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: Goal


class GoalGapEnvelope(StrictModel):
    """Success envelope of the goal-gap read.

    Attributes:
        status: Always `complete`.
        result: The derived gap: its pins, its four state counts and one item per skill.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: GoalGap


class PathEnvelope(StrictModel):
    """Success envelope of a path read or change application.

    Attributes:
        status: Always `complete`.
        result: The derived or stored path version with its ordered steps.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: SkillPathVersion


class PathProgressEnvelope(StrictModel):
    """Success envelope of the path-progress read.

    Attributes:
        status: Always `complete`.
        result: The progress document: the step fold, and no skill measure.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PathProgressResult


class ProgressCheckEnvelope(StrictModel):
    """Success envelope of the step-skip write: the fold the recorded event leaves behind.

    The skipped step is reported through the same `ProgressCheck` the progress read publishes, and
    not through a receipt of the write. A caller therefore renders the authoritative fold after the
    skip instead of patching the row it just wrote, so a step's state stays the engine's decision.

    Attributes:
        status: Always `complete`.
        result: The refreshed fold: the pins, the watermark, one state per step key, the next step
            and its reason. The skipped step reports the reason that was recorded.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: ProgressCheck


class SkipStepRequest(StrictModel):
    """Request body of the step-skip route: the path version, a reason and an optional expectation.

    The step key is deliberately **not** a member: it is the route's path segment, so one request
    cannot name two steps. Everything else is the operation's own `SkipPathStepPayload` restated
    without that field, because the engine payload carries it and a body member would be a second
    spelling of the address.

    Attributes:
        path_version: Path version the skip is recorded against. It must be the journey's current
            path version, or the call is `STALE_VERSION` and nothing is written.
        reason: The learner's own words when they gave a reason, bounded to the contract's reason
            length. `None` records the fixed sentence rather than an unexplained skip.
        expected_version: Optional second statement of the path version the caller believes is
            current. When given it must agree with `path_version`.
    """

    path_version: RecordVersion
    reason: StepReason | None = None
    expected_version: RecordVersion | None = None

    @model_validator(mode="after")
    def _both_version_statements_agree(self) -> Self:
        """Require the optional expectation to repeat the version the skip is filed under.

        Returns:
            The validated body unchanged.

        Raises:
            ValueError: If the two disagree. A skip names one path version, so a body stating two
                is refused here rather than resolved on the caller's behalf.
        """
        if self.expected_version is None or self.expected_version == self.path_version:
            return self
        raise ValueError(
            "a step skip names one path version; the expectation and the recorded version have to "
            "agree (ADR-014 §7)."
        )


class PathChangePreviewEnvelope(StrictModel):
    """Success envelope of the path-change preview.

    Attributes:
        status: Always `complete`.
        result: The read-only difference the change would make; nothing was written.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PathChangePreview


#: Request body the goal statement route publishes.
GOAL_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The goal the learner states: its closed type, its title and outcome, at most one "
        "provenance field (a saved job snapshot for a role goal, or a reviewed template slug for a "
        "project or new-stack goal) and the version they last saw. No member names an owner or a "
        "journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": SetGoalPayload.model_json_schema()}},
}

#: Request body the target revision route publishes.
GOAL_TARGETS_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "One revision of the goal's targets: the canonical skills to add and to remove, the "
        "learner's own action when they state one, and the goal version they last saw. The two "
        "identifier lists are disjoint and the revision changes at least one target. No member "
        "names an owner or a journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": EditGoalTargetsPayload.model_json_schema()}},
}

#: Request body the path-change preview route publishes.
PREVIEW_CHANGE_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The change the learner is asking about: the path version they are looking at, the goal "
        "and profile versions it is aimed at, their new weekly availability when the change is "
        "about time, and their optional note. No member names an owner or a journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": PathChangeRequest.model_json_schema()}},
}

#: Request body the path-change apply route publishes.
APPLY_CHANGE_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The approval of one preview: the frozen preview the learner reviewed, carried whole so "
        "nothing about the change is retyped, the path version the approval was given against, and "
        "the approval itself. A declination is not representable. No member names an owner or a "
        "journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": ApplyPathChangePayload.model_json_schema()}},
}


#: Request body the step-skip route publishes.
STEP_SKIP_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "One skipped validation step: the path version the skip is recorded against, the learner's "
        "own reason when they gave one, and optionally the same path version stated again as the "
        "version they expect. The step key travels in the path segment, so no body member can name "
        "a different step than the address does, and no member names an owner, a journey or a step "
        "state: a skip records the learner's act and the fold decides the state."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": SkipStepRequest.model_json_schema()}},
}


#: Description of the 422 the step-skip write documents.
REJECTED_SKIP_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the skip contract, or the skip cannot be recorded: an unknown "
    "member, a reason over its length bound, two disagreeing path versions, a step key the current "
    "path does not carry, a step whose kind is not a validation step, or a step already skipped "
    "under another path version. Nothing was written and the rejected value is never echoed."
)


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
        raise ValueError("a goal route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> JourneyRecord:
    """Prove the journey exists in the caller's scope before a read or a write.

    The check is the scoped journey projection read, so a journey of another owner, a journey that
    does not exist and a journey this owner does not hold raise the identical `NotFoundFailure`. It
    is also what lets the four unsafe routes refuse a foreign journey before they read a body.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Returns:
        The journey as the typed projection reports it.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    return store.read_journey(scope, _bound_journey(scope))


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
            resolved.
        limit: Largest body the caller will accept, in bytes.

    Returns:
        The body, or `None` when the declared or the streamed size exceeded `limit`. On a refusal
        the stream is closed, so no further chunk is read and nothing partial reaches a surface.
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


async def _read_json_body(request: Request) -> bytes:
    """Read one bounded JSON body, refusing another declared type or an oversize one.

    Every unsafe route states this gate once: the media type is checked before a byte is read, the
    stream is capped while it is read, and neither refusal parses anything. It runs only after the
    session, the CSRF check and the journey's ownership resolved, which is what keeps a foreign
    journey from learning anything about its body.

    Args:
        request: Request whose body is read once and never logged or echoed.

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
    body = await _bounded_body(request, MAX_GOAL_BODY_BYTES)
    if body is None:
        raise ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            OVERSIZE_MESSAGE,
            details={"field": "body", "limit": MAX_GOAL_BODY_BYTES},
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


def _validated[PayloadT: StrictModel](body: bytes, model: type[PayloadT]) -> PayloadT:
    """Validate one bounded body against a route's own request model.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.
        model: The operation's registered payload model, so the route validates exactly what the
            operation will validate again rather than a second documented shape.

    Returns:
        The validated payload document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not match
            the model. The details carry the rejected field's name when it is identifier-shaped and
            never the submitted value.
    """
    try:
        return model.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


@router.get(
    "/{journey_id}/goal",
    response_model=GoalEnvelope,
    status_code=READ_STATUS,
    operation_id="readJourneyGoal",
    summary="Read the journey's goal",
    description=(
        "Read the current goal version of the journey: its closed type, title, outcome, the "
        "reviewed template it pins when it was built from one, the graph version its targets were "
        "resolved against, its labels and its targets. Each target names a canonical skill with "
        "the basis that says where the requirement came from: only a job-requirement target is an "
        "employer requirement, and every template or learner-added target is labelled inferred. A "
        "journey of another account and a journey with no goal are answered identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def read_journey_goal_route(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> GoalEnvelope:
    """Read the goal inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the stored goal version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or its goal is not visible in this scope.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored row no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    goal = surface.read_goal(scope)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GoalEnvelope(result=goal)


@router.post(
    "/{journey_id}/goal",
    response_model=GoalEnvelope,
    status_code=WRITTEN_STATUS,
    operation_id="setJourneyGoal",
    summary="State the journey's goal",
    description=(
        "State one goal and append it as an immutable version at the version the learner expects. "
        "The type decides provenance, not difficulty: a role goal may name the journey's saved job "
        "snapshot and derives employer targets from it, while a project or new-stack goal names a "
        "reviewed template and derives inferred targets, pinning that template's own document "
        "version. An unknown template slug and an invisible snapshot are typed refusals that write "
        "nothing. The request is unsafe, so it must echo the session's CSRF token; a version that "
        "is not the stored one is refused as stale with both versions and nothing written."
    ),
    openapi_extra={"requestBody": GOAL_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_GOAL_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
async def set_journey_goal(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> GoalEnvelope:
    """State one goal for the authenticated owner's journey.

    The journey is proved first, then the body is read here — one bounded chunk at a time — and
    only then is the surface called on the threadpool, because the save reads the stored version,
    derives its targets from reviewed material and commits in one short transaction.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the committed or replayed goal version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a body that fails its contract; nothing is written.
        ConflictFailure: `STALE_VERSION` (409) when the stated version is not the stored one.
        PermissionFailure: `UNAUTHENTICATED` (401) or `ACCESS_DENIED` (403) before this handler.
    """
    _require_journey(store, scope)
    payload = _validated(await _read_json_body(request), SetGoalPayload)
    goal = await run_in_threadpool(surface.set_goal, scope, payload)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GoalEnvelope(result=goal)


@router.put(
    "/{journey_id}/goal-targets",
    response_model=GoalEnvelope,
    status_code=WRITTEN_STATUS,
    operation_id="editJourneyGoalTargets",
    summary="Revise the journey's goal targets",
    description=(
        "Apply one add-and-remove revision of the goal's targets and append it as a new immutable "
        "version, keeping the goal's statement and provenance unchanged. Removing a target writes "
        "a new version without it and deletes no employer requirement: the gap then reports that "
        "requirement as uncovered by the learner's choice, so one version records one decision. An "
        "uncatalogued added skill, a removal of a target the goal does not carry and a stale "
        "expected version are typed refusals that write nothing. The request is unsafe, so it must "
        "echo the session's CSRF token."
    ),
    openapi_extra={"requestBody": GOAL_TARGETS_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_TARGETS_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
async def edit_journey_goal_targets(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> GoalEnvelope:
    """Apply one target revision to the authenticated owner's goal.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the new goal version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no goal or is not this owner's.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422); an uncatalogued added skill is `UNKNOWN_REFERENCE` (422).
            Nothing is written.
        ConflictFailure: `STALE_VERSION` (409) when the stated version is not the stored one.
        PermissionFailure: `UNAUTHENTICATED` (401) or `ACCESS_DENIED` (403) before this handler.
    """
    _require_journey(store, scope)
    payload = _validated(await _read_json_body(request), EditGoalTargetsPayload)
    goal = await run_in_threadpool(surface.edit_goal_targets, scope, payload)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GoalEnvelope(result=goal)


@router.get(
    "/{journey_id}/goal-gap",
    response_model=GoalGapEnvelope,
    status_code=READ_STATUS,
    operation_id="readJourneyGoalGap",
    summary="Read the journey's goal gap",
    description=(
        "Derive and file the goal gap: the goal's targets plus their prerequisite closure, minus "
        "accepted evidence at each target's stated depth and scope. Every skill is reported in "
        "exactly one of `evidenced`, `missing`, `unknown` or `self_reported`, and the four are "
        "never merged: a self-report is a claim rather than evidence, and narrow or partial work "
        "leaves a skill missing with the reason stating what remains uncovered. The document is "
        "pinned to the goal, graph, profile and policy versions and the event watermark it was "
        "computed from, and the counts are derived from its own items. It carries no percentage, "
        "no score and no confidence figure."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def read_journey_goal_gap(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> GoalGapEnvelope:
    """Derive the goal gap inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the derived gap, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no goal or pins an absent version.
        ConflictFailure: `STALE_VERSION` (409) if storage already holds a gap at a newer watermark.
        ValidationFailure: `UNKNOWN_REFERENCE` (422) for a target outside the reviewed catalogue,
            `POLICY_REJECTED` (422) when the owner holds no profile version to pin.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    gap = surface.read_goal_gap(scope, DeriveGoalGapPayload())
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GoalGapEnvelope(result=gap)


@router.get(
    "/{journey_id}/path",
    response_model=PathEnvelope,
    status_code=READ_STATUS,
    operation_id="readJourneyPath",
    summary="Read the journey's learning path",
    description=(
        "Derive the deterministic learning path from the ordered goal gap. Every gap item that is "
        "not evidenced becomes at least one step and no evidenced item becomes any: missing and "
        "unknown items get study, practice and assessment steps, and a self-reported item gets a "
        "single validation step rather than a silent skip. The steps are a topological order over "
        "the reviewed prerequisite graph, with the goal's own priority and target order as the "
        "tie-break, and the document publishes the goal, graph, profile and policy versions it was "
        "derived from plus a content hash over exactly its steps, so two derivations at the same "
        "pins can be compared rather than guessed at. An unordered or cyclic graph is a typed "
        "refusal that writes nothing."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def read_journey_path(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> PathEnvelope:
    """Read the learning path inside the caller's owner and journey, filing what it derives.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the stored path version, uncacheable. The first unpinned read of
        a journey files version 1 and answers it; a later read at the same pins answers that row
        unchanged.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no goal, pinned version or gap.
        ConflictFailure: `STALE_VERSION` (409) if a pinned gap watermark is not the stored one.
        ValidationFailure: `UNKNOWN_REFERENCE` (422) for a skill outside the catalogue,
            `INVALID_DOCUMENT` (422) when the reachable prerequisite graph is cyclic.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    path = surface.read_path(scope, DeriveLearningPathPayload())
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PathEnvelope(result=path)


@router.get(
    "/{journey_id}/path/progress",
    response_model=PathProgressEnvelope,
    status_code=READ_STATUS,
    operation_id="readJourneyPathProgress",
    summary="Read the journey's step progress",
    description=(
        "Read the recorded step progress of one path version: one state per step key, where `done` "
        "means what the step's own kind says it means — a completed reading or session for a study "
        "or practice step, an accepted evaluation for an assessment step, and an independent "
        "accepted judgement for a validation step — plus the step the learner should open next and "
        "the reason it is that one. A blocked or skipped step states its reason, and a step whose "
        "work is recorded is reported as recorded even when the plan moved under it. The document "
        "is pinned to the path and goal versions and the event watermark it was folded at, and "
        "carries no percentage and no minutes arithmetic. A step state never promotes a skill: "
        "this read publishes no skill state, no evidence and no proficiency, so a completed step "
        "cannot be read as a demonstrated skill. A threaded path version that is not the current "
        "one, a journey of another account and an unknown journey are answered identically. The "
        "result carries two documents that are never merged: the step fold above, and the US-14 "
        "progress report — learning minutes as the approved plan's estimate rather than elapsed "
        "time, planned and completed activity counts, attempt and accepted-judgement counts, and "
        "one evidence-linked row per stored skill state with separate `demonstrated`, "
        "`needs_review` and `not_assessed` totals. A `done` step never appears as a demonstrated "
        "skill, because a step state and a skill state are different vocabularies. An optional "
        "`path_version` and `plan_version` pin exactly the fold's versions, so a step state "
        "recorded against an earlier path stays readable after a change was applied."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def read_journey_path_progress(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
    path_version: Annotated[RecordVersion | None, Query(ge=1)] = None,
    plan_version: Annotated[RecordVersion | None, Query(ge=1)] = None,
) -> PathProgressEnvelope:
    """Fold the step progress and report the US-14 metrics, as two separate documents.

    Both members come from the one journey scope and neither is derived from the other, so a `done`
    step is published as a step state and never as a skill state.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.
        path_version: Exact path version to fold, or `None` for the journey's current one.
        plan_version: Exact approved plan version to read, or `None` for the active one.

    Returns:
        The success envelope with the progress document, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no such path or plan, identical to
            an unknown journey.
        ConflictFailure: `STALE_VERSION` (409) if the plan version read is not an approved one.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored row no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    fold, report = surface.read_path_progress(
        scope, GetProgressPayload(path_version=path_version, plan_version=plan_version)
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PathProgressEnvelope(
        result=PathProgressResult(progress_check=fold, progress_report=report)
    )


@router.post(
    "/{journey_id}/path/preview-change",
    response_model=PathChangePreviewEnvelope,
    status_code=READ_STATUS,
    operation_id="previewJourneyPathChange",
    summary="Preview a change to the journey's path",
    description=(
        "Report what a requested change to the path would do, writing nothing: the step keys it "
        "would add, remove and reorder, the net change in the path's rough minute budget when it "
        "alters one, and the evidence and rubrics the change would touch. The request names the "
        "path version the learner is looking at together with the goal and profile versions the "
        "change is aimed at, and a path version that is not the stored one is refused as stale "
        "with both versions and nothing written. Nothing is deleted by a preview: affected "
        "evidence stays addressable. The request is unsafe, so it must echo the session's CSRF "
        "token even though the preview stores nothing."
    ),
    openapi_extra={"requestBody": PREVIEW_CHANGE_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_CHANGE_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
async def preview_journey_path_change(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> PathChangePreviewEnvelope:
    """Preview one path change inside the caller's owner and journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the read-only difference, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no stored path, goal, pinned version
            or gap.
        ConflictFailure: `STALE_VERSION` (409) when the stated path version is not the current one.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422); nothing is written in any of them.
        PermissionFailure: `UNAUTHENTICATED` (401) or `ACCESS_DENIED` (403) before this handler.
    """
    _require_journey(store, scope)
    change = _validated(await _read_json_body(request), PathChangeRequest)
    preview = await run_in_threadpool(surface.preview_path_change, scope, change)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PathChangePreviewEnvelope(result=preview)


@router.post(
    "/{journey_id}/path/apply-change",
    response_model=PathEnvelope,
    status_code=WRITTEN_STATUS,
    operation_id="applyJourneyPathChange",
    summary="Apply an approved change to the journey's path",
    description=(
        "Store the path the learner approved: the frozen preview is carried whole, so what is "
        "applied is exactly the difference they reviewed and nothing about the change is retyped. "
        "The request also states the path version the approval was given against, and the engine "
        "refuses a version that is neither the stored current one nor its already applied "
        "successor, or whose recomputed difference is no longer the approved one, so a goal or "
        "profile that moved since the preview cannot be approved by an old diff. The stored "
        "document is the derivation's own at the approved version's successor, and prior paths "
        "stay readable. The request is unsafe, so it must echo the session's CSRF token."
    ),
    openapi_extra={"requestBody": APPLY_CHANGE_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_CHANGE_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
async def apply_journey_path_change(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> PathEnvelope:
    """Apply one approved path change inside the caller's owner and journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the stored path version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no stored path, goal, profile
            version or gap.
        ConflictFailure: `STALE_VERSION` (409) when the approval's path version moved on or the
            recomputed difference is not the approved one; nothing is written.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422); nothing is written in any of them.
        PermissionFailure: `UNAUTHENTICATED` (401) or `ACCESS_DENIED` (403) before this handler.
    """
    _require_journey(store, scope)
    approval = _validated(await _read_json_body(request), ApplyPathChangePayload)
    path = await run_in_threadpool(surface.apply_path_change, scope, approval)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PathEnvelope(result=path)


@router.post(
    "/{journey_id}/path/steps/{step_key}/skip",
    response_model=ProgressCheckEnvelope,
    status_code=WRITTEN_STATUS,
    operation_id="skipJourneyPathStep",
    summary="Record that a validation step was skipped",
    description=(
        "Record that the learner chose to skip one validation step, stating why, and answer the "
        "refreshed step progress. A skip is a learner act recorded as one journal event rather "
        "than an edit of a step: it passes no state, no minutes and no skill, and the fold this "
        "route returns is the authoritative answer to what the step's state now is. The skipped "
        "step stays explicitly unvalidated — the skill it teaches is never promoted by skipping it "
        "— and the document is pinned to the path and goal versions and the event watermark it "
        "was folded at, and carries no percentage, no score and no minutes arithmetic. A skip is "
        "offered only on a validation step; a step whose kind is study, practice or assessment is "
        "finished by doing its work. The request must echo the session's CSRF token, and a path "
        "version that is not the current one is refused as stale with both versions and nothing "
        "written. A step key the current path does not carry, a journey of another account and an "
        "unknown journey are answered identically. Recording the same skip twice appends no second "
        "event: a repeat answers the same document."
    ),
    openapi_extra={"requestBody": STEP_SKIP_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_SKIP_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
async def skip_journey_path_step(
    request: Request,
    response: Response,
    step_key: str,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(plan_record_store)],
    surface: Annotated[GoalSurface, Depends(application_goal_surface)],
) -> ProgressCheckEnvelope:
    """Record one skipped validation step inside the caller's owner and journey.

    The journey is proved first, so a foreign or unknown journey is one `NOT_FOUND` for every body
    alike and no byte of the request is decoded for it. The body is then read here, bounded, and
    merged with the path segment into the operation's own payload, and the write runs off the event
    loop because it opens one short write transaction.

    Args:
        request: Request whose body is read once, bounded and never logged or echoed.
        response: Response the no-store header is attached to.
        step_key: Step key from the path, merged into the operation's payload rather than trusted
            as a body member. The engine proves it against the path the journey carries.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed goal surface this application serves.

    Returns:
        The success envelope with the refreshed step fold, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the step key is not visible in the
            caller's scope. Both are answered identically.
        ConflictFailure: `STALE_VERSION` (409) when the stated path version is not the current one;
            nothing is written.
        PermissionFailure: `POLICY_REJECTED` (422) when the step's kind is not a validation step or
            it is already skipped under another path version; `UNAUTHENTICATED` (401) without a
            session and `ACCESS_DENIED` (403) without the session's `X-CSRF-Token` are raised
            before this handler runs.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a body that fails its contract; nothing is written.
    """
    _require_journey(store, scope)
    body = _validated(await _read_json_body(request), SkipStepRequest)
    payload = SkipPathStepPayload(
        step_key=step_key,
        path_version=body.path_version,
        reason=body.reason,
        expected_version=body.expected_version,
    )
    fold = await run_in_threadpool(surface.skip_path_step, scope, payload)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return ProgressCheckEnvelope(result=fold)


__all__ = [
    "APPLY_CHANGE_REQUEST_BODY",
    "GOAL_REQUEST_BODY",
    "GOAL_TARGETS_REQUEST_BODY",
    "MAX_GOAL_BODY_BYTES",
    "PREVIEW_CHANGE_REQUEST_BODY",
    "ROUTER_PREFIX",
    "ROUTER_TAG",
    "STEP_SKIP_REQUEST_BODY",
    "router",
]
