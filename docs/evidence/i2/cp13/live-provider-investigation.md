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

## 32,768-token re-measurement (LIVE.06, 2026-12-06)

Lane A fast-forwarded from `f204c5f` to `f7361a4` with
`git merge --ff-only milestone-i2-i4`. The ordinary acceptance probe sent
`max_tokens: 32768` to Deploy's pinned `zai-org/glm-5.3-flash` endpoint before
either constant changed. Deploy accepted it, returned HTTP 200 with
`finish_reason=stop`, and reported 40 prompt and 57 completion tokens. The
ledger estimated the call at 12 µUSD.

Under the [ADR-013 owner decision](../../../decisions/ADR-013-live-provider-budget-prompt-optimization.md),
`DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS` moved from 16,384 to 32,768, and
`MAX_EXTRACTION_OUTPUT_TOKENS` moved from 2,000 to 32,768. The engine's
constant records the deviation from Engine Spec §4.4. Generation used the
provider's default reasoning mode.

### Synthetic matrix commands

These PowerShell invocations ran from `backend/`, in separate processes.
The first selects one ordinary case and temporarily prices its 32,768-token
envelope so the source constants can stay at their previous values until the
endpoint answers.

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
@(
    'from dataclasses import replace'
    'from pathlib import Path'
    'from roleward.dev import provider_probe as probe'
    'probe.build_matrix = lambda: (probe.ProbeCase("ordinary", 32768),)'
    'probe.EVALUATION_LIMITS = replace(probe.EVALUATION_LIMITS, max_output_tokens=32768)'
    'raise SystemExit(probe.probe_provider(Path("C:/Users/abaza/orca/workspaces/roleward/terrapin/backend/data/roleward.sqlite3")))'
) | uv run python -
exit $LASTEXITCODE
```

The second selects only the matching large case and uses the new limits.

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
@(
    'from pathlib import Path'
    'from roleward.dev import provider_probe as probe'
    'probe.build_matrix = lambda: (probe.ProbeCase("large", 32768),)'
    'raise SystemExit(probe.probe_provider(Path("C:/Users/abaza/orca/workspaces/roleward/terrapin/backend/data/roleward.sqlite3")))'
) | uv run python -
exit $LASTEXITCODE
```

### Synthetic matrix

| Prompt | Ceiling | HTTP | Finish reason | Visible chars | Prompt tokens | Completion tokens | Reasoning tokens | Reasoning chars | Total tokens | Cost (µUSD) |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ordinary | 32,768 | 200 | `stop` | 13 | 40 | 57 | 50 | 192 | 97 | 12 |
| Large | 32,768 | 200 | `length` | 0 | 1,545 | 32,768 | 32,769 | 101,894 | 34,313 | 5,649 |

Both requests reported zero cached input tokens. The large prompt consumed
the full completion budget and emitted zero visible characters. Deploy's
separate reasoning counter exceeded the completion count by one. Ledger
pricing used the reported completion count.

### Labelled comparison command

The default harness admission would reserve 30 × 5,971 = 179,130 µUSD
upfront for 18 cases and up to 12 compatibility requests. This one-off
invocation reserved 5,971 µUSD for the next serial request and kept the
harness's fresh ledger check before every call. Each group of at most six
512-token compatibility requests fits within that reservation. Transport
retries and case repairs were both zero. The harness loaded the same cases
and variants, ran its existing scorers, and wrote its standard report to the
new path. The two synthetic calls used 5,661 µUSD, so the requested
comparison allowance was 94,339 µUSD.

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
$env:ROLEWARD_LLM_MAX_RETRIES = '0'
$env:LIVE06_RERUN_BUDGET_USD = '0.094339'
if (Test-Path -LiteralPath '../docs/evidence/i2/cp13/prompt-optimization-32768.json') { throw 'Report already exists' }
@(
    'import json'
    'import logging'
    'import os'
    'from dataclasses import replace'
    'from decimal import Decimal'
    'from roleward.adapters.llm.live import PROBE_MAX_OUTPUT_TOKENS, LiveGateway, LiveProviderError'
    'from roleward.dev import cli, optimize'
    'from roleward.dev.provider_probe import render_response'
    'from roleward.engine.runtime.live_budget import CallCeiling'
    ''
    'guarded = optimize._guarded'
    'attempt = LiveGateway._attempt'
    'make_gateway = cli._LiveGatewayFactory.__call__'
    'limits = optimize.EVALUATION_LIMITS'
    'ceiling = CallCeiling.for_limits(limits)'
    'probe_call = CallCeiling(limits.max_context_tokens, PROBE_MAX_OUTPUT_TOKENS)'
    'assert limits.max_output_tokens == 32768 and limits.max_repairs == 0'
    'assert cli.SMOKE_PROBE_CALLS * probe_call.per_call_micro_usd <= ceiling.per_call_micro_usd'
    ''
    'def rolling_guard(request, *, ceiling, **kwargs):'
    '    return guarded(request, ceiling=replace(ceiling, calls=1), **kwargs)'
    ''
    'def charged_capability_probe(factory, variant, guard):'
    '    try:'
    '        return make_gateway(factory, variant, guard)'
    '    except LiveProviderError:'
    '        guard.record_unknown()'
    '        raise'
    ''
    'def measured_attempt(gateway, body):'
    '    generated = body.get("max_tokens") == limits.max_output_tokens'
    '    if generated:'
    '        assert "reasoning_effort" not in body'
    '    exchange = attempt(gateway, body)'
    '    if generated:'
    '        response = exchange.response'
    '        try:'
    '            document = None if response is None else response.json(parse_float=Decimal)'
    '        except (ValueError, RecursionError):'
    '            document = None'
    '        status = None if response is None else response.status_code'
    '        print(json.dumps(render_response(status, document), sort_keys=True), flush=True)'
    '    return exchange'
    ''
    'optimize._guarded = rolling_guard'
    'cli._LiveGatewayFactory.__call__ = charged_capability_probe'
    'LiveGateway._attempt = measured_attempt'
    'logging.getLogger("httpx").setLevel(logging.WARNING)'
    'raise SystemExit(cli.main(['
    '    "optimize-prompts", "--live", "--budget-usd", os.environ["LIVE06_RERUN_BUDGET_USD"],'
    '    "--db", "C:/Users/abaza/orca/workspaces/roleward/terrapin/backend/data/roleward.sqlite3",'
    '    "--report", "../docs/evidence/i2/cp13/prompt-optimization-32768.json",'
    '    "--baseline", "baseline-v1", "--candidate", "candidate-v2",'
    '    "--decision", "This pass measures both variants at 32768 tokens and keeps the baseline pin.",'
    ']))'
) | uv run python -
exit $LASTEXITCODE
```

### Labelled comparison results

| Variant | Cases | Passed | Case charges (µUSD) | Planner visible | Planner passed | Lesson visible | Lesson passed |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `baseline-v1` | 9 | 8 | 26,757 | 2 | 1 | 3 | 3 |
| `candidate-v2` | 9 | 6 | 31,621 | 2 | 1 | 3 | 1 |

All 18 labelled calls returned HTTP 200 with `finish_reason=stop` and visible
content. The baseline's planner schedule case and the candidate's planner schema,
lesson schema and lesson reference cases failed schema validation. The lesson
citation case passed for both variants. The separate large synthetic prompt still
exhausted 32,768 completion tokens. `v1` remains the pin. [Machine report](prompt-optimization-32768.json)

### Spend and balances

The comparison added 20 ledger rows. Sixteen estimated rows totalled 34,721 µUSD,
including the two compatibility probes at 124 and 103 µUSD. The four unknown rows
each charged the 5,971 µUSD ceiling after schema validation failed. The per-variant
case charges exclude the compatibility probes.

| Account | Cap (µUSD) | New charges (µUSD) | Remaining (µUSD) |
| --- | ---: | ---: | ---: |
| Labelled re-measurement | 94,339 | 58,605 | 35,734 |
| Whole card, including both synthetic calls | 100,000 | 64,266 | 35,734 |
| Shared milestone | 30,000,000 | 64,266 | 29,841,490 |

The same LIVE.04 and LIVE.05 ledger held 66,394 µUSD in cumulative spend at the
old ceiling. The existing ledger calculation raised the conservative charge on
each of its ten previous unknown rows from 3,186 to 5,971 µUSD. That difference
added 27,850 µUSD to the opening accounting balance, for an opening balance of
94,244 µUSD and a final balance of 158,510 µUSD in cumulative charges. The new
charges above are the actual ledger deltas at the common 32,768-token valuation.

### Verification

- `uv run pytest tests/adapters/test_live_gateway.py tests/invariants/test_provider_probe.py -q`
  passed 36 tests. `uv run python -m roleward.dev export-schemas --check` reported no drift.
- `uv run ruff check .`, `uv run mypy roleward` and `npx --no-install pyright` passed.
  Ruff formatting passed for all four changed Python files. The repository-wide
  `uv run ruff format --check .` still flags the pre-existing formatting issue in
  [`test_i3_sessions.py`](../../../../backend/tests/api/test_i3_sessions.py).
- The full offline run, `uv run pytest -q --tb=short`, reported 3,038 passed, 1 failed,
  1 skipped and 1 deselected. The failure is the hard-coded 2,000-token assertion in
  [`test_i1_extraction.py`](../../../../backend/tests/adapters/test_i1_extraction.py),
  which is outside this card's allowlist. The raised limit now rejects requests
  above 32,768 tokens.
- The original [`prompt-optimization.json`](prompt-optimization.json) was byte-unchanged.
  `git hash-object --no-filters` returned `32421fefb08be678987ef545fc05456b4d12925e`
  before and after the measurements.

## 64,000-token datum (2026-12-06, owner-requested)

One bounded diagnostic call at `max_tokens: 64000` on the same large synthetic prompt that had exhausted
every ceiling up to 32,768:

| Prompt | Ceiling | HTTP | Finish reason | Visible chars | Prompt tokens | Completion | Reasoning | Cost (µUSD) |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Large | 64,000 | 200 | **`stop`** | **1,760** | 1,545 | 30,358 | 29,662 | 5,239 |

The model terminated on its own with 1,760 visible characters: at 64,000 the large prompt is answered, so
the earlier empties were ceiling-bound rather than a non-terminating prompt. The call was charged 5,239
µUSD; the shared ledger moved from 232,836 to 233,506 µUSD of cumulative charges. No prompt or response
text is recorded here.

## 65,536-token confirmation (2026-12-06, power-of-two ceiling)

The owner set the ceiling to 2^16 = 65,536, larger than the 64,000-token datum, and one bounded call
confirmed it on the same large synthetic prompt:

| Prompt | Ceiling | HTTP | Finish reason | Visible chars | Prompt tokens | Completion | Reasoning | Cost (µUSD) |
| --- | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Large | 65,536 | 200 | `stop` | 1,651 | 1,545 | 32,203 | 31,517 | 5,553 |

`DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS` and `MAX_EXTRACTION_OUTPUT_TOKENS` now carry 65,536. Every ceiling
from 512 to 32,768 had returned `length` with zero visible characters on this prompt; 64,000 and 65,536
both return `stop`. The labelled comparison stands as measured at 32,768: its cases answer well below
the ceiling, so the higher bound changes no pass count. Shared ledger after this call: 247,296 µUSD of
cumulative charges, 29,752,704 µUSD remaining of the 30 USD.
