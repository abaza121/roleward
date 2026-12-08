"""SQLite persistence for materialised lesson versions and the passages they may cite.

The engine needs five things from this adapter: the newest lesson version of one activity, one
exact lesson version, an insert of the next version, the passages of the snapshots a pinned pack
version selected, and the captured source documents a citation resolves against. This adapter
supplies exactly those behind the runtime's `LessonStore` protocol, so the engine holds no SQL and
no driver (ADR-001).

What it reuses
--------------
`SqliteRecordStore` is the one authoritative record path: the activity, objective, rubric and pack
a lesson pins are ordinary `records` rows, already scoped, versioned and hash-verified by the store.
The `lessons` table is the frozen projection I3.05 owns, and `passages` is the derived index I3.02
owns; this adapter reads the rows with explicit column lists, filters owner and journey inside every
statement, and never re-chunks, re-ranks or re-writes either.

The citation manifest envelope
------------------------------
The frozen `lessons` table has a `citation_manifest` column and no column for the limited-mode
provenance I3.05 must record: the pinned pack's status, the caller's explicit acceptance and the
objectives the lesson is limited for. No migration is in this card's scope, so the column holds one
JSON object whose `citations` member is the claim-to-passage manifest and whose remaining members
are that provenance, exactly as `roleward.engine.runtime.lesson.lesson_manifest_document` builds it.
Every read decodes the same shape, and a row whose manifest is not that object is a typed document
failure rather than a lesson silently missing its acceptance.

Content hash
------------
`content_hash` is the SHA-256 of the canonical JSON encoding of the stored body, exercise and
manifest, computed by the engine's `lesson_content_hash`. The adapter recomputes it on every read
and compares it with the stored column, so a lesson row altered outside the commit path cannot be
read back as authoritative. The hash covers no version and no instant, so the same lesson content
at a different version keeps the same digest, and a changed lesson cannot.

One version, one insert
-----------------------
A lesson version is immutable. `commit_lesson` opens the repository's one write transaction, reads
the newest visible version for the activity, compares it with the caller's expectation, and then
inserts the new `(activity_id, version)` row. No statement updates or deletes a lesson. A stale
expectation is the typed `STALE_VERSION` refusal naming both versions and nothing is written; an
identifier whose lesson belongs to a journey outside the scope is the same `NotFoundFailure` a
foreign read raises (D-06).

What this adapter does not do
-----------------------------
It does not read a clock, choose a lesson version, call a model, chunk a source, prepare a pack or
mint an identifier: the operation supplies the lesson payload, the expected version and the commit
instant.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Final, cast

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, Connection, Engine, RowMapping, and_, func, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.metadata import LESSONS, PASSAGES
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    _journey_in_scope,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, RubricId, SpanId
from roleward.engine.contracts.notebook import (
    Citation,
    Lesson,
    LessonSourcePack,
    LessonSourcePackStatus,
    SourcePackRef,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.passages import PassageRecord
from roleward.engine.ports.store import (
    CapturedSourceRecord,
    ConflictFailure,
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.lesson import (
    LessonCommit,
    StoredLesson,
    lesson_content_hash,
    lesson_manifest_document,
)

#: Safe text a stored lesson manifest that is not the documented envelope carries.
INVALID_MANIFEST_MESSAGE: Final[str] = (
    "the stored lesson citation manifest is not the documented manifest object, so the lesson "
    "cannot be decoded with its pins and limited-mode provenance"
)

#: Safe text a stored lesson row that is not one coherent lesson carries.
INVALID_LESSON_MESSAGE: Final[str] = (
    "the stored lesson row is not one coherent frozen lesson, so it cannot be read as the version "
    "it claims"
)

#: Safe text a stored lesson whose content hash no longer describes its content carries.
LESSON_HASH_MESSAGE: Final[str] = (
    "the stored lesson content hash does not describe its stored body, exercise and manifest, so "
    "the row was changed outside the commit path"
)

#: Keys the manifest envelope declares; a different set is a stored-content defect.
_MANIFEST_KEYS: Final[frozenset[str]] = frozenset(
    {"accepted_limited_pack", "citations", "limited_objective_ids", "pack_status"}
)

#: Adapter that validates every stored citation against the citation contract.
_CITATIONS_ADAPTER: Final[TypeAdapter[tuple[Citation, ...]]] = TypeAdapter(tuple[Citation, ...])

#: Adapter that validates the limited-objective marks against the objective grammar.
_OBJECTIVE_IDS_ADAPTER: Final[TypeAdapter[tuple[ObjectiveId, ...]]] = TypeAdapter(
    tuple[ObjectiveId, ...]
)

#: Columns a lesson read selects, written out rather than `SELECT *` so a metadata change cannot
#: silently widen what this adapter decodes.
_LESSON_SELECT: Final = select(
    LESSONS.c.activity_id,
    LESSONS.c.version,
    LESSONS.c.owner_id,
    LESSONS.c.journey_id,
    LESSONS.c.pack_id,
    LESSONS.c.pack_version,
    LESSONS.c.objective_id,
    LESSONS.c.objective_version,
    LESSONS.c.rubric_id,
    LESSONS.c.rubric_version,
    LESSONS.c.body,
    LESSONS.c.exercise,
    LESSONS.c.citation_manifest,
    LESSONS.c.content_hash,
    LESSONS.c.created_at,
)

#: Columns a permitted-passage read selects, with the deterministic order the engine indexes by.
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


class SqliteLessonStore:
    """`LessonStore` over the 0005 `lessons` and `passages` tables.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock and no identifier factory.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0005.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine and build the record store it delegates captured-source reads to.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine
        self._records = SqliteRecordStore(engine)

    def current_lesson(self, scope: Scope, activity_id: ActivityId) -> StoredLesson | None:
        """Read the newest stored lesson version of one activity.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity whose newest lesson is read.

        Returns:
            The newest stored lesson row, or `None` when the scope holds no lesson for the
            activity. A lesson of another owner and no lesson are the same `None`.

        Raises:
            InvalidDocumentFailure: If the stored row does not decode or its content hash does not
                describe its stored content.
        """
        statement = (
            _LESSON_SELECT.where(*_lesson_scope(scope), LESSONS.c.activity_id == activity_id)
            .order_by(LESSONS.c.version.desc())
            .limit(1)
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        return None if row is None else _stored_lesson(row)

    def journey_lessons(self, scope: Scope) -> tuple[StoredLesson, ...]:
        """Read the newest stored lesson of every activity in the caller's journey.

        Plan generation reads this to tell the planner which objectives a materialised lesson
        already covered, so a regenerated plan proposes revision rather than a first pass. The read
        is scope-filtered inside the statement and returns lessons only: a taught objective is
        planning context, never evidence, a projection or a skill state (ADR-017).

        Args:
            scope: Owner and journey-scoped authorisation the caller holds.

        Returns:
            One row per activity that holds a lesson, newest commit first with the activity
            identifier breaking a tie, so two reads of one stored state answer the same tuple. A
            journey with no lesson, and a journey outside the scope, both answer an empty tuple.

        Raises:
            InvalidDocumentFailure: If a stored row does not decode or its content hash does not
                describe its stored content.
        """
        newest = (
            select(LESSONS.c.activity_id, func.max(LESSONS.c.version).label("version"))
            .where(*_lesson_scope(scope))
            .group_by(LESSONS.c.activity_id)
            .subquery()
        )
        statement = (
            _LESSON_SELECT.join(
                newest,
                and_(
                    LESSONS.c.activity_id == newest.c.activity_id,
                    LESSONS.c.version == newest.c.version,
                ),
            )
            .where(*_lesson_scope(scope))
            .order_by(LESSONS.c.created_at.desc(), LESSONS.c.activity_id)
        )
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement).mappings().all()
        return tuple(_stored_lesson(row) for row in rows)

    def stored_lesson(self, scope: Scope, activity_id: ActivityId, version: int) -> StoredLesson:
        """Read one exact lesson version inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity the lesson belongs to.
            version: Exact positive lesson version to read.

        Returns:
            The stored lesson row, with its content hash re-verified.

        Raises:
            NotFoundFailure: If no such version is visible in the scope. A foreign and an unknown
                version raise the identical failure.
            InvalidDocumentFailure: If the row does not decode or its content hash does not match.
            ValueError: If the version is not a positive integer.
        """
        _require_positive(version, "version")
        statement = _LESSON_SELECT.where(
            *_lesson_scope(scope),
            LESSONS.c.activity_id == activity_id,
            LESSONS.c.version == version,
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _stored_lesson(row)

    def commit_lesson(self, scope: Scope, request: LessonCommit) -> int:
        """Commit one new lesson version in the repository's one write transaction.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared lesson, its expected version and the caller's commit instant.

        Returns:
            The committed version, equal to `request.lesson.version`.

        Raises:
            ConflictFailure: If the newest visible version is not the expected one, including a
                first write for an activity that already holds a lesson in this scope. Nothing is
                written either way.
            NotFoundFailure: If the journey is not visible in the scope, or the activity identifier
                already holds a lesson outside the scope.
            ValueError: If the scope names no journey or the request is not a `LessonCommit`.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a lesson is committed for one journey-scoped activity")
        if type(request) is not LessonCommit:
            raise ValueError("commit_lesson needs one LessonCommit")
        lesson = request.lesson
        manifest = lesson_manifest_document(
            lesson.citations,
            pack_status=request.pack_status,
            accepted_limited_pack=request.accepted_limited_pack,
            limited_objective_ids=request.limited_objective_ids,
        )
        values: dict[str, object] = {
            "owner_id": scope.owner_id,
            "journey_id": journey_id,
            "pack_id": lesson.pack.pack_id,
            "pack_version": lesson.pack.version,
            "objective_id": lesson.objective_id,
            "objective_version": lesson.objective_version,
            "rubric_id": request.rubric_id,
            "rubric_version": lesson.rubric_version,
            "body": lesson.body,
            "exercise": lesson.exercise,
            "citation_manifest": manifest,
            "content_hash": lesson_content_hash(lesson.body, lesson.exercise, manifest),
            "created_at": _timestamp_text(request.created_at),
        }
        with write_transaction(self._engine) as connection:
            newest = _visible_version(connection, scope, lesson.activity_id)
            _require_expected_version(request.expected_version, newest)
            if request.expected_version is None:
                if not _journey_in_scope(connection, scope):
                    raise NotFoundFailure()
                if _lesson_identifier_exists(connection, lesson.activity_id):
                    # The primary key is (activity_id, version), so an identifier that already
                    # holds a lesson outside this scope would collide on insert. D-06 reports it as
                    # the same not-found a foreign read raises, never as a driver error.
                    raise NotFoundFailure()
            try:
                connection.execute(
                    insert(LESSONS).values(
                        activity_id=lesson.activity_id,
                        version=lesson.version,
                        **values,
                    )
                )
            except IntegrityError as error:
                # The guarded read above holds the write lock, so this is a defect or a row outside
                # the scope rather than a lost race. The two cases stay indistinguishable.
                visible = _visible_version(connection, scope, lesson.activity_id)
                if visible is None:
                    raise NotFoundFailure() from error
                expected = 0 if request.expected_version is None else request.expected_version
                raise ConflictFailure(expected_version=expected, actual_version=visible) from error
            committed = _require_committed_row(connection, scope, request)
        return committed.lesson.version

    def permitted_passages(self, scope: Scope, pack: LessonSourcePack) -> tuple[PassageRecord, ...]:
        """Return every stored passage of the snapshots one frozen pack version selected.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            pack: Frozen pack version whose selected snapshots are read.

        Returns:
            The passages of those snapshots ordered by `(source, version, chunk)`, so two reads of
            the same index produce the same list. A pack that selected no snapshot has no passage.

        Raises:
            InvalidDocumentFailure: If a stored passage row no longer describes a valid passage.
        """
        if not pack.selected_snapshot_ids:
            return ()
        predicates = list(_passage_scope(scope))
        predicates.append(PASSAGES.c.source_id.in_(list(pack.selected_snapshot_ids)))
        statement = _PASSAGE_SELECT.where(*predicates).order_by(
            PASSAGES.c.source_id,
            PASSAGES.c.source_version,
            PASSAGES.c.chunk_index,
            PASSAGES.c.passage_id,
        )
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement).mappings().all()
        return tuple(_passage(row) for row in rows)

    def stored_passage(self, scope: Scope, passage_id: SpanId) -> PassageRecord:
        """Read one stored passage of the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            passage_id: `span:<uuid7>` identifier the read names.

        Returns:
            The stored passage decoded from its row, hash-verified by the record.

        Raises:
            NotFoundFailure: If no row with that identifier is visible in the scope. The scope
                predicate is the same one `permitted_passages` applies, so another owner's row,
                another journey's row and an absent row are one failure and disclose nothing.
            InvalidDocumentFailure: If the stored row no longer describes a valid passage.
        """
        statement = _PASSAGE_SELECT.where(
            *_passage_scope(scope), PASSAGES.c.passage_id == passage_id
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        if row is None:
            raise NotFoundFailure()
        return _passage(row)

    def source_records(self, scope: Scope) -> tuple[CapturedSourceRecord, ...]:
        """Return the captured source documents visible in one scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.

        Returns:
            The current captured source documents in record-identifier order. The store has already
            re-verified each row's canonical content hash before returning it.

        Raises:
            InvalidDocumentFailure: If a stored `source` row does not decode as the captured source
                document this adapter reads.
        """
        return tuple(
            _captured_source(record) for record in self._records.list(scope, RecordType.SOURCE)
        )


def _lesson_scope(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine a lesson read to its authorised scope.

    Args:
        scope: Owner and optional journey-scoped authorisation.

    Returns:
        The owner predicate and, when the scope names one, the journey predicate. They run inside
        the statement, so a foreign row is never fetched and discarded.
    """
    predicates: list[ColumnElement[bool]] = [LESSONS.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(LESSONS.c.journey_id == scope.journey_id)
    return tuple(predicates)


def _passage_scope(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine a passage read to its authorised scope.

    Args:
        scope: Owner and optional journey-scoped authorisation.

    Returns:
        The owner predicate and, when the scope names one, the journey predicate.
    """
    predicates: list[ColumnElement[bool]] = [PASSAGES.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(PASSAGES.c.journey_id == scope.journey_id)
    return tuple(predicates)


def _visible_version(connection: Connection, scope: Scope, activity_id: ActivityId) -> int | None:
    """Read the newest lesson version one scope sees, inside an open write transaction.

    Args:
        connection: Connection the guarded insert runs on, so the read sees the same instant.
        scope: Owner and optional journey-scoped authorisation.
        activity_id: Activity whose newest visible lesson is read.

    Returns:
        The newest stored version, or `None` when the scope holds no lesson for the activity.

    Raises:
        InvalidDocumentFailure: If the stored version column is not a positive integer.
    """
    statement = (
        select(LESSONS.c.version)
        .where(*_lesson_scope(scope), LESSONS.c.activity_id == activity_id)
        .order_by(LESSONS.c.version.desc())
        .limit(1)
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        return None
    return _positive_int(row[0], "version")


def _lesson_identifier_exists(connection: Connection, activity_id: ActivityId) -> bool:
    """Report whether any owner already holds a lesson for one activity identifier.

    Args:
        connection: Connection inside the write transaction, after the scoped lookup found nothing.
        activity_id: Activity about to receive its first visible lesson.

    Returns:
        True when a lesson row exists for that activity, whoever its owner is.

    Notes:
        This is the adapter's only unscoped query and it is safe: it runs only on the create path,
        returns no column of the row, and a foreign lesson is reported as the same `NotFoundFailure`
        a foreign read raises. Without it the insert would fail on the primary key and leak the
        collision as a driver error (D-06 rule 3).
    """
    statement = select(LESSONS.c.activity_id).where(LESSONS.c.activity_id == activity_id).limit(1)
    return connection.execute(statement).scalar_one_or_none() is not None


def _require_expected_version(expected: int | None, newest: int | None) -> None:
    """Refuse a commit whose expected version is not the newest visible one.

    Args:
        expected: Version the caller read, or `None` when it asserts no lesson exists.
        newest: Newest version visible in the scope, or `None` when there is none.

    Raises:
        ConflictFailure: If the expectation disagrees with storage, carrying both versions. Nothing
            is written.
    """
    if expected is None:
        if newest is None:
            return
        raise ConflictFailure(expected_version=0, actual_version=newest)
    if newest == expected:
        return
    raise ConflictFailure(expected_version=expected, actual_version=0 if newest is None else newest)


def _require_committed_row(
    connection: Connection, scope: Scope, request: LessonCommit
) -> StoredLesson:
    """Read the committed row back inside its transaction and prove it equals the write.

    A driver that coerced a value, a JSON serialiser that dropped a manifest member or a trigger
    that rewrote a column would otherwise be discovered only by a later read, after this call
    reported success. Reading the row inside the same transaction lets the commit refuse it and
    roll back instead, so a returned version always names a row a reader can decode.

    Args:
        connection: Connection the insert ran on, so the read sees the committed row.
        scope: Owner and journey-scoped authorisation the row was written under.
        request: The payload the insert wrote.

    Returns:
        The decoded row, already hash-verified by `_stored_lesson`.

    Raises:
        InvalidDocumentFailure: If the row does not decode, or any field differs from the request.
            Raising here rolls the write transaction back.
    """
    lesson = request.lesson
    statement = _LESSON_SELECT.where(
        *_lesson_scope(scope),
        LESSONS.c.activity_id == lesson.activity_id,
        LESSONS.c.version == lesson.version,
    )
    row = connection.execute(statement).mappings().one_or_none()
    if row is None:
        raise InvalidDocumentFailure(
            "the committed lesson row could not be read back inside its own transaction",
            record_id=lesson.activity_id,
            field="lesson",
        )
    committed = _stored_lesson(row)
    if (
        committed.lesson != lesson
        or committed.rubric_id != request.rubric_id
        or committed.pack_status is not request.pack_status
        or committed.accepted_limited_pack is not request.accepted_limited_pack
        or committed.limited_objective_ids != tuple(request.limited_objective_ids)
    ):
        raise InvalidDocumentFailure(
            "the committed lesson row differs from the payload the commit accepted",
            record_id=lesson.activity_id,
            field="lessons",
        )
    return committed


def _stored_lesson(row: RowMapping) -> StoredLesson:
    """Decode one lesson row into the contract lesson and its limited-mode provenance.

    Args:
        row: Mapping of the selected lesson columns, whose JSON is untrusted until validated here.

    Returns:
        The decoded row, with its content hash recomputed and matched.

    Raises:
        InvalidDocumentFailure: If the manifest is not the documented envelope, a contract fails,
            a column is malformed, or the content hash no longer describes the stored content. The
            message names the failed check and never quotes stored text.
    """
    document = _manifest_document(row["citation_manifest"])
    pack_status = _pack_status(document["pack_status"])
    accepted = document["accepted_limited_pack"]
    if not isinstance(accepted, bool):
        raise InvalidDocumentFailure(
            "the stored lesson acceptance flag is not a boolean", field="citation_manifest"
        )
    try:
        citations = _CITATIONS_ADAPTER.validate_python(document["citations"])
        limited = _OBJECTIVE_IDS_ADAPTER.validate_python(document["limited_objective_ids"])
        lesson = Lesson(
            activity_id=_required_text(row["activity_id"], "activity_id"),
            version=_positive_int(row["version"], "version"),
            pack=SourcePackRef(
                pack_id=_required_text(row["pack_id"], "pack_id"),
                version=_positive_int(row["pack_version"], "pack_version"),
            ),
            objective_id=_required_text(row["objective_id"], "objective_id"),
            objective_version=_positive_int(row["objective_version"], "objective_version"),
            rubric_version=_required_text(row["rubric_version"], "rubric_version"),
            body=_required_text(row["body"], "body"),
            exercise=_required_text(row["exercise"], "exercise"),
            citations=citations,
        )
    except ValidationError as error:
        raise InvalidDocumentFailure(INVALID_LESSON_MESSAGE, field="lessons") from error
    manifest = lesson_manifest_document(
        lesson.citations,
        pack_status=pack_status,
        accepted_limited_pack=accepted,
        limited_objective_ids=limited,
    )
    expected_hash = lesson_content_hash(lesson.body, lesson.exercise, manifest)
    stored_hash = _required_text(row["content_hash"], "content_hash")
    if expected_hash != stored_hash:
        raise InvalidDocumentFailure(
            f"{LESSON_HASH_MESSAGE}; the stored digest does not describe the stored content",
            record_id=lesson.activity_id,
            field="content_hash",
        )
    try:
        return StoredLesson(
            lesson=lesson,
            rubric_id=_RUBRIC_ID_ADAPTER.validate_python(
                _required_text(row["rubric_id"], "rubric_id")
            ),
            pack_status=pack_status,
            accepted_limited_pack=accepted,
            limited_objective_ids=tuple(limited),
            content_hash=stored_hash,
            created_at=_instant(row["created_at"]),
        )
    except (ValidationError, ValueError) as error:
        raise InvalidDocumentFailure(INVALID_LESSON_MESSAGE, field="lessons") from error


def _manifest_document(value: object) -> Mapping[str, object]:
    """Decode one stored citation manifest into the documented envelope.

    Args:
        value: JSON value the driver returned for `lessons.citation_manifest`.

    Returns:
        The manifest object with its four documented members.

    Raises:
        InvalidDocumentFailure: If the value is not an object or does not carry exactly the four
            documented keys. An older list-shaped manifest is not silently read as an accepted
            lesson, because its pins and acceptance would be missing.
    """
    if not isinstance(value, Mapping):
        raise InvalidDocumentFailure(INVALID_MANIFEST_MESSAGE, field="citation_manifest")
    raw = cast("Mapping[object, object]", value)
    document: dict[str, object] = {}
    for key, item in raw.items():
        if not isinstance(key, str) or key not in _MANIFEST_KEYS:
            raise InvalidDocumentFailure(INVALID_MANIFEST_MESSAGE, field="citation_manifest")
        document[key] = item
    # Every inserted key is already one of the documented keys and a mapping has no duplicate
    # keys, so the length proves the envelope carries all four and no others.
    if len(document) != len(_MANIFEST_KEYS):
        raise InvalidDocumentFailure(INVALID_MANIFEST_MESSAGE, field="citation_manifest")
    return document


#: Grammar of the rubric record identifier a lesson row records.
_RUBRIC_ID_ADAPTER: Final[TypeAdapter[RubricId]] = TypeAdapter(RubricId)


def _pack_status(value: object) -> LessonSourcePackStatus:
    """Decode the stored pack status.

    Args:
        value: JSON value of the manifest's `pack_status` member.

    Returns:
        The closed pack status.

    Raises:
        InvalidDocumentFailure: If the value is not one of the three documented statuses.
    """
    if not isinstance(value, str):
        raise InvalidDocumentFailure(
            "the stored lesson pack status is not text", field="citation_manifest"
        )
    try:
        return LessonSourcePackStatus(value)
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored lesson pack status is not a documented LessonSourcePackStatus",
            field="citation_manifest",
        ) from error


def _passage(row: RowMapping) -> PassageRecord:
    """Decode one stored passage row into the passage record the engine reads.

    Args:
        row: Mapping of the selected passage columns.

    Returns:
        The passage record; its constructor proves the offsets, text width and own content hash.

    Raises:
        InvalidDocumentFailure: If a column is malformed or the row no longer describes a passage.
    """
    journey_id = row["journey_id"]
    if journey_id is not None and not isinstance(journey_id, str):
        raise InvalidDocumentFailure("the stored passage journey is not text", field="journey_id")
    try:
        return PassageRecord(
            passage_id=_required_text(row["passage_id"], "passage_id"),
            owner_id=_required_text(row["owner_id"], "owner_id"),
            journey_id=journey_id,
            source_id=_required_text(row["source_id"], "source_id"),
            source_version=_positive_int(row["source_version"], "source_version"),
            chunk_index=_non_negative_int(row["chunk_index"], "chunk_index"),
            span_start=_non_negative_int(row["span_start"], "span_start"),
            span_end=_positive_int(row["span_end"], "span_end"),
            locator=_required_text(row["locator"], "locator"),
            text=_required_text(row["text"], "text"),
            content_hash=_required_text(row["content_hash"], "content_hash"),
            created_at=_required_text(row["created_at"], "created_at"),
        )
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored passage row no longer describes a valid passage", field="passages"
        ) from error


def _captured_source(record: StoredRecord[StrictModel]) -> CapturedSourceRecord:
    """Narrow one stored record to the captured source document its type promises.

    Args:
        record: Record the store decoded for `RecordType.SOURCE`.

    Returns:
        The captured source document.

    Raises:
        InvalidDocumentFailure: If the payload is not a `CapturedSourceRecord`, a stored-content
            defect rather than a caller outcome.
    """
    if not isinstance(record.payload, CapturedSourceRecord):
        raise InvalidDocumentFailure(
            "a stored source row does not decode as the captured source document",
            record_id=record.record_id,
            field="payload",
        )
    return record.payload


def _required_text(value: object, field: str) -> str:
    """Return one stored text column.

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
    """Return one stored positive integer column.

    Args:
        value: Raw column value.
        field: Column name reported in the failure.

    Returns:
        The stored integer.

    Raises:
        InvalidDocumentFailure: If the value is not a positive integer. A boolean is refused
            explicitly because Python makes it an `int` subclass.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise InvalidDocumentFailure(f"the stored {field} is not a positive integer", field=field)
    return value


def _non_negative_int(value: object, field: str) -> int:
    """Return one stored non-negative integer column.

    Args:
        value: Raw column value.
        field: Column name reported in the failure.

    Returns:
        The stored integer.

    Raises:
        InvalidDocumentFailure: If the value is not a non-negative integer.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise InvalidDocumentFailure(
            f"the stored {field} is not a non-negative integer", field=field
        )
    return value


def _instant(value: object) -> datetime:
    """Decode one stored ISO-8601 commit instant.

    Args:
        value: Raw column value.

    Returns:
        The timezone-aware instant.

    Raises:
        InvalidDocumentFailure: If the value is not ISO-8601 text or carries no timezone.
    """
    text = _required_text(value, "created_at")
    try:
        instant = datetime.fromisoformat(text)
    except ValueError as error:
        raise InvalidDocumentFailure(
            "the stored lesson created_at is not an ISO-8601 instant", field="created_at"
        ) from error
    if instant.utcoffset() is None:
        raise InvalidDocumentFailure(
            "the stored lesson created_at carries no timezone", field="created_at"
        )
    return instant


def _require_positive(version: int, field: str) -> None:
    """Refuse a lesson version a stored row could not carry.

    Args:
        version: Candidate version.
        field: Field name for the caller-facing message.

    Raises:
        ValueError: If the version is not a positive integer. A caller defect, not a stored row.
    """
    if type(version) is not int or version < 1:
        raise ValueError(f"{field} must be a positive integer")
