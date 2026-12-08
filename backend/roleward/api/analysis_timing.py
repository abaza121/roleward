"""Offline timing calibration for vetted analysis observations (UX-05, lane E).

The review screens want one number: how long a *comparable* analysis usually takes, so a countdown
can read "Est. 1:24 left" and, when the estimate expires, "Taking longer than expected" instead of
an invented percentage. This module computes that number, and nothing else, from observations a
caller has already vetted. `calibrate_timing` is a pure function of its arguments: it opens no
socket, reads no clock, imports no transport, store, provider or application state, and writes
nothing. Two runs over the same observations therefore produce the same report, and a test can pin
every figure.

Only an identical fingerprint shares a group
--------------------------------------------
A group is one fingerprint and nothing else: the operation kind (`job` or `review`), the execution
mode (an inline start request or a queued run a worker claims), the resolved model identifier, the
prompt pins the run recorded (its policy version, the ordered prompt versions it used, and the
output schema version), and — for a review only — the execution strategy its children ran under. A
run whose gap prompt moved, whose model changed or whose children ran two-way is a different group,
because its duration answers a different question. Two observations are grouped by exact equality of
that fingerprint; nothing is normalised, folded or matched by prefix, so a group can never mix pins.

The measured span is wall time from admission to a verified result
------------------------------------------------------------------
`result_available_at` is the instant a *verified* result became available — after validation and the
commit, not the instant a row was written and not the instant the first token arrived. The measured
duration is the difference in seconds, so it includes queueing, the provider call, a repair attempt
and verification. That is the wait a learner actually experiences, which is why it is the quantity
this module calibrates.

The split is chronological, deterministic and documented
-------------------------------------------------------
Within a group the usable observations are sorted by `(admitted_at, observation_id)`: a total order
derived from the observation itself, never from the order the caller handed them over. The newest
`minimum_held_out_samples` are held out and every older observation is training. The estimate is the
training median, so it describes the past; the gates are then measured against the newest traffic,
so a drift after the split cannot hide inside the estimate. Repeating the call with the same records
in any order yields the same assignment, the same estimate and the same gates.

Two gates decide publication
----------------------------
A group publishes only when its held-out median absolute error is within 35% of the estimate and its
late share — the fraction of held-out observations slower than the estimate — is at most 65%. A
group that fails either gate is reported with its figures and a closed rejection reason rather than
dropped, so a reviewer can see *why* no estimate exists and how far off it was; `published_estimate`
answers `None` for it, so no caller can display it by accident. A group below either sample minimum
reports no estimate at all, because there was nothing to compute one from.

Unfinished and malformed observations are counted, never used
-------------------------------------------------------------
An observation with no verified result yet is unfinished. A record that contradicts itself or
understates its pins — a blank key, an incomplete fingerprint, a review strategy on a job, a naive
timestamp, a result at or before admission — is malformed. Both are counted separately, per group
and in the report totals, and neither can enter a training or held-out set: repairing a record would
invent a timing its producer never stated.

Selection bias is stated, not hidden
------------------------------------
Every report carries the closed list of biases its published figures have: unfinished work is
invisible to the estimate, malformed records are dropped rather than repaired, and the held-out set
is the newest traffic. Those are properties of the method, and a reader who is shown an estimate
without them would over-trust it.

The thresholds are a candidate, marked experimental
---------------------------------------------------
`CANDIDATE_THRESHOLDS` is the one conservative set this module ships: 20 training samples, 10
held-out samples, a 35% error bound and a 65% late-share bound. Its status is `experimental`, and it
stays that way here. Promoting a threshold to live use needs its own review against live
observations; no value in this module was fitted to, or measured on, real traffic.

The estimate is optional metadata
---------------------------------
`published_estimate` is the only door a caller needs, and it answers `None` for a rejected, small or
unknown group. Nothing in this module lets the value influence a stage, a dispatch, an ordering or a
completion: the module holds no queue, no worker and no store, and it returns figures a caller may
display or ignore.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Final

from roleward.engine.runtime.analysis_split import Strategy

#: Training samples a group needs before it may publish an estimate (UX-05 candidate threshold).
MINIMUM_TRAINING_SAMPLES: Final[int] = 20

#: Held-out samples a group needs before its error and late share mean anything.
MINIMUM_HELD_OUT_SAMPLES: Final[int] = 10

#: Largest held-out median absolute error, as a fraction of the estimate, a published group may
#: show.
MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO: Final[float] = 0.35

#: Largest fraction of held-out observations a published group may observe slower than the estimate.
MAXIMUM_LATE_SHARE: Final[float] = 0.65

#: The split rule, stated once so this module and its receipt cannot describe two different splits.
SPLIT_RULE: Final[str] = (
    "sort each group by (admitted_at, observation_id); the newest minimum_held_out_samples are "
    "held out and every older observation is training"
)


class TimingOperationKind(StrEnum):
    """The operation family a timing observation measured.

    Attributes:
        JOB: One advert analysis, the operation the Goal screen starts.
        REVIEW: One review parent, which runs the advert, candidate and gap children.
    """

    JOB = "job"
    REVIEW = "review"


class ExecutionMode(StrEnum):
    """How the observed operation was executed, because the two modes wait differently.

    Attributes:
        SYNCHRONOUS: Admitted and executed inside the start request, as the analysis routes do
            today.
        QUEUED: Admitted by the operation registry and executed later by a worker that claims it, so
            the measured span includes queue time.
    """

    SYNCHRONOUS = "synchronous"
    QUEUED = "queued"


class ThresholdStatus(StrEnum):
    """How far a threshold set has been reviewed, so no figure is mistaken for live evidence.

    Attributes:
        EXPERIMENTAL: A candidate set, defined before any measurement and never fitted to live data.
            Promotion to live use needs its own review.
        PROMOTED: A set that passed that review. Nothing in this module produces one: the member
            exists so a future receipt can state the difference without inventing a new vocabulary.
    """

    EXPERIMENTAL = "experimental"
    PROMOTED = "promoted"


class RejectionReason(StrEnum):
    """Closed reasons a group published no estimate, in the order the gates are applied.

    Attributes:
        INSUFFICIENT_HELD_OUT: Fewer held-out samples than the threshold requires, so the newest
            traffic cannot say whether the estimate holds.
        INSUFFICIENT_TRAINING: Fewer training samples than the threshold requires, so a median would
            be a guess.
        ERROR_ABOVE_BOUND: The held-out median absolute error exceeded the bound, so the estimate is
            not close enough to the observed waits.
        LATE_SHARE_ABOVE_BOUND: Too many held-out observations were slower than the estimate, so a
            countdown built on it would expire while work was still usual.
    """

    INSUFFICIENT_HELD_OUT = "insufficient_held_out"
    INSUFFICIENT_TRAINING = "insufficient_training"
    ERROR_ABOVE_BOUND = "error_above_bound"
    LATE_SHARE_ABOVE_BOUND = "late_share_above_bound"


class MalformedReason(StrEnum):
    """Closed reasons one observation was counted and dropped instead of used.

    Attributes:
        BLANK_KEY: The observation states no identifier, so it cannot be ordered or deduplicated.
        INCOMPLETE_FINGERPRINT: A model, policy or prompt version is blank, the prompt-version list
            is empty, or the output schema version is not positive.
        STRATEGY_MISMATCH: A job observation names a review strategy, or a review observation names
            none, so the record cannot be assigned to one honest group.
        NAIVE_TIMESTAMP: An instant carries no timezone, so the measured span is ambiguous.
        NON_POSITIVE_DURATION: The verified result is dated at or before admission, which cannot
            be a waiting time.
    """

    BLANK_KEY = "blank_key"
    INCOMPLETE_FINGERPRINT = "incomplete_fingerprint"
    STRATEGY_MISMATCH = "strategy_mismatch"
    NAIVE_TIMESTAMP = "naive_timestamp"
    NON_POSITIVE_DURATION = "non_positive_duration"


class SelectionBias(StrEnum):
    """Biases every published figure in this module carries, stated on the report itself.

    Attributes:
        UNFINISHED_EXCLUDED: Work that never reached a verified result is counted but not measured,
            so an estimate describes finishes and is silent about abandoned or still-running work.
        MALFORMED_EXCLUDED: Records that contradicted themselves are counted and dropped rather than
            repaired, so the sample is the clean subset of what the producer stated.
        NEWEST_IS_HELD_OUT: The held-out set is the newest traffic, so the gates measure a forecast
            forward in time and a provider change after the split is out of scope.
    """

    UNFINISHED_EXCLUDED = "unfinished_excluded"
    MALFORMED_EXCLUDED = "malformed_excluded"
    NEWEST_IS_HELD_OUT = "newest_is_held_out"


#: The disclosure every report carries, in declaration order.
SELECTION_BIAS: Final[tuple[SelectionBias, ...]] = (
    SelectionBias.UNFINISHED_EXCLUDED,
    SelectionBias.MALFORMED_EXCLUDED,
    SelectionBias.NEWEST_IS_HELD_OUT,
)


class TimingCalibrationError(ValueError):
    """A caller error this module refuses rather than counts.

    The base exists so a caller can catch the family in one clause while the message names the exact
    argument that was wrong. Nothing about an *observation* raises: a stated record is classified as
    unfinished, malformed or usable instead.
    """


class InvalidThresholdsError(TimingCalibrationError):
    """A threshold set that cannot describe a conservative bound.

    Raised for a sample minimum below one, an error ratio or late share outside `(0, 1)`, so a bound
    that would publish a meaningless estimate is never accepted.
    """


class DuplicateObservationError(TimingCalibrationError):
    """Two observations that claim the same non-blank key, which would make the split ambiguous.

    The split's tie-break is the key, so a repeated key is a producer defect the caller has to
    settle rather than something this module may drop silently. An observation with a blank key is
    not a duplicate: it is counted as malformed.
    """


@dataclass(frozen=True, slots=True)
class PromptPins:
    """The versions one observed run recorded, as the pin triple an analysis result already carries.

    Attributes:
        policy_version: Analysis policy the run applied.
        prompt_versions: Prompt versions the run used, in pipeline order; a job analysis names one
            and a review names the advert, candidate and gap prompts it pinned.
        output_schema_version: Version of the validated output document, positive.
    """

    policy_version: str
    prompt_versions: tuple[str, ...]
    output_schema_version: int


@dataclass(frozen=True, slots=True)
class TimingFingerprint:
    """The identity of one comparable group; two observations share a group only if this is equal.

    Attributes:
        kind: Operation family the observation measured.
        execution_mode: Whether the run waited in the start request or behind a worker claim.
        model: Resolved model identifier the run's gateway reported.
        pins: Policy, prompt and output schema versions the run recorded.
        review_strategy: Strategy a review's children ran under, or `None` for a job observation.
    """

    kind: TimingOperationKind
    execution_mode: ExecutionMode
    model: str
    pins: PromptPins
    review_strategy: Strategy | None

    def sort_key(self) -> tuple[str, ...]:
        """Return the total order the report uses, so two runs list groups identically.

        Returns:
            One tuple of strings per fingerprint member. The schema version is zero-padded so its
            order is numeric, the prompt versions are joined so they compare as one member, and an
            absent review strategy sorts before either strategy.
        """
        return (
            self.kind.value,
            self.execution_mode.value,
            self.model,
            self.pins.policy_version,
            f"{self.pins.output_schema_version:04d}",
            "\x1f".join(self.pins.prompt_versions),
            "" if self.review_strategy is None else self.review_strategy.value,
        )


@dataclass(frozen=True, slots=True)
class TimingObservation:
    """One timing a producer recorded, classified by `calibrate_timing` rather than trusted.

    The record is built here without validation because a producer can state a defective observation
    and the report has to count it; `calibrate_timing` is where the rules are applied.

    Attributes:
        observation_id: Caller's stable identifier; the split's tie-break and the duplicate key.
        fingerprint: Exact group this observation belongs to.
        admitted_at: Aware instant the operation was admitted, which is where the wait starts.
        result_available_at: Aware instant a verified result became available, or `None` while the
            operation has not finished. Never the instant a token or a row appeared.
    """

    observation_id: str
    fingerprint: TimingFingerprint
    admitted_at: datetime
    result_available_at: datetime | None


@dataclass(frozen=True, slots=True)
class CandidateThresholds:
    """One conservative candidate gate set for publishing an estimate; marked experimental.

    Attributes:
        minimum_training_samples: Training observations a group needs before it may publish.
        minimum_held_out_samples: Newest observations held out for the error and late-share gates.
        maximum_error_ratio: Largest held-out median absolute error, as a fraction of the estimate.
        maximum_late_share: Largest fraction of held-out observations slower than the estimate.
        status: Review status of the set; `EXPERIMENTAL` until a separate review promotes it.
    """

    minimum_training_samples: int = MINIMUM_TRAINING_SAMPLES
    minimum_held_out_samples: int = MINIMUM_HELD_OUT_SAMPLES
    maximum_error_ratio: float = MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO
    maximum_late_share: float = MAXIMUM_LATE_SHARE
    status: ThresholdStatus = ThresholdStatus.EXPERIMENTAL

    def __post_init__(self) -> None:
        """Refuse a set that could publish an estimate without a meaningful bound.

        Raises:
            InvalidThresholdsError: If a sample minimum is below one, or an error ratio or late
                share is not strictly between zero and one.
        """
        if self.minimum_training_samples < 1:
            raise InvalidThresholdsError("minimum_training_samples must be at least 1")
        if self.minimum_held_out_samples < 1:
            raise InvalidThresholdsError("minimum_held_out_samples must be at least 1")
        if not 0.0 < self.maximum_error_ratio < 1.0:
            raise InvalidThresholdsError("maximum_error_ratio must be strictly between 0 and 1")
        if not 0.0 < self.maximum_late_share < 1.0:
            raise InvalidThresholdsError("maximum_late_share must be strictly between 0 and 1")


#: The one candidate gate set this module ships. Experimental: live promotion needs its own review.
CANDIDATE_THRESHOLDS: Final[CandidateThresholds] = CandidateThresholds()


@dataclass(frozen=True, slots=True)
class MalformedCount:
    """How many observations one closed rule dropped.

    Attributes:
        reason: Rule the observations broke; each observation is counted under the first one it
            broke.
        count: Number of observations dropped for that reason, always positive in a report.
    """

    reason: MalformedReason
    count: int


@dataclass(frozen=True, slots=True)
class TimingEstimateGroup:
    """One fingerprint's calibration: what it was split into, what it predicts and whether it ships.

    Attributes:
        fingerprint: Exact group identity these figures describe.
        training_count: Observations the estimate was computed from.
        held_out_count: Newest observations the gates were measured on.
        unfinished_count: Observations in this group with no verified result, counted and unused.
        expected_seconds: Training median in seconds, or `None` when a sample minimum was not met.
            A group rejected on a gate still states the median it computed, so a reviewer can see
            what was rejected; `published` alone decides whether a caller may show it.
        held_out_median_absolute_error_seconds: Median absolute error over the held-out set, or
            `None`.
        held_out_median_absolute_error_ratio: That error divided by the estimate, or `None`.
        late_share: Fraction of held-out observations slower than the estimate, or `None`.
        published: True only when both gates passed, so a caller may show `expected_seconds`.
        rejection: Closed reason the group published nothing, or `None` when it published.
    """

    fingerprint: TimingFingerprint
    training_count: int
    held_out_count: int
    unfinished_count: int
    expected_seconds: float | None
    held_out_median_absolute_error_seconds: float | None
    held_out_median_absolute_error_ratio: float | None
    late_share: float | None
    published: bool
    rejection: RejectionReason | None


@dataclass(frozen=True, slots=True)
class TimingCalibrationReport:
    """One call's whole answer: every group, the accounting, the bias statement and the gates used.

    Attributes:
        groups: One entry per fingerprint with usable or unfinished observations, in a fixed order.
        unfinished_count: Observations with no verified result across every group.
        malformed_count: Observations dropped across every group.
        malformed: Non-zero drop counts, in `MalformedReason` declaration order.
        selection_bias: The closed disclosure list this method always carries.
        thresholds: Exact gate set this report applied, so the figures stay reproducible.
    """

    groups: tuple[TimingEstimateGroup, ...]
    unfinished_count: int
    malformed_count: int
    malformed: tuple[MalformedCount, ...]
    selection_bias: tuple[SelectionBias, ...]
    thresholds: CandidateThresholds


@dataclass(frozen=True, slots=True)
class _Sample:
    """One finished, well-formed observation reduced to what the split and the gates read.

    Attributes:
        admitted_at: Aware instant the wait started, which orders the chronological split.
        observation_id: Tie-break of that order, so equal instants still sort deterministically.
        seconds: Measured wall time from admission to a verified result, strictly positive.
    """

    admitted_at: datetime
    observation_id: str
    seconds: float


def calibrate_timing(
    observations: Sequence[TimingObservation],
    *,
    thresholds: CandidateThresholds = CANDIDATE_THRESHOLDS,
) -> TimingCalibrationReport:
    """Group vetted observations, split each group by time and publish only the groups that hold up.

    Args:
        observations: Records a caller has already vetted for ownership and privacy. Their order
            does not matter: groups, splits and figures are derived from each record's own values.
        thresholds: Gate set to apply; the experimental candidate set by default.

    Returns:
        One report holding every group's figures and rejection reason, the unfinished and malformed
        accounting, the selection-bias disclosure and the thresholds it applied.

    Raises:
        DuplicateObservationError: If two observations state the same non-blank identifier.
        InvalidThresholdsError: If `thresholds` is not a conservative gate set.
    """
    _refuse_duplicate_keys(observations)
    finished: dict[TimingFingerprint, list[_Sample]] = defaultdict(list)
    unfinished: dict[TimingFingerprint, int] = defaultdict(int)
    malformed: dict[MalformedReason, int] = defaultdict(int)
    for observation in observations:
        reason = _malformed_reason(observation)
        if reason is not None:
            # A record that contradicts itself is counted under the first rule it broke and dropped:
            # repairing it would invent a timing its producer never stated.
            malformed[reason] += 1
            continue
        if observation.result_available_at is None:
            # Admitted but never verified. The group keeps the count, so a reader can see how much
            # work its estimate is silent about instead of assuming the sample is complete.
            unfinished[observation.fingerprint] += 1
            continue
        finished[observation.fingerprint].append(
            _Sample(
                admitted_at=observation.admitted_at,
                observation_id=observation.observation_id,
                seconds=(observation.result_available_at - observation.admitted_at).total_seconds(),
            )
        )
    # A group with no finished observation is still reported: it exists in the traffic, and its
    # rejection is the honest answer rather than an omission.
    fingerprints = sorted(
        set(finished) | set(unfinished), key=TimingFingerprint.sort_key
    )
    groups = tuple(
        _group_report(
            fingerprint,
            finished.get(fingerprint, []),
            unfinished.get(fingerprint, 0),
            thresholds,
        )
        for fingerprint in fingerprints
    )
    return TimingCalibrationReport(
        groups=groups,
        unfinished_count=sum(group.unfinished_count for group in groups),
        malformed_count=sum(malformed.values()),
        malformed=tuple(
            MalformedCount(reason=reason, count=malformed[reason])
            for reason in MalformedReason
            if malformed.get(reason, 0) > 0
        ),
        selection_bias=SELECTION_BIAS,
        thresholds=thresholds,
    )


def published_estimate(
    report: TimingCalibrationReport,
    fingerprint: TimingFingerprint,
) -> float | None:
    """Return the estimate one group published, or `None` when it published nothing.

    Args:
        report: Report `calibrate_timing` produced for the observations in scope.
        fingerprint: Exact group the waiting operation belongs to.

    Returns:
        The expected duration in seconds for a published group, otherwise `None` — for a rejected,
        undersized or absent group alike. The value is optional metadata a caller may display; this
        module gives it no say over a stage, a dispatch, an ordering or a completion.
    """
    for group in report.groups:
        if group.fingerprint == fingerprint and group.published:
            return group.expected_seconds
    return None


def receipt_document(report: TimingCalibrationReport) -> Mapping[str, object]:
    """Render one report as the aggregate-only receipt document a note can publish.

    Args:
        report: Report to render, normally computed over synthetic observations.

    Returns:
        A nested mapping of strings, integers, booleans, `None` and six-decimal floats only. It
        holds no observation identifier, no duration, no source text and no personal data, so
        publishing it cannot disclose one learner's run; it is exactly the evidence behind one
        estimate.
    """
    return {
        "document": "synthetic timing calibration receipt",
        "experimental": report.thresholds.status is ThresholdStatus.EXPERIMENTAL,
        "split": SPLIT_RULE,
        "thresholds": {
            "minimum_training_samples": report.thresholds.minimum_training_samples,
            "minimum_held_out_samples": report.thresholds.minimum_held_out_samples,
            "maximum_error_ratio": report.thresholds.maximum_error_ratio,
            "maximum_late_share": report.thresholds.maximum_late_share,
        },
        "observations": {
            "unfinished": report.unfinished_count,
            "malformed": report.malformed_count,
            "malformed_by_reason": {
                count.reason.value: count.count for count in report.malformed
            },
        },
        "groups": [_group_document(group) for group in report.groups],
        "selection_bias": [bias.value for bias in report.selection_bias],
    }


def _group_document(group: TimingEstimateGroup) -> Mapping[str, object]:
    """Render one group's figures as receipt primitives.

    Args:
        group: Group to render.

    Returns:
        The fingerprint members beside the counts, the estimate and the two gates. Every float is
        rounded, so a regenerated receipt compares exactly instead of on float noise.
    """
    fingerprint = group.fingerprint
    return {
        "operation_kind": fingerprint.kind.value,
        "execution_mode": fingerprint.execution_mode.value,
        "model": fingerprint.model,
        "policy_version": fingerprint.pins.policy_version,
        "prompt_versions": list(fingerprint.pins.prompt_versions),
        "output_schema_version": fingerprint.pins.output_schema_version,
        "review_strategy": (
            None if fingerprint.review_strategy is None else fingerprint.review_strategy.value
        ),
        "training_count": group.training_count,
        "held_out_count": group.held_out_count,
        "unfinished_count": group.unfinished_count,
        "expected_seconds": _rounded(group.expected_seconds),
        "held_out_median_absolute_error_seconds": _rounded(
            group.held_out_median_absolute_error_seconds
        ),
        "held_out_median_absolute_error_ratio": _rounded(
            group.held_out_median_absolute_error_ratio
        ),
        "late_share": _rounded(group.late_share),
        "published": group.published,
        "rejection": None if group.rejection is None else group.rejection.value,
    }


def _group_report(
    fingerprint: TimingFingerprint,
    samples: Sequence[_Sample],
    unfinished_count: int,
    thresholds: CandidateThresholds,
) -> TimingEstimateGroup:
    """Split one group chronologically and apply the two publication gates.

    Args:
        fingerprint: Exact group identity the figures describe.
        samples: Finished, well-formed observations of this group, in any order.
        unfinished_count: Observations of this group with no verified result.
        thresholds: Gate set to apply.

    Returns:
        The group's counts, its estimate, both held-out figures and either a published flag or a
        closed rejection reason. A group below a sample minimum reports `None` figures; a group
        rejected on a gate keeps the median it computed so a reviewer can see what was refused.

    Note:
        Every sample is strictly positive because `_malformed_reason` refused the records that were
        not, so the estimate the error ratio divides by can never be zero.
    """
    # The order is derived from each record, never from the caller's sequence, so a shuffled input
    # splits identically. The tie-break keeps equal admission instants deterministic.
    ordered = sorted(samples, key=lambda sample: (sample.admitted_at, sample.observation_id))
    held_out_count = min(thresholds.minimum_held_out_samples, len(ordered))
    held_out = ordered[len(ordered) - held_out_count :]
    training = ordered[: len(ordered) - held_out_count]
    expected: float | None = None
    median_error: float | None = None
    error_ratio: float | None = None
    late_share: float | None = None
    if len(held_out) < thresholds.minimum_held_out_samples:
        # Checked first because an undersized group has no held-out set at all: with six records the
        # rule would hold out all six and leave the training side empty.
        rejection: RejectionReason | None = RejectionReason.INSUFFICIENT_HELD_OUT
    elif len(training) < thresholds.minimum_training_samples:
        rejection = RejectionReason.INSUFFICIENT_TRAINING
    else:
        durations = [sample.seconds for sample in training]
        expected = _median(durations)
        held_durations = [sample.seconds for sample in held_out]
        median_error = _median([abs(seconds - expected) for seconds in held_durations])
        error_ratio = median_error / expected
        late_share = sum(1 for seconds in held_durations if seconds > expected) / len(
            held_durations
        )
        # Both gates are upper bounds, and an equality passes: the bound is the promise, so a group
        # exactly at it has not broken it.
        if error_ratio > thresholds.maximum_error_ratio:
            rejection = RejectionReason.ERROR_ABOVE_BOUND
        elif late_share > thresholds.maximum_late_share:
            rejection = RejectionReason.LATE_SHARE_ABOVE_BOUND
        else:
            rejection = None
    return TimingEstimateGroup(
        fingerprint=fingerprint,
        training_count=len(training),
        held_out_count=len(held_out),
        unfinished_count=unfinished_count,
        expected_seconds=expected,
        held_out_median_absolute_error_seconds=median_error,
        held_out_median_absolute_error_ratio=error_ratio,
        late_share=late_share,
        published=rejection is None,
        rejection=rejection,
    )


def _malformed_reason(observation: TimingObservation) -> MalformedReason | None:
    """Return the first rule one observation breaks, or `None` when it is usable.

    The rules are applied in the declaration order of `MalformedReason`, so a record that breaks two
    is counted once, under the first, and the accounting stays additive.

    Args:
        observation: Record as its producer stated it.

    Returns:
        The closed reason, or `None` when the record is well formed. `None` says nothing about
        whether the operation finished: an unfinished observation is separately counted.
    """
    if not observation.observation_id.strip():
        return MalformedReason.BLANK_KEY
    fingerprint = observation.fingerprint
    prompt_versions = fingerprint.pins.prompt_versions
    if (
        not fingerprint.model.strip()
        or not fingerprint.pins.policy_version.strip()
        or not prompt_versions
        or any(not version.strip() for version in prompt_versions)
        or fingerprint.pins.output_schema_version < 1
    ):
        return MalformedReason.INCOMPLETE_FINGERPRINT
    if (fingerprint.kind is TimingOperationKind.REVIEW) != (
        fingerprint.review_strategy is not None
    ):
        return MalformedReason.STRATEGY_MISMATCH
    if not _is_aware(observation.admitted_at):
        return MalformedReason.NAIVE_TIMESTAMP
    available = observation.result_available_at
    if available is not None and not _is_aware(available):
        return MalformedReason.NAIVE_TIMESTAMP
    if available is not None and available <= observation.admitted_at:
        return MalformedReason.NON_POSITIVE_DURATION
    return None


def _is_aware(instant: datetime) -> bool:
    """Report whether an instant carries a timezone, so its span with another is unambiguous.

    Args:
        instant: Instant a producer stated.

    Returns:
        True when the instant has a timezone and a resolvable UTC offset.
    """
    return instant.tzinfo is not None and instant.utcoffset() is not None


def _refuse_duplicate_keys(observations: Sequence[TimingObservation]) -> None:
    """Refuse two observations that claim the same identifier, which would make the split ambiguous.

    A blank identifier is not a duplicate candidate: such a record is counted as malformed instead,
    so a producer that emits empty keys still gets its accounting rather than an error.

    Args:
        observations: Records the caller handed over.

    Raises:
        DuplicateObservationError: If a non-blank identifier appears more than once.
    """
    seen: set[str] = set()
    for observation in observations:
        key = observation.observation_id
        if not key.strip():
            continue
        if key in seen:
            raise DuplicateObservationError(f"observation identifier {key!r} is stated twice")
        seen.add(key)


def _median(values: Sequence[float]) -> float:
    """Return the median of a non-empty sequence, averaging the two middle values for an even count.

    This is deliberately the plain two-middle average rather than an interpolation: the estimate is
    a reported figure, and a reader can reconstruct it from the counts the report states.

    Args:
        values: Observed values in seconds, in any order.

    Returns:
        The median as a float.

    Raises:
        ValueError: If the sequence is empty, which the caller's sample minimum already prevents.
    """
    ordered = sorted(values)
    if not ordered:
        raise ValueError("a median needs at least one value")
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _rounded(value: float | None) -> float | None:
    """Round one receipt figure so a regenerated receipt compares exactly.

    Args:
        value: Figure to round, or `None` when the group published nothing.

    Returns:
        The value to six decimal places, or `None`.
    """
    return None if value is None else round(value, 6)
