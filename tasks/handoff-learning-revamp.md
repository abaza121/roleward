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


## 11. Current state (2026-12-07, wave 2 mid-flight)

**Run and binding.** `run_d2eb6be282d8`; integration checkout `C:/Python Projects/roleward`, branch
`milestone-learning-revamp`. Bind every shell invocation with
`orca orchestration run-use --id run_d2eb6be282d8 --json`. Coordinator:
`term_78ad7325-f87e-4922-b4b7-487474c54622`.

**Integration head:** `9b29d3f` (ledger after wave 2's first merges). Branch clean.

**Merged cards (worker → merge):**
- Revamp: LR-01…LR-10 as recorded previously, plus LR-10R `35dfa49`→`2ab75df`, LR-11 `360a907`→`9db762a`,
  LR-12 `0dcadf9`→`685fe41`, LR-13 `fb35f2e`→`39581be`, LR-BR-01 `c7c8725`→`18a6a95`.
- Inference: INF-A01, INF-B01, INF-C01, INF-D01 as before, plus INF-B02 `fbbec36`→`89e474b`,
  INF-C02 `6bf38c3`→`f821a77`, INF-D02 `0a21af7`→`7a1e697`, INF-D03 `1e78464`→`1089774`,
  INF-E01 `98498ab`→`3729899`, INF-E02 `13984db`→`857e987`.
- Integration repairs by the orchestrator: `4296c04` (four pyright errors INF-A01 left; pyright now
  **0 errors**), `7c48cbf` (removed `UnpublishedStatePanel.tsx`, orphaned by LR-11).
- R1 recorded; R2 waits only on **LR-09R** (shell suite is the last red browser suite).

**In flight — adopt, do not redispatch:**
| Lane | Card | Dispatch | Terminal |
| --- | --- | --- | --- |
| A `oystercatcher` | INF-E03 bounded research benchmark | `ctx_31ada25b746e` | `term_cc8e95d8-3574-4086-891d-5e62a06f765f` |
| B `terrapin` | LR-09R shell progress stub | `ctx_40a1199a45fc` | `term_2fbb44dd-cd3b-49bb-b639-af5c179024d2` |
| D `comber` | LR-17 privacy surface | `ctx_a880690506da` | `term_3f815993-dba2-4263-b986-5b715730a0e4` |
| E `sandworm` | INF-C03 streaming TTFT diagnostic | `ctx_9ec0dd3190e5` | `term_0401acc9-034b-4b5b-8198-acf7196f312f` |
| G `prawn` | LR-16 export download first | `ctx_9a803a025cfb` | `term_3c58c266-be30-4d7c-9a24-bcdf3648c599` |
| F `blobfish` | INF-A02 replay-intent admission | `ctx_8bbb7431bc27` | n/a |

Free lane: **C `skate`** (`lr-c` at `9db762a`). Task ids: INF-E03 `task_d573bff7daf9`;
LR-09R `task_05b0c03cc085`; LR-17 `task_1677a875cf69`; INF-C03 `task_3d8f30f7dfcf`;
LR-16 `task_6527f38b5ab1`; INF-A02 `task_934a4082af81`. Specs live in `.orca/specs/` and are
**not** in a lane worktree.

**Measured gates this wave:** pyright `0 errors`, mypy 186 files clean, ruff clean (389 files),
focused pytest sets 105/57/58/22/22/169 passed as recorded in the ledger; backend pyright baseline was
`4 errors` at `685fe41`, all from INF-A01. Browser, in the integration tree: `i5-journey` 9/9 and
`i5-golden` 5/5 (14 passed together). `notebook-layout` 10/10 and `i2-i4-journey` 10/10 were
worker-reported in the integration tree. `shell.spec.ts` still red until LR-09R. Full
`npm run test:e2e` is owed once LR-09R merges; `i2-i4-mobile` owns `127.0.0.1:8000` and must run alone.

**Next ready cards when a lane frees (write the spec first):**
- C is free now: **INF-C04** (scripted benchmark CLI; deps C02 — ready) or **INF-D04** (serial/two-way
  strategy; deps D02 — ready). Prefer INF-D04 so the D05→A06 chain can start; C04 needs the report
  contract and is smaller.
- G after LR-16: **INF-B03** (goal advert progress, consumes the B02 client; deps B02 — ready), then
  INF-B04.
- A after INF-E03: **INF-A03** (once A02 merges), **INF-D05** (after D04), **LR-14** (deps LR-11 — now
  ready; A's own navigation card), **LR-20** last.
- B after LR-09R: **LR-15** (assessment handoff; deps LR-10 — ready), then **INF-B03** if G is busy.
- D after LR-17: **INF-D04** or **INF-C04**.
- E after INF-C03: **INF-E04** (after E03), **LR-18** (park the landing slice until ADR-016's
  reference exists), **LR-19** (needs LR-14/LR-15 merged).
- Revamp order still owed: LR-14, LR-15, LR-16 (in flight), LR-17 (in flight), LR-18, LR-19, LR-20,
  then R3 (after Journey→Notebook is browser-verified), R4, R5.

**Owner questions.** `.orca/owner-questions.md` holds Q-LR-001…005 (visual direction, non-blocking)
and Q-LR-006 (resolved). **Add Q-LR-007** for LR-17's retention label: the page, inventory,
ADR-007's status line and CP15 disagree on approved versus provisional; LR-17 deliberately leaves the
label unchanged and records it as the one stale claim. No CP14/CP15 approval or beta readiness may be
claimed.

**Traps paid for this run (keep adding):**
- Only one lane may run Playwright at a time; the dev server on `127.0.0.1:5173` is per worktree and
  `reuseExistingServer` is on locally, so a second run can test the first lane's code. The foreign
  IPv6-only listener on `[::1]:5173` is never killed. `i2-i4-mobile` owns `127.0.0.1:8000`.
- A lane worktree has no `.orca/`; the spec carries everything and names the first file to read.
- Verify in the integration tree, and measure a claimed baseline yourself: the "70 pyright errors"
  report was wrong; the real count was 4, all from one merged card.
- A merged card can leave an orphan module behind (LR-11's panel). Check for the orphan in the same
  wave and remove it with its own commit.
- A spec's guessed accessible name can be wrong (LR-10R's rubric name); keep the production wording.
- INF-A02 creates `api/analysis_operations.py`; INF-A06 must reconcile its minimal admission digest
  with `analysis_reuse.compatibility_digest` (INF-D03's finding).
- LR-17 must not change the retention label or `docs/evidence/i5/cp15/**`; both are owner-gated.
- A new page read breaks every browser spec that stubs the API: add the stub (LR-09R), never a
  console-gate exemption.
