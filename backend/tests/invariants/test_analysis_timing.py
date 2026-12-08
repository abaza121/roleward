"""UX-05 invariants: the offline timing calibration that may one day drive an estimate.

One question is under test: from comparable, already-recorded wall times, may the interface show an
expected duration — and only when the held-out evidence supports it? Every test here is offline and
synthetic. No test opens a socket, reads a clock, touches a database or names a learner, and the
observations are built from a fixed base instant, so two runs produce the same figures.

What the tests pin, and why each clause matters:

* **Only an identical fingerprint shares a group.** One changed model, prompt version, policy,
  output schema, execution mode, operation kind or review strategy is a different group, so a
  duration measured under one set of pins can never widen another group's estimate.
* **The split is chronological and independent of input order.** Rotating or reversing the caller's
  sequence changes nothing: the newest samples are held out, the older ones are training, and the
  estimate is their median.
* **Small cohorts publish nothing.** Twenty-nine observations leave nineteen training samples, so
  the group is rejected rather than estimated; a group smaller than the held-out minimum has no
  held-out set at all.
* **Unfinished and malformed records are counted, never used.** An operation that never reached a
  verified result and a record that contradicts itself are both visible in the accounting, and
  neither moves the estimate by a second.
* **Noisy groups are rejected, on both gates.** A group whose held-out error exceeds 35% of the
  estimate is rejected, and so is a group that usually finishes later than the estimate publishes; a
  group exactly at the error bound still publishes, because the bound is a promise.
* **The estimate is metadata.** A rejected group answers `None` from `published_estimate`, and the
  module imports no transport, store, provider or application state, so it cannot reach a stage, a
  dispatch, an ordering or a completion.
* **One synthetic receipt.** The aggregate-only note in `docs/evidence/ux/timing-calibration.md` is
  parsed and compared with the figures this module computes over the same synthetic observations, so
  the published evidence cannot drift from the code that produced it.
"""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.api import analysis_timing
from roleward.api.analysis_timing import (
    CANDIDATE_THRESHOLDS,
    MAXIMUM_LATE_SHARE,
    MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO,
    MINIMUM_HELD_OUT_SAMPLES,
    MINIMUM_TRAINING_SAMPLES,
    CandidateThresholds,
    DuplicateObservationError,
    ExecutionMode,
    InvalidThresholdsError,
    MalformedCount,
    MalformedReason,
    PromptPins,
    RejectionReason,
    SelectionBias,
    ThresholdStatus,
    TimingCalibrationReport,
    TimingFingerprint,
    TimingObservation,
    TimingOperationKind,
    calibrate_timing,
    published_estimate,
    receipt_document,
)
from roleward.engine.runtime.analysis_split import Strategy

#: Fixed base instant every synthetic observation is dated from, so no test reads a clock.
BASE_INSTANT: Final[datetime] = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)

#: The review group most fixtures use: a queued review whose children ran two-way.
REVIEW_FINGERPRINT: Final[TimingFingerprint] = TimingFingerprint(
    kind=TimingOperationKind.REVIEW,
    execution_mode=ExecutionMode.QUEUED,
    model="synthetic/model-alpha",
    pins=PromptPins(
        policy_version="synthetic/review-policy/v1",
        prompt_versions=(
            "synthetic/advert-extraction/v1",
            "synthetic/candidate-extraction/v1",
            "synthetic/gap-classification/v1",
        ),
        output_schema_version=1,
    ),
    review_strategy=Strategy.TWO_WAY,
)

#: A job group that differs from the review only in what a job honestly is.
JOB_FINGERPRINT: Final[TimingFingerprint] = TimingFingerprint(
    kind=TimingOperationKind.JOB,
    execution_mode=ExecutionMode.QUEUED,
    model="synthetic/model-alpha",
    pins=PromptPins(
        policy_version="synthetic/job-policy/v1",
        prompt_versions=("synthetic/advert-extraction/v1",),
        output_schema_version=1,
    ),
    review_strategy=None,
)

#: Twenty training durations in seconds, a minute apart, whose median is 790 seconds.
CALM_TRAINING: Final[tuple[float, ...]] = tuple(
    600.0 + 20.0 * step for step in range(MINIMUM_TRAINING_SAMPLES)
)

#: Ten newer durations around that median: median absolute error 25 s (3.2%) and late share 0.6.
CALM_HELD_OUT: Final[tuple[float, ...]] = (
    760.0,
    770.0,
    780.0,
    790.0,
    800.0,
    810.0,
    820.0,
    830.0,
    840.0,
    850.0,
)

#: Twenty training durations whose median is 490 s but whose spread is wide.
NOISY_TRAINING: Final[tuple[float, ...]] = (
    60.0,
    900.0,
    120.0,
    840.0,
    180.0,
    780.0,
    240.0,
    720.0,
    300.0,
    660.0,
    360.0,
    600.0,
    420.0,
    540.0,
    480.0,
    520.0,
    500.0,
    440.0,
    560.0,
    400.0,
)

#: Ten newer durations far from that median: median absolute error 390 s (79.6%) at late share 0.5.
NOISY_HELD_OUT: Final[tuple[float, ...]] = (
    90.0,
    950.0,
    110.0,
    930.0,
    130.0,
    910.0,
    150.0,
    890.0,
    170.0,
    870.0,
)

#: Training durations whose median is exactly 100 s, for the boundary case.
EXACT_TRAINING: Final[tuple[float, ...]] = tuple(100.0 for _ in range(MINIMUM_TRAINING_SAMPLES))

#: Held-out durations whose median absolute error is exactly 35 s, i.e. exactly the error bound.
EXACT_BOUND_HELD_OUT: Final[tuple[float, ...]] = (
    65.0,
    65.0,
    65.0,
    65.0,
    65.0,
    135.0,
    135.0,
    135.0,
    135.0,
    135.0,
)

#: Seven of ten held-out observations slower than the estimate, at a small absolute error.
LATE_HELD_OUT: Final[tuple[float, ...]] = (
    110.0,
    110.0,
    110.0,
    110.0,
    110.0,
    110.0,
    110.0,
    100.0,
    100.0,
    100.0,
)

#: Path of the aggregate-only evidence note this suite keeps honest.
RECEIPT_PATH: Final[Path] = (
    Path(__file__).resolve().parents[3] / "docs" / "evidence" / "ux" / "timing-calibration.md"
)

#: The keys a receipt document states, so the note cannot quietly publish something else.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "experimental", "split", "thresholds", "observations", "groups", "selection_bias"}
)


def observation(
    observation_id: str,
    admitted_offset: float,
    duration_seconds: float | None,
    fingerprint: TimingFingerprint = REVIEW_FINGERPRINT,
) -> TimingObservation:
    """Build one synthetic observation from an admission offset and a measured duration.

    Args:
        observation_id: Stable identifier, unique within one test's records.
        admitted_offset: Seconds after `BASE_INSTANT` at which the operation was admitted.
        duration_seconds: Wall time to a verified result, or `None` while the operation is
            unfinished.
        fingerprint: Exact group the observation belongs to.

    Returns:
        The observation, with its result instant derived from the two offsets.
    """
    admitted = BASE_INSTANT + timedelta(seconds=admitted_offset)
    available = None if duration_seconds is None else admitted + timedelta(seconds=duration_seconds)
    return TimingObservation(
        observation_id=observation_id,
        fingerprint=fingerprint,
        admitted_at=admitted,
        result_available_at=available,
    )


def cohort(
    prefix: str,
    durations: Sequence[float | None],
    fingerprint: TimingFingerprint = REVIEW_FINGERPRINT,
    start_seconds: float = 0.0,
) -> tuple[TimingObservation, ...]:
    """Build one chronological cohort: one observation per duration, a minute apart.

    Args:
        prefix: Identifier prefix; `prefix-index` keeps every key in a test unique.
        durations: Durations in admission order, `None` for an unfinished observation.
        fingerprint: Exact group every observation belongs to.
        start_seconds: Offset of the first admission, so two cohorts can be sequenced in time.

    Returns:
        The observations, oldest first.
    """
    return tuple(
        observation(
            f"{prefix}-{index:02d}",
            start_seconds + 60.0 * index,
            duration,
            fingerprint,
        )
        for index, duration in enumerate(durations)
    )


def calm_records() -> tuple[TimingObservation, ...]:
    """Build the calm review group's records, oldest first.

    Returns:
        `CALM_TRAINING` followed by the newer `CALM_HELD_OUT`, all in `REVIEW_FINGERPRINT`.
    """
    return cohort("calm", (*CALM_TRAINING, *CALM_HELD_OUT))


def noisy_records() -> tuple[TimingObservation, ...]:
    """Build the noisy job group's records, oldest first.

    Returns:
        `NOISY_TRAINING` followed by the newer `NOISY_HELD_OUT`, all in `JOB_FINGERPRINT`.
    """
    return cohort("noisy", (*NOISY_TRAINING, *NOISY_HELD_OUT), JOB_FINGERPRINT)


def rotations(records: Sequence[TimingObservation]) -> Iterator[tuple[TimingObservation, ...]]:
    """Yield the same records in several different input orders.

    Args:
        records: Records of one test, in their natural order.

    Yields:
        Rotations of the sequence and its reverse, which preserve the values and nothing else, so a
        report that changed with input order would fail.
    """
    for shift in range(len(records)):
        yield (*records[shift:], *records[:shift])
    yield tuple(reversed(records))


def malformed_observations() -> tuple[tuple[str, TimingObservation, MalformedReason], ...]:
    """Build one synthetic record per malformed rule, each breaking exactly one rule.

    Returns:
        Name, record and the reason the calibration must count it under, in declaration order.
    """
    blank_model = TimingFingerprint(
        kind=TimingOperationKind.REVIEW,
        execution_mode=ExecutionMode.QUEUED,
        model=" ",
        pins=REVIEW_FINGERPRINT.pins,
        review_strategy=Strategy.TWO_WAY,
    )
    strategy_mismatch = TimingFingerprint(
        kind=TimingOperationKind.REVIEW,
        execution_mode=ExecutionMode.QUEUED,
        model=REVIEW_FINGERPRINT.model,
        pins=REVIEW_FINGERPRINT.pins,
        review_strategy=None,
    )
    return (
        ("blank-key", observation(" ", 30_000.0, 700.0), MalformedReason.BLANK_KEY),
        (
            "incomplete-fingerprint",
            observation("malformed-blank-model", 30_060.0, 700.0, blank_model),
            MalformedReason.INCOMPLETE_FINGERPRINT,
        ),
        (
            "strategy-mismatch",
            observation("malformed-strategy", 30_120.0, 700.0, strategy_mismatch),
            MalformedReason.STRATEGY_MISMATCH,
        ),
        (
            "naive-timestamp",
            TimingObservation(
                observation_id="malformed-naive",
                fingerprint=REVIEW_FINGERPRINT,
                admitted_at=datetime(2026, 12, 1, 9, 0),
                result_available_at=datetime(2026, 12, 1, 9, 12),
            ),
            MalformedReason.NAIVE_TIMESTAMP,
        ),
        (
            "non-positive-duration",
            observation("malformed-backwards", 30_180.0, -30.0),
            MalformedReason.NON_POSITIVE_DURATION,
        ),
    )


def group_of(
    report: TimingCalibrationReport, fingerprint: TimingFingerprint
) -> analysis_timing.TimingEstimateGroup:
    """Return the report's group for one fingerprint.

    Args:
        report: Report a calibration produced.
        fingerprint: Exact group asked for.

    Returns:
        The matching group entry.

    Raises:
        AssertionError: If the report holds no group for that fingerprint.
    """
    for group in report.groups:
        if group.fingerprint == fingerprint:
            return group
    raise AssertionError(f"no group reported for {fingerprint!r}")


def synthetic_receipt_report() -> TimingCalibrationReport:
    """Calibrate the fixed synthetic set the evidence note publishes.

    The set holds one published group (the calm review), one rejected group (the noisy job), two
    unfinished observations in each group and one malformed record per rule, so the note shows both
    gates beside the full accounting.

    Returns:
        The report the receipt document is rendered from.
    """
    unfinished = (
        observation("unfinished-job-a", 30_000.0, None, JOB_FINGERPRINT),
        observation("unfinished-job-b", 30_060.0, None, JOB_FINGERPRINT),
        observation("unfinished-review-a", 30_000.0, None),
        observation("unfinished-review-b", 30_060.0, None),
    )
    malformed = tuple(record for _, record, _ in malformed_observations())
    return calibrate_timing((*noisy_records(), *calm_records(), *unfinished, *malformed))


def receipt_json() -> str:
    """Render the receipt block the evidence note carries.

    This is the regeneration payload, not production code: the note quotes its output and the
    receipt test compares the two documents.

    Returns:
        The receipt document as indented JSON.
    """
    return json.dumps(receipt_document(synthetic_receipt_report()), indent=2)


def receipt_block(text: str) -> str:
    """Extract the single fenced JSON block an evidence note carries.

    Args:
        text: Whole Markdown note.

    Returns:
        The JSON body between the fences.

    Raises:
        AssertionError: If the note carries no block or more than one.
    """
    blocks = re.findall(r"```json\n(.*?)```", text, flags=re.DOTALL)
    assert len(blocks) == 1
    return blocks[0]


def test_calibrate_timing_publishes_a_group_whose_held_out_error_is_within_the_bound() -> None:
    """A calm thirty-observation group publishes its training median as the expected duration."""
    report = calibrate_timing(calm_records())

    assert len(report.groups) == 1
    group = report.groups[0]
    assert group.fingerprint == REVIEW_FINGERPRINT
    assert (group.training_count, group.held_out_count) == (20, 10)
    assert group.expected_seconds == pytest.approx(790.0)
    assert group.held_out_median_absolute_error_seconds == pytest.approx(25.0)
    assert group.held_out_median_absolute_error_ratio == pytest.approx(25.0 / 790.0)
    assert group.late_share == pytest.approx(0.6)
    assert group.published is True
    assert group.rejection is None
    assert published_estimate(report, REVIEW_FINGERPRINT) == pytest.approx(790.0)


def test_the_split_and_the_figures_ignore_the_order_the_records_arrive_in() -> None:
    """Rotating or reversing the same records changes nothing about the split or the estimate."""
    records = calm_records()
    expected = calibrate_timing(records)

    for shuffled in rotations(records):
        assert calibrate_timing(shuffled) == expected


def test_the_newest_samples_are_held_out_even_when_they_are_handed_over_first() -> None:
    """The split follows admission time, not sequence position: the newest ten are held out."""
    records = calm_records()
    # The held-out records are presented first, so a split that trusted input order would train on
    # them instead and compute a different median from a different sample.
    newest_first = (*records[len(CALM_TRAINING) :], *records[: len(CALM_TRAINING)])

    report = calibrate_timing(newest_first)

    group = report.groups[0]
    assert (group.training_count, group.held_out_count) == (20, 10)
    assert group.expected_seconds == pytest.approx(790.0)
    assert group.late_share == pytest.approx(0.6)


def test_a_cohort_of_twenty_nine_has_too_few_training_samples_to_publish() -> None:
    """One observation short of the sample minimum rejects the group instead of estimating it."""
    report = calibrate_timing(cohort("short", (*CALM_TRAINING, *CALM_HELD_OUT[:9])))

    group = report.groups[0]
    assert (group.training_count, group.held_out_count) == (19, 10)
    assert group.rejection is RejectionReason.INSUFFICIENT_TRAINING
    assert group.published is False
    assert group.expected_seconds is None
    assert published_estimate(report, REVIEW_FINGERPRINT) is None


def test_a_cohort_smaller_than_the_held_out_minimum_has_no_held_out_set() -> None:
    """Six observations cannot make ten held-out samples, so the group publishes nothing."""
    report = calibrate_timing(cohort("tiny", (700.0, 710.0, 720.0, 730.0, 740.0, 750.0)))

    group = report.groups[0]
    assert (group.training_count, group.held_out_count) == (0, 6)
    assert group.rejection is RejectionReason.INSUFFICIENT_HELD_OUT
    assert group.expected_seconds is None
    assert group.late_share is None


def test_a_group_with_only_unfinished_work_is_reported_and_publishes_nothing() -> None:
    """Admitted-but-unverified work still appears in the report, counted and unestimated."""
    records = (
        observation("only-unfinished-a", 0.0, None),
        observation("only-unfinished-b", 60.0, None),
        observation("only-unfinished-c", 120.0, None),
    )

    report = calibrate_timing(records)

    group = report.groups[0]
    assert group.fingerprint == REVIEW_FINGERPRINT
    assert group.unfinished_count == 3
    assert (group.training_count, group.held_out_count) == (0, 0)
    assert group.rejection is RejectionReason.INSUFFICIENT_HELD_OUT
    assert report.unfinished_count == 3
    assert report.malformed_count == 0


def test_unfinished_work_is_counted_per_group_and_never_moves_the_estimate() -> None:
    """Adding unfinished observations leaves the training median and both gates untouched."""
    without = calibrate_timing(calm_records())
    with_unfinished = calibrate_timing(
        (
            *calm_records(),
            observation("unfinished-job", 30_000.0, None, JOB_FINGERPRINT),
            observation("unfinished-review-a", 30_000.0, None),
            observation("unfinished-review-b", 30_060.0, None),
        )
    )

    review = group_of(with_unfinished, REVIEW_FINGERPRINT)
    assert with_unfinished.unfinished_count == 3
    assert review.unfinished_count == 2
    assert group_of(with_unfinished, JOB_FINGERPRINT).unfinished_count == 1
    assert review.expected_seconds == without.groups[0].expected_seconds
    assert review.late_share == without.groups[0].late_share
    assert (review.training_count, review.held_out_count) == (20, 10)


@pytest.mark.parametrize(
    ("record", "reason"),
    [(record, reason) for _, record, reason in malformed_observations()],
    ids=[name for name, _, _ in malformed_observations()],
)
def test_a_malformed_record_is_counted_under_its_first_broken_rule(
    record: TimingObservation, reason: MalformedReason
) -> None:
    """Each defective record is dropped, counted once under its rule and never seeds an estimate."""
    report = calibrate_timing((*calm_records(), record))

    assert report.malformed_count == 1
    assert report.malformed == (MalformedCount(reason=reason, count=1),)
    assert report.groups[0].expected_seconds == pytest.approx(790.0)
    assert (report.groups[0].training_count, report.groups[0].held_out_count) == (20, 10)


def test_every_malformed_rule_is_accounted_for_separately_and_in_order() -> None:
    """Five defective records of five kinds are counted under five rules, in declaration order."""
    malformed = malformed_observations()

    report = calibrate_timing((*calm_records(), *(record for _, record, _ in malformed)))

    assert report.malformed_count == len(malformed)
    assert report.malformed == tuple(
        MalformedCount(reason=reason, count=1) for _, _, reason in malformed
    )
    assert [count.reason for count in report.malformed] == list(MalformedReason)
    assert report.groups[0].published is True


def test_only_an_identical_fingerprint_shares_a_group() -> None:
    """One changed pin, mode, model, kind or strategy splits the cohort into its own group."""
    variants = (
        REVIEW_FINGERPRINT,
        TimingFingerprint(
            kind=TimingOperationKind.REVIEW,
            execution_mode=ExecutionMode.SYNCHRONOUS,
            model=REVIEW_FINGERPRINT.model,
            pins=REVIEW_FINGERPRINT.pins,
            review_strategy=Strategy.TWO_WAY,
        ),
        TimingFingerprint(
            kind=TimingOperationKind.REVIEW,
            execution_mode=ExecutionMode.QUEUED,
            model="synthetic/model-beta",
            pins=REVIEW_FINGERPRINT.pins,
            review_strategy=Strategy.TWO_WAY,
        ),
        TimingFingerprint(
            kind=TimingOperationKind.REVIEW,
            execution_mode=ExecutionMode.QUEUED,
            model=REVIEW_FINGERPRINT.model,
            pins=PromptPins(
                policy_version="synthetic/review-policy/v2",
                prompt_versions=REVIEW_FINGERPRINT.pins.prompt_versions,
                output_schema_version=1,
            ),
            review_strategy=Strategy.TWO_WAY,
        ),
        TimingFingerprint(
            kind=TimingOperationKind.REVIEW,
            execution_mode=ExecutionMode.QUEUED,
            model=REVIEW_FINGERPRINT.model,
            pins=PromptPins(
                policy_version=REVIEW_FINGERPRINT.pins.policy_version,
                prompt_versions=("synthetic/gap-classification/v2",),
                output_schema_version=1,
            ),
            review_strategy=Strategy.TWO_WAY,
        ),
        TimingFingerprint(
            kind=TimingOperationKind.REVIEW,
            execution_mode=ExecutionMode.QUEUED,
            model=REVIEW_FINGERPRINT.model,
            pins=PromptPins(
                policy_version=REVIEW_FINGERPRINT.pins.policy_version,
                prompt_versions=REVIEW_FINGERPRINT.pins.prompt_versions,
                output_schema_version=2,
            ),
            review_strategy=Strategy.TWO_WAY,
        ),
        TimingFingerprint(
            kind=TimingOperationKind.REVIEW,
            execution_mode=ExecutionMode.QUEUED,
            model=REVIEW_FINGERPRINT.model,
            pins=REVIEW_FINGERPRINT.pins,
            review_strategy=Strategy.SERIAL,
        ),
        JOB_FINGERPRINT,
    )
    records = tuple(
        record
        for index, fingerprint in enumerate(variants)
        for record in cohort(f"variant-{index}", (*CALM_TRAINING, *CALM_HELD_OUT), fingerprint)
    )

    report = calibrate_timing(records)

    assert len(report.groups) == len(variants)
    assert [group.fingerprint for group in report.groups] == sorted(
        variants, key=TimingFingerprint.sort_key
    )
    assert {group.training_count for group in report.groups} == {20}
    assert {group.held_out_count for group in report.groups} == {10}


def test_a_noisy_group_is_rejected_when_its_held_out_error_exceeds_the_bound() -> None:
    """Enough samples are not enough on their own: a wide held-out error publishes no estimate."""
    report = calibrate_timing(noisy_records())

    group = report.groups[0]
    assert group.rejection is RejectionReason.ERROR_ABOVE_BOUND
    assert group.published is False
    assert group.held_out_median_absolute_error_ratio is not None
    assert group.held_out_median_absolute_error_ratio > MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO
    # The computed median stays visible so a reviewer can see what was rejected...
    assert group.expected_seconds == pytest.approx(490.0)
    # ...but no caller can display it through the published door.
    assert published_estimate(report, JOB_FINGERPRINT) is None


def test_a_group_that_usually_finishes_late_is_rejected_on_its_late_share() -> None:
    """A small absolute error does not save a group whose usual case is slower than the estimate."""
    report = calibrate_timing(
        cohort("late", (*EXACT_TRAINING, *LATE_HELD_OUT), REVIEW_FINGERPRINT)
    )

    group = report.groups[0]
    assert group.late_share is not None
    assert group.late_share == pytest.approx(0.7)
    assert group.late_share > MAXIMUM_LATE_SHARE
    assert group.rejection is RejectionReason.LATE_SHARE_ABOVE_BOUND
    assert published_estimate(report, REVIEW_FINGERPRINT) is None


def test_a_group_exactly_at_the_error_bound_still_publishes() -> None:
    """The bound is an upper bound: a group exactly at 35% has not broken it."""
    report = calibrate_timing(cohort("bound", (*EXACT_TRAINING, *EXACT_BOUND_HELD_OUT)))

    group = report.groups[0]
    assert group.held_out_median_absolute_error_ratio == MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO
    assert group.published is True
    assert group.rejection is None


def test_a_repeated_observation_identifier_is_refused() -> None:
    """A duplicated key would make the split ambiguous, so the whole call is refused."""
    records = (*calm_records(), observation("calm-00", 30_000.0, 800.0))

    with pytest.raises(DuplicateObservationError, match="calm-00"):
        calibrate_timing(records)


def test_two_blank_keys_are_counted_as_malformed_rather_than_as_a_duplicate() -> None:
    """An empty identifier is a defective record, not an ambiguous split: it is counted twice."""
    records = (
        *calm_records(),
        observation(" ", 30_000.0, 700.0),
        observation("  ", 30_060.0, 700.0),
    )

    report = calibrate_timing(records)

    assert report.malformed == (MalformedCount(reason=MalformedReason.BLANK_KEY, count=2),)


def test_a_gate_set_that_cannot_bound_anything_is_refused() -> None:
    """A sample minimum below one or a bound outside (0, 1) is a caller error, not a default."""
    with pytest.raises(InvalidThresholdsError, match="minimum_training_samples"):
        CandidateThresholds(minimum_training_samples=0)
    with pytest.raises(InvalidThresholdsError, match="minimum_held_out_samples"):
        CandidateThresholds(minimum_held_out_samples=0)
    with pytest.raises(InvalidThresholdsError, match="maximum_error_ratio"):
        CandidateThresholds(maximum_error_ratio=0.0)
    with pytest.raises(InvalidThresholdsError, match="maximum_error_ratio"):
        CandidateThresholds(maximum_error_ratio=1.0)
    with pytest.raises(InvalidThresholdsError, match="maximum_late_share"):
        CandidateThresholds(maximum_late_share=0.0)
    with pytest.raises(InvalidThresholdsError, match="maximum_late_share"):
        CandidateThresholds(maximum_late_share=1.0)


def test_the_candidate_gate_set_is_the_conservative_experimental_one() -> None:
    """The shipped thresholds are 20/10 at 35% error and 65% late share, and stay experimental."""
    assert CANDIDATE_THRESHOLDS.minimum_training_samples == MINIMUM_TRAINING_SAMPLES == 20
    assert CANDIDATE_THRESHOLDS.minimum_held_out_samples == MINIMUM_HELD_OUT_SAMPLES == 10
    assert CANDIDATE_THRESHOLDS.maximum_error_ratio == MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO == 0.35
    assert CANDIDATE_THRESHOLDS.maximum_late_share == MAXIMUM_LATE_SHARE == 0.65
    assert CANDIDATE_THRESHOLDS.status is ThresholdStatus.EXPERIMENTAL
    assert calibrate_timing(calm_records()).thresholds == CANDIDATE_THRESHOLDS


def test_every_report_carries_the_selection_bias_disclosure() -> None:
    """Published figures state what the method cannot see: unfinished, malformed and newest-out."""
    report = calibrate_timing(calm_records())

    assert report.selection_bias == (
        SelectionBias.UNFINISHED_EXCLUDED,
        SelectionBias.MALFORMED_EXCLUDED,
        SelectionBias.NEWEST_IS_HELD_OUT,
    )
    assert receipt_document(report)["selection_bias"] == [
        "unfinished_excluded",
        "malformed_excluded",
        "newest_is_held_out",
    ]


def test_the_module_imports_no_transport_store_provider_or_application_state() -> None:
    """The calibration is pure by construction: its only first-party import is one engine value."""
    module_path = Path(analysis_timing.__file__)
    tree = ast.parse(module_path.read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module)

    forbidden = {"fastapi", "starlette", "httpx", "socket", "urllib", "sqlalchemy", "logging"}
    assert {name.split(".")[0] for name in imported} & forbidden == set()
    assert {name for name in imported if name.startswith("roleward.")} == {
        "roleward.engine.runtime.analysis_split"
    }


def test_the_synthetic_receipt_matches_the_calibration_it_claims_to_record() -> None:
    """The evidence note's aggregate block is exactly the document this module computes."""
    text = RECEIPT_PATH.read_text(encoding="utf-8")

    assert json.loads(receipt_block(text)) == json.loads(receipt_json())


def test_the_receipt_note_states_the_command_the_assumptions_and_the_experimental_marker() -> None:
    """The note is self-describing: a reader can rerun it, see its assumptions and its status."""
    text = RECEIPT_PATH.read_text(encoding="utf-8")
    document = json.loads(receipt_block(text))
    # `json.loads` is untyped by nature; the shape is asserted on the next lines, so this cast is
    # the boundary narrowing rather than a silenced type error.
    groups = cast("list[dict[str, object]]", document["groups"])

    assert "uv run pytest tests/invariants/test_analysis_timing.py -q" in text
    assert "## Assumptions" in text
    assert document["experimental"] is True
    assert str(document["document"]) == "synthetic timing calibration receipt"
    assert "experimental" in text.lower()
    assert document["observations"] == {
        "unfinished": 4,
        "malformed": 5,
        "malformed_by_reason": {reason.value: 1 for reason in MalformedReason},
    }
    assert {group["published"] for group in groups} == {True, False}
    assert {group["rejection"] for group in groups} == {None, "error_above_bound"}


def test_the_receipt_note_holds_only_aggregates_and_no_personal_data() -> None:
    """The published document could not identify a learner, a machine or one observed run."""
    text = RECEIPT_PATH.read_text(encoding="utf-8")
    document = json.loads(receipt_block(text))
    flattened = json.dumps(document)

    assert set(document) == DOCUMENT_KEYS
    assert re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}", flattened) is None
    assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:", flattened) is None
    assert "C:/Users" not in text
    assert re.search(r"\S+@\S+\.\S+", text) is None


def test_the_receipt_note_is_written_in_markdown_with_one_heading_of_each_level() -> None:
    """The evidence note follows the repository's document style, so it renders predictably."""
    text = RECEIPT_PATH.read_text(encoding="utf-8")
    headings = [line for line in text.splitlines() if line.startswith("#")]

    assert len([line for line in headings if line.startswith("# ")]) == 1
    assert any(line.startswith("## Scope") for line in headings)
    assert any(line.startswith("## Assumptions") for line in headings)
