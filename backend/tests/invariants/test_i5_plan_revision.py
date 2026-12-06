"""P.04: revising an approved plan, with the difference the learner reviews before approving it.

`diff_plan_versions` describes one revision and `propose_revision` writes it as a proposal. Each
test below pins one clause of that contract, and the name states the behaviour rather than the
function it calls.

**The diff describes the change and nothing else.** Added, removed, moved and resized activities are
listed with their exact minutes and the learner's reason. Every minute is an exact integer and the
per-week totals before and after sit beside the change list, because a diff nobody can check is
not a review (Engine Spec §5.2; IDD §7.2).

**Postponement is visible.** An objective whose first scheduled week moved later is named with both
weeks, and an objective the revision covers nowhere is named with the reason the revision states for
dropping it, so nothing is deferred silently. IDD §7.2 keeps objective identifiers stable across
revisions, which is what makes two versions comparable at all.

**A revision never changes the active plan.** The commit writes the proposed version and its receipt
and leaves `active_plan_id` and `active_plan_version` exactly where they were, so the learner
approves the revision through `approve_plan` after reading the diff (US-10; PRD US-09). The base
version stays readable and immutable, and approving it again is a policy refusal rather than a
second activation.

**Refusals write nothing.** A stale base, a base that is not approved, a revision that changes
nothing, a change with no reason and a diff whose minutes do not add up are all typed refusals that
leave the plan, its history and the journey pointer untouched. A replay key that already committed a
revision returns the stored receipt and writes no second version.

Everything here is synthetic and offline. The store double implements both ports' documented
rules in memory — the replay lookup, the currency and state checks, and a working copy published
only when the whole commit succeeds — because the SQLite implementations of `PlanRevisionStore` and
`PlanApprovalStore` belong to the card that mounts the operations. No test reads a clock, calls a
model or touches another process's database.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

import pytest

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import ActivityId, JourneyId, ObjectiveId, PlanId, RunId
from roleward.engine.contracts.knowledge import ContractValidationError
from roleward.engine.contracts.planning import (
    Activity,
    ActivityChangeKind,
    LearningObjective,
    PlanActivityChange,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanRevisionDiff,
    PlanVersion,
    PlanWeek,
    PostponedObjective,
    ScheduleValidation,
    UncoveredObjective,
    validate_schedule,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure as StaleVersionFailure
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure, PermissionFailure
from roleward.engine.runtime.planning import (
    PROPOSE_PLAN_REVISION_OPERATION,
    CommittedPlanApproval,
    CommittedPlanRevision,
    PlanApprovalCommit,
    PlanApprovalRequest,
    PlanRevision,
    PlanRevisionCommit,
    PlanRevisionRequest,
    approve_plan,
    diff_plan_versions,
    propose_revision,
)

#: The synthetic principal every revision in this module belongs to.
OWNER: Final[str] = "owner:revision"

#: The synthetic journey whose plan is revised.
JOURNEY: Final[JourneyId] = "journey:0190f3a0-0000-7000-8000-000000000401"

#: The plan this module revises: one plan, no other.
PLAN: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-000000000402"

#: The two objectives the plan targets.
OBJECTIVE_API: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_COORDINATION: Final[ObjectiveId] = "objective:distributed-coordination"

#: The activities the revisions below keep, move, resize, remove and add.
ACTIVITY_ENDPOINT: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000403"
ACTIVITY_RETRY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000404"
ACTIVITY_ESSAY: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000405"
ACTIVITY_REVIEW: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000406"

#: Two replay keys, each a caller-chosen key in the transport grammar.
REPLAY_KEY: Final[str] = "revision-request-0001"
OTHER_REPLAY_KEY: Final[str] = "revision-request-0002"

#: The commit identifier the recording store files every revision and approval under.
RECEIPT: Final[str] = "commit:0190f3a0-0000-7000-8000-000000000407"

#: One operation run, written literally so no fixture mints one.
RUN: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000408"

#: Literal instants; no test reads the wall clock.
START: Final[datetime] = datetime(2026, 12, 5, 0, 0, 0, tzinfo=UTC)
FINISHED: Final[datetime] = START + timedelta(seconds=1)

#: The learner's reason for every revision below.
REASON: Final[str] = "I moved the retry work later so the endpoint lands first."

#: The reason the revision in one diff states for dropping an objective.
DROPPED_REASON: Final[str] = "Coordination needs the endpoint finished first, so I deferred it."

#: The pin the plan records: one analysis, one catalogue and one constraint set.
PIN: Final[tuple[PlanInputVersion, ...]] = (
    PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),
    PlanInputVersion(kind=PlanInputKind.ONTOLOGY, version=1),
    PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),
)

#: The two writes one successful revision performs, in commit order.
REVISION_WRITES: Final[tuple[str, ...]] = ("plan_version", "receipt")

#: The three writes one successful approval performs, in commit order.
APPROVAL_WRITES: Final[tuple[str, ...]] = ("plan_version", "journey_pointer", "receipt")


def _activity(
    identifier: ActivityId,
    objective: ObjectiveId,
    minutes: int,
    *,
    title: str = "Write the replay-safe endpoint",
) -> Activity:
    """Build one scheduled activity of the synthetic plan.

    Args:
        identifier: `activity:<uuid7>` identifier of the activity.
        objective: The plan objective it advances.
        minutes: Exact estimated effort.
        title: Title the weekly roadmap shows.

    Returns:
        The activity, with the synthetic deliverable and rationale every revision test reuses.
    """
    return Activity(
        id=identifier,
        title=title,
        activity_type="project",
        objective_ids=(objective,),
        minutes=minutes,
        deliverable="A handler that answers a repeated request without a second write.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )


def _base_weeks() -> tuple[PlanWeek, ...]:
    """Build the two weeks of the approved base version.

    Returns:
        Week 1 scheduling both endpoint activities and week 2 scheduling the essay.
    """
    return (
        PlanWeek(
            week=1,
            activities=(
                _activity(ACTIVITY_ENDPOINT, OBJECTIVE_API, 60),
                _activity(ACTIVITY_RETRY, OBJECTIVE_API, 45, title="Read the retry spec"),
            ),
        ),
        PlanWeek(
            week=2,
            activities=(_activity(ACTIVITY_ESSAY, OBJECTIVE_COORDINATION, 90, title="Write it"),),
        ),
    )


def _plan(
    version: int = 1,
    *,
    state: PlanApprovalState = PlanApprovalState.APPROVED,
    weeks: Sequence[PlanWeek] | None = None,
    uncovered: Sequence[UncoveredObjective] = (),
) -> PlanVersion:
    """Build one version of the synthetic plan.

    Args:
        version: Record version of this plan version.
        state: Approval state the version carries; approved by default, because a revision starts
            from the version the learner accepted.
        weeks: Weeks to schedule; the base shape when omitted.
        uncovered: Objectives the version declares uncovered, each with a reason.

    Returns:
        A two-week plan with explicit capacities and the declared omissions the learner is shown.
    """
    return PlanVersion(
        id=PLAN,
        version=version,
        approval_state=state,
        input_versions=PIN,
        objective_ids=(OBJECTIVE_API, OBJECTIVE_COORDINATION),
        weeks=_base_weeks() if weeks is None else tuple(weeks),
        week_capacity_minutes=(600, 600),
        total_cap_minutes=1200,
        uncovered_objectives=tuple(uncovered),
    )


def _revised_weeks() -> tuple[PlanWeek, ...]:
    """Build the revised week shape: one activity resized, moved and removed, and one added.

    Returns:
        Week 1 with the endpoint resized to 75 minutes and one added review activity, and week
        2 with the retry reading moved there and the essay gone.
    """
    return (
        PlanWeek(
            week=1,
            activities=(
                _activity(ACTIVITY_ENDPOINT, OBJECTIVE_API, 75),
                _activity(ACTIVITY_REVIEW, OBJECTIVE_COORDINATION, 30, title="Review the design"),
            ),
        ),
        PlanWeek(
            week=2,
            activities=(_activity(ACTIVITY_RETRY, OBJECTIVE_API, 45, title="Read the retry spec"),),
        ),
    )


def _proposed_weeks() -> tuple[PlanWeek, ...]:
    """Build a revision that postpones the essential objective and drops the optional one.

    Returns:
        Week 1 empty and week 2 carrying both endpoint activities, so the API objective is reached
        later and no activity covers the coordination objective any more.
    """
    return (
        PlanWeek(week=1, activities=()),
        PlanWeek(
            week=2,
            activities=(
                _activity(ACTIVITY_ENDPOINT, OBJECTIVE_API, 60),
                _activity(ACTIVITY_RETRY, OBJECTIVE_API, 45, title="Read the retry spec"),
            ),
        ),
    )


def _proposed(version: int = 2) -> PlanVersion:
    """Build the revision the module proposes, at the version its base's successor holds.

    Args:
        version: Record version of the proposed content.

    Returns:
        A `PROPOSED` version that resizes, moves, removes and adds one activity each.
    """
    return _plan(version, state=PlanApprovalState.PROPOSED, weeks=_revised_weeks())


def _objective(identifier: ObjectiveId, *, essential: bool) -> LearningObjective:
    """Build one stored objective record.

    Args:
        identifier: `objective:<slug>` identifier of the objective.
        essential: Whether the plan must cover it.

    Returns:
        The objective at version 1 with one observable criterion.
    """
    return LearningObjective(
        id=identifier,
        target_id="skill:api-idempotency",
        observable_action="Make a repeated request produce one effect.",
        depth="apply",
        essential=essential,
        evidence_criteria=("The endpoint answers a replay without a second write.",),
        version=1,
    )


class _RecordingStore:
    """An in-memory store implementing both plan ports and recording every read and write.

    It implements the ports' documented contract rather than the operations' expectations: the
    currency and state checks run inside each commit, writes land on a working copy that is
    published only when the whole commit succeeds, and a replay returns the stored receipt without
    writing anything. That is what makes "the refusal writes nothing" and "the pointer does not
    move" observable here while the SQLite implementations stay with the card that mounts them.

    Attributes:
        plans: Committed plan versions per identifier, oldest first; the last one is current.
        objectives: The objective records this scope holds, by canonical identifier.
        active: The journey's active pointer as `(plan_id, version)`, or `None` before approval.
        revisions: Stored revisions, keyed by replay key.
        diffs: The diff each revision commit was handed, keyed by replay key.
        approvals: Stored approval receipts, keyed by replay key.
        calls: Port methods the operations called, in call order.
        scopes: The `(method, scope)` pair of every port call, in call order, so a test can prove
            the operation handed over the scope the caller was authorised for and not a wider one.
        attempts: Writes a commit started, in order, including ones it then rolled back.
        writes: Writes the commits published, in order.
    """

    def __init__(
        self,
        *,
        plans: Mapping[PlanId, Sequence[PlanVersion]],
        objectives: Mapping[ObjectiveId, LearningObjective],
        active: tuple[PlanId, int] | None = None,
    ) -> None:
        """Seed the store with one scope's plan versions and objectives.

        Args:
            plans: Committed versions per plan identifier, oldest first.
            objectives: Objective records the scope holds.
            active: Journey pointer before any approval, or `None`.
        """
        self.plans: dict[PlanId, list[PlanVersion]] = {
            plan_id: list(versions) for plan_id, versions in plans.items()
        }
        self.objectives: dict[ObjectiveId, LearningObjective] = dict(objectives)
        self.active: tuple[PlanId, int] | None = active
        self.revisions: dict[str, CommittedPlanRevision] = {}
        self.diffs: dict[str, PlanRevisionDiff] = {}
        self.approvals: dict[str, CommittedPlanApproval] = {}
        self.calls: list[str] = []
        self.scopes: list[tuple[str, Scope]] = []
        self.attempts: list[str] = []
        self.writes: list[str] = []

    def stored_revision(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanRevision | None:
        """Read the revision this replay key already committed, if any.

        Args:
            scope: Owner and journey the key belongs to.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The stored receipt, or `None` for a key that has not committed.

        Raises:
            NotFoundFailure: If the scope names a journey this store does not hold.
        """
        self._record("stored_revision", scope)
        assert operation == PROPOSE_PLAN_REVISION_OPERATION
        return self.revisions.get(replay_key)

    def stored_approval(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedPlanApproval | None:
        """Read the approval this replay key already committed, if any.

        Args:
            scope: Owner and journey the key belongs to.
            operation: Registered operation name the key was used with.
            replay_key: Caller-supplied replay key.

        Returns:
            The stored receipt, or `None` for a key that has not committed.

        Raises:
            NotFoundFailure: If the scope names a journey this store does not hold.
        """
        self._record("stored_approval", scope)
        return self.approvals.get(replay_key)

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
        """Read one exact plan version.

        Args:
            scope: Owner and journey the plan belongs to.
            plan_id: Plan identifier to read.
            version: Exact version requested.

        Returns:
            The stored plan version.

        Raises:
            NotFoundFailure: If the identifier or version is not visible in this scope.
        """
        self._record("stored_plan", scope)
        versions = self.plans.get(plan_id)
        if versions is None or not 1 <= version <= len(versions):
            raise NotFoundFailure()
        return versions[version - 1]

    def stored_objectives(
        self, scope: Scope, objective_ids: Sequence[ObjectiveId]
    ) -> Mapping[ObjectiveId, LearningObjective]:
        """Read the objective records this scope holds for the given identifiers.

        Args:
            scope: Owner and journey the objectives belong to.
            objective_ids: Identifiers the plan declares.

        Returns:
            One entry per identifier this store holds; unknown identifiers are absent.

        Raises:
            NotFoundFailure: If the scope names a journey this store does not hold.
        """
        self._record("stored_objectives", scope)
        return {
            identifier: self.objectives[identifier]
            for identifier in objective_ids
            if identifier in self.objectives
        }

    def commit_revision(self, scope: Scope, commit: PlanRevisionCommit) -> CommittedPlanRevision:
        """Write one proposed plan version through the port's documented checks and one write.

        Args:
            scope: Owner and journey the plan belongs to.
            commit: Proposed version, its recorded diff and the request naming both versions.

        Returns:
            The committed receipt, or the stored one when this key already committed.

        Raises:
            NotFoundFailure: If the plan is not visible in this scope.
            ConflictFailure: If the base version is no longer current.
            PermissionFailure: If the current version is not approved.
        """
        self._record("commit_revision", scope)
        request = commit.request
        replayed = self.revisions.get(request.replay_key)
        if replayed is not None:
            return replayed
        current = self._current(request.plan_id, request.base_version)
        if current.approval_state is not PlanApprovalState.APPROVED:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                "the stored plan version is not approved; the active plan is unchanged.",
                details={"record_id": current.id, "field": "approval_state"},
            )
        receipt = CommittedPlanRevision(
            receipt_id=RECEIPT,
            journey_id=JOURNEY,
            plan_id=request.plan_id,
            base_version=request.base_version,
            revised_version=request.revised.version,
            reason=request.reason,
        )
        # The working copy is what makes the commit atomic: nothing is visible through the port's
        # reads until the whole change succeeds. The journey pointer is deliberately not written.
        working = {plan_id: list(items) for plan_id, items in self.plans.items()}
        working[request.plan_id].append(request.revised)
        self.attempts.extend(REVISION_WRITES)
        self.plans = working
        self.revisions[request.replay_key] = receipt
        self.diffs[request.replay_key] = commit.diff
        self.writes.extend(REVISION_WRITES)
        return receipt

    def commit_approval(self, scope: Scope, request: PlanApprovalCommit) -> CommittedPlanApproval:
        """Activate one plan version through the port's documented checks and one atomic write.

        Args:
            scope: Owner and journey the plan and the pointer belong to.
            request: Approved version, expectations and run provenance.

        Returns:
            The committed receipt, or the stored one when this key already committed.

        Raises:
            NotFoundFailure: If the plan is not visible in this scope.
            ConflictFailure: If the plan version is no longer current.
            PermissionFailure: If the current version is no longer a draft.
        """
        self._record("commit_approval", scope)
        replayed = self.approvals.get(request.replay_key)
        if replayed is not None:
            return replayed
        current = self._current(request.plan.id, request.expected_plan_version)
        if current.approval_state is not PlanApprovalState.PROPOSED:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                "the stored plan version is not a draft; the active plan is unchanged.",
                details={"record_id": current.id, "field": "approval_state"},
            )
        journey_id = scope.journey_id
        if journey_id is None:
            raise NotFoundFailure()
        receipt = CommittedPlanApproval(
            run_id=request.run_id,
            journey_id=journey_id,
            plan_id=request.plan.id,
            plan_version=request.plan.version,
            previous_version=request.expected_plan_version,
            acknowledge_uncovered=request.acknowledge_uncovered,
        )
        working = {plan_id: list(items) for plan_id, items in self.plans.items()}
        working[request.plan.id].append(request.plan)
        self.attempts.extend(APPROVAL_WRITES)
        self.plans = working
        self.active = (request.plan.id, request.plan.version)
        self.approvals[request.replay_key] = receipt
        self.writes.extend(APPROVAL_WRITES)
        return receipt

    def _current(self, plan_id: PlanId, expected: int) -> PlanVersion:
        """Return the current version of one plan, refusing a stale expectation.

        Args:
            plan_id: Plan identifier the caller named.
            expected: Version the caller asserted was current.

        Returns:
            The current stored plan version.

        Raises:
            NotFoundFailure: If the plan is not visible in this scope.
            ConflictFailure: If the plan has moved past the expected version.
        """
        versions = self.plans.get(plan_id)
        if versions is None:
            raise NotFoundFailure()
        current = versions[-1]
        if current.version != expected:
            raise StaleVersionFailure(expected_version=expected, actual_version=current.version)
        return current

    def _record(self, method: str, scope: Scope) -> None:
        """Record one port call and refuse a scope this store does not hold.

        Args:
            method: Port method name, for the call log.
            scope: Authorisation value the caller supplied.

        Raises:
            NotFoundFailure: If the owner or journey is another one, which is the same failure an
                unknown identifier raises (D-06).
        """
        self.calls.append(method)
        self.scopes.append((method, scope))
        if scope.owner_id != OWNER or scope.journey_id != JOURNEY:
            raise NotFoundFailure()


def _scope() -> Scope:
    """Return the journey-scoped authorisation value these operations run under.

    Returns:
        An owner and journey scope matching the recording store.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


def _store(
    *,
    versions: Sequence[PlanVersion] | None = None,
    active: tuple[PlanId, int] | None = (PLAN, 1),
) -> _RecordingStore:
    """Build the recording store around one plan.

    Args:
        versions: Committed plan versions, oldest first; one approved version when omitted.
        active: Journey pointer; the approved base version when omitted.

    Returns:
        The store, seeded so a valid revision of the approved version can be proposed.
    """
    return _RecordingStore(
        plans={PLAN: (_plan(),) if versions is None else versions},
        objectives={
            OBJECTIVE_API: _objective(OBJECTIVE_API, essential=True),
            OBJECTIVE_COORDINATION: _objective(OBJECTIVE_COORDINATION, essential=False),
        },
        active=active,
    )


def _essential_ids() -> tuple[ObjectiveId, ...]:
    """Return the objective identifiers a revised plan must cover.

    Returns:
        The one essential objective, which is what `validate_schedule` checks completeness against.
    """
    return (OBJECTIVE_API,)


def _schedule(plan: PlanVersion) -> ScheduleValidation:
    """Validate one plan version against the frozen essential objective set.

    Args:
        plan: Plan version to validate.

    Returns:
        The deterministic capacity, dependency and coverage verdict.
    """
    return validate_schedule(plan, essential_objective_ids=_essential_ids())


def _propose(
    revisions: _RecordingStore,
    revised: PlanVersion,
    *,
    base_version: int = 1,
    reason: str = REASON,
    replay_key: str = REPLAY_KEY,
) -> PlanRevision:
    """Call the revision operation with the fixed provenance this module uses.

    Args:
        revisions: Store the operation reads and commits through.
        revised: Proposed content, already shaped as the next version.
        base_version: Approved version the revision starts from.
        reason: The learner's stated reason.
        replay_key: Caller-supplied replay key.

    Returns:
        The revision result.
    """
    return propose_revision(
        _scope(),
        PlanRevisionRequest(
            replay_key=replay_key,
            plan_id=PLAN,
            base_version=base_version,
            revised=revised,
            reason=reason,
        ),
        revisions=revisions,
        essential_objective_ids=_essential_ids(),
    )


def _approve(
    approvals: _RecordingStore,
    *,
    plan_version: int,
    replay_key: str = OTHER_REPLAY_KEY,
) -> object:
    """Call the approval operation the learner uses to activate one version.

    Args:
        approvals: Store the operation reads and commits through.
        plan_version: Exact version the learner reviews and approves.
        replay_key: Caller-supplied replay key.

    Returns:
        The approval result.
    """
    return approve_plan(
        _scope(),
        PlanApprovalRequest(plan_id=PLAN, plan_version=plan_version),
        approvals=approvals,
        idempotency_key=replay_key,
        run_id=RUN,
        started_at=START,
        finished_at=FINISHED,
    )


def test_added_removed_moved_and_resized_activities_are_listed_with_minutes_and_reasons() -> None:
    """One diff names each activity difference with both sides' minutes and the learner's reason."""
    base = _plan()

    diff = diff_plan_versions(base, _proposed(), reason=REASON)

    assert diff.base_version == 1
    assert diff.revised_version == 2
    assert diff.before_minutes == (105, 90)
    assert diff.after_minutes == (105, 45)
    # Week 1 first, then the activity identifier, so equal revisions list their changes equally.
    assert diff.changes == (
        PlanActivityChange(
            kind=ActivityChangeKind.RESIZED,
            activity_id=ACTIVITY_ENDPOINT,
            title="Write the replay-safe endpoint",
            from_week=1,
            to_week=1,
            from_minutes=60,
            to_minutes=75,
            reason=REASON,
        ),
        PlanActivityChange(
            kind=ActivityChangeKind.MOVED,
            activity_id=ACTIVITY_RETRY,
            title="Read the retry spec",
            from_week=1,
            to_week=2,
            from_minutes=45,
            to_minutes=45,
            reason=REASON,
        ),
        PlanActivityChange(
            kind=ActivityChangeKind.ADDED,
            activity_id=ACTIVITY_REVIEW,
            title="Review the design",
            to_week=1,
            to_minutes=30,
            reason=REASON,
        ),
        PlanActivityChange(
            kind=ActivityChangeKind.REMOVED,
            activity_id=ACTIVITY_ESSAY,
            title="Write it",
            from_week=2,
            from_minutes=90,
            reason=REASON,
        ),
    )


def test_the_postponed_list_names_a_later_first_week_and_a_dropped_objective_with_its_reason() -> (
    None
):
    """One diff reports an objective reached later and one the revision drops with its reason."""
    base = _plan()
    revised = _plan(
        2,
        state=PlanApprovalState.PROPOSED,
        weeks=_proposed_weeks(),
        uncovered=(UncoveredObjective(objective_id=OBJECTIVE_COORDINATION, reason=DROPPED_REASON),),
    )

    diff = diff_plan_versions(base, revised, reason=REASON)

    assert diff.postponed_objectives == (
        PostponedObjective(
            objective_id=OBJECTIVE_API,
            from_week=1,
            to_week=2,
            reason=None,
        ),
        PostponedObjective(
            objective_id=OBJECTIVE_COORDINATION,
            from_week=2,
            to_week=None,
            reason=DROPPED_REASON,
        ),
    )
    assert diff.after_minutes == (0, 105)


def test_a_revision_leaves_the_active_plan_unchanged_until_it_is_approved() -> None:
    """Proposing writes one proposed version and never moves the journey's active pointer."""
    revisions = _store()

    revision = _propose(revisions, _proposed())

    assert revision.replayed is False
    assert revision.plan == _proposed()
    assert revision.plan.approval_state is PlanApprovalState.PROPOSED
    assert revision.diff == revisions.diffs[REPLAY_KEY]
    assert revisions.active == (PLAN, 1)
    assert revisions.writes == ["plan_version", "receipt"]
    assert revisions.plans[PLAN] == [_plan(), _proposed()]
    assert _schedule(revision.plan).feasible is True


def test_the_base_version_stays_readable_and_cannot_be_reactivated() -> None:
    """Approving the approved base is a policy refusal, and the pointer and the base are untouched.

    The base version's own "stale" case is not reachable through approval: freshness is a comparison
    against the current stored version, and this store holds exactly one version, so the reachable
    refusal for an already approved version is `POLICY_REJECTED` from `_require_draft`. The stale
    case is therefore proved against a revision proposal, which is the state a learner can hold.
    """
    revisions = _store()

    with pytest.raises(PermissionFailure) as refused:
        _approve(revisions, plan_version=1)

    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert revisions.active == (PLAN, 1)
    assert revisions.attempts == []
    assert revisions.writes == []
    assert revisions.plans[PLAN] == [_plan()]
    assert revisions.plans[PLAN][0].approval_state is PlanApprovalState.APPROVED
    assert revisions.plans[PLAN][0].weeks == _base_weeks()


def test_approving_the_revision_after_a_later_approved_version_landed_is_stale() -> None:
    """A revision proposal a later approval superseded is stale, so nothing is activated."""
    revisions = _store(versions=(_plan(1), _proposed(), _plan(3)))
    revisions.active = (PLAN, 3)

    with pytest.raises(ConflictFailure) as refused:
        _approve(revisions, plan_version=2)

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert revisions.plans[PLAN] == [_plan(1), _proposed(), _plan(3)]
    assert revisions.plans[PLAN][1].approval_state is PlanApprovalState.PROPOSED
    assert revisions.active == (PLAN, 3)
    assert revisions.attempts == []
    assert revisions.writes == []


def test_a_change_without_a_reason_is_refused() -> None:
    """A revision that states no reason is refused before anything is read or written."""
    revisions = _store()

    with pytest.raises(ValueError):
        PlanRevisionRequest(
            replay_key=REPLAY_KEY,
            plan_id=PLAN,
            base_version=1,
            revised=_proposed(),
            reason="   ",
        )

    assert revisions.calls == []
    assert revisions.writes == []


def test_a_diff_whose_minutes_do_not_add_up_is_refused() -> None:
    """A diff whose per-week totals disagree with its change list is refused, not shown."""
    with pytest.raises(ValueError) as refused:
        PlanRevisionDiff(
            base_version=1,
            revised_version=2,
            changes=(
                PlanActivityChange(
                    kind=ActivityChangeKind.ADDED,
                    activity_id=ACTIVITY_REVIEW,
                    title="Review the design",
                    to_week=1,
                    to_minutes=30,
                    reason=REASON,
                ),
            ),
            before_minutes=(105, 90),
            after_minutes=(105, 90),
        )

    assert "minutes" in str(refused.value)


def test_a_stale_base_is_refused() -> None:
    """A revision of a version that is no longer current answers `STALE_VERSION` and writes none."""
    revisions = _store(versions=(_plan(1), _plan(2)))

    with pytest.raises(ConflictFailure) as refused:
        _propose(revisions, _proposed())

    assert refused.value.code is ErrorCode.STALE_VERSION
    assert revisions.plans[PLAN] == [_plan(1), _plan(2)]
    assert revisions.active == (PLAN, 1)
    assert revisions.attempts == []
    assert revisions.writes == []


def test_a_base_that_is_not_approved_is_refused() -> None:
    """A revision of a draft answers `POLICY_REJECTED` and writes nothing."""
    draft = _plan(1, state=PlanApprovalState.PROPOSED)
    revisions = _store(versions=(draft,), active=None)

    with pytest.raises(PermissionFailure) as refused:
        _propose(revisions, _proposed())

    assert refused.value.code is ErrorCode.POLICY_REJECTED
    assert revisions.plans[PLAN] == [draft]
    assert revisions.active is None
    assert revisions.attempts == []
    assert revisions.writes == []


def test_a_revision_that_changes_nothing_is_refused() -> None:
    """A proposal identical to its base is refused rather than written as a new version."""
    base = _plan()
    revisions = _store()
    unchanged = _plan(2, state=PlanApprovalState.PROPOSED)

    with pytest.raises(ContractValidationError) as direct:
        diff_plan_versions(base, unchanged, reason=REASON)
    with pytest.raises(ContractValidationError) as through_operation:
        _propose(revisions, unchanged)

    assert direct.value.code is ErrorCode.INVALID_DOCUMENT
    assert through_operation.value.code is ErrorCode.INVALID_DOCUMENT
    assert "revision" in str(direct.value)
    assert revisions.plans[PLAN] == [base]
    assert revisions.writes == []


def test_a_replayed_key_returns_the_stored_receipt_and_writes_no_second_version() -> None:
    """Repeating one request under its own key answers the stored receipt and writes nothing."""
    revisions = _store()

    first = _propose(revisions, _proposed())
    second = _propose(revisions, _proposed())

    assert second.replayed is True
    assert second.receipt == first.receipt
    assert second.plan == first.plan
    assert second.diff == first.diff
    assert revisions.writes == ["plan_version", "receipt"]
    assert revisions.plans[PLAN] == [_plan(), _proposed()]
    # The replay returns from the stored receipt, so the commit path runs exactly once.
    assert revisions.calls.count("commit_revision") == 1
