"""Authenticated gap review routes: one versioned decision and the reviewed analysis read.

Two paths under `/api/v1/journeys/{journey_id}`, taking the transport mapping that plan §4 and the
technical design propose for the review (`PUT /api/v1/journeys/{id}/gap-review`):

* **`PUT /gap-review`** applies one learner intent — `confirm`, `correct` or `remove` — to one
  stored gap analysis at the version the learner read. It requires an `Idempotency-Key`, so a
  retried submission replays the receipt the first attempt committed instead of writing a second
  reviewed version, and the same key with a different body is the existing `IDEMPOTENCY_CONFLICT`.
* **`GET /gap-review/{gap_id}`** reads one stored analysis version, which is what a reload of the
  review panel needs: the current version carries the decision, and asking for an earlier version
  reports the superseded history that the review left untouched. An optional `version` query selects
  that exact record version; without it the current one is read.

This router is **mounted**. `create_app` includes it in every environment, beside the analysis
router it was mounted with, so the committed OpenAPI document and the generated client carry both
of its paths and the deployed surface serves them. `tests/api/test_i1_review.py` still mounts it on
a minimal authenticated application, which is also how the card's acceptance is exercised without
the sign-in flow the full application requires.

Scope and CSRF come from the session, never the body
---------------------------------------------------
Both routes depend on `review_scope`, which resolves the authenticated principal from the session
cookie — and, for the unsafe method, checks `X-CSRF-Token` — through the H1 dependencies and then
binds the path's journey to that owner. The request model refuses an owner, journey, run or replay
key field outright, so nothing a caller writes can widen its own scope: the owner comes only from
the session, the journey only from the path, and the key only from the header. A foreign journey and
an unknown one are answered with the identical `NOT_FOUND` body, status and headers, because the
service proves the journey inside its scope-filtered statement and no second lookup decides
existence.

Stale and replay are distinct, typed answers
--------------------------------------------
A decision stated against a version the store no longer holds is `STALE_VERSION` (409) with both
versions in the allowlisted details, and nothing is written: the reviewed versions, their
supersession pointers, the idempotency row and the operation run are one transaction, so a refused
review leaves no partial record. A replay of the same key returns the stored receipt — the same run
identifier, versions and correction, with `replayed` set — and writes nothing. Neither answer
carries learner text, a stored payload or an excerpt, and the failure bodies are the shared envelope
every other refusal uses.

Why the body is declared rather than read by hand
-------------------------------------------------
The input routes read their bodies by hand because an upload must not be buffered for a request with
no session. This body is a small JSON document, so it is declared: FastAPI decodes it before it
solves the session dependency, which fixes the order of two refusals. A body that is not decodable
JSON is refused `422` first, with the same body for every caller and without a session lookup; a
decodable body without a session is then refused `401`, and one whose session carries no matching
`X-CSRF-Token` is refused `403`, before any field is validated. Scope is still proved before any
store read: the handler builds the scope from the session and the path and resolves the journey
inside its scope-filtered statements, so no refusal can report whether a mapping exists. The
response carries `Cache-Control: no-store` because a reviewed mapping and the learner's own note are
private preparation state.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import StringConstraints
from sqlalchemy import Engine

from roleward.adapters.persistence.sqlite.commit import SqliteCommitter
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.auth import application_engine, principal_scope
from roleward.api.errors import FailureEnvelope
from roleward.api.i1_review import (
    GapReviewPayload,
    GapReviewReadResult,
    GapReviewRequest,
    GapReviewResult,
    GapReviewService,
    build_review_service,
    utc_now,
)
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.ids import GapId, JourneyId, RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.ingestion import mint_run_id

#: Prefix both review routes carry. The review paths are a sub-resource of the journey rather than
#: a second `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag both routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "review"

#: Status a decision answers with, because it committed or replayed a reviewed version.
REVIEWED_STATUS: Final[int] = status.HTTP_200_OK

#: Description of the 401 both routes document.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the decision route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 both routes document.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey or analysis with that identifier is visible to the caller. An identifier of "
    "another account and an unknown identifier are answered identically."
)

#: Description of the 409 the decision route documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The analysis or profile changed since the version the request asserts, so the code is "
    "`STALE_VERSION` with both versions in its details, or the idempotency key already committed a "
    "different request; nothing was written either way."
)

#: Description of the 422 both routes document.
REJECTED_REQUEST_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the review contract — an unknown intent, a missing "
    "correction field, a version that is not a positive integer — or the request cannot be applied "
    "to this analysis; nothing was written. The rejected value is never echoed."
)

#: One non-blank response string; every rendered identifier and policy version uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class GapReviewEnvelope(StrictModel):
    """Success envelope of one applied review decision.

    Attributes:
        operation: Registered operation that produced the reviewed versions, `review_analysis`.
        run_id: Operation run identifier of the attempt that committed the review, or of the
            original attempt on a replay.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The reviewed analysis and profile versions, the correction and the changed input
            references.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: GapReviewResult


class GapReviewReadEnvelope(StrictModel):
    """Success envelope of one reviewed analysis read.

    Attributes:
        status: Always `complete`.
        result: The stored analysis version, with its record version, whether it is current and the
            reviewed profile a further correction must name.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: GapReviewReadResult


def review_scope(scope: Annotated[Scope, Depends(principal_scope)], journey_id: JourneyId) -> Scope:
    """Bind the path's journey to the owner the session proved.

    Args:
        scope: Owner-scoped authorisation scope derived from the session cookie; an unsafe request
            has already had its `X-CSRF-Token` checked.
        journey_id: Journey named by the path, validated as a `journey:<uuid7>` value.

    Returns:
        `Scope(owner_id=<session owner>, journey_id=<path journey>)`. The owner comes only from the
        session and the journey only from the path, so no body, query parameter or header can name
        either; whether that journey is the owner's is decided by the scope-filtered statements that
        follow, never by this function.
    """
    return Scope(owner_id=scope.owner_id, journey_id=journey_id)


def gap_review_service(
    engine: Annotated[Engine, Depends(application_engine)],
) -> GapReviewService:
    """Provide one gap review service per request over the application's engine.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        The composed service over a store and a commit path bound to that engine. Constructing it
        opens no connection, so a request refused for a missing session never creates a database
        file.
    """
    return build_review_service(
        store=SqliteRecordStore(engine),
        committer=SqliteCommitter(engine),
        new_run_id=mint_run_id,
        clock=utc_now,
    )


@router.put(
    "/{journey_id}/gap-review",
    response_model=GapReviewEnvelope,
    status_code=REVIEWED_STATUS,
    operation_id="reviewJourneyGap",
    summary="Apply one confirm, correct or remove decision",
    description=(
        "Apply the learner's decision about one gap analysis at the version they read: confirm it "
        "as proposed, correct it with their own self-reported statement and the claims that "
        "statement rests on, or remove it from the applicable set while its history stays "
        "readable. Both the reviewed analysis and the profile version that records the "
        "correction are committed in one transaction with the idempotency receipt. A repeated "
        "request with the "
        "same Idempotency-Key returns the receipt the first attempt committed; a decision stated "
        "against a superseded version is refused as a stale version and writes nothing."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def review_journey_gap(
    body: GapReviewRequest,
    response: Response,
    scope: Annotated[Scope, Depends(review_scope)],
    idempotency_key: IdempotencyKeyHeader,
    service: Annotated[GapReviewService, Depends(gap_review_service)],
) -> GapReviewEnvelope:
    """Apply one learner decision to one analysis of the authenticated owner's journey.

    Args:
        body: The learner's decision, validated by the service's own request model.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` header value that makes the decision replayable. It is
            taken only from the header, so the body cannot choose the key a retry is compared with.
        service: Gap review service bound to the application's engine.

    Returns:
        The success envelope with the reviewed versions and the correction, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope,
            identical to an unknown identifier.
        ConflictFailure: `STALE_VERSION` (409) with both versions when the analysis or the profile
            moved on from the version the request asserts, or `IDEMPOTENCY_CONFLICT` (409) when the
            key already committed a different request; nothing was written.
        ValidationFailure: `INVALID_DOCUMENT` (422) when the body states no applicable intent or
            the decision cannot be applied to this analysis.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    served = service.review(scope, GapReviewPayload(idempotency_key=idempotency_key, request=body))
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GapReviewEnvelope(
        operation=served.envelope.operation,
        run_id=served.envelope.run_id,
        result=served.document,
    )


@router.get(
    "/{journey_id}/gap-review/{gap_id}",
    response_model=GapReviewReadEnvelope,
    operation_id="readJourneyGapReview",
    summary="Read the reviewed gap analysis",
    description=(
        "Read one stored version of a gap analysis: its classification, basis, mapping, cited "
        "claims and review status, with the record version it is and whether a newer one exists. "
        "When a review has been committed for it, the read also reports the reviewed profile "
        "identifier and that profile's current version, which is the version a further "
        "correction must state; both are read from the committed correction and never from the "
        "caller. Without a version the current one is read, which is what a reload of the review "
        "panel shows; with one, a superseded version is read exactly as it was stored. An "
        "analysis of another journey, of another account and an unknown identifier are answered "
        "identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def read_journey_gap_review(
    gap_id: GapId,
    response: Response,
    scope: Annotated[Scope, Depends(review_scope)],
    service: Annotated[GapReviewService, Depends(gap_review_service)],
    version: Annotated[int | None, Query(ge=1)] = None,
) -> GapReviewReadEnvelope:
    """Read one analysis version inside the caller's owner and journey.

    Args:
        gap_id: Analysis to read, from the path, validated as a `gap:<uuid7>` value.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        service: Gap review service bound to the application's engine.
        version: Exact record version to read, or `None` for the current one.

    Returns:
        The success envelope with the stored analysis, its record version, whether it is current
        and the reviewed profile a correction must extend, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey or the analysis version is not visible in
            this owner and journey, identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if the stored row is not a version-2 gap
            analysis.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    result = service.reviewed(scope, gap_id, version)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return GapReviewReadEnvelope(result=result)
