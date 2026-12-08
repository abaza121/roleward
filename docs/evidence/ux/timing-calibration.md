# UX-05 · Offline timing calibration receipt

**Status:** synthetic evidence for a candidate threshold set; owner review not claimed.
**Base commit:** `aff2164afbb92c27d480e0fc83770722f08dc59f` (lane E, branch `ux-e`), clean tree.
**Card:** UX-05 records this receipt; the calibration itself lives in
[`analysis_timing.py`](../../../backend/roleward/api/analysis_timing.py) and its invariants in
[`test_analysis_timing.py`](../../../backend/tests/invariants/test_analysis_timing.py).

## Scope

This note records one offline calibration: typed, pure code that turns comparable timing
observations into an expected duration, and publishes that duration only when held-out evidence
supports it. The aggregate block below was computed over synthetic observations only. No live
provider was contacted, no real analysis run was measured, no learner data is present, and no
deployment configuration changed.

The estimate is optional metadata. It never influences a stage, a dispatch, an ordering or a
completion: the module holds no queue, worker, store or transport, and nothing reads the value back
into the analysis lifecycle. A rejected, undersized or unknown group answers `None`, so the
interface falls back to elapsed time rather than to a number no held-out sample supported.

## How to reproduce

From `backend/`:

```sh
uv run pytest tests/invariants/test_analysis_timing.py -q
uv run python -c "from tests.invariants.test_analysis_timing import receipt_json; print(receipt_json())"
```

The first command runs the invariant suite, including the test that parses this note and compares its
aggregate block with the document the module computes for the same synthetic observations. The second
prints that document, so a change to the split, a gate or the accounting shows up as a diff here
rather than as an unexplained number. `uv run ruff check roleward/api/analysis_timing.py
tests/invariants/test_analysis_timing.py` and `uv run mypy roleward/api/analysis_timing.py` are clean
at this commit.

## Assumptions

1. **The measured span is the wait a learner experiences.** Duration is wall time from admission to a
   *verified* result — after validation and commit — so it includes queueing, the provider call, a
   repair attempt and verification. The instant the first token arrived, or the instant a row was
   written, is deliberately not the measurement.
2. **Only an identical fingerprint shares a group.** A group is the operation kind (`job` or
   `review`), the execution mode (an inline start request or a queued run a worker claims), the
   resolved model identifier, the recorded pins (policy version, the ordered prompt versions used, and
   the output schema version) and, for a review, the execution strategy its children ran under.
   Nothing is normalised or matched by prefix, so a duration measured under one set of pins can never
   widen another group's estimate.
3. **Twenty training and ten held-out samples are the floor, not a target.** Below either minimum the
   group reports counts and a rejection instead of a median; the receipt's noisy group shows that
   meeting the floor is necessary and not sufficient.
4. **The split is chronological and deterministic.** Within a group, usable observations are sorted by
   `(admitted_at, observation_id)` — a total order derived from each record, never from the order the
   caller handed them over — and the newest ten are held out. The estimate is the training median, so
   it describes the past; the gates are measured against the newest traffic, so drift after the split
   cannot hide inside the estimate.
5. **Publication needs both gates.** A group publishes only when its held-out median absolute error is
   within 35% of the estimate and its late share — the fraction of held-out observations slower than
   the estimate — is at most 65%. Both are upper bounds, so a group exactly at 35% publishes.
6. **Unfinished and malformed records are counted, never used.** An operation with no verified result
   is unfinished. A record that contradicts itself — a blank key, an incomplete fingerprint, a review
   strategy that does not match the kind, a naive timestamp, a result at or before admission — is
   malformed, counted under the first rule it broke and dropped rather than repaired, because
   repairing a record would invent a timing its producer never stated.
7. **The thresholds are a candidate set and stay experimental.** 20 training samples, 10 held-out
   samples, a 35% error bound and a 65% late-share bound are stated before any measurement, were not
   fitted to live traffic, and carry `experimental` status in the module. Promoting them to live use
   needs its own review against live observations.
8. **Nothing here is a live result.** The figures below describe synthetic observations with chosen
   durations. They demonstrate the gates, the split and the accounting; they say nothing about how
   long a real analysis takes.

## Candidate threshold set

The values below are the single set the module ships, defined before any measurement and never fitted
to live traffic. `CANDIDATE_THRESHOLDS` carries them with `experimental` status, and promoting them to
live use needs its own review against live observations.

| Gate | Candidate value | Why it is conservative |
| --- | --- | --- |
| Training samples | 20 | A median over fewer observations moves with one outlier |
| Held-out samples | 10 | Fewer cannot show whether a forecast holds on newer traffic |
| Held-out median absolute error | at most 35% of the estimate | A countdown off by more than a third is not an estimate |
| Late share | at most 65% of held-out samples | A countdown that usually expires while work continues misleads |

## Synthetic aggregates

The synthetic set holds one calm review group, one noisy job group, two unfinished observations in
each group (four in total) and one malformed record per rule (five in total).

```json
{
  "document": "synthetic timing calibration receipt",
  "experimental": true,
  "split": "sort each group by (admitted_at, observation_id); the newest minimum_held_out_samples are held out and every older observation is training",
  "thresholds": {
    "minimum_training_samples": 20,
    "minimum_held_out_samples": 10,
    "maximum_error_ratio": 0.35,
    "maximum_late_share": 0.65
  },
  "observations": {
    "unfinished": 4,
    "malformed": 5,
    "malformed_by_reason": {
      "blank_key": 1,
      "incomplete_fingerprint": 1,
      "strategy_mismatch": 1,
      "naive_timestamp": 1,
      "non_positive_duration": 1
    }
  },
  "groups": [
    {
      "operation_kind": "job",
      "execution_mode": "queued",
      "model": "synthetic/model-alpha",
      "policy_version": "synthetic/job-policy/v1",
      "prompt_versions": [
        "synthetic/advert-extraction/v1"
      ],
      "output_schema_version": 1,
      "review_strategy": null,
      "training_count": 20,
      "held_out_count": 10,
      "unfinished_count": 2,
      "expected_seconds": 490.0,
      "held_out_median_absolute_error_seconds": 390.0,
      "held_out_median_absolute_error_ratio": 0.795918,
      "late_share": 0.5,
      "published": false,
      "rejection": "error_above_bound"
    },
    {
      "operation_kind": "review",
      "execution_mode": "queued",
      "model": "synthetic/model-alpha",
      "policy_version": "synthetic/review-policy/v1",
      "prompt_versions": [
        "synthetic/advert-extraction/v1",
        "synthetic/candidate-extraction/v1",
        "synthetic/gap-classification/v1"
      ],
      "output_schema_version": 1,
      "review_strategy": "two_way",
      "training_count": 20,
      "held_out_count": 10,
      "unfinished_count": 2,
      "expected_seconds": 790.0,
      "held_out_median_absolute_error_seconds": 25.0,
      "held_out_median_absolute_error_ratio": 0.031646,
      "late_share": 0.6,
      "published": true,
      "rejection": null
    }
  ],
  "selection_bias": [
    "unfinished_excluded",
    "malformed_excluded",
    "newest_is_held_out"
  ]
}
```

Read as evidence, the block says three things. The calm review group clears both gates: its training
median is 790 s, its held-out median absolute error is 25 s (3.2% of the estimate) and 6 of its 10
held-out observations were slower than the estimate. The noisy job group has the same sample counts
and still publishes nothing: its held-out median absolute error is 390 s, 79.6% of its 490 s
estimate, so enough samples were not enough. The accounting sits beside both groups rather than
inside a footnote: four unfinished observations are counted and excluded, and five malformed records
are counted under five separate rules.

## Selection bias

Every report carries this disclosure so a reader is never shown an estimate without its limits.

- **`unfinished_excluded`.** Work that never reached a verified result is counted but not measured, so
  an estimate describes finishes. Slow, abandoned or still-running work is invisible to it, which
  biases any published estimate towards the runs that completed.
- **`malformed_excluded`.** Records that contradicted themselves are dropped, not repaired, so the
  sample is the clean subset of what a producer stated. A producer whose records are systematically
  defective therefore contributes less evidence than its volume suggests.
- **`newest_is_held_out`.** The held-out set is the newest traffic, so the gates measure a forecast
  forward in time. A provider, model or prompt change after the split invalidates the estimate until a
  new group has enough samples; a fingerprint change produces a different group rather than a silent
  reuse.

Two further biases bound the claim and are not features of the method. The sample is whoever the
caller vetted, so a filtered population yields a filtered estimate; and the synthetic figures in this
note are chosen, so they prove the gates work, not that any real analysis takes 790 seconds.

## What this does not license

No live promotion, no production default and no claim about real latency. The threshold set is
experimental and promoting it needs its own review against live observations with an explicit budget.
The estimate remains optional metadata: it may be displayed, and a missing one means elapsed time,
never a substituted default. No observation recorded here is real, and none of the published figures
identifies a learner, a journey, a source or a machine.
