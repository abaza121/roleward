"""Start or resume the one study session a learner holds for one activity.

I3.06 fixes the rule in two sentences: resume "the latest session for the same activity" and
"create a new session only when none is resumable". This module implements that rule against
authoritative records only, so a reload after a restart, a dropped stream or a stale browser tab
lands on the session the learner was already working in instead of a second one (S4-01).

Scope before anything
---------------------
`start_session` reads the activity and the exact lesson version the caller names through their
scoped stores before it touches a session row. Both statements carry the owner and journey
predicates, so another owner's activity, another journey's activity and an identifier that does not
exist raise one identical `NotFoundFailure` (D-06). A denied request therefore reads no session row,
parses no stored session payload and writes nothing.

The resumability rule
---------------------
A stored session is resumable exactly when its own record says it is still open
(`StudySessionStatus.ACTIVE`). The verdict consults no derived read model. A session whose last turn
was committed but whose projection onto the session record has not been rendered yet is still
`ACTIVE`, so it stays resumable and this read returns the committed turn again; that is the card's
"complete-but-unrendered run stays resumable", and it is why `SessionResumption.UNRENDERED_TURN`
exists instead of a status-only answer. A session whose record is `COMPLETE` is finished: the next
start mints a new session, and the finished one stays readable under its own identifier and version
instead of being rewritten.

What a resumed session keeps
----------------------------
The session record pins the lesson version it works through and the pack version it may retrieve
from (LKRES §3). This operation never replaces either pin: it returns the lesson row at the pinned
version, the rubric the activity is judged against, the last completed turn and any saved draft.
When a newer lesson version has since been stored, the response reports the relation
(`SessionLessonState.SUPERSEDED` with both versions) and still returns the pinned lesson's body and
exercise, so the learner sees what they were working on instead of a silently substituted lesson.

Drafts are not turns
--------------------
`SessionDraft` is the saved text of an unfinished answer: it is returned as `draft` and is never
reported as the last completed turn. Only a committed turn event in the journal is a turn, so an
interrupted stream or an unsent learner message cannot be mistaken for validated content (Engine
Spec §4.4; S4-01).

What this module does not do
----------------------------
It opens no connection, runs no SQL, reads no clock of its own and imports no adapter. Records come
through `RecordStore`, lesson rows through `LessonStore`, and session rows and committed turns
through `SessionStore`. It writes exactly one record — a brand-new session — and only when no
session of the activity is resumable; turns stay append-only events owned by I3.08, so no
conversation table and no second write path exist here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final, Protocol, runtime_checkable

from roleward.engine.contracts.ids import ActivityId, EventId, SessionId
from roleward.engine.contracts.notebook import (
    SessionDraft,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TutorTurn,
)
from roleward.engine.contracts.planning import Activity, Rubric
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, RecordStore

# I3.05 already implements the scope-first activity read, the one-rubric-per-activity read and the
# exact-version pack read, and this card's allowlist excludes `lesson.py` so they cannot be promoted
# to public names here. They are reused rather than copied: a second version of the one-rubric rule
# would be a second place for plan §7.1's key to drift.
from roleward.engine.runtime.lesson import (
    LessonStore,
    StoredLesson,
    _activity,  # pyright: ignore[reportPrivateUsage]
    _activity_rubric,  # pyright: ignore[reportPrivateUsage]
    _pinned_pack,  # pyright: ignore[reportPrivateUsage]
)

#: First version of a session record; `records.put` assigns the successor of the stored version.
FIRST_SESSION_VERSION: Final[int] = 1

#: Journal `event_type` a committed session turn is stored under (Engine Spec §3.4
#: `session_message_saved`). I3.08 writes it and this module reads it, so the string is stated once
#: here and the adapter filters on it rather than guessing which journal rows are turns.
SESSION_TURN_EVENT_TYPE: Final[str] = "session_message_saved"

#: Journal `aggregate_type` of a committed session turn. The aggregate is the session, so
#: `aggregate_id` is the `session:<uuid7>` identifier the turn belongs to.
SESSION_TURN_AGGREGATE_TYPE: Final[str] = "session"


class SessionResumption(StrEnum):
    """Why `start_session` returned the session it returned (I3.06; S4-01).

    The member is the card's "the response says why it is resumable": a caller renders the saved
    work when the member is not `NEW`, and knows that a `NEW` member means the learner's previous
    session was finished rather than lost.

    Attributes:
        OPEN: The session's own record is still `active`, so nothing had to be recovered (I3.06
            "resume the latest session for the same activity"; S4-01 "resume after reload").
        UNRENDERED_TURN: A turn is committed for the session but the session record has not
            recorded it yet, so this read returns it to be rendered again. This is the card's
            complete-but-unrendered run: the journal row exists, the projection onto the session
            record does not, and the session is still resumable (plan §7.2 keeps the pointer on the
            session).
        NEW: No session of the activity was resumable, so a new one was created (I3.06 "create a
            new session only when none is resumable").
    """

    OPEN = "open"  # I3.06; S4-01.
    UNRENDERED_TURN = "unrendered_turn"  # I3.06 complete-but-unrendered run; plan §7.2.
    NEW = "new"  # I3.06 "create a new session only when none is resumable".


class SessionLessonState(StrEnum):
    """How the session's pinned lesson version stands against the activity's newest stored lesson.

    LKRES §3 fixes a lesson's pins for its whole life ("historical turns and assessments retain
    original references"), so a session keeps reading the version it started on. This value states
    the relation instead of acting on it: I3.06 reports a stale lesson version rather than silently
    swapping in the newest one.

    Attributes:
        CURRENT: The pinned lesson version is the activity's newest stored version.
        SUPERSEDED: A newer lesson version exists. The response carries both versions and the
            pinned lesson's body, exercise and citations, so the learner can see what they were
            working on (LKRES §3 "refresh or selection changes create a new pack revision").
    """

    CURRENT = "current"  # LKRES §3 frozen pins.
    SUPERSEDED = "superseded"  # LKRES §3 historical references; I3.06 reports it.


@dataclass(frozen=True, slots=True)
class StoredSession:
    """One committed session record as storage holds it.

    `StudySession` is the contract; this value adds the record version and the stored provenance a
    caller needs before it may append to the session, and it is the decoded row, so a reader never
    reconstructs the version from a status or a timestamp.

    Attributes:
        session: The stored `StudySession` contract record.
        version: Record version the session row holds; positive, and the value a later write names
            as its expected version.
        content_hash: SHA-256 of the stored payload, already re-verified by the record store before
            this value was returned.
        created_at: Commit instant of this row version, timezone-aware.
    """

    session: StudySession
    version: int
    content_hash: str
    created_at: datetime

    def __post_init__(self) -> None:
        """Prove the row is a coherent stored session rather than a partial decode.

        Raises:
            ValueError: If the version is not positive, the content hash is not a lowercase
                SHA-256 digest, or the timestamp is naive. Each is a stored-content defect, not a
                learner outcome.
        """
        if self.version < FIRST_SESSION_VERSION:
            raise ValueError("a stored session version is positive")
        if len(self.content_hash) != 64 or any(
            character not in "0123456789abcdef" for character in self.content_hash
        ):
            raise ValueError("a stored session content hash is a lowercase SHA-256 digest")
        if self.created_at.utcoffset() is None:
            raise ValueError("a stored session carries a timezone-aware commit instant")


@dataclass(frozen=True, slots=True)
class SessionCommit:
    """One new session a caller asks storage to write, prepared before the transaction opens.

    It holds validated values only: no connection and no clock. A session is created once and then
    versioned as its pointer and draft change (I3.08, I3.11), so the first write is the only one
    this card performs.

    Attributes:
        session: The session to create, at `FIRST_SESSION_VERSION`.
        created_at: Commit instant from the caller's clock, timezone-aware.
    """

    session: StudySession
    created_at: datetime

    def __post_init__(self) -> None:
        """Refuse a first write that does not describe a session the learner could resume.

        Raises:
            ValueError: If the timestamp is naive, the session is not `active`, or it already
                carries a last-turn pointer or a draft. A new session starts open and empty; a
                commit carrying recovered state would describe a session this call did not create,
                and its earlier versions would be missing.
        """
        if self.created_at.utcoffset() is None:
            raise ValueError("a session commit needs a timezone-aware instant")
        if self.session.status is not StudySessionStatus.ACTIVE:
            raise ValueError("a new session is committed active; a finished one is not created")
        if self.session.last_turn is not None or self.session.draft is not None:
            raise ValueError(
                "a new session is committed with no last turn and no draft; recovered state "
                "belongs to a later version of a session that already exists"
            )


@dataclass(frozen=True, slots=True)
class StoredTurn:
    """One committed session turn, read back from the append-only journal.

    Plan §7.2 keeps tutor turns in the journal and only a pointer on the session, so a resume reads
    the turn it needs to re-render from the event the pointer names. The event identifier travels
    with the turn because the pointer, not the turn payload, carries it.

    Attributes:
        event_id: `event:<uuid7>` identifier of the committed turn event.
        turn: The committed `TutorTurn` payload.
    """

    event_id: EventId
    turn: TutorTurn


@dataclass(frozen=True, slots=True)
class StartSessionRequest:
    """One request to start or resume the session of one activity through one lesson version.

    The request names no owner and no journey: the `Scope` supplies authorisation. It carries no
    replay key, because this operation is idempotent by resumption rather than by a stored key: a
    retried start finds the session it created and returns it instead of minting a second one.

    Attributes:
        activity_id: `activity:<uuid7>` activity the learner works on (PRD
            `StudySession.activityId`).
        lesson_version: Exact lesson version the learner asked to work through; a new session pins
            it, and a resumed session reports its own pin against it.
        pack: Pack version the session may retrieve from (LKRES §3 "StudySession references the
            lesson and current allowed pack version"). It is validated and pinned when a session is
            created and never replaces a resumed session's pin.
    """

    activity_id: ActivityId
    lesson_version: int
    pack: SourcePackRef

    def __post_init__(self) -> None:
        """Refuse a request whose fields could not identify one session.

        Raises:
            ValueError: If the lesson version is not positive or the pack is not a `SourcePackRef`.
                Both are caller defects, refused before anything is read.
        """
        if type(self.lesson_version) is not int or self.lesson_version < 1:
            raise ValueError("a start-session request names one positive lesson version")
        if type(self.pack) is not SourcePackRef:
            raise ValueError("a start-session request names one SourcePackRef")


@dataclass(frozen=True, slots=True)
class StartedSession:
    """The outcome of one `start_session` call: the session and everything a learner resumes with.

    Attributes:
        stored: The session record returned, with its version. A resumed call returns the row that
            was already there; a new call returns the row this call committed.
        activity: The scoped activity the session serves, so a renderer shows the learner's own
            activity without a second read.
        lesson: The lesson version the session pins, with its body, exercise and citations. On a
            resumed session this is the pinned version even when a newer one exists.
        rubric: The activity's frozen rubric record, whose own `version` may be newer than the
            lesson's `rubric_version` pin; both values are visible in the response.
        resumed: True when an existing session was returned instead of a new one being created.
        resumption: Why this session is the resumable one (or why none was).
        lesson_state: Whether the pinned lesson version is the activity's newest stored one.
        latest_lesson_version: Newest stored lesson version of the activity, which equals the pin
            for `SessionLessonState.CURRENT` and is greater for `SUPERSEDED`.
        last_turn: The last completed turn of the session, or `None` before any turn.
    """

    stored: StoredSession
    activity: Activity
    lesson: StoredLesson
    rubric: Rubric
    resumed: bool
    resumption: SessionResumption
    lesson_state: SessionLessonState
    latest_lesson_version: int
    last_turn: TutorTurn | None

    @property
    def session(self) -> StudySession:
        """Return the stored session contract record.

        Returns:
            The `StudySession` with its lesson and pack pins, status, last-turn pointer and draft.
        """
        return self.stored.session

    @property
    def exercise(self) -> str:
        """Return the exercise and visible rubric text the learner answers.

        Returns:
            The pinned lesson's exercise, exactly as it was materialised (I3.05).
        """
        return self.lesson.lesson.exercise

    @property
    def draft(self) -> SessionDraft | None:
        """Return the saved draft, which is never a completed turn.

        Returns:
            The draft the session holds, or `None` when nothing is pending.
        """
        return self.stored.session.draft

    def __post_init__(self) -> None:
        """Prove the session, lesson, rubric and turn describe one scoped activity.

        Raises:
            ValueError: If the session, lesson or rubric names another activity, the session's
                lesson pin disagrees with the lesson read for it, the lesson-state fields contradict
                each other, a resumed call reports `NEW`, or the last turn belongs to another
                session. Each case would let a response describe two different pieces of work.
        """
        session = self.stored.session
        if session.activity_id != self.activity.id:
            raise ValueError("a started session names the activity read for it")
        if self.lesson.lesson.activity_id != self.activity.id:
            raise ValueError("a started session returns the lesson of the activity read for it")
        if self.rubric.activity_id != self.activity.id:
            raise ValueError("a started session returns the rubric of the activity read for it")
        if session.lesson_version != self.lesson.lesson.version:
            raise ValueError("a started session returns the lesson version it pins")
        if self.resumed is (self.resumption is SessionResumption.NEW):
            raise ValueError("a resumed session states why, and a new one reports that it is new")
        if self.lesson_state is SessionLessonState.CURRENT:
            if self.latest_lesson_version != session.lesson_version:
                raise ValueError("a current lesson state names the pinned version as the newest")
        elif self.latest_lesson_version <= session.lesson_version:
            raise ValueError("a superseded lesson state names a version newer than the pin")
        if self.last_turn is not None and self.last_turn.session_id != session.id:
            raise ValueError("a started session returns only a turn of its own session")


@runtime_checkable
class SessionStore(Protocol):
    """The scope-filtered session reads and the one session write `start_session` needs.

    The adapter owns the SQL. Every method takes the caller's `Scope` first and applies it inside
    the statement, so another owner's session or event is invisible rather than fetched and
    discarded (D-06). The engine never opens a transaction.
    """

    def resumable_session(self, scope: Scope, activity_id: ActivityId) -> StoredSession | None:
        """Read the newest session of one activity whose own record says it is still open.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity whose session is resumed.

        Returns:
            The newest session whose stored status is `active`, or `None` when the activity holds
            no resumable session. A finished session and another owner's session are both `None`
            here; a finished session stays readable through the record store.

        Raises:
            InvalidDocumentFailure: If a stored session row does not decode, its content hash no
                longer describes it, or its payload names another identifier.
        """
        ...

    def create_session(self, scope: Scope, request: SessionCommit) -> StoredSession:
        """Commit one new session record inside the repository's one write transaction.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared session and the caller's commit instant.

        Returns:
            The committed record, read back and hash-verified after the write.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have, or the session
                identifier already exists outside the scope. Identical to a read (D-06).
            ConflictFailure: If a session under this identifier already exists in the scope.
                Nothing is written.
            InvalidDocumentFailure: If the committed row cannot be read back as the session
                written.
            ValueError: If the scope names no journey or the request is not a `SessionCommit`.
        """
        ...

    def last_turn(self, scope: Scope, session: StudySession) -> StoredTurn | None:
        """Read the newest committed turn of one session from the append-only journal.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session: Session whose committed turns are read.

        Returns:
            The newest committed turn event of the session, with the event identifier the session's
            pointer names, or `None` when the journal holds no turn for it. A turn committed after
            the session's pointer was written is still returned: that is the unrendered case this
            card keeps resumable.

        Raises:
            InvalidDocumentFailure: If a stored turn event payload does not decode as a `TutorTurn`,
                names another session, or carries a malformed event identifier.
        """
        ...


def mint_session_id() -> SessionId:
    """Mint one study-session identifier in D-04's instance grammar.

    Returns:
        `session:` followed by a lowercase UUIDv7, so stored identifiers sort in creation order.
    """
    return f"session:{uuid.uuid7()}"


def start_session(
    scope: Scope,
    request: StartSessionRequest,
    *,
    records: RecordStore,
    lessons: LessonStore,
    sessions: SessionStore,
    clock: object,
    new_session_id: Callable[[], SessionId] = mint_session_id,
) -> StartedSession:
    """Start or resume the session of one activity through one lesson version.

    The order is observable and is the card's contract: authorise the activity, then the exact
    lesson version, then read the activity's rubric, and only then look at a session. A request that
    names a foreign or unknown activity or lesson is refused before any session row is read, and a
    request with no resumable session creates exactly one.

    Args:
        scope: Journey-scoped authorisation; a session belongs to the journey's activity.
        request: The activity, lesson version and pack the learner asked for.
        records: Scope-filtered record store the activity, rubric and requested pack are read from.
        lessons: Scope-filtered lesson rows the pinned lesson version is read from.
        sessions: Scope-filtered session rows and the journal turn of a resumed session.
        clock: Callable returning the commit instant; timezone-aware.
        new_session_id: Source of a new `session:<uuid7>` identifier. Injected so a test can fix
            it; the default mints one per new session.

    Returns:
        The session with the lesson, rubric, last completed turn and draft to resume with, and the
        closed reason it is the resumable one.

    Raises:
        ValueError: If the scope is not journey-scoped, the request is not a `StartSessionRequest`,
            the clock is not callable or the identifier source is not callable. Caller defects,
            refused before anything is read.
        NotFoundFailure: If the activity, the requested lesson version or the requested pack is not
            visible in the scope. A foreign and an unknown identifier raise the identical failure.
        ValidationFailure: With `INVALID_DOCUMENT` when the activity holds no frozen rubric or more
            than one, because an unassessable session would be started.
        InvalidDocumentFailure: If a stored record, lesson row or session row does not decode, the
            session's pointer names a turn the journal does not hold, or the committed session
            differs from the one written.
        ConflictFailure: If a session under the freshly minted identifier already exists.
    """
    if scope.journey_id is None:
        raise ValueError("start_session needs a journey-scoped Scope")
    if type(request) is not StartSessionRequest:
        raise ValueError("start_session needs one StartSessionRequest")
    if not callable(new_session_id):
        raise ValueError("start_session needs a callable session-identifier source")
    instant = _clock_value(clock)

    # Authorise first. The activity read and the lesson read both apply the scope inside their
    # statement, so another owner's activity, another journey's activity, a foreign lesson version
    # and an unknown one are one identical not-found, and no session row is touched for either.
    activity = _activity(records, scope, request.activity_id)
    requested = lessons.stored_lesson(scope, activity.id, request.lesson_version)
    _require_lesson_of_activity(requested, activity)
    # The rubric is read before a session exists: I3.05 freezes it with the lesson, so a missing or
    # ambiguous one is a stored-content defect rather than a session that could never be assessed.
    rubric = _activity_rubric(records, scope, activity)

    resumable = sessions.resumable_session(scope, activity.id)
    if resumable is None:
        return _new_session(
            scope,
            request,
            activity=activity,
            lesson=requested,
            rubric=rubric,
            records=records,
            lessons=lessons,
            sessions=sessions,
            instant=instant,
            new_session_id=new_session_id,
        )
    return _resumed_session(
        scope,
        resumable,
        activity=activity,
        requested=requested,
        rubric=rubric,
        lessons=lessons,
        sessions=sessions,
    )


def _new_session(
    scope: Scope,
    request: StartSessionRequest,
    *,
    activity: Activity,
    lesson: StoredLesson,
    rubric: Rubric,
    records: RecordStore,
    lessons: LessonStore,
    sessions: SessionStore,
    instant: datetime,
    new_session_id: Callable[[], SessionId],
) -> StartedSession:
    """Create the activity's first resumable session and return it with its lesson state.

    The requested pack is read through the scoped record store before the session is written, so a
    session never pins a pack version a later turn could not resolve. The new session starts open
    with no turn and no draft; its identifier is minted here, not by the adapter.

    Args:
        scope: Journey-scoped authorisation.
        request: The validated request naming the pack to pin.
        activity: The scoped activity the session serves.
        lesson: The lesson version the session pins, already read in scope.
        rubric: The activity's frozen rubric.
        records: Scoped record store the requested pack is read from.
        lessons: Scope-filtered lesson rows, used for the newest-version comparison.
        sessions: Session store that commits the new record.
        instant: Commit instant from the caller's clock.
        new_session_id: Source of the new session identifier.

    Returns:
        The started session, reporting `SessionResumption.NEW`.

    Raises:
        NotFoundFailure: If the requested pack version is not visible in the scope.
        InvalidDocumentFailure: If the committed session differs from the one written, or the
            pinned lesson is not a stored version of the activity.
        ConflictFailure: If the minted identifier already names a session in the scope.
    """
    _pinned_pack(records, scope, request.pack)
    session = StudySession(
        id=new_session_id(),
        activity_id=activity.id,
        lesson_version=lesson.lesson.version,
        pack=request.pack,
        status=StudySessionStatus.ACTIVE,
    )
    stored = sessions.create_session(scope, SessionCommit(session=session, created_at=instant))
    if stored.session != session:
        raise InvalidDocumentFailure(
            "the committed session differs from the session this call created",
            record_id=session.id,
            field="session",
        )
    lesson_state, latest_version = _lesson_progress(lessons, scope, activity, lesson)
    return StartedSession(
        stored=stored,
        activity=activity,
        lesson=lesson,
        rubric=rubric,
        resumed=False,
        resumption=SessionResumption.NEW,
        lesson_state=lesson_state,
        latest_lesson_version=latest_version,
        last_turn=None,
    )


def _resumed_session(
    scope: Scope,
    stored: StoredSession,
    *,
    activity: Activity,
    requested: StoredLesson,
    rubric: Rubric,
    lessons: LessonStore,
    sessions: SessionStore,
) -> StartedSession:
    """Return an existing resumable session with its pinned lesson, last turn and draft.

    The session's own pins win: when it works through a different lesson version than the request
    named, the pinned version is read and returned, and the lesson state reports whether a newer
    version exists. Nothing is written, so the session's record version and content stay untouched.

    Args:
        scope: Journey-scoped authorisation.
        stored: The resumable session record.
        activity: The scoped activity the session serves.
        requested: The lesson version the caller named, already read in scope.
        rubric: The activity's frozen rubric.
        lessons: Scope-filtered lesson rows the pinned version is read from.
        sessions: Session store the last committed turn is read from.

    Returns:
        The started session, reporting why it is resumable.

    Raises:
        NotFoundFailure: If the session's pinned lesson version is no longer visible in the scope;
            a lesson row is append-only, so this is a stored-content defect reported as the same
            not-found a read raises.
        InvalidDocumentFailure: If the pinned lesson is not a stored version of the activity, or the
            session's pointer names a turn the journal does not hold.
    """
    pinned = requested
    if requested.lesson.version != stored.session.lesson_version:
        pinned = lessons.stored_lesson(scope, activity.id, stored.session.lesson_version)
        _require_lesson_of_activity(pinned, activity)
    lesson_state, latest_version = _lesson_progress(lessons, scope, activity, pinned)
    last_turn, resumption = _turn_state(stored.session, sessions.last_turn(scope, stored.session))
    return StartedSession(
        stored=stored,
        activity=activity,
        lesson=pinned,
        rubric=rubric,
        resumed=True,
        resumption=resumption,
        lesson_state=lesson_state,
        latest_lesson_version=latest_version,
        last_turn=last_turn,
    )


def _lesson_progress(
    lessons: LessonStore, scope: Scope, activity: Activity, pinned: StoredLesson
) -> tuple[SessionLessonState, int]:
    """Compare the session's pinned lesson version with the activity's newest stored one.

    Args:
        lessons: Scope-filtered lesson rows.
        scope: Owner and journey the newest lesson is read in.
        activity: Activity the session works through.
        pinned: Lesson row the session pins, already read.

    Returns:
        The relation and the newest stored lesson version, which equals the pin when current.

    Raises:
        InvalidDocumentFailure: If the newest stored version is older than the pinned one. A lesson
            version is append-only, so that state cannot describe one activity's history.
    """
    newest = lessons.current_lesson(scope, activity.id)
    latest = pinned.lesson.version if newest is None else newest.lesson.version
    if latest == pinned.lesson.version:
        return SessionLessonState.CURRENT, latest
    if latest > pinned.lesson.version:
        return SessionLessonState.SUPERSEDED, latest
    raise InvalidDocumentFailure(
        "the newest stored lesson version is older than the version the session pins",
        record_id=activity.id,
        field="lesson_version",
    )


def _turn_state(
    session: StudySession, stored_turn: StoredTurn | None
) -> tuple[TutorTurn | None, SessionResumption]:
    """Report the last completed turn of a session and why the session is resumable.

    The pointer on the session record and the journal are compared rather than trusted: a turn
    committed after the pointer was written has not been projected onto the session yet, and the
    card keeps that run resumable so a retry re-renders the committed turn instead of starting the
    activity again.

    Args:
        session: The resumable session, with the last-turn pointer its record holds.
        stored_turn: Newest committed turn event of the session, or `None` when the journal holds
            none.

    Returns:
        The last completed turn to re-render, or `None` before the first turn, with the closed
        reason the session is resumable.

    Raises:
        InvalidDocumentFailure: If the pointer names a turn the journal does not hold, names another
            turn at the same index, or is ahead of the newest committed turn. A turn is append-only,
            so those states are stored-content defects rather than recoverable ones.
    """
    pointer = session.last_turn
    if pointer is None:
        if stored_turn is None:
            return None, SessionResumption.OPEN
        return stored_turn.turn, SessionResumption.UNRENDERED_TURN
    if stored_turn is None:
        raise InvalidDocumentFailure(
            "the session's last-turn pointer names an event the journal does not hold",
            record_id=session.id,
            field="last_turn",
        )
    if stored_turn.event_id == pointer.event_id:
        if stored_turn.turn.index != pointer.index:
            raise InvalidDocumentFailure(
                "the session's last-turn pointer and its committed turn disagree on the index",
                record_id=session.id,
                field="last_turn",
            )
        return stored_turn.turn, SessionResumption.OPEN
    if stored_turn.turn.index > pointer.index:
        return stored_turn.turn, SessionResumption.UNRENDERED_TURN
    raise InvalidDocumentFailure(
        "the newest committed turn of the session is older than its last-turn pointer",
        record_id=session.id,
        field="last_turn",
    )


def _require_lesson_of_activity(stored: StoredLesson, activity: Activity) -> None:
    """Refuse a lesson row that does not belong to the activity this call authorised.

    Args:
        stored: Lesson row read at the requested or pinned version.
        activity: The scoped activity the session serves.

    Raises:
        InvalidDocumentFailure: If the lesson names another activity. The table's key makes this
            impossible for a row the store returns, so it is a stored-content defect reported
            rather than a value the response would carry.
    """
    if stored.lesson.activity_id != activity.id:
        raise InvalidDocumentFailure(
            "the lesson row names another activity than the one this call authorised",
            record_id=activity.id,
            field="activity_id",
        )


def _clock_value(clock: object) -> datetime:
    """Read the injected clock once and prove it returned a usable instant.

    Args:
        clock: Callable returning the commit instant, or any value a caller supplied by mistake.

    Returns:
        The timezone-aware instant the new session records.

    Raises:
        ValueError: If `clock` is not callable, or the instant it returned is naive. Both are
            caller defects; a naive instant would compare as local time on one machine and UTC on
            another.
    """
    if not callable(clock):
        raise ValueError("start_session needs a callable clock")
    instant = clock()
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("the session clock must return a timezone-aware datetime")
    return instant
