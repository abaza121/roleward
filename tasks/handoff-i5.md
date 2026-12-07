# Orchestrator handoff — Roleward I5

You are the orchestrator for milestone **I5** in `C:/Python Projects/roleward`, taking over from the
orchestrator that ran waves 0–1 and opened wave 2. Read this whole file before acting. The
repository, `orca orchestration` and `.orca/state.json` (key `i5`) are the sources of truth;
`.orca/handoff-i5.md` is a working copy of this brief, and `tasks/plan.md` + `tasks/todo.md` hold the
approved plan and the card ledger.

## 0. Your job

Drive the approved I5 plan to completion across five lanes, verifying every worker claim in the
integration tree before merging, recording evidence as you go, and handing your own context to a
successor when you reach half your window.

## 1. Run, binding and settings

- Run id **`run_87954e335d58`**. The binding is **per shell invocation**: every orchestration command
  starts with `orca orchestration run-use --id run_87954e335d58 --json >/dev/null && …` on the same
  line.
- Check mail with `orca orchestration check --run run_87954e335d58 --terminal
  "$ORCA_TERMINAL_HANDLE" --json` — **always use `$ORCA_TERMINAL_HANDLE`**, it changes per
  orchestrator terminal (the previous one was `term_c0b04678-…`; this brief was written by
  `term_ef4dd59b-6880-412d-9d72-01d1c4898fb6`). `check` consumes mail; `orca orchestration inbox
  --terminal run:run_87954e335d58 --limit 10 --full` recovers a lost body.
- **You** run `opencode-go/deepseek-v4.1-flash` at `--effort max`.
- **Workers**: `--agent pi --model "deploy/deepseek-ai/deepseek-v4.1-flash-1017" --effort max`,
  started with `worker-start --worktree path:C:/Users/abaza/orca/workspaces/roleward/<lane>`. A
  worker that ends its turn without `worker_done` is live but idle: send it a `--type handoff` naming
  the exact state and continue, or read its output with `worker-read --dispatch <id>`.
- Integration checkout: `C:/Python Projects/roleward`, branch `milestone-i5`, **yours alone**.
- Five lanes, cap five: A `oystercatcher`/`i5-a`, B `terrapin`/`i5-b`, C `skate`/`i5-c`,
  D `comber`/`i5-d`, E `sandworm`/`i5-e`. **Never ff-merge the integration into a lane with a live
  worker**; ff every idle lane to the integration head before dispatching its next card.

## 2. The owner is offline: never hang

- **Only these stop you**: the plan is complete, or every remaining card is blocked *and* you have
  re-scoped or parked it with a recorded finding and moved on.
- **Anything that would normally be a question** goes to `.orca/owner-questions.md` as one row: the
  card, the question, the options, your recommendation, and the decision you took meanwhile. Then
  take the recommendation and continue.
- Take the recommended option yourself unless it would destroy work, publish a contract you cannot
  unpick, spend beyond the recorded live budget, or widen a card's scope. In those four cases, park
  the card with a finding and give the lane the next ready card.
- A red gate is fixed by you or the lane that broke it, never left for the owner.
- No polling: dispatch, end your turn, and let Orca wake you on `worker_done`, `question` or
  `escalation`.

## 3. Hand over your own context at 50%

When you reach **500K of your 1M window** (or roughly 40 substantive turns), in this order:
(1) rewrite this file with the current state; (2) flush `.orca/state.json` key `i5`; (3) launch your
successor and end your turn:

```bash
orca agent launch --agent pi --model "opencode-go/deepseek-v4.1-flash" --effort max \
  --surface terminal --worktree "path:C:/Python Projects/roleward" \
  --prompt "You are the I5 orchestrator. Read tasks/handoff-i5.md in full and continue the run without restarting anything: <your terminal handle> is handing over."
```

## 4. Where the run is now (this handover, 2026-12-07 ~01:20Z)

Integration head: `4335a9a` (the commit that carries this file). The baseline was green at `d9c32de`
(`docs/evidence/i5/cp14/baseline.md`). **Backend 3242 passed / 1 platform skip / 2 live deselected;
frontend 609 Vitest; full Playwright 66 at the W5.02 merge.** Every merge below was re-gated in the
integration tree (backend suite, ruff, format, mypy, pyright, check-migrations, export-schemas,
export-openapi, check-fixtures; frontend typecheck, lint, Vitest, build, `gen:api` no diff; the full
Playwright suite at the W5.02 merge, which was the last UI change; no Playwright for backend/docs
merges).

### Merged since the previous handover

| Card | Merge | Lane commit | Evidence |
|---|---|---|---|
| W5.02 | `b5b4ec3` | `1fc96ee` | landing page + CSS + Vitest + e2e; 547 Vitest / 66 Playwright at the merge; CP14 visual review is the residual |
| B5.09 | `49d6804` | `e0b2336` | CP15 operations/retention/backup/limitations pack + root README link |
| X5.04 | `b97d622` | `7a2348c` | migration `0006_goal_layer`, metadata, two store protocols, 10 schema tests; 6 revisions clean; PK autoindex serves both current-version reads |
| L5.04 | `7a38497` | `35e7663` | 671-line proof reading the LKRES §10 floor from the spec: 12 packs, 24 questions, 62 labels, 0 reviewed / all pending |
| X5.07 | `666f11b` | `813fc19` | nine I5 domain events, retention 90/30/14 + live smoke timeout, repo-root `.env` resolver |
| X5.06 | `a9e93b3` | `1691e3d` | four typed client seams + 62 contract tests; no MSW (Q-I5-003) |
| B5.11 | `ef4bb6f` | `5963ebc` | untuned grounding report `docs/evidence/i5/cp14/grounding.{json,md}` + CP14 index |
| deploy fix | `d3828e8` | orchestrator | F-I5-01: root build context + `evaluations/` in the API image; container run receipt `docs/evidence/i5/cp14/deploy-image.md` |
| env drift fix | `1dfafed` | orchestrator | F-I5-02: B5.08's `.env.example` drift made a contract test red; the three compose names are now explicit and disjoint, and a second test pins compose interpolation |
| CP15 pointer | `4335a9a` | orchestrator | pack now points at the container receipt and the merged retention settings |

### In flight (one per lane, wave 2)

| Lane | Worktree / branch | Card | Task / dispatch |
|---|---|---|---|
| A | `oystercatcher` / `i5-a` | **X5.05** register the twelve goal operations and bind composition | `task_985ccde0aebc` / `ctx_ebbd656fadd5` |
| B | `terrapin` / `i5-b` | **B5.13** E0 release-readiness report | `task_fc27115860f9` / `ctx_d98dd1272a7c` |
| C | `skate` / `i5-c` | **W5.03** five-step onboarding rail | `task_014fc67584b6` / `ctx_3ec7f2e944df` |
| D | `comber` / `i5-d` | **B5.01** retention purge jobs | `task_8a174d533f52` / `ctx_211a1d46e52d` |
| E | `sandworm` / `i5-e` | **W5.12** chat-first notebook | `task_0a48bee6126c` / `ctx_538b2d3e8c7e` |

Specs are in `.orca/specs/`. Already written and ready to dispatch: **B5.02** (lane D next),
**B5.07** (lane E next), **B5.11** (done), **W5.03** (in flight), **B5.01** (in flight),
**W5.12** (in flight), **X5.05** (in flight), **B5.13** (in flight). **Not yet written**: `I5.01`,
`I5.02`, `I5.03`, `I5.04`, `I5.05`–`I5.11`, `I5.13`, `I5.14`, `L5.06`, `B5.03`–`B5.06`, `B5.12`,
`W5.04`, `W5.05`–`W5.11`, `W5.13`, `W5.14`, `G5.01`–`G5.05`. Write a spec before dispatch; the
card text and allowlist are in `tasks/todo.md`.

### Next ready card per lane

- **A**: `I5.01` (needs X5.05) → `I5.02`/`I5.03` → `I5.04` → `I5.09` → `I5.13` → `I5.14` → `I5.10`
  → `I5.11` → `W5.09a` (needs I5.10, I5.14, B5.04) → `G5.01`/`G5.03`.
- **B**: `B5.12` (opt-in live grounding, needs B5.11 and the ledger — it does: ~29.7M micro-USD
  remaining) or `L5.06` if you can define the goal-in-plan fixture seam; `L5.06` also needs L5.04
  (merged). Then `L5.05`/`I5.05`–`I5.08` as the goal path lands (those cards are currently assigned
  to lane B's queue).
- **C**: `W5.04` (skills step, needs W5.03) → `W5.13`/`W5.14` (need I5.14/L5.06) → `W5.11` →
  `W5.09b` (needs W5.09a). `W5.12` is running on lane E; do not duplicate it.
- **D**: `B5.02` (spec ready) → `B5.03` → `B5.04` (needs X5.05) → `B5.05` → `B5.06` → `B5.07`
  (B5.07 is re-assigned to E to keep E busy; keep the file-ownership in mind: B5.07 owns
  `api/settings.py`, B5.04 owns `api/intake.py`/`routes/inputs.py`/`operation_registry.py`).
- **E**: `B5.07` (spec ready) after W5.12 → then it starves until `I5.10` (W5.05/W5.07) and
  `I5.11`+B5.04 (`G5.02`). Rebalance from D or B rather than leaving it idle.

## 5. Traps this run has already paid for

- **A turn with no tool call is a lost turn.** Every spec opens with "your first action is a tool call
  that reads/writes X".
- **Two cards reached the merged head with gates their lane never ran** (pyright on L5.02; the full
  suite and the label-isolation invariant on B5.10; the env drift test on B5.08). Every spec names the
  full backend suite **and** pyright, and you run both at every merge regardless.
- **The benchmark must not name the annotations tree** in a source string: `test_label_isolation.py`
  scans runtime modules for the word. Measure from the expectation set.
- **`python -m roleward.dev benchmark` does not exist**; use `python -m roleward.dev.benchmark
  --report …`. `dev/cli.py` is not a benchmark owner.
- **`evaluations/**` is pinned `-text`**: hash committed bytes, write LF.
- **Port 8000 must be free for Playwright**; the suite starts its own fixture API. The compose stack
  also publishes 8000 — `docker compose down` before any e2e run.
- **The Docker daemon is now up** (server 29.10.1, Compose v5.8.1) and the shape was exercised:
  both images build, `migrate` exits 0, `api`/`web` healthy, `/healthz` 200, nginx serves the shell
  and forwards `/api/`. Receipt `docs/evidence/i5/cp14/deploy-image.md`. **The API image now needs
  the repository-root build context** because fixture mode reads `evaluations/`; do not "simplify"
  it back to `backend/`.
- **The shared ledger copy** used for the live run is `.orca/ledger/roleward-ledger.sqlite3` (66
  rows, 247,296 micro-USD spent, ~29.75M remaining). `DEPLOY_API_KEY` is in the process environment;
  never echo it.
- **The live journey does not complete**: the candidate analysis is refused `INVALID_MODEL_OUTPUT`.
  Recorded provider/validator finding, not a harness defect; do not loop retries. Receipt
  `docs/evidence/i5/cp14/live-journey.{json,md}`.
- **`.env.example` is a drift gate**, not a scratch file: it must equal `SETTING_NAMES` plus the
  three `ROLEWARD_DEPLOY_*` compose names, the two sets must stay disjoint, and compose may
  interpolate only those three. Adding a setting means adding it to the template in the same change;
  adding an alias (B5.07's `BRAVE_API_KEY`) must not add a name.
- **`evaluations/manifests/corpus.v1.json` is a closed schema** already carrying counts and hashes
  over all 30 scenario files: `additionalProperties: false` means a new count key is a schema change,
  not a manifest edit. L5.04 recorded it as F-I5-03 and proved the counts from the bytes instead.
- **B5.09's CP15 pack is honest about its own state**: it says the pack built no image and marks
  retention/backup pending B5.01/B5.03. Do not "fix" those rows by claiming a card that has not
  merged; update them when it does (the pack now points at the container receipt).
- **Fixture repin** (ADR-005 amendments): `{"$pin": …}` resolves from the request; the engine still
  compares exactly.
- **`PYTHONIOENCODING=utf-8`** for every Python command.

## 6. Standing rules

- Never: real personal data, a sixth worktree, `git add -A`, hand-editing a generated artefact,
  weakening, skipping or deleting a test to reach green, rewriting published history. `reference/` is
  never edited.
- Generated: `backend/openapi.json` (`uv run python -m roleward.dev export-openapi`) and
  `frontend/src/api/generated.d.ts` (`npm run gen:api`, must leave no diff).
- **Boundary-change test rule**: a card that legitimately moves a boundary may update only the direct
  assertions of the old boundary; a production file outside an allowlist needs a recorded decision.
- **Allowlist widening is not scope widening** (Q-I5-002 precedent): when the card's own acceptance
  needs a named extra path, record a Q row with a tight limit and take it. B5.01's Q-I5-006
  (`api/telemetry.py`, one optional parameter) and W5.12's Q-I5-004 (a new e2e file plus direct
  old-layout assertions) are current examples.
- Gates at every merge: backend `pytest -q -p no:randomly`, `ruff check`, `ruff format --check`,
  `mypy roleward`, `npx --no-install pyright`, `check-migrations`, `export-schemas --check`,
  `export-openapi --check`, `check-fixtures`; frontend `typecheck`, `lint`, `test -- --run`, `build`,
  `gen:api` (no diff) and, for any UI change, the full Playwright suite.
- Commit subjects: imperative, sentence case, ≤72 chars, no card identifier; body explains why.
