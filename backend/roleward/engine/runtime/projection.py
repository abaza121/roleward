"""Deterministic projection rebuild over committed journal events.

`Projection` is the engine's derived view of one authorised scope: the journey's latest documented
workflow milestone plus the activity counters a progress list needs. It is rebuilt from the event
journal and never written directly, so the journal stays the only source of derived state
(plan section 6.3, ADR-002 "Transaction and commit rules": "Projection.rebuild(scope, watermark)
reads only committed events at or below the watermark and is deterministic").

Purity
------
`Projection.rebuild` is a pure function of the events it is handed. It opens no connection, reads no
clock, draws no identifier, consults no environment and keeps no module state, so two processes that
fold the same prefix produce equal state and an equal hash. Time and identity enter only as
recorded event data: `event_seq` is the ordering key SQLite assigned and the payload was written by
the commit that produced the event, both outside this module.

Watermark and scope
-------------------
`rebuild(scope, events, watermark=...)` folds only the events at or below the watermark, so a
rebuild at an older watermark ignores everything a later commit appended. The events must be a
strictly increasing `event_seq` sequence from the scope's own journal, as
`SqliteEventJournal.read_events` returns them; a foreign, repeated or out-of-order event is a caller
defect and raises instead of being folded. The resulting state records the highest sequence it
applied, which is what makes "rebuilt at the same watermark" a checkable claim (T21).

Canonical hash
--------------
`Projection.content_hash` is `roleward.engine.ports.store.payload_content_hash` over
`Projection.as_state()`, so it uses C2's one canonical encoding (UTF-8, keys sorted by code point,
no insignificant whitespace, integers only) instead of a second, subtly different one.
Per-activity counters are activity-ordered tuples rather than mappings, so neither equality nor the
hash can depend on dictionary insertion order.

Vocabulary
----------
`JourneyMilestone` holds only the Engine Spec section 3.4 workflow steps this projection folds,
spelled exactly as that section spells them; no new event name is invented here. The vocabulary
lives in the engine rather than beside the journal table because the engine layer may not import
`roleward.adapters` (ADR-001 boundary); `roleward.adapters.persistence.sqlite.journal` imports it
from here, so an append can only record a milestone this module folds, and a new documented step is
one enum member plus one branch in `_Fold.fold`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure, payload_content_hash


class JourneyMilestone(StrEnum):
    """Documented journey workflow steps this projection folds (Engine Spec section 3.4).

    The section writes the journey-facing chains as `plan_proposed -> plan_approved ->
    lesson_materialised` and `session_message_saved -> attempt_submitted -> evaluation_accepted`.
    These three are the steps from those chains that change the state a learner's progress list
    shows, so they are the whole journal vocabulary C3 needs; adding another step is a deliberate
    enum addition, not an accepted free-text value.

    Attributes:
        PLAN_APPROVED: The reviewed plan version was approved, so preparation is under way
            (Engine Spec section 3.4; PRD US-09 "select Activate").
        LESSON_MATERIALISED: A lesson was prepared for one activity (Engine Spec section 3.4).
        ATTEMPT_SUBMITTED: One attempt was submitted for one activity (Engine Spec section 3.4);
            submission is not an assessment result and never implies demonstrated competency on its
            own (IDD section 5.2, T16).
    """

    PLAN_APPROVED = "plan_approved"  # Engine Spec section 3.4, plan/lesson chain.
    LESSON_MATERIALISED = "lesson_materialised"  # Engine Spec section 3.4, plan/lesson chain.
    ATTEMPT_SUBMITTED = "attempt_submitted"  # Engine Spec section 3.4, session/attempt chain.


class ProjectedEvent(Protocol):
    """Structural view of one committed journal event, as the rebuild consumes it.

    The journal adapter's read model satisfies this protocol, and so can a test fake: the rebuild
    depends on these six values only, never on the row or the connection a value came from.
    """

    @property
    def event_seq(self) -> int:
        """Report the monotonic ordering key SQLite assigned to the event."""
        ...

    @property
    def event_id(self) -> str:
        """Report the event's D-04 identifier, used only in failure details."""
        ...

    @property
    def owner_id(self) -> str:
        """Report the owner the stored row is scoped to."""
        ...

    @property
    def journey_id(self) -> str | None:
        """Report the journey the stored row is scoped to, or `None` for an owner-scoped event."""
        ...

    @property
    def event_type(self) -> JourneyMilestone:
        """Report the documented workflow milestone the event records."""
        ...

    @property
    def payload(self) -> Mapping[str, object]:
        """Report the decoded JSON payload the milestone's counters are derived from."""
        ...


class ProjectionEventError(ValueError):
    """The event sequence handed to the rebuild is not one scope's ordered journal prefix.

    Raised for an out-of-order or repeated `event_seq`, and for an event outside the rebuild's
    scope. Each is a caller defect rather than a domain outcome (D-06): a scope-filtered read cannot
    produce either, so reaching this failure means hand-built input bypassed the journal.
    """


@dataclass(frozen=True, slots=True)
class Projection:
    """Derived state of one scope at one committed event prefix.

    Attributes:
        owner_id: Owner the scope belongs to; part of the state so one owner's projection can never
            hash equal to another owner's identical shape.
        journey_id: Journey the rebuild was scoped to, or `None` for an owner-scoped rebuild.
        status: The latest documented milestone recorded for the scope, or `None` when no journey
            workflow event has been committed yet. It is a projection value, not the `journeys`
            table's lifecycle vocabulary, which H2 owns.
        approved_plan_id: Plan identifier carried by the approved-plan event, or `None` while no
            plan has been approved.
        materials_by_activity: Materialised-lesson count per activity identifier, ordered by
            identifier so the state itself and its hash are independent of insertion order.
        attempts_by_activity: Submitted-attempt count per activity identifier, ordered the same way.
            A count of submissions is exposure, never evidence of demonstrated competency
            (IDD section 5.2, T16).
        events_applied: Number of events folded into this state, so a caller can tell a rebuilt
            prefix from an empty one.
        watermark: Highest `event_seq` folded, or `None` for an empty prefix. It is the sequence the
            state actually applied, never the watermark that was requested.
    """

    owner_id: str
    journey_id: str | None
    status: JourneyMilestone | None
    approved_plan_id: str | None
    materials_by_activity: tuple[tuple[str, int], ...]
    attempts_by_activity: tuple[tuple[str, int], ...]
    events_applied: int
    watermark: int | None

    def as_state(self) -> dict[str, object]:
        """Return the projection as the JSON-shaped state the content hash covers.

        Returns:
            A mapping of the projection's fields; per-activity counters become lists of
            `[activity_id, count]` pairs in identifier order, so the value holds only JSON
            primitives and its canonical encoding is total.
        """
        return {
            "attempts_by_activity": [
                [activity_id, count] for activity_id, count in self.attempts_by_activity
            ],
            "approved_plan_id": self.approved_plan_id,
            "events_applied": self.events_applied,
            "journey_id": self.journey_id,
            "materials_by_activity": [
                [activity_id, count] for activity_id, count in self.materials_by_activity
            ],
            "owner_id": self.owner_id,
            "status": None if self.status is None else self.status.value,
            "watermark": self.watermark,
        }

    @property
    def content_hash(self) -> str:
        """Return the SHA-256 of the canonical state bytes (C2's encoding).

        Returns:
            Sixty-four lowercase hexadecimal characters. Two rebuilds of the same committed prefix
            return the same value, which is the T21 identity; a rebuild after further events or at
            a lower watermark therefore differs or matches exactly as the folded prefix dictates.
        """
        return payload_content_hash(self.as_state())

    @classmethod
    def rebuild(
        cls,
        scope: Scope,
        events: Iterable[ProjectedEvent],
        *,
        watermark: int | None = None,
    ) -> Projection:
        """Fold one ordered event prefix into the projection state.

        Args:
            scope: Owner and optional journey the events must belong to. A scope-bound rebuild
                refuses an event whose `owner_id` differs or whose `journey_id` is not the scope's,
                so a caller cannot pass a foreign list and receive foreign derived state.
            events: Events in strictly increasing `event_seq` order, as the journal's scoped read
                returns them. Consumed once.
            watermark: Highest `event_seq` to fold, or `None` to fold every event supplied. An event
                above it is skipped, which is how a lower-watermark rebuild ignores later commits.

        Returns:
            The rebuilt projection, including the highest sequence it actually applied.

        Raises:
            ValueError: If `watermark` is not a positive `event_seq` while being given.
            ProjectionEventError: If an event belongs to another scope, or the sequence repeats or
                moves backwards.
            InvalidDocumentFailure: If a stored payload cannot supply the value its milestone
                needs; the failure names the event and field, never the payload text.
        """
        if watermark is not None and watermark < 1:
            raise ValueError(
                "watermark must be a positive event_seq, or None to fold every supplied event"
            )
        fold = _Fold(scope, watermark)
        for event in events:
            fold.apply(event)
        return fold.freeze()


class _Fold:
    """Accumulator behind one `Projection.rebuild` call; mutable and private to this module.

    Attributes:
        _scope: Scope every folded event must belong to.
        _limit: Highest `event_seq` to fold, or `None` for no limit.
        _status: Latest milestone folded so far.
        _approved_plan_id: Plan identifier from the latest approved-plan event.
        _materials: Materialised-lesson counts by activity identifier.
        _attempts: Submitted-attempt counts by activity identifier.
        _events_applied: Number of events folded so far.
        _last_seq: Highest `event_seq` seen in the input, folded or not, for the ordering check.
        _watermark: Highest `event_seq` folded so far.
    """

    def __init__(self, scope: Scope, limit: int | None) -> None:
        """Start an empty fold for one scope.

        Args:
            scope: Owner and optional journey every event must belong to.
            limit: Highest `event_seq` to fold, or `None` for no limit.
        """
        self._scope = scope
        self._limit = limit
        self._status: JourneyMilestone | None = None
        self._approved_plan_id: str | None = None
        self._materials: dict[str, int] = {}
        self._attempts: dict[str, int] = {}
        self._events_applied = 0
        self._last_seq = 0
        self._watermark: int | None = None

    def apply(self, event: ProjectedEvent) -> None:
        """Validate one event's place in the prefix, then fold it unless it is above the watermark.

        Args:
            event: Next event of the supplied sequence.

        Raises:
            ProjectionEventError: If the event is outside the scope or its sequence is not strictly
                increasing. The ordering check runs before the watermark skip, so an unordered tail
                is still refused rather than half-read.
        """
        if event.owner_id != self._scope.owner_id:
            raise ProjectionEventError(
                "the rebuild was given an event from another owner's journal; rebuild each scope "
                "from its own scope-filtered read"
            )
        if self._scope.journey_id is not None and event.journey_id != self._scope.journey_id:
            raise ProjectionEventError(
                "the rebuild was given an event from another journey; a journey-scoped rebuild "
                f"folds only {self._scope.journey_id}"
            )
        if event.event_seq <= self._last_seq:
            raise ProjectionEventError(
                f"event sequence {event.event_seq} does not advance past {self._last_seq}; the "
                "rebuild consumes the journal's ascending event_seq order exactly once"
            )
        self._last_seq = event.event_seq
        if self._limit is not None and event.event_seq > self._limit:
            # Above the watermark: the event belongs to a later prefix than this rebuild covers,
            # so it is ignored entirely instead of being folded and then corrected.
            return
        self.fold(event)

    def fold(self, event: ProjectedEvent) -> None:
        """Apply one at-or-below-watermark event to the state.

        Args:
            event: Event to fold.

        Raises:
            InvalidDocumentFailure: If the milestone's required payload value is missing.
            ProjectionEventError: If the event records a milestone this projection does not fold.
                The `JourneyMilestone` enum is closed, so the branch only fires when the enum grew
                without growing this method.
        """
        if event.event_type is JourneyMilestone.PLAN_APPROVED:
            self._approved_plan_id = _payload_text(event, "plan_id")
        elif event.event_type is JourneyMilestone.LESSON_MATERIALISED:
            activity_id = _payload_text(event, "activity_id")
            self._materials[activity_id] = self._materials.get(activity_id, 0) + 1
        elif event.event_type is JourneyMilestone.ATTEMPT_SUBMITTED:
            activity_id = _payload_text(event, "activity_id")
            self._attempts[activity_id] = self._attempts.get(activity_id, 0) + 1
        else:
            raise ProjectionEventError(
                f"milestone {event.event_type.value} has no projection rule; document the step and "
                "add its branch before journaling it"
            )
        self._status = event.event_type
        self._events_applied += 1
        self._watermark = event.event_seq

    def freeze(self) -> Projection:
        """Return the folded state as an immutable projection.

        Returns:
            The state with per-activity counts ordered by activity identifier, so the freeze is the
            one place insertion order stops mattering.
        """
        return Projection(
            owner_id=self._scope.owner_id,
            journey_id=self._scope.journey_id,
            status=self._status,
            approved_plan_id=self._approved_plan_id,
            materials_by_activity=tuple(sorted(self._materials.items())),
            attempts_by_activity=tuple(sorted(self._attempts.items())),
            events_applied=self._events_applied,
            watermark=self._watermark,
        )


def _payload_text(event: ProjectedEvent, field: str) -> str:
    """Read one required non-blank text value from an event payload.

    Args:
        event: Event whose payload is read.
        field: Payload key the milestone's meaning depends on.

    Returns:
        The stored text, unchanged.

    Raises:
        InvalidDocumentFailure: If the key is absent, not text or blank. The payload is stored
            content, so a malformed one is a document failure rather than a caller defect (D-06),
            and the failure carries the event identifier and field name, never payload text.
    """
    value = event.payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise InvalidDocumentFailure(
            f"the journaled {event.event_type.value} event has no usable {field}",
            record_id=event.event_id,
            field=f"payload.{field}",
        )
    return value
