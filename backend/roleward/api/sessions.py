"""The lesson, session, exposure and tutor surface's wire documents and the seam X.10 binds.

I3.05 materialises a frozen lesson, I3.06 starts or resumes a session, I3.08 answers a tutor turn
with a provisional stream and I3.11 records exposure events. None of those cards owns a route and
none of them is bound to the application: this module states what the transport says on the wire and
the one protocol the mount card implements over the storage-backed runtime. It defines no route and
imports no web framework, so including it has no side effect.

**Why the seam is a protocol, and why the documents live here.** The routes must not reach a SQLite
adapter, a model gateway or a fixture directory, and X.10 must not re-derive a wire shape from an
engine dataclass in two places. `SessionSurface` is therefore the boundary the routes call: every
method takes the authenticated `Scope` first, every result is one of the strict models below and
every refusal is a typed `RolewardError`, so the one central error mapper renders each status and no
route builds an envelope of its own. X.10 composes the implementation onto `app.state` under
`SESSION_SURFACE_ATTRIBUTE`; `application_session_surface` is the accessor the router installed by
this card's sibling uses.

**The turn is accepted, then it streams.** A tutor turn costs a model generation and cannot be
rendered before its first token is available, so the write route returns one operation handle and
the two read routes observe the same operation: the SSE route consumes its provisional deltas and
its one terminal validated event, and the polling route reports the same committed turn for a client
that cannot keep a stream open. `TutorTurnOperation` is the handle both routes share. Its two
readers are deliberately separate calls, because the probing client may reconnect after a dropped
connection: the surface keeps the operation addressable by its `run:<uuid7>` identifier and reports
`running`, `complete`, `interrupted` or `failed`.

**A disconnect is an interrupted draft, never a turn.** The SSE route wraps the operation's iterator
in a `finally` that calls `TutorTurnOperation.close`, which is the same call the engine's stream
documents for a dropped connection: the text collected so far becomes an interrupted `SessionDraft`
and no tutor turn is committed. The route therefore never commits anything itself; it only consumes
what the runtime produced and reports the state the operation ended in.

**Every document is an allowlist.** A lesson document carries the frozen pins, the body, the
exercise and the structurally validated citations; a session document carries the pins, the
last-turn pointer and the saved draft; an exposure document carries identifiers, versions, the
closed exposure kind and the assistance the next attempt must carry. None of them carries a
prompt, a provider message, a lease holder, a staged checkpoint or the learner's raw profile. The
turn
documents carry the committed turn and its exact retrieval manifest because that is what the learner
is reading, and they carry no model output that was not validated and committed.

**The identifiers are never inferred by the transport.** A session is named by the path and is
resolved inside the caller's owner by `SessionSurface.session_scope`, so another account's session,
another journey's session and an unknown one are the identical `NOT_FOUND`; the same scope is proved
again inside every write, because a scope resolved before a body cannot be the only check a stored
statement relies on. A run is resolved by `SessionSurface.operation` inside the owner's scope for
the same reason. No body member can name an owner, a journey, a session identifier or a replay
key: the
scope comes from the session cookie and the path, and the replay key only from the
`Idempotency-Key` header.
"""

from __future__ import annotations

from collections.abc import Iterator
from enum import StrEnum
from typing import Annotated, Final, Literal, Protocol, runtime_checkable

from pydantic import AwareDatetime, Field, RootModel, StringConstraints

from roleward.engine.contracts.base import StrictModel
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion, Usage
from roleward.engine.contracts.evidence import AssistanceLevel
from roleward.engine.contracts.ids import (
    ActivityId,
    EventId,
    ObjectiveId,
    ResourceId,
    RubricId,
    RunId,
    SessionId,
    SourceId,
)
from roleward.engine.contracts.notebook import (
    Lesson,
    LessonSourcePackStatus,
    SessionDraft,
    SourcePackRef,
    StudySession,
    TurnIndex,
    TurnRole,
    TurnText,
    TutorTurn,
)
from roleward.engine.contracts.planning import Activity, Rubric
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import RolewardError
from roleward.engine.runtime.session import (
    ExposureKind,
    SessionLessonState,
    SessionResumption,
)
from roleward.engine.runtime.tutor import (
    TutorTurnCommitted,
    TutorTurnEvent,
)

#: Application-state attribute the composed session surface is published under.
#:
#: X.10 composes the storage-backed implementation and sets this attribute in the application
#: factory. The attribute is named here, beside the protocol it holds, so the binding and the
#: reader cannot drift apart.
SESSION_SURFACE_ATTRIBUTE: Final[str] = "session_surface"

#: Text a request that reached a session route through an unbound application is answered with.
#:
#: It names a composition defect, never a learner outcome: a router mounted without its surface is
#: an application `build_app` built wrongly, so it fails loudly instead of pretending the learner
#: has no session.
MISSING_SESSION_SURFACE_MESSAGE: Final[str] = (
    "this application holds no session surface; the mount card composes the storage-backed "
    "implementation onto app.state before the session router is included"
)

#: Largest JSON body a session write other than a tutor turn accepts.
#:
#: A lesson request is one pack reference and a boolean; a session start is one activity, one
#: version and one pack reference; an exposure is three versions, one closed kind and two bounded
#: identifier lists. 16 KiB covers the JSON envelope, escaping and whitespace with room to spare
#: while keeping the read bounded.
MAX_SESSION_BODY_BYTES: Final[int] = 16 * 1024

#: Largest JSON body one tutor-turn start accepts.
#:
#: The engine refuses a message over `MAX_TUTOR_MESSAGE_CHARS` (20,000 characters), and JSON
#: escaping can multiply a character with quotes, backslashes or non-ASCII code points. 256 KiB
#: therefore covers the engine's whole ceiling without letting an oversize body be read at all.
MAX_TURN_BODY_BYTES: Final[int] = 256 * 1024

#: Largest number of source or resource references one exposure may list.
MAX_EXPOSURE_REFERENCE_COUNT: Final[int] = 64

#: One non-blank wire string; every rendered operation or locator name uses it.
NonBlankText = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]


class TurnOperationState(StrEnum):
    """Closed state of one tutor-turn operation (plan §6 polling fallback).

    The streaming route has four observable endings. A client that cannot keep the stream open
    polls until the state stops being `RUNNING`, then reads exactly one outcome branch.

    Attributes:
        RUNNING: The stream has not reached its terminal event; no turn is committed yet.
        COMPLETE: The stream reached its validated result and the turn was committed.
        INTERRUPTED: The stream ended or was closed by a disconnect before a validated result; the
            text collected so far is an interrupted draft and no turn exists (ADR-010 decision 2).
        FAILED: The runtime refused the turn with a typed error; nothing was committed.
    """

    RUNNING = "running"
    COMPLETE = "complete"
    INTERRUPTED = "interrupted"
    FAILED = "failed"


class LessonMaterialisationBody(StrictModel):
    """One request to materialise a lesson for one activity from one pinned pack version.

    The model carries no owner, journey, lesson version or model instruction. The scope comes from
    the session and the path, the version is assigned by the runtime, and the only control the body
    has is whether the learner explicitly accepted a limited pack. `accept_limited_pack` never
    unlocks a blocked pack: I3.05 refuses that status for every value of the field.

    Attributes:
        pack: Exact `SourcePackRef` the lesson must pin, stated by the caller so a later pack
            refresh cannot substitute new contents under a lesson the learner read.
        accept_limited_pack: True only when the learner explicitly accepted a limited pack. Passing
            it for a ready, fully supported pack records no acceptance.
    """

    pack: SourcePackRef
    accept_limited_pack: bool = False


class SessionStartBody(StrictModel):
    """One request to start or resume the session of one activity through one lesson version.

    The request names no owner, no journey and no replay key: authorisation is the scope, and the
    operation is idempotent by resumption rather than by a stored key, so a retried start finds the
    session it created and returns it instead of minting a second one.

    Attributes:
        activity_id: `activity:<uuid7>` activity the learner works on.
        lesson_version: Exact lesson version the learner asked to work through; a new session pins
            it, and a resumed session reports its own pin against it.
        pack: Pack version the session may retrieve from. It is validated and pinned when a session
            is created and never replaces a resumed session's pin.
    """

    activity_id: ActivityId
    lesson_version: RecordVersion
    pack: SourcePackRef


class LessonMaterialisationResult(StrictModel):
    """One materialised or replayed lesson version with its frozen pins and generation provenance.

    Attributes:
        lesson: The frozen lesson contract record, with its body, exercise and validated citations.
        rubric_id: `rubric:<slug>` rubric record the lesson was frozen against.
        pack_status: Status of the pinned pack version when the lesson was materialised.
        accepted_limited_pack: Whether the learner explicitly accepted a limited pack.
        limited_objective_ids: Objectives the lesson is marked limited for; empty for a fully
            supported lesson.
        prompt_version: Prompt version the fresh proposal came from, or `None` on a replay.
        model_version: Model identifier the fresh proposal came from, or `None` on a replay.
        usage: Reported usage of the fresh generation; unknown on a replay, never zero.
        replayed: True when an identical pin set returned the stored version without a model call.
    """

    lesson: Lesson
    rubric_id: RubricId
    pack_status: LessonSourcePackStatus
    accepted_limited_pack: bool
    limited_objective_ids: tuple[ObjectiveId, ...] = ()
    prompt_version: str | None = None
    model_version: str | None = None
    usage: Usage
    replayed: bool

    def model_post_init(self, context: object) -> None:
        """Prove the replay provenance and the limited-mode marks describe one lesson.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If a replay claims model provenance, a limited objective is not the lesson's
                own, or a limited objective was recorded without acceptance.
        """
        del context
        if self.replayed and (self.prompt_version is not None or self.model_version is not None):
            raise ValueError("a replayed lesson ran no generation and carries no model provenance")
        if any(objective != self.lesson.objective_id for objective in self.limited_objective_ids):
            raise ValueError("a lesson is marked limited only for the objective it teaches")
        if self.limited_objective_ids and not self.accepted_limited_pack:
            raise ValueError("a lesson limited for an objective requires recorded acceptance")


class SessionStartResult(StrictModel):
    """The session a start or resume returned, with everything the learner resumes with.

    Attributes:
        session: The stored session contract record, with its lesson and pack pins, status,
            last-turn pointer and saved draft.
        version: Optimistic record version of the stored session row.
        activity: The scoped activity the session serves.
        lesson: The lesson version the session pins, even when a newer one exists.
        rubric: The activity's frozen rubric record, whose own version may be newer than the
            lesson's rubric version pin.
        resumed: True when an existing session was returned instead of a new one being created.
        resumption: Why this session is the resumable one, or that none was.
        lesson_state: Whether the pinned lesson version is the activity's newest stored one.
        latest_lesson_version: Newest stored lesson version of the activity.
        last_turn: The last completed turn of the session, or `None` before any turn.
    """

    session: StudySession
    version: RecordVersion
    activity: Activity
    lesson: Lesson
    rubric: Rubric
    resumed: bool
    resumption: SessionResumption
    lesson_state: SessionLessonState
    latest_lesson_version: RecordVersion
    last_turn: TutorTurn | None = None

    def model_post_init(self, context: object) -> None:
        """Prove the session, lesson, rubric and turn describe one scoped activity.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If a pinned record names another activity, the lesson pin disagrees with
                the lesson beside it, the lesson-state fields contradict each other, a resumed call
                reports `NEW`, or the last turn belongs to another session.
        """
        del context
        if self.session.activity_id != self.activity.id:
            raise ValueError("a started session names the activity read for it")
        if self.lesson.activity_id != self.activity.id:
            raise ValueError("a started session returns the lesson of the activity read for it")
        if self.rubric.activity_id != self.activity.id:
            raise ValueError("a started session returns the rubric of the activity read for it")
        if self.session.lesson_version != self.lesson.version:
            raise ValueError("a started session returns the lesson version it pins")
        if self.resumed is (self.resumption is SessionResumption.NEW):
            raise ValueError("a resumed session states why, and a new one reports that it is new")
        if self.lesson_state is SessionLessonState.CURRENT:
            if self.latest_lesson_version != self.session.lesson_version:
                raise ValueError("a current lesson state names the pinned version as the newest")
        elif self.latest_lesson_version <= self.session.lesson_version:
            raise ValueError("a superseded lesson state names a version newer than the pin")
        if self.last_turn is not None and self.last_turn.session_id != self.session.id:
            raise ValueError("a started session returns only a turn of its own session")


class ExposureRecordBody(StrictModel):
    """One exposure the learner reports: a completed reading, a viewed hint or a viewed solution.

    The body states the exact lesson and objective the learner saw and the references the exposure
    involved. It carries no assistance level: the closed kind decides the assistance the next
    attempt must carry, so a caller cannot claim an unassisted answer after revealing a solution.

    Attributes:
        lesson_version: Exact lesson version the learner read, hinted or solved.
        objective_id: Objective the lesson teaches; the runtime refuses one the lesson does not.
        kind: Which of the three exposures this event records.
        source_ids: Captured sources the learner was exposed to, each once.
        resource_ids: Canonical resources involved, each once.
    """

    lesson_version: RecordVersion
    objective_id: ObjectiveId
    kind: ExposureKind
    source_ids: tuple[SourceId, ...] = ()
    resource_ids: tuple[ResourceId, ...] = ()

    def model_post_init(self, context: object) -> None:
        """Refuse a repeated source or resource reference.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If a source or resource is listed twice, which would count one reference
                twice, or a list is over the documented count bound.
        """
        del context
        for label, identifiers in (
            ("source", self.source_ids),
            ("resource", self.resource_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(f"an exposure lists each of its {label}s once")
            if len(identifiers) > MAX_EXPOSURE_REFERENCE_COUNT:
                raise ValueError(
                    f"an exposure lists at most {MAX_EXPOSURE_REFERENCE_COUNT} {label}s"
                )


class ExposureResult(StrictModel):
    """One recorded or replayed exposure, with the assistance the next attempt must carry.

    Attributes:
        event_id: `event:<uuid7>` identifier of the appended exposure event.
        session_id: Session the exposure happened in.
        activity_id: Activity the exposed lesson teaches.
        lesson_version: Exact lesson version the learner saw.
        objective_id: Objective the lesson pins.
        objective_version: Exact objective version the lesson was materialised against.
        kind: Which of the three exposures was recorded.
        assistance: Assistance this exposure records.
        next_attempt_assistance: Strongest assistance of the activity's exposures, which the next
            attempt must carry.
        source_ids: Captured sources the learner was exposed to, each once.
        resource_ids: Canonical resources involved, each once.
        observed_at: Commit instant the event carries, timezone-aware.
        replayed: True when the replay key already committed this event and nothing was written.
    """

    event_id: EventId
    session_id: SessionId
    activity_id: ActivityId
    lesson_version: RecordVersion
    objective_id: ObjectiveId
    objective_version: RecordVersion
    kind: ExposureKind
    assistance: AssistanceLevel
    next_attempt_assistance: AssistanceLevel
    source_ids: tuple[SourceId, ...] = ()
    resource_ids: tuple[ResourceId, ...] = ()
    observed_at: AwareDatetime
    replayed: bool


class TurnStartBody(StrictModel):
    """One learner message in one session, with the turn index it expects.

    The payload is smaller than the committed turn on purpose: it carries no answer, no citation
    and no manifest, because those are produced and validated by the runtime and a model proposal
    is never a result. The replay key travels in the `Idempotency-Key` header, never in this body.

    Attributes:
        expected_turn_index: One-based index the learner turn will occupy. The value the session
            currently expects is the last completed turn's index plus one, or 1 before any turn, so
            a concurrent or replayed message is refused rather than interleaved.
        message: The learner's message exactly as submitted; untrusted quoted data to the model.
        requested_assistance: How much help the learner asks the tutor to give. A skip or a revealed
            solution updates assistance metadata, never mastery.
    """

    expected_turn_index: TurnIndex
    message: TurnText
    requested_assistance: AssistanceLevel = AssistanceLevel.UNASSISTED


class TutorTurnAccepted(StrictModel):
    """The handle one accepted tutor turn returns before its stream is consumed.

    Attributes:
        run_id: `run:<uuid7>` identifier that addresses the operation from both read routes.
        session_id: Session the turn belongs to.
        state: Always `running`; the operation has not been consumed yet.
        events_path: Path the SSE stream is read from.
        status_path: Path the polling fallback is read from.
    """

    run_id: RunId
    session_id: SessionId
    state: Literal["running"] = "running"
    events_path: NonBlankText
    status_path: NonBlankText


class TutorContextDocument(StrictModel):
    """How one turn spent its bounded context, in the same fields the runtime reports.

    Attributes:
        input_tokens: Estimated prompt tokens of the context block the model received.
        budget_tokens: Hard ceiling this turn built to.
        passage_tokens: Estimated tokens the retrieval manifest's kept passages consume.
        evidence_tokens: Estimated tokens the evidence block consumes.
        recent_turn_tokens: Estimated tokens the recent-turn block consumes.
        limited: True when the manifest kept no passage, so the answer is not source-backed.
        lesson_body_included: Whether the lesson body fitted.
        dropped_turn_indexes: Indexes of turns left out to fit the history bound, oldest first.
        dropped_evidence_ids: Evidence left out by the count or token bound, oldest first.
        dropped_observation_ids: Observations left out by the count or token bound.
        omission_statements: The stated reasons the context block carries for each omission.
    """

    input_tokens: int = Field(ge=0)
    budget_tokens: int = Field(ge=0)
    passage_tokens: int = Field(ge=0)
    evidence_tokens: int = Field(ge=0)
    recent_turn_tokens: int = Field(ge=0)
    limited: bool
    lesson_body_included: bool = True
    dropped_turn_indexes: tuple[int, ...] = ()
    dropped_evidence_ids: tuple[str, ...] = ()
    dropped_observation_ids: tuple[str, ...] = ()
    omission_statements: tuple[NonBlankText, ...] = ()


class TutorOperationDocument(StrictModel):
    """The polling fallback's answer for one tutor-turn operation.

    The document reports the operation's closed state and, once the stream reaches its terminal
    validated event, the same committed turn the SSE route emitted. A disconnected stream reports
    `interrupted` with the draft it retained and no turn; a refused stream reports `failed` with the
    typed code and no provider text.

    Attributes:
        run_id: `run:<uuid7>` identifier of the operation.
        session_id: Session the turn belongs to.
        state: Closed operation state.
        turn: The committed validated tutor turn, present exactly when the state is `complete`.
        replayed: True when the turn key already committed the original turn.
        draft: The interrupted draft a disconnected stream retained, present exactly when the state
            is `interrupted`.
        error_code: The typed refusal, present exactly when the state is `failed`.
        context: The bounded-context report of a live completed turn, or `None` on a replay.
        repairs: Citation repairs the live turn used, or `None` on a replay.
    """

    run_id: RunId
    session_id: SessionId
    state: TurnOperationState
    turn: TutorTurn | None = None
    replayed: bool = False
    draft: SessionDraft | None = None
    error_code: ErrorCode | None = None
    context: TutorContextDocument | None = None
    repairs: int | None = None

    def model_post_init(self, context: object) -> None:
        """Require the state and the fields it publishes to agree.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If a state carries a field it cannot have, or omits the one it must have.
                A polling client reads exactly one branch, so a contradictory document would make
                it show a committed answer for an interrupted stream.
        """
        del context
        if self.state is TurnOperationState.COMPLETE:
            if self.turn is None or self.turn.role is not TurnRole.TUTOR:
                raise ValueError("a completed operation carries its committed tutor turn")
            if self.replayed != (self.context is None):
                raise ValueError("a replayed turn builds no context and a live turn reports one")
            if self.repairs is not None and not 0 <= self.repairs <= 1:
                raise ValueError("a turn uses at most the one permitted citation repair")
            if not self.replayed and self.repairs is None:
                raise ValueError("a live turn records whether it used its one repair")
            if self.draft is not None or self.error_code is not None:
                raise ValueError("a completed operation carries no draft and no refusal")
            return
        if self.turn is not None or self.context is not None or self.repairs is not None:
            raise ValueError("only a completed operation carries a turn, a context or a repair")
        if self.state is TurnOperationState.INTERRUPTED:
            if self.draft is None or self.error_code is not None:
                raise ValueError("an interrupted operation carries its retained draft only")
            return
        if self.draft is not None:
            raise ValueError("this operation state carries no draft")
        if self.state is TurnOperationState.FAILED:
            if self.error_code is None:
                raise ValueError("a failed operation carries its typed refusal")
            return
        if self.error_code is not None:
            raise ValueError("a running operation has not been refused")


class TutorTextDeltaFrame(StrictModel):
    """One provisional SSE frame: a chunk of tutor answer text, never authoritative.

    Attributes:
        event: Closed SSE event name, `text_delta`.
        ordinal: One-based position of the delta in its stream.
        text: The provisional text itself.
    """

    event: Literal["text_delta"] = "text_delta"
    ordinal: Annotated[int, Field(ge=1)]
    text: Annotated[str, StringConstraints(min_length=1)]


class TutorCompletedFrame(StrictModel):
    """The one terminal validated SSE frame of a successful tutor stream.

    Attributes:
        event: Closed SSE event name, `completed`.
        turn: The committed validated tutor turn with its citations and exact manifest.
        replayed: True when the turn key already committed the original turn.
        context: The bounded-context report of a live turn, or `None` on a replay.
        repairs: Citation repairs the live turn used, or `None` on a replay.
    """

    event: Literal["completed"] = "completed"
    turn: TutorTurn
    replayed: bool
    context: TutorContextDocument | None = None
    repairs: int | None = None

    def model_post_init(self, context: object) -> None:
        """Prove the terminal frame states one coherent outcome.

        Args:
            context: Pydantic's post-initialisation context; unused.

        Raises:
            ValueError: If the turn is not a tutor turn, a replay carries context or a live turn
                carries none, or the repair count is outside the one permitted repair.
        """
        del context
        if self.turn.role is not TurnRole.TUTOR:
            raise ValueError("the terminal frame of a tutor stream is the tutor's turn")
        if self.replayed != (self.context is None):
            raise ValueError("a replayed turn builds no context and a live turn reports one")
        if self.repairs is not None and not 0 <= self.repairs <= 1:
            raise ValueError("a turn uses at most the one permitted citation repair")
        if not self.replayed and self.repairs is None:
            raise ValueError("a live turn records whether it used its one repair")


class TutorFailureFrame(StrictModel):
    """One terminal typed SSE frame of a refused tutor stream.

    Attributes:
        event: Closed SSE event name, `error`.
        code: The typed refusal the central mapper assigns a status to.
        message: The raising site's safe text; it names no provider value and no stack trace.
    """

    event: Literal["error"] = "error"
    code: ErrorCode
    message: Annotated[str, StringConstraints(min_length=1)]


#: The three frame documents one tutor turn stream can carry, in the order it may carry them.
#:
#: A provisional stream is zero or more `text_delta` frames followed by exactly one terminal frame:
#: either `completed` or `error`. The union is one published document rather than three unrelated
#: ones, because a client that reads the stream switches on `event` and would otherwise have to
#: guard every frame with an untyped cast.
TutorStreamFrame = TutorTextDeltaFrame | TutorCompletedFrame | TutorFailureFrame


class TutorTurnStreamFrame(RootModel[TutorStreamFrame]):
    """The published body of the `text/event-stream` response of the tutor turn stream.

    The wire bytes are unchanged: what the route writes is already one of these three frame
    documents in one SSE frame. This root model exists so the exported contract names the union a
    client switches on, and so generated clients can type a provisional delta and each terminal
    frame without a hand-written type. It is never constructed from the route's bytes, so it adds
    no validation to the streaming path.

    Attributes:
        root: The frame; exactly one of `text_delta`, `completed` or `error`.
    """


@runtime_checkable
class TutorTurnOperation(Protocol):
    """One addressable tutor turn: its provisional stream and the state a poller reads.

    X.10 implements this over the runtime's `TutorTurnStream`. The two routes share one operation
    object, so the SSE reader and the polling reader report the same outcome rather than two
    independently derived answers. Iteration yields zero or more provisional deltas followed by at
    most one committed turn; a stream that ends without one was interrupted. `close` is what a
    dropped connection calls: it stops the stream, stores the collected text as an interrupted
    draft and commits no turn. Calling it twice is harmless.

    Attributes:
        run_id: `run:<uuid7>` identifier that addresses the operation.
        session_id: Session the turn belongs to.
        state: Closed state of the operation at the moment it is read.
        committed: The terminal validated result, or `None` while running or after an interruption.
        draft: The interrupted draft a closed stream retained, or `None`.
        failure: The typed refusal the stream ended in, or `None`.
    """

    @property
    def run_id(self) -> RunId:
        """Return the operation's `run:<uuid7>` identifier."""
        ...

    @property
    def session_id(self) -> SessionId:
        """Return the session the turn belongs to."""
        ...

    @property
    def state(self) -> TurnOperationState:
        """Return the operation's state at this read."""
        ...

    def events(self) -> Iterator[TutorTurnEvent]:
        """Yield the provisional deltas and, when the answer validated, its committed turn."""
        ...

    def close(self) -> None:
        """Stop the stream as a dropped connection does, retaining its text as a draft."""
        ...

    @property
    def committed(self) -> TutorTurnCommitted | None:
        """Return the committed terminal result, or `None`."""
        ...

    @property
    def draft(self) -> SessionDraft | None:
        """Return the interrupted draft, or `None`."""
        ...

    @property
    def failure(self) -> RolewardError | None:
        """Return the typed refusal the stream ended in, or `None`."""
        ...


@runtime_checkable
class SessionSurface(Protocol):
    """The lesson, session, exposure and tutor operations the transport calls.

    X.10 implements this over the storage-backed runtime. Every method takes the caller's `Scope`
    first and applies it inside the read or commit it runs, so a lesson, a session, an exposure or
    a turn belonging to another owner or journey is the identical `NotFoundFailure` an absent one
    raises. No method takes an owner, a journey, a session identifier or a replay key from a body:
    the scope is the session cookie and the path, and the replay key is the header.

    Every refusal is a typed `RolewardError`, so the one central error mapper renders each status
    and no route invents an envelope. `ValidationFailure` covers a message over its bound, a lesson
    naming an objective another lesson teaches and a pack the runtime cannot serve;
    `ConflictFailure` covers `STALE_VERSION` and `IDEMPOTENCY_CONFLICT`; `PermissionFailure` covers
    `POLICY_REJECTED` for a complete session or an unaccepted limited pack; `BudgetFailure`,
    `ProviderFailure` and `InvalidDocumentFailure` travel unchanged from the runtime.
    """

    def session_scope(self, scope: Scope, session_id: SessionId) -> Scope:
        """Resolve one session identifier to the journey-scoped scope it belongs to.

        This is the scope-first dependency of the three session-only routes. It reads the session
        through the owner-scoped store before any request body is read, so another owner's session,
        another journey's session and an unknown identifier raise the identical `NotFoundFailure`
        and a refused caller learns nothing about the body it sent.

        Args:
            scope: Owner-scoped authorisation derived from the session cookie.
            session_id: `session:<uuid7>` identifier named by the path.

        Returns:
            `Scope(owner_id=<session owner>, journey_id=<session journey>)`, with both values read
            from the stored record rather than from a request field.

        Raises:
            NotFoundFailure: If the session is not visible in the caller's owner scope, identical
                to an unknown identifier.
            InvalidDocumentFailure: If the stored row is not a session record or no longer decodes.
        """
        ...

    def materialise_lesson(
        self, scope: Scope, activity_id: ActivityId, request: LessonMaterialisationBody
    ) -> LessonMaterialisationResult:
        """Materialise or replay one frozen lesson version for the scope's journey.

        Args:
            scope: Owner and journey the lesson belongs to.
            activity_id: `activity:<uuid7>` activity the path names and the lesson teaches.
            request: The exact pack version and whether the learner accepted a limited pack.

        Returns:
            The stored lesson with its pins and the generation provenance, or the stored version and
            `replayed=True` when an identical pin set already exists.

        Raises:
            NotFoundFailure: If the activity or the exact pack version is not visible in the scope.
            PermissionFailure: `POLICY_REJECTED` for a blocked pack or an unaccepted limited one.
            ConflictFailure: `STALE_VERSION` when the pack was built for another objective version.
            ProviderFailure: `INVALID_MODEL_OUTPUT` when the proposal and its one repair both fail.
            InvalidDocumentFailure: If a stored record or lesson row no longer decodes.
        """
        ...

    def start_session(self, scope: Scope, request: SessionStartBody) -> SessionStartResult:
        """Start or resume the session of one activity through one lesson version.

        Args:
            scope: Owner and journey the session belongs to.
            request: The activity, exact lesson version and pack to pin on a new session.

        Returns:
            The session with its lesson, rubric, saved draft and the last completed turn.

        Raises:
            NotFoundFailure: If the activity, the requested lesson version or the requested pack is
                not visible in the scope.
            ValidationFailure: `INVALID_DOCUMENT` when the activity holds no single frozen rubric.
            ConflictFailure: If the freshly minted session identifier already exists.
            InvalidDocumentFailure: If a stored record, lesson row or session row no longer decodes.
        """
        ...

    def record_exposure(
        self, scope: Scope, request: ExposureRecordBody, *, replay_key: str
    ) -> ExposureResult:
        """Record one completed reading, viewed hint or viewed direct solution.

        Args:
            scope: Owner and journey the session belongs to.
            request: The session's lesson version, objective, closed kind and references.
            replay_key: `Idempotency-Key` value that makes the append replayable.

        Returns:
            The appended event with the assistance the next attempt must carry, or the original
            event and `replayed=True` when the key already committed it.

        Raises:
            NotFoundFailure: If the session or the requested lesson version is not visible.
            ConflictFailure: `STALE_VERSION` when the session works through another lesson version,
                or `IDEMPOTENCY_CONFLICT` when the key committed a different exposure.
            ValidationFailure: `INVALID_DOCUMENT` when the objective is not the lesson's.
            InvalidDocumentFailure: If a stored session, lesson or exposure no longer decodes.
        """
        ...

    def start_turn(
        self, scope: Scope, request: TurnStartBody, *, replay_key: str
    ) -> TutorTurnOperation:
        """Answer one learner turn and return its provisional-then-validated operation.

        The retrieval manifest and the bounded context are prepared before this call returns; the
        model call starts on the first iteration and the turn is committed only when the stream
        reaches its terminal validated result. No route iterates the stream on this call, so a
        client that never opens the SSE route spends no generation.

        Args:
            scope: Owner and journey the session belongs to.
            request: The expected turn index, message and assistance the learner requests.
            replay_key: `Idempotency-Key` value that makes the turn replayable.

        Returns:
            The operation handle: its run identifier, its session and the stream both read routes
            address.

        Raises:
            NotFoundFailure: If the session or a pinned record is not visible in the scope.
            ValidationFailure: `INVALID_DOCUMENT` when the message is past its bound or the
                activity holds no single frozen rubric.
            PermissionFailure: `POLICY_REJECTED` when the session is complete.
            ConflictFailure: `IDEMPOTENCY_CONFLICT` when the key committed another request, or
                `STALE_VERSION` when the learner turn is not the index the session expects.
            BudgetFailure: `BUDGET_EXCEEDED` when the mandatory context cannot fit the turn budget.
            InvalidDocumentFailure: If a stored record or manifest passage no longer decodes.
        """
        ...

    def operation(self, scope: Scope, run_id: RunId) -> TutorTurnOperation:
        """Read one addressed tutor-turn operation inside the caller's owner scope.

        The SSE route and the polling fallback both resolve the operation through this call, so a
        client cannot read a run that belongs to another account or that was never started. The
        operation stays addressable after its stream ends, which is what lets a poller read the
        committed turn after reconnecting.

        Args:
            scope: Owner-scoped authorisation derived from the session cookie.
            run_id: `run:<uuid7>` identifier named by the path.

        Returns:
            The operation with its current state, its committed turn or its retained draft.

        Raises:
            NotFoundFailure: If the run is not visible in the caller's owner scope, identical to an
                unknown identifier.
        """
        ...
