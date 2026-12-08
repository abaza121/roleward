# Roleward I2–I4 orchestration brief

**Active milestone:** `milestone-i2-i4` in `C:/Python Projects/roleward`. **Plan:** [tasks/plan.md](plan.md).
**Working checklist:** [tasks/todo.md](todo.md). **I1 is closed at CP10**; its plan and task list are
in git history on `milestone-I1`. This brief supplies the operating rules, lane ownership, dispatch
commands and gates. Feature implementation belongs to Orca workers.

Read first: [AGENTS.md](../AGENTS.md), [plan](plan.md), [todo](todo.md),
[backlog status](../docs/backlog-status.md), [decision index](../docs/decisions/index.md),
[CP10 record](../docs/evidence/i1/cp10/README.md) and [.orca/state.json](../.orca/state.json).

## Authority and scope

The owner approved the combined I2–I4 plan on 2026-12-05, including O-1…O-7 and D-11…D-25. **CP11 is
the only entry gate:** record the owner approval, verify I1 CP10, run the baseline, reset the four
lanes and write the CP11 receipt before dispatching any worker.

- **Synthetic data only.** No real CVs, job adverts, learner content, accounts or secrets.
- **Live model is authorized:** Deploy OpenAI-compatible endpoint, `zai-org/glm-5.3-flash`, key from
  `DEPLOY_API_KEY`, **$30 USD** total live-model budget. It is the product model, not the worker model.
- **Live search is authorized:** free allowlisted providers by default (Microsoft Learn, MDN,
  Wikipedia, Stack Exchange); Brave optional if `BRAVE_API_KEY`/`ROLEWARD_SEARCH_API_KEY` is present.
  Search has its own request budget and no USD cost; no arbitrary open-web scraping.
- **P1 is included.** After CP13 the run continues into wave 6 without a new instruction; wave 7
  breadth follows while the run continues. There is **no morning cutoff**.
- **No I1 carry-over.** I1 is closed; if a CP10 card is found open, stop and report.

Six specifications are untouched. Worker allowlists are exact. Only the owner grants a scope,
allowlist, dependency or hard-gate exception. Keep `reference/` untouched.

## Orca only — four lanes

At most **four** workers alive, one per worktree. The integration checkout
`C:/Python Projects/roleward` is reserved for the orchestrator. Never create a fifth worktree.

| Lane | Worktree path | Primary responsibility |
|---|---|---|
| A | `C:/Users/abaza/orca/workspaces/roleward/oystercatcher` | Planning: scheduler, planner, plan generation/approval, plan document, plan routes/page, P1 revision |
| B | `C:/Users/abaza/orca/workspaces/roleward/terrapin` | Sources/search: packs, passage index, notebook selection, retrieval, private sources, search providers, query planner, live search wiring, sources/notebook UI |
| C | `C:/Users/abaza/orca/workspaces/roleward/skate` | Teaching: lesson, rubric freeze, session, citations, tutor, exposure, HTML extractor, assessment/feedback UI, progress |
| D | `C:/Users/abaza/orca/workspaces/roleward/comber` | Evidence: attempts, assessor, evidence/projection, disputes, readiness, export, journey/account deletion, readiness/export/account UI |

Every worker launch:

```bash
orca orchestration worker-start --environment local \
  --task "$orcaTaskId" \
  --worktree "path:$lanePath" \
  --agent pi \
  --model opencode-go/deepseek-v4.1-flash \
  --effort max \
  --json
```

`--effort max` is the owner's setting for Pi workers (Orca maps it to Pi thinking). Do not substitute
another model or effort. The product's live model is GLM 5.3 Flash through Deploy; the worker model is
DeepSeek V4.1 Flash.

### Lane state at the transition

Verified 2026-12-05 against `milestone-i2-i4` at `d22ec41`:

| Lane | Current branch / HEAD | Action |
|---|---|---|
| A `oystercatcher` | `abaza121/i1-33-prereq-gap-reads` / `4584e9d` | ancestor; fast-forward |
| B `terrapin` | `abaza121/i1-37-seed-addendum` / `c2f4b06` | one lane-side merge; inspect, back up and reset only if the diff is stale docs/tests |
| C `skate` | `abaza121/i1-c-canonical-seed` / `5baf97b` | one lane-side merge; same check |
| D `comber` | `abaza121/i1-34-golden-journey` / `e5a4638` | ancestor; fast-forward |

For B and C the unique commit is a lane-side merge and `git diff --stat milestone-i2-i4..<lane>` shows
only stale I1 docs/tests, not feature work. Before resetting: confirm `git status --porcelain` is empty,
record `git update-ref refs/backup/i2-lane-<name>-<sha> <laneHead>`, then
`git reset --hard milestone-i2-i4`. If any unique feature or uncommitted file exists, stop and report.
Never reset a dirty lane, never clean a recoverable lane, never reuse an old dispatch.

## Shared-file ownership

Only the named card, on the named lane, writes these paths. Everything else returns to the
orchestrator.

| Files | Owner |
|---|---|
| `engine/contracts/**`, `contracts/schema_manifest.py` and the schema inventory | X.03 only |
| `migrations/versions/0005_i2_i4_derived.py`, `adapters/persistence/**`, `engine/ports/store.py`, migration helpers | X.04 only |
| `engine/runtime/operation_registry.py`, `api/composition.py`, `api/telemetry.py`, `api/settings.py`, `.env.example` | X.05; X.09 and LIVE.01 add only the agreed factory/lease settings after X.05 |
| `api/app.py`, `api/routes/__init__.py`, `openapi.json`, `frontend/src/api/generated.d.ts` | X.10 only |
| `frontend/src/app/routes.tsx`, `frontend/src/components/Layout.tsx` | W.09 then W.10 only |
| `backend/pyproject.toml`, `backend/uv.lock` | LIVE.01 (httpx runtime move), then SEARCH.02 (beautifulsoup4 4.15.0) after LIVE.01 merges |
| `engine/runtime/planning.py` | I2.01–I2.04, P.04 (lane A, sequential) |
| `engine/runtime/notebook.py` | I3.01, I3.03, I3.04, I3.10, SEARCH.03, SEARCH.04 (lane B, sequential) |
| `engine/runtime/assessment.py` | I4.02, I4.04, P.06 (lane D, sequential) |
| `engine/runtime/session.py` | I3.06, I3.11, P.05 (lane C, sequential) |
| `engine/runtime/deletion.py` | I4.07, I4.09 (lane D, sequential) |
| `engine/runtime/export.py`, `contracts/export.py` | I4.06 (lane C) |
| `engine/ports/search.py`, `engine/ports/extract.py`, `adapters/search/**`, `adapters/extract/**` | SEARCH.01/02 only |
| `frontend/src/features/plan/**` | W.01 then P.07 (lane A) |
| `frontend/src/features/notebook/**` | W.02, W.03, W.04 (lane B), then P.05 (lane C after CP13) |
| `frontend/src/features/assessment/**`, `progress/**` | W.05/W.06 (lane C) |
| `frontend/src/features/readiness/**`, `export/**`, `settings/**` | W.07/W.08/W.11 (lane D) |
| `tasks/**`, `docs/decisions/**`, `docs/backlog-status.md`, `docs/evidence/**`, `.orca/**` | Orchestrator only |

Frozen in all waves: `reference/**`, `backend/tests/conftest.py`, `.github/workflows/ci.yml`,
`AGENTS.md`, the six specification files. No `git add -A`; add explicit paths. No generated artifact
is hand-edited; regenerate it in its owning card.

## Wave schedule

Read across a row for parallel dispatch. Dependencies from earlier rows must be merged and verified.
An internal gate is decided from integration evidence; CP11 and CP13 wait for the owner.

| Wave | A (planning) | B (sources/search) | C (teaching) | D (evidence/live) | Gate |
|---:|---|---|---|---|---|
| 0 | X.03 → X.04 → X.05 | X.06 | X.07 | X.08; X.09; LIVE.01; LIVE.02 | Internal 0: contracts/migration/catalogue/assets/corpus/runner/live adapter and ledger; **CP11** before dispatch |
| 1 | I2.01–I2.05 | I3.02 → I3.01, I3.03, I3.04, I3.10, SEARCH.01, SEARCH.04 | I3.05–I3.08, I3.11, SEARCH.02 | I4.01–I4.05 | Internal 1: scheduler T11–T13, packs/retrieval, lesson/tutor, assessment/evidence, mocked search; full backend gate |
| 2 | I2.06 | I3.09, SEARCH.03 | I4.06 | I4.07, I4.08, I4.09, X.11 | Internal 2: mount X.10, OpenAPI/types drift, account/journey deletion, search wiring, budgets; full backend gate |
| 3 | W.01 | W.02, W.03, W.04, W.09, W.10 | W.05, W.06 | W.07, W.08, W.11 | Internal 3: typecheck, lint, component, build, axe 0 and keyboard on every new route |
| 4 | G.01 | G.02 | G.03 | G.04 | Internal 4: golden backend, isolation, browser, full regression; G.05/G.06 orchestrator |
| 5 | — | search live smoke evidence | LIVE.03; LIVE.04 with orchestrator | — | Internal 5: live probe, $30 ledger, prompt optimization, source demo; then **CP13** |
| 6 | P.04, P.07 | — | P.05 | P.06 | P1 internal gate; CP13 is not a stop |
| 7 | — | P.01, P.03 | P.02 | — | Breadth; continue while the run continues |

Search provider/extractor land in wave 1 before `SEARCH.03` wires the live pack in wave 2. `LIVE.03/04`
run only after the offline golden and full backend gate are green. X.10 is the only mount card; it
depends on I2.06, I3.09, I4.08 and I4.09. W.09 may run as soon as W.01 and W.04 land; W.10 follows
W.05–W.08 and W.11.

## Dispatch procedure

1. **Preflight.** Confirm `git branch --show-current` is `milestone-i2-i4`, tree clean, HEAD matches
   the CP10 tip, and `docs/evidence/i1/cp10/README.md` records the owner pass. Load the installed guide
   with `orca skills get orchestration`. Run `orca status --json`,
   `orca orchestration run-current --json`, `orca worktree ps --json` and
   `orca orchestration task-list --environment local --json`. Record the baseline counts.
2. **CP11.** Run the backend and frontend baseline (below). Create the I2–I4 run:
   `orca orchestration run-create --environment local --objective "Implement the approved Roleward I2–I4 plan" --json`,
   then `run-use --id $runId`. Record the run, branch, lane heads, model/effort, budgets, owner
   approvals and CP11 evidence in `.orca/state.json` under a new `i2i4` section. Do not overwrite the
   I0/I1 history. Write `docs/evidence/i2/cp11/README.md`.
3. **Specs.** For each card write `.orca/specs/<card>.md` from `tasks/todo.md`: copy Deliverable,
   Acceptance, Allowlist and dependencies verbatim; add branch/base SHA, absolute lane path, prior
   merge IDs, approved decisions, the model/search/budget constraints and the reporting format. The
   spec must stand alone. Freeze it at task creation.
4. **Lane sync.** Check `git -C "$lanePath" status --porcelain` is empty. Fast-forward only:
   `git -C "$lanePath" merge --ff-only milestone-i2-i4`, then verify
   `git -C "$lanePath" rev-parse HEAD` equals the integration HEAD. For the B/C transition reset, see
   the lane table above. Never reset a dirty lane or one with unmerged feature work.
5. **Task creation.** Create tasks in dependency order. Use the actual Orca task IDs from prior
   receipts as dependencies, not the local card labels:

```powershell
$depsJson = ConvertTo-Json -InputObject @($dependencyIds) -Compress
orca orchestration task-create --environment local `
  --spec-file ".orca/specs/$card.md" `
  --task-title "$card $title" `
  --deps $depsJson --json
```

6. **Start.** One worker per ready card, no more than four alive. Create all ready tasks and starts
   from one orchestration shell operation once each lane passes the check, collect the receipts,
   record task/dispatch IDs and end the turn. Orca wakes the orchestrator. Never poll a healthy wave.
   Never start a duplicate after an unknown result; recover with the same request ID.
7. **Trust prompts.** Person-only. Give the owner the terminal handle and the prompt; leave the lane
   and prompt alone until the owner returns control.
8. **Mail.** Read deliverables with
   `orca orchestration check --run $runId --terminal $terminalHandle --json`. If a handle changes and
   `consumer_fenced` appears, use
   `orca orchestration inbox --terminal "run:$runId" --limit 5 --full`; reply with
   `reply --id <message-id>` or steer with `send --to dispatch:<dispatch-id>`.

## Integration procedure

1. Read the report, worker commit(s), commands and failures. Confirm the dispatch settled, every diff
   path is inside the allowlist, no real data or secret appears, and the planned verification actually
   ran. Compare reported output with the integration result.
2. Re-check `orca worktree ps --json`, match the absolute lane to its branch and worker SHA, and
   confirm `milestone-i2-i4` in the integration checkout. Merge with
   `git merge --no-ff <lane-ref> -m "<truthful imperative subject>"`. Mechanical conflicts only;
   semantic conflicts stop and return to the worker.
3. Re-run the card's acceptance in the integration worktree. At wave close run the full affected
   gates. A clean worktree is required. Hold the next gate on a post-merge failure and fix forward;
   never amend integration history while lanes are synced.
4. Update `tasks/todo.md`, `docs/backlog-status.md`, the decision index/ADRs, the privacy inventory,
   `.orca/state.json` and the wave receipt. A card is checked only after its evidence is recorded.
5. Report per wave: **Task | Outcome | Worker and merge SHA | Integrated evidence | Next**. Per gate:
   **Criterion → Evidence → Pass/fail**.

## Baseline and gates

From `backend/` with a fresh temporary `ROLEWARD_DB_PATH`:

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy roleward
uv run pytest -q
uv run python -m roleward.dev check-migrations
uv run python -m roleward.dev export-schemas --check
uv run python -m roleward.dev export-openapi --check
uv run python -m roleward.dev check-fixtures
uv run python -m roleward.dev verify
```

From `frontend/`:

```bash
npm ci
npm run gen:api
git diff --exit-code -- src/api/generated.d.ts
npm run typecheck
npm run lint
npm run test -- --run
npm run build
```

Then `uv run pytest tests/security/test_secret_handling.py -q` from `backend/` against the build, and
`npx --no-install pyright` from the repository root. CP11 records the counts, skips, advisories and
any pre-existing failure. CP13 runs the same set from a clean checkout with the full §4 criteria in
`tasks/plan.md`.

## Live model and live search

**Live model.** Only the LIVE cards may set `ROLEWARD_LLM_MODE=live`. Use the owner's existing key:

```bash
export ROLEWARD_LLM_MODE=live
export ROLEWARD_LLM_BASE_URL=https://api-cdn.deploy.com/api/v1
export ROLEWARD_LLM_MODEL=zai-org/glm-5.3-flash
export ROLEWARD_LLM_API_KEY="$DEPLOY_API_KEY"
export ROLEWARD_LIVE_BUDGET_USD=30
```

Never echo the key, run the shell with `set -x` around it, write `.env`, or put it in a spec, log,
report or export. Live tests are opt-in (`-m live`) and never run in CI. `LIVE.02` enforces the $30
ledger before each call; `LIVE.03/04` optimize prompts only after the offline golden is green. A 401,
403, unexpected price or missing usage is a finding and a stop, not a retry loop.

**Live search.** Free allowlisted providers need no key: Microsoft Learn, MDN, Wikipedia and Stack
Exchange, with `beautifulsoup4==4.15.0` extraction. Brave is optional:
`ROLEWARD_SEARCH_PROVIDER=brave` and `BRAVE_API_KEY`/`ROLEWARD_SEARCH_API_KEY`. Search is request
budgeted (3 topics × 3 queries × 10 results, 5 sources/topic, 2 MiB, 30 s, cache). No arbitrary
open-web scraping, no headless browser, no private query text, no full-text redistribution. A 429,
quota, parse failure or rights refusal is a `limited` pack and a recorded finding. `SEARCH.03` must
produce one live source with an exact citation for the demo; otherwise the limited path is shown and
reported honestly.

## Stop and escalate

Stop and report, preserving state, when:

- CP11 cannot be recorded, I1 CP10 is not genuine, or the baseline is red.
- An unrecorded decision or scope change is needed, or a hard gate awaits the owner.
- A real datum, credential or PII appears; a provider call is proposed outside LIVE/SEARCH; a live
  cap is reached; a search provider's terms are unclear.
- A task fails twice, a worker writes outside its allowlist, a lane is dirty/diverged/locked, or Orca
  refuses the named model, worktree or trust prompt. Do not substitute a model, create a fifth lane,
  clean a recoverable lane or answer a trust prompt.
- A semantic conflict or a post-merge gate failure appears. Do not weaken, skip or delete a test to
  reach green. A boundary change may update only the direct assertions of the old boundary.

## Reporting and commits

Use imperative, sentence-case subjects of at most 72 characters, no final period and no milestone,
branch or task ID. One logical change per commit. Merge subjects say what was integrated. Bodies may
reference an ADR or requirement ID and wrap at 72 columns. Never rewrite published history.

At CP13 include changed files, commands actually run, results, actual engineering hours versus the
plan estimates, elapsed worker time separately, the $30 live spend, search source/cost evidence,
scope deviations, residual limitations and the P1 continuation status. A green fixture result does
not close a live or deployed gate, and a pending owner gate does not idle the run: continue into P1
after the CP13 evidence is assembled unless the owner stops it.

## First 30 minutes

1. Verify branch `milestone-i2-i4`, clean tree, CP10 record, and the four lane paths. Record baseline.
2. Create the I2–I4 Orca run and bind it; write `.orca/state.json` `i2i4`.
3. Prepare the lane reset/fast-forward; write `docs/evidence/i2/cp11/README.md`.
4. Dispatch wave 0 in dependency order: X.03→X.04→X.05 on A, X.06 on B, X.07 on C, X.08→X.09→LIVE.01/02
   on D. Merge contracts and migration before dependent cards.
5. At Internal 0, run the full backend gate, refresh `.orca/state.json` and dispatch wave 1.
