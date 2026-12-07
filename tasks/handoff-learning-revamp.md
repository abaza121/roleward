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


## 11. Current state (2026-12-07, wave 3 open, handing over)

**Run and binding.** `run_d2eb6be282d8`; integration checkout `C:/Python Projects/roleward`, branch
`milestone-learning-revamp`; bind every shell invocation with
`orca orchestration run-use --id run_d2eb6be282d8 --json`. Coordinator handing over:
`term_78ad7325-f87e-4922-b4b7-487474c54622`.

**Integration head:** `6d0a697`. Branch clean. `tasks/todo.md` and `tasks/todo-infer.md` are the
ledgers; `.orca/state.json` key `learning-revamp` mirrors every card, lane and dispatch id.

**Checkpoints recorded (internal, never owner signoffs).**
- **R1** design and feasibility: recorded.
- **R2** foundations: recorded at `bb73e58` on a **101-passed** serial browser receipt
  (`CI=1 npm run test:e2e`), with pyright 0, mypy clean, ruff/format clean.
- **CP-INFER-0** baseline and seams: recorded at `ccfd59d` (A02/B02/C02/D02/E02 merged; migration head
  `0007`; OpenAPI/schema checks clean; one correction published — A06 must reconcile A02's alias digest
  with `analysis_reuse.compatibility_digest`).
- **R3** is pending LR-19's evidence (Journey → Notebook at 375 and 1440). **R4**, **R5** pending.

**In flight — adopt, do not redispatch:**
| Lane | Card | Dispatch | Terminal |
| --- | --- | --- | --- |
| B `terrapin` | INF-D05 resume from committed children | `ctx_81c93152f9c8` | `term_5f88d9f1` |
| C `skate` | INF-C05 low reasoning profile | `ctx_f749d40961e9` | `term_c05` |
| D `comber` | LR-19 browser evidence pack | `ctx_e59a6069111d` | `term_fe2c9ea6-4b8d-44bf-b4e9-65aa132b2c67` |
| E `sandworm` | INF-A08 spend reservations | `ctx_5143251a327d` | `term_4e6a2a70` |
| F `blobfish` | INF-A03 queued job over HTTP | `ctx_7e22b1996772` | `term_7e22b1996772-f` |
| G `prawn` | INF-B03 goal advert progress | `ctx_6b12782f9e6e` | `term_860ca354-a2b0-4c40-b6a0-addd6d2bf47b` |

Task ids: D05 `task_a35b1c436bdc`; C05 `task_d3fa7d7799e4`; LR-19 `task_3527835d72c6`;
A08 `task_f9fecae99842`; A03 `task_12b43af34bf2`; B03 `task_a5682b1ca7e1`.
*(Terminals for E/F were recorded from the start results; re-read them with `worker-show` before acting
on one.)*

**Free lane:** **A `oystercatcher`** (`lr-a` at `6d0a697`), next card **INF-E05** (curriculum draft
partitions; deps INF-E04, merged). **The INF-E05 spec is not written** — write it before dispatch, in
the shape of `.orca/specs/INF-E04.md`, comparing a whole draft with bounded proposals partitioned by
approved objective groups, merging by stable objective IDs, verifying coverage/dependency closure and
using the deterministic scheduler and export projector; allowlist `dev/inference_curriculum.py` and
`tests/invariants/test_infer_curriculum.py`.

**Merged this milestone (worker → merge):** all of LR-01…LR-17 except LR-18, plus LR-10R, LR-BR-01/02/03,
LR-09R, LR-09S; INF-A01/A02, INF-B01/B02, INF-C01…C04, INF-D01…D04, INF-E01…E04. Exact SHAs are in
`tasks/todo.md`'s evidence lines and its two tables. Orchestrator repairs: `4296c04` and `80f01c1`
(pyright gates), `7c48cbf` (orphaned panel).

**Next ready cards once a lane frees (write the spec first):**
- INF-A04 (after A03), INF-A05 (after A04+A08), INF-A06 (after A05+D05), INF-A07 (after A06).
- INF-B04 (after B03), INF-B05 (after A07+B04), INF-B06 (after B05).
- INF-C06 (after C05+D04), INF-C07 (after C06+A06).
- INF-E05 (free lane A, now), INF-E06 (after E05 + C04).
- Revamp: **LR-18** (landing only; **park the landing slice** until ADR-016's reference exists),
  **LR-19** (in flight), **LR-20** (A, after LR-19; runs the milestone gates and writes
  `docs/evidence/learning-revamp/verification.md`). Then **R3**, **R4**, **R5**.
- CP-INFER-1 after A05/B04/C04/D04/E03 (C04, D04, E03 are merged; A05 and B04 are the gap).
  CP-INFER-2 after A07/B06/C06/D06/E05. CP-INFER-3 is a written disposition; `unmeasured` is allowed.

**Gate commands (authoritative).** Frontend: `npm run typecheck`, `npm run lint`, `npm run test --
--run`, `npm run build`, `npm run gen:api` (no diff), and the **serial** browser gate
`CI=1 npm run test:e2e` (never the parallel default; `i2-i4-mobile` owns `127.0.0.1:8000`). Backend,
with `PYTHONIOENCODING=utf-8`: `uv run pytest -q -p no:randomly`, `uv run ruff check .`,
`uv run ruff format --check .`, `uv run mypy roleward`, `npx --no-install pyright` (**must be 0
errors — require it in every backend spec**), `check-migrations`, `export-schemas --check`,
`export-openapi --check`, `check-fixtures`, `verify --db <temporary migrated database>`.

**Owner questions.** `.orca/owner-questions.md` holds Q-LR-001…007. Q-LR-007 is open: the retention
label (approved vs provisional) across the page, inventory, ADR-007 and CP15 — LR-17 deliberately left
it unchanged. No CP14/CP15 approval and no beta readiness may be claimed.

**Traps paid for (append, never replace):**
- One browser suite at a time; the full gate is serial. Parallel local runs produce false failures.
- Lane worktrees carry no `.orca/`; a spec must be self-contained and name its first file to read.
- Measure a claimed baseline yourself: "70 pyright errors" was 4; "0 errors" was 0 only after a repair.
- A new read breaks every legacy fixture server (shell → LR-09R, i1 → LR-09S). Sweep the whole browser
  suite in the same wave.
- Playwright name matching is substring: a nav group heading ("Site and account") collides with a
  heading named "Account". Use `exact: true` where a collision is real, never speculatively.
- A documented-but-visible 404 always logs a console error: name it with one narrow predicate, never
  fabricate a `200` failure envelope.
- A reorder can orphan a module; remove it in its own commit (LR-11's panel).
- **Check the `model` field in the `worker-start` result.** I once dispatched with
  `opencode-go/deepseek-v4-flash` (missing `.1`); the fix is `worker-stop`, `task-update --id <task>
  --status ready`, then `worker-start` again with the verified id.
- Spec symbols can be wrong: read the module before naming its classes (the report contract is
  `PhaseTimer`/`report_document`, not `TimingCollector`).
- INF-A06 must reconcile A02's admission digest with `analysis_reuse.compatibility_digest`; do not add
  a third digest.
- LR-17 must not change the retention label or `docs/evidence/i5/cp15/**`.
