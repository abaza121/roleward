# Scripted analysis comparison — INF-C07 receipt

- **Card:** INF-C07 (dependencies INF-C06 `ff97b24` and INF-A06 `ee45cf5`, both merged).
- **Lane / branch:** D — Scope and splitting, branch `lr-d`.
- **Recorded at:** head `21417f8` (clean tree, integration base). The evidence commit adds only the
  two allowlisted files on top; `git show --name-only HEAD` names exactly them.
- **Harness:** [`backend/roleward/dev/benchmark_inference.py`](../../../backend/roleward/dev/benchmark_inference.py)
  — `--scenario analysis`, the scripted `ReplayGateway`, `ScriptedClock`, the caps
  (`--max-calls`, `--max-spend-micros`, `--max-elapsed-ms`, `--i-approve-live-spend`) and the
  scripted/live gates.
- **Scoring:** [`backend/roleward/dev/inference_report.py`](../../../backend/roleward/dev/inference_report.py)
  — `summarise`, `paired_delta`, `promotion_baseline`, `assess_promotion`; the comparison
  document is `comparison_document` in the harness module.
- **Registry:** `evaluations/inference/analysis-manifest.json` and `analysis-expectations.json`
  (six cases, version 1, synthetic), unchanged by this card.

## What this receipt is, and what it is not

It is one page a reviewer can read before deciding whether an analysis comparison is worth
measuring: the exact reproduction commands, the case and configuration pins, the scripted run's
figures, the live disposition with its reason, the command that would follow up, and the gate C06
would apply to a result.

It is **not** a measured comparison. Every benchmark figure in this receipt, apart from the
adjacent owner-approved experiment in its own section, comes from **one scripted replay**: the six
reviewed expectation entries answered back through the benchmark's replay gateway, with a
deterministic clock. No provider was called, no credential was read and no spend was incurred.
**No live latency, token or cost figure for the analysis cases exists at this head**, and nothing
here is a promotion, a default change, an ADR amendment or a CP-INFER-3 signoff.

## Reproduction commands

Both are offline. Run from `backend/`:

```sh
PYTHONIOENCODING=utf-8 uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted
PYTHONIOENCODING=utf-8 uv run pytest tests/invariants/test_infer_benchmark.py tests/invariants/test_infer_report.py -q
```

The first prints one machine-readable summary line and exits `0`:

```json
{"admitted_calls": 6, "cases": 6, "completed": 6, "failed": 0, "mode": "scripted", "p95_reasons": ["sample_too_small"], "probe_mode": "unmeasured", "reasoning_effort": "default", "reasoning_support": true, "report": null, "rows": 6, "scenario": "analysis", "scripted": true, "spent_micros": 0, "transport": "buffered", "unmeasured": 6, "variant": "baseline"}
```

The second passes **38 tests**. Neither command writes a file; a report is published only when
`--report PATH` is given, and then only to a new file outside `.git`, `tests` and every fixture.

The summary line carries counts, not the arm's median, so the p50 below comes from the same run
through `summarise` — the function the summary line itself calls for its p95 reasons:

```sh
PYTHONIOENCODING=utf-8 uv run python - <<'PY'
import json

from roleward.dev.benchmark_inference import (
    DEFAULT_CASES_ROOT, BenchmarkRequest, Mode, Scenario, ScriptedClock, Transport, Variant,
    _gateway_for, run_benchmark,
)
from roleward.dev.inference_report import summarise

request = BenchmarkRequest(
    scenario=Scenario.ANALYSIS, mode=Mode.SCRIPTED, variant=Variant.BASELINE,
    transport=Transport.BUFFERED, report_path=None, max_calls=None,
    max_spend_micros=None, live_approved=False,
)
run = run_benchmark(
    request, cases_root=DEFAULT_CASES_ROOT, clock=ScriptedClock(),
    gateway=_gateway_for(request, DEFAULT_CASES_ROOT),
)
print(json.dumps([arm.to_dict() for arm in summarise(run.rows)], sort_keys=True))
PY
```

which prints, unchanged:

```json
[{"completed_count": 6, "completion_rate": 1.0, "p50_ms": 11, "p95_ms": null, "p95_reason": "sample_too_small", "sample_count": 6, "transport": "buffered", "variant": "baseline"}]
```

A reader can confirm the median from the report file alone: `--report PATH` writes the same rows,
and all six completed `click_to_rendered` values are `11`.

## The six cases and their pins

All six are version `1`, synthetic, and drawn from two frozen pairs; `analysis-003` and
`analysis-006` are the focused counterparts of `analysis-002` and `analysis-004`.

| Case | Version | Kind | Inputs | Pairing | Split | Coverage tags |
| --- | --- | --- | --- | --- | --- | --- |
| `analysis-001` | 1 | `job` | job only | `backend.api-senior.profile-2` | tuning | `ambiguous`, `long` |
| `analysis-002` | 1 | `review` | job, candidate | `backend.api-senior.profile-2` | tuning | `contradictory`, `long` |
| `analysis-003` | 1 | `review` | job, candidate | `backend.api-senior.profile-2` | tuning | `ambiguous`, `wrong_scope` |
| `analysis-004` | 1 | `job` | job only | `gameplay.unreal-multiplayer.profile-3` | held_out | `ambiguous`, `short` |
| `analysis-005` | 1 | `review` | job, candidate | `gameplay.unreal-multiplayer.profile-3` | held_out | `sparse`, `wrong_scope` |
| `analysis-006` | 1 | `job` | job only | `gameplay.unreal-multiplayer.profile-3` | held_out | `short`, `wrong_scope` |

Three cases are job extraction and three are candidate review. The registry splits them into three
tuning cases and three held-out cases, so no case is in both sets. Neither registry document changed
in this card, and the expectation document covers exactly these case and version pairs.

Configuration pins, as the code at this head states them:

| Pin | Value | Where |
| --- | --- | --- |
| Analyst prompt version (current default) | `v3` | `ANALYST_PROMPT_VERSION` |
| Prompt version a scripted row records | `v1` | `REPLAY_PROMPT_VERSION` (the replay's own label) |
| Model a scripted row records | `scripted-benchmark-replay` | `REPLAY_MODEL`; not a provider provenance |
| Pinned live model | `zai-org/glm-5.3-flash` | ADR-013 decision 1 (D-19) |
| Output contracts | `JobAnalystProposal` (job), `CandidateAnalystProposal` (review) | prompt registry; output schema version 1 and `analysis-policy-v1` unchanged by v3 |
| Analysis policy | `analysis-policy-v1` | the policy pin in the job and candidate analysis runtime |
| Replay label schema | `AnalysisReplay` | the benchmark's own replay label model, not a product proposal schema |
| Reasoning policy | `default` (the member is omitted from the request) | `--reasoning-effort default` |
| Transport | `buffered` | `--transport buffered`; `request_to_first_delta` therefore `null` |
| Review strategy (current default) | serial | `analysis_review_two_way_enabled` is `False` |
| Generation limits | 65,536 output tokens, 8,000 context tokens, 0 repairs | `GENERATION_LIMITS` |

The output ceiling is the ADR-013 amended live ceiling, not Engine Spec section 4.4's original
2,000-token figure; ADR-013 records that deviation and this receipt neither restates nor changes it.

## Scripted results

One run, one arm (`baseline` on `buffered`), six attempts, one sample per case (`sample_index` `0`):

| Figure | Value | Source |
| --- | --- | --- |
| Sample count | **6** | `summarise` |
| Completed | **6** | `summarise` |
| Completion rate | **1.0** | `summarise` |
| p50 `click_to_rendered` | **11 ms** | `summarise` |
| p95 `click_to_rendered` | **withheld**, `p95_reason: "sample_too_small"` | 6 completed samples against the 20-sample floor |
| Spend | **0 micro-USD**, `spend_known: true` | a replay spends nothing; a measured zero, not an unknown |
| Admitted calls | **6** | one call per case, no repair |
| Unmeasured rows | **6** | every row |

Every row is `outcome: "complete"` with all eight counts at `0` (`schema_failures`,
`coverage_failures`, `span_failures`, `skill_failures`, `citation_failures`, `retries`, `timeouts`,
`rate_limited`). Every row carries `scripted: true`, `live_disposition: "unmeasured"` and
`unmeasured_reason: "scripted_replay"`, token figures `null` (a recorded answer reported no usage)
and spend `0` with `spend_known: true`. Its timings are `click_to_pending` 1, `click_to_ack` 1,
`queue` 1, `provider_completion` 1, `validating` 1 and `click_to_rendered` 11 ms, with
`cold_probe`, `request_to_first_delta` and `commit` `null`; its one closed note is
`reasoning:default support:supported probe:unmeasured usage:unknown`.

The 11 ms is eleven one-millisecond steps of the scripted clock — the fixed advance it applies per
read — not an observation of any provider, process or candidate. It exists so the report shape, the
arm summary and the p95 gate are exercised offline; **it may not be cited as a latency result**, and
no arm summary here may be compared with a live figure.

Scripted data cannot promote anything: `assess_promotion(..., live=False)` adds the closed
`scripted_only` reason whatever the figures look like, so a replay has no path to an eligible
comparison.

## Live disposition

| Field | Value |
| --- | --- |
| `live_disposition` | **`unmeasured`** |
| Reason | **`no_live_approval_for_analysis_comparison`** |
| Rows produced live | **none** — no analysis row this command produced holds a measured disposition |
| Closed row reason | a live analysis row would carry `unmeasured_reason: "no_live_approval"`, the report contract's closed value |
| Current default under measurement | serial Review, `v3` analyst prompts, `default` reasoning (no reasoning member), `buffered` transport |
| Promotion | none, and none proposed |
| Spend, latency, tokens | no live figure of any kind exists for these six cases |

The reason names the missing approval: no operator approval for an analysis comparison exists at
this head. It is distinct from `budget_exhausted` (approved, stopped at a declared ceiling) and from
`capability_unsupported` (approved, but the provider cannot do it). Approval alone would not be
enough either, because the live path is itself refused at this head — see below.

The exact follow-up command, from `backend/`:

```sh
PYTHONIOENCODING=utf-8 uv run python -m roleward.dev benchmark-inference \
  --scenario analysis --mode live --variant baseline --transport buffered \
  --reasoning-effort default --i-approve-live-spend \
  --max-calls <CALLS> --max-spend-micros <MICRO_USD> \
  --max-elapsed-ms <MILLISECONDS> \
  --report <PATH>
```

What the operator must pass, and why each cap is not optional:

- `--i-approve-live-spend` — without it the command refuses before any gateway exists.
- `--max-calls <CALLS>` — a positive integer call ceiling; a repair counts as a second call, so one
  pass over six cases with no repair admits at least six.
- `--max-spend-micros <MICRO_USD>` — a positive integer micro-USD ceiling; unknown usage is charged
  at the conservative per-call ceiling rather than as zero, so a run of failures still reaches it.
- `--max-elapsed-ms <MILLISECONDS>` — optional; when given it must be positive and bounds wall
  clock.
- `--report <PATH>` — optional; a new file in an existing directory outside `.git`, `tests` and
  every fixture. Without it the command prints counts only.

`<CALLS>` and `<MICRO_USD>` are the operator's declared ceilings, not figures this card supplies;
the only spend numbers on this page are the scripted zero and the adjacent experiment's recorded
total. A live run would also need the live mode setting and a credential in the process environment,
which this card neither reads nor provides.

At this head the command above is **refused before a gateway is built**: the benchmark replays a
reviewed label document and owns no provider-bound task asset a live model could answer. No
measurement is therefore possible here even with an approval, which is why the disposition is
`unmeasured` and not `inconclusive` — nothing was examined that could be inconclusive. Reproduced
with trivial caps, and nothing spent:

```text
benchmark-inference refused: an approved live run is not wired at this base; the offline replay is the measured path
```

It exits `1`. Wiring the live path is a later card's decision; this card records the disposition
rather than implying one. One invocation produces one arm, so a comparison needs a second
invocation naming the other `--variant` on the same `--transport`, and
`comparison_document(assess_promotion(…))` scores the two row sets.

## The promotion gate INF-C06 would apply

`promotion_baseline(case_count)` and `assess_promotion` fail closed; every unmet gate adds a closed
reason and only an empty reason tuple is eligible. For an analysis comparison, all of the following
would have to hold, and **none of them exists**:

| Gate | Required | Reason when unmet |
| --- | --- | --- |
| Live measurement | both arms measured a provider | `scripted_only` |
| Budget evidence | the caller holds recorded spend and both arms' spend is known | `missing_budget_evidence` |
| Sample floor | at least 20 completed samples **per arm** | `fewer_completed_samples` |
| Pairing | at least 20 cases completed in both arms | `too_few_tail_samples` |
| Transport | both arms on the same transport | `mixed_transport` |
| Temperature | both arms at the same declared temperature, cold and warmed kept separate | `mixed_temperature` |
| Completion | the variant does not complete a smaller share of its attempts | `lower_complete_rate` |
| Quality | no single counter (schema, coverage, span, skill, citation) rises, and not their total | `quality_regression` |
| Latency | the median paired `click_to_rendered` delta is **below zero** — a gain, not parity | `no_latency_gain` |
| Cost (optional) | per-completion spend stays under a declared cap when spend is known | `cost_cap_exceeded` |

Even an empty reason tuple is not a promotion: plan section 4 requires a recorded operator decision
under ADR-013 before a strategy, mode or prompt change is adopted, and it keeps serial when tail
behaviour is inconclusive. Nothing in this receipt satisfies, waives or pre-empts that decision.

Two further gaps this card found while recording the gate, both upstream of measurement. First,
every row this command produces is `sample_index` `0`, so one invocation yields six attempts per arm
and the 20-sample floor is unreachable without more cases or a repetition capability. Second, the
variants the command can label today are `baseline`, `streaming` (the single-task serial arm) and
`two_way`, which records `variant_unavailable` rows; the variant only labels the row, so `baseline`
and `streaming` on one transport run the same case path under two labels, and the diagnostic
transport cannot be paired with the buffered baseline because the gate refuses `mixed_transport`. A
same-transport pair of two materially different analysis configurations is therefore not expressible
yet, which is a harness limit and not a result.

## Adjacent owner-approved prompt and reasoning evidence

The one live measurement on record is
[`live-prompt-experiment.md`](./live-prompt-experiment.md): 18 cells (six prompt-and-effort
combinations, three samples each) on one synthetic advert, `33889` micro-USD spent, stop reason
`completed`.

| Field | Value |
| --- | --- |
| Cells | **18** |
| Spent | **33,889 micro-USD** (0.0339 USD) |
| Inputs | one synthetic advert, one task, one model |
| Validated cells | **8 of 18**; 7 `PROVIDER_UNAVAILABLE`, 3 `INVALID_MODEL_OUTPUT` |
| Experiments | prompts `v2`, `v5`, `v6` × reasoning `default`, `low` |
| Registered prompts | `v2` only; `v5` and `v6` stay unregistered |
| Promotion | none |

Read that receipt as what it is: **prompt and reasoning evidence on one synthetic advert**. It is
not an analysis comparison — it holds no paired arms per case, no `click_to_rendered` timings, no
analysis labels and no held-out case — and it is not this card's evidence. It also sits below the
same 20-completed-sample floor, reports 10 of its 18 cells failed (7 on provider availability, 3 on
invalid output), and says of itself that no prompt or reasoning policy is promoted on it. The
default has since moved to `v3` analyst prompts by a separate card; that move is not a result of the
experiment and nothing here reinterprets it.

## Limitations

- **Unmeasured, not inconclusive.** No live analysis comparison exists, so no tail behaviour,
  regression or gain can be discussed. `unmeasured` with the reason above is the complete
  disposition for this card.
- **Scripted clock.** The 11 ms p50 and every phase figure come from a fixed one-millisecond step.
  They exercise the report shape and the p95 gate; they describe no provider, machine or candidate.
- **One sample per case.** With `sample_index` always `0`, the run cannot show variance, repetition
  or tail behaviour for any case, and the six-case corpus is far below both 20-sample gates.
- **Live path refused.** The follow-up command is refused before a gateway is built at this head, so
  the caps above are documented requirements rather than an executed run.
- **No promotion, no default change.** No prompt, transport, reasoning policy, strategy or setting
  is changed or recommended for change by this receipt, and CP-INFER-3 is not signed off.
- **No prompt or source text.** The receipt carries identifiers, versions, closed labels, counts and
  one reproduced command line; no case input, recorded answer, review note or expectation prose.
- **Bounded scope.** Six cases, one scenario, one arm. A new case or a new comparison arm needs a
  registry change and a new receipt; the fixture pins are unchanged here.

## Acceptance receipts

All commands run from `backend/` with `PYTHONIOENCODING=utf-8`, at head `21417f8`.

| # | Command | Result |
| --- | --- | --- |
| 1 | `uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted` | exit `0`, six rows, completed `6`, failed `0`, unmeasured `6`, spent `0`, the summary line quoted above |
| 2 | `uv run pytest tests/invariants/test_infer_benchmark.py tests/invariants/test_infer_report.py -q` | **38 passed** |
| 3 | `uv run python -m roleward.dev benchmark-inference --scenario analysis --mode live --variant baseline --transport buffered --reasoning-effort default --i-approve-live-spend --max-calls 1 --max-spend-micros 1` | exit `1`, the refusal quoted above; no call, no credential, no spend |
| 4 | `git show --name-only HEAD` | exactly `docs/evidence/inference/analysis-comparison.md` and `evaluations/inference/README.md` |
| 5 | `git status --porcelain` | empty |

Files changed by this card:

- `docs/evidence/inference/analysis-comparison.md` (this receipt)
- `evaluations/inference/README.md` (the analysis disposition and the receipt pointer)

No code, test, fixture, schema, contract, setting or default changed.
