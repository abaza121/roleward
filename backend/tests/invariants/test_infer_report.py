"""INF-C02 invariants: the offline inference report, its clock and its redaction discipline.

This module proves the contract C03–C07 and the E lane's benchmarks build on, without a provider, a
network, a database or a sleep. Every clock is a `FakeClock` the test advances, so the same sequence
of start and stop calls always produces the same record and the suite runs at full speed.

What these tests prove, and why each one matters:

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
* **A comparison is scored, not claimed.** A live variant of the same transport and temperature is
  eligible only when it completed the same share of its attempts, raised no quality counter, spent
  no more per completion than the declared cap and lowered the paired median; every other
  comparison carries the closed reasons it failed and a scripted gain stays ineligible.
* **The baseline is stated.** The requirement names the 20 completed samples and 20 paired cases
  per arm, the one-transport and separate cold/warmed rules, the live spend evidence, the five
  quality counters and the optional cap in one printable sentence.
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
    COUNT_KEYS,
    DOCUMENT,
    NANOSECONDS_PER_MILLISECOND,
    NOTES_MAX_LENGTH,
    P95_MINIMUM_COMPLETED,
    PHASES,
    QUALITY_COUNTERS,
    SAMPLE_TOO_SMALL,
    SCHEMA_VERSION,
    ArmSummary,
    CountRecord,
    LiveDisposition,
    Outcome,
    PairedSample,
    Phase,
    PhaseTimer,
    PromotionReason,
    ReportRow,
    Strategy,
    TimingRecord,
    Transport,
    UsageRecord,
    arm_facts,
    assess_promotion,
    paired_delta,
    promotion_baseline,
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


#: Spend one case records, so an arm's summed spend is an exact multiple of its sample count.
CASE_SPEND_MICROS: Final[int] = 20


def _usage(*, spend_micros: int = CASE_SPEND_MICROS) -> UsageRecord:
    """Build one usage record whose spend the provider reported.

    Args:
        spend_micros: Recorded spend of the case in integer micro-USD.

    Returns:
        A usage record with token counts and a known spend.
    """
    return UsageRecord(
        input_tokens=900,
        output_tokens=120,
        spend_micros=spend_micros,
        spend_known=True,
    )


def _unreported_usage() -> UsageRecord:
    """Build one usage record whose spend the provider never reported.

    Returns:
        A usage record with token counts and an unknown spend.
    """
    return UsageRecord(input_tokens=900, output_tokens=120)


def _arm(
    *,
    variant: str = "baseline",
    transport: Transport = "buffered",
    completed: int = P95_MINIMUM_COMPLETED,
    failed: int = 0,
    rendered: int = 100,
    spend_micros: int = CASE_SPEND_MICROS,
    spend_known: bool = True,
) -> list[ReportRow]:
    """Build one arm: completed cases with a fixed latency and optional extra failed attempts.

    Args:
        variant: Variant label of the arm.
        transport: Transport every row of the arm was produced over.
        completed: How many cases completed, each with sample index zero.
        failed: Extra failed attempts of the same cases, at later sample indices, so they stay in
            the arm's denominator without inventing a case.
        rendered: `click_to_rendered` of every completed case in milliseconds.
        spend_micros: Recorded spend of every attempt in integer micro-USD.
        spend_known: Whether the arm reports its spend at all.

    Returns:
        The arm's rows, ordered by case and sample index. Every quality counter starts at zero so a
        test adds exactly the failure it is about.
    """
    case_ids = [f"analysis-{index + 1:03d}" for index in range(completed)]
    usage = _usage(spend_micros=spend_micros) if spend_known else _unreported_usage()
    first_delta = 8 if transport == "streaming" else None
    rows = [
        _row(
            case_id=case_id,
            variant=variant,
            transport=transport,
            sample_index=0,
            timings=_timings(first_delta=first_delta, rendered=rendered),
            usage=usage,
        )
        for case_id in case_ids
    ]
    for index in range(failed):
        rows.append(
            _row(
                case_id=case_ids[index % len(case_ids)],
                variant=variant,
                transport=transport,
                sample_index=index + 1,
                outcome="failed",
                timings=_timings(rendered=None),
                usage=usage,
            )
        )
    return rows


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


def test_a_faster_variant_with_worse_quality_is_ineligible() -> None:
    """One extra schema failure blocks a variant that is faster on every paired case."""
    baseline = _arm()
    variant = _arm(variant="repaired", rendered=60)
    passed = assess_promotion(baseline, variant, live=True, budget_evidence=True, cold=True)

    assert passed.reasons == ()
    assert passed.eligible is True

    worse = [replace(variant[0], counts=CountRecord(schema_failures=1)), *variant[1:]]
    blocked = assess_promotion(baseline, worse, live=True, budget_evidence=True, cold=True)

    assert blocked.eligible is False
    assert blocked.reasons == (PromotionReason.QUALITY_REGRESSION,)
    # The counter is disclosed per arm and per name, not only as a total a reader must trust.
    assert blocked.baseline.quality_failures == 0
    assert blocked.variant.quality_failures == 1
    assert blocked.variant.failure_counts["schema_failures"] == 1
    assert blocked.baseline.failure_counts["schema_failures"] == 0
    assert tuple(sorted(blocked.variant.failure_counts)) == COUNT_KEYS
    # The gain itself is real and reported: only the quality gate blocks promotion.
    assert blocked.paired.p50_delta_ms == -40


def test_a_faster_variant_with_a_lower_complete_rate_is_ineligible() -> None:
    """A failed attempt stays in the denominator, so dropping it cannot lift the variant's rate."""
    blocked = assess_promotion(
        _arm(),
        _arm(variant="split", rendered=60, failed=1),
        live=True,
        budget_evidence=True,
        cold=True,
    )

    assert blocked.reasons == (PromotionReason.LOWER_COMPLETE_RATE,)
    assert blocked.baseline.summary.completion_rate() == 1.0
    assert (blocked.variant.summary.sample_count, blocked.variant.summary.completed_count) == (
        21,
        20,
    )
    assert blocked.variant.summary.completion_rate() == pytest.approx(20 / 21)
    assert blocked.variant.summary.to_dict()["completion_rate"] == round(20 / 21, 4)
    # The failure is still a row of the arm: no row was dropped to reach the sample floor.
    assert blocked.variant.summary.sample_count - blocked.variant.summary.completed_count == 1
    assert blocked.paired.case_count == 20


def test_a_faster_variant_without_budget_evidence_is_ineligible() -> None:
    """An undeclared budget and an unreported spend each block the comparison."""
    baseline = _arm()
    variant = _arm(variant="cached", rendered=60)

    undeclared = assess_promotion(baseline, variant, live=True, budget_evidence=False, cold=True)

    assert undeclared.reasons == (PromotionReason.MISSING_BUDGET_EVIDENCE,)
    assert undeclared.variant.spend_known is True
    assert undeclared.variant.spend_micros == P95_MINIMUM_COMPLETED * CASE_SPEND_MICROS

    unreported = assess_promotion(
        baseline,
        _arm(variant="cached", rendered=60, spend_known=False),
        live=True,
        budget_evidence=True,
        cold=True,
    )

    assert unreported.reasons == (PromotionReason.MISSING_BUDGET_EVIDENCE,)
    assert unreported.variant.spend_known is False
    assert unreported.variant.spend_micros is None
    assert unreported.baseline.spend_known is True


def test_a_faster_variant_below_the_tail_sample_floor_is_ineligible() -> None:
    """Nineteen completed samples and nineteen paired cases fail both floors, which are reported."""
    baseline = _arm()
    variant = _arm(variant="one_short", completed=P95_MINIMUM_COMPLETED - 1, rendered=60)

    blocked = assess_promotion(baseline, variant, live=True, budget_evidence=True, cold=True)

    assert blocked.reasons == (
        PromotionReason.FEWER_COMPLETED_SAMPLES,
        PromotionReason.TOO_FEW_TAIL_SAMPLES,
    )
    assert blocked.required_completed_samples == P95_MINIMUM_COMPLETED
    assert blocked.required_completed_samples == 20
    assert blocked.baseline.summary.completed_count == 20
    assert blocked.variant.summary.completed_count == 19
    assert blocked.paired.case_count == 19
    # The short arm still reports its median: only the tail is withheld, never the whole figure.
    assert blocked.variant.summary.p50_ms == 60
    assert blocked.variant.summary.p95_ms is None
    assert blocked.variant.summary.p95_reason == SAMPLE_TOO_SMALL


def test_a_comparison_across_transports_or_temperatures_is_disclosed_and_ineligible() -> None:
    """A buffered baseline and a diagnostic arm, or a cold and warmed arm, are not one baseline."""
    baseline = _arm()
    streaming = _arm(variant="streaming-diagnostic", transport="streaming", rendered=60)

    across_transports = assess_promotion(
        baseline, streaming, live=True, budget_evidence=True, cold=True
    )

    assert across_transports.reasons == (PromotionReason.MIXED_TRANSPORT,)
    baseline_facts = across_transports.baseline.to_dict()
    variant_facts = across_transports.variant.to_dict()
    assert baseline_facts["transport"] == "buffered"
    assert variant_facts["transport"] == "streaming"
    assert baseline_facts["cold"] is True
    assert variant_facts["cold"] is True
    # Both sample counts, both completion rates, both spends and both counter maps are disclosed.
    assert baseline_facts["sample_count"] == 20
    assert variant_facts["sample_count"] == 20
    assert baseline_facts["completion_rate"] == 1.0
    assert variant_facts["completion_rate"] == 1.0
    assert baseline_facts["spend_micros"] == P95_MINIMUM_COMPLETED * CASE_SPEND_MICROS
    assert variant_facts["spend_micros"] == P95_MINIMUM_COMPLETED * CASE_SPEND_MICROS
    assert baseline_facts["counts"] == {key: 0 for key in COUNT_KEYS}
    assert variant_facts["counts"] == {key: 0 for key in COUNT_KEYS}

    across_temperatures = assess_promotion(
        baseline,
        _arm(variant="warmed", rendered=60),
        live=True,
        budget_evidence=True,
        cold=False,
        variant_cold=True,
    )

    assert across_temperatures.reasons == (PromotionReason.MIXED_TEMPERATURE,)
    assert across_temperatures.baseline.cold is False
    assert across_temperatures.variant.cold is True
    assert across_temperatures.variant.to_dict()["cold"] is True

    # One arm per side: a sequence that mixes arms is refused, exactly as pairing refuses it.
    with pytest.raises(ValueError, match="arm_variant mixes several arms"):
        assess_promotion(
            baseline, [*baseline, *streaming], live=True, budget_evidence=True, cold=True
        )
    with pytest.raises(ValueError, match="arm mixes several arms"):
        arm_facts([*baseline, *streaming], cold=True)
    with pytest.raises(ValueError, match="at least one row"):
        arm_facts([], cold=True)


def test_a_scripted_gain_is_never_eligible() -> None:
    """Every other gate passes and the replay is still ineligible, because no figure is measured."""
    scripted = assess_promotion(
        _arm(), _arm(variant="streamed", rendered=50), live=False, budget_evidence=True, cold=True
    )

    assert scripted.reasons == (PromotionReason.SCRIPTED_ONLY,)
    assert scripted.eligible is False
    assert scripted.compact_eligible is False
    # The gates it would have passed are all visibly passed, so only the mode blocks it.
    assert scripted.paired.case_count == 20
    assert scripted.paired.p50_delta_ms == -50
    assert scripted.variant.quality_failures == 0
    assert scripted.variant.spend_known is True
    assert scripted.baseline.summary.transport == scripted.variant.summary.transport


def test_a_live_same_transport_variant_with_no_regression_is_eligible() -> None:
    """Twenty paired live samples, a lower median and no other regression is eligible."""
    eligible = assess_promotion(
        _arm(),
        _arm(variant="streamlined", rendered=70),
        live=True,
        budget_evidence=True,
        cold=True,
        cost_cap_micros_per_completion=CASE_SPEND_MICROS,
    )

    assert eligible.reasons == ()
    assert eligible.eligible is True
    assert eligible.paired.case_count == 20
    assert eligible.paired.p50_delta_ms == -30
    assert all(pair.delta_ms == -30 for pair in eligible.paired.pairs)
    assert eligible.baseline.cold is True and eligible.variant.cold is True
    assert eligible.baseline.spend_known is True and eligible.variant.spend_known is True
    assert eligible.cost_cap_micros_per_completion == CASE_SPEND_MICROS
    assert eligible.required_completed_samples == P95_MINIMUM_COMPLETED

    # An equal median is not a gain, so the same comparison at equal speed is ineligible.
    even = assess_promotion(
        _arm(), _arm(variant="even", rendered=100), live=True, budget_evidence=True, cold=True
    )

    assert even.reasons == (PromotionReason.NO_LATENCY_GAIN,)
    assert even.eligible is False
    assert even.paired.p50_delta_ms == 0


def test_the_assessment_reports_cost_timeouts_rate_limits_and_raw_pairs() -> None:
    """Timeout and 429 counts, spend per completion and the raw pairs stay inspectable."""
    baseline = _arm()
    baseline[0] = replace(baseline[0], counts=CountRecord(timeouts=2, rate_limited=1))
    variant = _arm(variant="pricier", rendered=70, spend_micros=CASE_SPEND_MICROS * 2)

    assessment = assess_promotion(
        baseline,
        variant,
        live=True,
        budget_evidence=True,
        cold=True,
        cost_cap_micros_per_completion=CASE_SPEND_MICROS,
    )

    assert assessment.reasons == (PromotionReason.COST_CAP_EXCEEDED,)
    assert assessment.baseline.timeouts == 2
    assert assessment.baseline.rate_limited == 1
    assert assessment.baseline.failure_counts["retries"] == 0
    assert assessment.variant.timeouts == 0
    assert assessment.variant.rate_limited == 0
    assert assessment.baseline.spend_micros == P95_MINIMUM_COMPLETED * CASE_SPEND_MICROS
    assert assessment.variant.spend_micros == P95_MINIMUM_COMPLETED * CASE_SPEND_MICROS * 2
    # Spend per completed result is the figure the cap gates, and both raw operands are disclosed.
    assert assessment.variant.summary.completed_count == 20
    assert assessment.variant.spend_micros is not None
    cap = assessment.cost_cap_micros_per_completion
    assert cap == CASE_SPEND_MICROS
    assert assessment.variant.spend_micros > cap * 20
    baseline_counts = cast(dict[str, int], assessment.baseline.to_dict()["counts"])
    assert baseline_counts["timeouts"] == 2
    assert baseline_counts["rate_limited"] == 1
    assert assessment.baseline.to_dict()["p95_ms"] == 100
    assert assessment.baseline.to_dict()["cold"] is True
    assert assessment.variant.to_dict()["cold"] is True
    assert assessment.paired.p50_delta_ms == -30
    assert len(assessment.paired.pairs) == 20
    assert assessment.paired.pairs[0] == PairedSample(
        case_id="analysis-001", arm_a_ms=100, arm_b_ms=70, delta_ms=-30
    )


def test_the_baseline_requirement_states_the_samples_transport_and_cost_needed() -> None:
    """The requirement names the floors, the rules, the counters and the cap in one sentence."""
    requirement = promotion_baseline(6, cost_cap_micros_per_completion=25)

    assert requirement.completed_samples_per_arm == P95_MINIMUM_COMPLETED == 20
    assert requirement.paired_cases == P95_MINIMUM_COMPLETED
    assert requirement.cold_and_warm_separate is True
    assert requirement.same_transport is True
    assert requirement.live_spend_evidence is True
    assert requirement.quality_counters == QUALITY_COUNTERS
    assert len(requirement.quality_counters) == 5
    assert requirement.cost_cap_micros_per_completion == 25

    statement = requirement.statement
    assert "at least 20 live completed samples" in statement
    assert "20 paired cases per arm" in statement
    assert "6 labelled cases" in statement
    assert "one transport per comparison" in statement
    assert "cold and warmed runs reported separately" in statement
    assert "recorded spend" in statement
    assert "25 micro-USD per completion" in statement
    for counter in ("citation", "coverage", "schema", "skill", "span"):
        assert counter in statement
    # One printable sentence of plain text: no URL, no credential shape, no second line.
    assert statement.endswith(".")
    assert statement.count(".") == 1
    assert "\n" not in statement
    assert "://" not in statement
    assert "bearer" not in statement.lower()
    assert len(statement) <= 400

    rendered = json.dumps(requirement.to_dict(), sort_keys=True)
    assert URL_MARKER not in rendered
    assert list(requirement.to_dict()) == sorted(requirement.to_dict())

    # No declared cap states no cap, rather than inventing a figure.
    uncapped = promotion_baseline(6)
    assert uncapped.cost_cap_micros_per_completion is None
    assert "micro-USD" not in uncapped.statement

    with pytest.raises(ValueError, match="at least one labelled case"):
        promotion_baseline(0)
    with pytest.raises(ValueError, match="negative"):
        promotion_baseline(6, cost_cap_micros_per_completion=-1)
    with pytest.raises(ValueError, match="URL or a credential"):
        replace(requirement, statement=f"see {URL_MARKER} for the baseline")
    with pytest.raises(ValueError, match="one printable line"):
        replace(requirement, statement="first line\nsecond line")
    with pytest.raises(ValueError, match="exactly"):
        replace(requirement, quality_counters=("schema_failures",))


def test_the_compact_experiment_is_eligible_only_behind_an_eligible_clean_comparison() -> None:
    """The optional compact proposal is report-eligible only behind a clean eligible comparison."""
    baseline = _arm()
    compact = _arm(variant="compact-proposal", rendered=70)

    eligible = assess_promotion(
        baseline,
        compact,
        live=True,
        budget_evidence=True,
        cold=True,
        compact_experiment=True,
    )

    assert eligible.eligible is True
    assert eligible.compact_eligible is True

    # An ordinary comparison is not the compact experiment, however clean and eligible it is.
    ordinary = assess_promotion(baseline, compact, live=True, budget_evidence=True, cold=True)
    assert ordinary.eligible is True
    assert ordinary.compact_eligible is False

    # A scripted size proxy never becomes report-eligible, whatever label it carries.
    scripted = assess_promotion(
        baseline,
        compact,
        live=False,
        budget_evidence=True,
        cold=True,
        compact_experiment=True,
    )
    assert (scripted.eligible, scripted.compact_eligible) == (False, False)

    # One quality failure anywhere keeps the compact experiment report-ineligible.
    repaired = [replace(compact[0], counts=CountRecord(coverage_failures=1)), *compact[1:]]
    blocked = assess_promotion(
        baseline,
        repaired,
        live=True,
        budget_evidence=True,
        cold=True,
        compact_experiment=True,
    )
    assert blocked.reasons == (PromotionReason.QUALITY_REGRESSION,)
    assert blocked.compact_eligible is False

    # A clean baseline is not enough on its own: the variant's own counters must be zero too.
    dirty_baseline = [replace(baseline[0], counts=CountRecord(span_failures=1)), *baseline[1:]]
    matched = assess_promotion(
        dirty_baseline,
        [replace(compact[0], counts=CountRecord(span_failures=1)), *compact[1:]],
        live=True,
        budget_evidence=True,
        cold=True,
        compact_experiment=True,
    )
    assert matched.eligible is True
    assert matched.compact_eligible is False
