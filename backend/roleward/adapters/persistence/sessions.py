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

Turns are read, and one exchange is written
------------------------------------------
A committed turn is one journal row whose `aggregate_type` is `session`, whose `aggregate_id` is the
session identifier, and whose `event_type` is `session_message_saved` (Engine Spec §3.4). I3.08 owns
that write: `commit_turn` writes the learner's message and the validated tutor answer, the session's
next version with its last-turn pointer and cleared draft, and the replay guard in one short
`BEGIN IMMEDIATE`. The engine prepares every value and has already returned from the model call, so
the transaction has no prompt, search or network work inside it. A stream a transport closed before
validation writes only `store_draft`: the interrupted provisional text, no turn and no receipt. The
reads stay the same scan of the scope's journal in `event_seq` order; revision 0006 indexes the
journal by scope and sequence rather than by aggregate, and this card adds no migration, so a later
index on the aggregate is a recorded schema decision rather than a guess made here.

The session-message milestone
-----------------------------
`session_message_saved` is the Engine Spec §3.4 step I3.06 and I3.08 share, but C3's projection
vocabulary folds only the three journey steps the progress list shows, and this card may not edit
that module. The journal append therefore passes a session-scoped value whose `.value` is the
documented step name; the journal writes the same text and applies the same canonical encoding,
scope check and duplicate detection to it.

Exposure events
---------------
I3.11 records a completed reading, a viewed hint and a viewed direct solution as append-only
`events` rows of aggregate type `activity` whose event type is `exposure_recorded` (plan §7.2; T16).
The payload names the session, the lesson and objective versions and the assistance the next attempt
carries; the row's `occurred_at` is the recorded time. This adapter appends the event and the replay
guard in the one write transaction and offers no update, delete or supersede path, because the only
legal change to an event is a later event. `pending_assistance` folds the activity's events with the
engine's `strongest_assistance`, so a later reading cannot erase an earlier hint. Exposure rows are
selected with the same scope predicates as turns: a foreign exposure is invisible rather than
fetched and discarded.

What this adapter does not do
-----------------------------
It does not read a clock, mint a session, event or run identifier, choose a lesson version, rank
passages, validate citations or call a model: the operation supplies the session payload, both
turns, the exposure payload, their identifiers and the commit instant. It never updates or deletes
a session row, and it never rewrites a journal event.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Final, cast

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import ColumnElement, Connection, Engine, RowMapping, insert, select
from sqlalchemy.exc import IntegrityError

from roleward.adapters.persistence.sqlite.journal import NewEvent, append
from roleward.adapters.persistence.sqlite.metadata import EVENTS, IDEMPOTENCY_KEYS
from roleward.adapters.persistence.sqlite.store import (
    SqliteRecordStore,
    _current_record,  # pyright: ignore[reportPrivateUsage]
    _parse_timestamp,  # pyright: ignore[reportPrivateUsage]
    _timestamp_text,  # pyright: ignore[reportPrivateUsage]
    read_transaction,
    write_record_version,
    write_transaction,
)
from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import ActivityId, EventId, RunId, SessionId
from roleward.engine.contracts.notebook import StudySession, StudySessionStatus, TutorTurn
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    ConflictFailure as StoreConflictFailure,
)
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    NotFoundFailure,
    RecordType,
    StoredRecord,
)
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.operation_registry import RECORD_EXPOSURE, TUTOR_TURN
from roleward.engine.runtime.projection import JourneyMilestone
from roleward.engine.runtime.session import (
    EXPOSURE_AGGREGATE_TYPE,
    EXPOSURE_EVENT_TYPE,
    SESSION_TURN_AGGREGATE_TYPE,
    SESSION_TURN_EVENT_TYPE,
    ExposureCommit,
    ExposureCommitResult,
    ExposurePayload,
    SessionCommit,
    StoredExposure,
    StoredExposureReceipt,
    StoredSession,
    StoredTurn,
    strongest_assistance,
)
from roleward.engine.runtime.tutor import (
    DraftCommit,
    StoredTurnReceipt,
    TurnCommit,
    TurnCommitResult,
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

#: Safe text a stored replay guard that cannot be followed carries.
INVALID_RECEIPT_MESSAGE: Final[str] = (
    "the stored tutor-turn replay guard does not carry a readable request digest and event "
    "pointer, so the original turn cannot be replayed"
)

#: Safe text a stored exposure event that is not one recorded exposure carries.
INVALID_EXPOSURE_MESSAGE: Final[str] = (
    "the stored exposure event does not decode as one recorded exposure of an activity's lesson, "
    "so it cannot be read as the exposure it claims"
)

#: Safe text a stored exposure replay guard that cannot be followed carries.
INVALID_EXPOSURE_RECEIPT_MESSAGE: Final[str] = (
    "the stored exposure replay guard does not carry a readable request digest and event pointer, "
    "so the original exposure cannot be replayed"
)

#: Adapter that validates a stored event identifier against the `event:<uuid7>` grammar.
_EVENT_ID_ADAPTER: Final[TypeAdapter[EventId]] = TypeAdapter(EventId)


class _SessionMessageSaved(StrEnum):
    """The Engine Spec §3.4 journal step one committed session message records.

    C3's projection folds the three journey steps the progress list shows, and I3.08 may not edit
    that module, so this adapter names the shared session step locally. `append` reads only
    `.value`; the journal stores the same documented text and applies its own scope, duplicate and
    canonical-encoding rules to the payload.
    """

    SESSION_MESSAGE_SAVED = SESSION_TURN_EVENT_TYPE


class _ExposureRecorded(StrEnum):
    """The journal step one recorded exposure writes, named locally for the same reason.

    C3's projection vocabulary folds only the three journey steps a progress list shows, and neither
    this card nor I3.08 may edit that module, so the append passes a value whose `.value` is the
    documented exposure event type. `append` reads only `.value` and applies its own scope,
    duplicate and canonical-encoding rules to the payload.
    """

    EXPOSURE_RECORDED = EXPOSURE_EVENT_TYPE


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

#: Columns one exposure read selects, written out rather than `SELECT *` so a metadata change cannot
#: silently widen what this adapter decodes.
_EXPOSURE_SELECT: Final = select(
    EVENTS.c.event_id,
    EVENTS.c.owner_id,
    EVENTS.c.journey_id,
    EVENTS.c.event_type,
    EVENTS.c.aggregate_type,
    EVENTS.c.aggregate_id,
    EVENTS.c.payload,
    EVENTS.c.occurred_at,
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
                *_event_scope(scope),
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

    def stored_session(self, scope: Scope, session_id: SessionId) -> StoredSession:
        """Read one session row inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session_id: `session:<uuid7>` session to read.

        Returns:
            The decoded session with its record version and stored provenance.

        Raises:
            NotFoundFailure: If the session is not visible in the scope; a foreign and an unknown
                identifier raise the identical failure.
            InvalidDocumentFailure: If the stored row does not decode as one session, its content
                hash no longer describes it, or its payload names another identifier.
        """
        record = self._records.read(scope, session_id)
        if record.record_type is not RecordType.SESSION:
            raise InvalidDocumentFailure(
                "the stored row is not a study-session record",
                record_id=session_id,
                field="record_type",
            )
        return _stored_session(record)

    def recent_turns(
        self, scope: Scope, session: StudySession, limit: int
    ) -> tuple[StoredTurn, ...]:
        """Read the newest committed turns of one session, newest first.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session: Session whose turns are read.
            limit: Positive maximum number of turns to return.

        Returns:
            The newest turns in descending `event_seq` order; older turns are not fetched, so the
            statement itself bounds a long conversation.

        Raises:
            InvalidDocumentFailure: If a stored turn payload does not decode as a `TutorTurn` or
                names another session.
            ValueError: If the limit is not positive.
        """
        if type(limit) is not int or limit < 1:
            raise ValueError("a recent-turn read needs a positive limit")
        statement = (
            _TURN_SELECT.where(
                *_event_scope(scope),
                EVENTS.c.event_type == SESSION_TURN_EVENT_TYPE,
                EVENTS.c.aggregate_type == SESSION_TURN_AGGREGATE_TYPE,
                EVENTS.c.aggregate_id == session.id,
            )
            .order_by(EVENTS.c.event_seq.desc())
            .limit(limit)
        )
        with read_transaction(self._engine) as connection:
            rows = connection.execute(statement).mappings().all()
        return tuple(_stored_turn(row, session) for row in rows)

    def stored_exposure_receipt(
        self, scope: Scope, replay_key: str
    ) -> StoredExposureReceipt | None:
        """Read the receipt one replay key already committed for `record_exposure`.

        Args:
            scope: Owner and optional journey the key is bound to. The frozen key is
                `(owner, operation, key)`.
            replay_key: Caller-chosen key the exposure was asked under.

        Returns:
            The receipt the key committed, or `None` when this key committed nothing. A key another
            owner used is the same `None` as an unused key.

        Raises:
            InvalidDocumentFailure: If the stored row does not carry a usable digest and pointer.
            ValueError: If the replay key is blank.
        """
        _require_replay_key(replay_key)
        with read_transaction(self._engine) as connection:
            return _stored_exposure_receipt(connection, scope, replay_key)

    def stored_exposure(self, scope: Scope, event_id: EventId) -> StoredExposure:
        """Read one committed exposure event by its identifier.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            event_id: `event:<uuid7>` identifier the receipt points at.

        Returns:
            The committed exposure with its validated payload and recorded instant.

        Raises:
            NotFoundFailure: If no exposure event is visible under that identifier; a foreign event
                and an unknown one raise the identical failure.
            InvalidDocumentFailure: If the payload is not one coherent exposure, or the row is filed
                under another aggregate than the payload names.
        """
        with read_transaction(self._engine) as connection:
            return _read_exposure_by_event(connection, scope, event_id)

    def pending_assistance(self, scope: Scope, activity_id: ActivityId) -> AssistanceLevel | None:
        """Read the assistance the next attempt on one activity must carry.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity whose exposures are folded.

        Returns:
            The strongest assistance any exposure of the activity recorded in this scope, or `None`
            when the activity holds no exposure. A foreign or unknown activity is the same `None`.

        Raises:
            InvalidDocumentFailure: If a stored exposure payload does not decode as one exposure.
        """
        with read_transaction(self._engine) as connection:
            return _pending_assistance(connection, scope, activity_id)

    def stored_turn_receipt(self, scope: Scope, replay_key: str) -> StoredTurnReceipt | None:
        """Read the receipt one replay key already committed for `tutor_turn`.

        Args:
            scope: Owner and optional journey the key is bound to. The frozen key is
                `(owner, operation, key)`.
            replay_key: Caller-chosen key the turn was asked under.

        Returns:
            The receipt the key committed, or `None` when this key committed nothing. A key another
            owner used is the same `None` as an unused key.

        Raises:
            InvalidDocumentFailure: If the stored row does not carry a usable digest and pointer.
            ValueError: If the replay key is blank.
        """
        _require_replay_key(replay_key)
        with read_transaction(self._engine) as connection:
            return _stored_turn_receipt(connection, scope, replay_key)

    def stored_turn(self, scope: Scope, session: StudySession, event_id: EventId) -> StoredTurn:
        """Read one committed turn of one session by its event identifier.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session: Session the turn must belong to.
            event_id: `event:<uuid7>` identifier the receipt points at.

        Returns:
            The committed turn with its event identifier.

        Raises:
            NotFoundFailure: If no turn event of this session is visible under that identifier; a
                foreign event and an unknown one raise the identical failure.
            InvalidDocumentFailure: If the payload is not a `TutorTurn`, names another session, or
                the identifier is outside the event grammar.
        """
        with read_transaction(self._engine) as connection:
            return _read_turn_by_event(connection, scope, session, event_id)

    def commit_turn(self, scope: Scope, request: TurnCommit) -> TurnCommitResult:
        """Commit one exchange and its replay guard in the repository's write transaction.

        The order inside the one transaction is the replay lookup, the session version check, the
        next-free-index guard, the session record version, the learner event, the tutor event and
        the replay guard. Nothing slow runs here: the engine prepared both turns and the commit
        instant, and the model call returned before this call.

        Args:
            scope: Owner and journey-scoped authorisation; the rows' scope columns come from here.
            request: The prepared session version, both turns, the replay key and the digest.

        Returns:
            The committed tutor turn, or the turn the key already committed when this exact
            request is a replay. A replay writes nothing at all.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key committed another request, or
                `STALE_VERSION` when the session version or the next free turn index moved.
            NotFoundFailure: If the session is not visible in the scope.
            InvalidDocumentFailure: If the session row is not a session, the next stored turn
                index is not readable, or the committed rows cannot be decoded.
            ValueError: If the request is malformed; a caller defect, not a learner outcome.
        """
        if type(request) is not TurnCommit:
            raise ValueError("commit_turn needs one TurnCommit")
        with write_transaction(self._engine) as connection:
            previous = _stored_turn_receipt(connection, scope, request.replay_key)
            if previous is not None:
                if previous.request_hash != request.request_hash:
                    raise ConflictFailure(
                        ErrorCode.IDEMPOTENCY_CONFLICT,
                        f"replay key {request.replay_key} already committed a different "
                        f"tutor turn for {request.tutor_turn.session_id}; one key is one turn.",
                        details={"operation": TUTOR_TURN, "field": "replay_key"},
                    )
                stored = _read_turn_by_event(connection, scope, request.session, previous.event_id)
                return TurnCommitResult(stored=stored, replayed=True)

            _require_session_version(connection, scope, request)
            next_free = _newest_turn_index(connection, scope, request.session.id) + 1
            if request.learner_turn.index != next_free:
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION,
                    f"learner turn {request.learner_turn.index} was expected for "
                    f"{request.session.id} but the next free index is {next_free}; a concurrent "
                    "message took the index, so nothing is written.",
                    details={
                        "field": "expected_turn_index",
                        "expected_version": request.learner_turn.index,
                        "actual_version": next_free,
                    },
                    retryable=True,
                )

            write_record_version(
                connection,
                scope,
                request.session.id,
                request.session,
                created_at=request.created_at,
                expected_version=request.expected_session_version,
            )
            append(
                connection,
                scope,
                _turn_event(request.learner_event_id, request.learner_turn),
                occurred_at=request.created_at,
            )
            append(
                connection,
                scope,
                _turn_event(request.tutor_event_id, request.tutor_turn),
                occurred_at=request.created_at,
            )
            _insert_receipt(
                connection,
                scope,
                operation=TUTOR_TURN,
                replay_key=request.replay_key,
                request_hash=request.request_hash,
                run_id=request.run_id,
                pointer=request.tutor_event_id,
                created_at=request.created_at,
            )
            return TurnCommitResult(
                stored=StoredTurn(event_id=request.tutor_event_id, turn=request.tutor_turn),
                replayed=False,
            )

    def commit_exposure(self, scope: Scope, request: ExposureCommit) -> ExposureCommitResult:
        """Append one exposure event and its replay guard in the repository's write transaction.

        The order inside the one transaction is the replay lookup, the event append and the guard;
        the committed row is then read back and the activity's assistance folded, all under the
        write lock, so the assistance this call reports includes the exposure it just wrote.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared event, payload, replay key, digest, run and commit instant.

        Returns:
            The committed exposure, the assistance the next attempt carries, and whether the key
            already committed this request. A replay appends nothing.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key committed another request.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the committed row cannot be read back as the exposure
                written, or the activity's events do not decode.
            ValueError: If the request is malformed; a caller defect, not a learner outcome.
        """
        if type(request) is not ExposureCommit:
            raise ValueError("commit_exposure needs one ExposureCommit")
        with write_transaction(self._engine) as connection:
            previous = _stored_exposure_receipt(connection, scope, request.replay_key)
            if previous is not None:
                if previous.request_hash != request.request_hash:
                    raise ConflictFailure(
                        ErrorCode.IDEMPOTENCY_CONFLICT,
                        f"replay key {request.replay_key} already committed a different exposure "
                        f"for {request.payload.session_id}; one key is one recorded exposure.",
                        details={"operation": RECORD_EXPOSURE, "field": "replay_key"},
                    )
                stored = _read_exposure_by_event(connection, scope, previous.event_id)
                return ExposureCommitResult(
                    stored=stored,
                    pending_assistance=_require_pending_assistance(
                        connection, scope, stored.payload.activity_id, stored.event_id
                    ),
                    replayed=True,
                )

            append(
                connection,
                scope,
                _exposure_event(request),
                occurred_at=request.occurred_at,
            )
            _insert_receipt(
                connection,
                scope,
                operation=RECORD_EXPOSURE,
                replay_key=request.replay_key,
                request_hash=request.request_hash,
                run_id=request.run_id,
                pointer=request.event_id,
                created_at=request.occurred_at,
            )
            stored = _read_exposure_by_event(connection, scope, request.event_id)
            return ExposureCommitResult(
                stored=stored,
                pending_assistance=_require_pending_assistance(
                    connection, scope, stored.payload.activity_id, stored.event_id
                ),
                replayed=False,
            )

    def store_draft(self, scope: Scope, request: DraftCommit) -> None:
        """Write the interrupted draft on one open session.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            request: The prepared session version carrying the interrupted tutor draft.

        Raises:
            ConflictFailure: `STALE_VERSION` when the session moved since it was read. Nothing is
                written, and the provisional text was never a turn.
            NotFoundFailure: If the session is not visible in the scope.
            InvalidDocumentFailure: If the stored row is not a session.
            ValueError: If the request is malformed.
        """
        if type(request) is not DraftCommit:
            raise ValueError("store_draft needs one DraftCommit")
        with write_transaction(self._engine) as connection:
            current = _current_record(connection, scope, request.session.id)
            if current is None:
                raise NotFoundFailure()
            version, record_type = current
            if record_type != RecordType.SESSION.value:
                raise InvalidDocumentFailure(
                    "the stored row is not a study-session record",
                    record_id=request.session.id,
                    field="record_type",
                )
            if version != request.expected_version:
                raise StoreConflictFailure(
                    expected_version=request.expected_version, actual_version=version
                )
            write_record_version(
                connection,
                scope,
                request.session.id,
                request.session,
                created_at=request.created_at,
                expected_version=request.expected_version,
            )


def _event_scope(scope: Scope) -> tuple[ColumnElement[bool], ...]:
    """Return the predicates that confine an event read to its authorised scope.

    Args:
        scope: Owner and optional journey-scoped authorisation.

    Returns:
        The owner predicate and, when the scope names one, the journey predicate. They run inside
        the statement, so a foreign event is never fetched and discarded.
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


def _require_session_version(connection: Connection, scope: Scope, request: TurnCommit) -> None:
    """Check that the committed turn builds on the session version the caller read.

    Args:
        connection: Connection inside the commit's write transaction, under the write lock.
        scope: Owner and journey the session must be visible in.
        request: The prepared turn commit whose expected session version is checked.

    Raises:
        NotFoundFailure: If the session is not visible in the scope.
        InvalidDocumentFailure: If the stored row is not a study-session record.
        ConflictFailure: `STALE_VERSION` when the stored version differs from the expected one.
    """
    current = _current_record(connection, scope, request.session.id)
    if current is None:
        raise NotFoundFailure()
    version, record_type = current
    if record_type != RecordType.SESSION.value:
        raise InvalidDocumentFailure(
            "the stored row is not a study-session record",
            record_id=request.session.id,
            field="record_type",
        )
    if version != request.expected_session_version:
        raise StoreConflictFailure(
            expected_version=request.expected_session_version, actual_version=version
        )


def _newest_turn_index(connection: Connection, scope: Scope, session_id: SessionId) -> int:
    """Read the highest committed turn index of one session inside the write transaction.

    Args:
        connection: Connection inside the commit's write transaction; it holds the write lock, so
            the index cannot move between this read and the events the caller appends.
        scope: Owner and optional journey the caller is authorised for.
        session_id: Session whose journal rows are counted.

    Returns:
        The highest stored turn index, or `0` when the session holds no turn, so the first learner
        turn is 1.

    Raises:
        InvalidDocumentFailure: If a stored turn payload carries no positive integer `index`, which
            would make the next index ambiguous.
    """
    statement = (
        select(EVENTS.c.payload["index"].as_integer())
        .where(
            *_event_scope(scope),
            EVENTS.c.event_type == SESSION_TURN_EVENT_TYPE,
            EVENTS.c.aggregate_type == SESSION_TURN_AGGREGATE_TYPE,
            EVENTS.c.aggregate_id == session_id,
        )
        .order_by(EVENTS.c.event_seq.desc())
        .limit(1)
    )
    highest = connection.execute(statement).scalar_one_or_none()
    if highest is None:
        return 0
    if not isinstance(highest, int) or highest < 1:
        raise InvalidDocumentFailure(
            "a stored session turn carries no positive integer index",
            record_id=session_id,
            field="index",
        )
    return highest


def _read_turn_by_event(
    connection: Connection, scope: Scope, session: StudySession, event_id: EventId
) -> StoredTurn:
    """Read one committed turn of one session by its event identifier.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner and optional journey the caller is authorised for.
        session: Session the turn must belong to.
        event_id: Event identifier the receipt points at.

    Returns:
        The committed turn with its event identifier.

    Raises:
        NotFoundFailure: If no turn event of this session is visible under that identifier; a
            foreign event and an unknown one are the same answer (D-06).
        InvalidDocumentFailure: If the stored payload is not a `TutorTurn` or names another
            session.
    """
    statement = _TURN_SELECT.where(
        *_event_scope(scope),
        EVENTS.c.event_id == event_id,
        EVENTS.c.event_type == SESSION_TURN_EVENT_TYPE,
        EVENTS.c.aggregate_type == SESSION_TURN_AGGREGATE_TYPE,
        EVENTS.c.aggregate_id == session.id,
    ).limit(1)
    row = connection.execute(statement).mappings().one_or_none()
    if row is None:
        raise NotFoundFailure()
    return _stored_turn(row, session)


def _stored_exposure(row: RowMapping) -> StoredExposure:
    """Decode one stored journal row into the exposure event it claims to be.

    Args:
        row: Mapping of the selected exposure columns, whose JSON is untrusted until validated.

    Returns:
        The exposure with its validated payload and recorded instant.

    Raises:
        InvalidDocumentFailure: If the identifier is outside the `event:<uuid7>` grammar, the
            payload is not a JSON object, the payload is not one coherent exposure, the aggregate
            names another activity than the payload, or the timestamp is malformed. The message
            names the failed check and never quotes stored text.
    """
    try:
        event_id = _EVENT_ID_ADAPTER.validate_python(row["event_id"])
    except ValidationError as error:
        raise InvalidDocumentFailure(
            "the stored exposure event carries an identifier outside the event:<uuid7> grammar",
            field="event_id",
        ) from error
    payload = row["payload"]
    if not isinstance(payload, Mapping):
        raise InvalidDocumentFailure(
            "the stored exposure event payload is not a JSON object",
            record_id=event_id,
            field="payload",
        )
    document = cast("Mapping[str, object]", payload)
    try:
        decoded = ExposurePayload.model_validate(dict(document))
    except ValidationError as error:
        raise InvalidDocumentFailure(
            INVALID_EXPOSURE_MESSAGE,
            record_id=event_id,
            field="payload",
        ) from error
    if row["aggregate_id"] != decoded.activity_id:
        raise InvalidDocumentFailure(
            "the stored exposure event is filed under another aggregate than its payload names",
            record_id=event_id,
            field="aggregate_id",
        )
    occurred_at = _parse_timestamp(row["occurred_at"], field="occurred_at", record_id=event_id)
    return StoredExposure(event_id=event_id, payload=decoded, occurred_at=occurred_at)


def _read_exposure_by_event(
    connection: Connection, scope: Scope, event_id: EventId
) -> StoredExposure:
    """Read one committed exposure event by its identifier inside the caller's scope.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner and optional journey the caller is authorised for.
        event_id: `event:<uuid7>` identifier the receipt points at.

    Returns:
        The committed exposure with its validated payload.

    Raises:
        NotFoundFailure: If no exposure event is visible under that identifier; a foreign event
            and an unknown one are the same answer (D-06).
        InvalidDocumentFailure: If the stored payload is not one coherent exposure.
    """
    statement = _EXPOSURE_SELECT.where(
        *_event_scope(scope),
        EVENTS.c.event_id == event_id,
        EVENTS.c.event_type == EXPOSURE_EVENT_TYPE,
        EVENTS.c.aggregate_type == EXPOSURE_AGGREGATE_TYPE,
    ).limit(1)
    row = connection.execute(statement).mappings().one_or_none()
    if row is None:
        raise NotFoundFailure()
    return _stored_exposure(row)


def _pending_assistance(
    connection: Connection, scope: Scope, activity_id: ActivityId
) -> AssistanceLevel | None:
    """Fold one activity's exposure events into the assistance its next attempt must carry.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner and optional journey the events are read in.
        activity_id: Activity whose exposure events are folded.

    Returns:
        The strongest assistance the activity's exposures recorded, or `None` when it holds none.
        A foreign or unknown activity reads no row, so the answer is the same `None`.

    Raises:
        InvalidDocumentFailure: If a stored exposure payload does not decode as one exposure.
    """
    statement = _EXPOSURE_SELECT.where(
        *_event_scope(scope),
        EVENTS.c.event_type == EXPOSURE_EVENT_TYPE,
        EVENTS.c.aggregate_type == EXPOSURE_AGGREGATE_TYPE,
        EVENTS.c.aggregate_id == activity_id,
    ).order_by(EVENTS.c.event_seq)
    rows = connection.execute(statement).mappings().all()
    levels = [_stored_exposure(row).payload.assistance for row in rows]
    return strongest_assistance(levels)


def _require_pending_assistance(
    connection: Connection, scope: Scope, activity_id: ActivityId, event_id: EventId
) -> AssistanceLevel:
    """Read one activity's pending assistance and refuse an empty fold after an append.

    Args:
        connection: Connection inside the commit's write transaction, after the event row.
        scope: Owner and journey the event was written in.
        activity_id: Activity the just-written exposure belongs to.
        event_id: Identifier of the just-written event, used only in the failure detail.

    Returns:
        The assistance the next attempt on the activity carries.

    Raises:
        InvalidDocumentFailure: If the activity holds no exposure after one was appended. Exposure
            events are append-only, so that is a stored-content defect rather than an empty scope.
    """
    pending = _pending_assistance(connection, scope, activity_id)
    if pending is None:
        raise InvalidDocumentFailure(
            "the exposure just appended is not among the activity's exposure events",
            record_id=event_id,
            field="assistance",
        )
    return pending


def _stored_receipt(
    connection: Connection,
    scope: Scope,
    *,
    operation: str,
    replay_key: str,
    message: str,
) -> tuple[str, EventId] | None:
    """Read one owner's replay guard for one operation and key, or report that none exists.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner the key is bound to. The frozen key is `(owner, operation, key)`.
        operation: Registered operation name the key belongs to.
        replay_key: Caller-chosen replay key.
        message: Safe text a malformed guard reports, so the failure names the operation family.

    Returns:
        The stored request digest and result pointer, or `None` when this key committed nothing in
        this scope.

    Raises:
        InvalidDocumentFailure: If the stored pointer is not an `event:<uuid7>` identifier or the
            stored digest is not a lowercase SHA-256 value, because the receipt could not be
            followed.
    """
    statement = select(
        IDEMPOTENCY_KEYS.c.request_hash,
        IDEMPOTENCY_KEYS.c.response_hash,
    ).where(
        IDEMPOTENCY_KEYS.c.owner_id == scope.owner_id,
        IDEMPOTENCY_KEYS.c.operation == operation,
        IDEMPOTENCY_KEYS.c.key == replay_key,
    )
    row = connection.execute(statement).one_or_none()
    if row is None:
        return None
    request_hash = _require_text(row[0], field="request_hash", message=message)
    pointer_value = row[1]
    if pointer_value is None:
        raise InvalidDocumentFailure(message, field="response_hash")
    event_id = _require_event_id(
        _require_text(pointer_value, field="response_hash", message=message), message=message
    )
    return request_hash, event_id


def _stored_turn_receipt(
    connection: Connection, scope: Scope, replay_key: str
) -> StoredTurnReceipt | None:
    """Read one owner's tutor-turn replay guard for one key, or report that none exists.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner the key is bound to. The frozen key is `(owner, operation, key)`.
        replay_key: Caller-chosen replay key.

    Returns:
        The decoded receipt, or `None` when this key committed nothing in this scope.

    Raises:
        InvalidDocumentFailure: If the stored pointer is not an `event:<uuid7>` identifier or the
            stored digest is not a lowercase SHA-256 value, because the receipt could not be
            followed.
    """
    stored = _stored_receipt(
        connection,
        scope,
        operation=TUTOR_TURN,
        replay_key=replay_key,
        message=INVALID_RECEIPT_MESSAGE,
    )
    if stored is None:
        return None
    request_hash, event_id = stored
    try:
        return StoredTurnReceipt(request_hash=request_hash, event_id=event_id)
    except ValueError as error:
        raise InvalidDocumentFailure(INVALID_RECEIPT_MESSAGE, field="request_hash") from error


def _stored_exposure_receipt(
    connection: Connection, scope: Scope, replay_key: str
) -> StoredExposureReceipt | None:
    """Read one owner's exposure replay guard for one key, or report that none exists.

    Args:
        connection: Connection inside the caller's read or write transaction.
        scope: Owner the key is bound to. The frozen key is `(owner, operation, key)`.
        replay_key: Caller-chosen replay key.

    Returns:
        The decoded receipt, or `None` when this key committed nothing in this scope.

    Raises:
        InvalidDocumentFailure: If the stored pointer is not an `event:<uuid7>` identifier or the
            stored digest is not a lowercase SHA-256 value, because the receipt could not be
            followed.
    """
    stored = _stored_receipt(
        connection,
        scope,
        operation=RECORD_EXPOSURE,
        replay_key=replay_key,
        message=INVALID_EXPOSURE_RECEIPT_MESSAGE,
    )
    if stored is None:
        return None
    request_hash, event_id = stored
    try:
        return StoredExposureReceipt(request_hash=request_hash, event_id=event_id)
    except ValueError as error:
        raise InvalidDocumentFailure(
            INVALID_EXPOSURE_RECEIPT_MESSAGE, field="request_hash"
        ) from error


def _insert_receipt(
    connection: Connection,
    scope: Scope,
    *,
    operation: str,
    replay_key: str,
    request_hash: str,
    run_id: RunId,
    pointer: str,
    created_at: datetime,
) -> None:
    """Insert the replay guard row that binds one key to one committed operation result.

    Args:
        connection: Connection inside the commit's write transaction, after the events.
        scope: Owner the key is bound to; the row's owner column comes from here.
        operation: Registered operation name the key belongs to.
        replay_key: Caller-chosen replay key.
        request_hash: Digest of the request the key commits.
        run_id: `run:<uuid7>` operation run that produced the result.
        pointer: `event:<uuid7>` identifier of the committed event the guard points at.
        created_at: Commit instant from the caller's clock, timezone-aware.

    Raises:
        RuntimeError: If the insert collides despite the lookup under the same write lock. That is
            an impossible state for this path, so it is reported as a defect and rolls back.
    """
    try:
        connection.execute(
            insert(IDEMPOTENCY_KEYS).values(
                owner_id=scope.owner_id,
                operation=operation,
                key=replay_key,
                request_hash=request_hash,
                run_id=run_id,
                # The frozen column is the guard's pointer to the operation's result; the event
                # carries the full payload and its own content hashes.
                response_hash=pointer,
                created_at=_timestamp_text(created_at),
            )
        )
    except IntegrityError as error:
        raise RuntimeError(
            f"the {operation} replay guard collided inside BEGIN IMMEDIATE; the lookup under the "
            "same write lock should have been the only decision about this key"
        ) from error


def _turn_event(event_id: EventId, turn: TutorTurn) -> NewEvent:
    """Build the journal event one committed session message is written as.

    Args:
        event_id: `event:<uuid7>` identifier of the message.
        turn: The committed turn payload.

    Returns:
        The journal event, whose corpus is the turn's canonical JSON document and whose milestone
        is the shared `session_message_saved` step.
    """
    milestone = cast(JourneyMilestone, _SessionMessageSaved.SESSION_MESSAGE_SAVED)
    return NewEvent(
        event_id=event_id,
        event_type=milestone,
        aggregate_type=SESSION_TURN_AGGREGATE_TYPE,
        aggregate_id=turn.session_id,
        payload=turn.model_dump(mode="json"),
        aggregate_version=None,
    )


def _exposure_event(request: ExposureCommit) -> NewEvent:
    """Build the journal event one recorded exposure is written as.

    Args:
        request: The prepared exposure, whose payload names the activity, session and versions.

    Returns:
        The journal event, whose corpus is the exposure's canonical JSON document, whose aggregate
        is the activity and whose milestone is the documented `exposure_recorded` step.
    """
    milestone = cast(JourneyMilestone, _ExposureRecorded.EXPOSURE_RECORDED)
    return NewEvent(
        event_id=request.event_id,
        event_type=milestone,
        aggregate_type=EXPOSURE_AGGREGATE_TYPE,
        aggregate_id=request.payload.activity_id,
        payload=request.payload.model_dump(mode="json"),
        aggregate_version=None,
    )


def _require_replay_key(replay_key: str) -> None:
    """Check that one replay key is non-blank text.

    Args:
        replay_key: Caller-chosen replay key.

    Raises:
        ValueError: If the key is blank, which is a caller defect rather than a domain outcome.
    """
    if not replay_key.strip():
        raise ValueError("a replay key is non-blank text")


def _require_text(value: object, *, field: str, message: str) -> str:
    """Check that one stored column holds non-empty text.

    Args:
        value: Column value the adapter read.
        field: Column name, used as the allowlisted `field` detail.
        message: Safe text the failure carries, naming the operation family.

    Returns:
        The text.

    Raises:
        InvalidDocumentFailure: If the value is not text or is blank, which means the row was
            written outside the documented shape.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(message, field=field)
    return value


def _require_event_id(value: str, *, message: str) -> EventId:
    """Prove one stored pointer is a D-04 `event:<uuid7>` identifier.

    Args:
        value: Stored pointer text.
        message: Safe text the failure carries, naming the operation family.

    Returns:
        The validated identifier.

    Raises:
        InvalidDocumentFailure: If the text is not an event identifier, so the receipt cannot be
            followed to the result it claims to point at.
    """
    try:
        return _EVENT_ID_ADAPTER.validate_python(value)
    except ValidationError as error:
        raise InvalidDocumentFailure(message, field="response_hash") from error
