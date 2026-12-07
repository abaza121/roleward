"""SQLite persistence for source-pack preparation and the notebook selection revision.

The engine needs four things from this adapter: the captured source documents of one scope, the
current `LessonSourcePack` versions, the one notebook row of a journey, and the snapshot identifiers
the learner excluded for that journey. It also stores and lists the journey's private notes
(I5.14). This adapter supplies exactly those behind the runtime's `NotebookLibrary` protocol, so the
engine holds no SQL and no driver (ADR-001).

What it reuses
--------------
`SqliteRecordStore` is the one authoritative record path: a source is a `RecordType.SOURCE` row
and a pack is a `RecordType.PACK` row, both already versioned, scoped and hash-verified by the
store. The adapter adds no table, no migration and no second version rule. A pack is written
with the version its payload names, and the committed row is read back to prove the two agree;
a source is written once, and a second document under the same `source:<uuid7>` identifier with
different content is refused, because a captured source has exactly one immutable version
(Engine Spec §3.1). A committed fixture records its digest as `sha256:<hex>`, so `store_source`
normalises that display form to the engine's bare hexadecimal digest before it compares or writes
anything: the fixture keeps its bytes, the passage index can re-verify the stored text, and an
identical replay of a fixture source stays a no-op rather than looking like changed content.

The notebook projection
-----------------------
`notebooks` is the one table this adapter reads and writes directly, because I3.03 owns the
selection revision and no record port exposes it. Both statements are parameterised and filtered by
owner and journey inside the statement, never after the fetch. `selected_snapshot_ids` and
`excluded_snapshot_ids` are decoded as JSON lists of `source:<uuid7>` values, and a malformed column
is a typed document failure rather than a skipped exclusion: silently ignoring an exclusion would
put a deselected source back in front of the learner (LKRES §6).

`commit_notebook` writes the whole revised selection in one statement: an insert for a first
revision, and otherwise an update whose `WHERE` clause carries the expected version beside the
scope. The version advances inside that statement, so one call can add and exclude, a partial
revision cannot be observed and a citation can pin the version it read. Zero matched rows means the
stored version is not the expected one; this adapter then raises the typed `STALE_VERSION` failure
naming both versions and the write transaction rolls back, so nothing of the revision remains. The
row's primary key is the journey, so an insert succeeds only for a journey that has no notebook
yet; a row that already exists, and a journey outside the scope, are refused rather than duplicated.

Every snapshot a revision names is resolved inside the caller's owner and journey scope before the
row is written. A snapshot another journey captured and a snapshot nothing holds both match no row,
so they raise the identical `NotFoundFailure` and a selection cannot be used to learn whether an
identifier exists elsewhere (D-06/T22). A row that does match the scope must still decode as a
captured source document, which is the capture-state half of the check.

Transaction boundary
--------------------
`source_records`, `packs`, `notebook_exclusions`, `current_notebook`, `stored_note`, `notes` and
`reference_exists` run in the store's deferred read transaction. `store_source`, `commit_pack`,
`commit_notebook` and `commit_note` use the store's own write transaction, which is the codebase's
only `BEGIN IMMEDIATE`; this adapter opens no transaction of its own and never holds one across the
engine's coverage or research work.

Private notes
-------------
A note is a `RecordType.NOTE` row in the same `records` table as every other versioned record, so
this adapter adds no table, no column and no migration for it. `commit_note` writes the note and the
notebook version that references it in one `BEGIN IMMEDIATE`: a note the notebook does not reference
is unreachable through the notes panel, and a notebook referencing a note nothing stores is a
dangling reference, so the two land together or not at all. `notes` orders by the stored commit
instant descending with the identifier as the tie-break, because a note carries no timestamp of its
own and row metadata is where its order comes from (plan §6.2). A note removed with its journey is
absent by construction: `records.journey_id` cascades.

What this adapter does not do
-----------------------------
It does not chunk, search or rank passages: the I3.02 index owns that. It does not decide which
sources a notebook selects, prepare or refresh a pack, or read a clock: the operation supplies the
revised payload, the expected version and the commit timestamp. It mints no identifier.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, cast

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, Connection, Engine, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import NOTEBOOKS, RECORDS
from roleward.adapters.persistence.sqlite.store import (
    _RECORD_SELECT,  # pyright: ignore[reportPrivateUsage]
    SqliteRecordStore,
    _decode_record,  # pyright: ignore[reportPrivateUsage]
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _scope_filter,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_record_version,
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import NoteId, SourceId
from roleward.engine.contracts.notebook import (
    LearningNotebook,
    LessonSourcePack,
    NotebookNote,
    SourcePackRef,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.contracts.sources import normalise_content_hash
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.notebook import StoredNote, StoredNotebook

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

#: Safe text a stored notebook selection column that does not decode carries.
INVALID_SELECTIONS_MESSAGE: Final[str] = (
    "the stored notebook selection is not a list of source:<uuid7> identifiers, so the selection "
    "cannot be applied"
)

#: Safe text a stored notebook active-pack column that does not decode carries.
INVALID_ACTIVE_PACKS_MESSAGE: Final[str] = (
    "the stored notebook active packs are not a list of pack:<uuid7> references with one version "
    "each, so the pinned packs cannot be read"
)

#: Safe text a stored notebook row that is not one coherent selection carries.
INVALID_NOTEBOOK_MESSAGE: Final[str] = (
    "the stored notebook row is not one coherent selection, so the current notebook cannot be read"
)

#: Safe text a stored notebook note-reference column that does not decode carries.
INVALID_NOTE_IDS_MESSAGE: Final[str] = (
    "the stored notebook note references are not a list of note:<uuid7> identifiers, so the notes "
    "the notebook references cannot be read"
)

#: Safe text a committed payload whose version disagrees with its row carries.
PACK_VERSION_MESSAGE: Final[str] = (
    "the committed pack row version disagrees with the version its payload names, so a later read "
    "would report a version the pack does not carry"
)

#: Grammar of one notebook snapshot identifier, applied here so no second spelling of it exists.
_SOURCE_ID_ADAPTER: Final[TypeAdapter[str]] = TypeAdapter(SourceId)

#: Grammar of the notebook's pinned pack references, applied here rather than trusted.
_PACK_REFS_ADAPTER: Final[TypeAdapter[tuple[SourcePackRef, ...]]] = TypeAdapter(
    tuple[SourcePackRef, ...]
)

#: Grammar of the notebook's private note references, applied here rather than trusted.
_NOTE_IDS_ADAPTER: Final[TypeAdapter[tuple[NoteId, ...]]] = TypeAdapter(tuple[NoteId, ...])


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
        # A committed fixture records its digest as `sha256:<hex>` while the engine stores and
        # re-verifies the bare hexadecimal form, so the proposed record is normalised before the
        # replay comparison and the write: an identical replay of a fixture source must not look
        # like changed content, and the passage index must be able to re-verify the stored text.
        captured = _engine_form(record)
        # Read before writing: an identical replay is a no-op, and a different document under the
        # same identifier is refused before any row is written.
        stored = self._existing(scope, captured.snapshot.id)
        if stored is not None:
            if stored == captured:
                return False
            raise _immutable_source(captured.snapshot.id)
        try:
            self._records.put(
                scope, captured.snapshot.id, captured, created_at=created_at, expected_version=None
            )
        except ConflictFailure as error:
            # Two preparations raced to capture the same snapshot. The loser re-reads the winner;
            # identical content is the same commit, different content is the immutability refusal.
            replayed = self._existing(scope, captured.snapshot.id)
            if replayed is not None and replayed == captured:
                return False
            raise _immutable_source(captured.snapshot.id) from error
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
        return _snapshot_ids(
            row[0], message=INVALID_EXCLUSIONS_MESSAGE, field="excluded_snapshot_ids"
        )

    def current_notebook(self, scope: Scope) -> StoredNotebook | None:
        """Read the one notebook row of a journey with the version it carries.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            The stored selection and its optimistic version, or `None` when this scope holds no
            notebook row. A journey that does not exist and a journey of another owner return the
            same `None`, so the read is not an existence oracle (D-06).

        Raises:
            ValueError: If the scope names no journey; a notebook belongs to exactly one journey.
            InvalidDocumentFailure: If the stored row is not one coherent `LearningNotebook` beside
                a positive version, or a column is malformed.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a notebook is read for one journey-scoped selection")
        statement = select(
            NOTEBOOKS.c.plan_id,
            NOTEBOOKS.c.plan_version,
            NOTEBOOKS.c.selected_snapshot_ids,
            NOTEBOOKS.c.excluded_snapshot_ids,
            NOTEBOOKS.c.active_packs,
            NOTEBOOKS.c.note_ids,
            NOTEBOOKS.c.version,
        ).where(*_scope_predicates(scope))
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return _stored_notebook(journey_id, row)

    def commit_notebook(
        self,
        scope: Scope,
        notebook: LearningNotebook,
        *,
        expected_version: int | None,
        created_at: datetime,
    ) -> int:
        """Commit one new version of the journey's notebook row in one statement.

        Args:
            scope: Owner and journey the notebook is scoped to; both are written from here, never
                from the payload.
            notebook: The whole revised selection. Its selected and excluded sets are written
                together, so no reader can observe half a revision.
            expected_version: Version the caller read, or `None` when it asserts the journey has no
                notebook yet.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            The committed version: `1` for a first revision, otherwise `expected_version + 1`.

        Raises:
            ConflictFailure: If the stored version differs from `expected_version`, including a
                first revision for a journey that already has a notebook. Both versions travel in
                the details and the write is rolled back, so nothing is written.
            NotFoundFailure: If the journey is not visible in the scope, so no notebook can be
                created for it, or if a snapshot the revision names is not a captured source this
                owner and journey scope holds. Both are the identical failure an unknown identifier
                raises (D-06/T22), and nothing is written.
            InvalidDocumentFailure: If a source row the scope holds no longer decodes as the
                captured source document, so its capture state cannot be applied.
            ValueError: If the scope names no journey, the payload names another journey, the
                expected version is not positive, or `created_at` is naive.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a notebook is written for one journey-scoped selection")
        if notebook.journey_id != journey_id:
            raise ValueError("a committed notebook is the journey's own selection")
        if expected_version is not None and (
            type(expected_version) is not int or expected_version < 1
        ):
            raise ValueError("an expected notebook version is a positive integer, or None")
        with write_transaction(self._engine) as connection:
            if expected_version is None and not _journey_in_scope(connection, scope):
                # The foreign key proves only that the journey exists, not that it is this owner's,
                # so binding a first notebook to someone else's journey is refused as the same
                # not-found a foreign read raises (D-06). The update path needs no separate check:
                # its scope predicate already excludes every row this owner cannot see.
                raise NotFoundFailure()
            # The snapshot resolution runs before the statement: a revision naming a snapshot this
            # scope does not hold is refused before the guarded statement can move the version.
            _require_captured_sources(connection, scope, notebook)
            return _write_notebook_version(
                connection,
                scope,
                notebook,
                expected_version=expected_version,
                created_at=created_at,
            )

    def stored_note(self, scope: Scope, note_id: NoteId) -> StoredNote:
        """Read one stored private note with the version it carries.

        Args:
            scope: Owner and journey-scoped authorisation.
            note_id: `note:<uuid7>` identifier to read.

        Returns:
            The stored note beside its current version.

        Raises:
            NotFoundFailure: If the identifier is not a note this scope holds. A note of another
                owner or journey and an unknown identifier raise the identical failure, because the
                statement filters on the scope and no second lookup distinguishes them (D-06/T22).
            InvalidDocumentFailure: If the row does not decode as a `NotebookNote`, or its stored
                type is not `note`.
            ValueError: If the scope names no journey; a note belongs to exactly one journey.
        """
        if scope.journey_id is None:
            raise ValueError("a note is read for one journey-scoped note")
        return _stored_note(
            self._records.read(scope, note_id),
        )

    def notes(self, scope: Scope) -> tuple[StoredNote, ...]:
        """Return the private notes this scope's journey holds, newest first.

        Newest first is the stored commit instant, descending, with the record identifier ascending
        as the tie-break. Two notes committed at one instant therefore still have one fixed order,
        so two reads of an unchanged journey return the same listing rather than an order the
        database happened to pick.

        Args:
            scope: Owner and journey-scoped authorisation.

        Returns:
            One entry per stored note, newest first; empty for a journey that holds none.

        Raises:
            ValueError: If the scope names no journey; a note belongs to exactly one journey.
            InvalidDocumentFailure: If a stored row does not decode as a `NotebookNote`.
        """
        if scope.journey_id is None:
            raise ValueError("notes are listed for one journey-scoped note")
        statement = _RECORD_SELECT.where(
            *_scope_filter(scope),
            RECORDS.c.record_type == RecordType.NOTE.value,
            RECORDS.c.superseded_by.is_(None),
        ).order_by(RECORDS.c.created_at.desc(), RECORDS.c.record_id)
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement).all()
        return tuple(_stored_note(_decode_record(row)) for row in rows)

    def reference_exists(self, scope: Scope, reference: str) -> bool:
        """Report whether one optional reference a note names is held inside the scope.

        The statement carries the scope predicates and the current-version predicate, so a
        reference of another owner, another journey or an older superseded version matches no row.
        The answer is a boolean rather than a decoded payload: the caller needs existence and the
        note stores only the identifier, so decoding a snapshot or an objective here would read
        more than the save needs.

        Args:
            scope: Owner and journey-scoped authorisation.
            reference: `source:<uuid7>` or `objective:<slug>` value the note names.

        Returns:
            True only when this scope holds a current record under that identifier.

        Raises:
            ValueError: If the scope names no journey; a note belongs to exactly one journey.
        """
        if scope.journey_id is None:
            raise ValueError("a note reference is resolved for one journey-scoped note")
        statement = (
            select(RECORDS.c.record_id)
            .where(
                *_scope_filter(scope),
                RECORDS.c.record_id == reference,
                RECORDS.c.superseded_by.is_(None),
            )
            .limit(1)
        )
        with read_transaction(self._engine) as connection:
            return connection.execute(statement).scalar_one_or_none() is not None

    def commit_note(
        self,
        scope: Scope,
        note: NotebookNote,
        *,
        expected_version: int | None,
        notebook: LearningNotebook | None,
        expected_notebook_version: int | None,
        created_at: datetime,
    ) -> int:
        """Commit one note version and, when given, the notebook version that references it.

        One `BEGIN IMMEDIATE` covers both writes, so a note and the notebook version that references
        it land together or not at all. The note is written first: a notebook row reference is only
        meaningful once the note it names exists, and a refusal on either write rolls both back.

        Args:
            scope: Owner and journey the note belongs to.
            note: The note payload to store.
            expected_version: Version the caller read, or `None` when it asserts none exists.
            notebook: The notebook payload to write, or `None` to write the note alone.
            expected_notebook_version: Version of the notebook row the payload replaces.
            created_at: Commit timestamp supplied by the operation's clock.

        Returns:
            The committed note version.

        Raises:
            ConflictFailure: If either expected version does not match what is stored. Both
                versions travel in the details and the whole write is rolled back.
            NotFoundFailure: If the journey is not visible in the scope.
            InvalidDocumentFailure: If a stored row no longer decodes, or the committed version
                disagrees with the version the payload was built for.
            ValueError: If the scope names no journey, a payload and its expected version disagree
                about being present, or `created_at` is naive.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a note is written for one journey-scoped note")
        if (notebook is None) != (expected_notebook_version is None):
            raise ValueError(
                "a notebook payload and the version it replaces are written together, or neither "
                "is written"
            )
        committed = 0
        with write_transaction(self._engine) as connection:
            if not _journey_in_scope(connection, scope):
                raise NotFoundFailure()
            committed = write_record_version(
                connection,
                scope,
                note.id,
                note,
                created_at=created_at,
                expected_version=expected_version,
            )
            if notebook is not None and expected_notebook_version is not None:
                _write_notebook_version(
                    connection,
                    scope,
                    notebook,
                    expected_version=expected_notebook_version,
                    created_at=created_at,
                )
        return committed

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


def _write_notebook_version(
    connection: Connection,
    scope: Scope,
    notebook: LearningNotebook,
    *,
    expected_version: int | None,
    created_at: datetime,
) -> int:
    """Write one notebook row version on a connection the caller already holds open.

    Lifted out of `commit_notebook` so a note save can write the notebook version that references
    the note inside the transaction that writes the note itself. Both callers therefore run the same
    guarded statement, the same integrity-error mapping and the same version arithmetic, so neither
    can drift from the other and there is no second copy of the revision rules.

    Args:
        connection: Connection inside the caller's write transaction, under the write lock the
            caller took, so no other writer can move the version between the check and the update.
        scope: Owner and journey the row is scoped to and written from; never a payload value.
        notebook: The whole revised selection.
        expected_version: Version the caller read, or `None` to insert a first revision.
        created_at: Commit timestamp supplied by the caller's clock.

    Returns:
        The committed version: `1` for a first revision, otherwise `expected_version + 1`.

    Raises:
        ConflictFailure: If the stored version differs from `expected_version`, including a first
            revision for a journey that already has a notebook. Both versions travel in the details
            and the caller's transaction is rolled back.
        NotFoundFailure: If the insert is refused and this scope sees no row, which is the same
            failure an unknown or foreign journey raises (D-06/T22).
        ValueError: If the scope names no journey. An expected version outside the positive
            integers is refused by the caller that validated it.
    """
    journey_id = scope.journey_id
    if journey_id is None:
        raise ValueError("a notebook is written for one journey-scoped selection")
    version = 1 if expected_version is None else expected_version + 1
    values: dict[str, object] = {
        "owner_id": scope.owner_id,
        "plan_id": notebook.plan_id,
        "plan_version": notebook.plan_version,
        "selected_snapshot_ids": list(notebook.selected_snapshot_ids),
        "excluded_snapshot_ids": list(notebook.excluded_snapshot_ids),
        "active_packs": [
            {"pack_id": reference.pack_id, "version": reference.version}
            for reference in notebook.active_packs
        ],
        "note_ids": list(notebook.note_ids),
        "updated_at": _timestamp_text(created_at),
        "version": version,
    }
    statement = (
        insert(NOTEBOOKS).values(journey_id=journey_id, **values)
        if expected_version is None
        else update(NOTEBOOKS)
        .where(*_scope_predicates(scope), NOTEBOOKS.c.version == expected_version)
        .values(**values)
    )
    try:
        matched = connection.execute(statement).rowcount
    except IntegrityError as error:
        # The row is keyed by the journey, so a refused insert means the journey already has a
        # notebook this scope cannot see (primary key), or the journey is not one of this owner's
        # (foreign key). A visible row is the lost create race; otherwise the two invisible cases
        # are reported as the one not-found a read would raise.
        visible = _visible_version(connection, scope)
        if visible is None:
            raise NotFoundFailure() from error
        raise ConflictFailure(expected_version=0, actual_version=visible) from error
    if matched != 1:
        # The guarded statement matched nothing, so the stored version is not the expected one.
        # Raising here rolls the caller's write transaction back: no half of the revision lands.
        visible = _visible_version(connection, scope)
        raise ConflictFailure(
            expected_version=0 if expected_version is None else expected_version,
            actual_version=0 if visible is None else visible,
        )
    return version


def _stored_note(record: StoredRecord[StrictModel]) -> StoredNote:
    """Narrow one stored record to the versioned note the notes surface reads.

    Args:
        record: Record the store decoded for a `note:<uuid7>` identifier.

    Returns:
        The note payload beside the row version it was read at.

    Raises:
        InvalidDocumentFailure: If the record is not a `note` type, or its payload is not a
            `NotebookNote`. Both are stored-content defects, never caller outcomes.
    """
    if record.record_type is not RecordType.NOTE:
        # A `note:<uuid7>` identifier whose row stores another type is refused rather than read as
        # a note: the identifier prefix and the stored type must agree about what this is.
        raise InvalidDocumentFailure(
            "a note identifier is stored under a record type that is not a note",
            record_id=record.record_id,
            field="record_type",
        )
    if not isinstance(record.payload, NotebookNote):
        raise InvalidDocumentFailure(
            "a stored note row does not decode as a NotebookNote",
            record_id=record.record_id,
            field="payload",
        )
    return StoredNote(note=record.payload, version=record.version)


def _engine_form(record: CapturedSourceRecord) -> CapturedSourceRecord:
    """Return the captured record with its content hash in the engine's bare hexadecimal form.

    The frozen evaluation registry records a snapshot digest as `sha256:<hex>` for readability,
    while the engine stores and re-verifies the bare form, so this is the write boundary that makes
    a committed fixture source storable and indexable without rewriting the fixture. Only the
    snapshot's content hash changes: every other field, and every already-bare digest, is returned
    exactly as proposed, so an ingested source's stored payload is untouched.

    Args:
        record: Captured source document exactly as the caller or a fixture proposed it.

    Returns:
        The record with `snapshot.content_hash` normalised, or the same record when it is already
        in the engine form.
    """
    snapshot = record.snapshot
    normalised = normalise_content_hash(snapshot.content_hash)
    if normalised == snapshot.content_hash:
        return record
    normalised_snapshot = snapshot.model_copy(update={"content_hash": normalised})
    return record.model_copy(update={"snapshot": normalised_snapshot})


def _require_captured_sources(
    connection: Connection, scope: Scope, notebook: LearningNotebook
) -> None:
    """Prove every snapshot a notebook revision names is a captured source this scope holds.

    The lookup runs on the connection that is about to write the row, so the capture state the
    revision was checked against is the one the commit observes, and a refused revision writes
    nothing. It is scope-filtered inside the statement: a snapshot another journey captured and a
    snapshot nothing holds both match no row, so they raise the identical `NotFoundFailure` and a
    selection is not an existence oracle (D-06/T22). The scope resolution comes first, then the
    capture state, because a row that does match the scope must still decode as the captured source
    document; that decode is the same stored-content check every scoped source read applies.

    Args:
        connection: Connection inside the notebook write transaction.
        scope: Owner and journey the revision is written inside.
        notebook: Whole revised selection whose selected and excluded snapshots are named.

    Returns:
        Nothing; the caller writes the row.

    Raises:
        NotFoundFailure: If a named snapshot resolves to no captured source in the caller's scope.
        InvalidDocumentFailure: If a matching source row does not decode as the captured source
            document, or its stored content no longer matches the hash it was committed with.
    """
    identifiers = (*notebook.selected_snapshot_ids, *notebook.excluded_snapshot_ids)
    if not identifiers:  # A revision always names one; the guard stays total for direct callers.
        return
    statement = _RECORD_SELECT.where(
        *_scope_filter(scope),
        RECORDS.c.record_id.in_(identifiers),
        RECORDS.c.superseded_by.is_(None),
    )
    # Decoding every matching row is the capture-state half: the row must be the captured source
    # document, not merely a record that happens to carry a `source:<uuid7>` identifier.
    captured = {
        _captured_source(_decode_record(row)).snapshot.id
        for row in connection.execute(statement).all()
    }
    missing = set(identifiers) - captured
    if missing:
        # The one exit for both "another journey captured it" and "nothing captured it": no
        # fallback lookup may be added here without breaking the no-existence-oracle rule (D-06).
        raise NotFoundFailure()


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


def _snapshot_ids(value: object, *, message: str, field: str) -> tuple[SourceId, ...]:
    """Decode one stored notebook snapshot column into validated identifiers.

    Args:
        value: JSON value the driver returned for a notebook identifier column.
        message: Safe text this column's malformed value carries, so the refusal names the column
            the reader was decoding.
        field: Column name reported in the failure details.

    Returns:
        The identifiers in stored order, each once.

    Raises:
        InvalidDocumentFailure: If the value is not a list of `source:<uuid7>` strings or repeats an
            identifier. A malformed column cannot be ignored, because ignoring an exclusion would
            return a deselected source to retrieval and ignoring a selection would hide one.
    """
    # The column is untrusted stored JSON: every entry is validated and a duplicate is refused
    # rather than deduplicated silently, because a deduplicated selection is not the one stored.
    if not isinstance(value, list):
        raise InvalidDocumentFailure(message, field=field)
    entries = cast(list[object], value)
    decoded: list[SourceId] = []
    for entry in entries:
        try:
            identifier = _SOURCE_ID_ADAPTER.validate_python(entry)
        except ValidationError as error:
            raise InvalidDocumentFailure(message, field=field) from error
        if identifier in decoded:
            raise InvalidDocumentFailure(message, field=field)
        decoded.append(identifier)
    return tuple(decoded)


def _stored_notebook(journey_id: str, row: RowMapping) -> StoredNotebook:
    """Decode one notebook row into its payload and optimistic version.

    Args:
        journey_id: Journey the scope read the row for; the scope predicate already matched it.
        row: Mapping of the selected columns, whose values are untrusted JSON until validated here.

    Returns:
        The notebook payload beside the version the row carries.

    Raises:
        InvalidDocumentFailure: If a column is malformed or the payload is not one coherent
            `LearningNotebook`. A malformed row is never read as an empty notebook, because an
            empty selection would return excluded sources to retrieval.
    """
    try:
        notebook = LearningNotebook(
            journey_id=journey_id,
            plan_id=_required_text(row["plan_id"], "plan_id"),
            plan_version=_positive_int(row["plan_version"], "plan_version"),
            selected_snapshot_ids=_snapshot_ids(
                row["selected_snapshot_ids"],
                message=INVALID_SELECTIONS_MESSAGE,
                field="selected_snapshot_ids",
            ),
            excluded_snapshot_ids=_snapshot_ids(
                row["excluded_snapshot_ids"],
                message=INVALID_EXCLUSIONS_MESSAGE,
                field="excluded_snapshot_ids",
            ),
            active_packs=_pack_references(row["active_packs"]),
            note_ids=_note_ids(row["note_ids"]),
        )
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_NOTEBOOK_MESSAGE, field="notebooks") from error
    return StoredNotebook(notebook=notebook, version=_positive_int(row["version"], "version"))


def _pack_references(value: object) -> tuple[SourcePackRef, ...]:
    """Decode the notebook's pinned pack references.

    Args:
        value: JSON value the driver returned for `notebooks.active_packs`.

    Returns:
        One reference per pinned pack, in stored order, each already validated by its contract.

    Raises:
        InvalidDocumentFailure: If the column is not a list of `pack:<uuid7>` references carrying a
            positive version. A pack pin that cannot be read is not silently dropped, because a
            notebook without its pin would look like one that pins nothing.
    """
    if not isinstance(value, list):
        raise InvalidDocumentFailure(INVALID_ACTIVE_PACKS_MESSAGE, field="active_packs")
    entries = cast(list[object], value)
    try:
        return _PACK_REFS_ADAPTER.validate_python(entries)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_ACTIVE_PACKS_MESSAGE, field="active_packs") from error


def _note_ids(value: object) -> tuple[NoteId, ...]:
    """Decode the notebook's private note references.

    Args:
        value: JSON value the driver returned for `notebooks.note_ids`.

    Returns:
        The `note:<uuid7>` identifiers in stored order, each already validated by its grammar.

    Raises:
        InvalidDocumentFailure: If the column is not a list of `note:<uuid7>` identifiers. A note
            reference that cannot be read is never dropped silently.
    """
    if not isinstance(value, list):
        raise InvalidDocumentFailure(INVALID_NOTE_IDS_MESSAGE, field="note_ids")
    entries = cast(list[object], value)
    try:
        return _NOTE_IDS_ADAPTER.validate_python(entries)
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_NOTE_IDS_MESSAGE, field="note_ids") from error


def _required_text(value: object, field: str) -> str:
    """Return one stored notebook text column.

    Args:
        value: Raw column value.
        field: Column name reported in the failure.

    Returns:
        The stored text.

    Raises:
        InvalidDocumentFailure: If the column is not text.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(f"the stored {field} is not text", field=field)
    return value


def _positive_int(value: object, field: str) -> int:
    """Return one stored notebook integer column that must be positive.

    Args:
        value: Raw column value.
        field: Column name reported in the failure.

    Returns:
        The stored integer.

    Raises:
        InvalidDocumentFailure: If the value is not an integer or not positive. A boolean is
            refused explicitly because Python makes it an `int` subclass.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidDocumentFailure(f"the stored {field} is not a positive integer", field=field)
    return value


def _visible_version(connection: Connection, scope: Scope) -> int | None:
    """Read the notebook version a scope sees, inside an open write transaction.

    Args:
        connection: Connection the guarded write ran on, so the read sees the same instant.
        scope: Owner and journey-scoped authorisation.

    Returns:
        The stored version, or `None` when the scope holds no notebook row. The version is read in
        the transaction that already holds the write lock, so it cannot move under the caller.

    Raises:
        InvalidDocumentFailure: If the stored version column is not a positive integer.
    """
    statement = select(NOTEBOOKS.c.version).where(*_scope_predicates(scope))
    row = connection.execute(statement).one_or_none()
    if row is None:
        return None
    return _positive_int(row[0], "version")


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
