"""Invariants of the serial and two-way extraction strategy (INF-D04).

One review run has three inference children: the advert requirements, the candidate CV findings and,
once both committed, the gap classification. They run in one serial chain today. Plan §3 allows one
bounded alternative — job and candidate together, joined by a single gap call — and this card
publishes it as `run_split`, a pure dependency runner with an injected executor, an injected
admission callback and an injected observer. These tests are the gate for what the runner promises.

**Overlap is proved, not asserted.** No test starts a thread or sleeps. A scripted executor records
the batches it was handed and the order its callables settled in, and a `SplitRecorder` records how
many calls were outstanding: a two-way run reports two outstanding and settles the candidate first,
while the report still holds the job outcome first. A third simultaneous call is impossible twice
over — the executor is never handed more than `MAX_CONCURRENT` callables, and a report claiming a
larger peak is refused.

**The bound and the join are structural.** The gap call is its own dispatch, joined on exactly the
two identifiers the committed children reported, and it never starts when either child failed,
partially finished or never ran. A child that never launched is `SKIPPED`, a refused run is
`BUDGET_REFUSED`, and a run that did not start gaps always names why in a closed label.

**Every fallback is deterministic.** A refused aggregate admission falls back to serial and still
joins; a known rate limit or timeout falls back before the admission is even asked; a run where not
even one call fits dispatches nothing; and a sibling that failed leaves its committed sibling's
result identifier reusable for a later request (D05's resumption). Each case is exercised over
scripted outcomes only.

**Nothing here reaches a provider, a database or a clock.** The module binds no transport, store or
time source, takes every effect as a callable, and the tests build their children from local
functions, so the suite's autouse transport guard stays in force and no test needs a network, a
migration or a fixture file.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from types import ModuleType
from typing import Final

import pytest

import roleward.engine.runtime.analysis_split as analysis_split
from roleward.engine.runtime.analysis_split import (
    MAX_CONCURRENT,
    REPORT_ORDER,
    ChildCall,
    ChildOutcome,
    ChildStatus,
    SplitLimits,
    SplitReason,
    SplitRecorder,
    SplitReport,
    SplitStage,
    Strategy,
    run_split,
)

#: Synthetic durable identifiers the committed children hand to the gap call.
JOB_RESULT: Final[str] = "result:job-1"
CANDIDATE_RESULT: Final[str] = "result:candidate-1"
GAP_RESULT: Final[str] = "result:gaps-1"

#: A two-way run's limits: two slots, and one call that fits.
TWO_SLOTS: Final[SplitLimits] = SplitLimits(max_concurrent=2, single_task_fits=True)

#: A serial run's limits: one slot, and one call that fits.
ONE_SLOT: Final[SplitLimits] = SplitLimits(max_concurrent=1, single_task_fits=True)


def committed(stage: SplitStage) -> ChildOutcome:
    """Return the committed outcome one stage produces in the happy path.

    Args:
        stage: Child the outcome belongs to.

    Returns:
        A committed outcome naming that stage's synthetic durable identifier.
    """
    identifiers = {
        SplitStage.JOB: JOB_RESULT,
        SplitStage.CANDIDATE: CANDIDATE_RESULT,
        SplitStage.GAPS: GAP_RESULT,
    }
    return ChildOutcome(stage, ChildStatus.COMMITTED, identifiers[stage])


def committed_all() -> dict[SplitStage, ChildOutcome]:
    """Return a scripted committed outcome for every stage, keyed by stage.

    Returns:
        A fresh mapping, so a test may replace one stage's outcome without touching another test.
    """
    return {stage: committed(stage) for stage in REPORT_ORDER}


class Scripted:
    """A deterministic provider stand-in: scripted child outcomes and a dispatch log.

    Every callable the module may be handed is a method here, so a test passes `script.job`,
    `script.candidate`, `script.gaps`, `script.admit` and `script.execute` to `run_split` and reads
    the batches and completions afterwards. Nothing blocks, sleeps or starts a thread: the executor
    invokes whichever callables it decides to run and returns their outcomes.

    Args:
        outcomes: The outcome each stage's callable returns.
        admits: Whether the aggregate admission callback accepts the overlap.
    """

    def __init__(self, outcomes: dict[SplitStage, ChildOutcome], *, admits: bool = True) -> None:
        """Record the scripted outcomes and start an empty dispatch log.

        Args:
            outcomes: The outcome each stage's callable returns.
            admits: Whether the aggregate admission callback accepts the overlap.
        """
        self.outcomes = outcomes
        self.admits = admits
        self.latch: list[str] = []
        self.batches: list[int] = []
        self.admissions: list[tuple[SplitStage, ...]] = []

    def job(self) -> ChildOutcome:
        """Complete the advert child with its scripted outcome."""
        return self._record(SplitStage.JOB)

    def candidate(self) -> ChildOutcome:
        """Complete the candidate child with its scripted outcome."""
        return self._record(SplitStage.CANDIDATE)

    def gaps(self, job_id: str, candidate_id: str) -> ChildOutcome:
        """Complete the gap child over the two identifiers it was joined on.

        Args:
            job_id: Committed advert result identifier the module supplied.
            candidate_id: Committed candidate result identifier the module supplied.

        Returns:
            The scripted gap outcome.
        """
        self.latch.append(f"gaps:{job_id}:{candidate_id}")
        return self.outcomes[SplitStage.GAPS]

    def admit(self, stages: tuple[SplitStage, ...]) -> bool:
        """Answer the aggregate admission request, recording what it was asked for.

        Args:
            stages: The stages the caller asks to overlap.

        Returns:
            The scripted admission answer.
        """
        self.admissions.append(stages)
        return self.admits

    def execute(self, children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Run every callable in one batch, in the order it was handed over.

        Args:
            children: Callables the module dispatched together.

        Returns:
            One outcome per callable, in batch order.
        """
        self.batches.append(len(children))
        return [child() for child in children]

    def _record(self, stage: SplitStage) -> ChildOutcome:
        """Record one child's completion and return its scripted outcome.

        Args:
            stage: Child that completed.

        Returns:
            The scripted outcome for that stage.
        """
        self.latch.append(stage.value)
        return self.outcomes[stage]


def _quiet(stage: SplitStage, status: ChildStatus) -> None:
    """Ignore one observed stage, which is the default observer for these tests.

    Args:
        stage: Child that settled.
        status: Status it settled as.
    """


def run_scripted(
    script: Scripted,
    *,
    strategy: Strategy,
    limits: SplitLimits,
    execute: Callable[[Sequence[ChildCall]], Sequence[ChildOutcome]] | None = None,
    admit: Callable[[tuple[SplitStage, ...]], bool] | None = None,
    observe: Callable[[SplitStage, ChildStatus], None] | None = None,
    recorder: SplitRecorder | None = None,
) -> SplitReport:
    """Run one scripted review under the requested strategy.

    Args:
        script: Scripted provider stand-in whose children and admission are used.
        strategy: Strategy the run requests.
        limits: Admission facts of the run.
        execute: Executor to use instead of the scripted serial one.
        admit: Admission callback to use instead of the scripted one.
        observe: Observer to use instead of the quiet default.
        recorder: Recorder the executor writes, or `None` for the module's own.

    Returns:
        The report the run published.
    """
    return run_split(
        strategy=strategy,
        limits=limits,
        execute_job=script.job,
        execute_candidate=script.candidate,
        execute_gaps=script.gaps,
        admit=script.admit if admit is None else admit,
        execute=script.execute if execute is None else execute,
        observe=_quiet if observe is None else observe,
        recorder=recorder,
    )


def outcome_statuses(report: SplitReport) -> tuple[ChildStatus, ...]:
    """Return the report's three statuses in report order.

    Args:
        report: Report to read.

    Returns:
        The statuses of the job, candidate and gap outcomes, in that order.
    """
    return tuple(outcome.status for outcome in report.outcomes)


def test_serial_runs_the_three_stages_in_order_and_starts_gaps_last() -> None:
    """A serial run dispatches one child at a time and joins the gap call on both results."""
    script = Scripted(committed_all())

    report = run_scripted(script, strategy=Strategy.SERIAL, limits=TWO_SLOTS)

    assert script.batches == [1, 1, 1]
    assert script.latch == ["job", "candidate", f"gaps:{JOB_RESULT}:{CANDIDATE_RESULT}"]
    assert script.admissions == []
    assert report.strategy is Strategy.SERIAL
    assert report.gap_started is True
    assert report.serial_fallback_reason is None
    assert report.peak_outstanding == 1
    assert report.outcomes == tuple(committed_all()[stage] for stage in REPORT_ORDER)


def test_two_way_overlaps_the_job_and_candidate_and_peaks_at_two() -> None:
    """Both children are outstanding together, and a candidate-first settle keeps report order."""
    script = Scripted(committed_all())
    recorder = SplitRecorder()

    def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Report both children outstanding, then settle the candidate before the advert."""
        script.batches.append(len(children))
        if len(children) == 1:
            recorder.started(SplitStage.GAPS)
            gaps = children[0]()
            recorder.finished(SplitStage.GAPS)
            return [gaps]
        recorder.started(SplitStage.JOB)
        recorder.started(SplitStage.CANDIDATE)
        settled = (children[1](), children[0]())
        recorder.finished(SplitStage.CANDIDATE)
        recorder.finished(SplitStage.JOB)
        return settled

    report = run_scripted(
        script, strategy=Strategy.TWO_WAY, limits=TWO_SLOTS, execute=execute, recorder=recorder
    )

    assert report.strategy is Strategy.TWO_WAY
    assert report.peak_outstanding == MAX_CONCURRENT
    assert recorder.peak == 2
    assert recorder.dispatched == (SplitStage.JOB, SplitStage.CANDIDATE, SplitStage.GAPS)
    assert recorder.settled == (SplitStage.CANDIDATE, SplitStage.JOB, SplitStage.GAPS)
    assert script.latch == ["candidate", "job", f"gaps:{JOB_RESULT}:{CANDIDATE_RESULT}"]
    assert script.batches == [2, 1]
    assert report.outcomes == tuple(committed_all()[stage] for stage in REPORT_ORDER)
    assert report.gap_started is True
    assert report.serial_fallback_reason is None


def test_a_third_simultaneous_call_is_never_dispatched() -> None:
    """No dispatch holds a third call, gaps is its own later batch, and the bound is enforced."""
    script = Scripted(committed_all())

    report = run_scripted(script, strategy=Strategy.TWO_WAY, limits=TWO_SLOTS)

    assert max(script.batches) == MAX_CONCURRENT
    assert script.batches == [2, 1]
    assert script.latch == ["job", "candidate", f"gaps:{JOB_RESULT}:{CANDIDATE_RESULT}"]
    assert report.peak_outstanding == MAX_CONCURRENT
    with pytest.raises(ValueError, match="peak_outstanding"):
        SplitReport(
            strategy=Strategy.TWO_WAY,
            outcomes=tuple(committed_all()[stage] for stage in REPORT_ORDER),
            peak_outstanding=MAX_CONCURRENT + 1,
            serial_fallback_reason=None,
            gap_started=True,
        )


def test_budget_admission_is_required_before_both_children_dispatch() -> None:
    """The aggregate admission is asked once for the pair, before either child is dispatched."""
    script = Scripted(committed_all())

    def admit(stages: tuple[SplitStage, ...]) -> bool:
        """Record the admission request in the same log the children write to.

        Args:
            stages: Stages the module asks to overlap.

        Returns:
            `True`, so the run may overlap.
        """
        script.latch.append(f"admit:{','.join(stage.value for stage in stages)}")
        script.admissions.append(stages)
        return True

    report = run_scripted(script, strategy=Strategy.TWO_WAY, limits=TWO_SLOTS, admit=admit)

    assert script.admissions == [(SplitStage.JOB, SplitStage.CANDIDATE)]
    assert script.latch[:3] == [
        "admit:job,candidate",
        "job",
        "candidate",
    ]
    assert report.strategy is Strategy.TWO_WAY
    assert report.gap_started is True


def test_a_refused_admission_falls_back_to_serial() -> None:
    """A refused overlap runs the children one at a time and still joins the gap call."""
    script = Scripted(committed_all(), admits=False)

    report = run_scripted(script, strategy=Strategy.TWO_WAY, limits=TWO_SLOTS)

    assert script.batches == [1, 1, 1]
    assert report.strategy is Strategy.SERIAL
    assert report.serial_fallback_reason == SplitReason.BUDGET
    assert report.peak_outstanding == 1
    assert report.gap_started is True
    assert script.latch == ["job", "candidate", f"gaps:{JOB_RESULT}:{CANDIDATE_RESULT}"]


@pytest.mark.parametrize(
    ("strategy", "limits"),
    [
        (Strategy.TWO_WAY, SplitLimits(max_concurrent=2, single_task_fits=False)),
        (Strategy.SERIAL, SplitLimits(max_concurrent=1, single_task_fits=False)),
    ],
)
def test_a_single_task_that_does_not_fit_dispatches_nothing(
    strategy: Strategy, limits: SplitLimits
) -> None:
    """A run that cannot admit one call reports exhaustion without dispatching or admitting."""
    script = Scripted(committed_all())

    def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Fail the test when the run dispatches although nothing fits.

        Args:
            children: Callables the module dispatched.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because no dispatch may happen.
        """
        raise AssertionError(f"dispatched {len(children)} calls although nothing fits")

    def admit(stages: tuple[SplitStage, ...]) -> bool:
        """Fail the test when the run asks to overlap work it cannot pay for.

        Args:
            stages: Stages the module asks to overlap.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because no overlap may be admitted.
        """
        raise AssertionError(f"asked to admit {stages} although nothing fits")

    report = run_scripted(script, strategy=strategy, limits=limits, execute=execute, admit=admit)

    assert script.latch == []
    assert script.batches == []
    assert script.admissions == []
    assert outcome_statuses(report) == (ChildStatus.BUDGET_REFUSED,) * 3
    assert {outcome.reason for outcome in report.outcomes} == {SplitReason.BUDGET}
    assert report.strategy is Strategy.SERIAL
    assert report.serial_fallback_reason == SplitReason.BUDGET
    assert report.gap_started is False
    assert report.peak_outstanding == 0


@pytest.mark.parametrize(
    ("status", "label"),
    [
        (ChildStatus.FAILED, SplitReason.CHILD_FAILED),
        (ChildStatus.PARTIAL, SplitReason.CHILD_PARTIAL),
    ],
)
def test_a_failed_or_partial_child_prevents_gaps_and_reports_the_sibling(
    status: ChildStatus, label: SplitReason
) -> None:
    """A child that did not commit blocks gaps while its committed sibling keeps its result."""
    outcomes = committed_all()
    outcomes[SplitStage.CANDIDATE] = ChildOutcome(
        SplitStage.CANDIDATE, status, None, "invalid_output"
    )
    script = Scripted(outcomes)

    report = run_scripted(script, strategy=Strategy.TWO_WAY, limits=TWO_SLOTS)

    job = report.outcome(SplitStage.JOB)
    assert job.status is ChildStatus.COMMITTED
    assert job.result_id == JOB_RESULT
    assert report.outcome(SplitStage.CANDIDATE).status is status
    assert report.outcome(SplitStage.CANDIDATE).result_id is None
    assert report.outcome(SplitStage.GAPS).status is ChildStatus.SKIPPED
    assert report.gap_started is False
    assert report.serial_fallback_reason == label
    assert report.strategy is Strategy.TWO_WAY
    assert not any(entry.startswith("gaps:") for entry in script.latch)
    assert script.latch == ["job", "candidate"]


def test_an_unstarted_sibling_is_marked_skipped() -> None:
    """A handed-over callable the executor never ran is skipped rather than assumed to have run."""
    outcomes = committed_all()
    outcomes[SplitStage.JOB] = ChildOutcome(SplitStage.JOB, ChildStatus.FAILED, None, "timed_out")
    script = Scripted(outcomes)

    def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Launch only the first callable, as an executor stopped before the second would.

        Args:
            children: Callables the module dispatched.

        Returns:
            The outcome of the advert child alone; the candidate was never launched.
        """
        script.batches.append(len(children))
        return [children[0]()]

    report = run_scripted(script, strategy=Strategy.TWO_WAY, limits=TWO_SLOTS, execute=execute)

    assert script.batches == [2]
    assert report.outcome(SplitStage.JOB).status is ChildStatus.FAILED
    candidate = report.outcome(SplitStage.CANDIDATE)
    assert candidate.status is ChildStatus.SKIPPED
    assert candidate.reason == SplitReason.NOT_STARTED
    assert candidate.result_id is None
    assert report.outcome(SplitStage.GAPS).status is ChildStatus.SKIPPED
    assert report.gap_started is False
    assert report.serial_fallback_reason == SplitReason.CHILD_FAILED
    assert report.peak_outstanding == 2


@pytest.mark.parametrize(
    ("limits", "label"),
    [
        (
            SplitLimits(max_concurrent=2, single_task_fits=True, rate_limited=True),
            SplitReason.RATE_LIMITED,
        ),
        (
            SplitLimits(max_concurrent=2, single_task_fits=True, timed_out=True),
            SplitReason.TIMED_OUT,
        ),
    ],
)
def test_a_rate_limited_or_timed_out_run_falls_back_and_names_the_reason(
    limits: SplitLimits, label: SplitReason
) -> None:
    """A known provider limit forbids the overlap before the admission is even asked."""
    script = Scripted(committed_all())

    def admit(stages: tuple[SplitStage, ...]) -> bool:
        """Fail the test when a known provider limit still reaches the admission.

        Args:
            stages: Stages the module asks to overlap.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because the limit is read first.
        """
        raise AssertionError(f"asked to admit {stages} although the provider limited the run")

    report = run_scripted(script, strategy=Strategy.TWO_WAY, limits=limits, admit=admit)

    assert script.admissions == []
    assert script.batches == [1, 1, 1]
    assert report.strategy is Strategy.SERIAL
    assert report.serial_fallback_reason == label
    assert report.peak_outstanding == 1
    assert report.gap_started is True


def test_the_report_order_is_stable_regardless_of_completion_order() -> None:
    """Two runs that settle in opposite orders publish the same outcome order."""

    def reported(order: tuple[int, int]) -> tuple[SplitReport, list[SplitStage]]:
        """Run the two children in one completion order and return its report and observation.

        Args:
            order: Indices within the two-child batch, in the order the executor runs them.

        Returns:
            The report, and the order the run observed its stages settle in.
        """
        script = Scripted(committed_all())
        observed: list[SplitStage] = []

        def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
            """Complete a two-child batch in the requested order.

            Args:
                children: Callables the module dispatched.

            Returns:
                Their outcomes in the requested completion order.
            """
            if len(children) == 1:
                return [children[0]()]
            return [children[index]() for index in order]

        def observe(stage: SplitStage, status: ChildStatus) -> None:
            """Record one observed stage.

            Args:
                stage: Child that settled.
                status: Status it settled as.
            """
            observed.append(stage)

        report = run_scripted(
            script,
            strategy=Strategy.TWO_WAY,
            limits=TWO_SLOTS,
            execute=execute,
            observe=observe,
        )
        return report, observed

    forward, forward_observed = reported((0, 1))
    backward, backward_observed = reported((1, 0))

    assert [outcome.stage for outcome in forward.outcomes] == list(REPORT_ORDER)
    assert [outcome.stage for outcome in backward.outcomes] == list(REPORT_ORDER)
    assert forward.outcomes == backward.outcomes
    assert forward_observed == [SplitStage.JOB, SplitStage.CANDIDATE, SplitStage.GAPS]
    assert backward_observed == [SplitStage.CANDIDATE, SplitStage.JOB, SplitStage.GAPS]


@pytest.mark.parametrize(
    ("strategy", "limits"),
    [
        (Strategy.SERIAL, SplitLimits(max_concurrent=0, single_task_fits=True)),
        (Strategy.SERIAL, SplitLimits(max_concurrent=3, single_task_fits=True)),
        (Strategy.TWO_WAY, SplitLimits(max_concurrent=1, single_task_fits=True)),
        (Strategy.TWO_WAY, SplitLimits(max_concurrent=3, single_task_fits=True)),
    ],
)
def test_an_invalid_concurrency_is_refused(strategy: Strategy, limits: SplitLimits) -> None:
    """A concurrency the strategy cannot run is refused at entry, before anything is dispatched."""
    script = Scripted(committed_all())

    def execute(children: Sequence[ChildCall]) -> Sequence[ChildOutcome]:
        """Fail the test when an invalid concurrency still dispatches.

        Args:
            children: Callables the module dispatched.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because the run is refused before dispatch.
        """
        raise AssertionError(f"dispatched {len(children)} calls under invalid concurrency")

    def admit(stages: tuple[SplitStage, ...]) -> bool:
        """Fail the test when an invalid concurrency still reaches the admission.

        Args:
            stages: Stages the module asks to overlap.

        Returns:
            Never returns.

        Raises:
            AssertionError: Always, because the run is refused before admission.
        """
        raise AssertionError(f"asked to admit {stages} under invalid concurrency")

    with pytest.raises(ValueError, match="max_concurrent|two-way"):
        run_scripted(script, strategy=strategy, limits=limits, execute=execute, admit=admit)

    assert script.batches == []
    assert script.latch == []
    assert script.admissions == []


def test_the_module_needs_no_provider_database_or_clock() -> None:
    """The runner binds no transport, store or clock and takes every effect as a callable."""
    forbidden = {
        "asyncio",
        "datetime",
        "http",
        "httpx",
        "logging",
        "random",
        "socket",
        "sqlite3",
        "threading",
        "time",
    }
    bound = {name for name, value in vars(analysis_split).items() if isinstance(value, ModuleType)}

    assert bound.isdisjoint(forbidden)
    assert not [name for name in bound if name.startswith("roleward")]
    assert "run_split" in vars(analysis_split)
    signature = inspect.signature(run_split)
    assert set(signature.parameters) == {
        "strategy",
        "limits",
        "execute_job",
        "execute_candidate",
        "execute_gaps",
        "admit",
        "execute",
        "observe",
        "recorder",
    }
    assert all(
        parameter.kind is inspect.Parameter.KEYWORD_ONLY
        for parameter in signature.parameters.values()
    )
