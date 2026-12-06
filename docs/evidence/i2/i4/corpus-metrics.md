# Corpus retrieval metrics — lexical recall@5 and support precision

- **Corpus:** `evaluations/scenarios/i2-i4/`, grown to its current size by `0782f92` (game
  engineering packs) on top of `58c7c44` (CUDA and GPU packs) and `5a023cf` (the original seed
  corpus).
- **Corpus registry:** `evaluations/manifests/corpus.i2-i4.v1.json` — 12 packs, 27 passages,
  24 labelled questions, 3 domains.
- **Measured at:** head `49fc0dc`, with `milestone-i2-i4` fast-forwarded into the branch and a clean
  tree.
- **Harness:** `backend/tests/invariants/test_i5_corpus_metrics.py`.
- **Producing command:** `cd backend && PYTHONIOENCODING=utf-8 uv run pytest
  tests/invariants/test_i5_corpus_metrics.py -q`

## What was measured, and what it is not

The harness migrates a private database from the session template, captures the scenario's 27
sources through the real notebook adapter, indexes their passages with the real derived passage
index (28 chunks), and asks each of the 24 labelled questions of the real retrieval entry
(`roleward.engine.runtime.notebook.retrieve_passages`) with that question's own frozen pack as the
frozen selection, the question's own version as the target version, and the default
`pack_then_library` retrieval mode. No model, no provider, no network and no clock take part, so the
same corpus yields the same numbers on every run.

This is a **machine-computed lexical retrieval measurement over a synthetic, hand-written corpus**.
It is **not** the human-reviewed gold benchmark LKRES §10 describes. No reviewer has judged that a
passage *entails* an answer, and no claim-to-citation pair has been reviewed for support. Support
precision below is a **labelling agreement**: the fraction of retrieved passages the corpus itself
labels supporting for that question. It measures whether retrieval finds the passages the corpus
says are relevant, not whether a tutor answer built on them is correct.

## The two metrics, with their denominators

**recall@5: `19/19 (100.0%)`**

- Denominator: the **19** labelled questions that carry at least one supporting label.
- Numerator: the **19** of those whose top five kept passages contain at least one passage the
  question labels supporting.
- Excluded and counted separately: **5** questions of the `missing` case, which by definition have
  no supporting passage in the corpus and therefore cannot be recalled. A question with no gold
  passage is not scored as a failure, and it is not dropped from the corpus either.

**support precision: `26/78 (33.3%)`**

- Denominator: the **78** passages kept across all 24 questions' top five lists — three or four
  kept passages per question.
- Numerator: the **26** of those that the question labels supporting.
- The other **52** are kept passages the question does not label supporting, and all of them are
  counted against precision rather than excluded:
  - **18** are passages the same question explicitly labels irrelevant;
  - **23** are passages some *other* question labels;
  - **11** are passages no question labels at all — every one of them is the section-1 scope
    preamble chunk of `gpu-coalesced-tile-reads.md`, a pack source whose single citation span covers
    only its Guidance body, so that chunk carries no gold label. Retrieval kept a preamble instead
    of the guidance the question was about, and that is a miss, not an unlabelled exemption.

Per case:

| Case | Questions | recall@5 | support precision | Kept passages |
|---|---|---|---|---|
| `adequate` | 10 | `10/10 (100.0%)` | `11/31 (35.5%)` | 31 |
| `missing` | 5 | `0/0 (n/a)` | `0/17 (0.0%)` | 17 |
| `conflicting` | 5 | `5/5 (100.0%)` | `9/17 (52.9%)` | 17 |
| `version_sensitive` | 4 | `4/4 (100.0%)` | `6/13 (46.2%)` | 13 |

The `missing` case has no recall@5 figure: it has no supporting passage to recall. Its support
precision is 0 % by construction, because every passage it keeps is a passage the corpus labels as
not answering the question.

Per question, as the number of supporting passages out of the passages kept in top five:

| Case | Question | Supporting in top five |
|---|---|---|
| `adequate` | `adequate-api-retry-jitter` | 1/3 |
| `adequate` | `adequate-api-failure-bound` | 2/4 |
| `missing` | `missing-idempotency-cross-instance` | 0/4 |
| `conflicting` | `conflicting-idempotency-retention` | 1/4 |
| `version_sensitive` | `version-sensitive-di-framework-8` | 2/3 |
| `missing` | `missing-distributed-durability-quorum` | 0/4 |
| `version_sensitive` | `version-sensitive-distributed-lease-v2` | 2/4 |
| `conflicting` | `conflicting-distributed-deduplication` | 2/4 |
| `adequate` | `adequate-cuda-launch-coordinate` | 1/3 |
| `version_sensitive` | `version-sensitive-cuda-toolkit-6-launch` | 1/3 |
| `adequate` | `adequate-cuda-tile-barrier` | 1/3 |
| `conflicting` | `conflicting-cuda-tile-staging-cost` | 2/3 |
| `adequate` | `adequate-gpu-idle-execution-unit` | 1/3 |
| `adequate` | `adequate-gpu-stride-segment-cost` | 1/3 |
| `conflicting` | `conflicting-gpu-tile-read-source` | 2/3 |
| `missing` | `missing-gpu-transaction-width` | 0/3 |
| `adequate` | `adequate-game-step-accumulator-clamp` | 1/3 |
| `adequate` | `adequate-game-input-per-step` | 1/3 |
| `adequate` | `adequate-game-input-edge-latch` | 1/3 |
| `version_sensitive` | `version-sensitive-game-input-engine-4` | 1/3 |
| `adequate` | `adequate-game-pool-stale-reference` | 1/3 |
| `missing` | `missing-game-pool-capacity` | 0/3 |
| `conflicting` | `conflicting-game-frame-statistic` | 2/3 |
| `missing` | `missing-game-frame-budget` | 0/3 |

No question reaches 100 % support precision on its own kept list: the best any of them scores is two
supporting passages out of the three or four kept. Nothing in the grading is inflated by counting
only the passages a question happens to keep, and no label was widened to raise the figure.

## Against the LKRES §10 targets

| Metric | LKRES §10 target | Measured | Met? |
|---|---|---|---|
| Retrieval recall@5 | ≥80 % of questions with known supporting passages retrieve at least one gold passage in top five | 19/19 (100.0 %) | **Yes** |
| Citation support precision | ≥90 % human-reviewed claim/citation pairs supported | 26/78 (33.3 %) | **Not met, and not the quantity this harness measures** |

**recall@5 is met.** Every one of the 19 questions that has a gold passage retrieves at least one of
them in its top five. **No question misses**, so there is no list of missed questions to report: the
set of questions that retrieved no supporting passage is empty.

**Support precision is not met, and the target it is compared with is not the target this harness
measures.** LKRES §10 gates "≥90 % human-reviewed claim/citation pairs supported" — a reviewer
judging whether a cited passage supports a claim in an answer. This harness measures the fraction of
retrieved passages the corpus labels relevant *to the question*: a different, stricter quantity,
computed by machine over synthetic labels. It measures 26/78 (33.3 %), 56.7 points short of 90 %.
The miss is reported as it stands; nothing here is tuned to reach the target.

The reasons are visible in the corpus and are not defects the harness may paper over:

- a pack selects between one and four notes, and only one or two of them answer any given question,
  so a top five that fills with the pack's own notes holds at most two supporting passages;
- retrieval ranks by matched query terms and then by source order and does not read the labels. A
  question asked as a full natural-language sentence matches many terms in many notes, so three or
  four plausible-looking passages are kept beside the one that answers it;
- the library band after the pack adds further near-miss notes from other domains, because the
  default mode searches every eligible source of the scope.

That is the behaviour the metric is meant to expose, and it is why per-case precision sits between
35 % and 53 %.

## Structural invariants the harness also asserts

- Every gold label — supporting and irrelevant — resolves to exactly one indexed passage, the 27
  labels address 27 distinct passages, and no label is ambiguous between two chunks.
- Every question retrieves at least one passage, and the passages of its own pack rank before any
  library passage, so the frozen selection is the first band in every question's context.
- Two runs agree exactly, including with the corpora mappings and the question order reversed, so a
  ranking is a function of the corpus and not of an iteration order.
- The test reads this report and asserts its own measurement still equals the figures above. A
  change in retrieval, in the corpus or in a label that moves either metric fails the test until
  this document is updated in the same change.

## What is not claimed

- No semantic rerank, no provider and no model was involved: this is lexical retrieval only.
- No human review has judged the support labels, and support precision is a labelling agreement,
  not entailment.
- The corpus is synthetic. The sources are hand-written notes under
  `evaluations/scenarios/i2-i4/sources/`, not real publications, and no live search, fetch or
  extraction path was exercised.
- The numbers describe this corpus at this commit with the current retrieval policy
  (`retrieval:context-v1`) and the default `pack_then_library` mode. A different chunking budget,
  ranking rule, retrieval mode or label set would change them.
- LKRES §10's cited size — at least 12 packs, 24 questions, three domains — is reached. Nothing here
  claims the corpus is complete, reviewed, free of near-duplicate families or representative of a
  bigger library.
