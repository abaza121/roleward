"""I2.04: activating the plan draft a learner reviewed, under the versions it pinned.

`approve_plan` is the only path from a generated draft to the plan a journey works through. Each
test below pins one clause of its contract, and the name states the behaviour rather than the
function it calls.

**Draft to active only.** A `PROPOSED` version becomes `APPROVED` at the next record version and the
draft stays readable as history. A version that is already approved cannot be approved again, and a
draft a newer version has superseded cannot be activated at all: both are typed refusals that write
nothing and leave the active plan where it was (PRD US-09; IDD §7.2).

**The expected versions are checked inside the commit.** The approval carries the pin of the exact
draft it names — `PlanVersion.input_versions` — and only the commit path compares it with what
storage holds. A review or a revision that lands after the learner read the draft therefore fails
the commit with `STALE_VERSION` naming both versions, instead of activating a plan nobody reviewed
(T10; Engine Spec §4.2). The recording store below proves where the check ran: the operation issues
a read of the named version and then one commit, and every refusal reports no write attempt at all.

**The pointer moves with the status.** The journey's `active_plan_id` and `active_plan_version` are
written in the same transaction as the approved version, and a failure injected between the two
writes leaves both untouched (IDD §7.2 "latest approved version stays active").

**Approval is the gate for later work.** `require_approved_version` refuses a draft, so lesson,
notebook and activity work can only pin an approved version; approval itself reads its own result
back through that guard, so a receipt naming anything else cannot be returned as an approval.

**T14's "no invalid activation".** A plan that failed generation has no record to approve, an
unknown version is `NOT_FOUND`, and an incomplete plan is only approved when the learner
explicitly acknowledges the uncovered essential objectives IDD §7.2 requires them to see.

Everything here is synthetic and offline. The store double implements the port's documented rules in
memory — including the replay lookup, the expectation checks and a working copy that is only
published when the whole commit succeeds — because the SQLite implementation of
`PlanApprovalStore` belongs to the card that mounts the operation (X.10). No test reads a clock,
calls a model or touches another process's database.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

import pytest

from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, PlanId, RunId
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
    ScheduleValidation,
    UncoveredObjective,
    validate_schedule,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import ConflictFailure as StaleVersionFailure
from roleward.engine.ports.store import InvalidDocumentFailure
from roleward.engine.runtime import operation_registry
from roleward.engine.runtime.errors import ConflictFailure, NotFoundFailure, PermissionFailure
from roleward.engine.runtime.planning import (
    APPROVE_PLAN_OPERATION,
    CommittedPlanApproval,
    PlanApproval,
    PlanApprovalCommit,
    PlanApprovalRequest,
    PlanApprovalStore,
    approve_plan,
    require_approved_version,
)

#: The synthetic principal every approval in this module belongs to.
OWNER: Final[str] = "owner:approval"

#: The synthetic journey whose active plan moves, and one the caller cannot see.
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000301"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-000000000302"

#: The plans this module reviews: one owned by the journey above, one it cannot read.
PLAN: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-000000000303"
OTHER_PLAN: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-000000000304"

#: Two objectives of the plan: one essential, one the plan may leave uncovered.
OBJECTIVE_ESSENTIAL: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_OPTIONAL: Final[ObjectiveId] = "objective:distributed-coordination"

#: The two scheduled activities, so the plan has a real week shape to activate unchanged.
ACTIVITY_ONE: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000305"
ACTIVITY_TWO: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-000000000306"

#: Two approval attempts, each a caller-chosen replay key in the transport grammar.
REPLAY_KEY: Final[str] = "approval-request-0001"
OTHER_REPLAY_KEY: Final[str] = "approval-request-0002"

#: Two operation runs, written literally so no fixture mints one.
RUN_ONE: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000307"
RUN_TWO: Final[RunId] = "run:0190f3a0-0000-7000-8000-000000000308"

#: Literal instants; no test reads the wall clock.
START: Final[datetime] = datetime(2026, 12, 5, 0, 0, 0, tzinfo=UTC)
FINISHED: Final[datetime] = START + timedelta(seconds=1)

#: The pin the draft records: two reviewed analysis versions, one catalogue and one constraint set.
PIN: Final[tuple[PlanInputVersion, ...]] = (
    PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),
    PlanInputVersion(kind=PlanInputKind.ONTOLOGY, version=1),
    PlanInputVersion(kind=PlanInputKind.CONSTRAINTS, version=1),
)

#: The versions current in storage when the draft was generated.
CURRENT_INPUTS: Final[Mapping[PlanInputKind, int]] = {
    PlanInputKind.EVIDENCE: 2,
    PlanInputKind.ONTOLOGY: 1,
    PlanInputKind.CONSTRAINTS: 1,
}

#: The three writes one successful activation performs, in commit order.
APPROVAL_WRITES: Final[tuple[str, ...]] = ("plan_version", "journey_pointer", "receipt")


class _Rollback(Exception):
    """Stand-in for a failure injected inside the commit after its first write.

    It derives from `Exception` rather than from a typed engine failure, so the test cannot mistake
    an injected rollback for a domain refusal the operation is expected to translate.
    """


def _activity(identifier: ActivityId, objective: ObjectiveId, minutes: int) -> Activity:
    """Build one scheduled activity of the synthetic plan.

    Args:
        identifier: `activity:<uuid7>` identifier of the activity.
        objective: The plan objective it advances.
        minutes: Exact estimated effort.

    Returns:
        The activity, with the synthetic deliverable and rationale every approval test reuses.
    """
    return Activity(
        id=identifier,
        title="Write the replay-safe endpoint",
        activity_type="project",
        objective_ids=(objective,),
        minutes=minutes,
        deliverable="A handler that answers a repeated request without a second write.",
        rationale="Idempotency is the largest documented gap in the reviewed analysis.",
    )


def _plan(
    version: int = 1,
    *,
    state: PlanApprovalState = PlanApprovalState.PROPOSED,
    uncovered: Sequence[UncoveredObjective] = (),
    pin: Sequence[PlanInputVersion] = PIN,
) -> PlanVersion:
    """Build one version of the synthetic plan.

    Args:
        version: Record version of this plan version.
        state: Approval state the version carries.
        uncovered: Objectives the plan declares uncovered, each with a reason.
        pin: Frozen input versions the plan records.

    Returns:
        A two-week plan in the shape generation commits: explicit capacities, two activities and the
        declared omissions the learner is shown.
    """
    return PlanVersion(
        id=PLAN,
        version=version,
        approval_state=state,
        input_versions=tuple(pin),
        objective_ids=(OBJECTIVE_ESSENTIAL, OBJECTIVE_OPTIONAL),
        weeks=(
            PlanWeek(week=1, activities=(_activity(ACTIVITY_ONE, OBJECTIVE_ESSENTIAL, 60),)),
            PlanWeek(week=2, activities=(_activity(ACTIVITY_TWO, OBJECTIVE_OPTIONAL, 90),)),
        ),
        week_capacity_minutes=(600, 600),
        total_cap_minutes=1200,
        uncovered_objectives=tuple(uncovered),
    )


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


class _RecordingApprovals:
    """An in-memory `PlanApprovalStore` that records every read, check and write.

    It implements the port's documented contract rather than the operation's expectations: the
    expected-version checks run inside `commit_approval`, the writes land on a working copy that is
    published only when the whole commit succeeds, and a replay returns the stored receipt without
    touching the plan or the pointer. That is what makes "the refusal writes nothing" and "the
    pointer moves with the status" observable here while X.10 owns the SQLite implementation.

    Attributes:
        journey: The one journey this store holds plans and pointers for.
        plans: Committed plan versions per identifier, oldest first; the last one is current.
        objectives: The objective records this scope holds, by canonical identifier.
        active: The journey's active pointer as `(plan_id, version)`, or `None` before approval.
        current_inputs: The version current in storage for each frozen input kind.
        receipts: Stored approvals keyed by owner, journey, operation and replay key.
        reads: Exact plan versions the store was asked for, in read order.
        calls: Port methods the operation called, in call order.
        scopes: The `(method, scope)` pair of every port call, in call order, so a test can prove
            the operation handed over the scope the caller was authorised for and not a wider one.
        attempts: Writes the commit started, in order, including ones it then rolled back.
        writes: Writes the commit published, in order.
        commits: How many commits were attempted, including refused ones.
        change_after_read: One-shot change applied after the next `stored_plan` read, standing in
            for a revision or a review that lands between the operation's read and its commit.
        fail_at: A write name the commit raises `_Rollback` before, or `None` to commit every write.
    """

    def __init__(
        self,
        *,
        plans: Mapping[PlanId, Sequence[PlanVersion]],
        objectives: Mapping[ObjectiveId, LearningObjective],
        active: tuple[PlanId, int] | None = None,
        current_inputs: Mapping[PlanInputKind, int] = CURRENT_INPUTS,
    ) -> None:
        """Seed the store with one scope's plans, objectives and input versions.

        Args:
            plans: Committed versions per plan identifier, oldest first.
            objectives: Objective records the scope holds.
            active: Journey pointer before any approval, or `None`.
            current_inputs: Version current in storage for each frozen input kind.
        """
        self.journey: str = JOURNEY
        self.plans: dict[PlanId, list[PlanVersion]] = {
            plan_id: list(versions) for plan_id, versions in plans.items()
        }
        self.objectives: dict[ObjectiveId, LearningObjective] = dict(objectives)
        self.active: tuple[PlanId, int] | None = active
        self.current_inputs: dict[PlanInputKind, int] = dict(current_inputs)
        self.receipts: dict[tuple[str, str | None, str, str], CommittedPlanApproval] = {}
        self.reads: list[tuple[PlanId, int]] = []
        self.calls: list[str] = []
        self.scopes: list[tuple[str, Scope]] = []
        self.attempts: list[str] = []
        self.writes: list[str] = []
        self.commits: int = 0
        self.change_after_read: Callable[[], None] | None = None
        self.fail_at: str | None = None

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
        self.calls.append("stored_approval")
        self.scopes.append(("stored_approval", scope))
        self._require_scope(scope)
        return self.receipts.get((scope.owner_id, scope.journey_id, operation, replay_key))

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: int) -> PlanVersion:
        """Read one exact plan version, applying the scheduled concurrent change afterwards.

        Args:
            scope: Owner and journey the plan belongs to.
            plan_id: Plan identifier to read.
            version: Exact version requested.

        Returns:
            The stored plan version.

        Raises:
            NotFoundFailure: If the identifier or version is not visible in this scope.
            InvalidDocumentFailure: If the stored payload's own version disagrees with the row.
        """
        self.calls.append("stored_plan")
        self.scopes.append(("stored_plan", scope))
        self._require_scope(scope)
        self.reads.append((plan_id, version))
        versions = self.plans.get(plan_id)
        if versions is None or not 1 <= version <= len(versions):
            raise NotFoundFailure()
        plan = versions[version - 1]
        if plan.version != version:
            raise InvalidDocumentFailure(
                "the stored plan payload disagrees with the version it is filed under",
                record_id=plan_id,
                field="version",
            )
        pending, self.change_after_read = self.change_after_read, None
        if pending is not None:
            pending()
        return plan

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
        self.calls.append("stored_objectives")
        self.scopes.append(("stored_objectives", scope))
        self._require_scope(scope)
        return {
            identifier: self.objectives[identifier]
            for identifier in objective_ids
            if identifier in self.objectives
        }

    def commit_approval(self, scope: Scope, request: PlanApprovalCommit) -> CommittedPlanApproval:
        """Activate one plan version through the port's documented checks and one atomic write.

        Args:
            scope: Owner and journey the plan and the pointer belong to.
            request: Approved version, expectations and run provenance.

        Returns:
            The committed receipt, or the stored one when this key already committed.

        Raises:
            NotFoundFailure: If the plan is not visible in this scope.
            ConflictFailure: If the plan version or a pinned input is no longer current.
            PermissionFailure: If the current version is no longer a draft.
            _Rollback: When the test injected a failure at this write.
        """
        self.calls.append("commit_approval")
        self.scopes.append(("commit_approval", scope))
        self.commits += 1
        self._require_scope(scope)
        journey_id = scope.journey_id
        if journey_id is None:
            raise NotFoundFailure()
        key = (scope.owner_id, journey_id, request.operation, request.replay_key)
        replayed = self.receipts.get(key)
        if replayed is not None:
            return replayed
        versions = self.plans.get(request.plan.id)
        if versions is None:
            raise NotFoundFailure()
        current = versions[-1]
        if current.version != request.expected_plan_version:
            raise StaleVersionFailure(
                expected_version=request.expected_plan_version, actual_version=current.version
            )
        if current.approval_state is not PlanApprovalState.PROPOSED:
            raise PermissionFailure(
                ErrorCode.POLICY_REJECTED,
                "the stored plan version is not a draft; the active plan is unchanged.",
                details={"record_id": current.id, "field": "approval_state"},
            )
        for expected in request.expected_inputs:
            actual = self.current_inputs.get(expected.kind)
            if actual != expected.version:
                raise StaleVersionFailure(
                    expected_version=expected.version,
                    actual_version=0 if actual is None else actual,
                )
        # The working copy is what makes the commit atomic: nothing here is visible through the
        # port's reads until the whole change succeeds.
        working = {plan_id: list(items) for plan_id, items in self.plans.items()}
        working[request.plan.id].append(request.plan)
        receipt = CommittedPlanApproval(
            run_id=request.run_id,
            journey_id=journey_id,
            plan_id=request.plan.id,
            plan_version=request.plan.version,
            previous_version=request.expected_plan_version,
            acknowledge_uncovered=request.acknowledge_uncovered,
        )
        self.attempts.append("plan_version")
        if self.fail_at == "plan_version":
            raise _Rollback()
        self.attempts.append("journey_pointer")
        if self.fail_at == "journey_pointer":
            raise _Rollback()
        self.attempts.append("receipt")
        self.plans = working
        self.active = (request.plan.id, request.plan.version)
        self.receipts[key] = receipt
        self.writes.extend(APPROVAL_WRITES)
        return receipt

    def _require_scope(self, scope: Scope) -> None:
        """Refuse a scope that does not name this store's owner and journey.

        Args:
            scope: Authorisation value the caller supplied.

        Raises:
            NotFoundFailure: If the owner or journey is another one, which is the same failure an
                unknown identifier raises (D-06).
        """
        if scope.owner_id != OWNER or scope.journey_id != self.journey:
            raise NotFoundFailure()


def _scope(journey: str = JOURNEY) -> Scope:
    """Return the journey-scoped authorisation value these approvals run under.

    Args:
        journey: Journey the caller is authorised for.

    Returns:
        An owner and journey scope matching the recording store.
    """
    return Scope(owner_id=OWNER, journey_id=journey)


def _store(
    *,
    plans: Mapping[PlanId, Sequence[PlanVersion]] | None = None,
    objectives: Mapping[ObjectiveId, LearningObjective] | None = None,
    active: tuple[PlanId, int] | None = None,
    current_inputs: Mapping[PlanInputKind, int] = CURRENT_INPUTS,
) -> _RecordingApprovals:
    """Build the recording store around the one draft plan this module reviews.

    Args:
        plans: Plan versions per identifier; a fresh draft when omitted.
        objectives: Objective records; one essential and one optional objective when omitted.
        active: Journey pointer before approval, or `None`.
        current_inputs: Input versions current in storage.

    Returns:
        The store, seeded so an approval of the draft is valid.
    """
    return _RecordingApprovals(
        plans={PLAN: (_plan(),)} if plans is None else plans,
        objectives=(
            {
                OBJECTIVE_ESSENTIAL: _objective(OBJECTIVE_ESSENTIAL, essential=True),
                OBJECTIVE_OPTIONAL: _objective(OBJECTIVE_OPTIONAL, essential=False),
            }
            if objectives is None
            else objectives
        ),
        active=active,
        current_inputs=current_inputs,
    )


def _approve(
    approvals: PlanApprovalStore,
    *,
    plan_id: PlanId = PLAN,
    plan_version: int = 1,
    replay_key: str = REPLAY_KEY,
    run_id: RunId = RUN_ONE,
    acknowledge_uncovered: bool = False,
    scope: Scope | None = None,
) -> PlanApproval:
    """Call the operation with the fixed clock and provenance this module stores.

    Args:
        approvals: Store the operation reads and commits through.
        plan_id: Plan being approved.
        plan_version: Exact draft version the learner reviewed.
        replay_key: Caller-supplied replay key.
        run_id: Operation run the receipt records.
        acknowledge_uncovered: Whether the learner acknowledged the plan's omissions.
        scope: Authorisation value; the synthetic journey's scope when omitted.

    Returns:
        The approval result.
    """
    return approve_plan(
        _scope() if scope is None else scope,
        PlanApprovalRequest(
            plan_id=plan_id,
            plan_version=plan_version,
            acknowledge_uncovered=acknowledge_uncovered,
        ),
        approvals=approvals,
        idempotency_key=replay_key,
        run_id=run_id,
        started_at=START,
        finished_at=FINISHED,
    )


def _essential_ids() -> tuple[ObjectiveId, ...]:
    """Return the objective identifiers the synthetic plan must cover.

    Returns:
        The one essential objective, which is what `validate_schedule` checks completeness against.
    """
    return (OBJECTIVE_ESSENTIAL,)


def _schedule(plan: PlanVersion) -> ScheduleValidation:
    """Validate one plan version against the frozen essential objective set.

    Args:
        plan: Plan version to validate.

    Returns:
        The deterministic capacity, dependency and coverage verdict.
    """
    return validate_schedule(plan, essential_objective_ids=_essential_ids())


def test_approval_activates_the_reviewed_draft_and_points_the_journey_at_it() -> None:
    """One approval writes the next version, moves the pointer and returns the stored version."""
    approvals = _store()

    approved = _approve(approvals)

    assert approved.replayed is False
    assert approved.plan.approval_state is PlanApprovalState.APPROVED
    assert approved.plan.version == 2
    assert approved.receipt == CommittedPlanApproval(
        run_id=RUN_ONE,
        journey_id=JOURNEY,
        plan_id=PLAN,
        plan_version=2,
        previous_version=1,
        acknowledge_uncovered=False,
    )
    assert approvals.active == (PLAN, 2)
    assert approvals.attempts == ["plan_version", "journey_pointer", "receipt"]
    assert approvals.writes == ["plan_version", "journey_pointer", "receipt"]
    # The commit is followed by one read of the version its receipt names.
    assert approvals.calls == [
        "stored_approval",
        "stored_plan",
        "commit_approval",
        "stored_plan",
    ]
    assert approvals.plans[PLAN] == [_plan(), approved.plan]


def test_the_draft_stays_readable_as_the_history_the_approval_superseded() -> None:
    """Approval adds one version and leaves every earlier version exactly as it was."""
    approvals = _store()
    draft = _plan()

    approved = _approve(approvals)

    stored = approvals.plans[PLAN]
    assert stored[0] == draft
    assert stored[0].approval_state is PlanApprovalState.PROPOSED
    assert len(stored) == 2
    draft_document = stored[0].model_dump(mode="json")
    approved_document = stored[1].model_dump(mode="json")
    assert approved_document["approval_state"] == "approved"
    # Activation changes the state and the version and nothing else about the plan.
    for field in ("approval_state", "version"):
        draft_document.pop(field)
        approved_document.pop(field)
    assert approved_document == draft_document
    assert approved.plan == stored[1]


def test_the_commit_writes_only_the_plan_version_the_pointer_and_the_receipt() -> None:
    """No record beside the plan version is versioned, and no second plan appears."""
    approvals = _store()
    objectives = dict(approvals.objectives)

    _approve(approvals)

    assert tuple(approvals.plans) == (PLAN,)
    assert approvals.objectives == objectives
    assert approvals.attempts == ["plan_version", "journey_pointer", "receipt"]


def test_the_approved_version_keeps_the_schedule_the_draft_was_validated_against() -> None:
    """Activation changes neither weeks, minutes, capacities nor the coverage verdict."""
    approvals = _store()
    draft = _plan()

    approved = _approve(approvals)

    assert approved.plan.weeks == draft.weeks
    assert approved.plan.week_capacity_minutes == draft.week_capacity_minutes
    assert approved.plan.total_cap_minutes == draft.total_cap_minutes
    assert approved.plan.objective_ids == draft.objective_ids
    assert approved.plan.input_versions == draft.input_versions
    assert _schedule(approved.plan) == _schedule(draft)


def test_an_already_approved_version_cannot_be_approved_again() -> None:
    """Approving the approved version is a policy refusal that writes nothing."""
    approvals = _store()
    _approve(approvals)
    before = list(approvals.plans[PLAN])

    with pytest.raises(PermissionFailure) as refusal:
        _approve(approvals, plan_version=2, replay_key=OTHER_REPLAY_KEY, run_id=RUN_TWO)

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert refusal.value.details["field"] == "approval_state"
    assert approvals.active == (PLAN, 2)
    assert approvals.plans[PLAN] == before
    assert approvals.commits == 1
    assert approvals.writes == list(APPROVAL_WRITES)


def test_a_superseded_draft_cannot_be_activated() -> None:
    """An older draft is refused once a newer version exists, however current it once was."""
    approvals = _store(plans={PLAN: (_plan(), _plan(version=2))})

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals)

    assert refusal.value.code is ErrorCode.STALE_VERSION
    assert refusal.value.details == {"expected_version": 1, "actual_version": 2}
    assert approvals.active is None
    assert approvals.plans[PLAN] == [_plan(), _plan(version=2)]
    assert approvals.attempts == []
    assert approvals.writes == []
    assert approvals.commits == 1
    # The operation read the version the learner named, never the current one.
    assert approvals.reads == [(PLAN, 1)]


def test_a_draft_superseded_by_an_active_version_cannot_be_approved_back_into_place() -> None:
    """After a newer version is active, the older draft stays history and never returns."""
    approvals = _store(plans={PLAN: (_plan(), _plan(version=2))})
    active = _approve(approvals, plan_version=2)

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals, replay_key=OTHER_REPLAY_KEY, run_id=RUN_TWO)

    assert active.receipt.plan_version == 3
    assert approvals.active == (PLAN, 3)
    assert refusal.value.details == {"expected_version": 1, "actual_version": 3}
    assert approvals.plans[PLAN][0].approval_state is PlanApprovalState.PROPOSED
    assert approvals.writes == list(APPROVAL_WRITES)
    assert approvals.commits == 2


def test_the_expected_input_versions_are_checked_inside_the_commit() -> None:
    """A review landing after generation makes the commit refuse, not the operation's read."""
    approvals = _store()
    approvals.current_inputs[PlanInputKind.EVIDENCE] = 3

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals)

    assert refusal.value.code is ErrorCode.STALE_VERSION
    assert refusal.value.details == {"expected_version": 2, "actual_version": 3}
    # The check ran in the commit: the operation read the named version and then committed, and no
    # read of the current input versions exists for it to have decided earlier.
    assert approvals.calls == ["stored_approval", "stored_plan", "commit_approval"]
    assert approvals.commits == 1
    assert approvals.attempts == []
    assert approvals.writes == []
    assert approvals.active is None
    assert approvals.plans[PLAN] == [_plan()]


def test_the_approval_keeps_the_journey_scope_it_was_authorised_for() -> None:
    """Where the journey contract is read is the store's rule; the call scope is never wider."""
    approvals = _store()

    approved = _approve(approvals)

    # The journey's contract record is committed owner-scoped by the journey route, but the
    # operation hands every port call the journey-scoped authorisation it was given. Resolving the
    # record through the owner scope is therefore the adapter's read (F-GOLDEN-01, F-GOLDEN-09) and
    # never a wider scope substituted at the operation, which would move the pointer and the plan
    # outside the journey the caller was authorised for.
    assert approvals.scopes == [
        ("stored_approval", _scope()),
        ("stored_plan", _scope()),
        ("commit_approval", _scope()),
        ("stored_plan", _scope()),
    ]
    assert approved.receipt.journey_id == JOURNEY


def test_a_revision_that_lands_after_the_read_fails_the_commit() -> None:
    """A newer version committed between the read and the write is refused, never overwritten."""
    approvals = _store()

    def revise() -> None:
        """Commit a newer draft version, as a revision would between read and commit."""
        approvals.plans[PLAN].append(_plan(version=2))

    approvals.change_after_read = revise

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals)

    assert refusal.value.details == {"expected_version": 1, "actual_version": 2}
    assert approvals.writes == []
    assert approvals.active is None
    assert len(approvals.plans[PLAN]) == 2
    assert approvals.plans[PLAN][0].approval_state is PlanApprovalState.PROPOSED
    # The failed commit was not repaired by re-reading: one read, one commit, one refusal.
    assert approvals.reads == [(PLAN, 1)]
    assert approvals.calls == ["stored_approval", "stored_plan", "commit_approval"]


def test_a_stale_approval_names_both_versions_and_asks_the_caller_to_re_read() -> None:
    """The refusal carries the two versions, is retryable and reports no write at all."""
    approvals = _store()
    approvals.current_inputs[PlanInputKind.ONTOLOGY] = 2

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals)

    error = refusal.value
    assert error.code is ErrorCode.STALE_VERSION
    assert error.details == {"expected_version": 1, "actual_version": 2}
    assert error.retryable is True
    assert approvals.attempts == []
    assert approvals.writes == []


def test_a_stale_revision_leaves_the_active_plan_and_its_history_in_place() -> None:
    """A corrected mapping refuses the pending revision and keeps the active version active."""
    active = _plan(state=PlanApprovalState.APPROVED)
    revision = _plan(version=2)
    approvals = _store(plans={PLAN: (active, revision)}, active=(PLAN, 1))
    approvals.current_inputs[PlanInputKind.CONSTRAINTS] = 2

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals, plan_version=2)

    assert refusal.value.details == {"expected_version": 1, "actual_version": 2}
    assert approvals.active == (PLAN, 1)
    assert approvals.plans[PLAN] == [active, revision]
    assert approvals.writes == []
    assert require_approved_version(approvals.plans[PLAN][0]) == active


def test_a_replay_returns_the_first_receipt_and_writes_nothing() -> None:
    """A repeated decision under one key returns the stored receipt and mints no second version."""
    approvals = _store()
    first = _approve(approvals)
    writes = list(approvals.writes)
    calls = list(approvals.calls)

    replay = _approve(approvals, run_id=RUN_TWO)

    assert replay.replayed is True
    assert replay.receipt == first.receipt
    assert replay.plan == first.plan
    assert approvals.writes == writes
    assert approvals.commits == 1
    assert approvals.active == (PLAN, 2)
    assert len(approvals.plans[PLAN]) == 2
    # A replay is answered by the receipt lookup alone; it neither re-reads nor re-commits.
    assert approvals.calls[len(calls) :] == ["stored_approval", "stored_plan"]


def test_a_key_reused_for_a_different_decision_is_an_idempotency_conflict() -> None:
    """A replay key names one decision: another plan or acknowledgement is not a replay."""
    approvals = _store()
    _approve(approvals)

    with pytest.raises(ConflictFailure) as other_plan:
        _approve(approvals, plan_version=2)
    with pytest.raises(ConflictFailure) as other_decision:
        _approve(approvals, acknowledge_uncovered=True)

    assert other_plan.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert other_decision.value.code is ErrorCode.IDEMPOTENCY_CONFLICT
    assert other_plan.value.details == {"operation": APPROVE_PLAN_OPERATION}
    assert approvals.commits == 1
    assert approvals.writes == list(APPROVAL_WRITES)
    assert approvals.active == (PLAN, 2)


def test_a_replay_returns_the_first_receipt_even_after_the_inputs_moved_on() -> None:
    """Idempotency outranks staleness: the stored decision is returned, not re-evaluated."""
    approvals = _store()
    first = _approve(approvals)
    approvals.current_inputs[PlanInputKind.EVIDENCE] = 9

    replay = _approve(approvals, run_id=RUN_TWO)

    assert replay.replayed is True
    assert replay.receipt == first.receipt
    assert approvals.writes == list(APPROVAL_WRITES)


def test_a_different_key_does_not_replay_an_existing_approval() -> None:
    """A second key with the same review is checked afresh and refused as stale."""
    approvals = _store()
    _approve(approvals)

    with pytest.raises(ConflictFailure) as refusal:
        _approve(approvals, replay_key=OTHER_REPLAY_KEY, run_id=RUN_TWO)

    assert refusal.value.details == {"expected_version": 1, "actual_version": 2}
    assert approvals.commits == 2
    assert approvals.writes == list(APPROVAL_WRITES)


def test_a_failure_between_the_two_writes_rolls_both_back() -> None:
    """The plan version and the pointer are one change: neither survives a failed commit."""
    approvals = _store()
    approvals.fail_at = "journey_pointer"

    with pytest.raises(_Rollback):
        _approve(approvals)

    assert approvals.attempts == ["plan_version", "journey_pointer"]
    assert approvals.writes == []
    assert approvals.active is None
    assert approvals.plans[PLAN] == [_plan()]
    assert approvals.receipts == {}


def test_an_unknown_plan_is_refused_as_not_found_and_writes_nothing() -> None:
    """A plan that failed generation has no record, exactly like an unknown identifier."""
    approvals = _store()

    with pytest.raises(NotFoundFailure):
        _approve(approvals, plan_id=OTHER_PLAN)

    assert approvals.writes == []
    assert approvals.active is None
    assert approvals.commits == 0


def test_a_plan_of_another_journey_is_refused_exactly_like_an_unknown_one() -> None:
    """A foreign scope cannot prove the plan exists: the same failure, with nothing written."""
    approvals = _store()
    refusals: list[NotFoundFailure] = []
    for plan_id, scope in (
        (OTHER_PLAN, None),
        (PLAN, _scope(OTHER_JOURNEY)),
    ):
        with pytest.raises(NotFoundFailure) as refusal:
            _approve(approvals, plan_id=plan_id, scope=scope)
        refusals.append(refusal.value)
    unknown, foreign = refusals

    assert (unknown.code, unknown.message, dict(unknown.details)) == (
        foreign.code,
        foreign.message,
        dict(foreign.details),
    )
    assert approvals.writes == []
    assert approvals.active is None


def test_an_unknown_plan_version_is_refused_as_not_found() -> None:
    """A version the plan never reached cannot be approved, and nothing is written."""
    approvals = _store()

    with pytest.raises(NotFoundFailure):
        _approve(approvals, plan_version=5)

    assert approvals.writes == []
    assert approvals.commits == 0


def test_an_incomplete_plan_needs_the_learner_to_acknowledge_its_omissions() -> None:
    """An uncovered essential objective is a policy refusal until the learner accepts it."""
    uncovered = (
        UncoveredObjective(
            objective_id=OBJECTIVE_ESSENTIAL,
            reason="No eligible week had room for the idempotency project.",
        ),
    )
    approvals = _store(plans={PLAN: (_plan(uncovered=uncovered),)})

    with pytest.raises(PermissionFailure) as refusal:
        _approve(approvals)

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert refusal.value.details["field"] == "uncovered_objectives"
    assert approvals.calls == [
        "stored_approval",
        "stored_plan",
        "stored_objectives",
    ]
    assert approvals.writes == []
    assert approvals.active is None

    acknowledged = _approve(approvals, acknowledge_uncovered=True)

    assert acknowledged.plan.approval_state is PlanApprovalState.APPROVED
    assert approvals.active == (PLAN, 2)


def test_a_plan_that_omits_only_a_helpful_objective_needs_no_acknowledgement() -> None:
    """An omission the learner is shown without an essential objective is approved as it stands."""
    uncovered = (
        UncoveredObjective(
            objective_id=OBJECTIVE_OPTIONAL,
            reason="The distributed-coordination reading was deferred to a later revision.",
        ),
    )
    approvals = _store(plans={PLAN: (_plan(uncovered=uncovered),)})

    approved = _approve(approvals)

    assert approved.plan.approval_state is PlanApprovalState.APPROVED
    assert approvals.calls == [
        "stored_approval",
        "stored_plan",
        "stored_objectives",
        "commit_approval",
        "stored_plan",
    ]
    assert approvals.active == (PLAN, 2)


def test_a_plan_that_declares_an_objective_storage_lacks_is_refused() -> None:
    """Approval never guesses whether an unreadable omission is essential."""
    approvals = _store(
        plans={
            PLAN: (
                _plan(
                    uncovered=(
                        UncoveredObjective(
                            objective_id=OBJECTIVE_ESSENTIAL,
                            reason="The prerequisite was unavailable.",
                        ),
                    )
                ),
            )
        },
        objectives={OBJECTIVE_OPTIONAL: _objective(OBJECTIVE_OPTIONAL, essential=False)},
    )

    with pytest.raises(InvalidDocumentFailure) as refusal:
        _approve(approvals)

    assert refusal.value.details["record_id"] == OBJECTIVE_ESSENTIAL
    assert approvals.commits == 0
    assert approvals.writes == []
    assert approvals.active is None


def test_a_plan_cannot_list_an_omission_it_does_not_target() -> None:
    """An uncovered objective outside the plan's target set is refused, not looked up."""
    approvals = _store(
        plans={
            PLAN: (
                _plan(
                    uncovered=(
                        UncoveredObjective(
                            objective_id="objective:not-a-target",
                            reason="This objective is not part of the plan.",
                        ),
                    )
                ),
            )
        },
    )

    with pytest.raises(InvalidDocumentFailure) as refusal:
        _approve(approvals)

    assert refusal.value.details["field"] == "uncovered_objectives"
    assert approvals.commits == 0
    assert approvals.active is None


def test_a_draft_cannot_be_pinned_by_lesson_or_notebook_work() -> None:
    """The guard later operations use refuses a draft and returns an approved version."""
    approvals = _store()
    draft = _plan()

    with pytest.raises(PermissionFailure) as refusal:
        require_approved_version(draft)

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert refusal.value.details["field"] == "approval_state"

    approved = _approve(approvals)

    assert require_approved_version(approved.plan) == approved.plan
    assert approvals.plans[PLAN][0] == draft


def test_a_receipt_naming_a_draft_is_not_returned_as_an_approval() -> None:
    """A stored receipt that points at a draft is refused rather than reported as an activation."""
    approvals = _store(plans={PLAN: (_plan(), _plan(version=2))})
    key = (OWNER, JOURNEY, APPROVE_PLAN_OPERATION, REPLAY_KEY)
    approvals.receipts[key] = CommittedPlanApproval(
        run_id=RUN_ONE,
        journey_id=JOURNEY,
        plan_id=PLAN,
        plan_version=2,
        previous_version=1,
        acknowledge_uncovered=False,
    )

    with pytest.raises(PermissionFailure) as refusal:
        _approve(approvals)

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert approvals.reads == [(PLAN, 2)]
    assert approvals.writes == []


def test_a_result_that_is_not_the_activation_its_receipt_names_is_refused() -> None:
    """The result value refuses a draft and a plan version its receipt does not name."""
    receipt = CommittedPlanApproval(
        run_id=RUN_ONE,
        journey_id=JOURNEY,
        plan_id=PLAN,
        plan_version=2,
        previous_version=1,
        acknowledge_uncovered=False,
    )

    with pytest.raises(ValueError, match="approved plan version and nothing else"):
        PlanApproval(plan=_plan(), receipt=receipt, replayed=False)
    with pytest.raises(ValueError, match="receipt activated"):
        PlanApproval(
            plan=_plan(version=3, state=PlanApprovalState.APPROVED),
            receipt=receipt,
            replayed=False,
        )
    replayed = PlanApproval(
        plan=_plan(version=2, state=PlanApprovalState.APPROVED),
        receipt=receipt,
        replayed=True,
    )
    assert replayed.replayed is True


def test_a_request_without_a_plan_version_is_refused_before_any_read() -> None:
    """A caller defect is a `ValueError` and never a learner-visible failure."""
    with pytest.raises(ValueError, match="positive plan version"):
        PlanApprovalRequest(plan_id=PLAN, plan_version=0)


def test_an_owner_scoped_scope_is_refused_before_any_read() -> None:
    """A plan and its journey pointer are journey-scoped state, so the scope must name one."""
    approvals = _store()

    with pytest.raises(ValueError, match="journey-scoped"):
        _approve(approvals, scope=Scope(owner_id=OWNER, journey_id=None))

    assert approvals.calls == []


def _commit_request(
    *,
    plan: PlanVersion | None = None,
    expected_plan_version: int = 1,
    expected_inputs: tuple[PlanInputVersion, ...] = PIN,
    started_at: datetime = START,
) -> PlanApprovalCommit:
    """Build one approval commit value, with the reviewed draft's successor as its default plan.

    Args:
        plan: Approved plan version to write; the successor of version 1 when omitted.
        expected_plan_version: Draft version the commit must find current.
        expected_inputs: Pin the commit checks against storage.
        started_at: When the attempt started.

    Returns:
        The commit value the operation would build for this decision.
    """
    return PlanApprovalCommit(
        operation=APPROVE_PLAN_OPERATION,
        replay_key=REPLAY_KEY,
        run_id=RUN_ONE,
        started_at=started_at,
        finished_at=FINISHED,
        plan=_plan(version=2, state=PlanApprovalState.APPROVED) if plan is None else plan,
        expected_plan_version=expected_plan_version,
        expected_inputs=expected_inputs,
        acknowledge_uncovered=False,
    )


def test_a_commit_that_could_not_activate_the_reviewed_draft_is_refused() -> None:
    """The commit value refuses a draft payload, a non-successor version and a different pin."""
    assert _commit_request().plan.approval_state is PlanApprovalState.APPROVED

    with pytest.raises(ValueError, match="approved plan version and nothing else"):
        _commit_request(plan=_plan(version=2))
    with pytest.raises(ValueError, match="reviewed draft's successor"):
        _commit_request(expected_plan_version=2)
    with pytest.raises(ValueError, match="pin the approved plan records"):
        _commit_request(expected_inputs=(PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=3),))
    with pytest.raises(ValueError, match="timezone-aware"):
        _commit_request(started_at=datetime(2026, 12, 5, 0, 0, 0))


def test_a_receipt_that_is_not_the_drafts_successor_is_refused() -> None:
    """A receipt states the reviewed version and exactly the version that replaced it."""
    with pytest.raises(ValueError, match="must be the draft's successor"):
        CommittedPlanApproval(
            run_id=RUN_ONE,
            journey_id=JOURNEY,
            plan_id=PLAN,
            plan_version=3,
            previous_version=1,
            acknowledge_uncovered=False,
        )
    with pytest.raises(ValueError, match="positive previous version"):
        CommittedPlanApproval(
            run_id=RUN_ONE,
            journey_id=JOURNEY,
            plan_id=PLAN,
            plan_version=1,
            previous_version=0,
            acknowledge_uncovered=False,
        )


def test_the_operation_name_matches_the_registered_catalogue() -> None:
    """The engine's operation name and the registered handler name are one spelling."""
    assert APPROVE_PLAN_OPERATION == operation_registry.APPROVE_PLAN
