"""The scoped private-notebook-source composition: I1 preview first, explicit confirmation second.

LKRES §3 and PRD US-03 let a learner add a permitted document or URL to the notebook, and PRD US-03
AC1 requires the extracted text to be previewed and editable before it becomes a source. This module
is the application composition for that flow. It adds no parser, no scanner, no fetch policy and no
second ingestion path:

* **Text** is normalised once by the I1 input-text rule
  (`roleward.engine.runtime.input_text.normalise_input_text`).
* **PDF** is previewed by the I1 `IntakeService.preview_pdf` composition, which runs the port's
  declared-type, signature, size, scan, page, time, active-content and encryption gates in their
  documented order and returns the same non-authoritative `SourcePreviewResult` the input routes
  use.
* **A URL** is resolved by the same `SourceAcquisition` port `IntakeService` composes, so the
  fixture transport's public-destination, redirect, block and size rules are the ones that apply.

The engine's `admit_notebook_source` owns the three facts after that: the preview binding, the
private `notebook_upload` snapshot with its lineage, and the passage rebuild that runs only after
the commit.

Preview is state, confirmation is the commit
--------------------------------------------
Nothing about a preview is persisted. The service keeps the previewed value in a process-local,
bounded `NotebookPreviewRegistry` so a later confirmation can be proved against the exact text the
learner was shown: the confirmation carries only the preview handle, the previewed content hash and
a replay key, never text, so the engine stores the preview's own text. A confirmation that omits
the handle, names another preview handle or echoes a hash that no longer describes the preview is
refused before any write. An edit is therefore a second preview (the text is returned as editable
text) and a second confirmation, not an edited confirmation: the stored content is always the
reviewed content.

The registry is deliberately in-process. A restart, a redirect to another worker or eviction from
the bound loses the preview and the confirmation then raises the same `NotFoundFailure` an unknown
handle raises, rather than resolving to text nobody reviewed. A served application holds one
registry for the process — the same value every request of that process uses, which is why
`build_notebook_admission_service` accepts it instead of minting one per call.

Scope is proved before an adapter or a parser
---------------------------------------------
Every method takes the authenticated `Scope` first and never reads an owner or journey from a
request value. A notebook source belongs to a journey, so an owner-only scope is refused as a
composition
defect. A URL preview proves the journey through the scoped `read_journey` statement before the
transport is consulted, and the PDF preview inherits `IntakeService`'s own guard; the confirmation
looks the preview up inside the caller's scope before the ingestion service commits under that same
scope. A foreign or unknown journey is therefore refused exactly like an unknown preview.

Privacy and failure text
------------------------
The preview text is held in memory and returned to the caller — that is the value the learner edits
and confirms — and is never written by a preview. This module writes no log line, keeps no excerpt
in an exception and builds every refusal from the ports' static messages, so no refusal carries the
submitted text, a locator, a page, a file path or a scanner detail. A URL or PDF the I1 path refuses
comes back as the typed `PasteFallback` the input routes already render, and nothing is written for
it. A confirmed source is stored as `journey_private` by the ingestion service, never as a shared
source, and the receipt the service returns carries metadata, a hash and lineage rather than text.

Deliberately not here
---------------------
This module imports no web framework and defines no route, so it opens no connection and mounts no
surface: the notebook routes and their bounded-body, CSRF and audit rules belong to I3.09, and X.10
mounts them and binds this service and its registry on the application. No model is called, no
network fetch happens outside the injected fixture transport, and no schema or migration changes.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from threading import Lock
from typing import Annotated, Final, Protocol, runtime_checkable

from pydantic import AwareDatetime, Field, StringConstraints

from roleward.adapters.pdf_preview import FixturePdfPreview
from roleward.adapters.source_fixtures import FixtureSourceAcquisition
from roleward.api.intake import (
    IntakeService,
    PasteFallback,
    PdfUpload,
    build_intake_service,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import (
    ActivityId,
    NoteId,
    ObjectiveId,
    PlanId,
    RunId,
    SourceId,
    SpanId,
)
from roleward.engine.contracts.notebook import (
    LearningNotebook,
    LessonSourcePack,
    NotebookNoteList,
    NotebookNoteVersion,
    NotebookSelectionRevision,
    ResearchRun,
    SourceEvaluation,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.passages import PassageIndex, PassageRebuildReceipt
from roleward.engine.ports.pdf_preview import MAX_PDF_BYTES, PdfPreview
from roleward.engine.ports.source_acquisition import (
    SourceAcquisition,
    SourceAcquisitionError,
)
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure
from roleward.engine.runtime.ingestion import SourceIngestionService
from roleward.engine.runtime.input_text import MAX_INPUT_TEXT_BYTES, normalise_input_text
from roleward.engine.runtime.notebook import (
    MAX_DOMAIN_HINT_CHARS,
    MAX_DOMAIN_HINTS,
    MAX_NOTE_TEXT_BYTES,
    NOTEBOOK_ADMISSION_POLICY_VERSION,
    AdmittedNotebookSource,
    NotebookConfirmation,
    NotebookMaterial,
    NotebookPreview,
    NotebookPreviewPage,
    PackSearchMode,
    SourceCard,
    admit_notebook_source,
    require_confirmed_notebook_preview,
)

#: Prefix of a process-local preview handle (I3.10).
#:
#: The handle names a preview and never a persisted record: D-04 has no preview identifier space,
#: nothing is stored under it and the source is stored later under its own `source:<uuid7>` value.
PREVIEW_HANDLE_PREFIX: Final[str] = "preview:"

#: Most previews one registry holds before the oldest is evicted.
#:
#: Each preview is bounded by the I1 input ceiling, so this caps the memory one process spends on
#: unreviewed text. Eviction never writes: it loses the preview, and a confirmation then answers
#: exactly what an unknown handle answers.
MAX_OPEN_NOTEBOOK_PREVIEWS: Final[int] = 8

#: Registered name the one-preview-one-source conflict reports.
NOTEBOOK_ADMISSION_OPERATION: Final[str] = "admit_notebook_source"

#: Safe text a confirmation that reuses one preview under a different replay key carries.
PREVIEW_ALREADY_CONFIRMED_MESSAGE: Final[str] = (
    "this preview was already confirmed under another replay key; one preview admits one notebook "
    "source, so preview the material again for a new submission"
)


def mint_preview_handle() -> str:
    """Mint one process-local preview handle.

    Returns:
        `preview:` followed by a lowercase UUIDv7, for example
        `preview:0190f3a0-1111-7000-8000-000000000000`. The value is never persisted and never
        accepted where the contracts require a `source:<uuid7>` identifier.
    """
    return f"{PREVIEW_HANDLE_PREFIX}{uuid.uuid7()}"


@dataclass(frozen=True, slots=True)
class NotebookTextPreviewRequest:
    """One pasted or edited note plus the descriptive metadata the snapshot will record.

    Attributes:
        text: Text exactly as the learner submitted it. The I1 input-text rule normalises it once
            and refuses an oversize or empty value; nothing here trims or rewrites it.
        locator: Private paste locator the text came from, for example `paste:notebook-note`.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    text: str
    locator: str
    title: str
    applicability: str
    publisher: str | None = None


@dataclass(frozen=True, slots=True)
class NotebookPdfPreviewRequest:
    """One private PDF upload plus the descriptive metadata the snapshot will record.

    The bytes are untrusted and bounded by the transport; the I1 preview port applies its own
    declared-type, signature, size, scan and parser gates in their documented order, so this value
    restates none of them.

    Attributes:
        content: The uploaded bytes, exactly as received.
        declared_media_type: Media type the client declared; never inferred from the bytes.
        locator: Private upload locator the text came from, for example `upload:notebook-note.pdf`.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    content: bytes
    declared_media_type: str
    locator: str
    title: str
    applicability: str
    publisher: str | None = None


@dataclass(frozen=True, slots=True)
class NotebookUrlPreviewRequest:
    """One fixture URL submission plus the descriptive metadata the snapshot will record.

    Attributes:
        url: Locator to resolve. The acquisition port validates and canonicalises it, so the fetch
            policy has exactly one spelling and this value adds no URL grammar of its own.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    url: str
    title: str
    applicability: str
    publisher: str | None = None


@dataclass(frozen=True, slots=True)
class NotebookSourceReceipt:
    """One committed private notebook source, described by metadata, hash and lineage only.

    The receipt deliberately carries no text: the preview already returned the editable text, and a
    confirmation result is a statement about what was stored rather than a second copy of it.

    Attributes:
        source_id: Application-issued `source:<uuid7>` snapshot identifier.
        version: Immutable snapshot version; always `1` for a captured source.
        kind: Snapshot kind the commit recorded; always the fixed `notebook_upload` value.
        title: Display title the snapshot records.
        locator: Private locator the text came from.
        applicability: What the stored material applies to.
        content_hash: SHA-256 of the exact stored UTF-8 bytes.
        byte_count: Size of the stored text as UTF-8 bytes.
        created_at: Commit instant the stored row carries, timezone-aware.
        replayed: True when the commit returned an earlier attempt's receipt.
        preview_id: Process-local handle of the preview this source was confirmed from.
        visibility: Scope the stored source records; always journey-private.
        lineage: The preview lineage stored beside the text.
        index: The passage rebuild that ran after the commit, with its counts and digests.
        policy_version: Admission policy the commit was produced under.
    """

    source_id: SourceId
    version: int
    kind: str
    title: str
    locator: str
    applicability: str
    content_hash: str
    byte_count: int
    created_at: datetime
    replayed: bool
    preview_id: str
    visibility: SourceVisibility
    lineage: CapturedPreviewLineage
    index: PassageRebuildReceipt
    policy_version: str = NOTEBOOK_ADMISSION_POLICY_VERSION


#: What a PDF or URL preview returns: the editable preview or the I1 recoverable paste fallback.
type NotebookMaterialOutcome = NotebookPreview | PasteFallback


@dataclass(frozen=True, slots=True)
class _PreviewEntry:
    """One stored preview and the replay key that already confirmed it, if any.

    Attributes:
        preview: The resolved preview the learner was shown.
        admitted_key: Replay key the first confirmation used, or `None` while the preview is still
            unconfirmed. A second confirmation only proceeds under that same key.
    """

    preview: NotebookPreview
    admitted_key: str | None = None


class NotebookPreviewRegistry:
    """Bounded, process-local previews awaiting one explicit confirmation each.

    One instance serves one process. It stores no text on disk, opens no transaction and writes no
    log line; a preview that is never confirmed simply stops being referenced when it is evicted.
    The lock makes the claim-then-commit sequence safe for request threads, so two confirmations of
    one preview cannot both mint a source.

    Attributes:
        _capacity: Most previews held before the oldest is evicted.
        _new_handle: Authority that mints a preview handle.
        _lock: Guard around the entry map.
        _entries: Stored previews keyed by owner, journey and handle, oldest insertion first.
    """

    def __init__(
        self,
        *,
        capacity: int = MAX_OPEN_NOTEBOOK_PREVIEWS,
        new_handle: Callable[[], str] = mint_preview_handle,
    ) -> None:
        """Bind the registry to its bound and its handle authority.

        Args:
            capacity: Most previews to hold, at least one.
            new_handle: Callable returning the next preview handle; a test supplies a deterministic
                sequence, the application the UUIDv7 factory.

        Raises:
            ValueError: If the capacity is not a positive integer or the authority returns a blank
                handle, which would make a confirmation unaddressable.
            TypeError: If `new_handle` is not callable.
        """
        if type(capacity) is not int or capacity < 1:
            raise ValueError("a preview registry holds at least one preview")
        if not callable(new_handle):
            raise TypeError("a preview registry needs a callable handle authority")
        self._capacity = capacity
        self._new_handle = new_handle
        self._lock = Lock()
        self._entries: dict[tuple[str, str, str], _PreviewEntry] = {}

    def new_handle(self) -> str:
        """Return one fresh preview handle from the injected authority.

        Returns:
            The handle, which a caller puts in a `NotebookPreview` and then stores.

        Raises:
            ValueError: If the authority returned blank text, which no confirmation could name.
        """
        handle = self._new_handle()
        if not handle.strip():
            raise ValueError("a preview handle is non-blank text")
        return handle

    def store(self, scope: Scope, preview: NotebookPreview) -> None:
        """Hold one preview for its scope, evicting the oldest when the registry is full.

        Args:
            scope: Owner and journey the preview belongs to; keys this and every later lookup.
            preview: The resolved, self-validating preview, already carrying its handle.

        Raises:
            ValueError: If the scope is owner-only, or the handle is already stored in this scope.
                A handle is issued once, so a repeat would replace a preview the learner may still
                be looking at.
        """
        key = self._key(scope, preview.preview_id)
        with self._lock:
            if key in self._entries:
                raise ValueError("a preview handle is issued once and never reused")
            if len(self._entries) >= self._capacity:
                # FIFO eviction bounds memory; the evicted preview is simply gone, and a
                # confirmation for it answers exactly what an unknown handle answers.
                self._entries.pop(next(iter(self._entries)))
            self._entries[key] = _PreviewEntry(preview=preview)

    def claim(self, scope: Scope, confirmation: NotebookConfirmation) -> NotebookPreview:
        """Reserve one preview for one replay key and return the previewed value.

        The confirmation is checked against the stored preview before anything is reserved, so a
        changed hash never claims a preview the learner still has open. The claim then happens
        before the commit, so two confirmations racing on one preview cannot both proceed: the
        first key owns the preview. A repeat under the same key is allowed and replays the stored
        snapshot; a repeat under another key is refused as an idempotency conflict.

        Args:
            scope: Owner and journey the confirmation is authorised for.
            confirmation: The explicit confirmation naming its preview, hash and replay key.

        Returns:
            The stored preview, with the exact text and hash that will be stored.

        Raises:
            NotFoundFailure: If no preview with that handle is held in this scope. A foreign scope,
                an unknown handle and an evicted preview raise the identical failure.
            ValidationFailure: If the confirmation names another handle or a hash that does not
                describe the preview. Nothing is claimed or written.
            ConflictFailure: With `IDEMPOTENCY_CONFLICT` when the preview was already claimed by a
                different replay key. Nothing is written for this attempt.
        """
        key = self._key(scope, confirmation.preview_id)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                raise NotFoundFailure()
            # The hash and handle are proved before the preview is claimed, so a changed hash never
            # consumes the preview the learner still has open.
            require_confirmed_notebook_preview(entry.preview, confirmation)
            if entry.admitted_key is None:
                self._entries[key] = replace(entry, admitted_key=confirmation.idempotency_key)
                return entry.preview
            # A repeat under the same key replays the committed snapshot; another key is refused.
            if entry.admitted_key != confirmation.idempotency_key:
                raise ConflictFailure(
                    ErrorCode.IDEMPOTENCY_CONFLICT,
                    PREVIEW_ALREADY_CONFIRMED_MESSAGE,
                    details={"operation": NOTEBOOK_ADMISSION_OPERATION},
                    retryable=False,
                )
            return entry.preview

    def _key(self, scope: Scope, preview_id: str) -> tuple[str, str, str]:
        """Build the map key one preview is held under.

        Args:
            scope: Owner and journey the preview belongs to.
            preview_id: Handle the preview was issued.

        Returns:
            The owner, journey and handle triple, so one owner's handle never resolves in another
            owner's scope or another journey.

        Raises:
            ValueError: If the scope names no journey; a notebook source is always journey-scoped.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a notebook preview belongs to a journey-scoped Scope")
        return (scope.owner_id, journey_id, preview_id)


class NotebookAdmissionService:
    """Preview and confirm private notebook material over the I1 intake path and one engine commit.

    The service holds no per-call state beyond the injected registry: every collaborator is passed
    in, so the same object serves the routes and the test harness. It opens no connection, calls no
    model and reaches no network beyond the injected fixtures.

    Attributes:
        _store: Scope-filtered record store; its `read_journey` proves a journey before a transport.
        _ingestion: The engine's `ingest_source` service the commit runs through.
        _index: The derived passage index the post-commit rebuild reads.
        _intake: The I1 intake service, used only for its PDF preview composition.
        _acquisition: The I1 URL acquisition port, used only to resolve a preview.
        _registry: Process-local previews awaiting confirmation.
    """

    def __init__(
        self,
        *,
        store: RecordStore,
        ingestion: SourceIngestionService,
        index: PassageIndex,
        intake: IntakeService,
        acquisition: SourceAcquisition,
        registry: NotebookPreviewRegistry,
    ) -> None:
        """Bind the admission flow to its I1 collaborators, its index and its preview registry.

        Args:
            store: Scope-filtered record store the journey guard reads.
            ingestion: The engine service that owns normalisation, replay and the one commit.
            index: The derived passage index rebuilt after each commit.
            intake: The I1 intake service, so a PDF runs the same preview composition as I1.
            acquisition: The I1 URL acquisition port the fixture transport is reached through.
            registry: The process's one preview registry.
        """
        self._store = store
        self._ingestion = ingestion
        self._index = index
        self._intake = intake
        self._acquisition = acquisition
        self._registry = registry

    def preview_text(self, scope: Scope, request: NotebookTextPreviewRequest) -> NotebookPreview:
        """Preview one pasted or edited note without storing or indexing it.

        Args:
            scope: Authenticated owner and journey.
            request: The text and the descriptive metadata the snapshot will record.

        Returns:
            The editable preview with its handle, normalised text and content hash.

        Raises:
            ValueError: If the scope names no journey, or the request is not its type.
            ValidationFailure: If the text is empty, over the input ceiling, or the metadata is
                blank. Nothing is stored.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
        """
        self._require_journey(scope)
        if type(request) is not NotebookTextPreviewRequest:
            raise ValueError("preview_text needs one NotebookTextPreviewRequest")
        text = normalise_input_text(request.text)
        return self._issue(
            scope,
            material=NotebookMaterial.TEXT,
            text=text.text,
            content_hash=text.content_hash,
            locator=request.locator,
            title=request.title,
            applicability=request.applicability,
            publisher=request.publisher,
        )

    def preview_pdf(
        self, scope: Scope, request: NotebookPdfPreviewRequest
    ) -> NotebookMaterialOutcome:
        """Preview one private PDF through the I1 gates, storing and indexing nothing.

        The call is `IntakeService.preview_pdf`, so the declared type, signature, size, scan verdict
        and parser limits are the ones the input routes already apply. A refusal is the typed
        `PasteFallback` that path returns; no identifier, source record or passage is created either
        way.

        Args:
            scope: Authenticated owner and journey.
            request: The uploaded bytes, the declared media type and the descriptive metadata.

        Returns:
            The editable preview with page locators and the parser identity, or the recoverable
            paste fallback when the port refused the document.

        Raises:
            ValueError: If the scope names no journey, or the request is not its type.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one; the
                guard runs before the parser is reached.
        """
        self._require_journey(scope)
        if type(request) is not NotebookPdfPreviewRequest:
            raise ValueError("preview_pdf needs one NotebookPdfPreviewRequest")
        previewed = self._intake.preview_pdf(
            scope,
            PdfUpload(content=request.content, declared_media_type=request.declared_media_type),
        )
        if isinstance(previewed, PasteFallback):
            return previewed
        document = previewed.document
        # The port already normalises, and the input-text rule must not move one character: the
        # page offsets address this exact text, so a disagreement is a composition defect.
        if normalise_input_text(document.text).text != document.text:
            raise ValueError("the preview text is not already in the ingest offset space")
        return self._issue(
            scope,
            material=NotebookMaterial.PDF,
            text=document.text,
            content_hash=document.content_hash,
            locator=request.locator,
            title=request.title,
            applicability=request.applicability,
            publisher=request.publisher,
            pages=tuple(
                NotebookPreviewPage(page_number=page.page_number, start=page.start, end=page.end)
                for page in document.pages
            ),
            page_count=document.page_count,
            parser=document.parser,
        )

    def preview_url(
        self, scope: Scope, request: NotebookUrlPreviewRequest
    ) -> NotebookMaterialOutcome:
        """Preview one fixture URL through the I1 transport, storing and indexing nothing.

        Args:
            scope: Authenticated owner and journey; the guard runs before the transport is asked.
            request: The locator and the descriptive metadata the snapshot will record.

        Returns:
            The editable preview with the canonical locator and the fixture's capture date, or the
            recoverable paste fallback when the transport refused it.

        Raises:
            ValueError: If the scope names no journey, or the request is not its type.
            NotFoundFailure: If the journey is not the caller's, identical to an unknown one.
            ValidationFailure: If the fetched text is empty or over the input ceiling.
        """
        self._require_journey(scope)
        if type(request) is not NotebookUrlPreviewRequest:
            raise ValueError("preview_url needs one NotebookUrlPreviewRequest")
        try:
            fetched = self._acquisition.fetch(request.url)
        except SourceAcquisitionError as error:
            return PasteFallback(
                reason=error.kind,
                code=error.code,
                message=error.message,
                retryable=error.retryable,
            )
        text = normalise_input_text(fetched.text)
        return self._issue(
            scope,
            material=NotebookMaterial.URL,
            text=text.text,
            content_hash=text.content_hash,
            # The final hop of any redirect chain, so provenance survives a canonicalisation.
            locator=fetched.locator,
            title=request.title,
            applicability=request.applicability,
            publisher=request.publisher,
            captured_at=fetched.fetched_at,
        )

    def confirm(self, scope: Scope, confirmation: NotebookConfirmation) -> NotebookSourceReceipt:
        """Store the preview a learner explicitly confirmed, then index its passages.

        Args:
            scope: Authenticated owner and journey.
            confirmation: The preview handle, the echoed previewed hash and the replay key.

        Returns:
            The committed source described by metadata, hash and lineage, with the rebuild that ran
            after the commit. A replay under the same key returns the same snapshot.

        Raises:
            ValueError: If the scope names no journey, or the confirmation is not its type.
            NotFoundFailure: If no preview with that handle is held in this scope.
            ValidationFailure: If the confirmation names another handle or a hash that no longer
                describes the preview. Nothing is written or indexed.
            ConflictFailure: If the preview was already confirmed under another replay key, or the
                replay key already committed a different request. Nothing is written.
            InvalidDocumentFailure: If a stored receipt or row no longer decodes, or the index
                refuses a row and rolls its transaction back.
        """
        self._require_journey(scope)
        if type(confirmation) is not NotebookConfirmation:
            raise ValueError("confirm needs one NotebookConfirmation")
        preview = self._registry.claim(scope, confirmation)
        admitted = admit_notebook_source(
            scope,
            preview,
            confirmation,
            ingestion=self._ingestion,
            index=self._index,
        )
        return _receipt(admitted)

    def _issue(
        self,
        scope: Scope,
        *,
        material: NotebookMaterial,
        text: str,
        content_hash: str,
        locator: str,
        title: str,
        applicability: str,
        publisher: str | None = None,
        pages: tuple[NotebookPreviewPage, ...] = (),
        page_count: int | None = None,
        parser: str | None = None,
        captured_at: datetime | None = None,
    ) -> NotebookPreview:
        """Build one preview from its resolved material and hold it for later confirmation.

        Args:
            scope: Owner and journey the preview belongs to.
            material: Which intake path produced the text.
            text: The text exactly as the intake path produced it, already normalised.
            content_hash: The SHA-256 the intake path computed for that text.
            locator: Canonical or private locator the text came from.
            title: Display title the snapshot will record.
            applicability: What the material applies to.
            publisher: Publisher or site name when known, otherwise `None`.
            pages: Page locators for PDF material, in page order.
            page_count: Pages the parser reported for PDF material, or `None`.
            parser: Parser identity for PDF material, or `None`.
            captured_at: Capture date the URL transport reported, or `None`.

        Returns:
            The stored preview the service returns to the caller.

        Raises:
            ValidationFailure: If the value does not satisfy the preview contract. Nothing is
                stored in the registry.
            ValueError: If the page locators or material shape disagree with the preview contract.
        """
        preview = NotebookPreview(
            preview_id=self._registry.new_handle(),
            material=material,
            text=text,
            content_hash=content_hash,
            locator=locator,
            title=title,
            applicability=applicability,
            publisher=publisher,
            pages=pages,
            page_count=page_count,
            parser=parser,
            captured_at=captured_at,
        )
        self._registry.store(scope, preview)
        return preview

    def _require_journey(self, scope: Scope) -> None:
        """Prove a journey-bound scope before a transport or a registry lookup is reached.

        The check is the scoped journey projection read, so it filters inside the statement: a
        journey of another owner, an unknown journey and a journey the owner does not hold all
        raise the identical `NotFoundFailure`.

        Args:
            scope: Authenticated owner and journey.

        Raises:
            ValueError: If the scope names no journey; a notebook source always belongs to one.
            NotFoundFailure: If the scope names a journey the caller cannot see.
            InvalidDocumentFailure: If a stored projection row cannot be typed.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a notebook source admission needs a journey-scoped Scope")
        self._store.read_journey(scope, journey_id)


def build_notebook_admission_service(
    *,
    store: RecordStore,
    ingestion: SourceIngestionService,
    index: PassageIndex,
    new_run_id: Callable[[], RunId],
    registry: NotebookPreviewRegistry | None = None,
    acquisition: SourceAcquisition | None = None,
    preview: PdfPreview | None = None,
) -> NotebookAdmissionService:
    """Build the admission service over the I1 intake composition and the frozen fixture adapters.

    This is the composition the routes and the test harness share: one intake service for the PDF
    preview, one acquisition port for the URL preview, and the same store, ingestion service and
    index for the commit.

    Args:
        store: Scope-filtered record store the journey guard reads.
        ingestion: The engine's `ingest_source` service.
        index: The derived passage index rebuilt after a commit.
        new_run_id: Source of facade run identifiers for the composed intake service.
        registry: The process's one preview registry. `None` builds a fresh one, which is correct
            for a one-shot composition or a test and wrong for a served process: a request-scoped
            service must be given the registry its earlier request stored the preview in.
        acquisition: URL acquisition port; `None` builds the frozen fixture adapter, which resolves
            only the committed synthetic fixtures.
        preview: PDF preview port; `None` builds the frozen fixture adapter, which parses only the
            registered synthetic PDF behind its fail-closed scanner.

    Returns:
        The composed service. It opens no connection, contacts no host and calls no model.
    """
    fixture_acquisition = FixtureSourceAcquisition() if acquisition is None else acquisition
    fixture_preview = FixturePdfPreview() if preview is None else preview
    intake = build_intake_service(
        store=store,
        ingestion=ingestion,
        new_run_id=new_run_id,
        acquisition=fixture_acquisition,
        preview=fixture_preview,
    )
    return NotebookAdmissionService(
        store=store,
        ingestion=ingestion,
        index=index,
        intake=intake,
        acquisition=fixture_acquisition,
        registry=NotebookPreviewRegistry() if registry is None else registry,
    )


def _receipt(admitted: AdmittedNotebookSource) -> NotebookSourceReceipt:
    """Render one committed admission as the metadata-only receipt the service returns.

    Args:
        admitted: The engine result: the confirmed preview, the committed source and the rebuild.

    Returns:
        The receipt, whose lineage and hash are the persisted values rather than a re-derivation
        from the request, and whose fields carry no stored text.
    """
    snapshot = admitted.snapshot
    return NotebookSourceReceipt(
        source_id=admitted.source_id,
        version=admitted.source.version,
        kind=snapshot.kind,
        title=snapshot.title,
        locator=snapshot.locator,
        applicability=snapshot.applicability,
        content_hash=admitted.source.content_hash,
        byte_count=admitted.source.captured.text.byte_length,
        created_at=admitted.source.created_at,
        replayed=admitted.source.replayed,
        preview_id=admitted.preview.preview_id,
        visibility=snapshot.visibility,
        lineage=admitted.lineage,
        index=admitted.index,
        policy_version=admitted.policy_version,
    )


# ---------------------------------------------------------------------------------------------
# I3.09 wire documents and the seam X.10 binds (pack preparation, notebook read and selection).
#
# The private-source preview and confirmation compositions above are I3.10's. This section adds the
# other three notebook operations the transport publishes and the one protocol the mount card
# implements. Every result is an allowlist of identifiers, versions, closed states and metadata:
# the notebook view names sources by snapshot so a client can open the exact version it selected,
# and no document carries stored text, a prompt, a provider message or another journey's record.
# ---------------------------------------------------------------------------------------------

#: Application-state attribute the composed notebook surface is published under.
#:
#: X.10 composes the storage-backed implementation and sets this attribute in the application
#: factory. The attribute is named here, beside the protocol it holds, so the binding and the
#: reader cannot drift apart.
NOTEBOOK_SURFACE_ATTRIBUTE: Final[str] = "notebook_surface"

#: Application-state attribute the I3.10 admission service is published under.
#:
#: The preview/confirm routes depend on the service itself, which owns the process-local preview
#: registry; X.10 sets this attribute once, with the one registry the process serves.
NOTEBOOK_ADMISSION_ATTRIBUTE: Final[str] = "notebook_admission_service"

#: Text a request that reached a notebook route through an unbound application is answered with.
#:
#: It names a composition defect, never a learner outcome: a router mounted without its surface is
#: an application built wrongly, so it fails loudly instead of pretending the notebook is empty.
MISSING_NOTEBOOK_SURFACE_MESSAGE: Final[str] = (
    "this application holds no notebook surface; the mount card composes the storage-backed "
    "implementation onto app.state before the notebook router is included"
)

#: Text a preview request that reached an unbound application is answered with.
MISSING_NOTEBOOK_ADMISSION_MESSAGE: Final[str] = (
    "this application holds no notebook admission service; the mount card composes the I3.10 "
    "service and its one preview registry onto app.state before the notebook router is included"
)

#: Largest JSON body a pack-preparation or notebook-selection request accepts.
#:
#: Both carry only identifiers, versions, two bounded identifier lists and one prose reason; 16 KiB
#: covers the JSON envelope, escaping and whitespace while keeping the read bounded.
MAX_NOTEBOOK_BODY_BYTES: Final[int] = 16 * 1024

#: Largest JSON body one text or URL preview accepts.
#:
#: The engine's private-text ceiling is 128 KiB, and JSON escaping can multiply one character with
#: quotes, backslashes or non-ASCII code points. 1 MiB therefore covers the whole ceiling without
#: letting an oversize body be read at all; the engine still refuses its own byte ceiling.
MAX_NOTEBOOK_SOURCE_BODY_BYTES: Final[int] = 1024 * 1024

#: Largest PDF upload the preview route reads, equal to the preview port's own ceiling.
MAX_NOTEBOOK_PDF_BODY_BYTES: Final[int] = MAX_PDF_BYTES

#: Longest display title, private locator, applicability and publisher the wire accepts.
MAX_NOTEBOOK_TITLE_CHARS: Final[int] = 200
MAX_NOTEBOOK_LOCATOR_CHARS: Final[int] = 512
MAX_NOTEBOOK_APPLICABILITY_CHARS: Final[int] = 200
MAX_NOTEBOOK_PUBLISHER_CHARS: Final[int] = 200

#: Longest learner-facing reason a notebook revision accepts.
MAX_NOTEBOOK_REASON_CHARS: Final[int] = 2_000

#: Longest previewed text the wire accepts, transcribed from the one input-text byte ceiling.
MAX_NOTEBOOK_TEXT_CHARS: Final[int] = MAX_INPUT_TEXT_BYTES

#: Longest process-local preview handle a confirmation accepts.
MAX_PREVIEW_HANDLE_CHARS: Final[int] = 128

#: Most snapshots one notebook revision may change on each side.
MAX_NOTEBOOK_SELECTION_ENTRIES: Final[int] = 64

#: Largest note body the notes routes accept, in bytes of the JSON request.
#:
#: The engine stores at most `MAX_NOTE_TEXT_BYTES` (8 KiB) of UTF-8 note text, and a JSON document
#: can expand one stored character into up to six bytes of escaping (`\uXXXX`), so the transport cap
#: is a little over six times the engine's bound. The two caps are the same rule at two layers: the
#: route refuses an oversize body without parsing it, and the engine refuses oversize text that
#: reached it through any other path.
MAX_NOTE_BODY_BYTES: Final[int] = 6 * MAX_NOTE_TEXT_BYTES

#: One non-blank display string, without surrounding whitespace.
NonBlankNotebookText = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One public domain hint: short, non-blank and never private text.
PublicDomainHint = Annotated[
    str,
    StringConstraints(
        min_length=1,
        max_length=MAX_DOMAIN_HINT_CHARS,
        strip_whitespace=True,
    ),
]


class NotebookSourceView(StrictModel):
    """One source the notebook selects or excludes, with the version a citation would name.

    Attributes:
        snapshot: The immutable snapshot metadata: version, kind, title, locator, applicability and
            visibility. It is metadata only, so the notebook list never returns stored text.
        selected: True when the learner selected this snapshot for future teaching.
        excluded: True when the learner explicitly excluded it. LKRES §6 keeps an exclusion in force
            until the learner names the snapshot as selected again.
        available: True when at least one passage of this snapshot is still readable, so a client
            can distinguish an addressable selection from a source that became unavailable.
    """

    snapshot: SourceSnapshot
    selected: bool
    excluded: bool
    available: bool

    def model_post_init(self, context: object) -> None:
        """Require exactly one selection state for the snapshot.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If the snapshot is both selected and excluded, or neither. The stored
                notebook keeps the two lists disjoint and covering every listed source.
        """
        del context
        if self.selected == self.excluded:
            raise ValueError("a notebook source view is exactly one of selected or excluded")


class NotebookDocument(StrictModel):
    """The journey's notebook: its versioned selection, pin and the sources it names.

    Attributes:
        notebook: The stored `LearningNotebook` contract record: plan pin, selected and excluded
            snapshots, active packs and note references.
        version: Optimistic version of the stored notebook row, at least 1.
        sources: One view per listed snapshot, in the notebook's selected-then-excluded order.
    """

    notebook: LearningNotebook
    version: RecordVersion
    sources: tuple[NotebookSourceView, ...] = ()

    def model_post_init(self, context: object) -> None:
        """Require the source views to describe exactly the stored selection.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If a selected or excluded snapshot is missing, listed twice, or listed with
                the wrong state. A view that disagrees with the notebook would show a source the
                learner did not decide about.
        """
        del context
        selected = tuple(view.snapshot.id for view in self.sources if view.selected)
        excluded = tuple(view.snapshot.id for view in self.sources if view.excluded)
        if selected != self.notebook.selected_snapshot_ids:
            raise ValueError("the notebook view lists exactly the selected snapshots, in order")
        if excluded != self.notebook.excluded_snapshot_ids:
            raise ValueError("the notebook view lists exactly the excluded snapshots, in order")
        identities = [view.snapshot.id for view in self.sources]
        if len(set(identities)) != len(identities):
            raise ValueError("the notebook view lists each source snapshot once")


class PackPrepareBody(StrictModel):
    """One request to prepare or reuse an immutable source pack for one activity.

    The body states only the plan version and objective from which the application resolves the
    activity's rubric; it cannot name an owner, a journey, a model instruction or a research budget
    wider than the operator's ceiling. The path names the activity.

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the activity belongs to.
        plan_version: Exact approved plan version the activity was read from.
        objective_id: Objective the pack teaches, so a later plan revision cannot quietly prepare a
            pack for another objective.
        domain_hints: Public domain hints that narrow research, at most three and never private
            text.
        research_again: The learner's explicit request to research again. Omitted or false reuses
            the current pack when the request's own inputs are unchanged, whatever the pack's
            status, and starts no research; true skips reuse, so the preparation researches and
            commits a new version.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    objective_id: ObjectiveId
    domain_hints: tuple[PublicDomainHint, ...] = Field(default=(), max_length=MAX_DOMAIN_HINTS)
    research_again: Annotated[bool, Field(strict=True)] = False

    def model_post_init(self, context: object) -> None:
        """Refuse a repeated domain hint.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If two hints are the same label. A repeated hint would narrow nothing and
                would spend one of the three documented slots twice.
        """
        del context
        if len(set(self.domain_hints)) != len(self.domain_hints):
            raise ValueError("a pack request names each public domain hint once")


class PackSourceView(StrictModel):
    """One source the preparation assessed or selected, with its reviewed evaluation.

    Attributes:
        snapshot: Immutable snapshot metadata: version, kind, title, locator, applicability and
            visibility. It carries no stored text.
        evaluation: The reviewed `SourceEvaluation`: authority, relevance, licence review, decision
            and reasons.
        stored: Whether this source is in the captured library after the preparation.
        excerpt_available: Whether an indexed passage of this source may be shown; False for a
            metadata-only or unavailable source.
        card: Which source-panel state the learner is shown.
        coverage_passage_ids: Indexed passages of this source that evidence a facet, each once.
    """

    snapshot: SourceSnapshot
    evaluation: SourceEvaluation
    stored: bool
    excerpt_available: bool
    coverage_passage_ids: tuple[SpanId, ...] = ()
    card: SourceCard = SourceCard.SELECTED

    def model_post_init(self, context: object) -> None:
        """Prove the evaluation reviews the snapshot beside it and the flags are coherent.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If the evaluation names another snapshot, a coverage passage repeats, or an
                excerpt is claimed for a source that was not stored.
        """
        del context
        if self.evaluation.snapshot_id != self.snapshot.id:
            raise ValueError("a evaluated source's evaluation names the snapshot beside it")
        if len(set(self.coverage_passage_ids)) != len(self.coverage_passage_ids):
            raise ValueError("a pack source lists each coverage passage once")
        if self.excerpt_available and not self.stored:
            raise ValueError("an excerpt is only available for a stored source")


class PackPreparationResult(StrictModel):
    """One prepared or reused pack, with the sources and the research run it spent.

    Attributes:
        pack: The committed or reused `LessonSourcePack` version, with its coverage and status.
        activity_id: Activity the path named, repeated so a client can prove the pack answers it.
        sources: Every source the preparation assessed or selected, in identifier order.
        reused: True when the current pack was written for this exact request, whatever its status,
            and no version was written.
        researched: True only when a bounded research run was made.
        research_run: The one research run this call made, or `None` when the library was adequate.
        search_mode: Which research seam the preparation used; `fixture` contacted nothing.
        library_source_count: Captured sources the scope held before any researched source.
    """

    pack: LessonSourcePack
    activity_id: ActivityId
    sources: tuple[PackSourceView, ...] = ()
    reused: bool
    researched: bool
    research_run: ResearchRun | None = None
    search_mode: PackSearchMode = PackSearchMode.FIXTURE
    library_source_count: int = Field(ge=0)

    def model_post_init(self, context: object) -> None:
        """Prove the report agrees with the pack it publishes.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If the pack was built for another activity, a source repeats, a reused
                preparation claims a research run, or the research flags disagree.
        """
        del context
        if self.pack.activity_id != self.activity_id:
            raise ValueError("a prepared pack answers the activity the path names")
        identities = [source.snapshot.id for source in self.sources]
        if len(set(identities)) != len(identities):
            raise ValueError("a prepared pack evaluates each source once")
        if self.reused and self.researched:
            raise ValueError("a reused pack ran no research")
        if self.researched != (self.research_run is not None):
            raise ValueError("a preparation reports a research run exactly when it researched")


class NotebookSelectionBody(StrictModel):
    """One revision of one journey's notebook selection.

    The two lists are the selection *after* the revision, exactly as they will read on the stored
    notebook. The stored version the request replaces is named by `expected_notebook_version`, so a
    stale write is refused rather than silently overwriting a decision the learner has not seen.

    Attributes:
        plan_id: `plan:<uuid7>` plan the notebook works against.
        plan_version: Exact approved plan version this selection was made under.
        reason: One paragraph the learner can read explaining the change.
        expected_notebook_version: Version the learner last saw, or `None` for a first revision.
        selected_snapshot_ids: Snapshots selected after the revision, each once.
        excluded_snapshot_ids: Snapshots excluded after the revision, each once and disjoint from
            the selected ones.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    reason: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_REASON_CHARS, strip_whitespace=True
        ),
    ]
    expected_notebook_version: RecordVersion | None = None
    selected_snapshot_ids: tuple[SourceId, ...] = ()
    excluded_snapshot_ids: tuple[SourceId, ...] = ()

    def model_post_init(self, context: object) -> None:
        """Prove the revision is one real, disjoint, bounded change.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If a snapshot is listed twice on one side or on both sides, if the revision
                names no snapshot, or if one side is over the documented count bound.
        """
        del context
        for label, identifiers in (
            ("selects", self.selected_snapshot_ids),
            ("excludes", self.excluded_snapshot_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(f"a notebook revision {label} each source snapshot once")
            if len(identifiers) > MAX_NOTEBOOK_SELECTION_ENTRIES:
                raise ValueError(
                    f"a notebook revision lists at most {MAX_NOTEBOOK_SELECTION_ENTRIES} {label}"
                )
        if set(self.selected_snapshot_ids) & set(self.excluded_snapshot_ids):
            raise ValueError(
                "a notebook revision cannot select and exclude the same source snapshot"
            )
        if not (self.selected_snapshot_ids or self.excluded_snapshot_ids):
            raise ValueError("a notebook revision selects or excludes at least one source")


class NotebookSelectionResult(StrictModel):
    """One committed notebook revision and the versioned selection it produced.

    Attributes:
        revision: The `NotebookSelectionRevision` the commit produced, with both versions and the
            reason the learner read.
        notebook: The stored selection after the revision.
        version: Optimistic version of the stored notebook row, which equals the revision's
            `notebook_version`.
    """

    revision: NotebookSelectionRevision
    notebook: LearningNotebook
    version: RecordVersion

    def model_post_init(self, context: object) -> None:
        """Prove the revision and the stored notebook describe one selection.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If the versions, plan pin or selections disagree.
        """
        del context
        if self.version != self.revision.notebook_version:
            raise ValueError("the notebook row carries the version the revision produced")
        if self.notebook.plan_id != self.revision.plan_id:
            raise ValueError("the notebook row names the plan the revision names")
        if self.notebook.plan_version != self.revision.plan_version:
            raise ValueError("the notebook row pins the plan version the revision pins")
        if self.notebook.selected_snapshot_ids != self.revision.selected_snapshot_ids:
            raise ValueError("the notebook row selects what the revision selected")
        if self.notebook.excluded_snapshot_ids != self.revision.excluded_snapshot_ids:
            raise ValueError("the notebook row excludes what the revision excluded")
        if self.notebook.active_packs != self.revision.active_packs:
            raise ValueError("the notebook row activates the packs the revision activates")


class NotebookNoteBody(StrictModel):
    """The body of one note create or update (plan §7.3; LKRES §3, §8).

    The two writes share one body, so a client sends the same document either way. A create omits
    `expected_version` and takes no identifier: the runtime mints the `note:<uuid7>` value and the
    path names the note on an update. The membership rule that ties the two together lives on the
    engine payload, so the transport and the engine cannot disagree about which write this is.

    The text carries no `strip_whitespace` and no maximum here: a note is stored exactly as the
    learner wrote it, the engine's `NoteText` rule refuses a blank one, and the byte bound is the
    engine's `MAX_NOTE_TEXT_BYTES` rather than a character count the transport would approximate.

    Attributes:
        text: The learner's own note text, stored exactly as written.
        expected_version: Version the client read, or `None` for a create. A stale version is a
            `STALE_VERSION` refusal with both versions and the stored note unchanged.
        source_id: Optional `source:<uuid7>` the note is attached to.
        objective_id: Optional objective the note was written against.
    """

    text: Annotated[str, StringConstraints(min_length=1)]
    expected_version: RecordVersion | None = None
    source_id: SourceId | None = None
    objective_id: ObjectiveId | None = None


class NotebookTextPreviewBody(StrictModel):
    """One pasted or edited note plus the descriptive metadata a snapshot will record.

    Attributes:
        text: Text exactly as the learner submitted it. The I1 input-text rule normalises it once
            and refuses an empty or oversize value; nothing here trims or rewrites it.
        locator: Private paste locator the text came from, for example `paste:notebook-note`.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    text: Annotated[str, StringConstraints(min_length=1, max_length=MAX_NOTEBOOK_TEXT_CHARS)]
    locator: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_LOCATOR_CHARS, strip_whitespace=True
        ),
    ]
    title: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAX_NOTEBOOK_TITLE_CHARS, strip_whitespace=True),
    ]
    applicability: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_APPLICABILITY_CHARS, strip_whitespace=True
        ),
    ]
    publisher: (
        Annotated[
            str,
            StringConstraints(
                min_length=1, max_length=MAX_NOTEBOOK_PUBLISHER_CHARS, strip_whitespace=True
            ),
        ]
        | None
    ) = None


class NotebookUrlPreviewBody(StrictModel):
    """One fixture URL submission plus the descriptive metadata a snapshot will record.

    Attributes:
        url: Locator to resolve. The acquisition port validates and canonicalises it, so the fetch
            policy has exactly one spelling and this value adds no URL grammar of its own.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    url: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_LOCATOR_CHARS, strip_whitespace=True
        ),
    ]
    title: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAX_NOTEBOOK_TITLE_CHARS, strip_whitespace=True),
    ]
    applicability: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_APPLICABILITY_CHARS, strip_whitespace=True
        ),
    ]
    publisher: (
        Annotated[
            str,
            StringConstraints(
                min_length=1, max_length=MAX_NOTEBOOK_PUBLISHER_CHARS, strip_whitespace=True
            ),
        ]
        | None
    ) = None


class NotebookPdfPreviewMetadata(StrictModel):
    """The descriptive metadata one PDF preview supplies outside its binary body.

    The metadata travels in the query string rather than the body, because the body is the uploaded
    document itself and a multipart envelope would need a parser dependency the project does not
    pin. The access log never records the query string, so a private title cannot reach a log line.

    Attributes:
        locator: Private upload locator the text came from, for example `upload:notebook-note.pdf`.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
    """

    locator: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_LOCATOR_CHARS, strip_whitespace=True
        ),
    ]
    title: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAX_NOTEBOOK_TITLE_CHARS, strip_whitespace=True),
    ]
    applicability: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_APPLICABILITY_CHARS, strip_whitespace=True
        ),
    ]
    publisher: (
        Annotated[
            str,
            StringConstraints(
                min_length=1, max_length=MAX_NOTEBOOK_PUBLISHER_CHARS, strip_whitespace=True
            ),
        ]
        | None
    ) = None


class NotebookPreviewPageDocument(StrictModel):
    """One page locator of a previewed PDF, in the same offset space as the previewed text.

    Attributes:
        page_number: One-based page number.
        start: Zero-based code-point offset where the page starts.
        end: Exclusive code-point offset where the page ends.
    """

    page_number: Annotated[int, Field(ge=1)]
    start: Annotated[int, Field(ge=0)]
    end: Annotated[int, Field(ge=0)]

    def model_post_init(self, context: object) -> None:
        """Require a non-empty page span.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If the page ends before or at its start, so no text belongs to it.
        """
        del context
        if self.end <= self.start:
            raise ValueError("a preview page span is non-empty")


class NotebookPreviewDocument(StrictModel):
    """One editable preview of private material, before any source is stored.

    The document carries the exact text the learner edits and confirms, its content hash and the
    metadata the snapshot will record. It is not a snapshot: the handle is process-local, nothing
    has been written, and a confirmation names only this handle and hash.

    Attributes:
        preview_id: Process-local `preview:<uuid7>` handle of this preview.
        material: Which intake path produced the text (`text`, `pdf` or `url`).
        text: The previewed text, already in the ingest offset space.
        content_hash: Lowercase or uppercase SHA-256 of the stored UTF-8 bytes of `text`.
        locator: Canonical or private locator the text came from.
        title: Display title the snapshot will record.
        applicability: What the material applies to.
        publisher: Publisher or site name when known, otherwise `None`.
        pages: Page locators for a previewed PDF, in page order; empty for other material.
        page_count: Pages the parser reported for a PDF, or `None` when no parser ran.
        parser: Parser identity the PDF gate reported, or `None`.
        captured_at: Capture date the URL transport reported, or `None`.
    """

    preview_id: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAX_PREVIEW_HANDLE_CHARS, strip_whitespace=True),
    ]
    material: NotebookMaterial
    text: Annotated[str, StringConstraints(min_length=1)]
    content_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-fA-F]{64}$")]
    locator: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_LOCATOR_CHARS, strip_whitespace=True
        ),
    ]
    title: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAX_NOTEBOOK_TITLE_CHARS, strip_whitespace=True),
    ]
    applicability: Annotated[
        str,
        StringConstraints(
            min_length=1, max_length=MAX_NOTEBOOK_APPLICABILITY_CHARS, strip_whitespace=True
        ),
    ]
    publisher: str | None = None
    pages: tuple[NotebookPreviewPageDocument, ...] = ()
    page_count: Annotated[int, Field(ge=1)] | None = None
    parser: str | None = None
    captured_at: AwareDatetime | None = None

    def model_post_init(self, context: object) -> None:
        """Prove the page locators describe one coherent PDF preview.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If page numbers repeat or do not ascend, or the page count contradicts the
                locators. A preview whose pages disagree with its own text cannot be confirmed.
        """
        del context
        numbers = [page.page_number for page in self.pages]
        if len(set(numbers)) != len(numbers) or numbers != sorted(numbers):
            raise ValueError("a preview lists its page locators once, in page order")
        if self.pages and self.page_count != len(self.pages):
            raise ValueError("a previewed PDF reports the page count its locators cover")


class NotebookConfirmationBody(StrictModel):
    """The learner's explicit confirmation of exactly one preview.

    The body carries no text, title or locator: the preview is the source of those facts, so a
    confirmation cannot change the content or the provenance the learner reviewed. It names the
    preview handle, echoes the previewed hash and takes its replay key from the header.

    Attributes:
        preview_id: Process-local handle of the preview the learner confirmed.
        content_hash: The previewed SHA-256 the client echoes, in either case.
    """

    preview_id: Annotated[
        str,
        StringConstraints(min_length=1, max_length=MAX_PREVIEW_HANDLE_CHARS, strip_whitespace=True),
    ]
    content_hash: Annotated[str, StringConstraints(pattern=r"^[0-9a-fA-F]{64}$")]


class PassageExcerpt(StrictModel):
    """One stored citation passage, exactly as the derived index holds it.

    A citation names its passage by `span_id` and its snapshot by `snapshot_id`, and the stored
    row is the only authority for the quoted excerpt. This document therefore carries the stored
    text itself, its offsets' locator and the passage's own hash, so a reader can check a quote
    byte for byte without opening the source. Nothing here is re-derived from a fetch or a rebuild:
    only a passage the index already stored for this journey can be read.

    Attributes:
        span_id: `span:<uuid7>` identifier of the passage a citation names.
        snapshot_id: `source:<uuid7>` snapshot the passage was cut from.
        source_version: Version of the stored source record the chunk belongs to.
        locator: Display locator of the chunk, for example the section or page it came from.
        text: The exact stored excerpt; it equals the source text at the span the row records.
        content_hash: Lowercase SHA-256 of `text`, computed from the stored text itself.
        created_at: ISO-8601 UTC instant the row was first written, timezone-aware.
    """

    span_id: SpanId
    snapshot_id: SourceId
    source_version: RecordVersion
    locator: NonBlankNotebookText
    text: NonBlankNotebookText
    content_hash: NonBlankNotebookText
    created_at: AwareDatetime


class PassageIndexDocument(StrictModel):
    """What one passage rebuild wrote, and the digests that prove the result equals the plan.

    Attributes:
        source_count: Authoritative source versions the rebuild indexed.
        written: Chunks inserted because their boundary was not stored.
        updated: Chunks whose stored text, offsets or locator were rewritten.
        unchanged: Chunks whose stored row already matched the plan.
        removed: Rows deleted because the current versions no longer produce their boundary.
        expected_digest: Digest of the plan the rebuild wrote.
        stored_digest: Digest of the rows read back after the commit.
        current: True when both digests are equal.
    """

    source_count: Annotated[int, Field(ge=0)]
    written: Annotated[int, Field(ge=0)]
    updated: Annotated[int, Field(ge=0)]
    unchanged: Annotated[int, Field(ge=0)]
    removed: Annotated[int, Field(ge=0)]
    expected_digest: NonBlankNotebookText
    stored_digest: NonBlankNotebookText
    current: bool


class NotebookSourceReceiptDocument(StrictModel):
    """One committed private notebook source, described by metadata, hash and lineage only.

    Attributes:
        source_id: Application-issued `source:<uuid7>` snapshot identifier.
        version: Immutable snapshot version; always `1` for a captured source.
        kind: Snapshot kind the commit recorded; the fixed `notebook_upload` value.
        title: Display title the snapshot records.
        locator: Private locator the text came from.
        applicability: What the stored material applies to.
        content_hash: SHA-256 of the exact stored UTF-8 bytes.
        byte_count: Size of the stored text as UTF-8 bytes.
        created_at: Commit instant the stored row carries, timezone-aware.
        replayed: True when the commit returned an earlier attempt's receipt.
        preview_id: Process-local handle of the preview the source was confirmed from.
        visibility: Scope the stored source records; always journey-private.
        lineage: The preview lineage stored beside the text.
        index: The passage rebuild that ran after the commit.
        policy_version: Admission policy the commit was produced under.
    """

    source_id: SourceId
    version: RecordVersion
    kind: NonBlankNotebookText
    title: NonBlankNotebookText
    locator: NonBlankNotebookText
    applicability: NonBlankNotebookText
    content_hash: NonBlankNotebookText
    byte_count: Annotated[int, Field(ge=0)]
    created_at: AwareDatetime
    replayed: bool
    preview_id: NonBlankNotebookText
    visibility: SourceVisibility
    lineage: CapturedPreviewLineage
    index: PassageIndexDocument
    policy_version: NonBlankNotebookText


@runtime_checkable
class NotebookSurface(Protocol):
    """The pack, notebook, selection, note and passage operations the transport calls.

    X.10 implements this over the stored library and index.

    Every method takes the caller's `Scope` first and applies it inside the read or commit it runs,
    so a pack, a notebook, a note or a source belonging to another owner or journey is the identical
    `NotFoundFailure` an absent one raises. A revision or a note update is refused with
    `STALE_VERSION` when the expected version no longer matches, and a preparation occupies one
    bounded research run at most. No method takes an owner, a journey or a replay key from a body.
    """

    def prepare_pack(
        self, scope: Scope, activity_id: ActivityId, request: PackPrepareBody
    ) -> PackPreparationResult:
        """Prepare or reuse one immutable source-pack version for the scope's journey.

        Args:
            scope: Owner and journey the pack belongs to.
            activity_id: `activity:<uuid7>` activity the path names and the pack serves.
            request: The approved plan version, objective, public domain hints and the learner's
                explicit research-again request.

        Returns:
            The committed or reused pack with its sources and research run.

        Raises:
            NotFoundFailure: If the plan version, activity or objective is not visible in the
                scope.
            PermissionFailure: `POLICY_REJECTED` when the configured search mode is not a
                documented one.
            ConflictFailure: If the current pack changed between the read and the commit.
            InvalidDocumentFailure: If a stored source, pack or selection no longer decodes.
        """
        ...

    def read_notebook(self, scope: Scope) -> NotebookDocument:
        """Read the journey's one notebook, with the sources it selects and excludes.

        Args:
            scope: Owner and journey to read inside.

        Returns:
            The stored notebook, its version and one metadata-only view per listed source.

        Raises:
            NotFoundFailure: If the journey is not visible in the caller's scope. A journey with no
                notebook yet answers with an empty first revision rather than a missing record.
            InvalidDocumentFailure: If a stored notebook or source row no longer decodes.
        """
        ...

    def select_sources(
        self, scope: Scope, request: NotebookSelectionBody
    ) -> NotebookSelectionResult:
        """Commit one new version of the journey's notebook selection.

        Args:
            scope: Owner and journey the notebook belongs to.
            request: The plan pin, the approved selection and exclusions, and the version replaced.

        Returns:
            The committed revision and the stored selection it produced.

        Raises:
            NotFoundFailure: If the journey, the plan version or a named snapshot is not visible in
                the scope.
            ConflictFailure: `STALE_VERSION` when the expected notebook version no longer matches;
                both versions travel in the details and nothing is written.
            ValidationFailure: `INVALID_DOCUMENT` when a source cannot be selected or excluded, for
                example because it belongs to another journey.
            InvalidDocumentFailure: If a stored notebook or source row no longer decodes.
        """
        ...

    def read_passage(self, scope: Scope, span_id: SpanId) -> PassageExcerpt:
        """Read the stored passage one citation names, inside the caller's journey.

        This is the one read a client needs to show the excerpt a citation points at. It reaches
        the derived passage index and nothing else: no source document is re-read, no fetch or
        research adapter is consulted and no rebuild runs, so serving an excerpt cannot introduce a
        source path the notebook did not already index.

        Args:
            scope: Owner and journey to read inside.
            span_id: `span:<uuid7>` passage the citation names.

        Returns:
            The stored excerpt with its snapshot, version, locator, hash and instant.

        Raises:
            NotFoundFailure: If no passage with that identifier is stored for this owner and
                journey. A passage of another owner, another journey and an unknown identifier
                raise the identical failure, so the read never discloses whose row exists.
            InvalidDocumentFailure: If the stored row no longer decodes as a passage whose hash
                describes its text.
        """
        ...

    def save_note(
        self, scope: Scope, note_id: NoteId | None, request: NotebookNoteBody
    ) -> NotebookNoteVersion:
        """Create or rewrite one private note and answer with its stored version.

        A note is private preparation text and never assessment evidence (LKRES §3, §8), so this
        method writes one `NotebookNote` record and nothing else: it appends no event, records no
        assistance and returns no projection a fold could read as work.

        Args:
            scope: Owner and journey the note belongs to.
            note_id: `note:<uuid7>` identifier the request rewrites, or `None` to create one. The
                runtime mints the identifier of a create, so the transport never chooses it.
            request: The note text, its optional references and the version being replaced.

        Returns:
            The stored note with the version this save produced.

        Raises:
            NotFoundFailure: If the journey is not visible in the caller's scope, or the identifier
                names another journey's note: the identical failure an unknown identifier raises, so
                the write is never an existence oracle (D-06/T22).
            ConflictFailure: `STALE_VERSION` when the expected version is not the stored one; both
                versions travel in the details and the stored note keeps its text.
            ValidationFailure: `INVALID_DOCUMENT` for a blank or oversize note, and
                `UNKNOWN_REFERENCE` for a source or objective this journey does not hold.
            InvalidDocumentFailure: If a stored note or notebook row no longer decodes.
        """
        ...

    def list_notes(self, scope: Scope) -> NotebookNoteList:
        """Read the journey's private notes, newest first, with the version each one carries.

        Args:
            scope: Owner and journey to read inside.

        Returns:
            The listing of every note the journey holds, newest first. A note removed with its
            journey is simply absent, and a journey that wrote none answers with an empty listing.

        Raises:
            NotFoundFailure: If the journey is not visible in the caller's scope. A foreign and an
                unknown journey answer identically.
            InvalidDocumentFailure: If a stored note row no longer decodes.
        """
        ...
