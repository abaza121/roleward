"""Unmounted export routes: render one note and download the note that was rendered.

Two paths under `/api/v1/journeys`, the transport mapping the technical design proposes for the
portable output (`GET /api/v1/journeys/{id}/export`):

* **`POST /{journey_id}/export`** renders one approved plan version as the `obsidian.md` artefact
  and files it under its version. It requires an `Idempotency-Key`, so a retried render returns the
  artefact the first attempt committed instead of rendering and filing a second one. The body states
  the approved version to render, or omits it for the journey's active version.
* **`GET /{journey_id}/export`** downloads the note filed for that version as UTF-8 Markdown. The
  response is the file itself rather than a JSON envelope, because that is what an import into
  Obsidian consumes.

Render is a write of derived state, so it has the full write surface
------------------------------------------------------------------
The engine's export is deterministic for a plan version and stores the artefact under
`(plan_id, version)`. A render therefore commits derived state under a replay key, refuses a stale
version and answers `PAYLOAD_TOO_LARGE` when the assembled Markdown is over its byte budget. Filing
it is what makes the download honest: the download returns the note the learner actually generated,
and a client that downloads before rendering is told `NOT_FOUND` instead of being handed a blank or
freshly rendered file whose warnings nobody saw.

The download contract carries no private data
---------------------------------------------
The download answers `text/markdown; charset=utf-8` with `Content-Disposition: attachment` and a
filename built from the stored note's own approved plan version — for example
`journey-export-plan-v1.md`. No journey title, employer, source title, locator or learner address
ever enters that header, so a file saved by a browser discloses nothing about the person or the
posting it belongs to. The Markdown body is the artefact the learner asked the engine to render; it
contains no source text, no answer text by default and no contact details, because the engine's
export rules state that and this module adds no field to them.

Scope and CSRF are resolved before a byte of the body is read
-------------------------------------------------------------
Both routes depend on `journey_scope`, which reads the authenticated principal from the session
cookie — and, for the unsafe render, checks `X-CSRF-Token` — through H1's dependency and then binds
the path's journey to that owner. The render route declares no body parameter and reads its body by
hand after proving the journey through its scope-filtered projection, so a foreign journey, a
missing session and a missing CSRF token are answered without parsing anything the caller sent. The
download is a safe read and needs no CSRF token, but it still proves the journey before calling the
surface.

Typed refusals, one renderer
----------------------------
`NOT_FOUND`, `STALE_VERSION`, `IDEMPOTENCY_CONFLICT`, `POLICY_REJECTED`, `PAYLOAD_TOO_LARGE`,
`UNSUPPORTED_MEDIA_TYPE` and `INVALID_DOCUMENT` are raised by the surface and the body gate as typed
`RolewardError`s, and the one central error mapper renders each status into the shared failure
envelope. No route builds a failure body and no failure echoes a submitted value or a stored note.

Neither success is cached: an export is private preparation state, so the render and the download
both carry `Cache-Control: no-store`. Neither success emits content to telemetry: the render emits
the closed `journey_exported` event with its operation and status only, and the download emits
nothing.
"""

from __future__ import annotations

from typing import Annotated, Final, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from pydantic import StringConstraints
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.api.auth import application_engine
from roleward.api.errors import FailureEnvelope
from roleward.api.export import (
    EXPORT_MEDIA_TYPE,
    MAX_EXPORT_BODY_BYTES,
    ExportRenderBody,
    ExportRenderResult,
    ExportSurface,
    StoredExport,
    application_export_surface,
    export_filename,
)
from roleward.api.routes.assessment import read_json_body, require_journey, validate_body
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.api.telemetry import TelemetryEvent, emit_domain_event
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import OperationStatus
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime.operation_registry import EXPORT_JOURNEY

#: Prefix both export routes carry. The paths are a sub-resource of the journey rather than a second
#: `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag both routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "export"

#: Media type the unsafe render must declare; the download answers `text/markdown` instead.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Status a render answers with, because it committed (or replayed) a derived artefact.
RENDERED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Status the download answers with when a note is filed for the requested version.
DOWNLOADED_STATUS: Final[int] = status.HTTP_200_OK

#: Header that makes the download a file rather than a document a renderer may interpret in place.
CONTENT_DISPOSITION_HEADER: Final[str] = "Content-Disposition"

#: Safe message the render carries when the request declared another media type.
MEDIA_TYPE_MESSAGE: Final[str] = (
    "an export render must be submitted as application/json; the request declared another media "
    "type"
)

#: Safe message the render carries when the body is over its cap.
OVERSIZE_MESSAGE: Final[str] = (
    f"the export render is larger than the {MAX_EXPORT_BODY_BYTES}-byte body limit; it states one "
    "optional plan version and nothing else"
)

#: Description of the 401 both routes document.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 the render route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 both routes document.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, approved plan version or filed export with that identifier is visible to the "
    "caller. A download before any render is filed answers `NOT_FOUND` rather than an empty file, "
    "and an identifier of another account or journey is answered identically."
)

#: Description of the 409 the render route documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The plan or the document projected for it moved on from the version the request states, so "
    "the "
    "code is `STALE_VERSION` with both versions in its details, or the idempotency key already "
    "committed a different request; nothing was rendered or written either way."
)

#: Description of the 413 the render route documents.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further, so the "
    "`PAYLOAD_TOO_LARGE` code is answered in the shared failure envelope; nothing was written."
)

#: Description of the 415 the render route documents.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; the "
    "`UNSUPPORTED_MEDIA_TYPE` code is answered in the shared failure envelope and nothing was "
    "written."
)

#: Description of the 422 both routes document.
REJECTED_REQUEST_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or query does not satisfy the export contract — an unknown member, a version "
    "that is not a positive integer, submitted answer text that the transport does not offer, a "
    "version still in draft, or an export over its byte budget. Nothing is returned and no "
    "truncated "
    "file can look complete."
)

#: Description of the 200 the download documents; the body is the note itself, not an envelope.
DOWNLOAD_RESPONSE_DESCRIPTION: Final[str] = (
    "The complete stored `obsidian.md` note, served as UTF-8 Markdown with an attachment filename "
    "that carries only its approved plan version."
)

#: One non-blank response string; every rendered operation name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1)]

#: Request body the render route publishes.
#:
#: The route reads its body by hand so scope resolves first, which means no body parameter exists
#: FastAPI to describe. Declaring the same model's schema here keeps the published document
RENDER_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The approved plan version to render, or an empty object for the journey's active version. "
        "The replay key travels in the `Idempotency-Key` header; `include_submitted_answers` is "
        "not "
        "offered and is refused if a caller sends it."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": ExportRenderBody.model_json_schema()}},
}

#: OpenAPI description of the downloaded artefact, which is Markdown rather than a JSON envelope.
DOWNLOAD_CONTENT: Final[dict[str, object]] = {
    EXPORT_MEDIA_TYPE: {"schema": {"type": "string"}, "example": "# Preparation journey\n"}
}

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class ExportRenderEnvelope(StrictModel):
    """Success envelope of one export render.

    Attributes:
        operation: Registered operation that produced and filed the artefact, `export_journey`.
        run_id: Operation run identifier of the render, or of the original render on a replay.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The export document and whether this call replayed an earlier commit.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: ExportRenderResult


def export_record_store(engine: Annotated[Engine, Depends(application_engine)]) -> RecordStore:
    """Provide the scope-filtered store the journey guard reads.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A store over that engine. Constructing it opens no connection, so a request refused for a
        missing session never creates a database file.
    """
    from roleward.adapters.persistence.sqlite.store import SqliteRecordStore  # noqa: PLC0415

    return SqliteRecordStore(engine)


def download_headers(stored: StoredExport) -> dict[str, str]:
    """Build the headers one downloaded note is served with.

    Args:
        stored: The filed note, whose plan version names the attachment.

    Returns:
        The `Cache-Control` and `Content-Disposition` headers. The filename is built from a fixed
        word and the note's own approved plan version only, so it carries no private data.
    """
    return {
        CACHE_CONTROL_HEADER: NO_STORE,
        CONTENT_DISPOSITION_HEADER: (
            f'attachment; filename="{export_filename(stored.plan_version)}"'
        ),
    }


@router.post(
    "/{journey_id}/export",
    response_model=ExportRenderEnvelope,
    status_code=RENDERED_STATUS,
    operation_id="renderJourneyExport",
    summary="Render and file the journey export",
    description=(
        "Render one approved plan version as the complete `obsidian.md` artefact — YAML front "
        "matter, the eight curriculum sections, progress checkboxes, at least three meaningful "
        "Mermaid diagrams, appendices A, B and C, the metadata-only source manifest, the "
        "anonymised "
        "master prompt and every warning the renderer raised — and file it under its version. The "
        "result is deterministic for that version. A repeated request with the same "
        "Idempotency-Key "
        "returns the artefact the first attempt committed; a superseded version, a version still "
        "in "
        "draft or an export over its byte budget is refused and nothing is returned."
    ),
    openapi_extra={"requestBody": RENDER_REQUEST_BODY},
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
async def render_journey_export(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(export_record_store)],
    surface: Annotated[ExportSurface, Depends(application_export_surface)],
) -> ExportRenderEnvelope:
    """Render and file one export for the authenticated owner's journey.

    Args:
        request: Request whose body is read once, bounded and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the render replayable.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed export surface this application serves.

    Returns:
        The success envelope with the rendered artefact, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey, the plan version or a record the document
            needs is not visible in the scope, identical to an unknown identifier.
        ConflictFailure: `STALE_VERSION` (409) when the document projects another plan or version,
            or `IDEMPOTENCY_CONFLICT` (409) when the key already committed a different request.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413),
            `INVALID_DOCUMENT` (422) for a body that fails its model, `POLICY_REJECTED` (422) when
            the named version is not approved, or `PAYLOAD_TOO_LARGE` (413) when the Markdown itself
            is over its budget.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    require_journey(store, scope)
    document = validate_body(
        await read_json_body(
            request, limit=MAX_EXPORT_BODY_BYTES, oversize_message=OVERSIZE_MESSAGE
        ),
        ExportRenderBody,
    )
    # Rendering reads the plan, its document and every supplementary record and files the artefact.
    result = await run_in_threadpool(
        surface.render, scope, plan_version=document.plan_version, replay_key=idempotency_key
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    emit_domain_event(
        request,
        TelemetryEvent.JOURNEY_EXPORTED,
        status_code=RENDERED_STATUS,
        replayed=result.replayed,
        operation=EXPORT_JOURNEY,
    )
    return ExportRenderEnvelope(operation=EXPORT_JOURNEY, run_id=result.run_id, result=result)


@router.get(
    "/{journey_id}/export",
    response_class=Response,
    status_code=DOWNLOADED_STATUS,
    operation_id="downloadJourneyExport",
    summary="Download the filed journey export",
    description=(
        "Download the note filed for one approved plan version as UTF-8 Markdown with an "
        "attachment "
        "filename that carries only that version. The bytes are the artefact a render committed, "
        "so "
        "a client downloads the note whose warnings it has already seen instead of a freshly "
        "rendered one. A download before any render is filed, a superseded version and a journey "
        "of "
        "another account are answered identically as `NOT_FOUND`: the route never answers an empty "
        "file that a reader could mistake for a complete export."
    ),
    responses={
        DOWNLOADED_STATUS: {
            "description": DOWNLOAD_RESPONSE_DESCRIPTION,
            "content": DOWNLOAD_CONTENT,
        },
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def download_journey_export(
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(export_record_store)],
    surface: Annotated[ExportSurface, Depends(application_export_surface)],
    plan_version: Annotated[int | None, Query(ge=1)] = None,
) -> Response:
    """Download one filed note inside the caller's owner and journey.

    Args:
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed export surface this application serves.
        plan_version: Exact approved plan version whose note is read, or `None` for the active one.

    Returns:
        The stored Markdown as `text/markdown; charset=utf-8` with its attachment filename.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if no note is filed for that version, or the journey or
            version is not visible in the scope. A missing export is never an empty file.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if the stored note no longer decodes or its
            hash disagrees with the Markdown it carries.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    require_journey(store, scope)
    stored = surface.stored(scope, plan_version)
    return Response(
        content=stored.markdown,
        media_type=EXPORT_MEDIA_TYPE,
        headers=download_headers(stored),
    )


__all__ = [
    "DOWNLOADED_STATUS",
    "DOWNLOAD_CONTENT",
    "ExportRenderEnvelope",
    "RENDERED_STATUS",
    "ROUTER_PREFIX",
    "ROUTER_TAG",
    "download_headers",
    "download_journey_export",
    "export_record_store",
    "render_journey_export",
    "router",
]
