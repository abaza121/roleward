"""Notebook routes: pack preparation, notebook read/selection, private sources and passage reads.

Eight paths under `/api/v1/journeys`, the transport mapping the technical design proposes for the
notebook surface:

* **`POST /{journey_id}/activities/{activity_id}/prepare`** prepares or reuses one immutable source
  pack for the activity, from the approved plan version and objective the body names. A pack the
  library already covers is reused instead of spending a research run, and the response carries the
  closed ready/limited/blocked status with its coverage.
* **`GET /{journey_id}/notebook`** reads the journey's one notebook: the plan pin, the selected and
  excluded snapshots, the active packs and one metadata-only view per source.
* **`PUT /{journey_id}/notebook/selection`** commits one versioned selection revision. The body
  states the complete selection after the change and the version it replaces, so a stale write is a
  `STALE_VERSION` refusal and never a silent overwrite of a decision the learner has not seen.
* **`POST /{journey_id}/notebook/sources/preview/text`** previews a pasted or edited note without
  storing anything.
* **`POST /{journey_id}/notebook/sources/preview/url`** previews one fixture URL through the same
  acquisition port the input routes use; a refused locator is the port's typed refusal.
* **`POST /{journey_id}/notebook/sources/preview/pdf`** previews one uploaded PDF through the I1
  preview gates. The metadata travels in the query string because the body is the document itself
  and a multipart envelope would need a parser dependency the project does not pin.
* **`POST /{journey_id}/notebook/sources`** confirms exactly one preview and commits one private
  `notebook_upload` source, then indexes eligible passages. A confirmation carries no text: the
  preview is the source of the content the learner reviewed.
* **`GET /{journey_id}/passages/{span_id}`** reads the exact excerpt a citation quotes from the
  journey's derived passage index. It returns stored text and never re-derives it, so showing a
  citation opens no source, fetch or redistribution path.

Mounted by `create_app`
-----------------------
The mount card (X.10) includes this router unconditionally and publishes the two objects every
route resolves — the `NotebookSurface` under `NOTEBOOK_SURFACE_ATTRIBUTE` and the I3.10
`NotebookAdmissionService` under `NOTEBOOK_ADMISSION_ATTRIBUTE` — so every path below is served in
every environment and appears in the committed `openapi.json`. The acceptance suite still drives
this router on a minimal authenticated application, so one transport rule is provable without the
whole composition.

Scope and CSRF are resolved before a byte of the body is read
------------------------------------------------------------
Every route depends on `journey_scope`, which reads the authenticated principal from the session
cookie — and, for an unsafe method, checks `X-CSRF-Token` — through H1's dependency and then binds
the path's journey to that owner. That dependency is reused from the input, analysis and plan routes
rather than re-spelled, so the API keeps one construction of a path-to-scope binding.

No route declares a body parameter. FastAPI reads and decodes a declared body *before* it solves the
dependencies, which would make a malformed body a `422` for a caller with no session; reading the
body by hand inside the handler reverses that. Every handler therefore proves the journey through
the scope-filtered journey projection first and reads the body only after it, so a foreign journey,
a missing session and a missing CSRF token are answered without parsing anything the caller sent,
and a body over its cap or of another media type never reaches the notebook surface at all.
FastAPI still validates the `Idempotency-Key` header of a confirmation after the scope dependencies,
so a request with no session is a `401` even when its key is malformed.

A foreign journey and an unknown one are one answer
---------------------------------------------------
`_require_journey` reads the journey through the scope-filtered projection before anything else, and
every surface method filters on the same scope inside the statement it runs. A journey belonging to
another owner, a journey that does not exist and a journey this owner does not hold therefore
produce the identical `NOT_FOUND` body, status and headers for every body alike (D-06/T22).

Bounded bodies
--------------
Pack and selection bodies are capped at `MAX_NOTEBOOK_BODY_BYTES`; a text or URL preview at
`MAX_NOTEBOOK_SOURCE_BODY_BYTES`, which covers the engine's 128 KiB private-text ceiling plus JSON
escaping; a PDF at `MAX_NOTEBOOK_PDF_BODY_BYTES`, exactly the preview port's own ceiling. The cap is
enforced while streaming and by a `Content-Length` pre-check, so an oversize request is refused
without reading a further byte. The refusal is the shared `PAYLOAD_TOO_LARGE` (413) or
`UNSUPPORTED_MEDIA_TYPE` (415) code, rendered by the central mapper; the route keeps no envelope of
its own.

Preview is editable, confirmation is the commit
-----------------------------------------------
A preview mints no identifier, writes no record and returns no PDF bytes; the text it returns is
editable and carries the hash a confirmation compares against. A confirmation that omits the
handle, names another preview handle or echoes a hash that no longer describes the preview is
refused before any write. An edit is therefore a second preview and a second confirmation, not an
edited confirmation: the stored content is always the reviewed content.

Typed refusals, one renderer
----------------------------
Nothing here builds a failure body. `NOT_FOUND`, `STALE_VERSION`, `IDEMPOTENCY_CONFLICT`,
`POLICY_REJECTED`, `INVALID_DOCUMENT`, `PAYLOAD_TOO_LARGE`, `UNSUPPORTED_MEDIA_TYPE` and the two
source-port refusals are raised as typed `RolewardError`s, and the one central error mapper turns
each code into its documented status, retryability and correlation headers. No refusal echoes a
submitted value, an excerpt, a locator or a parser message.

Success is never cached
-----------------------
A notebook is private preparation state, so every success carries `Cache-Control: no-store`.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import aclosing
from typing import Annotated, Final, Literal, cast

from fastapi import APIRouter, Depends, Path, Request, Response, status
from pydantic import ValidationError
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool

from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.api.auth import application_engine
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope
from roleward.api.intake import PasteFallback
from roleward.api.notebook import (
    MAX_NOTE_BODY_BYTES,
    MAX_NOTEBOOK_APPLICABILITY_CHARS,
    MAX_NOTEBOOK_BODY_BYTES,
    MAX_NOTEBOOK_LOCATOR_CHARS,
    MAX_NOTEBOOK_PDF_BODY_BYTES,
    MAX_NOTEBOOK_PUBLISHER_CHARS,
    MAX_NOTEBOOK_SOURCE_BODY_BYTES,
    MAX_NOTEBOOK_TITLE_CHARS,
    MISSING_NOTEBOOK_ADMISSION_MESSAGE,
    MISSING_NOTEBOOK_SURFACE_MESSAGE,
    NOTEBOOK_ADMISSION_ATTRIBUTE,
    NOTEBOOK_SURFACE_ATTRIBUTE,
    NotebookAdmissionService,
    NotebookConfirmationBody,
    NotebookDocument,
    NotebookMaterialOutcome,
    NotebookNoteBody,
    NotebookPdfPreviewMetadata,
    NotebookPdfPreviewRequest,
    NotebookPreviewDocument,
    NotebookPreviewPageDocument,
    NotebookSelectionBody,
    NotebookSelectionResult,
    NotebookSourceReceipt,
    NotebookSourceReceiptDocument,
    NotebookSurface,
    NotebookTextPreviewBody,
    NotebookTextPreviewRequest,
    NotebookUrlPreviewBody,
    NotebookUrlPreviewRequest,
    PackPreparationResult,
    PackPrepareBody,
    PassageExcerpt,
    PassageIndexDocument,
)
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.inputs import journey_scope
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import ActivityId, JourneyId, NoteId, SpanId
from roleward.engine.contracts.notebook import NotebookNoteList, NotebookNoteVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.passages import PassageRebuildReceipt
from roleward.engine.ports.pdf_preview import (
    OVERSIZE_FILE_MESSAGE,
    PDF_MEDIA_TYPE,
    WRONG_MEDIA_TYPE_MESSAGE,
    PdfPreviewError,
    PreviewRefusal,
)
from roleward.engine.ports.source_acquisition import AcquisitionRefusal, SourceAcquisitionError
from roleward.engine.ports.store import JourneyRecord, RecordStore
from roleward.engine.runtime.errors import ErrorDetails, RolewardError, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.notebook import NotebookConfirmation, NotebookPreview

#: Prefix every notebook route carries. The paths are a sub-resource of the journey rather than a
#: second `/api/v1` root, so the published document keeps one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag every notebook route shares in the OpenAPI document.
ROUTER_TAG: Final[str] = "notebook"

#: Media type every JSON notebook route must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the declared media type, read only to refuse early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Status a confirmed private source answers with, because it committed a source and a rebuild.
CONFIRMED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Safe message the JSON routes carry when the request declared another media type.
JSON_MEDIA_TYPE_MESSAGE: Final[str] = (
    "a notebook request must be submitted as application/json; the request declared another "
    "media type"
)

#: Safe message the pack route carries when the body is over its cap.
PACK_OVERSIZE_MESSAGE: Final[str] = (
    f"the pack request is larger than the {MAX_NOTEBOOK_BODY_BYTES}-byte body limit"
)

#: Safe message the selection route carries when the body is over its cap.
SELECTION_OVERSIZE_MESSAGE: Final[str] = (
    f"the notebook revision is larger than the {MAX_NOTEBOOK_BODY_BYTES}-byte body limit"
)

#: Safe message a preview route carries when the body is over its cap.
PREVIEW_OVERSIZE_MESSAGE: Final[str] = (
    f"the preview request is larger than the {MAX_NOTEBOOK_SOURCE_BODY_BYTES}-byte body limit"
)

#: Safe message the confirmation route carries when the body is over its cap.
CONFIRMATION_OVERSIZE_MESSAGE: Final[str] = (
    f"the confirmation is larger than the {MAX_NOTEBOOK_BODY_BYTES}-byte body limit"
)

#: Safe message the PDF preview route carries when its upload is over the port's ceiling.
PDF_OVERSIZE_MESSAGE: Final[str] = OVERSIZE_FILE_MESSAGE

UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey, activity, notebook, plan version, source version or preview with that identifier "
    "is visible to the caller. An identifier of another account or journey and an unknown "
    "identifier are answered identically."
)
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The notebook moved on from the version the request states, so the code is `STALE_VERSION` "
    "with both versions in its details, or a key already committed a different request; nothing "
    "was written either way."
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
    "applied to this notebook. An unknown member, a repeated or contradictory source, a revision "
    "that changes nothing, a hash that does not describe the preview and an objective the pack "
    "cannot serve are all refused here. Nothing was written and the rejected value is never "
    "echoed."
)
REJECTED_READ_RESPONSE_DESCRIPTION: Final[str] = (
    "The path does not satisfy the identifier grammar, or a stored notebook, pack or source no "
    "longer decodes; no content is returned."
)
PASSAGE_NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey with that identifier is visible to the caller, or no passage with that span is "
    "stored for this owner and journey. Another owner's passage, another journey's passage and "
    "an unknown span are answered identically."
)
PASSAGE_REJECTED_RESPONSE_DESCRIPTION: Final[str] = (
    "The span does not satisfy the identifier grammar, or the stored passage no longer describes "
    "a row whose hash matches its text; no excerpt is returned."
)
SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION: Final[str] = (
    "The URL acquisition port could not turn the locator into permitted text, or the PDF preview "
    "port refused the document. The typed code and its safe text are rendered in the shared "
    "failure envelope and nothing was stored."
)
POLICY_RESPONSE_DESCRIPTION: Final[str] = (
    "The configured pack search mode is not a documented one, or the pack cannot support a lesson "
    "without explicit limited-mode acceptance; nothing was written."
)

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


class PackEnvelope(StrictModel):
    """Success envelope of one pack preparation.

    Attributes:
        operation: Registered operation that produced the pack, `prepare_source_pack`.
        status: Always `complete`; the pack's own state is `result.pack.status`.
        result: The prepared or reused pack, its sources and the research run it spent.
    """

    operation: Literal["prepare_source_pack"] = "prepare_source_pack"
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PackPreparationResult


class NotebookEnvelope(StrictModel):
    """Success envelope of the notebook read.

    Attributes:
        status: Always `complete`.
        result: The versioned selection and the sources it names.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NotebookDocument


class NotebookSelectionEnvelope(StrictModel):
    """Success envelope of one notebook selection revision.

    Attributes:
        status: Always `complete`.
        result: The committed revision and the stored selection it produced.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NotebookSelectionResult


class NotebookPreviewEnvelope(StrictModel):
    """Success envelope of one private-source preview.

    Attributes:
        status: Always `complete`; nothing has been stored yet.
        result: The editable preview with its handle, hash and metadata.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NotebookPreviewDocument


class NotebookSourceEnvelope(StrictModel):
    """Success envelope of one confirmed private source.

    Attributes:
        status: Always `complete`.
        result: The committed source's metadata, hash, lineage and index rebuild.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NotebookSourceReceiptDocument


class PassageExcerptEnvelope(StrictModel):
    """Success envelope of the one citation passage read.

    Attributes:
        status: Always `complete`.
        result: The stored excerpt the citation names, exactly as the index holds it.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: PassageExcerpt


class NotebookNoteEnvelope(StrictModel):
    """Success envelope of one saved private note.

    Attributes:
        status: Always `complete`.
        result: The stored note with the version this save produced, as the frozen v4
            `NotebookNoteVersion` document publishes it.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NotebookNoteVersion


class NotebookNoteListEnvelope(StrictModel):
    """Success envelope of the journey's private note listing.

    Attributes:
        status: Always `complete`.
        result: The listing of versioned notes, newest first.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: NotebookNoteList


#: Request body the note routes publish.
NOTE_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The learner's own note text, the optional source and objective it is attached to, and the "
        "version an update replaces. A create omits the version and names no identifier."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": NotebookNoteBody.model_json_schema()}},
}

#: Safe message the note routes carry when the body is over its cap.
NOTE_OVERSIZE_MESSAGE: Final[str] = (
    f"the note request is larger than the {MAX_NOTE_BODY_BYTES}-byte body limit"
)

#: Status a created note answers with, because it committed one new record version.
NOTE_CREATED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Request body the pack route publishes.
PACK_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The approved plan version and objective the pack serves, at most three public domain "
        "hints, and the learner's explicit research-again request. No member names an owner, a "
        "journey, an activity, a budget or a model instruction."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": PackPrepareBody.model_json_schema()}},
}

#: Request body the selection route publishes.
SELECTION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The complete selection after the revision, the version it replaces and the reason the "
        "learner reads. No member names an owner or a journey."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": NotebookSelectionBody.model_json_schema()}},
}

#: Request body the text preview route publishes.
TEXT_PREVIEW_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The pasted or edited text and the descriptive metadata the snapshot will record. The "
        "preview stores nothing until a confirmation names its handle and hash."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": NotebookTextPreviewBody.model_json_schema()}},
}

#: Request body the URL preview route publishes.
URL_PREVIEW_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "One locator the fixture acquisition port resolves, with the descriptive metadata the "
        "snapshot will record. A refused locator is the port's typed refusal and stores nothing."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": NotebookUrlPreviewBody.model_json_schema()}},
}

#: Request body the PDF preview route publishes.
PDF_PREVIEW_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The uploaded PDF bytes. The descriptive metadata travels in the query string, which the "
        "access log never records."
    ),
    "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
}

#: Query parameters the PDF preview route publishes.
#:
#: `_pdf_metadata` validates these values inside the handler, after the journey and media-type gates
#: and before a byte of the body is read, so they cannot be declared as FastAPI parameters: FastAPI
#: would then reject a request before the journey guard ran and answer FastAPI's own 422 instead of
#: the shared `INVALID_DOCUMENT` envelope. The document therefore states the bounds `_pdf_metadata`
#: enforces, from the same constants, and the handler remains the one validator.
#:
#: `publisher` is optional here because `NotebookPdfPreviewMetadata` treats it as "when known": a
#: private upload that names no publisher is accepted, and publishing it as required would state a
#: contract the server does not enforce. The bound on its schema is the one an empty value violates.
PDF_PREVIEW_QUERY_PARAMETERS: Final[tuple[dict[str, object], ...]] = (
    {
        "in": "query",
        "name": "locator",
        "required": True,
        "description": "Private upload locator the text came from, for example an upload handle.",
        "schema": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_NOTEBOOK_LOCATOR_CHARS,
        },
    },
    {
        "in": "query",
        "name": "title",
        "required": True,
        "description": "Display title the previewed snapshot will record.",
        "schema": {"type": "string", "minLength": 1, "maxLength": MAX_NOTEBOOK_TITLE_CHARS},
    },
    {
        "in": "query",
        "name": "applicability",
        "required": True,
        "description": "What the material applies to.",
        "schema": {
            "type": "string",
            "minLength": 1,
            "maxLength": MAX_NOTEBOOK_APPLICABILITY_CHARS,
        },
    },
    {
        "in": "query",
        "name": "publisher",
        "required": False,
        "description": "Publisher or site name when it is known.",
        "schema": {"type": "string", "minLength": 1, "maxLength": MAX_NOTEBOOK_PUBLISHER_CHARS},
    },
)

#: Request body the confirmation route publishes.
CONFIRMATION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The preview handle and the previewed hash the learner echoes. The replay key travels in "
        "the `Idempotency-Key` header, and no member carries text."
    ),
    "content": {JSON_MEDIA_TYPE: {"schema": NotebookConfirmationBody.model_json_schema()}},
}


def notebook_record_store(engine: Annotated[Engine, Depends(application_engine)]) -> RecordStore:
    """Provide the scope-filtered store the journey guard reads.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        A store over that engine. Constructing it opens no connection, so a request refused for a
        missing session never creates a database file.
    """
    return SqliteRecordStore(engine)


def application_notebook_surface(request: Request) -> NotebookSurface:
    """Return the notebook surface the application holds.

    Args:
        request: Request being handled. The mount card sets the surface on `app.state`.

    Returns:
        The composed surface.

    Raises:
        RuntimeError: If the application holds no surface, which means the router was included by an
            application that did not compose it. That is a defect, reported as `INTERNAL` rather
            than as an empty notebook.
    """
    surface = getattr(request.app.state, NOTEBOOK_SURFACE_ATTRIBUTE, None)
    if surface is None or not isinstance(surface, NotebookSurface):
        raise RuntimeError(MISSING_NOTEBOOK_SURFACE_MESSAGE)
    return surface


def application_notebook_admission(request: Request) -> NotebookAdmissionService:
    """Return the I3.10 admission service the application holds.

    Args:
        request: Request being handled. The mount card sets the service and its one preview
            registry on `app.state`.

    Returns:
        The composed service.

    Raises:
        RuntimeError: If the application holds no service, which means the router was included by
            an application that did not compose it.
    """
    service = getattr(request.app.state, NOTEBOOK_ADMISSION_ATTRIBUTE, None)
    if not isinstance(service, NotebookAdmissionService):
        raise RuntimeError(MISSING_NOTEBOOK_ADMISSION_MESSAGE)
    return service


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
        raise ValueError("a notebook route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> JourneyRecord:
    """Prove the journey exists in the caller's scope before a read or a write.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Returns:
        The journey projection row the store read.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope. A foreign and an unknown
            journey raise the identical failure, and the guard runs before the body is read.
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
        widen it.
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
            only read and it happens after the session, the CSRF check and the journey resolved.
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
    request: Request,
    *,
    limit: int,
    oversize_message: str,
) -> bytes:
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


def _pack_body(body: bytes) -> PackPrepareBody:
    """Validate one bounded pack-preparation body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated pack preparation document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return PackPrepareBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _selection_body(body: bytes) -> NotebookSelectionBody:
    """Validate one bounded notebook-selection body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated revision document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return NotebookSelectionBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _text_preview_body(body: bytes) -> NotebookTextPreviewBody:
    """Validate one bounded text-preview body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated preview document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return NotebookTextPreviewBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _url_preview_body(body: bytes) -> NotebookUrlPreviewBody:
    """Validate one bounded URL-preview body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated preview document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return NotebookUrlPreviewBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _confirmation_body(body: bytes) -> NotebookConfirmationBody:
    """Validate one bounded confirmation body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated confirmation document.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model.
    """
    try:
        return NotebookConfirmationBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _note_body(body: bytes) -> NotebookNoteBody:
    """Validate one bounded note body.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated note document: its text, its version and its optional references.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when the body is not a JSON document or does not
            match the model. The refusal carries at most the rejected field name and never the
            note text (D-06).
    """
    try:
        return NotebookNoteBody.model_validate_json(body)
    except ValidationError as error:
        raise _invalid_body(error) from error


def _pdf_metadata(request: Request) -> NotebookPdfPreviewMetadata:
    """Validate the PDF preview metadata carried in the query string.

    Args:
        request: Request whose query string is read after the journey guard resolved.

    Returns:
        The validated metadata.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` when a metadata value is missing, blank or over its
            field bound.
    """
    try:
        return NotebookPdfPreviewMetadata.model_validate(dict(request.query_params))
    except ValidationError as error:
        raise _invalid_body(error) from error


def _preview_document(preview: NotebookPreview) -> NotebookPreviewDocument:
    """Render one process-local preview as the metadata-only wire document.

    Args:
        preview: The resolved preview the learner edits.

    Returns:
        The editable preview with its handle, hash, metadata and page locators.
    """
    return NotebookPreviewDocument(
        preview_id=preview.preview_id,
        material=preview.material,
        text=preview.text,
        content_hash=preview.content_hash,
        locator=preview.locator,
        title=preview.title,
        applicability=preview.applicability,
        publisher=preview.publisher,
        pages=tuple(
            NotebookPreviewPageDocument(
                page_number=page.page_number,
                start=page.start,
                end=page.end,
            )
            for page in preview.pages
        ),
        page_count=preview.page_count,
        parser=preview.parser,
        captured_at=preview.captured_at,
    )


def _index_document(index: PassageRebuildReceipt) -> PassageIndexDocument:
    """Render one passage rebuild receipt as the metadata-only wire document.

    Args:
        index: The rebuild that ran after a confirmation's commit.

    Returns:
        The counts, digests and end-to-end check of that rebuild.
    """
    return PassageIndexDocument(
        source_count=index.source_count,
        written=index.written,
        updated=index.updated,
        unchanged=index.unchanged,
        removed=index.removed,
        expected_digest=index.expected_digest,
        stored_digest=index.stored_digest,
        current=index.current,
    )


def _receipt_document(receipt: NotebookSourceReceipt) -> NotebookSourceReceiptDocument:
    """Render one committed admission as the metadata-only receipt document.

    Args:
        receipt: The service's receipt, already built from the persisted values.

    Returns:
        The receipt document; it carries no stored text.
    """
    return NotebookSourceReceiptDocument(
        source_id=receipt.source_id,
        version=receipt.version,
        kind=receipt.kind,
        title=receipt.title,
        locator=receipt.locator,
        applicability=receipt.applicability,
        content_hash=receipt.content_hash,
        byte_count=receipt.byte_count,
        created_at=receipt.created_at,
        replayed=receipt.replayed,
        preview_id=receipt.preview_id,
        visibility=receipt.visibility,
        lineage=receipt.lineage,
        index=_index_document(receipt.index),
        policy_version=receipt.policy_version,
    )


def _refusal(fallback: PasteFallback) -> RolewardError:
    """Rebuild one recoverable port fallback as the port's typed refusal.

    Args:
        fallback: The service's fallback for a refused URL or PDF.

    Returns:
        The port's own error, with the code, safe message and retryability its mapping derived.

    Raises:
        ValueError: If the fallback names a refusal kind the two source ports do not define.
    """
    # One class pattern per refusal kind, so a fallback carrying a kind no port defines raises
    # instead of being read as the other port's refusal.
    match fallback.reason:
        case PreviewRefusal():
            return PdfPreviewError(fallback.reason, fallback.message)
        case AcquisitionRefusal():
            return SourceAcquisitionError(fallback.reason, fallback.message)
        case _:
            raise ValueError("a notebook preview returned a refusal kind no source port defines")


def _previewed(outcome: NotebookMaterialOutcome) -> NotebookPreviewDocument:
    """Return one preview document, raising the port's typed refusal when it refused.

    Args:
        outcome: The service's preview or recoverable fallback.

    Returns:
        The editable preview document.

    Raises:
        RolewardError: The port's typed refusal, rendered by the central mapper.
    """
    if isinstance(outcome, PasteFallback):
        raise _refusal(outcome)
    return _preview_document(outcome)


@router.post(
    "/{journey_id}/activities/{activity_id}/prepare",
    response_model=PackEnvelope,
    status_code=status.HTTP_200_OK,
    operation_id="prepareActivitySourcePack",
    summary="Prepare or reuse one immutable source pack",
    description=(
        "Prepare the activity's source pack from the approved plan version and objective the body "
        "names. A current pack whose policy, activity, objective version, exclusions and facet "
        "labels still match is reused without research, whatever its status, so preparing the same "
        "request twice answers the same pack version and spends no research budget; the body's "
        "`research_again` is the learner's explicit request to skip reuse and research again. A "
        "prepared pack publishes its closed ready, limited or blocked status with the coverage and "
        "the sources it assessed, and a reused pack reports the coverage as currently assessed; no "
        "private query, candidate detail or answer text reaches research. The response is "
        "uncacheable."
    ),
    openapi_extra={"requestBody": PACK_REQUEST_BODY},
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
async def prepare_activity_source_pack(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
    activity_id: Annotated[ActivityId, Path()],
) -> PackEnvelope:
    """Prepare or reuse the activity's source pack inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.
        activity_id: The activity the path names.

    Returns:
        The success envelope with the prepared or reused pack, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) before parsing,
            or `INVALID_DOCUMENT` (422) for a body that does not satisfy the model.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's CSRF token; both are raised before this handler runs.
        ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT` from the commit.
        InvalidDocumentFailure: A stored row no longer decodes.
    """
    _require_journey(store, scope)
    document = _pack_body(
        await _read_json_body(
            request, limit=MAX_NOTEBOOK_BODY_BYTES, oversize_message=PACK_OVERSIZE_MESSAGE
        )
    )
    prepared = await run_in_threadpool(surface.prepare_pack, scope, activity_id, document)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PackEnvelope(result=prepared)


@router.get(
    "/{journey_id}/notebook",
    response_model=NotebookEnvelope,
    operation_id="readJourneyNotebook",
    summary="Read the journey's notebook and selected source versions",
    description=(
        "Read the journey's one notebook: the plan pin, the versioned selection, the excluded "
        "snapshots, the active packs and one metadata-only view per source with the exact snapshot "
        "version a citation would name. The list carries no stored text, so a client opens a "
        "source only through a citation or a read route. A journey of another account and an "
        "unknown journey are answered identically, and the response is uncacheable."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_notebook(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
) -> NotebookEnvelope:
    """Read the notebook inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.

    Returns:
        The success envelope with the versioned selection, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored row no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    document = surface.read_notebook(scope)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookEnvelope(result=document)


@router.put(
    "/{journey_id}/notebook/selection",
    response_model=NotebookSelectionEnvelope,
    operation_id="updateJourneyNotebookSelection",
    summary="Commit one versioned notebook selection revision",
    description=(
        "Commit the complete source selection after the revision and the version the learner last "
        "saw. Selecting and excluding land in one commit, so no partial revision is observable, "
        "and a version that moved on is `STALE_VERSION` with both versions and nothing written. "
        "An excluded source stays excluded until the learner names it selected again; retrieval "
        "never revives it. The response is uncacheable."
    ),
    openapi_extra={"requestBody": SELECTION_REQUEST_BODY},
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
async def update_journey_notebook_selection(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
) -> NotebookSelectionEnvelope:
    """Commit one notebook selection revision inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.

    Returns:
        The success envelope with the committed revision, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the revision
            changes nothing or names a source the journey cannot use.
        ConflictFailure: `STALE_VERSION` (409) when the expected notebook version no longer
            matches, with both versions and nothing written.
        InvalidDocumentFailure: A stored notebook or source row no longer decodes.
    """
    _require_journey(store, scope)
    document = _selection_body(
        await _read_json_body(
            request, limit=MAX_NOTEBOOK_BODY_BYTES, oversize_message=SELECTION_OVERSIZE_MESSAGE
        )
    )
    committed = await run_in_threadpool(surface.select_sources, scope, document)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookSelectionEnvelope(result=committed)


@router.post(
    "/{journey_id}/notebook/sources/preview/text",
    response_model=NotebookPreviewEnvelope,
    operation_id="previewNotebookTextSource",
    summary="Preview a pasted or edited notebook note",
    description=(
        "Normalise and preview one private note without storing or indexing it. The response "
        "carries the editable text, its content hash and the process-local preview handle a "
        "confirmation must name. An edit is a second preview; the stored content is always the "
        "reviewed content. The response is uncacheable."
    ),
    openapi_extra={"requestBody": TEXT_PREVIEW_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
    },
)
async def preview_notebook_text_source(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    service: Annotated[NotebookAdmissionService, Depends(application_notebook_admission)],
) -> NotebookPreviewEnvelope:
    """Preview one pasted or edited note inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: The I3.10 admission service the application holds.

    Returns:
        The success envelope with the editable preview, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the engine's
            text rule refuses an empty or oversize text.
    """
    _require_journey(store, scope)
    document = _text_preview_body(
        await _read_json_body(
            request, limit=MAX_NOTEBOOK_SOURCE_BODY_BYTES, oversize_message=PREVIEW_OVERSIZE_MESSAGE
        )
    )
    previewed = await run_in_threadpool(
        service.preview_text,
        scope,
        NotebookTextPreviewRequest(
            text=document.text,
            locator=document.locator,
            title=document.title,
            applicability=document.applicability,
            publisher=document.publisher,
        ),
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookPreviewEnvelope(result=_preview_document(previewed))


@router.post(
    "/{journey_id}/notebook/sources/preview/url",
    response_model=NotebookPreviewEnvelope,
    operation_id="previewNotebookUrlSource",
    summary="Preview one fixture URL as a private notebook source",
    description=(
        "Resolve one locator through the same acquisition port the input routes use and preview "
        "the permitted text without storing or indexing it. A refused locator is the port's typed, "
        "safe refusal and nothing is stored, so the client can offer a paste instead. The response "
        "is uncacheable."
    ),
    openapi_extra={"requestBody": URL_PREVIEW_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION},
    },
)
async def preview_notebook_url_source(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    service: Annotated[NotebookAdmissionService, Depends(application_notebook_admission)],
) -> NotebookPreviewEnvelope:
    """Preview one fixture URL inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: The I3.10 admission service the application holds.

    Returns:
        The success envelope with the editable preview, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the text rule
            refuses the fetched text.
        SourceAcquisitionError: The port's typed and safe refusal, rebuilt from its fallback.
    """
    _require_journey(store, scope)
    document = _url_preview_body(
        await _read_json_body(
            request, limit=MAX_NOTEBOOK_SOURCE_BODY_BYTES, oversize_message=PREVIEW_OVERSIZE_MESSAGE
        )
    )
    outcome = await run_in_threadpool(
        service.preview_url,
        scope,
        NotebookUrlPreviewRequest(
            url=document.url,
            title=document.title,
            applicability=document.applicability,
            publisher=document.publisher,
        ),
    )
    previewed = _previewed(outcome)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookPreviewEnvelope(result=previewed)


@router.post(
    "/{journey_id}/notebook/sources/preview/pdf",
    response_model=NotebookPreviewEnvelope,
    operation_id="previewNotebookPdfSource",
    summary="Preview one uploaded PDF as a private notebook source",
    description=(
        "Read one uploaded PDF through the I1 preview port's declared-type, signature, size, scan, "
        "page, time, active-content and encryption gates, and preview the permitted text without "
        "storing or indexing it. The metadata travels in the query string, which the access log "
        "never records. A refused document is the port's typed, safe refusal and nothing is "
        "stored. The response is uncacheable."
    ),
    openapi_extra={
        "requestBody": PDF_PREVIEW_REQUEST_BODY,
        "parameters": list(PDF_PREVIEW_QUERY_PARAMETERS),
    },
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION},
    },
)
async def preview_notebook_pdf_source(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    service: Annotated[NotebookAdmissionService, Depends(application_notebook_admission)],
) -> NotebookPreviewEnvelope:
    """Preview one uploaded PDF inside the caller's journey.

    The journey is proved before the media type is inspected, the metadata is validated and only
    then is the body read in bounded chunks. The declared media type travels to the port unchanged.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: The I3.10 admission service the application holds.

    Returns:
        The success envelope with the editable preview, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413), or
            `INVALID_DOCUMENT` for invalid metadata.
        PdfPreviewError: The port's typed and safe refusal, rebuilt from its fallback.
    """
    _require_journey(store, scope)
    if _media_type(request) != PDF_MEDIA_TYPE:
        raise ValidationFailure(
            ErrorCode.UNSUPPORTED_MEDIA_TYPE,
            WRONG_MEDIA_TYPE_MESSAGE,
            details={"field": "declared_media_type"},
        )
    metadata = _pdf_metadata(request)
    content = await _bounded_body(request, MAX_NOTEBOOK_PDF_BODY_BYTES)
    if content is None:
        raise ValidationFailure(
            ErrorCode.PAYLOAD_TOO_LARGE,
            PDF_OVERSIZE_MESSAGE,
            details={"field": "content", "limit": MAX_NOTEBOOK_PDF_BODY_BYTES},
        )
    outcome = await run_in_threadpool(
        service.preview_pdf,
        scope,
        NotebookPdfPreviewRequest(
            content=content,
            declared_media_type=request.headers.get(CONTENT_TYPE_HEADER, ""),
            locator=metadata.locator,
            title=metadata.title,
            applicability=metadata.applicability,
            publisher=metadata.publisher,
        ),
    )
    previewed = _previewed(outcome)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookPreviewEnvelope(result=previewed)


@router.post(
    "/{journey_id}/notebook/sources",
    response_model=NotebookSourceEnvelope,
    status_code=CONFIRMED_STATUS,
    operation_id="confirmNotebookSource",
    summary="Confirm one preview and commit a private notebook source",
    description=(
        "Confirm exactly one previewed document and commit it as a journey-private "
        "`notebook_upload` source, then index eligible passages. The body names only the preview "
        "handle and echoes the previewed hash: the preview supplies the content and provenance, so "
        "a confirmation cannot change what the learner reviewed. A changed hash, another handle "
        "or an unknown handle is refused before any write. A repeated request with the same "
        "Idempotency-Key returns the snapshot the first attempt committed; a confirmation of one "
        "preview under another key is a conflict. The response is uncacheable."
    ),
    openapi_extra={"requestBody": CONFIRMATION_REQUEST_BODY},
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
async def confirm_notebook_source(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    service: Annotated[NotebookAdmissionService, Depends(application_notebook_admission)],
) -> NotebookSourceEnvelope:
    """Confirm one preview and commit one private source inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` value that makes the commit replayable. It is taken only
            from the header, so the body cannot choose the key a retry is compared with.
        store: Scope-filtered record store the journey guard reads.
        service: The I3.10 admission service the application holds.

    Returns:
        The success envelope with the committed source's metadata and index rebuild, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible or no preview with that
            handle is held in the caller's scope.
        ValidationFailure: The transport or body gates, or `INVALID_DOCUMENT` when the echoed
            hash no longer describes the preview.
        ConflictFailure: `IDEMPOTENCY_CONFLICT` when the preview was already confirmed under
            another key, or the key committed a different request.
        InvalidDocumentFailure: A stored receipt or row no longer decodes, or the index rollback.
    """
    _require_journey(store, scope)
    document = _confirmation_body(
        await _read_json_body(
            request, limit=MAX_NOTEBOOK_BODY_BYTES, oversize_message=CONFIRMATION_OVERSIZE_MESSAGE
        )
    )
    receipt = await run_in_threadpool(
        service.confirm,
        scope,
        NotebookConfirmation(
            preview_id=document.preview_id,
            content_hash=document.content_hash,
            idempotency_key=idempotency_key,
        ),
    )
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookSourceEnvelope(result=_receipt_document(receipt))


@router.get(
    "/{journey_id}/passages/{span_id}",
    response_model=PassageExcerptEnvelope,
    operation_id="readJourneyPassage",
    summary="Read the stored passage one citation names",
    description=(
        "Read the exact excerpt a citation quotes from the journey's derived passage index: the "
        "snapshot and version the passage was cut from, the display locator, the stored text, its "
        "own hash and the instant the row was written. Only a passage the index already stored for "
        "this journey can be read, so showing an excerpt opens no source, fetch or redistribution "
        "path. A passage of another owner or journey and an unknown span are answered identically. "
        "The response is uncacheable."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": PASSAGE_NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": PASSAGE_REJECTED_RESPONSE_DESCRIPTION},
    },
)
def read_journey_passage(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
    span_id: Annotated[SpanId, Path()],
) -> PassageExcerptEnvelope:
    """Read one stored citation passage inside the caller's journey.

    The journey is proved through the scope-filtered projection before the passage is read, and
    the read itself filters on the same owner and journey, so a foreign journey and an unknown
    span are the identical `NOT_FOUND` refusal with no detail that could tell them apart.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.
        span_id: The `span:<uuid7>` passage the citation names.

    Returns:
        The success envelope with the stored excerpt, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope, or
            the span is stored for another owner or journey, or no row holds it.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if the stored row no longer decodes as a
            passage whose hash describes its text.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    excerpt = surface.read_passage(scope, span_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return PassageExcerptEnvelope(result=excerpt)


NOTE_NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey with that path identifier is visible to the caller, or no note with that "
    "identifier is stored for this owner and journey. A note of another account or journey and "
    "an unknown note are answered identically."
)


@router.get(
    "/{journey_id}/notes",
    response_model=NotebookNoteListEnvelope,
    operation_id="listJourneyNotes",
    summary="Read the journey's private notes, newest first",
    description=(
        "Read every private note the journey holds, newest first, with the version each one "
        "carries and the version of the listing itself. A note is private preparation text and "
        "never "
        "assessment evidence (LKRES §3, §8), so the listing carries no skill, count or "
        "judgement derived from a note. A note removed with its journey is simply absent, and a "
        "journey that wrote none answers with an empty listing. Another account's journey and an "
        "unknown journey are answered identically, and the response is uncacheable."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOTE_NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_READ_RESPONSE_DESCRIPTION},
    },
)
def read_journey_notes(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
) -> NotebookNoteListEnvelope:
    """Read the journey's private notes inside the caller's owner and journey.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.

    Returns:
        The success envelope with the versioned note listing, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored note row no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    _require_journey(store, scope)
    listing = surface.list_notes(scope)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookNoteListEnvelope(result=listing)


@router.post(
    "/{journey_id}/notes",
    response_model=NotebookNoteEnvelope,
    status_code=NOTE_CREATED_STATUS,
    operation_id="createJourneyNote",
    summary="Create one private notebook note",
    description=(
        "Store one private note for the journey and reference it from the journey's notebook in "
        "one commit. The runtime mints the note:<uuid7> identifier, so the body names none, and "
        "the stored text is exactly the text submitted: it is never trimmed, truncated or "
        "summarised. A note over the 8 KiB bound is refused rather than stored short, a blank "
        "note is refused, and a source or objective this journey does not hold is an unknown "
        "reference that writes nothing. A note is never evidence, and the response is "
        "uncacheable."
    ),
    openapi_extra={"requestBody": NOTE_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOTE_NOT_FOUND_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
    },
)
async def create_journey_note(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
) -> NotebookNoteEnvelope:
    """Create one private note inside the caller's journey.

    The journey is proved before a byte of the body is read, so a foreign or unknown journey, a
    missing session and a missing CSRF token are answered without parsing anything the caller sent.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.

    Returns:
        The success envelope with the created note and its version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope.
        ValidationFailure: `UNSUPPORTED_MEDIA_TYPE` (415), `PAYLOAD_TOO_LARGE` (413) before parsing,
            `INVALID_DOCUMENT` (422) for a body that does not satisfy the model or a blank or
            oversize note, and `UNKNOWN_REFERENCE` (422) for a reference this journey does not hold.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's CSRF token; both are raised before this handler runs.
        InvalidDocumentFailure: A stored note or notebook row no longer decodes.
    """
    _require_journey(store, scope)
    document = _note_body(
        await _read_json_body(
            request, limit=MAX_NOTE_BODY_BYTES, oversize_message=NOTE_OVERSIZE_MESSAGE
        )
    )
    created = await run_in_threadpool(surface.save_note, scope, None, document)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookNoteEnvelope(result=created)


@router.put(
    "/{journey_id}/notes/{note_id}",
    response_model=NotebookNoteEnvelope,
    operation_id="updateJourneyNote",
    summary="Rewrite one private notebook note at the version the learner read",
    description=(
        "Rewrite one private note's text and references, guarded by the version the learner "
        "read. A version that moved on is a stale-version refusal naming both versions, and the "
        "stored note keeps exactly the text it had. The note identifier must be a note this owner "
        "and journey hold: another journey's note and an unknown note are refused identically, "
        "so the write is not an existence oracle. A note is never evidence, and the response is "
        "uncacheable."
    ),
    openapi_extra={"requestBody": NOTE_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOTE_NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_WRITE_RESPONSE_DESCRIPTION},
    },
)
async def update_journey_note(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(notebook_record_store)],
    surface: Annotated[NotebookSurface, Depends(application_notebook_surface)],
    note_id: Annotated[NoteId, Path()],
) -> NotebookNoteEnvelope:
    """Rewrite one private note inside the caller's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged or echoed.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        surface: The composed notebook surface this application serves.
        note_id: The `note:<uuid7>` note the path names.

    Returns:
        The success envelope with the stored note and its new version, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope, or
            the note is stored for another owner or journey, or no row holds it.
        ConflictFailure: `STALE_VERSION` (409) when the expected version no longer matches, with
            both versions and the stored note unchanged.
        ValidationFailure: The transport or body gates, `INVALID_DOCUMENT` for a blank or oversize
            note, and `UNKNOWN_REFERENCE` for a reference this journey does not hold.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's CSRF token; both are raised before this handler runs.
    """
    _require_journey(store, scope)
    document = _note_body(
        await _read_json_body(
            request, limit=MAX_NOTE_BODY_BYTES, oversize_message=NOTE_OVERSIZE_MESSAGE
        )
    )
    updated = await run_in_threadpool(surface.save_note, scope, note_id, document)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return NotebookNoteEnvelope(result=updated)
