# Scripted learning comparison — INF-E06 receipt

- **Card:** INF-E06 (dependencies INF-E05 `bb65792` and INF-C04 `8bdd57e`, both merged).
- **Lane / branch:** E — Research and generation, branch `lr-e`.
- **Measured at:** head `33fc4e8` (clean tree, integration base). The evidence commit adds only the
  four allowlisted files on top; `git show --name-only HEAD` names exactly them.
- **Composition:** [`backend/roleward/dev/inference_learning.py`](../../../backend/roleward/dev/inference_learning.py)
  — `compose_learning_comparison` and `learning_comparison_document`.
- **Join:** `learning_evidence_document` in
  [`backend/roleward/dev/benchmark_inference.py`](../../../backend/roleward/dev/benchmark_inference.py).
- **Harness:** [`backend/tests/invariants/test_infer_learning_benchmark.py`](../../../backend/tests/invariants/test_infer_learning_benchmark.py),
  ten tests.
- **Registry:** `evaluations/inference/learning-manifest.json` and `learning-expectations.json`
  (five cases, version 1, synthetic), unchanged by this card.

## What this receipt is, and what it is not

It is one document a reviewer can read: the five frozen learning cases projected into the six
observation kinds the card names — acquisition, pack, lesson, draft, scheduling and validation —
side by side, with the supported-citation count, the explicit limit labels, the scripted versus
unmeasured split, and the one next experiment worth running with the reason it did not run.

It is **not** a measured comparison. Every observation is a replay of a reviewed expectation entry
through the benchmark's scripted `ReplayGateway`; no provider was called, no credential was read, no
network was used and no clock was read for a duration. **No latency, token or spend figure exists at
this head**, and nothing here is a promotion, a mastery or readiness result, or a hiring estimate.
The composition publishes no score, no winner and no measured figure at all.

## Reproduction commands

```sh
cd backend
PYTHONIOENCODING=utf-8 uv run python -m roleward.dev benchmark-inference --scenario learning --mode scripted
PYTHONIOENCODING=utf-8 uv run pytest tests/invariants/test_infer_learning_benchmark.py -q
```

The first prints the run summary: `{"admitted_calls": 5, "cases": 5, "completed": 5, "failed": 0,
"mode": "scripted", "p95_reasons": ["sample_too_small"], "probe_mode": "unmeasured",
"reasoning_effort": "default", "reasoning_support": true, "report": null, "rows": 5,
"scenario": "learning", "scripted": true, "spent_micros": 0, "transport": "buffered",
"unmeasured": 5, "variant": "baseline"}` and exits `0`. The second passes **10 tests**. Both are
offline; a report file is written only when `--report PATH` is given.

## The five cases

| Case | Stage | Outcome | What the frozen expectation pins |
| --- | --- | --- | --- |
| `learning-research-001` | `catalog_research` | `ready` | three covered facets from three selected snapshots; 3 of 4 allowed queries spent |
| `learning-pack-reused-001` | `source_pack` | `reused` | stored ready pack version 1 answers; 0 queries, 0 bytes, no acceptance needed |
| `learning-pack-limited-001` | `source_pack` | `limited` | whole query budget spent (4); one missing and unresolved facet; two version conflicts; explicit acceptance required |
| `learning-lesson-001` | `lesson` | `complete` | ready pack delivers one claim with two acceptable passages; rubric pinned; no limited acceptance |
| `learning-curriculum-001` | `curriculum` | `complete` | four approved objectives, two prerequisite edges, four weeks × 360 minutes, one objective declared uncovered |

## The six observation kinds and their counts

| Kind | Observations | Cases |
| --- | --- | --- |
| `acquisition` | 1 | `learning-research-001` |
| `pack` | 2 | `learning-pack-reused-001`, `learning-pack-limited-001` |
| `lesson` | 1 | `learning-lesson-001` |
| `draft` | 1 | `learning-curriculum-001` |
| `scheduling` | 1 | `learning-curriculum-001` |
| `validation` | 2 | `learning-lesson-001`, `learning-curriculum-001` |
| **Total** | **8** | **5** |

Every case appears at least once and every kind at least once; the composition refuses a label set
that leaves a kind unsubstantiated, a stage it knows no observation for, and a repeated
`(kind, case_id, case_version)` rather than publishing a smaller receipt.

## The observations, side by side

Facts are counts and flags only. A registry list fact is projected to its length, so no claim,
reason, locator, snapshot or span identifier, URL or excerpt reaches the receipt; the identifiers the
registry holds are reported through the two counts below.

| Kind | Case | Outcome | Limitations counted | Facts |
| --- | --- | --- | --- | --- |
| `acquisition` | `learning-research-001` | `ready` | 0 | `queries_spent=3`, `covered_facet_count=3`, `selected_snapshot_count=3`, `conflicting_facet_count=0`, `missing_facet_count=0`, `objective_version=1` |
| `pack` | `learning-pack-reused-001` | `reused` | 0 | `queries_spent=0`, `pack_version=1`, `objective_version=1`, `covered_facet_count=3`, `selected_snapshot_count=3`, `conflicting_facet_count=0`, `missing_facet_count=0`, `unresolved_facet_count=0`, `version_conflict_count=0`, `limited_acceptance_required=false` |
| `pack` | `learning-pack-limited-001` | `limited` | 3 | `queries_spent=4`, `pack_version=1`, `objective_version=1`, `covered_facet_count=2`, `selected_snapshot_count=4`, `conflicting_facet_count=1`, `missing_facet_count=1`, `unresolved_facet_count=1`, `version_conflict_count=2`, `limited_acceptance_required=true` |
| `lesson` | `learning-lesson-001` | `complete` | 0 | `citation_claim_count=1`, `citation_alternative_count=2`, `lesson_version=1`, `pack_version=1`, `objective_version=1`, `limited_acceptance_required=false` |
| `draft` | `learning-curriculum-001` | `complete` | 1 | `plan_version=1`, `approved_objective_count=4`, `covered_objective_count=3`, `uncovered_objective_count=1`, `prerequisite_edge_count=2`, `prerequisite_closure_entry_count=4` |
| `scheduling` | `learning-curriculum-001` | `complete` | 1 | `weekly_capacity_week_count=4`, `total_capacity_minutes=1440`, `weekly_capacity_minutes_match_total=true`, `placed_objective_count=4`, `dependency_ordered_objective_count=2` |
| `validation` | `learning-lesson-001` | `complete` | 0 | `citation_claim_count=1`, `citation_alternative_count=2`, `validated_citation_alternative_count=2`, `rubric_pinned=true`, `limited_acceptance_required=false` |
| `validation` | `learning-curriculum-001` | `complete` | 1 | `section_count=8`, `appendix_count=3`, `uncovered_objective_count=1`, `declared_limitation_count=1` |

Two readings are deliberate. The `lesson` alternative count equals the `validation` validated count
(2), so the delivered citation and the validated citation are the same two alternatives; and the
`validation` section count is 8 with 3 appendices, the IDD section order the eight-section export
requires. A limited pack keeps its three limitations **counted** — 3 — while their prose stays in the
registry, unquoted.

## Supported citations and explicit limits

| Count | Value | Where it comes from |
| --- | --- | --- |
| `supported_citations` | **2** | the lesson expectation's two citation alternatives for one claim, supplied by the caller rather than quoted |
| `explicit_limits` | **3** | `declared_uncovered_objective`, `limited_pack`, `source_limited` |

Each limit label must be substantiated by the comparison's own observations, and the composition
refuses a label the labels do not show: `limited_pack` by the pack reporting the `limited` outcome,
`source_limited` by that pack's `missing_facet_count=1`, and `declared_uncovered_objective` by the
draft's `uncovered_objective_count=1`. The limits are closed labels, not sentences; the receipt
carries no limit prose, no uncovered-objective reason and no claim text, which the suite proves by
asserting that every free-text registry value is absent from the rendered document.

## Scripted and unmeasured

| Item | Value |
| --- | --- |
| Every observation | `scripted: true`, `live_disposition: "unmeasured"` |
| Comparison and document top level | `scripted: true`, `live_disposition: "unmeasured"` |
| `scripted_evidence` | `benchmark-inference --scenario learning --mode scripted`; `pytest tests/invariants/test_infer_learning_benchmark.py` |
| `unmeasured` | no live latency figure; no live spend figure; no live token figure, for any learning stage |
| Measured figures | none — the document has no `timings`, `usage`, `spend_micros` or `p95` field, and the string `"measured"` never appears |

The scripted run's zero spend is an observation — a replay spends nothing — not a substitute for an
unknown figure, and its p95 is withheld as `sample_too_small` (five completed samples against the
20-sample floor). Neither value may be cited as a cost or a speed result.

## Parity with the three harnesses

This card publishes evidence; it does not re-implement E03, E04 or E05. The labels come from the same
expectation entries those harnesses run against, and their receipts remain the authority for the
outcome logic:

- **E03 — acquisition.** [`test_infer_research.py`](../../../backend/tests/invariants/test_infer_research.py)
  (11 tests) proves serial and bounded-parallel acquisition under one aggregate query/byte budget:
  one reservation per acquisition, duplicate suppression, the bound, and equal supported passage keys
  and limitation labels from both arms. This receipt's `acquisition` observation reports that case's
  spent queries (`3`) and facet and snapshot counts.
- **E04 — pack and lesson.** [`test_infer_lessons.py`](../../../backend/tests/invariants/test_infer_lessons.py)
  (12 tests) proves on-demand and scheduled lesson preparation read the pack decision first: a
  reused pack acquires nothing and keeps its citations, a limited pack delivers only with its
  acceptance recorded, and a blocked pack delivers nothing. This receipt's two `pack` observations
  and its `lesson` observation report those decisions (`reused`, `limited`, `complete`) and their
  counts.
- **E05 — curriculum.** [`test_infer_curriculum.py`](../../../backend/tests/invariants/test_infer_curriculum.py)
  (17 tests) proves both draft partitions merge by stable identifier, keep the prerequisites, the
  weekly and total capacity, the eight sections and the three appendices, and leave a short pack's
  objective honestly uncovered. This receipt's `draft`, `scheduling` and `validation` observations
  report that case's coverage and capacity counts.
- **Registry pins.** [`test_infer_learning_cases.py`](../../../backend/tests/invariants/test_infer_learning_cases.py)
  remains the gate on the manifest and expectations themselves.

The composition imports no adapter, re-reads no fixture and calls no gateway: it reads the stage,
outcome, facts and limitations of the validated `LearningReplay` labels it is handed. Its `facts`
projection reuses no harness outcome logic, and one suite test asserts its runtime imports are the
standard library and the report alias only, with an audit hook proving no socket event.

## The recommended next experiment, and the hold

| Field | Value |
| --- | --- |
| `recommended_next_experiment` | `live_paired_learning_measurement` |
| `hold_reason` | `no_live_approval` |

The experiment worth running next is one paired live measurement of the learning stages over the
same five cases, so the scripted receipt gains a live disposition rather than a second scripted
figure. It did not run, and could not run at this base: a live run needs an operator's explicit
approval plus a call, spend and elapsed ceiling, and an approved live run is itself refused because
the benchmark replays reviewed label documents and owns no provider-bound task asset. When that
comparison is recorded it is the C07/CP-INFER-3 decision, under `assess_promotion`'s closed reasons
— not a change this receipt may make.

## Limitations

- **Deterministic grouping, not completion order.** Observations are ordered by kind, case and
  version, so the receipt says nothing about the order a run would complete them in.
- **Proposed drafts.** The curriculum observation reports a draft over four approved objectives, one
  of which the draft declares uncovered. It is a proposed draft with an honest hole, not an approved
  plan, and no activity count, week placement or rendered document is claimed here.
- **Scripted only.** Every figure is a fixture pin or a count of fixture facts. There is no live
  latency, token, spend or citation-quality measurement in this receipt, and its zero spend and
  withheld p95 must not be cited as a result.
- **No promotion.** Nothing is promoted, no experimental variant is adopted, no default changes and
  CP-INFER-2/CP-INFER-3 are not signed off by this card. No mastery, readiness or hiring claim is
  made anywhere.
- **Bounded scope.** The receipt covers the five registry cases only. A new case, a new stage or a
  new limit label needs a composition change and a new receipt; the closed vocabularies fail a test
  if they drift from the runner's.

## Acceptance receipts

All commands run from `backend/` with `PYTHONIOENCODING=utf-8`, at head `33fc4e8` plus this change.

| # | Command | Result |
| --- | --- | --- |
| 1 | `uv run pytest tests/invariants/test_infer_learning_benchmark.py tests/invariants/test_infer_lessons.py tests/invariants/test_infer_research.py tests/invariants/test_infer_curriculum.py -q` | **50 passed** (10 + 12 + 11 + 17) |
| 2 | `uv run python -m roleward.dev benchmark-inference --scenario learning --mode scripted` | exit `0`, the same five scripted rows and summary |
| 3 | `uv run python -m roleward.dev benchmark-inference --scenario analysis --mode scripted` | exit `0`, six rows, unchanged |
| 4 | `uv run ruff check .` and `uv run ruff format --check .` | clean; 412 files already formatted |
| 5 | `uv run mypy roleward` | clean, 197 source files |
| 6 | `npx --no-install pyright` | **0 errors**, 0 warnings |
| 7 | `uv run python -m roleward.dev check-fixtures` | clean, three scenarios, no problems |
| 8 | `git show --name-only HEAD` | exactly the four allowlisted files; `git status --porcelain` empty |

Files changed by this card:

- `backend/roleward/dev/inference_learning.py` (new composition and document)
- `backend/roleward/dev/benchmark_inference.py` (the additive `learning_evidence_document` only)
- `backend/tests/invariants/test_infer_learning_benchmark.py` (new, ten tests)
- `docs/evidence/inference/learning-comparison.md` (this receipt)

No CLI flag, row shape, exit code, report contract, manifest, expectation or harness module changed.
