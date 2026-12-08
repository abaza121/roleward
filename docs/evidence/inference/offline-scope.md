# Inference workstream — offline scope and rollout disposition

Status: **internal record, 2026-12-07, integration head `914c57f`.** This records what the inference
workstream delivered, what it deliberately did not measure, and how to roll it back. It claims no
CP-INFER signoff, no beta readiness, no live speed-up and no promotion. It supplements
[`analysis-comparison.md`](analysis-comparison.md), [`learning-comparison.md`](learning-comparison.md)
and [`live-prompt-experiment.md`](live-prompt-experiment.md); it does not rewrite any earlier
milestone record.

## 1. What is implemented

| Area | Delivered | Default |
| --- | --- | --- |
| Durable job operation | Additive `start`/`status`/`latest`/`retry` routes, a claim-and-lease worker, dispatch marker + spend hold, `interrupted`/unknown recovery, explicit idempotent retry with committed-child adoption | **Worker off** (`ROLEWARD_ANALYSIS_WORKER_ENABLED=False`); legacy `/analyses` unchanged |
| Durable Review | One parent with `job`/`candidate`/`gaps` child rows, `run_split` serial/two-way, recovery from committed children/gap, review retry | **Serial**; two-way behind `ROLEWARD_ANALYSIS_REVIEW_TWO_WAY_ENABLED=False` |
| Spend safety | Reservation port, hold before marker, one settlement, one ledger row per settled dispatch (known/estimated/unknown, never zero) | Applied when the worker is enabled |
| Progress UI | Goal and Review start/follow/reattach one operation, render server steps, explicit retry, foreign-run refusal, serial fallback on an older build | Durable path when the additive route exists; fallback behind one 404/405 probe |
| Contract | Frozen additive OpenAPI schema, generated client, legacy `/analyses` digest unchanged | Current |
| Analysis prompts | v3 job and candidate prompts with exact-span worked examples; v2 assets and results retained | **v3 pinned** (`ANALYST_PROMPT_VERSION="v3"`); gap analyst v1 |
| Repair diagnostics | One permitted repair names a closed category (`malformed_json`, `missing_field`, `span_bounds`, `basis_priority`, `skill_identifier`, `generic_schema`) | Current |
| Benchmarks | Analysis comparison, learning comparison, live prompt/reasoning experiment, compact-proposal prototype | Scripted/unmeasured; no live analysis comparison |

## 2. Compatibility and recovery

- **Legacy API:** the additive mount does not change the `/analyses` request, response, status or
  error envelope; A07 freezes a digest equal at the `7ea38f5` baseline and at the current head.
- **Prompts:** v1/v2 assets and their committed responses stay readable; a completed v2 result
  re-validates after the pin moves to v3. The compatibility digest includes the prompt version, so a
  changed pin is not reused as though it were the old one.
- **Recovery:** a claim is one `BEGIN IMMEDIATE` with a lease token and generation; a settlement is
  idempotent; an expired dispatch with a marker and no receipt becomes `interrupted` with unknown
  usage; a restart re-renders an `analysis_committed` result without a provider call; Review resumes
  only the missing child and reuses a compatible committed child by its stored identifier.
- **Scoping:** every read and write is owner/journey scoped; a foreign or unknown identifier is the
  same not-found; results are read from the existing detail routes, never the status document.

## 3. Known limits

- **No live analysis comparison.** C07 records `unmeasured` /
  `no_live_approval_for_analysis_comparison`. The scripted rows are synthetic and promote nothing.
- **The live prompt/reasoning experiment is indicative only:** 18 cells, three per arm, 33,889
  micro-USD of the owner's 2,000,000 cap. `low` reasoning validated 9/9 cells against 4/9 default,
  and only 1/18 produced an exactly verified span. It is not an analysis comparison and not a
  promotion.
- **Two-way Review is unmeasured live** and stays off; only the offline strategy tests prove ordering
  and bounded overlap.
- **Browser evidence is fixture-backed** (`infer-progress.spec.ts`, and the whole-journey suites use
  fixture servers or the mounted app in fixture mode); no live provider or production authorization
  is proved there.
- **Spend edge:** a `scope_is_serial` admission takes no hold and records no row; cached input tokens
  are not stored on a run, so an estimate prices the whole prompt at the input rate (overstates, never
  understates).
- **Provider credential:** the owner-added agent lanes F/G still fail with a Deploy `401 Invalid or
  expired token`; that is the agent credential, not the product `DEPLOY_API_KEY`, and no product live
  call was made in this run.
- **Live analysis repair plan** (`tasks/live-analysis-repair-plan.md`): steps 1–3 are merged
  (v3 prompts, exact-span regression, classified repair). Steps 4–5 need the active build revision
  identified at rollout and an owner-approved full-flow live smoke; they are deferred, not claimed.
- **LR-18 (public landing)** stays parked until ADR-016's visual/content reference exists. CP14 and
  CP15 remain owner reviews; no signoff or beta readiness is claimed.

## 4. Variant disposition

| Variant | Evidence | Disposition |
| --- | --- | --- |
| Buffered default, default reasoning | Current policy; CP-INFER-2 gates | **Keep** |
| Streaming diagnostic | Offline observation tests; no live analysis comparison | **Defer** (available for a bounded live receipt) |
| Low reasoning | 9/9 validated vs 4/9 default in 18 cells; exact spans 1/18 | **Defer promotion**; re-measure with v3 prompts and ≥20 samples |
| Two-way Review | Offline ordering/overlap/recovery tests; unmeasured live | **Defer**; setting off |
| Compact extraction proposal | Fixture prototype, scripted byte proxy, not report-eligible | **Defer**; needs a live same-transport comparison |
| v3 analyst prompts | Confirmed defect fix; v2 examples refused, v3 examples exact | **Ship** (correctness, not a speed claim) |
| Durable queue/worker | Offline end-to-end, recovery and spend tests | **Ship the code, keep the worker off** until an operator enables it |

## 5. Rollout and rollback

- **Rollout:** start the API with the worker disabled (current default). Enable the worker only for a
  bounded pilot after CP-INFER-3's recorded decision; then verify a queued job and a durable Review
  over the proxy. Keep two-way off until a live comparison and an operator decision support it.
- **Rollback:** disable the worker (no new queued work; committed results stay readable), keep
  two-way off, and redeploy the previous build if needed. Prompt rollback is a version pin change,
  not an asset edit: v2 assets and responses remain stored, and v2 results are still readable.
  The schema is additive (`0007`), so the previous build reads the same database.
- **What not to do:** do not hand-edit `openapi.json` or the generated client, do not delete v2
  assets, do not mark a scripted gain as measured, and do not enable the worker without a recorded
  budget scope.

## 6. Reproduction

From `backend/`: `uv run pytest -q -p no:randomly`, `uv run python -m roleward.dev
benchmark-inference --scenario analysis --mode scripted`, `--scenario learning --mode scripted`,
`check-migrations`, `export-schemas --check`, `export-openapi --check`, `check-fixtures`,
`verify --db <temporary migrated database>`. From `frontend/`: `npm run typecheck`, `npm run lint`,
`npm run test -- --run`, `npm run build`, `npm run gen:api`, and (serial) `CI=1 npm run test:e2e`.
The CP-INFER-2 checkpoint records the counts for this head.
