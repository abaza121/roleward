# I5 offline grounding benchmark receipt — `i5-b` at `666f11b`

This receipt records one run of the offline grounding benchmark that exit criterion 14 and plan §10.2
ask for. It is written to be read without running anything: every figure below is copied from
[grounding.json](grounding.json), which the harness itself wrote, and every denominator is the one the
harness counted rather than one chosen for this document.

## 1. Scope and command

| Fact | Value |
|---|---|
| Worktree | lane B, branch `i5-b`, head `666f11b` (`Merge the I5 telemetry events and retention settings`), merged `L5.04` corpus in tree, `git status --porcelain` empty |
| Command | `PYTHONIOENCODING=utf-8 uv run python -m roleward.dev.benchmark --report ../docs/evidence/i5/cp14/grounding.json` (from `backend/`) |
| Measured | scenario `i2-i4`, corpus version 1, expectation document `benchmark/i2-i4.expectations.v1.json` (SHA-256 `d8799888c7536c04bb431dcc795a8bb0708de344cff533c2cf7c825060d365a3`) |
| Offline | no socket opened, no provider called, no model consulted, no clock read beyond the injected `now` that is recorded as `generated_at` |
| Report | `docs/evidence/i5/cp14/grounding.json`, written by `write_report` and not edited afterwards |

The run migrates a private temporary SQLite database, captures the committed corpus through the real
notebook adapter, indexes it with the real derived passage index, and asks the real engine entry points
for every figure. The database is deleted when the run ends, so nothing outside the two committed files
changed.

Plan §10.2 and the harness itself pin no numeric target: `roleward.dev.benchmark` carries no target
constant, and a metric below target is a finding that still exits zero. The targets in the table below
are therefore the exploratory proposed gates of LKRES §10 (`job-readiness-platform-learning-knowledge-research-spec.md`)
and Intelligence Design §11.2, which both state they are proposals and not measured results. Each row
says which metric target applies and whether this run met it.

## 2. What was measured

| Corpus fact | Value |
|---|---|
| Objective packs | 12 |
| Labelled questions | 24 |
| Passages | 27 |
| Domains | 3 (`backend engineering`, `GPU accelerator engineering`, `game engineering`) |
| Scenario manifest SHA-256 | `fd175c37c0fe86233b97d615e37d47c9c14583c4a61e80d076cdb36d61766343` |
| Corpus registry | `evaluations/manifests/corpus.i2-i4.v1.json` |
| Annotation scenario the labels came from | `backend-01` |

The question set carries 10 `adequate`, 5 `missing`, 5 `conflicting` and 4 `version_sensitive` cases; the
five `missing` questions label no supporting passage by design, which is why the retrieval metric excludes
them rather than scoring them (see §5). The corpus labels 27 supporting passage entries and 35 irrelevant
passage entries, 62 label entries in total.

## 3. The reviewed/pending split, with its denominator

There are two splits, and this receipt states both rather than letting one stand for the other.

**The benchmark expectation document** (`evaluations/benchmark/i2-i4.expectations.v1.json`) carries 13
review-status statements: the extraction pairing, the plan availability, the 4 gold requirements, the 1
citation expectation, and each of the 3 assessment cases counted twice (its own status and its expected
outcome's status). Of those 13, **12 are reviewed and 1 is pending**. The pending label is
`attempt-1-in-memory-flag`'s expected outcome: the annotation records `insufficient_evidence`, the
published aggregate rule over five unmet required criteria gives `not_met`, and the label stays pending
instead of being edited to agree with the rule. That disagreement is the single failure in §5.

**The corpus's human labels** are the ones LKRES §10 asks reviewers to produce, and at this head nobody
has reviewed them: **0 of 24 questions, 0 of 62 label entries and 0 of 27 passages are reviewed; 62
entries and 24 questions are pending**. The corpus records no per-label review field, so the status
resolves through the scenario's review record, and `backend/tests/invariants/test_i5_corpus.py` pins the
split at exactly 0 reviewed against those denominators. The corpus's own `coverage_statement` calls itself
a synthetic hand-written corpus "rather than a reviewed gold benchmark", and this receipt does not
describe it as one.

Consequence: every figure below was measured against pending human labels. A pending label is measured
all the same, so no rate depends on a review status — but none of these rates is a gold-benchmark result.

## 4. Every metric, with its denominator

Rates are the report's own, rounded to four decimals. `0/0` is unmeasured, never zero.

| Metric | Measured | Denominator is | Rate | Target and whether met |
|---|---|---|---|---|
| `assessment.agreement` | 2/3 | the 3 scripted assessment cases | 0.6667 | IDD §11.2 exploratory ≥80% — **not met**, one case disagrees (§5) |
| `assessment.critical_false_pass` | 3/3 | the 3 cases that carry at least one required criterion | 1.0 | IDD/LKRES inspect false passes separately; release policy is zero false passes — met (no case passed with a required criterion unmet) |
| `citation.structural_validity` | 1/1 | the 1 reviewed citation expectation, which is also the 1 committed citation | 1.0 | LKRES §10 100% of committed citations resolve — met, on a denominator of one |
| `citation.support` | 0/0 | citations a reviewer actually judged support for — none | `null` | LKRES §10 ≥90% support precision — **unmeasured**, not met by default |
| `plan.feasibility` | 8/8 | the 8 plan weeks the scheduler placed | 1.0 | IDD §11.2 ≥95% of plans pass bounded validation, 100% of activated plans satisfy hard constraints — met over 8 weeks, total 600×8 = 4800 minutes available |
| `requirement_extraction.agreement` | 4/4 | the union of the 4 gold requirement ids and the 4 extracted ones | 1.0 | IDD §11.2 aims ≥90% precision and ≥85% recall — the harness measures one agreement figure over the union, so precision and recall are **not separately measured** and neither gate is claimed |
| `requirement_provenance.coverage` | 4/4 | the 4 requirements the committed analysis extracted | 1.0 | IDD §11.2 100% of displayed requirements — met, including the 1 inferred requirement, which is covered by stating its inference note and no span |
| `retrieval.recall_at_5` | 19/19 | the 19 questions that label at least one supporting passage | 1.0 | LKRES §10 ≥80% — met; the other 5 questions are excluded, not scored (§5) |

Each metric names its own source in the JSON document: the committed analyst proposal for the two
requirement metrics and the engine entry points `roleward.engine.runtime.notebook.retrieve_passages`,
`roleward.engine.library.citations.validate_citation`, `roleward.engine.runtime.planning.schedule_plan`
and `roleward.engine.contracts.assessment.aggregate_criterion_results` for retrieval, citations, plan and
assessment, and the reviewed expectation labels for citation support. The extraction and provenance
figures are measured over a committed artefact, so they are **not** a model run and this receipt does not
call them one.

## 5. Failures and excluded cases

One failure, and it is a finding to report, not to tune away.

| Metric | Case | What happened |
|---|---|---|
| `assessment.agreement` | `attempt-1-in-memory-flag` | the published aggregate rule computed `not_met` from five unmet required criteria; the annotation's expected outcome is `insufficient_evidence`, and that label is pending. No expectation, rubric, fixture or rule was edited to move it. |

The case is still counted in the metric's denominator of 3, which is why the metric is 2/3 rather than
2/2. The failure line carries no answer text, question text or source excerpt.

Excluded and unjudged cases, by metric and reason:

| Metric | Excluded | Unjudged | Reason |
|---|---|---|---|
| `retrieval.recall_at_5` | 5 | 0 | the 5 `missing` questions label no supporting passage; a question nothing covers has no recall to score, and recall@5 is defined in LKRES §10 over "questions with known supporting passages" |
| `citation.support` | 0 | 1 | the one committed citation has its support deliberately unjudged, because LKRES §7 makes structural validity insufficient for entailment; the harness reports it as unjudged rather than as a pass, so its denominator is 0 |
| every other metric | 0 | 0 | no case was left out |

No source text, answer text, question text or passage excerpt appears in the JSON document or in this
receipt; the harness's own tests check that against the real fixture bytes.

## 6. Cost and latency

Both figures are recorded as **unmeasured**, with the harness's reason rather than a zero:

- `cost`: `{"measured": false, "reason": "offline fixture corpus; no provider call"}`
- `latency`: `{"measured": false, "reason": "offline fixture corpus; no provider request was made, so no latency was observed"}`

A live run's cost and latency are therefore not estimated here, and a zero would have been a false
measurement. The one live figure this milestone holds is the separate
[live-journey.md](live-journey.md) receipt: one real job analysis at 7,914 micro-USD, which is a different
measurement over different material and does not price this benchmark.

## 7. Limits of this sample

- **One synthetic corpus.** Twelve packs, 24 questions and 27 passages are the size LKRES §10 proposes,
  not a held-out evaluation set. There is no second corpus, no split by source family, and no
  near-duplicate leakage analysis.
- **No reviewed human labels.** 0 of 24 questions and 0 of 62 label entries are reviewed (see §3). Every
  rate above rests on pending labels written by the same hand as the corpus, so none of them is a gold
  standard.
- **No statistical significance.** Denominators are 1, 3, 4, 8 and 19. A single flipped case moves
  `assessment.agreement` by a third and `citation.structural_validity` from 1.0 to 0.0. No interval, no
  p-value and no "percentage probability" is claimed: each rate is a count over the denominator in the
  table, nothing more.
- **One metric is unmeasured and one is measured only as an artefact.** `citation.support` has no judged
  citation at all, and the two requirement metrics score a committed proposal rather than a live model
  response.
- **No claim about live-provider behaviour.** No provider was called, so this receipt says nothing about
  how a real model extracts requirements, cites passages or is judged; the retrieval, citation, plan and
  assessment figures come from deterministic engine code over committed inputs.
- **One plan and one journey shape.** Plan feasibility is 8 weeks of 600 minutes against a 4800-minute cap
  for a single synthetic journey, so it does not measure a short sprint or a variable budget.

## 8. Acceptance output

```text
$ cd backend && PYTHONIOENCODING=utf-8 uv run python -m roleward.dev.benchmark --report ../docs/evidence/i5/cp14/grounding.json
grounding-benchmark scenario=i2-i4 corpus_version=1 packs=12 questions=24 passages=27 labels=12 reviewed/1 pending metrics=8 measured=7 failures=1 assessment.agreement=2/3 assessment.critical_false_pass=3/3 citation.structural_validity=1/1 citation.support=0/0 plan.feasibility=8/8 requirement_extraction.agreement=4/4 requirement_provenance.coverage=4/4 retrieval.recall_at_5=19/19

$ PYTHONIOENCODING=utf-8 uv run pytest tests/invariants/test_i5_benchmark.py -q
24 passed in 4.04s
```

The command exits 0 with a failure listed, because a metric below target is a finding about the pipeline
and not a failure of the command. No live provider was called at any point in producing this receipt.
