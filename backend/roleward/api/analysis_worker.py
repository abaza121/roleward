"""One bounded executor for queued analysis jobs: claim, dispatch, publish, release.

INF-A03 admits durable work and answers `202`, but nothing claimed it; this module is the one
executor that does. It owns no extraction rule, no validation rule, no commit rule and no retry
policy: a tick claims one eligible queue row, reads the operation run that row names, and hands the
run identifier and its exact pinned inputs to the typed analysis service, which is the same code the
synchronous route executes. What this module adds is the lifecycle around that call — the claim, the
phase boundaries the work actually crosses, and the honest terminal state — so a reload sees where
the work is rather than guessing.

One dispatch per claim
----------------------
`AnalysisWorkItemStore.claim_next` decides which row a tick may run, inside one `BEGIN IMMEDIATE`
and fenced by an increasing attempt generation. A second claimant therefore receives `None` instead
of a duplicate dispatch, and it receives it as an ordinary empty poll rather than an error, because
an idle worker is not a conflict. The lease token and generation this claim was given are the fence
every later write of the same tick is compared with: a claimant whose lease lapsed, whose row was
reclaimed, or whose row was deleted writes nothing at all — it does not publish `complete`, and it
does not publish an error on somebody else's row.

Phases at the boundaries the attempt really crosses
---------------------------------------------------
Where the work is, as the status route renders it:

* `loading_inputs` is published before the service resolves the pinned snapshot, which is the first
  thing the attempt does;
* `requesting_model`, `validating` and `committing` are published by the executor through the
  service's phase observer at the three boundaries the typed extraction composition exposes — the
  request, the check of the accepted analysis against the records it mints, and the commit. The
  worker never decides what those boundaries mean; it only publishes the ones it is told about.
* `complete`/`ready` is published after the service's own commit path stored the result,
  `failed` with the service's closed error code when a typed failure ended the attempt, and
  `interrupted` when a durable dispatch marker exists without a committed receipt.

A run that already holds an `analysis_committed` checkpoint is re-rendered from its stored proposal
and publishes no phase at all: there is no provider call to place, and the render is one projection.
Rendering is not regenerating — the worker never asks a model for an analysis it already owns.

The dispatch marker, the hold and the settlement
-----------------------------------------------
A tick that is about to call a provider does two things before the call, in this order, and never
one without the other. It asks the reservation port (`SpendReservationPort.reserve`) to hold the
worst case of the call, and it stamps `dispatch_started_at` on the row through one fenced registry
transaction that also proves the row still carries exactly the hold the port just admitted. The hold
is written by the port's own short `BEGIN IMMEDIATE`, the marker by the registry's, and the marker
transaction refuses to write unless the stored hold identifier equals the one the port answered — so
a marker can never exist for a call nobody budgeted, and a caller whose hold was refused never
reaches the marker. A refusal is a closed outcome, not an exception: `insufficient_budget` (and a
serial scope with no room) publishes `failed` with `BUDGET_EXCEEDED`, `scope_is_serial` is taken as
the serial admission this one-call-per-tick executor already is, and an `unknown` row publishes
nothing because the port cannot see the row the claim still holds.

After the call the tick settles the hold exactly once. A call whose request boundary was crossed is
settled with `usage_known=False`, because this worker holds no recorded charge and the provider may
have billed for a call it never saw return; a call that never left settles the known charge of zero.
A second settlement of the same identifier answers `unknown` at the port and changes nothing, so a
claim that is retried or recovered cannot charge one call twice.

The settlement is half of the record: the other half is one ledger row
--------------------------------------------------------------------
A hold alone leaves the budget looking untouched, because admission counts recorded spend from the
`spend_ledger` and a hold is not a ledger row: a dispatch that settled without writing one read as
"this owner has spent nothing", and the next dispatch could take the allocation the first one had
already used (INF-A05R). Every settlement this worker closes for a call that crossed the request
boundary therefore appends exactly one ledger row for the run the dispatch belonged to, from the
run's own stored usage: a provider-reported cost is `reported` at that amount, reported token counts
are `estimated` at the published rates, and anything less is `unknown` with no figure, which the
budget read charges at the per-call ceiling instead of as free. The row is written in its own short
transaction after the settlement and outside the provider call, a call that never left records
nothing because nobody could have billed it, and a settlement the port answers `unknown` to records
nothing either — so one dispatched call costs exactly one row.

An interrupted dispatch is not a retry
---------------------------------------
An expired `running` row that carries a marker and no `analysis_committed` receipt is *interrupted*,
not reclaimable execution: the attempt may have been billed and vanished, so the tick marks the row
`interrupted`, clears the lease and settles any open hold as unknown (`spent_micros=None`, which the
port records at the hold's ceiling). An expired `running` row with no marker is ordinary abandoned
execution; the next claim runs it. Recovery happens only in a worker tick: no read route claims,
marks, settles or dispatches anything, so a reload or a status poll can never start a provider call
and can never decide that an unresolved dispatch was free.

What this executor deliberately does not do
------------------------------------------
A `job` row and a `review` parent are the two families this executor claims. A review parent is run
by the three-stage review executor below; a child of a review is claimed by name and never by a
poll. The budget admission is optional at construction (`DispatchBudget`): the lifespan composition
does not yet pass a configured port, and a worker built without one writes the dispatch marker and
settles nothing rather than inventing a ceiling. The lease is not renewed while the provider call is
in flight — nor while a review's three children run — so the configured lease must outlast one
bounded call or one whole review; a claimant that does outlive its lease simply cannot publish,
which is the fence this card proves.

A review parent runs three child stages, not one operation
----------------------------------------------------------
A review parent's own run reserves the pins; the work is three child stages, each of which is an
analysis of its own. Claiming the parent therefore runs INF-D04's strategy (`run_split`) over three
child rows the parent creates — `job`, `candidate` and `gaps`, each with `parent_work_item_id`, its
own attempt run identifier and no lease until it is dispatched. The children are the durable record
of progress: each is claimed by name, publishes the phase it reached, and names the run it committed
through when it settles, so a status read renders the steps and a later attempt resumes by stage
instead of re-appending rows or re-paying for stages that already committed.

**The strategy is the engine's.** `AnalysisWorker` decides nothing about sequencing: it asks
`run_split` for one run, hands it the three callables, the aggregate admission callback and a child
executor, and persists what the report says. `Strategy.SERIAL` is the default and the only strategy
the application composes; `Strategy.TWO_WAY` is opt-in through `ReviewOptions.two_way_enabled` (the
`ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED` setting) and is reported as unmeasured until CP-INFER-3.
Two-way dispatch needs the aggregate admission: with no `DispatchBudget` composed, the admit
callback answers no and the run falls back to serial, which is exactly the plan's rule that
parallel live work needs an atomic overlap reservation.

**A stage is an admission, a call and a settlement.** Each child callable claims its own row, takes
its own spend hold and writes its own dispatch marker before the provider boundary, executes the
same typed service entry point the synchronous route uses (`analyse_job`, `analyse_candidate`,
`start_gaps`), settles the hold once, and reports a closed child outcome. The observer then
publishes the terminal state through the same fenced `publish`. No write transaction spans a
provider call, so a status read answers while a review is in flight.

**Recovery reuses committed work instead of redoing it.** Before anything is dispatched the review
reads its own pins and, per extraction stage, the child row and the run that row names, and hands
the strategy `RecoveryInputs`: a child that is complete, has committed its result, is still
authorised and was analysed under these exact pins is adopted with the identifier it committed
then, its
executable never runs, and the gap stage joins the stored identifiers. A child that was
re-dispatched, or whose pin moved, deleted or was withdrawn, is not reusable and runs again under
the authorised pin. The gap stage is idempotent on the same pins, so a restart after the gap commit
re-renders the stored result through the run's own replay and makes no provider call.

**The parent's own run is a reservation, not a result.** Its `operation_runs` row stays reserved:
the workflow reports through the queue row, which is what a status read renders, and the durable
results are the three children's runs. Nothing reads the parent run as a result, so no second
result document is invented for it.

**A parent's state is the workflow's outcome.** `complete` when the gap stage committed or was
adopted, `partial` when a stage reported a partial result, and `failed` with the closed code of the
first stage that could not settle. `steps.gaps` is `skipped` exactly when the strategy prevented the
gap call, and a child that a sibling's failure prevented reports it truthfully instead of a silent
absence. A dispatch that never resolved is reported `interrupted` rather than re-run, which is the
state an explicit retry continues from.

The result document is committed under the reserved run identifier, so the records the analysis
derived are readable through the existing record routes. Reading the rendered *document* of a
reserved run through the synchronous detail route is not part of this card: that route still
requires the run's operation to be `analyse_job` while the admission records
`analysis_operation:job`, and mapping the two belongs to the card that binds the queued path's
client. Until that mapping lands, the pinned entry point is the one reader of the document.

Failure, deletion and no private data
-------------------------------------
A typed failure is recorded on the run by the service's own path and published as the row's closed
`error_code`; nothing here quotes a message, a prompt, a provider reply or source text, and the row
it writes holds none of them either. A run or queue row deleted in flight is not an outcome to
publish: the cascade already removed the row, so the tick returns with no state and the worker keeps
polling. Every write is one short transaction that never spans the provider call, which is why a
status read answers while the model request is in flight.

The loop is bounded by the caller's stop event and its idle poll: no timer, no thread pool, no
scheduler. `run` is the thread target the application lifespan starts, and only when its setting is
enabled — the default deployment starts no worker and keeps the synchronous analysis path exactly as
it was.
"""

from __future__ import annotations

import logging
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import ROUND_CEILING, Decimal
from typing import Final, Protocol, cast

from roleward.adapters.persistence.spend_reservations import (
    CallKind,
    ReservationRequest,
    SpendReservationPort,
)
from roleward.adapters.persistence.sqlite.analysis_runs import (
    REQUEST_KEY,
    AnalysisRunStage,
    SqliteAnalysisRuns,
    StoredAnalysisRun,
)
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    StaleLeaseFailure,
    WorkItemKind,
    WorkItemPhase,
    WorkItemStage,
    WorkItemState,
)
from roleward.api.analysis import (
    AnalyseSnapshotPayload,
    AnalysisService,
    PinnedPhase,
    ReviewSignature,
)
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Usage
from roleward.engine.contracts.ids import RunId
from roleward.engine.contracts.live import MICRO_USD_PER_USD, SpendBasis, SpendRecord
from roleward.engine.contracts.scope import Scope
from roleward.engine.ports.store import payload_content_hash
from roleward.engine.runtime.analysis_reuse import (
    CompatibilityPins,
    ExistingWork,
    ExistingWorkStatus,
    SourcePin,
)
from roleward.engine.runtime.analysis_split import (
    ChildCall,
    ChildExecutor,
    ChildOutcome,
    ChildStatus,
    RecoveryInputs,
    SplitLimits,
    SplitReason,
    SplitRecorder,
    SplitReport,
    SplitStage,
    Strategy,
    run_split,
)
from roleward.engine.runtime.errors import NotFoundFailure, RolewardError
from roleward.engine.runtime.llm_pricing import price_micro_usd

#: Logger this module's records are written to, including the lifespan's start-up skip.
ANALYSIS_WORKER_LOGGER_NAME: Final[str] = "roleward.api.analysis_worker"

#: Logger the one background loop reports an unexpected tick failure on.
#:
#: It records the exception's class name and nothing else: a driver message can carry a statement, a
#: path or a stored value, and no worker record may become a place where those reach a log.
_LOGGER: Final[logging.Logger] = logging.getLogger(ANALYSIS_WORKER_LOGGER_NAME)

#: Event name one tick that failed outside the typed vocabulary reports.
ANALYSIS_WORKER_TICK_FAILED_EVENT: Final[str] = "analysis.worker.tick_failed"

#: Name prefix of the threads one two-way review dispatch runs its two child calls on.
#:
#: The threads live for the length of one dispatch and are joined by it, so no pool, scheduler or
#: long-lived executor exists behind this name; a test can still tell them apart by it.
ANALYSIS_WORKER_CHILD_THREAD_PREFIX: Final[str] = "analysis-worker-child-"

#: Model identifier one ledger row records when the call it charges named no model.
#:
#: `spend_ledger.model` is provenance and is never null, yet a dispatch whose reply nobody saw
#: returns has no model to name. This value states exactly that, because inventing a model
#: identifier would make a stored row claim something nobody observed.
UNREPORTED_MODEL: Final[str] = "unreported"


@dataclass(frozen=True, slots=True)
class WorkerLimits:
    """The two bounds one executor runs under.

    Attributes:
        lease_seconds: How long a claim is live, in whole seconds. It must outlast one bounded
            provider call plus its repair, because this card renews no lease mid-call; a claim that
            does lapse can no longer publish, which fails closed rather than duplicating a report.
        idle_poll_seconds: How long an empty tick waits before the next one. It is the wait between
            polls, never a wait inside one: a tick that claimed work does not sleep at all.
    """

    lease_seconds: int = 30
    idle_poll_seconds: float = 0.5

    def __post_init__(self) -> None:
        """Refuse bounds that could not run a worker.

        Raises:
            ValueError: If the lease is not positive or the poll interval is not positive. A
                zero-second lease would hand out claims that are already stale, and a zero-interval
                poll would spin without any wait between empty ticks.
        """
        if self.lease_seconds < 1:
            raise ValueError("an analysis worker leases a claim for at least one second")
        if self.idle_poll_seconds <= 0:
            raise ValueError("an analysis worker waits a positive time between empty polls")


class SpendRecorder(Protocol):
    """Storage seam one settled dispatch's charge is appended through.

    It is the write half of the engine's spend ledger and nothing else: this worker records one
    charge and never reads a total, so the port states only the append the settlement needs and a
    caller cannot reach the ledger's cap arithmetic through it. The production ledger satisfies it
    structurally, which is what lets the API layer hold this seam without importing the live spend
    adapter or its policy (`tests/invariants/test_live_budget.py`; INF-A05).
    """

    def append(self, scope: Scope, record: SpendRecord) -> None:
        """Append one spend row inside the caller's scope.

        Args:
            scope: Authenticated owner and journey the row is written with.
            record: Validated record carrying integer micro-USD cost, or no cost when unknown.

        Raises:
            RolewardError: `NOT_FOUND` when the record's run is not visible in the scope, so a row
                can never be attached to another owner's or journey's run.
        """
        ...


@dataclass(frozen=True, slots=True)
class DispatchBudget:
    """The spend port, its ceiling and the ledger a settled dispatch's charge is recorded in.

    A worker built without this value writes the dispatch marker and reserves nothing, which is the
    state the lifespan composition is in until it is given a configured port. The three members
    travel together because a ceiling without a port withholds nothing, a port without a ceiling
    would have to invent the worst case of a call, and a port without a ledger would settle a hold
    while leaving the recorded spend admission reads untouched.

    Attributes:
        reservations: Reservation port the hold is taken through and settled against. It decides
            budget admission under the write lock and never calls a provider.
        max_cost_micros: Worst case of one call in integer micro-USD, computed by the composition
            from the configured per-call ceiling rather than from a provider reply.
        ledger: The spend ledger the budget is read from, which one settled dispatch records its
            charge through. It is the same owner-wide ledger the port totals, so a charge this
            worker writes is spend the next admission counts.
    """

    reservations: SpendReservationPort
    max_cost_micros: int
    ledger: SpendRecorder

    def __post_init__(self) -> None:
        """Refuse a ceiling no call could be held against.

        Raises:
            ValueError: If the ceiling is not a non-negative integer. A boolean is refused where an
                integer belongs, because `bool` is an `int` subclass and would otherwise slip
                through as `0` or `1`.
        """
        if isinstance(self.max_cost_micros, bool) or self.max_cost_micros < 0:
            raise ValueError("a dispatch budget holds a non-negative integer ceiling")


@dataclass(frozen=True, slots=True)
class WorkerTick:
    """What one tick did, so a caller can assert on it without reading the rows again.

    Attributes:
        claimed: `work:<uuid7>` identifier this tick claimed, or `None` when nothing was eligible.
        state: State the tick left the item in, or `None` when it published nothing — an empty tick,
            a deletion in flight, or a claim this tick no longer owned.
        called_provider: True when the tick started a pinned attempt that had not already committed
            under the run its row named — for a review, when any of its child stages did. False when
            it only re-rendered a committed analysis or claimed nothing. It reports what the tick
            started, not what the provider answered.
    """

    claimed: str | None
    state: WorkItemState | None
    called_provider: bool


@dataclass(frozen=True, slots=True)
class ReviewOptions:
    """How one review's three child stages are sequenced, and nothing else.

    The value is the executor's whole say in the strategy: `run_split` decides the rest. The default
    is the serial chain the application ships, and two-way is opt-in until CP-INFER-3 measures it:
    it is reported as unmeasured, not as a gain.

    Attributes:
        two_way_enabled: Whether a claimed review asks for the two-extraction overlap
            (`ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED`). The overlap still needs the aggregate
            admission, so a worker composed without a budget port falls back to serial.
    """

    two_way_enabled: bool = False

    def strategy(self) -> Strategy:
        """Return the strategy this configuration asks the executor for.

        Returns:
            `Strategy.TWO_WAY` when the opt-in flag is set, otherwise `Strategy.SERIAL`.
        """
        return Strategy.TWO_WAY if self.two_way_enabled else Strategy.SERIAL


@dataclass(slots=True)
class _StageRun:
    """One child stage's live state during one review tick.

    The value is the tick's scratch record, never a stored one: it carries the child row the attempt
    read or appended, the claim it took on that row, the run it committed through, and the closed
    failure code it ended with. The observer publishes from it, which is what lets one writer per
    row exist without a second lookup.

    Attributes:
        stage: Stage this child runs.
        child: Latest stored child row.
        parent_run_id: Reserved run of the review parent, which every replay key of this attempt is
            derived from.
        claimed: Row this attempt claimed, or `None` while it has not claimed one.
        run_id: Run this child committed through, or `None` before it committed one. For an adopted
            child it is the identifier the earlier attempt committed, which the gap stage joins on.
        job_result_id: Committed advert result the gap stage joins, or `None`.
        candidate_result_id: Committed candidate result the gap stage joins, or `None`.
        error_code: Closed code the child ended with, or `None` while it ended well.
        called_provider: Whether this stage's service call had not already committed under the run
            its row named, which is the review's honest "work was started" statement.
    """

    stage: SplitStage
    child: AnalysisWorkItem
    parent_run_id: RunId
    claimed: AnalysisWorkItem | None = None
    run_id: str | None = None
    job_result_id: RunId | None = None
    candidate_result_id: RunId | None = None
    error_code: ErrorCode | None = None
    called_provider: bool = False


#: The three child stages one review runs, in the order every report states them.
_REVIEW_STAGES: Final[tuple[SplitStage, ...]] = (
    SplitStage.JOB,
    SplitStage.CANDIDATE,
    SplitStage.GAPS,
)

#: Position of each extraction stage inside the review's pinned inputs, which is the order the
#: review's admission recorded them in.
_STAGE_POSITION: Final[Mapping[SplitStage, int]] = {
    SplitStage.JOB: 0,
    SplitStage.CANDIDATE: 1,
}

#: The queue state each closed child outcome is published as.
#:
#: `BUDGET_REFUSED` is `failed` with `BUDGET_EXCEEDED`: the stage never ran, and the row states a
#: closed reason a retry can continue from. A reused child already reports `complete` and is never
#: written again — a terminal row holds no claim, and re-writing it would invent a second outcome.
_STAGE_STATES: Final[Mapping[ChildStatus, WorkItemState]] = {
    ChildStatus.COMMITTED: WorkItemState.COMPLETE,
    ChildStatus.REUSED: WorkItemState.COMPLETE,
    ChildStatus.FAILED: WorkItemState.FAILED,
    ChildStatus.PARTIAL: WorkItemState.PARTIAL,
    ChildStatus.SKIPPED: WorkItemState.SKIPPED,
    ChildStatus.BUDGET_REFUSED: WorkItemState.FAILED,
}

#: The phase a settled child publishes beside its state; `None` keeps the phase it reached.
_STAGE_PHASES: Final[Mapping[WorkItemState, WorkItemPhase | None]] = {
    WorkItemState.COMPLETE: WorkItemPhase.READY,
    WorkItemState.PARTIAL: WorkItemPhase.READY,
    WorkItemState.FAILED: None,
    WorkItemState.SKIPPED: None,
}

#: The reuse status a stored queue state narrows to, as INF-D03's closed vocabulary states it.
#:
#: `pending` and `skipped` are `queued`: both mean "this stage has not run", which is exactly what
#: the decision refuses as `incomplete` and what the next attempt dispatches.
_REUSE_STATUSES: Final[Mapping[WorkItemState, ExistingWorkStatus]] = {
    WorkItemState.QUEUED: "queued",
    WorkItemState.PENDING: "queued",
    WorkItemState.RUNNING: "running",
    WorkItemState.COMPLETE: "complete",
    WorkItemState.PARTIAL: "partial",
    WorkItemState.NEEDS_INPUT: "needs_input",
    WorkItemState.FAILED: "failed",
    WorkItemState.INTERRUPTED: "interrupted",
    WorkItemState.SKIPPED: "queued",
}

#: The spend port's closed call kind each stage is held under.
_CALL_KIND_BY_STAGE: Final[Mapping[SplitStage, CallKind]] = {
    SplitStage.JOB: "job",
    SplitStage.CANDIDATE: "candidate",
    SplitStage.GAPS: "gaps",
}

#: The states a child's committed result is adopted from instead of run again.
_STAGE_RESULT_STATES: Final[frozenset[WorkItemState]] = frozenset(
    {WorkItemState.COMPLETE, WorkItemState.PARTIAL}
)


class AnalysisWorker:
    """The queue's one executor: one claim, one dispatch and one honest report per tick.

    One instance wraps one engine-backed registry, one run store and one analysis service, and holds
    no per-tick state beyond the holder name it claims under, so one instance serves a process. It
    opens no connection until a tick runs and must never be built with a second engine: the service
    and both stores have to address the same database the admission wrote.

    Attributes:
        _work_items: Registry whose claim and publish calls are the queue's only writes here.
        _runs: Durable run store the pinned run and its checkpoints are read from.
        _service: The typed analysis service, which performs every extraction and commit.
        _clock: Source of the tick instant; it is never read inside a write transaction.
        _holder: Claimant identity embedded in every lease token this worker mints.
        _limits: Lease length and idle poll of this executor.
        _budget: Spend port, worst-case ceiling and charge ledger one dispatch reserves, settles and
            records through, or `None` when this worker was composed without budget admission.
    """

    def __init__(
        self,
        *,
        work_items: AnalysisWorkItemStore,
        runs: SqliteAnalysisRuns,
        service: AnalysisService,
        clock: Callable[[], datetime],
        holder: str,
        limits: WorkerLimits = WorkerLimits(),
        budget: DispatchBudget | None = None,
        review: ReviewOptions | None = None,
        executor: ChildExecutor | None = None,
    ) -> None:
        """Bind the executor to one queue, one run store and one analysis service.

        Args:
            work_items: Work-item registry over the application's engine.
            runs: Analysis-run store over the same engine.
            service: Typed analysis service the attempt is executed through.
            clock: Source of each tick's instant, so a test can move the lease window.
            holder: Claimant identity, non-blank. It names the claim in its lease token and in no
                stored column, so a row states no operator, host or user.
            limits: Lease and poll bounds this executor runs under.
            budget: Spend port and worst-case ceiling one dispatch reserves before its call, or
                `None` to write the dispatch marker without a durable hold. `None` is the state of
                the lifespan composition until it passes a configured port; it is not a statement
                that the call costs nothing. A review also needs it for its aggregate admission: a
                worker without one never dispatches two children together.
            review: How a review's children are sequenced, or `None` for the serial default the
                application ships.
            executor: Bounded child executor the strategy hands its callables to, or `None` for this
                worker's own — one call inline, two calls on two threads. A caller that supplies one
                owns how the pair is launched; the batch is never longer than two.

        Raises:
            ValueError: If `holder` is blank, because such a claim could never be told apart from
                another worker's or be proven by the token it mints.
        """
        if not holder.strip():
            raise ValueError("an analysis worker claims under a non-blank holder identity")
        self._work_items = work_items
        self._runs = runs
        self._service = service
        self._clock = clock
        self._holder = holder
        self._limits = limits
        self._budget = budget
        self._review = ReviewOptions() if review is None else review
        self._executor = _threaded_children if executor is None else executor

    def run_once(self, *, now: datetime | None = None) -> WorkerTick:
        """Claim and execute at most one queued job, or report that nothing was eligible.

        Args:
            now: Tick instant to use instead of the injected clock, so a test can move the lease
                window without touching the worker. It must be timezone-aware.

        Returns:
            What the tick did: the claimed item and the state it left it in, or an empty tick.

        Raises:
            ValueError: If the tick instant is naive. That is a clock defect, not a domain outcome,
                because a naive instant would compare as local time on one machine and UTC on
                another.
            InvalidDocumentFailure: If a stored queue row or run cannot be decoded. A registry this
                reader cannot trust is a defect to repair, not a state to interpret.
        """
        instant = self._clock() if now is None else now
        item = self._work_items.claim_next(
            holder=self._holder,
            now=instant,
            lease_seconds=self._limits.lease_seconds,
            kinds=(WorkItemKind.JOB, WorkItemKind.REVIEW),
        )
        if item is None:
            return WorkerTick(claimed=None, state=None, called_provider=False)
        try:
            return self._dispatch(item, now=instant)
        except StaleLeaseFailure:
            # The claim lapsed, was reclaimed or was deleted between the claim and this write: this
            # tick publishes nothing, because the row is no longer its to report on.
            return WorkerTick(claimed=item.work_item_id, state=None, called_provider=False)

    def run(self, stop: threading.Event) -> None:
        """Execute ticks until `stop` is set, waiting one idle poll between empty ticks.

        This is the thread target the application lifespan starts. It never sleeps after a tick that
        claimed work, so a queue with work is drained as fast as the provider answers, and it waits
        only when there was nothing to do. An exception outside the typed vocabulary is reported
        once per tick by its class name and does not end the loop: a background executor that dies
        silently would leave admitted work queued behind a healthy-looking process.

        Args:
            stop: Event the lifespan sets at shutdown; waiting on it is what wakes the loop
                immediately instead of after the poll interval.

        Returns:
            None when the loop stops.
        """
        while not stop.is_set():
            try:
                tick = self.run_once()
            except Exception as error:  # noqa: BLE001 - a background loop must survive one bad tick
                _LOGGER.error(
                    ANALYSIS_WORKER_TICK_FAILED_EVENT,
                    extra={"error_type": type(error).__name__},
                )
                stop.wait(self._limits.idle_poll_seconds)
                continue
            if tick.claimed is None:
                stop.wait(self._limits.idle_poll_seconds)

    def _dispatch(self, item: AnalysisWorkItem, *, now: datetime) -> WorkerTick:
        """Read the pinned run and choose what this claim does with it.

        Args:
            item: The row this tick claimed.
            now: Claim instant, used for every write this tick makes.

        Returns:
            The tick's report: a dispatch, a re-render, or the honest terminal state the row's own
            facts already justified.

        Raises:
            StaleLeaseFailure: If this claim lost the row while the decision was being made.
            InvalidDocumentFailure: If the stored row cannot be decoded.
        """
        run_id = item.run_id
        if item.kind is WorkItemKind.REVIEW:
            return self._run_review(item, now=now)
        if run_id is None:
            # A job row with no reserved run can never be executed; reporting it failed is the only
            # honest state, and it keeps the row from being retried forever.
            return self._report_failure(
                item,
                now=now,
                error_code=ErrorCode.INVALID_DOCUMENT,
                called_provider=False,
            )
        scope = Scope(owner_id=item.owner_id, journey_id=item.journey_id)
        try:
            run = self._runs.stored_run(scope, run_id)
        except NotFoundFailure:
            # The run is gone, so the deletion cascade removed the row that names it too. There is
            # no row left to publish on, and a completed work item must never be invented.
            return WorkerTick(claimed=item.work_item_id, state=None, called_provider=False)
        if run.checkpoint_at(AnalysisRunStage.ANALYSIS_COMMITTED) is not None:
            # The attempt's analysis is already committed: render the stored result, call nothing.
            return self._execute(item, run, scope=scope, now=now, replay=True, hold=None)
        if item.dispatch_started_at is not None:
            # A durable dispatch marker with no committed receipt: the provider may have billed
            # for a call nobody saw return. The missing outcome is settled conservatively at the
            # hold's ceiling and recorded as an `unknown` charge, and the row is reported
            # interrupted so only an explicit retry continues it.
            self._settle_dispatch(
                item.reservation_id, scope=scope, run_id=run.run_id, called=True, now=now
            )
            return self._report_terminal(
                item,
                now=now,
                state=WorkItemState.INTERRUPTED,
                called_provider=False,
            )
        hold, refusal = self._take_hold(item, run_id=run_id, now=now)
        if refusal is not None:
            # A budget admission that refused makes no call, so the row states the closed reason and
            # stays retryable through the explicit route rather than being re-attempted by a poll.
            return self._report_failure(item, now=now, error_code=refusal, called_provider=False)
        try:
            marked = self._work_items.begin_dispatch(
                item,
                holder=self._holder,
                generation=item.attempt_generation,
                now=now,
                reservation_id=hold,
            )
        except StaleLeaseFailure:
            # The claim lapsed between the hold and the marker, so no call will be made: the
            # allocation is released at the known charge of zero instead of being withheld by a row
            # this tick no longer owns.
            self._settle(hold, usage_known=True, spent_micros=0, now=now)
            return WorkerTick(claimed=item.work_item_id, state=None, called_provider=False)
        self._publish_phase(marked, now=now, phase=WorkItemPhase.LOADING_INPUTS)
        return self._execute(marked, run, scope=scope, now=now, replay=False, hold=hold)

    def _run_review(self, item: AnalysisWorkItem, *, now: datetime) -> WorkerTick:
        """Run one review parent's three child stages under the split strategy.

        The sequence is: read the parent's pins and its authoritative input state, create (or adopt
        from the attempt this one continues) one child row per stage, refuse to re-run a dispatch
        the previous attempt never resolved, read what each child already committed, then hand the
        three callables to `run_split` and persist what its report says.

        Args:
            item: The review parent row this tick claimed.
            now: Tick instant, used for every write this tick makes.

        Returns:
            The tick's report: the parent's terminal state, or `None` when this tick no longer owned
            a row it could publish on.
        """
        run_id = item.run_id
        if run_id is None:
            # A review parent with no reserved run can never describe its pins, so no child can be
            # dispatched under them and no honest state can be published either.
            return self._report_failure(
                item, now=now, error_code=ErrorCode.INVALID_DOCUMENT, called_provider=False
            )
        scope = self._review_scope(item)
        try:
            signature = self._service.review_signature(scope, run_id=run_id)
        except NotFoundFailure:
            # The parent run or a pinned snapshot is gone, so the deletion cascade removed the rows
            # this tick could report on. There is nothing true to publish.
            return WorkerTick(claimed=item.work_item_id, state=None, called_provider=False)
        except RolewardError as error:
            return self._report_failure(item, now=now, error_code=error.code, called_provider=False)
        parent = self._publish_phase(item, now=now, phase=WorkItemPhase.LOADING_INPUTS)
        stages = self._review_stages(parent, run_id=run_id, now=now)
        if self._unresolved(parent, stages, run_id=run_id, now=now):
            return self._report_terminal(
                parent, now=now, state=WorkItemState.INTERRUPTED, called_provider=False
            )
        recorder = SplitRecorder()
        report = run_split(
            strategy=self._review.strategy(),
            limits=SplitLimits(
                max_concurrent=1 if self._review.strategy() is Strategy.SERIAL else TWO_WAY_SLOTS,
                # One call is always attempted: the per-stage hold is the authority, and a refused
                # hold settles that child as a budget refusal with the closed code, which is a
                # truthful report rather than a decision taken before the port was asked.
                single_task_fits=True,
            ),
            pins=signature.pins,
            recovery=self._recovery(scope, stages, signature),
            execute_job=self._recorded(recorder, stages[SplitStage.JOB], scope, signature, now),
            execute_candidate=self._recorded(
                recorder, stages[SplitStage.CANDIDATE], scope, signature, now
            ),
            execute_gaps=self._gap_call(recorder, stages[SplitStage.GAPS], scope, signature, now),
            admit=self._admitting(stages, now=now),
            execute=self._executor,
            observe=lambda stage, status: self._publish_stage(stages[stage], status, now=now),
            recorder=recorder,
        )
        return self._report_review(parent, stages, report, now=now)

    def _review_scope(self, item: AnalysisWorkItem) -> Scope:
        """Return the authorised scope one claimed row states.

        Args:
            item: Claimed row whose owner and journey columns are the scope.

        Returns:
            The scope every read and write of this attempt filters on. It is taken from the stored
            row, never from a payload.
        """
        return Scope(owner_id=item.owner_id, journey_id=item.journey_id)

    def _review_stages(
        self, parent: AnalysisWorkItem, *, run_id: RunId, now: datetime
    ) -> dict[SplitStage, _StageRun]:
        """Read, adopt or append the three child rows one review attempt runs.

        A resumed parent resumes by stage: a child row that already exists is used as it is, and
        only a missing stage is appended. A parent that continues a failed or interrupted review
        adopts a prior child that committed a result, with the run identifier it committed then, so
        the new parent's steps name the work that is already done and the gap stage joins those
        identifiers.

        Args:
            parent: The review parent row this tick claimed.
            run_id: Reserved run of the review parent, which every stage key derives from.
            now: Tick instant recorded on every appended row.

        Returns:
            One stage record per stage, in report order.
        """
        scope = self._review_scope(parent)
        existing = {
            child.stage: child
            for child in self._work_items.children(scope, parent.work_item_id)
            if child.stage is not None
        }
        prior = (
            {}
            if parent.retry_of_work_item_id is None
            else {
                child.stage: child
                for child in self._work_items.children(scope, parent.retry_of_work_item_id)
                if child.stage is not None
            }
        )
        stages: dict[SplitStage, _StageRun] = {}
        for stage in _REVIEW_STAGES:
            family = WorkItemStage(stage.value)
            stored = existing.get(family)
            if stored is None:
                stored = self._appended_stage(parent, stage, prior.get(family), now=now)
            stages[stage] = _StageRun(
                stage=stage,
                child=stored,
                parent_run_id=run_id,
                run_id=stored.run_id,
            )
        return stages

    def _appended_stage(
        self,
        parent: AnalysisWorkItem,
        stage: SplitStage,
        prior: AnalysisWorkItem | None,
        *,
        now: datetime,
    ) -> AnalysisWorkItem:
        """Append the child row one stage runs, adopting a committed prior attempt's result.

        Args:
            parent: The review parent the row belongs to.
            stage: Stage the child runs.
            prior: The same stage's row under the attempt this parent continues, or `None`.
            now: Instant the row records.

        Returns:
            The stored child row. It names the prior attempt's run when that attempt committed a
            result, so this parent's step reports the durable identifier the gap stage joins; every
            other stage starts `pending` with no run and no lease.
        """
        adopted = (
            prior is not None and prior.run_id is not None and (prior.state in _STAGE_RESULT_STATES)
        )
        item = AnalysisWorkItem(
            work_item_id=self._new_work_item_id(),
            owner_id=parent.owner_id,
            journey_id=parent.journey_id,
            kind=WorkItemKind.REVIEW,
            stage=WorkItemStage(stage.value),
            parent_work_item_id=parent.work_item_id,
            retry_of_work_item_id=None if prior is None else prior.work_item_id,
            run_id=prior.run_id if adopted and prior is not None else None,
            state=prior.state if adopted and prior is not None else WorkItemState.PENDING,
            phase=prior.phase if adopted and prior is not None else None,
            revision=1,
            attempt_generation=0,
            lease_token=None,
            lease_expires_at=None,
            dispatch_started_at=None,
            reservation_id=None,
            reserved_cost_micros=None,
            # A child is not a queue membership another start could join, so it carries no
            # compatibility digest: only the parent it belongs to does.
            compatibility_digest=None,
            error_code=None,
            created_at=now,
            updated_at=now,
        )
        return self._work_items.append(item, now=now)

    def _unresolved(
        self,
        parent: AnalysisWorkItem,
        stages: Mapping[SplitStage, _StageRun],
        *,
        run_id: RunId,
        now: datetime,
    ) -> bool:
        """Settle and report a child dispatch the previous attempt never resolved.

        A child claimed by an attempt that died inside its provider call carries a dispatch marker
        and no terminal state. Its hold is settled conservatively at the ceiling the port recorded
        and its charge is recorded as `unknown`, because a call whose outcome nobody saw may still
        have been billed, and the child is published `interrupted` rather than silently re-run,
        unless this parent is an explicit retry, which is the caller's own decision to pay for the
        work again.

        Args:
            parent: The review parent row this tick claimed.
            stages: Child stage records of this attempt.
            run_id: Reserved run of the review parent, which a child that names no run of its own
                was dispatched under.
            now: Tick instant.

        Returns:
            True when this attempt must stop, so the parent is reported `interrupted` and an
            explicit retry can continue it. That is the case when a previous dispatch never
            resolved, and also when another attempt holds one of this parent's children right now:
            a workflow cannot honestly continue beside a live sibling, so it stops without touching
            that row.
        """
        stopped = False
        for stage_run in stages.values():
            row = stage_run.child
            if row.dispatch_started_at is None or row.state is not WorkItemState.RUNNING:
                continue
            if row.lease_expires_at is not None and row.lease_expires_at > now:
                # Another attempt holds this child right now, so it is live work rather than an
                # abandoned dispatch: this tick leaves that row exactly as it is and stops.
                return True
            self._settle_dispatch(
                row.reservation_id,
                scope=self._review_scope(parent),
                run_id=run_id if row.run_id is None else row.run_id,
                called=True,
                now=now,
            )
            if parent.retry_of_work_item_id is not None:
                continue
            self._publish_stage(
                stage_run,
                ChildStatus.SKIPPED,
                now=now,
                state=WorkItemState.INTERRUPTED,
            )
            stopped = True
        return stopped

    def _recovery(
        self,
        scope: Scope,
        stages: Mapping[SplitStage, _StageRun],
        signature: ReviewSignature,
    ) -> RecoveryInputs:
        """Read what each extraction child already holds, as the strategy's recovery inputs.

        Args:
            scope: Authorised owner and journey every read filters on.
            stages: Child stage records of this attempt.
            signature: Pins and revoked inputs the review is judged against.

        Returns:
            One pins-and-candidate pair per extraction stage that names a run, or `None` for a stage
            with nothing to reuse. The gap stage is not a recovery input: it joins the two results,
            and its own reuse is the run's replay.
        """
        return RecoveryInputs(
            job=self._held(scope, SplitStage.JOB, stages[SplitStage.JOB], signature),
            candidate=self._held(
                scope, SplitStage.CANDIDATE, stages[SplitStage.CANDIDATE], signature
            ),
        )

    def _held(
        self,
        scope: Scope,
        stage: SplitStage,
        stage_run: _StageRun,
        signature: ReviewSignature,
    ) -> tuple[CompatibilityPins, ExistingWork] | None:
        """Read one child's committed attempt and state it as a reuse candidate.

        The candidate is built from the authoritative read, never from what the queue row claims:
        the run's own status and `result_ready` checkpoint decide whether a result is committed, and
        the pins it recorded decide whether the result is this review's work. A run this scope
        cannot see, because it was deleted in flight, is no candidate at all, so the stage is
        dispatched again.

        Args:
            scope: Authorised owner and journey every read filters on.
            stage: Extraction stage being judged.
            stage_run: Child record of this attempt.
            signature: Pins and revoked inputs the review is judged against.

        Returns:
            The pins both children share and the candidate to judge, or `None` when this stage holds
            nothing that could be reused.
        """
        run_id = stage_run.child.run_id
        if run_id is None or stage not in _STAGE_POSITION:
            return None
        try:
            run = self._runs.stored_run(scope, run_id)
        except NotFoundFailure, ValueError:
            return None
        recorded = _recorded_pin(run)
        if recorded is None:
            return None
        pin, catalog_version = recorded
        return (
            signature.pins,
            ExistingWork(
                run_id=run.run_id,
                pins=replace(
                    signature.pins,
                    input_pins=_stage_pins(signature.pins, stage, pin),
                    catalog_version=catalog_version,
                ),
                status=_REUSE_STATUSES[stage_run.child.state],
                result_committed=run.checkpoint_at(AnalysisRunStage.RESULT_READY) is not None,
                revoked_source_ids=signature.revoked_source_ids,
            ),
        )

    def _recorded(
        self,
        recorder: SplitRecorder,
        stage_run: _StageRun,
        scope: Scope,
        signature: ReviewSignature,
        now: datetime,
    ) -> ChildCall:
        """Wrap one extraction stage as the callable the strategy dispatches.

        The callable marks the stage outstanding on the shared recorder while it runs, which is what
        makes the reported peak an observation of the real launch rather than a count of the batch.

        Args:
            recorder: Recorder this run's executor writes.
            stage_run: Child record of the stage.
            scope: Authorised owner and journey.
            signature: Pins and inputs the review is judged against.
            now: Tick instant.

        Returns:
            The callable the strategy hands to the executor.
        """

        def call() -> ChildOutcome:
            """Run one extraction child under its own claim and report its closed outcome."""
            recorder.started(stage_run.stage)
            try:
                return self._execute_stage(stage_run, scope, signature, now=now)
            finally:
                recorder.finished(stage_run.stage)

        return call

    def _gap_call(
        self,
        recorder: SplitRecorder,
        stage_run: _StageRun,
        scope: Scope,
        signature: ReviewSignature,
        now: datetime,
    ) -> Callable[[str, str], ChildOutcome]:
        """Build the gap callable, which joins the two durable committed identifiers.

        Args:
            recorder: Recorder this run's executor writes, so the single gap dispatch is observed
                exactly as the two extraction launches are.
            stage_run: Child record of the gap stage.
            scope: Authorised owner and journey.
            signature: Pins and inputs the review is judged against.
            now: Tick instant.

        Returns:
            A callable the strategy invokes only when both extractions settled with a result to
            join.
        """

        def call(job_result_id: str, candidate_result_id: str) -> ChildOutcome:
            """Run the gap child over the two committed extraction results."""
            stage_run.job_result_id = job_result_id
            stage_run.candidate_result_id = candidate_result_id
            recorder.started(stage_run.stage)
            try:
                return self._execute_stage(stage_run, scope, signature, now=now)
            finally:
                recorder.finished(stage_run.stage)

        return call

    def _execute_stage(
        self,
        stage_run: _StageRun,
        scope: Scope,
        signature: ReviewSignature,
        *,
        now: datetime,
    ) -> ChildOutcome:
        """Claim one child, take its hold, dispatch its call and settle exactly once.

        Args:
            stage_run: Child record of the stage.
            scope: Authorised owner and journey.
            signature: Pins and inputs the review is judged against.
            now: Instant this child's writes record.

        Returns:
            The closed child outcome: a commit with the durable run identifier it committed through,
            a budget refusal, a failure with the closed code's lowercase label, or `skipped` when
            the claim was lost before anything ran.
        """
        try:
            claimed = self._work_items.claim_child(
                stage_run.child,
                holder=self._holder,
                now=now,
                lease_seconds=self._limits.lease_seconds,
            )
        except StaleLeaseFailure:
            return ChildOutcome(stage_run.stage, ChildStatus.SKIPPED, None, SplitReason.NOT_STARTED)
        stage_run.claimed = claimed
        hold, refusal = self._take_stage_hold(
            claimed, stage_run.stage, parent_run_id=stage_run.parent_run_id, now=now
        )
        if refusal is not None:
            stage_run.error_code = refusal
            return ChildOutcome(
                stage_run.stage, ChildStatus.BUDGET_REFUSED, None, SplitReason.BUDGET
            )
        try:
            marked = self._work_items.begin_dispatch(
                claimed,
                holder=self._holder,
                generation=claimed.attempt_generation,
                now=now,
                reservation_id=hold,
            )
        except StaleLeaseFailure:
            # The claim lapsed between the hold and the marker, so no call will be made and the
            # allocation is released at the known charge of zero. This stage reports that it never
            # started rather than a failure it did not have.
            self._settle(hold, usage_known=True, spent_micros=0, now=now)
            return ChildOutcome(stage_run.stage, ChildStatus.SKIPPED, None, SplitReason.NOT_STARTED)
        stage_run.claimed = marked
        stage_run.child = marked
        try:
            measured = self._stage_phase(marked, now=now, phase=WorkItemPhase.LOADING_INPUTS)
        except StaleLeaseFailure:
            self._settle(hold, usage_known=True, spent_micros=0, now=now)
            return ChildOutcome(stage_run.stage, ChildStatus.SKIPPED, None, SplitReason.NOT_STARTED)
        stage_run.claimed = measured
        previous = stage_run.run_id
        try:
            run_id = self._stage_call(stage_run, scope, signature)
        except RolewardError as error:
            stage_run.error_code = error.code
            self._settle_dispatch(
                hold,
                scope=scope,
                # A failed stage committed no run of its own, so its charge belongs to the run the
                # hold was booked against: the child's earlier run, or the review's reserved one.
                run_id=stage_run.parent_run_id if marked.run_id is None else marked.run_id,
                called=True,
                now=now,
            )
            return ChildOutcome(stage_run.stage, ChildStatus.FAILED, None, error.code.value.lower())
        stage_run.run_id = run_id
        # A stage that answered from the run its row already named re-rendered or replayed a stored
        # result, so this tick started no provider call for it.
        stage_run.called_provider = previous is None or previous != run_id
        self._settle_dispatch(
            hold,
            scope=scope,
            run_id=run_id,
            called=stage_run.called_provider,
            now=now,
        )
        return ChildOutcome(stage_run.stage, ChildStatus.COMMITTED, run_id, None)

    def _stage_call(self, stage_run: _StageRun, scope: Scope, signature: ReviewSignature) -> str:
        """Execute one stage's analysis and answer the run it committed through.

        Every stage calls the typed service entry point the synchronous route uses, under a replay
        key derived from the review's own identity, so a stage that already committed under the
        same pins answers from its stored receipt instead of paying for a second call.

        Args:
            stage_run: Child record of the stage.
            scope: Authorised owner and journey.
            signature: Pins and inputs the review is judged against.

        Returns:
            The durable run identifier the stage committed, or the stored one it answered from. It
            is the document's own `analysis_run_id` rather than the envelope's: the facade mints a
            fresh envelope identifier per call, and only the document names the run that really
            committed the result a later join may address.

        Raises:
            RolewardError: Any typed failure the composition raises, after the run recorded it.
        """
        stage = stage_run.stage
        if stage is SplitStage.GAPS:
            job_result_id = stage_run.job_result_id
            candidate_result_id = stage_run.candidate_result_id
            if job_result_id is None or candidate_result_id is None:
                raise ValueError("a gap stage is called only with two committed result identifiers")
            served = self._service.start_gaps(
                scope,
                idempotency_key=_stage_key(
                    stage_run.parent_run_id, stage, (job_result_id, candidate_result_id)
                ),
                job_run_id=job_result_id,
                candidate_run_id=candidate_result_id,
            )
            return served.document.analysis_run_id
        payload = AnalyseSnapshotPayload(
            idempotency_key=_stage_key(stage_run.parent_run_id, stage, ()),
            source_id=signature.job_source_id
            if stage is SplitStage.JOB
            else signature.candidate_source_id,
        )
        if stage is SplitStage.JOB:
            return self._service.analyse_job(scope, payload).document.analysis_run_id
        return self._service.analyse_candidate(scope, payload).document.analysis_run_id

    def _take_stage_hold(
        self,
        item: AnalysisWorkItem,
        stage: SplitStage,
        *,
        parent_run_id: RunId,
        now: datetime,
    ) -> tuple[str | None, ErrorCode | None]:
        """Reserve the worst case of one child's call, or state the closed refusal.

        Args:
            item: The claimed child row the hold is recorded on.
            stage: Stage the call belongs to, recorded as the hold's closed call kind.
            parent_run_id: Reserved run of the review parent, which a child that names no run of its
                own is booked against.
            now: Tick instant the hold is recorded at.

        Returns:
            The open hold's identifier, or `None` when no hold applies, paired with the closed
            refusal code when the port refused.
        """
        if self._budget is None:
            return None, None
        answer = self._budget.reservations.reserve(
            ReservationRequest(
                owner_id=item.owner_id,
                journey_id=item.journey_id,
                run_id=item.run_id if item.run_id is not None else parent_run_id,
                work_item_id=item.work_item_id,
                max_cost_micros=self._budget.max_cost_micros,
                # The closed call-kind vocabulary names exactly the three stages a review runs, so
                # the stage's own value is the hold's kind without a second mapping.
                call_kind=_CALL_KIND_BY_STAGE[stage],
            ),
            now=now,
        )
        if answer.admitted:
            return answer.reservation_id, None
        if answer.reason == "scope_is_serial":
            return None, None
        if answer.reason == "insufficient_budget":
            return None, ErrorCode.BUDGET_EXCEEDED
        return None, ErrorCode.INVALID_DOCUMENT

    def _admitting(
        self, stages: Mapping[SplitStage, _StageRun], *, now: datetime
    ) -> Callable[[tuple[SplitStage, ...]], bool]:
        """Build the aggregate admission callback one review run consults before an overlap.

        The callback holds one ceiling per stage the strategy is about to dispatch together. A
        partial success is released at the known charge of zero before it answers no, because a hold
        whose call never runs would withhold budget from work that could have been paid for, and the
        strategy then falls back to one call at a time — the plan's rule when an atomic overlap
        reservation cannot be made.

        Args:
            stages: Child stage records of this attempt.
            now: Tick instant the holds are recorded at.

        Returns:
            The callback `run_split` calls once, before it dispatches a pair.
        """

        def admit(asked: tuple[SplitStage, ...]) -> bool:
            """Hold every stage of the pair at once, or release and refuse the overlap.

            Args:
                asked: Stages the strategy is about to dispatch together.

            Returns:
                True when every stage holds its ceiling; False when no budget port is composed, when
                the scope admits only one call at a time, or when a stage cannot be held.
            """
            if self._budget is None:
                # A worker composed without a port cannot make an atomic overlap reservation, so the
                # overlap stays serial: the plan requires that admission before simultaneous
                # dispatch, and serial is the documented fallback.
                return False
            held: list[str] = []
            for stage in asked:
                hold, refusal = self._take_stage_hold(
                    stages[stage].child,
                    stage,
                    parent_run_id=stages[stage].parent_run_id,
                    now=now,
                )
                if refusal is not None or hold is None:
                    for settled in held:
                        self._settle(settled, usage_known=True, spent_micros=0, now=now)
                    return False
                held.append(hold)
            return True

        return admit

    def _publish_stage(
        self,
        stage_run: _StageRun,
        status: ChildStatus,
        *,
        now: datetime,
        state: WorkItemState | None = None,
    ) -> None:
        """Publish one child's settled state, phase and run identifier on its own row.

        The write is fenced by the child's own claim whenever this attempt took one, so a stage that
        a live sibling or a second attempt settled publishes nothing. A stage whose row already
        reports the outcome, which an adopted child that committed earlier already does, is left
        exactly as it is, because a terminal row holds no claim to publish under.

        Args:
            stage_run: Child record of the stage.
            status: Closed outcome the strategy reported for it.
            now: Tick instant recorded on the row.
            state: State to publish instead of the one the status implies, or `None`.
        """
        target = _STAGE_STATES[status] if state is None else state
        claimed = stage_run.claimed
        if claimed is None:
            if stage_run.child.state is target and stage_run.child.run_id is not None:
                return
            try:
                claimed = self._work_items.claim_child(
                    stage_run.child,
                    holder=self._holder,
                    now=now,
                    lease_seconds=self._limits.lease_seconds,
                )
            except StaleLeaseFailure:
                return
            stage_run.claimed = claimed
        error_code = stage_run.error_code
        if status is ChildStatus.BUDGET_REFUSED and error_code is None:
            error_code = ErrorCode.BUDGET_EXCEEDED
        try:
            # The run identifier is recorded before the outcome it belongs to, so a row never
            # reports a settled stage whose durable result it cannot name.
            if stage_run.run_id is not None and claimed.run_id != stage_run.run_id:
                claimed = self._work_items.attach_run(
                    claimed,
                    holder=self._holder,
                    generation=claimed.attempt_generation,
                    now=now,
                    run_id=stage_run.run_id,
                )
            published = self._work_items.publish(
                claimed,
                holder=self._holder,
                generation=claimed.attempt_generation,
                now=now,
                state=target,
                phase=_STAGE_PHASES.get(target),
                error_code=error_code,
            )
        except StaleLeaseFailure:
            return
        stage_run.claimed = published
        stage_run.child = published

    def _stage_phase(
        self, item: AnalysisWorkItem, *, now: datetime, phase: WorkItemPhase
    ) -> AnalysisWorkItem:
        """Publish one in-flight phase on a claimed child row.

        Args:
            item: The claimed child row.
            now: Tick instant recorded as the row's last change.
            phase: Execution marker to publish; the state is left as it is.

        Returns:
            The stored row, decoded.

        Raises:
            StaleLeaseFailure: If the claim is no longer live; nothing is written.
        """
        return self._work_items.publish(
            item,
            holder=self._holder,
            generation=item.attempt_generation,
            now=now,
            phase=phase,
        )

    def _report_review(
        self,
        parent: AnalysisWorkItem,
        stages: Mapping[SplitStage, _StageRun],
        report: SplitReport,
        *,
        now: datetime,
    ) -> WorkerTick:
        """Publish the parent's own outcome from the report the strategy produced.

        Args:
            parent: The review parent row this tick claimed.
            stages: Child stage records of this attempt.
            report: The strategy's deterministic report.
            now: Tick instant recorded on the parent row.

        Returns:
            The tick's report, with the parent state it published.
        """
        called = any(stage_run.called_provider for stage_run in stages.values())
        gaps = report.outcome(SplitStage.GAPS).status
        if gaps in (ChildStatus.COMMITTED, ChildStatus.REUSED):
            return self._report_terminal(
                parent,
                now=now,
                state=WorkItemState.COMPLETE,
                phase=WorkItemPhase.READY,
                called_provider=called,
            )
        if any(outcome.status is ChildStatus.PARTIAL for outcome in report.outcomes):
            return self._report_terminal(
                parent, now=now, state=WorkItemState.PARTIAL, called_provider=called
            )
        return self._report_failure(
            parent,
            now=now,
            error_code=self._review_failure_code(report, stages),
            called_provider=called,
        )

    def _review_failure_code(
        self, report: SplitReport, stages: Mapping[SplitStage, _StageRun]
    ) -> ErrorCode:
        """Return the closed code one review ended with.

        Args:
            report: The strategy's report.
            stages: Child stage records of this attempt.

        Returns:
            The closed code of the first stage, in report order, that did not settle with a result.
            A stage whose admission refused the call is `BUDGET_EXCEEDED`; a stage that never ran is
            `INVALID_DOCUMENT`, because the claim it needed was lost rather than refused.
        """
        for stage in _REVIEW_STAGES:
            outcome = report.outcome(stage)
            if outcome.status in (ChildStatus.COMMITTED, ChildStatus.REUSED):
                continue
            recorded = stages[stage].error_code
            if recorded is not None:
                return recorded
            if outcome.status is ChildStatus.BUDGET_REFUSED:
                return ErrorCode.BUDGET_EXCEEDED
            return ErrorCode.INVALID_DOCUMENT
        # Every stage committed yet the gap call did not: the strategy refuses that combination, so
        # reaching here would be a defect rather than a run outcome.
        return ErrorCode.INVALID_DOCUMENT

    def _new_work_item_id(self) -> str:
        """Mint one `work:<uuid7>` identifier for a child row this executor appends.

        The grammar is the registry's own (`WORK_ITEM_ID_PATTERN`), and the source is the same
        UUIDv7 every other application identifier comes from, so a child is addressable exactly as
        a parent is.

        Returns:
            A fresh queue identifier, already in the vocabulary the registry stores.
        """
        return f"work:{uuid.uuid7()}"

    def _take_hold(
        self, item: AnalysisWorkItem, *, run_id: str, now: datetime
    ) -> tuple[str | None, ErrorCode | None]:
        """Reserve the worst case of one call and answer the hold or the closed refusal.

        The port decides admission under its own write lock, so this method never reads a balance:
        it translates the port's closed answer into the two facts a tick needs. `admitted` and
        `already_reserved` carry an open hold; a previous tick of this row that died between its
        hold and its marker therefore continues with the hold it already owns. `scope_is_serial`
        states that the ceiling itself cannot be held and that this scope admits one call at a
        time — which is exactly one tick of this worker — so the call proceeds with no hold and no
        settlement.
        `insufficient_budget` is the recorded refusal, and `unknown` means the row is no longer
        addressable by the port, which is a registry defect rather than a budget answer.

        Args:
            item: The row this tick claimed.
            run_id: The run the row names, already known to be non-`None`.
            now: Tick instant the hold is recorded at.

        Returns:
            The open hold's identifier, or `None` when no hold applies, paired with the closed
            refusal code when the port refused. Exactly one member is set on the refusal path.
        """
        if self._budget is None:
            return None, None
        answer = self._budget.reservations.reserve(
            ReservationRequest(
                owner_id=item.owner_id,
                journey_id=item.journey_id,
                run_id=run_id,
                work_item_id=item.work_item_id,
                max_cost_micros=self._budget.max_cost_micros,
                call_kind="job",
            ),
            now=now,
        )
        if answer.admitted:
            return answer.reservation_id, None
        if answer.reason == "scope_is_serial":
            return None, None
        if answer.reason == "insufficient_budget":
            return None, ErrorCode.BUDGET_EXCEEDED
        return None, ErrorCode.INVALID_DOCUMENT

    def _settle(
        self,
        reservation_id: str | None,
        *,
        usage_known: bool,
        spent_micros: int | None,
        now: datetime,
    ) -> None:
        """Close one hold once through the port, or do nothing when no hold applies.

        Args:
            reservation_id: Hold this tick was given, or `None` for a serial or unbudgeted
                dispatch.
            usage_known: True only for a charge this worker holds or a call it knows was never
                made. A dispatched call this worker cannot price is settled as unknown.
            spent_micros: The known charge in integer micro-USD, or `None` when usage is unknown, in
                which case the port records the hold's ceiling.
            now: Settlement instant.

        Returns:
            None. A second settlement of one identifier answers `unknown` at the port and writes
            nothing, so a repeated or recovered settlement cannot charge the call twice.
        """
        if reservation_id is None or self._budget is None:
            return
        self._budget.reservations.settle(
            reservation_id,
            usage_known=usage_known,
            spent_micros=spent_micros,
            now=now,
        )

    def _execute(
        self,
        item: AnalysisWorkItem,
        run: StoredAnalysisRun,
        *,
        scope: Scope,
        now: datetime,
        replay: bool,
        hold: str | None,
    ) -> WorkerTick:
        """Execute one pinned attempt through the typed service and publish its outcome.

        Args:
            item: The row this tick claimed, as its latest fenced write left it.
            run: The pinned run, already read in the item's own scope.
            scope: Owner and journey taken from the row, never from a payload.
            now: Tick instant, used for every write this tick makes.
            replay: True to re-render the committed analysis instead of dispatching an attempt.
            hold: Open spend hold this attempt was admitted under, or `None` when it holds none.

        Returns:
            The tick's report. A claim that lost the row publishes nothing; a typed failure is
            published with its closed code; a success is published as `complete`/`ready`.
        """
        called = False

        def on_phase(reached: PinnedPhase) -> None:
            """Publish one boundary the typed composition reported.

            Args:
                reached: Boundary the service reported, named by the queue's phase vocabulary.

            Raises:
                StaleLeaseFailure: If this claim lost the row; it stops the attempt before commit.
            """
            nonlocal called
            # The service reports this boundary immediately before it calls the provider, so it is
            # the one measured fact that separates "this attempt may have been billed" from
            # "this attempt never left".
            called = True
            self._publish_phase(item, now=now, phase=WorkItemPhase(reached))

        try:
            self._service.run_pinned_job(
                scope,
                run_id=run.run_id,
                inputs=run.inputs,
                on_phase=None if replay else on_phase,
            )
        except NotFoundFailure, StaleLeaseFailure:
            # A pinned input or the run was deleted in flight, or the row was reclaimed: nothing
            # this tick could publish would be true of the row it no longer owns. The hold is still
            # closed, because an open one would withhold budget with nobody left to settle it.
            self._settle_dispatch(hold, scope=scope, run_id=run.run_id, called=called, now=now)
            return WorkerTick(claimed=item.work_item_id, state=None, called_provider=not replay)
        except RolewardError as error:
            self._settle_dispatch(hold, scope=scope, run_id=run.run_id, called=called, now=now)
            return self._report_failure(
                item,
                now=now,
                error_code=error.code,
                called_provider=not replay,
            )
        self._settle_dispatch(hold, scope=scope, run_id=run.run_id, called=called, now=now)
        return self._report_terminal(
            item,
            now=now,
            state=WorkItemState.COMPLETE,
            phase=WorkItemPhase.READY,
            called_provider=not replay,
        )

    def _settle_dispatch(
        self,
        hold: str | None,
        *,
        scope: Scope,
        run_id: RunId,
        called: bool,
        now: datetime,
    ) -> None:
        """Close one dispatch's hold once and record the charge the ledger must state for it.

        The settlement keeps the disposition the attempt's own facts justify: a call that crossed
        the request boundary may have been billed, so it settles as unknown and the port records the
        hold's ceiling, while a call that never left settles the known charge of zero. The ledger
        row is the other half: recorded spend is what the next admission counts, so the settlement
        that closed the hold appends exactly one row for the run, built from the usage that run
        recorded. A call that never left records nothing, and a settlement the port answers
        `unknown` to — an identifier that no longer names an open hold — records nothing either, so
        one dispatched call costs exactly one row however often it is settled.

        Args:
            hold: Open hold this dispatch was admitted under, or `None` for a serial or unbudgeted
                dispatch.
            scope: Authorised owner and journey the ledger row is written in.
            run_id: Run the dispatch belonged to, which the row is attached to.
            called: True when the attempt crossed the provider request boundary, so the call may
                have been billed; False when nothing was dispatched.
            now: Settlement instant, recorded on the hold and on the ledger row.

        Returns:
            None. A ledger this code cannot write to fails loudly rather than dropping the charge,
            exactly as the live guard's own recording does; a run the deletion cascade already
            removed simply has no scope left to charge.
        """
        budget = self._budget
        if hold is None or budget is None:
            # A serial or unbudgeted dispatch holds nothing to settle and nothing to record.
            return
        settled = budget.reservations.settle(
            hold,
            usage_known=not called,
            spent_micros=None if called else 0,
            now=now,
        )
        if not settled.admitted:
            # The identifier no longer names an open hold: a repeated or recovered settlement is a
            # no-op, which is what keeps one call from being charged twice.
            return
        if not called:
            # Nothing crossed the request boundary, so no provider can have billed this dispatch; an
            # invented zero-cost row would claim a call that never happened.
            return
        run = self._stored_charge_run(scope, run_id)
        if run is None:
            return
        budget.ledger.append(scope, _charge_record(run, now=now))

    def _stored_charge_run(self, scope: Scope, run_id: RunId) -> StoredAnalysisRun | None:
        """Read the run one ledger row is attached to, or `None` when it was deleted in flight.

        Args:
            scope: Authorised owner and journey every read filters on.
            run_id: Run the settled dispatch belonged to.

        Returns:
            The stored run with its recorded usage and model, or `None` when this scope no longer
            holds it. A deleted run took its own spend rows with it, so there is nothing left to
            charge and nothing a later read could bill.
        """
        try:
            return self._runs.stored_run(scope, run_id)
        except NotFoundFailure:
            return None

    def _publish_phase(
        self, item: AnalysisWorkItem, *, now: datetime, phase: WorkItemPhase
    ) -> AnalysisWorkItem:
        """Publish one in-flight phase on the claim this tick holds.

        Args:
            item: The row this tick claimed.
            now: Tick instant recorded as the row's last change.
            phase: Execution marker to publish; the state is left as it is.

        Returns:
            The stored row, decoded.

        Raises:
            StaleLeaseFailure: If the claim is no longer live; nothing is written.
        """
        return self._work_items.publish(
            item,
            holder=self._holder,
            generation=item.attempt_generation,
            now=now,
            phase=phase,
        )

    def _report_terminal(
        self,
        item: AnalysisWorkItem,
        *,
        now: datetime,
        state: WorkItemState,
        phase: WorkItemPhase | None = None,
        called_provider: bool,
    ) -> WorkerTick:
        """Publish one terminal state and report it, publishing nothing if the claim lapsed.

        Args:
            item: The row this tick claimed.
            now: Tick instant recorded as the row's last change.
            state: Terminal state to publish.
            phase: Execution marker to publish beside it, or `None` to keep the stored one.
            called_provider: Whether this tick dispatched the attempt, for the report only.

        Returns:
            The tick's report, with `state=None` when the claim was no longer live.
        """
        try:
            published = self._work_items.publish(
                item,
                holder=self._holder,
                generation=item.attempt_generation,
                now=now,
                state=state,
                phase=phase,
            )
        except StaleLeaseFailure:
            return WorkerTick(
                claimed=item.work_item_id, state=None, called_provider=called_provider
            )
        return WorkerTick(
            claimed=item.work_item_id, state=published.state, called_provider=called_provider
        )

    def _report_failure(
        self,
        item: AnalysisWorkItem,
        *,
        now: datetime,
        error_code: ErrorCode,
        called_provider: bool,
    ) -> WorkerTick:
        """Publish `failed` with its closed code, publishing nothing if the claim lapsed.

        Args:
            item: The row this tick claimed.
            now: Tick instant recorded as the row's last change.
            error_code: Closed failure code the typed failure carried; it is the only failure fact
                stored, so no message, prompt or provider text reaches the row.
            called_provider: Whether this tick dispatched the attempt, for the report only.

        Returns:
            The tick's report, with `state=None` when the claim was no longer live.
        """
        try:
            published = self._work_items.publish(
                item,
                holder=self._holder,
                generation=item.attempt_generation,
                now=now,
                state=WorkItemState.FAILED,
                error_code=error_code,
            )
        except StaleLeaseFailure:
            return WorkerTick(
                claimed=item.work_item_id, state=None, called_provider=called_provider
            )
        return WorkerTick(
            claimed=item.work_item_id, state=published.state, called_provider=called_provider
        )


#: Most child calls one review dispatch may launch together, which is the plan's two-task bound.
TWO_WAY_SLOTS: Final[int] = 2

#: Longest prefix of a stage's identity digest carried in its replay key.
#:
#: The key is the caller-chosen `Idempotency-Key` grammar's shape, so it stays inside the documented
#: 8..128 URL-safe characters whatever the review's identifiers are, and it is derived from facts
#: already stored rather than minted per attempt — that is what lets a restarted stage answer from
#: the run it already committed.
_STAGE_KEY_DIGEST_CHARS: Final[int] = 40


def _stage_key(parent_run_id: RunId, stage: SplitStage, joined: tuple[str, ...]) -> str:
    """Return the replay key one review stage is recorded under.

    The key names the review it belongs to, the stage and, for the gap stage, the two committed
    results it joins, and nothing else: no clock, no key and no provider fact enters it, so the same
    stage of the same review derives the same key on a restart and a re-dispatch of a *different*
    pair derives a different one.

    Args:
        parent_run_id: Reserved run of the review parent whose stage this is.
        stage: Stage the key belongs to.
        joined: Durable identifiers the stage joins, in order; empty for an extraction.

    Returns:
        A URL-safe replay key inside the documented length bounds.
    """
    digest = payload_content_hash(
        {"parent_run_id": parent_run_id, "stage": stage.value, "joined": list(joined)}
    )
    return f"review.{stage.value}.{digest[:_STAGE_KEY_DIGEST_CHARS]}"


def _reported_micro_usd(cost: Decimal) -> int:
    """Convert a provider-reported dollar cost to integer micro-USD, rounding up.

    A provider that supplies a cost figure is recorded at that amount rather than repriced from its
    token counts. Rounding up keeps the ledger from understating a spend the provider has already
    made, which is the same rule the live guard's conversion applies; this copy exists because the
    API layer may not import the live spend policy, and the alternative — pricing the tokens and
    discarding the reported amount — would record a charge the provider did not make.

    Args:
        cost: Non-negative, finite amount in whole US dollars, as validated on the recorded usage.

    Returns:
        The amount in whole micro-USD, rounded up.

    Raises:
        ValueError: If the amount is negative or not finite. A malformed cost is a defect in a
            stored document, and inventing a value for it would misstate the ledger.
    """
    if not cost.is_finite():
        raise ValueError("a reported cost must be a finite amount")
    if cost < 0:
        raise ValueError("a reported cost cannot be negative; it would credit the ledger")
    return int((cost * MICRO_USD_PER_USD).to_integral_value(rounding=ROUND_CEILING))


def _charge_record(run: StoredAnalysisRun, *, now: datetime) -> SpendRecord:
    """Build the one ledger row a settled dispatch's run supports.

    The row follows the figures the run recorded rather than a preference, exactly as
    `LiveBudgetGuard` builds the row for a synchronous live call: a reported cost is `reported` at
    that amount, reported token counts are `estimated` at the published rates, and anything less is
    `unknown` with no figure at all. That keeps a queued dispatch and a request-time call pricing
    the same work the same way, and it keeps an unreported call chargeable at the per-call ceiling
    instead of looking free (T30).

    Args:
        run: The run the settled dispatch belonged to, read after its attempt was recorded.
        now: Instant the row records, supplied by the tick's clock.

    Returns:
        A `reported`, `estimated` or `unknown` record that satisfies its own basis invariant. Cached
        prompt tokens are absent because an operation run records no cached figure; the estimate
        therefore prices the whole prompt at the input rate, which can only overstate the call.
    """
    usage = _stored_usage(run)
    model = UNREPORTED_MODEL if run.model is None else run.model
    if usage.cost is not None:
        return SpendRecord(
            run_id=run.run_id,
            model=model,
            basis=SpendBasis.REPORTED,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_micro_usd=_reported_micro_usd(usage.cost),
            recorded_at=now,
        )
    if usage.input_tokens is not None and usage.output_tokens is not None:
        return SpendRecord(
            run_id=run.run_id,
            model=model,
            basis=SpendBasis.ESTIMATED,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cost_micro_usd=price_micro_usd(
                input_tokens=usage.input_tokens, output_tokens=usage.output_tokens, model=model
            ),
            recorded_at=now,
        )
    return SpendRecord(run_id=run.run_id, model=model, basis=SpendBasis.UNKNOWN, recorded_at=now)


def _stored_usage(run: StoredAnalysisRun) -> Usage:
    """Decode the usage one run recorded, treating anything undecodable as unreported.

    Args:
        run: Stored run whose usage column is decoded.

    Returns:
        The recorded figures, or an unknown-usage record when the run stored none. A document this
        build cannot decode is also reported as unknown rather than guessed: the ledger then charges
        the per-call ceiling, which can only overstate the spend, never understate it.
    """
    if run.usage is None:
        return Usage(unknown=True)
    try:
        return Usage.model_validate(dict(run.usage))
    except ValueError:
        return Usage(unknown=True)


def _recorded_pin(run: StoredAnalysisRun) -> tuple[SourcePin, int] | None:
    """Read the exact snapshot one extraction run pinned, with the catalog it mapped against.

    The pin is read from the run's own `inputs_pinned` checkpoint, which is the document its attempt
    wrote before any call, so the answer states what the child really read rather than what the
    queue row claims. A run without that document, or with a request document this reader does not
    know, is not a reuse candidate at all: its result cannot be compared with anything.

    Args:
        run: Stored run the child's row names.

    Returns:
        The source pin the run recorded and the catalog version it pinned, or `None` when the run
        holds no extraction pin document.
    """
    pinned = run.checkpoint_at(AnalysisRunStage.INPUTS_PINNED)
    if pinned is None:
        return None
    request = pinned.payload.get(REQUEST_KEY)
    if not isinstance(request, Mapping):
        return None
    document = cast("Mapping[str, object]", request)
    source_id = document.get("source_id")
    version = document.get("source_version")
    content_hash = document.get("content_hash")
    catalog_version = document.get("catalog_version")
    if (
        not isinstance(source_id, str)
        or not isinstance(content_hash, str)
        or isinstance(version, bool)
        or not isinstance(version, int)
        or isinstance(catalog_version, bool)
        or not isinstance(catalog_version, int)
    ):
        return None
    return (
        SourcePin(
            source_id=source_id,
            snapshot_id=source_id,
            version=version,
            content_hash=content_hash,
        ),
        catalog_version,
    )


def _stage_pins(
    pins: CompatibilityPins, stage: SplitStage, recorded: SourcePin
) -> tuple[SourcePin, ...]:
    """Return the review's pins with one stage's slot replaced by the pin its child really read.

    The substitution is what turns "may this child be reused" into an exact question: a child that
    read the pin the review authorised hashes to the review's own signature and is adopted, and a
    child that read another version, another hash or was mapped against another catalog version
    hashes differently and is refused instead.

    Args:
        pins: The review's pins, in the order its admission recorded its inputs.
        stage: Extraction stage whose slot is replaced.
        recorded: Pin the child's own attempt recorded.

    Returns:
        The pins a reuse decision compares with the review's own.
    """
    inputs = list(pins.input_pins)
    inputs[_STAGE_POSITION[stage]] = recorded
    return tuple(inputs)


def _threaded_children(children: Sequence[ChildCall]) -> tuple[ChildOutcome, ...]:
    """Run one batch of child callables and report one outcome per launched call.

    The batch is the strategy's, so it is never longer than `TWO_WAY_SLOTS`: one call runs inline on
    the calling thread, and two calls run on two threads whose join is the dispatch's own join. The
    caller's recorder is written by the callables themselves, so the peak it reports is what really
    ran together rather than how many callables were handed over.

    Args:
        children: Callables the strategy handed over, in report order.

    Returns:
        One outcome per call, in the order the calls settled.

    Raises:
        ValueError: If the batch holds more than two calls. That is a strategy defect: plan §3
            allows at most two outstanding provider tasks for one parent.
        BaseException: The first exception a child raised. A child's *typed* failure is an outcome,
            so an exception here is a defect rather than a run result, and it must not be swallowed.
    """
    if len(children) > TWO_WAY_SLOTS:
        raise ValueError(
            f"one review dispatch holds at most {TWO_WAY_SLOTS} child calls; a longer batch would "
            "dispatch a third simultaneous provider task this strategy never runs."
        )
    if len(children) == 1:
        return (children[0](),)
    outcomes: list[ChildOutcome | None] = [None] * len(children)
    failures: list[BaseException] = []

    def run(position: int, call: ChildCall) -> None:
        """Run one child call on its own thread and keep its outcome or its failure.

        Args:
            position: Index of the call in the batch, so the outcomes keep the batch's order.
            call: Callable to execute.
        """
        try:
            outcomes[position] = call()
        except BaseException as error:  # noqa: BLE001 - re-raised on the dispatching thread
            failures.append(error)

    threads = [
        threading.Thread(
            target=run,
            args=(position, call),
            name=f"{ANALYSIS_WORKER_CHILD_THREAD_PREFIX}{position}",
            daemon=True,
        )
        for position, call in enumerate(children)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if failures:
        raise failures[0]
    return tuple(outcome for outcome in outcomes if outcome is not None)
