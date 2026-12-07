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
Only `job` rows are claimed, because only they have an executor; a `review` parent stays `queued`
until INF-A06 wires the review strategy, and an explicit review retry is refused there too. The
budget admission is optional at construction (`DispatchBudget`): the lifespan composition does not
yet pass a configured port, and a worker built without one writes the marker and settles nothing
rather than inventing a ceiling. The lease is not renewed while the provider call is in flight, so
the configured lease must outlast one bounded call; a claimant that does outlive its lease simply
cannot publish, which is the fence this card proves.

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
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from roleward.adapters.persistence.spend_reservations import (
    ReservationRequest,
    SpendReservationPort,
)
from roleward.adapters.persistence.sqlite.analysis_runs import (
    AnalysisRunStage,
    SqliteAnalysisRuns,
    StoredAnalysisRun,
)
from roleward.adapters.persistence.sqlite.analysis_work_items import (
    AnalysisWorkItem,
    AnalysisWorkItemStore,
    StaleLeaseFailure,
    WorkItemPhase,
    WorkItemState,
)
from roleward.api.analysis import AnalysisService, PinnedPhase
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import NotFoundFailure, RolewardError

#: Logger this module's records are written to, including the lifespan's start-up skip.
ANALYSIS_WORKER_LOGGER_NAME: Final[str] = "roleward.api.analysis_worker"

#: Logger the one background loop reports an unexpected tick failure on.
#:
#: It records the exception's class name and nothing else: a driver message can carry a statement, a
#: path or a stored value, and no worker record may become a place where those reach a log.
_LOGGER: Final[logging.Logger] = logging.getLogger(ANALYSIS_WORKER_LOGGER_NAME)

#: Event name one tick that failed outside the typed vocabulary reports.
ANALYSIS_WORKER_TICK_FAILED_EVENT: Final[str] = "analysis.worker.tick_failed"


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


@dataclass(frozen=True, slots=True)
class DispatchBudget:
    """The spend port and the ceiling one dispatch reserves before its provider call.

    A worker built without this value writes the dispatch marker and reserves nothing, which is the
    state the lifespan composition is in until it is given a configured port. The two members travel
    together because a ceiling without a port withholds nothing and a port without a ceiling would
    have to invent the worst case of a call.

    Attributes:
        reservations: Reservation port the hold is taken through and settled against. It decides
            budget admission under the write lock and never calls a provider.
        max_cost_micros: Worst case of one call in integer micro-USD, computed by the composition
            from the configured per-call ceiling rather than from a provider reply.
    """

    reservations: SpendReservationPort
    max_cost_micros: int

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
        called_provider: True when the tick dispatched the pinned attempt to the provider boundary
            (the non-replay path), False when it only re-rendered a committed analysis or claimed
            nothing. It reports what the tick started, not what the provider answered.
    """

    claimed: str | None
    state: WorkItemState | None
    called_provider: bool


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
        _budget: Spend port and worst-case ceiling one dispatch reserves, or `None` when this worker
            was composed without budget admission.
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
                that the call costs nothing.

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
            # hold's ceiling, and the row is reported interrupted so only an explicit retry
            # continues it.
            self._settle_unknown(item.reservation_id, now=now)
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

    def _settle_unknown(self, reservation_id: str | None, *, now: datetime) -> None:
        """Settle an open hold whose call outcome nobody knows, at the hold's own ceiling.

        Args:
            reservation_id: Hold the claimed row still names, or `None` when it holds none.
            now: Settlement instant.

        Returns:
            None.
        """
        self._settle(reservation_id, usage_known=False, spent_micros=None, now=now)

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
            self._settle_hold(hold, called=called, now=now)
            return WorkerTick(claimed=item.work_item_id, state=None, called_provider=not replay)
        except RolewardError as error:
            self._settle_hold(hold, called=called, now=now)
            return self._report_failure(
                item,
                now=now,
                error_code=error.code,
                called_provider=not replay,
            )
        self._settle_hold(hold, called=called, now=now)
        return self._report_terminal(
            item,
            now=now,
            state=WorkItemState.COMPLETE,
            phase=WorkItemPhase.READY,
            called_provider=not replay,
        )

    def _settle_hold(self, hold: str | None, *, called: bool, now: datetime) -> None:
        """Close one attempt's hold with the disposition its own facts justify.

        A dispatched call is settled as unknown even when it succeeded: this worker holds no
        recorded charge, and a provider may bill for a call whose reply it never saw. A call that
        never crossed the request boundary was never made, so it settles as a measured zero.

        Args:
            hold: Open hold this attempt was admitted under, or `None`.
            called: True when the attempt reached the provider request boundary.
            now: Settlement instant.

        Returns:
            None.
        """
        if called:
            self._settle_unknown(hold, now=now)
            return
        self._settle(hold, usage_known=True, spent_micros=0, now=now)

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
