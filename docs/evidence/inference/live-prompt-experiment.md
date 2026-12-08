# Live prompt and reasoning experiment — INF-LIVE-01 receipt

- **Owner instruction:** Q-LR-009 (2026-12-07): one live experiment on the extraction hotspot, 2,000,000 micro-USD (2 USD).
- **Model:** `zai-org/glm-5.3-flash`
- **Created at:** `2026-12-07T21:04:21.667714+00:00`
- **Approved cap:** 2000000 micro-USD
- **Spent:** 33889 micro-USD, including 335 micro-USD of per-prompt adapter probe calls that are not cells
- **Calls:** 18
- **Stop reason:** `completed`

## Cells

| Prompt | Effort | Sample | Validated | Requirements | Explicit | Inferred | Verified spans | Unknowns | Input tokens | Output tokens | Cost micro-USD | Charged micro-USD | Latency ms | Error |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| v2 | default | 0 | True | 1 | 1 | 0 | 1 | 7 | 4766 | 15919 | 2946 | 2946 | 126414 | unknown |
| v2 | default | 1 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 133478 | PROVIDER_UNAVAILABLE |
| v2 | default | 2 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 146996 | PROVIDER_UNAVAILABLE |
| v2 | low | 0 | True | 0 | 0 | 0 | 0 | 7 | 4766 | 305 | 291 | 291 | 3767 | unknown |
| v2 | low | 1 | True | 1 | 1 | 0 | 0 | 8 | 4766 | 2529 | 485 | 485 | 18954 | unknown |
| v2 | low | 2 | True | 1 | 1 | 0 | 0 | 7 | 9733 | 3217 | 852 | 852 | 26113 | unknown |
| v5 | default | 0 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 140899 | PROVIDER_UNAVAILABLE |
| v5 | default | 1 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 120386 | PROVIDER_UNAVAILABLE |
| v5 | default | 2 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 106888 | PROVIDER_UNAVAILABLE |
| v5 | low | 0 | False | 0 | 0 | 0 | 0 | 0 | 7354 | 3652 | 991 | 991 | 32070 | INVALID_MODEL_OUTPUT |
| v5 | low | 1 | False | 0 | 0 | 0 | 0 | 0 | 7107 | 2750 | 561 | 561 | 23151 | INVALID_MODEL_OUTPUT |
| v5 | low | 2 | True | 5 | 5 | 0 | 0 | 4 | 7392 | 4183 | 950 | 950 | 31972 | unknown |
| v6 | default | 0 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 121631 | PROVIDER_UNAVAILABLE |
| v6 | default | 1 | False | 0 | 0 | 0 | 0 | 0 | 7795 | 13567 | 2554 | 2554 | 105091 | INVALID_MODEL_OUTPUT |
| v6 | default | 2 | False | 0 | 0 | 0 | 0 | 0 | unknown | unknown | unknown | 3186 | 112071 | PROVIDER_UNAVAILABLE |
| v6 | low | 0 | True | 1 | 1 | 0 | 0 | 5 | 7804 | 2194 | 622 | 622 | 18193 | unknown |
| v6 | low | 1 | True | 1 | 1 | 0 | 0 | 6 | 3711 | 2493 | 467 | 467 | 19040 | unknown |
| v6 | low | 2 | True | 1 | 1 | 0 | 0 | 5 | 3711 | 2879 | 533 | 533 | 21439 | unknown |

## Reproduction

```sh
cd backend
PYTHONIOENCODING=utf-8 uv run python -m roleward.dev.live_prompt_experiment \
  --approve-live-spend --budget-micros 2000000 --max-calls 18 --max-elapsed-seconds 2700 \
  --db <freshly migrated disposable database>
```

## Limitations

- One synthetic advert, one task and one model: the result is indicative only and cannot describe another advert, task or provider.
- At most 18 cells, far below the 20 completed samples per arm the C06 promotion floor requires, so no prompt or reasoning policy is promoted on this evidence.
- Each prompt version's capability probe is charged against the cap but is not a cell; `spent_micros` therefore exceeds the summed cell charges by the probe spend.
- A cell whose provider reported no usage is charged at the per-call ceiling and reports no cost, so its charge overstates its real price rather than understating it.
- `validated` means the response satisfied `JobAnalystProposal`; catalog membership is not re-checked here, and `verified_spans` counts spans whose excerpt is the synthetic capture's exact slice.
- The experimental prompts v5 and v6 are unregistered: the application still sends v2 and no reasoning member, and nothing here is a product default change.
- No prompt text, response text, source excerpt, reasoning text, URL or credential is stored in this receipt or in its JSON form.

## Relabelling

The two experimental prompts were measured under the working labels `v3` and `v4`. The production
live-analysis repair reserved `analyse-job/v3` while this card was in flight, so the same contracts
were published as `v5` (terse) and `v6` (structured) before this evidence commit and every row above
carries the published label. Only the version label in each prompt's header and metadata moved; the
contract did not change, no production or candidate prompt was touched, and no figure was
recomputed.
