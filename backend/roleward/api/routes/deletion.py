"""Unmounted deletion routes: remove a journey or an account, and return the hashed receipt.

Two paths share one scoped, confirmed deletion surface:

* **`DELETE /journeys/{journey_id}`** removes the journey and every derived row it owns in one
  transaction — records, events, operation runs and their checkpoints, idempotency keys, plan
  documents, notebooks, lessons, passages and their lexical index rows, projections, spend rows and
  the journey row — and answers the hashed receipt that transaction wrote. The shared catalog and
  the public or owner-scoped sources that are not journey-owned stay byte for byte.
* **`DELETE /account`** removes every journey of the authenticated owner with the same inventory,
  then the credential, every session and the receipts written before it, and answers the hashed
  account receipt. The session cookie stops authenticating and the `owners` anchor stays only to
  scope the receipt that proves the deletion. The account comes from the session, never from the
  body, so the route holds no owner identifier a caller could point at another account.

The request states the version and the confirmation
---------------------------------------------------
The body is `{"expected_version": <positive integer>, "confirmed": true}`. The expected version is
the one the learner was looking at — a journey version on the journey route, an owner's account
*generation* on the account route (the highest journey version the account reports) — so data that
changed after the decision is refused as `STALE_VERSION` with both versions and nothing is removed.
The confirmation is `Literal[True]`: a missing flag and a `false` one are refused by the request
model before any surface is called, so this router cannot execute an unconfirmed deletion, and the
explicit second act PRD US-17 requires stands beside the destructive verb. A body that adds an
owner, a journey, an account or a replay key is refused as an unknown member, because the target is
the one the path and the session bound.

A foreign journey and an unknown one are one answer
--------------------------------------------------
The route depends on `journey_scope`, which reads the authenticated principal from the session
cookie, checks `X-CSRF-Token` on this unsafe method and binds the path's journey to that owner. It
then proves the journey through its scope-filtered projection *before* reading a byte of the body,
and the surface filters on the same scope inside the one write transaction, so a journey of another
account, a journey that never existed and a journey this owner does not hold produce the identical
`NOT_FOUND` body, status and headers — with the request's body never decoded (D-06/T22).

The receipt is the only value returned
--------------------------------------
`DeletionReceipt` counts rows per inventory family and carries the digest of its own contents, and
no private payload is representable in it. The route publishes it unchanged in the standard success
envelope with the operation name and the run that committed the deletion. A storage failure rolls
the transaction back and is reported as `INVALID_DOCUMENT` (422), never as a partial success, and
the `journey_deleted` telemetry event is emitted only after the commit with the operation and the
status only.

The seam I4.09 extends
----------------------
Account deletion is a different target with the same shape: an owner-scoped scope, an expected
version and the same confirmation. I4.09 adds `delete_account` to `DeletionSurface` and one route to
this router at `ACCOUNT_DELETION_PATH`, reusing `DeletionConfirmationBody`, `read_json_body`,
`validate_body` and `principal_scope` rather than a second body reader or a second tag, and
answering its own envelope because an account deletion names no journey for the journey envelope to
report. That is why the router carries the `/api/v1` prefix and each route owns its `/journeys` or
`/account` path: X.10 includes this router once and both routes arrive mounted.

The closed telemetry inventory has no account-deletion event yet, so the account route emits none;
X.10 adds the event with its allowlist row rather than this card inventing a code outside it.

This router is **unmounted**. `create_app` does not include it, so importing the application exposes
no deletion path and the committed `openapi.json` is unchanged by this module. The acceptance suite
includes it on a minimal authenticated application, which is how the card is proven without the
mount card's decision.

Success is never cached: a deletion answer describes private account state, so it carries
`Cache-Control: no-store`.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import StringConstraints
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.api.auth import application_engine, principal_scope
from roleward.api.deletion import (
    ACCOUNT_DELETION_OPERATION,
    ACCOUNT_DELETION_PATH,
    DELETION_SURFACE_ATTRIBUTE,
    JOURNEY_DELETION_OPERATION,
    MAX_DELETION_BODY_BYTES,
    DeletionConfirmationBody,
    DeletionResult,
    DeletionSurface,
    application_deletion_surface,
)
from roleward.api.errors import FailureEnvelope
from roleward.api.routes.assessment import read_json_body, require_journey, validate_body
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.telemetry import TelemetryEvent, emit_domain_event
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.deletion import DeletionReceipt, DeletionTarget
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import JourneyId, RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime.errors import ValidationFailure

#: Prefix every deletion route carries.
#:
#: The router itself is prefixed with `/api/v1` rather than `/api/v1/journeys`, because I4.09's
#: account deletion lives at `/api/v1/account` on this same router. Each route therefore owns its
#: own resource path, and X.10 includes one router for both targets.
ROUTER_PREFIX: Final[str] = "/api/v1"

#: Tag every deletion route shares in the OpenAPI document.
ROUTER_TAG: Final[str] = "deletion"

#: Path the journey deletion carries under the router prefix.
JOURNEY_PATH: Final[str] = "/journeys/{journey_id}"

#: Media type the unsafe route must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Status a deletion answers with, because the transaction committed and wrote its receipt.
DELETED_STATUS: Final[int] = status.HTTP_200_OK

#: Safe message the route carries when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "a deletion must be submitted as application/json; the request declared another media type"
)

#: Safe message the route carries when the body is over its cap.
OVERSIZE_MESSAGE: Final[str] = (
    f"the deletion request is larger than the {MAX_DELETION_BODY_BYTES}-byte body limit; it states "
    "one expected version and one confirmation flag"
)

#: Description of the 401 the route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 the route documents.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey with that identifier is visible to the caller. An identifier of another account "
    "and "
    "an unknown identifier are answered identically, and neither decodes a request body."
)

#: Description of the account route's 404, which is one denial whichever account was named.
ACCOUNT_NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No account is visible to the caller. An account already removed and one that never existed "
    "are answered identically, and neither decodes a request body."
)

#: Description of the 409 the route documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The journey changed since the version the request asserts, so the code is `STALE_VERSION` "
    "with "
    "both versions in its details and nothing was removed."
)

#: Description of the 413 the route documents.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was removed."
)

#: Description of the 415 the route documents.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "removed."
)

#: Description of the 422 the route documents.
REJECTED_REQUEST_RESPONSE_DESCRIPTION: Final[str] = (
    "The body does not satisfy the deletion contract — a missing or false confirmation, a version "
    "that is not a positive integer, or an unknown member such as an owner or a journey — or "
    "storage "
    "refused a row and rolled the transaction back. Nothing was removed and the rejected value is "
    "never echoed."
)

#: One non-blank response string; every rendered operation name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

#: Request body the route publishes.
#:
#: The route reads its body by hand so scope resolves first, which means no body parameter exists
#: FastAPI to describe. Declaring the same model's schema here keeps the published document truthful
#: and lets the mount card regenerate the client mechanically.
DELETION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The journey version the learner last saw and the explicit confirmation. The journey "
        "itself "
        "is the one the path and the session bound, and no member names an owner, a journey, an "
        "account or a replay key."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": DeletionConfirmationBody.model_json_schema()}},
}

#: Request body the account route publishes.
ACCOUNT_DELETION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The account generation the learner last saw and the explicit confirmation. The account "
        "is the session's owner, never a value in this body, so no member can name another "
        "account."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": DeletionConfirmationBody.model_json_schema()}},
}

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class JourneyDeletionEnvelope(StrictModel):
    """Success envelope of one journey deletion.

    Attributes:
        operation: Registered operation that committed the deletion, `delete_journey`.
        run_id: Operation run identifier the receipt's transaction belongs to.
        journey_id: Journey the receipt states it removed, so a caller confirms the target it asked
            for without reading the count list.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The verified receipt with one count per inventory family.
    """

    operation: NonBlankText
    run_id: RunId
    journey_id: JourneyId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: DeletionReceipt


def deletion_record_store(engine: Annotated[Engine, Depends(application_engine)]) -> RecordStore:
    """Provide the scope-filtered store the journey guard reads.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A store over that engine. Constructing it opens no connection, so a request refused for a
        missing session never creates a database file.
    """
    from roleward.adapters.persistence.sqlite.store import SqliteRecordStore  # noqa: PLC0415

    return SqliteRecordStore(engine)


def deletion_scope(scope: Scope) -> Scope:
    """Return the journey-bound scope a deletion needs.

    The route proves the journey belongs to the caller before the body is read, and the surface
    applies the same scope inside its transaction; this accessor exists so both read one value.

    Args:
        scope: Scope `journey_scope` built from the session and the path.

    Returns:
        The same scope, which always names a journey on this route.

    Raises:
        ValueError: If the scope carries no journey. That is a composition defect — this router
            binds one on the route — so it is not disguised as a learner outcome.
    """
    if scope.journey_id is None:
        raise ValueError("a journey deletion route needs a journey-bound scope")
    return scope


def deletion_receipt(result: DeletionResult, journey_id: JourneyId) -> DeletionReceipt:
    """Return the receipt one deletion result carries, proven to describe this journey deletion.

    Args:
        result: The surface's result for one journey deletion.
        journey_id: Journey the path names and the route asked the surface to remove.

    Returns:
        The receipt unchanged, so the response publishes the value the transaction wrote.

    Raises:
        ValidationFailure: If the receipt names no journey or another journey than the one the
            caller asked for. The engine already verifies a receipt's contents; this check keeps
            the route from publishing an account receipt, or another journey's receipt, under the
            path it was not asked to delete.
    """
    receipt = result.receipt
    if receipt.journey_id != journey_id:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "the deletion receipt does not describe the journey this request removed, so it "
            "cannot be reported as evidence that the journey was deleted.",
            details={"field": "deletion_receipt"},
        )
    return receipt


@router.delete(
    JOURNEY_PATH,
    response_model=JourneyDeletionEnvelope,
    status_code=DELETED_STATUS,
    operation_id="deleteJourney",
    summary="Delete the journey and its derived data",
    description=(
        "Remove the journey and every row derived from it in one transaction: all record versions, "
        "the event journal, operation runs and their checkpoints, idempotency keys, plan "
        "documents, "
        "notebooks, lessons, passage rows and their lexical index, every projection including the "
        "readiness and export caches, and the spend rows of the removed runs. The shared catalog "
        "and "
        "public or owner-scoped sources stay unchanged. The request states the journey version the "
        "learner saw and an explicit confirmation: a missing confirmation, a stale version or a "
        "journey of another account is refused, the last two identically, and nothing is removed. "
        "The answer is the hashed receipt the transaction wrote, which states one count per "
        "inventory "
        "family and carries no private payload."
    ),
    openapi_extra={"requestBody": DELETION_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
async def delete_journey(
    journey_id: JourneyId,
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(deletion_record_store)],
    surface: Annotated[DeletionSurface, Depends(application_deletion_surface)],
) -> JourneyDeletionEnvelope:
    """Delete one journey and its derived data inside the caller's owner.

    Args:
        journey_id: Journey to remove, from the path, validated as a `journey:<uuid7>` value.
        request: Request whose body is read once, bounded and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed deletion surface this application serves.

    Returns:
        The success envelope with the verified receipt, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope,
            identical to an unknown identifier.
        ConflictFailure: `STALE_VERSION` (409) when the journey changed since the stated version;
            nothing was removed.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a request that does not satisfy the contract, including a
            missing or false confirmation, an unknown member and a rolled-back transaction. Nothing
            is removed in any of those cases.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    # Ownership first: a foreign or unknown journey is one NOT_FOUND for every body alike, and no
    # byte of the request is decoded for it.
    require_journey(store, scope)
    confirmation = validate_body(
        await read_json_body(
            request, limit=MAX_DELETION_BODY_BYTES, oversize_message=OVERSIZE_MESSAGE
        ),
        DeletionConfirmationBody,
    )
    # The deletion removes rows in one write transaction; the threadpool keeps the loop serving.
    result = await run_in_threadpool(
        surface.delete_journey,
        deletion_scope(scope),
        expected_version=confirmation.expected_version,
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    emit_domain_event(
        request,
        TelemetryEvent.JOURNEY_DELETED,
        status_code=DELETED_STATUS,
        operation=JOURNEY_DELETION_OPERATION,
    )
    # The receipt is proven to name the journey the path asked to remove, so the envelope's own
    # identifier is the path value rather than a second read of the same fact.
    receipt = deletion_receipt(result, journey_id)
    return JourneyDeletionEnvelope(
        operation=JOURNEY_DELETION_OPERATION,
        run_id=result.run_id,
        journey_id=journey_id,
        result=receipt,
    )


class AccountDeletionEnvelope(StrictModel):
    """Success envelope of one account deletion.

    The journey envelope carries a `journey_id`; an account deletion names no journey, so this
    document reports the receipt's own `account` target and one count per account inventory family.

    Attributes:
        operation: Registered operation that committed the deletion, `delete_account`.
        run_id: Operation run identifier the receipt's transaction belongs to.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The verified account receipt with one count per inventory family.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: DeletionReceipt


def account_deletion_receipt(result: DeletionResult) -> DeletionReceipt:
    """Return the receipt an account deletion result carries, proven to be an account receipt.

    Args:
        result: The surface's result for one account deletion.

    Returns:
        The receipt unchanged, so the response publishes the value the transaction wrote.

    Raises:
        ValidationFailure: If the receipt's target is not `account` or it names a journey. The
            engine already verifies a receipt's contents; this check keeps the route from publishing
            a journey receipt under the account path it was not asked to delete.
    """
    receipt = result.receipt
    if receipt.target is not DeletionTarget.ACCOUNT or receipt.journey_id is not None:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            "the deletion receipt does not describe the account this request removed, so it "
            "cannot be reported as evidence that the account was deleted.",
            details={"field": "deletion_receipt"},
        )
    return receipt


@router.delete(
    ACCOUNT_DELETION_PATH,
    response_model=AccountDeletionEnvelope,
    status_code=DELETED_STATUS,
    operation_id="deleteAccount",
    summary="Delete the account and its retained data",
    description=(
        "Remove every journey of the authenticated account with the full journey inventory in one "
        "transaction: all record versions, the event journal, operation runs and their "
        "checkpoints, idempotency keys, plan documents, notebooks, lessons, passage rows and their "
        "lexical index, every projection including the readiness and export caches, and the spend "
        "rows of the removed runs. Then remove the credential, every server-side session and the "
        "receipts retained from earlier deletions. The shared catalog and public or owner-scoped "
        "sources that are not journey-owned stay unchanged. The request states the account "
        "generation the learner saw and an explicit confirmation: a stale version, a missing "
        "confirmation or an account of another session is refused and nothing is removed. The "
        "answer is the hashed account receipt, which states one count per inventory family and "
        "carries no private payload."
    ),
    openapi_extra={"requestBody": ACCOUNT_DELETION_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": ACCOUNT_NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
async def delete_account(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(principal_scope)],
    surface: Annotated[DeletionSurface, Depends(application_deletion_surface)],
) -> AccountDeletionEnvelope:
    """Delete the authenticated account and its retained data inside the caller's owner.

    Args:
        request: Request whose body is read once, bounded and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner scope the session proves; it always names no journey.
        surface: The composed deletion surface this application serves.

    Returns:
        The success envelope with the verified account receipt, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if no account is visible in the caller's owner scope,
            identical to an account that never existed.
        ConflictFailure: `STALE_VERSION` (409) when the account generation changed since the stated
            version; nothing was removed.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) or
            `INVALID_DOCUMENT` (422) for a request that does not satisfy the contract, including a
            missing or false confirmation, an unknown member and a rolled-back transaction. Nothing
            is removed in any of those cases.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    confirmation = validate_body(
        await read_json_body(
            request, limit=MAX_DELETION_BODY_BYTES, oversize_message=OVERSIZE_MESSAGE
        ),
        DeletionConfirmationBody,
    )
    # The deletion removes rows in one write transaction; the threadpool keeps the loop serving.
    result = await run_in_threadpool(
        surface.delete_account,
        scope,
        expected_version=confirmation.expected_version,
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    receipt = account_deletion_receipt(result)
    return AccountDeletionEnvelope(
        operation=ACCOUNT_DELETION_OPERATION,
        run_id=result.run_id,
        result=receipt,
    )


__all__ = [
    "ACCOUNT_DELETION_OPERATION",
    "ACCOUNT_DELETION_PATH",
    "ACCOUNT_DELETION_REQUEST_BODY",
    "AccountDeletionEnvelope",
    "DELETED_STATUS",
    "DELETION_REQUEST_BODY",
    "DELETION_SURFACE_ATTRIBUTE",
    "JOURNEY_DELETION_OPERATION",
    "JOURNEY_PATH",
    "JourneyDeletionEnvelope",
    "ROUTER_PREFIX",
    "ROUTER_TAG",
    "account_deletion_receipt",
    "deletion_record_store",
    "deletion_receipt",
    "deletion_scope",
    "delete_account",
    "delete_journey",
    "router",
]
