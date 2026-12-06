"""I5/P.06: the targeted diagnostic — which requirements are probed, and the record of one probe.

Each test pins one clause of the delivery card.

* **The selection is bounded and ordered.** At most three requirements are probed, `missing`
  outranks `partial`, and essential outranks desirable and uncertain. The report's own row order
  breaks a tie, never an identifier, so every fold of one report returns the same probes.
* **Adequate coverage is never probed.** A requirement the readiness report already counts as
  adequate rests on accepted evidence (IDD §7.3), so re-asking it would spend the learner's time
  on a gap that does not exist.
* **The cap is recorded, not silent.** A fourth qualifying candidate sets `capped` and raises
  `omitted`, so the caller can say three of five requirements were probed rather than implying only
  three gaps were found.
* **Every probe carries the rubric that judges it.** The item names the first planned activity for
  its objective and that activity's frozen rubric identifier and version. An activity without a
  frozen rubric is a typed `POLICY_REJECTED` refusal, because a probe whose answer nobody could
  judge must not be offered.
* **An objective the plan never schedules is skipped.** The activity is read from the plan, never
  invented to fit the gap.
* **A recording writes one record.** The skip and the answer each store one diagnostic record with
  its method and timezone-aware timestamp, and nothing else: no attempt, no evaluation, no evidence
  and no projection. A skip is not a failure and an answer is not mastery.
* **Refusals come before the write.** A stale plan version, an item outside the selection and an
  outcome that disagrees with its companion field each raise the documented code and write nothing.
* **Replay writes no second record.** The same key with the same request returns the stored receipt.

Everything is synthetic and offline. The store is a recording double, so the assertions are about
the operation's own decisions — what it selected, what it refused and what it asked storage to
write — without a database, a model or a network call.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, fields
from datetime import UTC, datetime
from typing import Final

import pytest

from roleward.engine.contracts.assessment import (
    Attempt,
    ReadinessCoverage,
    ReadinessItem,
    ReadinessReport,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import AssistanceLevel, RubricVersion
from roleward.engine.contracts.ids import (
    ActivityId,
    AttemptId,
    ObjectiveId,
    PlanId,
    RequirementId,
    RubricId,
)
from roleward.engine.contracts.planning import (
    Activity,
    PlanApprovalState,
    PlanInputKind,
    PlanInputVersion,
    PlanVersion,
    PlanWeek,
)
from roleward.engine.contracts.requirements import RequirementPriority
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.assessment import (
    DIAGNOSTIC_METHOD,
    MAX_DIAGNOSTIC_ITEMS,
    CommittedDiagnostic,
    DiagnosticItem,
    DiagnosticOutcome,
    DiagnosticRequest,
    DiagnosticSelection,
    record_diagnostic,
    select_diagnostic_items,
)
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure

#: The two synthetic principals. The second owner proves a recording is journey-scoped.
OWNER: Final[str] = "owner:i5-diagnostic"
OTHER_OWNER: Final[str] = "owner:i5-diagnostic-other"
JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-00000000a001"
OTHER_JOURNEY: Final[str] = "journey:0190f3a0-0000-7000-8000-00000000a002"

#: The approved plan the probes are resolved against.
PLAN: Final[PlanId] = "plan:0190f3a0-0000-7000-8000-00000000a011"
PLAN_VERSION: Final[int] = 2

#: The four synthetic requirements, in the order the readiness report lists them.
REQUIREMENT_ONE: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-00000000a021"
REQUIREMENT_TWO: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-00000000a022"
REQUIREMENT_THREE: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-00000000a023"
REQUIREMENT_FOUR: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-00000000a024"
REQUIREMENT_FIVE: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-00000000a025"
REQUIREMENT_SIX: Final[RequirementId] = "requirement:0190f3a0-0000-7000-8000-00000000a026"

#: The canonical objectives stored objectives carry; each names one planned activity.
OBJECTIVE_ONE: Final[ObjectiveId] = "objective:durable-request-key"
OBJECTIVE_TWO: Final[ObjectiveId] = "objective:http-api-reliability"
OBJECTIVE_THREE: Final[ObjectiveId] = "objective:csharp-service-work"
OBJECTIVE_UNSCHEDULED: Final[ObjectiveId] = "objective:postgres-operations"

#: The two activities of the approved plan, in schedule order.
ACTIVITY_FIRST: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-00000000a031"
ACTIVITY_SECOND: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-00000000a032"

#: An activity of another plan the diagnostics never resolve against.
ACTIVITY_FOREIGN: Final[ActivityId] = "activity:0190f3a0-0000-7000-8000-00000000a033"

#: The frozen rubric records, one per planned activity, plus one the caller leaves out.
RUBRIC_FIRST: Final[RubricId] = "rubric:idempotent-endpoint"
RUBRIC_SECOND: Final[RubricId] = "rubric:http-api-reliability"
RUBRIC_FOREIGN: Final[RubricId] = "rubric:csharp-service"
RUBRIC_VERSION: Final[RubricVersion] = "rubric/v1"

#: The attempts a probe can link: the rubric-matching one and one judged by another version.
ATTEMPT_ANSWERED: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-00000000a041"
ATTEMPT_STALE_RUBRIC: Final[AttemptId] = "attempt:0190f3a0-0000-7000-8000-00000000a042"

#: Fixed instants, so a recording is reproducible and a replay can prove it changed nothing.
FIXED_TIME: Final[datetime] = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
LATER_TIME: Final[datetime] = datetime(2026, 12, 8, 10, 30, tzinfo=UTC)

#: Replay keys the recording tests use; both satisfy the frozen key grammar.
REPLAY_KEY: Final[str] = "diagnostic-key-0001"
OTHER_REPLAY_KEY: Final[str] = "diagnostic-key-0002"

#: The operation name the diagnostic receipt is filed under.
OPERATION: Final[str] = DIAGNOSTIC_METHOD


@dataclass
class RecordingStore:
    """A `DiagnosticStore` that records every call instead of touching a database.

    The double answers reads from the values a test seeds and records each commit it is asked to
    make, so a test can assert both what was written and — by counting the commits — that a refusal
    or a replay wrote nothing at all.

    Attributes:
        plan: The stored plan version a read returns.
        attempts: Stored attempts by identifier.
        commits: Every `DiagnosticRequest` a commit was asked to write, in call order.
        instants: The `recorded_at` each of those commits was asked to use.
        committed: The diagnostics the key already committed, keyed by `(operation, replay key)`.
        receipts: Receipt identifiers the double hands out, one per commit.
    """

    plan: PlanVersion
    attempts: Mapping[AttemptId, Attempt]
    commits: list[DiagnosticRequest] = field(default_factory=list[DiagnosticRequest])
    instants: list[datetime] = field(default_factory=list[datetime])
    committed: dict[tuple[str, str], CommittedDiagnostic] = field(
        default_factory=dict[tuple[str, str], CommittedDiagnostic]
    )
    receipts: Sequence[str] = ("receipt:0001", "receipt:0002", "receipt:0003")

    def stored_diagnostic(
        self, scope: Scope, operation: str, replay_key: str
    ) -> CommittedDiagnostic | None:
        """Return the diagnostic this key already committed, if any.

        Args:
            scope: Owner the key is bound to; the double ignores it because the runtime does not
                pass the journey to the frozen key.
            operation: Registered operation name the key belongs to.
            replay_key: Caller-chosen key the recording was made under.

        Returns:
            The committed record, or `None` when this key committed nothing.
        """
        del scope
        return self.committed.get((operation, replay_key))

    def stored_plan(self, scope: Scope, plan_id: PlanId, version: RecordVersion) -> PlanVersion:
        """Return the seeded plan version, refusing a plan the double does not hold.

        Args:
            scope: Owner and journey the caller is authorised for.
            plan_id: Plan the caller asked for.
            version: Exact record version the caller asked for.

        Returns:
            The seeded plan version.

        Raises:
            AssertionError: If the caller asks for another plan or version than the seeded one,
                which would mean the operation invented a plan read the test never seeded.
        """
        del scope
        assert (plan_id, version) == (self.plan.id, self.plan.version)
        return self.plan

    def stored_attempt(self, scope: Scope, attempt_id: AttemptId) -> Attempt:
        """Return one seeded attempt.

        Args:
            scope: Owner and journey the caller is authorised for.
            attempt_id: Attempt the caller asked for.

        Returns:
            The seeded attempt.

        Raises:
            AssertionError: If the attempt was never seeded.
        """
        del scope
        return self.attempts[attempt_id]

    def commit_diagnostic(
        self, scope: Scope, request: DiagnosticRequest, *, recorded_at: datetime
    ) -> CommittedDiagnostic:
        """Record one commit request and return the receipt for it.

        Args:
            scope: Owner and journey the record belongs to.
            request: The validated probe request being recorded.
            recorded_at: Commit instant the operation read from its clock.

        Returns:
            The committed record, with the method and instant the operation passed in.
        """
        del scope
        self.commits.append(request)
        self.instants.append(recorded_at)
        receipt = self.receipts[len(self.commits) - 1]
        return CommittedDiagnostic(
            receipt_id=receipt,
            plan_id=request.plan_id,
            plan_version=request.plan_version,
            outcome=request.outcome,
            method=DIAGNOSTIC_METHOD,
            recorded_at=recorded_at,
            attempt_id=request.attempt_id,
        )


def _activity(
    activity_id: ActivityId,
    *,
    objective_ids: tuple[ObjectiveId, ...],
    title: str,
) -> Activity:
    """Build one synthetic activity that advances the given objectives.

    Args:
        activity_id: `activity:<uuid7>` identifier of the activity.
        objective_ids: Objectives the activity advances, at least one.
        title: Human-readable title recorded on the activity.

    Returns:
        The activity, at the exact minutes a scheduled unit carries.
    """
    return Activity(
        id=activity_id,
        title=title,
        activity_type="practice",
        objective_ids=objective_ids,
        minutes=45,
        deliverable="A short written explanation with one worked example.",
        rationale="It advances the objective the readiness report left uncovered.",
    )


def _plan(*, approval_state: PlanApprovalState = PlanApprovalState.APPROVED) -> PlanVersion:
    """Build the two-week synthetic plan the probes are resolved against.

    Args:
        approval_state: Whether the plan is approved; a draft is used by one refusal test.

    Returns:
        The plan version, with the objective under test scheduled in its second week.
    """
    return PlanVersion(
        id=PLAN,
        version=PLAN_VERSION,
        approval_state=approval_state,
        input_versions=(PlanInputVersion(kind=PlanInputKind.JOB, version=1),),
        objective_ids=(OBJECTIVE_ONE, OBJECTIVE_TWO, OBJECTIVE_THREE),
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    _activity(
                        ACTIVITY_FIRST,
                        objective_ids=(OBJECTIVE_ONE,),
                        title="Build an idempotent endpoint",
                    ),
                ),
            ),
            PlanWeek(
                week=2,
                activities=(
                    _activity(
                        ACTIVITY_SECOND,
                        objective_ids=(OBJECTIVE_TWO, OBJECTIVE_THREE),
                        title="Design a retry policy",
                    ),
                ),
            ),
        ),
        week_capacity_minutes=(240, 240),
    )


def _row(
    requirement_id: RequirementId,
    *,
    priority: RequirementPriority,
    coverage: ReadinessCoverage,
    objective_ids: tuple[ObjectiveId, ...],
) -> ReadinessItem:
    """Build one readiness row for the synthetic report.

    Args:
        requirement_id: Requirement the row covers.
        priority: Priority the posting recorded.
        coverage: Coverage the report recorded; the builder supplies evidence for `adequate`.
        objective_ids: Objectives that address the requirement, in the row's own order.

    Returns:
        The readiness row, with a reason the report requires of every row.
    """
    return ReadinessItem(
        requirement_id=requirement_id,
        priority=priority,
        coverage=coverage,
        evidence_ids=("evidence:0190f3a0-0000-7000-8000-00000000a051",)
        if coverage is ReadinessCoverage.ADEQUATE
        else (),
        objective_ids=objective_ids,
        reason=f"{coverage.value} coverage recorded for this requirement by the readiness fold.",
    )


def _report(items: Sequence[ReadinessItem], *, version: int = PLAN_VERSION) -> ReadinessReport:
    """Build the synthetic readiness report the selection reads.

    Args:
        items: Rows of the report, in the order the fold produced them.
        version: Plan version the report covers.

    Returns:
        The report, keyed by the synthetic plan and its version.
    """
    return ReadinessReport(
        plan_id=PLAN,
        plan_version=version,
        policy_version="evidence-policy/v1",
        watermark=1,
        items=tuple(items),
    )


def _rubrics(
    *, with_first: RubricId | None = RUBRIC_FIRST
) -> Mapping[ActivityId, tuple[RubricId, RubricVersion]]:
    """Return the frozen rubric per activity, leaving one out when a test needs that refusal.

    Args:
        with_first: Rubric identifier the first activity froze, or `None` to model an activity that
            froze no rubric at all.

    Returns:
        The mapping the selection resolves each activity's rubric from.
    """
    frozen: dict[ActivityId, tuple[RubricId, RubricVersion]] = {
        ACTIVITY_SECOND: (RUBRIC_SECOND, RUBRIC_VERSION)
    }
    if with_first is not None:
        frozen[ACTIVITY_FIRST] = (with_first, RUBRIC_VERSION)
    return frozen


def _attempt(
    attempt_id: AttemptId,
    *,
    activity_id: ActivityId = ACTIVITY_FIRST,
    rubric_id: RubricId = RUBRIC_FIRST,
    rubric_version: RubricVersion = RUBRIC_VERSION,
) -> Attempt:
    """Build one stored attempt a probe can link.

    Args:
        attempt_id: `attempt:<uuid7>` identifier of the attempt.
        activity_id: Activity the attempt answers.
        rubric_id: Frozen rubric record the attempt was judged against.
        rubric_version: Exact rubric version the attempt was judged against.

    Returns:
        The immutable attempt, submitted at the fixed instant.
    """
    return Attempt(
        id=attempt_id,
        activity_id=activity_id,
        lesson_version=1,
        rubric_id=rubric_id,
        rubric_version=rubric_version,
        attempt_number=1,
        response="A retry is keyed by the request identifier, so a replay is one unit of work.",
        assistance=AssistanceLevel.UNASSISTED,
        submitted_at=FIXED_TIME,
    )


@pytest.fixture()
def plan() -> PlanVersion:
    """Return the approved plan the diagnostics resolve against.

    Returns:
        The synthetic approved plan version.
    """
    return _plan()


@pytest.fixture()
def scope() -> Scope:
    """Return the journey-scoped authorisation a recording is made under.

    Returns:
        The synthetic owner and journey.
    """
    return Scope(owner_id=OWNER, journey_id=JOURNEY)


@pytest.fixture()
def store(plan: PlanVersion) -> RecordingStore:
    """Return the recording store seeded with the plan and the linkable attempts.

    Args:
        plan: The approved plan version a plan read returns.

    Returns:
        The double, holding one rubric-matching attempt and one judged by another version.
    """
    return RecordingStore(
        plan=plan,
        attempts={
            ATTEMPT_ANSWERED: _attempt(ATTEMPT_ANSWERED),
            ATTEMPT_STALE_RUBRIC: _attempt(ATTEMPT_STALE_RUBRIC, rubric_version="rubric/v2"),
        },
    )


def _selection(*, report: ReadinessReport, plan: PlanVersion) -> DiagnosticSelection:
    """Select the probes one report yields under the full synthetic rubric mapping.

    Args:
        report: Readiness report whose rows are the candidates.
        plan: Approved plan version the probes are resolved against.

    Returns:
        The bounded selection.
    """
    return select_diagnostic_items(report, plan, rubrics=_rubrics())


def test_at_most_three_items_are_selected_and_missing_outranks_partial(
    plan: PlanVersion,
) -> None:
    """At most three probes are offered, and a missing gap outranks a partial one.

    Args:
        plan: The approved plan version.
    """
    partial_first = _row(
        REQUIREMENT_ONE,
        priority=RequirementPriority.ESSENTIAL,
        coverage=ReadinessCoverage.PARTIAL,
        objective_ids=(OBJECTIVE_ONE,),
    )
    missing_second = _row(
        REQUIREMENT_TWO,
        priority=RequirementPriority.DESIRABLE,
        coverage=ReadinessCoverage.MISSING,
        objective_ids=(OBJECTIVE_TWO,),
    )
    partial_third = _row(
        REQUIREMENT_THREE,
        priority=RequirementPriority.ESSENTIAL,
        coverage=ReadinessCoverage.PARTIAL,
        objective_ids=(OBJECTIVE_THREE,),
    )
    report = _report((partial_first, missing_second, partial_third))

    selection = _selection(report=report, plan=plan)

    assert len(selection.items) == MAX_DIAGNOSTIC_ITEMS
    # The missing row comes first even though the report listed it second and it is desirable: the
    # coverage rule outranks both the report's order and the priority rule.
    assert selection.items[0].requirement_id == REQUIREMENT_TWO
    assert selection.items[0].coverage is ReadinessCoverage.MISSING
    assert [item.requirement_id for item in selection.items[1:]] == [
        REQUIREMENT_ONE,
        REQUIREMENT_THREE,
    ]


def test_essential_requirements_come_before_desirable_and_uncertain(
    plan: PlanVersion,
) -> None:
    """Within one coverage value, essential outranks desirable and desirable outranks uncertain.

    Args:
        plan: The approved plan version.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.UNCERTAIN,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
            _row(
                REQUIREMENT_TWO,
                priority=RequirementPriority.DESIRABLE,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_TWO,),
            ),
            _row(
                REQUIREMENT_THREE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_THREE,),
            ),
        )
    )

    selection = _selection(report=report, plan=plan)

    assert [item.priority for item in selection.items] == [
        RequirementPriority.ESSENTIAL,
        RequirementPriority.DESIRABLE,
        RequirementPriority.UNCERTAIN,
    ]
    assert [item.requirement_id for item in selection.items] == [
        REQUIREMENT_THREE,
        REQUIREMENT_TWO,
        REQUIREMENT_ONE,
    ]


def test_an_adequate_requirement_is_never_selected(plan: PlanVersion) -> None:
    """A requirement the report already counts as adequate is not probed at all.

    Args:
        plan: The approved plan version.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.ADEQUATE,
                objective_ids=(OBJECTIVE_ONE,),
            ),
            _row(
                REQUIREMENT_TWO,
                priority=RequirementPriority.DESIRABLE,
                coverage=ReadinessCoverage.PARTIAL,
                objective_ids=(OBJECTIVE_TWO,),
            ),
        )
    )

    selection = _selection(report=report, plan=plan)

    assert [item.requirement_id for item in selection.items] == [REQUIREMENT_TWO]
    assert selection.capped is False
    assert selection.omitted == 0


def test_the_cap_is_recorded_rather_than_silently_dropped(plan: PlanVersion) -> None:
    """Five qualifying candidates produce three probes and an explicit omitted count.

    Args:
        plan: The approved plan version.
    """
    rows = tuple(
        _row(
            requirement_id,
            priority=RequirementPriority.ESSENTIAL,
            coverage=ReadinessCoverage.PARTIAL,
            objective_ids=(objective_id,),
        )
        for requirement_id, objective_id in (
            (REQUIREMENT_ONE, OBJECTIVE_ONE),
            (REQUIREMENT_TWO, OBJECTIVE_TWO),
            (REQUIREMENT_THREE, OBJECTIVE_THREE),
            (REQUIREMENT_FOUR, OBJECTIVE_ONE),
            (REQUIREMENT_FIVE, OBJECTIVE_TWO),
        )
    )

    selection = _selection(report=_report(rows), plan=plan)

    assert len(selection.items) == MAX_DIAGNOSTIC_ITEMS
    assert selection.capped is True
    assert selection.omitted == 2
    # The report's own order breaks every tie here, so the first three rows are the three probed and
    # the identifier never decides which requirement is dropped.
    assert [item.requirement_id for item in selection.items] == [
        REQUIREMENT_ONE,
        REQUIREMENT_TWO,
        REQUIREMENT_THREE,
    ]


def test_every_selected_item_carries_a_frozen_rubric_version(plan: PlanVersion) -> None:
    """Each probe names the activity that judges it and that activity's frozen rubric version.

    Args:
        plan: The approved plan version.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_TWO,),
            ),
        )
    )

    selection = _selection(report=report, plan=plan)

    item = selection.items[0]
    assert (item.activity_id, item.rubric_id) == (ACTIVITY_SECOND, RUBRIC_SECOND)
    assert item.rubric_version == RUBRIC_VERSION
    # The first activity of the plan carries OBJECTIVE_ONE only, so an objective it cannot judge
    # resolves to the later activity rather than to the first activity in the plan.
    assert item.activity_id != ACTIVITY_FIRST


def test_an_objective_with_no_activity_in_the_plan_is_skipped(plan: PlanVersion) -> None:
    """A row whose objective no activity schedules is dropped instead of being invented.

    Args:
        plan: The approved plan version.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_UNSCHEDULED,),
            ),
            _row(
                REQUIREMENT_TWO,
                priority=RequirementPriority.DESIRABLE,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )

    selection = _selection(report=report, plan=plan)

    assert [item.requirement_id for item in selection.items] == [REQUIREMENT_TWO]
    assert selection.items[0].activity_id == ACTIVITY_FIRST
    assert selection.capped is False


def test_an_activity_without_a_frozen_rubric_is_refused(plan: PlanVersion) -> None:
    """A probe whose activity froze no rubric is a typed refusal, not a quieter selection.

    Args:
        plan: The approved plan version.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )

    with pytest.raises(ValidationFailure) as refusal:
        select_diagnostic_items(report, plan, rubrics=_rubrics(with_first=None))

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert refusal.value.details["record_id"] == ACTIVITY_FIRST


def test_a_skip_is_stored_with_its_method_and_timestamp_and_writes_nothing_else(
    scope: Scope, plan: PlanVersion, store: RecordingStore
) -> None:
    """A skip records one probe with its method and instant, linking no attempt.

    Args:
        scope: The journey-scoped authorisation.
        plan: The approved plan version.
        store: The recording store.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )
    selection = _selection(report=report, plan=plan)
    request = DiagnosticRequest(
        replay_key=REPLAY_KEY,
        plan_id=plan.id,
        plan_version=plan.version,
        item=selection.items[0],
        outcome=DiagnosticOutcome.SKIPPED,
        skip_reason="I have not built an idempotent endpoint before.",
    )

    record = record_diagnostic(
        scope, request, selection=selection, diagnostics=store, clock=lambda: FIXED_TIME
    )

    assert record.replayed is False
    assert record.committed.method == DIAGNOSTIC_METHOD
    assert record.committed.recorded_at == FIXED_TIME
    assert record.committed.outcome is DiagnosticOutcome.SKIPPED
    assert record.committed.attempt_id is None
    # Exactly one commit was asked for, and it wrote only the diagnostic: the double would record a
    # second call if the operation had asked storage for an attempt, an evaluation or evidence.
    assert store.commits == [request]
    assert store.instants == [FIXED_TIME]


def test_an_answered_probe_links_its_attempt_and_mints_no_evidence(
    scope: Scope, plan: PlanVersion, store: RecordingStore
) -> None:
    """An answered probe records the attempt it links and nothing derived from it.

    Args:
        scope: The journey-scoped authorisation.
        plan: The approved plan version.
        store: The recording store.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )
    selection = _selection(report=report, plan=plan)
    request = DiagnosticRequest(
        replay_key=REPLAY_KEY,
        plan_id=plan.id,
        plan_version=plan.version,
        item=selection.items[0],
        outcome=DiagnosticOutcome.ANSWERED,
        attempt_id=ATTEMPT_ANSWERED,
    )

    record = record_diagnostic(
        scope, request, selection=selection, diagnostics=store, clock=lambda: FIXED_TIME
    )

    assert record.committed.attempt_id == ATTEMPT_ANSWERED
    assert record.committed.method == DIAGNOSTIC_METHOD
    assert store.commits == [request]
    # The operation reports no coverage, verdict or evidence identifier: a diagnostic record is the
    # only thing that was written, so a probe cannot stand in for the assessment of the attempt.
    assert {entry.name for entry in fields(record.committed)} == {
        "receipt_id",
        "plan_id",
        "plan_version",
        "outcome",
        "method",
        "recorded_at",
        "attempt_id",
    }


def test_a_stale_plan_version_is_refused(
    scope: Scope, plan: PlanVersion, store: RecordingStore
) -> None:
    """A request that names another plan version writes nothing and reports both versions.

    Args:
        scope: The journey-scoped authorisation.
        plan: The approved plan version.
        store: The recording store.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )
    selection = _selection(report=report, plan=plan)
    request = DiagnosticRequest(
        replay_key=REPLAY_KEY,
        plan_id=plan.id,
        plan_version=PLAN_VERSION - 1,
        item=selection.items[0],
        outcome=DiagnosticOutcome.SKIPPED,
        skip_reason="Skipped this one for now.",
    )

    with pytest.raises(ConflictFailure) as refusal:
        record_diagnostic(
            scope, request, selection=selection, diagnostics=store, clock=lambda: FIXED_TIME
        )

    assert refusal.value.code is ErrorCode.STALE_VERSION
    assert refusal.value.details["expected_version"] == PLAN_VERSION
    assert refusal.value.details["actual_version"] == PLAN_VERSION - 1
    assert store.commits == []


def test_an_item_outside_the_selection_is_refused(
    scope: Scope, plan: PlanVersion, store: RecordingStore
) -> None:
    """A probe the selection never offered is rejected rather than recorded.

    Args:
        scope: The journey-scoped authorisation.
        plan: The approved plan version.
        store: The recording store.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )
    selection = _selection(report=report, plan=plan)
    unselected = DiagnosticItem(
        requirement_id=REQUIREMENT_SIX,
        priority=RequirementPriority.ESSENTIAL,
        coverage=ReadinessCoverage.MISSING,
        objective_id=OBJECTIVE_TWO,
        activity_id=ACTIVITY_SECOND,
        rubric_id=RUBRIC_SECOND,
        rubric_version=RUBRIC_VERSION,
        reason="Not one of the probes this diagnostic offered.",
    )
    request = DiagnosticRequest(
        replay_key=REPLAY_KEY,
        plan_id=plan.id,
        plan_version=plan.version,
        item=unselected,
        outcome=DiagnosticOutcome.SKIPPED,
        skip_reason="Never asked this question.",
    )

    with pytest.raises(ValidationFailure) as refusal:
        record_diagnostic(
            scope, request, selection=selection, diagnostics=store, clock=lambda: FIXED_TIME
        )

    assert refusal.value.code is ErrorCode.POLICY_REJECTED
    assert refusal.value.details["field"] == "selection"
    assert store.commits == []


def test_a_replayed_key_returns_the_stored_receipt_and_writes_no_second_record(
    scope: Scope, plan: PlanVersion, store: RecordingStore
) -> None:
    """The same key with the same request returns the stored receipt and writes nothing.

    Args:
        scope: The journey-scoped authorisation.
        plan: The approved plan version.
        store: The recording store.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )
    selection = _selection(report=report, plan=plan)
    request = DiagnosticRequest(
        replay_key=REPLAY_KEY,
        plan_id=plan.id,
        plan_version=plan.version,
        item=selection.items[0],
        outcome=DiagnosticOutcome.SKIPPED,
        skip_reason="Skipping until I have read the chapter.",
    )
    first = record_diagnostic(
        scope, request, selection=selection, diagnostics=store, clock=lambda: FIXED_TIME
    )
    store.committed[(OPERATION, REPLAY_KEY)] = first.committed

    replay = record_diagnostic(
        scope, request, selection=selection, diagnostics=store, clock=lambda: LATER_TIME
    )

    assert replay.replayed is True
    assert replay.committed == first.committed
    # The second call is a replay, so the store was asked to commit once in total and the reported
    # instant is still the first commit's, never the replay's clock reading.
    assert len(store.commits) == 1
    assert replay.committed.recorded_at == FIXED_TIME


def test_a_skip_cannot_be_recorded_as_answered_or_the_reverse(
    scope: Scope, plan: PlanVersion, store: RecordingStore
) -> None:
    """An outcome and its companion field must agree, and a wrong pairing writes nothing.

    Args:
        scope: The journey-scoped authorisation.
        plan: The approved plan version.
        store: The recording store.
    """
    report = _report(
        (
            _row(
                REQUIREMENT_ONE,
                priority=RequirementPriority.ESSENTIAL,
                coverage=ReadinessCoverage.MISSING,
                objective_ids=(OBJECTIVE_ONE,),
            ),
        )
    )
    selection = _selection(report=report, plan=plan)
    item = selection.items[0]
    answered_without_attempt = DiagnosticRequest(
        replay_key=REPLAY_KEY,
        plan_id=plan.id,
        plan_version=plan.version,
        item=item,
        outcome=DiagnosticOutcome.ANSWERED,
    )
    skipped_with_attempt = DiagnosticRequest(
        replay_key=OTHER_REPLAY_KEY,
        plan_id=plan.id,
        plan_version=plan.version,
        item=item,
        outcome=DiagnosticOutcome.SKIPPED,
        attempt_id=ATTEMPT_ANSWERED,
    )

    for request in (answered_without_attempt, skipped_with_attempt):
        with pytest.raises(ValidationFailure) as refusal:
            record_diagnostic(
                scope, request, selection=selection, diagnostics=store, clock=lambda: FIXED_TIME
            )
        assert refusal.value.code is ErrorCode.INVALID_DOCUMENT

    assert store.commits == []
