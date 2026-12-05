"""Journey routes: create, list, read and replace one account's journey.

Four paths under `/api/v1/journeys`, and every one of them takes its authorisation from the H1
session dependencies:

* **`POST /api/v1/journeys`** creates the account's one active journey. It requires an
  `Idempotency-Key` header, so a retried form submission replays the original commit instead of
  creating a second journey; the same key with a different form is a 409 and writes nothing.
* **`GET /api/v1/journeys`** lists the authenticated owner's journeys, newest change first. The
  order is decided in SQL, so two calls with the same state return the same page.
* **`GET /api/v1/journeys/{journey_id}`** reads one journey, including the full constraints a
  resumed form is rebuilt from. A journey of another account and an identifier nobody holds produce
  the identical 404 body, headers and status; the routes never answer 403 for a foreign identifier.
* **`PATCH /api/v1/journeys/{journey_id}`** replaces the title and constraints, taking
  `expected_version` in the body. A stale version is a 409 `STALE_VERSION` carrying both versions
  and writes nothing.

Every route depends on `principal_scope`, so a request without a session cookie is refused before a
statement runs, and an unsafe request without the session's `X-CSRF-Token` is refused by
`require_session` before the handler is entered. No route accepts an owner or journey identifier
from a body: the request models refuse those fields, and the scope is always the session's.

A journey response describes private preparation state, so every success carries
`Cache-Control: no-store`, matching the authentication responses.

The wire shapes follow the rest of the API: a success is `{status: "complete", result,
schema_version}` and a failure is the shared failure envelope. Failures are raised as typed
`RolewardError`s by the service and commit path and rendered by the one error handler, so a 404, a
409 or a 422 needs no body-building here.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Header, Request, Response, status
from pydantic import Field, StringConstraints
from sqlalchemy import Engine

from roleward.api.auth import application_engine, principal_scope
from roleward.api.errors import FailureEnvelope
from roleward.api.journeys import (
    CreateJourneyRequest,
    JourneyDetail,
    JourneyService,
    JourneySummary,
    UpdateJourneyRequest,
    utc_text,
)
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.telemetry import TelemetryEvent, emit_domain_event
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.ids import JourneyId
from roleward.engine.contracts.journey import JourneyConstraints, JourneyMode
from roleward.engine.contracts.scope import Scope

#: Prefix every journey route carries. The collection lives at the prefix itself, so a client
#: calls `/api/v1/journeys` without a trailing slash and the API answers without a redirect.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag the four routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "journeys"

#: Header a create or update must present so a retry replays instead of writing again.
IDEMPOTENCY_KEY_HEADER: Final[str] = "Idempotency-Key"

#: Shortest accepted idempotency key, in characters.
IDEMPOTENCY_KEY_MIN_LENGTH: Final[int] = 8

#: Longest accepted idempotency key, in characters.
IDEMPOTENCY_KEY_MAX_LENGTH: Final[int] = 128

#: Characters an idempotency key may use. It is a caller-chosen identifier, so it is restricted
#: to the URL-safe set rather than accepting arbitrary text that would reach a table and a log.
#: The pattern is anchored: pydantic matches it anywhere in the value, so an unanchored class would
#: accept `bad key` because `bad` matches.
IDEMPOTENCY_KEY_PATTERN: Final[str] = r"^[A-Za-z0-9._~-]+$"

#: Status a create answers with, because it committed a journey.
CREATED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Description of the 401 every journey route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 an unsafe journey route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 the journey detail and update routes document.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey with that identifier is visible to the caller. An identifier of another account "
    "and an unknown identifier are answered identically."
)

#: Description of the 409 a create or update documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The idempotency key already committed a different request, or the journey changed since the "
    "version the request asserts; nothing was written."
)

#: Description of the 422 every journey route documents.
REJECTED_REQUEST_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path, header or derived constraints do not satisfy the journey contract, or the "
    "account already has an active journey; nothing was written."
)

#: Idempotency key header type: required, bounded and restricted to safe identifier characters.
#:
#: Declaring the rules on the parameter means a missing, too short or malformed key is rejected by
#: the same request-validation path as a bad body, so it becomes a 422 naming
#: `header.Idempotency-Key` with no database statement run.
IdempotencyKeyHeader = Annotated[
    str,
    Header(
        alias=IDEMPOTENCY_KEY_HEADER,
        min_length=IDEMPOTENCY_KEY_MIN_LENGTH,
        max_length=IDEMPOTENCY_KEY_MAX_LENGTH,
        pattern=IDEMPOTENCY_KEY_PATTERN,
    ),
]

#: One non-blank response string; every identifier, title and rendered instant uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class JourneyDetailResult(StrictModel):
    """The journey document a create, read or update returns.

    Attributes:
        journey_id: Journey identifier (`journey:<uuid7>`) the client uses to resume it.
        title: Display title, trimmed and never blank.
        status: Stored journey status; `active` for every journey H2 writes.
        constraints: The authoritative record's frozen constraints — mode, start, horizon, explicit
            weekly minutes and the optional total cap — so a resumed form can be rebuilt exactly.
        hours_per_week: The declared full-week study hours.
        final_week_capacity_minutes: Explicit capacity of the partial final week, if supplied.
        updated_at: ISO-8601 UTC instant of the last change, with a `Z` suffix.
        version: Record and projection version of this view; a replacement sends it back as
            `expected_version`.
    """

    journey_id: JourneyId
    title: NonBlankText
    status: NonBlankText
    constraints: JourneyConstraints
    hours_per_week: Annotated[int, Field(ge=1)]
    final_week_capacity_minutes: Annotated[int, Field(ge=0)] | None
    updated_at: NonBlankText
    version: Annotated[int, Field(ge=1)]


class JourneySummaryResult(StrictModel):
    """One entry of the journey list.

    Attributes:
        journey_id: Journey identifier.
        title: Display title.
        status: Stored journey status.
        mode: Preparation mode.
        target_date: Deadline, or `None` for a duration-bound journey.
        hours_per_week: Declared weekly hours.
        capacity_minutes: Exact per-week capacity in minutes, first week first.
        updated_at: ISO-8601 UTC instant of the last change, with a `Z` suffix.
        version: Projection version of the view.
    """

    journey_id: JourneyId
    title: NonBlankText
    status: NonBlankText
    mode: JourneyMode
    target_date: date | None
    hours_per_week: Annotated[int, Field(ge=1)]
    capacity_minutes: tuple[Annotated[int, Field(ge=0)], ...]
    updated_at: NonBlankText
    version: Annotated[int, Field(ge=1)]


class JourneyListResult(StrictModel):
    """Result payload of the journey list.

    Attributes:
        journeys: The caller's journeys, newest `updated_at` first with ties broken by
            `journey_id`; empty when the account has none.
    """

    journeys: tuple[JourneySummaryResult, ...]


class JourneyEnvelope(StrictModel):
    """Success envelope of a single-journey response.

    Attributes:
        status: Always `complete`; a client reads one field to choose the failure envelope instead.
        result: The journey document.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: JourneyDetailResult


class JourneyListEnvelope(StrictModel):
    """Success envelope of the journey list response.

    Attributes:
        status: Always `complete`.
        result: The list payload.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: JourneyListResult


def _detail_result(detail: JourneyDetail) -> JourneyDetailResult:
    """Map one service view onto the wire document.

    Args:
        detail: View the service read back inside the caller's scope.

    Returns:
        The response result, with the timestamp rendered as ISO-8601 UTC ending in `Z`.
    """
    return JourneyDetailResult(
        journey_id=detail.journey_id,
        title=detail.title,
        status=detail.status,
        constraints=detail.constraints,
        hours_per_week=detail.hours_per_week,
        final_week_capacity_minutes=detail.final_week_capacity_minutes,
        updated_at=utc_text(detail.updated_at),
        version=detail.version,
    )


def _summary_result(summary: JourneySummary) -> JourneySummaryResult:
    """Map one list entry onto the wire document.

    Args:
        summary: Entry the owner-scoped list read returned.

    Returns:
        The response result, with the timestamp rendered as ISO-8601 UTC ending in `Z`.
    """
    return JourneySummaryResult(
        journey_id=summary.journey_id,
        title=summary.title,
        status=summary.status,
        mode=summary.mode,
        target_date=summary.target_date,
        hours_per_week=summary.hours_per_week,
        capacity_minutes=summary.capacity_minutes,
        updated_at=utc_text(summary.updated_at),
        version=summary.version,
    )


def _detail_envelope(response: Response, detail: JourneyDetail) -> JourneyEnvelope:
    """Mark a single-journey response uncacheable and build its envelope.

    Args:
        response: Response the header is attached to.
        detail: Journey the service returned.

    Returns:
        The success envelope carrying the journey document.
    """
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return JourneyEnvelope(result=_detail_result(detail))


def journey_service(engine: Annotated[Engine, Depends(application_engine)]) -> JourneyService:
    """Provide one journey service per request.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A service bound to that engine. Constructing it opens no connection, so a request refused
        for a missing session never creates a database file.
    """
    return JourneyService(engine)


@router.post(
    "",
    response_model=JourneyEnvelope,
    status_code=CREATED_STATUS,
    operation_id="createJourney",
    summary="Create the account's journey",
    description=(
        "Commit the account's one active journey from the US-04 form: mode, start date, exactly "
        "one horizon, weekly hours and an optional total cap. The weekly capacity in minutes and "
        "the study-week count are derived and validated here, and the record, its read-model row "
        "and the idempotency receipt are written in one transaction. A repeated request with the "
        "same key returns the same journey; a second active journey is refused."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION,
        },
        403: {
            "model": FailureEnvelope,
            "description": CSRF_RESPONSE_DESCRIPTION,
        },
        409: {
            "model": FailureEnvelope,
            "description": CONFLICT_RESPONSE_DESCRIPTION,
        },
        422: {
            "model": FailureEnvelope,
            "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION,
        },
    },
)
def create_journey(
    payload: CreateJourneyRequest,
    response: Response,
    request: Request,
    scope: Annotated[Scope, Depends(principal_scope)],
    idempotency_key: IdempotencyKeyHeader,
    service: Annotated[JourneyService, Depends(journey_service)],
) -> JourneyEnvelope:
    """Create one journey for the authenticated owner.

    Args:
        payload: Validated US-04 form; `owner_id`, `journey_id` and `status` are refused fields.
        response: Response the no-store header is attached to.
        request: Request the domain event is correlated by; it carries no form value.
        scope: Owner-scoped authorisation scope derived from the session cookie.
        idempotency_key: Header value that makes the create replayable.
        service: Journey service bound to the application's engine.

    Returns:
        The success envelope with the created journey, uncacheable.

    Raises:
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) when the form or the derived constraints
            are refused, or `POLICY_REJECTED` (422) when the account already has an active journey.
            Nothing was written in either case.
        IdempotencyConflictFailure: `IDEMPOTENCY_CONFLICT` (409) when the key already committed a
            different form. Nothing was written.
        ConflictFailure: `STALE_VERSION` (409) if the minted identifier already exists in a scope
            this caller cannot see, reported like any other stale version.
        NotFoundFailure: `NOT_FOUND` (404) if a replay's stored identifier is no longer visible.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    journey = service.create(scope, payload, idempotency_key)
    # Emitted after the service returned the committed journey, so a refused create reports only its
    # own request event. A replay of an already-committed key reports none: the service says which
    # path answered, and a retry must not be counted as a second create (finding F-16).
    emit_domain_event(
        request,
        TelemetryEvent.JOURNEY_CREATED,
        status_code=CREATED_STATUS,
        replayed=journey.replayed,
    )
    return _detail_envelope(response, journey)


@router.get(
    "",
    response_model=JourneyListEnvelope,
    operation_id="listJourneys",
    summary="List the account's journeys",
    description=(
        "List every journey of the authenticated owner, newest change first with ties broken by "
        "journey identifier. Another account's journeys are never listed."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION,
        },
    },
)
def list_journeys(
    response: Response,
    scope: Annotated[Scope, Depends(principal_scope)],
    service: Annotated[JourneyService, Depends(journey_service)],
) -> JourneyListEnvelope:
    """List the authenticated owner's journeys.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner-scoped authorisation scope derived from the session cookie.
        service: Journey service bound to the application's engine.

    Returns:
        The success envelope with `{"journeys": [...]}` in the documented order, uncacheable. An
        account with no journey receives an empty list rather than a failure.

    Raises:
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored projection row cannot be typed;
            the row was changed outside the commit path.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler
            runs.
    """
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return JourneyListEnvelope(
        result=JourneyListResult(
            journeys=tuple(_summary_result(summary) for summary in service.list(scope))
        )
    )


@router.get(
    "/{journey_id}",
    response_model=JourneyEnvelope,
    operation_id="readJourney",
    summary="Read one journey",
    description=(
        "Read one journey of the authenticated owner, including the full constraints a resumed "
        "form is rebuilt from. An identifier of another account is answered exactly like an "
        "unknown one."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION,
        },
        404: {
            "model": FailureEnvelope,
            "description": NOT_FOUND_RESPONSE_DESCRIPTION,
        },
        422: {
            "model": FailureEnvelope,
            "description": (
                "The journey identifier is not a `journey:<uuid7>` value; the failure names the "
                "path parameter and nothing was read."
            ),
        },
    },
)
def read_journey(
    journey_id: JourneyId,
    response: Response,
    scope: Annotated[Scope, Depends(principal_scope)],
    service: Annotated[JourneyService, Depends(journey_service)],
) -> JourneyEnvelope:
    """Read one journey the authenticated owner holds.

    Args:
        journey_id: Journey to read, from the path.
        response: Response the no-store header is attached to.
        scope: Owner-scoped authorisation scope derived from the session cookie.
        service: Journey service bound to the application's engine.

    Returns:
        The success envelope with the journey document, uncacheable. Reading it again returns the
        same constraints and version, which is what "resume" means.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey does not exist or belongs to another
            owner; both are one body, one status and one set of headers.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if the stored record no longer decodes as
            a journey.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler
            runs.
    """
    return _detail_envelope(response, service.read(scope, journey_id))


@router.patch(
    "/{journey_id}",
    response_model=JourneyEnvelope,
    operation_id="updateJourney",
    summary="Replace one journey's title and constraints",
    description=(
        "Replace the journey's title and constraint fields as a whole, asserting the version the "
        "client last read. The new record version and its read-model row are written in one "
        "transaction; a stale version is refused with both versions and nothing is written."
    ),
    responses={
        401: {
            "model": FailureEnvelope,
            "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION,
        },
        403: {
            "model": FailureEnvelope,
            "description": CSRF_RESPONSE_DESCRIPTION,
        },
        404: {
            "model": FailureEnvelope,
            "description": NOT_FOUND_RESPONSE_DESCRIPTION,
        },
        409: {
            "model": FailureEnvelope,
            "description": CONFLICT_RESPONSE_DESCRIPTION,
        },
        422: {
            "model": FailureEnvelope,
            "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION,
        },
    },
)
def update_journey(
    journey_id: JourneyId,
    payload: UpdateJourneyRequest,
    response: Response,
    request: Request,
    scope: Annotated[Scope, Depends(principal_scope)],
    idempotency_key: IdempotencyKeyHeader,
    service: Annotated[JourneyService, Depends(journey_service)],
) -> JourneyEnvelope:
    """Replace one journey's title and constraints.

    Args:
        journey_id: Journey to replace, from the path.
        payload: Validated US-04 form plus `expected_version`.
        response: Response the no-store header is attached to.
        request: Request the domain event is correlated by; it carries no title or identifier.
        scope: Owner-scoped authorisation scope derived from the session cookie.
        idempotency_key: Header value that makes the update replayable.
        service: Journey service bound to the application's engine.

    Returns:
        The success envelope with the journey at its new version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey does not exist or belongs to another
            owner; both answer identically.
        ConflictFailure: `STALE_VERSION` (409) with `expected_version` and `actual_version` when the
            journey changed since it was read, or `IDEMPOTENCY_CONFLICT` (409) when the key already
            committed a different request. Nothing was written in either case.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) when the form or the derived constraints
            are refused, including an `owner_id` or `journey_id` in the body.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    journey = service.update(scope, journey_id, payload, idempotency_key)
    # Emitted after the new record version committed, so a stale or conflicting update reports
    # only its own request event. A replay of an already-committed key reports none: the service
    # answered from the stored receipt, which is not a second change (finding F-16).
    emit_domain_event(
        request,
        TelemetryEvent.JOURNEY_UPDATED,
        status_code=status.HTTP_200_OK,
        replayed=journey.replayed,
    )
    return _detail_envelope(response, journey)
