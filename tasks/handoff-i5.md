# Orchestrator handoff — Roleward I5

You are the orchestrator for milestone **I5** in `C:/Python Projects/roleward`, taking over from the
orchestrator that ran waves 0 and the first half of wave 1. Read this whole file before acting. The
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
  term_c0b04678-f497-4de8-9e05-295d65174d06 --json` — **replace the terminal with
  `$ORCA_TERMINAL_HANDLE`**. `check` consumes mail; `orca orchestration inbox --terminal
  run:run_87954e335d58 --limit 10 --full` recovers a lost body.
- **You** run `opencode-go/deepseek-v4.1-flash` at `--effort max`.
- **Workers**: `--agent pi --model "deploy/deepseek-ai/deepseek-v4.1-flash-1017" --effort max`.
- Integration checkout: `C:/Python Projects/roleward`, branch `milestone-i5`, **yours alone**.
- The carried-over I2–I4 workers are gone: every live worker now reports to this run.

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

## 4. Where the run is now (this handover)

Integration head: the commit that carries this file. The baseline was green at `d9c32de`
(`docs/evidence/i5/cp14/baseline.md`).

### Merged (all verified in the integration tree, all gates re-run at the merge)

| Card | Merge | Lane commit | Evidence |
|---|---|---|---|
| P.04-ROUTE | `89f716a` | `de65975` | plan revision surface; 3131 backend at that head |
| L5.01 | `983ba5c` | `3b70b05` | 37 reviewed graph edges + loader + manifest + 17 tests |
| L5.02 | `1f4be0a` | `c808728` | 9 goal templates / 57 targets + loader + manifest + 16 tests |
| B5.10 | `2cd4c9f` | `2758296` | seven scorers, 24 tests; repair `43ffaa4` |
| X5.03 | `1c524a7` | `52356cd` | five contract modules, `schema/v4/` 23 files, 12 tests |
| L5.03 | `9f1b3d1` | `cb685b8` | composed goal catalog, manifests verified by `check-fixtures`, 11 tests |
| W5.01 | `292b1ba` | `c5098eb` | public `/` + guarded `/app`, lazy session, 538 Vitest, 58 Playwright |
| B5.08 | `b32f7ad` | `0fde7c9` | deploy shape; daemon down, so no image built (recorded) |
| LIVE.07 | `1df5079` | `0794026` | live harness + receipt; **CP13 criterion 10 stays partial** |

Last full gate at the W5.01 merge: backend 3211 passed / 1 platform skip / 2 live deselected,
ruff + format + mypy + pyright clean, all drift gates clean; frontend typecheck/lint clean, 538
Vitest, build, `gen:api` no diff, 58 Playwright.

### In flight (one per lane)

| Lane | Worktree / branch | Card | Task / dispatch |
|---|---|---|---|
| A | `oystercatcher` / `i5-a` | **X5.04** migration `0006_goal_layer` | `task_9b48c349069b` / `ctx_67cc018dc47b` |
| B | `terrapin` / `i5-b` | **L5.04** corpus verification to LKRES §10 | `task_bb0d3ebe0999` / `ctx_1d2437771d86` |
| C | `skate` / `i5-c` | **W5.02** content-first landing page | `task_7aa6a2bd3cea` / `ctx_b39911512269` |
| D | `comber` / `i5-d` | **X5.07** telemetry, retention settings, root `.env` | `task_870651c4aa6e` / dispatch id in state |
| E | `sandworm` / `i5-e` | **B5.09** beta operations pack | `task_763d2c3b66d8` / `ctx_ee102aab4d03` |

All five lanes were `--ff-only` merged to the integration head before dispatch.

### Specs already written and ready to dispatch

`.orca/specs/`: `X5.03` (done), `X5.04`, `X5.07`, `L5.01`–`L5.04`, `W5.01`, `W5.02`, `B5.08`, `B5.09`,
`B5.10`. **Not yet written**: `X5.05` (operations), `X5.06` (client seams), `I5.01`–`I5.14`, `L5.06`,
`B5.01`–`B5.07`, `B5.11`–`B5.13`, `W5.03`–`W5.14`, `G5.01`–`G5.05`. Read `tasks/todo.md` for the
exact card text and allowlists.

### Next ready cards per lane

- **A**: `X5.05` (needs X5.04) → `I5.01` → `I5.02`/`I5.03` → `I5.04` → `I5.09` → `I5.13` → `I5.14`
  → `I5.10` → `W5.09a` (mount + artifacts, only after `I5.10`, `I5.14`, `B5.04`).
- **B**: `L5.06` (needs L5.04) → `B5.11` → `B5.12` (opt-in live, only if the ledger permits) →
  `B5.13`.
- **C**: `X5.06` (client seams, needs X5.03 — ready now) → `W5.03` → `W5.04` → `W5.12` (notebook
  chat-first) → `W5.13` → `W5.14` → `W5.11` → `W5.09b`.
- **D**: `B5.01` (retention, needs X5.07) → `B5.02` (needs X5.04) → `B5.03` → `B5.04` (source
  delete + `delete_source` registration) → `B5.05` → `B5.06` → `B5.07`.
- **E**: `W5.05` (goal page, needs W5.03 + I5.10) → `W5.06` → `L5.05` → `I5.12` → `W5.07`/`W5.08` →
  `W5.10` → `G5.04`; `B5.13`/`G5.02`/`G5.03` as they unblock.

## 5. Traps this run has already paid for

- **A turn with no tool call is a lost turn.** Every spec opens with "your first action is a tool
  call that reads/writes X".
- **Two cards reached the merged head with gates their lane never ran** (pyright on L5.02; the full
  suite and the label-isolation invariant on B5.10). Every spec from X5.03 on names the full backend
  suite **and** pyright, and you run both at every merge regardless.
- **The benchmark must not name the annotations tree** in a source string: `test_label_isolation.py`
  scans runtime modules for the word. Measure from the expectation set.
- **`python -m roleward.dev benchmark` does not exist**; the plan's exit criterion 14 uses
  `python -m roleward.dev.benchmark --report …`, which is correct. `dev/cli.py` is not a benchmark
  owner.
- **`evaluations/**` is pinned `-text`**: hash committed bytes, write LF.
- **Port 8000 must be free for Playwright**; the suite starts its own fixture API.
- **`X5.07` needs no dependency.** Its first task was created with X5.04 as a dep and had to be
  cancelled; the live task is `task_870651c4aa6e`.
- **The Docker daemon is down.** B5.08 proved `docker compose config`, `/healthz` and the local
  commands; no image was built and `deploy/README.md` says so.
- **The shared ledger copy** used for the live run is `.orca/ledger/roleward-ledger.sqlite3` (66
  rows, 247,296 micro-USD spent, 29,752,704 remaining). `DEPLOY_API_KEY` is in the process
  environment; never echo it.
- **The live journey does not complete**: the candidate analysis is refused
  `INVALID_MODEL_OUTPUT`. That is a recorded provider/validator finding, not a harness defect; do not
  loop retries. The receipt is `docs/evidence/i5/cp14/live-journey.{json,md}`.

## 6. Standing rules

- Never: real personal data, a sixth worktree, `git add -A`, hand-editing a generated artefact,
  weakening, skipping or deleting a test to reach green, rewriting published history. `reference/` is
  never edited.
- Generated: `backend/openapi.json` (`uv run python -m roleward.dev export-openapi`) and
  `frontend/src/api/generated.d.ts` (`npm run gen:api`, must leave no diff).
- **Boundary-change test rule**: a card that legitimately moves a boundary may update only the direct
  assertions of the old boundary; a production file outside an allowlist needs a recorded decision.
- **Fixture repin** (ADR-005 amendments): `{"$pin": …}` resolves from the request; the engine still
  compares exactly.
- `PYTHONIOENCODING=utf-8` for every Python command.
- Gates at every merge: backend `pytest -q -p no:randomly`, `ruff check`, `ruff format --check`,
  `mypy roleward`, `npx --no-install pyright`, `check-migrations`, `export-schemas --check`,
  `export-openapi --check`, `check-fixtures`; frontend `typecheck`, `lint`, `test -- --run`, `build`,
  `gen:api` (no diff) and, for any UI change, the full Playwright suite.
