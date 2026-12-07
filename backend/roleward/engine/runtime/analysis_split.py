"""The serial and two-way extraction strategy: which children run together, and what a join needs.

One review run has three inference children: the advert's requirement extraction, the CV's candidate
extraction and, once both of those are committed, the gap classification. They run today in one
serial chain, and the recorded live journey spent 13m46s in it. Plan §3 "Persistence, provider and
rollout" allows exactly one alternative and bounds it hard: "the opt-in two-task strategy runs job
and candidate only, with a shared pinned catalog, max two outstanding provider tasks for that parent
and a process/owner admission bound. Join successful committed child IDs before gap analysis. A
failed or partial child leaves its valid sibling reusable and prevents the gap call. Mark unstarted
siblings skipped."

This module is that strategy as a value. `run_split` is a pure dependency runner: it decides which
child calls may be outstanding together, hands the chosen callables to an injected executor, reads
the outcomes back and publishes one deterministic `SplitReport`. It starts no thread, holds no lock,
opens no socket, reads no clock and imports no adapter. The concurrency belongs to the caller's
executor, the aggregate admission to the caller's budget seam, and the work itself to the job,
candidate and gap operations that already exist — so the engine stays offline and every test below
runs with a scripted executor.

**Serial is the default and the fallback.** A serial run starts the job child, then the candidate,
then the gaps, each in its own dispatch, so the executor never sees two callables at once. That is
the strategy the application ships and every fallback returns to it.

**Two-way overlaps only the two extractions.** A two-way run asks the aggregate admission for the
`(job, candidate)` pair *before* it dispatches either, then hands both callables over in one
dispatch. It never dispatches a third call: the gap stage is a separate single dispatch that starts
only after both children committed, and `MAX_CONCURRENT` is checked again when the report is built.

**Limits are read before the admission.** A rate limit or timeout the provider already reported
forbids a second simultaneous call, so the run falls back to serial without asking the aggregate
budget to reserve for an overlap that cannot happen; and a caller that reports not even one call
fits gets no dispatch at all, only `BUDGET_REFUSED` outcomes. A refused aggregate admission falls
back to serial when a single call does fit (plan §3, "If an atomic overlap reservation cannot be
made, use serial admission when a single task fits and otherwise report budget exhaustion").

**A failure is an outcome, never an exception.** A `FAILED` or `PARTIAL` child prevents the gap call
and leaves its sibling's committed `result_id` untouched, so a later request can reuse it (D03's
decision, D05's resumption). A child that did not commit names why with a closed label and carries
no result identifier, and a gap stage that never started is `SKIPPED` rather than a silent absence.

**The report order is the plan's order.** `SplitReport.outcomes` is always job, candidate, gaps,
whatever order the executor settled them in, and the report carries no timing: the caller's
collector owns durations. `peak_outstanding` is the largest number of child calls the run had
outstanding at once, reported by `SplitRecorder` — a small value the module provides and either it
or the caller's executor writes, so the number is observed rather than assumed.

**Pin and scope identity is the caller's.** The two children share one pinned catalog, one inference
scope and one reuse signature because the caller built all three before it called this module; this
module reads no requirement, claim, catalog, source or scope document and imports none of their
types. Nothing here can widen or narrow a pin.

**A resumed run reuses what already committed.** `RecoveryInputs` carries, per child stage, the pins
the caller holds for it and the candidate its own authorised read returned. Before a single callable
is dispatched, `run_split` asks D03's `assess_reuse` about each of those two children and turns an
eligible candidate into a `REUSED` outcome that keeps the identifier the child committed when it
first ran: that stage's executable is never called, the gap call joins on the stored identifier, and
the report never renumbers it. Only the missing work is dispatched, so a resumed run spends no
provider call or admission allowance on a child that is already committed. Everything else follows
D04 unchanged: the stages that do run keep their strategies, their admission, their fallbacks and
their report order.

**An ineligible candidate is a dispatch, not an error.** A stale, revoked, deleted, foreign, partial
or uncommitted candidate is refused by D03's own eligibility rules and the stage runs again; the
outcome then carries D03's closed refusal label in `reuse_reason`, so a report says why the work was
redone without carrying a provider message, a prompt or a model sentence. Recovery is consulted
before the budget decision, so a run in which nothing fits still reports an already-committed child
as `REUSED` rather than as work it could not pay for.

**The executor handoff A06 implements.** The review operation builds one `CompatibilityPins` for the
review it is resuming — owner, journey, kind, the exact pinned source versions, the requirement
scope digest, the catalog, prompt, schema, policy and model-profile identities and the excluded
sources — and passes it as `pins`. For each child it holds, it passes the `(pins, ExistingWork)`
pair its own scoped read returned as `RecoveryInputs(job=..., candidate=...)`; a child it does not
hold is `None`. The `REUSED`, `COMMITTED`, `FAILED`, `PARTIAL` and `SKIPPED` statuses the report
publishes are what the operation persists. The gap stage receives `execute_gaps(job_result_id,
candidate_result_id)`: the two durable identifiers, the stored one for a reused child and the fresh
one otherwise, and it resolves the two committed analyses from those identifiers itself. A06 owns
that read and this module never performs it.

**A misconfigured concurrency is refused at entry.** `run_split` raises `ValueError` when
`max_concurrent` is neither 1 nor 2, or when a two-way run asks for a single slot: the repository's
typed `ContractValidationError` is the refusal for a document a caller supplied (D-06), while a
strategy and an executor that disagree about concurrency are a composition defect in the caller —
the same choice `LiveBudgetGuard` makes for a misconfigured cap. Nothing is dispatched before it
raises.

Deliberately not here: no worker, queue, lease, retry or route (A04/A05/A06), no settings flag and
no production default change (the application stays serial), no store read or recovery wiring (A06
builds `RecoveryInputs` from its own scoped read), no provider call, no budget-ledger write, no
persistence, no thread or task group, and no prompt or model text in the report.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final, get_args

from roleward.engine.runtime.analysis_reuse import (
    CompatibilityPins,
    ExistingWork,
    ReuseReason,
    assess_reuse,
)

#: Most child calls one run may have outstanding at once.
#:
#: Plan §3 allows "max two outstanding provider tasks for that parent", which is what makes a
#: two-way run two calls and never three. The value is stated once here and checked again when the
#: report is built, so an executor that claims more is refused rather than reported.
MAX_CONCURRENT: Final[int] = 2

#: The one concurrency a two-way run needs: both extractions at once.
TWO_WAY_CONCURRENCY: Final[int] = 2


class SplitStage(StrEnum):
    """One inference child of a review run, in the order every report states them.

    Attributes:
        JOB: The advert's requirement extraction. It reads the pinned advert and the pinned catalog
            and commits one job analysis.
        CANDIDATE: The CV's candidate extraction. It reads the pinned CV and the same pinned catalog
            and commits one candidate analysis.
        GAPS: The gap classification. It reads both committed analyses, so it starts only after the
            two children above committed (Engine Spec §4.2; plan §3).
    """

    JOB = "job"
    CANDIDATE = "candidate"
    GAPS = "gaps"


#: The order `SplitReport.outcomes` always holds, independent of the order stages settled in.
REPORT_ORDER: Final[tuple[SplitStage, ...]] = (
    SplitStage.JOB,
    SplitStage.CANDIDATE,
    SplitStage.GAPS,
)


class ChildStatus(StrEnum):
    """What one child call ended as.

    Attributes:
        COMMITTED: The child produced a validated result and its identifier is durable, so the gap
            call may join on it.
        REUSED: The child was already committed under these exact pins, so this run adopted that
            result instead of calling the child again. It carries the identifier the child committed
            then, which the gap call joins on exactly as it joins a fresh commit.
        FAILED: The child ran and produced no usable result. Its work is not reusable and it blocks
            the gap call.
        PARTIAL: The child ran and produced an incomplete result. A partial result is not a
            committed dependency, so it blocks the gap call exactly as a failure does.
        SKIPPED: The child was handed over and never ran, or the gap stage was prevented by a child
            that did not commit. Nothing was attempted, so nothing was spent.
        BUDGET_REFUSED: The admission refused the call before it was dispatched. It is distinct from
            `SKIPPED` because a caller may retry it once budget exists (plan §7.2).
    """

    COMMITTED = "committed"
    REUSED = "reused"
    FAILED = "failed"
    PARTIAL = "partial"
    SKIPPED = "skipped"
    BUDGET_REFUSED = "budget_refused"


class Strategy(StrEnum):
    """How a run sequences its children.

    Attributes:
        SERIAL: One child at a time, in the order job, candidate, gaps. It is the default and the
            fallback for every refused overlap.
        TWO_WAY: The job and candidate children outstanding together, joined by a single gap call
            once both committed. It needs two slots and the aggregate admission.
    """

    SERIAL = "serial"
    TWO_WAY = "two_way"


class SplitReason(StrEnum):
    """Closed labels a run reports for a fallback, a join refusal or a child's own disposition.

    The vocabulary is closed because a progress view and a benchmark report branch on it and a
    status read may show it: an open string would make both a guess, and would let a provider
    message or a model sentence reach a report that must carry neither.

    Attributes:
        BUDGET: The aggregate admission refused the overlap, or not even one call fits.
        RATE_LIMITED: The provider reported a rate limit, so no second simultaneous call is
            dispatched.
        TIMED_OUT: The provider reported a timeout, with the same consequence.
        CHILD_FAILED: A child failed, so the gap call could not join on it.
        CHILD_PARTIAL: A child returned a partial result, which is not a committed dependency.
        NOT_STARTED: A child the strategy handed over never ran.
        RECOVERED: A child was already committed under these pins, so no overlap was dispatched for
            it and the remaining work ran serially. It is not a failure: the requested shape was not
            needed because one child had nothing left to do.
    """

    BUDGET = "budget"
    RATE_LIMITED = "rate_limited"
    TIMED_OUT = "timed_out"
    CHILD_FAILED = "child_failed"
    CHILD_PARTIAL = "child_partial"
    NOT_STARTED = "not_started"
    RECOVERED = "recovered"


#: Every label a report may carry in `serial_fallback_reason`, by value.
_REASON_LABELS: Final[frozenset[str]] = frozenset(member.value for member in SplitReason)

#: Why each non-committed child status blocks the gap call, most specific child first.
_JOIN_REASONS: Final[Mapping[ChildStatus, str]] = {
    ChildStatus.FAILED: SplitReason.CHILD_FAILED,
    ChildStatus.PARTIAL: SplitReason.CHILD_PARTIAL,
    ChildStatus.SKIPPED: SplitReason.NOT_STARTED,
    ChildStatus.BUDGET_REFUSED: SplitReason.BUDGET,
}

#: The statuses a gap call may join on: a fresh commit and a child reused from an earlier run.
_JOINABLE_STATUSES: Final[frozenset[ChildStatus]] = frozenset(
    (ChildStatus.COMMITTED, ChildStatus.REUSED)
)

#: Shape one closed label has: lower snake case, at most sixty-four characters.
#:
#: A provider message, a prompt or a model sentence contains spaces, punctuation or capitals, so
#: nothing of the kind can be stored as a label even if a caller tried to.
_LABEL_PATTERN: Final[re.Pattern[str]] = re.compile(r"[a-z][a-z0-9_]{0,63}")

#: D03's closed reuse vocabulary, read from the alias so this module cannot drift from it.
_REUSE_REASONS: Final[frozenset[str]] = frozenset(get_args(ReuseReason.__value__))


@dataclass(frozen=True, slots=True)
class ChildOutcome:
    """What one child call ended as, with the identifier a committed child hands on.

    The value is what the injected executor reports back and what the strategy composes its report
    from, so it states its own consistency: a commit names the durable identifier the gap call joins
    on, and every other status states a closed label and no identifier at all.

    Attributes:
        stage: Which child settled.
        status: Closed status the call ended as.
        result_id: Durable identifier of the committed child's result, present exactly when the
            status is `COMMITTED` or `REUSED`. It is the value a gap call is joined on, so a status
            that commits nothing carries none — a partial or failed child has nothing another step
            may reuse.
        reason: Closed label explaining a status that is not `COMMITTED` or `REUSED`, or `None` for
            a child that settled with a result to join on. It is never provider text: the label is
            lower snake case with no whitespace, so a provider message, a prompt or a model sentence
            cannot be recorded as one.
        reuse_reason: D03's closed compatibility label when the run consulted the caller's existing
            work for this stage: `exact_match` for a reused child and the refusal label for one that
            had to be dispatched again. It is `None` when no candidate was supplied, and it is the
            same closed vocabulary D03 publishes, never free text.
    """

    stage: SplitStage
    status: ChildStatus
    result_id: str | None = None
    reason: str | None = None
    reuse_reason: ReuseReason | None = None

    def __post_init__(self) -> None:
        """Prove the outcome states one status over the identifier and label that status implies.

        Raises:
            ValueError: If a committed child names no durable result, if a committed child states a
                reason, if a child that did not commit names a result, if a child that did not
                commit names no closed label, if a reused child is not the one D03's eligible
                decision states, or if a recorded reuse label is outside D03's closed vocabulary.
        """
        if self.status is ChildStatus.REUSED:
            self._require_reused()
            return
        if self.status is ChildStatus.COMMITTED:
            self._require_committed()
        else:
            self._require_attempted_without_result()
        self._require_refusal_label()

    def _require_closed_reuse_label(self) -> None:
        """Require any recorded reuse reason to be one of D03's closed labels.

        Raises:
            ValueError: If the label is outside the published vocabulary. A provider message, a
                prompt or a model sentence contains spaces or capitals, so no such text can be
                recorded as a label even if a caller tried to.
        """
        if self.reuse_reason is None or self.reuse_reason in _REUSE_REASONS:
            return
        raise ValueError(
            "a recorded reuse reason is one of the compatibility vocabulary's closed labels, so no "
            "provider message, prompt or model sentence can be recorded as one."
        )

    def _require_committed(self) -> None:
        """Require a commit to carry its durable identifier and nothing else.

        Raises:
            ValueError: If the identifier is missing or blank, or if a reason accompanies the
                commit. Either would leave a caller unsure whether the child may be joined on.
        """
        if self.result_id is None or not self.result_id.strip():
            raise ValueError(
                "a committed child names the durable result identifier the gap call joins on; a "
                "commit with nothing to join on could not start the gap call."
            )
        if self.reason is not None:
            raise ValueError(
                "a committed child states no reason: it settled with a result to join on, and a "
                "label beside that result would read as doubt about it."
            )

    def _require_reused(self) -> None:
        """Require a reused child to keep its original identifier under D03's eligible label.

        Raises:
            ValueError: If the reused child names no durable result, states an outcome reason, or
                does not carry `exact_match`. A reused child settles with a result it committed when
                it first ran, and only D03's eligible decision may produce one.
        """
        self._require_closed_reuse_label()
        if self.result_id is None or not self.result_id.strip():
            raise ValueError(
                "a reused child keeps the durable result identifier it already committed; a reused "
                "child with nothing to join on would silently lose that history."
            )
        if self.reason is not None:
            raise ValueError(
                "a reused child states no outcome reason: it settled with the result it committed "
                "when it first ran, and a label beside that result would read as doubt about it."
            )
        if self.reuse_reason != "exact_match":
            raise ValueError(
                "a reused child carries the exact_match label of the eligible decision that "
                "adopted it; only D03's eligible decision may reuse a child."
            )

    def _require_refusal_label(self) -> None:
        """Require a recorded reuse label on a dispatched stage to be one of D03's refusals.

        Raises:
            ValueError: If the label is outside D03's closed vocabulary, or if it is `exact_match`
                on a stage that was dispatched. An eligible decision reuses its child instead of
                dispatching it, so that pair contradicts itself.
        """
        self._require_closed_reuse_label()
        if self.reuse_reason is None:
            return
        if self.reuse_reason == "exact_match":
            raise ValueError(
                "a dispatched child records a refusal label: an eligible decision reuses its child "
                "rather than dispatching it, so a dispatch labelled exact_match is a defect."
            )

    def _require_attempted_without_result(self) -> None:
        """Require a non-committed child to name a closed label and no result.

        Raises:
            ValueError: If a result identifier is present, or if the reason is missing or is not a
                closed label. A partial child with an identifier would read as reusable, and prose
                would leak provider or model text into the report.
        """
        if self.result_id is not None:
            raise ValueError(
                "a child that did not commit names no result identifier; only a committed child "
                "has a result the gap call may join, and a partial one would read as reusable."
            )
        if self.reason is None or _LABEL_PATTERN.fullmatch(self.reason) is None:
            raise ValueError(
                "a child that did not commit states why with a closed label: lower snake case, at "
                "most sixty-four characters, so no provider message, prompt or model sentence can "
                "be recorded as one."
            )


@dataclass(frozen=True, slots=True)
class SplitLimits:
    """The admission facts one run is decided on, all of them supplied by the caller.

    Nothing here is read from the environment, a ledger or a provider: the caller states what its
    budget seam admitted and what the provider last reported, so the decision is reproducible
    offline. The concurrency is not validated here, because `run_split` refuses a configuration it
    cannot run at entry — an invalid value is a caller defect, and the refusal names the strategy.

    Attributes:
        max_concurrent: Child calls the caller's executor may have outstanding at once. It must be 1
            or 2; a two-way run additionally needs 2.
        single_task_fits: Whether one call can be admitted at all. `False` means no child is
            dispatched and every stage is reported `BUDGET_REFUSED`.
        rate_limited: Whether the provider reported a rate limit, which forbids a second
            simultaneous call.
        timed_out: Whether the provider reported a timeout, with the same consequence.
    """

    max_concurrent: int
    single_task_fits: bool
    rate_limited: bool = False
    timed_out: bool = False


@dataclass(frozen=True, slots=True)
class RecoveryInputs:
    """What the caller already holds, keyed by stage, with its own pins.

    A resumed run starts from what the application's authorised read found, not from what this
    module could guess: each member is the pins the caller holds for that child plus the one
    candidate it read under its own owner and journey scope, or `None` when the caller holds nothing
    for that stage. The pairs travel as a whole so the handoff states what was considered rather
    than only what was decided, and nothing here is read from a store, a clock or a provider.

    Attributes:
        job: The advert child's pins and the candidate the caller read, or `None`.
        candidate: The candidate child's pins and the candidate the caller read, or `None`.
    """

    job: tuple[CompatibilityPins, ExistingWork] | None = None
    candidate: tuple[CompatibilityPins, ExistingWork] | None = None


@dataclass(frozen=True, slots=True)
class SplitReport:
    """One run's deterministic answer: its strategy, its three outcomes and what it observed.

    Attributes:
        strategy: The strategy the run applied, which is the fallback's when the request could not
            be honoured. A two-way request that fell back reports `SERIAL`, so a reader never has to
            combine two fields to learn how the children ran.
        outcomes: The job, candidate and gap outcomes in that fixed order, whatever order the
            executor settled them in.
        peak_outstanding: Largest number of child calls the run had outstanding at once, between 0
            and `MAX_CONCURRENT`. It is what the run's recorder observed, never an assumption.
        serial_fallback_reason: `None` when the run took the requested shape and started its gap
            call, otherwise the closed label naming why it did not: the aggregate admission was
            refused, the provider limited or timed out, a child did not commit, or a child was
            already committed under these pins so there was no overlap left to dispatch.
        gap_started: Whether the gap call was dispatched. `False` always accompanies a reason, so a
            silent gap stop is impossible.
    """

    strategy: Strategy
    outcomes: tuple[ChildOutcome, ...]
    peak_outstanding: int
    serial_fallback_reason: str | None
    gap_started: bool

    def __post_init__(self) -> None:
        """Refuse a report a caller could not act on honestly.

        Raises:
            ValueError: If the outcomes are not the three stages once each in report order, if the
                peak is outside what the plan allows, if the fallback reason is not a closed label,
                if a run that did not start gaps leaves that unexplained, or if the gap flag
                contradicts the gap outcome.
        """
        self._require_report_order()
        self._require_observed_peak()
        self._require_closed_reason()
        self._require_gap_disposition()

    def outcome(self, stage: SplitStage) -> ChildOutcome:
        """Return the outcome one stage settled as.

        Args:
            stage: Child to read; every report holds all three.

        Returns:
            The outcome recorded for that stage.

        Raises:
            ValueError: If the report holds no outcome for that stage. Every report states all
                three, so this is a composition defect rather than a run outcome.
        """
        for outcome in self.outcomes:
            if outcome.stage is stage:
                return outcome
        raise ValueError(f"the report holds no outcome for {stage.value}; every stage is settled")

    def _require_report_order(self) -> None:
        """Require one outcome per stage in the plan's fixed order.

        Raises:
            ValueError: If a stage is missing, repeated or out of order. The order is what makes two
                runs comparable whatever order they settled in.
        """
        if tuple(outcome.stage for outcome in self.outcomes) == REPORT_ORDER:
            return
        raise ValueError(
            "a split report states the job, candidate and gap outcomes once each, in that order, "
            "independent of the order the executor settled them."
        )

    def _require_observed_peak(self) -> None:
        """Require the observed peak to lie inside the concurrency the plan allows.

        Raises:
            ValueError: If the peak is negative or exceeds `MAX_CONCURRENT`. A larger number would
                describe a third simultaneous call the strategy must never dispatch.
        """
        if 0 <= self.peak_outstanding <= MAX_CONCURRENT:
            return
        raise ValueError(
            f"peak_outstanding is between 0 and {MAX_CONCURRENT}: plan §3 allows at most two "
            "outstanding provider tasks for this parent, so a larger count describes a dispatch "
            "this strategy never makes."
        )

    def _require_closed_reason(self) -> None:
        """Require the fallback reason to be absent or one of the module's own labels.

        Raises:
            ValueError: If the reason is not a member of `SplitReason`. A report carries no provider
                text, and its reason is the module's own vocabulary rather than a caller's.
        """
        if self.serial_fallback_reason is None:
            return
        if self.serial_fallback_reason in _REASON_LABELS:
            return
        raise ValueError(
            "a split report names its fallback with one of the module's closed labels; a report "
            "carries no provider message, prompt or model text."
        )

    def _require_gap_disposition(self) -> None:
        """Require the gap flag, the gap outcome and the reason to agree with each other.

        Raises:
            ValueError: If a run that did not start gaps leaves the reason unstated, if the gap
                outcome claims a status the run cannot have reached, or if a started gap call is
                reported as the budget refusal that precedes a dispatch.
        """
        gaps = self.outcomes[2].status
        if self.gap_started:
            if gaps is ChildStatus.BUDGET_REFUSED:
                raise ValueError(
                    "a started gap call is never reported as a budget refusal; the refusal is the "
                    "decision not to dispatch, and it cannot accompany a dispatch."
                )
            return
        if self.serial_fallback_reason is None:
            raise ValueError(
                "a run that did not start gaps names why in serial_fallback_reason; a silent gap "
                "stop and a serial fallback would otherwise be indistinguishable."
            )
        if gaps not in (ChildStatus.SKIPPED, ChildStatus.BUDGET_REFUSED):
            raise ValueError(
                "a run that did not start gaps reports the gap stage as skipped or refused; any "
                "other status would describe a call that ran."
            )


class SplitRecorder:
    """Count the child calls one run had outstanding, written by whoever dispatched them.

    The module holds no lock and starts no thread, so it cannot observe concurrency by itself: the
    injected executor is the only code that knows when a child call is launched and when it settles.
    A recorder is the one value both sides share. `run_split` builds one when the caller supplies
    none, marks each callable it hands over and reports the peak it recorded; a caller that supplies
    one binds the same instance to its executor, which calls `started` when it launches a child and
    `finished` when it joins it. Either way there is exactly one writer, so no lock is needed and
    none is held — and an executor written by the caller is described by its own events rather than
    by the strategy's expectation.

    Attributes:
        peak: Largest number of calls the writer had outstanding at once.
        outstanding: Calls started and not finished yet.
        dispatched: Stages started, in the order they were reported.
        settled: Stages finished, in the order they were reported.
    """

    __slots__ = ("_dispatched", "_peak", "_running", "_settled")

    def __init__(self) -> None:
        """Start an empty record: nothing dispatched, nothing outstanding, a peak of zero."""
        self._running: set[SplitStage] = set()
        self._peak = 0
        self._dispatched: list[SplitStage] = []
        self._settled: list[SplitStage] = []

    def started(self, stage: SplitStage) -> None:
        """Record that one child call was launched.

        Args:
            stage: Child that is now outstanding.

        Raises:
            ValueError: If a call for that stage is already outstanding. One stage has one call in
                flight at a time, and a second would inflate the peak with work never dispatched.
        """
        if stage in self._running:
            raise ValueError(
                "one child stage is outstanding at most once at a time; a second launch for a "
                "stage still in flight describes a peak this run never had."
            )
        self._running.add(stage)
        self._dispatched.append(stage)
        self._peak = max(self._peak, len(self._running))

    def finished(self, stage: SplitStage) -> None:
        """Record that one child call settled.

        Args:
            stage: Child that is no longer outstanding.

        Raises:
            ValueError: If that stage has no call outstanding, which would make the count describe
                work the run never dispatched.
        """
        if stage not in self._running:
            raise ValueError(
                "a child call finishes after it starts and once; an unmatched finish would "
                "describe work the run never dispatched."
            )
        self._running.discard(stage)
        self._settled.append(stage)

    @property
    def peak(self) -> int:
        """Return the largest number of calls that were outstanding at once."""
        return self._peak

    @property
    def outstanding(self) -> int:
        """Return how many child calls are outstanding now."""
        return len(self._running)

    @property
    def dispatched(self) -> tuple[SplitStage, ...]:
        """Return every stage the writer launched, in the order it reported them."""
        return tuple(self._dispatched)

    @property
    def settled(self) -> tuple[SplitStage, ...]:
        """Return every stage the writer saw finish, in the order it reported them."""
        return tuple(self._settled)


#: One child call the strategy hands to the injected executor; the module never calls it itself.
type ChildCall = Callable[[], ChildOutcome]

#: The injected executor: it runs a batch of at most `max_concurrent` child calls and reports one
#: outcome per call it ran, in whatever order it settled them.
type ChildExecutor = Callable[[Sequence[ChildCall]], Sequence[ChildOutcome]]


def _ignore(stage: SplitStage, status: ChildStatus) -> None:
    """Do nothing with one observed stage, which is the observer's default.

    Args:
        stage: Child that settled.
        status: Status it settled as.
    """


def run_split(
    *,
    strategy: Strategy,
    limits: SplitLimits,
    pins: CompatibilityPins | None = None,
    recovery: RecoveryInputs | None = None,
    execute_job: ChildCall,
    execute_candidate: ChildCall,
    execute_gaps: Callable[[str, str], ChildOutcome],
    admit: Callable[[tuple[SplitStage, ...]], bool],
    execute: ChildExecutor,
    observe: Callable[[SplitStage, ChildStatus], None] = _ignore,
    recorder: SplitRecorder | None = None,
) -> SplitReport:
    """Run one review's children under the requested strategy and report what the run became.

    The decisions happen in a fixed order, so a caller can predict which one a given set of facts
    reaches: the concurrency is validated, the caller's already-committed children are selected (or
    refused with a closed reason), a run that cannot admit even one of the remaining calls is
    refused whole, a known provider limit forbids the overlap, the aggregate admission is asked for
    the `(job, candidate)` pair that is actually left to dispatch, and only then is anything
    dispatched. Serial is what remains.

    Args:
        strategy: Strategy the caller asked for. `TWO_WAY` needs `max_concurrent == 2`.
        limits: Admission facts of the run: the concurrency, whether one call fits and whether the
            provider reported a rate limit or timeout.
        pins: The pins both children of this review share, which is what each recovery candidate is
            judged against. It is required as soon as `recovery` names a candidate and unused by a
            run that resumes nothing.
        recovery: What the caller already holds, keyed by stage, or `None` for a fresh run. A
            compatible, current, authorised committed child is adopted under its original result
            identifier and that stage's executable is never called.
        execute_job: The advert child call.
        execute_candidate: The candidate child call.
        execute_gaps: The gap call, which receives the two durable child result identifiers — the
            stored one for a reused child — and is called only when both children committed or were
            reused.
        admit: Aggregate budget admission for the two-way pair. It is consulted once, before either
            child is dispatched, and only when both children still need a call: a serial run's
            single-call admission is `limits.single_task_fits`, and a recovered child needs none.
        execute: The caller's executor, which receives at most `max_concurrent` callables in one
            dispatch, in report order, and reports one outcome per call it ran.
        observe: Observer called once per stage that settled, in the order the run settled them,
            which is what a progress view shows. The default does nothing.
        recorder: Recorder the caller's executor writes, or `None` for one the module writes from
            its own dispatch. Exactly one side writes it, so no lock is needed.

    Returns:
        One report holding the applied strategy, the three outcomes in report order, the observed
        peak, the closed fallback reason when the request was not honoured, and whether the gap call
        started.

    Raises:
        ValueError: If `max_concurrent` is neither 1 nor 2, if a two-way run asks for one slot, if a
            recovery candidate is supplied without the pins to judge it, or if the executor reports
            an outcome the batch could not have produced.
    """
    _require_supported(strategy, limits)
    reused, refused = _select(pins, recovery)
    observed = SplitRecorder() if recorder is None else recorder
    owned = observed if recorder is None else None
    if not limits.single_task_fits:
        return _nothing_fits(reused, refused, observed, observe)
    applied, fallback = _applied(strategy, limits, admit, overlap=not reused)
    settled = _children(
        applied,
        reused,
        refused,
        {SplitStage.JOB: execute_job, SplitStage.CANDIDATE: execute_candidate},
        execute=execute,
        recorder=owned,
        observe=observe,
    )
    job = settled[SplitStage.JOB]
    candidate = settled[SplitStage.CANDIDATE]
    gaps, gap_started = _join(
        job, candidate, execute_gaps, execute=execute, recorder=owned, observe=observe
    )
    reason = fallback
    if reason is None and not gap_started:
        reason = _join_reason(job, candidate)
    return SplitReport(
        strategy=applied,
        outcomes=(job, candidate, gaps),
        peak_outstanding=observed.peak,
        serial_fallback_reason=reason,
        gap_started=gap_started,
    )


def _select(
    pins: CompatibilityPins | None,
    recovery: RecoveryInputs | None,
) -> tuple[dict[SplitStage, ChildOutcome], dict[SplitStage, ReuseReason]]:
    """Select every compatible committed child before a single call is dispatched.

    The question is D03's, asked unchanged: the same pins, the same eligibility rules and the same
    closed reasons. A stage whose candidate is eligible becomes `REUSED` and keeps the identifier it
    already committed; every other stage is dispatched normally and carries the refusal label, so a
    report says why the work was redone rather than leaving a reader to guess.

    Args:
        pins: The pins both children of this review share, or `None` when nothing is resumed.
        recovery: What the caller already holds, keyed by stage, or `None`.

    Returns:
        The reused outcome by stage, and the closed refusal reason by the stage it was refused for.

    Raises:
        ValueError: If a candidate was supplied without the pins to judge it. That is a composition
            defect: nothing could be decided, and dispatching anyway would redo committed work.
    """
    reused: dict[SplitStage, ChildOutcome] = {}
    refused: dict[SplitStage, ReuseReason] = {}
    if recovery is None:
        return reused, refused
    held = ((SplitStage.JOB, recovery.job), (SplitStage.CANDIDATE, recovery.candidate))
    for stage, candidate in held:
        if candidate is None:
            continue
        if pins is None:
            raise ValueError(
                "a recovery selection needs the pins both children share: without them no "
                "compatibility question can be asked, and dispatching anyway would redo work the "
                "caller already holds."
            )
        decision = assess_reuse(pins, candidate[1])
        if not decision.eligible:
            refused[stage] = decision.reason
            continue
        reused[stage] = ChildOutcome(
            stage, ChildStatus.REUSED, decision.run_id, None, decision.reason
        )
    return reused, refused


def _children(
    strategy: Strategy,
    reused: Mapping[SplitStage, ChildOutcome],
    refused: Mapping[SplitStage, ReuseReason],
    calls: Mapping[SplitStage, ChildCall],
    *,
    execute: ChildExecutor,
    recorder: SplitRecorder | None,
    observe: Callable[[SplitStage, ChildStatus], None],
) -> dict[SplitStage, ChildOutcome]:
    """Run only the extraction children that the caller's committed work does not already satisfy.

    A reused child settles before anything is dispatched: it keeps its stored identifier, is
    reported once to the observer and never reaches the executor, so a resumed run cannot redo it.
    The rest are dispatched together or one at a time exactly as D04 decided.

    Args:
        strategy: Strategy this run applies.
        reused: The children already committed under these pins, by stage.
        refused: D03's refusal label for each candidate that had to be dispatched again.
        calls: The callable each stage runs, by stage.
        execute: Injected executor.
        recorder: Recorder the module owns, or `None` when the caller's executor owns it.
        observe: Observer called once per settled stage.

    Returns:
        One outcome per extraction child, by stage.
    """
    settled: dict[SplitStage, ChildOutcome] = {}
    pending: list[tuple[SplitStage, ChildCall]] = []
    for stage in (SplitStage.JOB, SplitStage.CANDIDATE):
        recovered = reused.get(stage)
        if recovered is not None:
            observe(stage, recovered.status)
            settled[stage] = recovered
            continue
        pending.append((stage, calls[stage]))
    batches: tuple[tuple[tuple[SplitStage, ChildCall], ...], ...] = (
        (tuple(pending),)
        if strategy is Strategy.TWO_WAY and pending
        else tuple((call,) for call in pending)
    )
    for batch in batches:
        for outcome in _dispatch(batch, execute=execute, recorder=recorder, observe=observe):
            settled[outcome.stage] = _with_refusal(outcome, refused)
    return settled


def _with_refusal(outcome: ChildOutcome, refused: Mapping[SplitStage, ReuseReason]) -> ChildOutcome:
    """Record D03's closed refusal label on a child that had to be dispatched again.

    Args:
        outcome: What the executor reported for one stage.
        refused: The closed refusal reason per stage whose candidate was ineligible.

    Returns:
        The outcome unchanged when nothing was consulted for that stage, otherwise the same outcome
        carrying the refusal label. Its status, identifier and reason stay the executor's own, so
        only the compatibility question is answered here.
    """
    reason = refused.get(outcome.stage)
    if reason is None:
        return outcome
    return replace(outcome, reuse_reason=reason)


def _join(
    job: ChildOutcome,
    candidate: ChildOutcome,
    execute_gaps: Callable[[str, str], ChildOutcome],
    *,
    execute: ChildExecutor,
    recorder: SplitRecorder | None,
    observe: Callable[[SplitStage, ChildStatus], None],
) -> tuple[ChildOutcome, bool]:
    """Start the gap child only when both extractions committed, and report the alternative.

    Args:
        job: The advert child's outcome.
        candidate: The candidate child's outcome.
        execute_gaps: The gap call, joined on both committed result identifiers.
        execute: Injected executor the single gap callable is dispatched to.
        recorder: Recorder the module owns, or `None` when the caller's executor owns it.
        observe: Observer called once for the gap stage.

    Returns:
        The gap outcome and whether the gap call was dispatched. A run that cannot join dispatches
        nothing further and reports the gap stage as `SKIPPED` with the label naming the child that
        did not commit.
    """
    identifiers = _joined_identifiers(job, candidate)
    if identifiers is None:
        reason = _join_reason(job, candidate)
        skipped = ChildOutcome(SplitStage.GAPS, ChildStatus.SKIPPED, None, reason)
        observe(SplitStage.GAPS, ChildStatus.SKIPPED)
        return skipped, False
    job_id, candidate_id = identifiers

    def gap_call() -> ChildOutcome:
        """Run the gap child over the two committed result identifiers."""
        return execute_gaps(job_id, candidate_id)

    gaps = _dispatch(
        ((SplitStage.GAPS, gap_call),), execute=execute, recorder=recorder, observe=observe
    )[0]
    return gaps, True


def _joined_identifiers(job: ChildOutcome, candidate: ChildOutcome) -> tuple[str, str] | None:
    """Return the two durable identifiers a gap call joins on, or `None` when one is missing.

    Args:
        job: The advert child's outcome.
        candidate: The candidate child's outcome.

    Returns:
        Both identifiers when both children settled with a durable result — a fresh commit or a
        child reused from an earlier run — otherwise `None`. The pair is read from the outcomes
        rather than from any identifier the caller supplied, so a gap call is joined on exactly what
        was committed, including the original identifier of a reused child.
    """
    job_id = job.result_id if job.status in _JOINABLE_STATUSES else None
    candidate_id = candidate.result_id if candidate.status in _JOINABLE_STATUSES else None
    if job_id is None or candidate_id is None:
        return None
    return job_id, candidate_id


def _join_reason(job: ChildOutcome, candidate: ChildOutcome) -> str:
    """Return the label naming why the gap call could not start.

    Args:
        job: The advert child's outcome.
        candidate: The candidate child's outcome.

    Returns:
        The label of the first child, in report order, that did not commit: `child_failed`,
        `child_partial`, `not_started` or `budget`.
    """
    for outcome in (job, candidate):
        reason = _JOIN_REASONS.get(outcome.status)
        if reason is not None:
            return reason
    raise ValueError(
        "the gap call was refused although both children committed; a join decision that drops a "
        "committed dependency is a defect rather than a run outcome."
    )


def _applied(
    strategy: Strategy,
    limits: SplitLimits,
    admit: Callable[[tuple[SplitStage, ...]], bool],
    *,
    overlap: bool,
) -> tuple[Strategy, str | None]:
    """Decide the strategy this run applies, and why it differs from the requested one.

    A child the caller already committed is not dispatched, so an overlap over it would reserve
    admission for a provider call that never happens: a resumed run therefore applies serial and
    names recovery rather than asking the aggregate budget for a pair it no longer has. When both
    children still need a call, a known rate limit or timeout is read before the admission, because
    asking the aggregate budget to admit an overlap the provider cannot serve would reserve for a
    call that will not run. A refused admission then falls back to serial, which the caller has
    already stated is possible through `SplitLimits.single_task_fits`.

    Args:
        strategy: Strategy the caller asked for.
        limits: Admission facts of the run.
        admit: Aggregate admission callback, consulted for a two-way request only.
        overlap: Whether both children still need a call, which is the only case an overlap serves.

    Returns:
        The strategy the run applies, and `None` or the closed label naming the fallback.
    """
    if strategy is Strategy.SERIAL:
        return Strategy.SERIAL, None
    if not overlap:
        return Strategy.SERIAL, SplitReason.RECOVERED
    limited = _provider_limit(limits)
    if limited is not None:
        return Strategy.SERIAL, limited
    if admit((SplitStage.JOB, SplitStage.CANDIDATE)):
        return Strategy.TWO_WAY, None
    return Strategy.SERIAL, SplitReason.BUDGET


def _provider_limit(limits: SplitLimits) -> str | None:
    """Return the provider limit that forbids a second simultaneous call, if one applies.

    Args:
        limits: Admission facts of the run.

    Returns:
        `rate_limited` or `timed_out`, or `None` when neither applies. A run reporting both is
        labelled `rate_limited`: both forbid the overlap, and a rate limit is the provider's own
        statement that further calls will be refused.
    """
    if limits.rate_limited:
        return SplitReason.RATE_LIMITED
    if limits.timed_out:
        return SplitReason.TIMED_OUT
    return None


def _nothing_fits(
    reused: Mapping[SplitStage, ChildOutcome],
    refused: Mapping[SplitStage, ReuseReason],
    observed: SplitRecorder,
    observe: Callable[[SplitStage, ChildStatus], None],
) -> SplitReport:
    """Report a run that could not admit even one child call, having dispatched nothing.

    A child the caller already committed needs no admission, so it keeps its `REUSED` outcome here:
    a resumed run never reports committed work as something it could not pay for. Every stage that
    still needed a call is refused whole.

    Args:
        reused: The children already committed under these pins, by stage.
        refused: D03's refusal label for each candidate that would have been dispatched again.
        observed: The run's recorder, whose peak stays zero because nothing was dispatched.
        observe: Observer called once per stage, in report order.

    Returns:
        A serial report in which every stage that still needed a call is `BUDGET_REFUSED` with the
        `budget` label and the gap call did not start (plan §3, "otherwise report budget
        exhaustion").
    """
    outcomes: list[ChildOutcome] = []
    for stage in REPORT_ORDER:
        recovered = reused.get(stage)
        if recovered is not None:
            outcomes.append(recovered)
            continue
        refused_outcome = ChildOutcome(stage, ChildStatus.BUDGET_REFUSED, None, SplitReason.BUDGET)
        outcomes.append(_with_refusal(refused_outcome, refused))
    for outcome in outcomes:
        observe(outcome.stage, outcome.status)
    return SplitReport(
        strategy=Strategy.SERIAL,
        outcomes=tuple(outcomes),
        peak_outstanding=observed.peak,
        serial_fallback_reason=SplitReason.BUDGET,
        gap_started=False,
    )


def _dispatch(
    batch: tuple[tuple[SplitStage, ChildCall], ...],
    *,
    execute: ChildExecutor,
    recorder: SplitRecorder | None,
    observe: Callable[[SplitStage, ChildStatus], None],
) -> tuple[ChildOutcome, ...]:
    """Run one batch of child calls through the injected executor and settle every stage.

    The batch is never longer than `MAX_CONCURRENT`, and the module holds no lock while the executor
    runs: it marks the calls it dispatched, waits for the outcomes and then reads them.

    Args:
        batch: Stage and callable pairs, in report order.
        execute: The caller's executor, which receives the callables in the same order.
        recorder: Recorder the module owns, or `None` when the caller's executor is the only writer.
        observe: Observer called once per stage, in the order the stage settled.

    Returns:
        One outcome per stage in batch order. A callable the executor never ran has no outcome and
        is reported `SKIPPED` with the `not_started` label: the strategy handed the work over and
        the executor did not launch it.

    Raises:
        ValueError: If the executor returns an outcome for a stage outside the batch, returns two
            outcomes for one stage, or returns more outcomes than the batch holds. An executor that
            raises propagates its own failure, because a child's failure is an outcome and not an
            exception.
    """
    if recorder is not None:
        for stage, _ in batch:
            recorder.started(stage)
    try:
        returned = execute(tuple(call for _, call in batch))
    finally:
        if recorder is not None:
            for stage, _ in batch:
                recorder.finished(stage)
    settled = _index_returned(returned, batch)
    for reported in settled.values():
        observe(reported.stage, reported.status)
    outcomes: list[ChildOutcome] = []
    for stage, _ in batch:
        outcome = settled.get(stage)
        if outcome is None:
            unreported = ChildOutcome(stage, ChildStatus.SKIPPED, None, SplitReason.NOT_STARTED)
            observe(stage, unreported.status)
            outcomes.append(unreported)
            continue
        outcomes.append(outcome)
    return tuple(outcomes)


def _index_returned(
    returned: Sequence[ChildOutcome],
    batch: tuple[tuple[SplitStage, ChildCall], ...],
) -> dict[SplitStage, ChildOutcome]:
    """Index one executor's outcomes by stage, refusing a result the batch could not have produced.

    Args:
        returned: Outcomes the injected executor reported, in whatever order it settled them.
        batch: The stage and callable pairs it was handed.

    Returns:
        Stage to outcome, keeping the executor's own order, which is the order a progress view saw.

    Raises:
        ValueError: If an outcome names a stage outside the batch, if one stage is reported twice,
            or if the executor reported more outcomes than the batch holds.
    """
    stages = tuple(stage for stage, _ in batch)
    if len(returned) > len(stages):
        raise ValueError(
            "the executor reported more outcomes than the dispatch held; a report cannot describe "
            "child work this run never dispatched."
        )
    indexed: dict[SplitStage, ChildOutcome] = {}
    for outcome in returned:
        if outcome.stage not in stages:
            raise ValueError(
                "the executor reported an outcome for a stage outside the dispatch it was handed; "
                "one batch holds its own children and nothing else."
            )
        if outcome.stage in indexed:
            raise ValueError(
                "the executor reported two outcomes for one stage; one child call settles once, "
                "and a second would make the report a guess."
            )
        indexed[outcome.stage] = outcome
    return indexed


def _require_supported(strategy: Strategy, limits: SplitLimits) -> None:
    """Refuse a concurrency this strategy cannot run, before anything is dispatched.

    Args:
        strategy: Strategy the caller asked for.
        limits: Admission facts of the run.

    Raises:
        ValueError: If `max_concurrent` is neither 1 nor 2, or if a two-way run asks for one slot.
            The repository's typed `ContractValidationError` is the refusal for a supplied document
            (D-06); a strategy and an executor that disagree about concurrency are a composition
            defect, which the engines refuse with `ValueError` — the choice `LiveBudgetGuard` makes
            for a misconfigured cap.
    """
    if limits.max_concurrent not in (1, MAX_CONCURRENT):
        raise ValueError(
            f"max_concurrent is 1 or {MAX_CONCURRENT}: plan §3 allows at most two outstanding "
            "provider tasks for this parent, and a third simultaneous call is never dispatched."
        )
    if strategy is Strategy.TWO_WAY and limits.max_concurrent != TWO_WAY_CONCURRENCY:
        raise ValueError(
            "a two-way run needs two child slots, so max_concurrent must be 2; ask for the serial "
            "strategy to run the children one at a time rather than silently serialising this one."
        )
