"""SQLite persistence for resumable study sessions and the turns a resume re-renders.

The engine needs three things from this adapter: the newest session of one activity whose own record
still says it is open, a first write that creates a session, and the newest committed turn of that
session. This adapter supplies exactly those behind the runtime's `SessionStore` protocol, so the
engine holds no SQL and no driver (ADR-001).

What it reuses
--------------
`SqliteRecordStore` is the one authoritative record path. A session is a `RecordType.SESSION` record
in the `session:<uuid7>` identifier space (D-04) whose payload is a `StudySession`, so this adapter
creates and reads sessions through the record store: the scope predicates, the optimistic version
check, the canonical payload encoding and the content-hash verification are all its rules, and no
second row writer exists here. Plan §7.2 keeps tutor turns out of the session record and in the
append-only `events` journal, so `last_turn` reads that journal by the session aggregate.

Why the session count is bounded by a list
------------------------------------------
`resumable_session` lists the scope's current session rows and selects the activity's open one. The
record store's list is the only read path that decodes and re-verifies each stored payload, and the
alternative — a `json_extract` predicate in SQL — would bypass that verification to avoid a scan of
rows a single learner's journeys own. The list is ordered by record identifier, which for a
`session:<uuid7>` value is creation order, so the newest open session is chosen deterministically
rather than by the order a driver returned.

Turns are read, never written
-----------------------------
A committed turn is one journal row whose `aggregate_type` is `session`, whose `aggregate_id` is the
session identifier, and whose `event_type` is `session_message_saved` (Engine Spec §3.4). I3.08 owns
that write; this adapter reads the newest such row inside the caller's scope and decodes its payload
as a `TutorTurn`, so a resume can re-render the last completed turn. It appends nothing: an event
that committed on its own would describe a change set that never landed. The read is a scan of the
scope's journal in `event_seq` order, stopping at the newest match; revision 0006 indexes the
journal by scope and sequence rather than by aggregate, and this card adds no migration, so a later
index on the aggregate is a recorded schema decision rather than a guess made here.

What this adapter does not do
-----------------------------
It does not read a clock, mint a session identifier, choose a lesson version, rank passages or
call a model: the operation supplies the session payload, its identifier and the commit instant. It
never updates or deletes a session row, and it never rewrites a journal event.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final, cast

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, Engine, RowMapping, select

from roleward.adapters.persistence.sqlite.metadata import EVENTS
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    read_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.ids import ActivityId, EventId
from roleward.engine.contracts.notebook import StudySession, StudySessionStatus, TutorTurn
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.session import (
    SESSION_TURN_AGGREGATE_TYPE,
    SESSION_TURN_EVENT_TYPE,
    SessionCommit,
    StoredSession,
    StoredTurn,
)

#: Safe text a stored session payload that is not one coherent session carries.
INVALID_SESSION_MESSAGE: Final[str] = (
    "the stored session record is not one coherent StudySession, so it cannot be read as the "
    "session it claims"
)

#: Safe text a stored turn event payload that is not one committed turn carries.
INVALID_TURN_MESSAGE: Final[str] = (
    "the stored session turn event does not decode as a committed TutorTurn, so the session's last "
    "completed turn cannot be re-rendered"
)

#: Adapter that validates a stored event identifier against the `event:<uuid7>` grammar.
_EVENT_ID_ADAPTER: Final[TypeAdapter[EventId]] = TypeAdapter(EventId)

#: Columns one turn read selects, written out rather than `SELECT *` so a metadata change cannot
#: silently widen what this adapter decodes.
_TURN_SELECT: Final = select(
    EVENTS.c.event_seq,
    EVENTS.c.event_id,
    EVENTS.c.owner_id,
    EVENTS.c.journey_id,
    EVENTS.c.event_type,
    EVENTS.c.aggregate_type,
    EVENTS.c.aggregate_id,
    EVENTS.c.payload,
)


class SqliteSessionStore:
    """`SessionStore` over the `records` session rows and the `events` journal.

    One instance wraps one engine and caches no row, so it is safe to build per request while the
    engine and its pool are shared. It owns no clock and no identifier factory.

    Args:
        engine: Engine returned by ``create_sqlite_engine``, already migrated to revision 0006.
    """

    def __init__(self, engine: Engine) -> None:
        """Store the engine and build the record store session rows are read through.

        Args:
            engine: Engine returned by ``create_sqlite_engine``.
        """
        self._engine = engine
        self._records = SqliteRecordStore(engine)

    def resumable_session(self, scope: Scope, activity_id: ActivityId) -> StoredSession | None:
        """Read the newest session of one activity whose own record says it is still open.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity whose session is resumed.

        Returns:
            The newest `active` session of the activity, or `None` when the scope holds none. A
            finished session and another owner's session are both `None`, so this read never says
            whether a session the caller may not resume exists.

        Raises:
            InvalidDocumentFailure: If a stored session row does not decode, its content hash no
                longer describes it, or its payload names another identifier.
        """
        candidates = [
            record
            for record in self._records.list(scope, RecordType.SESSION)
            if isinstance(record.payload, StudySession)
            and record.payload.activity_id == activity_id
            and record.payload.status is StudySessionStatus.ACTIVE
        ]
        if not candidates:
            return None
        # A `session:<uuid7>` identifier is minted in creation order, so the greatest identifier is
        # the newest session; the row's `created_at` moves with every version and would order by
        # the last change instead of by when the learner started.
        newest = max(candidates, key=lambda record: record.record_id)
        return _stored_session(newest)

    def create_session(self, scope: Scope, request: SessionCommit) -> StoredSession:
        """Commit one new session record and read it back inside the same call.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared session and the caller's commit instant.

        Returns:
            The committed record, decoded and hash-verified by the record store.

        Raises:
            NotFoundFailure: If the journey is not visible in the scope, or the session identifier
                already exists outside the scope. Identical to a read (D-06).
            ConflictFailure: If a session under this identifier already exists in the scope.
                Nothing is written.
            InvalidDocumentFailure: If the committed row cannot be read back as the session
                written, or it decodes as another record type.
            ValueError: If the scope names no journey or the request is not a `SessionCommit`.
        """
        journey_id = scope.journey_id
        if journey_id is None:
            raise ValueError("a session is created for one journey-scoped activity")
        if type(request) is not SessionCommit:
            raise ValueError("create_session needs one SessionCommit")
        version = self._records.put(
            scope,
            request.session.id,
            request.session,
            created_at=request.created_at,
            expected_version=None,
        )
        record = self._records.read(scope, request.session.id, version)
        if record.record_type is not RecordType.SESSION:
            raise InvalidDocumentFailure(
                "the committed session row is stored under another record type",
                record_id=request.session.id,
                field="record_type",
            )
        stored = _stored_session(record)
        if stored.session != request.session:
            raise InvalidDocumentFailure(
                "the committed session differs from the session the caller wrote",
                record_id=request.session.id,
                field="session",
            )
        return stored

    def last_turn(self, scope: Scope, session: StudySession) -> StoredTurn | None:
        """Read the newest committed turn of one session from the append-only journal.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session: Session whose committed turns are read.

        Returns:
            The newest committed turn event of the session, or `None` when the journal holds none.
            A turn committed after the session record was written is still returned, which is the
            unrendered case a resume re-renders.

        Raises:
            InvalidDocumentFailure: If the stored turn payload does not decode as a `TutorTurn`,
                names another session, or carries a malformed event identifier.
        """
        statement = (
            _TURN_SELECT.where(
                *_turn_scope(scope),
                EVENTS.c.event_type == SESSION_TURN_EVENT_TYPE,
                EVENTS.c.aggregate_type == SESSION_TURN_AGGREGATE_TYPE,
                EVENTS.c.aggregate_id == session.id,
            )
            .order_by(EVENTS.c.event_seq.desc())
            .limit(1)
        )
        with read_transaction(self._engine) as connection:
            row = connection.execute(statement).mappings().one_or_none()
        return None if row is None else _stored_turn(row, session)


def _turn_scope(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine a turn read to its authorised scope.

    Args:
        scope: Owner and optional journey-scoped authorisation.

    Returns:
        The owner predicate and, when the scope names one, the journey predicate. They run inside
        the statement, so a foreign turn is never fetched and discarded.
    """
    predicates: list[ColumnElement[bool]] = [EVENTS.c.owner_id == scope.owner_id]
    if scope.journey_id is not None:
        predicates.append(EVENTS.c.journey_id == scope.journey_id)
    return tuple(predicates)


def _stored_session(record: StoredRecord[StrictModel]) -> StoredSession:
    """Decode one record row into the stored session value the engine reads.

    Args:
        record: Current session record the store decoded for `RecordType.SESSION`.

    Returns:
        The decoded session with its record version and stored provenance.

    Raises:
        InvalidDocumentFailure: If the payload is not a `StudySession`, names another identifier, or
            the row's version, hash or instant no longer describes a stored session.
    """
    payload = record.payload
    if not isinstance(payload, StudySession):
        raise InvalidDocumentFailure(
            INVALID_SESSION_MESSAGE,
            record_id=record.record_id,
            field="payload",
        )
    if payload.id != record.record_id:
        raise InvalidDocumentFailure(
            "the stored session payload names another identifier than its row",
            record_id=record.record_id,
            field="id",
        )
    try:
        return StoredSession(
            session=payload,
            version=record.version,
            content_hash=record.content_hash,
            created_at=record.created_at,
        )
    except ValueError as error:
        raise InvalidDocumentFailure(
            INVALID_SESSION_MESSAGE,
            record_id=record.record_id,
            field="session",
        ) from error


def _stored_turn(row: RowMapping, session: StudySession) -> StoredTurn:
    """Decode one stored journal row into the committed turn a resume re-renders.

    Args:
        row: Mapping of the selected event columns, whose JSON is untrusted until validated here.
        session: Session the turn must belong to.

    Returns:
        The committed turn with the event identifier the session's pointer names.

    Raises:
        InvalidDocumentFailure: If the event identifier is not in the `event:<uuid7>` grammar, the
            payload is not a JSON object, the payload is not a `TutorTurn`, or the turn names
            another session. The message names the failed check and never quotes stored text.
    """
    try:
        event_id = _EVENT_ID_ADAPTER.validate_python(row["event_id"])
    except ValidationError as error:
        raise InvalidDocumentFailure(
            "the stored session turn event carries an identifier outside the event:<uuid7> grammar",
            record_id=session.id,
            field="event_id",
        ) from error
    payload = row["payload"]
    if not isinstance(payload, Mapping):
        raise InvalidDocumentFailure(
            "the stored session turn event payload is not a JSON object",
            record_id=session.id,
            field="payload",
        )
    document = cast("Mapping[str, object]", payload)
    try:
        turn = TutorTurn.model_validate(dict(document))
    except ValidationError as error:
        raise InvalidDocumentFailure(
            INVALID_TURN_MESSAGE,
            record_id=session.id,
            field="payload",
        ) from error
    if turn.session_id != session.id:
        raise InvalidDocumentFailure(
            "the stored session turn names another session than the one it is filed under",
            record_id=session.id,
            field="session_id",
        )
    return StoredTurn(event_id=event_id, turn=turn)
