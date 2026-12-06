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
from typing import Final

from roleward.adapters.pdf_preview import FixturePdfPreview
from roleward.adapters.source_fixtures import FixtureSourceAcquisition
from roleward.api.intake import (
    IntakeService,
    PasteFallback,
    PdfUpload,
    build_intake_service,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import RunId, SourceId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceVisibility,
)
from roleward.engine.ports.passages import PassageIndex, PassageRebuildReceipt
from roleward.engine.ports.pdf_preview import PdfPreview
from roleward.engine.ports.source_acquisition import (
    SourceAcquisition,
    SourceAcquisitionError,
)
from roleward.engine.ports.store import RecordStore
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure
from roleward.engine.runtime.ingestion import SourceIngestionService
from roleward.engine.runtime.input_text import normalise_input_text
from roleward.engine.runtime.notebook import (
    NOTEBOOK_ADMISSION_POLICY_VERSION,
    AdmittedNotebookSource,
    NotebookConfirmation,
    NotebookMaterial,
    NotebookPreview,
    NotebookPreviewPage,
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
