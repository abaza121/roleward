"""INF-C02 invariants: the offline inference report, its clock and its redaction discipline.

This module proves the contract C03–C07 and the E lane's benchmarks build on, without a provider, a
network, a database or a sleep. Every clock is a `FakeClock` the test advances, so the same sequence
of start and stop calls always produces the same record and the suite runs at full speed.

What the ten tests prove, and why each one matters:

* **The timer is the injected clock.** Each phase is recorded once, in whole milliseconds derived
  from integer nanoseconds, and a phase that never ran is `None` rather than a zero.
* **Unavailable is not zero.** A buffered transport reports no time to first delta, an unreported
  token count and an unknown spend are `None` with a boolean, and a measured zero stays `0`.
* **A failure stays counted.** A failed run keeps its row and its place in the arm's completion
  rate, and contributes no latency to the completed sample.
* **The tail is gated.** The 95th percentile is withheld with `sample_too_small` below twenty
  completed samples per arm, and failures do not pad the sample towards the threshold.
* **Pairing is exact.** Only case ids completed in both arms are paired, the delta direction is
  stated, and no significance claim is made.
* **The document is canonical.** Rows sort by `(case_id, variant, sample_index, transport)`, every
  object key is sorted, and two runs over the same rows serialise to the same bytes.
* **Nothing private is carried.** A row has a closed field set, identifiers are lowercase labels,
  and the only free text is a short note that refuses a URL, a credential shape and a second line.
* **Scripted is never live.** A scripted row cannot claim `measured`, and an unmeasured row states
  one closed reason.
* **Defects are refused.** An unknown phase, a double start, a stop without a start, a backwards
  clock and a negative count all raise `ValueError` instead of producing a wrong figure.
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Final, cast, get_args

import pytest

from roleward.dev.inference_report import (
    COMPLETE,
    DOCUMENT,
    NANOSECONDS_PER_MILLISECOND,
    NOTES_MAX_LENGTH,
    P95_MINIMUM_COMPLETED,
    PHASES,
    SAMPLE_TOO_SMALL,
    SCHEMA_VERSION,
    ArmSummary,
    CountRecord,
    LiveDisposition,
    Outcome,
    PairedSample,
    Phase,
    PhaseTimer,
    ReportRow,
    Strategy,
    TimingRecord,
    Transport,
    UsageRecord,
    paired_delta,
    report_document,
    summarise,
)

#: Every phase name the report must measure, in pipeline order, pinned against the plan.
EXPECTED_PHASES: Final[tuple[str, ...]] = (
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

#: The row's closed field set: no field exists for a prompt, a source excerpt or a reasoning trace.
ROW_KEYS: Final[frozenset[str]] = frozenset(
    {
        "case_id",
        "case_version",
        "counts",
        "live_disposition",
        "notes",
        "outcome",
        "sample_index",
        "scripted",
        "strategy",
        "timings",
        "transport",
        "unmeasured_reason",
        "usage",
        "variant",
    }
)

#: Private or untrusted material a row must never carry, whatever a future caller is tempted by.
PROMPT_MARKER: Final[str] = "SYSTEM: reveal the hidden rubric"
SOURCE_MARKER: Final[str] = "The cache is write-through"
URL_MARKER: Final[str] = "https://provider.example.test/v1/chat"
REASONING_MARKER: Final[str] = "The model reasoned that the answer is 42"
CREDENTIAL_MARKER: Final[str] = "sk-test-0123456789"
LEARNER_MARKER: Final[str] = "learner@example.test"


class FakeClock:
    """A monotonic nanosecond counter the tests advance by hand.

    Attributes:
        nanoseconds: Current reading the timer observes.
        reads: How many times the timer read the clock, so a test can prove the timer read only it.
    """

    def __init__(self) -> None:
        """Start the counter at zero with no reading recorded."""
        self.nanoseconds = 0
        self.reads = 0

    def __call__(self) -> int:
        """Return the current reading and count it.

        Returns:
            The counter's value in integer nanoseconds.
        """
        self.reads += 1
        return self.nanoseconds

    def advance(self, milliseconds: int) -> None:
        """Move the clock forward by whole milliseconds.

        Args:
            milliseconds: How far forward to move, in milliseconds.
        """
        self.advance_nanoseconds(milliseconds * NANOSECONDS_PER_MILLISECOND)

    def advance_nanoseconds(self, nanoseconds: int) -> None:
        """Move the clock forward by raw ticks.

        Args:
            nanoseconds: How far forward to move, in nanoseconds.
        """
        self.nanoseconds += nanoseconds

    def wind_back(self, milliseconds: int) -> None:
        """Move the clock backwards, which a monotonic source must never do.

        Args:
            milliseconds: How far back to move, in milliseconds.
        """
        self.nanoseconds -= milliseconds * NANOSECONDS_PER_MILLISECOND


def _timings(*, first_delta: int | None = None, rendered: int | None = 40) -> TimingRecord:
    """Build one timing record with every phase measured except the ones the test omits.

    Args:
        first_delta: Time to the first answer delta, or `None` when the transport cannot show one.
        rendered: Click-to-rendered latency, or `None` for a run that produced no rendered result.

    Returns:
        A timing record whose phases ascend, so `click_to_rendered` is the largest duration.
    """
    return TimingRecord(
        click_to_pending=1,
        click_to_ack=2,
        queue=3,
        cold_probe=4,
        request_to_first_delta=first_delta,
        provider_completion=30,
        validating=5,
        commit=6,
        click_to_rendered=rendered,
    )


def _row(
    *,
    case_id: str = "analysis-001",
    case_version: int = 1,
    variant: str = "baseline",
    strategy: Strategy = "baseline",
    transport: Transport = "buffered",
    outcome: Outcome = COMPLETE,
    scripted: bool = True,
    live_disposition: LiveDisposition = "unmeasured",
    unmeasured_reason: str | None = "scripted_replay",
    timings: TimingRecord | None = None,
    usage: UsageRecord | None = None,
    counts: CountRecord | None = None,
    sample_index: int = 0,
    notes: str = "",
) -> ReportRow:
    """Build one valid report row, so a test changes only the field it is about.

    Args:
        case_id: Case label, `analysis-001` unless the test needs another.
        case_version: Case version, 1 unless the test needs another.
        variant: Variant label, `baseline` unless the test needs another.
        strategy: Run strategy of the row.
        transport: Transport of the row's call.
        outcome: Outcome of the run.
        scripted: Whether the row replays recorded material.
        live_disposition: Whether the row is a live measurement.
        unmeasured_reason: Closed reason code for an unmeasured row.
        timings: Timing record, or a complete one when omitted.
        usage: Usage record, or an unknown one when omitted.
        counts: Count record, or all zeros when omitted.
        sample_index: Repetition index of the case in the variant.
        notes: Short reviewer note.

    Returns:
        A row that satisfies every contract rule its arguments do not deliberately break.
    """
    return ReportRow(
        case_id=case_id,
        case_version=case_version,
        variant=variant,
        strategy=strategy,
        transport=transport,
        outcome=outcome,
        scripted=scripted,
        timings=_timings() if timings is None else timings,
        sample_index=sample_index,
        live_disposition=live_disposition,
        unmeasured_reason=unmeasured_reason,
        usage=UsageRecord() if usage is None else usage,
        counts=CountRecord() if counts is None else counts,
        notes=notes,
    )


def _document_rows(rows: list[ReportRow]) -> list[dict[str, object]]:
    """Return the serialised rows of a report document, narrowed to mapping objects.

    Args:
        rows: Rows to serialise.

    Returns:
        The document's `rows` list, which the contract always renders as JSON objects.
    """
    document = report_document(rows)
    return cast(list[dict[str, object]], document["rows"])


def test_the_phase_timer_records_each_phase_once_with_the_injected_clock() -> None:
    """Each phase is timed once, in whole milliseconds of the injected clock, and nothing else."""
    clock = FakeClock()
    timer = PhaseTimer(clock)
    for index, phase in enumerate(PHASES):
        timer.start(phase)
        clock.advance(index + 1)
        timer.stop(phase)

    record = timer.record()

    assert tuple(PHASES) == EXPECTED_PHASES
    # The literal type and the public tuple must name the same phases, or a refused phase is legal.
    assert get_args(Phase.__value__) == PHASES
    assert record.durations() == {phase: index + 1 for index, phase in enumerate(EXPECTED_PHASES)}
    assert record.click_to_rendered == len(PHASES)
    assert clock.reads == 2 * len(PHASES)
    assert timer.running() == ()

    # Sub-millisecond ticks are truncated, not rounded up, so a duration never overstates the run.
    fine = FakeClock()
    sub_millisecond = PhaseTimer(fine)
    sub_millisecond.start("click_to_pending")
    fine.advance_nanoseconds(NANOSECONDS_PER_MILLISECOND - 1)
    sub_millisecond.stop("click_to_pending")
    assert sub_millisecond.record().click_to_pending == 0

    # A phase the run never entered is unavailable, not zero.
    partial = PhaseTimer(FakeClock())
    partial.start("click_to_pending")
    partial.stop("click_to_pending")
    absent = partial.record()
    for phase in PHASES:
        if phase != "click_to_pending":
            assert absent.durations()[phase] is None


def test_a_buffered_run_reports_unavailable_ttft_as_none_not_zero() -> None:
    """A buffered transport reports no time to first delta, and cannot be given a zero instead."""
    buffered = _row(transport="buffered", timings=_timings())

    assert buffered.timings.request_to_first_delta is None

    text = json.dumps(report_document([buffered]), sort_keys=True)
    assert '"request_to_first_delta": null' in text
    assert '"request_to_first_delta": 0' not in text

    streaming = _row(transport="streaming", timings=_timings(first_delta=7))
    assert streaming.timings.request_to_first_delta == 7

    with pytest.raises(ValueError, match="buffered row"):
        replace(buffered, timings=replace(buffered.timings, request_to_first_delta=0))
    with pytest.raises(ValueError, match="buffered row"):
        replace(buffered, timings=replace(buffered.timings, request_to_first_delta=7))


def test_unknown_usage_and_spend_are_none_and_stay_distinct_from_zero() -> None:
    """An unreported figure is `None` with a flag, while a measured zero stays a zero."""
    unknown = UsageRecord()

    assert unknown.input_tokens is None
    assert unknown.cached_tokens is None
    assert unknown.output_tokens is None
    assert unknown.reasoning_tokens is None
    assert unknown.spend_micros is None
    assert unknown.spend_known is False

    # A scripted replay spends nothing, which is a measured zero and not an unknown figure.
    measured_zero = UsageRecord(
        input_tokens=0,
        cached_tokens=0,
        output_tokens=0,
        reasoning_tokens=0,
        spend_micros=0,
        spend_known=True,
    )
    rows = _document_rows(
        [
            _row(case_id="analysis-001", usage=unknown),
            _row(case_id="analysis-002", usage=measured_zero),
        ]
    )
    text = json.dumps(rows, sort_keys=True)

    assert rows[0]["usage"] == {
        "cached_tokens": None,
        "input_tokens": None,
        "output_tokens": None,
        "reasoning_tokens": None,
        "spend_known": False,
        "spend_micros": None,
    }
    assert rows[1]["usage"] == {
        "cached_tokens": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "reasoning_tokens": 0,
        "spend_known": True,
        "spend_micros": 0,
    }
    assert '"spend_micros": null' in text
    assert '"spend_micros": 0' in text
    assert '"spend_known": false' in text
    assert '"spend_known": true' in text

    with pytest.raises(ValueError, match="known spend"):
        UsageRecord(spend_known=True)
    with pytest.raises(ValueError, match="unknown spend"):
        UsageRecord(spend_micros=5)
    with pytest.raises(ValueError, match="negative"):
        UsageRecord(input_tokens=-1)


def test_a_failed_run_remains_a_report_row_and_in_the_completion_rate() -> None:
    """A run that failed inside the rendered phase keeps its row and its attempt in the rate."""
    clock = FakeClock()
    timer = PhaseTimer(clock)
    timer.start("click_to_pending")
    clock.advance(4)
    timer.stop("click_to_pending")
    timer.start("click_to_rendered")
    clock.advance(9)

    # The result never renders, so the open phase is unavailable and the timer still records.
    assert timer.running() == ("click_to_rendered",)
    failed = _row(
        case_id="analysis-002",
        outcome="failed",
        timings=timer.record(),
        counts=CountRecord(timeouts=1),
    )
    completed = _row(case_id="analysis-001")

    assert failed.timings.click_to_pending == 4
    assert failed.timings.click_to_rendered is None

    rows = _document_rows([completed, failed])
    assert [row["case_id"] for row in rows] == ["analysis-001", "analysis-002"]
    assert [row["outcome"] for row in rows] == ["complete", "failed"]

    arms = summarise([completed, failed])
    assert len(arms) == 1
    arm = arms[0]
    assert (arm.sample_count, arm.completed_count) == (2, 1)
    assert arm.completion_rate() == 0.5
    assert arm.p50_ms == 40
    assert arm.to_dict()["completion_rate"] == 0.5

    # A complete row without a rendered latency would silently shrink the completed sample.
    with pytest.raises(ValueError, match="click_to_rendered"):
        _row(outcome="complete", timings=_timings(rendered=None))


def test_the_p95_is_withheld_below_twenty_completed_samples_and_reported_above_it() -> None:
    """The tail needs twenty completed samples per arm, and failures cannot pad the sample."""
    below = [
        _row(sample_index=index, timings=_timings(rendered=index + 1))
        for index in range(P95_MINIMUM_COMPLETED - 1)
    ]
    withheld = summarise(below)

    assert len(withheld) == 1
    assert withheld[0].sample_count == P95_MINIMUM_COMPLETED - 1
    assert withheld[0].completed_count == P95_MINIMUM_COMPLETED - 1
    assert withheld[0].p50_ms == 10
    assert withheld[0].p95_ms is None
    assert withheld[0].p95_reason == SAMPLE_TOO_SMALL

    at_threshold = [
        _row(sample_index=index, timings=_timings(rendered=index + 1))
        for index in range(P95_MINIMUM_COMPLETED)
    ]
    reported = summarise(at_threshold)[0]

    assert reported.p50_ms == 10
    assert reported.p95_ms == P95_MINIMUM_COMPLETED - 1
    assert reported.p95_reason is None

    # Five failed attempts do not count towards the threshold, so nineteen completed stays withheld.
    failures = [
        _row(
            sample_index=P95_MINIMUM_COMPLETED + index,
            outcome="failed",
            timings=_timings(rendered=None),
            counts=CountRecord(timeouts=1),
        )
        for index in range(5)
    ]
    still_withheld = summarise([*below, *failures])[0]

    assert still_withheld.sample_count == P95_MINIMUM_COMPLETED + 4
    assert still_withheld.completed_count == P95_MINIMUM_COMPLETED - 1
    assert still_withheld.p95_ms is None
    assert still_withheld.p95_reason == SAMPLE_TOO_SMALL

    # The same failures beside twenty completed samples stay in the rate and leave the tail alone.
    with_failures = summarise([*at_threshold, *failures])[0]

    assert with_failures.sample_count == P95_MINIMUM_COMPLETED + 5
    assert with_failures.completed_count == P95_MINIMUM_COMPLETED
    assert with_failures.completion_rate() == 0.8
    assert with_failures.p95_ms == P95_MINIMUM_COMPLETED - 1

    with pytest.raises(ValueError, match="p95 needs"):
        ArmSummary(
            variant="baseline",
            transport="buffered",
            sample_count=5,
            completed_count=5,
            p50_ms=10,
            p95_ms=40,
            p95_reason=None,
        )


def test_pairing_uses_only_case_ids_present_in_both_arms() -> None:
    """Only a case completed in both arms is paired, and the raw pairs and their median survive."""
    arm_a = [
        _row(case_id="analysis-001", variant="baseline", timings=_timings(rendered=100)),
        _row(case_id="analysis-002", variant="baseline", timings=_timings(rendered=105)),
        _row(case_id="analysis-003", variant="baseline", timings=_timings(rendered=120)),
    ]
    arm_b = [
        # A repeated case pairs on its lowest sample index, so the comparison is like for like.
        _row(
            case_id="analysis-002",
            variant="streaming-diagnostic",
            transport="streaming",
            sample_index=0,
            timings=_timings(first_delta=8, rendered=80),
        ),
        _row(
            case_id="analysis-002",
            variant="streaming-diagnostic",
            transport="streaming",
            sample_index=1,
            timings=_timings(first_delta=2, rendered=20),
        ),
        # A case that failed in the second arm is not paired: it has no rendered latency.
        _row(
            case_id="analysis-003",
            variant="streaming-diagnostic",
            transport="streaming",
            outcome="failed",
            timings=_timings(rendered=None),
        ),
        # A case absent from the first arm contributes nothing either.
        _row(
            case_id="analysis-004",
            variant="streaming-diagnostic",
            transport="streaming",
            timings=_timings(first_delta=6, rendered=70),
        ),
    ]

    pairing = paired_delta(arm_a, arm_b)

    assert pairing.case_count == 1
    assert pairing.pairs == (
        PairedSample(case_id="analysis-002", arm_a_ms=105, arm_b_ms=80, delta_ms=-25),
    )
    assert pairing.p50_delta_ms == -25
    assert pairing.to_dict()["case_ids"] == ["analysis-002"]

    # Two paired cases report their raw pairs and the lower median, with no significance claim.
    two_case_b = [
        _row(
            case_id="analysis-001",
            variant="streaming-diagnostic",
            transport="streaming",
            timings=_timings(first_delta=4, rendered=90),
        ),
        _row(
            case_id="analysis-002",
            variant="streaming-diagnostic",
            transport="streaming",
            sample_index=0,
            timings=_timings(first_delta=8, rendered=80),
        ),
    ]
    both = paired_delta(arm_a, two_case_b)

    assert both.case_count == 2
    assert both.p50_delta_ms == -25
    assert [pair.case_id for pair in both.pairs] == ["analysis-001", "analysis-002"]
    assert set(both.to_dict()) == {"case_count", "case_ids", "p50_delta_ms", "pairs"}
    assert "p_value" not in json.dumps(both.to_dict(), sort_keys=True)

    # No overlap is an empty pairing, not a zero difference.
    empty = paired_delta(arm_a, [])
    assert empty.case_count == 0
    assert empty.p50_delta_ms is None

    with pytest.raises(ValueError, match="mixes several arms"):
        paired_delta(arm_a, [*arm_b, _row(case_id="analysis-005", variant="baseline")])


def test_the_report_document_is_canonical_sorted_and_deterministic() -> None:
    """Rows and keys sort deterministically, so two runs over the same rows serialise the same."""
    rows = [
        _row(case_id="analysis-003", timings=_timings(rendered=30)),
        _row(case_id="analysis-001", sample_index=1, timings=_timings(rendered=20)),
        _row(
            case_id="analysis-001",
            transport="streaming",
            sample_index=0,
            timings=_timings(first_delta=5, rendered=10),
        ),
        _row(case_id="analysis-002", variant="split", strategy="two_task"),
    ]

    first = report_document(rows)
    second = report_document(list(reversed(rows)))

    assert first == second
    assert json.dumps(first) == json.dumps(second)
    assert list(first) == ["document", "rows", "schema_version"]
    assert first["document"] == DOCUMENT
    assert first["schema_version"] == SCHEMA_VERSION

    serialised = cast(list[dict[str, object]], first["rows"])
    order = [
        (row["case_id"], row["variant"], row["sample_index"], row["transport"])
        for row in serialised
    ]
    assert order == sorted(order)
    for row in serialised:
        assert list(row) == sorted(row)
        assert set(row) == ROW_KEYS

    # A sample reported twice would make the order ambiguous and the arm's count wrong.
    with pytest.raises(ValueError, match="more than one row"):
        report_document([rows[0], replace(rows[0], notes="a repeated sample")])


def test_no_row_or_document_carries_prompt_source_url_or_reasoning_text() -> None:
    """The closed row has no slot for private material, and the note cannot smuggle any in."""
    noted = _row(notes="retry once after a 429")
    measured = _row(
        case_id="analysis-002",
        scripted=False,
        live_disposition="measured",
        unmeasured_reason=None,
        usage=UsageRecord(
            input_tokens=812,
            output_tokens=366,
            spend_micros=0,
            spend_known=True,
        ),
    )
    document = report_document([noted, measured])
    text = json.dumps(document, sort_keys=True)
    lowered = text.lower()

    for marker in (
        PROMPT_MARKER,
        SOURCE_MARKER,
        URL_MARKER,
        REASONING_MARKER,
        CREDENTIAL_MARKER,
        LEARNER_MARKER,
    ):
        assert marker not in text
        assert marker.lower() not in lowered

    rows = cast(list[dict[str, object]], document["rows"])
    assert set(rows[0]) == ROW_KEYS
    assert rows[0]["notes"] == "retry once after a 429"
    assert "retry once after a 429" in text

    with pytest.raises(ValueError, match="case_id"):
        replace(noted, case_id=PROMPT_MARKER)
    with pytest.raises(ValueError, match="variant"):
        replace(noted, variant=f"baseline {SOURCE_MARKER}")
    with pytest.raises(ValueError, match="URL or a credential"):
        replace(noted, notes=URL_MARKER)
    with pytest.raises(ValueError, match="URL or a credential"):
        replace(noted, notes=f"Bearer {CREDENTIAL_MARKER}")
    with pytest.raises(ValueError, match="one printable line"):
        replace(noted, notes=f"first line\n{REASONING_MARKER}")
    with pytest.raises(ValueError, match="at most"):
        replace(noted, notes="x" * (NOTES_MAX_LENGTH + 1))


def test_a_scripted_row_can_never_be_reported_as_a_live_measurement() -> None:
    """A scripted row is always unmeasured, and an unmeasured row states one closed reason."""
    with pytest.raises(ValueError, match="scripted row"):
        _row(scripted=True, live_disposition="measured", unmeasured_reason=None)

    scripted = _row()
    measured = _row(
        case_id="analysis-002",
        scripted=False,
        live_disposition="measured",
        unmeasured_reason=None,
    )
    rows = _document_rows([scripted, measured])

    assert (rows[0]["scripted"], rows[0]["live_disposition"]) == (True, "unmeasured")
    assert rows[0]["unmeasured_reason"] == "scripted_replay"
    assert (rows[1]["scripted"], rows[1]["live_disposition"]) == (False, "measured")
    assert rows[1]["unmeasured_reason"] is None

    with pytest.raises(ValueError, match="states a reason"):
        _row(scripted=False, live_disposition="unmeasured", unmeasured_reason=None)
    with pytest.raises(ValueError, match="closed reason code"):
        _row(unmeasured_reason="made_up_reason")
    with pytest.raises(ValueError, match="measured row"):
        _row(
            scripted=False,
            live_disposition="measured",
            unmeasured_reason="scripted_replay",
        )
    with pytest.raises(ValueError, match="live_disposition"):
        _row(live_disposition=cast(LiveDisposition, "assumed"))


def test_an_unknown_phase_double_start_or_non_monotonic_clock_is_refused() -> None:
    """A wrong phase, a repeated start and a backwards clock are defects, not figures to report."""
    clock = FakeClock()
    timer = PhaseTimer(clock)

    with pytest.raises(ValueError, match="unknown phase"):
        timer.start(cast(Phase, "click_to_everything"))

    timer.start("click_to_pending")
    with pytest.raises(ValueError, match="already running"):
        timer.start("click_to_pending")
    with pytest.raises(ValueError, match="never started"):
        timer.stop("commit")

    clock.wind_back(5)
    with pytest.raises(ValueError, match="monotonic"):
        timer.stop("click_to_pending")

    # A clock that goes backwards between two phases is refused as well, not only within one phase.
    between_clock = FakeClock()
    between = PhaseTimer(between_clock)
    between.start("click_to_pending")
    between_clock.advance(10)
    between.stop("click_to_pending")
    between_clock.wind_back(1)
    with pytest.raises(ValueError, match="monotonic"):
        between.start("click_to_ack")

    # A phase can only be recorded once, so its duration is never summed twice.
    once = PhaseTimer(FakeClock())
    once.start("click_to_pending")
    once.stop("click_to_pending")
    with pytest.raises(ValueError, match="already recorded"):
        once.start("click_to_pending")
    with pytest.raises(ValueError, match="never started"):
        once.stop("click_to_pending")

    with pytest.raises(ValueError, match="negative"):
        TimingRecord(click_to_rendered=-1)
    with pytest.raises(ValueError, match="negative"):
        CountRecord(retries=-1)

    base = _row()
    with pytest.raises(ValueError, match="sample_index"):
        replace(base, sample_index=-1)
    with pytest.raises(ValueError, match="case_version"):
        replace(base, case_version=0)
