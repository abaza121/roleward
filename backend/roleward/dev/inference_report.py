"""The offline inference report: monotonic phase timings, known and unknown usage, paired deltas.

Plan §4 ("Experiment and promotion protocol") asks every inference comparison to publish the same
figures before any promotion decision: monotonic milliseconds for each pipeline phase, the time to
the first non-empty answer delta where the transport can show one, token and spend usage that tells
a measured zero from an unknown, failure counts, and one report shape for a scripted replay and a
live run. INF-C03 to INF-C07 and the E lane's benchmarks all produce that shape, so it is defined
here once, offline, and every one of them imports it. This module is developer tooling: nothing
reachable from a learner operation imports it, and it opens no socket, calls no provider and reads
no database.

**The clock is injected and the durations are monotonic milliseconds.** `PhaseTimer` reads only the
`clock` it is given, so a test advances a fake clock and the same sequence of start and stop calls
always produces the same record. The clock returns integer nanoseconds of a monotonic source and a
phase's duration is the whole-millisecond part of the difference, which is why a duration is never
derived from a wall clock that a system update could move backwards. A clock that goes backwards, an
unknown phase name, a second start of the same phase and a stop that never had a start are refused
with a `ValueError`: a silently wrong duration is worse than a failed run.

**A phase that was not observed is `None`, never zero.** A buffered transport cannot show a time to
the first delta, so `request_to_first_delta` is `None` for it, and a provider that does not stream
leaves it `None` on a streaming row as well. Zero means "the delta arrived within a millisecond",
which is a real measurement; `None` means "this transport could not show it". The same discipline
covers usage: an input that reported no token counts, and a provider call whose spend is unknown,
carry `None` plus a boolean, never a zero a reader could mistake for a measured figure. A phase that
was started and never stopped — because the run failed inside it — is also `None`, and `running()`
names it, so an interrupted run still becomes a row.

**A failed run stays a row and in the completion rate.** `report_document` serialises every row it
is given, and `summarise` counts every row as an attempt while it measures the latency distribution
over the completed ones only. A case that disappears from the row set is a defect, so a report that
dropped a failure can never look faster or more complete than the run that produced it. The 95th
percentile is withheld below :data:`P95_MINIMUM_COMPLETED` completed samples per arm and reports
:data:`SAMPLE_TOO_SMALL` instead, because a tail read from a handful of samples is noise. Paired
deltas use only case ids completed in both arms, publish the raw pairs and their median, and make no
significance claim and no model judgement.

**Nothing private can reach a row.** A row has a closed field set: identifiers are lowercase labels,
vocabulary values come from closed literals, every duration and count is an integer, and the only
free text is a short single-line reviewer note that refuses a URL and a credential shape. There is
no field for a prompt, a source excerpt, learner data, a provider URL, reasoning text or a token, so
none can be carried by accident, and `report_document` sorts rows and keys so two runs of the same
inputs serialise identically.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final, Literal

#: Document marker of an inference report, so a reader can tell it from another JSON document.
DOCUMENT: Final[Literal["roleward.inference-report"]] = "roleward.inference-report"

#: The only report version this module writes. A changed row shape is a new schema version.
SCHEMA_VERSION: Final[Literal[1]] = 1

#: The report's time unit. Durations are reported in whole milliseconds derived from these ticks.
NANOSECONDS_PER_MILLISECOND: Final[int] = 1_000_000

#: Completed samples an arm needs before its 95th percentile is reported at all.
P95_MINIMUM_COMPLETED: Final[int] = 20

#: Reason a 95th percentile is absent: the arm holds fewer completed samples than the minimum.
SAMPLE_TOO_SMALL: Final[str] = "sample_too_small"

#: Decimal places a reported rate keeps, so two runs of the same rows print the same figure.
RATE_DECIMALS: Final[int] = 4

#: Longest reviewer note a row accepts, so a note stays a note rather than a pasted log.
NOTES_MAX_LENGTH: Final[int] = 160

#: Longest case, variant or strategy label a row accepts.
IDENTIFIER_MAX_LENGTH: Final[int] = 64

#: The measured phases of one inference run, in the order the product moves through them.
PHASES: Final[
    tuple[
        Literal[
            "click_to_pending",
            "click_to_ack",
            "queue",
            "cold_probe",
            "request_to_first_delta",
            "provider_completion",
            "validating",
            "commit",
            "click_to_rendered",
        ],
        ...,
    ]
] = (
    "click_to_pending",
    "click_to_ack",
    "queue",
    "cold_probe",
    "request_to_first_delta",
    "provider_completion",
    "validating",
    "commit",
    "click_to_rendered",
)

#: Run strategies the later comparison cards measure: the current baseline, a serial plan and a
#: two-task split of the same input.
STRATEGIES: Final[tuple[Literal["serial", "two_task", "baseline"], ...]] = (
    "serial",
    "two_task",
    "baseline",
)

#: Transports an inference call is made over. A buffered call has no visible first delta.
TRANSPORTS: Final[tuple[Literal["buffered", "streaming"], ...]] = ("buffered", "streaming")

#: Outcomes of one run. Only `complete` carries a rendered result and therefore a latency figure.
OUTCOMES: Final[
    tuple[Literal["complete", "partial", "needs_input", "failed", "interrupted"], ...]
] = (
    "complete",
    "partial",
    "needs_input",
    "failed",
    "interrupted",
)

#: Whether a row is a live measurement or is explicitly unmeasured.
LIVE_DISPOSITIONS: Final[tuple[Literal["measured", "unmeasured"], ...]] = ("measured", "unmeasured")

#: Closed reason codes an unmeasured row may state, so the reason is machine-readable.
UNMEASURED_REASONS: Final[tuple[str, ...]] = (
    "budget_exhausted",
    "capability_unsupported",
    "inconclusive",
    "no_live_approval",
    "not_attempted",
    "scripted_replay",
)

#: Disposition of a row that is a live measurement.
MEASURED: Final[Literal["measured"]] = "measured"

#: Disposition of a row that is not a live measurement and states why.
UNMEASURED: Final[Literal["unmeasured"]] = "unmeasured"

#: Outcome of a run that produced its rendered result.
COMPLETE: Final[Literal["complete"]] = "complete"

#: Transport that cannot show a first answer delta, so it reports no time to first delta.
BUFFERED: Final[Literal["buffered"]] = "buffered"

#: Transport that can show a first answer delta when the provider streams.
STREAMING: Final[Literal["streaming"]] = "streaming"

#: A phase name of one inference run.
type Phase = Literal[
    "click_to_pending",
    "click_to_ack",
    "queue",
    "cold_probe",
    "request_to_first_delta",
    "provider_completion",
    "validating",
    "commit",
    "click_to_rendered",
]

#: Run strategy a row was produced by.
type Strategy = Literal["serial", "two_task", "baseline"]

#: Transport a row's call was made over.
type Transport = Literal["buffered", "streaming"]

#: Outcome of one inference run.
type Outcome = Literal["complete", "partial", "needs_input", "failed", "interrupted"]

#: Whether a row is a live measurement or is explicitly unmeasured.
type LiveDisposition = Literal["measured", "unmeasured"]

#: Monotonic clock the timer reads: integer nanoseconds that never decrease.
type Clock = Callable[[], int]

#: One JSON-ready report object. Nested values are closed records, never untyped caller data.
type JsonObject = dict[str, object]

#: A case, variant or strategy label: lowercase, bounded and free of whitespace or punctuation that
#: could otherwise carry a prompt fragment into the report.
_IDENTIFIER: Final[re.Pattern[str]] = re.compile(r"[a-z0-9][a-z0-9._-]*")

#: Shapes that never belong in a reviewer note: a URL or a credential header, whatever the row.
_FORBIDDEN_NOTE_FRAGMENTS: Final[tuple[str, ...]] = ("://", "www.", "bearer", "authorization:")


def _require_identifier(value: str, label: str) -> None:
    """Refuse a label that could carry text instead of an identifier.

    Args:
        value: Candidate case, variant or strategy label.
        label: Field name the message names.

    Raises:
        ValueError: If the value is empty, longer than :data:`IDENTIFIER_MAX_LENGTH`, or is not a
            lowercase alphanumeric label with `._-` separators.
    """
    if len(value) > IDENTIFIER_MAX_LENGTH or _IDENTIFIER.fullmatch(value) is None:
        raise ValueError(
            f"{label} must be a lowercase label of at most {IDENTIFIER_MAX_LENGTH} characters"
        )


def _require_note(note: str) -> None:
    """Refuse a reviewer note that could smuggle private text into the report.

    Args:
        note: Candidate reviewer note, empty when the row says nothing.

    Raises:
        ValueError: If the note is too long, spans several lines, carries a control character, or
            contains a URL or credential-header shape.
    """
    if len(note) > NOTES_MAX_LENGTH:
        raise ValueError(f"notes must be at most {NOTES_MAX_LENGTH} characters")
    if any(character in "\r\n\t" or not character.isprintable() for character in note):
        raise ValueError("notes must be one printable line")
    lowered = note.lower()
    if any(fragment in lowered for fragment in _FORBIDDEN_NOTE_FRAGMENTS):
        raise ValueError("notes must not carry a URL or a credential")


def _nearest_rank(values: Sequence[int], percent: int) -> int | None:
    """Return the nearest-rank percentile of an integer sample.

    Args:
        values: Sample values in any order; an empty sample has no percentile.
        percent: Whole percent in `(0, 100]`, so no interpolation is needed.

    Returns:
        The sample value at one-indexed rank `ceil(percent / 100 * n)`, or `None` for an empty
        sample. Nearest rank keeps the figure an observed millisecond and makes two runs over the
        same sample agree exactly, which interpolation over integers would not.
    """
    if not values:
        return None
    ordered = sorted(values)
    rank = (percent * len(ordered) + 99) // 100
    return ordered[max(rank, 1) - 1]


@dataclass(frozen=True)
class TimingRecord:
    """One duration in whole milliseconds per measured phase, or `None` where it was not observed.

    Attributes:
        click_to_pending: Click to the visible pending signal.
        click_to_ack: Click to the durable acknowledgement.
        queue: Time the request waited before the provider call was admitted.
        cold_probe: Capability probe a cold process performs before its first call.
        request_to_first_delta: Provider request to the first non-empty answer delta, or `None` when
            the transport is buffered or the provider did not stream. Never zero as a substitute.
        provider_completion: Provider request to its terminal completion.
        validating: Schema, coverage, span, skill and citation validation of the result.
        commit: Transactional commit of the validated result.
        click_to_rendered: Click to the final result being rendered; the latency comparison unit.
    """

    click_to_pending: int | None = None
    click_to_ack: int | None = None
    queue: int | None = None
    cold_probe: int | None = None
    request_to_first_delta: int | None = None
    provider_completion: int | None = None
    validating: int | None = None
    commit: int | None = None
    click_to_rendered: int | None = None

    def __post_init__(self) -> None:
        """Refuse a negative duration, which no monotonic clock can produce.

        Raises:
            ValueError: If a phase carries a negative duration.
        """
        for phase, duration in self.durations().items():
            if duration is not None and duration < 0:
                raise ValueError(f"phase {phase!r} has a negative duration: {duration} ms")

    def durations(self) -> Mapping[Phase, int | None]:
        """Return every phase's duration keyed by phase name.

        Returns:
            An immutable mapping with one entry per phase of :data:`PHASES`; a phase that was not
            observed maps to `None`.
        """
        return MappingProxyType(
            {
                "click_to_pending": self.click_to_pending,
                "click_to_ack": self.click_to_ack,
                "queue": self.queue,
                "cold_probe": self.cold_probe,
                "request_to_first_delta": self.request_to_first_delta,
                "provider_completion": self.provider_completion,
                "validating": self.validating,
                "commit": self.commit,
                "click_to_rendered": self.click_to_rendered,
            }
        )

    def to_dict(self) -> JsonObject:
        """Render the timings as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping of phase name to whole milliseconds or `None`, sorted by
            phase name so the document is canonical rather than dependent on the pipeline order.
        """
        durations = self.durations()
        return {phase: durations[phase] for phase in sorted(PHASES)}


@dataclass(frozen=True)
class UsageRecord:
    """What one provider call reported about itself, with unknown figures kept apart from zero.

    Every figure is `None` when the provider did not report it. A zero is a measured zero — a
    scripted replay spends nothing, for example — and is never used in place of an unknown.

    Attributes:
        input_tokens: Prompt tokens the completion reported, or `None` when unreported.
        cached_tokens: Prompt tokens the provider served from its cache, or `None`.
        output_tokens: Completion tokens, or `None`.
        reasoning_tokens: Reasoning tokens a supporting provider reports separately, or `None`.
        spend_micros: Recorded spend of the call in integer micro-USD, or `None` when unknown.
        spend_known: True when `spend_micros` is a recorded amount; False when the spend is unknown.
    """

    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    spend_micros: int | None = None
    spend_known: bool = False

    def __post_init__(self) -> None:
        """Refuse a negative count or a spend that contradicts its `spend_known` flag.

        Raises:
            ValueError: If a token count or amount is negative, if a known spend carries no amount,
                or if an unknown spend carries one.
        """
        for name, value in (
            ("cached_tokens", self.cached_tokens),
            ("input_tokens", self.input_tokens),
            ("output_tokens", self.output_tokens),
            ("reasoning_tokens", self.reasoning_tokens),
            ("spend_micros", self.spend_micros),
        ):
            if value is not None and value < 0:
                raise ValueError(f"{name} must not be negative: {value}")
        if self.spend_known and self.spend_micros is None:
            raise ValueError("a known spend carries its spend_micros amount")
        if not self.spend_known and self.spend_micros is not None:
            raise ValueError("an unknown spend carries no amount; set spend_known when it is known")

    def to_dict(self) -> JsonObject:
        """Render the usage as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping of the five figures plus `spend_known`, sorted by key, so an
            unknown figure stays a JSON `null` and a measured zero stays `0`.
        """
        return {
            "cached_tokens": self.cached_tokens,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "spend_known": self.spend_known,
            "spend_micros": self.spend_micros,
        }


@dataclass(frozen=True)
class CountRecord:
    """Failure and retry counts of one run, all integers and all zero by default.

    Attributes:
        schema_failures: Results that failed schema validation.
        coverage_failures: Results whose coverage check failed.
        span_failures: Requirement or citation spans that did not resolve.
        skill_failures: Skill mappings the policy did not accept.
        citation_failures: Citations whose structural validation failed.
        retries: Retried attempts the run performed.
        timeouts: Calls that timed out.
        rate_limited: Calls the provider refused with a rate-limit response.
    """

    schema_failures: int = 0
    coverage_failures: int = 0
    span_failures: int = 0
    skill_failures: int = 0
    citation_failures: int = 0
    retries: int = 0
    timeouts: int = 0
    rate_limited: int = 0

    def __post_init__(self) -> None:
        """Refuse a negative count, which no counter can produce.

        Raises:
            ValueError: If any count is negative.
        """
        for name, value in (
            ("citation_failures", self.citation_failures),
            ("coverage_failures", self.coverage_failures),
            ("rate_limited", self.rate_limited),
            ("retries", self.retries),
            ("schema_failures", self.schema_failures),
            ("skill_failures", self.skill_failures),
            ("span_failures", self.span_failures),
            ("timeouts", self.timeouts),
        ):
            if value < 0:
                raise ValueError(f"{name} must not be negative: {value}")

    def to_dict(self) -> JsonObject:
        """Render the counts as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping of the eight counts, sorted by key.
        """
        return {
            "citation_failures": self.citation_failures,
            "coverage_failures": self.coverage_failures,
            "rate_limited": self.rate_limited,
            "retries": self.retries,
            "schema_failures": self.schema_failures,
            "skill_failures": self.skill_failures,
            "span_failures": self.span_failures,
            "timeouts": self.timeouts,
        }


@dataclass(frozen=True)
class ReportRow:
    """One run of one case: what it measured, whether it succeeded and whether it was live.

    Attributes:
        case_id: Case label from the inference registry, for example `analysis-001`.
        case_version: Version of the case's frozen input and expectations.
        variant: Variant label, for example `baseline`.
        strategy: `serial`, `two_task` or `baseline`.
        transport: `buffered` or `streaming`.
        outcome: `complete`, `partial`, `needs_input`, `failed` or `interrupted`.
        scripted: True when the row replays recorded material instead of calling the provider.
        timings: Monotonic milliseconds per phase; an unobserved phase is `None`.
        sample_index: Zero-based repetition index of this case in this variant.
        live_disposition: `measured` or `unmeasured`; a scripted row is never `measured`.
        unmeasured_reason: One closed reason code when the row is `unmeasured`, otherwise `None`.
        usage: Token counts and spend, with unknown figures as `None`.
        counts: Failure, retry, timeout and rate-limit counts.
        notes: A short single-line reviewer note, empty when there is nothing to add.
    """

    case_id: str
    case_version: int
    variant: str
    strategy: Strategy
    transport: Transport
    outcome: Outcome
    scripted: bool
    timings: TimingRecord
    sample_index: int
    live_disposition: LiveDisposition = UNMEASURED
    unmeasured_reason: str | None = None
    usage: UsageRecord = field(default_factory=UsageRecord)
    counts: CountRecord = field(default_factory=CountRecord)
    notes: str = ""

    def __post_init__(self) -> None:
        """Refuse a row whose values contradict the report's contract.

        Raises:
            ValueError: If a label is not an identifier, a vocabulary value is outside its closed
                set, a count or version is out of range, a scripted row claims to be a live
                measurement, a disposition and its reason disagree, a buffered row reports a time to
                first delta, a complete row carries no rendered latency, or the note is not a short
                single line.
        """
        _require_identifier(self.case_id, "case_id")
        _require_identifier(self.variant, "variant")
        if self.case_version < 1:
            raise ValueError(f"case_version must be at least 1: {self.case_version}")
        if self.sample_index < 0:
            raise ValueError(f"sample_index must not be negative: {self.sample_index}")
        if self.strategy not in STRATEGIES:
            raise ValueError(f"strategy {self.strategy!r} is not one of {STRATEGIES}")
        if self.transport not in TRANSPORTS:
            raise ValueError(f"transport {self.transport!r} is not one of {TRANSPORTS}")
        if self.outcome not in OUTCOMES:
            raise ValueError(f"outcome {self.outcome!r} is not one of {OUTCOMES}")
        if self.live_disposition not in LIVE_DISPOSITIONS:
            raise ValueError(
                f"live_disposition {self.live_disposition!r} is not one of {LIVE_DISPOSITIONS}"
            )
        if self.scripted and self.live_disposition == MEASURED:
            raise ValueError("a scripted row is never a live measurement")
        if self.live_disposition == MEASURED and self.unmeasured_reason is not None:
            raise ValueError("a measured row carries no unmeasured reason")
        if self.live_disposition == UNMEASURED and self.unmeasured_reason is None:
            raise ValueError("an unmeasured row states a reason from UNMEASURED_REASONS")
        if self.unmeasured_reason is not None and self.unmeasured_reason not in UNMEASURED_REASONS:
            raise ValueError(
                f"unmeasured_reason {self.unmeasured_reason!r} is not a closed reason code"
            )
        if self.transport == BUFFERED and self.timings.request_to_first_delta is not None:
            raise ValueError("a buffered row reports no time to first delta")
        if self.outcome == COMPLETE and self.timings.click_to_rendered is None:
            raise ValueError("a complete row carries a click_to_rendered duration")
        _require_note(self.notes)

    def to_dict(self) -> JsonObject:
        """Render the row as a JSON object with sorted, closed keys.

        Returns:
            A JSON-serialisable mapping of exactly the row's fields, sorted by key. Every value is
            an identifier, a closed vocabulary value, an integer, a boolean, `None` or the bounded
            note, so the row has no slot a prompt, source excerpt or reasoning text could occupy.
        """
        return {
            "case_id": self.case_id,
            "case_version": self.case_version,
            "counts": self.counts.to_dict(),
            "live_disposition": self.live_disposition,
            "notes": self.notes,
            "outcome": self.outcome,
            "sample_index": self.sample_index,
            "scripted": self.scripted,
            "strategy": self.strategy,
            "timings": self.timings.to_dict(),
            "transport": self.transport,
            "unmeasured_reason": self.unmeasured_reason,
            "usage": self.usage.to_dict(),
            "variant": self.variant,
        }


class PhaseTimer:
    """Collect monotonic milliseconds per phase from one injected clock.

    One timer belongs to one run. A phase can be started and stopped once; a second start and a stop
    without a start are refused, because both would silently attribute time to the wrong phase. A
    phase left running when the run fails is reported as `None` and named by `running()`, so the
    failed run still produces a row rather than aborting the report.
    """

    def __init__(self, clock: Clock) -> None:
        """Start a timer that reads only the clock it is given.

        Args:
            clock: Integer nanosecond source that must never decrease between reads. The caller owns
                it, so a test passes a fake clock and no wall clock is consulted here.
        """
        self._clock: Clock = clock
        self._starts: dict[Phase, int] = {}
        self._durations: dict[Phase, int] = {}
        self._last: int | None = None

    def start(self, phase: Phase) -> None:
        """Record the clock reading a phase begins at.

        Args:
            phase: One phase of :data:`PHASES`.

        Raises:
            ValueError: If the phase is unknown, already running, or already recorded.
        """
        self._require_known(phase)
        if phase in self._starts:
            raise ValueError(f"phase {phase!r} is already running")
        if phase in self._durations:
            raise ValueError(f"phase {phase!r} is already recorded")
        self._starts[phase] = self._read()

    def stop(self, phase: Phase) -> None:
        """Record a phase's duration in whole milliseconds.

        Args:
            phase: One phase of :data:`PHASES`, currently running.

        Raises:
            ValueError: If the phase is unknown, was never started, or the clock went backwards
                since the previous read.
        """
        self._require_known(phase)
        started = self._starts.pop(phase, None)
        if started is None:
            raise ValueError(f"phase {phase!r} was never started")
        elapsed = self._read() - started
        if elapsed < 0:
            raise ValueError(f"phase {phase!r} ended before it started; the clock is not monotonic")
        self._durations[phase] = elapsed // NANOSECONDS_PER_MILLISECOND

    def running(self) -> tuple[Phase, ...]:
        """Return the phases that were started and not stopped.

        Returns:
            The running phases in :data:`PHASES` order, so an interrupted run's report is stable. A
            phase in this tuple is reported as `None`: it did not complete.
        """
        return tuple(phase for phase in PHASES if phase in self._starts)

    def record(self) -> TimingRecord:
        """Return one timing record for the phases measured so far.

        Returns:
            A :class:`TimingRecord` where a stopped phase carries its whole-millisecond duration and
            every phase that never completed — never started, or still running — is `None`.
        """
        return TimingRecord(
            click_to_pending=self._durations.get("click_to_pending"),
            click_to_ack=self._durations.get("click_to_ack"),
            queue=self._durations.get("queue"),
            cold_probe=self._durations.get("cold_probe"),
            request_to_first_delta=self._durations.get("request_to_first_delta"),
            provider_completion=self._durations.get("provider_completion"),
            validating=self._durations.get("validating"),
            commit=self._durations.get("commit"),
            click_to_rendered=self._durations.get("click_to_rendered"),
        )

    def _require_known(self, phase: Phase) -> None:
        """Refuse a phase name outside the report's closed vocabulary.

        Args:
            phase: Candidate phase name.

        Raises:
            ValueError: If the phase is not one of :data:`PHASES`.
        """
        if phase not in PHASES:
            raise ValueError(f"unknown phase {phase!r}; expected one of {PHASES}")

    def _read(self) -> int:
        """Read the injected clock and refuse a reading below the previous one.

        Returns:
            The clock's integer nanosecond reading.

        Raises:
            ValueError: If the clock decreased since the previous read, which no monotonic source
                may do.
        """
        value = self._clock()
        if self._last is not None and value < self._last:
            raise ValueError("the injected clock went backwards; durations are monotonic")
        self._last = value
        return value


@dataclass(frozen=True)
class ArmSummary:
    """One `(variant, transport)` arm's attempt count, completion count and latency distribution.

    Attributes:
        variant: Variant label of the arm.
        transport: Transport of the arm.
        sample_count: Every attempt in the arm, failures included.
        completed_count: Attempts whose outcome is `complete`.
        p50_ms: Median `click_to_rendered` over the completed attempts, or `None` when none
            completed.
        p95_ms: 95th percentile over the completed attempts when the arm holds at least
            :data:`P95_MINIMUM_COMPLETED` of them, otherwise `None`.
        p95_reason: :data:`SAMPLE_TOO_SMALL` when the p95 is withheld, otherwise `None`.
    """

    variant: str
    transport: Transport
    sample_count: int
    completed_count: int
    p50_ms: int | None
    p95_ms: int | None
    p95_reason: str | None

    def __post_init__(self) -> None:
        """Refuse an arm summary whose counts or tail figure contradict its rule.

        Raises:
            ValueError: If a count is negative, completion exceeds attempts, the p95 and its reason
                are not exactly one, or a p95 is reported below the minimum sample count.
        """
        if self.sample_count < 0 or self.completed_count < 0:
            raise ValueError("arm counts must not be negative")
        if self.completed_count > self.sample_count:
            raise ValueError("completed_count cannot exceed sample_count")
        if (self.p95_ms is None) == (self.p95_reason is None):
            raise ValueError("exactly one of p95_ms and p95_reason is set")
        if self.p95_ms is not None and self.completed_count < P95_MINIMUM_COMPLETED:
            raise ValueError(
                f"a p95 needs {P95_MINIMUM_COMPLETED} completed samples, got {self.completed_count}"
            )

    def completion_rate(self) -> float | None:
        """Return the share of attempts that completed.

        Returns:
            `completed_count / sample_count`, or `None` when the arm holds no attempt. A failed
            attempt stays in the denominator, so removing a failure can never lift the rate.
        """
        if self.sample_count == 0:
            return None
        return self.completed_count / self.sample_count

    def to_dict(self) -> JsonObject:
        """Render the arm summary as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping of the counts, the rate rounded to :data:`RATE_DECIMALS`
            places, both percentiles and the withholding reason, sorted by key.
        """
        rate = self.completion_rate()
        return {
            "completed_count": self.completed_count,
            "completion_rate": None if rate is None else round(rate, RATE_DECIMALS),
            "p50_ms": self.p50_ms,
            "p95_ms": self.p95_ms,
            "p95_reason": self.p95_reason,
            "sample_count": self.sample_count,
            "transport": self.transport,
            "variant": self.variant,
        }


@dataclass(frozen=True)
class PairedSample:
    """One case's latency in both arms and the difference between them.

    Attributes:
        case_id: Case completed in both arms.
        arm_a_ms: The first arm's `click_to_rendered` in milliseconds.
        arm_b_ms: The second arm's `click_to_rendered` in milliseconds.
        delta_ms: `arm_b_ms - arm_a_ms`; negative means the second arm rendered sooner.
    """

    case_id: str
    arm_a_ms: int
    arm_b_ms: int
    delta_ms: int

    def to_dict(self) -> JsonObject:
        """Render the pair as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping of the case, both raw latencies and the difference.
        """
        return {
            "arm_a_ms": self.arm_a_ms,
            "arm_b_ms": self.arm_b_ms,
            "case_id": self.case_id,
            "delta_ms": self.delta_ms,
        }


@dataclass(frozen=True)
class PairedDelta:
    """Paired latency differences over the cases both arms completed, with their median.

    The record states no significance, no confidence interval and no winner: it publishes the raw
    pairs and their median so a reviewer can read the comparison, and the promotion decision stays a
    recorded operator decision (plan §4 "Decision").

    Attributes:
        pairs: One entry per case completed in both arms, sorted by case id.
        p50_delta_ms: Median of the differences, or `None` when no case is paired.
    """

    pairs: tuple[PairedSample, ...]
    p50_delta_ms: int | None

    @property
    def case_count(self) -> int:
        """Return how many cases the two arms have in common.

        Returns:
            The number of paired cases.
        """
        return len(self.pairs)

    def to_dict(self) -> JsonObject:
        """Render the pairing as a JSON object with sorted keys.

        Returns:
            A JSON-serialisable mapping of the count, the paired case ids, the median difference and
            the raw pairs, all sorted deterministically.
        """
        return {
            "case_count": self.case_count,
            "case_ids": [pair.case_id for pair in self.pairs],
            "p50_delta_ms": self.p50_delta_ms,
            "pairs": [pair.to_dict() for pair in self.pairs],
        }


def report_document(rows: Sequence[ReportRow]) -> JsonObject:
    """Build the canonical JSON-ready report document for one run.

    Args:
        rows: Every produced row, failures included and in any order.

    Returns:
        A mapping with the `document` marker, `schema_version` and every row redacted and sorted by
        `(case_id, variant, sample_index, transport)`. Transport is the final key because an arm is
        a variant on a transport, so the order is total and two runs serialise identically.

    Raises:
        ValueError: If two rows carry the same case, variant, transport and sample index, since one
            sample cannot be reported twice and the pair would make the order ambiguous.
    """
    ordered = sorted(
        rows, key=lambda row: (row.case_id, row.variant, row.sample_index, row.transport)
    )
    identities = [(row.case_id, row.variant, row.transport, row.sample_index) for row in ordered]
    if len(set(identities)) != len(identities):
        raise ValueError("a case, variant, transport and sample index appear in more than one row")
    return {
        "document": DOCUMENT,
        "rows": [row.to_dict() for row in ordered],
        "schema_version": SCHEMA_VERSION,
    }


def summarise(rows: Sequence[ReportRow]) -> tuple[ArmSummary, ...]:
    """Summarise every arm's attempts, completions and completed-result latency.

    Args:
        rows: Every produced row, failures included.

    Returns:
        One :class:`ArmSummary` per `(variant, transport)` arm, sorted by variant then transport. A
        failed attempt counts in `sample_count` and so in the completion rate, and contributes no
        latency; the p95 is withheld with :data:`SAMPLE_TOO_SMALL` below
        :data:`P95_MINIMUM_COMPLETED` completed samples. No row is silently dropped: an arm exists
        for every variant and transport present in the rows.
    """
    grouped: dict[tuple[str, Transport], list[ReportRow]] = {}
    for row in rows:
        grouped.setdefault((row.variant, row.transport), []).append(row)

    summaries: list[ArmSummary] = []
    for variant, transport in sorted(grouped):
        arm = grouped[(variant, transport)]
        completed = 0
        latencies: list[int] = []
        for row in arm:
            if row.outcome != COMPLETE:
                continue
            completed += 1
            latency = row.timings.click_to_rendered
            if latency is not None:
                latencies.append(latency)
        withheld = len(latencies) < P95_MINIMUM_COMPLETED
        summaries.append(
            ArmSummary(
                variant=variant,
                transport=transport,
                sample_count=len(arm),
                completed_count=completed,
                p50_ms=_nearest_rank(latencies, 50),
                p95_ms=None if withheld else _nearest_rank(latencies, 95),
                p95_reason=SAMPLE_TOO_SMALL if withheld else None,
            )
        )
    return tuple(summaries)


def paired_delta(rows_a: Sequence[ReportRow], rows_b: Sequence[ReportRow]) -> PairedDelta:
    """Pair two arms' completed `click_to_rendered` latencies by case id.

    Args:
        rows_a: Every row of the first arm, for example the baseline.
        rows_b: Every row of the second arm, for example the streaming diagnostic.

    Returns:
        The cases completed in both arms, each with both raw latencies and `arm_b_ms - arm_a_ms`,
        plus their median. A case failed in either arm is not paired: it already stays in the row
        set and in its arm's completion rate. Repeated samples of one case pair on the lowest sample
        index, so the pairing is the run's first like-for-like repetition.

    Raises:
        ValueError: If either sequence mixes variants or transports, since a paired comparison is
            between two arms and not between two arbitrary row sets.
    """
    _require_single_arm(rows_a, "arm_a")
    _require_single_arm(rows_b, "arm_b")
    first_a = _first_completed_by_case(rows_a)
    first_b = _first_completed_by_case(rows_b)
    pairs = tuple(
        PairedSample(
            case_id=case_id,
            arm_a_ms=first_a[case_id],
            arm_b_ms=first_b[case_id],
            delta_ms=first_b[case_id] - first_a[case_id],
        )
        for case_id in sorted(first_a.keys() & first_b.keys())
    )
    deltas = [pair.delta_ms for pair in pairs]
    return PairedDelta(pairs=pairs, p50_delta_ms=_nearest_rank(deltas, 50))


def _require_single_arm(rows: Sequence[ReportRow], label: str) -> None:
    """Refuse a row sequence that mixes arms before it is paired.

    Args:
        rows: Candidate arm rows.
        label: Name the message uses for the sequence.

    Raises:
        ValueError: If the rows carry more than one `(variant, transport)` pair.
    """
    arms = {(row.variant, row.transport) for row in rows}
    if len(arms) > 1:
        names = ", ".join(f"{variant}/{transport}" for variant, transport in sorted(arms))
        raise ValueError(f"{label} mixes several arms ({names}); pair one arm against another")


def _first_completed_by_case(rows: Sequence[ReportRow]) -> dict[str, int]:
    """Map each case id to its lowest-index completed latency in one arm.

    Args:
        rows: Every row of one arm.

    Returns:
        Case id to `click_to_rendered` in milliseconds, for cases with at least one completed row.
        Rows of another outcome contribute nothing, because a failed or partial run has no rendered
        latency to compare.
    """
    first: dict[str, int] = {}
    for row in sorted(rows, key=lambda row: row.sample_index):
        latency = row.timings.click_to_rendered
        if row.outcome != COMPLETE or latency is None:
            continue
        first.setdefault(row.case_id, latency)
    return first
