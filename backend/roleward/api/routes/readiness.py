"""Unmounted progress and readiness routes: the next action and the coverage report.

Two paths under `/api/v1/journeys`, the transport mapping the technical design proposes for the
readiness view (`GET /api/v1/journeys/{id}/readiness`):

* **`GET /{journey_id}/progress`** reads the one activity the learner should work on next with the
  evidence-linked reason it is next. PRD's dashboard lists "next action, remaining time, activity
  progress"; this is that next action, and it is the same branch `get_readiness` uses, so the two
  reads can never disagree about which activity comes next.
* **`GET /{journey_id}/readiness`** reads the coverage report: one row per explicit employer
  requirement with its priority, its closed coverage value, the evidence behind it, a review flag
  and a reason, plus the same next action and the counts a dashboard shows beside it.

Both are reads that file a derived cache row
-------------------------------------------
`get_next_action` and `get_readiness` store their result in the `projections` cache keyed by the
plan version and the journal watermark, so a repeated read of an already-folded view writes nothing
and a fold at a newer watermark replaces the older row. This is derived state: the report is
reproducible from the records it names, and no plan, requirement, objective or evidence record is
written by either read. That is why both routes are safe reads with no CSRF check and no replay
key — a browser refreshes a dashboard with a plain `GET`, and the container still carries
`Cache-Control: no-store` because the content is private preparation state.

An optional version pins what the caller is reading
---------------------------------------------------
`plan_version` is an optional query parameter, and it is exact: the caller who states a version is
reporting on the version they read, not on whatever the journey's active pointer holds now. Without
it the report covers the active approved version. A version that is absent, superseded or belongs to
another journey is refused by the surface inside its scoped statements, so "not yours" and "does not
exist" are the identical `NOT_FOUND`. A version still in proposal state is `POLICY_REJECTED`: a
draft can never be reported as the plan in force.

What the documents deliberately cannot carry
-------------------------------------------
No percentage, no score and no hiring probability appear anywhere: the report counts requirements,
not skills, and every coverage is one of `adequate`, `partial` or `missing`, with `missing` used for
an unknown mapping rather than upgraded. No model narration is included, because this operation
calls no model and a narrative could not upgrade a row. No source excerpt, CV line, private note or
provider identifier is representable, and no refusal echoes a submitted value.

This router is **unmounted**. `create_app` does not include it, so importing the application exposes
no progress or readiness path and the committed `openapi.json` is unchanged by this module. The
acceptance suite includes it on a minimal authenticated application, which is how the card is proven
without the mount card's decision.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Response, status
from pydantic import StringConstraints
from sqlalchemy import Engine

from roleward.api.auth import application_engine
from roleward.api.errors import FailureEnvelope
from roleward.api.readiness import (
    ReadinessSurface,
    application_readiness_surface,
)
from roleward.api.routes.assessment import require_journey
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.engine.contracts.assessment import ReadinessReport
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime.operation_registry import NextActionReport

#: Prefix both readiness routes carry. The paths are a sub-resource of the journey rather than a
#: second `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag both routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "readiness"

#: Status a readiness read answers with, because it returned the folded view.
READ_STATUS: Final[int] = status.HTTP_200_OK

#: Description of the 401 both routes document.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 404 both routes document.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, approved plan version or record with that identifier is visible to the caller. An "
    "identifier of another account or journey and an unknown identifier are answered identically."
)

#: Description of the 409 both routes document.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "Storage already holds this view at a newer journal watermark, so the code is `STALE_VERSION` "
    "with both versions in its details and the older fold is not written over the newer one."
)

#: Description of the 422 both routes document.
REJECTED_REQUEST_RESPONSE_DESCRIPTION: Final[str] = (
    "The query does not satisfy the contract — a version that is not a positive integer — or the "
    "request cannot be reported on this plan: a version still in draft, or a job that states no "
    "explicit requirement. No view is returned and the rejected value is never echoed."
)

#: One non-blank response string; every rendered document name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class ProgressEnvelope(StrictModel):
    """Success envelope of the next-action read.

    Attributes:
        status: Always `complete`.
        result: The recommendation report, pinned to the approved plan version and watermark it was
            folded at. `next_action` is `None` when nothing in the plan is schedulable.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NextActionReport


class ReadinessEnvelope(StrictModel):
    """Success envelope of the readiness read.

    Attributes:
        status: Always `complete`.
        result: The coverage report with one row per explicit requirement, the same next action the
            progress read selects and the counts a dashboard shows.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: ReadinessReport


def readiness_record_store(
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


@router.get(
    "/{journey_id}/progress",
    response_model=ProgressEnvelope,
    status_code=READ_STATUS,
    operation_id="readJourneyProgress",
    summary="Read the next activity to work on",
    description=(
        "Read the one activity of the approved plan the learner should work on next, with the "
        "reason it comes next and the evidence that motivated it. The published order is review "
        "first, then a missing essential requirement, then the smallest partial gap, then the "
        "earliest unfinished activity, and the recommendation never reschedules the programme. "
        "The result is pinned to the plan version and the journal watermark it was folded at; "
        "`next_action` is absent when every scheduled activity's objectives are demonstrated or "
        "the "
        "plan schedules none, which is an honest empty answer rather than an invented task."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def read_journey_progress(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(readiness_record_store)],
    surface: Annotated[ReadinessSurface, Depends(application_readiness_surface)],
    plan_version: Annotated[int | None, Query(ge=1)] = None,
) -> ProgressEnvelope:
    """Read one next-action recommendation inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed readiness surface this application serves.
        plan_version: Exact approved plan version to answer from, or `None` for the active one.

    Returns:
        The success envelope with the recommendation, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no approved plan or no record at the
            pinned version, identical to an unknown identifier.
        ConflictFailure: `STALE_VERSION` (409) if storage already holds a recommendation at a newer
            watermark; the cache never moves backwards.
        ValidationFailure: `POLICY_REJECTED` (422) when the named version is not approved.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored input or cache row no longer
            decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    require_journey(store, scope)
    report = surface.next_action(scope, plan_version)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return ProgressEnvelope(result=report)


@router.get(
    "/{journey_id}/readiness",
    response_model=ReadinessEnvelope,
    status_code=READ_STATUS,
    operation_id="readJourneyReadiness",
    summary="Read the readiness report",
    description=(
        "Read the evidence-linked readiness report of one approved plan version: one row per "
        "explicit employer requirement with its essential, desirable or uncertain priority, its "
        "`adequate`, `partial` or `missing` coverage, the accepted evidence behind it, a review "
        "flag "
        "when that evidence is disputed, and a reason that points at evidence or explains its "
        "absence. Inferred topics stay outside the denominator and an unknown mapping is "
        "`missing`, "
        "never `adequate`. The report carries counts and closed states only — no percentage, no "
        "score and no hiring probability — and states that readiness is preparation evidence "
        "rather "
        "than a prediction."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def read_journey_readiness(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(readiness_record_store)],
    surface: Annotated[ReadinessSurface, Depends(application_readiness_surface)],
    plan_version: Annotated[int | None, Query(ge=1)] = None,
) -> ReadinessEnvelope:
    """Read one readiness report inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed readiness surface this application serves.
        plan_version: Exact approved plan version to report on, or `None` for the active one.

    Returns:
        The success envelope with the coverage report, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey holds no approved plan or no record at the
            pinned version, identical to an unknown identifier.
        ConflictFailure: `STALE_VERSION` (409) if storage already holds a report at a newer
            watermark; an older fold never overwrites a newer one.
        ValidationFailure: `POLICY_REJECTED` (422) when the named version is not approved or the job
            states no explicit requirement, so inferred topics cannot form the denominator.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored input or cache row no longer
            decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    require_journey(store, scope)
    report = surface.readiness(scope, plan_version)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return ReadinessEnvelope(result=report)


__all__ = [
    "NonBlankText",
    "ProgressEnvelope",
    "READ_STATUS",
    "ROUTER_PREFIX",
    "ROUTER_TAG",
    "ReadinessEnvelope",
    "read_journey_progress",
    "read_journey_readiness",
    "readiness_record_store",
    "router",
]
