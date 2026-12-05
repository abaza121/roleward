"""Authenticated input routes: bounded save, scoped read, PDF preview and confirm (I1.19).

Four paths under `/api/v1/journeys/{journey_id}`. The application factory mounts the router in
every environment, the document is exported to `backend/openapi.json` and the TypeScript client is
generated from that file. Nothing in this module reaches the application factory's composition, the
router package's `__init__`, the intake service's own shapes, the telemetry vocabulary, the
settings, the error-code table or the frontend; it reuses the shared failure envelope and the one
error handler, and adds no vocabulary of its own.

* **`POST /inputs`** stores one input: a pasted text, a fixture URL resolved through the intake
  service, or the text a learner confirmed from a PDF preview. It requires an `Idempotency-Key`, so
  a retried form submission replays the stored snapshot instead of writing a second one, and the
  same key with a different body is the existing `IDEMPOTENCY_CONFLICT`.
* **`GET /inputs`** lists the inputs this journey holds: metadata only, ordered by input identifier,
  read inside the caller's scope.
* **`GET /inputs/{input_id}`** reads one input: its metadata, its locator, the exact stored text —
  re-verified against the hash the snapshot recorded — and, for a text confirmed from a preview,
  the lineage stored beside it. Lineage is optional, because a row written before the field existed
  carries none.
* **`POST /inputs/pdf-preview`** previews one uploaded PDF and stores nothing. The extracted text is
  non-authoritative and editable; only a later confirmation stores text.

Scope is resolved from the session before anything else
------------------------------------------------------
Every route depends on `journey_scope`, which reads the authenticated principal from the session
cookie (and, for an unsafe method, checks `X-CSRF-Token`) through H1's `principal_scope` dependency
and then binds the path's journey to that owner. No body field can name an owner or a journey: the
request models refuse those fields outright, and the scope is built from the session and the path
only. A foreign or unknown journey and a foreign or unknown input produce the identical
`NOT_FOUND` body, status and headers, because every read and write filters on the scope inside its
statement and no second lookup decides existence.

Why the body is read by hand
----------------------------
A declared FastAPI body parameter is read *before* dependencies are solved, which would read an
upload for a request that has no session and refuse it for the wrong reason. These routes therefore
take the raw `Request` and read the body themselves, after the session, the scope and the journey's
ownership are resolved, one bounded chunk at a time. The cap is enforced while streaming and by a
`Content-Length` pre-check, so an oversize upload is refused without reading a further byte and
nothing downstream sees a truncated document. The journey guard running first is what makes a
foreign journey answer `NOT_FOUND` for every body, valid, malformed or oversize alike.

Bounded bodies
--------------
A text submission is capped at `MAX_SUBMISSION_BODY_BYTES` — the engine's 128 KiB private-text
ceiling plus `SUBMISSION_ENVELOPE_BYTES` for the JSON envelope, its descriptive fields and ordinary
escaping. The slack covers the envelope only: the engine's own rule still refuses a decoded text
larger than 128 KiB, and the transport cap keeps a body from being read at all past the ceiling. A
PDF body is capped at the approved 10,000,000 bytes. Both caps answer `413` and read no further.

Three statuses, one envelope
----------------------------
A body-gate refusal answers `413` (over the cap) or `415` (wrong declared media type) with the
shared failure envelope, the typed `INVALID_DOCUMENT` code and only the allowlisted `field`/`limit`
details; everything the service, the store or a port refuses keeps the one D-06 mapping to `422`,
`403`, `404`, `409` or `503`. The card asks for that `413`/`415`/`422` family, while
`CODE_TO_STATUS` is outside this card's allowlist and holds exactly one status per code, so the
route renders the two transport statuses itself and records `INVALID_DOCUMENT` on the request for
the request's one telemetry event. Folding them into the mapping table would change the one
`CODE_TO_STATUS` row per code that D-06 owns, so it stays an owner decision this module does not
take; until then the deviation is stated here and pinned by the registration tests.

Gates stay in the port
----------------------
The route's media-type check decides only whether to read the body at all. It passes the upload's
declared `Content-Type` to the preview port unchanged, and the port applies its own gates in the
documented order — declared type, signature, size, scan verdict — before a parser sees a byte. The
route copies neither the signature nor the size rule, so it cannot widen or bypass them, and a route
defect cannot unlock parsing: the port refuses again on its own terms.

Preview is editable, confirmation is the commit
-----------------------------------------------
A preview mints no identifier, writes no record and returns no PDF bytes; the text it returns is
marked `authoritative: false` and carries the hash a confirmation compares against. A save with
`preview` provenance is the explicit confirmation of a preview the learner saw, and the service
derives whether the text was edited: locators survive only while they still reconstruct an unedited
text, and an edited text is stored exactly as submitted with every stale locator dropped. A save
without provenance is a paste, which is a different documented path (PRD US-02). Nothing is stored
under a hidden save: only these two requests write, and both need an idempotency key.

Audit without content
---------------------
PRD US-03 AC3 requires upload actions to be auditable. The telemetry vocabulary has no input event
and this card may not add one, so every unsafe route writes one redacted structured log record to
`roleward.api.inputs.audit`: the action, the outcome, the typed error code when there is one, the
request identifier, and — on a commit — the journey, input and content-hash identifiers. No bytes,
filename, locator, page text, excerpt, submitted field or scanner detail is ever logged, and the
routes never put content into an exception: refusals are rebuilt from the ports' own static
messages. The request's one telemetry event still reports the method, route template, status and
typed code, and the deletion operation PRD US-03 also names stays deferred to S6.
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Mapping, Sequence
from contextlib import aclosing, contextmanager
from enum import StrEnum
from typing import Annotated, Final, Literal, Self, cast

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import AwareDatetime, Field, ValidationError, model_validator
from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from roleward.adapters.pdf_preview import FixturePdfPreview
from roleward.adapters.persistence.sqlite.commit import SqliteCommitter
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore
from roleward.adapters.source_fixtures import FixtureSourceAcquisition
from roleward.api.auth import application_engine, principal_scope
from roleward.api.errors import INVALID_REQUEST_MESSAGE, FailureEnvelope, OperationFailure
from roleward.api.i1_intake import (
    IngestedSourceResult,
    IntakeService,
    PasteFallback,
    PdfUpload,
    PreviewProvenance,
    PrivateTextKind,
    SavedSource,
    SourcePreview,
    SourcePreviewResult,
    SubmittedString,
    TextSubmission,
    UrlSubmission,
    build_intake_service,
)
from roleward.api.middleware import REQUEST_ID_HEADER, apply_security_headers, ensure_request_id
from roleward.api.routes.auth import CACHE_CONTROL_HEADER, NO_STORE
from roleward.api.routes.journeys import IdempotencyKeyHeader
from roleward.api.telemetry import record_error_code
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import JourneyId, RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceApplicability,
    SourcePublisher,
    SourceTitle,
    SourceVisibility,
)
from roleward.engine.ports.pdf_preview import (
    MAX_PDF_BYTES,
    OVERSIZE_FILE_MESSAGE,
    PDF_MEDIA_TYPE,
    WRONG_MEDIA_TYPE_MESSAGE,
    PdfPreview,
    PdfPreviewError,
    PreviewRefusal,
)
from roleward.engine.ports.source_acquisition import (
    AcquisitionRefusal,
    SourceAcquisition,
    SourceAcquisitionError,
)
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordStore,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.errors import ErrorDetails, RolewardError, ValidationFailure
from roleward.engine.runtime.facade import SAFE_FIELD_PATTERN
from roleward.engine.runtime.ingestion import SourceIngestionService, mint_run_id
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES, verify_text_hash

#: Prefix every input route carries. It is a path fragment of the journey collection rather than a
#: second `/api/v1` root, so the published document has one spelling of the journey resource.
ROUTER_PREFIX: Final[str] = "/api/v1/journeys"

#: Tag the four routes share in the OpenAPI document.
ROUTER_TAG: Final[str] = "inputs"

#: Media type a text submission must declare.
JSON_MEDIA_TYPE: Final[str] = "application/json"

#: Name of the request header carrying the media type; read only to refuse an upload early.
CONTENT_TYPE_HEADER: Final[str] = "Content-Type"

#: Name of the request header carrying the declared body size, used for the pre-check.
CONTENT_LENGTH_HEADER: Final[str] = "Content-Length"

#: Bytes a text submission's envelope may add to the 128 KiB private-text ceiling.
#:
#: The JSON envelope, the descriptive fields and ordinarily-escaped content fit comfortably inside
#: 4 KiB, so every text the engine accepts survives a normal round trip while the transport still
#: refuses an unbounded body. A submission whose escaping alone exceeded this allowance would be
#: refused with `413` rather than read whole; the engine's exact 128 KiB rule then applies to the
#: decoded text, so no ceiling is widened by the slack.
SUBMISSION_ENVELOPE_BYTES: Final[int] = 4 * 1024

#: Largest text submission body the transport reads: the text ceiling plus the envelope allowance.
MAX_SUBMISSION_BODY_BYTES: Final[int] = MAX_INPUT_TEXT_BYTES + SUBMISSION_ENVELOPE_BYTES

#: Largest PDF body the transport reads: the port's approved ceiling, restated as the read bound so
#: one oversize upload cannot be buffered and then refused.
MAX_PDF_BODY_BYTES: Final[int] = MAX_PDF_BYTES

#: Locator prefix a pasted text is recorded under. The route derives the whole locator so no
#: client-supplied path, filename or URL can become stored provenance, a result field or a log
#: value, and so a retry of the same paste carries the same locator.
PASTE_LOCATOR_PREFIX: Final[str] = "paste:"

#: Locator prefix a confirmed preview's text is recorded under, for the same reason.
UPLOAD_LOCATOR_PREFIX: Final[str] = "upload:"

#: Status a save answers with, because it committed a snapshot or replayed one.
CREATED_STATUS: Final[int] = status.HTTP_201_CREATED

#: Status a body over its cap answers with.
CONTENT_TOO_LARGE_STATUS: Final[int] = status.HTTP_413_CONTENT_TOO_LARGE

#: Status a body declared as another media type answers with.
UNSUPPORTED_MEDIA_TYPE_STATUS: Final[int] = status.HTTP_415_UNSUPPORTED_MEDIA_TYPE

#: Safe text a text submission carries when the request declared another media type.
SUBMISSION_MEDIA_TYPE_MESSAGE: Final[str] = (
    "an input must be submitted as application/json; the request declared another media type"
)

#: Safe text a text submission carries when its body exceeds the cap; it names the ceiling only.
SUBMISSION_OVERSIZE_MESSAGE: Final[str] = (
    f"the submitted input is larger than the {MAX_SUBMISSION_BODY_BYTES}-byte body limit; shorten "
    "it and submit again"
)

#: Description of the 401 every input route documents.
UNAUTHENTICATED_RESPONSE_DESCRIPTION: Final[str] = (
    "No valid session was presented, in the standard failure envelope."
)

#: Description of the 403 an unsafe input route documents.
CSRF_RESPONSE_DESCRIPTION: Final[str] = (
    "The X-CSRF-Token header did not match the session; the session stays valid."
)

#: Description of the 404 the read routes and any save document.
NOT_FOUND_RESPONSE_DESCRIPTION: Final[str] = (
    "No journey or input with that identifier is visible to the caller. An identifier of another "
    "account and an unknown identifier are answered identically."
)

#: Description of the 409 a save documents.
CONFLICT_RESPONSE_DESCRIPTION: Final[str] = (
    "The idempotency key already committed a different request; nothing was written."
)

#: Description of the 413 the two upload routes document.
CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request body exceeded its byte cap and was refused without reading further; nothing was "
    "written."
)

#: Description of the 415 the two upload routes document.
UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION: Final[str] = (
    "The request declared a media type this route does not accept, so its body was not read; "
    "nothing was written."
)

#: Description of the 422 every input route documents.
REJECTED_REQUEST_RESPONSE_DESCRIPTION: Final[str] = (
    "The body, path or header does not satisfy the input contract, or the document was refused by "
    "a validation gate; nothing was written."
)

#: Description of the 503 the URL save and the PDF preview document. Both answer it for the same
#: reason: the port that had to resolve the content refused or could not check it, and nothing was
#: stored, so the client's documented fallback is to submit the same fields as a paste.
SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION: Final[str] = (
    "The content could not be resolved or checked in time; the refusal is retryable and nothing "
    "was stored."
)

#: One non-blank response string.
NonBlankText = Annotated[str, Field(min_length=1)]

#: Logger the redacted upload audit record is written to. It is a structured log rather than a
#: telemetry event because the closed telemetry vocabulary has no input event and adding one is an
#: inventory change this card may not make.
AUDIT_LOGGER_NAME: Final[str] = "roleward.api.inputs.audit"

#: Fixed message of the one audit record, so a sink can select it without parsing fields.
AUDIT_MESSAGE: Final[str] = "input_action"

#: Level the audit record is written at, and the level the application delivers it at.
#:
#: The record is an INFO event, while the default root level is WARNING, so a process that
#: configures no logging drops it. `configure_audit_delivery` closes that gap for this one logger.
AUDIT_LOG_LEVEL: Final[int] = logging.INFO

#: Format the default audit handler renders: the fixed message followed by the closed field set.
#:
#: The fields travel on the record's `extra`, so a handler without this format would deliver the
#: bare message and none of the facts PRD US-03 AC3 needs. Named placeholders keep a sink able to
#: select a field without parsing the line.
AUDIT_LOG_FORMAT: Final[str] = (
    "%(asctime)s %(levelname)s %(name)s %(message)s action=%(action)s outcome=%(outcome)s "
    "code=%(code)s request_id=%(request_id)s journey_id=%(journey_id)s input_id=%(input_id)s "
    "content_hash=%(content_hash)s"
)

_AUDIT_LOGGER: Final[logging.Logger] = logging.getLogger(AUDIT_LOGGER_NAME)

router = APIRouter(prefix=ROUTER_PREFIX, tags=[ROUTER_TAG])


def configure_audit_delivery() -> None:
    """Make the audit record observable under the default logging configuration.

    The application factory calls this once per process. The record is written at `INFO`, while a
    process that configures no logging keeps its root level at `WARNING` and has no handler at all,
    so without this step the record is discarded before it reaches any sink (PRD US-03 AC3 would
    then rest on a test that set the level itself).

    The level is set on this one logger and nothing else: no root level changes and no other
    `roleward` logger starts emitting, so no unrelated log volume appears. When no handler in the
    logger's chain would emit an `INFO` record, one stderr handler with `AUDIT_LOG_FORMAT` is added
    for this logger alone and propagation is switched off, because there was nothing else to deliver
    it. A process that already configured logging keeps its own handlers, level and propagation: an
    operator's sink receives the record unchanged, and a second call is a no-op.
    """
    logger = _AUDIT_LOGGER
    logger.setLevel(AUDIT_LOG_LEVEL)
    if _delivering_handler(logger) is not None:
        return
    handler = logging.StreamHandler()
    handler.setLevel(AUDIT_LOG_LEVEL)
    handler.setFormatter(logging.Formatter(AUDIT_LOG_FORMAT))
    logger.addHandler(handler)
    logger.propagate = False


def _delivering_handler(logger: logging.Logger) -> logging.Handler | None:
    """Return the handler in one logger's chain that would emit an audit record.

    Args:
        logger: Logger the audit record is written to; its ancestors are searched too, because a
            record propagates to every ancestor handler. Propagation does not consult an ancestor's
            level, only the handler's own, which is why the handler level is the test here.

    Returns:
        The first handler whose level admits `AUDIT_LOG_LEVEL`, or `None` when nothing in the chain
        configured so far would deliver the record.
    """
    current: logging.Logger | None = logger
    while current is not None:
        for handler in current.handlers:
            if handler.level <= AUDIT_LOG_LEVEL:
                return handler
        current = current.parent
    return None


class InputAuditAction(StrEnum):
    """The unsafe action one audit record reports.

    Members are the two unsafe requests this boundary audits: a save, which stores a paste, resolves
    a fixture URL or confirms a preview, and a PDF upload. The read routes are deliberately absent:
    PRD US-03 AC3 asks for upload and deletion actions to be auditable, and the request's own
    telemetry event already reports that a read happened, on which route, and with which status.
    """

    SAVE_INPUT = "save_input"  # A text submission was accepted for storage or replayed.
    PREVIEW_PDF = "preview_pdf"  # A PDF upload was previewed, or refused by a gate.


class InputAuditOutcome(StrEnum):
    """How the action finished, in the closed four-member vocabulary of one attempt."""

    SUCCEEDED = "succeeded"  # The action completed; a save committed a new snapshot.
    REPLAYED = "replayed"  # The action answered from an earlier commit; nothing was written.
    REFUSED = "refused"  # A transport gate or a typed failure refused the action.
    NOT_FOUND = "not_found"  # The journey or input was not visible in the caller's scope.


class InputSubmissionRequest(StrictModel):
    """One input submission: a pasted text, a URL, or the text confirmed from a preview.

    The model is the transport's request document and nothing else; the route maps it onto the
    intake service's own submission models, which are the shapes the facade validates. It carries no
    owner, journey or source identifier field, and `StrictModel` refuses every unknown key, so a
    body that tries to name one is a `422` naming the field and nothing is looked up.

    Attributes:
        kind: Documented source kind the snapshot records, for example `job_text`.
        title: Display title the snapshot records.
        applicability: What the content applies to.
        publisher: Publisher or site name when known.
        text: The submitted text, or the confirmed preview text; required without `url`.
        url: Fixture URL to resolve; required without `text`, and never combined with `preview`.
        preview: Preview provenance that makes this request the explicit confirmation of a preview.
    """

    kind: PrivateTextKind
    title: SourceTitle
    applicability: SourceApplicability
    publisher: SourcePublisher | None = None
    text: SubmittedString | None = None
    url: SubmittedString | None = None
    preview: PreviewProvenance | None = None

    @model_validator(mode="after")
    def _one_source_of_truth(self) -> Self:
        """Prove the submission names exactly one source and a coherent confirmation.

        Returns:
            The validated submission.

        Raises:
            ValueError: If neither `text` nor `url` is present, if both are, or if `preview` is
                combined with `url`. The pydantic message is server-side text and never quotes the
                submitted value; the client receives the typed `422` and, when the rejected location
                names a field, that field name.
        """
        if (self.text is None) == (self.url is None):
            raise ValueError("provide exactly one of text or url")
        if self.preview is not None and self.text is None:
            raise ValueError("a confirmation carries the text it was confirmed from")
        return self


class InputEnvelope(StrictModel):
    """Success envelope of a stored or replayed input.

    Attributes:
        operation: Registered operation that produced the snapshot, for example `ingest_source`.
        run_id: Operation run identifier the facade minted for this attempt.
        status: Always `complete`; a client reads the failure envelope instead on a failure.
        result: The committed snapshot document, including its lineage on a confirmation.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: IngestedSourceResult


class PreviewEnvelope(StrictModel):
    """Success envelope of a PDF preview.

    Attributes:
        operation: Registered operation that produced the preview, `preview_source_pdf`.
        run_id: Operation run identifier the facade minted for this attempt.
        status: Always `complete`.
        result: The non-authoritative preview document; it carries no identifier by construction.
    """

    operation: NonBlankText
    run_id: RunId
    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: SourcePreviewResult


class InputSummaryResult(StrictModel):
    """One input's metadata, as the list reports it.

    The stored text is deliberately absent: a list is a summary, and the exact text is read from the
    one input a learner opened.

    Attributes:
        input_id: Application-issued `source:<uuid7>` identifier.
        version: Immutable snapshot version; always `1` for a captured source.
        kind: Documented source kind the snapshot records.
        title: Display title the snapshot records.
        publisher: Publisher or site name when recorded.
        applicability: What the content applies to.
        visibility: Scope of the record; `journey_private` for every private upload.
        content_hash: SHA-256 of the exact stored text's UTF-8 bytes.
        byte_count: Size of the stored text as UTF-8 bytes.
        created_at: Commit instant the stored row carries, timezone-aware.
    """

    input_id: SourceId
    version: Annotated[int, Field(ge=1)]
    kind: NonBlankText
    title: NonBlankText
    publisher: NonBlankText | None
    applicability: NonBlankText
    visibility: SourceVisibility
    content_hash: NonBlankText
    byte_count: Annotated[int, Field(ge=1)]
    created_at: AwareDatetime


class StoredPreviewLineage(StrictModel):
    """How one stored text relates to the preview it was confirmed from, as the read reports it.

    Every member is the value persisted beside the stored text, so a reload reports the same answer
    a first save did without re-deriving it. The preview's page count, parser identity and locator
    offsets are not here on purpose: they were display values the confirmation echoed, they are not
    stored, and a read has no echo to repeat. The lineage proves text provenance — the saved text
    against the hash the learner confirmed — and not that the confirmed text came from the document
    that was previewed.

    Attributes:
        content_hash: SHA-256 of the preview text the confirmation asserted.
        edited: True when the stored text differs from the preview text.
        page_locators_retained: True only for an unedited text whose page locators still reconstruct
            it; always `False` once the text was edited.
        captured_at: Capture date the source reported, or `None`. A PDF preview reports none, so a
            confirmation stores `None`; the snapshot's commit instant is never substituted for it.
    """

    content_hash: NonBlankText
    edited: bool
    page_locators_retained: bool
    captured_at: AwareDatetime | None = None


class StoredInputResult(InputSummaryResult):
    """One input with its locator, lineage and exact stored text, as the scoped read reports it.

    Attributes:
        locator: The stored locator the text came from — a canonical fixture URL, `paste:<journey>`
            or `upload:<journey>`. Derived server-side, never read from a submission.
        lineage: The preview lineage stored beside the text, or `None` for a pasted text and for a
            row written before lineage was persisted.
        text: The exact stored text, re-verified against `content_hash` before it is returned.
        authoritative: Always `True`; unlike a preview, this text is the committed snapshot.
    """

    locator: NonBlankText
    lineage: StoredPreviewLineage | None = None
    text: str
    authoritative: Literal[True] = True


class InputListResult(StrictModel):
    """Result payload of the input list.

    Attributes:
        inputs: The journey's inputs, ordered by input identifier; empty when it holds none.
    """

    inputs: tuple[InputSummaryResult, ...]


class InputListEnvelope(StrictModel):
    """Success envelope of the input list.

    Attributes:
        status: Always `complete`.
        result: The list payload.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: InputListResult


class InputReadEnvelope(StrictModel):
    """Success envelope of a single input read.

    Attributes:
        status: Always `complete`.
        result: The input document with its locator, stored lineage and exact text.
    """

    status: Literal[OperationStatus.COMPLETE] = OperationStatus.COMPLETE
    result: StoredInputResult


#: OpenAPI request body of the PDF preview route. The body is read by hand rather than declared, so
#: the document states it here.
PDF_PREVIEW_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "description": (
        "The PDF bytes, exactly as uploaded. Declare `application/pdf`; the port gates the "
        "declared type, signature, size and scan verdict before a parser reads the document."
    ),
    "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
}

#: OpenAPI request body of the text submission route, drawn from the model the route validates.
SUBMISSION_REQUEST_BODY: Final[dict[str, object]] = {
    "required": True,
    "content": {
        JSON_MEDIA_TYPE: {"schema": InputSubmissionRequest.model_json_schema()},
    },
}


def record_store(engine: Annotated[Engine, Depends(application_engine)]) -> RecordStore:
    """Provide one scope-filtered record store per request.

    Args:
        engine: The application's engine, resolved by `application_engine`.

    Returns:
        The SQLite store over that engine. It is safe to build per request because it wraps the
        shared engine's pool and owns no connection of its own.
    """
    return SqliteRecordStore(engine)


def input_preview_port() -> PdfPreview:
    """Provide the PDF preview port a request uses.

    Returns:
        The frozen fixture adapter, which approves only the committed synthetic PDF and refuses
        everything else behind its fail-closed scanner. A test overrides this dependency to observe
        the port's gates or to inject a scripted parser; the routes never build one themselves, so a
        replacement needs no route change.
    """
    return FixturePdfPreview()


def input_acquisition_port() -> SourceAcquisition:
    """Provide the URL acquisition port a request uses.

    Returns:
        The frozen fixture adapter, which resolves the committed synthetic locators and refuses
        every other one. It opens no socket; operational transport replaces it behind the same port.
    """
    return FixtureSourceAcquisition()


def intake_service(
    engine: Annotated[Engine, Depends(application_engine)],
    store: Annotated[RecordStore, Depends(record_store)],
    preview: Annotated[PdfPreview, Depends(input_preview_port)],
    acquisition: Annotated[SourceAcquisition, Depends(input_acquisition_port)],
) -> IntakeService:
    """Provide one intake service per request over the application's engine and ports.

    Args:
        engine: The application's engine; the commit path borrows its connections.
        store: Scope-filtered store the service's journey guard reads.
        preview: PDF preview port, resolved by `input_preview_port`.
        acquisition: URL acquisition port, resolved by `input_acquisition_port`.

    Returns:
        The composed service. Constructing it opens no connection, contacts no host and calls no
        model, so a request refused for a missing session never creates a database file.
    """
    return build_intake_service(
        store=store,
        ingestion=SourceIngestionService(store=store, committer=SqliteCommitter(engine)),
        new_run_id=mint_run_id,
        acquisition=acquisition,
        preview=preview,
    )


def journey_scope(
    scope: Annotated[Scope, Depends(principal_scope)], journey_id: JourneyId
) -> Scope:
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


@router.post(
    "/{journey_id}/inputs",
    response_model=InputEnvelope,
    status_code=CREATED_STATUS,
    operation_id="createJourneyInput",
    summary="Store one job or candidate input",
    description=(
        "Store one private input for the journey: a pasted text, a fixture URL, or the text a "
        "learner confirmed from a PDF preview. A URL that cannot be resolved is refused with its "
        "typed code and safe text, and nothing is stored, so the client can submit the same fields "
        "as a paste. A repeated request with the same Idempotency-Key returns the snapshot the "
        "first attempt committed; the same key with a different body is a 409."
    ),
    openapi_extra={"requestBody": SUBMISSION_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        409: {"model": FailureEnvelope, "description": CONFLICT_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION},
    },
)
async def create_journey_input(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    idempotency_key: IdempotencyKeyHeader,
    store: Annotated[RecordStore, Depends(record_store)],
    service: Annotated[IntakeService, Depends(intake_service)],
) -> InputEnvelope | JSONResponse:
    """Store one input for the authenticated owner's journey.

    The journey's ownership is proved first, then the body is read here — one bounded chunk at a
    time — and the service call runs off the event loop because it commits and, for a preview
    confirmation, hashes text.

    Args:
        request: Request whose body is read once, bounded, and never logged.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        idempotency_key: `Idempotency-Key` header value that makes the save replayable. The H2
            header declaration is reused, so the API has one spelling of the key's bounds.
        store: Scope-filtered record store the journey guard reads.
        service: Intake service bound to the application's engine and ports.

    Returns:
        The success envelope with the committed snapshot, or — for a body that declared another
        media type or exceeded its cap — the failure envelope with `415` or `413`.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope. The
            guard runs before the media-type check and before a byte of the body is read, so a
            foreign journey is refused identically for every body.
        ValidationFailure: `INVALID_DOCUMENT` (422) when the body is not a valid submission, the
            text breaks the input-text rule, or a stored provenance hash no longer matches.
        ConflictFailure: `IDEMPOTENCY_CONFLICT` (409) when the key already committed a different
            request; nothing was written.
        SourceAcquisitionError: The URL flow's typed refusal, rendered with its mapped status —
            `SOURCE_UNAVAILABLE` (503) for a locator the port could not resolve, `422` for one it
            refuses as invalid — and the port's safe text; nothing was stored.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    journey = _bound_journey(scope)
    with _audited(request, InputAuditAction.SAVE_INPUT, journey):
        # Ownership first: plan section 4 resolves the identifier before reading text, so no
        # submitted body can influence whether a journey appears to exist.
        _require_journey(store, scope)
        if _media_type(request) != JSON_MEDIA_TYPE:
            return _gate_refusal(
                request,
                action=InputAuditAction.SAVE_INPUT,
                journey_id=journey,
                status_code=UNSUPPORTED_MEDIA_TYPE_STATUS,
                message=SUBMISSION_MEDIA_TYPE_MESSAGE,
                details={"field": "content_type"},
            )
        body = await _bounded_body(request, MAX_SUBMISSION_BODY_BYTES)
        if body is None:
            return _gate_refusal(
                request,
                action=InputAuditAction.SAVE_INPUT,
                journey_id=journey,
                status_code=CONTENT_TOO_LARGE_STATUS,
                message=SUBMISSION_OVERSIZE_MESSAGE,
                details={"field": "body", "limit": MAX_SUBMISSION_BODY_BYTES},
            )
        submission = _submission(body)
        # The commit path, the idempotency lookup and any confirmation hashing block; running them
        # in the threadpool keeps the event loop serving other requests meanwhile.
        saved = await run_in_threadpool(_dispatch, service, scope, submission, idempotency_key)
    _audit_saved(request, journey, saved)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return _saved_envelope(saved)


@router.get(
    "/{journey_id}/inputs",
    response_model=InputListEnvelope,
    operation_id="listJourneyInputs",
    summary="List one journey's inputs",
    description=(
        "List the inputs the journey holds, ordered by input identifier, with metadata only. A "
        "foreign journey and an unknown one are answered identically, and a journey with no input "
        "returns an empty list rather than a failure."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def list_journey_inputs(
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(record_store)],
) -> InputListEnvelope:
    """List one journey's inputs inside the caller's scope.

    Args:
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store.

    Returns:
        The success envelope with `{"inputs": [...]}` ordered by input identifier, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope,
            identical to an unknown identifier.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if a stored row no longer decodes.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    # The journey guard runs first so a journey with no input answers an empty list while a journey
    # the caller cannot see answers the same NOT_FOUND every other route answers.
    _require_journey(store, scope)
    records = store.list(scope, RecordType.SOURCE)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return InputListEnvelope(
        result=InputListResult(
            inputs=tuple(_summary(_captured_source(record)) for record in records)
        )
    )


@router.get(
    "/{journey_id}/inputs/{input_id}",
    response_model=InputReadEnvelope,
    operation_id="readJourneyInput",
    summary="Read one input with its exact text",
    description=(
        "Read one input of the journey: its metadata, its locator, the exact stored text, "
        "re-verified against the hash the snapshot recorded, and the lineage stored beside a text "
        "confirmed from a preview — the preview hash, whether the text was edited, whether its "
        "page locators were retained and the capture date, which is null on this path. The lineage "
        "proves the saved text against the hash the learner confirmed, not that the text came from "
        "the document that was previewed. An input of another journey, of another account and an "
        "unknown identifier are answered identically."
    ),
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
    },
)
def read_journey_input(
    input_id: SourceId,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(record_store)],
) -> InputReadEnvelope:
    """Read one input and its exact text inside the caller's scope.

    Args:
        input_id: Input to read, from the path, validated as a `source:<uuid7>` value.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store.

    Returns:
        The success envelope with the input document, its locator, the stored lineage when there is
        one, and the exact text, uncacheable.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the input is not visible in this owner and journey,
            identical to an unknown identifier. The scope filter runs inside the statement, so no
            second lookup can distinguish the two.
        InvalidDocumentFailure: `INVALID_DOCUMENT` (422) if the stored row or its text hash no
            longer matches what the commit wrote.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session, raised before this handler.
    """
    record = store.read(scope, input_id)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return InputReadEnvelope(result=_stored_input(record))


@router.post(
    "/{journey_id}/inputs/pdf-preview",
    response_model=PreviewEnvelope,
    operation_id="previewJourneyInputPdf",
    summary="Preview an uploaded PDF",
    description=(
        "Run the PDF gates and return editable text with page locators, marked non-authoritative. "
        "Nothing is stored and no identifier is minted: the text becomes a source only when the "
        "learner confirms it through `createJourneyInput`. A refused document is answered with its "
        "typed code and safe text, which is the client's signal to offer paste instead."
    ),
    openapi_extra={"requestBody": PDF_PREVIEW_REQUEST_BODY},
    responses={
        401: {"model": FailureEnvelope, "description": UNAUTHENTICATED_RESPONSE_DESCRIPTION},
        403: {"model": FailureEnvelope, "description": CSRF_RESPONSE_DESCRIPTION},
        404: {"model": FailureEnvelope, "description": NOT_FOUND_RESPONSE_DESCRIPTION},
        413: {"model": FailureEnvelope, "description": CONTENT_TOO_LARGE_RESPONSE_DESCRIPTION},
        415: {"model": FailureEnvelope, "description": UNSUPPORTED_MEDIA_TYPE_RESPONSE_DESCRIPTION},
        422: {"model": FailureEnvelope, "description": REJECTED_REQUEST_RESPONSE_DESCRIPTION},
        503: {"model": FailureEnvelope, "description": SOURCE_UNAVAILABLE_RESPONSE_DESCRIPTION},
    },
)
async def preview_journey_input_pdf(
    request: Request,
    response: Response,
    scope: Annotated[Scope, Depends(journey_scope)],
    store: Annotated[RecordStore, Depends(record_store)],
    service: Annotated[IntakeService, Depends(intake_service)],
) -> PreviewEnvelope | JSONResponse:
    """Preview one private PDF for the authenticated owner's journey.

    Args:
        request: Request whose body is read once, bounded, and never logged.
        response: Response the no-store header is attached to.
        scope: Owner and journey the session and the path prove.
        store: Scope-filtered record store the journey guard reads.
        service: Intake service whose preview port applies the document gates.

    Returns:
        The success envelope with the non-authoritative preview, or the failure envelope with `415`
        or `413` when the transport refused the body before the port saw it.

    Raises:
        NotFoundFailure: `NOT_FOUND` (404) if the journey is not visible in the caller's scope. The
            guard runs before the media-type check, before a byte of the body is read and before the
            port is reached, so a foreign journey is refused identically for every upload.
        PdfPreviewError: The port's typed refusal — a wrong type, a bad signature, an oversize file,
            a scan verdict that is not clean, a timeout or a malformed document — rendered with its
            own mapped status and the port's safe text. Nothing was stored either way.
        PermissionFailure: `UNAUTHENTICATED` (401) without a session or `ACCESS_DENIED` (403)
            without the session's `X-CSRF-Token`; both are raised before this handler runs.
    """
    journey = _bound_journey(scope)
    with _audited(request, InputAuditAction.PREVIEW_PDF, journey):
        # Ownership first: no upload is buffered and no port called for a journey the caller cannot
        # see.
        _require_journey(store, scope)
        if _media_type(request) != PDF_MEDIA_TYPE:
            return _gate_refusal(
                request,
                action=InputAuditAction.PREVIEW_PDF,
                journey_id=journey,
                status_code=UNSUPPORTED_MEDIA_TYPE_STATUS,
                message=WRONG_MEDIA_TYPE_MESSAGE,
                details={"field": "declared_media_type"},
            )
        content = await _bounded_body(request, MAX_PDF_BODY_BYTES)
        if content is None:
            return _gate_refusal(
                request,
                action=InputAuditAction.PREVIEW_PDF,
                journey_id=journey,
                status_code=CONTENT_TOO_LARGE_STATUS,
                message=OVERSIZE_FILE_MESSAGE,
                details={"field": "content", "limit": MAX_PDF_BODY_BYTES},
            )
        # The declared type travels to the port unchanged: this route decided only that the body was
        # worth reading, and the port applies its own declared-type, signature, size and scan gates.
        upload = PdfUpload(
            content=content, declared_media_type=request.headers.get(CONTENT_TYPE_HEADER, "")
        )
        outcome = await run_in_threadpool(service.preview_pdf, scope, upload)
        if isinstance(outcome, PasteFallback):
            # A refusal is the port's typed error, rebuilt from the port's own kind, so the one
            # error mapper renders the mapped status, the safe message and the documented
            # retryability.
            raise _preview_refusal(outcome)
    _audit_previewed(request, journey)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    return _preview_envelope(outcome)


def _media_type(request: Request) -> str:
    """Return the request's declared media type, lowercased and without parameters.

    Args:
        request: Incoming request; only the `Content-Type` header is read and the body is untouched.

    Returns:
        The media type before any `;` parameter, lowercased, or an empty string when the header is
        absent. The same normalisation the preview port documents, applied by the route so an upload
        of the wrong kind is refused before its bytes are read.
    """
    return request.headers.get(CONTENT_TYPE_HEADER, "").split(";", 1)[0].strip().lower()


def _declared_length(request: Request) -> int | None:
    """Return the body size the client declared, when it declared a usable one.

    Args:
        request: Incoming request; only the `Content-Length` header is read.

    Returns:
        The declared size when it is a non-negative integer, otherwise `None`. A missing or
        unparsable value leaves the decision to the streaming cap, so the bound holds either way and
        a wrong declaration cannot widen it.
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
        request: Request whose body is read once. It has no declared body parameter, so this is the
            only read and it happens after the session, the CSRF check and the scope resolved.
        limit: Largest body the caller will accept, in bytes.

    Returns:
        The body, or `None` when the declared or the streamed size exceeded `limit`. On a refusal
        the stream is closed, so no further chunk is read and nothing partial is handed to a parser.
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


def _submission(body: bytes) -> InputSubmissionRequest:
    """Validate one submission body into its request document.

    Args:
        body: Body already read and bounded; untrusted and decoded only by pydantic.

    Returns:
        The validated submission.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` (422) when the body is not a JSON document, does not
            match the model, or names two sources. The details carry the rejected field's name when
            pydantic reported an identifier-shaped location and never the submitted value.
    """
    try:
        return InputSubmissionRequest.model_validate_json(body)
    except ValidationError as error:
        raise ValidationFailure(
            ErrorCode.INVALID_DOCUMENT,
            INVALID_REQUEST_MESSAGE,
            details=_rejected_field(error),
        ) from error


def _rejected_field(error: ValidationError) -> ErrorDetails | None:
    """Reduce a body-validation failure to one allowlisted `field` detail.

    The reduction is the one the request-validation handler applies to a declared body. It is
    repeated here because this module validates its body itself, and pydantic's error list also
    carries the submitted input, which may be private text or another actor's content.

    Args:
        error: Rejection of the body this route parsed.

    Returns:
        A one-entry mapping naming the rejected location when it is identifier-shaped, otherwise
        `None` so an unknown key is dropped rather than echoed.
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


def _dispatch(
    service: IntakeService, scope: Scope, submission: InputSubmissionRequest, key: str
) -> SavedSource:
    """Run the one intake operation the submission asks for.

    Args:
        service: Intake service bound to the application's engine and ports.
        scope: Owner and journey the session and the path prove.
        submission: Validated request document.
        key: `Idempotency-Key` header value the save is recorded under.

    Returns:
        The committed or replayed snapshot.

    Raises:
        SourceAcquisitionError: The URL flow's typed refusal; nothing was stored.
        ValidationFailure: If the text or metadata breaks its rule.
        ConflictFailure: If the key already committed a different request.
        NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
        InvalidDocumentFailure: If a stored receipt or row no longer decodes.
    """
    if submission.url is not None:
        outcome = service.save_url(
            scope,
            UrlSubmission(
                idempotency_key=key,
                kind=submission.kind,
                url=submission.url,
                title=submission.title,
                applicability=submission.applicability,
                publisher=submission.publisher,
            ),
        )
        if isinstance(outcome, PasteFallback):
            # The URL port refused the locator: re-raise its typed failure so the one error mapper
            # renders the mapped status, and write nothing (neither step of the flow stored data).
            raise _acquisition_refusal(outcome)
        return outcome
    text_submission = TextSubmission(
        idempotency_key=key,
        kind=submission.kind,
        text=submission.text if submission.text is not None else "",
        title=submission.title,
        locator=_route_locator(scope, uploaded=submission.preview is not None),
        applicability=submission.applicability,
        publisher=submission.publisher,
        preview=submission.preview,
    )
    if submission.preview is not None:
        return service.save_confirmed_preview(scope, text_submission)
    return service.save_text(scope, text_submission)


def _route_locator(scope: Scope, *, uploaded: bool) -> str:
    """Build the private locator a route-derived submission is recorded under.

    Args:
        scope: Owner and journey the request acts in; the journey is always bound for these routes.
        uploaded: True when the text came from a confirmed PDF preview, False for a paste.

    Returns:
        `upload:<journey>` or `paste:<journey>`. The value is derived rather than accepted from the
        client, so no submitted path, filename or URL can become stored provenance, and a retry
        builds the identical locator the first attempt stored.
    """
    journey = _bound_journey(scope)
    prefix = UPLOAD_LOCATOR_PREFIX if uploaded else PASTE_LOCATOR_PREFIX
    return f"{prefix}{journey}"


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
        raise ValueError("an input route needs a journey-bound scope")
    return journey


def _require_journey(store: RecordStore, scope: Scope) -> None:
    """Prove the journey exists in the caller's scope before a read or an upload.

    The check is the scoped journey projection read, so a journey of another owner, a journey that
    does not exist and a journey this owner does not hold raise the identical `NotFoundFailure`. It
    is also what lets the save and preview routes refuse a foreign journey before they read a body.

    Args:
        store: Scope-filtered record store.
        scope: Owner and journey the session and the path prove.

    Raises:
        NotFoundFailure: If the journey is not visible in the scope, identical to an unknown one.
        InvalidDocumentFailure: If the stored projection row cannot be typed.
    """
    store.read_journey(scope, _bound_journey(scope))


def _captured_source(record: StoredRecord[StrictModel]) -> CapturedSourceRecord:
    """Narrow one stored record to the captured-source document it must carry.

    Args:
        record: Record the scope-filtered read returned.

    Returns:
        The snapshot metadata and exact text the row holds.

    Raises:
        InvalidDocumentFailure: If the row's payload is not a captured source. The store selects the
            model by record type, so a mismatch means the row was written outside the commit path.
    """
    payload = record.payload
    if not isinstance(payload, CapturedSourceRecord):
        raise InvalidDocumentFailure(
            "the stored input is not a captured source record",
            record_id=record.record_id,
            field="record_type",
        )
    return payload


def _summary(source: CapturedSourceRecord) -> InputSummaryResult:
    """Map one stored snapshot onto the list document, without its text.

    Args:
        source: Snapshot metadata and text the row holds.

    Returns:
        The metadata document; the text stays on the server until one input is read.
    """
    snapshot = source.snapshot
    return InputSummaryResult(
        input_id=snapshot.id,
        version=snapshot.version,
        kind=snapshot.kind,
        title=snapshot.title,
        publisher=snapshot.publisher,
        applicability=snapshot.applicability,
        visibility=snapshot.visibility,
        content_hash=snapshot.content_hash,
        byte_count=len(source.text.encode("utf-8")),
        created_at=snapshot.fetched_at,
    )


def _stored_input(record: StoredRecord[StrictModel]) -> StoredInputResult:
    """Map one stored snapshot onto the read document, re-verifying its exact text.

    Args:
        record: Record the scope-filtered read returned.

    Returns:
        The metadata document with the stored locator, the lineage persisted beside the text when
        there is one, and the exact stored text with its byte count.

    Raises:
        InvalidDocumentFailure: If the row does not hold a captured source, or its text no longer
            matches the hash the snapshot recorded. Both mean the row was changed outside the
            commit path, so the text is refused rather than handed out unverified.
    """
    source = _captured_source(record)
    # The one input-text rule re-hashes the stored text, so an edited row cannot be served as the
    # snapshot it claims to be, and the byte count comes from the same normalised value.
    text = verify_text_hash(text=source.text, content_hash=source.snapshot.content_hash)
    return StoredInputResult(
        **_summary(source).model_dump(),
        locator=source.snapshot.locator,
        lineage=None if source.lineage is None else _stored_lineage(source.lineage),
        text=text.text,
        authoritative=True,
    )


def _stored_lineage(captured: CapturedPreviewLineage) -> StoredPreviewLineage:
    """Render the preview lineage persisted beside one stored text.

    Args:
        captured: Lineage the commit stored; every reported member is read from it, so a reload
            repeats the first save's answer instead of re-deriving one.

    Returns:
        The read document's lineage, with the capture date `None` on this path.
    """
    return StoredPreviewLineage(
        content_hash=captured.preview_content_hash,
        edited=captured.edited,
        page_locators_retained=captured.page_locators_retained,
        captured_at=captured.captured_at,
    )


def _saved_envelope(saved: SavedSource) -> InputEnvelope:
    """Render one committed snapshot with the operation that produced it.

    Args:
        saved: Envelope and document the intake service returned.

    Returns:
        The response envelope. The facade's `refs`, `warnings` and `usage` are fixed at this
        milestone and carry no information about this commit, so they are not repeated here; the
        snapshot identifier travels in the typed result document.
    """
    return InputEnvelope(
        operation=saved.envelope.operation,
        run_id=saved.envelope.run_id,
        result=saved.document,
    )


def _preview_envelope(preview: SourcePreview) -> PreviewEnvelope:
    """Render one non-authoritative preview with the operation that produced it.

    Args:
        preview: Envelope and document the intake service returned.

    Returns:
        The response envelope carrying the editable text, its page locators and the hash a
        confirmation compares against.
    """
    return PreviewEnvelope(
        operation=preview.envelope.operation,
        run_id=preview.envelope.run_id,
        result=preview.document,
    )


def _acquisition_refusal(fallback: PasteFallback) -> SourceAcquisitionError:
    """Rebuild the URL port's typed refusal from the recoverable fallback.

    Args:
        fallback: The service's fallback for a refused locator.

    Returns:
        The port's error for the same closed kind. Its code, safe message and retryability are
        computed by the same mapping the port used, so the transport adds no detail the port
        withheld and no value derived from the submitted locator.

    Raises:
        ValueError: If the fallback names a preview refusal, which would mean the URL flow answered
            with the wrong port's outcome.
    """
    if not isinstance(fallback.reason, AcquisitionRefusal):
        raise ValueError("a URL submission was refused by the PDF preview port")
    return SourceAcquisitionError(fallback.reason, fallback.message)


def _preview_refusal(fallback: PasteFallback) -> PdfPreviewError:
    """Rebuild the PDF port's typed refusal from the recoverable fallback.

    Args:
        fallback: The service's fallback for a refused document.

    Returns:
        The port's error for the same closed kind, with the code and retryability its own mapping
        derives and the port's safe text — which names the rule and directs the learner to paste.

    Raises:
        ValueError: If the fallback names an acquisition refusal, which would mean the preview flow
            answered with the wrong port's outcome.
    """
    if not isinstance(fallback.reason, PreviewRefusal):
        raise ValueError("a PDF preview was refused by the URL acquisition port")
    return PdfPreviewError(fallback.reason, fallback.message)


def _gate_refusal(
    request: Request,
    *,
    action: InputAuditAction,
    journey_id: JourneyId,
    status_code: int,
    message: str,
    details: ErrorDetails,
) -> JSONResponse:
    """Render one transport-gate refusal as the shared failure envelope and audit it.

    Args:
        request: Request being answered; its correlation identifier is echoed and no body is read.
        action: Audit action the refusal belongs to.
        journey_id: Journey the caller named; it is the caller's own scope in this branch.
        status_code: `413` for an over-cap body, `415` for a declared media type this route refuses.
        message: Safe fixed text naming the rule; it never quotes the body or a submitted value.
        details: Allowlisted D-06 facts only — `field`, and `limit` when the refusal is about size.

    Returns:
        A JSON response carrying `FailureEnvelope` with `INVALID_DOCUMENT`, the typed code the
        request's one telemetry event then reports, plus the correlation header, the security
        headers and `Cache-Control: no-store`, which the middleware chain would otherwise apply.
    """
    _audit(
        request,
        action=action,
        outcome=InputAuditOutcome.REFUSED,
        code=ErrorCode.INVALID_DOCUMENT,
        journey_id=journey_id,
    )
    record_error_code(request, ErrorCode.INVALID_DOCUMENT)
    envelope = FailureEnvelope(
        result=OperationFailure(
            code=ErrorCode.INVALID_DOCUMENT,
            message=message,
            details=dict(details),
            retryable=False,
        )
    )
    response = JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))
    response.headers[REQUEST_ID_HEADER] = ensure_request_id(request.scope)
    response.headers[CACHE_CONTROL_HEADER] = NO_STORE
    apply_security_headers(response)
    return response


@contextmanager
def _audited(request: Request, action: InputAuditAction, journey_id: JourneyId) -> Generator[None]:
    """Audit one refused action, then let the one error mapper render it.

    Args:
        request: Request being answered; only its correlation identifier is recorded.
        action: Audit action the refusal belongs to.
        journey_id: Journey the caller named.

    Yields:
        Control while the guarded statements run. A typed failure raised inside is audited once and
        re-raised unchanged, so the response is still the single mapped failure envelope and the
        record still carries only the code.
    """
    try:
        yield
    except RolewardError as error:
        _audit_failure(request, action, journey_id, error)
        raise


def _audit_failure(
    request: Request, action: InputAuditAction, journey_id: JourneyId, error: RolewardError
) -> None:
    """Audit one refused action with its typed code and no submitted value.

    Args:
        request: Request being answered; only its correlation identifier is recorded.
        action: Audit action the refusal belongs to.
        journey_id: Journey the caller named.
        error: The typed failure about to be re-raised for the one error mapper.

    Notes:
        A scope refusal is recorded without the journey identifier: the journey is not the caller's,
        and repeating a caller-supplied identifier would make the audit record the one place a
        guessed identifier appears to exist.
    """
    if isinstance(error, NotFoundFailure):
        _audit(
            request,
            action=action,
            outcome=InputAuditOutcome.NOT_FOUND,
            code=error.code,
            journey_id=None,
        )
        return
    _audit(
        request,
        action=action,
        outcome=InputAuditOutcome.REFUSED,
        code=error.code,
        journey_id=journey_id,
    )


def _audit_saved(request: Request, journey_id: JourneyId, saved: SavedSource) -> None:
    """Audit one committed or replayed save with its identifiers and content hash.

    Args:
        request: Request that performed the save; only its correlation identifier is recorded.
        journey_id: Journey the snapshot belongs to.
        saved: The service's envelope and typed document.
    """
    document = saved.document
    _audit(
        request,
        action=InputAuditAction.SAVE_INPUT,
        outcome=(InputAuditOutcome.REPLAYED if document.replayed else InputAuditOutcome.SUCCEEDED),
        journey_id=journey_id,
        input_id=document.source_id,
        content_hash=document.content_hash,
    )


def _audit_previewed(request: Request, journey_id: JourneyId) -> None:
    """Audit one successful preview, which stored nothing and minted no identifier.

    Args:
        request: Request that produced the preview; only its correlation identifier is recorded.
        journey_id: Journey the preview was requested for.
    """
    _audit(
        request,
        action=InputAuditAction.PREVIEW_PDF,
        outcome=InputAuditOutcome.SUCCEEDED,
        journey_id=journey_id,
    )


def _audit(
    request: Request,
    *,
    action: InputAuditAction,
    outcome: InputAuditOutcome,
    code: ErrorCode | None = None,
    journey_id: JourneyId | None = None,
    input_id: SourceId | None = None,
    content_hash: str | None = None,
) -> None:
    """Write the one redacted audit record of an upload action.

    Args:
        request: Request the action belongs to; its correlation identifier is the only value read.
        action: Which unsafe action this record reports.
        outcome: How it finished.
        code: Typed D-06 code when a gate, the service or a port refused the action.
        journey_id: Journey the action addressed, when it was the caller's own.
        input_id: Snapshot identifier a save committed or replayed.
        content_hash: SHA-256 of the committed text, on a save only.

    Notes:
        The record is deliberately closed: an action, an outcome, a code and identifiers. No byte,
        filename, locator, page text, excerpt, submitted field, submitted value or scanner detail is
        passed, so nothing a learner submitted can reach a log sink through this module.
    """
    _AUDIT_LOGGER.info(
        AUDIT_MESSAGE,
        extra=_audit_fields(
            request=request,
            action=action,
            outcome=outcome,
            code=code,
            journey_id=journey_id,
            input_id=input_id,
            content_hash=content_hash,
        ),
    )


def _audit_fields(
    *,
    request: Request,
    action: InputAuditAction,
    outcome: InputAuditOutcome,
    code: ErrorCode | None,
    journey_id: JourneyId | None,
    input_id: SourceId | None,
    content_hash: str | None,
) -> dict[str, str | None]:
    """Build the closed field set of one audit record.

    Args:
        request: Request that performed the action; only its correlation identifier is read.
        action: Which unsafe action this record reports.
        outcome: How it finished.
        code: Typed D-06 code, when there is one.
        journey_id: Journey the action addressed, when it was the caller's own.
        input_id: Snapshot identifier a save committed or replayed.
        content_hash: SHA-256 of the committed text, on a save only.

    Returns:
        The mapping handed to the logger's `extra`. The key set is fixed here, so a caller cannot
        add a field to the record by passing one.
    """
    fields: dict[str, str | None] = {
        "action": action.value,
        "outcome": outcome.value,
        "code": None if code is None else code.value,
        "request_id": ensure_request_id(request.scope),
        "journey_id": journey_id,
        "input_id": input_id,
        "content_hash": content_hash,
    }
    return fields
