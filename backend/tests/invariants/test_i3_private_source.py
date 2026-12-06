"""I3.10: private notebook material is previewed, explicitly confirmed, then indexed.

Every test proves one clause of the card against a real migrated SQLite file, the frozen I1 fixture
adapters and a scripted preview clock:

* **Three intake paths, the I1 gates.** A pasted note reaches storage through the input-text rule, a
  PDF through `IntakeService.preview_pdf` and its declared-type, signature, size, scan, page and
  time gates, and a URL through the same frozen acquisition transport. A refused PDF or URL is the
  typed `PasteFallback` and commits no source and no passage.
* **Preview first.** A preview returns editable text and mints no `source:<uuid7>` identifier: the
  records and passages tables stay empty and the index holds nothing until the learner confirms.
* **Explicit confirmation.** A confirmation without the preview handle, with an unknown handle or
  with a hash that no longer describes the preview is refused before any write; the stored text is
  the previewed text, never a caller-supplied copy.
* **Private source, private lineage.** The committed snapshot is a `notebook_upload` source with
  journey-private visibility, and its lineage names the confirmed preview hash, an unedited flag and
  the retained-page answer. A replay under the same key returns the same snapshot.
* **Index only after confirmation.** Passages exist only after the commit, every one is an exact
  slice of the stored text, and they all belong to the admitted private source.
* **Exclusion and deletion.** An exclusion removes the source from future retrieval while a
  historical citation reports it addressable but unavailable; deleting the record leaves no
  retrieval and reports the citation unavailable and no longer addressable.
* **No leak into public artefacts.** Every produced record is grepped for the synthetic secret
  marker: it appears only in the private source and its derived passages, never in a shared source,
  a frozen pack, an export manifest entry, an event, a run row or a log.

The material is synthetic: a fixed note carrying a marker token, the committed `i1_preview.pdf`
fixture and the reserved `.test` fixture URL. No test reads a real clock, opens a socket, calls a
model or touches a real CV; the suite's autouse network guard stays in force.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pypdf
import pytest
from sqlalchemy import Engine, Table, delete, func, insert, select

from roleward.adapters.pdf_preview import (
    FixturePdfPreview,
    FixturePdfScanner,
    PypdfTextParser,
)
from roleward.adapters.persistence.notebook import SqliteNotebookLibrary
from roleward.adapters.persistence.passages import SqlitePassageIndex
from roleward.adapters.persistence.sqlite.commit import SqliteCommitter
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    PASSAGES,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, read_transaction
from roleward.adapters.source_fixtures import (
    BLOCKED_FIXTURE_URL,
    FIXTURE_FETCHED_AT,
    FIXTURE_JOB_TEXT,
    FIXTURE_JOB_URL,
    REDIRECTED_FIXTURE_URL,
)
from roleward.api.intake import PasteFallback
from roleward.api.notebook import (
    NotebookAdmissionService,
    NotebookPdfPreviewRequest,
    NotebookPreviewRegistry,
    NotebookTextPreviewRequest,
    NotebookUrlPreviewRequest,
    build_notebook_admission_service,
)
from roleward.engine.contracts.enums import CoverageState
from roleward.engine.contracts.export import SourceManifestEntry
from roleward.engine.contracts.notebook import (
    Citation,
    CitationValidationState,
    CoverageFacet,
    CoverageReport,
    LearningNotebook,
    LessonSourcePack,
    LessonSourcePackStatus,
    SourceEvaluationDecision,
)
from roleward.engine.contracts.planning import LearningObjective
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceSpan,
    SourceVisibility,
)
from roleward.engine.ports.passages import PassageQuery
from roleward.engine.ports.pdf_preview import (
    MAX_PARSE_SECONDS,
    MAX_PDF_BYTES,
    MAX_PDF_PAGES,
    PDF_MEDIA_TYPE,
    PdfPreview,
    PreviewRefusal,
)
from roleward.engine.ports.source_acquisition import AcquisitionRefusal, SourceAcquisition
from roleward.engine.ports.store import CapturedSourceRecord, NotFoundFailure, RecordType
from roleward.engine.runtime import notebook
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure
from roleward.engine.runtime.ingestion import SourceIngestionService
from roleward.engine.runtime.input_text import normalise_input_text
from roleward.engine.runtime.notebook import (
    NOTEBOOK_UPLOAD_KIND,
    NotebookConfirmation,
    NotebookMaterial,
    NotebookPreview,
    admit_notebook_source,
    prepare_source_pack,
)

#: Synthetic principals and records. Every identifier is a literal, so no test mints one.
OWNER: Final[str] = "owner:i3-private-source"
FOREIGN_OWNER: Final[str] = "owner:i3-private-source-foreign"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000003a1"
FOREIGN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000003a2"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000003a3"
PLAN: Final[str] = "plan:0190f3a0-0000-7000-8000-0000000003b1"
ACTIVITY: Final[str] = "activity:0190f3a0-0000-7000-8000-0000000003b2"
PACK_ID: Final[str] = "pack:0190f3a0-0000-7000-8000-0000000003b3"
OBJECTIVE: Final[str] = "objective:i3-private-retry"
PUBLIC_SOURCE: Final[str] = "source:0190f3a0-0000-7000-8000-0000000003c1"

#: The one instant every stored row and every preview receipt records.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 7, 9, 0, tzinfo=UTC)
FIXED_TIMESTAMP: Final[str] = FIXED_TIME.isoformat()

#: The synthetic "secret" marker the leak test greps for. It is not a credential, only a token.
SECRET_MARKER: Final[str] = "Zinnia-Notebook-Secret-42"

#: Private note text: it covers the pack facet `retry jitter` and carries the marker on line two.
NOTE_TEXT: Final[str] = (
    "Synthetic private notebook note.\r\n"
    "A retry policy needs jitter so synchronised retries do not repeat.\r\n"
    f"Lineage marker: {SECRET_MARKER}."
)

#: The text the input-text rule stores: the two CRLF terminators become LF terminators.
NORMALISED_NOTE_TEXT: Final[str] = NOTE_TEXT.replace("\r\n", "\n")

#: Descriptive metadata the snapshot records; none of it carries the marker.
NOTE_LOCATOR: Final[str] = "paste:private-notebook-note"
NOTE_TITLE: Final[str] = "Synthetic private notebook note"
NOTE_APPLICABILITY: Final[str] = "Version-independent"
PDF_LOCATOR: Final[str] = "upload:synthetic-notebook-preview.pdf"

#: Replay keys, inside the documented 8..128 character URL-safe set.
CONFIRM_KEY: Final[str] = "notebook-source.1"
REPLAY_KEY: Final[str] = "notebook-source.1"
OTHER_KEY: Final[str] = "notebook-source.2"

#: The committed synthetic PDF fixture, resolved from this file rather than a working directory.
FIXTURE_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "i1_preview.pdf"

#: Page text of the approved fixture, one line per page, as the preview must extract it.
PAGE_TEXTS: Final[tuple[str, ...]] = (
    "Synthetic candidate summary: fixture data only.",
    "Synthetic experience: three years of made-up platform work.",
)

#: The preview text: the page texts joined with one LF each, as `PreviewedDocument` builds it.
PDF_TEXT: Final[str] = "\n".join(PAGE_TEXTS)

#: A PDF-shaped payload whose digest is not registered, so the fail-closed scanner refuses it.
UNREGISTERED_PDF: Final[bytes] = (
    b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"
)

#: One byte over the approved PDF ceiling; the signature gate passes before the size gate refuses.
TWO_MEGABYTE_PADDING: Final[bytes] = b"\x00" * (MAX_PDF_BYTES + 1 - len(b"%PDF-1.7\n"))
OVERSIZE_PDF: Final[bytes] = b"%PDF-1.7\n" + TWO_MEGABYTE_PADDING

#: Preview handles the registry mints, in call order. They are process-local, never persisted.
PREVIEW_HANDLES: Final[tuple[str, ...]] = tuple(
    f"preview:0190f3a0-5555-7000-8000-{index:012d}" for index in range(1, 17)
)

#: Captured-source identifiers the ingestion service mints, in call order.
SOURCE_IDS: Final[tuple[str, ...]] = tuple(
    f"source:0190f3a0-6666-7000-8000-{index:012d}" for index in range(1, 17)
)

#: Ingestion run identifiers the commit receipt records, in call order.
INGEST_RUNS: Final[tuple[str, ...]] = tuple(
    f"run:0190f3a0-7777-7000-8000-{index:012d}" for index in range(1, 17)
)

#: Facade run identifiers the composed intake service mints, in call order.
FACADE_RUNS: Final[tuple[str, ...]] = tuple(
    f"run:0190f3a0-8888-7000-8000-{index:012d}" for index in range(1, 17)
)

#: Passage identifiers the index mints for each new chunk boundary, in call order.
PASSAGE_IDS: Final[tuple[str, ...]] = tuple(
    f"span:0190f3a0-9999-7000-8000-{index:012d}" for index in range(1, 33)
)


@pytest.fixture()
def engine(migrated_db_path: Path) -> Iterator[Engine]:
    """Open one engine on this test's private migrated database.

    Args:
        migrated_db_path: Copy of the session's upgraded template, built by `tests/conftest.py`.

    Yields:
        The engine; it is disposed afterwards so the file and its WAL sidecar are released.
    """
    created = create_sqlite_engine(migrated_db_path)
    try:
        yield created
    finally:
        created.dispose()


@pytest.fixture()
def scope(engine: Engine) -> Scope:
    """Seed one owner with one journey and a second owner, and return the journey scope.

    Args:
        engine: This test's engine.

    Returns:
        The owner-and-journey authorisation every operation and adapter call takes first.
    """
    with engine.begin() as connection:
        for owner_id in (OWNER, FOREIGN_OWNER):
            connection.execute(insert(OWNERS).values(owner_id=owner_id, created_at=FIXED_TIMESTAMP))
        for journey_id, owner_id in ((JOURNEY, OWNER), (FOREIGN_JOURNEY, FOREIGN_OWNER)):
            connection.execute(
                insert(JOURNEYS).values(
                    journey_id=journey_id,
                    owner_id=owner_id,
                    mode="career_transition",
                    status="active",
                    title="Synthetic I3 private-source journey",
                    target_date=None,
                    hours_per_week=6,
                    capacity_minutes=[360, 360],
                    updated_at=FIXED_TIMESTAMP,
                    version=1,
                )
            )
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


class _SequenceIds:
    """Callable identifier source returning a fixed sequence and counting every call.

    The facade mints one run identifier per executed operation and the ingestion service mints one
    per commit, so the call count is evidence that both go through the one injected authority.

    Attributes:
        calls: How many identifiers have been handed out.
    """

    def __init__(self, values: Sequence[str]) -> None:
        """Store the sequence the source will hand out.

        Args:
            values: Identifiers to return, in call order.
        """
        self._values = list(values)
        self.calls = 0

    def __call__(self) -> str:
        """Return the next identifier and count the call.

        Returns:
            The next value in the configured sequence.

        Raises:
            IndexError: If more identifiers were asked for than the test supplied.
        """
        value = self._values[self.calls]
        self.calls += 1
        return value


@dataclass(frozen=True, slots=True)
class _Harness:
    """The admission service with the collaborators and identifier sources one test observes."""

    service: NotebookAdmissionService
    store: SqliteRecordStore
    index: SqlitePassageIndex
    registry: NotebookPreviewRegistry
    ingestion: SourceIngestionService


def _fixed_clock() -> datetime:
    """Return the one instant every fixture records.

    Returns:
        The fixed UTC commit instant.
    """
    return FIXED_TIME


def _scripted_clock(readings: Sequence[float]) -> Callable[[], float]:
    """Return a monotonic-style clock that replays one scripted sequence.

    Args:
        readings: Seconds to return, in call order.

    Returns:
        The callable the PDF parser reads; it counts calls so the time bound is proved without a
        sleep.

    Raises:
        AssertionError: If the parser asks for more readings than the test scripted.
    """
    values = list(readings)
    calls = 0

    def read() -> float:
        """Return the next scripted reading."""
        nonlocal calls
        if calls >= len(values):
            raise AssertionError("the parser asked for more clock readings than were scripted")
        value = values[calls]
        calls += 1
        return value

    return read


def _harness(
    engine: Engine,
    *,
    preview: PdfPreview | None = None,
    acquisition: SourceAcquisition | None = None,
) -> _Harness:
    """Compose the admission service over this test's engine and frozen fixtures.

    Args:
        engine: This test's engine.
        preview: PDF preview port to inject; `None` uses the frozen fixture adapter.
        acquisition: URL acquisition port to inject; `None` uses the frozen fixture adapter.

    Returns:
        The service with the store, index and registry a test can read back.
    """
    store = SqliteRecordStore(engine)
    ingestion = SourceIngestionService(
        store=store,
        committer=SqliteCommitter(engine),
        new_source_id=_SequenceIds(SOURCE_IDS),
        new_run_id=_SequenceIds(INGEST_RUNS),
        clock=_fixed_clock,
    )
    index = SqlitePassageIndex(engine, clock=_fixed_clock, id_factory=_SequenceIds(PASSAGE_IDS))
    registry = NotebookPreviewRegistry(new_handle=_SequenceIds(PREVIEW_HANDLES))
    service = build_notebook_admission_service(
        store=store,
        ingestion=ingestion,
        index=index,
        new_run_id=_SequenceIds(FACADE_RUNS),
        registry=registry,
        acquisition=acquisition,
        preview=preview,
    )
    return _Harness(
        service=service,
        store=store,
        index=index,
        registry=registry,
        ingestion=ingestion,
    )


def _count(engine: Engine, table: Table) -> int:
    """Count the rows in one table outside the store.

    Args:
        engine: This test's engine.
        table: SQLAlchemy table to count.

    Returns:
        The number of rows the table holds.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _text_preview_request(text: str = NOTE_TEXT) -> NotebookTextPreviewRequest:
    """Build one text preview request from synthetic note material.

    Args:
        text: Text exactly as the learner submitted it.

    Returns:
        The request with the fixed locator and metadata.
    """
    return NotebookTextPreviewRequest(
        text=text,
        locator=NOTE_LOCATOR,
        title=NOTE_TITLE,
        applicability=NOTE_APPLICABILITY,
    )


def _pdf_preview_request(*, content: bytes | None = None) -> NotebookPdfPreviewRequest:
    """Build one PDF preview request from the committed synthetic fixture.

    Args:
        content: Bytes to upload; `None` reads the committed fixture.

    Returns:
        The request with the fixed locator and metadata.
    """
    payload = FIXTURE_PATH.read_bytes() if content is None else content
    return NotebookPdfPreviewRequest(
        content=payload,
        declared_media_type=PDF_MEDIA_TYPE,
        locator=PDF_LOCATOR,
        title=NOTE_TITLE,
        applicability=NOTE_APPLICABILITY,
    )


def _url_preview_request(url: str = REDIRECTED_FIXTURE_URL) -> NotebookUrlPreviewRequest:
    """Build one fixture URL preview request from the redirected synthetic advert.

    Args:
        url: Locator to resolve.

    Returns:
        The request with the fixed title and applicability.
    """
    return NotebookUrlPreviewRequest(
        url=url,
        title=NOTE_TITLE,
        applicability=NOTE_APPLICABILITY,
    )


def _confirmation(
    preview: NotebookPreview, *, key: str = CONFIRM_KEY, content_hash: str | None = None
) -> NotebookConfirmation:
    """Build one explicit confirmation of a preview.

    Args:
        preview: Preview the confirmation names.
        key: Replay key the confirmation commits under.
        content_hash: Hash to echo; `None` echoes the preview's own hash.

    Returns:
        The confirmation the service accepts.
    """
    return NotebookConfirmation(
        preview_id=preview.preview_id,
        content_hash=preview.content_hash if content_hash is None else content_hash,
        idempotency_key=key,
    )


def _stored_source(engine: Engine, scope: Scope, source_id: str) -> CapturedSourceRecord:
    """Read one committed source document back through the scoped store.

    Args:
        engine: This test's engine.
        scope: Owner and journey the source is scoped to.
        source_id: Snapshot identifier to read.

    Returns:
        The stored captured-source document, hash-verified by the store.
    """
    payload = SqliteRecordStore(engine).read(scope, source_id).payload
    assert isinstance(payload, CapturedSourceRecord)
    return payload


def _search(index: SqlitePassageIndex, scope: Scope, text: str) -> tuple[object, ...]:
    """Search the derived index for one term inside the test scope.

    Args:
        index: The derived passage index.
        scope: Owner and journey the search is authorised for.
        text: Query text.

    Returns:
        The matching passages, in the index's own order.
    """
    return index.search(scope, PassageQuery(text=text, limit=50))


def _paged_pdf(page_count: int) -> bytes:
    """Build an in-memory PDF with the requested number of blank pages.

    Args:
        page_count: Pages the document must hold.

    Returns:
        The PDF bytes. Blank pages carry no text, but the page ceiling is checked before extraction,
        so they are enough to exercise the parser's page bound.
    """
    writer = pypdf.PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=612, height=792)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_text_preview_is_editable_and_writes_nothing_before_confirmation(
    engine: Engine, scope: Scope
) -> None:
    """A text preview normalises once, returns the editable text and commits nothing."""
    harness = _harness(engine)
    preview = harness.service.preview_text(scope, _text_preview_request())
    assert preview.material is NotebookMaterial.TEXT
    assert preview.text == NORMALISED_NOTE_TEXT
    assert preview.content_hash == normalise_input_text(NOTE_TEXT).content_hash
    assert preview.pages == () and preview.page_count is None and preview.parser is None
    assert preview.captured_at is None
    assert _count(engine, RECORDS) == 0
    assert _count(engine, PASSAGES) == 0
    assert _search(harness.index, scope, "jitter") == ()

    receipt = harness.service.confirm(scope, _confirmation(preview))
    assert receipt.source_id == SOURCE_IDS[0]
    assert receipt.preview_id == preview.preview_id
    assert receipt.content_hash == preview.content_hash
    assert receipt.byte_count == len(NORMALISED_NOTE_TEXT.encode("utf-8"))
    stored = _stored_source(engine, scope, receipt.source_id)
    assert stored.text == NORMALISED_NOTE_TEXT


def test_pdf_preview_reuses_the_i1_gates_and_stores_the_confirmed_text(
    engine: Engine, scope: Scope
) -> None:
    """The fixture PDF is extracted behind the I1 gates and confirmed with retained locators."""
    harness = _harness(engine)
    preview = harness.service.preview_pdf(scope, _pdf_preview_request())
    assert isinstance(preview, NotebookPreview)
    assert preview.material is NotebookMaterial.PDF
    assert preview.text == PDF_TEXT
    assert [page.page_number for page in preview.pages] == [1, 2]
    assert preview.page_count == 2
    assert preview.parser
    assert preview.content_hash == normalise_input_text(PDF_TEXT).content_hash
    assert _count(engine, RECORDS) == 0
    assert _count(engine, PASSAGES) == 0

    receipt = harness.service.confirm(scope, _confirmation(preview))
    stored = _stored_source(engine, scope, receipt.source_id)
    assert stored.text == PDF_TEXT
    assert stored.snapshot.kind == NOTEBOOK_UPLOAD_KIND
    assert stored.lineage is not None
    assert stored.lineage.preview_content_hash == preview.content_hash
    assert stored.lineage.edited is False
    assert stored.lineage.page_locators_retained is True


@pytest.mark.parametrize(
    ("case", "preview_port", "content", "expected"),
    [
        ("unregistered", None, UNREGISTERED_PDF, PreviewRefusal.SCAN_UNAVAILABLE),
        ("oversize", None, OVERSIZE_PDF, PreviewRefusal.OVERSIZE),
        ("pages", "paged", None, PreviewRefusal.OVERSIZE),
        ("timeout", "slow", None, PreviewRefusal.TIMEOUT),
    ],
)
def test_a_refused_pdf_commits_no_source_and_no_passage(
    engine: Engine,
    scope: Scope,
    case: str,
    preview_port: str | None,
    content: bytes | None,
    expected: PreviewRefusal,
) -> None:
    """Every I1 PDF gate applies unchanged and a refusal writes nothing.

    Args:
        engine: This test's engine.
        scope: Owner and journey authorisation.
        case: Parametrised gate name, used only for the failure message.
        preview_port: `None` for the shipped scanner, `paged` for a page-bounded document whose
            digest is approved, `slow` for a scripted parse clock.
        content: Bytes to upload; `None` reads or generates the case's document.
        expected: Closed refusal kind the gate must report.
    """
    port: FixturePdfPreview | None
    payload: bytes
    if preview_port == "paged":
        payload = _paged_pdf(MAX_PDF_PAGES + 1)
        digest = hashlib.sha256(payload).hexdigest()
        port = FixturePdfPreview(scanner=FixturePdfScanner(approved_digests=[digest]))
    elif preview_port == "slow":
        payload = FIXTURE_PATH.read_bytes()
        readings = [0.0, 0.0, MAX_PARSE_SECONDS + 1.0, MAX_PARSE_SECONDS + 1.0]
        port = FixturePdfPreview(parser=PypdfTextParser(clock=_scripted_clock(readings)))
    else:
        payload = UNREGISTERED_PDF if content is None else content
        port = None
    harness = _harness(engine, preview=port)
    outcome = harness.service.preview_pdf(scope, _pdf_preview_request(content=payload))
    assert isinstance(outcome, PasteFallback), case
    assert outcome.reason is expected
    assert _count(engine, RECORDS) == 0
    assert _count(engine, PASSAGES) == 0


def test_url_preview_records_the_canonical_locator_and_capture_date(
    engine: Engine, scope: Scope
) -> None:
    """The fixture transport resolves the redirect and its capture date reaches the lineage."""
    harness = _harness(engine)
    preview = harness.service.preview_url(scope, _url_preview_request())
    assert isinstance(preview, NotebookPreview)
    assert preview.material is NotebookMaterial.URL
    assert preview.locator == FIXTURE_JOB_URL
    assert preview.text == FIXTURE_JOB_TEXT
    assert preview.captured_at == FIXTURE_FETCHED_AT
    assert _count(engine, RECORDS) == 0
    assert _count(engine, PASSAGES) == 0

    receipt = harness.service.confirm(scope, _confirmation(preview))
    stored = _stored_source(engine, scope, receipt.source_id)
    assert stored.text == FIXTURE_JOB_TEXT
    assert stored.snapshot.locator == FIXTURE_JOB_URL
    assert stored.lineage is not None
    assert stored.lineage.captured_at == FIXTURE_FETCHED_AT
    assert stored.lineage.page_locators_retained is False


def test_a_refused_url_offers_paste_and_commits_nothing(engine: Engine, scope: Scope) -> None:
    """A blocked fixture locator is the typed fallback and writes no source."""
    harness = _harness(engine)
    outcome = harness.service.preview_url(scope, _url_preview_request(BLOCKED_FIXTURE_URL))
    assert isinstance(outcome, PasteFallback)
    assert outcome.reason is AcquisitionRefusal.BLOCKED
    assert _count(engine, RECORDS) == 0
    assert _count(engine, PASSAGES) == 0


def test_confirmation_without_the_handle_or_with_a_changed_hash_is_refused(
    engine: Engine, scope: Scope
) -> None:
    """A confirmation binds to one preview and one content hash; a mismatch writes nothing."""
    harness = _harness(engine)
    preview = harness.service.preview_text(scope, _text_preview_request())

    with pytest.raises(ValidationFailure) as missing:
        NotebookConfirmation(
            preview_id="", content_hash=preview.content_hash, idempotency_key=CONFIRM_KEY
        )
    assert missing.value.details["field"] == "preview"

    unknown = NotebookConfirmation(
        preview_id=PREVIEW_HANDLES[1],
        content_hash=preview.content_hash,
        idempotency_key=CONFIRM_KEY,
    )
    with pytest.raises(NotFoundFailure):
        harness.service.confirm(scope, unknown)
    assert _count(engine, RECORDS) == 0 and _count(engine, PASSAGES) == 0

    changed = _confirmation(preview, content_hash="0" * 64)
    with pytest.raises(ValidationFailure) as mismatch:
        harness.service.confirm(scope, changed)
    assert mismatch.value.details["field"] == "content_hash"
    assert _count(engine, RECORDS) == 0 and _count(engine, PASSAGES) == 0

    foreign = NotebookConfirmation(
        preview_id=PREVIEW_HANDLES[2],
        content_hash=preview.content_hash,
        idempotency_key=CONFIRM_KEY,
    )
    with pytest.raises(ValidationFailure) as handle:
        admit_notebook_source(
            scope,
            preview,
            foreign,
            ingestion=harness.ingestion,
            index=harness.index,
        )
    assert handle.value.details["field"] == "preview"
    assert _count(engine, RECORDS) == 0 and _count(engine, PASSAGES) == 0

    receipt = harness.service.confirm(scope, _confirmation(preview))
    assert _stored_source(engine, scope, receipt.source_id).text == NORMALISED_NOTE_TEXT


def test_confirmed_preview_is_a_private_notebook_upload_with_its_lineage(
    engine: Engine, scope: Scope
) -> None:
    """The stored snapshot is private, fixed to the notebook kind, and names the preview."""
    harness = _harness(engine)
    preview = harness.service.preview_text(scope, _text_preview_request())
    receipt = harness.service.confirm(scope, _confirmation(preview))
    stored = _stored_source(engine, scope, receipt.source_id)

    assert receipt.visibility is SourceVisibility.JOURNEY_PRIVATE
    assert receipt.kind == NOTEBOOK_UPLOAD_KIND
    assert stored.snapshot.visibility is SourceVisibility.JOURNEY_PRIVATE
    assert stored.snapshot.access_state is SourceAccessState.AVAILABLE
    assert stored.snapshot.reuse_policy is SourceReusePolicy.PERMITTED
    assert stored.snapshot.kind == NOTEBOOK_UPLOAD_KIND
    assert receipt.lineage.preview_content_hash == preview.content_hash
    assert receipt.lineage.edited is False
    assert receipt.lineage.captured_at is None
    assert receipt.lineage.page_locators_retained is False
    assert receipt.index.source_count == 1
    assert receipt.index.current

    replay = harness.service.confirm(scope, _confirmation(preview, key=REPLAY_KEY))
    assert replay.source_id == receipt.source_id
    assert replay.replayed is True
    assert _count(engine, RECORDS) == 1
    # The replay rewrites nothing: the rebuild reports the one stored passage unchanged and the
    # same plan and stored digests as the first admission.
    assert replay.index.written == 0
    assert replay.index.unchanged == 1
    assert replay.index.expected_digest == receipt.index.expected_digest
    assert replay.index.stored_digest == receipt.index.stored_digest


def test_a_second_confirmation_under_another_key_is_refused(engine: Engine, scope: Scope) -> None:
    """One preview admits one notebook source; a different key writes nothing."""
    harness = _harness(engine)
    preview = harness.service.preview_text(scope, _text_preview_request())
    harness.service.confirm(scope, _confirmation(preview))
    before = _count(engine, RECORDS)
    with pytest.raises(ConflictFailure):
        harness.service.confirm(scope, _confirmation(preview, key=OTHER_KEY))
    assert _count(engine, RECORDS) == before
    assert _count(engine, PASSAGES) == 1


def test_passages_are_indexed_only_after_confirmation_and_only_from_the_source(
    engine: Engine, scope: Scope
) -> None:
    """No passage exists before the commit; afterwards every passage is a slice of the source."""
    harness = _harness(engine)
    preview = harness.service.preview_text(scope, _text_preview_request())
    assert _count(engine, PASSAGES) == 0
    assert harness.index.search(scope, PassageQuery(text="jitter")) == ()

    receipt = harness.service.confirm(scope, _confirmation(preview))
    stored = _stored_source(engine, scope, receipt.source_id)
    passages = harness.index.search(scope, PassageQuery(text="jitter"))
    assert len(passages) >= 1
    assert all(passage.source_id == receipt.source_id for passage in passages)
    for passage in passages:
        assert stored.text[passage.span_start : passage.span_end] == passage.text
    assert receipt.index.written == _count(engine, PASSAGES)
    assert receipt.index.current


def _ready_pack(span_id: str) -> LessonSourcePack:
    """Build one frozen ready pack that selects the private source through its passage.

    Args:
        span_id: Indexed passage the pack's covered facet cites.

    Returns:
        A `ready` pack whose coverage names the passage and whose selection is the private source.
    """
    return LessonSourcePack(
        id=PACK_ID,
        version=1,
        activity_id=ACTIVITY,
        objective_id=OBJECTIVE,
        objective_version=1,
        selected_snapshot_ids=(SOURCE_IDS[0],),
        coverage=CoverageReport(
            facets=(
                CoverageFacet(
                    facet="retry jitter",
                    status=CoverageState.COVERED,
                    passage_ids=(span_id,),
                ),
            )
        ),
        policy_version=notebook.PACK_SELECTION_POLICY_VERSION,
        status=LessonSourcePackStatus.READY,
    )


def _citation(pack: LessonSourcePack, span_id: str, claim_text: str) -> Citation:
    """Build one historical citation pinned to the pack version and the admitted snapshot.

    Args:
        pack: Pack version the citation was produced from.
        span_id: Indexed passage the claim rests on.
        claim_text: Claim the citation annotates.

    Returns:
        The citation, structurally validated against the pack in `citation_availability`.
    """
    return Citation(
        pack_id=pack.id,
        pack_version=pack.version,
        snapshot_id=SOURCE_IDS[0],
        span_id=span_id,
        claim_start=0,
        claim_end=len(claim_text),
        validation=CitationValidationState.VALIDATED,
    )


def _whole_span(source_id: str, text: str) -> SourceSpan:
    """Build one span covering the whole stored text of the admitted source.

    Args:
        source_id: Snapshot the span belongs to.
        text: Exact normalised stored text.

    Returns:
        The span whose excerpt is the whole text.
    """
    return SourceSpan.build(
        snapshot_id=source_id,
        normalised_text=text,
        start=0,
        end=len(text),
        index_state="indexed",
    )


def test_exclusion_removes_retrieval_and_keeps_the_citation_addressable(
    engine: Engine, scope: Scope
) -> None:
    """An excluded private source leaves future retrieval while its citation stays addressable."""
    harness = _harness(engine)
    receipt = harness.service.confirm(
        scope, _confirmation(harness.service.preview_text(scope, _text_preview_request()))
    )
    stored = _stored_source(engine, scope, receipt.source_id)
    searchable = harness.index.search(scope, PassageQuery(text="jitter"))
    assert len(searchable) == 1
    passage = searchable[0]
    pack = _ready_pack(passage.passage_id)
    claim_text = "A retry policy needs jitter."
    citation = _citation(pack, passage.passage_id, claim_text)

    included = notebook.retrieve_passages(
        scope,
        notebook.RetrievalRequest(query="jitter", pack=pack),
        index=harness.index,
        snapshots={receipt.source_id: stored.snapshot},
    )
    assert len(included.passages) == 1

    excluded = LearningNotebook(
        journey_id=JOURNEY,
        plan_id=PLAN,
        plan_version=1,
        excluded_snapshot_ids=(receipt.source_id,),
    )
    manifest = notebook.retrieve_passages(
        scope,
        notebook.RetrievalRequest(query="jitter", pack=pack, notebook=excluded),
        index=harness.index,
        snapshots={receipt.source_id: stored.snapshot},
    )
    assert manifest.passages == ()
    assert manifest.candidate_count == 0

    availability = notebook.citation_availability(
        citation,
        pack=pack,
        claim_text=claim_text,
        passages={passage.passage_id: _whole_span(receipt.source_id, stored.text)},
        snapshots={receipt.source_id: stored.snapshot},
        source_texts={receipt.source_id: stored.text},
        excluded_snapshot_ids=(receipt.source_id,),
    )
    assert availability.outcome is CitationValidationState.UNAVAILABLE
    assert availability.addressable is True


def test_deletion_leaves_no_retrieval_and_reports_the_citation_unavailable(
    engine: Engine, scope: Scope
) -> None:
    """Deleting the private record removes its passages and makes the citation unaddressable."""
    harness = _harness(engine)
    receipt = harness.service.confirm(
        scope, _confirmation(harness.service.preview_text(scope, _text_preview_request()))
    )
    stored = _stored_source(engine, scope, receipt.source_id)
    searchable = harness.index.search(scope, PassageQuery(text="jitter"))
    assert len(searchable) == 1
    passage = searchable[0]
    pack = _ready_pack(passage.passage_id)
    claim_text = "A retry policy needs jitter."
    citation = _citation(pack, passage.passage_id, claim_text)

    # No production deletion service exists at this milestone (I4.07 owns it), so the test deletes
    # the authoritative row exactly as that service will and proves the derived index follows.
    with engine.begin() as connection:
        connection.execute(delete(RECORDS).where(RECORDS.c.record_id == receipt.source_id))
    assert _count(engine, PASSAGES) == 0
    assert harness.index.search(scope, PassageQuery(text="jitter")) == ()
    with pytest.raises(NotFoundFailure):
        harness.store.read(scope, receipt.source_id)

    availability = notebook.citation_availability(
        citation,
        pack=pack,
        claim_text=claim_text,
        passages={passage.passage_id: _whole_span(receipt.source_id, stored.text)},
        snapshots={},
        source_texts={},
    )
    assert availability.outcome is CitationValidationState.UNAVAILABLE
    assert availability.addressable is False


class _UnusedResearch:
    """A `PackResearch` double that fails if a fully covered pack asks it for a search."""

    def research(self, request: notebook.PackResearchRequest, /) -> notebook.PackResearchResult:
        """Refuse to answer: the pack is covered by the learner's own source.

        Args:
            request: The public research request the preparation would have sent.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because a covered pack must not spend a research budget.
        """
        raise AssertionError("the pack is fully covered, so no research may run")


def test_private_text_never_reaches_public_records_packs_manifests_or_logs(
    engine: Engine, scope: Scope, caplog: pytest.LogCaptureFixture
) -> None:
    """The synthetic marker appears only in the private source, never in a public artefact."""
    caplog.set_level(logging.DEBUG)
    harness = _harness(engine)
    preview = harness.service.preview_text(scope, _text_preview_request())
    receipt = harness.service.confirm(scope, _confirmation(preview))
    stored = _stored_source(engine, scope, receipt.source_id)

    # A shared source in the same scope makes "never in a public source" a real comparison rather
    # than a statement about a table with one private row in it.
    public_text = "Public documentation: a retry policy uses exponential backoff."
    public_hash = normalise_input_text(public_text).content_hash
    public_record = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=PUBLIC_SOURCE,
            version=1,
            kind="documentation",
            title="Synthetic public retry documentation",
            locator="https://docs.example.test/retries",
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status="not_extracted",
            content_hash=public_hash,
            fetched_at=FIXED_TIME,
            applicability="Version-independent",
            visibility=SourceVisibility.SHARED,
        ),
        text=public_text,
    )
    harness.store.put(
        scope, PUBLIC_SOURCE, public_record, created_at=FIXED_TIME, expected_version=None
    )

    objective = LearningObjective(
        id=OBJECTIVE,
        target_id="skill:retry-policy",
        observable_action="Design a retry policy that survives synchronised failures",
        essential=True,
        evidence_criteria=("Explain retry jitter",),
        version=1,
    )
    preparation = prepare_source_pack(
        scope,
        notebook.PackPreparationRequest(
            plan_id=PLAN,
            plan_version=1,
            activity_id=ACTIVITY,
            objective=objective,
        ),
        library=SqliteNotebookLibrary(engine),
        index=harness.index,
        research=_UnusedResearch(),
        clock=_fixed_clock,
        new_pack_id=lambda: PACK_ID,
        new_run_id=lambda: INGEST_RUNS[0],
    )
    assert preparation.pack.status is LessonSourcePackStatus.READY
    assert receipt.source_id in preparation.pack.selected_snapshot_ids
    pack_json = preparation.pack.model_dump_json()

    with read_transaction(engine) as connection:
        records = (
            connection.execute(
                select(RECORDS.c.record_id, RECORDS.c.record_type, RECORDS.c.payload)
            )
            .mappings()
            .all()
        )
        events = connection.execute(select(EVENTS.c.payload)).mappings().all()
        runs = connection.execute(select(OPERATION_RUNS.c.operation, OPERATION_RUNS.c.status)).all()
        passages = (
            connection.execute(select(PASSAGES.c.source_id, PASSAGES.c.text)).mappings().all()
        )
        public_rows = (
            connection.execute(
                select(RECORDS.c.payload).where(RECORDS.c.record_id == PUBLIC_SOURCE)
            )
            .scalars()
            .all()
        )

    marked_records = [
        row for row in records if SECRET_MARKER in json.dumps(row["payload"], sort_keys=True)
    ]
    assert len(marked_records) == 1
    assert marked_records[0]["record_id"] == receipt.source_id
    assert marked_records[0]["record_type"] == RecordType.SOURCE.value
    assert SECRET_MARKER not in json.dumps(public_rows, sort_keys=True)
    assert SECRET_MARKER not in pack_json
    assert all(SECRET_MARKER not in json.dumps(row["payload"]) for row in events)
    assert all(SECRET_MARKER not in f"{operation} {status}" for operation, status in runs)
    # The index necessarily holds the private slices; they belong to the private source and are
    # never a public artefact.
    assert passages
    assert all(
        SECRET_MARKER not in row["text"] or row["source_id"] == receipt.source_id
        for row in passages
    )

    manifest_entry = SourceManifestEntry(
        snapshot_id=receipt.source_id,
        version=receipt.version,
        title=receipt.title,
        locator=receipt.locator,
        fetched_at=stored.snapshot.fetched_at,
        access_state=stored.snapshot.access_state,
        reuse_policy=stored.snapshot.reuse_policy,
        review=SourceEvaluationDecision.ACCEPTED,
        pack_ids=(PACK_ID,),
        objective_ids=(OBJECTIVE,),
    )
    assert SECRET_MARKER not in manifest_entry.model_dump_json()
    assert SECRET_MARKER not in caplog.text
