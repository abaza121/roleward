"""Publish the US-14 progress read: learning time, tasks done and skill evidence, kept apart.

US-14 asks the dashboard for three **separate** metrics — "learning time, tasks completed and skill
evidence" — and IDD §5.2 forbids one number that stands in for a learner's ability. This module is
that read and nothing else: one frozen, pure fold over rows the rest of the engine already stores.
It reads the derived path version, the approved plan version and every recorded fact of one journey
through I5.07's `PathProgressStore` once, reads the journey's stored skill-state rows through the
projection adapter once, and returns one immutable `ProgressReport`. It writes nothing, folds no
evidence and reads no clock.

Three separate metrics
----------------------
The report keeps the three answers apart, in three members, and adds none that mixes them:

======================  ==============================================================
Metric                  Source
======================  ==============================================================
Learning time           `learned_minutes` and `planned_minutes`, exact integer minutes
                        read from the approved plan (Engine Spec §5.2 keeps minutes
                        positive and integer).
Tasks completed         `counts.completed_activities` out of `counts.planned_activities`,
                        with the recorded `counts.attempts` and
                        `counts.accepted_evaluations` beside them.
Skill evidence          `skills`, one row per stored skill-state projection, with
                        `demonstrated`, `needs_review` and `not_assessed` counted
                        distinctly.
======================  ==============================================================

No percentage, average, score or single "how am I doing" field appears anywhere in this module,
because an average of minutes, attempts and evidence states is exactly the number US-14's first
acceptance criterion and IDD §5.2 refuse.

Learning time is recorded estimated effort, not a stopwatch
-----------------------------------------------------------
`learned_minutes` is the sum of `Activity.minutes` over the approved plan's activities that carry a
recorded **completion**, and `planned_minutes` is the sum over the whole plan. The completion
predicate is I5.07's own: a `reading_completed` exposure of the activity, or a study session for it
whose status is `complete` (IDD §5.2 row 7 "completed reading"; I3.11). An activity that is started
but not finished contributes nothing, so the figure never claims effort nobody recorded, and no
instant is read anywhere: the plan's own estimate is the only time input, which is why the number is
estimated effort rather than elapsed time.

Skill state is the stored fold, never this read
-----------------------------------------------
Each `skills` row restates one stored `SkillStateProjection` at its own recorded watermark: the IDD
§5.2 state, the evidence identifiers that proved it and the objectives they demonstrated. Nothing
here re-derives a state, resolves an observation, promotes a skill or unions two supports, so a
self-report, a completed lesson, a done assisted step or a skipped validation cannot reach
`demonstrated` by any path this module owns — it reports what the stored fold already decided.
`needs_review` is its own state and its own count, never folded into `demonstrated` and never merged
into `not_assessed`, because IDD §5.2 produces it from disagreement rather than from strength.

One watermark for two reads
---------------------------
Each store reads inside one transaction and names the journal head it read at; the report's
`watermark` is the greater of the two, so it covers both. Every row then states a watermark at or
below it, and a row folded through a later journal head than the report names is refused as
`InvalidDocumentFailure` rather than served under a head that does not cover it.

Empty is honest, and a foreign journey is an unknown one
--------------------------------------------------------
A journey with no approved plan has no progress to report, so the read refuses it with the same
not-found an unknown journey raises; I5.10's route documents that outcome for
`GET /api/v1/journeys/{id}/path/progress` (Q-I5-016). A plan with nothing completed answers zero
minutes and zero completed activities — a real figure — rather than a placeholder. A scope naming
another owner's journey reads no row at all and is refused identically, so no absence becomes an
existence oracle (D-06).

What this module does not do
----------------------------
It holds no SQL and opens no connection: `PathProgressStore` and `SkillStateStore` are ports the
SQLite adapter implements. It writes no row, mints no identifier, calls no model, reads no clock,
registers no operation name and carries no contract version — I5.10 publishes the read over HTTP and
the engine contracts stay exactly as they are. It also adds no second journey read: the plan, path,
attempts, evaluations, evidence, sessions and exposures arrive together from I5.07's one statement
set, and only the skill-state listing is a new statement.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Protocol

from roleward.engine.contracts.assessment import EventWatermark
from roleward.engine.contracts.enums import ErrorCode, SkillState
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import EvidenceId, ObjectiveId, SkillId
from roleward.engine.contracts.notebook import StudySessionStatus
from roleward.engine.contracts.planning import PlanApprovalState, PlanVersion
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import InvalidDocumentFailure
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.evidence import (
    SkillStateProjection,
    evaluation_claim_direction,
)
from roleward.engine.runtime.path_progress import PathProgressStore, ProgressRecords
from roleward.engine.runtime.session import ExposureKind

#: The three skill states US-14's dashboard counts by name, strongest first (IDD §5.2).
#:
#: `familiar` and `practising` stay readable on their rows in `skills` but are not totalled here: a
#: fourth total would be a summary US-14 did not ask for, and the five states stay distinguishable
#: because each row names its own.
COUNTED_SKILL_STATES: Final[tuple[SkillState, ...]] = (
    SkillState.DEMONSTRATED,
    SkillState.NEEDS_REVIEW,
    SkillState.NOT_ASSESSED,
)


@dataclass(frozen=True, slots=True)
class SkillStateListing:
    """Every stored skill-state projection of one journey, with the watermark it was read at.

    A store returns this from a single read transaction: the watermark is the scope's journal head
    and every returned row was committed at or below it, exactly as `ProgressRecords` and
    `ProjectionRecords` hold their own read together.

    Attributes:
        watermark: Journal head the listing was read at; zero for an empty journal.
        projections: The stored projections of the journey, ordered by skill identifier, then by the
            watermark each row was folded at, then by scope, so two listings of one state list the
            same rows in the same order whatever order the store returned them in.
    """

    watermark: EventWatermark
    projections: tuple[SkillStateProjection, ...] = ()


class SkillStateStore(Protocol):
    """The one scope-filtered listing the US-14 read needs from the projection adapter.

    The protocol lives here rather than beside `SkillProjectionStore` in
    `roleward.engine.runtime.evidence` because that port is the I4.03 read-and-write pair for one
    skill at one scope, and widening a merged contract is not this read's change. The SQLite adapter
    implements both: it already satisfies `SkillProjectionStore`, and its `journey_skill_states`
    satisfies this protocol structurally, so one store serves both reads and the engine still holds
    no SQL.
    """

    def journey_skill_states(self, scope: Scope) -> SkillStateListing:
        """Read every stored skill-state projection of one journey at one watermark.

        Args:
            scope: Journey-scoped authorisation; a foreign journey reads no row at all.

        Returns:
            The journal head and the journey's stored projections, ordered so two reads of one state
            list them identically.

        Raises:
            ValueError: If the scope names no journey; a projection belongs to one journey.
            InvalidDocumentFailure: If a stored row no longer decodes as a skill projection, or
                disagrees with its stored key, content hash or watermark column.
        """
        ...


@dataclass(frozen=True, slots=True)
class SkillEvidenceRow:
    """One stored skill state, as US-14's third metric reports it.

    A row restates one stored `SkillStateProjection`; it draws no conclusion of its own. The state,
    the records it rests on and the objectives they demonstrated are copied from the fold I4.03
    committed, and `needs_review` keeps its own name rather than being rounded into another state.

    Attributes:
        skill_id: Canonical skill the stored projection reports.
        state: IDD §5.2 state the stored fold decided, verbatim.
        evidence_ids: The records the state rests on, exactly as the stored row names them, so a
            `demonstrated` skill links to the assessments that proved it (US-14's third acceptance
            criterion). Empty for a state no evidence supports.
        objective_ids: The required objectives the stored row demonstrated, so a row says which part
            of a broad skill the evidence covers; empty while nothing is demonstrated.
        watermark: Journal head the stored row was folded through. The row states it so the report's
            one-watermark rule is checkable per row and a learner reading a `demonstrated` skill can
            see how current it is.
    """

    skill_id: SkillId
    state: SkillState
    evidence_ids: tuple[EvidenceId, ...]
    objective_ids: tuple[ObjectiveId, ...]
    watermark: EventWatermark


@dataclass(frozen=True, slots=True)
class ProgressCounts:
    """The recorded activity and attempt facts US-14's second metric counts.

    Every member is a count of stored rows, never a rate or a share: a rate would divide one
    learner's work by another quantity and is precisely the blended number US-14 keeps apart.

    Attributes:
        planned_activities: Activities the approved plan version schedules.
        completed_activities: How many of those carry a recorded completion, so a started but
            unfinished activity is planned and not done.
        attempts: Immutable attempts recorded in the journey, whatever became of them.
        accepted_evaluations: Judgements that decided something about the work. An
            `insufficient_evidence` aggregate decided nothing, so it is not counted (I4.03).
    """

    planned_activities: int
    completed_activities: int
    attempts: int
    accepted_evaluations: int


@dataclass(frozen=True, slots=True)
class ProgressReport:
    """One journey's US-14 progress read: three separate metrics at one journal head.

    Attributes:
        watermark: Journal head the report covers, the greater of the two stores' reads; every skill
            row states a watermark at or below it.
        plan_version: Version of the approved plan the minutes and activity counts come from.
        path_version: Version of the derived path the read was resolved against.
        counts: The activity and attempt counts of US-14's second metric.
        learned_minutes: Estimated effort, in exact integer minutes, of the plan's activities that
            carry a recorded completion. It is the plan's estimate, never elapsed time.
        planned_minutes: Estimated effort of the whole approved plan, in the same exact minutes.
        skills: One row per stored skill-state projection, ordered by skill identifier, so evidence
            is reported row by row rather than collapsed into a total.
        demonstrated: How many rows report `demonstrated`.
        needs_review: How many rows report `needs_review`; counted apart, never merged upwards.
        not_assessed: How many rows report `not_assessed`, so an unassessed skill stays visible
            instead of absent.
    """

    watermark: EventWatermark
    plan_version: RecordVersion
    path_version: RecordVersion
    counts: ProgressCounts
    learned_minutes: int
    planned_minutes: int
    skills: tuple[SkillEvidenceRow, ...]
    demonstrated: int
    needs_review: int
    not_assessed: int


@dataclass(frozen=True, slots=True)
class ProgressReportService:
    """The US-14 read over the path-progress store and the skill-state listing.

    One instance holds no per-call state and caches neither a report nor a version, so it is safe to
    build per request while the stores are shared. It is frozen because every collaborator is
    decided once per composition, and it holds no clock: `ProgressReport` carries no instant, which
    is what makes two reads at one watermark byte-identical.

    Attributes:
        paths: I5.07's read, which returns the path version, the approved plan version and every
            recorded step fact together with the watermark they were read at.
        skills: The journey's stored skill-state projections with the watermark they were read at.
    """

    paths: PathProgressStore
    skills: SkillStateStore

    def read(self, scope: Scope) -> ProgressReport:
        """Report one journey's learning time, completed tasks and skill evidence, separately.

        Args:
            scope: Journey-scoped authorisation; progress belongs to one journey.

        Returns:
            One `ProgressReport` whose three metric groups are separate members and whose watermark
            covers both reads.

        Raises:
            ValueError: If the scope names no journey. A caller or composition defect (D-06).
            NotFoundFailure: If the journey holds no stored path or no approved plan, or if the
                scope names another owner's journey. Every case raises the identical argument-less
                failure, so no absence is an oracle.
            ConflictFailure: `STALE_VERSION` if the plan the journey points at is not approved,
                because a draft's activities were never accepted by the learner.
            InvalidDocumentFailure: If a stored row no longer decodes as its contract, or if a skill
                row states a watermark above the report's.
        """
        _require_journey(scope)
        records = self.paths.progress_records(scope, path_version=None, plan_version=None)
        _require_approved_plan(records.plan)
        listing = self.skills.journey_skill_states(scope)
        watermark = max(records.watermark, listing.watermark)
        rows = _evidence_rows(listing, watermark=watermark)
        completed = _completed_activities(records)
        planned_minutes, learned_minutes = _minutes(records.plan, completed=completed)
        return ProgressReport(
            watermark=watermark,
            plan_version=records.plan.version,
            path_version=records.path.version,
            counts=ProgressCounts(
                planned_activities=_planned_activities(records.plan),
                completed_activities=_completed_count(records.plan, completed=completed),
                attempts=len(records.attempts),
                accepted_evaluations=_accepted_evaluations(records),
            ),
            learned_minutes=learned_minutes,
            planned_minutes=planned_minutes,
            skills=rows,
            demonstrated=_count_state(rows, SkillState.DEMONSTRATED),
            needs_review=_count_state(rows, SkillState.NEEDS_REVIEW),
            not_assessed=_count_state(rows, SkillState.NOT_ASSESSED),
        )


def _require_journey(scope: Scope) -> None:
    """Prove one progress read is addressed to a journey before anything is read.

    Args:
        scope: Authorisation scope the runtime derived from the authenticated caller.

    Raises:
        ValueError: If the scope names no journey. Minutes, activity counts and stored skill states
            are journey data (ADR-014 §1), so an owner-scoped call has nothing to report; that is a
            caller or composition defect rather than a learner-facing outcome (D-06).
    """
    if scope.journey_id is None:
        raise ValueError(
            "the US-14 progress read reports one journey's activity and skill evidence, so every "
            "read needs a journey-scoped scope; an owner-scoped scope names no journey to report "
            "(ADR-014 §1)."
        )


def _require_approved_plan(plan: PlanVersion) -> None:
    """Refuse to report effort against a plan version the learner has not approved.

    Args:
        plan: The plan version the one path-progress read returned.

    Raises:
        ConflictFailure: `STALE_VERSION` when the plan version read is not approved. Its activities
            were never accepted, so its minutes and completions would describe a schedule nobody
            agreed to (PRD US-09); the caller reloads and reads the approved version, exactly as
            I5.07 refuses the same pointer.
    """
    if plan.approval_state is PlanApprovalState.APPROVED:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        f"plan {plan.id} version {plan.version} is {plan.approval_state.value} rather than "
        "approved; progress reports the approved plan version, so a draft schedules no activity "
        "and no minute.",
        retryable=False,
    )


def _completed_activities(records: ProgressRecords) -> frozenset[str]:
    """Return the activities of one read that carry a recorded completion.

    The predicate is I5.07's own, restated in one place here because that fold's helper is private
    to its module: a `reading_completed` exposure of the activity, or a study session for it whose
    status is `complete` (IDD §5.2 row 7 "completed reading"). A hint or solution exposure records
    work but not completion, and an active session is unfinished, so neither adds a minute.

    Args:
        records: The one path-progress read this report works from.

    Returns:
        The completed activity identifiers. Ordering is irrelevant: the minutes are summed over
        the plan's own activities, so no total depends on the order a store returned its rows in.
    """
    completed = {
        session.activity_id
        for session in records.sessions
        if session.status is StudySessionStatus.COMPLETE
    }
    completed |= {
        exposure.activity_id
        for exposure in records.exposures
        if exposure.kind is ExposureKind.READING_COMPLETED
    }
    return frozenset(completed)


def _minutes(plan: PlanVersion, *, completed: frozenset[str]) -> tuple[int, int]:
    """Sum the approved plan's estimated minutes, and the completed part of them.

    Args:
        plan: The approved plan version the journey currently points at.
        completed: Activities with a recorded completion.

    Returns:
        The planned total and the learned total, both exact integer minutes. The plan contract
        refuses a duplicate activity identifier, so each scheduled estimate is summed once and the
        learned total can never exceed the planned one.
    """
    planned = 0
    learned = 0
    for week in plan.weeks:
        for activity in week.activities:
            planned += activity.minutes
            if activity.id in completed:
                learned += activity.minutes
    return planned, learned


def _planned_activities(plan: PlanVersion) -> int:
    """Count the activities the approved plan version schedules.

    Args:
        plan: The approved plan version.

    Returns:
        The number of scheduled activities; zero for a plan whose weeks carry none, which is a real
        figure rather than a missing one.
    """
    return sum(len(week.activities) for week in plan.weeks)


def _completed_count(plan: PlanVersion, *, completed: frozenset[str]) -> int:
    """Count the plan's activities that carry a recorded completion.

    An activity completed outside this plan's schedule is not counted and adds no minute: the metric
    is what was done *of what was planned*, so work from an earlier plan version can neither exceed
    the planned count nor the planned minutes.

    Args:
        plan: The approved plan version.
        completed: Activities with a recorded completion.

    Returns:
        The number of scheduled activities the learner has completed.
    """
    return sum(1 for week in plan.weeks for activity in week.activities if activity.id in completed)


def _accepted_evaluations(records: ProgressRecords) -> int:
    """Count the recorded judgements that decided something about the learner's work.

    `evaluation_claim_direction` is the evidence policy's own test, reused rather than restated: it
    answers `None` only for `insufficient_evidence`, which decided nothing and therefore mints no
    evidence and promotes nothing (I4.03). A judged failure or a partial result decided something,
    so it counts: the metric is how many judgements exist, not how many were favourable.

    Args:
        records: The one path-progress read this report works from.

    Returns:
        The number of accepted evaluations.
    """
    return sum(
        1
        for evaluation in records.evaluations
        if evaluation_claim_direction(evaluation) is not None
    )


def _evidence_rows(
    listing: SkillStateListing, *, watermark: EventWatermark
) -> tuple[SkillEvidenceRow, ...]:
    """Restate the listing's stored rows in skill order, checked against one report watermark.

    Args:
        listing: The journey's stored skill-state projections.
        watermark: Journal head the report covers.

    Returns:
        One row per stored projection, ordered by skill identifier, then by the row's own watermark
        and then by scope, so a skill stored at two scopes states each once and two reads of one
        state return the same rows in the same order.

    Raises:
        InvalidDocumentFailure: If a stored row states a watermark above the report's. A row folded
            through a later journal head than the report names would be served under a head that
            does not cover it, which is a contradicted document rather than a figure to show.
    """
    rows = tuple(
        SkillEvidenceRow(
            skill_id=projection.skill_id,
            state=projection.state,
            evidence_ids=projection.evidence_ids,
            objective_ids=projection.demonstrated_objective_ids,
            watermark=projection.watermark,
        )
        for projection in sorted(
            listing.projections,
            key=lambda item: (item.skill_id, item.watermark, item.scope),
        )
    )
    for row in rows:
        if row.watermark > watermark:
            raise InvalidDocumentFailure(
                f"the stored projection of {row.skill_id} was folded through watermark "
                f"{row.watermark} while this report covers watermark {watermark}; a progress "
                "figure is never served under a journal head that does not cover the rows it "
                "names.",
                record_id=row.skill_id,
                field="watermark",
            )
    return rows


def _count_state(rows: tuple[SkillEvidenceRow, ...], state: SkillState) -> int:
    """Count how many stored skill rows report one IDD §5.2 state.

    The count is an equality test on the stored state, so `needs_review` is never counted as
    `demonstrated` and `not_assessed` is never inferred from an absent row.

    Args:
        rows: The report's skill rows.
        state: One of the three states `COUNTED_SKILL_STATES` names.

    Returns:
        The number of rows in exactly that state.

    Raises:
        ValueError: If a caller asks for a state this report does not count. That is a composition
            defect: US-14's dashboard has nowhere to show a fourth total.
    """
    if state not in COUNTED_SKILL_STATES:
        raise ValueError(
            f"{state.value} is not one of the states US-14 counts by name; only "
            f"{', '.join(counted.value for counted in COUNTED_SKILL_STATES)} are totalled, and the "
            "other states stay readable on their own rows."
        )
    return sum(1 for row in rows if row.state is state)
