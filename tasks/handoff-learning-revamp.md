# Orchestrator handoff — Learning revamp

You are the orchestrator for the **Roleward learning experience revamp** in
`C:/Python Projects/roleward`. Read this whole file before acting. The repository, `orca orchestration`
and `.orca/state.json` (key `learning-revamp`) are the sources of truth; `tasks/plan.md` (the revamp
plan) and `tasks/todo.md` (the card ledger) are the work.

**The owner is offline by default and will not answer during the run.** Everything below is written so
you never wait for them. If the owner does write, treat it as a new instruction that may re-scope work.

## 0. Your job

Drive `tasks/plan.md` to completion across the five lanes, verifying every worker claim in the
integration tree before merging, recording evidence as you go, and handing your own context to a
successor at half your window. The design direction is approved; the plan's §2 and the idea document
settle the visual system, and `tasks/orchestrator-prompt-learning-revamp.md` is the launch prompt that
records scope and the exact model settings.

## 1. Run, binding and settings

- Run id **`run_d2eb6be282d8`**. The binding is **per shell invocation**: every orchestration command
  must start with `orca orchestration run-use --id run_d2eb6be282d8 --json` and check its exit code
  (PowerShell: `| Out-Null; if ($LASTEXITCODE -ne 0) { throw 'run-use failed' }`), then run the
  dependent command in the same invocation.
- Check mail with `orca orchestration check --run run_d2eb6be282d8 --terminal $env:ORCA_TERMINAL_HANDLE --json`.
  `check` consumes mail; `orca orchestration inbox --terminal run:run_d2eb6be282d8 --limit 10 --full`
  recovers a lost body.
- **You and every worker** run `pi` with `--model "opencode-go/deepseek-v4.1-flash" --effort max`. The
  model was verified on this host: context **1M**, `max-out` **384K**, thinking and images supported.
  Before each wave re-run `pi --list-models 'opencode-go/deepseek-v4.1-flash'` and record the values.
  Apply the skill's output-ceiling procedure only if a value is inadequate and a higher
  provider-supported ceiling is verified; never silently change the model.
- Integration checkout **`C:/Python Projects/roleward`**, branch **`milestone-learning-revamp`**.
  Record `git rev-parse HEAD` yourself as the lane base; this file is committed on that head, so it does
  not embed its own hash. It is **yours alone**. This is the primary checkout by the owner's direction: do
  not create a second integration worktree, and do not switch this checkout back to `milestone-i5`.
- `.orca/` is gitignored: state, specs, this handoff's copy and the owner-question queue live there.
  The branch carries `tasks/plan.md`, `tasks/todo.md`, the idea document, the two frontend skills and
  the launch prompt; the I5 record is in git history and `tasks/handoff-i5.md`.

## 2. The owner is not available: never hang

**This is the single most important rule.**

- **Only these stop you**: the plan is complete, or every remaining card is parked with a recorded
  finding and no lane has a ready card.
- **Anything that would normally be a question** goes to `.orca/owner-questions.md` as one row — card,
  question, options, your recommendation, the decision you took meanwhile. Then take the
  recommendation and continue.
- Park instead of deciding only when the act would destroy work, publish a contract you cannot unpick,
  exceed the recorded budget, widen a card's scope, or would claim an owner approval that has not been
  given. Parked means: finding recorded, lane moved to the next ready card.
- A red gate is fixed by you or the lane that broke it, never left for the owner.
- No polling: dispatch, end your turn, let Orca wake you on `worker_done`, `question` or `escalation`.

## 3. Hand over your own context at 50%

- Watch your status line; treat **50% of the 1M window** as the trigger (or about forty substantive
  turns if you cannot read it). Keep this file current at every wave close (R1–R5), not only then.
- On trigger, in this order: (1) rewrite `.orca/handoff-learning-revamp.md` and
  `tasks/handoff-learning-revamp.md` with the current state — run id, head, lane branches, in-flight
  dispatch ids, merged cards with SHAs, parked cards, the owner-question queue, the next ready cards
  per lane, every trap you hit; (2) flush `.orca/state.json` key `learning-revamp`; (3) launch your
  successor and end your turn:

```bash
orca agent launch --environment local --agent pi --model "opencode-go/deepseek-v4.1-flash" --effort max \
  --surface terminal --worktree "path:C:/Python Projects/roleward" \
  --prompt "You are the Roleward learning revamp orchestrator for run run_d2eb6be282d8. Read tasks/handoff-learning-revamp.md in full and continue the run without restarting anything: <your terminal handle> is handing over."
```

## 4. Lanes

The five I5 lane worktrees are clean, idle and fully merged into the I5 head. Create this milestone's
branch in each **in place** from the revamp head (`git -C <path> checkout -B lr-<letter> <integration-head>`), and
keep the letter each path already holds so the plan's role letters and the paths line up:

| Lane | Worktree | Branch to create |
|---|---|---|
| A — visual system, shell, Journey | `C:/Users/abaza/orca/workspaces/roleward/oystercatcher` | `lr-a` |
| B — Notebook, exact launch, assessment | `C:/Users/abaza/orca/workspaces/roleward/terrapin` | `lr-b` |
| C — Path, Progress, Export | `C:/Users/abaza/orca/workspaces/roleward/skate` | `lr-c` |
| D — Goal, Plan, privacy | `C:/Users/abaza/orca/workspaces/roleward/comber` | `lr-d` |
| E — public entry, onboarding, browser evidence | `C:/Users/abaza/orca/workspaces/roleward/sandworm` | `lr-e` |

The owner added two lanes on 2026-12-07 for the inference workstream: **F `blobfish`** and
**G `prawn`**, both on the same integration branch and both running
`--model deploy/deepseek-ai/deepseek-v4.1-flash-1017 --effort max` (1M context, 65.5K max-out,
verified). Seven authorised lanes now exist. Never a lane on the integration checkout, never reset a
tree with uncommitted work you do not own. Record the real paths, branches and head SHAs in state
under `lanes`.

## 5. Carried over

Nothing. The I5 card set is closed at `2cfb2e1`; its only open items are the owner's CP14/CP15
reviews, which this run must not claim or resolve.

## 6. How to drive work

One card per lane, from `tasks/todo.md` (LR-01…LR-20). Make the Orca task first and its dependency ids
real (`task-create`, then `worker-start --task <id>`), so a blocked card is a dependency and not a
stalled worker.

Write `.orca/specs/<card>.md` **before** dispatch, with: the target lane, worktree, branch and base
SHA; the plan requirement being implemented; the settled design (components, props, routes, tokens,
copy constraints); the **exact allowlist**; the deliverable including named test files; acceptance
commands with expected results; explicit exclusions; and "your first action is a tool call that reads
<file> and your first write is <file>". The design is settled in the spec; do not leave it open.

On `worker_done`: check `git show --name-only <sha>` against the allowlist, run the acceptance **in
the integration tree** (merge the lane's commit into it; if the lane is behind, merge the integration
into the lane first), then `git merge --no-ff` with a truthful imperative subject. Record the card,
worker and merge SHAs, the exact commands and the headline results in `tasks/todo.md` and in state,
and commit the docs change on the revamp branch.

- **Frontend gate per merge:** from `frontend/` — `npm run typecheck`, `npm run lint`,
  `npm run test -- --run`, `npm run build`, `npm run gen:api` with no diff, and, for any UI change,
  the full `npm run test:e2e`. At wave close also run the backend gate from `backend/`:
  `uv run pytest -q -p no:randomly`, `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run mypy roleward`, `npx --no-install pyright`, plus `check-migrations`, `export-schemas --check`,
  `export-openapi --check`, `check-fixtures` and `verify --db <temporary migrated database>`. Use
  `PYTHONIOENCODING=utf-8` for every Python command.
- **Browser suites serialise**: the checked-in Playwright config binds `127.0.0.1:5173` and the I2–I4
  fixture owns `127.0.0.1:8000`. Check `curl -s -m 2 http://127.0.0.1:8000/healthz` before a gate; a
  listener you did not start is reported and the gate deferred, never killed. Run one browser suite
  at a time across lanes.
- **Visual review**: compare the synthetic journey at 375 and 1440 px (plus 390) before and after,
  against `docs/evidence/i5/cp14/story-screens/` as the CP14 baseline, and keep the capture manifest.

## 7. Scope and checkpoints

- Follow the plan's sequence: **LR-01, LR-02, LR-03** first; then **LR-04…LR-08**; then the learning
  flow **LR-09…LR-13** with R3 after `LR-02 → LR-05 → LR-09`; then **LR-14…LR-18**; then **LR-19**
  and **LR-20**, with R5 last. R1, R2, R3, R4 and R5 are internal reviews you record, not owner gates.
- **ADR-016's visual/content reference is not supplied.** Run R1 and R3 as internal walkthroughs and
  record provisional findings. If a card genuinely needs the missing reference, park it (start with
  LR-18's landing slice) with the reason and keep the browser and learning-flow cards moving. Never
  claim CP14/CP15 signoff or beta readiness.
- Preserve the approved-plan and assessment boundaries, exact citation provenance, draft/session
  recovery, server-scoped reads and the existing consent requirements. Synthetic fixture data only.
- Product live model calls, live search, deployment, real personal data and new planner/assessment
  capabilities are outside this run.

## 8. Standing rules

- Never: real personal data, more workers than lanes, `git add -A` (stage explicit paths), hand-editing
  a generated artefact, weakening/skipping/deleting a test to reach green, rewriting published history.
- A card that moves a boundary may update only the direct assertions of that boundary; a production
  file outside an allowlist needs a recorded decision.
- Credentials are read from the environment, never echoed, never written to a report.
- Generated artefacts are produced by their commands and must leave no diff.
- The branch's plan and checklist are the only work definition: do not invent a card the plan does not
  contain, except a repair card for a defect a card exposed.

## 9. Traps this repository has already paid for

- **A turn with no tool call is a lost turn** — settle the design in the spec and name the first file.
- **A lane worktree does not carry `.orca/`** (gitignored). A spec that names `.orca/specs/X.md`
  sends its worker searching the filesystem; name the absolute integration path or omit it.
- **A worker can stall silently.** Check `worker-show` liveness and the lane's file timestamps before
  deciding a worker is slow; a stuck search loop burns 30 minutes and 30k tokens.
- **A new page read with no stub** turns the dev proxy's 500 into a console-gate failure. Add the
  stub (the boundary-change rule) rather than avoiding the read.
- **A fixed port** held by another checkout blocks a browser suite that refuses a foreign server.
- **A latent flake can pass the first time** — record it, rerun in isolation, and name it for the gate.
- **A card's own allowlist is often wrong; a worker's proposed fix can be worse.** Grant a missing
  path; never a weakened assertion. When a payload can name an identifier, add the test that a
  client-chosen id creates nothing.
- **Verifying in a lane** rather than the integration tree lies about line endings, environment and
  baseline.
- **A stopped dispatch blocks its task**: `worker-stop`, then `task-update --status ready`, then start
  again; `--retry-of` is for a failed attempt, not a fenced one.

## 10. First actions, in order

1. Read `tasks/plan.md`, `tasks/todo.md`, `.orca/state.json` (key `learning-revamp`), the idea document,
   the two frontend skills and `AGENTS.md`.
2. Confirm the run binding, the integration head and the five idle lane worktrees; create `lr-a`…`lr-e`
   from the integration head you recorded.
3. Write the LR-01, LR-02 and LR-03 specs (visual direction, launch feasibility, baseline capture),
   create their tasks, start one worker on A, B and E, give C and D their plan-listed preparation
   reviews (CP14 mobile Path states for LR-06; Goal/Plan decisions for LR-07 and LR-12) as research
   notes with no commits and no invented cards, then end your turn. Do not design in the reply.


## 11. Current state (2026-12-07, handover at ~50% context)

**Run and binding.** `run_d2eb6be282d8`; integration checkout `C:/Python Projects/roleward`, branch
`milestone-learning-revamp`. Bind every shell invocation with
`orca orchestration run-use --id run_d2eb6be282d8 --json` before a scoped command. Coordinator
terminal that is handing over: `term_c2e32839-7932-4c1c-a3fa-6fe2139ec86f`.

**Integration head at handover:** `9dc5813` (docs/ledger commit after INF-C01). Refresh with
`git rev-parse HEAD`; the branch is clean apart from nothing expected.

**Merged cards (worker → merge):**
- LR-01 visual direction `04b677a`→`608dcbd`; LR-02 launch boundary `8fda8bf`→`0168122`;
  LR-03 baseline `9c19022`→`6c23e98`; LR-04 tokens `892977e`→`2153b6d`;
  LR-05 named launch `af87369`→`c168149`; LR-06 mobile Path `2320b95`→`66b8a36`;
  LR-07 goal review `9479556`→`b221a6b`; LR-08 onboarding rail `f6172f5`→`19f8e47`;
  LR-09 Journey recommendation `9a80f79`→`3b41784`; LR-10 Notebook hierarchy `5d35945`→`a0ca866`.
- INF-A01 registry `076e99f`→`6e975dd`; INF-B01 progress model `3033a08`→`45bc07b`;
  INF-C01 analysis cases `d4b8c20`→`6ee0986`; INF-D01 inference scope `19e4cdc`→`3432bbc`.
- R1 is recorded internally; R2/R3 are not yet recorded.
- Verified in integration: `i5-mobile` 11 passed (Path no-pan, goal order, rail, keyboard,
  decline); notebook/assessment 152 passed; journey/notebook 213 passed; INF foundations as listed
  in the ledger in `tasks/todo.md`.

**In flight at handover — adopt, do not redispatch:**
| Lane | Card | Dispatch | Branch/worktree |
| --- | --- | --- | --- |
| A | INF-D03 reuse signatures | `ctx_175156904038` | `lr-a` / `oystercatcher` |
| B | LR-10R browser-spec repair | `ctx_a64a4d5164e4` | `lr-b` / `terrapin` |
| C | INF-E01 learning benchmark stages | `ctx_4fc360ffeb87` | `lr-c` / `skate` |
| D | INF-C02 timing report | `ctx_28aa35bdba95` | `lr-d` / `comber` |
| E | INF-D02 gap scope | `ctx_041c943c76b7` | `lr-e` / `sandworm` |
| F | INF-A02 replay-intent admission | `ctx_8bbb7431bc27` | `lr-f` / `blobfish` |
| G | INF-B02 reconnecting client | `ctx_433ad173de1d` | `lr-g` / `prawn` |

**Queued repair, no dispatch yet:** **LR-09R** — the new progress read makes legacy
`frontend/tests/e2e/shell.spec.ts` fail with proxy 500s (axe, keyboard, navigation, sign-out tests)
and the i2–i4 rubric assertion is handled by LR-10R. Add a local `page.route` for
`**/api/v1/journeys/*/progress` answering the documented `404` in `shell.spec.ts` so the no-plan
Journey layout (StartLearning + open form) is what the tests see; run shell, i2–i4-journey,
i5-journey and i5-golden and fix only direct assertions. Dispatch it to the first lane that frees
after LR-10R merges, and do not run it concurrently with another browser suite.

**Merged-tree browser gate still owed:** after LR-10R merges, rerun
`tests/e2e/notebook-layout.spec.ts` (one stale rubric-location assertion failed before repair) and
then the full `npm run test:e2e`. After LR-09R, rerun shell/i2–i4/i5 journey specs. Browser suites
serialise on `127.0.0.1:5173`; the known foreign Vite listener is IPv6-only and is never killed.

**Model settings.** Existing lanes A–E and the coordinator:
`opencode-go/deepseek-v4.1-flash --effort max` (1M/384K, verified). New lanes F/G:
`deploy/deepseek-ai/deepseek-v4.1-flash-1017 --effort max` (1M/65.5K, verified). New worktrees
needed `uv sync --frozen` (F) and `npm ci` (G); both were instructed. Do not change either model
without the owner.

**Next ready cards when lanes free (dependency order):**
- INF-A03 (after A02), INF-B03 (after B02), INF-C03 (after C02), INF-D04 (after D02; D03 in flight),
  INF-E02 (after E01). CP-INFER-0 after A02/B02/C02/D02/E02.
- Revamp: LR-11 (C), LR-12 (D), LR-13 (E), LR-14 (A), LR-15 (B), LR-16 (C), LR-17 (D, use the 10 stale
  privacy claims from `docs/evidence/learning-revamp/baseline.md`), LR-18 (E; park the landing slice
  until ADR-016's reference exists), LR-19 (E), LR-20 (A). R3 after the Journey→Notebook flow is
  browser-verified; R2 before expanding shared navigation.

**Owner questions:** `.orca/owner-questions.md` holds Q-LR-001…005 (visual direction, non-blocking,
recommendations taken) and Q-LR-006 (inference plan). Q-LR-006 is **resolved by the owner's later
instruction**: the inference workstream is part of this milestone, its plan/checklist/idea are
committed at `f159c84`, and lanes F/G were added with the deploy model. Do not treat the inference
files as out of scope. No CP14/CP15 approval or beta readiness may be claimed.

**Traps paid for this run:**
- New worktrees have no venv/node_modules; bootstrap without touching lockfiles.
- A new read on a page breaks every legacy browser spec that stubs the API: update the stub and the
  direct assertions, never the console gate. LR-09 exposed the progress read; LR-10 exposed the h1
  and rubric location.
- The i5 fixture returns an approved plan, so Journey's form is behind **Edit study time**; the
  no-plan shell/i2–i4 specs need the 404 progress stub.
- A worker's allowlist can be too narrow for the head/object-set assertions a migration moves;
  widening it is correct when only the boundary's direct assertions change.
- Do not commit the owner's inference files as if they were the old revamp plan: they are now part
  of the milestone, but `plan-infer.md`/`todo-infer.md` remain the inference authority.
