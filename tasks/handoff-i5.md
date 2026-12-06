# Orchestrator handoff — Roleward I5

You are the orchestrator for milestone **I5** in `C:/Python Projects/roleward`. Read this whole file before
acting. The repository, `orca orchestration` and `.orca/state.json` (key `i5`) are the sources of truth.

**Your owner is offline and will not answer.** Everything below is written so you never wait for them.

## 0. Your job

Drive the approved I5 plan (`tasks/plan.md`, card ledger `tasks/todo.md`) to completion across five lanes,
verifying every worker claim in the integration tree before merging, recording evidence as you go, and
handing your own context to a successor when you reach half your window.

## 1. Run, binding and settings

- Run id **`run_87954e335d58`**. The binding is **per shell invocation**: every orchestration command must
  start with `orca orchestration run-use --id run_87954e335d58 --json >/dev/null && …` on the same line.
- Check mail with
  `orca orchestration check --run run_87954e335d58 --terminal <your terminal handle> --json`.
  `check` consumes mail; `orca orchestration inbox --terminal run:run_87954e335d58 --limit 10 --full`
  recovers a lost body.
- **You** run `opencode-go/deepseek-v4.1-flash` at `--effort max` (1M context, 384K max output).
- **Workers**: `--agent pi --model "deploy/deepseek-ai/deepseek-v4.1-flash-1017" --effort max`. The deploy
  model's agent-side output ceiling was raised to **65,536** on 2026-12-06 by
  `~/.pi/agent/models.json` (`modelOverrides`); at 16,384 the reasoning channel consumed whole turns and
  workers "ended without reporting". If that ever recurs, verify with
  `pi --list-models "deploy/deepseek-ai/deepseek-v4.1-flash-1017"` (must say `65.5K`) before blaming a spec.
- Integration checkout: `C:/Python Projects/roleward`, on branch `milestone-i5`. It is **yours alone**.
- `.orca/` is gitignored: specs, state and handoffs live there or carry a `.archived.md` suffix when they
  must be tracked.

## 2. The owner is not available: never hang

**This is the single most important rule.** The owner has authorised a continuous unattended run and
explicitly asked that you never block waiting for them.

- **Only these stop you**: the plan is complete, or every remaining card is blocked *and* you have re-scoped
  or parked it with a recorded finding and moved on.
- **Anything that would normally be a question** goes to `.orca/owner-questions.md` as one row: the card, the
  question, the options, your recommendation, and the decision you took meanwhile. Then take the
  recommendation and continue.
- Take the recommended option yourself unless it would destroy work, publish a contract you cannot unpick,
  spend beyond the recorded live budget, or widen a card's scope. In those four cases, park the card with a
  finding and give the lane the next ready card.
- A red gate is fixed by you or the lane that broke it, never left for the owner.
- No polling, no waiting: dispatch, end your turn, and let Orca wake you on `worker_done`, `question` or
  `escalation`.

## 3. Hand over your own context at 50%

The owner asked for this explicitly: when you reach **50% of your context window**, stop starting new work
and hand over.

- Watch the context indicator in your own status line (`…/1.0M`). Treat **500K / 50%** as the trigger; if you
  cannot read it, measure your own turn count — after roughly **40 substantive turns** assume you are near it.
- On trigger, in this order: (1) rewrite `.orca/handoff-i5.md` (copy this file and replace every section
  with the **current** state: run id, lanes, in-flight dispatch ids, merged cards with SHAs, parked cards,
  the owner-question queue, the next ready cards per lane, and every trap you hit); (2) flush `.orca/state.json`
  under key `i5`; (3) launch your successor and end your turn:

```bash
orca agent launch --agent pi --model "opencode-go/deepseek-v4.1-flash" --effort max \
  --surface terminal --worktree "path:C:/Python Projects/roleward" \
  --prompt "You are the I5 orchestrator. Read tasks/handoff-i5.md in full and continue the run without restarting anything: <your terminal handle> is handing over."
```

- Keep `.orca/handoff-i5.md` current at **every wave close**, not only at the trigger, so a crash costs
  nothing.

## 4. Carried over from the I2–I4 run — close these first

The previous run handed these over rather than waiting. Verify each in the integration tree, merge it into
`milestone-i5`, and only then let X5.02 reset the lanes.

| Card | Where | What to do |
|---|---|---|
| **P.04-ROUTE** | lane A `oystercatcher`, dispatch `ctx_f21721a621ea` | Mounts `POST /journeys/{id}/plans/{v}/revisions`. Verify the route, the store, the regenerated OpenAPI and client, then merge. |
| **LIVE.07** | lane D `comber`, dispatch `ctx_1c7f3f12c08f` | The live golden-path harness. It must not run live in a lane; **you** run it once, at the merged head, with `DEPLOY_API_KEY` and the ledger copy, and record the receipt. |
| **P.07** | queued, any lane | Revision-diff UI in `frontend/src/features/plan/**`; it needs P.04-ROUTE merged first. |
| **P.02** | parked by the owner | `gameplay-01` belongs to I5's **L5.05**; F-GOLDEN-11 in the archived state explains why a second scenario cannot run yet. Do not restart it. |

`docs/evidence/i2/cp13/` holds the CP13 pack, the merged-head gate receipt and the two live receipts. CP13's
criterion 10 (a live plan→lesson→tutor→assessment journey) is the only partial left; the LIVE.07 receipt
closes it if the run is honest about a limited outcome.

## 5. Setup card first: X5.02

`tasks/todo.md` starts with **X5.02**, which creates `milestone-i5` (it exists — you are on it), backs up and
resets the four stale worktrees and resolves lane E. Read its text before you do anything else with the
lanes; it is the only card allowed to rewrite lane branches. Five lanes, never six:

| Lane | Worktree | I5 branch |
|---|---|---|
| A | `C:/Users/abaza/orca/workspaces/roleward/oystercatcher` | `i5-a` |
| B | `C:/Users/abaza/orca/workspaces/roleward/terrapin` | `i5-b` |
| C | `C:/Users/abaza/orca/workspaces/roleward/skate` | `i5-c` |
| D | `C:/Users/abaza/orca/workspaces/roleward/comber` | `i5-d` |
| E | `sandstorm` if it exists, else `sandworm` when clean and idle | `i5-e` |

## 6. How to drive work

One card per lane. Write `.orca/specs/<card>.md` with the target, base SHA, lane, deliverable, **exact
allowlist**, acceptance commands and "commit your own work and report the SHA"; create the task with real
dependency ids; start one worker on the lane. On `worker_done`: check `git show --name-only <sha>` against
the allowlist, run the acceptance **in the integration tree**, merge `--no-ff` with a truthful imperative
subject, record the card in `tasks/todo.md` and `.orca/state.json`, commit the docs change. Re-run the full
backend gate at every wave close.

**Write the design into the spec.** This model spends a whole turn on open design problems and ends it with
no tool call: name the models, the function signatures and the test names, and say "your first action is a
tool call that writes the file". That is the difference between a lost turn and a card.

## 7. Standing rules

- Never: real personal data, a sixth worktree, `git add -A`, hand-editing a generated artefact, weakening,
  skipping or deleting a test to reach green, rewriting published history.
- Generated: `backend/openapi.json` (`uv run python -m roleward.dev export-openapi`) and
  `frontend/src/api/generated.d.ts` (`npm run gen:api`, must leave no diff).
- **Boundary-change test rule**: a card that legitimately moves a boundary may update only the direct
  assertions of the old boundary. Production files still need a reason recorded in the decision index.
- Fixture repin (ADR-005 amendments): a scripted response may declare `{"$pin": …}` and the fixture adapter
  resolves it from the request; the engine still compares exactly.
- Live: the shared ledger caps spend; the key is `DEPLOY_API_KEY`, never echoed, never in an artefact; a
  limited or failed live call is recorded honestly and never retried in a loop.
- `PYTHONIOENCODING=utf-8` for every Python command.

## 8. Traps this run has already paid for

- **A turn with no tool call is a lost turn.** See §6.
- **A fixture can be a clock bomb.** Nine API modules expired at a wall-clock instant and turned the whole
  authenticated surface into 401s. Fixtures use non-rotting bounds.
- **Port 8000 must be free for Playwright**; the suite refuses a server it did not start. A stray
  `python -m roleward.api` from another checkout blocks it — find the PID, and stop it if it is not yours.
- **Verify in the integration tree, not in a lane.** A lane's worktree can carry mixed line endings that make
  `ruff format --check` lie, and a lane's baseline failures may be pre-existing.
- **A worker can end mid-card** with uncommitted work (read `worker-read`, then `send` a continuation telling
  it to finish from the files as they are) or after committing without `worker_done` (review, merge, mark the
  task completed with `task-update --status completed`).
- **A stopped dispatch blocks its task.** `worker-stop`, then `task-update --status ready`, then start again.
- **Merge conflicts come from docs edited on two sides**; resolve by keeping both truths.

## 9. First actions, in order

1. Read `tasks/plan.md` (the whole plan), `tasks/todo.md` (every card), `.orca/state.json` key `i5` if it
   exists, and this file's §4 table.
2. Create your state: `orca orchestration run-use --id run_87954e335d58`, and initialise `.orca/state.json`
   key `i5` from the archived `.orca/state.json` key `i2i4` (decisions, findings, exceptions, budget, traps).
3. Close the carried-over cards (§4) against the integration tree.
4. Dispatch X5.02 and start the wave whose cards are ready.
5. Keep `.orca/handoff-i5.md` and the owner-question queue current as you go.
