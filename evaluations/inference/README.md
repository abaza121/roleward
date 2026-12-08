# Inference benchmark reports

This directory holds the inference benchmark's inputs and this page defines the one report shape
every comparison publishes. The module is
[`backend/roleward/dev/inference_report.py`](../../backend/roleward/dev/inference_report.py); it is
developer tooling, so nothing reachable from a learner route imports it. It reads no clock except
the one it is given, opens no socket, calls no provider and reads no database.

The rules it enforces, which the offline examples below follow and
`tests/invariants/test_infer_report.py` proves:

- Durations are monotonic milliseconds per phase, derived from an injected nanosecond clock. A phase
  that did not complete — never entered, still running when the run failed, or a first delta a
  buffered transport cannot show — is `null`, never `0`.
- Usage is `null` when the provider did not report it, and `spend_known` says whether
  `spend_micros` is an amount. A measured zero stays `0`: a scripted replay spends nothing.
- A failed or interrupted run stays a row and stays in its arm's completion rate; it contributes no
  latency. The 95th percentile is withheld below 20 completed samples per arm and reports
  `"p95_reason": "sample_too_small"` instead.
- Paired deltas use only case ids completed in both arms and publish the raw pairs and their median.
  No significance test, no confidence interval and no model judgement is made anywhere.
- A row has a closed field set. There is no field for a prompt, a source excerpt, learner data, a
  provider URL, reasoning text or a credential; the only free text is a short single-line reviewer
  note that refuses a URL or a credential shape.
- A scripted row is `"scripted": true` and can never be `"live_disposition": "measured"`.

## Report document

`report_document(rows)` returns the `document` marker, `schema_version` and every row, sorted by
`(case_id, variant, sample_index, transport)` with every object key sorted. Two runs over the same
rows serialise to the same bytes.

| Field | Meaning |
| --- | --- |
| `case_id`, `case_version` | Case and frozen version from `analysis-manifest.json`. |
| `variant` | Variant label, for example `baseline` or `diagnostic`. |
| `strategy` | `baseline`, `serial` or `two_task`. |
| `transport` | `buffered`, or `streaming` for the visible first-delta diagnostic. |
| `outcome` | `complete`, `partial`, `needs_input`, `failed` or `interrupted`. |
| `scripted` | True when the row replays recorded material instead of calling a provider. |
| `live_disposition`, `unmeasured_reason` | `measured`, or `unmeasured` with one closed reason: `no_live_approval`, `budget_exhausted`, `capability_unsupported`, `inconclusive`, `not_attempted` or `scripted_replay`. |
| `timings` | One whole millisecond count or `null` per phase. |
| `usage` | `input_tokens`, `cached_tokens`, `output_tokens`, `reasoning_tokens` and `spend_micros` in integer micro-USD, each `null` when unknown, plus `spend_known`. |
| `counts` | `schema_failures`, `coverage_failures`, `span_failures`, `skill_failures`, `citation_failures`, `retries`, `timeouts` and `rate_limited`. |
| `sample_index` | Zero-based repetition of the case in the variant. |
| `notes` | Empty, or a short single-line reviewer note. |

The phases, in pipeline order, are `click_to_pending`, `click_to_ack`, `queue`, `cold_probe`,
`request_to_first_delta`, `provider_completion`, `validating`, `commit` and `click_to_rendered`.
`click_to_rendered` is the comparison unit. `request_to_first_delta` is the provider request to the
first non-empty answer-content delta, so empty deltas, role-only chunks, heartbeats and reasoning
fields do not count towards it.

## Example document

Below is the exact output of `report_document` over three rows: a scripted baseline that completed
on the buffered transport, a scripted baseline that timed out, and a live streaming row that was
never measured because no live approval exists. The figures are scripted replay values, not live
measurements, and none of them may be cited as a speed claim.

```json
{
  "document": "roleward.inference-report",
  "rows": [
    {
      "case_id": "analysis-001",
      "case_version": 1,
      "counts": {
        "citation_failures": 0,
        "coverage_failures": 0,
        "rate_limited": 0,
        "retries": 0,
        "schema_failures": 0,
        "skill_failures": 0,
        "span_failures": 0,
        "timeouts": 0
      },
      "live_disposition": "unmeasured",
      "notes": "",
      "outcome": "complete",
      "sample_index": 0,
      "scripted": true,
      "strategy": "baseline",
      "timings": {
        "click_to_ack": 9,
        "click_to_pending": 3,
        "click_to_rendered": 651,
        "cold_probe": null,
        "commit": 7,
        "provider_completion": 620,
        "queue": 2,
        "request_to_first_delta": null,
        "validating": 11
      },
      "transport": "buffered",
      "unmeasured_reason": "scripted_replay",
      "usage": {
        "cached_tokens": null,
        "input_tokens": 812,
        "output_tokens": 366,
        "reasoning_tokens": null,
        "spend_known": true,
        "spend_micros": 0
      },
      "variant": "baseline"
    },
    {
      "case_id": "analysis-001",
      "case_version": 1,
      "counts": {
        "citation_failures": 0,
        "coverage_failures": 0,
        "rate_limited": 0,
        "retries": 0,
        "schema_failures": 0,
        "skill_failures": 0,
        "span_failures": 0,
        "timeouts": 0
      },
      "live_disposition": "unmeasured",
      "notes": "",
      "outcome": "failed",
      "sample_index": 0,
      "scripted": false,
      "strategy": "serial",
      "timings": {
        "click_to_ack": null,
        "click_to_pending": null,
        "click_to_rendered": null,
        "cold_probe": null,
        "commit": null,
        "provider_completion": null,
        "queue": null,
        "request_to_first_delta": null,
        "validating": null
      },
      "transport": "streaming",
      "unmeasured_reason": "no_live_approval",
      "usage": {
        "cached_tokens": null,
        "input_tokens": null,
        "output_tokens": null,
        "reasoning_tokens": null,
        "spend_known": false,
        "spend_micros": null
      },
      "variant": "diagnostic"
    },
    {
      "case_id": "analysis-002",
      "case_version": 1,
      "counts": {
        "citation_failures": 0,
        "coverage_failures": 0,
        "rate_limited": 0,
        "retries": 1,
        "schema_failures": 0,
        "skill_failures": 0,
        "span_failures": 0,
        "timeouts": 1
      },
      "live_disposition": "unmeasured",
      "notes": "",
      "outcome": "failed",
      "sample_index": 0,
      "scripted": true,
      "strategy": "baseline",
      "timings": {
        "click_to_ack": 10,
        "click_to_pending": 4,
        "click_to_rendered": null,
        "cold_probe": null,
        "commit": null,
        "provider_completion": null,
        "queue": 2,
        "request_to_first_delta": null,
        "validating": null
      },
      "transport": "buffered",
      "unmeasured_reason": "scripted_replay",
      "usage": {
        "cached_tokens": null,
        "input_tokens": null,
        "output_tokens": null,
        "reasoning_tokens": null,
        "spend_known": false,
        "spend_micros": null
      },
      "variant": "baseline"
    }
  ],
  "schema_version": 1
}
```

Three details in it are deliberate. The completed buffered row has
`"request_to_first_delta": null`, because a buffered transport cannot show a first delta; a `0`
there would claim a measurement that was never taken. The scripted rows are `"unmeasured"` with
`"unmeasured_reason": "scripted_replay"`, so a replay can never read as a live measurement. And the
live row states `"unmeasured_reason": "no_live_approval"` with unknown usage throughout, which is
how the card records an unavailable live run without inventing a number.

## Arm summaries and pairing

`summarise(rows)` groups every row by `(variant, transport)` and returns, per arm, the attempt count,
the completed count, the completion rate, the median `click_to_rendered` over completed attempts,
and the 95th percentile only when at least 20 completed samples exist. Over the three rows above:

```json
[
  {
    "completed_count": 1,
    "completion_rate": 0.5,
    "p50_ms": 651,
    "p95_ms": null,
    "p95_reason": "sample_too_small",
    "sample_count": 2,
    "transport": "buffered",
    "variant": "baseline"
  },
  {
    "completed_count": 0,
    "completion_rate": 0.0,
    "p50_ms": null,
    "p95_ms": null,
    "p95_reason": "sample_too_small",
    "sample_count": 1,
    "transport": "streaming",
    "variant": "diagnostic"
  }
]
```

Both arms are far below the 20-sample tail threshold, so no p95 is reported. `paired_delta(rows_a,
rows_b)` then returns the cases completed in both arms, each with both raw latencies and
`arm_b_ms - arm_a_ms`, plus their median; a case failed in either arm is not paired.

## Commands

```bash
cd backend
uv run pytest tests/invariants/test_infer_report.py -q
uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted
```

The second command is the offline benchmark INF-C04 adds; it produces the rows above from the
scripted replay and writes them to an isolated report path. Until a live run is separately approved
with a budget cap, every live row in a report carries `"live_disposition": "unmeasured"` and the
reason it was not measured, and no figure here becomes a promotion claim (plan §4).

## Scripted benchmark entry point

Run both labelled case families offline, without a provider, credential or network call:

```bash
cd backend
uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted
uv run python -m roleward.dev benchmark-inference --scenario learning --mode scripted
```

Scripted output is synthetic: it is unmeasured for live latency, every row is `"scripted": true` and
`"live_disposition": "unmeasured"`, and no configuration can be promoted from it.

## Current analysis comparison disposition

The analysis comparison over the six `analysis-001`…`analysis-006` cases is **`unmeasured`**, with
the specific reason `no_live_approval_for_analysis_comparison`. The default under measurement —
serial Review, `v3` analyst prompts, `default` reasoning and the buffered transport — is unchanged.
The reproducible offline receipt, its case and configuration pins, its scripted figures, the live
follow-up command and the promotion gate are at
[docs/evidence/inference/analysis-comparison.md](../../docs/evidence/inference/analysis-comparison.md).

Four rules follow from that disposition:

- The only analysis figures that exist are scripted: six completed rows, a measured zero spend, a
  p50 taken from a fixed scripted clock and a p95 withheld as `sample_too_small`. None of them is a
  latency, cost or token result.
- A scripted row can never promote anything, whatever its figures look like: `assess_promotion` adds
  `scripted_only` to a comparison that is not live.
- Scripted and live rows are never mixed in one paired claim. A pair is scored from two live arms on
  the same transport and the same recorded temperature; a scripted replay is a separate row set that
  states its own disposition, and no median, completion rate or delta may be computed across the
  two.
- No promotion, default change or CP-INFER-3 signoff is implied by this page or by that receipt.
