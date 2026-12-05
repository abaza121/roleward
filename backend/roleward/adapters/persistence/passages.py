"""SQLite implementation of the derived passage index over `passages` and `passage_fts`.

X.04 created the storage: ``passages`` with its stable ``span:<uuid7>`` identifiers, its unique
``(source_id, source_version, chunk_index)`` boundary key and its composite foreign key to the exact
stored source version, plus the ``passage_fts`` FTS5 index and the three triggers that keep it equal
to its rows. This adapter is the only code that derives those rows from the authoritative source
records and the only code that reads them for retrieval. It adds no table, column, index, trigger or
migration: everything it relies on already exists in revision ``0005``.

The authoritative text is the stored record, never a caller's string
-------------------------------------------------------------------
``rebuild`` and ``verify`` decode the stored ``records`` row of every current ``source`` type in the
scope into :class:`roleward.engine.ports.store.CapturedSourceRecord` and cut passages from *that*
text. No caller supplies source text, so the index cannot be made to store a passage no source
holds, and a citation's span always resolves against the text a source actually kept. The snapshot's
own content hash is re-verified with ``verify_text_hash`` before a chunk is planned, so a source row
altered outside the store aborts the rebuild with a typed failure instead of indexing changed text.

Identity, reuse and comparison
------------------------------
A ``passages`` row is identified by ``passage_id``, but a chunk is *identified* by its boundary
``(source_id, source_version, chunk_index)``. A rebuild reads the rows already stored in the scope,
keeps the ``passage_id`` each existing boundary already has, mints a new one only for a boundary
that was never stored, rewrites a row whose text, offsets or locator changed, and deletes a row
whose boundary the current source versions no longer produce. Re-running a rebuild is therefore a
no-op that writes nothing, and repairing one stale chunk keeps that chunk's identifier.

The receipt compares the plan and the committed rows with
:func:`roleward.engine.ports.passages.index_digest`, which covers the source version, the chunk
position, the character window and the chunk's own text hash but no identifier and no timestamp. A
rebuild of a deliberately emptied table mints new identifiers and still reports the identical
digest, which is exactly ADR-011's "derived and disposable" claim.

One transaction, and the triggers inside it
-------------------------------------------
Every passage row a rebuild writes is written through
:func:`roleward.adapters.persistence.sqlite.store.write_transaction`, the repository's one write
transaction. The ``passages_fts_*`` triggers run inside that transaction, so the index rows commit
with the passage rows or not at all: a refused insert rolls the whole block back and leaves neither
a passage nor a retrieval row, and a deletion removes the retrieval row in the same transaction.
Nothing slow happens inside the block — the source documents are read, the boundaries planned and
the diff computed before it opens.

Scope before search
-------------------
Every statement filters ``owner_id`` and, when the scope names a journey, ``journey_id`` on
``passages`` itself, before the FTS index is joined or ranked. Retrieval additionally joins the
authoritative ``records`` row of the exact source version and requires it to be a current ``source``
type whose stored text still holds the passage's window character for character; a passage outside
the scope, of an excluded source, or no longer an exact slice of its source is never returned.
:meth:`SqlitePassageIndex.read` raises the same argument-less ``NotFoundFailure`` for a foreign
identifier and for one that never existed, so a probe cannot tell the two apart.

Untrusted query text
--------------------
``search`` turns caller text into an FTS5 expression with
:func:`roleward.engine.ports.passages.fts_match_expression`, which quotes tokens of letters and
digits only. No caller character reaches FTS5 as syntax, so a query cannot name another column,
inject an operator or become a prefix expression. Every other value — the scope, the limit, the
excluded identifiers — is bound as a statement parameter, and no statement is built by string
interpolation.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Final

from pydantic import ValidationError
from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    RowMapping,
    column,
    delete,
    insert,
    literal_column,
    select,
    table,
    text,
    update,
)
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import PASSAGES, RECORDS
from roleward.adapters.persistence.sqlite.store import read_transaction, write_transaction
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.passages import (
    PASSAGE_ID_PREFIX,
    PassageBoundary,
    PassageDrift,
    PassageDriftKind,
    PassageQuery,
    PassageRebuildReceipt,
    PassageRecord,
    PassageVerification,
    PlannedPassage,
    fts_match_expression,
    index_digest,
    is_passage_id,
    passage_content_hash,
    plan_passages,
)
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
)
from roleward.engine.runtime.errors import ValidationFailure
from roleward.engine.runtime.input_text import verify_text_hash

#: Safe text a refused passage write carries. It names the uniqueness rule and no row value.
PASSAGE_WRITE_FAILURE_MESSAGE: Final[str] = (
    "The passage rows could not be written inside one transaction, so nothing was stored; a source "
    "version holds one row per chunk index and each passage identifier is allocated once."
)

#: Columns a passage read selects, written out rather than `SELECT *` so a metadata change cannot
#: silently widen what the adapter decodes.
_PASSAGE_SELECT: Final = select(
    PASSAGES.c.passage_id,
    PASSAGES.c.owner_id,
    PASSAGES.c.journey_id,
    PASSAGES.c.source_id,
    PASSAGES.c.source_version,
    PASSAGES.c.chunk_index,
    PASSAGES.c.span_start,
    PASSAGES.c.span_end,
    PASSAGES.c.locator,
    PASSAGES.c.text,
    PASSAGES.c.content_hash,
    PASSAGES.c.created_at,
)

#: The FTS5 index as a lightweight table clause: it is a virtual table, so Core metadata cannot
#: declare it, and only its identifier column is ever joined here.
_PASSAGE_FTS: Final = table("passage_fts", column("passage_id"), column("text"))

#: Predicates that keep one statement on a current, authoritative source version.
#:
#: A passage belongs to the exact `records` row it was cut from, and that join is what lets the read
#: and search paths state "still a source, still current" in the statement rather than after the
#: fact. X.04's `uq_records_source_single_version` means a source record can never legitimately be
#: superseded, so the second predicate is defence in depth: it keeps a row written against a
#: superseded version (of any record type) unretrievable even if one ever appeared.
_CURRENT_SOURCE: Final[tuple[ColumnElement[bool], ...]] = (
    RECORDS.c.record_type == RecordType.SOURCE.value,
    RECORDS.c.superseded_by.is_(None),
)

#: Predicate that a stored chunk is still the exact character window of its source document.
#:
#: SQLite applies `substr` to text in characters, the same one-based index space the span offsets
#: are expressed in, so this compares the stored passage with the authoritative slice without
#: loading the document into Python. A passage whose text no longer matches is stale and is not
#: retrieved.
_EXACT_SLICE: Final = text(
    "substr(json_extract(records.payload, '$.text'), passages.span_start + 1, "
    "passages.span_end - passages.span_start) = passages.text"
)


class PassageWriteFailure(ValidationFailure):
    """The passage rows were refused by the schema, so the whole rebuild was rolled back.

    The one exit for a duplicate boundary key, a duplicate identifier and any other constraint the
    schema raises. Nothing of the attempted rebuild remains: the inserts, the text updates and the
    deletes all ran in the caller's one write transaction, and the failure rolls it back.
    """

    def __init__(self) -> None:
        """Build the fixed write failure."""
        super().__init__(
            ErrorCode.INVALID_DOCUMENT,
            PASSAGE_WRITE_FAILURE_MESSAGE,
            details={"field": "passages"},
        )


@dataclass(frozen=True, slots=True)
class _SourceDocument:
    """One current authoritative source version this adapter indexes.

    Attributes:
        source_id: ``source:<uuid7>`` identifier of the stored snapshot.
        source_version: Version of the stored source record.
        owner_id: Owner the record is scoped to; copied onto every passage it produces.
        journey_id: Journey the record is scoped to, or `None` for an owner-scoped source.
        locator: The snapshot's display locator, used as the base of a chunk locator.
        text: Exact stored source text, proven against the snapshot's content hash.
    """

    source_id: str
    source_version: int
    owner_id: str
    journey_id: str | None
    locator: str
    text: str

    def plan(self) -> tuple[PlannedPassage, ...]:
        """Plan every passage of this source version.

        Returns:
            The planned chunks, whose boundaries depend on this text and this identity only.
        """
        return plan_passages(self.source_id, self.source_version, self.locator, self.text)


@dataclass(frozen=True, slots=True)
class _PlannedChunk:
    """One chunk a rebuild writes, paired with the source record whose scope it copies.

    Attributes:
        document: Authoritative source version the chunk was cut from. Its owner and journey become
            the passage row's scope columns, so a row is never scoped by a caller.
        passage: The planned chunk.
    """

    document: _SourceDocument
    passage: PlannedPassage


@dataclass(frozen=True, slots=True)
class _StoredPassage:
    """One stored passage row, narrowed to its column types but not yet proven as a record.

    Verification and the rebuild diff need a corrupt row to be *reported* rather than raised, so
    this shape carries the stored values as they are; :meth:`to_record` is the read path that proves
    them for a caller.
    """

    passage_id: str
    owner_id: str
    journey_id: str | None
    source_id: str
    source_version: int
    chunk_index: int
    span_start: int
    span_end: int
    locator: str
    text: str
    content_hash: str
    created_at: str

    @property
    def key(self) -> tuple[str, int, int]:
        """Return the boundary key this row occupies.

        Returns:
            ``(source_id, source_version, chunk_index)``.
        """
        return (self.source_id, self.source_version, self.chunk_index)

    def boundary(self) -> PassageBoundary:
        """Return the identifier-free boundary of this row, for the stored digest.

        Returns:
            The boundary of the stored row, with the hash recomputed from the stored text rather
            than read from the column: a row whose text was altered outside the index then
            contributes the digest that reveals the difference, and a clean row contributes exactly
            the hash the plan expects.
        """
        return PassageBoundary(
            source_id=self.source_id,
            source_version=self.source_version,
            chunk_index=self.chunk_index,
            span_start=self.span_start,
            span_end=self.span_end,
            content_hash=passage_content_hash(self.text),
        )

    def matches(self, plan: PlannedPassage) -> bool:
        """Report whether this row already holds exactly the chunk a rebuild would write.

        Args:
            plan: Planned chunk for the same boundary key.

        Returns:
            True when the window, the text, the locator and the content hash all agree, so the
            rebuild writes nothing for this boundary.
        """
        return (
            self.span_start == plan.span.span_start
            and self.span_end == plan.span.span_end
            and self.text == plan.text
            and self.locator == plan.locator
            and self.content_hash == plan.content_hash
        )

    def to_record(self) -> PassageRecord:
        """Prove this row is still a valid passage and return the read model.

        Returns:
            The record a scoped read returns.

        Raises:
            InvalidDocumentFailure: If the row no longer describes a valid passage, including a
                content hash that no longer describes its text. The message names the column and
                never the stored text.
        """
        try:
            return PassageRecord(
                passage_id=self.passage_id,
                owner_id=self.owner_id,
                journey_id=self.journey_id,
                source_id=self.source_id,
                source_version=self.source_version,
                chunk_index=self.chunk_index,
                span_start=self.span_start,
                span_end=self.span_end,
                locator=self.locator,
                text=self.text,
                content_hash=self.content_hash,
                created_at=self.created_at,
            )
        except ValueError as exc:
            raise InvalidDocumentFailure(
                "the stored passage row no longer describes a passage of its source version",
                field="passages",
            ) from exc


@dataclass(frozen=True, slots=True)
class _WritePlan:
    """The rows one rebuild adds, rewrites and removes, decided before the transaction opens.

    Attributes:
        inserts: Chunks to insert, each with the identifier minted for it.
        updates: Stored identifier to the planned chunk that replaces its text, offsets and locator.
        deletes: Identifiers of rows whose boundary the current source versions no longer produce.
        unchanged: Number of boundaries whose stored row already matched the plan.
    """

    inserts: tuple[tuple[str, _PlannedChunk], ...]
    updates: tuple[tuple[str, PlannedPassage], ...]
    deletes: tuple[str, ...]
    unchanged: int


class SqlitePassageIndex:
    """`PassageIndex` over the 0005 `passages` table and its FTS5 index.

    One instance wraps one engine and holds no cached plan, so it is safe to build per request while
    the engine and its pool are shared. The clock and the identifier factory are the only injectable
    collaborators: a test pins them so a receipt and an identifier are reproducible, and the
    application leaves both at their defaults.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
        clock: Caller-supplied clock for the ``created_at`` column of a new row; defaults to the
            current UTC instant.
        id_factory: Callable returning a ``span:<uuid7>`` identifier for a new boundary; defaults to
            minting one with the standard library's UUIDv7 generator.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        clock: Callable[[], datetime] | None = None,
        id_factory: Callable[[], str] | None = None,
    ) -> None:
        """Store the engine and the two collaborators a rebuild uses.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
            clock: Optional timezone-aware clock, called once per rebuild that inserts a row.
            id_factory: Optional identifier factory, called once per boundary that is new.

        Raises:
            TypeError: If the factory is not callable. A non-callable would fail only when a chunk
                needs an identifier, which is exactly when the rebuild is already under way.
        """
        if id_factory is not None and not callable(id_factory):
            raise TypeError("id_factory must be callable")
        self._engine = engine
        self._clock = _utc_now if clock is None else clock
        self._id_factory = _new_passage_id if id_factory is None else id_factory

    def rebuild(self, scope: Scope) -> PassageRebuildReceipt:
        """Rebuild every passage of the authoritative sources visible in one scope.

        Args:
            scope: Owner and optional journey whose current source versions are re-indexed.

        Returns:
            The receipt with what was written, reused and removed, plus the digests of the plan and
            of the committed rows.

        Raises:
            InvalidDocumentFailure: If a stored source record no longer decodes as the captured
                source document, disagrees with its own version, or its recorded text hash no longer
                describes its text. Nothing is written in any of those cases.
            ValidationFailure: If the schema refuses a row: a duplicate boundary key or identifier,
                for instance. The transaction is rolled back, so neither a passage row nor an index
                row of this rebuild remains.
            ValueError: If the clock returned a naive timestamp, or the identifier factory returned
                a value that is not a passage identifier. No instant and no row is stored then.

        Notes:
            The sources and the stored rows are read in one transaction and the write runs in the
            next, which is safe because a `source` record can never gain a second version (X.04's
            `uq_records_source_single_version`) and any concurrent write that occupies a boundary
            first is refused by the unique key, rolling this rebuild back whole.
        """
        with read_transaction(self._engine) as connection:
            documents = _read_sources(connection, scope)
            stored = _read_passages(connection, scope)
        chunks = tuple(
            _PlannedChunk(document=document, passage=passage)
            for document in documents
            for passage in document.plan()
        )
        created_at = _timestamp_text(self._clock())
        write_plan = _plan_writes(chunks, stored, self._id_factory)
        _apply_write_plan(self._engine, scope=scope, write_plan=write_plan, created_at=created_at)
        with read_transaction(self._engine) as connection:
            committed = _read_passages(connection, scope)
        return PassageRebuildReceipt(
            source_count=len(documents),
            written=len(write_plan.inserts),
            updated=len(write_plan.updates),
            unchanged=write_plan.unchanged,
            removed=len(write_plan.deletes),
            expected_digest=index_digest(chunk.passage.boundary() for chunk in chunks),
            stored_digest=index_digest(row.boundary() for row in committed),
        )

    def verify(self, scope: Scope) -> PassageVerification:
        """Compare the stored index of one scope with a rebuild, writing nothing.

        Args:
            scope: Owner and optional journey to compare.

        Returns:
            The drift list and the digests either side of the comparison. Both are computed from one
            read transaction, so the report describes one consistent snapshot.

        Raises:
            InvalidDocumentFailure: If a stored source record no longer decodes as the captured
                source document, or its recorded text hash no longer describes its text.
        """
        with read_transaction(self._engine) as connection:
            documents = _read_sources(connection, scope)
            stored = _read_passages(connection, scope)
        plans = [passage for document in documents for passage in document.plan()]
        return PassageVerification(
            source_count=len(documents),
            expected_count=len(plans),
            stored_count=len(stored),
            expected_digest=index_digest(plan.boundary() for plan in plans),
            stored_digest=index_digest(row.boundary() for row in stored),
            drift=_drift(plans, stored),
        )

    def search(self, scope: Scope, query: PassageQuery) -> tuple[PassageRecord, ...]:
        """Return the passages of one scope that match one query.

        Args:
            scope: Owner and optional journey the search is authorised for.
            query: Query text, result limit and excluded source identifiers.

        Returns:
            Matching passages ordered by relevance, then by source version and chunk position, and
            finally by identifier so two identical indexes rank identically. A query with no usable
            term returns nothing without touching the index.

        Raises:
            InvalidDocumentFailure: If a matched row no longer describes a valid passage. A row
                outside the scope is never read, so this can only be reported for the caller's own
                content.
        """
        expression = fts_match_expression(query.text)
        if expression is None:
            return ()
        statement = (
            _PASSAGE_SELECT.select_from(
                PASSAGES.join(
                    _PASSAGE_FTS, _PASSAGE_FTS.c.passage_id == PASSAGES.c.passage_id
                ).join(
                    RECORDS,
                    (RECORDS.c.record_id == PASSAGES.c.source_id)
                    & (RECORDS.c.version == PASSAGES.c.source_version),
                )
            )
            .where(
                *_scope_filter(scope),
                *_CURRENT_SOURCE,
                text("passage_fts MATCH :passage_query"),
                _EXACT_SLICE,
            )
            .order_by(
                # Relevance first: bm25 is FTS5's own score and reads only the index it matched.
                literal_column("bm25(passage_fts)"),
                PASSAGES.c.source_id,
                PASSAGES.c.source_version,
                PASSAGES.c.chunk_index,
                PASSAGES.c.passage_id,
            )
            .limit(query.limit)
        )
        excluded = tuple(dict.fromkeys(query.exclude_source_ids))
        if excluded:
            statement = statement.where(PASSAGES.c.source_id.not_in(excluded))
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement, {"passage_query": expression}).mappings().all()
        return tuple(_stored_passage(row).to_record() for row in rows)

    def read(self, scope: Scope, passage_id: str) -> PassageRecord:
        """Read one passage by identifier inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            passage_id: ``span:<uuid7>`` identifier to read.

        Returns:
            The stored passage, after its content hash was recomputed and matched.

        Raises:
            NotFoundFailure: If no such passage is visible in the scope. The statement filters on
                the scope, joins the current source version and requires the row to still be the
                exact slice of that source, so a foreign identifier, an unknown one, one whose
                source version is no longer current and one whose text drifted all raise the same
                failure. `verify` is what reports the difference.
            InvalidDocumentFailure: If the stored row no longer describes a valid passage.
        """
        statement = _PASSAGE_SELECT.select_from(
            PASSAGES.join(
                RECORDS,
                (RECORDS.c.record_id == PASSAGES.c.source_id)
                & (RECORDS.c.version == PASSAGES.c.source_version),
            )
        ).where(
            *_scope_filter(scope),
            *_CURRENT_SOURCE,
            # The same slice predicate the search applies, so a read never returns a passage the
            # search would refuse: both paths answer with what the authoritative text says.
            _EXACT_SLICE,
            PASSAGES.c.passage_id == passage_id,
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            # The one exit for "not yours", "not there" and "not current": no fallback query may be
            # added here without breaking the no-existence-oracle rule (D-06).
            raise NotFoundFailure()
        return _stored_passage(row).to_record()

    def delete_source(self, scope: Scope, source_id: str, source_version: int | None = None) -> int:
        """Remove the passages of one source inside one scope.

        Args:
            scope: Owner and optional journey whose rows may be removed.
            source_id: ``source:<uuid7>`` identifier whose chunks are removed.
            source_version: Exact version to remove, or `None` for every version of the source.

        Returns:
            The number of passages removed; zero when the scope holds none of them, which is also
            the answer for a foreign source.

        Raises:
            ValueError: If ``source_version`` is given and is not positive.
        """
        if source_version is not None and source_version < 1:
            raise ValueError("a source version is positive")
        statement = delete(PASSAGES).where(*_scope_filter(scope), PASSAGES.c.source_id == source_id)
        if source_version is not None:
            statement = statement.where(PASSAGES.c.source_version == source_version)
        with write_transaction(self._engine) as connection:
            result = connection.execute(statement)
            return max(int(result.rowcount), 0)

    def delete_passage(self, scope: Scope, passage_id: str) -> bool:
        """Remove one passage inside one scope.

        Args:
            scope: Owner and optional journey whose row may be removed.
            passage_id: ``span:<uuid7>`` identifier to remove.

        Returns:
            True when a row was removed, False when the scope holds no such passage.
        """
        statement = delete(PASSAGES).where(
            *_scope_filter(scope), PASSAGES.c.passage_id == passage_id
        )
        with write_transaction(self._engine) as connection:
            result = connection.execute(statement)
            return int(result.rowcount) > 0


def _new_passage_id() -> str:
    """Mint one stable ``span:<uuid7>`` passage identifier.

    Returns:
        The D-04 instance identifier of a new passage. It is allocated once, when its boundary is
        first stored, and reused by every later rebuild.
    """
    return f"{PASSAGE_ID_PREFIX}{uuid.uuid7()}"


def _utc_now() -> datetime:
    """Return the current instant with a timezone, the clock a rebuild defaults to.

    Returns:
        A timezone-aware UTC timestamp; no stored instant is ever naive.
    """
    return datetime.now(UTC)


def _timestamp_text(created_at: datetime) -> str:
    """Render a rebuild timestamp as the ISO-8601 UTC text the schema stores.

    Args:
        created_at: Timestamp from the adapter's clock.

    Returns:
        The instant in UTC as ISO-8601 text.

    Raises:
        ValueError: If the timestamp is naive, because a stored time without an offset would read as
            local time on one machine and UTC on another.
    """
    if created_at.utcoffset() is None:
        raise ValueError("created_at must carry a timezone")
    return created_at.astimezone(UTC).isoformat()


def _scope_filter(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Build the predicates that keep one statement inside the caller's scope.

    Args:
        scope: Owner and optional journey from the authenticated invocation.

    Returns:
        ``owner_id`` always, plus ``journey_id`` when the scope names a journey. An owner-scoped
        call sees every passage of that owner, including journey-scoped rows, exactly as the record
        store's own scope filter behaves; a journey-scoped call sees only that journey.

    Notes:
        The predicates apply to ``passages``, never to a fetched row, so a passage outside the scope
        is not read at all and cannot be returned by mistake.
    """
    predicates: list[ColumnElement[bool]] = [PASSAGES.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(PASSAGES.c.journey_id == scope.journey_id)
    return tuple(predicates)


def _read_sources(connection: Connection, scope: Scope) -> tuple[_SourceDocument, ...]:
    """Read and prove every current authoritative source version visible in one scope.

    Args:
        connection: Open connection inside a read or write transaction.
        scope: Owner and optional journey whose sources are read.

    Returns:
        The source documents in ``source_id`` order, each with the exact stored text its snapshot
        hash describes.

    Raises:
        InvalidDocumentFailure: If a stored payload is not a captured source document, disagrees
            with the record row it is stored under, or its text no longer matches the snapshot hash.
            The message names the field and never the stored text.
    """
    statement = (
        select(
            RECORDS.c.record_id,
            RECORDS.c.version,
            RECORDS.c.owner_id,
            RECORDS.c.journey_id,
            RECORDS.c.payload,
        )
        .where(RECORDS.c.owner_id == scope.owner_id, *_CURRENT_SOURCE)
        .order_by(RECORDS.c.record_id)
    )
    if scope.journey_id is not None:
        statement = statement.where(RECORDS.c.journey_id == scope.journey_id)
    documents: list[_SourceDocument] = []
    for row in connection.execute(statement).mappings().all():
        record_id = _stored_text(row["record_id"], field="record_id")
        version = _stored_int(row["version"], field="version")
        document = _source_document(row["payload"], record_id=record_id, version=version)
        documents.append(
            _SourceDocument(
                source_id=record_id,
                source_version=version,
                owner_id=_stored_text(row["owner_id"], field="owner_id"),
                journey_id=_optional_text(row["journey_id"], field="journey_id"),
                locator=document.snapshot.locator,
                text=document.text,
            )
        )
    return tuple(documents)


def _source_document(payload: object, *, record_id: str, version: int) -> CapturedSourceRecord:
    """Decode one stored payload into the captured source document a rebuild indexes.

    Args:
        payload: Stored JSON payload of a ``source`` record.
        record_id: Record identifier the row is keyed by.
        version: Record version the row is keyed by.

    Returns:
        The validated document, whose text is proven against the snapshot's own content hash.

    Raises:
        InvalidDocumentFailure: If the payload is not a captured source document, names another
            snapshot or version than the row does, or its text no longer matches its recorded hash.
    """
    try:
        document = CapturedSourceRecord.model_validate(payload)
    except ValidationError as exc:
        raise InvalidDocumentFailure(
            "a stored source record no longer decodes as the captured source document this index "
            "reads, so its passages cannot be derived from it",
            record_id=record_id,
            field="payload",
        ) from exc
    if document.snapshot.id != record_id or document.snapshot.version != version:
        raise InvalidDocumentFailure(
            "a stored source document names another snapshot or version than the row it is stored "
            "under, so the passages of that row would quote the wrong source",
            record_id=record_id,
            field="payload",
        )
    verify_text_hash(text=document.text, content_hash=document.snapshot.content_hash)
    return document


def _read_passages(connection: Connection, scope: Scope) -> tuple[_StoredPassage, ...]:
    """Read every passage row of one scope in boundary order.

    Args:
        connection: Open connection inside a read transaction.
        scope: Owner and optional journey whose rows are read.

    Returns:
        The stored rows ordered by ``(source_id, source_version, chunk_index)``, the order a rebuild
        compares and a digest hashes.
    """
    statement = _PASSAGE_SELECT.where(*_scope_filter(scope)).order_by(
        PASSAGES.c.source_id,
        PASSAGES.c.source_version,
        PASSAGES.c.chunk_index,
    )
    return tuple(_stored_passage(row) for row in connection.execute(statement).mappings().all())


def _plan_writes(
    plans: Sequence[_PlannedChunk],
    stored: Sequence[_StoredPassage],
    mint: Callable[[], str],
) -> _WritePlan:
    """Decide the inserts, rewrites and deletes one rebuild performs.

    Args:
        plans: Every planned chunk of the scope, in source and chunk order.
        stored: Every stored row of the scope, one per boundary at most.
        mint: Factory called once for each boundary that was never stored.

    Returns:
        The write plan, with the identifier each new passage receives and the identifier each
        rewritten or removed row already has.

    Raises:
        ValueError: If the factory returns a value that is not a ``span:<uuid7>`` identifier. The
            rebuild has written nothing at that point.
    """
    by_key = {row.key: row for row in stored}
    inserted: list[tuple[str, _PlannedChunk]] = []
    rewritten: list[tuple[str, PlannedPassage]] = []
    unchanged = 0
    for plan in plans:
        existing = by_key.get(plan.passage.boundary().key)
        if existing is None:
            passage_id = mint()
            if not is_passage_id(passage_id):
                raise ValueError("a passage identifier factory returns span:<uuid7> values")
            inserted.append((passage_id, plan))
        elif existing.matches(plan.passage):
            unchanged += 1
        else:
            rewritten.append((existing.passage_id, plan.passage))
    # A stored row whose boundary the plan no longer produces is removed, including a row of a
    # source version that is no longer current: the index holds what the sources say, nothing else.
    expected = {plan.passage.boundary().key for plan in plans}
    removed = tuple(row.passage_id for row in stored if row.key not in expected)
    return _WritePlan(
        inserts=tuple(inserted),
        updates=tuple(rewritten),
        deletes=removed,
        unchanged=unchanged,
    )


def _apply_write_plan(
    engine: Engine, *, scope: Scope, write_plan: _WritePlan, created_at: str
) -> None:
    """Write one plan inside the repository's one write transaction.

    Args:
        engine: Engine the transaction is opened on.
        scope: Scope the removed rows are filtered by, so a delete cannot reach outside it.
        write_plan: Inserts, rewrites and deletes decided before the transaction opened.
        created_at: Timestamp text the inserts record.

    Raises:
        PassageWriteFailure: If the schema refuses a statement. The transaction is rolled back, so
            no passage row and no index row of this rebuild remains.
    """
    try:
        with write_transaction(engine) as connection:
            if write_plan.inserts:
                connection.execute(
                    insert(PASSAGES),
                    [
                        _insert_values(passage_id, chunk, created_at)
                        for passage_id, chunk in write_plan.inserts
                    ],
                )
            for passage_id, planned in write_plan.updates:
                # The X.04 `AFTER UPDATE OF text` trigger refreshes this row's index entry inside
                # this same transaction, so the text and its retrieval never disagree.
                connection.execute(
                    update(PASSAGES)
                    .where(PASSAGES.c.passage_id == passage_id)
                    .values(
                        span_start=planned.span.span_start,
                        span_end=planned.span.span_end,
                        locator=planned.locator,
                        text=planned.text,
                        content_hash=planned.content_hash,
                    )
                )
            if write_plan.deletes:
                connection.execute(
                    delete(PASSAGES).where(
                        *_scope_filter(scope),
                        PASSAGES.c.passage_id.in_(write_plan.deletes),
                    )
                )
    except IntegrityError as exc:
        raise PassageWriteFailure() from exc


def _insert_values(passage_id: str, chunk: _PlannedChunk, created_at: str) -> dict[str, object]:
    """Render the column values one passage insert binds.

    Args:
        passage_id: Identifier allocated for this boundary.
        chunk: Planned chunk and the source record whose scope it copies.
        created_at: Timestamp text the row records.

    Returns:
        Column name to value. The scope columns come from the source record's own row, which the
        rebuild read from the database, never from a caller.
    """
    return {
        "passage_id": passage_id,
        "owner_id": chunk.document.owner_id,
        "journey_id": chunk.document.journey_id,
        "source_id": chunk.passage.source_id,
        "source_version": chunk.passage.source_version,
        "chunk_index": chunk.passage.chunk_index,
        "span_start": chunk.passage.span.span_start,
        "span_end": chunk.passage.span.span_end,
        "locator": chunk.passage.locator,
        "text": chunk.passage.text,
        "content_hash": chunk.passage.content_hash,
        "created_at": created_at,
    }


def _stored_passage(row: RowMapping) -> _StoredPassage:
    """Narrow one stored row to the values a passage is compared and returned with.

    Args:
        row: Mapped row of ``_PASSAGE_SELECT``.

    Returns:
        The stored values, without proving the content hash against the text: a verify has to report
        an altered row rather than raise on it, so the proof happens in `_StoredPassage.to_record`.

    Raises:
        InvalidDocumentFailure: If a column does not hold the type its DDL declares. A NOT NULL
            column returning NULL is a schema-level defect, not a passage that drifted.
    """
    return _StoredPassage(
        passage_id=_stored_text(row["passage_id"], field="passage_id"),
        owner_id=_stored_text(row["owner_id"], field="owner_id"),
        journey_id=_optional_text(row["journey_id"], field="journey_id"),
        source_id=_stored_text(row["source_id"], field="source_id"),
        source_version=_stored_int(row["source_version"], field="source_version"),
        chunk_index=_stored_int(row["chunk_index"], field="chunk_index"),
        span_start=_stored_int(row["span_start"], field="span_start"),
        span_end=_stored_int(row["span_end"], field="span_end"),
        locator=_stored_text(row["locator"], field="locator"),
        text=_stored_text(row["text"], field="text"),
        content_hash=_stored_text(row["content_hash"], field="content_hash"),
        created_at=_stored_text(row["created_at"], field="created_at"),
    )


def _drift(
    plans: Sequence[PlannedPassage], stored: Sequence[_StoredPassage]
) -> tuple[PassageDrift, ...]:
    """Compare a plan with the stored rows of one scope.

    Args:
        plans: Chunks the current source versions produce.
        stored: Rows the scope stores.

    Returns:
        One entry per missing boundary, one per row the plan does not produce, and one per boundary
        whose stored text, offsets or locator differ, sorted by source, version, chunk and kind.
    """
    planned = {plan.boundary().key: plan for plan in plans}
    stored_by_key = {row.key: row for row in stored}
    drift: list[PassageDrift] = []
    for key, plan in planned.items():
        row = stored_by_key.get(key)
        if row is None:
            drift.append(
                PassageDrift(
                    kind=PassageDriftKind.MISSING,
                    source_id=key[0],
                    source_version=key[1],
                    chunk_index=key[2],
                    passage_id=None,
                )
            )
        elif not row.matches(plan):
            drift.append(
                PassageDrift(
                    kind=PassageDriftKind.STALE_TEXT,
                    source_id=key[0],
                    source_version=key[1],
                    chunk_index=key[2],
                    passage_id=row.passage_id,
                )
            )
    for key, row in stored_by_key.items():
        if key not in planned:
            drift.append(
                PassageDrift(
                    kind=PassageDriftKind.EXTRA,
                    source_id=key[0],
                    source_version=key[1],
                    chunk_index=key[2],
                    passage_id=row.passage_id,
                )
            )
    return tuple(sorted(drift, key=lambda entry: entry.order_key))


def _stored_text(value: object, *, field: str) -> str:
    """Narrow one stored column to the text its schema declares.

    Args:
        value: Value read from a mapped row.
        field: Column name, reported as the failure's allowlisted detail.

    Returns:
        The text value.

    Raises:
        InvalidDocumentFailure: If the column does not hold text. The message names the column and
            never the value.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            "a stored passage column does not hold the text its schema declares", field=field
        )
    return value


def _optional_text(value: object, *, field: str) -> str | None:
    """Narrow one nullable stored column to text or `None`.

    Args:
        value: Value read from a mapped row.
        field: Column name, reported as the failure's allowlisted detail.

    Returns:
        The text value, or `None` when the column is NULL.

    Raises:
        InvalidDocumentFailure: If the column holds neither text nor NULL.
    """
    if value is None:
        return None
    return _stored_text(value, field=field)


def _stored_int(value: object, *, field: str) -> int:
    """Narrow one stored column to the integer its schema declares.

    Args:
        value: Value read from a mapped row.
        field: Column name, reported as the failure's allowlisted detail.

    Returns:
        The integer value.

    Raises:
        InvalidDocumentFailure: If the column holds anything else. A stored boolean is refused too,
            because `bool` is an `int` subclass and no version, offset or index is a flag.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidDocumentFailure(
            "a stored passage column does not hold the integer its schema declares", field=field
        )
    return value
