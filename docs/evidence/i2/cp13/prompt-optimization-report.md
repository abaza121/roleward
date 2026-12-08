# Prompt optimization — measured report

- **Date:** 2026-12-06
- **Card:** LIVE.04 (harness LIVE.03)
- **Budget:** owner-set **$5.00** optimization-cycle cap (ADR-013 amendment); the shared live ledger stays
  $30.00 and is untouched.
- **Machine record:** [`prompt-optimization.json`](prompt-optimization.json) — the
  `PromptOptimizationReport` the run wrote; this document explains it and adds the observations the report
  contract does not carry.

## Summary

| Variant | Labelled cases | Passed | Spend (µUSD) |
|---|---|---|---|
| `v1` — baseline, the committed prompts | 9 | **6** | 19,201 |
| `v2` — candidate (contract first, citation rule repeated) | 9 | **5** | 20,206 |

**Nothing is promoted.** `v1` remains the offline pin. `v2` stays an unpromoted, measured candidate: its
four version directories are committed, it has no scripted responses, and the default suite is unchanged
and deterministic.

The pass ran under a **$4.00 admission** on top of the cycle's earlier bounded diagnostics. The ledger
state in the report is **58,681 µUSD cumulative (0.059 USD) with 3,960,267 µUSD remaining** against the
pass cap, so the whole cycle used about **1.2 %** of the $5.00 cap. Ten rows are `unknown` and charged at
the 3,185 µUSD per-call ceiling, so the billed cost may be lower but cannot be higher.

## What was compared

The labelled set holds nine held-back cases drawn from the frozen synthetic corpus: planner ×2, lesson
materialiser ×3, tutor ×2, assessor ×2. Six deterministic scorers judge them — schema validity,
span/reference exactness, schedule feasibility, citation support, criterion coverage and budget honesty.
No model judges a model.

`v2` restates the output contract before the context and repeats the citation rule before the closing
output block. The rationale was that a model which answers schema-first should lose fewer cases to schema
violations and citation drift.

It did not. The candidate's three lesson-materialiser cases were **schema-invalid** where the baseline
passed two and lost one to a provider failure, so the reordering and the copy-exact citation recipe did not
make lesson materialisation more schema-stable. Cost rose from 19,201 to 20,206 µUSD for one fewer pass.

## The finding behind the result (F-LIVE-02)

The baseline's six passes were the maximum it could reach: three cases failed, and at least one because
the **pinned provider returned HTTP 200 with empty visible content and `finish_reason=length`** at the
16,384-token completion ceiling, on the baseline's lesson-citations case.

The diagnostic that produced this (under the recorded `LIVE.04-LIVE-FIX` exception) established:

- the model is a **reasoning model**; its reasoning channel consumes the completion budget before any
  visible content is emitted, so a small ceiling yields `content` of length 0 with `finish_reason=length`
  rather than an error;
- the first live pass aborted on that because the harness caught only `ModelGatewayError`; a transport
  `LiveProviderError` is now scored **per case** with a `provider_failure` reason and an unknown ledger row,
  so one bad response cannot abort a comparison;
- the per-case ceiling was raised to the provider's documented **16,384**, which is not enough for the
  largest prompts.

Consequence: the largest planner and lesson prompts remain a **provider-contract risk** for any live path —
the live smoke and the live golden path must expect a bounded, reported failure or a limited outcome, not
a retry loop. The optimization result is therefore partly a *ceiling* result, not purely a prompt-quality
result: the comparison could not fairly judge prompts whose cases the model cannot finish.

## What this means for the product

- The offline determinism story is intact: `v1` assets, the scripted gateway and every offline suite are
  unchanged; nothing a learner sees depends on the live provider.
- A promoted prompt would have been an evidence-backed improvement under a deterministic scorer. None
  qualified, so there is no prompt-version churn to justify.
- The live provider remains useful for a **bounded** demonstration: ordinary-size turns answer; the
  largest planning and lesson generations can exhaust the ceiling. Any live demo must say which of the two
  happened.

## What is not claimed

- No percentage, no quality score and no model judgement: the comparison is counted cases.
- The billed cost is bounded, not exact: unknown rows are charged at the ceiling.
- `v2` is not "worse in general"; it is worse **on these nine cases at this ceiling**.

## Next

An investigation is running to answer why the provider returns empty visible content at the ceiling and
what the options are (reasoning-token accounting, a different model or mode, a larger ceiling, or accepting
a limited live output). Its report will be added here when it lands.

## Addendum — 2026-12-06: re-measured at the 32,768 ceiling

LIVE.05 established that the provider's reasoning channel consumes the completion budget, so LIVE.06 raised
the live ceiling to 32,768 (owner decision; ADR-013 amendment) after Deploy accepted `max_tokens: 32768`
with HTTP 200. The labelled set was re-measured at that ceiling into
[`prompt-optimization-32768.json`](prompt-optimization-32768.json); the first report above stays
byte-unchanged.

| Variant | Cases | Passed at 32,768 | Passed at 16,384 | Spend at 32,768 (µUSD) |
|---|---|---|---|---|
| `v1` baseline | 9 | **8** | 6 | 26,757 |
| `v2` candidate | 9 | **6** | 5 | 31,621 |

**Nothing is promoted.** The baseline gained two cases and the candidate one, so the ceiling was the binding
constraint — not the prompt wording — and `v1` remains the pin. The candidate is still worse and costlier.

Spend and accounting: this card charged **64,266 µUSD** across the whole card (58,605 for the labelled
re-measurement plus both synthetic probe calls), leaving **29,841,490 µUSD** of the $30 ledger. The
ledger's *cumulative charge* line reads 158,510 µUSD because the ten earlier unknown-cost rows were
re-valued from a 3,186 to a 5,971 µUSD per-call ceiling; that re-valuation adds 27,850 µUSD to the
accounting balance and is not new spend. Actual spend is the sum of the ledger deltas, 130,660 µUSD
($0.131) since the milestone opened.

One synthetic prompt still returns empty visible content at 32,768 while all ten labelled planner and
lesson requests answered, so the provider-contract risk is narrowed, not eliminated: the largest synthetic
request remains a reported limitation.
