# I5 live journey receipt — `LIVE.07`

**Run by:** the orchestrator, once, at the merged I5 head inside the integration checkout
(`C:/Python Projects/roleward`), not in a lane.
**Command:** from `backend/`:

```bash
ROLEWARD_ALLOW_NETWORK=1 \
ROLEWARD_LLM_BASE_URL=https://api-cdn.deploy.com/api/v1 \
ROLEWARD_LLM_MODEL=zai-org/glm-5.3-flash \
ROLEWARD_LLM_TIMEOUT_SECONDS=300 \
ROLEWARD_DB_PATH=<copy of the shared spend ledger> \
ROLEWARD_LIVE_JOURNEY_REPORT=../docs/evidence/i5/cp14/live-journey.json \
PYTHONIOENCODING=utf-8 uv run pytest -m live tests/live/test_live_journey.py -q
```

The credential came from `DEPLOY_API_KEY` in the process environment. It was never printed, logged
or written to any artefact, and the receipt carries no prompt, response, learner or source text.

## What happened

Two attempts were made. The first is reported because it is a harness defect that was found and
fixed, not a provider outcome; the second is the recorded evidence.

**Attempt 1 (23:41Z).** The journey committed `create_journey` and `capture_inputs`, then recorded
`analyse_job` as `refused INVALID_DOCUMENT` with no tokens and no charge. The real response was
`503 PROVIDER_UNAVAILABLE` — the live provider timed out at the default 60-second per-call timeout.
The harness had mapped every non-201 start to a fixed `INVALID_DOCUMENT`, so the receipt named the
wrong code and the wrong outcome kind.

**Harness fix (committed with this receipt).** `_start_run` now returns the closed code the failure
envelope carries, and a retryable provider or budget code is recorded as `limited` with the
`provider_unavailable` limitation instead of `refused`. A documented code is never replaced with a
fixed one. The offline suite still passes; `pyright` is 0.

**Attempt 2 (23:57Z–00:11Z, 13 m 46 s).** With `ROLEWARD_LLM_TIMEOUT_SECONDS=300`:

| Step | Outcome | Tokens (in/out) | Charged (micro-USD) |
|---|---|---|---|
| `create_journey` | committed | — | 0 |
| `capture_inputs` | committed | — | 0 |
| `analyse_job` | **committed** | 9,696 / 43,695 | **7,914** |
| `analyse_candidate` | refused, `INVALID_MODEL_OUTPUT` | — | 0 |

`stopped_at: analyse_candidate`. The receipt is `live-journey.json` in this directory; its balance
block is the shared ledger as read before the run (cap 30,000,000 micro-USD, spent 247,296,
remaining 29,752,704, floor for one journey 141,890).

## What this evidence establishes, honestly

- The live model path **works end to end for one extraction**: a real provider call produced a valid
  job analysis through the mounted routes, priced at 7,914 micro-USD (0.0079 USD), well inside the
  shared ledger and the pre-call floor.
- The journey **did not complete**. The candidate analysis returned output the strict candidate
  validator refused with `INVALID_MODEL_OUTPUT`, so no plan, lesson, tutor turn or assessment was
  reached. A limited outcome that is recorded is the evidence this card exists to produce; it is not
  a pass for the whole journey.
- **CP13 criterion 10 stays partial.** The live evidence requirement is now met with a named
  provider/validator finding instead of an unrun command, but a plan → lesson → tutor → assessment
  journey against the live provider has not yet been observed.
- No retry loop was run: the second attempt followed a harness fix (a defect that made the first
  receipt wrong), not a re-roll of a possibly-billed refusal. No ledger row moved for either refusal.

## Follow-up

- The candidate-analysis prompt/validator mismatch is the same class of finding as
  `docs/evidence/i2/cp13/live-provider-investigation.md`: the reasoning model's candidate extraction
  does not satisfy the strict document. Settling it needs a prompt or validator decision, not a
  retry, and stays a CP14/CP15 item.
- `F-I5-LIVE-01` records the harness defect; the fix is in `tests/live/test_live_journey.py`.
