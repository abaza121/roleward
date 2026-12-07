"""Unmounted skill-profile routes: read the owner's profile, and save one version of it.

Two paths under `/api/v1`, the transport mapping plan §7.3 and the technical design propose for the
one durable onboarding record (ADR-014 §3; ADR-015 §3; D-26):

* **`GET /api/v1/skill-profile`** reads the caller's current profile version: its version, the
  self-reported skills with their closed level, experience claims and optional note, the learner's
  corrections and the instant it was saved.
* **`PUT /api/v1/skill-profile`** appends one immutable version at the version the learner expects.
  It requires a CSRF-bearing unsafe request, states the expected version and is bounded in bytes.

The owner is the whole scope, and no journey can be named
------------------------------------------------─────────
A profile belongs to its owner and outlives any single journey, so neither path carries a journey
segment and neither handler reads a `journey_id` from a query parameter, a header or a body. The
scope comes from `principal_scope`, which derives it from the session alone; the body is closed to
unknown fields, so a submission that names an owner or a journey is a `422` naming the field and
nothing is read. That is the transport half of "the owner comes from `Scope`, never from the
payload": a caller cannot read or write somebody else's profile because there is no field, path
segment or parameter in which to name one.

A self-report is never evidence
------------------------------
Nothing here can promote a skill. `SkillProfileVersion` carries a closed `SelfReportedLevel` and no
skill state, no evidence identifier and no proficiency score, so the document this router publishes
has no field an evidence claim could occupy. A saved level sets a starting point and a priority and
never satisfies a prerequisite; the gap reports a claimed skill as `self_reported` and the path
gives it a `validate` step, and both of those read the version this router stores rather than a
projection derived here.

Scope and CSRF are resolved before a byte of the body is read
-------------------------------------------------------------
`PUT` declares no body parameter. FastAPI reads and decodes a declared body *before* it solves the
dependencies, which would make a malformed body a `422` for a caller with no session; reading the
body inside the handler reverses that. The handler therefore depends on `principal_scope` — which,
for an unsafe method, checks `X-CSRF-Token` through H1's `require_session` — proves the owner, and
only then reads the body by hand, bounded, with a declared media type. A request with no session, a
mismatched CSRF token, an oversize body and a wrong declared type are each refused without parsing
anything the caller sent, and a refused save writes nothing.

The expected version makes a concurrent save a refusal, not a silent overwrite
-----------------------------------------------------------------------------
The body states the version the learner last saw, or `null` for a first save. The comparison and the
`STALE_VERSION` refusal (with both versions in its allowlisted details) are the engine's, decided
before any instant is read, so a stale save writes nothing. This router does not compare versions
itself: it passes the validated payload to the operation and renders the typed failure.

Bounded bodies
--------------
A save is capped at `MAX_PROFILE_BODY_BYTES` — 8 KiB, the bound the plan writes use. A profile is a
list of canonical identifiers with a closed level each, a bounded note and a bounded corrections
list, so 8 KiB admits a large profile with room to spare while keeping one request from being
unbounded. The cap is enforced while streaming and by a `Content-Length` pre-check, so an oversize
body is refused without reading a further byte.

This module adds no route to `api/routes/__init__.py`
----------------------------------------------------
`create_app` mounts none of these routes, so the committed `openapi.json` and the generated
TypeScript client are unchanged by this card. The mount card (W5.09a) binds the composed profile
surface on `app.state` under `PROFILE_SURFACE_ATTRIBUTE`, includes this router and regenerates both
artefacts. A request that reached either path through the real factory today is a start-up defect
reported as `INTERNAL` rather than a missing profile.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import aclosing
from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import StringConstraints, ValidationError
from starlette.concurrency import run_in_threadpool

from roleward.api.auth import principal_scope
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.profile import ProfileSurface, application_profile_surface
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.skill_profile import SkillProfileVersion
from roleward.engine.runtime.errors import ErrorDetails, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.operation_registry import SaveSkillProfilePayload

#: Prefix both profile routes carry. They are `/api/v1` roots rather than journey sub-resources,
#: because a profile belongs to its owner and outlives any single journey.
ROUTER_PREFIX: Final[str] = "/api/v1"

#: Tag both routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "profile"

#: Path both routes are published under, relative to `ROUTER_PREFIX`.
#:
#: FastAPI joins a route's path to the router's prefix, so stating the published address here too
#: would serve `/api/v1/api/v1/skill-profile`. The prefix and this segment are the two halves of the
#: one published path, and the test suite asserts the joined result rather than either half.
PROFILE_PATH: Final[str] = "/skill-profile"

#: Media type the save must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Largest profile body the transport reads.
#:
#: A profile is a list of canonical identifiers with a closed level each, a bounded note of 500
#: characters and a bounded corrections list, so 8 KiB — the bound the plan writes use — admits a
#: large profile while keeping one request from being unbounded. The engine's own per-field limits
#: still apply to the decoded document, so the transport cap widens no content rule.
MAX_PROFILE_BODY_BYTES: Final[int] = 8 * 1024

#: Status the read answers with, because it returned the stored version.
READ_STATUS: Final[int] = status.HTTP_200_OK

#: Status the save answers with, because it appended or replayed a version.
SAVED_STATUS: Final[int] = status.HTTP_200_OK

#: Safe message the save carries when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "a skill-profile save must be submitted as application/json; the request declared another "
    "media type"
)

#: Safe message the save carries when the body is over its cap; it names the ceiling only.
OVERSIZE_MESSAGE: Final[str] = (
    f"the skill-profile save is larger than the {MAX_PROFILE_BODY_BYTES}-byte body limit; shorten "
    "it and submit again"
)

#: Description of the 401 both routes document.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope. A profile belongs to its "
    "owner, so a session is the whole requirement and no journey narrows it."
)

#: Description of the 403 the save documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid and nothing was "
    "written."
)

#: Description of the 404 the read documents.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "This owner holds no profile version. The failure is argument-less, so it states no owner, no "
    "version and no content."
)

#: Description of the 409 the save documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The version the save states is not the stored one, so the code is `STALE_VERSION` with both "
    "versions in its details and nothing was written. Reload the profile and submit the version "
    "you now hold."
)

#: Description of the 413 the save documents.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)

#: Description of the 415 the save documents.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)

#: Description of the 422 the save documents.
REJECTED_WRITE_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the save contract, or it names a skill the reviewed catalogue does "
    "not hold. A body that names an owner or a journey is refused as an unknown field. Nothing was "
    "written and the rejected value is never echoed."
)

#: Description of the 500 both routes document.
INTERNAL_RESPONSE_DESCRIPTION: Final[str] = (
    "The application holds no composed profile surface, or a stored version no longer decodes. "
    "Either is a start-up or data defect reported as a generic failure; no submitted value, owner "
    "or profile content is echoed."
)

#: One non-blank response string; every rendered document name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class SkillProfileEnvelope(StrictModel):
    """Success envelope of both profile routes.

    Attributes:
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The stored profile version: its version, its self-reported skills, the learner's
            corrections and the instant it was saved.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: SkillProfileVersion


#: Request body the save route publishes.
#:
#: The route reads its body by hand so scope and CSRF resolve first, which means no body parameter
#: exists for FastAPI to describe. Declaring the same model's schema here keeps the published
#: document truthful and lets the mount card regenerate the client mechanically.
PROFILE_SAVE_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The profile version the learner states: their self-reported skills with the closed level "
        "each, any corrections, and the version they last saw. No member names an owner or a "
        "journey, because the session's own owner is the whole scope of a profile."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": SaveSkillProfilePayload.model_json_schema()}},
}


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
            only read and it happens after the session and the CSRF check resolved.
        limit: Largest body the caller will accept, in bytes.

    Returns:
        The body, or `None` when the declared or the streamed size exceeded `limit`. On a refusal
        the stream is closed, so no further chunk is read and nothing partial reaches a parser.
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


def _save_payload(body: bytes) -> SaveSkillProfilePayload:
    """Validate one bounded save body into the operation's own payload document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated save document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document, does not match
            the model, or names a skill the reviewed catalogue does not hold. The details carry the
            rejected field's name when it is identifier-shaped and never the submitted value.
    """
    try:
        return SaveSkillProfilePayload.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


@router.get(
    PROFILE_PATH,
    response_model=SkillProfileEnvelope,
    status_code=READ_STATUS,
    operation_id="readSkillProfile",
    summary="Read the caller's skill profile",
    description=(
        "Read the current version of the signed-in owner's self-reported skill profile: its "
        "version, one entry per skill with its canonical identifier, closed self-reported level, "
        "the experience claims behind it and the learner's optional note, plus the learner's own "
        "corrections and the instant the version was saved. A self-report is a starting point and "
        "a priority hint only: the document carries no skill state, no evidence identifier and no "
        "proficiency score, and nothing in it promotes a skill. A profile belongs to its owner and "
        "not to a journey, so there is no journey segment and no parameter to narrow it, and an "
        "owner with no saved version is refused with the same argument-less failure regardless of "
        "whose profile was asked for."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
def read_skill_profile(
    response: Response,
    scope: Annotated[Scope, Depends(principal_scope)],
    surface: Annotated[ProfileSurface, Depends(application_profile_surface)],
) -> SkillProfileEnvelope:
    """Read the authenticated owner's current profile version.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner authorisation derived from the session alone; it names no journey.
        surface: The composed profile surface this application serves.

    Returns:
        The success envelope with the stored profile version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if this owner holds no profile version. The failure is
            argument-less, so it cannot be used to probe another account.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored version no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    version = surface.read_skill_profile(scope)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return SkillProfileEnvelope(result=version)


@router.put(
    PROFILE_PATH,
    response_model=SkillProfileEnvelope,
    status_code=SAVED_STATUS,
    operation_id="saveSkillProfile",
    summary="Save one version of the caller's skill profile",
    description=(
        "Append one immutable version of the signed-in owner's self-reported skill profile. The "
        "body states the skills with their closed self-reported level, any corrections and the "
        "version the learner last saw (`null` for a first save); a version that is not the stored "
        "one is refused as stale with both versions and nothing written, so a concurrent save is a "
        "refusal rather than a silent overwrite. The request is an unsafe method, so it must echo "
        "the session's CSRF token in `X-CSRF-Token`. Saving writes one profile version and nothing "
        "else: no evidence record, no projection and no journal event, because a self-report is "
        "never evidence. No member names an owner or a journey, and an unknown member is refused "
        "as an unknown field rather than read."
    ),
    openapi_extra={"requestBody": PROFILE_SAVE_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
        500: {"model": FailureEnvelope, "description": INTERNAL_RESPONSE_DESCRIPTION},
    },
)
async def save_skill_profile(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(principal_scope)],
    surface: Annotated[ProfileSurface, Depends(application_profile_surface)],
) -> SkillProfileEnvelope:
    """Append one profile version for the authenticated owner.

    The session and the CSRF token are resolved first — they are dependencies, so they run before
    this handler — and only then is the body read here, one bounded chunk at a time. The expected
    version is compared by the operation, not by this route, so a stale save writes nothing.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner authorisation derived from the session alone; it names no journey.
        surface: The composed profile surface this application serves.

    Returns:
        The success envelope with the committed or replayed profile version, uncacheable.

    Raises:
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415) for another declared type,
            `PAYLOAD_TOO_LARGE` (413) past the cap — both before the body is parsed — or
            `INVALID_DOCUMENT` (422) for a body that does not satisfy the model or names a skill
            outside the reviewed catalogue. Nothing is written in every one of those cases.
        ConflictFailure: `STALE_VERSION` (409) when the stated version is not the stored one, with
            both versions in the allowlisted details.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    if _media_type(request) != JSON_MEDIA_TYPE:
        raise ValidationFailure(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            MEDIA_TYPE_MESSAGE,
            details={"field": "content_type"},
        )
    body = await _bounded_body(request, MAX_PROFILE_BODY_BYTES)
    if body is None:
        raise ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            OVERSIZE_MESSAGE,
            details={"field": "body", "limit": MAX_PROFILE_BODY_BYTES},
        )
    payload = _save_payload(body)
    # The save reads the current version, compares the expectation and appends in one short
    # transaction, so it runs off the event loop and a concurrent read is still served.
    version = await run_in_threadpool(surface.save_skill_profile, scope, payload)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return SkillProfileEnvelope(result=version)


__all__ = [
    "MAX_PROFILE_BODY_BYTES",
    "PROFILE_PATH",
    "PROFILE_SAVE_REQUEST_BODY",
    "ROUTER_PREFIX",
    "ROUTER_TAG",
    "SkillProfileEnvelope",
    "router",
    "read_skill_profile",
    "save_skill_profile",
]
