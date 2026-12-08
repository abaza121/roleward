"""Fold one learning path's step progress and name the next step (I5.07; ADR-014 §7).

ADR-014 §7 makes step state a **fold over recorded events**, not a mutable column: "Step progress is
separate from skill state ... `done` is defined by the step kind". This module is that fold. It
reads one derived path version, the approved plan that schedules its activities and the recorded
facts the journal and the record store hold, and returns one immutable `ProgressCheck`. It writes
nothing.

What "done" means, per kind
---------------------------
The table is closed and total over `StepKind`, so no kind is handled by a fall-through:

==================  ===========================================================
Step kind           `done` when
==================  ===========================================================
`learn`,            the linked activity has a recorded **completion**: a
`practise`          `reading_completed` exposure event for it, or a `session`
                    record for it whose status is `complete` (IDD §5.2 row 7
                    "completed reading"; I3.11).
`assess`            an **accepted** evaluation of an attempt on the linked
                    activity exists. An `insufficient_evidence` aggregate decided
                    nothing, so it is not an accepted judgement (I4.03).
`validate`          an independent (unassisted), accepted `met` judgement of an
                    attempt on the linked activity, **or** accepted independent
                    evidence that demonstrates the step's skill at the journey's
                    evidence scope.
==================  ===========================================================

`in_progress` is the weaker recorded fact of the same kind: work on the step has begun and is not
finished — a started activity for `learn`/`practise`, an attempt without an accepted judgement for
`assess` and `validate`. `not_started` is the absence of either.

The three rules the fold keeps
------------------------------
**No step state upgrades a skill.** Nothing here writes, folds or reads a skill projection as an
input: a `ProgressCheck` leaves `SkillProjection` untouched, and a completion is `done`, never
`demonstrated` (PRD invariant; IDD §5.2).

**No percentage, no guessed time.** A step is done or it is not. The document carries no count, no
fraction and no minutes arithmetic; `minutes` stays the plan's hint and is never summed here (Engine
Spec §5.2).

**No diagnostic second flow.** P.06 records a probe's answer as an immutable attempt judged
against the activity's frozen rubric, so the `validate` rule reads that judgement through the very
facts an ordinary assessed answer produces. This module adds no diagnostic selection, no diagnostic
record and no second decision about a probe: P.06 owns both, and `DIAGNOSTIC_METHOD` names its one
record.

Skip and reopen
---------------
Two states are the learner's own act rather than a recorded fact, so the journal carries them as
explicit events: `path_step_skipped` states that the step was skipped and `path_step_reopened`
states that the learner returned to it. Both carry the `step_key` they concern, and the latest event
for one key decides, so a skip after a reopen is a skip again.

* A skip sets `skipped` and states the learner's own reason when they gave one — ADR-014 §7 refuses
  a silent omission, and "a `skipped` validation leaves the skill unvalidated and visible".
* A reopen returns the step to its folded state, except that a **done** step reopened is
  `in_progress` rather than erased: the recorded work still happened, so the fold cannot pretend the
  step was never worked.

Blocked
-------
A step is `blocked` when the approved plan does not schedule the step's linked activity — including
the case where no activity is linked at all, because a plan has not run yet — or when one of its
prerequisite steps is neither `done` nor `skipped`. Both reasons are stated, because a blocked step
nobody can explain is exactly the state ADR-014 §7 refuses. A recorded fact outranks a block: a step
whose work is recorded is reported as it is, even if the plan moved under it, because the fold
reports records rather than intentions.

The next step
-------------
`next_step` is the first step **in path order** that is `not_started` or `in_progress`, and its
reason says why that one: the learner reopened it, work on it has started, its prerequisites are
done or skipped, or it is the first step of the path. A `blocked` or `skipped` step is never
named. When nothing qualifies, `next_step` is `None` and the reason names the blocked and skipped
work that remains, so a finished path and a stalled one read differently.

The one write beside the fold
-----------------------------
`skip_path_step` is the only operation in this module that writes, and it writes one journal event
and nothing else: no step row, no evidence, no skill projection (ADR-014 §7 "step progress is
separate from skill state"). A skip is offered only on a `validate` step, because that is the one
kind whose whole purpose is to confirm a self-report rather than to schedule work, and the fold
reports the state the learner's act leaves behind rather than a state the caller asserted.

One read, one watermark, no clock
---------------------------------
`PathProgressStore.progress_records` reads the path version, the approved plan and every recorded
fact inside one transaction with the event watermark, exactly as `GapRecords` and `ReadinessRecords`
do, so the document names the journal head its inputs were read through. The fold itself is pure: it
reads no clock, mints no identifier and touches no store, which is what makes two folds at one
watermark byte-identical. `PathProgressService.clock` is a collaborator because the composition
shares one clock and a stored path row is a later card's write; this fold never calls it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Protocol

from roleward.engine.contracts.assessment import Attempt, Evaluation, EventWatermark
from roleward.engine.contracts.enums import ErrorCode, RubricOutcome
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import (
    INDEPENDENT_ASSISTANCE_LEVELS,
    can_support_demonstration,
)
from roleward.engine.contracts.ids import EventId
from roleward.engine.contracts.notebook import StudySession, StudySessionStatus
from roleward.engine.contracts.path import (
    PathStep,
    ProgressCheck,
    SkillPathVersion,
    StepKind,
    StepProgress,
    StepState,
)
from roleward.engine.contracts.planning import PlanApprovalState, PlanVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import NotFoundFailure
from roleward.engine.runtime.errors import ConflictFailure, PermissionFailure
from roleward.engine.runtime.evidence import AcceptedEvidence, evaluation_claim_direction
from roleward.engine.runtime.goal_gap import GOAL_GAP_EVIDENCE_SCOPE
from roleward.engine.runtime.operation_registry import (
    GET_PROGRESS,
    SKIP_PATH_STEP,
    GetProgressPayload,
    OperationHandler,
    OperationRequest,
    SkipPathStepPayload,
)
from roleward.engine.runtime.session import EXPOSURE_EVENT_TYPE, ExposureKind, ExposurePayload

#: `projections.kind` family one derived path version is filed under (plan §7.2).
#:
#: One value of the closed `PROJECTION_KINDS` vocabulary the migration's check constraint enforces.
#: It lives here, beside the service that reads a stored path and folds it, for the same reason
#: `SKILL_STATE_PROJECTION_KIND` lives beside the skill-state fold.
SKILL_PATH_PROJECTION_KIND: Final[str] = "skill_path"

#: Journal `event_type` one recorded exposure is stored under (I3.11; `EXPOSURE_EVENT_TYPE`).
#:
#: Named here as well because the progress read filters the journal on it: a `reading_completed`
#: exposure is the recorded completion IDD §5.2 row 7 describes, and the adapter must name the same
#: event type the writing card uses rather than a second spelling of it.
EXPOSURE_RECORDED_EVENT: Final[str] = EXPOSURE_EVENT_TYPE

#: Journal `event_type` an explicit step skip is stored under.
#:
#: The value is the closed telemetry event `path_step_skipped` this build already publishes, so the
#: journal row and the counted domain action spell one act once. A skip carries the `step_key` it
#: concerns and, when the learner stated one, their own reason.
PATH_STEP_SKIPPED_EVENT: Final[str] = "path_step_skipped"

#: Journal `event_type` an explicit step reopen is stored under.
#:
#: A reopen is the other half of the same learner action: ADR-014 §7 keeps the step's recorded work
#: and reports it as `in_progress`, so the event needs its own name rather than a second skip with a
#: flag. It carries the `step_key` it concerns.
PATH_STEP_REOPENED_EVENT: Final[str] = "path_step_reopened"

#: Journal `aggregate_type` a step skip or reopen is filed under.
#:
#: The aggregate is the step the learner acted on, so `aggregate_id` is the step key itself rather
#: than an identifier the journal would have to resolve. A step key is a value the path spells, so
#: is correlation data and never a record pointer.
PATH_STEP_AGGREGATE_TYPE: Final[str] = "path_step"

#: Sentence one skip records when the learner gave no reason of their own.
#:
#: ADR-014 §7 refuses a silent omission, so an unexplained skip is still stated: the event carries
#: this sentence, and the fold reports it verbatim rather than leaving the learner with a `skipped`
#: step and no explanation. It is a fixed string, never caller text, so it cannot echo a payload.
SKIP_WITHOUT_REASON: Final[str] = (
    "the learner skipped this validation step without giving a reason; it stays an explicit, "
    "unvalidated skip, so the skill stays unvalidated and visible (ADR-014 §7)."
)

#: States a step may be left in while the learner still has work it could open.
_ACTIONABLE_STATES: Final[frozenset[StepState]] = frozenset(
    {StepState.NOT_STARTED, StepState.IN_PROGRESS}
)

#: States a prerequisite may be in for the step after it to stop being blocked.
_PREREQUISITE_MET_STATES: Final[frozenset[StepState]] = frozenset(
    {StepState.DONE, StepState.SKIPPED}
)

#: How many step keys one summary clause names before it counts the rest.
_SUMMARY_KEY_LIMIT: Final[int] = 3

#: Longest reason the progress contract accepts (`REASON_MAX_LENGTH` in `contracts.path`).
_REASON_LIMIT: Final[int] = 500


class StepEventKind(StrEnum):
    """The two learner acts the journal records against one step (ADR-014 §7).

    Attributes:
        SKIPPED: The learner chose to skip the step; it is an explicit, unvalidated skip.
        REOPENED: The learner returned to the step, so a done step reads `in_progress` again.
    """

    SKIPPED = "skipped"  # ADR-014 §7 "an explicit unvalidated skip".
    REOPENED = "reopened"  # ADR-014 §7 keeps the recorded work of a reopened step.


@dataclass(frozen=True, slots=True)
class StepEvent:
    """One committed skip or reopen event, as the fold consumes it.

    Attributes:
        step_key: Key of the step the event concerns, exactly as the path spells it.
        kind: Which learner act the event records.
        sequence: `events.event_seq` the row was committed at, so the latest event for one key wins
            without depending on the order a store happened to return its rows in.
        reason: The learner's own stated reason, or `None` when they gave none. A skip always
            reports a reason in the fold, falling back to a fixed sentence rather than stating
            none.
        path_version: Path version the event was recorded against, or `None` for a row a previous
            build wrote without one. A skip filed under another path version is a replay guard's
            concern rather than this fold's, so the fold reads the key and the reason only.
    """

    step_key: str
    kind: StepEventKind
    sequence: int
    reason: str | None = None
    path_version: int | None = None


@dataclass(frozen=True, slots=True)
class PathStepSkip:
    """One skip a caller asks storage to record, prepared before the write transaction opens.

    It holds validated values only: no connection and no clock. The adapter compares it with the
    journal inside the one write transaction that appends, so a repeat and a concurrent duplicate
    cannot both append a second event for one `(path_version, step_key)` pair.

    Attributes:
        event_id: `event:<uuid7>` identifier the caller minted for this skip.
        step_key: Key of the step the learner skipped, exactly as the path spells it, which is also
            the journal row's aggregate identifier.
        path_version: Path version the skip was recorded against; a skip against another version is
            the caller's stale pin and never reaches this value.
        reason: The reason to record — the learner's own trimmed words, or `SKIP_WITHOUT_REASON`
            when they gave none. It is always stated, so no row can hold an unexplained skip.
        occurred_at: Commit instant from the caller's clock, timezone-aware.
    """

    event_id: EventId
    step_key: str
    path_version: RecordVersion
    reason: str
    occurred_at: datetime

    def __post_init__(self) -> None:
        """Refuse a skip the journal could not store coherently.

        Raises:
            ValueError: If the step key is blank, the instant is naive, or the reason is not the
                bounded text the contract accepts. Each would make the appended row unreadable or
                state a skip with no explanation.
        """
        if not self.step_key.strip():
            raise ValueError("a recorded skip names the step key it concerns")
        if self.occurred_at.utcoffset() is None:
            raise ValueError("a recorded skip carries a timezone-aware instant")
        if not self.reason.strip() or len(self.reason) > _REASON_LIMIT:
            raise ValueError(
                "a recorded skip carries the reason it was given, bounded as the contract states"
            )


@dataclass(frozen=True, slots=True)
class ProgressRecords:
    """Everything one progress fold reads, at one journal watermark.

    A store returns this from a single read transaction: the watermark is the scope's
    `events.event_seq` head and every value below was committed at or below it, so the fold can name
    the journal head its inputs were read through (Engine Spec §3.1). Every collection is ordered —
    by identifier, or by `event_seq` for the journal — so two folds at one watermark fold the same
    values in the same order.

    Attributes:
        watermark: Journal head the records were read at; zero for an empty journal.
        path: The path version the fold describes, pinned by the caller's request or current.
        plan: The approved plan version that schedules the path's activities.
        attempts: Immutable attempts of the journey, in identifier order. An attempt is started work
            on its activity and never a completion of it (IDD §5.2, T16).
        evaluations: Judgements of those attempts, in identifier order; the fold decides which are
            accepted.
        evidence: Accepted evidence of the journey with the aggregate of the evaluation that minted
            it, in identifier order. A record that came from no evaluation carries no aggregate and
            can never demonstrate anything.
        sessions: Study-session records of the journey, in identifier order. A session whose status
            is `complete` is its activity's recorded completion.
        exposures: Recorded exposure payloads in `event_seq` order. A `reading_completed`
            exposure is its activity's recorded completion; any exposure is recorded work on it.
        step_events: Committed skip and reopen events, in `event_seq` order.
    """

    watermark: EventWatermark
    path: SkillPathVersion
    plan: PlanVersion
    attempts: tuple[Attempt, ...] = ()
    evaluations: tuple[Evaluation, ...] = ()
    evidence: tuple[AcceptedEvidence, ...] = ()
    sessions: tuple[StudySession, ...] = ()
    exposures: tuple[ExposurePayload, ...] = ()
    step_events: tuple[StepEvent, ...] = ()


class PathProgressStore(Protocol):
    """The one scope-filtered read a progress fold needs (SQLite at `adapters.persistence`).

    The protocol lives in the engine so the runtime holds no SQL. One method returns the path, the
    plan and every recorded fact together, because a fold whose path, plan and facts came from
    separate transactions could claim a journal head that does not cover its own inputs.

    Every read applies the caller's `Scope` inside its statements, so a foreign journey holds no row
    this scope can see and answers the same not-found an absent plan does (D-06).
    """

    def progress_records(
        self,
        scope: Scope,
        *,
        path_version: int | None,
        plan_version: int | None,
    ) -> ProgressRecords:
        """Read one path version, the approved plan and the recorded step facts at one watermark.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads nothing.
            path_version: Exact path version to fold, or `None` for the journey's current one.
            plan_version: Exact approved plan version to read, or `None` for the active one.

        Returns:
            The watermark and the fold inputs, read in one transaction and ordered so two folds of
            one record set are byte-identical.

        Raises:
            ValueError: If the scope names no journey; progress belongs to one journey.
            NotFoundFailure: If the journey holds no such path version, no path at all, no active
                plan pointer or no such plan version. A foreign journey and an unknown one answer
                identically.
            InvalidDocumentFailure: If a stored row no longer decodes as its contract, or the
                journal head is not a non-negative integer.
        """
        ...

    def record_step_skip(self, scope: Scope, request: PathStepSkip) -> bool:
        """Append one step-skip event unless this `(path_version, step_key)` pair is a replay.

        The write is one journal row and nothing else: no step row, no evidence and no skill
        projection, because ADR-014 §7 makes a skip a recorded learner act rather than a state
        edit. The replay decision is a **read of the journal inside the same write transaction that
        appends**, never a uniqueness assumption: a second skip for the same path version and step
        key finds the first row and appends nothing.

        Args:
            scope: Journey-scoped authorisation; a skip belongs to one journey.
            request: The prepared event, step key, path version, reason and commit instant.

        Returns:
            True when this call appended the event, False when an event for the same path version
            and step key was already journaled and nothing was written.

        Raises:
            ValueError: If the scope names no journey, or the request is not a `PathStepSkip`.
            NotFoundFailure: If the scope names a journey this owner does not have. A foreign
                journey and an unknown one raise the identical failure.
            InvalidDocumentFailure: If an existing row of this pair cannot be decoded.
        """
        ...


@dataclass(frozen=True, slots=True)
class PathProgressService:
    """The `get_progress` fold, the `skip_path_step` write beside it, and one clock.

    One instance holds no per-call state and caches neither a document nor a version, so it is safe
    to build per request while the stores are shared. It is frozen because every collaborator is
    decided once per composition.

    Attributes:
        paths: The one read that returns the path version, the approved plan and the recorded step
            facts together, with the watermark they were read at, and the one write that appends a
            skip.
        clock: Source of the instant a recorded skip is stamped by. The fold never reads it —
            `ProgressCheck` carries no time, and reading no instant is part of what makes two folds
            at one watermark byte-identical — so a read is clock-free and only a skip is stamped.
    """

    paths: PathProgressStore
    clock: Callable[[], datetime]

    def fold(self, scope: Scope, payload: GetProgressPayload) -> ProgressCheck:
        """Fold one journey's path progress at the versions the payload pins or the current ones.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The facade-validated `GetProgressPayload`. It may pin the path version and the
                approved plan version it reviewed; `None` means the journey's current path and its
                active plan.

        Returns:
            One `ProgressCheck`: the pinned path and goal versions, the event watermark, one entry
            per step key of the path, the next step and its reason.

        Raises:
            ValueError: If the scope names no journey. A caller or composition defect (D-06).
            NotFoundFailure: If the journey holds no such path or plan. Every case raises the
                identical argument-less failure, so no absence can be used as an oracle.
            ConflictFailure: `STALE_VERSION` if the plan version read is not an approved one,
                because a draft's activities were never accepted by the learner.
            InvalidDocumentFailure: If a stored row no longer decodes as its contract.
        """
        _require_journey(scope)
        records = self.paths.progress_records(
            scope,
            path_version=payload.path_version,
            plan_version=payload.plan_version,
        )
        _require_approved_plan(records.plan)
        return _fold(records)

    def handlers(self) -> Mapping[str, OperationHandler]:
        """Return the two handlers this service implements, keyed by their registered names.

        The mapping is closed and holds exactly `get_progress` and `skip_path_step`, so a
        composition cannot bind a third operation to it; the path-change preview and apply belong to
        I5.06.

        Returns:
            A read-only mapping of each registered name to the bound method that implements it.
        """
        return MappingProxyType(
            {GET_PROGRESS: self._get_progress, SKIP_PATH_STEP: self._skip_path_step}
        )

    def skip_step(self, scope: Scope, payload: SkipPathStepPayload) -> ProgressCheck:
        """Record one `validate` step skip and return the fold the written event leaves behind.

        The order is the contract, and every refusal happens before the single append:

        1. The path is read at the current version, so a foreign or unknown journey is the one
           argument-less `NOT_FOUND` (D-06) and a pinned version can be compared with it.
        2. The stated path version must be the current one, otherwise `STALE_VERSION` with both
           versions: a skip recorded against a path the learner is no longer looking at would file
           an act under a version the page is not rendering.
        3. The step key must be one the pinned path carries, otherwise the identical `NOT_FOUND` an
           unknown journey answers — so a key cannot be used as an existence oracle.
        4. Only a `validate` step may be skipped, and a step already skipped by an event recorded
           against **another** path version is refused as well: a skip belongs to the path version
           it was recorded on, so re-skipping it under a new version is a new decision the learner
           has to make deliberately rather than a silent duplicate.
        5. One event is appended, carrying the step key, the path version and the learner's trimmed
           reason — or `SKIP_WITHOUT_REASON` when they gave none — and the fold is then re-read. A
           repeat of the same `(path_version, step_key)` pair appends nothing and answers the same
           document, because a replay is not a second skip.

        Args:
            scope: Journey-scoped authorisation; a path belongs to one journey.
            payload: The facade-validated `SkipPathStepPayload`: the step key, the path version it
                is recorded against, the learner's optional reason and their optional second
                statement of the expected version.

        Returns:
            The refreshed `ProgressCheck`, read through the same store after the append committed,
            so the caller needs no second read and never patches its own copy of the fold.

        Raises:
            ValueError: If the scope names no journey. A caller or composition defect (D-06).
            NotFoundFailure: If the journey is foreign or unknown, if it holds no current path or no
                approved plan, or if the step key is not one the current path carries. Every case is
                the identical argument-less failure.
            ConflictFailure: `STALE_VERSION` when `path_version` is not the current path version.
            PermissionFailure: `POLICY_REJECTED` when the step's kind is not `validate`, or when the
                step is already skipped under another path version.
            InvalidDocumentFailure: If a stored row no longer decodes as its contract.
        """
        _require_journey(scope)
        records = self.paths.progress_records(scope, path_version=None, plan_version=None)
        _require_approved_plan(records.plan)
        _require_current_path(records.path.version, payload.path_version)
        step = _require_carried_step(records.path, payload.step_key)
        _require_validatable(step)
        _require_not_skipped_elsewhere(records, step, payload.path_version)
        self.paths.record_step_skip(
            scope,
            PathStepSkip(
                event_id=mint_step_event_id(),
                step_key=step.step_key,
                path_version=records.path.version,
                reason=_recorded_reason(payload.reason),
                occurred_at=_clock_value(self.clock),
            ),
        )
        return self.fold(
            scope, GetProgressPayload(path_version=records.path.version, plan_version=None)
        )

    def _skip_path_step(self, request: OperationRequest) -> ProgressCheck:
        """Run `skip_path_step` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `SkipPathStepPayload`.

        Returns:
            The refreshed progress fold.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `skip_step` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, SkipPathStepPayload):
            raise ValueError("skip_path_step needs one SkipPathStepPayload")
        return self.skip_step(request.scope, payload)

    def _get_progress(self, request: OperationRequest) -> ProgressCheck:
        """Run `get_progress` for one validated invocation.

        Args:
            request: The facade invocation, whose payload is a `GetProgressPayload`.

        Returns:
            The progress fold.

        Raises:
            ValueError: If the payload is another model. The facade validated it with this
                operation's own payload model, so a mismatch is an engine defect.
            RolewardError: Whatever `fold` raises, unchanged.
        """
        payload = request.payload
        if not isinstance(payload, GetProgressPayload):
            raise ValueError("get_progress needs one GetProgressPayload")
        return self.fold(request.scope, payload)


def _require_journey(scope: Scope) -> None:
    """Prove one progress fold is addressed to a journey before anything is read.

    Args:
        scope: Authorisation scope the runtime derived from the authenticated caller.

    Raises:
        ValueError: If the scope names no journey. A path, its plan and its recorded work are
            journey data (ADR-014 §1), so an owner-scoped call has nothing to fold; that is a caller
            or composition defect rather than a learner-facing outcome (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "path progress is folded for one journey's path, so every fold needs a journey-scoped "
            "scope; an owner-scoped scope names no path to read (ADR-014 §1)."
        )


def _require_approved_plan(plan: PlanVersion) -> None:
    """Refuse to fold a plan version the learner has not approved.

    Args:
        plan: The plan version the one read returned.

    Raises:
        ConflictFailure: `STALE_VERSION` when the plan version read is not approved. Its
            activities were never accepted, so a step linked to one of them would report work
            against a schedule nobody agreed to (PRD US-09); the caller reloads and folds the
            approved version.
    """
    if plan.approval_state is PlanApprovalState.APPROVED:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        f"plan {plan.id} version {plan.version} is {plan.approval_state.value} rather than "
        "approved; step progress folds the approved plan version, so a draft schedules no step.",
        retryable=False,
    )


def _require_current_path(current: int, stated: int) -> None:
    """Refuse a skip recorded against a path version that is not the journey's current one.

    Args:
        current: Path version the journey's stored path reports as its highest.
        stated: Path version the caller recorded the skip against.

    Raises:
        ConflictFailure: `STALE_VERSION` when the two differ, carrying both versions in the
            allowlisted details. A skip is filed under the version it names, so recording one
            against a replaced path would put a learner act under a document the page is no longer
            rendering; a reload and a fresh call is the fix, which is why it is retryable.
    """
    if stated == current:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        f"the skip names path version {stated} but the journey's current path is version "
        f"{current}; a skip is recorded against the path version the learner is looking at "
        "(ADR-014 §7), so reload the path and record it against the current one.",
        details={"expected_version": stated, "actual_version": current},
        retryable=True,
    )


def _require_carried_step(path: SkillPathVersion, step_key: str) -> PathStep:
    """Return the step one skip is about, or refuse the key as an absence.

    Args:
        path: The current path version the skip is recorded against.
        step_key: Key the caller stated.

    Returns:
        The step the path carries under that key.

    Raises:
        NotFoundFailure: If the path carries no such step key. It is the identical argument-less
            failure a foreign or unknown journey answers, so a key cannot be used as an oracle: a
            caller learns only that the act could not be recorded, never whether a step it cannot
            skip exists (D-06).
    """
    for step in path.steps:
        if step.step_key == step_key:
            return step
    raise NotFoundFailure()


def _require_validatable(step: PathStep) -> None:
    """Refuse a skip of a step that is not a `validate` step.

    Args:
        step: The step the skip is about, already proved to be one the path carries.

    Raises:
        PermissionFailure: `POLICY_REJECTED` when the step's kind is not `validate`. A skip is
            offered only on the one kind whose purpose is to confirm a self-report (ADR-014 §5);
            study, practice and assessment steps are finished by doing their work, so skipping one
            would record an unvalidated state where the fold has a definition of done.
    """
    if step.kind is StepKind.VALIDATE:
        return
    raise PermissionFailure(
        ErrorCode.POLICY_REJECTED,
        f"step {step.step_key} is a {step.kind.value} step, and a skip is offered only on a "
        "validate step; study, practice and assessment steps are completed by doing their work "
        "rather than by skipping it (ADR-014 §5).",
        details={"field": "step_key"},
    )


def _require_not_skipped_elsewhere(
    records: ProgressRecords, step: PathStep, path_version: int
) -> None:
    """Refuse a step whose skip is already recorded against another path version.

    A skip recorded against **this** path version is not a refusal: it is the replay the store
    collapses, so a retried call answers the same fold rather than a second event or an error. Only
    a skip filed under a different version is refused, because a skip belongs to the version it was
    recorded on, and re-stating it under a new one is a new decision the learner has to make
    deliberately.

    Args:
        records: The one read whose committed events are examined.
        step: The step the skip is about.
        path_version: Path version this call records the skip against, which is the current one.

    Raises:
        PermissionFailure: `POLICY_REJECTED` when the step is already skipped under another path
            version, which is the step ADR-014 §7 refuses to let a caller skip twice.
    """
    earlier = [
        event
        for event in records.step_events
        if event.step_key == step.step_key
        and event.kind is StepEventKind.SKIPPED
        and event.path_version is not None
        and event.path_version != path_version
    ]
    if not earlier:
        return
    raise PermissionFailure(
        ErrorCode.POLICY_REJECTED,
        f"step {step.step_key} is already skipped against another path version; a skip belongs "
        "to the path version it was recorded on, so stating it again under this one is a new "
        "decision rather than a second event for the same act (ADR-014 §7).",
        details={"field": "step_key", "record_id": str(earlier[0].path_version)},
    )


def _recorded_reason(reason: str | None) -> str:
    """Return the reason one skip records: the learner's own trimmed words, or the fixed sentence.

    Args:
        reason: The learner's optional stated reason, already bounded by the payload model.

    Returns:
        The trimmed reason when they gave one, otherwise `SKIP_WITHOUT_REASON`. A skip is never
        recorded unexplained, because ADR-014 §7 refuses a silent omission; the sentence says the
        learner gave none rather than inventing a justification for them.
    """
    stated = "" if reason is None else reason.strip()
    if stated:
        return stated[:_REASON_LIMIT]
    return SKIP_WITHOUT_REASON


def _clock_value(clock: Callable[[], datetime]) -> datetime:
    """Read the one instant a recorded skip is stamped with.

    Args:
        clock: The service's instant source, shared with the composition.

    Returns:
        A timezone-aware instant for the event's `occurred_at` column.

    Raises:
        ValueError: If the clock returned a naive instant. The journal stores UTC text, so a naive
            value would be read back at an unstated offset; that is a composition defect.
    """
    instant = clock()
    if instant.utcoffset() is None:
        raise ValueError("the recorded skip instant must carry a timezone")
    return instant


def mint_step_event_id() -> EventId:
    """Mint one journal event identifier for a recorded skip.

    Returns:
        `event:` followed by a lowercase UUIDv7, the same D-04 instance grammar every other journal
        row uses, so stored events sort in creation order. The runtime mints it rather than the
        payload, which is why no transport can choose an event identifier.
    """
    return f"event:{uuid.uuid7()}"


@dataclass(frozen=True, slots=True)
class _RecordedFacts:
    """The recorded facts one fold tests each step's kind against, derived once from the read.

    Attributes:
        completed_activities: Activities with a recorded completion, so a `learn` or `practise` step
            linked to one is done.
        started_activities: Activities with any recorded work, so a `learn` or `practise` step
            linked to one is in progress.
        attempted_activities: Activities at least one immutable attempt answers, which is the
            started fact an `assess` or `validate` step reads.
        accepted_activities: Activities with an accepted judgement, so an `assess` step is done.
        validated_activities: Activities with an accepted, unassisted `met` judgement, so a
            `validate` step linked to one is done.
        demonstrated_skills: Skills an accepted, independent, judged record demonstrates at the
            journey's evidence scope, so a `validate` step for one of them is done even when the
            judgement was made of another activity.
    """

    completed_activities: frozenset[str]
    started_activities: frozenset[str]
    attempted_activities: frozenset[str]
    accepted_activities: frozenset[str]
    validated_activities: frozenset[str]
    demonstrated_skills: frozenset[str]

    @classmethod
    def build(cls, records: ProgressRecords) -> _RecordedFacts:
        """Derive every recorded fact one fold reads, from the single read's inputs.

        Args:
            records: The one read this fold works from.

        Returns:
            The facts as immutable sets, so two folds of one record set agree whatever order the
            store returned its rows in.
        """
        attempts = {attempt.id: attempt for attempt in records.attempts}
        attempted = {attempt.activity_id for attempt in records.attempts}
        started = set(attempted)
        completed: set[str] = set()
        # A session is recorded work on its activity, and a completed session is that activity's
        # completion: its work is finished (IDD §5.2 row 7).
        for session in records.sessions:
            started.add(session.activity_id)
            if session.status is StudySessionStatus.COMPLETE:
                completed.add(session.activity_id)
        # An exposure is recorded work on the activity the learner saw, and a completed reading is
        # the completion IDD §5.2 keeps out of every skill state.
        for exposure in records.exposures:
            started.add(exposure.activity_id)
            if exposure.kind is ExposureKind.READING_COMPLETED:
                completed.add(exposure.activity_id)
        accepted: set[str] = set()
        validated: set[str] = set()
        for evaluation in records.evaluations:
            # An `insufficient_evidence` aggregate decided nothing, so it is not an accepted
            # judgement of the activity and cannot complete a step (I4.03).
            if evaluation_claim_direction(evaluation) is None:
                continue
            accepted.add(evaluation.activity_id)
            attempt = attempts.get(evaluation.attempt_id)
            if attempt is None or evaluation.aggregate is not RubricOutcome.MET:
                continue
            if attempt.assistance in INDEPENDENT_ASSISTANCE_LEVELS:
                validated.add(evaluation.activity_id)
        demonstrated = {
            accepted_record.evidence.skill_id
            for accepted_record in records.evidence
            if _demonstrates(accepted_record)
        }
        return cls(
            completed_activities=frozenset(completed),
            started_activities=frozenset(started),
            attempted_activities=frozenset(attempted),
            accepted_activities=frozenset(accepted),
            validated_activities=frozenset(validated),
            demonstrated_skills=frozenset(demonstrated),
        )


def _demonstrates(accepted: AcceptedEvidence) -> bool:
    """Report whether one accepted record independently demonstrates its skill.

    The gate is the evidence policy's own, reused rather than restated: the record must support a
    claim, its method must be one a judgement can rest on, it must have been produced unassisted and
    the evaluation that minted it must have published `met`. A completion, a self-report or an
    assisted pass therefore never validates a step (IDD §5.2; Engine Spec §5.3).

    Args:
        accepted: The record with the aggregate of the evaluation that minted it.

    Returns:
        True only for an independent demonstration at the journey's evidence scope, which is the
        scope the goal gap and every path decision already use.
    """
    evidence = accepted.evidence
    if accepted.aggregate is not RubricOutcome.MET:
        return False
    if evidence.scope != GOAL_GAP_EVIDENCE_SCOPE:
        return False
    if evidence.assistance_level not in INDEPENDENT_ASSISTANCE_LEVELS:
        return False
    return can_support_demonstration(evidence)


def _scheduled_activities(plan: PlanVersion) -> frozenset[str]:
    """Return every activity the approved plan version schedules.

    Args:
        plan: Approved plan version whose weeks are read.

    Returns:
        The activity identifiers, so a step's link can be proved present without depending on the
        order the weeks list their activities in.
    """
    return frozenset(activity.id for week in plan.weeks for activity in week.activities)


def _latest_step_events(events: Sequence[StepEvent]) -> Mapping[str, StepEvent]:
    """Index the latest skip or reopen event per step key.

    Args:
        events: Committed step events in `event_seq` order.

    Returns:
        One event per step key — the one with the highest sequence — so a skip after a reopen reads
        as a skip again and the fold never depends on row order.
    """
    latest: dict[str, StepEvent] = {}
    for event in events:
        current = latest.get(event.step_key)
        if current is None or event.sequence >= current.sequence:
            latest[event.step_key] = event
    return latest


def _fold(records: ProgressRecords) -> ProgressCheck:
    """Fold one read into the progress document, purely.

    The steps are folded in path order, and the path is a topological order, so a step's
    prerequisites are always decided before the step itself. That ordering is what lets `blocked` be
    a fact about the fold rather than a second traversal of the graph.

    Args:
        records: The one read this fold works from.

    Returns:
        The progress document: the pinned path and goal versions, the watermark, one entry per step
        and the next step with its reason.
    """
    facts = _RecordedFacts.build(records)
    scheduled = _scheduled_activities(records.plan)
    latest = _latest_step_events(records.step_events)
    states: dict[str, StepState] = {}
    entries: list[StepProgress] = []
    for step in records.path.steps:
        entry = _step_progress(
            step,
            facts=facts,
            scheduled=scheduled,
            folded=states,
            event=latest.get(step.step_key),
        )
        states[step.step_key] = entry.state
        entries.append(entry)
    next_step, reason = _next_step(records.path.steps, tuple(entries), latest)
    return ProgressCheck(
        path_version=records.path.version,
        goal_version=records.path.goal_version,
        watermark=records.watermark,
        steps=tuple(entries),
        next_step=next_step,
        reason=reason,
    )


def _step_progress(
    step: PathStep,
    *,
    facts: _RecordedFacts,
    scheduled: frozenset[str],
    folded: Mapping[str, StepState],
    event: StepEvent | None,
) -> StepProgress:
    """Report one step's state and reason from its records, its plan link and the learner's events.

    Args:
        step: The step being folded, at its position in path order.
        facts: The recorded facts every step reads.
        scheduled: Activities the approved plan schedules.
        folded: States already folded for the steps before this one, which is what makes a
            prerequisite check possible in one pass.
        event: The latest skip or reopen event for this step, or `None` when it carries none.

    Returns:
        The step's progress entry. A skipped step states the learner's reason; a blocked step states
        what blocks it; a done or in-progress step states the record that reports it.
    """
    state, reason = _folded_state(step, facts=facts, scheduled=scheduled, folded=folded)
    if event is not None:
        return _apply_event(step, event, state=state, reason=reason)
    return StepProgress(step_key=step.step_key, state=state, reason=reason)


def _folded_state(
    step: PathStep,
    *,
    facts: _RecordedFacts,
    scheduled: frozenset[str],
    folded: Mapping[str, StepState],
) -> tuple[StepState, str | None]:
    """Report the state one step's recorded facts and plan links give it, before any learner event.

    Args:
        step: The step being folded.
        facts: The recorded facts of the read.
        scheduled: Activities the approved plan schedules.
        folded: States already folded for the steps before this one.

    Returns:
        The state and the reason it needs, or `None` as the reason for a `not_started` step, where
        the absence of a record is the explanation. A recorded fact outranks a block, because the
        fold reports what happened rather than what the plan intended.
    """
    recorded = _recorded_state(step, facts)
    if recorded is not None:
        return recorded
    if step.activity_id is None:
        return (
            StepState.BLOCKED,
            f"no approved plan activity is linked to {step.step_key}, so nothing schedules this "
            "step yet; the plan has to cover it before the work can start (ADR-014 §7).",
        )
    if step.activity_id not in scheduled:
        return (
            StepState.BLOCKED,
            f"activity {step.activity_id} is not scheduled by the approved plan version, so this "
            f"step's work is not part of {step.step_key}'s current schedule (ADR-014 §7).",
        )
    unfinished = [
        prerequisite
        for prerequisite in step.prerequisite_step_keys
        if folded.get(prerequisite) not in _PREREQUISITE_MET_STATES
    ]
    if unfinished:
        return (
            StepState.BLOCKED,
            f"{step.step_key} waits for {', '.join(unfinished)}, which "
            f"{'is' if len(unfinished) == 1 else 'are'} not done or skipped yet (ADR-014 §7).",
        )
    return StepState.NOT_STARTED, None


def _recorded_state(step: PathStep, facts: _RecordedFacts) -> tuple[StepState, str] | None:
    """Report the state the step's own kind and recorded facts give it.

    Args:
        step: The step being folded.
        facts: The recorded facts of the read.

    Returns:
        The state and its reason, or `None` when no record concerns the step. `match` over the
        closed `StepKind` is what keeps a new kind from being handled by a fall-through: it would
        fail type checking as a missing case rather than report `not_started` silently.
    """
    activity = step.activity_id
    match step.kind:
        case StepKind.LEARN | StepKind.PRACTISE:
            if activity is not None and activity in facts.completed_activities:
                return StepState.DONE, f"activity {activity} has a recorded completion."
            if activity is not None and activity in facts.started_activities:
                return (
                    StepState.IN_PROGRESS,
                    f"activity {activity} has recorded work that is not complete yet.",
                )
            return None
        case StepKind.ASSESS:
            if activity is not None and activity in facts.accepted_activities:
                return (
                    StepState.DONE,
                    f"activity {activity} carries an accepted evaluation.",
                )
            if activity is not None and activity in facts.attempted_activities:
                return (
                    StepState.IN_PROGRESS,
                    f"activity {activity} has attempts but no accepted evaluation yet.",
                )
            return None
        case StepKind.VALIDATE:
            if step.skill_id in facts.demonstrated_skills:
                return (
                    StepState.DONE,
                    f"an independent, accepted demonstration of {step.skill_id} is recorded.",
                )
            if activity is not None and activity in facts.validated_activities:
                return (
                    StepState.DONE,
                    f"activity {activity} carries an unassisted, accepted pass.",
                )
            if activity is not None and activity in facts.attempted_activities:
                return (
                    StepState.IN_PROGRESS,
                    f"activity {activity} has attempts without an unassisted pass yet.",
                )
            return None


def _apply_event(
    step: PathStep, event: StepEvent, *, state: StepState, reason: str | None
) -> StepProgress:
    """Apply one step's latest skip or reopen event to the state its records give it.

    Args:
        step: The step being folded.
        event: The latest skip or reopen event for the step.
        state: The state the step's recorded facts and plan links give it.
        reason: That state's reason, or `None` when the state needs none.

    Returns:
        The step's progress entry. A skip is the learner's explicit act, so it is reported as it was
        recorded; a reopen returns the step to its folded state, except that a done step reads
        `in_progress` because its recorded work still happened (ADR-014 §7).
    """
    if event.kind is StepEventKind.SKIPPED:
        stated = event.reason.strip() if event.reason is not None else ""
        return StepProgress(
            step_key=step.step_key,
            state=StepState.SKIPPED,
            reason=stated
            or (
                f"the learner skipped {step.step_key}; it stays recorded as an explicit, "
                "unvalidated skip rather than a silent omission, so the skill stays unvalidated "
                "and visible (ADR-014 §7)."
            ),
        )
    if state is StepState.DONE:
        # A reopened done step is in progress rather than not started: the record that completed it
        # still stands, so the fold cannot pretend the work never happened.
        return StepProgress(
            step_key=step.step_key,
            state=StepState.IN_PROGRESS,
            reason=(
                f"the learner reopened {step.step_key} after it was done, so its recorded work "
                "stands and the step is in progress again."
            ),
        )
    reopened = f"the learner reopened {step.step_key}"
    return StepProgress(
        step_key=step.step_key,
        state=state,
        reason=(
            reason if reason is not None else f"{reopened}; its records still report this state."
        ),
    )


def _next_step(
    steps: Sequence[PathStep],
    entries: Sequence[StepProgress],
    events: Mapping[str, StepEvent],
) -> tuple[str | None, str]:
    """Name the first actionable step in path order, or explain why none is left.

    Args:
        steps: The path's steps in path order.
        entries: One progress entry per step, in the same order.
        events: Latest skip or reopen event per step key, so a reason can name a reopen.

    Returns:
        The next step key and the reason it is next, or `None` and a reason naming the blocked and
        skipped work that remains.
    """
    for position, (step, entry) in enumerate(zip(steps, entries, strict=True)):
        if entry.state not in _ACTIONABLE_STATES:
            continue
        return step.step_key, _next_reason(step, entry, events=events, position=position)
    return None, _nothing_left_reason(entries)


def _next_reason(
    step: PathStep,
    entry: StepProgress,
    *,
    events: Mapping[str, StepEvent],
    position: int,
) -> str:
    """State why one step is the next one the learner should open.

    Args:
        step: The step being named.
        entry: Its folded progress entry.
        events: Latest skip or reopen event per step key.
        position: The step's zero-based position in path order.

    Returns:
        One sentence naming the reason, bounded to the contract's maximum reason length: a reopen,
        work already started, its satisfied prerequisites, or its place as the first step.
    """
    event = events.get(step.step_key)
    notes: list[str] = []
    if event is not None and event.kind is StepEventKind.REOPENED:
        notes.append("the learner reopened it, so its work is being repeated")
    if entry.state is StepState.IN_PROGRESS:
        notes.append("work on it has started and is not finished")
    if position == 0:
        notes.append("it is the first step of the path")
    elif step.prerequisite_step_keys:
        notes.append(
            f"its prerequisite steps are done or skipped ({', '.join(step.prerequisite_step_keys)})"
        )
    else:
        notes.append("no prerequisite step stands in front of it")
    return _bounded("; ".join(notes) + ".")


def _nothing_left_reason(entries: Sequence[StepProgress]) -> str:
    """State why no step can be named as next, naming the work that remains.

    Args:
        entries: Every step's progress entry, in path order.

    Returns:
        One sentence within the contract's reason limit. A path with no step, a path whose steps are
        all done and a path waiting on blocked or skipped steps read differently, because a finished
        path and a stalled one are not the same answer (ADR-014 §7).
    """
    if not entries:
        return "this path version carries no steps, so there is no step to open next."
    blocked = [entry.step_key for entry in entries if entry.state is StepState.BLOCKED]
    skipped = [entry.step_key for entry in entries if entry.state is StepState.SKIPPED]
    done = sum(1 for entry in entries if entry.state is StepState.DONE)
    if not blocked and not skipped:
        return f"every step of this path is done ({done} of {len(entries)})."
    remaining = [
        clause
        for clause in (
            _key_summary(blocked, "blocked"),
            _key_summary(skipped, "skipped"),
        )
        if clause
    ]
    return _bounded(
        f"no step is left to open: {done} of {len(entries)} done, {' and '.join(remaining)}; the "
        "learner unblocks a blocked step or reopens a skipped one to continue."
    )


def _key_summary(keys: Sequence[str], label: str) -> str:
    """Render one counted group of step keys for a summary clause.

    Args:
        keys: Step keys of one state, in path order.
        label: Name of that state, `blocked` or `skipped`.

    Returns:
        For example `2 blocked (a, b)`, or an empty string when the group is empty. At most
        `_SUMMARY_KEY_LIMIT` keys are named and the rest are counted, so a long path still reads as
        one bounded sentence.
    """
    if not keys:
        return ""
    named = ", ".join(keys[:_SUMMARY_KEY_LIMIT])
    if len(keys) > _SUMMARY_KEY_LIMIT:
        return f"{len(keys)} {label} ({named} and {len(keys) - _SUMMARY_KEY_LIMIT} more)"
    return f"{len(keys)} {label} ({named})"


def _bounded(text: str) -> str:
    """Return one reason inside the contract's maximum length.

    Args:
        text: Candidate reason text.

    Returns:
        The text unchanged when it fits, otherwise its prefix ending in an ellipsis. The contract
        refuses a longer reason, and a fold that raised over its own wording would fail a read for a
        reason the learner can neither cause nor fix.
    """
    if len(text) <= _REASON_LIMIT:
        return text
    return text[: _REASON_LIMIT - 3].rstrip() + "..."
