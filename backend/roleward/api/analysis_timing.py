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

The published profile is optional, versioned and read at startup only
---------------------------------------------------------------------
`profile_document` renders one report's *published* groups as the single file format this module
reads, and `load_timing_profile` is its only reader. Composition calls it once, with the configured
`ROLEWARD_ANALYSIS_TIMING_PATH` and the startup instant, and publishes one immutable
`AnalysisTimingProfile`; no request opens the file, so no request can fail because of it.

The document is one JSON object with exactly five keys, and a version 1 build refuses anything else:

* `format` is `roleward.analysis-timing-profile`, so a calibration receipt or another JSON file can
  never pass for a profile.
* `version` is `1`. A document stating another version is refused rather than partially understood,
  because a later version may mean something this build cannot see.
* `generated_at` is the aware instant the calibration ran. It may be neither in the future nor older
  than `MAXIMUM_PROFILE_AGE_DAYS`, because an estimate describes traffic that has happened.
* `thresholds_status` is the review status of the gate set that published it, so a reader can see
  whether the figures were promoted or are still the experimental candidate set.
* `groups` holds one entry per published fingerprint, with exactly the keys `receipt_document`
  states for a group. Only a `published` entry whose gates already passed — twenty training samples,
  ten held-out samples, a held-out error within 35% and a late share at most 65% — is accepted, so
  an estimate cannot be hand-written into the file past the calibration that justified it.

`ROLEWARD_ANALYSIS_TIMING_PATH` unset or empty means no profile and therefore no estimate anywhere:
the status document publishes no deadline and the countdown keeps its neutral display. To stop
publishing an estimate, unset or empty the value and restart — that is also the rollback. Nothing
stored changes, no schema migrates and no request path reads the file, so disabling the estimate
cannot fail a request; the previous file stays on disk, unused, until an operator removes it.

A profile is refused wholesale rather than partially, with one closed `ProfileRefusal` reason that
names no path, value or byte of the file: a missing, unreadable, oversized, unparseable, wrongly
versioned, malformed or stale document yields no profile, so the surface behaves exactly as it does
with the setting unset. Composition records that one reason once at startup and nothing else.

What a request may see
----------------------
A request sees `profile_estimate(profile, fingerprint)` and nothing else: the expected duration in
seconds for one fingerprint, or `None`. It never sees the file path, the document, a model
identifier, a prompt pin, an observation row, a provider payload or a secret. Matching is exact
equality of the *actual* execution fingerprint — operation kind, execution mode, the resolved model,
the policy and prompt pins, the output schema version and, for a review, the strategy — so a changed
pin, model or strategy finds no entry and no estimate rather than a plausible-looking number
measured under other conditions.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from types import MappingProxyType
from typing import Final, cast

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

#: Marker a timing profile document states, so a receipt or another JSON file never passes for one.
TIMING_PROFILE_FORMAT: Final[str] = "roleward.analysis-timing-profile"

#: The one profile format version this build reads; another version is refused, not reinterpreted.
TIMING_PROFILE_VERSION: Final[int] = 1

#: Longest age a profile may state before it stops describing current traffic, in whole days.
MAXIMUM_PROFILE_AGE_DAYS: Final[int] = 90

#: Largest profile document this build reads, in bytes.
#:
#: The file is operator-authored and holds published groups only, so it is small; the bound keeps a
#: mistaken path to something huge from being read into the process at startup.
MAXIMUM_PROFILE_BYTES: Final[int] = 256 * 1024

#: Most fingerprints one profile may publish, so a mistaken path cannot load an unbounded table.
MAXIMUM_PROFILE_GROUPS: Final[int] = 64

#: Longest expected duration a profile may publish, in seconds.
#:
#: Six hours is far above any observed analysis and far below a figure that could only come from a
#: unit mistake, so a millisecond value is refused rather than displayed as an eleven-day countdown.
MAXIMUM_EXPECTED_SECONDS: Final[float] = 6.0 * 60.0 * 60.0

#: Application state attribute the one composed profile is published on (UX-12).
#:
#: A status route reads the profile this process loaded at startup rather than opening a file per
#: request, so the estimate has one source and a request cannot fail on unreadable configuration.
ANALYSIS_TIMING_PROFILE_ATTRIBUTE: Final[str] = "analysis_timing_profile"

#: Exactly the keys one profile group states, matching `_group_document`.
#:
#: A field a later format adds is refused by this build instead of silently ignored, which is what
#: keeps the version number meaningful.
PROFILE_GROUP_KEYS: Final[frozenset[str]] = frozenset(
    {
        "operation_kind",
        "execution_mode",
        "model",
        "policy_version",
        "prompt_versions",
        "output_schema_version",
        "review_strategy",
        "training_count",
        "held_out_count",
        "unfinished_count",
        "expected_seconds",
        "held_out_median_absolute_error_seconds",
        "held_out_median_absolute_error_ratio",
        "late_share",
        "published",
        "rejection",
    }
)

#: Exactly the keys the profile document itself states.
PROFILE_DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"format", "version", "generated_at", "thresholds_status", "groups"}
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


class ProfileRefusal(StrEnum):
    """Closed reasons a configured timing profile produced no profile, in check order.

    Every reason is a fact about configuration, never about a learner or a request, and the message
    that carries one names no path, no value and no byte of the file, so a startup record can state
    why the estimate is absent without echoing an operator's filesystem.

    Attributes:
        MISSING_FILE: The configured path names no file — a profile that was never installed, or one
            an operator removed without unsetting the variable. The surface is the same as leaving
            the setting unset.
        UNREADABLE: The path exists but cannot be read as a file — a directory, a permission bit or
            a device.
        OVERSIZED: The document is larger than `MAXIMUM_PROFILE_BYTES`, so it is not one of these.
        UNPARSEABLE: The bytes are not UTF-8 JSON.
        WRONG_FORMAT: The document is not a JSON object or does not state the profile format marker,
            so another JSON file never passes for a profile.
        WRONG_VERSION: The document states a format version this build does not read.
        MALFORMED: A key, a type, a value, a gate figure or a fingerprint is not the shape version 1
            defines, including a duplicate fingerprint and an estimate its gates did not publish.
        STALE: The generation instant is in the future or older than `MAXIMUM_PROFILE_AGE_DAYS`, so
            the figures do not describe current traffic.
    """

    MISSING_FILE = "missing_file"
    UNREADABLE = "unreadable"
    OVERSIZED = "oversized"
    UNPARSEABLE = "unparseable"
    WRONG_FORMAT = "wrong_format"
    WRONG_VERSION = "wrong_version"
    MALFORMED = "malformed"
    STALE = "stale"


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
class AnalysisTimingProfile:
    """One startup's published estimates, keyed by the exact fingerprint they were measured on.

    A request sees `estimate_for` and the two provenance members below. It never sees the file the
    profile came from, the document, a model identifier, a prompt pin or an observation row: the
    estimate table is private to this class, and the count of covered fingerprints is the only
    aggregate a startup record may quote.

    Attributes:
        generated_at: Aware instant the calibration that produced these figures ran.
        thresholds_status: Review status of the gate set that published them, so a reader can see
            whether the figures are still the experimental candidate set.
    """

    generated_at: datetime
    thresholds_status: ThresholdStatus
    _estimates: Mapping[TimingFingerprint, float] = field(repr=False)

    def __post_init__(self) -> None:
        """Freeze the estimate table, so no holder can add, change or drop an entry."""
        object.__setattr__(self, "_estimates", MappingProxyType(dict(self._estimates)))

    def estimate_for(self, fingerprint: TimingFingerprint) -> float | None:
        """Return the expected duration published for one exact fingerprint, or `None`.

        Args:
            fingerprint: The operation's actual execution fingerprint — kind, execution mode,
                resolved model, policy and prompt pins, output schema version and review strategy.

        Returns:
            The expected duration in seconds, or `None` when this profile published none for that
            fingerprint. Matching is exact equality of every member, so a changed pin, model or
            strategy finds no entry instead of a figure measured under other conditions.
        """
        return self._estimates.get(fingerprint)

    @property
    def covered_fingerprints(self) -> int:
        """Return how many fingerprints this profile published, for one startup record.

        Returns:
            The number of entries. The identities themselves stay private: no request needs one,
            and a model identifier is exactly what a request must never see.
        """
        return len(self._estimates)


@dataclass(frozen=True, slots=True)
class TimingProfileLoad:
    """The outcome of one composition-time read: a usable profile, or why there is none.

    Attributes:
        profile: The loaded profile, or `None` when the configured file could not provide one.
        refusal: The closed reason no profile was loaded, or `None` when one was. Composition
            records it once at startup and keeps no path, value or document beside it.
    """

    profile: AnalysisTimingProfile | None
    refusal: ProfileRefusal | None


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


def profile_document(
    report: TimingCalibrationReport, *, generated_at: datetime
) -> Mapping[str, object]:
    """Render one report's published groups as the versioned profile file an operator installs.

    Args:
        report: Report `calibrate_timing` produced over vetted observations.
        generated_at: Aware instant this document is generated at, which the loader later bounds.

    Returns:
        The version 1 profile document: the format marker and version, the generation instant, the
        gate set's status and one entry per *published* group, each stating the fingerprint, its
        sample counts, both gate figures and the expected duration. A group that published nothing
        is absent, so a rejected figure can never reach a file by being written out.

    Raises:
        TimingCalibrationError: If `generated_at` carries no timezone, which would make the age the
            loader measures from it ambiguous.
    """
    if not _is_aware(generated_at):
        raise TimingCalibrationError("generated_at must be a timezone-aware instant")
    return {
        "format": TIMING_PROFILE_FORMAT,
        "version": TIMING_PROFILE_VERSION,
        "generated_at": generated_at.isoformat(),
        "thresholds_status": report.thresholds.status.value,
        "groups": [_group_document(group) for group in report.groups if group.published],
    }


def load_timing_profile(path: str | Path, *, now: datetime) -> TimingProfileLoad:
    """Read one configured timing profile at composition time, refusing anything unusable.

    This is the only reader of the profile file. It is called once, at startup, with the operator's
    configured path and the startup instant; no request calls it, so an unreadable or stale document
    degrades the estimate and can never fail a request.

    Args:
        path: File the operator named through `ROLEWARD_ANALYSIS_TIMING_PATH`.
        now: Aware instant the process starts at, which decides whether the document is stale.

    Returns:
        A load holding the profile, or a load holding one closed `ProfileRefusal` reason and no
        profile. Every file, encoding, format, version, shape and staleness problem is a refusal
        rather than a raise: fail closed is the whole contract.

    Raises:
        TimingCalibrationError: If `now` carries no timezone, which would make the age comparison
            ambiguous. That is a composition defect, not a configuration problem.
    """
    if not _is_aware(now):
        raise TimingCalibrationError("now must be a timezone-aware instant")
    target = Path(path)
    try:
        with target.open("rb") as handle:
            # One byte beyond the bound is enough to know the document is too large, so a mistaken
            # path to a database or a log never loads into the process.
            payload = handle.read(MAXIMUM_PROFILE_BYTES + 1)
    except FileNotFoundError:
        return TimingProfileLoad(profile=None, refusal=ProfileRefusal.MISSING_FILE)
    except OSError:
        return TimingProfileLoad(profile=None, refusal=ProfileRefusal.UNREADABLE)
    except ValueError:
        # A path holding a NUL byte cannot be opened at all and raises `ValueError` rather than an
        # `OSError`. Settings refuses that value, so this clause only fires when the loader is
        # called directly — and it still refuses rather than raising, because the contract is fail
        # closed.
        return TimingProfileLoad(profile=None, refusal=ProfileRefusal.UNREADABLE)
    if len(payload) > MAXIMUM_PROFILE_BYTES:
        return TimingProfileLoad(profile=None, refusal=ProfileRefusal.OVERSIZED)
    try:
        document: object = json.loads(payload)
    except UnicodeDecodeError:
        return TimingProfileLoad(profile=None, refusal=ProfileRefusal.UNPARSEABLE)
    except json.JSONDecodeError:
        return TimingProfileLoad(profile=None, refusal=ProfileRefusal.UNPARSEABLE)
    parsed = _profile_from(document, now=now)
    if isinstance(parsed, ProfileRefusal):
        return TimingProfileLoad(profile=None, refusal=parsed)
    return TimingProfileLoad(profile=parsed, refusal=None)


def profile_estimate(
    profile: AnalysisTimingProfile | None, fingerprint: TimingFingerprint
) -> float | None:
    """Return the expected duration one composed profile publishes for a fingerprint, or `None`.

    Args:
        profile: Profile the application composed at startup, or `None` when the setting is unset,
            empty or was refused.
        fingerprint: The waiting operation's actual execution fingerprint.

    Returns:
        The expected duration in seconds, or `None` when there is no profile, no entry for that
        fingerprint, or an entry whose pins do not match. A caller therefore needs no branch of its
        own: "no estimate anywhere" is one answer, not two.
    """
    return None if profile is None else profile.estimate_for(fingerprint)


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


def _profile_from(document: object, *, now: datetime) -> AnalysisTimingProfile | ProfileRefusal:
    """Parse one decoded profile document into a profile, or name why it is refused.

    The checks run from the document's identity outwards — shape, format marker, version, age, gate
    status, then each group — so a document that is wrong in several ways reports the fact a reader
    acts on first rather than a defect inside a document that is not a current profile at all.

    Args:
        document: Value `json.loads` produced from the configured file.
        now: Aware startup instant the age bound is measured from.

    Returns:
        The profile when the whole document matches version 1, otherwise the closed refusal reason.
        A document with zero groups is valid and predicts nothing, which is the same surface a
        deployment gets from leaving the setting unset.
    """
    mapping = _mapping(document)
    if mapping is None:
        return ProfileRefusal.WRONG_FORMAT
    if frozenset(mapping) != PROFILE_DOCUMENT_KEYS:
        return ProfileRefusal.MALFORMED
    if mapping["format"] != TIMING_PROFILE_FORMAT:
        return ProfileRefusal.WRONG_FORMAT
    if _integer(mapping["version"]) != TIMING_PROFILE_VERSION:
        return ProfileRefusal.WRONG_VERSION
    generated_at = _instant(mapping["generated_at"])
    if generated_at is None:
        return ProfileRefusal.MALFORMED
    # A figure describes waits that have already happened, so a document from the future or from
    # before the age bound is refused whatever it holds rather than published as current.
    if generated_at > now or now - generated_at > timedelta(days=MAXIMUM_PROFILE_AGE_DAYS):
        return ProfileRefusal.STALE
    thresholds_status = _enum_value(ThresholdStatus, mapping["thresholds_status"])
    if thresholds_status is None:
        return ProfileRefusal.MALFORMED
    groups = _sequence(mapping["groups"])
    if groups is None or len(groups) > MAXIMUM_PROFILE_GROUPS:
        return ProfileRefusal.MALFORMED
    estimates: dict[TimingFingerprint, float] = {}
    for group in groups:
        entry = _profile_entry(group)
        if entry is None:
            return ProfileRefusal.MALFORMED
        fingerprint, expected_seconds = entry
        if fingerprint in estimates:
            # Two entries for one fingerprint would make the lookup ambiguous, so the document is
            # refused rather than resolved by whichever entry happened to come first.
            return ProfileRefusal.MALFORMED
        estimates[fingerprint] = expected_seconds
    return AnalysisTimingProfile(
        generated_at=generated_at,
        thresholds_status=thresholds_status,
        _estimates=estimates,
    )


def _profile_entry(value: object) -> tuple[TimingFingerprint, float] | None:
    """Parse one group entry into the fingerprint and duration it publishes, or `None`.

    An entry has to state the gates the calibration already applied, not merely a duration: only a
    `published` group whose sample counts and held-out figures satisfy the candidate bounds is
    accepted, so an estimate cannot be hand-written past the calibration that justified it.

    Args:
        value: One member of the document's `groups` list.

    Returns:
        The fingerprint and its expected duration, or `None` when the entry is not a group version 1
        accepts as eligible.
    """
    group = _mapping(value)
    if group is None or frozenset(group) != PROFILE_GROUP_KEYS:
        return None
    fingerprint = _fingerprint(group)
    if fingerprint is None:
        return None
    if group["published"] is not True or group["rejection"] is not None:
        return None
    training_count = _integer(group["training_count"])
    held_out_count = _integer(group["held_out_count"])
    unfinished_count = _integer(group["unfinished_count"])
    if training_count is None or training_count < MINIMUM_TRAINING_SAMPLES:
        return None
    if held_out_count is None or held_out_count < MINIMUM_HELD_OUT_SAMPLES:
        return None
    if unfinished_count is None or unfinished_count < 0:
        return None
    raw_error_seconds = group["held_out_median_absolute_error_seconds"]
    if raw_error_seconds is not None:
        error_seconds = _number(raw_error_seconds)
        if error_seconds is None or error_seconds < 0.0:
            return None
    error_ratio = _number(group["held_out_median_absolute_error_ratio"])
    late_share = _number(group["late_share"])
    if error_ratio is None or not 0.0 <= error_ratio <= MAXIMUM_MEDIAN_ABSOLUTE_ERROR_RATIO:
        return None
    if late_share is None or not 0.0 <= late_share <= MAXIMUM_LATE_SHARE:
        return None
    expected_seconds = _number(group["expected_seconds"])
    if expected_seconds is None or not 0.0 < expected_seconds <= MAXIMUM_EXPECTED_SECONDS:
        return None
    return fingerprint, expected_seconds


def _fingerprint(group: Mapping[str, object]) -> TimingFingerprint | None:
    """Parse the fingerprint members one group entry states, or `None` when they are incomplete.

    Args:
        group: Group entry whose keys already match `PROFILE_GROUP_KEYS`.

    Returns:
        The fingerprint, or `None` for a blank model or policy, an empty or blank prompt-version
        list, a non-positive output schema version, or a strategy that contradicts the operation
        kind. Values are kept exactly as stated and never folded: the lookup is exact equality
        against a run's real fingerprint, so normalising here would match a different run.
    """
    kind = _enum_value(TimingOperationKind, group["operation_kind"])
    execution_mode = _enum_value(ExecutionMode, group["execution_mode"])
    model = _non_blank_text(group["model"])
    policy_version = _non_blank_text(group["policy_version"])
    output_schema_version = _integer(group["output_schema_version"])
    raw_versions = _sequence(group["prompt_versions"])
    if (
        kind is None
        or execution_mode is None
        or model is None
        or policy_version is None
        or output_schema_version is None
        or output_schema_version < 1
        or not raw_versions
    ):
        return None
    prompt_versions: list[str] = []
    for raw_version in raw_versions:
        prompt_version = _non_blank_text(raw_version)
        if prompt_version is None:
            return None
        prompt_versions.append(prompt_version)
    raw_strategy = group["review_strategy"]
    review_strategy: Strategy | None
    if kind is TimingOperationKind.JOB:
        # A job has no children, so a job entry naming a strategy describes a run that cannot exist.
        if raw_strategy is not None:
            return None
        review_strategy = None
    else:
        declared = _enum_value(Strategy, raw_strategy)
        if declared is None:
            return None
        review_strategy = declared
    return TimingFingerprint(
        kind=kind,
        execution_mode=execution_mode,
        model=model,
        pins=PromptPins(
            policy_version=policy_version,
            prompt_versions=tuple(prompt_versions),
            output_schema_version=output_schema_version,
        ),
        review_strategy=review_strategy,
    )


def _enum_value[EnumT: StrEnum](enum_type: type[EnumT], value: object) -> EnumT | None:
    """Parse one closed value from a decoded document, or `None` when it is not a member.

    Args:
        enum_type: Closed enum the document has to name a member of.
        value: Decoded value, which JSON may have made a number, a list or `null`.

    Returns:
        The matching member, or `None` when the value is not a string the enum defines.
    """
    if not isinstance(value, str):
        return None
    try:
        return enum_type(value)
    except ValueError:
        return None


def _mapping(value: object) -> dict[str, object] | None:
    """Narrow one decoded value to a JSON object with text keys, or `None`.

    Args:
        value: Value decoded from JSON, which is a `dict` only for an object.

    Returns:
        The same object viewed as a `str`-keyed mapping, or `None` when the value is not an object.
        A JSON object's keys are always text, so the cast states the fact `json` already guarantees
        rather than legitimising an unchecked shape.
    """
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _sequence(value: object) -> list[object] | None:
    """Narrow one decoded value to a JSON array, or `None` when it is anything else.

    Args:
        value: Value decoded from JSON.

    Returns:
        The same array viewed as a list of opaque members, or `None` when the value is not an array.
    """
    if not isinstance(value, list):
        return None
    return cast("list[object]", value)


def _non_blank_text(value: object) -> str | None:
    """Return one decoded value as the text it states, or `None` when it is blank or not text.

    Args:
        value: Value decoded from JSON.

    Returns:
        The text unchanged when it holds a non-space character, otherwise `None`. The value is never
        trimmed: a fingerprint is compared exactly, so altering it here would match another run.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    return value


def _integer(value: object) -> int | None:
    """Return one decoded value as an integer, or `None` for anything else.

    Args:
        value: Value decoded from JSON.

    Returns:
        The integer, or `None`. `bool` is refused deliberately: it is an `int` subclass, and a
        boolean where a count belongs is a different format, not a count of zero or one. A float is
        refused too, so a decoded `1.5` never silently becomes a count of one.
    """
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value


def _number(value: object) -> float | None:
    """Return one decoded value as a finite float, or `None` when it is not a usable number.

    Args:
        value: Value decoded from JSON, which may be an integer, a float, a boolean or another
            type entirely.

    Returns:
        The value as a float, or `None` for a non-number and for a non-finite one. Python's JSON
        reader accepts `NaN` and `Infinity`, so finiteness is checked here rather than assumed.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _instant(value: object) -> datetime | None:
    """Parse one decoded value as an ISO-8601 instant that carries a timezone, or `None`.

    Args:
        value: Value decoded from JSON, expected as the text `datetime.isoformat()` writes.

    Returns:
        The aware instant, or `None` for a non-text value, an unparseable one or a naive one whose
        age would be ambiguous.
    """
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if _is_aware(parsed) else None
