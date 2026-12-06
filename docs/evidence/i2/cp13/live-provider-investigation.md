# Live provider completion-ceiling investigation

LIVE.05 ran against Deploy on 2026-12-06 using `zai-org/glm-5.3-flash` through
Roleward's existing Chat Completions adapter. Lane A started clean and
fast-forwarded from `ef07d2d` to `d316b72`, which contains the requested base
`4fde34d`.

## Reproduce

Run from `backend/` in PowerShell with the operator's credential already in the
environment. The path is the existing LIVE.04 ledger designated by the coordinator.

```powershell
$env:PYTHONIOENCODING = 'utf-8'
$env:UV_NO_CACHE = '1'
$env:UV_NO_SYNC = '1'
if ([string]::IsNullOrWhiteSpace($env:DEPLOY_API_KEY)) { throw 'DEPLOY_API_KEY is empty' }
$env:ROLEWARD_LLM_MODE = 'live'
$env:ROLEWARD_LLM_BASE_URL = 'https://api-cdn.deploy.com/api/v1'
$env:ROLEWARD_LLM_MODEL = 'zai-org/glm-5.3-flash'
$env:ROLEWARD_LLM_API_KEY = $env:DEPLOY_API_KEY
$env:ROLEWARD_LLM_TIMEOUT_SECONDS = '240'
uv run python -m roleward.dev probe-provider --db 'C:/Users/abaza/orca/workspaces/roleward/terrapin/backend/data/roleward.sqlite3'
```

The ordinary request had 58 system and 52 user characters. The larger synthetic
planning request had 58 system and 4,296 user characters. Each request used the
same model and roles. The sweep uses the `max_tokens` field used by Roleward and
the installed Pi Deploy extension, whose GLM configuration also sets 16,384.
The general GLM API reference documents `max_completion_tokens`. No temperature
or reasoning effort parameter was sent. The large request's JSON trial changes
only the response format. [Plan and provider decisions](../../../../tasks/plan.md)
[GLM API reference](https://docs.deploy.com/glm-5-3-flash)
[Deploy harness guide](https://docs.deploy.com/harness-integrations).

## Live matrix

| Ceiling | Prompt | HTTP | Finish reason | Visible chars | Completion tokens | Reasoning tokens | Reasoning chars | Cost (µUSD) |
| ---: | --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| 512 | Ordinary | 200 | `stop` | 13 | 49 | 42 | 140 | 11 |
| 512 | Large | 200 | `length` | 0 | 512 | 516 | 2,322 | 166 |
| 2,048 | Ordinary | 200 | `stop` | 13 | 55 | 48 | 168 | 12 |
| 2,048 | Large | 200 | `length` | 0 | 2,048 | 2,049 | 5,520 | 366 |
| 8,192 | Ordinary | 200 | `stop` | 13 | 49 | 42 | 149 | 11 |
| 8,192 | Large | 200 | `length` | 0 | 8,192 | 8,192 | 24,626 | 1,471 |
| 16,384 | Ordinary | 200 | `stop` | 13 | 40 | 33 | 111 | 9 |
| 16,384 | Large | 200 | `length` | 0 | 16,384 | 16,387 | 54,488 | 2,864 |
| 16,384 | Large, JSON format | 200 | `length` | 0 | 16,384 | 16,384 | 50,601 | 2,803 |

Deploy reported `zai-org/glm-5.3-flash` and returned HTTP 200 on all nine calls.
Each ordinary call reported 40 prompt tokens. Each large call reported 1,545,
of which 1,536 were cached on the 2,048 plain call and the 16,384 JSON call.
Every total token count equalled prompt plus completion tokens. The renderer
emitted no request ID in its supported body formats.

## Completion accounting

The completion budget is shared. At 8,192, the large request returned HTTP 200
with `finish_reason=length`, exactly 8,192 completion tokens, exactly 8,192
reasoning tokens and zero visible characters. At 16,384, it again used the entire
completion budget and returned zero visible characters, reproducing the failure
shape seen in LIVE.04. The ordinary request stopped with visible content at every
tested ceiling. Its reported completion count exceeded its reasoning count by
seven tokens each time. Deploy documents reasoning as counted and billed in
output tokens. [Deploy reasoning](https://deployai.readme.io/docs/reasoning).

Deploy reported a separate top-level `usage.reasoning_tokens` count and distinct
`choices[0].message.reasoning_content` text in these replies. On the plain
large sweep, the reasoning count exceeded the total completion count by four at
512, one at 2,048, and three at 16,384. This makes subtraction unreliable as a
universal visible-token measure. The probe uses the visible character count for
the outcome and the provider's completion-token count for the ledger.

The smallest tested working ceiling for the ordinary prompt was **512 tokens**,
at **11 µUSD**. The large prompt yielded no visible content at any tested
ceiling through **16,384 tokens**. Its highest plain call cost **2,864 µUSD**.

The JSON-format request received HTTP 200 and the same `length` outcome with
zero visible characters. Both 16,384-token trials used the entire completion
budget. The JSON trial cost **2,803 µUSD**. The 61 µUSD difference is explained
by cached input. With zero visible content the trial could not verify JSON
conformance.

## Spend and balances

The probe added **9 estimated rows totalling 7,713 µUSD** to the shared ledger.
Deploy returned token counts without a cost field. The ledger priced those
counts at the published rates and rounded up in integer micro-USD. An
independent read confirmed the nine rows and unchanged count of ten prior
unknown-cost rows. [Deploy pricing](https://www.deploy.com/pricing).

| Account | Cap (µUSD) | Spend before (µUSD) | Spend after (µUSD) | Remaining (µUSD) |
| --- | ---: | ---: | ---: | ---: |
| Investigation | 1,000,000 | 0 | 7,713 | 992,287 |
| Shared milestone | 30,000,000 | 58,681 | 66,394 | 29,933,606 |

The recorded run checked both balances before each call at its requested
ceiling. The final command checks against the full **3,186 µUSD** per-call
envelope because the ledger charges that amount if usage is unknown. Every
call had enough remaining balance for the full envelope and supplied usage.

## Options and recommendation

| Option | Cost and risk | Owner decision |
| --- | --- | --- |
| Raise the completion ceiling | Each additional 1,000 fully used output tokens costs 170 µUSD at the published rate and can increase latency. The pinned configuration tops out at 16,384. A higher supported cap may still be consumed by reasoning. | Yes, for provider compatibility, adapter or configuration changes. |
| Use a non-reasoning model or a lower-thinking mode | GLM's documented `low` mode can reduce reasoning spend and latency. Measure it on the labelled cases because schedule quality and citation accuracy may drop. A different model would need separate capability and pricing verification. | Yes, for any model or mode change. |
| Trim or restructure the largest prompts | An offline trial costs no provider spend. Each 1,000 uncached input tokens removed saves 50 µUSD per live request at the published rate. Preserve constraints and citation provenance and re-run the existing deterministic scorers before a paid comparison. | No for an isolated offline trial. Approval is required for promotion. |
| Accept a limited live result and label it | No extra call cost. The demo can show an explicit bounded failure or limited result for affected planning and lesson cases. These cases remain unavailable live until validated generation succeeds. | No for accurately labelling CP13 evidence. Accepting a permanent product limitation requires an owner decision. |

For CP13, report the bounded live limitation. Start remediation with a scoped,
offline prompt restructuring trial and retain the schedule and citation checks.
If the held-back cases still exhaust the budget, seek owner approval for a
measured `low`-mode comparison before changing the ceiling or model.
[GLM API reference](https://docs.deploy.com/glm-5-3-flash)
[Deploy pricing](https://www.deploy.com/pricing)
[ADR-013](../../../decisions/ADR-013-live-provider-budget-prompt-optimization.md).

If the demo needs these large calls, propose **32,768 completion tokens per
large call** as the next test ceiling. That doubles the observed failing
ceiling. Confirm the endpoint supports it and require a labelled planner and
lesson rerun to pass before relying on it. At current rates, one call with
8,000 uncached input tokens and 32,768 completion tokens costs at most
**5,971 µUSD**. For up to 12 total attempts, including any probes or retries,
the bound is **71,652 µUSD**. A **100,000 µUSD ($0.10)** demo allowance covers
that envelope and remains subject to the shared ledger. Raising the dollar
allowance alone cannot give an individual completion more tokens.

## Verification

- Probe invariants and mocked live adapter tests passed, 10 and 25 respectively.
  The CLI help command succeeded.
- Backend Ruff lint, mypy and Pyright passed. Ruff format passed for all three changed Python files.
  The full format check reported a pre-existing issue in
  `backend/tests/api/test_i3_sessions.py`, outside this card's allowlist.
- No prompt or response text appears in this artefact. It records counts and
  protocol metadata without HTTP headers or credentials.
