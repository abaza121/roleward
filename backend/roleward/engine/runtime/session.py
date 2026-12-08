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

Exposure is exposure, not evidence
---------------------------------
I3.11 adds `record_exposure`: a completed reading, a viewed hint and a viewed direct solution. The
event is append-only and scoped, and it carries the session, the activity, the exact lesson and
objective versions the learner saw and the time. Plan §7.2 keeps exposure out of `records` for the
same reason it keeps tutor turns there: `events` is the one append-only journal, so no exposure
table, no rewritten row and no second write path exist. `ExposurePayload.kind` distinguishes the
three cases and `EXPOSURE_ASSISTANCE` states what each one means for the answer that follows.

Exposure never grades. It records no criterion result, no aggregate, no evidence record and no
observation (T16; IDD §5.2 row 7), so `record_exposure` is a journal append and nothing else. The
one state an exposure may support is `familiar`, and that ceiling belongs to the skill projection
(`roleward.engine.runtime.evidence.METHOD_CEILINGS`), not to this operation: this module states the
assistance the next attempt carries and stops there.

Assistance carries forward
--------------------------
A reading is the activity's normal study step, so it records `unassisted`; a viewed hint records
`hints` and a viewed direct solution records `direct_solution` (Engine Spec §5.3). The attempt after
an exposure must carry that assistance, so `assistance_for_next_attempt` reads the strongest
exposure recorded for the activity: a hint or a solution is never erased by a later reading, because
assistance already received cannot be un-received, and an assisted answer must not be treated as
independent mastery (IDD §5.2). Exposure never mutates an earlier attempt or evaluation.

What this module does not do
----------------------------
It opens no connection, runs no SQL, reads no clock of its own and imports no adapter. Records come
through `RecordStore`, lesson rows through `LessonStore`, session rows and committed turns
through `SessionStore`, and exposure events through `ExposureSessionStore`. It writes exactly one
record — a brand-new session — and only when no session of the activity is resumable; turns and
exposures stay append-only events owned by I3.08 and I3.11, so no conversation or exposure table and
no second write path exist here.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol, Self, runtime_checkable

from pydantic import model_validator

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import (
    ActivityId,
    EventId,
    ObjectiveId,
    ResourceId,
    RunId,
    SessionId,
    SourceId,
)
from roleward.engine.contracts.notebook import (
    SessionDraft,
    SourcePackRef,
    StudySession,
    StudySessionStatus,
    TutorTurn,
)
from roleward.engine.contracts.planning import Activity, Rubric
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import (
    InvalidDocumentFailure,
    RecordStore,
    payload_content_hash,
)
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure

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
from roleward.engine.runtime.operation_registry import RECORD_EXPOSURE

#: First version of a session record; `records.put` assigns the successor of the stored version.
FIRST_SESSION_VERSION: Final[int] = 1

#: Journal `event_type` a committed session turn is stored under (Engine Spec §3.4
#: `session_message_saved`). I3.08 writes it and this module reads it, so the string is stated once
#: here and the adapter filters on it rather than guessing which journal rows are turns.
SESSION_TURN_EVENT_TYPE: Final[str] = "session_message_saved"

#: Journal `aggregate_type` of a committed session turn. The aggregate is the session, so
#: `aggregate_id` is the `session:<uuid7>` identifier the turn belongs to.
SESSION_TURN_AGGREGATE_TYPE: Final[str] = "session"

#: Journal `event_type` one recorded exposure is stored under (plan §7.2; I3.11).
#:
#: The telemetry vocabulary names the same domain event `exposure_recorded`, and the journal keeps
#: the exposure beside the turns it is about rather than in a table of its own.
EXPOSURE_EVENT_TYPE: Final[str] = "exposure_recorded"

#: Journal `aggregate_type` of a recorded exposure. The aggregate is the activity, so
#: `aggregate_id` is the `activity:<uuid7>` identifier the exposure is about; the session travels in
#: the payload as provenance, because the next attempt on that activity is what the assistance is
#: read for.
EXPOSURE_AGGREGATE_TYPE: Final[str] = "activity"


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


# -------------------------------------------------------------------------------------------------
# I3.11: exposure events and the assistance they carry forward.
# -------------------------------------------------------------------------------------------------

#: Assistance levels an exposure may record, weakest first.
#:
#: A hint is stronger help than a reading, and a direct solution is stronger still, so the strongest
#: recorded exposure is the assistance the next attempt must carry. `AssistanceLevel.UNKNOWN` is
#: deliberately absent: an exposure always states what it gave the learner, and a stored exposure
#: claiming unrecorded assistance is a document defect rather than a conservative default.
ASSISTANCE_STRENGTH: Final[tuple[AssistanceLevel, ...]] = (
    AssistanceLevel.UNASSISTED,
    AssistanceLevel.HINTS,
    AssistanceLevel.DIRECT_SOLUTION,
)


class ExposureKind(StrEnum):
    """The three exposures one activity can record (I3.11; T16; IDD §5.2 row 7).

    IDD §5.2 row 7 says a checked-off lesson or a viewed answer "updates activity progress only and
    never a skill state", and Engine Spec §5.3 keeps hints, direct solutions and unassisted answers
    distinguishable. The members are exactly the three cases the card names, and each one states
    what the next attempt carries through `EXPOSURE_ASSISTANCE`.

    Attributes:
        READING_COMPLETED: The learner finished reading the lesson (IDD §5.2 "completed reading";
            Engine Spec §5.2 "activity exposure").
        HINT_VIEWED: The learner revealed a hint (Engine Spec §5.3 "Hints").
        SOLUTION_VIEWED: The learner revealed the direct solution (Engine Spec §5.3 "direct
            solutions"; IDD §5.3 "a skip or revealed answer updates ... assistance metadata").
    """

    READING_COMPLETED = "reading_completed"  # IDD §5.2 "completed reading"; T16.
    HINT_VIEWED = "hint_viewed"  # Engine Spec §5.3 "Hints".
    SOLUTION_VIEWED = "solution_viewed"  # Engine Spec §5.3 "direct solutions".


#: Assistance one exposure records for the next attempt on the activity (Engine Spec §5.3).
#:
#: A reading is the activity's normal study step rather than help with the answer, so it records
#: `unassisted` and leaves an attempt independent. A viewed hint records `hints` and a viewed direct
#: solution records `direct_solution`, which is what keeps an assisted answer distinguishable from
#: an independent one. The mapping is total over `ExposureKind`, so a new kind cannot be added
#: without stating what the attempt after it carries.
EXPOSURE_ASSISTANCE: Final[Mapping[ExposureKind, AssistanceLevel]] = MappingProxyType(
    {
        ExposureKind.READING_COMPLETED: AssistanceLevel.UNASSISTED,
        ExposureKind.HINT_VIEWED: AssistanceLevel.HINTS,
        ExposureKind.SOLUTION_VIEWED: AssistanceLevel.DIRECT_SOLUTION,
    }
)


class ExposurePayload(StrictModel):
    """The append-only payload one recorded exposure event carries (I3.11; plan §7.2).

    The event type and the aggregate identify an exposure; this payload is everything a reader or a
    projection needs without a second table. It names the exact lesson and objective versions the
    learner saw, the session it happened in, the activity it advances and the assistance the next
    attempt on that activity must carry. It carries no criterion result, no aggregate and no
    evidence identifier, because an exposure never grades (IDD §5.2 row 7).

    Attributes:
        session_id: `session:<uuid7>` session the exposure happened in; the event's aggregate is the
            activity, so the session travels here as provenance.
        activity_id: `activity:<uuid7>` activity the exposed lesson teaches.
        lesson_version: Exact lesson version the learner read, hinted or solved.
        objective_id: Objective the lesson pins (LKRES §3 "activity/objective IDs and versions").
        objective_version: Exact objective version the lesson was materialised against, so a later
            objective revision cannot describe an earlier exposure.
        kind: Which of the three exposures this event records.
        assistance: Assistance the next attempt on this activity carries; the mapping from `kind` is
            `EXPOSURE_ASSISTANCE`, and the validator refuses a stored payload that contradicts it.
        source_ids: Captured sources the learner was exposed to, each once.
        resource_ids: Canonical resources involved, each once.
    """

    session_id: SessionId
    activity_id: ActivityId
    lesson_version: RecordVersion
    objective_id: ObjectiveId
    objective_version: RecordVersion
    kind: ExposureKind
    assistance: AssistanceLevel
    source_ids: tuple[SourceId, ...] = ()
    resource_ids: tuple[ResourceId, ...] = ()

    @model_validator(mode="after")
    def _one_kind_with_its_assistance(self) -> Self:
        """Require the assistance and references to describe one coherent exposure.

        Returns:
            The validated payload unchanged.

        Raises:
            ValueError: If the assistance contradicts the kind, or one source or resource repeats.
                An exposure that recorded `unassisted` after revealing a solution would misstate the
                answer that follows, and a repeated reference would count one observation twice
                (IDD §5.1).
        """
        expected = EXPOSURE_ASSISTANCE[self.kind]
        if self.assistance is not expected:
            raise ValueError(
                f"a {self.kind.value} exposure records {expected.value} assistance for the next "
                f"attempt, but this payload says {self.assistance.value}; IDD §5.2 keeps an "
                "assisted answer distinguishable from an independent one."
            )
        for label, identifiers in (
            ("source", self.source_ids),
            ("resource", self.resource_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"an exposure lists each of its {label}s once; a repeated reference would "
                    "count one observation twice (IDD §5.1)."
                )
        return self


@dataclass(frozen=True, slots=True)
class ExposureRequest:
    """One exposure a caller asks the runtime to record, prepared before anything is read.

    The request names no owner and no journey: the `Scope` supplies authorisation, and the session
    it names must be visible in that scope. It carries no aggregate or evidence identifier, because
    the event is exposure rather than a judged result (T16).

    Attributes:
        session_id: `session:<uuid7>` session the exposure happened in.
        lesson_version: Exact lesson version the learner saw; it must be the version the session
            works through, so an exposure cannot attach itself to a lesson the learner never read.
        objective_id: Objective the learner was exposed to, which must be the one the lesson pins.
        kind: Which of the three exposures is recorded.
        replay_key: Caller-chosen key for this exposure; the same key with the same request replays
            the original event and writes no second one.
        source_ids: Captured sources the learner was exposed to, each once.
        resource_ids: Canonical resources involved, each once.
    """

    session_id: SessionId
    lesson_version: int
    objective_id: ObjectiveId
    kind: ExposureKind
    replay_key: str
    source_ids: tuple[SourceId, ...] = ()
    resource_ids: tuple[ResourceId, ...] = ()

    def __post_init__(self) -> None:
        """Refuse a request that could not identify one exposure.

        Raises:
            ValueError: If the lesson version is not positive, the kind is not one of the three
                exposures, the replay key is blank, or a source or resource repeats. Each is a
                caller defect, refused before anything is read.
        """
        if type(self.lesson_version) is not int or self.lesson_version < 1:
            raise ValueError("an exposure request names one positive lesson version")
        if type(self.kind) is not ExposureKind:
            raise ValueError("an exposure request names one ExposureKind")
        if type(self.replay_key) is not str or not self.replay_key.strip():
            raise ValueError("an exposure request names one non-blank replay key")
        for label, identifiers in (
            ("source", self.source_ids),
            ("resource", self.resource_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(f"an exposure request lists each of its {label}s once")


@dataclass(frozen=True, slots=True)
class StoredExposure:
    """One exposure event as the append-only journal holds it.

    The payload is decoded and validated when the adapter reads it, so a reader sees the exposure
    the event claims rather than a JSON document it must interpret. `occurred_at` is the event's own
    column, which is the time the caller recorded for the exposure.

    Attributes:
        event_id: `event:<uuid7>` identifier of the exposure event.
        payload: The validated exposure payload.
        occurred_at: Time the caller's clock recorded for the exposure, timezone-aware.
    """

    event_id: EventId
    payload: ExposurePayload
    occurred_at: datetime

    def __post_init__(self) -> None:
        """Prove the stored event describes one exposure at one instant.

        Raises:
            ValueError: If the timestamp is naive or the payload is not an `ExposurePayload`, which
                would mean a stored row was decoded as another event type.
        """
        if self.occurred_at.utcoffset() is None:
            raise ValueError("a stored exposure carries a timezone-aware instant")
        if type(self.payload) is not ExposurePayload:
            raise ValueError("a stored exposure carries one ExposurePayload")


@dataclass(frozen=True, slots=True)
class StoredExposureReceipt:
    """The replay guard's pointer to one committed exposure event.

    The frozen `idempotency_keys` row stores the digest of the request and one pointer to the
    operation's result; for `record_exposure` that pointer is the committed event identifier, so a
    replay returns the original exposure without a second append.

    Attributes:
        request_hash: Lowercase SHA-256 digest of the request the key committed.
        event_id: `event:<uuid7>` identifier of the committed exposure.
    """

    request_hash: str
    event_id: EventId

    def __post_init__(self) -> None:
        """Refuse a receipt this operation could not have written.

        Raises:
            ValueError: If the digest is not a lowercase SHA-256 value. A stored receipt that cannot
                be compared with a request is a document defect rather than a replay.
        """
        if len(self.request_hash) != 64 or any(
            character not in "0123456789abcdef" for character in self.request_hash
        ):
            raise ValueError("a stored exposure digest is a lowercase SHA-256 value")


@dataclass(frozen=True, slots=True)
class ExposureCommit:
    """One exposure event a caller asks storage to append, prepared before the transaction opens.

    It holds validated values only: no connection and no clock. The adapter verifies the replay key
    inside the one write transaction that appends the event and writes the guard, so a replay and a
    concurrent duplicate cannot both append.

    Attributes:
        event_id: `event:<uuid7>` identifier the caller minted for this exposure.
        payload: The validated exposure payload.
        replay_key: Caller-chosen key the event is bound to.
        request_hash: Digest of the request, which the guard compares on a replay.
        run_id: `run:<uuid7>` operation run that recorded the exposure, stored on the guard.
        occurred_at: Commit instant from the caller's clock, timezone-aware.
    """

    event_id: EventId
    payload: ExposurePayload
    replay_key: str
    request_hash: str
    run_id: RunId
    occurred_at: datetime

    def __post_init__(self) -> None:
        """Refuse a commit whose values could not be stored coherently.

        Raises:
            ValueError: If the payload is not an `ExposurePayload`, the replay key is blank, the
                digest is not a lowercase SHA-256 value, or the instant is naive. Each would make
                the appended event or its guard unreadable.
        """
        if type(self.payload) is not ExposurePayload:
            raise ValueError("an exposure commit carries one ExposurePayload")
        if type(self.replay_key) is not str or not self.replay_key.strip():
            raise ValueError("an exposure commit names one non-blank replay key")
        if len(self.request_hash) != 64 or any(
            character not in "0123456789abcdef" for character in self.request_hash
        ):
            raise ValueError("an exposure commit carries a lowercase SHA-256 request digest")
        if self.occurred_at.utcoffset() is None:
            raise ValueError("an exposure commit needs a timezone-aware instant")


@dataclass(frozen=True, slots=True)
class ExposureCommitResult:
    """The outcome of one exposure append: the event and the assistance the next attempt carries.

    Attributes:
        stored: The committed event, read back and decoded inside the same transaction.
        pending_assistance: Strongest assistance recorded for the activity, including this event,
            which is what the next attempt on it must carry.
        replayed: True when the replay key already committed this exact request, so nothing was
            appended.
    """

    stored: StoredExposure
    pending_assistance: AssistanceLevel
    replayed: bool

    def __post_init__(self) -> None:
        """Refuse a result whose assistance is not one an exposure could record.

        Raises:
            ValueError: If the pending assistance is outside `ASSISTANCE_STRENGTH`, which would let
                an exposure claim a level this operation never writes.
        """
        if self.pending_assistance not in ASSISTANCE_STRENGTH:
            raise ValueError("an exposure result carries a recorded assistance level")


@dataclass(frozen=True, slots=True)
class RecordedExposure:
    """The result of one `record_exposure` call: the appended event and what it means next.

    `assistance` is what this exposure itself recorded, while `next_attempt_assistance` is the
    strongest exposure of the activity including this one. They differ for a reading that follows a
    viewed hint: the reading is unassisted, and the next attempt is still assisted.

    Attributes:
        stored: The committed exposure event.
        next_attempt_assistance: Assistance the next attempt on the activity must carry.
        replayed: True when the replay key already committed this exposure, so no second event was
            appended.
    """

    stored: StoredExposure
    next_attempt_assistance: AssistanceLevel
    replayed: bool

    @property
    def event_id(self) -> EventId:
        """Return the committed exposure's event identifier.

        Returns:
            The `event:<uuid7>` identifier the replay guard points at.
        """
        return self.stored.event_id

    @property
    def session_id(self) -> SessionId:
        """Return the session the exposure happened in.

        Returns:
            The `session:<uuid7>` identifier the event payload carries.
        """
        return self.stored.payload.session_id

    @property
    def activity_id(self) -> ActivityId:
        """Return the activity the exposed lesson teaches.

        Returns:
            The `activity:<uuid7>` identifier the event is aggregated under.
        """
        return self.stored.payload.activity_id

    @property
    def lesson_version(self) -> int:
        """Return the exact lesson version the learner saw.

        Returns:
            The positive lesson version the event payload pins.
        """
        return self.stored.payload.lesson_version

    @property
    def objective_id(self) -> ObjectiveId:
        """Return the objective the exposed lesson pins.

        Returns:
            The `objective:<slug>` identifier from the lesson row.
        """
        return self.stored.payload.objective_id

    @property
    def objective_version(self) -> int:
        """Return the exact objective version the exposed lesson was materialised against.

        Returns:
            The positive objective version from the lesson row.
        """
        return self.stored.payload.objective_version

    @property
    def kind(self) -> ExposureKind:
        """Return which of the three exposures this event records.

        Returns:
            The reading, hint or solution view the caller recorded.
        """
        return self.stored.payload.kind

    @property
    def assistance(self) -> AssistanceLevel:
        """Return the assistance this exposure itself recorded.

        Returns:
            `unassisted` for a reading, `hints` for a viewed hint and `direct_solution` for a viewed
            solution.
        """
        return self.stored.payload.assistance

    @property
    def observed_at(self) -> datetime:
        """Return the time the exposure was recorded.

        Returns:
            The event's own `occurred_at` instant, timezone-aware.
        """
        return self.stored.occurred_at

    def __post_init__(self) -> None:
        """Prove the result never lowers the assistance this exposure recorded.

        Raises:
            ValueError: If the next-attempt assistance is outside `ASSISTANCE_STRENGTH` or weaker
                than the exposure's own level. A hint that the next attempt would not carry is
                exactly the false independence IDD §5.2 forbids.
        """
        if self.next_attempt_assistance not in ASSISTANCE_STRENGTH:
            raise ValueError("a recorded exposure states a recorded assistance level")
        if ASSISTANCE_STRENGTH.index(self.next_attempt_assistance) < ASSISTANCE_STRENGTH.index(
            self.assistance
        ):
            raise ValueError(
                "the assistance the next attempt carries is at least the assistance this exposure "
                "recorded; a weaker value would let an assisted answer look independent."
            )


@runtime_checkable
class ExposureSessionStore(Protocol):
    """The session read and the exposure reads and append `record_exposure` needs.

    The adapter owns the SQL. Every method takes the caller's `Scope` first and applies it inside
    the statement, so another owner's session or event is invisible rather than fetched and
    discarded (D-06). Exposure events are append-only journal rows: this protocol offers no update,
    delete or supersede path, because the only legal change to an event is a later event.
    """

    def stored_session(self, scope: Scope, session_id: SessionId) -> StoredSession:
        """Read one session row inside the caller's scope.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            session_id: `session:<uuid7>` session the exposure names.

        Returns:
            The decoded session with its record version and stored provenance.

        Raises:
            NotFoundFailure: If the session is not visible in the scope; a foreign and an unknown
                identifier raise the identical failure.
            InvalidDocumentFailure: If the stored row does not decode as one session, its content
                hash no longer describes it, or its payload names another identifier.
        """
        ...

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
        ...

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
        ...

    def commit_exposure(self, scope: Scope, request: ExposureCommit) -> ExposureCommitResult:
        """Append one exposure event and its replay guard in the repository's write transaction.

        Args:
            scope: Owner and journey-scoped authorisation; the row's scope columns come from here.
            request: The prepared event, payload, replay key, digest, run and commit instant.

        Returns:
            The committed event, the assistance the next attempt carries, and whether the key
            already committed this request. A replay appends nothing.

        Raises:
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key committed another request.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the committed row cannot be read back as the exposure
                written.
            ValueError: If the request is malformed; a caller defect, not a learner outcome.
        """
        ...

    def pending_assistance(self, scope: Scope, activity_id: ActivityId) -> AssistanceLevel | None:
        """Read the assistance the next attempt on one activity must carry.

        Args:
            scope: Owner and optional journey the caller is authorised for.
            activity_id: `activity:<uuid7>` activity whose exposures are folded.

        Returns:
            The strongest assistance recorded by any exposure of the activity in this scope, or
            `None` when the activity holds no exposure. A foreign or unknown activity is the same
            `None`, so the read is no existence oracle.

        Raises:
            InvalidDocumentFailure: If a stored exposure payload does not decode as one exposure.
        """
        ...


def exposure_request_hash(scope: Scope, request: ExposureRequest) -> str:
    """Digest the one request a replay key is bound to, without storing its text.

    The digest covers the authorised scope and every request field that decides which event is
    appended. The frozen `idempotency_keys` key is `(owner, operation, key)` with no journey column,
    so including the journey stops one key from replaying another journey's exposure.

    Args:
        scope: Owner and journey the exposure is authorised for.
        request: The validated exposure request.

    Returns:
        Lowercase hexadecimal SHA-256 of the canonical encoding of the request's facts.
    """
    return payload_content_hash(
        {
            "journey_id": scope.journey_id,
            "owner_id": scope.owner_id,
            "session_id": request.session_id,
            "lesson_version": request.lesson_version,
            "objective_id": request.objective_id,
            "kind": request.kind.value,
            "source_ids": list(request.source_ids),
            "resource_ids": list(request.resource_ids),
        }
    )


def strongest_assistance(levels: Sequence[AssistanceLevel]) -> AssistanceLevel | None:
    """Return the strongest recorded assistance, or `None` when nothing was recorded.

    The rule is a fold, not last-write: a later reading cannot erase an earlier hint, because the
    learner still received the hint and IDD §5.2 forbids treating an assisted answer as independent
    mastery. The function is pure and total over the exposure vocabulary, so the engine and the
    adapter share one definition rather than two.

    Args:
        levels: Assistance levels recorded by one activity's exposures, in any order.

        Returns:
            The strongest level on `ASSISTANCE_STRENGTH`, or `None` for an empty sequence.

        Raises:
            InvalidDocumentFailure: If a level is outside the exposure vocabulary, for example
                `unknown`. A stored exposure always states what it gave the learner.
    """
    strongest: AssistanceLevel | None = None
    for level in levels:
        if level not in ASSISTANCE_STRENGTH:
            raise InvalidDocumentFailure(
                "a recorded exposure carries an assistance level this operation never writes",
                field="assistance",
            )
        if strongest is None or ASSISTANCE_STRENGTH.index(level) > ASSISTANCE_STRENGTH.index(
            strongest
        ):
            strongest = level
    return strongest


def mint_exposure_event_id() -> EventId:
    """Mint one journal event identifier in D-04's instance grammar.

    Returns:
        `event:` followed by a lowercase UUIDv7, so stored events sort in creation order.
    """
    return f"event:{uuid.uuid7()}"


def mint_exposure_run_id() -> RunId:
    """Mint one correlation run identifier for the exposure's replay guard.

    Returns:
        `run:` followed by a lowercase UUIDv7. This operation records no operation run of its own,
        so the value only correlates the frozen idempotency row with the exposure event.
    """
    return f"run:{uuid.uuid7()}"


def assistance_for_next_attempt(
    scope: Scope, activity_id: ActivityId, *, exposures: ExposureSessionStore
) -> AssistanceLevel | None:
    """Read the assistance the next attempt on one activity must carry.

    The attempt submission calls this before it classifies its own assistance: a viewed hint or a
    viewed direct solution is assistance the learner already received, so the next attempt on that
    activity carries it rather than reporting an independent answer (Engine Spec §5.3; IDD §5.2).
    Reading the strongest exposure is deliberate — a later reading does not erase a hint.

    Args:
        scope: Journey-scoped authorisation.
        activity_id: `activity:<uuid7>` activity the next attempt answers.
        exposures: Scope-filtered exposure events.

    Returns:
        `unassisted` when only readings are recorded, `hints` or `direct_solution` when a hint or a
        solution was viewed, and `None` when no exposure of the activity was recorded, in which case
        the submission's own level stands.

    Raises:
        ValueError: If the scope is not journey-scoped. A caller defect, refused before anything is
            read.
        InvalidDocumentFailure: If a stored exposure payload does not decode as one exposure.
    """
    if scope.journey_id is None:
        raise ValueError("assistance_for_next_attempt needs a journey-scoped Scope")
    return exposures.pending_assistance(scope, activity_id)


def record_exposure(
    scope: Scope,
    request: ExposureRequest,
    *,
    lessons: LessonStore,
    exposures: ExposureSessionStore,
    clock: object,
    new_event_id: Callable[[], EventId] = mint_exposure_event_id,
    new_run_id: Callable[[], RunId] = mint_exposure_run_id,
) -> RecordedExposure:
    """Record one completed reading, viewed hint or viewed direct solution.

    The order is observable and is the card's contract: the replay guard first, so a retry returns
    the original event without reading anything else; then the session and the exact lesson version,
    both through scope-filtered reads, so a foreign session or lesson is refused before any append;
    then one append and one guard in the same write transaction. The event it writes carries no
    criterion result, aggregate, evidence record or observation: exposure never grades (T16).

    Args:
        scope: Journey-scoped authorisation; an exposure belongs to the journey's session.
        request: The session, exact lesson version, objective, kind and replay key.
        lessons: Scope-filtered lesson rows the exact lesson version is read from.
        exposures: Scope-filtered session rows, exposure events and the replay guard.
        clock: Callable returning the commit instant; it must be timezone-aware.
        new_event_id: Source of the `event:<uuid7>` identifier. Injected so a test can fix it; the
            default mints one per exposure.
        new_run_id: Source of the `run:<uuid7>` correlation identifier on the replay guard.

    Returns:
        The appended event with the assistance the next attempt on the activity must carry, and
        whether this call replayed an earlier exposure.

    Raises:
        ValueError: If the scope is not journey-scoped, the request or a callable source is not its
            contract type, or the clock is not callable. Caller defects, refused before anything is
            read.
        NotFoundFailure: If the session or the requested lesson version is not visible in the scope.
            A foreign and an unknown identifier raise the identical failure.
        ConflictFailure: `STALE_VERSION` when the session works through another lesson version than
            the request names, or `IDEMPOTENCY_CONFLICT` when the replay key committed a different
            exposure. Both name the allowlisted fields and neither writes an event.
        ValidationFailure: `INVALID_DOCUMENT` when the request names an objective the lesson does
            not teach. Exposure records an objective version it actually saw.
        InvalidDocumentFailure: If a stored session, lesson or exposure no longer decodes, or the
            committed event cannot be read back as the exposure written.
    """
    if scope.journey_id is None:
        raise ValueError("record_exposure needs a journey-scoped Scope")
    if type(request) is not ExposureRequest:
        raise ValueError("record_exposure needs one ExposureRequest")
    if not callable(new_event_id):
        raise ValueError("record_exposure needs a callable event-identifier source")
    if not callable(new_run_id):
        raise ValueError("record_exposure needs a callable run-identifier source")
    instant = _exposure_clock_value(clock)
    digest = exposure_request_hash(scope, request)

    # The guard is read before anything else: a retry answers with the original event even after the
    # activity moved on, and a different request under that key is a conflict rather than a second
    # append.
    previous = exposures.stored_exposure_receipt(scope, request.replay_key)
    if previous is not None:
        if previous.request_hash != digest:
            raise ConflictFailure(
                ErrorCode.IDEMPOTENCY_CONFLICT,
                f"replay key {request.replay_key} already committed a different exposure for "
                f"{request.session_id}; one key is one recorded exposure, so a changed request "
                "needs a new key (Engine Spec §4.4).",
                details={"operation": RECORD_EXPOSURE, "field": "replay_key"},
            )
        replayed = exposures.stored_exposure(scope, previous.event_id)
        return _recorded_exposure(
            replayed,
            exposures.pending_assistance(scope, replayed.payload.activity_id),
            replayed=True,
        )

    # Authorise the session and the exact lesson version next. Both statements apply the scope
    # predicates inside the query, so a foreign session, a foreign lesson row under this activity
    # identifier and an unknown version are one identical not-found, and nothing is appended.
    session = exposures.stored_session(scope, request.session_id).session
    lesson = lessons.stored_lesson(scope, session.activity_id, request.lesson_version)
    _require_session_lesson(session, lesson)
    _require_requested_objective(request, lesson)

    payload = ExposurePayload(
        session_id=session.id,
        activity_id=session.activity_id,
        lesson_version=lesson.lesson.version,
        objective_id=lesson.lesson.objective_id,
        objective_version=lesson.lesson.objective_version,
        kind=request.kind,
        assistance=EXPOSURE_ASSISTANCE[request.kind],
        source_ids=request.source_ids,
        resource_ids=request.resource_ids,
    )
    committed = exposures.commit_exposure(
        scope,
        ExposureCommit(
            event_id=new_event_id(),
            payload=payload,
            replay_key=request.replay_key,
            request_hash=digest,
            run_id=new_run_id(),
            occurred_at=instant,
        ),
    )
    return _recorded_exposure(
        committed.stored, committed.pending_assistance, replayed=committed.replayed
    )


def _require_session_lesson(session: StudySession, lesson: StoredLesson) -> None:
    """Refuse an exposure against a lesson version the session does not work through.

    Args:
        session: The exposure's session, already read in scope.
        lesson: The lesson row at the requested version, already read in scope.

    Raises:
        ConflictFailure: `STALE_VERSION` naming both versions. A session pins the lesson it opened
            (LKRES §3), so an exposure against another version would attach itself to a lesson the
            learner never saw.
    """
    if session.lesson_version == lesson.lesson.version:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        f"session {session.id} works through lesson version {session.lesson_version} but the "
        f"exposure names lesson version {lesson.lesson.version}; LKRES §3 makes a lesson "
        "revision a new version, so an exposure belongs to the lesson the learner actually saw.",
        details={
            "field": "lesson_version",
            "expected_version": lesson.lesson.version,
            "actual_version": session.lesson_version,
        },
        retryable=True,
    )


def _require_requested_objective(request: ExposureRequest, lesson: StoredLesson) -> None:
    """Refuse an exposure that names an objective the lesson does not teach.

    Args:
        request: The caller's exposure request.
        lesson: The lesson row at the requested version, already read in scope.

    Raises:
        ValidationFailure: `INVALID_DOCUMENT` naming the requested objective. The objective version
            the event carries is the lesson's, so an exposure naming another objective would record
            an observation the learner never made (IDD §5.1).
    """
    if request.objective_id == lesson.lesson.objective_id:
        return
    raise ValidationFailure(
        ErrorCode.INVALID_DOCUMENT,
        f"the exposure names {request.objective_id} but lesson version "
        f"{lesson.lesson.version} of {lesson.lesson.activity_id} teaches "
        f"{lesson.lesson.objective_id}; an exposure records the objective version the learner saw.",
        details={"field": "objective_id", "record_id": request.objective_id},
    )


def _recorded_exposure(
    stored: StoredExposure,
    pending: AssistanceLevel | None,
    *,
    replayed: bool,
) -> RecordedExposure:
    """Build the result of one exposure, refusing a pending value that cannot describe it.

    Args:
        stored: The committed event, read back from the journal.
        pending: Strongest assistance of the activity's exposures, or `None` when a read returned
            nothing.
        replayed: Whether the replay key already committed this event.

    Returns:
        The recorded exposure with the assistance the next attempt carries.

    Raises:
        InvalidDocumentFailure: If no exposure of the activity was found after one was committed or
            replayed. Exposure events are append-only, so that is a stored-content defect rather
            than an empty activity.
    """
    if pending is None:
        raise InvalidDocumentFailure(
            "the exposure just recorded is not among the activity's exposure events",
            record_id=stored.event_id,
            field="assistance",
        )
    return RecordedExposure(
        stored=stored,
        next_attempt_assistance=pending,
        replayed=replayed,
    )


def _exposure_clock_value(clock: object) -> datetime:
    """Read the injected clock once and prove it returned a usable instant.

    Args:
        clock: Callable returning the commit instant, or any value a caller supplied by mistake.

    Returns:
        The timezone-aware instant the exposure records.

    Raises:
        ValueError: If `clock` is not callable, or the instant it returned is naive. Both are caller
            defects; a naive instant would be recorded as local time on one machine and UTC on
            another.
    """
    if not callable(clock):
        raise ValueError("record_exposure needs a callable clock")
    instant = clock()
    if not isinstance(instant, datetime) or instant.utcoffset() is None:
        raise ValueError("the exposure clock must return a timezone-aware datetime")
    return instant
