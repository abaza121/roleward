"""Fixture benchmark comparing on-demand and scheduled lesson preparation.

Plan section 4 ("Experiment and promotion protocol") asks E to measure the transfer of the
comparison harness to learning generation, and its research-and-generation note states the unit:
"Measure on-demand lesson generation per selected activity after its pack decision, with eligible
independent objectives as a later comparison." This module is that comparison, and only that
comparison. It drives one injected materialiser either one planned lesson at a time, at the moment
an activity requests it, or in bounded groups of eligible objectives prepared ahead, and reports a
per-lesson outcome, one report row per lesson and the peak number of lessons an executor held at
once. It is developer tooling: nothing reachable from a learner operation imports it, no adapter,
route or setting selects an arrangement, and the pack, scope and citations are whatever the caller
injected.

Why the arrangement is the unit of comparison
---------------------------------------------
A lesson costs a pack decision, a generation and a citation validation, and objectives are often
independent of one another, so the interesting question is not how one lesson is generated but how
many eligible lessons a run prepares and when. The arms therefore share the planned lessons, the
materialiser and the executor's ordering; only the grouping differs. Any difference between the two
outcome tuples is the harness's own doing and not the fixture's.

The source decision comes first
-------------------------------
Every lesson reads one pinned pack version, and LKRES section 4 step 8 makes the pack status the
gate: `ready` may carry a lesson, `limited` carries one only with explicit acceptance, and `blocked`
delivers nothing at all. The harness never re-decides a status it cannot see; the injected
materialiser reads the pinned pack and reports the decision it observed, and this module records
that report under a closed contract that makes a bypass unreportable:

* a `blocked` decision carries the closed blocked limitation and no citation, so no arm can report
  a lesson delivered from a blocked pack;
* a `reused` decision reports zero research queries, because a stored pack version acquires
  nothing;
* a delivered `limited` lesson records its acceptance label, so a limitation cannot disappear;
* a lesson that was not delivered names a closed refusal reason and cites nothing, so a refusal is
  never reported as a delivery and a delivery never carries a half-answer.

`LessonOutcome` also requires a decision on every outcome, delivered or not, which is the closed
statement of "the source decision comes before generation": no lesson is recorded without one.

Scope and validation are inherited, never re-implemented
--------------------------------------------------------
A planned lesson optionally carries the reviewed `InferenceScope` the run must obey, and the
materialiser is expected to ask `permits_skill` and `permits_citation` before it composes a body,
and to run the repository's existing `validate_lesson_citations` before it reports a delivery.
This module adds no validator and no second allowlist: it cannot re-derive a pack status or a
citation permission without duplicating the engine's decision, so it records the materialiser's
report and the acceptance tests prove that one shared materialiser enforces both rules identically
under both arrangements. An ineligible skill target, a citation outside the reviewed candidates, an
excluded source and a wrong pack version therefore all surface as one closed `refused_reason`, and
the recorded citation keys are the identifiers and offsets the validator accepted, never a text.

Bounded groups, measured honestly
----------------------------------
`MAX_GROUP_SIZE` bounds a scheduled arm: it hands the executor at most that many lessons per call,
while an on-demand arm hands over exactly one. The default executor `run_groups` calls each handed
lesson once, in order, so the scheduled arm is a deterministic grouping and not Python concurrency.
`peak_outstanding` is the largest group an executor was handed, which is what it observed; the
module says so instead of implying a threaded speed-up it never measures, and no latency, speed-up
or promotion claim is made anywhere. A caller may inject an executor that completes a group in
another order, as long as it answers one outcome per handed lesson in hand-over order.

Same answer both ways
---------------------
Planned lessons are sorted by `(case_id, case_version)` before allocation, and outcomes are paired
with the plan rather than with the order an executor completed them. Two runs on the same inputs
therefore produce identical outcome tuples, and the two arrangements produce identical outcomes for
the same packs, scopes and evidence; only the timings and the peak differ.

Identifiers and offsets only
----------------------------
An outcome carries the ordering keys of the citations its validation accepted, and every key is a
span identifier, a snapshot identifier, a pack version and a claim span rendered as
`span@source@version#start:end`. A key never carries an excerpt, a locator, a URL, a prompt, a
credential or a learner datum, so neither an outcome nor a report row has a slot one could occupy.

The report contract
-------------------
One `ReportRow` per lesson is filed under the lesson case's own identifier and version, with the
arrangement as its variant, `serial` or `two_task` as its strategy label, the buffered transport and
the outcome the lesson reached. Timings come from the report contract's `PhaseTimer`, one timer per
lesson, and measure only the phases this harness observed: the wait from allocation to hand-over
(`queue`), the materialiser call (`provider_completion`), recording the reported outcome (`commit`)
and the whole lesson (`click_to_rendered`). `validating` and `request_to_first_delta` stay `None`,
because the materialiser validates inside its own call and no lesson streams. Usage is unknown, not
zero, and every row is `scripted=True`, `live_disposition="unmeasured"` with the closed reason
`scripted_replay`.

Boundaries
----------
The module imports the developer report contract and two engine types: the `Citation` contract a
citation key is rendered from and the reviewed `InferenceScope` a planned lesson may carry. It
imports no adapter, provider, transport, setting, route or worker, registers nothing, reads no
file, clock or database and opens no socket; the caller injects every value, including the clock
the report contract's timer reads.

Three deviations from the card's sketch are deliberate and reported. `PackRef` is declared here
rather than imported from the invariant fixture map, because no module under `roleward/**` may
import that map and a pack reference is two fields. `timer` is a factory rather than one
`PhaseTimer`, because `PhaseTimer` records each phase once and a single instance cannot time more
than one lesson; copying one record onto several rows would state a duration no lesson took.
And `LessonOutcome` is validated as a closed contract, so a reported outcome that contradicts the
source decision is refused instead of filed as a plausible row.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from roleward.dev.inference_report import (
    BUFFERED,
    COMPLETE,
    UNMEASURED,
    CountRecord,
    Outcome,
    PhaseTimer,
    ReportRow,
    Strategy,
    TimingRecord,
    UsageRecord,
)
from roleward.engine.contracts.notebook import Citation
from roleward.engine.runtime.inference_scope import InferenceScope

#: Most lessons a scheduled arm may prepare ahead in one group.
#:
#: The plan bounds the comparison to a pair of independent objectives so it cannot become a crawl.
#: A request for more is refused rather than silently clamped, because an arm measured at another
#: bound would not be the arm the caller asked to compare.
MAX_GROUP_SIZE: Final[int] = 2

#: Lessons an on-demand arm prepares at once: exactly one, in allocation order.
ON_DEMAND_BOUND: Final[int] = 1

#: Closed unmeasured reason of a scripted row: the run replays fixtures, never a provider.
SCRIPTED_REASON: Final[str] = "scripted_replay"

#: Limitation label a delivered limited lesson records for its explicit acceptance.
LIMITED_ACCEPTANCE_RECORDED: Final[str] = "pack_limited_accepted"

#: Limitation label a blocked pack records, because it delivers nothing at all.
BLOCKED_PACK_LIMITATION: Final[str] = "pack_blocked"

#: Every limitation label an outcome may carry; the vocabulary is closed on purpose.
LIMITATION_LABELS: Final[frozenset[str]] = frozenset(
    {LIMITED_ACCEPTANCE_RECORDED, BLOCKED_PACK_LIMITATION}
)

#: Every reason a lesson withheld after a non-blocked source decision may state.
#:
#: A blocked pack is a source decision and not a refusal, so it records a limitation instead; this
#: vocabulary covers only a proposal the reviewed scope or the existing validator refused, and the
#: objective-version conflict a refreshed pack resolves.
REFUSAL_REASONS: Final[frozenset[str]] = frozenset(
    {
        "citation_validation_failed",
        "limited_pack_not_accepted",
        "objective_version_mismatch",
        "scope_citation_not_permitted",
        "scope_skill_not_permitted",
    }
)

#: A case, arrangement or strategy label: lowercase, bounded and free of text-bearing punctuation.
_LABEL: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9._-]*")

#: Longest case label a lesson outcome accepts, matching the report contract's own limit.
_LABEL_MAX_LENGTH: Final[int] = 64

#: One recorded citation key: span identifier, snapshot identifier, pack version and claim span.
#:
#: The pattern is the whole privacy rule: a key is identifiers, offsets and a version, so a quoted
#: passage, a locator, a URL or a stray sentence cannot satisfy it.
_CITATION_KEY: Final[re.Pattern[str]] = re.compile(
    r"span:[A-Za-z0-9._:-]+@source:[A-Za-z0-9._:-]+@[1-9][0-9]*#[0-9]+:[0-9]+"
)

#: One lesson as an executor sees it: a callable that materialises it exactly once.
type LessonWork = Callable[[], "LessonOutcome"]

#: What a run injects to materialise one planned lesson; the tests inject the fixture one.
type Materialise = Callable[["PlannedLesson"], "LessonOutcome"]

#: The work one group hands an executor, answered one outcome per callable in hand-over order.
type Execute = Callable[[Sequence[LessonWork]], Sequence["LessonOutcome"]]

#: How a run obtains the report timer of one lesson; a test injects a timer over a fake clock.
type TimerFactory = Callable[[], PhaseTimer]


class Arrangement(StrEnum):
    """The two ways this benchmark arranges the same lesson work.

    Attributes:
        ON_DEMAND: One lesson at the moment its activity requests it.
        SCHEDULED: Bounded groups of eligible objectives prepared ahead.
    """

    ON_DEMAND = "on_demand"
    SCHEDULED = "scheduled"


class PackDecision(StrEnum):
    """The source decision one materialiser reports for its pinned pack version (LKRES §4 step 8).

    Attributes:
        READY: The pack covers its mandatory facets, so the lesson may be delivered.
        REUSED: A stored pack version answered the request, so nothing was acquired.
        LIMITED: The lesson is delivered only with its named limitation explicitly accepted.
        BLOCKED: No permitted evidence exists, so no lesson is delivered.
    """

    READY = "ready"
    REUSED = "reused"
    LIMITED = "limited"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class PackRef:
    """One exact source-pack version a planned lesson reads.

    A pack is identified by its `pack:<uuid7>` identifier and the version it was frozen at; LKRES
    section 3 makes a refresh or a selection change a new version, so a reference without a version
    could name another pack's contents.

    Attributes:
        pack_id: `pack:<uuid7>` identifier of the pack.
        version: Exact pack version the lesson must pin, at least 1.
    """

    pack_id: str
    version: int

    def __post_init__(self) -> None:
        """Refuse a reference that could not name one frozen pack version.

        Raises:
            ValueError: If the identifier is blank or the version is not a positive integer.
        """
        if not self.pack_id.strip():
            raise ValueError("a pack reference names the pack it pins")
        if type(self.version) is not int or self.version < 1:
            raise ValueError("a pack reference pins a positive version, never a 'latest' lookup")


@dataclass(frozen=True, slots=True)
class PlannedLesson:
    """One lesson the benchmark may materialise, pinned to a pack and an optional scope.

    Attributes:
        case_id: Registry case identifier the lesson belongs to, for example `learning-lesson-001`.
        case_version: Case version the lesson replays; `(case_id, case_version)` names one lesson.
        objective_id: Objective the lesson teaches, so a row can be read without the pack.
        pack: Exact pack version the lesson must read before it generates anything.
        scope: Reviewed allowlist the run must obey, or `None` when the case carries no scope.
    """

    case_id: str
    case_version: int
    objective_id: str
    pack: PackRef
    scope: InferenceScope | None

    def __post_init__(self) -> None:
        """Prove the plan names one lesson, one pack version and, when present, one scope.

        Raises:
            ValueError: If the case label is unusable, the version is not positive, the objective is
                blank, the pack is not a `PackRef`, or the scope is neither an `InferenceScope` nor
                `None`. Each case is a benchmark-setup defect, not a learner-facing outcome.
        """
        _require_label(self.case_id, field="case_id")
        if type(self.case_version) is not int or self.case_version < 1:
            raise ValueError("a planned lesson pins a positive case version")
        if not self.objective_id.strip():
            raise ValueError("a planned lesson names the objective it teaches")
        if type(self.pack) is not PackRef:
            raise ValueError("a planned lesson names one PackRef")
        if self.scope is not None and type(self.scope) is not InferenceScope:
            raise ValueError("a planned lesson carries an InferenceScope or no scope")


@dataclass(frozen=True, slots=True)
class LessonOutcome:
    """What one materialiser reported for one planned lesson, with closed vocabulary only.

    Attributes:
        case_id: Case the materialiser answered, which must be the planned lesson's own case.
        arrangement: Arm the outcome was produced under; the harness refuses a foreign label.
        decision: Source decision the materialiser read from the pinned pack version.
        delivered: True only when a lesson body was delivered with validated citations.
        citation_keys: Ordering keys of the validated citations, in their validated order. A key is
            identifiers, a pack version and claim offsets, never an excerpt or a locator.
        limitations: Closed limitation labels the lesson records, for example a limited pack's
            acceptance or a blocked pack's refusal.
        refused_reason: Closed reason the lesson was withheld after a non-blocked decision, or
            `None` when the source decision blocked it or it was delivered.
        research_queries: Research queries this lesson's pack decision spent; a reused pack reports
            zero because a stored version acquires nothing.
    """

    case_id: str
    arrangement: Arrangement
    decision: PackDecision
    delivered: bool
    citation_keys: tuple[str, ...]
    limitations: tuple[str, ...]
    refused_reason: str | None
    research_queries: int

    def __post_init__(self) -> None:
        """Prove the report is a closed, internally consistent account of one lesson.

        Raises:
            ValueError: If a label is outside its closed vocabulary or is not a label, a citation
                key is not one key shape, a key repeats, or the delivery, decision, limitation,
                refusal and research spend contradict one another.
        """
        _require_label(self.case_id, field="case_id")
        if type(self.arrangement) is not Arrangement:
            raise ValueError("an outcome names the Arrangement it was produced under")
        if type(self.decision) is not PackDecision:
            raise ValueError("an outcome records the PackDecision its materialiser read")
        if type(self.delivered) is not bool:
            raise ValueError("delivered is a boolean fact about one lesson")
        if type(self.research_queries) is not int or self.research_queries < 0:
            raise ValueError("research_queries is a non-negative integer")
        unknown = sorted({label for label in self.limitations if label not in LIMITATION_LABELS})
        if unknown:
            raise ValueError(
                f"limitations are closed labels and {', '.join(unknown)} is not one of "
                f"{', '.join(sorted(LIMITATION_LABELS))}"
            )
        if self.refused_reason is not None and self.refused_reason not in REFUSAL_REASONS:
            raise ValueError(
                f"refused_reason {self.refused_reason!r} is not one of "
                f"{', '.join(sorted(REFUSAL_REASONS))}"
            )
        if len(set(self.citation_keys)) != len(self.citation_keys):
            raise ValueError("an outcome names each validated citation once")
        for key in self.citation_keys:
            _require_citation_key(key)
        # A reused pack answered from a stored version, so no path of it may spend a query.
        if self.decision is PackDecision.REUSED and self.research_queries:
            raise ValueError(
                "a reused pack acquires nothing, so its outcome spends no research query"
            )
        if self.delivered:
            self._require_delivery()
        else:
            self._require_withholding()

    def _require_delivery(self) -> None:
        """Prove a delivered lesson stands on a source decision and accepted citations.

        Raises:
            ValueError: If the decision was blocked, a refusal reason was recorded anyway, no
                validated citation was named, or a limited decision lost its acceptance label.
        """
        if self.decision is PackDecision.BLOCKED:
            raise ValueError(
                "a blocked pack delivers nothing; LKRES §4 step 8 refuses the lesson rather than "
                "inventing a body from general knowledge"
            )
        if self.refused_reason is not None:
            raise ValueError("a delivered lesson carries no refusal reason")
        if not self.citation_keys:
            raise ValueError(
                "a delivered lesson names the citation keys its lesson validation accepted"
            )
        if (
            self.decision is PackDecision.LIMITED
            and LIMITED_ACCEPTANCE_RECORDED not in self.limitations
        ):
            raise ValueError(
                "a delivered limited lesson records its explicit acceptance; LKRES §3 delivers a "
                "limited pack only with the limitation named and accepted"
            )

    def _require_withholding(self) -> None:
        """Prove a withheld lesson names either the blocked pack or its closed refusal reason.

        Raises:
            ValueError: If a citation key survived the withdrawal, a blocked decision is missing its
                blocked limitation or carries a refusal reason, or a non-blocked withdrawal states
                no reason at all.
        """
        if self.citation_keys:
            raise ValueError("a lesson that was not delivered has no validated citation to name")
        if self.decision is PackDecision.BLOCKED:
            if BLOCKED_PACK_LIMITATION not in self.limitations:
                raise ValueError("a blocked decision records its closed blocked limitation")
            if self.refused_reason is not None:
                raise ValueError(
                    "a blocked decision precedes every proposal, so it records no refusal reason"
                )
            return
        if self.refused_reason is None:
            raise ValueError(
                "a lesson withheld after a non-blocked decision states a closed refusal reason"
            )


@dataclass(frozen=True, slots=True)
class LessonBenchmark:
    """One arrangement's outcomes, report rows and observed grouping.

    Attributes:
        arrangement: Which arm produced the benchmark.
        outcomes: One outcome per planned lesson, ordered by `(case_id, case_version)`. Never the
            completion order an executor used.
        rows: One `ReportRow` per outcome, in the same order.
        peak_outstanding: Most lessons an executor was handed in one call.
        scripted: Always True: this harness replays fixtures and never calls a provider.
        live_disposition: Always `unmeasured`; a scripted arm has no live measurement to report.
    """

    arrangement: Arrangement
    outcomes: tuple[LessonOutcome, ...]
    rows: tuple[ReportRow, ...]
    peak_outstanding: int
    scripted: bool = True
    live_disposition: Literal["unmeasured"] = "unmeasured"

    def __post_init__(self) -> None:
        """Prove the arm is a scripted, ordered, internally consistent comparison.

        Raises:
            ValueError: If the arrangement is not an `Arrangement`, no outcome is present, a row is
                missing or paired with another lesson, the outcomes are not in case order, one
                outcome names another arm, the peak is not a non-negative count the arm could
                observe, or the arm claims to be live or unscripted.
        """
        if type(self.arrangement) is not Arrangement:
            raise ValueError("a benchmark belongs to one Arrangement")
        if not self.outcomes:
            raise ValueError("a benchmark reports at least one lesson outcome")
        if len(self.rows) != len(self.outcomes):
            raise ValueError(
                f"{len(self.outcomes)} outcomes need as many rows, got {len(self.rows)}"
            )
        case_ids = [outcome.case_id for outcome in self.outcomes]
        if case_ids != sorted(case_ids):
            raise ValueError(
                "outcomes are ordered by case identifier and version, never by completion"
            )
        for index, (outcome, row) in enumerate(zip(self.outcomes, self.rows, strict=True)):
            if outcome.arrangement is not self.arrangement:
                raise ValueError("every outcome names the arrangement the benchmark ran")
            if row.case_id != outcome.case_id:
                raise ValueError(f"row {index} is paired with another lesson than its outcome")
            if row.variant != self.arrangement.value:
                raise ValueError("a row's variant names the arrangement that produced it")
            if row.strategy != _strategy(self.arrangement):
                raise ValueError("a row's strategy label names the arm that produced it")
            if row.sample_index != index:
                raise ValueError("a row's sample index is its lesson's position in the run")
        if type(self.peak_outstanding) is not int or self.peak_outstanding < 0:
            raise ValueError("peak_outstanding is a non-negative integer")
        if self.arrangement is Arrangement.ON_DEMAND and self.peak_outstanding > ON_DEMAND_BOUND:
            raise ValueError("an on-demand arm never holds more than one lesson at once")
        if self.scripted is not True:
            raise ValueError("a fixture lesson benchmark is always scripted")
        if self.live_disposition != UNMEASURED:
            raise ValueError("a scripted arm reports no live measurement")


def citation_key(citation: Citation) -> str:
    """Return the text-free ordering key of one validated lesson citation.

    A citation has no identifier of its own (D-04 defines no `citation:` prefix), so its key is the
    tuple it already carries: the passage it rests on, the snapshot it belongs to, the pack version
    it was validated against and the claim span it annotates. Offsets are code points, as Engine
    Spec section 3.2 fixes them for text.

    Args:
        citation: A citation the existing lesson validator accepted. Its text, locator and support
            judgement are deliberately not read.

    Returns:
        `span@source@version#start:end`, for example
        `span:0192c0de-...#0:88`.

    Raises:
        ValueError: If the value is not a `Citation`, or its claim span is empty. A caller defect,
            because a validated citation always annotates a non-empty claim.
    """
    if type(citation) is not Citation:
        raise ValueError("a lesson citation key is rendered from one Citation")
    key = (
        f"{citation.span_id}@{citation.snapshot_id}@{citation.pack_version}"
        f"#{citation.claim_start}:{citation.claim_end}"
    )
    _require_citation_key(key)
    return key


def run_groups(work: Sequence[LessonWork]) -> Sequence[LessonOutcome]:
    """Materialise every lesson a group hands over, in order, without threads.

    This is the benchmark's default executor and the scheduled arm's honest limitation: a group is
    admitted whole and then its lessons are materialised one after another, so `peak_outstanding`
    reflects lessons held together rather than Python calls overlapped. An on-demand arm hands over
    one lesson per call, so the same executor degrades exactly to the on-demand path.

    Args:
        work: Lessons the harness handed over, in allocation order; each is called exactly once.

    Returns:
        One outcome per lesson, in the same order.
    """
    return tuple(item() for item in work)


def run_lesson_benchmark(
    lessons: Sequence[PlannedLesson],
    *,
    arrangement: Arrangement,
    materialise: Materialise,
    execute: Execute,
    timer: TimerFactory,
    group_size: int = MAX_GROUP_SIZE,
) -> LessonBenchmark:
    """Run one arm of the lesson comparison on frozen inputs.

    Planned lessons are validated and sorted by `(case_id, case_version)` before anything is
    allocated. Each lesson gets its own report timer; an on-demand arm hands the executor one
    lesson per call, and a scheduled arm hands over groups of at most `group_size`. The executor
    runs the groups in order, and outcomes are paired with the plan rather than with the order it
    completed them, so two runs on the same inputs produce identical outcome tuples.

    Args:
        lessons: Lessons to prepare, in any order; at least one.
        arrangement: Which arm is running; it selects the effective group bound and the row labels.
        materialise: Fixture materialiser answering one planned lesson. It must read the pinned
            pack decision before generating and validate its citations with the repository's own
            validator; this harness only records what it reported.
        execute: Executor that calls every handed lesson once and answers one outcome per lesson, in
            hand-over order.
        timer: Factory answering a fresh `PhaseTimer` per lesson. The caller owns the clock the
            timer reads; a test passes one over a fake clock.
        group_size: Most lessons one scheduled group may hold, from 1 to `MAX_GROUP_SIZE`.

    Returns:
        The arm's outcomes, report rows and the peak group size the executor observed.

    Raises:
        ValueError: If the arrangement, a callback, a planned lesson or the group size is not the
            declared type or value, the same case version is planned twice, or the executor answers
            a lesson it never materialised or answers one with another outcome.
    """
    if type(arrangement) is not Arrangement:
        raise ValueError("a benchmark runs one Arrangement")
    if not callable(materialise) or not callable(execute) or not callable(timer):
        raise ValueError("a lesson benchmark needs a materialiser, an executor and a timer factory")
    planned = _planned_lessons(lessons)
    bound = _effective_bound(arrangement, group_size)
    # Allocation opens each lesson's end-to-end phase before any group is handed to the executor.
    works = tuple(
        _LessonWork(
            planned=lesson,
            index=index,
            materialise=materialise,
            arrangement=arrangement,
            timer=timer(),
        )
        for index, lesson in enumerate(planned)
    )
    peak = 0
    for group in _groups(works, bound):
        # Hand-over is the admission: the whole group is offered before its first lesson is run.
        peak = max(peak, len(group))
        for work in group:
            work.admit()
        answers = tuple(execute(group))
        _require_answers(group, answers)
    _require_materialised(works)
    return LessonBenchmark(
        arrangement=arrangement,
        outcomes=tuple(work.outcome for work in works),
        rows=_rows(works, arrangement),
        peak_outstanding=peak,
    )


class _LessonTiming:
    """Measures one lesson's phases on the report timer the caller's factory supplied."""

    def __init__(self, timer: PhaseTimer) -> None:
        """Start the lesson's end-to-end phase at allocation.

        Args:
            timer: Fresh report timer for this one lesson.

        Raises:
            ValueError: If the factory answered anything but a `PhaseTimer`.
        """
        if type(timer) is not PhaseTimer:
            raise ValueError("the lesson timer factory must answer one PhaseTimer per lesson")
        self._timer = timer
        self._timer.start("click_to_rendered")

    def admit(self) -> None:
        """Open the wait a lesson spends allocated before its group is handed over."""
        self._timer.start("queue")

    def begin_call(self) -> None:
        """Close the wait and open the materialiser call."""
        self._timer.stop("queue")
        self._timer.start("provider_completion")

    def end_call(self) -> None:
        """Close the materialiser call, whether it delivered or refused."""
        self._timer.stop("provider_completion")

    def begin_commit(self) -> None:
        """Open the recording of the reported outcome."""
        self._timer.start("commit")

    def end_commit(self) -> None:
        """Close the recording of the reported outcome."""
        self._timer.stop("commit")

    def finish(self) -> TimingRecord:
        """Close the lesson's end-to-end phase and return its record.

        Returns:
            The record with the phases this harness observed in whole milliseconds; `validating` and
            `request_to_first_delta` stay `None`, because the materialiser validates inside its own
            call and no lesson streams.
        """
        self._timer.stop("click_to_rendered")
        return self._timer.record()


class _LessonWork:
    """One planned lesson as an executor sees it: a callable that materialises it exactly once."""

    def __init__(
        self,
        *,
        planned: PlannedLesson,
        index: int,
        materialise: Materialise,
        arrangement: Arrangement,
        timer: PhaseTimer,
    ) -> None:
        """Allocate one lesson without admitting or materialising it.

        Args:
            planned: Lesson this work item answers.
            index: Position of the lesson in the benchmark's deterministic order.
            materialise: Injected materialiser the call delegates to.
            arrangement: Arm the run is measuring; the reported outcome must name it.
            timer: Fresh report timer owned by this lesson.
        """
        self._planned = planned
        self._index = index
        self._materialise = materialise
        self._arrangement = arrangement
        self._timing = _LessonTiming(timer)
        self._state: Literal["allocated", "admitted", "done"] = "allocated"
        self._outcome: LessonOutcome | None = None
        self._record: TimingRecord | None = None

    def admit(self) -> None:
        """Declare the lesson handed to an executor, opening its queue phase.

        Raises:
            ValueError: If the lesson was already admitted or materialised, which would mean the
                harness handed one lesson over twice.
        """
        if self._state != "allocated":
            raise ValueError("a lesson is admitted once, before its materialisation")
        self._timing.admit()
        self._state = "admitted"

    def __call__(self) -> LessonOutcome:
        """Materialise the lesson once and record what the materialiser reported.

        Returns:
            The outcome the injected materialiser answered.

        Raises:
            ValueError: If the lesson was materialised twice, or the answer is not a
                `LessonOutcome` for this planned lesson and this arrangement.
        """
        if self._state == "done":
            raise ValueError("a lesson is materialised once")
        if self._state == "allocated":
            self.admit()
        self._timing.begin_call()
        try:
            outcome = self._materialise(self._planned)
        finally:
            self._timing.end_call()
        self._timing.begin_commit()
        _require_outcome(self._planned, outcome, self._arrangement)
        self._outcome = outcome
        self._timing.end_commit()
        self._record = self._timing.finish()
        self._state = "done"
        return outcome

    @property
    def planned(self) -> PlannedLesson:
        """Return the planned lesson this work item answers."""
        return self._planned

    @property
    def index(self) -> int:
        """Return the lesson's position in the benchmark's deterministic order."""
        return self._index

    @property
    def called(self) -> bool:
        """Return whether the executor materialised this lesson."""
        return self._state == "done"

    @property
    def outcome(self) -> LessonOutcome:
        """Return the outcome the materialiser reported.

        Returns:
            The recorded outcome.

        Raises:
            ValueError: If the lesson was never materialised, so no outcome exists to report.
        """
        if self._outcome is None:
            raise ValueError("a lesson the executor never ran has no outcome")
        return self._outcome

    @property
    def timing_record(self) -> TimingRecord:
        """Return the report timing record of this lesson.

        Returns:
            The record measured by this lesson's own timer.

        Raises:
            ValueError: If the lesson was never materialised, so its phases never closed.
        """
        if self._record is None:
            raise ValueError("a lesson the executor never ran has no timing record")
        return self._record


def _planned_lessons(lessons: Sequence[PlannedLesson]) -> tuple[PlannedLesson, ...]:
    """Validate every planned lesson and return them in the benchmark's deterministic order.

    Args:
        lessons: Candidate lessons, in any order.

    Returns:
        The lessons sorted by `(case_id, case_version)`, so a caller's input order cannot change
        which lesson an arrangement groups with which.

    Raises:
        ValueError: If the list is empty, holds a value that is not a `PlannedLesson`, or plans one
            case version twice; one case version is one lesson and one report row.
    """
    if not lessons:
        raise ValueError("a lesson benchmark needs at least one planned lesson")
    seen: set[tuple[str, int]] = set()
    planned: list[PlannedLesson] = []
    for lesson in lessons:
        if type(lesson) is not PlannedLesson:
            raise ValueError("a lesson benchmark accepts PlannedLesson values only")
        key = (lesson.case_id, lesson.case_version)
        if key in seen:
            raise ValueError(
                f"planned lesson {key[0]} v{key[1]} is supplied twice; one case version is one "
                "lesson and one report row"
            )
        seen.add(key)
        planned.append(lesson)
    return tuple(sorted(planned, key=lambda lesson: (lesson.case_id, lesson.case_version)))


def _effective_bound(arrangement: Arrangement, group_size: int) -> int:
    """Return the group bound one arm may use.

    Args:
        arrangement: Arm being run.
        group_size: Requested scheduled bound, from 1 to `MAX_GROUP_SIZE`.

    Returns:
        `ON_DEMAND_BOUND` for the on-demand arm and the requested size for the scheduled arm, so
        the comparison changes one thing at a time.

    Raises:
        ValueError: If the group size is not an integer inside the documented range. A wider group
            would not be the bounded arrangement the plan fixes, so it is refused rather than
            clamped.
    """
    if type(group_size) is not int or not 1 <= group_size <= MAX_GROUP_SIZE:
        raise ValueError(
            f"group_size must be an integer in 1..{MAX_GROUP_SIZE}; a wider group would not be the "
            "bounded arrangement the plan fixes"
        )
    if arrangement is Arrangement.SCHEDULED:
        return group_size
    return ON_DEMAND_BOUND


def _groups(works: Sequence[_LessonWork], bound: int) -> tuple[tuple[_LessonWork, ...], ...]:
    """Split the allocated lessons into the groups one arm hands its executor.

    Args:
        works: Lessons in the benchmark's deterministic order.
        bound: Most lessons one group may hold; at least 1.

    Returns:
        Consecutive groups of at most `bound` lessons, in allocation order.
    """
    return tuple(tuple(works[start : start + bound]) for start in range(0, len(works), bound))


def _require_answers(group: Sequence[_LessonWork], answers: Sequence[LessonOutcome]) -> None:
    """Prove the executor answered exactly the lessons it was handed.

    Args:
        group: Lessons handed over in one call, in allocation order.
        answers: The executor's return value for that call.

    Raises:
        ValueError: If the answer count differs from the lesson count, a lesson was never
            materialised, or an answer is not the outcome its lesson recorded. Either case means
            work was dropped, duplicated or swapped, and filing the run anyway would hide it behind
            a plausible outcome list.
    """
    if len(answers) != len(group):
        raise ValueError(
            f"the executor answered {len(answers)} lessons but was handed {len(group)}"
        )
    for work, answer in zip(group, answers, strict=True):
        if not work.called:
            raise ValueError("the executor answered a lesson it never materialised")
        if answer != work.outcome:
            raise ValueError(
                "the executor answered a lesson with an outcome it did not produce, so the run is "
                "refused rather than paired with the wrong lesson"
            )


def _require_materialised(works: Sequence[_LessonWork]) -> None:
    """Prove every allocated lesson was materialised exactly once.

    Args:
        works: Lessons of the run, in allocation order.

    Raises:
        ValueError: If an executor returned without materialising every lesson it was handed, which
            would otherwise become a missing outcome rather than a reported one.
    """
    uncalled = [work.planned.case_id for work in works if not work.called]
    if uncalled:
        raise ValueError(
            f"the executor never materialised {', '.join(uncalled)}; every planned lesson is "
            "answered exactly once"
        )


def _require_outcome(planned: PlannedLesson, outcome: object, arrangement: Arrangement) -> None:
    """Prove one materialiser answered this planned lesson under this arrangement.

    Args:
        planned: Lesson the materialiser was asked for.
        outcome: Value the materialiser returned.
        arrangement: Arm the run is measuring.

    Raises:
        ValueError: If the answer is not a `LessonOutcome`, names another case, or reports an
            outcome produced under another arrangement. Each is a fixture defect and must not be
            filed as an honest lesson result.
    """
    if type(outcome) is not LessonOutcome:
        raise ValueError("a materialiser answers one LessonOutcome per planned lesson")
    if outcome.case_id != planned.case_id:
        raise ValueError(
            f"a materialiser answered case {outcome.case_id!r} but was asked for "
            f"{planned.case_id!r}"
        )
    if outcome.arrangement is not arrangement:
        raise ValueError(
            "a materialiser reported an outcome for another arrangement, so the run is refused "
            "rather than labelled with an arm it did not measure"
        )


def _rows(works: Sequence[_LessonWork], arrangement: Arrangement) -> tuple[ReportRow, ...]:
    """Build one report row per lesson, in the benchmark's deterministic order.

    Args:
        works: Materialised lessons, in allocation order.
        arrangement: Arm the rows belong to, which also selects the report strategy label.

    Returns:
        The rows, each filed under its lesson case and carrying its own recorded timings. Every row
        is scripted, unmeasured, buffered and carries unknown usage, so no row has a slot for a
        prompt, an excerpt, a locator, a URL or a credential.
    """
    rows: list[ReportRow] = []
    for work in works:
        outcome = work.outcome
        rows.append(
            ReportRow(
                case_id=outcome.case_id,
                case_version=work.planned.case_version,
                variant=arrangement.value,
                strategy=_strategy(arrangement),
                transport=BUFFERED,
                outcome=_report_outcome(outcome),
                scripted=True,
                timings=work.timing_record,
                sample_index=work.index,
                live_disposition=UNMEASURED,
                unmeasured_reason=SCRIPTED_REASON,
                usage=UsageRecord(),
                counts=CountRecord(),
                notes="",
            )
        )
    return tuple(rows)


def _report_outcome(outcome: LessonOutcome) -> Outcome:
    """Return the report outcome of one lesson.

    Args:
        outcome: Lesson outcome the materialiser reported.

    Returns:
        `complete` for a delivered lesson, `partial` for one delivered with a named limitation, and
        `failed` for one that was withheld. A blocked pack therefore stays in the row set as a
        failed attempt rather than disappearing from the report.
    """
    if not outcome.delivered:
        return "failed"
    if outcome.decision is PackDecision.LIMITED:
        return "partial"
    return COMPLETE


def _strategy(arrangement: Arrangement) -> Strategy:
    """Return the report strategy label of one arm.

    Args:
        arrangement: Arm being reported.

    Returns:
        `serial` for the on-demand arm and `two_task` for the scheduled arm: the report's closed
        vocabulary names the two-task split of one input, which is what a bounded pair of
        objectives is. The arm's own name stays in the row's `variant` field.
    """
    if arrangement is Arrangement.ON_DEMAND:
        return "serial"
    return "two_task"


def _require_label(value: str, *, field: str) -> None:
    """Refuse a label that could carry text where an identifier belongs.

    The report contract applies the same rule to a row's case and variant, and it is repeated here
    so a bad planned lesson is refused before any work is allocated and names the lesson rather than
    the row it would have built.

    Args:
        value: Candidate case or variant label.
        field: Field name the message names.

    Raises:
        ValueError: If the value is empty, longer than `_LABEL_MAX_LENGTH`, or is not a lowercase
            alphanumeric label with `._-` separators.
    """
    if len(value) > _LABEL_MAX_LENGTH or _LABEL.fullmatch(value) is None:
        raise ValueError(
            f"{field} must be a lowercase label of at most {_LABEL_MAX_LENGTH} characters"
        )


def _require_citation_key(key: str) -> None:
    """Refuse a recorded citation key that is not one exact identifier-and-offset key.

    Args:
        key: Candidate key rendered by `citation_key`.

    Raises:
        ValueError: If the key does not have the documented span, snapshot, version and claim-span
            shape, or states an empty claim span. Both would let text or an ambiguous reference
            occupy a slot that is meant to be an identifier.
    """
    if _CITATION_KEY.fullmatch(key) is None:
        raise ValueError(
            "a citation key is a span identifier, a snapshot identifier, a pack version and a "
            "claim span, joined as span@source@version#start:end"
        )
    offsets = key.rsplit("#", 1)[1]
    start, end = (int(offset) for offset in offsets.split(":"))
    if start >= end:
        raise ValueError("a citation key states a non-empty claim span with an exclusive end")
