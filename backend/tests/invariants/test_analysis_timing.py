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

UX-12 adds the second half of the same question: once a calibration has published an estimate, how
may a deployment install it without making the service fragile or talkative? The profile tests below
pin that clause.

* **The profile is optional and versioned.** An unset or empty `ROLEWARD_ANALYSIS_TIMING_PATH`, or a
  valid document that publishes no group, yields no estimate anywhere; a document states one format
  marker and one version, and another version is refused rather than partially understood.
* **Composition fails closed.** A missing, unreadable, oversized, unparseable, wrongly versioned,
  malformed or stale document yields no profile and a running process, never a request-time error,
  and the one recorded reason names no path, value or byte of the file.
* **Only the exact fingerprint is eligible.** Every member of the fingerprint — kind, mode, model,
  policy, prompt versions, output schema and review strategy — has to match, so a changed pin finds
  no estimate instead of a number measured under other conditions.
* **A request sees only the estimate.** The composed table exposes one lookup and a count; it holds
  no path, document, model identifier, observation row, provider payload or secret.
* **The setting is documented with the others.** The name is in `SETTING_NAMES` and `.env.example`,
  the default is empty, and a path that could not name a file is refused at startup.
"""

from __future__ import annotations

import ast
import json
import logging
import re
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final, cast

import httpx
import pytest
from fastapi.testclient import TestClient

from roleward.api import analysis_timing
from roleward.api.analysis_timing import (
    ANALYSIS_TIMING_PROFILE_ATTRIBUTE,
    CANDIDATE_THRESHOLDS,
    MAXIMUM_EXPECTED_SECONDS,
    MAXIMUM_LATE_SHARE,
    MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO,
    MAXIMUM_PROFILE_AGE_DAYS,
    MAXIMUM_PROFILE_BYTES,
    MAXIMUM_PROFILE_GROUPS,
    MINIMUM_HELD_OUT_SAMPLES,
    MINIMUM_TRAINING_SAMPLES,
    TIMING_PROFILE_FORMAT,
    TIMING_PROFILE_VERSION,
    AnalysisTimingProfile,
    CandidateThresholds,
    DuplicateObservationError,
    ExecutionMode,
    InvalidThresholdsError,
    MalformedCount,
    MalformedReason,
    ProfileRefusal,
    PromptPins,
    RejectionReason,
    SelectionBias,
    ThresholdStatus,
    TimingCalibrationReport,
    TimingFingerprint,
    TimingObservation,
    TimingOperationKind,
    TimingProfileLoad,
    calibrate_timing,
    load_timing_profile,
    profile_document,
    profile_estimate,
    published_estimate,
    receipt_document,
)
from roleward.api.app import (
    TIMING_PROFILE_LOADED_EVENT,
    TIMING_PROFILE_LOGGER_NAME,
    TIMING_PROFILE_REFUSED_EVENT,
    create_app,
)
from roleward.api.settings import (
    MAX_ANALYSIS_TIMING_PATH_LENGTH,
    SETTING_NAMES,
    Settings,
    SettingsError,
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


#: Instant every eligible profile fixture is generated at: the base the observations are dated from.
PROFILE_GENERATED_AT: Final[datetime] = BASE_INSTANT

#: Instant those fixtures are read at when the test is not about staleness: one day later.
PROFILE_READ_AT: Final[datetime] = BASE_INSTANT + timedelta(days=1)


def eligible_report() -> TimingCalibrationReport:
    """Calibrate the calm review group, whose single group publishes an estimate.

    Returns:
        A report with exactly one published group, which is the fixture a profile is rendered from.
    """
    return calibrate_timing(calm_records())


def profile_document_mapping(generated_at: datetime = PROFILE_GENERATED_AT) -> dict[str, object]:
    """Render the eligible profile as the mutable document a test can edit member by member.

    Args:
        generated_at: Aware instant the document states as its generation time.

    Returns:
        The version 1 profile document as a `dict`, which `json.dumps` can write out afterwards.
    """
    return dict(profile_document(eligible_report(), generated_at=generated_at))


def profile_group() -> dict[str, object]:
    """Return the one group entry the eligible profile document states.

    Returns:
        A copy of that entry, so editing it cannot change the document another fixture renders.
    """
    groups = cast("list[dict[str, object]]", profile_document_mapping()["groups"])
    return dict(groups[0])


def profile_json(*, drop: str | None = None, **overrides: object) -> str:
    """Render the eligible profile document as JSON with top-level members changed.

    Args:
        drop: Top-level member to remove, so a missing-key document can be built.
        **overrides: Members that replace the rendered ones.

    Returns:
        The document as the text an operator would write into the file.
    """
    document = profile_document_mapping()
    if drop is not None:
        document.pop(drop, None)
    document.update(overrides)
    return json.dumps(document)


def group_json(*, drop: str | None = None, **overrides: object) -> str:
    """Render the profile document with its single group entry's members changed.

    Args:
        drop: Group member to remove, so a missing-key entry can be built.
        **overrides: Group members that replace the rendered ones.

    Returns:
        The document as the text an operator would write into the file.
    """
    document = profile_document_mapping()
    group = profile_group()
    if drop is not None:
        group.pop(drop, None)
    group.update(overrides)
    document["groups"] = [group]
    return json.dumps(document)


def written_profile(tmp_path: Path, text: str, *, name: str = "timing-profile.json") -> Path:
    """Write one profile document into a temporary directory.

    Args:
        tmp_path: Test's temporary directory.
        text: Document text to write.
        name: File name, so a test can write several documents beside each other.

    Returns:
        The path of the written file.
    """
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def loaded_profile(path: Path, *, now: datetime = PROFILE_READ_AT) -> AnalysisTimingProfile:
    """Load one written profile and return the table it produced.

    Args:
        path: File to read.
        now: Aware instant the age bound is measured from.

    Returns:
        The loaded profile.

    Raises:
        AssertionError: If the file was refused, which names the closed reason in the message.
    """
    loaded = load_timing_profile(path, now=now)
    assert loaded.profile is not None, loaded.refusal
    return loaded.profile


def offline_settings(**overrides: object) -> Settings:
    """Build process settings that read no `.env` file and reach no provider.

    Args:
        **overrides: Field values that replace the offline fixture defaults.

    Returns:
        Validated settings for one test.
    """
    values: dict[str, object] = {
        "env": "test",
        "llm_mode": "fixture",
        "llm_base_url": "",
        "llm_api_key": "",
        "llm_model": "",
        "llm_timeout_seconds": 5,
        "llm_max_retries": 0,
        "db_path": Path("data") / "absent.sqlite3",
        "storage_path": Path("data") / "absent-private",
    }
    values.update(overrides)
    # pydantic-settings accepts `_env_file` at runtime, but its stub does not declare it.
    return Settings(_env_file=None, **values)  # pyright: ignore[reportCallIssue]


def typed_client(client: TestClient) -> httpx.Client:
    """Present a Starlette test client as the `httpx.Client` it is at runtime.

    Args:
        client: Client built by `TestClient` over the application under test.

    Returns:
        The same client, typed through the httpx base its response members come from.

    Notes:
        Starlette types `TestClient` against `httpx2`, which this project does not install; the
        client falls back to the pinned `httpx` at runtime, so the cast restores that base without
        wrapping or changing the client.
    """
    return cast("httpx.Client", client)


def current_profile_text() -> str:
    """Render the eligible profile dated a day before the process clock.

    Composition reads the real startup clock, so a document headed for `create_app` cannot use the
    fixed synthetic base instant: it is dated relative to the machine clock instead, which is the
    only clock a composed application has.

    Returns:
        The document as JSON text.
    """
    generated_at = datetime.now(UTC) - timedelta(days=1)
    return json.dumps(profile_document(eligible_report(), generated_at=generated_at))


#: Documents that do not match the version 1 format, with the reason each is refused for.
#:
#: Each case changes exactly one fact of an otherwise eligible document, so a refusal it produces is
#: the rule under test rather than a second defect beside it.
FORMAT_REFUSALS: Final[tuple[tuple[str, str, ProfileRefusal], ...]] = (
    ("not-json", "{not json", ProfileRefusal.UNPARSEABLE),
    ("array", json.dumps([]), ProfileRefusal.WRONG_FORMAT),
    ("wrong-format", profile_json(format="roleward.something-else"), ProfileRefusal.WRONG_FORMAT),
    ("missing-format", profile_json(drop="format"), ProfileRefusal.MALFORMED),
    (
        "wrong-version",
        profile_json(version=TIMING_PROFILE_VERSION + 1),
        ProfileRefusal.WRONG_VERSION,
    ),
    (
        "unknown-key",
        profile_json(extra="a field no version 1 document states"),
        ProfileRefusal.MALFORMED,
    ),
    ("missing-generated-at", profile_json(drop="generated_at"), ProfileRefusal.MALFORMED),
    (
        "naive-generated-at",
        profile_json(generated_at="2026-12-01T09:00:00"),
        ProfileRefusal.MALFORMED,
    ),
    ("unparseable-generated-at", profile_json(generated_at="yesterday"), ProfileRefusal.MALFORMED),
    ("unknown-thresholds", profile_json(thresholds_status="vibes"), ProfileRefusal.MALFORMED),
    ("missing-groups", profile_json(drop="groups"), ProfileRefusal.MALFORMED),
    ("groups-not-a-list", profile_json(groups={"one": 1}), ProfileRefusal.MALFORMED),
    (
        "too-many-groups",
        profile_json(groups=[profile_group() for _ in range(MAXIMUM_PROFILE_GROUPS + 1)]),
        ProfileRefusal.MALFORMED,
    ),
    (
        "duplicate-fingerprint",
        profile_json(groups=[profile_group(), profile_group()]),
        ProfileRefusal.MALFORMED,
    ),
    ("group-missing-key", group_json(drop="model"), ProfileRefusal.MALFORMED),
    ("group-extra-key", group_json(note="hand written"), ProfileRefusal.MALFORMED),
    ("group-unpublished", group_json(published=False), ProfileRefusal.MALFORMED),
    ("group-rejected", group_json(rejection="error_above_bound"), ProfileRefusal.MALFORMED),
    ("group-blank-model", group_json(model=" "), ProfileRefusal.MALFORMED),
    ("group-unknown-kind", group_json(operation_kind="plan"), ProfileRefusal.MALFORMED),
    ("group-review-without-strategy", group_json(review_strategy=None), ProfileRefusal.MALFORMED),
    ("group-job-with-strategy", group_json(operation_kind="job"), ProfileRefusal.MALFORMED),
    ("group-unknown-strategy", group_json(review_strategy="three_way"), ProfileRefusal.MALFORMED),
    ("group-empty-prompts", group_json(prompt_versions=[]), ProfileRefusal.MALFORMED),
    (
        "group-blank-prompt",
        group_json(prompt_versions=["synthetic/gap-classification/v1", " "]),
        ProfileRefusal.MALFORMED,
    ),
    ("group-schema-version-zero", group_json(output_schema_version=0), ProfileRefusal.MALFORMED),
    (
        "group-too-few-training",
        group_json(training_count=MINIMUM_TRAINING_SAMPLES - 1),
        ProfileRefusal.MALFORMED,
    ),
    (
        "group-too-few-held-out",
        group_json(held_out_count=MINIMUM_HELD_OUT_SAMPLES - 1),
        ProfileRefusal.MALFORMED,
    ),
    ("group-negative-unfinished", group_json(unfinished_count=-1), ProfileRefusal.MALFORMED),
    ("group-zero-estimate", group_json(expected_seconds=0.0), ProfileRefusal.MALFORMED),
    ("group-negative-estimate", group_json(expected_seconds=-90.0), ProfileRefusal.MALFORMED),
    ("group-text-estimate", group_json(expected_seconds="ninety"), ProfileRefusal.MALFORMED),
    (
        "group-not-finite-estimate",
        group_json(expected_seconds=float("nan")),
        ProfileRefusal.MALFORMED,
    ),
    (
        "group-above-maximum-estimate",
        group_json(expected_seconds=MAXIMUM_EXPECTED_SECONDS + 1.0),
        ProfileRefusal.MALFORMED,
    ),
    (
        "group-error-above-bound",
        group_json(held_out_median_absolute_error_ratio=0.9),
        ProfileRefusal.MALFORMED,
    ),
    (
        "group-error-missing",
        group_json(held_out_median_absolute_error_ratio=None),
        ProfileRefusal.MALFORMED,
    ),
    ("group-late-share-above-bound", group_json(late_share=0.9), ProfileRefusal.MALFORMED),
    ("group-late-share-missing", group_json(late_share=None), ProfileRefusal.MALFORMED),
)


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
    report = calibrate_timing(cohort("late", (*EXACT_TRAINING, *LATE_HELD_OUT), REVIEW_FINGERPRINT))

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


def test_the_profile_format_is_the_one_versioned_marker_this_build_reads() -> None:
    """A rendered document states its format and version, and a receipt is not one of them."""
    document = profile_document_mapping()

    assert document["format"] == TIMING_PROFILE_FORMAT == "roleward.analysis-timing-profile"
    assert document["version"] == TIMING_PROFILE_VERSION == 1
    assert document["generated_at"] == PROFILE_GENERATED_AT.isoformat()
    assert document["thresholds_status"] == ThresholdStatus.EXPERIMENTAL.value
    # The receipt and the profile are different documents: one is published evidence, the other is
    # configuration an operator installs, so neither can be mistaken for the other.
    assert receipt_document(eligible_report())["document"] != document["format"]


def test_a_rendered_profile_states_only_the_group_that_published_an_estimate() -> None:
    """A rejected group is absent from the file, so a refused figure cannot be written out."""
    document = profile_document(
        calibrate_timing(noisy_records()), generated_at=PROFILE_GENERATED_AT
    )
    groups = cast("list[dict[str, object]]", document["groups"])

    assert groups == []


def test_rendering_a_profile_refuses_a_generation_instant_without_a_timezone() -> None:
    """An instant with no timezone would make the age the loader measures ambiguous."""
    with pytest.raises(analysis_timing.TimingCalibrationError, match="generated_at"):
        profile_document(eligible_report(), generated_at=datetime(2026, 12, 1, 9, 0))


def test_a_valid_profile_publishes_the_estimate_for_its_exact_fingerprint(tmp_path: Path) -> None:
    """The one eligible fixture configuration answers its own fingerprint and nothing else."""
    path = written_profile(tmp_path, profile_json())

    profile = loaded_profile(path)

    assert profile.estimate_for(REVIEW_FINGERPRINT) == 790.0
    assert profile_estimate(profile, REVIEW_FINGERPRINT) == 790.0
    assert profile.covered_fingerprints == 1
    assert profile.generated_at == PROFILE_GENERATED_AT
    assert profile.thresholds_status is ThresholdStatus.EXPERIMENTAL
    assert profile_estimate(profile, JOB_FINGERPRINT) is None


def test_a_fingerprint_that_differs_in_any_member_is_not_eligible(tmp_path: Path) -> None:
    """One changed pin, model, mode, kind or strategy finds no estimate, not a nearby one."""
    profile = loaded_profile(written_profile(tmp_path, profile_json()))
    variants = (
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

    for variant in variants:
        assert variant != REVIEW_FINGERPRINT
        assert profile.estimate_for(variant) is None


def test_a_profile_that_publishes_no_group_is_valid_and_estimates_nothing(tmp_path: Path) -> None:
    """An honest export with no published group behaves exactly like the setting left empty."""
    text = json.dumps(
        profile_document(calibrate_timing(noisy_records()), generated_at=PROFILE_GENERATED_AT)
    )

    profile = loaded_profile(written_profile(tmp_path, text))

    assert profile.covered_fingerprints == 0
    assert profile_estimate(profile, JOB_FINGERPRINT) is None


@pytest.mark.parametrize(
    ("name", "text", "reason"),
    FORMAT_REFUSALS,
    ids=[name for name, _, _ in FORMAT_REFUSALS],
)
def test_a_document_that_does_not_match_the_versioned_format_yields_no_profile(
    tmp_path: Path, name: str, text: str, reason: ProfileRefusal
) -> None:
    """Every shape version 1 does not define is refused as a whole, not repaired or ignored."""
    path = written_profile(tmp_path, text, name=f"{name}.json")

    loaded: TimingProfileLoad = load_timing_profile(path, now=PROFILE_READ_AT)

    assert loaded.profile is None
    assert loaded.refusal is reason


def test_a_file_that_is_not_utf8_json_yields_no_profile(tmp_path: Path) -> None:
    """Bytes that are not text are unparseable rather than a decoding error in the request path."""
    path = tmp_path / "binary.json"
    path.write_bytes(b"\xff\xfe{")

    loaded = load_timing_profile(path, now=PROFILE_READ_AT)

    assert loaded.profile is None
    assert loaded.refusal is ProfileRefusal.UNPARSEABLE


def test_a_missing_or_unreadable_file_yields_no_profile(tmp_path: Path) -> None:
    """A path that names no file, or names a directory, is no profile and no exception."""
    absent = load_timing_profile(tmp_path / "absent.json", now=PROFILE_READ_AT)
    directory = load_timing_profile(tmp_path, now=PROFILE_READ_AT)
    unmopenable = load_timing_profile("data/timing\x00profile.json", now=PROFILE_READ_AT)

    assert absent.profile is None
    assert absent.refusal is ProfileRefusal.MISSING_FILE
    assert directory.profile is None
    assert directory.refusal is ProfileRefusal.UNREADABLE
    # Settings refuses a NUL-bearing value, so this only proves the loader itself never raises.
    assert unmopenable.profile is None
    assert unmopenable.refusal is ProfileRefusal.UNREADABLE


def test_a_document_larger_than_the_byte_bound_yields_no_profile(tmp_path: Path) -> None:
    """A mistaken path to a database or a log is refused by size before it is parsed."""
    path = tmp_path / "huge.json"
    path.write_bytes(b"{" + b" " * MAXIMUM_PROFILE_BYTES)

    loaded = load_timing_profile(path, now=PROFILE_READ_AT)

    assert loaded.profile is None
    assert loaded.refusal is ProfileRefusal.OVERSIZED


def test_a_profile_older_than_the_age_bound_yields_no_profile(tmp_path: Path) -> None:
    """An estimate describes traffic that has happened, so an old one is not published."""
    stale_at = PROFILE_READ_AT - timedelta(days=MAXIMUM_PROFILE_AGE_DAYS + 1)
    path = written_profile(tmp_path, profile_json(generated_at=stale_at.isoformat()))

    loaded = load_timing_profile(path, now=PROFILE_READ_AT)

    assert loaded.profile is None
    assert loaded.refusal is ProfileRefusal.STALE


def test_a_profile_from_the_future_yields_no_profile(tmp_path: Path) -> None:
    """A generation instant after the start it is read at cannot describe past traffic."""
    ahead_of_now = PROFILE_READ_AT + timedelta(seconds=1)
    path = written_profile(tmp_path, profile_json(generated_at=ahead_of_now.isoformat()))

    loaded = load_timing_profile(path, now=PROFILE_READ_AT)

    assert loaded.profile is None
    assert loaded.refusal is ProfileRefusal.STALE


def test_a_profile_exactly_at_the_age_bound_is_still_current(tmp_path: Path) -> None:
    """The bound is a maximum age: a document exactly at it has not exceeded it."""
    at_the_bound = PROFILE_READ_AT - timedelta(days=MAXIMUM_PROFILE_AGE_DAYS)
    path = written_profile(tmp_path, profile_json(generated_at=at_the_bound.isoformat()))

    profile = loaded_profile(path, now=PROFILE_READ_AT)

    assert profile.estimate_for(REVIEW_FINGERPRINT) == 790.0


def test_loading_refuses_a_start_instant_without_a_timezone(tmp_path: Path) -> None:
    """A naive start instant would make the age comparison ambiguous, so it is a caller error."""
    path = written_profile(tmp_path, profile_json())

    with pytest.raises(analysis_timing.TimingCalibrationError, match="now"):
        load_timing_profile(path, now=datetime(2026, 12, 2, 9, 0))


def test_the_composed_profile_exposes_the_estimate_and_no_configuration(tmp_path: Path) -> None:
    """A request can read the duration and a count, never a path, document or model identity."""
    path = written_profile(tmp_path, profile_json())
    profile = loaded_profile(path)

    public = {name for name in dir(profile) if not name.startswith("_")}
    rendered = repr(profile)

    assert public == {"covered_fingerprints", "estimate_for", "generated_at", "thresholds_status"}
    assert REVIEW_FINGERPRINT.model not in rendered
    assert "synthetic/" not in rendered
    assert str(path) not in rendered
    assert profile.estimate_for(REVIEW_FINGERPRINT) == 790.0


def test_the_table_a_profile_holds_is_frozen_after_construction(tmp_path: Path) -> None:
    """One composed profile is immutable: no holder can add, change or drop an estimate."""
    profile = loaded_profile(written_profile(tmp_path, profile_json()))
    # The estimate table is private by design, so immutability is asserted on the one member that
    # could otherwise be edited; there is no public setter to test instead.
    table = profile._estimates  # pyright: ignore[reportPrivateUsage]

    with pytest.raises(TypeError):
        cast("dict[TimingFingerprint, float]", table)[JOB_FINGERPRINT] = 1.0


def test_an_unset_or_empty_timing_path_publishes_no_estimate() -> None:
    """The documented default and the empty value both disable the estimate entirely."""
    for configured in ("", "   "):
        settings = offline_settings(analysis_timing_path=configured)
        assert settings.analysis_timing_file is None
    assert offline_settings().analysis_timing_file is None
    assert profile_estimate(None, REVIEW_FINGERPRINT) is None


def test_a_configured_timing_path_resolves_to_the_file_it_names(tmp_path: Path) -> None:
    """A configured value is one path, and validation reads no file to produce it."""
    path = tmp_path / "profile.json"

    settings = offline_settings(analysis_timing_path=str(path))

    assert settings.analysis_timing_file == path
    assert settings.analysis_timing_file is not None
    assert settings.analysis_timing_file.exists() is False


def test_the_timing_path_is_documented_with_the_other_analysis_settings() -> None:
    """The name is in the setting surface and the template ships it empty, i.e. disabled."""
    example = Path(__file__).resolve().parents[3] / ".env.example"
    lines = [
        line
        for line in example.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    documented = dict(line.split("=", 1) for line in lines)

    assert "ROLEWARD_ANALYSIS_TIMING_PATH" in SETTING_NAMES
    assert documented["ROLEWARD_ANALYSIS_TIMING_PATH"] == ""


def test_a_path_that_could_not_name_a_file_is_refused_at_startup() -> None:
    """An over-long or NUL-bearing value is named in the failure and never echoed."""
    oversized = "a" * (MAX_ANALYSIS_TIMING_PATH_LENGTH + 1)

    with pytest.raises(SettingsError) as too_long:
        offline_settings(analysis_timing_path=oversized)
    with pytest.raises(SettingsError) as control_character:
        offline_settings(analysis_timing_path="data/timing\x00profile.json")

    assert "ANALYSIS_TIMING_PATH" in str(too_long.value)
    assert "ANALYSIS_TIMING_PATH" in str(control_character.value)
    assert oversized not in str(too_long.value)
    assert "timing\x00profile" not in str(control_character.value)


def test_the_application_composes_the_configured_profile_once_at_startup(tmp_path: Path) -> None:
    """One `create_app` call reads the file and publishes exactly what it loaded."""
    path = written_profile(tmp_path, current_profile_text())

    application = create_app(offline_settings(analysis_timing_path=str(path)))

    profile = getattr(application.state, ANALYSIS_TIMING_PROFILE_ATTRIBUTE)
    assert isinstance(profile, AnalysisTimingProfile)
    assert profile_estimate(profile, REVIEW_FINGERPRINT) == 790.0
    assert profile_estimate(profile, JOB_FINGERPRINT) is None
    assert str(path) not in repr(profile)


def test_an_unconfigured_application_publishes_no_profile_and_reads_no_file(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The default deployment composes `None` and writes no timing record at all."""
    caplog.set_level(logging.INFO, logger=TIMING_PROFILE_LOGGER_NAME)

    application = create_app(offline_settings())

    assert getattr(application.state, ANALYSIS_TIMING_PROFILE_ATTRIBUTE) is None
    assert [record for record in caplog.records if record.name == TIMING_PROFILE_LOGGER_NAME] == []


def test_a_loaded_profile_records_its_count_and_never_its_path(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """One start-up record states how many fingerprints it published, and no configuration."""
    caplog.set_level(logging.INFO, logger=TIMING_PROFILE_LOGGER_NAME)
    path = written_profile(tmp_path, current_profile_text())

    create_app(offline_settings(analysis_timing_path=str(path)))

    records = [record for record in caplog.records if record.name == TIMING_PROFILE_LOGGER_NAME]
    assert [record.getMessage() for record in records] == [TIMING_PROFILE_LOADED_EVENT]
    assert dict(records[0].__dict__)["fingerprints"] == 1
    assert str(path) not in caplog.text


def test_a_refused_profile_leaves_no_profile_and_the_process_still_serves(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """A malformed file degrades the estimate, records one closed reason and answers requests."""
    caplog.set_level(logging.INFO, logger=TIMING_PROFILE_LOGGER_NAME)
    path = written_profile(tmp_path, "{not json")

    application = create_app(offline_settings(analysis_timing_path=str(path)))

    assert getattr(application.state, ANALYSIS_TIMING_PROFILE_ATTRIBUTE) is None
    client = typed_client(TestClient(application))
    assert client.get("/healthz").status_code == 200
    records = [record for record in caplog.records if record.name == TIMING_PROFILE_LOGGER_NAME]
    assert [record.getMessage() for record in records] == [TIMING_PROFILE_REFUSED_EVENT]
    assert dict(records[0].__dict__)["reason"] == ProfileRefusal.UNPARSEABLE.value
    assert str(path) not in caplog.text
