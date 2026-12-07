"""The scoped intake application service: paste, fixture URL and PDF preview over one composition.

Engine Spec section 4.2 gives `ingest_source` one job — turn authorised private text into the
snapshot it was stored as — and PRD US-02/US-03 add two ways to reach it: a job URL that must
degrade to paste when it cannot be fetched, and a private PDF whose extracted text must be
previewed and confirmed before it becomes a source. This module is the application composition that
binds those three steps to one service, so the authenticated input routes (`I1.19`) and the backend
test harness call the same object rather than two assemblies of the same pieces.

One service, one facade, no second dispatch path
------------------------------------------------
The service owns one `OperationFacade` instance over one `OperationRegistry` built from the internal
catalogue plus this module's three strict payload/result/handler triples:

* `ingest_source` — commit one private text as a new immutable snapshot (paste, or a confirmed
  preview edit). The handler delegates to `SourceIngestionService`, which owns normalisation, the
  replay guard and the single commit boundary.
* `acquire_source_url` — resolve one locator through the `SourceAcquisition` port, whichever
  adapter the composition selected. It mints no identity and writes no record; a refusal is the
  typed `SourceAcquisitionError` the service turns into paste fallback.
* `preview_source_pdf` — run the `PdfPreview` gates and return editable text with page locators. It
  is explicitly non-authoritative: no snapshot, no receipt, no journal row and no source identifier
  exists for a preview.

`describe_contracts` stays registered, because the instance registry is the internal catalogue
extended rather than replaced. `INTERNAL_OPERATIONS` itself is untouched, so the probe remains
servable by an application that never builds this composition.

Scope is the first argument of every method and is never read from a payload
---------------------------------------------------------------------------
Each public method takes the `Scope` the runtime derived from the session and hands it to
`OperationFacade.execute`, which passes it to the handler unchanged. The handlers pass it to every
port call they make: the ingestion service's store and committer, and — for the two operations that
write nothing — the journey projection read that proves the scope before an adapter or a parser is
reached. A foreign owner, a foreign journey and an unknown journey therefore raise the identical
`NotFoundFailure` with the same message, no details and the same retryability; nothing here decides
existence before the statement does, and no public method accepts an owner or journey identifier.

Paste fallback is a typed outcome, not a swallowed failure
----------------------------------------------------------
A refused fixture URL and a refused PDF both surface as `PasteFallback`: the closed refusal kind,
the D-06 code that kind maps to, the port's safe message and its retryability, plus the fixed
`fallback="paste"` marker the transport maps to the paste path. The fallback carries no locator, no
fetched or page text and no scanner detail, and both refusing operations write nothing — so the
learner's stored data, an earlier snapshot and any draft held by the client are all untouched
(PRD US-02 AC3 "preserving other fields"). Everything else — a stale version, an idempotency
conflict, a bad document, a foreign scope — stays the typed `RolewardError` it already was.

Preview is not evidence; a confirmation is a new private text version
--------------------------------------------------------------------
`preview_pdf` returns text, page locators, the page count, the parser identity, the byte count and
the SHA-256 of the text under the one input-text rule (`roleward.engine.runtime.input_text`), in a
document marked `authoritative=False`. Text becomes a source only through `save_confirmed_preview`,
which
calls `ingest_source` with the submission's preview provenance. The saved text is whatever the
learner confirmed, normalised once by that same rule. Lineage is derived, not trusted: the saved
text's own hash is compared with the preview hash the client echoed back, and:

* when they are equal, the preview's page locators are retained only if they still reconstruct the
  saved text exactly, as `PreviewedDocument` requires;
* when they differ, the text was edited. The saved text is the edited text, `lineage.edited` is
  true, and every page locator is dropped because the offsets no longer address it (plan section 4:
  "drop any stale page locator for that text").

The client's echo cannot add a page claim: a locator that a caller invents is dropped by the
reconstruction check, and the page count and parser identity are display provenance for the preview,
not a statement about the saved snapshot. The derived lineage is stored beside the snapshot, so a
reload reports the same preview hash, edited flag, capture date and retained-locator answer without
re-deriving them.

Transaction boundary and privacy
--------------------------------
Each handler runs its scope guard as a short read, then calls one port or parser, then — for
`ingest_source` only — commits. Text is normalised before the commit opens, and no write
transaction spans a parser, a fetch or another port call. Refusals are built from the ports' static
messages and their allowlisted `field`/`limit` details; no PDF bytes, file path, page text, fetched
text, scanner verdict detail or submitted locator reaches a fallback, a ledger row or a log line,
because this module writes no log line at all and the refusing adapters write nothing either. A
successful preview does return the extracted text — that is the editable value the learner confirms
— but it writes nothing, and only a confirmation stores text.

Acquisition and preview adapters are selected by injection, never by this module
---------------------------------------------------------------------------
The two replaceable ports are arguments, not decisions: this module names no adapter of its own
and reads no setting. `build_intake_service` defaults each one to its frozen fixture
implementation — `FixtureSourceAcquisition` resolves the committed synthetic URLs and refuses every
other locator, and `FixturePdfPreview` parses only the registered synthetic PDF — and the
application picks otherwise by passing the port in. That is how the operational
`HttpSourceAcquisition` is selected (B5.05): `roleward.api.routes.inputs.input_acquisition_port` is
the one dependency a deployment resolves, and a composition that wants live acquisition supplies
the adapter there or overrides the dependency. Both paths therefore reach `IntakeService` through
the same `acquisition=` seam, so a replacement needs no change here, no route change and no new
refusal. No network, no live scanner, no model call and no provider credential is reachable from
this module.

Deliberately not here
---------------------
The extraction committer and the analysis composition belong to `I1.25`; the HTTP routes with body
limits, CSRF and audit events belong to `I1.19`. This module imports no web framework, so both can
use it unchanged. Two facade facts are worth stating rather than hiding: the envelope's `refs`,
`warnings` and `usage` are fixed by the facade at this milestone (the saved snapshot identifier
lives in the typed result document), and a snapshot's `fetched_at` is the commit instant the
ingestion service owns — the acquisition result reports the fixture's own capture date.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Final, Literal

from pydantic import AwareDatetime, Field, StringConstraints

from roleward.adapters.pdf_preview import FixturePdfPreview
from roleward.adapters.source_fixtures import FixtureSourceAcquisition
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.deletion import DeleteSourceResult
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import OperationResult
from roleward.engine.contracts.ids import RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SnapshotLocator,
    SourceApplicability,
    SourcePublisher,
    SourceTitle,
)
from roleward.engine.ports.pdf_preview import (
    MAX_PDF_PAGES,
    PdfPreview,
    PdfPreviewError,
    PreviewRefusal,
)
from roleward.engine.ports.source_acquisition import (
    AcquisitionRefusal,
    SourceAcquisition,
    SourceAcquisitionError,
)
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime.deletion import (
    SourceDeletionStore,
)
from roleward.engine.runtime.deletion import (
    delete_source as delete_source_runtime,
)
from roleward.engine.runtime.errors import PermissionFailure
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.ingestion import (
    INGEST_SOURCE_OPERATION,
    ConfirmedSourceSubmission,
    IngestedSource,
    SourceIngestionService,
    SourceSubmission,
)
from roleward.engine.runtime.input_text import (
    NormalisedText,
    PrivateInputText,
    normalise_input_text,
)
from roleward.engine.runtime.operation_registry import (
    DELETE_SOURCE,
    INTERNAL_OPERATIONS,
    DeleteSourcePayload,
    Operation,
    OperationRegistry,
    OperationRequest,
)

#: Registered name of the fixture URL acquisition operation (the URL half of `ingest_source`).
ACQUIRE_SOURCE_URL: Final[str] = "acquire_source_url"

#: Registered name of the private PDF preview operation (the PDF half of `ingest_source`).
PREVIEW_SOURCE_PDF: Final[str] = "preview_source_pdf"

#: Shortest accepted replay key, in characters; the H2 journey routes' header rule.
IDEMPOTENCY_KEY_MIN_LENGTH: Final[int] = 8

#: Longest accepted replay key, in characters.
IDEMPOTENCY_KEY_MAX_LENGTH: Final[int] = 128

#: Characters a replay key may use.
#:
#: The key is a caller-chosen identifier that reaches the idempotency table, so it is restricted to
#: the URL-safe set. The same rule guards the H2 `Idempotency-Key` header; it is stated here as
#: well because these operations carry the key in their validated payload, and a shared home for
#: both spellings is a later H2/I1.19 change rather than one this card may make.
IDEMPOTENCY_KEY_PATTERN: Final[str] = r"^[A-Za-z0-9._~-]+$"

#: Marker a refused URL or PDF carries so the transport maps it to the paste path (PRD US-02 AC3).
PASTE_FALLBACK: Final[Literal["paste"]] = "paste"

#: Safe text a composition without a source-deletion seam reports for `delete_source`.
#:
#: It names the missing collaborator and no row value, so the refusal cannot report a source as
#: deleted when the composition holds nothing that could delete it.
MISSING_DELETION_SEAM_MESSAGE: Final[str] = (
    "this composition holds no source-deletion seam, so no source can be removed; the application "
    "composes the storage-backed deletion adapter before the route is mounted"
)

#: Payload and options the facade accepts. Options are closed and empty at this milestone, so one
#: immutable instance is reused instead of constructing an equal value per call.
NO_OPTIONS: Final[OperationOptions] = OperationOptions()

#: Replay key of one intake submission: bounded, URL-safe and caller-chosen.
IdempotencyKey = Annotated[
    str,
    StringConstraints(
        min_length=IDEMPOTENCY_KEY_MIN_LENGTH,
        max_length=IDEMPOTENCY_KEY_MAX_LENGTH,
        pattern=IDEMPOTENCY_KEY_PATTERN,
    ),
]

#: Documented source kind of one private text, for example `job_text` or `candidate_text`.
#:
#: The snapshot contract names the field but enumerates no values, so this accepts the documented
#: string rather than inventing a closed vocabulary (plan section 5: a closed set is a version
#: event, and E1 owns one). Surrounding whitespace is stripped, which is what the store already
#: requires of the value it records.
PrivateTextKind = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: A non-empty string exactly as submitted: private text, a locator or a declared media type.
#:
#: Nothing is stripped or otherwise rewritten here. Text is normalised once by the input-text rule,
#: and a locator and a media type are validated by the port that consumes them, so a message here
#: never changes a value a later gate compares.
SubmittedString = Annotated[str, StringConstraints(min_length=1)]

#: Lowercase or uppercase hexadecimal SHA-256 of one text's stored bytes.
TextHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-fA-F]{64}$")]

#: Parser identity a preview reports, for example `pypdf 7.2.0`, echoed back on confirmation.
ParserIdentity = Annotated[
    str,
    StringConstraints(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9 ._+()-]*$"),
]


class PreviewPage(StrictModel):
    """One page's slice of a preview text, as the preview reported it and the confirmation echoes.

    The offsets are the port's own convention: zero-based Unicode code-point indices with an
    exclusive end into the preview text. The model is shared by the preview result and the
    confirmation payload because it is the same fact in both directions; it proves only the bounds,
    because whether a locator still addresses the saved text is decided against that text in
    `_retained_pages`.

    Attributes:
        page_number: One-based page number in the document.
        start: Code-point offset of the page's first character.
        end: Exclusive code-point offset after its last character.
    """

    page_number: Annotated[int, Field(ge=1, le=MAX_PDF_PAGES)]
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=0)]


class PreviewProvenance(StrictModel):
    """What a confirmation says about the preview its text came from.

    The value is echoed by the client from a `SourcePreviewResult`, so every field is untrusted
    until it is compared with the text actually being saved. `content_hash` is that comparison: the
    service hashes the confirmed text with the one input-text rule and treats a mismatch as "the
    learner edited the preview". The remaining fields are display provenance — a page count and the
    identity of the parser that produced the preview — and cannot widen what is saved.

    Attributes:
        content_hash: SHA-256 of the preview text, in either case.
        page_count: Pages the preview reported, including pages without text.
        parser: Parser identity the preview reported, for example `pypdf 7.2.0`.
        pages: Page locators the preview reported, in page order.
    """

    content_hash: TextHash
    page_count: Annotated[int, Field(ge=1, le=MAX_PDF_PAGES)]
    parser: ParserIdentity
    pages: tuple[PreviewPage, ...] = ()


class TextSubmission(StrictModel):
    """One private text submitted for storage: a pasted text or a confirmed preview edit.

    The model is both the service's argument and the `ingest_source` payload, so the facade
    validates exactly what the caller assembled and no second shape exists between the route and
    the operation. It has no owner, journey or source identifier field: identity is minted by the
    ingestion service and authority comes from the `Scope` argument, so a payload cannot name whose
    record to write.

    Attributes:
        idempotency_key: Caller-chosen replay key, unique per owner, journey and operation.
        kind: Documented source kind the snapshot records, for example `job_text`.
        text: The text exactly as submitted; the input-text rule normalises it once.
        title: Display title the snapshot records.
        locator: Private locator the text came from: the fetch's canonical URL, an upload locator
            or a stable paste locator supplied by the route.
        applicability: What the content applies to.
        publisher: Publisher or site name when known.
        preview: Preview provenance on a confirmed preview, otherwise `None`.
    """

    idempotency_key: IdempotencyKey
    kind: PrivateTextKind
    text: SubmittedString
    title: SourceTitle
    locator: SnapshotLocator
    applicability: SourceApplicability
    publisher: SourcePublisher | None = None
    preview: PreviewProvenance | None = None


class UrlSubmission(StrictModel):
    """One job URL submission plus the descriptive fields the learner already filled in.

    The URL itself has no grammar rule here: the acquisition port validates and canonicalises it,
    so the fetch policy has exactly one spelling. The other fields are validated now, before a
    fetch, so a blocked URL leaves a submission whose metadata can still be stored through the paste
    path unchanged.

    Attributes:
        idempotency_key: Replay key the resolved text will be stored under.
        kind: Documented source kind the snapshot records.
        url: Locator to resolve, for example an https job-advert URL.
        title: Display title the snapshot records.
        applicability: What the content applies to.
        publisher: Publisher or site name when known.
    """

    idempotency_key: IdempotencyKey
    kind: PrivateTextKind
    url: SubmittedString
    title: SourceTitle
    applicability: SourceApplicability
    publisher: SourcePublisher | None = None


class PdfUpload(StrictModel):
    """One private PDF upload, exactly as the transport received it.

    The bytes are untrusted and deliberately unbounded here: the preview port applies the
    declared-type, signature, size, scan, page and time gates in its documented order before a
    parser sees them, and bounding the request body is the transport's job (`I1.19`), not a rule
    this model restates.

    Attributes:
        content: The uploaded bytes, exactly as received.
        declared_media_type: Media type the client declared; never inferred from the bytes.
    """

    content: bytes
    declared_media_type: SubmittedString


class SourcePreviewResult(StrictModel):
    """Editable preview text with its locators, marked non-authoritative.

    Nothing about this value is stored. It deliberately carries no snapshot identifier, so a caller
    cannot mistake a preview for saved evidence: the learner must confirm it, and only then does
    `ingest_source` mint a `source:<uuid7>` snapshot.

    Attributes:
        text: Extracted text with line endings normalised once, in the ingest offset space.
        pages: One locator per page that carried text, in page order.
        page_count: Pages the parser reported, including pages without text.
        parser: Parser identity, for example `pypdf 7.2.0`.
        byte_count: Size of `text` as UTF-8 bytes.
        content_hash: SHA-256 of `text`, the hash a confirmation compares against.
        authoritative: Always `False`; a preview is not a snapshot.
    """

    text: str
    pages: tuple[PreviewPage, ...]
    page_count: int
    parser: str
    byte_count: int
    content_hash: str
    authoritative: Literal[False] = False


class AcquiredSourceResult(StrictModel):
    """One fixture URL's text with the provenance a snapshot will keep.

    The acquisition writes nothing, so the value is a candidate rather than a record: the composed
    URL flow stores `text` under the canonical `locator` through `ingest_source`, which is where
    identity, idempotency and retention apply.

    Attributes:
        locator: Canonical locator the text was read from — the final hop of any redirect chain.
        text: Fetched text with line endings normalised once, in the ingest offset space.
        fetched_at: Capture date the fixture replays, timezone-aware.
        byte_count: Size of `text` as UTF-8 bytes.
        content_hash: SHA-256 of `text`, in the same space the ingest rule hashes.
        authoritative: Always `False`; a fetch is not a snapshot.
    """

    locator: str
    text: str
    fetched_at: AwareDatetime
    byte_count: int
    content_hash: str
    authoritative: Literal[False] = False


class PreviewLineage(StrictModel):
    """How a saved text relates to the preview it was confirmed from.

    The hash, edited flag and retained-locator answer are rendered from the lineage persisted beside
    the saved snapshot; the page count, parser identity and locator offsets are the untrusted
    display values the confirmation echoed.

    Attributes:
        content_hash: SHA-256 of the preview text the confirmation asserted.
        page_count: Pages the preview reported.
        parser: Parser identity the preview reported.
        edited: True when the saved text differs from the preview text.
        pages: Page locators, retained only for an unedited text whose locators still reconstruct
            it; empty once the text was edited, because the offsets no longer address it.
    """

    content_hash: str
    page_count: int
    parser: str
    edited: bool
    pages: tuple[PreviewPage, ...]


class IngestedSourceResult(StrictModel):
    """One committed private text snapshot, exactly as it was stored.

    Attributes:
        source_id: Application-issued `source:<uuid7>` identifier.
        version: Immutable snapshot version; always `1` for a captured source.
        kind: Documented source kind the snapshot records.
        title: Display title the snapshot records.
        locator: Private locator the text came from.
        applicability: What the content applies to.
        content_hash: SHA-256 of the exact stored UTF-8 bytes, so a changed text is a new hash.
        byte_count: Size of the stored text as UTF-8 bytes.
        created_at: Commit instant the stored row carries, timezone-aware.
        replayed: True when the commit returned an earlier attempt's receipt.
        lineage: Preview provenance on a confirmed preview, otherwise `None`.
    """

    source_id: SourceId
    version: int
    kind: str
    title: str
    locator: str
    applicability: str
    content_hash: str
    byte_count: int
    created_at: AwareDatetime
    replayed: bool
    lineage: PreviewLineage | None = None


@dataclass(frozen=True, slots=True)
class SavedSource:
    """One intake write: the facade envelope and the typed result document it carries.

    Both values describe the same commit; the envelope is what a route renders (`operation`,
    `run_id`, `status`) and the document is what a caller reads. Keeping both means no caller has
    to decode the envelope's JSON payload by hand or build a second envelope.
    """

    envelope: OperationResult
    document: IngestedSourceResult


@dataclass(frozen=True, slots=True)
class SourcePreview:
    """One preview: the facade envelope and the typed, non-authoritative preview document."""

    envelope: OperationResult
    document: SourcePreviewResult


@dataclass(frozen=True, slots=True)
class PasteFallback:
    """The typed recoverable outcome of a refused URL or PDF: no content was written.

    Attributes:
        reason: Closed refusal kind the port reported, for example `blocked` or `scan_unavailable`.
        code: D-06 code that kind maps to, so the transport needs no second vocabulary.
        message: The port's safe message; it names the rule and never the locator or the document.
        retryable: True only for the transient refusals the port marks as worth another attempt.
        fallback: Fixed marker telling the client to offer paste (PRD US-02 AC3).
    """

    reason: AcquisitionRefusal | PreviewRefusal
    code: ErrorCode
    message: str
    retryable: bool
    fallback: Literal["paste"] = PASTE_FALLBACK


#: What the URL flow returns: a saved snapshot or the recoverable paste fallback.
type UrlIntakeOutcome = SavedSource | PasteFallback

#: What the preview flow returns: a non-authoritative preview or the recoverable paste fallback.
type PreviewIntakeOutcome = SourcePreview | PasteFallback


class IntakeService:
    """The scoped intake operations over one facade, one fixture set and one scope per call.

    The service holds no per-call state: every collaborator is injected and every method takes the
    authenticated `Scope` as its first argument, so one instance serves the routes and a test
    harness with no difference in behaviour. The facade and its registry are built here, once, and
    the registry is the internal catalogue extended with this service's three operations, so a
    caller addresses them by name through the one dispatch path.

    Attributes:
        _store: Scope-filtered record reads; used for the journey guard before a port or parser.
        _ingestion: The `ingest_source` engine service, which owns normalisation, replay and commit.
        _acquisition: Replaceable fixture URL acquisition port.
        _preview: Replaceable fixture PDF preview port.
        _deletion: The transactional source-deletion seam `delete_source` delegates to.
        _clock: Injected instant source the source-deletion result is stamped with.
        _registry: Instance registry: the internal catalogue plus the four intake operations.
        _facade: The one facade every operation is executed through.
    """

    def __init__(
        self,
        *,
        store: RecordStore,
        ingestion: SourceIngestionService,
        acquisition: SourceAcquisition,
        preview: PdfPreview,
        new_run_id: Callable[[], RunId],
        deletion: SourceDeletionStore | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """Bind the intake operations to their collaborators and register their handlers.

        Args:
            store: Scope-filtered record store; its `read_journey` proves the journey before a port
                writes or a parser runs.
            ingestion: Engine service that owns `ingest_source`: normalisation, the replay guard and
                the single commit boundary.
            acquisition: URL acquisition port; the fixture adapter in the application, a double in
                a test.
            preview: PDF preview port; the fixture adapter in the application, a double in a test.
            new_run_id: Source of operation-run identifiers for the facade, so a caller can supply
                a deterministic source and the application its UUIDv7 factory.
            deletion: Transactional source-deletion port, or `None` for a composition that serves
                the three intake operations only. A composition without one still registers
                `delete_source` and refuses it with a typed policy failure, so no caller guesses
                whether the operation is available.
            clock: Instant source the source-deletion result is stamped with, or `None` for the
                current UTC instant. A test pins it so a receipt is reproducible.
        """
        self._store = store
        self._ingestion = ingestion
        self._acquisition = acquisition
        self._preview = preview
        self._new_run_id = new_run_id
        self._deletion = deletion
        self._clock: Callable[[], datetime] = _utc_now if clock is None else clock
        self._registry: OperationRegistry = INTERNAL_OPERATIONS.with_operations(
            (
                Operation(
                    name=INGEST_SOURCE_OPERATION,
                    payload_model=TextSubmission,
                    result_model=IngestedSourceResult,
                    handler=self._ingest_source,
                ),
                Operation(
                    name=ACQUIRE_SOURCE_URL,
                    payload_model=UrlSubmission,
                    result_model=AcquiredSourceResult,
                    handler=self._acquire_source_url,
                ),
                Operation(
                    name=PREVIEW_SOURCE_PDF,
                    payload_model=PdfUpload,
                    result_model=SourcePreviewResult,
                    handler=self._preview_source_pdf,
                ),
                Operation(
                    name=DELETE_SOURCE,
                    payload_model=DeleteSourcePayload,
                    result_model=DeleteSourceResult,
                    handler=self._delete_source,
                ),
            )
        )
        self._facade = OperationFacade(new_run_id=new_run_id, registry=self._registry)

    def operation_names(self) -> tuple[str, ...]:
        """Return the registered operation names this service serves, in registration order.

        The probe comes first because the instance registry extends the internal catalogue rather
        than replacing it. Exposing the names lets a route or a receipt state the surface without
        handing out the registry, so the facade stays the only dispatch path.
        """
        return self._registry.names()

    def save_text(self, scope: Scope, submission: TextSubmission) -> SavedSource:
        """Store one pasted private text as an immutable snapshot.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            submission: Validated submission whose `preview` must be absent, because a pasted text
                has no preview to inherit provenance from.

        Returns:
            The committed snapshot document and the envelope that carries it. A repeat with the same
            key and text replays the stored snapshot with `replayed=True`.

        Raises:
            ValueError: If the submission carries preview provenance. That is a caller defect: the
                confirm path is `save_confirmed_preview`.
            ValidationFailure: If the text, kind or descriptive metadata breaks its rule.
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`; nothing is written.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            InvalidDocumentFailure: If a stored receipt or row no longer decodes.
        """
        if submission.preview is not None:
            raise ValueError(
                "a pasted text carries no preview lineage; confirm a preview instead of pasting it"
            )
        return self._ingest(scope, submission)

    def save_confirmed_preview(self, scope: Scope, submission: TextSubmission) -> SavedSource:
        """Store the text a learner confirmed from a preview as a new private snapshot.

        Args:
            scope: Authenticated owner and journey; passed to the operation unchanged.
            submission: Validated submission whose `preview` provenance must be present and whose
                `text` is the confirmed text — edited or unchanged.

        Returns:
            The committed snapshot with its lineage: an edited text is stored exactly as submitted
            with its page locators dropped, and an unchanged one keeps the locators that still
            reconstruct it.

        Raises:
            ValueError: If the submission carries no preview provenance. That is a caller defect:
                a paste is stored with `save_text`.
            ValidationFailure: If the text, kind or descriptive metadata breaks its rule.
            ConflictFailure: `STALE_VERSION` or `IDEMPOTENCY_CONFLICT`; nothing is written.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            InvalidDocumentFailure: If a stored receipt or row no longer decodes.
        """
        if submission.preview is None:
            raise ValueError(
                "a confirmed preview needs the provenance it was confirmed from; "
                "store a pasted text instead"
            )
        return self._ingest(scope, submission)

    def preview_pdf(self, scope: Scope, upload: PdfUpload) -> PreviewIntakeOutcome:
        """Preview one private PDF without saving anything.

        Args:
            scope: Authenticated owner and journey; the journey is proved before the parser runs.
            upload: The uploaded bytes and the media type the client declared.

        Returns:
            The non-authoritative preview document with its page locators, or `PasteFallback` when
            the port refused the document. Nothing is stored either way.

        Raises:
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one. The
                guard runs before the handler reaches the parser.
        """
        try:
            envelope = self._facade.execute(PREVIEW_SOURCE_PDF, scope, upload, NO_OPTIONS)
        except PdfPreviewError as error:
            return _fallback(error.kind, error.code, error.message, retryable=error.retryable)
        return SourcePreview(envelope=envelope, document=_document(envelope, SourcePreviewResult))

    def save_url(self, scope: Scope, submission: UrlSubmission) -> UrlIntakeOutcome:
        """Resolve one fixture URL and store the text it yields under the same scope.

        The two steps are the registered operations, in order: `acquire_source_url` proves the
        journey and resolves the locator without writing, then `ingest_source` commits the fetched
        text under the canonical locator the fetch reported. A refusal returns `PasteFallback`, and
        because neither step wrote anything the submission's descriptive fields still satisfy
        `save_text`, which is how the paste path takes over.

        Args:
            scope: Authenticated owner and journey; passed to both operations unchanged.
            submission: The URL and the descriptive fields the learner supplied with it.

        Returns:
            The committed snapshot document and its envelope, or `PasteFallback` when no text could
            be acquired. No snapshot, receipt or journal row is written for a refusal.

        Raises:
            ValidationFailure: If the fetched text, kind or metadata breaks its rule, or a payload
                field is unknown.
            ConflictFailure: If the replay key already committed different content; nothing is
                written for this attempt.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            InvalidDocumentFailure: If a stored receipt or row no longer decodes.
        """
        try:
            acquired = self._facade.execute(ACQUIRE_SOURCE_URL, scope, submission, NO_OPTIONS)
        except SourceAcquisitionError as error:
            return _fallback(error.kind, error.code, error.message, retryable=error.retryable)
        fetched = _document(acquired, AcquiredSourceResult)
        return self._ingest(
            scope,
            TextSubmission(
                idempotency_key=submission.idempotency_key,
                kind=submission.kind,
                text=fetched.text,
                title=submission.title,
                # The canonical locator, so a redirect keeps the provenance of the final hop.
                locator=fetched.locator,
                applicability=submission.applicability,
                publisher=submission.publisher,
            ),
        )

    def _ingest(self, scope: Scope, submission: TextSubmission) -> SavedSource:
        """Execute `ingest_source` once and pair the envelope with its typed document.

        Args:
            scope: Authenticated owner and journey.
            submission: Validated submission, with or without preview provenance.

        Returns:
            The saved snapshot with its envelope.

        Raises:
            ValidationFailure: If the text or metadata breaks its rule.
            ConflictFailure: If the key already committed a different request.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            InvalidDocumentFailure: If a stored receipt or row no longer decodes.
        """
        envelope = self._facade.execute(INGEST_SOURCE_OPERATION, scope, submission, NO_OPTIONS)
        return SavedSource(envelope=envelope, document=_document(envelope, IngestedSourceResult))

    def _ingest_source(self, request: OperationRequest) -> IngestedSourceResult:
        """Handler of `ingest_source`: prove the scope, normalise once, then commit.

        Args:
            request: Validated invocation; `payload` is the caller's `TextSubmission`.

        Returns:
            The committed snapshot document, including lineage when the submission carried it.

        Raises:
            ValidationFailure: If the text or metadata breaks its rule.
            ConflictFailure: If the key already committed a different request.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            InvalidDocumentFailure: If a stored receipt or row no longer decodes.
        """
        submission = _payload(request, TextSubmission)
        self._require_journey(request.scope)
        source = _source_submission(submission)
        if submission.preview is not None:
            source = _confirmed_submission(
                source, _capture_lineage(submission.preview, source.private_input.text)
            )
        ingested = self._ingestion.ingest_source(request.scope, source, submission.idempotency_key)
        return _ingested_result(ingested, submission.preview)

    def _acquire_source_url(self, request: OperationRequest) -> AcquiredSourceResult:
        """Handler of `acquire_source_url`: prove the scope, then resolve one locator.

        The handler writes nothing and mints no identifier: the fetched value is returned with the
        hash the ingest rule would compute, so the composed URL flow stores the same text it
        reported.

        Args:
            request: Validated invocation; `payload` is the caller's `UrlSubmission`.

        Returns:
            The fetched text with its canonical locator, capture date and byte count.

        Raises:
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            SourceAcquisitionError: When the port refuses the locator; the service turns this into
                paste fallback.
        """
        submission = _payload(request, UrlSubmission)
        self._require_journey(request.scope)
        fetched = self._acquisition.fetch(submission.url)
        # The port normalises once and bounds the bytes; the ingest rule re-states both, so the hash
        # reported here is the hash `ingest_source` will compute for the same text.
        text = _ingest_space(fetched.text)
        return AcquiredSourceResult(
            locator=fetched.locator,
            text=text.text,
            fetched_at=fetched.fetched_at,
            byte_count=text.byte_length,
            content_hash=text.content_hash,
        )

    def _preview_source_pdf(self, request: OperationRequest) -> SourcePreviewResult:
        """Handler of `preview_source_pdf`: prove the scope, then preview one bounded upload.

        Args:
            request: Validated invocation; `payload` is the caller's `PdfUpload`.

        Returns:
            The non-authoritative preview text with its page locators and text hash.

        Raises:
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            PdfPreviewError: When the port refuses the document; the service turns this into paste
                fallback.
        """
        upload = _payload(request, PdfUpload)
        self._require_journey(request.scope)
        previewed = self._preview.preview(
            upload.content, declared_media_type=upload.declared_media_type
        )
        text = _ingest_space(previewed.text)
        # The page offsets address the port's text, so the input-text rule must not have moved a
        # single character: it normalises only line endings, which the port already normalised, and
        # a disagreement would make every locator wrong rather than merely unhelpful.
        if text.text != previewed.text:
            raise ValueError("the preview text is not already in the ingest offset space")
        return SourcePreviewResult(
            text=text.text,
            pages=tuple(
                PreviewPage(page_number=page.page_number, start=page.start, end=page.end)
                for page in previewed.pages
            ),
            page_count=previewed.page_count,
            parser=previewed.parser,
            byte_count=text.byte_length,
            content_hash=text.content_hash,
        )

    def delete_source(
        self, scope: Scope, source_id: str, expected_version: int
    ) -> DeleteSourceResult:
        """Delete one source of the journey and return its content-free receipt.

        The receipt states what this deletion removed and that historical citations are no longer
        available; it says nothing about what the learner proved. An attempt, an evaluation, an
        observation and a projection are outside the inventory, so deleting a source takes away the
        text and the passages retrieval could quote and leaves every evidence row where it is.

        Args:
            scope: Authenticated owner and journey; the journey must be the scope's own.
            source_id: `source:<uuid7>` identifier of the captured source to remove.
            expected_version: Source version the learner last read, compared under the write lock.

        Returns:
            The receipt: the echoed identifier, the removed passage and record counts,
            `citations_available=False` and the commit instant.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when this composition was given no deletion seam,
                so the operation is refused rather than reported as a successful deletion of
                nothing.
            NotFoundFailure: If the journey or the source is not the caller's, identical to an
                unknown one.
            ConflictFailure: `STALE_VERSION` if the source moved on from the stated version;
                nothing was removed.
            InvalidDocumentFailure: If storage refused a row and rolled the transaction back, or
                the returned receipt does not describe this deletion.
        """
        self._require_journey(scope)
        return self._delete_source_in_one_transaction(scope, source_id, expected_version)

    def _delete_source(self, request: OperationRequest) -> DeleteSourceResult:
        """Handler of `delete_source`: prove the scope, then remove one source in one transaction.

        The handler makes no model call. It proves the journey before the deletion seam is reached,
        so a foreign journey is refused identically to an unknown one and no storage statement runs
        for it, and it stamps the result from the injected clock rather than reading one inside the
        transaction.

        Args:
            request: Validated invocation; `payload` is the caller's `DeleteSourcePayload`.

        Returns:
            The content-free receipt the deletion transaction wrote.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when this composition was given no deletion seam.
            NotFoundFailure: If the journey or the source is not the caller's, identical to an
                unknown one.
            ConflictFailure: `STALE_VERSION` if the source moved on from the stated version.
            InvalidDocumentFailure: If storage refused a row and rolled back.
        """
        payload = _payload(request, DeleteSourcePayload)
        self._require_journey(request.scope)
        return self._delete_source_in_one_transaction(
            request.scope, payload.source_id, payload.expected_version
        )

    def _delete_source_in_one_transaction(
        self, scope: Scope, source_id: str, expected_version: int
    ) -> DeleteSourceResult:
        """Delegate one source deletion to the injected seam, or refuse it as unavailable.

        The refusal is a policy rejection rather than a silent no-op: a composition that was given
        no deletion seam registers the operation but cannot remove anything, and reporting that as
        a successful deletion of zero rows would tell a learner their source was gone when it is
        not.

        Args:
            scope: Owner and journey authorisation, already proved.
            source_id: `source:<uuid7>` identifier to remove.
            expected_version: Source version the learner last read.

        Returns:
            The content-free receipt the deletion transaction wrote.

        Raises:
            PermissionFailure: `POLICY_REJECTED` when no deletion seam was supplied.
        """
        deletion = self._deletion
        if deletion is None:
            raise PermissionFailure(ErrorCode.POLICY_REJECTED, MISSING_DELETION_SEAM_MESSAGE)
        return delete_source_runtime(
            scope,
            source_id,
            expected_version,
            store=deletion,
            deleted_at=self._clock(),
        )

    def _require_journey(self, scope: Scope) -> None:
        """Prove a journey-bound scope before an adapter or a parser is reached.

        The check is the scoped journey projection read, so it filters inside the statement like
        every other read: a journey of another owner, a journey that does not exist and a journey
        the owner does not hold all raise the identical `NotFoundFailure`. It runs before the port
        call and completes as a short read, so no write transaction can span a fetch or a parse.

        Args:
            scope: Authenticated owner and optional journey. An owner-scoped call has no journey to
                prove and is left to the store's own scope columns.

        Raises:
            NotFoundFailure: If the scope names a journey the caller cannot see.
            InvalidDocumentFailure: If a stored projection row cannot be typed.
        """
        if scope.journey_id is None:
            return
        self._store.read_journey(scope, scope.journey_id)


def build_intake_service(
    *,
    store: RecordStore,
    ingestion: SourceIngestionService,
    new_run_id: Callable[[], RunId],
    acquisition: SourceAcquisition | None = None,
    preview: PdfPreview | None = None,
    deletion: SourceDeletionStore | None = None,
    clock: Callable[[], datetime] | None = None,
) -> IntakeService:
    """Build the intake service over the ports the caller selected, with fixture defaults.

    This is the composition the application uses and the one a test harness mirrors: the same
    service, with the frozen fixture adapters unless the caller passes another port. The operational
    `HttpSourceAcquisition` is chosen the same way the fixture one is, from outside this module, so
    a deployment selects live URL acquisition without a change here.

    Args:
        store: Scope-filtered record store the journey guard reads.
        ingestion: The engine's `ingest_source` service.
        new_run_id: Source of facade run identifiers.
        acquisition: URL acquisition port to use; `None` uses `FixtureSourceAcquisition`, which
            resolves the committed synthetic fixtures and refuses every other locator. An
            operational composition passes `HttpSourceAcquisition` instead, and this service cannot
            tell the two apart beyond the port's own contract.
        preview: PDF preview port to use; `None` uses `FixturePdfPreview`, which parses only the
            registered synthetic PDF behind its fail-closed scanner.
        deletion: Transactional source-deletion port, or `None` when the caller serves only the
            three original intake operations. `delete_source` then answers a typed policy refusal
            instead of reporting a deletion nothing performed.
        clock: Instant source the source-deletion result is stamped with, or `None` for the current
            UTC instant.

    Returns:
        The composed service. It opens no connection, contacts no host and calls no model.
    """
    return IntakeService(
        store=store,
        ingestion=ingestion,
        acquisition=FixtureSourceAcquisition() if acquisition is None else acquisition,
        preview=FixturePdfPreview() if preview is None else preview,
        deletion=deletion,
        clock=clock,
        new_run_id=new_run_id,
    )


def _utc_now() -> datetime:
    """Return the current instant with a timezone, the clock a source deletion defaults to.

    Returns:
        A timezone-aware UTC timestamp; no stored instant and no receipt instant is ever naive.
    """
    return datetime.now(UTC)


def _fallback(
    reason: AcquisitionRefusal | PreviewRefusal,
    code: ErrorCode,
    message: str,
    *,
    retryable: bool,
) -> PasteFallback:
    """Build the recoverable outcome for one refused URL or PDF.

    Args:
        reason: Closed refusal kind the port reported.
        code: D-06 code the port mapped the kind to.
        message: The port's safe message; it must not carry a locator, bytes or page text.
        retryable: The port's retryability for this kind.

    Returns:
        The paste fallback carrying only those port-supplied facts.
    """
    return PasteFallback(reason=reason, code=code, message=message, retryable=retryable)


def _payload[PayloadT: StrictModel](request: OperationRequest, model: type[PayloadT]) -> PayloadT:
    """Narrow one validated invocation to the payload model its operation registered.

    The facade validated the payload with exactly this model, so a mismatch means the registry and
    the handler disagree — an engine defect, reported as `ValueError` rather than as a learner
    failure.

    Args:
        request: Validated invocation handed to the handler.
        model: Payload model the registered operation declares.

    Returns:
        The payload, typed as the operation's own model.

    Raises:
        ValueError: If the request's payload is not an instance of `model`.
    """
    payload = request.payload
    if not isinstance(payload, model):
        raise ValueError(
            f"operation {request.operation!r} received a payload that is not {model.__name__}"
        )
    return payload


def _document[DocumentT: StrictModel](
    envelope: OperationResult, model: type[DocumentT]
) -> DocumentT:
    """Re-validate one envelope's result document into the operation's typed result model.

    The facade already validated the handler's value against the same model, so this is a cheap,
    symmetric read: it gives a caller a typed value instead of the envelope's JSON mapping and
    proves the two agree.

    Args:
        envelope: Result of a completed operation.
        model: Result model the registered operation declares.

    Returns:
        The result document as its typed model.

    Raises:
        ValueError: If the envelope carries no result. The facade always sets one for a completed
            operation, so this is a composition defect.
    """
    if envelope.result is None:
        raise ValueError(f"operation {envelope.operation!r} returned no result document")
    return model.model_validate(envelope.result)


def _ingest_space(text: str) -> NormalisedText:
    """Normalise one fetched or extracted text once, into the space `ingest_source` stores.

    The acquisition and preview ports already normalise line endings and bound the size, so this
    call is what binds their output to the one input-text rule: the hash a preview reports is the
    hash `ingest_source` computes for the same text, which is what lets a confirmation prove whether
    the learner edited it.

    Args:
        text: Text a port returned.

    Returns:
        The accepted text, already normalised and hashed.

    Raises:
        ValidationFailure: If the text is empty, carries a carriage return the port should have
            normalised, has no UTF-8 encoding or exceeds the input ceiling. A conforming port cannot
            produce any of those.
    """
    return normalise_input_text(text)


def _source_submission(submission: TextSubmission) -> SourceSubmission:
    """Build the engine's source submission from one validated text submission.

    The text is normalised here, once, before the commit opens; the descriptive fields are already
    validated by the payload model and are recorded verbatim.

    Args:
        submission: Validated `TextSubmission`.

    Returns:
        The engine submission the ingestion service accepts.

    Raises:
        ValidationFailure: If the text breaks the input-text rule.
    """
    return SourceSubmission(
        private_input=PrivateInputText.capture(kind=submission.kind, raw=submission.text),
        title=submission.title,
        locator=submission.locator,
        applicability=submission.applicability,
        publisher=submission.publisher,
    )


def _confirmed_submission(
    submission: SourceSubmission, lineage: CapturedPreviewLineage
) -> ConfirmedSourceSubmission:
    """Wrap one prepared engine submission with the lineage of its confirmed preview.

    Args:
        submission: Validated text and descriptive metadata, already normalised once.
        lineage: Server-derived lineage from the preview hash and the text actually stored.

    Returns:
        The confirm-path submission the ingestion service stores with that lineage. It is built
        here rather than accepted on the wire, so a caller-supplied payload cannot carry the value.
    """
    return ConfirmedSourceSubmission(
        private_input=submission.private_input,
        title=submission.title,
        locator=submission.locator,
        applicability=submission.applicability,
        publisher=submission.publisher,
        lineage=lineage,
    )


def _ingested_result(
    ingested: IngestedSource, preview: PreviewProvenance | None
) -> IngestedSourceResult:
    """Render one committed snapshot as the typed result document.

    Args:
        ingested: Committed or replayed snapshot the ingestion service returned, including the
            lineage stored beside its text.
        preview: Preview provenance the confirmation carried, or `None` for a paste.

    Returns:
        The result document, with lineage rendered from the persisted value so a reload reports the
        same facts a first save did.

    Raises:
        ValueError: If a confirmation's snapshot carries no stored lineage. The handler always
            derives and stores one, so that is an engine defect rather than a learner outcome.
    """
    return IngestedSourceResult(
        source_id=ingested.source_id,
        version=ingested.version,
        kind=ingested.snapshot.kind,
        title=ingested.snapshot.title,
        locator=ingested.snapshot.locator,
        applicability=ingested.snapshot.applicability,
        content_hash=ingested.content_hash,
        byte_count=ingested.captured.text.byte_length,
        created_at=ingested.created_at,
        replayed=ingested.replayed,
        lineage=(
            None if preview is None else _result_lineage(preview, ingested.lineage, ingested.text)
        ),
    )


def _capture_lineage(preview: PreviewProvenance, saved: NormalisedText) -> CapturedPreviewLineage:
    """Derive the lineage a confirmed preview is stored with.

    The provenance is caller-supplied and untrusted, so both facts are decided against the text
    that is actually being stored: the edited flag by comparing hashes, and locator retention by
    replaying the preview port's reconstruction check. The capture date stays `None` because a PDF
    preview reports no source capture date; the snapshot's commit instant is deliberately not
    substituted for it.

    Args:
        preview: Preview provenance the client echoed back.
        saved: Normalised text the one input-text rule produced for this submission.

    Returns:
        The lineage carrying the preview's own hash, the derived edited flag, no capture date and
        the retained-locator decision.
    """
    edited = preview.content_hash.lower() != saved.content_hash
    retained = () if edited else _retained_pages(preview, saved.text)
    return CapturedPreviewLineage(
        preview_content_hash=preview.content_hash.lower(),
        edited=edited,
        page_locators_retained=bool(retained),
        captured_at=None,
    )


def _result_lineage(
    preview: PreviewProvenance,
    captured: CapturedPreviewLineage | None,
    saved_text: str,
) -> PreviewLineage:
    """Render one stored lineage as the result document's preview lineage.

    Args:
        preview: Preview provenance the confirmation carried, supplying the untrusted display
            fields the result reports (page count and parser identity).
        captured: Lineage stored beside the saved text, or `None` when the snapshot has none.
        saved_text: The exact text that was stored.

    Returns:
        The result lineage whose hash, edited flag and retained-locator answer are the persisted
        values; page locators are recovered only when the stored flag says they were retained.

    Raises:
        ValueError: If a confirmed preview's snapshot carries no lineage. The handler always
            derives and stores one, so that is an engine defect rather than a learner outcome.
    """
    if captured is None:
        raise ValueError("a confirmed preview must carry the lineage stored with its snapshot")
    return PreviewLineage(
        content_hash=captured.preview_content_hash,
        page_count=preview.page_count,
        parser=preview.parser,
        edited=captured.edited,
        pages=_retained_pages(preview, saved_text) if captured.page_locators_retained else (),
    )


def _retained_pages(preview: PreviewProvenance, saved_text: str) -> tuple[PreviewPage, ...]:
    """Keep the preview's page locators only while they still describe the saved text.

    The check is the preview port's own invariant, applied to the untrusted echo: the locators must
    be in page order, inside the preview's page count, non-empty and inside the saved text, and
    joining their slices with one LF must reproduce the saved text exactly. A locator that fails any
    of those is stale for this text, so the lineage keeps the page count and drops the locators
    instead of failing a save the learner already confirmed.

    Args:
        preview: Preview provenance the confirmation echoed.
        saved_text: The exact text that was stored.

    Returns:
        The locators in page order when they reconstruct `saved_text`, otherwise an empty tuple.
    """
    pages = preview.pages
    if not pages:
        return ()
    previous = 0
    for page in pages:
        if page.page_number <= previous or page.page_number > preview.page_count:
            return ()
        if page.end <= page.start or page.end > len(saved_text):
            return ()
        previous = page.page_number
    if "\n".join(saved_text[page.start : page.end] for page in pages) != saved_text:
        return ()
    return pages
