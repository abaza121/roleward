"""SQLite persistence for source-pack preparation: captured sources, packs and notebook exclusions.

The engine's `prepare_source_pack` operation needs three things from storage: the captured source
documents of one scope, the current `LessonSourcePack` versions, and the snapshot identifiers the
learner excluded for the journey. This adapter supplies exactly those behind the runtime's
`NotebookLibrary` protocol, so the engine holds no SQL and no driver (ADR-001).

What it reuses
--------------
`SqliteRecordStore` is the one authoritative record path: a source is a `RecordType.SOURCE` row
and a pack is a `RecordType.PACK` row, both already versioned, scoped and hash-verified by the
store. The adapter adds no table, no migration and no second version rule. A pack is written
with the version its payload names, and the committed row is read back to prove the two agree;
a source is written once, and a second document under the same `source:<uuid7>` identifier with
different content is refused, because a captured source has exactly one immutable version
(Engine Spec §3.1).

The notebook projection
-----------------------
`notebooks` is the one table this adapter reads directly, because I3.03 owns the selection
revision that writes it and no port exposes it yet. The read is a parameterised statement
filtered by owner and journey inside the statement, never after the fetch.
`excluded_snapshot_ids` is decoded as a JSON list of `source:<uuid7>` values and a malformed
column is a typed document failure rather than a skipped exclusion: silently ignoring an
exclusion would put a deselected source back in front of the learner (LKRES §6).

Transaction boundary
--------------------
`source_records`, `packs` and `notebook_exclusions` run in the store's deferred read transaction.
`store_source` and `commit_pack` call the store's own write path, which is the codebase's only
`BEGIN IMMEDIATE`; this adapter opens no transaction of its own and never holds one across the
engine's coverage or research work.

What this adapter does not do
-----------------------------
It does not chunk, search or rank passages: the I3.02 index owns that. It does not revise the
notebook selection: I3.03 owns `select_notebook_sources`. It mints no identifier and reads no clock;
both arrive from the operation.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, cast

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, Engine, select

from roleward.adapters.persistence.sqlite.metadata import NOTEBOOKS
from roleward.adapters.persistence.sqlite.store import SqliteRecordStore, read_transaction
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import SourceId
from roleward.engine.contracts.notebook import LessonSourcePack
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)

#: Safe text a second, different document under one captured source identifier carries.
IMMUTABLE_SOURCE_MESSAGE: Final[str] = (
    "a captured source has exactly one immutable version; a material change is a new "
    "source:<uuid7> snapshot, never a rewrite of this identifier"
)

#: Safe text a stored notebook exclusion column that does not decode carries.
INVALID_EXCLUSIONS_MESSAGE: Final[str] = (
    "the stored notebook exclusions are not a list of source:<uuid7> identifiers, so the selection "
    "cannot be applied"
)

#: Safe text a committed payload whose version disagrees with its row carries.
PACK_VERSION_MESSAGE: Final[str] = (
    "the committed pack row version disagrees with the version its payload names, so a later read "
    "would report a version the pack does not carry"
)

#: Grammar of one notebook exclusion, applied here so no second spelling of the identifier exists.
_SOURCE_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(SourceId)


class SqliteNotebookLibrary:
    """`NotebookLibrary` over the 0005 `records` and `notebooks` tables.

    One instance wraps one engine and holds no cached row, so it is safe to build per request while
    the engine and its pool are shared. It owns no clock and no identifier factory: the operation
    supplies both.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine and build the record store it delegates to.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine
        self._records = SqliteRecordStore(engine)

    def source_records(self, scope: Scope) -> tuple[CapturedSourceRecord, ...]:
        """Return the captured sources visible in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.

        Returns:
            The current captured source documents, in record-identifier order. The store has already
            re-verified each row's canonical content hash before returning it.

        Raises:
            InvalidDocumentFailure: If a stored `source` row does not decode as the captured source
                document this adapter reads.
        """
        return tuple(
            _captured_source(record) for record in self._records.list(scope, RecordType.SOURCE)
        )

    def store_source(
        self, scope: Scope, record: CapturedSourceRecord, *, created_at: datetime
    ) -> bool:
        """Capture one researched source, reusing an identical stored record.

        Args:
            scope: Owner and journey the source is scoped to.
            record: Snapshot metadata and the exact text that will be indexed.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            True when a new record was written, False when the identical document was already
            stored.

        Raises:
            InvalidDocumentFailure: If the identifier is stored with different content. A captured
                source is immutable, so a changed document is a new snapshot and this one is refused
                rather than overwritten.
            ValueError: If `created_at` is naive, a caller defect the store already states.
        """
        # Read before writing: an identical replay is a no-op, and a different document under the
        # same identifier is refused before any row is written.
        stored = self._existing(scope, record.snapshot.id)
        if stored is not None:
            if stored == record:
                return False
            raise _immutable_source(record.snapshot.id)
        try:
            self._records.put(
                scope, record.snapshot.id, record, created_at=created_at, expected_version=None
            )
        except ConflictFailure as error:
            # Two preparations raced to capture the same snapshot. The loser re-reads the winner;
            # identical content is the same commit, different content is the immutability refusal.
            replayed = self._existing(scope, record.snapshot.id)
            if replayed is not None and replayed == record:
                return False
            raise _immutable_source(record.snapshot.id) from error
        return True

    def packs(self, scope: Scope) -> tuple[LessonSourcePack, ...]:
        """Return the current source-pack versions visible in one scope.

        Args:
            scope: Owner and journey the caller is authorised for.

        Returns:
            The current pack payloads, in record-identifier order. Superseded versions are history
            and are not listed; I3.05 and a citation read them by exact version.

        Raises:
            InvalidDocumentFailure: If a stored `pack` row does not decode as a `LessonSourcePack`.
        """
        return tuple(_stored_pack(record) for record in self._records.list(scope, RecordType.PACK))

    def commit_pack(
        self,
        scope: Scope,
        pack: LessonSourcePack,
        *,
        expected_version: int | None,
        created_at: datetime,
    ) -> int:
        """Commit one new pack version under its own identifier.

        Args:
            scope: Owner and journey the pack is scoped to.
            pack: Validated pack payload whose `version` is the row version it must be stored as.
            expected_version: Version the caller read before building this pack, or `None` to
                create the identifier.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            The committed version, equal to `pack.version`.

        Raises:
            ConflictFailure: If the stored version differs from `expected_version`.
            InvalidDocumentFailure: If the committed row version differs from `pack.version`, so the
                payload and the row would describe two versions of one pack.
            ValueError: If `created_at` is naive, a caller defect the store already states.
        """
        committed = self._records.put(
            scope,
            pack.id,
            pack,
            created_at=created_at,
            expected_version=expected_version,
        )
        if committed != pack.version:
            raise _pack_version_failure(pack.id)
        # Read the committed row back: the store assigns the row version, so this proves the
        # payload it accepted carries exactly that version rather than a caller's claim about it.
        stored = self._records.read(scope, pack.id, committed).payload
        if not isinstance(stored, LessonSourcePack) or stored != pack:
            raise _pack_version_failure(pack.id)
        return committed

    def notebook_exclusions(self, scope: Scope) -> tuple[SourceId, ...]:
        """Return the snapshot identifiers the learner excluded for this journey.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The excluded identifiers in stored order. A journey with no notebook row returns an
            empty tuple, which is the correct state before a selection revision exists.

        Raises:
            ValueError: If the scope names no journey; a notebook belongs to exactly one journey, so
                an owner-scoped lookup has no single row to read.
            InvalidDocumentFailure: If the stored column is not a list of well-formed
                `source:<uuid7>` identifiers, so no exclusion can be silently dropped.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("notebook exclusions are read for one journey-scoped selection")
        statement = select(NOTEBOOKS.c.excluded_snapshot_ids).where(*_scope_predicates(scope))
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).one_or_none()
        if row is None:
            return ()
        return _snapshot_ids(row[0])

    def _existing(self, scope: Scope, source_id: SourceId) -> CapturedSourceRecord | None:
        """Read one captured source in the scope, or `None` when it is not stored.

        Args:
            scope: Owner and journey the caller is authorised for.
            source_id: Snapshot identifier to read.

        Returns:
            The stored captured source document, or `None` when the scope holds no such row.
        """
        try:
            stored = self._records.read(scope, source_id)
        except NotFoundFailure:
            return None
        return _captured_source(stored)


def _scope_predicates(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine a notebook read to its authorised scope.

    Args:
        scope: Owner and journey-scoped authorisation.

    Returns:
        The owner predicate and the journey predicate, applied inside the statement so a foreign
        row is never fetched and discarded.
    """
    predicates: list[ColumnElement[bool]] = [NOTEBOOKS.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(NOTEBOOKS.c.journey_id == scope.journey_id)
    return tuple(predicates)


def _captured_source(record: StoredRecord[StrictModel]) -> CapturedSourceRecord:
    """Narrow one stored record to the captured source document its type promises.

    Args:
        record: Record the store decoded for `RecordType.SOURCE`.

    Returns:
        The captured source document.

    Raises:
        InvalidDocumentFailure: If the payload is not a `CapturedSourceRecord`. The record type and
            its model are registered together, so this is a stored-content defect rather than a
            caller outcome.
    """
    if not isinstance(record.payload, CapturedSourceRecord):
        raise InvalidDocumentFailure(
            "a stored source row does not decode as the captured source document",
            record_id=record.record_id,
            field="payload",
        )
    return record.payload


def _stored_pack(record: StoredRecord[StrictModel]) -> LessonSourcePack:
    """Narrow one stored record to the source pack its type promises.

    Args:
        record: Record the store decoded for `RecordType.PACK`.

    Returns:
        The stored pack payload.

    Raises:
        InvalidDocumentFailure: If the payload is not a `LessonSourcePack`, a stored-content defect.
    """
    if not isinstance(record.payload, LessonSourcePack):
        raise InvalidDocumentFailure(
            "a stored pack row does not decode as a LessonSourcePack",
            record_id=record.record_id,
            field="payload",
        )
    return record.payload


def _snapshot_ids(value: object) -> tuple[SourceId, ...]:
    """Decode one stored notebook exclusion column into validated snapshot identifiers.

    Args:
        value: JSON value the driver returned for `notebooks.excluded_snapshot_ids`.

    Returns:
        The identifiers in stored order, each once.

    Raises:
        InvalidDocumentFailure: If the value is not a list of `source:<uuid7>` strings or repeats an
            identifier. A malformed exclusion cannot be ignored, because ignoring it would return a
            deselected source to retrieval.
    """
    # The column is untrusted stored JSON: every entry is validated and a duplicate is refused
    # rather than deduplicated silently, because a deduplicated selection is not the one stored.
    if not isinstance(value, list):
        raise InvalidDocumentFailure(INVALID_EXCLUSIONS_MESSAGE, field="excluded_snapshot_ids")
    entries = cast(list[object], value)
    decoded: list[SourceId] = []
    for entry in entries:
        try:
            identifier = _SOURCE_ID_ADAPTER.validate_python(entry)
        except ValidationError as error:
            raise InvalidDocumentFailure(
                INVALID_EXCLUSIONS_MESSAGE, field="excluded_snapshot_ids"
            ) from error
        if identifier in decoded:
            raise InvalidDocumentFailure(INVALID_EXCLUSIONS_MESSAGE, field="excluded_snapshot_ids")
        decoded.append(identifier)
    return tuple(decoded)


def _immutable_source(source_id: str) -> InvalidDocumentFailure:
    """Build the typed refusal for a second, different document under one source identifier.

    Args:
        source_id: Identifier the caller already holds, so naming it reveals nothing.

    Returns:
        The failure to raise at the call site.
    """
    return InvalidDocumentFailure(IMMUTABLE_SOURCE_MESSAGE, record_id=source_id, field="version")


def _pack_version_failure(pack_id: str) -> InvalidDocumentFailure:
    """Build the typed refusal for a committed pack row that disagrees with its payload.

    Args:
        pack_id: Identifier the caller already holds, so naming it reveals nothing.

    Returns:
        The failure to raise at the call site.
    """
    return InvalidDocumentFailure(PACK_VERSION_MESSAGE, record_id=pack_id, field="version")
