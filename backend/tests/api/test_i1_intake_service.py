"""I1.17 acceptance tests for the scoped intake composition.

The card binds the intake operations and the replaceable fixture adapters to one application service
shared by the later routes (`I1.19`) and this harness. Each test proves one part of that contract
against a real migrated SQLite file and the frozen fixture adapters:

* the instance registry is the internal catalogue plus `ingest_source`, `acquire_source_url` and
  `preview_source_pdf`, and `describe_contracts` still answers;
* a pasted text is stored once, a replay reuses the snapshot, and every port call receives the
  request scope after the journey guard has proved it;
* a blocked, unknown, unsafe or oversize fixture URL is a typed `PasteFallback` that writes nothing
  and carries no locator, while the same submission's descriptive fields still store through paste;
* a foreign and an unknown journey produce the identical `NOT_FOUND` for every operation;
* a preview is non-authoritative: it mints no identifier, writes no record, receipt, run or journal
  row, and a refusal carries no document text, path or scanner detail and logs nothing;
* a confirmation stores the text the learner confirmed, normalised once, with derived lineage — the
  preview's hash, page count and parser plus page locators only while they still reconstruct an
  unedited text; an edited text keeps its own bytes and drops every stale locator;
* the derived lineage is stored beside the snapshot, so a reload returns the preview hash, edited
  flag, capture date and retained-locator answer, a conflicting confirmation writes nothing, and a
  row written before lineage existed still decodes with no lineage;
* no write transaction is held while a parser runs.

Every fixture is synthetic: the database is a copy of the migrated template from
`tests/conftest.py`, the URL fixtures come from the committed `.test` table, and the PDF is the
committed synthetic preview fixture. Nothing here opens a socket, calls a provider or touches a
real CV: the suite's autouse network guard stays in force.
"""

from __future__ import annotations

import hashlib
import inspect
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

import pytest
import sqlalchemy as sa
from pydantic import ValidationError
from sqlalchemy import Engine, Table, func, select

from roleward.adapters.pdf_preview import FixturePdfPreview
from roleward.adapters.persistence.sqlite.commit import SqliteCommitter
from roleward.adapters.persistence.sqlite.engine import create_sqlite_engine
from roleward.adapters.persistence.sqlite.metadata import (
    EVENTS,
    IDEMPOTENCY_KEYS,
    JOURNEYS,
    OPERATION_RUNS,
    OWNERS,
    RECORDS,
)
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
    write_transaction,
)
from roleward.adapters.source_fixtures import (
    BLOCKED_FIXTURE_URL,
    FIXTURE_JOB_TEXT,
    FIXTURE_JOB_URL,
    OVERSIZE_FIXTURE_URL,
    PRIVATE_REDIRECT_URL,
    REDIRECTED_FIXTURE_URL,
    UNSAFE_REDIRECT_URL,
    FixtureSourceAcquisition,
)
from roleward.api.intake import (
    ACQUIRE_SOURCE_URL,
    PREVIEW_SOURCE_PDF,
    IntakeService,
    PasteFallback,
    PdfUpload,
    PreviewPage,
    PreviewProvenance,
    SavedSource,
    SourcePreview,
    SourcePreviewResult,
    TextSubmission,
    UrlSubmission,
    build_intake_service,
)
from roleward.engine.contracts.base import CONTRACT_SCHEMA_VERSION, StrictModel
from roleward.engine.contracts.enums import ErrorCode, OperationStatus
from roleward.engine.contracts.ids import JourneyId, PersistedId
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import (
    CapturedPreviewLineage,
    SourceAccessState,
    SourceReusePolicy,
    SourceSnapshot,
    SourceVisibility,
)
from roleward.engine.ports.pdf_preview import (
    PDF_MEDIA_TYPE,
    SCAN_UNAVAILABLE_MESSAGE,
    ParsedPdf,
    PdfPreview,
    PreviewedDocument,
    PreviewRefusal,
)
from roleward.engine.ports.source_acquisition import (
    AcquisitionRefusal,
    FetchedSource,
    SourceAcquisition,
)
from roleward.engine.ports.store import (
    NOT_FOUND_MESSAGE,
    CapturedSourceCommitter,
    CapturedSourceRecord,
    CommittedSource,
    JourneyRecord,
    RecordStore,
    RecordType,
    SourceCommitRequest,
    StoredRecord,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ConflictFailure, ErrorDetailValue, NotFoundFailure
from roleward.engine.runtime.facade import OperationFacade, OperationOptions
from roleward.engine.runtime.ingestion import (
    INGEST_SOURCE_OPERATION,
    INITIAL_EXTRACTION_STATUS,
    SourceIngestionService,
)
from roleward.engine.runtime.input_text import normalise_input_text
from roleward.engine.runtime.operation_registry import (
    DELETE_SOURCE,
    DESCRIBE_CONTRACTS,
    INTERNAL_OPERATIONS,
)

#: Two synthetic principals; neither may see the other's rows.
OWNER_A: Final[str] = "owner-a"
OWNER_B: Final[str] = "owner-b"

#: Journey-scoped fixtures, each a D-04 prefix plus a lowercase UUIDv7.
JOURNEY_A: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000001"
JOURNEY_B: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000002"
UNKNOWN_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000ff"

#: Snapshot identifiers the deterministic source mints, in call order.
SOURCE_A: Final[str] = "source:0190f3a0-0000-7000-8000-000000000101"
SOURCE_B: Final[str] = "source:0190f3a0-0000-7000-8000-000000000102"
SOURCE_IDS: Final[tuple[str, ...]] = (SOURCE_A, SOURCE_B)

#: Operation-run identifiers the ingestion service mints for commit receipts, in call order.
INGEST_RUNS: Final[tuple[str, ...]] = (
    "run:0190f3a0-0000-7000-8000-000000000201",
    "run:0190f3a0-0000-7000-8000-000000000202",
    "run:0190f3a0-0000-7000-8000-000000000203",
    "run:0190f3a0-0000-7000-8000-000000000204",
)

#: Operation-run identifiers the facade mints, one per executed operation, in call order.
FACADE_RUN_A: Final[str] = "run:0190f3a0-0000-7000-8000-000000000301"
FACADE_RUN_B: Final[str] = "run:0190f3a0-0000-7000-8000-000000000302"
FACADE_RUN_C: Final[str] = "run:0190f3a0-0000-7000-8000-000000000303"
FACADE_RUNS: Final[tuple[str, ...]] = (
    FACADE_RUN_A,
    FACADE_RUN_B,
    FACADE_RUN_C,
    "run:0190f3a0-0000-7000-8000-000000000304",
    "run:0190f3a0-0000-7000-8000-000000000305",
    "run:0190f3a0-0000-7000-8000-000000000306",
    "run:0190f3a0-0000-7000-8000-000000000307",
    "run:0190f3a0-0000-7000-8000-000000000308",
    "run:0190f3a0-0000-7000-8000-000000000309",
    "run:0190f3a0-0000-7000-8000-000000000310",
)

#: Run identifier the probe facade mints when it serves `describe_contracts` over the internal set.
PROBE_RUN: Final[str] = "run:0190f3a0-0000-7000-8000-000000000401"

#: One fixed commit instant: no test reads the wall clock, so a rerun cannot change a hash.
COMMIT_TIME = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)

#: Synthetic job text with two CRLF terminators, so normalisation is visible in the stored bytes.
CRLF_JOB_TEXT: Final[str] = "Design reliable APIs.\r\nShip it \U0001f980 today.\r\nDone."

#: The text CRLF_JOB_TEXT is stored as: two CRLF terminators become two LF terminators.
LF_JOB_TEXT: Final[str] = "Design reliable APIs.\nShip it \U0001f980 today.\nDone."

#: A second synthetic text, used to prove an earlier snapshot survives a refused URL.
EARLIER_JOB_TEXT: Final[str] = "Synthetic advert: earlier draft.\nMust have: reliable APIs.\n"

#: The text the learner pastes after a refused URL, with the draft's descriptive fields intact.
PASTED_JOB_TEXT: Final[str] = "Synthetic advert: pasted copy.\nMust have: reliable APIs.\n"

#: Private paste locator a route supplies when there is no URL to record.
PASTE_LOCATOR: Final[str] = "paste:synthetic-job-description"

#: Replay keys, each inside the documented 8..128 character URL-safe set.
JOB_KEY: Final[str] = "synthetic-job.1"
EARLIER_KEY: Final[str] = "synthetic-job.0"
URL_KEY: Final[str] = "synthetic-job.url.1"
CONFIRM_KEY: Final[str] = "synthetic-preview.1"
INVENTED_KEY: Final[str] = "synthetic-preview.2"

#: The committed synthetic PDF fixture, resolved from this file rather than a working directory.
FIXTURE_PATH: Final[Path] = Path(__file__).resolve().parents[1] / "fixtures" / "i1_preview.pdf"

#: Page text of the approved fixture, one line per page, as the preview must extract it.
PAGE_TEXTS: Final[tuple[str, ...]] = (
    "Synthetic candidate summary: fixture data only.",
    "Synthetic experience: three years of made-up platform work.",
)

#: The preview text: the page texts joined with one LF each, as `PreviewedDocument` builds it.
EXPECTED_TEXT: Final[str] = "\n".join(PAGE_TEXTS)

#: A PDF-shaped payload whose digest is not registered, so the fail-closed scanner refuses it.
UNREGISTERED_PDF: Final[bytes] = (
    b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"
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


class _RecordingStore:
    """`RecordStore` decorator that logs every call and the scope it received.

    The service's promise is that one authenticated scope reaches every port unchanged and that the
    journey guard runs before an adapter or a parser. Recording the call name and scope is what
    makes both observable.

    Attributes:
        calls: Every call, as its method name and the scope argument, in call order.
    """

    def __init__(self, inner: RecordStore, log: list[str]) -> None:
        """Bind the decorator to one store and one shared event log.

        Args:
            inner: Store that performs the work.
            log: Shared log every double appends its method name to.
        """
        self._inner = inner
        self._log = log
        self.calls: list[tuple[str, Scope]] = []

    def read(
        self, scope: Scope, record_id: PersistedId, version: int | None = None
    ) -> StoredRecord[StrictModel]:
        """Record and delegate one scoped read.

        Args:
            scope: Authorisation scope the caller passed.
            record_id: Record to read.
            version: Exact version to read, or `None` for the current one.

        Returns:
            The stored record.
        """
        self._log.append("read")
        self.calls.append(("read", scope))
        return self._inner.read(scope, record_id, version)

    def list(self, scope: Scope, record_type: RecordType) -> tuple[StoredRecord[StrictModel], ...]:
        """Record and delegate one scoped list.

        Args:
            scope: Authorisation scope the caller passed.
            record_type: Type to list.

        Returns:
            The current versions of that type inside the scope.
        """
        self._log.append("list")
        self.calls.append(("list", scope))
        return self._inner.list(scope, record_type)

    def put(
        self,
        scope: Scope,
        record_id: PersistedId,
        payload: StrictModel,
        *,
        created_at: datetime,
        expected_version: int | None,
    ) -> int:
        """Record and delegate one scoped put.

        Args:
            scope: Authorisation scope the caller passed.
            record_id: Record to create or supersede.
            payload: Validated contract model to store.
            created_at: Commit timestamp.
            expected_version: Version the caller last read, or `None` for a create.

        Returns:
            The new record version.
        """
        self._log.append("put")
        self.calls.append(("put", scope))
        return self._inner.put(
            scope,
            record_id,
            payload,
            created_at=created_at,
            expected_version=expected_version,
        )

    def read_journey(self, scope: Scope, journey_id: JourneyId) -> JourneyRecord:
        """Record and delegate one scoped journey read.

        Args:
            scope: Authorisation scope the caller passed.
            journey_id: Journey to read.

        Returns:
            The typed journey projection row.
        """
        self._log.append("read_journey")
        self.calls.append(("read_journey", scope))
        return self._inner.read_journey(scope, journey_id)

    def list_journeys(self, scope: Scope) -> tuple[JourneyRecord, ...]:
        """Record and delegate one scoped journey list.

        Args:
            scope: Authorisation scope the caller passed.

        Returns:
            The journeys visible in that scope.
        """
        self._log.append("list_journeys")
        self.calls.append(("list_journeys", scope))
        return self._inner.list_journeys(scope)


class _RecordingCommitter:
    """`CapturedSourceCommitter` decorator that logs the scope of every commit-path call.

    Attributes:
        calls: Every call, as its method name and the scope argument, in call order.
    """

    def __init__(self, inner: CapturedSourceCommitter, log: list[str]) -> None:
        """Bind the decorator to one committer and one shared event log.

        Args:
            inner: Committer that performs the work.
            log: Shared log every double appends its method name to.
        """
        self._inner = inner
        self._log = log
        self.calls: list[tuple[str, Scope]] = []

    def stored_source_commit(
        self, scope: Scope, operation: str, idempotency_key: str
    ) -> CommittedSource | None:
        """Record and delegate one receipt lookup.

        Args:
            scope: Authorisation scope the caller passed.
            operation: Operation name the key belongs to.
            idempotency_key: Replay key to look up.

        Returns:
            The stored commit, or `None` when this key committed nothing in the scope.
        """
        self._log.append("stored_source_commit")
        self.calls.append(("stored_source_commit", scope))
        return self._inner.stored_source_commit(scope, operation, idempotency_key)

    def commit_source(self, scope: Scope, request: SourceCommitRequest) -> CommittedSource:
        """Record and delegate one snapshot commit.

        Args:
            scope: Authorisation scope the caller passed.
            request: Prepared commit request.

        Returns:
            The committed or replayed snapshot.
        """
        self._log.append("commit_source")
        self.calls.append(("commit_source", scope))
        return self._inner.commit_source(scope, request)


class _RecordingAcquisition:
    """`SourceAcquisition` decorator that logs when a fetch ran.

    The port takes no scope, so the journey guard is the scope evidence for this step; the log is
    what proves the guard ran first.
    """

    def __init__(self, inner: SourceAcquisition, log: list[str]) -> None:
        """Bind the decorator to one acquisition port and one shared event log.

        Args:
            inner: Adapter that performs the fetch.
            log: Shared log every double appends its method name to.
        """
        self._inner = inner
        self._log = log

    def fetch(self, locator: str) -> FetchedSource:
        """Log and delegate one fetch.

        Args:
            locator: Locator to resolve.

        Returns:
            The fetched text with its canonical locator and capture date.
        """
        self._log.append("acquire")
        return self._inner.fetch(locator)


class _RecordingPreview:
    """`PdfPreview` decorator that logs when a preview ran."""

    def __init__(self, inner: PdfPreview, log: list[str]) -> None:
        """Bind the decorator to one preview port and one shared event log.

        Args:
            inner: Adapter that performs the preview.
            log: Shared log every double appends its method name to.
        """
        self._inner = inner
        self._log = log

    def preview(self, content: bytes, *, declared_media_type: str) -> PreviewedDocument:
        """Log and delegate one preview.

        Args:
            content: Uploaded bytes.
            declared_media_type: Media type the client declared.

        Returns:
            The editable preview document.
        """
        self._log.append("preview")
        return self._inner.preview(content, declared_media_type=declared_media_type)


class _WriteProbePreview:
    """Preview double that proves no write transaction is open while the parser runs.

    Parsing happens inside `preview`, so the probe takes the database's write lock on a second
    connection with a zero busy timeout before delegating. If the service held a write transaction
    across the parser call, `BEGIN IMMEDIATE` would fail immediately with "database is locked".

    Attributes:
        probes: How many times the write lock was taken.
    """

    def __init__(self, inner: PdfPreview, database_path: Path) -> None:
        """Bind the probe to one preview port and one database file.

        Args:
            inner: Adapter whose parse the probe surrounds.
            database_path: SQLite file the write lock is taken on.
        """
        self._inner = inner
        self._database_path = database_path
        self.probes = 0

    def preview(self, content: bytes, *, declared_media_type: str) -> PreviewedDocument:
        """Take the write lock, release it, then delegate the preview.

        Args:
            content: Uploaded bytes.
            declared_media_type: Media type the client declared.

        Returns:
            The editable preview document.

        Raises:
            sqlite3.OperationalError: If another write transaction is open, which is what the test
                is watching for.
        """
        self.probes += 1
        connection = sqlite3.connect(self._database_path, timeout=0, isolation_level=None)
        try:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("ROLLBACK")
        finally:
            connection.close()
        return self._inner.preview(content, declared_media_type=declared_media_type)


class _RefusingParser:
    """Parser double that fails the test if a gate let an upload through to it."""

    def parse(self, content: bytes) -> ParsedPdf:
        """Refuse to parse anything.

        Args:
            content: Bytes a gate should already have refused.

        Raises:
            AssertionError: Always, so an unexpected parser call fails the test loudly.
        """
        raise AssertionError(f"a refused upload must not reach the parser ({len(content)} bytes)")


@dataclass(slots=True)
class _Harness:
    """The composed service plus the doubles that make its scope and ordering observable.

    Attributes:
        service: The service under test.
        ingestion: The engine service the test also reads back through.
        store: Recording store the guard and the ingestion service share.
        committer: Recording commit boundary.
        facade_runs: Identifier source the facade mints run identifiers from.
        log: Shared event log the port doubles append to.
    """

    service: IntakeService
    ingestion: SourceIngestionService
    store: _RecordingStore
    committer: _RecordingCommitter
    facade_runs: _SequenceIds
    log: list[str]


def _scope(owner_id: str, journey_id: str | None) -> Scope:
    """Build one authorisation scope.

    Args:
        owner_id: Authenticated owner.
        journey_id: Journey the operation is bound to, or `None` for an owner-scoped operation.

    Returns:
        The immutable scope, always stating the journey explicitly.
    """
    return Scope(owner_id=owner_id, journey_id=journey_id)


def _fixed_clock() -> datetime:
    """Return the one instant every fixture records.

    Returns:
        The fixed UTC commit instant.
    """
    return COMMIT_TIME


def _harness(
    engine: Engine,
    *,
    acquisition: SourceAcquisition | None = None,
    preview: PdfPreview | None = None,
    log: list[str] | None = None,
) -> _Harness:
    """Compose the intake service the way the application and a route caller both will.

    Args:
        engine: This test's engine.
        acquisition: URL acquisition port to inject; `None` uses the frozen fixture adapter.
        preview: PDF preview port to inject; `None` uses the frozen fixture adapter.
        log: Shared event log a port double appends to; `None` starts an empty one.

    Returns:
        The service with its recording collaborators.
    """
    log = [] if log is None else log
    store = _RecordingStore(SqliteRecordStore(engine), log)
    committer = _RecordingCommitter(SqliteCommitter(engine), log)
    ingestion = SourceIngestionService(
        store=store,
        committer=committer,
        new_source_id=_SequenceIds(SOURCE_IDS),
        new_run_id=_SequenceIds(INGEST_RUNS),
        clock=_fixed_clock,
    )
    facade_runs = _SequenceIds(FACADE_RUNS)
    service = build_intake_service(
        store=store,
        ingestion=ingestion,
        new_run_id=facade_runs,
        acquisition=acquisition,
        preview=preview,
    )
    return _Harness(
        service=service,
        ingestion=ingestion,
        store=store,
        committer=committer,
        facade_runs=facade_runs,
        log=log,
    )


def _submission(
    *,
    text: str = CRLF_JOB_TEXT,
    key: str = JOB_KEY,
    preview: PreviewProvenance | None = None,
) -> TextSubmission:
    """Build one validated private text submission from synthetic text.

    Args:
        text: Text exactly as submitted.
        key: Replay key.
        preview: Preview provenance for a confirmation, or `None` for a paste.

    Returns:
        The submission.
    """
    return TextSubmission(
        idempotency_key=key,
        kind="job_text",
        text=text,
        title="Synthetic platform role",
        locator=PASTE_LOCATOR,
        applicability="Version-independent",
        preview=preview,
    )


def _url_submission(url: str = FIXTURE_JOB_URL, *, key: str = URL_KEY) -> UrlSubmission:
    """Build one URL submission with the descriptive fields a draft form would hold.

    Args:
        url: Locator to resolve.
        key: Replay key the resolved text will be stored under.

    Returns:
        The submission.
    """
    return UrlSubmission(
        idempotency_key=key,
        kind="job_text",
        url=url,
        title="Synthetic platform role",
        applicability="Version-independent",
    )


def _upload(*, content: bytes | None = None, media_type: str = PDF_MEDIA_TYPE) -> PdfUpload:
    """Build one PDF upload from the committed synthetic fixture.

    Args:
        content: Bytes to upload; `None` reads the committed fixture.
        media_type: Media type the client declares.

    Returns:
        The upload.
    """
    payload = FIXTURE_PATH.read_bytes() if content is None else content
    return PdfUpload(content=payload, declared_media_type=media_type)


def _reloaded_ingestion(engine: Engine) -> SourceIngestionService:
    """Build a second ingestion service over the same database, as a reload would.

    Args:
        engine: This test's engine.

    Returns:
        A fresh service. Its identifier sources fail if a read tries to mint anything, which is
        what proves a reload only decodes the stored document.
    """
    return SourceIngestionService(
        store=SqliteRecordStore(engine),
        committer=SqliteCommitter(engine),
        new_source_id=_SequenceIds(()),
        new_run_id=_SequenceIds(()),
        clock=_fixed_clock,
    )


def _preview_document(service: IntakeService, scope: Scope) -> SourcePreviewResult:
    """Preview the committed fixture and return the typed document, failing on a refusal.

    Args:
        service: Service under test.
        scope: Authenticated scope.

    Returns:
        The non-authoritative preview document.
    """
    outcome = service.preview_pdf(scope, _upload())
    assert isinstance(outcome, SourcePreview)
    return outcome.document


def _provenance(preview: SourcePreviewResult) -> PreviewProvenance:
    """Echo one preview's provenance the way a confirmation carries it.

    Args:
        preview: Preview document a client received.

    Returns:
        The provenance a confirmation sends back with its text.
    """
    return PreviewProvenance(
        content_hash=preview.content_hash,
        page_count=preview.page_count,
        parser=preview.parser,
        pages=preview.pages,
    )


def _empty_provenance() -> PreviewProvenance:
    """Build a provenance value for the paste-rejects-lineage guard.

    Returns:
        Provenance carrying only the fields the model requires.
    """
    return PreviewProvenance(
        content_hash="0" * 64,
        page_count=1,
        parser="pypdf 7.2.0",
        pages=(PreviewPage(page_number=1, start=0, end=1),),
    )


def _seed_owner(engine: Engine, owner_id: str) -> None:
    """Insert one owner row, the foreign-key anchor every scoped row needs.

    Args:
        engine: This test's engine.
        owner_id: Principal to insert.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(OWNERS).values(owner_id=owner_id, created_at=COMMIT_TIME.isoformat())
        )


def _seed_journey(engine: Engine, owner_id: str, journey_id: str) -> None:
    """Insert one journey row so a journey-bound scope names a real journey of that owner.

    Args:
        engine: This test's engine.
        owner_id: Owner the journey belongs to.
        journey_id: Journey identifier.
    """
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(JOURNEYS).values(
                journey_id=journey_id,
                owner_id=owner_id,
                mode="interview_sprint",
                status="active",
                title="Synthetic backend sprint",
                target_date=None,
                hours_per_week=10,
                capacity_minutes=[600, 300],
                updated_at=COMMIT_TIME.isoformat(),
                version=1,
            )
        )


def _row_count(engine: Engine, table: Table) -> int:
    """Count the rows of one table.

    Args:
        engine: This test's engine.
        table: Table to count.

    Returns:
        The number of stored rows.
    """
    with read_transaction(engine) as connection:
        return int(connection.execute(select(func.count()).select_from(table)).scalar_one())


def _counts(engine: Engine) -> tuple[int, int, int, int]:
    """Count the tables a refused or preview operation must leave untouched.

    Args:
        engine: This test's engine.

    Returns:
        Record, idempotency-key, operation-run and journal row counts.
    """
    return (
        _row_count(engine, RECORDS),
        _row_count(engine, IDEMPOTENCY_KEYS),
        _row_count(engine, OPERATION_RUNS),
        _row_count(engine, EVENTS),
    )


def _record_scope(engine: Engine, record_id: str) -> tuple[str, str | None]:
    """Return the owner and journey columns one stored record was written with.

    Args:
        engine: This test's engine.
        record_id: Record identifier to inspect.

    Returns:
        The `owner_id` and `journey_id` columns; the journey is `None` for an owner-scoped row.
    """
    with read_transaction(engine) as connection:
        row = connection.execute(
            select(RECORDS.c.owner_id, RECORDS.c.journey_id).where(RECORDS.c.record_id == record_id)
        ).one()
        return (str(row[0]), None if row[1] is None else str(row[1]))


def _failure_shape(
    failure: NotFoundFailure,
) -> tuple[str, str, dict[str, ErrorDetailValue], bool]:
    """Reduce one failure to the values an observer could compare.

    Args:
        failure: Failure to reduce.

    Returns:
        Code, message, details and retryability: everything a caller can observe about it.
    """
    return (str(failure.code), str(failure), dict(failure.details), failure.retryable)


#: What a foreign and an unknown journey must both look like, exactly as D-06 states it.
NOT_FOUND_SHAPE: Final[tuple[str, str, dict[str, ErrorDetailValue], bool]] = (
    str(ErrorCode.NOT_FOUND),
    NOT_FOUND_MESSAGE,
    {},
    False,
)


def test_the_registry_extends_the_internal_catalogue_and_keeps_the_probe(engine: Engine) -> None:
    """The instance registry adds the four intake operations without replacing the I0 probe.

    `delete_source` is one of them because it removes the same stored source the intake routes
    create, so it reaches the same transactional deletion seam rather than a second one (B5.04).
    """
    harness = _harness(engine)

    assert harness.service.operation_names() == (
        DESCRIBE_CONTRACTS,
        INGEST_SOURCE_OPERATION,
        ACQUIRE_SOURCE_URL,
        PREVIEW_SOURCE_PDF,
        DELETE_SOURCE,
    )
    assert INTERNAL_OPERATIONS.names() == (DESCRIBE_CONTRACTS,)

    probe = OperationFacade(
        new_run_id=_SequenceIds((PROBE_RUN,)), registry=INTERNAL_OPERATIONS
    ).execute(DESCRIBE_CONTRACTS, _scope(OWNER_A, None), {}, OperationOptions())

    assert probe.result is not None
    assert probe.result["contract_schema_version"] == CONTRACT_SCHEMA_VERSION
    assert probe.result["exported_models"]
    assert probe.run_id == PROBE_RUN


def test_a_pasted_text_is_stored_once_and_a_replay_reuses_the_snapshot(engine: Engine) -> None:
    """One paste commits one immutable, journey-private snapshot; a replay returns the same one."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    submission = _submission()

    first = harness.service.save_text(scope, submission)
    second = harness.service.save_text(scope, submission)

    expected_hash = hashlib.sha256(LF_JOB_TEXT.encode("utf-8")).hexdigest()
    assert first.document.source_id == SOURCE_A
    assert first.document.source_id.startswith("source:")
    assert first.document.version == 1
    assert first.document.kind == "job_text"
    assert first.document.title == "Synthetic platform role"
    assert first.document.locator == PASTE_LOCATOR
    assert first.document.applicability == "Version-independent"
    assert first.document.content_hash == expected_hash
    assert first.document.byte_count == len(LF_JOB_TEXT.encode("utf-8"))
    assert first.document.created_at == COMMIT_TIME
    assert first.document.replayed is False
    assert first.document.lineage is None
    assert first.envelope.operation == INGEST_SOURCE_OPERATION
    assert first.envelope.status is OperationStatus.COMPLETE
    assert first.envelope.run_id == FACADE_RUN_A

    assert second.document.source_id == SOURCE_A
    assert second.document.content_hash == expected_hash
    assert second.document.created_at == COMMIT_TIME
    assert second.document.replayed is True
    assert second.envelope.run_id == FACADE_RUN_B
    assert _row_count(engine, RECORDS) == 1
    assert _record_scope(engine, SOURCE_A) == (OWNER_A, JOURNEY_A)

    stored = harness.ingestion.read_source(scope, SOURCE_A)
    assert stored.text == LF_JOB_TEXT
    assert stored.snapshot.visibility is SourceVisibility.JOURNEY_PRIVATE
    assert stored.captured.text.byte_length == len(LF_JOB_TEXT.encode("utf-8"))

    with pytest.raises(NotFoundFailure) as foreign_owner:
        harness.ingestion.read_source(_scope(OWNER_B, None), SOURCE_A)
    with pytest.raises(NotFoundFailure) as foreign_journey:
        harness.ingestion.read_source(_scope(OWNER_A, JOURNEY_B), SOURCE_A)
    assert _failure_shape(foreign_owner.value) == _failure_shape(foreign_journey.value)
    assert _failure_shape(foreign_owner.value) == NOT_FOUND_SHAPE


def test_the_service_takes_the_scope_first_and_no_payload_can_name_one(engine: Engine) -> None:
    """Scope is the first argument of every method and no payload model can name one."""
    for method in (
        IntakeService.save_text,
        IntakeService.save_confirmed_preview,
        IntakeService.preview_pdf,
        IntakeService.save_url,
    ):
        parameters = tuple(inspect.signature(method).parameters)
        assert parameters[:2] == ("self", "scope")
        assert not {"owner_id", "journey_id", "owner", "journey"} & set(parameters)

    for model, payload in (
        (TextSubmission, _submission().model_dump()),
        (UrlSubmission, _url_submission().model_dump()),
        (PdfUpload, _upload().model_dump()),
    ):
        assert not {"owner_id", "journey_id"} & set(model.model_fields)
        with pytest.raises(ValidationError):
            model.model_validate({**payload, "owner_id": OWNER_B})
        with pytest.raises(ValidationError):
            model.model_validate({**payload, "journey_id": JOURNEY_B})


def test_a_blocked_url_returns_paste_fallback_and_keeps_the_draft(engine: Engine) -> None:
    """A blocked URL offers paste, writes nothing and keeps the snapshot and draft fields."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    earlier = harness.service.save_text(scope, _submission(text=EARLIER_JOB_TEXT, key=EARLIER_KEY))
    counts = _counts(engine)
    draft = _url_submission(BLOCKED_FIXTURE_URL)

    outcome = harness.service.save_url(scope, draft)

    assert isinstance(outcome, PasteFallback)
    assert outcome.reason is AcquisitionRefusal.BLOCKED
    assert outcome.code is ErrorCode.SOURCE_UNAVAILABLE
    assert outcome.retryable is False
    assert outcome.fallback == "paste"
    rendered = f"{outcome.message} {outcome!r}"
    assert BLOCKED_FIXTURE_URL not in rendered
    assert "members-only" not in rendered
    assert FIXTURE_JOB_TEXT not in rendered
    assert _counts(engine) == counts

    restored = harness.ingestion.read_source(scope, earlier.document.source_id)
    assert restored.text == EARLIER_JOB_TEXT

    pasted = harness.service.save_text(
        scope,
        TextSubmission(
            idempotency_key=draft.idempotency_key,
            kind=draft.kind,
            text=PASTED_JOB_TEXT,
            title=draft.title,
            locator=PASTE_LOCATOR,
            applicability=draft.applicability,
            publisher=draft.publisher,
        ),
    )
    assert pasted.document.kind == draft.kind
    assert pasted.document.title == draft.title
    assert pasted.document.applicability == draft.applicability
    assert pasted.document.content_hash == normalise_input_text(PASTED_JOB_TEXT).content_hash


@pytest.mark.parametrize(
    ("locator", "refusal", "code"),
    (
        (
            "https://roles.example.test/postings/not-frozen",
            AcquisitionRefusal.UNKNOWN_LOCATOR,
            ErrorCode.NOT_FOUND,
        ),
        (BLOCKED_FIXTURE_URL, AcquisitionRefusal.BLOCKED, ErrorCode.SOURCE_UNAVAILABLE),
        (
            PRIVATE_REDIRECT_URL,
            AcquisitionRefusal.UNSAFE_DESTINATION,
            ErrorCode.POLICY_REJECTED,
        ),
        (UNSAFE_REDIRECT_URL, AcquisitionRefusal.UNSAFE_DESTINATION, ErrorCode.POLICY_REJECTED),
        (OVERSIZE_FIXTURE_URL, AcquisitionRefusal.OVERSIZE, ErrorCode.INVALID_DOCUMENT),
    ),
)
def test_a_refused_locator_is_a_typed_fallback_that_writes_nothing(
    engine: Engine, locator: str, refusal: AcquisitionRefusal, code: ErrorCode
) -> None:
    """Every refusal kind maps to its D-06 code, carries no locator and writes no row."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    counts = _counts(engine)

    outcome = harness.service.save_url(_scope(OWNER_A, JOURNEY_A), _url_submission(locator))

    assert isinstance(outcome, PasteFallback)
    assert outcome.reason is refusal
    assert outcome.code is code
    assert outcome.retryable is False
    assert locator not in outcome.message
    assert "roles.example.test" not in outcome.message
    assert _counts(engine) == counts
    assert harness.facade_runs.calls == 1


def test_a_foreign_or_unknown_journey_is_the_identical_not_found(engine: Engine) -> None:
    """Every intake operation answers a foreign journey exactly as it answers an unknown one."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    harness = _harness(engine)
    preview = _preview_document(harness.service, _scope(OWNER_A, JOURNEY_A))
    counts = _counts(engine)
    confirmed = _submission(text=preview.text, key=CONFIRM_KEY, preview=_provenance(preview))

    operations: tuple[tuple[str, Callable[[Scope], object]], ...] = (
        ("ingest_source", lambda scope: harness.service.save_text(scope, _submission())),
        (
            "confirmed preview",
            lambda scope: harness.service.save_confirmed_preview(scope, confirmed),
        ),
        ("acquire_source_url", lambda scope: harness.service.save_url(scope, _url_submission())),
        ("preview_source_pdf", lambda scope: harness.service.preview_pdf(scope, _upload())),
    )

    shapes: dict[str, tuple[str, str, dict[str, ErrorDetailValue], bool]] = {}
    for name, call in operations:
        with pytest.raises(NotFoundFailure) as foreign:
            call(_scope(OWNER_A, JOURNEY_B))
        with pytest.raises(NotFoundFailure) as unknown:
            call(_scope(OWNER_A, UNKNOWN_JOURNEY))
        assert _failure_shape(foreign.value) == _failure_shape(unknown.value)
        assert _failure_shape(foreign.value) == NOT_FOUND_SHAPE
        shapes[name] = _failure_shape(foreign.value)

    assert set(shapes) == {name for name, _ in operations}
    assert all(shape == NOT_FOUND_SHAPE for shape in shapes.values())
    assert _counts(engine) == counts


def test_a_preview_is_non_authoritative_and_writes_nothing(engine: Engine) -> None:
    """The committed fixture previews as editable, hashed text and leaves no stored evidence."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    counts = _counts(engine)

    outcome = harness.service.preview_pdf(_scope(OWNER_A, JOURNEY_A), _upload())

    assert isinstance(outcome, SourcePreview)
    document = outcome.document
    assert document.authoritative is False
    assert document.text == EXPECTED_TEXT
    assert document.content_hash == normalise_input_text(EXPECTED_TEXT).content_hash
    assert document.byte_count == len(EXPECTED_TEXT.encode("utf-8"))
    assert document.page_count == 2
    assert document.parser.startswith("pypdf ")
    assert document.pages == (
        PreviewPage(page_number=1, start=0, end=len(PAGE_TEXTS[0])),
        PreviewPage(
            page_number=2,
            start=len(PAGE_TEXTS[0]) + 1,
            end=len(EXPECTED_TEXT),
        ),
    )
    assert outcome.envelope.operation == PREVIEW_SOURCE_PDF
    assert outcome.envelope.status is OperationStatus.COMPLETE
    assert outcome.envelope.result is not None
    assert "source_id" not in outcome.envelope.result
    assert _counts(engine) == counts


def test_a_refused_preview_is_a_paste_fallback_without_document_text(
    engine: Engine, caplog: pytest.LogCaptureFixture
) -> None:
    """An unregistered PDF is refused by the fail-closed scanner with no text, path or log line."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    counts = _counts(engine)

    outcome = harness.service.preview_pdf(
        _scope(OWNER_A, JOURNEY_A), _upload(content=UNREGISTERED_PDF)
    )

    assert isinstance(outcome, PasteFallback)
    assert outcome.reason is PreviewRefusal.SCAN_UNAVAILABLE
    assert outcome.code is ErrorCode.SOURCE_UNAVAILABLE
    assert outcome.retryable is True
    assert outcome.message == SCAN_UNAVAILABLE_MESSAGE
    for page_text in PAGE_TEXTS:
        assert page_text not in outcome.message
    assert "pypdf" not in outcome.message
    assert "%PDF" not in outcome.message
    assert _counts(engine) == counts
    assert caplog.records == []


@pytest.mark.parametrize(
    ("content", "media_type", "refusal"),
    (
        (b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n", "text/plain", PreviewRefusal.WRONG_MEDIA_TYPE),
        (b"not a pdf at all", PDF_MEDIA_TYPE, PreviewRefusal.BAD_SIGNATURE),
    ),
)
def test_a_gate_refusal_happens_before_the_parser_runs(
    engine: Engine, content: bytes, media_type: str, refusal: PreviewRefusal
) -> None:
    """The declared type and signature gates refuse an upload before any parser sees the bytes."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine, preview=FixturePdfPreview(parser=_RefusingParser()))
    counts = _counts(engine)

    outcome = harness.service.preview_pdf(
        _scope(OWNER_A, JOURNEY_A), _upload(content=content, media_type=media_type)
    )

    assert isinstance(outcome, PasteFallback)
    assert outcome.reason is refusal
    assert outcome.code is ErrorCode.INVALID_DOCUMENT
    assert _counts(engine) == counts


def test_a_confirmed_edit_saves_the_edited_text_and_drops_the_page_locator(engine: Engine) -> None:
    """An edited confirmation stores the edited text with no stale page locator."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)
    edited = preview.text.replace("fixture data only", "learner-confirmed copy")
    assert edited != preview.text

    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=edited, key=CONFIRM_KEY, preview=_provenance(preview))
    )

    assert saved.document.source_id == SOURCE_A
    assert saved.document.version == 1
    assert saved.document.content_hash == normalise_input_text(edited).content_hash
    assert saved.document.content_hash != preview.content_hash
    assert saved.document.byte_count == len(edited.encode("utf-8"))
    lineage = saved.document.lineage
    assert lineage is not None
    assert lineage.edited is True
    assert lineage.pages == ()
    assert lineage.content_hash == preview.content_hash
    assert lineage.page_count == preview.page_count
    assert lineage.parser == preview.parser

    stored = harness.ingestion.read_source(scope, saved.document.source_id)
    assert stored.text == edited
    assert stored.snapshot.visibility is SourceVisibility.JOURNEY_PRIVATE
    assert stored.snapshot.content_hash == saved.document.content_hash
    assert harness.facade_runs.calls == 2


def test_an_unchanged_confirmation_retains_the_page_locators(engine: Engine) -> None:
    """Confirming the preview text unchanged keeps the locators that still reconstruct it."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)

    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=preview.text, key=CONFIRM_KEY, preview=_provenance(preview))
    )

    assert saved.document.content_hash == preview.content_hash
    assert saved.document.lineage is not None
    assert saved.document.lineage.edited is False
    assert saved.document.lineage.pages == preview.pages
    assert harness.ingestion.read_source(scope, saved.document.source_id).text == preview.text


def test_an_edited_confirmation_is_normalised_once(engine: Engine) -> None:
    """The confirmed text is normalised by the one input-text rule, so CRLF edits store as LF."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)
    edited = f"{preview.text}\r\nSynthetic extra line.\r\n"

    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=edited, key=CONFIRM_KEY, preview=_provenance(preview))
    )

    expected = normalise_input_text(edited)
    assert saved.document.content_hash == expected.content_hash
    assert saved.document.lineage is not None
    assert saved.document.lineage.edited is True
    assert saved.document.lineage.pages == ()
    stored = harness.ingestion.read_source(scope, saved.document.source_id)
    assert stored.text == expected.text
    assert "\r" not in stored.text


def test_a_confirmation_that_invents_a_page_locator_still_saves_the_text(engine: Engine) -> None:
    """A locator the text cannot reconstruct is dropped; the confirmation still saves."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)
    invented = PreviewProvenance(
        content_hash=preview.content_hash,
        page_count=preview.page_count,
        parser=preview.parser,
        pages=(PreviewPage(page_number=1, start=0, end=3),),
    )

    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=preview.text, key=INVENTED_KEY, preview=invented)
    )

    assert saved.document.content_hash == preview.content_hash
    assert saved.document.lineage is not None
    assert saved.document.lineage.edited is False
    assert saved.document.lineage.pages == ()
    stored = harness.ingestion.read_source(scope, saved.document.source_id)
    assert stored.text == preview.text
    assert stored.lineage is not None
    assert stored.lineage.page_locators_retained is False


def test_a_confirmed_edit_persists_its_lineage_across_a_reload(engine: Engine) -> None:
    """An edited confirmation stores the preview hash and edited flag, and a reload keeps them."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)
    edited = preview.text.replace("fixture data only", "learner-confirmed copy")

    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=edited, key=CONFIRM_KEY, preview=_provenance(preview))
    )

    reloaded = _reloaded_ingestion(engine).read_source(scope, saved.document.source_id)

    assert reloaded.text == edited
    assert reloaded.lineage == CapturedPreviewLineage(
        preview_content_hash=preview.content_hash,
        edited=True,
        page_locators_retained=False,
        captured_at=None,
    )
    assert reloaded.snapshot.content_hash == normalise_input_text(edited).content_hash
    # A PDF preview reports no source capture date, so the commit instant is never substituted.
    assert reloaded.lineage is not None
    assert reloaded.lineage.captured_at is None
    assert reloaded.created_at == COMMIT_TIME
    assert reloaded.snapshot.fetched_at == COMMIT_TIME
    with read_transaction(engine) as connection:
        payload = connection.execute(
            select(RECORDS.c.payload).where(RECORDS.c.record_id == saved.document.source_id)
        ).scalar_one()
    assert payload["lineage"] == {
        "schema_version": 1,
        "preview_content_hash": preview.content_hash,
        "edited": True,
        "page_locators_retained": False,
        "captured_at": None,
    }


def test_an_unchanged_confirmation_persists_retained_locators_across_a_reload(
    engine: Engine,
) -> None:
    """An unedited confirmation records that its locators were retained; a reload keeps the fact."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)

    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=preview.text, key=CONFIRM_KEY, preview=_provenance(preview))
    )

    reloaded = _reloaded_ingestion(engine).read_source(scope, saved.document.source_id)

    assert reloaded.text == preview.text
    assert reloaded.lineage == CapturedPreviewLineage(
        preview_content_hash=preview.content_hash,
        edited=False,
        page_locators_retained=True,
        captured_at=None,
    )
    assert saved.document.lineage is not None
    assert saved.document.lineage.pages == preview.pages


def test_an_identical_confirmation_replays_the_stored_lineage(engine: Engine) -> None:
    """A repeated confirmation returns the same snapshot and lineage and writes no second row."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)
    submission = _submission(text=preview.text, key=CONFIRM_KEY, preview=_provenance(preview))

    first = harness.service.save_confirmed_preview(scope, submission)
    second = harness.service.save_confirmed_preview(scope, submission)

    assert first.document.replayed is False
    assert second.document.replayed is True
    assert second.document.source_id == first.document.source_id
    assert second.document.content_hash == first.document.content_hash
    assert second.document.lineage == first.document.lineage
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1
    stored = _reloaded_ingestion(engine).read_source(scope, first.document.source_id)
    assert stored.text == preview.text
    assert stored.lineage == CapturedPreviewLineage(
        preview_content_hash=preview.content_hash,
        edited=False,
        page_locators_retained=True,
        captured_at=None,
    )


def test_a_conflicting_confirmation_writes_nothing_and_keeps_the_stored_lineage(
    engine: Engine,
) -> None:
    """A key reused for an edited text is a conflict; the first text and lineage stay readable."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    preview = _preview_document(harness.service, scope)
    saved = harness.service.save_confirmed_preview(
        scope, _submission(text=preview.text, key=CONFIRM_KEY, preview=_provenance(preview))
    )
    counts = _counts(engine)
    edited = preview.text.replace("fixture data only", "learner-confirmed copy")

    with pytest.raises(ConflictFailure):
        harness.service.save_confirmed_preview(
            scope, _submission(text=edited, key=CONFIRM_KEY, preview=_provenance(preview))
        )

    assert _counts(engine) == counts
    stored = _reloaded_ingestion(engine).read_source(scope, saved.document.source_id)
    assert stored.text == preview.text
    assert stored.lineage == CapturedPreviewLineage(
        preview_content_hash=preview.content_hash,
        edited=False,
        page_locators_retained=True,
        captured_at=None,
    )


def test_a_confirmation_payload_cannot_carry_its_own_lineage() -> None:
    """Lineage is derived on the server; the wire payload has no field a client could set."""
    assert "lineage" not in TextSubmission.model_fields

    with pytest.raises(ValidationError):
        TextSubmission.model_validate(
            {
                **_submission(text=EXPECTED_TEXT).model_dump(),
                "lineage": {"edited": False, "page_locators_retained": True},
            }
        )


def test_a_source_row_written_without_lineage_still_reads_as_none(engine: Engine) -> None:
    """A row from before lineage existed decodes with no lineage and its stored hash intact."""
    _seed_owner(engine, OWNER_A)
    scope = _scope(OWNER_A, None)
    text = normalise_input_text(LF_JOB_TEXT)
    document = CapturedSourceRecord(
        snapshot=SourceSnapshot(
            id=SOURCE_A,
            version=1,
            kind="job_text",
            title="Synthetic platform role",
            locator=PASTE_LOCATOR,
            access_state=SourceAccessState.AVAILABLE,
            reuse_policy=SourceReusePolicy.PERMITTED,
            extraction_status=INITIAL_EXTRACTION_STATUS,
            content_hash=text.content_hash,
            fetched_at=COMMIT_TIME,
            applicability="Version-independent",
            visibility=SourceVisibility.JOURNEY_PRIVATE,
        ),
        text=text.text,
    )
    payload = document.model_dump(mode="json")
    assert "lineage" not in payload
    with write_transaction(engine) as connection:
        connection.execute(
            sa.insert(RECORDS).values(
                record_id=SOURCE_A,
                version=1,
                record_type="source",
                schema_version=1,
                owner_id=OWNER_A,
                journey_id=None,
                payload=payload,
                content_hash=payload_content_hash(payload),
                created_at=COMMIT_TIME.isoformat(),
                superseded_by=None,
            )
        )

    stored = _reloaded_ingestion(engine).read_source(scope, SOURCE_A)

    assert stored.lineage is None
    assert stored.text == LF_JOB_TEXT
    record = SqliteRecordStore(engine).read(scope, SOURCE_A)
    assert isinstance(record.payload, CapturedSourceRecord)
    assert record.payload.lineage is None
    assert record.content_hash == payload_content_hash(record.payload.model_dump(mode="json"))


def test_a_paste_and_a_confirmation_are_separate_intents(engine: Engine) -> None:
    """A paste cannot carry preview lineage and a confirmation cannot arrive without it."""
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    counts = _counts(engine)

    with pytest.raises(ValueError):
        harness.service.save_text(scope, _submission(preview=_empty_provenance()))
    with pytest.raises(ValueError):
        harness.service.save_confirmed_preview(scope, _submission())
    assert harness.facade_runs.calls == 0
    assert _counts(engine) == counts


def test_every_port_receives_the_request_scope_and_the_guard_runs_first(engine: Engine) -> None:
    """One scope reaches every port, and the journey guard runs before each adapter call."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    log: list[str] = []
    harness = _harness(
        engine,
        acquisition=_RecordingAcquisition(FixtureSourceAcquisition(), log),
        preview=_RecordingPreview(FixturePdfPreview(), log),
        log=log,
    )
    scope = _scope(OWNER_A, JOURNEY_A)

    harness.service.save_url(scope, _url_submission())
    assert log == [
        "read_journey",
        "acquire",
        "read_journey",
        "stored_source_commit",
        "commit_source",
    ]

    log.clear()
    harness.service.preview_pdf(scope, _upload())
    assert log == ["read_journey", "preview"]

    recorded = [recorded for _, recorded in harness.store.calls]
    recorded.extend(recorded for _, recorded in harness.committer.calls)
    assert recorded
    assert all(seen == scope for seen in recorded)


def test_no_write_transaction_is_held_while_the_parser_runs(
    engine: Engine, migrated_db_path: Path
) -> None:
    """A preview parses without a write transaction open, which the probe's write lock proves."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    probe = _WriteProbePreview(FixturePdfPreview(), migrated_db_path)
    harness = _harness(engine, preview=probe)

    outcome = harness.service.preview_pdf(_scope(OWNER_A, JOURNEY_A), _upload())

    assert isinstance(outcome, SourcePreview)
    assert outcome.document.text == EXPECTED_TEXT
    assert probe.probes == 1


def test_one_instance_serves_two_scopes_without_crossing_them(engine: Engine) -> None:
    """Two scoped callers share one service and one dispatch path without crossing."""
    _seed_owner(engine, OWNER_A)
    _seed_owner(engine, OWNER_B)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    _seed_journey(engine, OWNER_B, JOURNEY_B)
    harness = _harness(engine)
    scope_a = _scope(OWNER_A, JOURNEY_A)
    scope_b = _scope(OWNER_B, JOURNEY_B)

    first = harness.service.save_text(scope_a, _submission())
    second = harness.service.save_text(scope_b, _submission())

    assert first.document.source_id == SOURCE_A
    assert second.document.source_id == SOURCE_B
    assert first.envelope.run_id == FACADE_RUN_A
    assert second.envelope.run_id == FACADE_RUN_B
    assert harness.facade_runs.calls == 2
    assert _record_scope(engine, SOURCE_A) == (OWNER_A, JOURNEY_A)
    assert _record_scope(engine, SOURCE_B) == (OWNER_B, JOURNEY_B)
    assert harness.ingestion.read_source(scope_b, SOURCE_B).text == LF_JOB_TEXT
    with pytest.raises(NotFoundFailure):
        harness.ingestion.read_source(scope_a, SOURCE_B)


def test_a_replayed_url_submission_writes_one_snapshot_and_one_receipt(engine: Engine) -> None:
    """A replayed URL submission stores one snapshot, one receipt and one operation run."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)
    scope = _scope(OWNER_A, JOURNEY_A)
    submission = _url_submission()

    first = harness.service.save_url(scope, submission)
    second = harness.service.save_url(scope, submission)

    assert isinstance(first, SavedSource)
    assert isinstance(second, SavedSource)
    assert first.document.source_id == second.document.source_id == SOURCE_A
    assert first.document.locator == FIXTURE_JOB_URL
    assert first.document.content_hash == normalise_input_text(FIXTURE_JOB_TEXT).content_hash
    assert first.document.replayed is False
    assert second.document.replayed is True
    assert _row_count(engine, RECORDS) == 1
    assert _row_count(engine, IDEMPOTENCY_KEYS) == 1
    assert _row_count(engine, OPERATION_RUNS) == 1
    assert harness.facade_runs.calls == 4


def test_a_redirected_url_records_the_canonical_locator(engine: Engine) -> None:
    """A fixture redirect stores the final hop locator, the provenance a refresh needs."""
    _seed_owner(engine, OWNER_A)
    _seed_journey(engine, OWNER_A, JOURNEY_A)
    harness = _harness(engine)

    saved = harness.service.save_url(
        _scope(OWNER_A, JOURNEY_A), _url_submission(REDIRECTED_FIXTURE_URL)
    )

    assert isinstance(saved, SavedSource)
    assert saved.document.locator == FIXTURE_JOB_URL
    assert saved.document.content_hash == normalise_input_text(FIXTURE_JOB_TEXT).content_hash
