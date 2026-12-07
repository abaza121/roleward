"""Fixture benchmark comparing serial and bounded-parallel public research.

Plan section 4 ("Experiment and promotion protocol") fixes what an inference comparison publishes
before any promotion decision, and its research-transfer note asks for exactly one experiment on the
acquisition path: "Compare sequential public query acquisition with bounded parallel fetches inside
the existing acquisition port and one shared query/source/byte/time budget." This module is that
comparison, and only that comparison. It drives the existing `TopicAcquisition` seam one public
query at a time, once serially and once with a bounded number of reservations outstanding, and
reports a per-task outcome, a report row and the peak outstanding count the executor observed. It is
developer tooling: nothing reachable from a learner operation imports it, no adapter or setting
selects a variant, and the fixture transport is the only acquisition the tests inject.

Why acquisition is the unit of comparison
-----------------------------------------
Research is the acquisition hotspot: several public queries can run independently, but the aggregate
budget, the public-safe allowlist and the source decision are shared. A benchmark that measured each
query alone would prove nothing, so one run owns one `ResearchBudget` and every task is charged to
it. The arms share the same tasks, the same budget and the same acquisition results, so any
difference between their outcome tuples is the harness's own doing and not the fixture's.

Deduplicate before allocation
-----------------------------
Two tasks whose `PublicTopicQuery` is the same acquisition -- the same normalised topic label, the
same set of public context terms in any order, the same domain hint, result limit and policy version
-- share one reservation. The second task's outcome is `duplicate`, it spends no query and no byte,
and it is reported rather than dropped, because a task with no row is a task a reader cannot audit.
Duplicates are judged before the aggregate query cap, so a repeated label stays `duplicate` even
when the cap has already been reached.

One aggregate budget, and no silent narrowing
---------------------------------------------
`max_queries` and `max_bytes` are counted across the whole run, never per task. A task that would
exceed either cap is `limited` with the closed reason `budget_exhausted` and its passages are
withheld whole: the harness never keeps the passages that happen to fit, because a narrowed result
read as a complete one is the failure mode Engine Spec section 4.4 calls silent truncation. A task
that arrives after the aggregate query cap is `not_attempted` with the same reason. The bytes a task
would have spent are only charged when its passages are accepted, so `bytes_spent` is the aggregate
of what the run actually retained.

Bounded reservations, measured honestly
---------------------------------------
`max_reservations` bounds acquisitions that are admitted and not yet settled. The default executor
`run_deterministic` is a deterministic interleaving: no thread, no sleep and no wall clock. It
admits up to the bound in fifo waves, runs the wave's acquisitions in order and settles each one as
it completes, so the peak is the bound whenever the run holds enough work. That models the
reservation a real bounded executor would hold, not Python concurrency; the module says so instead
of implying a threaded speed-up it never measures. A caller may inject a threaded executor, which
must honour the same bound: every reservation the harness hands over is callable,
`ResearchReservation.reserve()`
declares admission before the call, and the harness refuses a run whose observed peak exceeds the
bound instead of reporting a quietly over-budget arm.

Same answer both ways
---------------------
Task order is the harness's own and never the completion order: tasks sort by casefolded facet and
then by the casefolded query key, and the outcomes and rows are emitted in that order. The aggregate
budget is allocated in that order too, so a byte cap limits the same task in both arms and a caller
cannot change the answer by reordering its task list. For the same tasks, budget and acquisition
results, serial and bounded parallel therefore produce equal supported passage keys and equal
limitation labels; only `peak_outstanding` and the timings differ.

Public-safe terms only
----------------------
Every query is rebuilt through `build_public_query` at the benchmark boundary, so the five public
fields are re-proved before anything is acquired and a duck-typed object cannot smuggle a private
field past the seam. A task facet is checked with the port's own label rule, because a facet is a
public label; a private-shaped facet is refused with `PRIVATE_QUERY` before the acquisition port is
called and the refused text is never echoed. An outcome carries ordering keys only -- each key is
the casefolded source title and version, never an excerpt, URL or page locator -- so neither an
outcome nor a report row has a slot a prompt, quote, credential or learner datum could occupy.
Passage bytes are counted, never stored.

The report contract
-------------------
One `ReportRow` per task is filed under the labelled registry case `learning-research-001`, whose
facets and budget the experiment reuses. The timing source is injected as the report contract's
`Clock`, and each row measures queue (allocation to admission), provider completion (the acquisition
call), validating (result interrogation), commit (outcome allocation) and click to rendered
(allocation to row); `request_to_first_delta` stays `None` because research is not a provider stream
and the row's transport is `buffered`. Usage is unknown, not zero: the fixture reports no token or
spend figure, so every usage field is `None` with `spend_known=False`. Every row is `scripted=True`,
`live_disposition="unmeasured"` and `unmeasured_reason="scripted_replay"`.

Boundaries
----------
The module imports engine ports, the engine's closed unresolved-reason vocabulary and the developer
report contract. It imports no adapter, provider, transport, setting, route or worker, registers
nothing, and opens no socket or file. No live search, URL fetch or credential exists on this path;
the acceptance tests inject `FixtureTopicAcquisition`, which is socket-free by construction. The
benchmark is a comparison harness, not a production strategy: nothing here becomes the default.

Two deviations from the card's sketch are deliberate and reported. The executor seam answers
`TopicResult | None`, because a provider failure has to survive as one task's closed limitation
rather than abort the whole arm; `None` means the reservation recorded a failure and its measured
outcome is what the benchmark reports. And the reservations handed to the executor expose
`reserve()`, because `peak_outstanding` must be measurable for a sequential interleaving that never
overlaps Python calls.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final, Literal

from roleward.dev.inference_report import (
    BUFFERED,
    COMPLETE,
    UNMEASURED,
    Clock,
    CountRecord,
    Outcome,
    PhaseTimer,
    ReportRow,
    Strategy,
    TimingRecord,
    UsageRecord,
)
from roleward.engine.ports.topic_research import (
    PRIVATE_QUERY_MESSAGE,
    PublicTopicQuery,
    TopicPassage,
    TopicRefusal,
    TopicResearchError,
    TopicResult,
    TopicStatus,
    build_public_query,
    passage_order_key,
)
from roleward.engine.runtime.errors import BudgetFailure, ProviderFailure
from roleward.engine.runtime.topic_research import (
    REFUSAL_REASONS,
    TopicUnresolvedReason,
)

#: Most acquisitions a bounded-parallel arm may hold outstanding at once.
#:
#: The plan bounds the experiment to a small number of independent fetches so a comparison cannot
#: become a crawl. A budget that asks for more is refused rather than silently clamped, because an
#: arm measured at another bound would not be the arm the caller asked to compare.
MAX_RESERVATIONS: Final[int] = 2

#: Outstanding acquisitions a serial arm allows: exactly one, in allocation order.
SERIAL_BOUND: Final[int] = 1

#: The labelled registry case this harness reuses; its facets and budget are the benchmark inputs.
RESEARCH_CASE_ID: Final[str] = "learning-research-001"

#: Version of that registry case, so every row pins the frozen input it belongs to.
RESEARCH_CASE_VERSION: Final[int] = 1

#: Closed unmeasured reason of a scripted row: the run replays fixtures, never a provider.
SCRIPTED_REASON: Final[str] = "scripted_replay"

#: What one task of the benchmark yielded.
#:
#: `supported` carries permitted passages; `limited` carries a closed limitation; `blocked` means
#: the port refused the query itself; `duplicate` means an equal query already held the reservation;
#: and `not_attempted` means the aggregate query cap was reached before this task could be admitted.
type ResearchStatus = Literal["supported", "limited", "blocked", "duplicate", "not_attempted"]

#: One reservation as the injected executor sees it: a callable acquisition and its admission hook.
type AcquisitionWork = Callable[[], TopicResult | None]

#: The work an executor drives, and the bound it may never exceed.
#:
#: The executor receives one callable per reservation and must return one answer per callable, in
#: reservation order. An answer is `None` exactly when the reservation recorded a provider failure;
#: the failure itself is never re-raised, so one stalled source cannot abort the other tasks' rows.
type Executor = Callable[[Sequence[AcquisitionWork], int], Sequence[TopicResult | None]]

#: One public acquisition the benchmark can ask the fixture transport for.
type Acquire = Callable[[PublicTopicQuery], TopicResult]

#: Identity of one acquisition, used for deduplication before allocation.
#:
#: Context terms are sorted because the fixture matches all of them and their order changes nothing
#: about the acquisition; the label is casefolded because two spellings of one topic are one query.
type QueryKey = tuple[str, tuple[str, ...], str, int, str]

#: Every member of the closed outcome vocabulary, used to validate a hand-built outcome.
RESEARCH_STATUSES: Final[tuple[ResearchStatus, ...]] = (
    "supported",
    "limited",
    "blocked",
    "duplicate",
    "not_attempted",
)

#: Refusals that block the query itself rather than the source coverage it asked for.
BLOCKED_REFUSALS: Final[frozenset[TopicRefusal]] = frozenset(
    {TopicRefusal.PRIVATE_QUERY, TopicRefusal.INVALID_QUERY}
)

#: Report outcome of each research status.
#:
#: A supported task completed, a limited task produced a partial answer, and a refused or unadmitted
#: task produced none. A duplicate is complete: the acquisition it needed was made once and the
#: answer is available, which is what reuse means here.
REPORT_OUTCOMES: Final[Mapping[ResearchStatus, Outcome]] = MappingProxyType(
    {
        "supported": COMPLETE,
        "limited": "partial",
        "blocked": "failed",
        "duplicate": COMPLETE,
        "not_attempted": "failed",
    }
)


@dataclass(frozen=True, slots=True)
class ResearchBudget:
    """One run's aggregate acquisition budget, shared by both variants.

    Attributes:
        max_queries: Most acquisitions the whole run may issue, duplicates and refusals included
            once a reservation is admitted.
        max_bytes: Most UTF-8 passage bytes the whole run may retain. A task whose permitted
            passages would cross the cap is reported `limited` and retains none of them.
        max_reservations: Most acquisitions outstanding at once, from 1 to `MAX_RESERVATIONS`.
            It bounds the bounded-parallel arm; the serial arm always runs at `SERIAL_BOUND`.
    """

    max_queries: int
    max_bytes: int
    max_reservations: int = MAX_RESERVATIONS

    def __post_init__(self) -> None:
        """Prove the budget is a small, non-negative, bounded request.

        Raises:
            ValueError: If a query or byte cap is not a non-negative integer, or the reservation
                count is outside 1..`MAX_RESERVATIONS`. Each case is a benchmark-setup defect, not a
                learner-facing outcome.
        """
        for name in ("max_queries", "max_bytes"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if (
            type(self.max_reservations) is not int
            or not 1 <= self.max_reservations <= MAX_RESERVATIONS
        ):
            raise ValueError(
                f"max_reservations must be an integer in 1..{MAX_RESERVATIONS}, because a wider "
                "bound would not be the comparison the plan fixes"
            )


@dataclass(frozen=True, slots=True)
class ResearchTask:
    """One public query the benchmark may acquire, filed under an objective facet.

    Attributes:
        query: Public-safe query for the acquisition, already validated by the port.
        facet: Public label of the objective facet this query covers, for example
            `retry delay includes jitter`. It is what an outcome reports, so the benchmark can say
            which facet a limitation belongs to without repeating the query.
    """

    query: PublicTopicQuery
    facet: str

    def __post_init__(self) -> None:
        """Prove the query is a validated public value and the facet is a public label.

        Raises:
            TopicResearchError: With kind `PRIVATE_QUERY` when the query is not a
                `PublicTopicQuery`, or when the facet fails the port's public-label rule; with kind
                `INVALID_QUERY` when the facet is blank or not already normalised. The facet is
                checked by building a query from the label alone, so the rule cannot drift from the
                seam it guards (LK-06).
        """
        if type(self.query) is not PublicTopicQuery:
            raise TopicResearchError(
                TopicRefusal.PRIVATE_QUERY,
                PRIVATE_QUERY_MESSAGE,
                details={"field": "query"},
            )
        # The facet is a public label; the port's own rule decides whether it may be published.
        _ = PublicTopicQuery(topic=self.facet)


@dataclass(frozen=True, slots=True)
class ResearchOutcome:
    """What one task yielded, with a closed reason and ordering keys only.

    Attributes:
        task_facet: Facet label of the task, as `ResearchTask.facet` spelled it.
        status: Closed outcome of the task.
        reason: Closed limitation label for a `limited`, `blocked` or `not_attempted` task, and
            `None` for a supported or duplicate one. It is a `TopicUnresolvedReason` member and
            never provider text.
        passage_keys: Ordering keys of the passages the task pinned, in `passage_order_key` order.
            A key names the casefolded source title and version; it carries no excerpt, URL or page
            locator, and a withheld task reports none.
        reservations_spent: 1 when the task held a reservation, 0 for a duplicate or an
            unadmitted task.
    """

    task_facet: str
    status: ResearchStatus
    reason: TopicUnresolvedReason | None
    passage_keys: tuple[str, ...]
    reservations_spent: int

    def __post_init__(self) -> None:
        """Prove the outcome's status, reason, keys and spend agree with the closed vocabulary.

        Raises:
            TopicResearchError: With kind `PRIVATE_QUERY` when the facet fails the port's public
                label rule.
            ValueError: If the status is outside `RESEARCH_STATUSES`, the reason is missing where it
                is required or present where it is not, a supported task carries no passage key, a
                duplicate or unadmitted task carries one, the spend is not 0 or 1, the spend
                disagrees with the status, or a key is not non-empty text.
        """
        _ = PublicTopicQuery(topic=self.task_facet)
        if self.status not in RESEARCH_STATUSES:
            raise ValueError(f"unknown research status {self.status!r}")
        if self.status in ("supported", "duplicate"):
            if self.reason is not None:
                raise ValueError(f"a {self.status} outcome has nothing to explain")
        elif self.reason is None:
            raise ValueError(f"a {self.status} outcome states its closed reason")
        if self.reason is not None and type(self.reason) is not TopicUnresolvedReason:
            raise ValueError("an outcome reason is a TopicUnresolvedReason member")
        if self.status == "supported" and not self.passage_keys:
            raise ValueError("a supported outcome names at least one passage ordering key")
        if self.status in ("duplicate", "not_attempted") and self.passage_keys:
            raise ValueError(f"a {self.status} outcome pins no passage")
        if self.reservations_spent not in (0, 1):
            raise ValueError("reservations_spent is 0 or 1 per task")
        expected_spend = 0 if self.status in ("duplicate", "not_attempted") else 1
        if self.reservations_spent != expected_spend:
            raise ValueError(
                f"a {self.status} outcome spends {expected_spend} reservation(s), "
                f"not {self.reservations_spent}"
            )
        if any(not key for key in self.passage_keys):
            raise ValueError("a passage ordering key is non-empty text")


@dataclass(frozen=True, slots=True)
class ResearchBenchmark:
    """One arm's outcomes, report rows and aggregate spend.

    Attributes:
        variant: Which arm produced the benchmark.
        outcomes: One outcome per task, ordered by casefolded facet and then by the deterministic
            query key. Never the completion order.
        rows: One `ReportRow` per outcome, in the same order.
        peak_outstanding: Most reservations the injected executor held admitted and unsettled.
        queries_spent: Acquisitions the run issued, which equals the reservations it allocated.
        bytes_spent: UTF-8 passage bytes the run retained after the aggregate byte cap.
        scripted: Always True: this harness replays fixtures and never calls a provider.
        live_disposition: Always `unmeasured`; a scripted arm has no live measurement to report.
    """

    variant: ResearchVariant
    outcomes: tuple[ResearchOutcome, ...]
    rows: tuple[ReportRow, ...]
    peak_outstanding: int
    queries_spent: int
    bytes_spent: int
    scripted: bool = True
    live_disposition: Literal["unmeasured"] = "unmeasured"

    def __post_init__(self) -> None:
        """Prove the arm is a scripted, ordered, internally consistent comparison.

        Raises:
            ValueError: If the variant is not a `ResearchVariant`, no outcome is present, a row is
                missing or extra, the outcomes are not in facet order, the spend is negative, the
                reservation spend disagrees with `queries_spent`, the peak exceeds the reservations
                spent, or the arm claims to be live or unscripted.
        """
        if type(self.variant) is not ResearchVariant:
            raise ValueError("a benchmark belongs to one ResearchVariant")
        if not self.outcomes:
            raise ValueError("a benchmark reports at least one task outcome")
        if len(self.rows) != len(self.outcomes):
            raise ValueError(
                f"{len(self.outcomes)} outcomes need as many rows, got {len(self.rows)}"
            )
        facets = [outcome.task_facet.casefold() for outcome in self.outcomes]
        if facets != sorted(facets):
            raise ValueError("outcomes are ordered by casefolded facet, never by completion")
        for name in ("peak_outstanding", "queries_spent", "bytes_spent"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a non-negative integer")
        if self.queries_spent != sum(outcome.reservations_spent for outcome in self.outcomes):
            raise ValueError("queries_spent equals the reservations the outcomes report")
        if self.peak_outstanding > self.queries_spent:
            raise ValueError("peak_outstanding cannot exceed the reservations spent")
        if self.scripted is not True:
            raise ValueError("a fixture research benchmark is always scripted")
        if self.live_disposition != UNMEASURED:
            raise ValueError("a scripted arm reports no live measurement")


class ResearchVariant(StrEnum):
    """The two arms the experiment compares on identical frozen inputs.

    Attributes:
        SERIAL: One reservation at a time, allocated in the benchmark's deterministic order.
        BOUNDED_PARALLEL: Up to `ResearchBudget.max_reservations` reservations outstanding at once.
    """

    SERIAL = "serial"
    BOUNDED_PARALLEL = "bounded_parallel"


@dataclass(frozen=True, slots=True)
class _Measurement:
    """What one reservation observed, before the aggregate byte cap is applied.

    Attributes:
        status: Outcome the acquisition supports on its own.
        reason: Closed limitation label, or `None` for a supported acquisition.
        passage_keys: Ordering keys of the pinned passages.
        passage_bytes: UTF-8 bytes of the pinned excerpts, charged only when they are retained.
    """

    status: ResearchStatus
    reason: TopicUnresolvedReason | None
    passage_keys: tuple[str, ...]
    passage_bytes: int


class _Admissions:
    """Counts admitted-but-unsettled reservations and refuses to exceed the bound.

    The counter is the measurement seam for `peak_outstanding`. It is lock-guarded so an injected
    threaded executor cannot lose an admission or observe a torn count; the default executor never
    needs the lock because it is single-threaded by design.
    """

    def __init__(self, bound: int) -> None:
        """Start with no reservation admitted.

        Args:
            bound: Most reservations that may be outstanding at once; at least 1.

        Raises:
            ValueError: If the bound is not a positive integer.
        """
        if type(bound) is not int or bound < 1:
            raise ValueError("a reservation bound is a positive integer")
        self._bound = bound
        self._outstanding = 0
        self._peak = 0
        self._lock = threading.Lock()

    def admit(self) -> None:
        """Record one admission, refusing one that would cross the bound.

        Raises:
            ValueError: If another admission would leave more reservations outstanding than the
                executor was given, which means the arm is not the bounded arm it claims to be.
                The message names the rule and never a task, a query or a source.
        """
        with self._lock:
            if self._outstanding + 1 > self._bound:
                raise ValueError(
                    "an executor admitted more reservations than its bound allows, so the run is "
                    "refused instead of reporting an over-budget arm"
                )
            self._outstanding += 1
            self._peak = max(self._peak, self._outstanding)

    def settle(self) -> None:
        """Record one settlement.

        Raises:
            ValueError: If no reservation is outstanding, which means an executor settled work it
                never admitted.
        """
        with self._lock:
            if self._outstanding < 1:
                raise ValueError("an executor settled a reservation it never admitted")
            self._outstanding -= 1

    @property
    def peak(self) -> int:
        """Return the most reservations that were outstanding at once.

        Returns:
            The observed peak, zero when the run allocated nothing.
        """
        with self._lock:
            return self._peak


class _TaskTiming:
    """Measures one task's phases on the injected monotonic clock.

    One timer belongs to one task, because the report records each phase once. `start` opens the
    task's end-to-end duration at allocation; a reservation adds queue and acquisition phases; the
    benchmark adds commit; and `finish` closes the end-to-end duration and returns the record.
    """

    def __init__(self, clock: Clock) -> None:
        """Create a timer over the injected clock.

        Args:
            clock: Monotonic nanosecond source owned by the caller; a test advances a fake clock.
        """
        self._timer = PhaseTimer(clock)

    def start(self) -> None:
        """Open the task's end-to-end duration when it is allocated."""
        self._timer.start("click_to_rendered")

    def admit(self) -> None:
        """Open the wait a task spends admitted before its acquisition is called."""
        self._timer.start("queue")

    def begin_call(self) -> None:
        """Close the wait and open the acquisition call."""
        self._timer.stop("queue")
        self._timer.start("provider_completion")

    def end_call(self) -> None:
        """Close the acquisition call, whether it answered or refused."""
        self._timer.stop("provider_completion")

    def begin_validation(self) -> None:
        """Open the interrogation of the acquisition's answer."""
        self._timer.start("validating")

    def end_validation(self) -> None:
        """Close the interrogation of the acquisition's answer."""
        self._timer.stop("validating")

    def begin_commit(self) -> None:
        """Open the outcome allocation under the aggregate budget."""
        self._timer.start("commit")

    def end_commit(self) -> None:
        """Close the outcome allocation."""
        self._timer.stop("commit")

    def finish(self) -> TimingRecord:
        """Close the task's end-to-end duration and return its record.

        Returns:
            The record with every measured phase in whole milliseconds; a phase the task never ran,
            including `request_to_first_delta`, is `None`.
        """
        self._timer.stop("click_to_rendered")
        return self._timer.record()


class ResearchReservation:
    """One allocated public acquisition that an injected executor drives.

    The benchmark hands these to `execute` as callables. Calling one runs the acquisition and
    answers with the `TopicResult`, or with `None` when the acquisition raised a provider failure
    that the reservation recorded instead of propagating. `reserve()` declares the reservation
    admitted before the call, which is how a peak is observed for an executor that runs calls one at
    a time.

    Attributes:
        _task: Task the reservation answers.
        _query: Validated public query the acquisition receives.
        _acquire: Injected fixture acquisition.
        _ledger: Admission counter the reservation admits to and settles against.
        _timing: The task's phase timer.
        _state: One of `pending`, `admitted` or `done`.
        _result: The acquired result, or `None` when the acquisition failed.
        _failure: The recorded provider failure, or `None` when the acquisition answered.
        _measurement: The interrogation of the answer, or `None` before the call.
    """

    def __init__(
        self,
        task: ResearchTask,
        query: PublicTopicQuery,
        acquire: Acquire,
        ledger: _Admissions,
        timing: _TaskTiming,
    ) -> None:
        """Allocate one reservation without admitting or running it.

        Args:
            task: Task the reservation answers.
            query: Validated public query the acquisition receives.
            acquire: Scripted acquisition the benchmark injected.
            ledger: Admission counter bounded by the arm's reservation cap.
            timing: The task's phase timer.
        """
        self._task = task
        self._query = query
        self._acquire = acquire
        self._ledger = ledger
        self._timing = timing
        self._state: Literal["pending", "admitted", "done"] = "pending"
        self._result: TopicResult | None = None
        self._failure: ProviderFailure | BudgetFailure | None = None
        self._measurement: _Measurement | None = None

    def reserve(self) -> None:
        """Declare the reservation admitted, counting it against the bound.

        Raises:
            ValueError: If the reservation was already admitted or settled, or the admission would
                cross the executor's bound.
        """
        if self._state != "pending":
            raise ValueError("a reservation is admitted once, before its acquisition")
        self._timing.admit()
        self._ledger.admit()
        self._state = "admitted"

    def __call__(self) -> TopicResult | None:
        """Run the acquisition once and record what it answered or refused.

        Returns:
            The acquisition's result, or `None` when it raised a provider failure. The failure is
            kept on the reservation so the benchmark can report its closed limitation.

        Raises:
            ValueError: If the reservation was already called, or the acquisition answered with a
                value that is not a `TopicResult` or that names another topic. Both are fixture
                defects and must not be mistaken for an honest limitation.
        """
        if self._state == "done":
            raise ValueError("a reservation is called once")
        if self._state == "pending":
            self.reserve()
        self._timing.begin_call()
        try:
            result = self._acquire(self._query)
        except (TopicResearchError, ProviderFailure, BudgetFailure) as error:
            self._timing.end_call()
            self._failure = error
            self._measurement = _refused(error)
            self._settle()
            return None
        self._timing.end_call()
        self._timing.begin_validation()
        try:
            measurement = _measured(self._query, result)
        finally:
            self._timing.end_validation()
        self._result = result
        self._measurement = measurement
        self._settle()
        return result

    @property
    def result(self) -> TopicResult | None:
        """Return the acquired result, or `None` before the call or after a failure."""
        return self._result

    @property
    def failure(self) -> ProviderFailure | BudgetFailure | None:
        """Return the recorded provider failure, or `None` when the acquisition answered."""
        return self._failure

    @property
    def measurement(self) -> _Measurement:
        """Return what the acquisition yielded.

        Returns:
            The measured status, reason, ordering keys and excerpt bytes.

        Raises:
            ValueError: If the reservation has not been called yet, so no answer exists to report.
        """
        if self._measurement is None:
            raise ValueError("a reservation that was never called has no measurement")
        return self._measurement

    def _settle(self) -> None:
        """Mark the reservation done and release its admission."""
        self._state = "done"
        self._ledger.settle()


def run_deterministic(work: Sequence[AcquisitionWork], bound: int) -> Sequence[TopicResult | None]:
    """Drive reservations in fifo waves of at most `bound`, without threads.

    This is the benchmark's default executor and the arm's honest limitation: it interleaves
    admission and settlement deterministically, so the peak reflects reservations held rather than
    Python calls overlapped. Each wave admits its reservations first, then calls them in order, so
    an injected bound of 1 degrades exactly to the serial arm.

    Args:
        work: Reservations in the benchmark's allocation order; each is called exactly once.
        bound: Most reservations the wave may admit at once; at least 1.

    Returns:
        One answer per reservation, in reservation order. `None` marks a recorded provider failure.

    Raises:
        ValueError: If the bound is not a positive integer.
    """
    if type(bound) is not int or bound < 1:
        raise ValueError("an executor needs a positive reservation bound")
    pending = deque(work)
    answers: list[TopicResult | None] = []
    while pending:
        wave = [pending.popleft() for _ in range(min(bound, len(pending)))]
        for item in wave:
            if isinstance(item, ResearchReservation):
                item.reserve()
        for item in wave:
            answers.append(item())
    return tuple(answers)


def run_research_benchmark(
    tasks: Sequence[ResearchTask],
    *,
    budget: ResearchBudget,
    variant: ResearchVariant,
    acquire: Acquire,
    execute: Executor,
    clock: Clock,
) -> ResearchBenchmark:
    """Run one arm of the research comparison on frozen inputs.

    Tasks are validated, rebuilt through the public-query factory and sorted by facet and query key
    before anything is allocated. Equal acquisitions share one reservation; the rest are charged to
    the one aggregate budget in that order. The executor drives the reservations, the benchmark
    applies the aggregate byte cap in the same order, and outcomes and rows are emitted in the
    deterministic order regardless of the order the executor completed them.

    Args:
        tasks: Tasks to acquire, one per objective facet; at least one.
        budget: Aggregate query and byte caps plus the reservation bound for this arm.
        variant: Which arm is running; it selects the effective reservation bound.
        acquire: Fixture acquisition answering one public query; the tests inject the socket-free
            `FixtureTopicAcquisition` path.
        execute: Executor that calls every reservation at most `bound` at a time and returns one
            answer per reservation, in reservation order.
        clock: Injected monotonic nanosecond source the report timings are measured with.

    Returns:
        The arm's outcomes, report rows, observed peak and aggregate spend.

    Raises:
        TopicResearchError: With kind `PRIVATE_QUERY` when a task query or facet fails the port's
            public rules; the refusal happens before any acquisition is called.
        ValueError: If the task list is empty or holds a non-task, the variant or budget is not its
            declared type, or the executor answers a different set of reservations than it was
            given, exceeds the reservation bound, or answers a topic it was not asked for.
    """
    if type(variant) is not ResearchVariant:
        raise ValueError("a benchmark runs one ResearchVariant")
    if type(budget) is not ResearchBudget:
        raise ValueError("a research benchmark needs a ResearchBudget")
    planned = _public_tasks(tasks)
    bound = _reservation_bound(variant, budget)
    ledger = _Admissions(bound)
    allocations, reservations = _allocate(planned, budget, bound, acquire, clock, ledger)
    answers = tuple(execute(reservations, bound)) if reservations else ()
    _require_answers(reservations, answers)
    outcomes, timings, bytes_spent = _settle(allocations, budget)
    rows = _report_rows(outcomes, timings, variant)
    return ResearchBenchmark(
        variant=variant,
        outcomes=outcomes,
        rows=rows,
        peak_outstanding=ledger.peak,
        queries_spent=len(reservations),
        bytes_spent=bytes_spent,
    )


@dataclass(frozen=True, slots=True)
class _Allocation:
    """One task's place in the run, before and after the executor answers.

    Attributes:
        task: Task this allocation answers.
        query: Validated public query the acquisition receives.
        timing: The task's phase timer, already opened at allocation.
        reservation: The reservation the executor drives, or `None` when none was allocated.
        decided: The outcome fixed before acquisition for a duplicate or unadmitted task.
    """

    task: ResearchTask
    query: PublicTopicQuery
    timing: _TaskTiming
    reservation: ResearchReservation | None
    decided: tuple[ResearchStatus, TopicUnresolvedReason | None] | None


def _public_tasks(
    tasks: Sequence[ResearchTask],
) -> tuple[tuple[ResearchTask, PublicTopicQuery], ...]:
    """Validate every task and return them in the benchmark's deterministic order.

    The rebuild through `build_public_query` is the allowlist gate the card requires: a task whose
    query is not a validated `PublicTopicQuery`, or whose facet fails the port's public-label rule,
    is refused here rather than reaching the acquisition port. Sorting by facet and query key means
    a caller's task order cannot change which task gets a reservation or how the byte cap falls.

    Args:
        tasks: Candidate tasks, in any order.

    Returns:
        Each task with its rebuilt public query, sorted by casefolded facet and then query key.

    Raises:
        ValueError: If the task list is empty or holds a value that is not a `ResearchTask`.
        TopicResearchError: With kind `PRIVATE_QUERY` when a query object is duck-typed or a facet
            is shaped like private content; with kind `INVALID_QUERY` when a facet is blank or not
            normalised. Nothing from the refused value is echoed.
    """
    if not tasks:
        raise ValueError("a research benchmark needs at least one task")
    planned: list[tuple[ResearchTask, PublicTopicQuery]] = []
    for task in tasks:
        if type(task) is not ResearchTask:
            raise ValueError("a research benchmark accepts ResearchTask values only")
        # The facet is a public label; the port's rule refuses a pasted private paragraph.
        _ = PublicTopicQuery(topic=task.facet)
        planned.append((task, _rebuild_query(task.query)))
    return tuple(sorted(planned, key=_task_order))


def _rebuild_query(query: PublicTopicQuery) -> PublicTopicQuery:
    """Rebuild one query through the port's public factory.

    The factory is the field allowlist: it refuses a payload that names anything outside the five
    public fields. Rebuilding a typed query cannot add a field, which is the point -- the boundary
    proves the value it is about to send is public rather than trusting the caller's construction.

    Args:
        query: Query a task carries.

    Returns:
        The validated public query, equal to the input when it is genuine.

    Raises:
        TopicResearchError: With kind `PRIVATE_QUERY` when the value is not a `PublicTopicQuery`,
            and whatever `build_public_query` raises for a field it cannot accept.
    """
    if type(query) is not PublicTopicQuery:
        raise TopicResearchError(
            TopicRefusal.PRIVATE_QUERY,
            PRIVATE_QUERY_MESSAGE,
            details={"field": "query"},
        )
    return build_public_query(
        {
            "topic": query.topic,
            "context_terms": query.context_terms,
            "domain": query.domain,
            "result_limit": query.result_limit,
            "policy_version": query.policy_version,
        }
    )


def _query_key(query: PublicTopicQuery) -> QueryKey:
    """Return the acquisition identity of one query, for deduplication and ordering.

    Args:
        query: Public query already validated by the port.

    Returns:
        The casefolded topic, its casefolded context terms in sorted order, the domain value, the
        result limit and the policy version. Term order is dropped because the fixture matches every
        term and their order changes neither the source decision nor the bytes spent.
    """
    return (
        query.topic.casefold(),
        tuple(sorted(term.casefold() for term in query.context_terms)),
        "" if query.domain is None else query.domain.value,
        query.result_limit,
        query.policy_version,
    )


def _task_order(item: tuple[ResearchTask, PublicTopicQuery]) -> tuple[str, QueryKey]:
    """Return the benchmark's total order for one task.

    Args:
        item: Task and its rebuilt query.

    Returns:
        The casefolded facet followed by the acquisition identity, so the order is independent of
        the caller's input order and of the executor's completion order.
    """
    task, query = item
    return (task.facet.casefold(), _query_key(query))


def _reservation_bound(variant: ResearchVariant, budget: ResearchBudget) -> int:
    """Return the reservation bound one arm may use.

    Args:
        variant: Arm being run.
        budget: The run's budget, whose reservation cap the parallel arm uses.

    Returns:
        `SERIAL_BOUND` for the serial arm and the budget's cap for the bounded-parallel arm, so the
        comparison changes one thing at a time.
    """
    if variant is ResearchVariant.SERIAL:
        return SERIAL_BOUND
    return budget.max_reservations


def _allocate(
    planned: Sequence[tuple[ResearchTask, PublicTopicQuery]],
    budget: ResearchBudget,
    bound: int,
    acquire: Acquire,
    clock: Clock,
    ledger: _Admissions,
) -> tuple[tuple[_Allocation, ...], tuple[ResearchReservation, ...]]:
    """Allocate reservations and fixed outcomes before any acquisition runs.

    Duplicates are judged first, so a repeated query spends nothing even when the aggregate cap has
    already been reached. Every remaining task either becomes one reservation, in deterministic
    order, or is fixed as `not_attempted` because the query cap is spent.

    Args:
        planned: Tasks and their validated queries in the benchmark's order.
        budget: The run's aggregate caps.
        bound: Reservation bound of this arm, passed to the admission counter.
        acquire: Scripted acquisition the reservations call.
        clock: Injected monotonic clock for the task timers.
        ledger: Admission counter bounded by `bound`.

    Returns:
        One allocation per task in order, and the reservations the executor must drive.
    """
    allocated: set[QueryKey] = set()
    allocations: list[_Allocation] = []
    reservations: list[ResearchReservation] = []
    for task, query in planned:
        timing = _TaskTiming(clock)
        timing.start()
        key = _query_key(query)
        if key in allocated:
            allocations.append(
                _Allocation(task, query, timing, None, ("duplicate", None)),
            )
            continue
        if len(reservations) >= budget.max_queries:
            allocations.append(
                _Allocation(
                    task,
                    query,
                    timing,
                    None,
                    ("not_attempted", TopicUnresolvedReason.BUDGET_EXHAUSTED),
                ),
            )
            continue
        allocated.add(key)
        reservation = ResearchReservation(task, query, acquire, ledger, timing)
        reservations.append(reservation)
        allocations.append(_Allocation(task, query, timing, reservation, None))
    return tuple(allocations), tuple(reservations)


def _require_answers(
    reservations: Sequence[ResearchReservation],
    answers: Sequence[TopicResult | None],
) -> None:
    """Prove the executor answered exactly the reservations it was given.

    Args:
        reservations: Reservations in allocation order.
        answers: The executor's return value, one entry per reservation.

    Raises:
        ValueError: If the answer count differs from the reservation count, or an answer is not the
            one its reservation recorded. Either case means work was dropped, duplicated or swapped,
            and reporting the run anyway would hide it behind a plausible outcome list.
    """
    if len(answers) != len(reservations):
        raise ValueError(
            f"the executor answered {len(answers)} reservations but was given {len(reservations)}"
        )
    for reservation, answer in zip(reservations, answers, strict=True):
        if answer != reservation.result:
            raise ValueError(
                "the executor answered a reservation with a result it did not acquire, so the run "
                "is refused rather than paired with the wrong task"
            )


def _settle(
    allocations: Sequence[_Allocation],
    budget: ResearchBudget,
) -> tuple[tuple[ResearchOutcome, ...], tuple[TimingRecord, ...], int]:
    """Apply the aggregate byte cap and turn every allocation into an outcome and a row timing.

    The cap is applied in allocation order, which is the benchmark's deterministic order, so both
    arms limit the same task for the same reason. A task whose passages would cross the cap keeps
    none of them: partial retention would be a narrowed answer read as a complete one.

    Args:
        allocations: One allocation per task, in order; every reservation has been called.
        budget: The run's aggregate byte cap.

    Returns:
        The outcomes, the timing record of each task and the passage bytes actually retained.
    """
    outcomes: list[ResearchOutcome] = []
    timings: list[TimingRecord] = []
    bytes_spent = 0
    for allocation in allocations:
        timing = allocation.timing
        timing.begin_commit()
        status: ResearchStatus
        reason: TopicUnresolvedReason | None
        keys: tuple[str, ...]
        spent: int
        if allocation.reservation is None:
            decided = allocation.decided
            if decided is None:
                raise ValueError("an allocation without a reservation states its fixed outcome")
            status, reason = decided
            keys = ()
            spent = 0
        else:
            measurement = allocation.reservation.measurement
            spent = 1
            if measurement.status == "supported":
                if bytes_spent + measurement.passage_bytes > budget.max_bytes:
                    status = "limited"
                    reason = TopicUnresolvedReason.BUDGET_EXHAUSTED
                    keys = ()
                else:
                    status = "supported"
                    reason = None
                    keys = measurement.passage_keys
                    bytes_spent += measurement.passage_bytes
            else:
                status = measurement.status
                reason = measurement.reason
                keys = measurement.passage_keys
        timing.end_commit()
        timings.append(timing.finish())
        outcomes.append(
            ResearchOutcome(
                task_facet=allocation.task.facet,
                status=status,
                reason=reason,
                passage_keys=keys,
                reservations_spent=spent,
            )
        )
    return tuple(outcomes), tuple(timings), bytes_spent


def _measured(query: PublicTopicQuery, result: TopicResult) -> _Measurement:
    """Turn one acquisition answer into its outcome, before the aggregate cap applies.

    Args:
        query: Query the acquisition was asked, used to prove the answer belongs to it.
        result: Value the acquisition returned.

    Returns:
        The supported or limited measurement, with ordering keys and excerpt bytes.

    Raises:
        ValueError: If the answer is not a `TopicResult` or names another topic. Both are fixture
            defects, and labelling either as a limitation would report the wrong thing honestly.
    """
    if type(result) is not TopicResult:
        raise ValueError("an acquisition must answer with a TopicResult")
    if result.topic.casefold() != query.topic.casefold():
        raise ValueError("an acquisition answered a different topic than the one it was asked")
    if result.status is TopicStatus.PASSAGES:
        return _Measurement(
            status="supported",
            reason=None,
            passage_keys=_passage_keys(result.passages),
            passage_bytes=_passage_bytes(result.passages),
        )
    if result.status is TopicStatus.INCOMPLETE:
        return _Measurement(
            status="limited",
            reason=TopicUnresolvedReason.NO_PERMITTED_EXCERPT,
            passage_keys=_passage_keys(result.passages),
            passage_bytes=0,
        )
    return _Measurement(
        status="limited",
        reason=TopicUnresolvedReason.NO_PERMITTED_SOURCE,
        passage_keys=(),
        passage_bytes=0,
    )


def _refused(error: ProviderFailure | BudgetFailure) -> _Measurement:
    """Turn one recorded acquisition failure into its closed outcome.

    The mapping mirrors the research runtime's own: a port refusal keeps its kind, a private or
    invalid query blocks the task, and any other provider or budget failure is an adapter failure.
    Nothing from the error's message, details or the refused value reaches the outcome.

    Args:
        error: Failure the acquisition raised, already caught by the reservation.

    Returns:
        The limited or blocked measurement with the engine's closed reason.
    """
    if isinstance(error, TopicResearchError):
        status: ResearchStatus = "blocked" if error.kind in BLOCKED_REFUSALS else "limited"
        return _Measurement(status, REFUSAL_REASONS[error.kind], (), 0)
    return _Measurement("limited", TopicUnresolvedReason.ADAPTER_FAILURE, (), 0)


def _passage_keys(passages: Sequence[TopicPassage]) -> tuple[str, ...]:
    """Return the ordering keys of pinned passages, never their text.

    Args:
        passages: Passages one answer pinned; already in `passage_order_key` order by contract.

    Returns:
        One key per passage in `passage_order_key` order. A key is the casefolded source title and
        version, so an outcome identifies what supported it without quoting an excerpt, naming a URL
        or disclosing a page locator.
    """
    return tuple(
        f"{passage.source_title.casefold()}@{passage.version.casefold()}"
        for passage in sorted(passages, key=passage_order_key)
    )


def _passage_bytes(passages: Sequence[TopicPassage]) -> int:
    """Return the UTF-8 bytes of the excerpts one answer pinned.

    Args:
        passages: Passages one answer pinned.

    Returns:
        The sum of `excerpt_bytes` over the passages that carry an excerpt; a metadata-only passage
        contributes nothing.
    """
    return sum(passage.excerpt_bytes or 0 for passage in passages)


def _report_rows(
    outcomes: Sequence[ResearchOutcome],
    timings: Sequence[TimingRecord],
    variant: ResearchVariant,
) -> tuple[ReportRow, ...]:
    """Build one report row per outcome, in the benchmark's deterministic order.

    Args:
        outcomes: Outcomes of the run, in order.
        timings: One timing record per outcome, in the same order.
        variant: Arm the rows belong to, which also selects the report strategy label.

    Returns:
        The rows, each filed under the labelled registry case with `sample_index` naming the task's
        position. Every row is scripted, unmeasured, buffered and carries unknown usage, so no row
        has a slot for prompt text, an excerpt, a URL or a credential.
    """
    rows: list[ReportRow] = []
    for index, (outcome, timing) in enumerate(zip(outcomes, timings, strict=True)):
        rows.append(
            ReportRow(
                case_id=RESEARCH_CASE_ID,
                case_version=RESEARCH_CASE_VERSION,
                variant=variant.value,
                strategy=_strategy(variant),
                transport=BUFFERED,
                outcome=REPORT_OUTCOMES[outcome.status],
                scripted=True,
                timings=timing,
                sample_index=index,
                live_disposition=UNMEASURED,
                unmeasured_reason=SCRIPTED_REASON,
                usage=UsageRecord(),
                counts=CountRecord(),
                notes="",
            )
        )
    return tuple(rows)


def _strategy(variant: ResearchVariant) -> Strategy:
    """Return the report strategy label of one arm.

    Args:
        variant: Arm being reported.

    Returns:
        `serial` for the serial arm, and `two_task` for the bounded-parallel arm: the report's
        closed vocabulary names the two-task split of one input, which is what a bounded second
        reservation is. The arm's own name stays in the row's `variant` field.
    """
    return "serial" if variant is ResearchVariant.SERIAL else "two_task"
