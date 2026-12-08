# ADR-013 — Deploy live provider, hard budget, measured prompt optimization

- **Status:** accepted (owner approval, 2026-12-05; plan §6.2 D-19–D-21, decision O-3)
- **Related:** ADR-005 (gateway, prompts, one repair, honest usage), ADR-007 (data inventory), plan §10
- **Scope:** the live model path, the spend ledger and prompt-version promotion

## Context

I0/I1 ran entirely on the scripted gateway: the port, the exact-key lookup, the one-repair rule and
the redaction rules exist, but no live provider was ever called. The owner has an existing Deploy
credential and authorized a live path with `zai-org/glm-5.3-flash` and a **$30 USD** cap. Deploy's
session total is not a hard limit, so the application must enforce its own; a provider that does not
report usage cannot be allowed to consume an unbounded budget. Prompt optimization must also not
become an unbounded loop that changes the prompts the offline suite pins.

## Decision

1. **One live adapter behind the existing port (D-19).** `adapters/llm/live.py` is an
   OpenAI-compatible Chat Completions client using the already-pinned `httpx` (moved from the dev
   group to runtime). Endpoint `https://api-cdn.deploy.com/api/v1` (or the account's assigned region),
   model `zai-org/glm-5.3-flash`, key read from `DEPLOY_API_KEY` into `ROLEWARD_LLM_API_KEY` at
   process start and never written to a file. Published prices: input $0.05/M, output $0.17/M, cached
   input $0.01/M; context 1,000,000; output limit 16,384. The adapter **probes** JSON mode, usage
   fields, streaming, developer role, reasoning-effort support and `max_tokens` rather than assuming
   them, and records the probe result. A mismatch is a finding and a stop, never a silent fallback to
   another model or endpoint.
2. **The ledger is the cap (D-20).** A persisted `spend_ledger` holds integer micro-USD per call with
   reported, estimated or unknown usage. The gateway reserves a conservative per-call estimate before
   a live call and refuses with `BUDGET_EXCEEDED` when the remaining $30 cannot cover it. Unknown
   usage is recorded as unknown, never zero. A retry that may have been billed requires a fresh budget
   check. The $30 is shared by smoke, prompt optimization and any live regression; offline work is
   unaffected and does not consult the ledger.
3. **Optimization is measured, versioned and bounded (D-21).** A small labelled evaluation set scores
   each prompt variant deterministically (schema validity, span and reference exactness, schedule
   feasibility, citation support, criterion coverage) and records cost per variant. Only a variant
   that improves the pass rate at acceptable cost becomes a new prompt version, with a manifest entry
   and evidence; v1 assets stay readable. No model-as-judge loop runs inside the $30 budget. A
   promoted version either gains exact-key scripted responses for the offline suite or is recorded as
   live-only with the reason.

## Consequences

- The offline suite is unchanged by default: `ROLEWARD_LLM_MODE=fixture` remains the only mode the
  default tests and CI use, and live tests are opt-in (`-m live`).
- The ledger is an authoritative record, so a live run can be reported with real token and cost
  numbers rather than an estimate presented as fact.
- A provider change (model, price, endpoint, compatibility) becomes a recorded finding that stops
  live work instead of an invisible behaviour change.
- Prompt promotion is a versioned event; a live-only version is honest about not being in the offline
  fixture set rather than pretending coverage.

## Alternatives rejected

- **Trust the provider's own session cap.** Rejected: Deploy's total is not a hard limit, so the
  application cannot delegate the $30 cap to it.
- **Estimate after the call instead of reserving before it.** Rejected: it can overshoot the cap by a
  single large call.
- **Record unknown usage as zero.** Rejected: it understates spend and defeats the cap.
- **A model-as-judge optimization loop.** Rejected: unbounded cost and a judge that changes with the
  thing it judges; deterministic scorers are cheap and reproducible.

## Revisit trigger

Revisit if Deploy publishes a provider-enforced hard limit or a different price, if the model or
endpoint changes, if a promoted prompt needs a scripted counterpart that the determinism tests cannot
express, or if the $30 cap is raised or lowered by the owner. Every one of those is a recorded
decision, not a configuration tweak.

## Amendment — 2026-12-06: the optimization cycle is capped at $5

The owner lowered the cap for the prompt-optimization cycle only: `roleward.dev optimize-prompts`
defaults to `--budget-usd 5`, so one optimization pass costs at most five US dollars unless the operator
lowers the argument.
The reasoning is that a short measured pass is enough to prove D-21's harness and promote a variant if
one wins; a longer search can be approved later on this record's revisit trigger.

What does **not** change: the milestone's shared ledger cap stays $30 (D-20) and remains the stop for
every live call, including the smoke and the live journey; the pre-call reserve, the integer micro-USD
ledger, `BUDGET_EXCEEDED` and the "unknown usage is never zero" rule are unchanged. The optimization
command can never spend more than the ledger holds, and it stops at whichever is lower: its $5
argument or the remaining balance.

The CP13 live report states this cap, the actual optimization spend and the remaining balance.

## Amendment — 2026-12-06: the live completion ceiling is 32,768

LIVE.05 established that the pinned provider bills its reasoning channel as completion tokens and that
the largest planner and lesson prompts spent the entire 16,384-token completion budget on reasoning,
returning HTTP 200 with empty visible content at every ceiling tried (512 to 16,384) and with a JSON
response format. The ordinary prompts answer at 512 tokens.

The owner therefore authorised a **32,768-token completion ceiling** for live generation, with a bounded
re-run: one call at that ceiling costs at most 5,971 µUSD at the published rate, and up to twelve attempts
fit a 100,000 µUSD (0.10 USD) allowance inside the unchanged 30 USD ledger.

Consequences recorded here because they deviate from a documented number:

- `DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS` becomes 32,768 once the endpoint is proved to accept
  `max_tokens: 32768`; if the probe refuses it, the constant stays 16,384 and the limitation stands.
- `MAX_EXTRACTION_OUTPUT_TOKENS` — Engine Spec §4.4's 2,000-token completion ceiling — is raised to the
  same live ceiling, because every product generation path passes that constant and a 2,000-token request
  can never carry a reasoning answer. **The specification is not edited**; this decision governs the
  implementation until a specification revision says otherwise, and it is a recorded deviation.
- The reasoning mode is unchanged: no `reasoning_effort` field is sent on generation calls, so the model
  runs at the provider's default. The capability probe measures whether `reasoning_effort: "low"` is
  accepted; using it remains a separate owner decision.
- A ceiling is not a guarantee: if the model still spends 32,768 tokens on reasoning, the live result stays
  a reported limitation, never a retried loop.

## Amendment — 2026-12-06 (second): the ceiling is 2^16 = 65,536

The owner asked for a power-of-two ceiling larger than the first 64,000-token datum, so the live
completion ceiling is **65,536**. Two bounded live calls support it on the same large synthetic prompt:
at **64,000** the model returned `finish_reason=stop` with 1,760 visible characters (5,239 µUSD), and at
**65,536** it returned `stop` with 1,651 visible characters (5,553 µUSD). Every earlier ceiling from 512
to 32,768 ended at `length` with zero visible characters, so the empty answers were budget-bound, not a
non-terminating prompt.

`DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS` and `MAX_EXTRACTION_OUTPUT_TOKENS` both carry 65,536. The Engine
Spec §4.4 deviation stands as recorded below, and the specification is still not edited. The reasoning
mode is unchanged; the labelled comparison stands as measured at 32,768 because every labelled case
answers well below the ceiling.

## Amendment — 2026-12-08: default model for Deploy live mode

The owner approved DeepSeek V4.1 Flash 1017 as the default for live mode on official Deploy
endpoints. Use `deepseek-ai/deepseek-v4.1-flash-1017` for stable model provenance and a 300-second
request timeout when none is configured. An explicit model or timeout has priority. Fixture mode
remains the application's default mode, and other live endpoints require an explicit model.

On Deploy, DeepSeek returned HTTP 500 for the native JSON format probe under both model aliases.
The adapter omits that request and the undocumented developer role for those aliases on Deploy.
Plain completion, the reasoning option and streaming are still probed. Generated JSON goes through
the existing schema checks, business validation and bounded repair. A different provider or model
uses its existing capability checks. [DeepSeek API reference](https://deployai.readme.io/docs/deepseek)

Price DeepSeek input, output and cache reads at $0.10, $0.35 and $0.003 per million tokens. This
applies to live guards, queued dispatch admission and settlement. The historical GLM receipts keep
their recorded prices and the existing product budget cap stays $30. [Deploy pricing](https://deploy.com/pricing)

### What was measured, and what was not

Four synthetic cases ran against Deploy DeepSeek: one `j02` job analysis, then one full journey to
`export` and a resumed journey on the current prompts, then four held-out cases of the planner,
lesson, tutor and assessor. Every charge reproduces exactly from the rates above.

| Receipt | Result |
|---|---|
| `j02` job analysis, `analyse-job` v3, one request | Passed: schema valid, spans verified, committed. 7,206 micro-USD, 141 s |
| Full journey, prompts v3/v3/v1/v2/v2/v2, first attempt | Stopped at `analyse_candidate` with `INVALID_MODEL_OUTPUT`; `analyse-job` differed from the passing receipt |
| Resumed journey, prompts v3/v4/v1/v4/v3/v2/v1/v1 | Every stage through `export` committed or explicitly `limited`; candidate v4 and planner v4 passed |
| Held-out downstream cases | Tutor citations and assessor criteria passed; `lesson-references` failed schema validation and `planner-schedule` was infeasible at the sampled seed |

So the default rests on a model that completes Roleward's real pipeline with its current prompts and
prices correctly, not on a claim that every prompt variant is stable. Two held-out cases still fail,
which is a prompt and scoring finding for the optimization loop, not a reason to stay on GLM: the
GLM baseline passed 8 of 9 labelled cases on the same assets, so neither model is a clean 9/9.

The evidence files are local trial receipts, not repository content, because they are generated
data (`backend/data/` is gitignored). Reproduce one with `roleward.dev`'s journey harness and a
fresh migrated ledger; every receipt names the model, the prompt versions and the per-stage cost.
