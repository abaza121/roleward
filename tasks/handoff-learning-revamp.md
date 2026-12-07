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


## 11. Current state (2026-12-07, wave 3 closing, coordinator `term_3839503b-376d-4f64-96ce-1fa9ac9769dd`)

**Run and binding.** `run_d2eb6be282d8`; integration checkout `C:/Python Projects/roleward`, branch
`milestone-learning-revamp`. Bind a shell with
`orca orchestration run-use --id run_d2eb6be282d8 --json` before its orchestration commands. The
binding is stored server-side, so `check` works afterwards from another shell.

**Integration head:** `8757e67`. Branch clean. `.orca/state.json` key `learning-revamp` mirrors every
card, lane and dispatch id; `tasks/todo.md` and `tasks/todo-infer.md` are the ledgers.

**Checkpoints recorded (internal, never owner signoffs).** R1 recorded; R2 at `bb73e58` on a
101-passed serial browser receipt; **CP-INFER-0** at `ccfd59d`; **R3** is still pending LR-19's
evidence — LR-19 is now merged (`3a80ce6`), and its `docs/evidence/learning-revamp/browser.md` is the
receipt, so R3 can be recorded after LR-20 runs the full gate. **R4**, **R5** pending.

**Merged this session (worker → merge).** INF-D05 `ff1ae6c` → `24dc8f8`; LR-19 `64a3e03` → `3a80ce6`;
INF-C05 `2f13e91` → `d654631`. Earlier cards are unchanged: LR-01…LR-17 (except LR-18), LR-10R,
LR-BR-01/02/03, LR-09R/09S, INF-A01/A02, INF-B01/B02, INF-C01…C04, INF-D01…D04, INF-E01…E04. The
orchestrator repairs are `4296c04`, `80f01c1`, `7c48cbf`.

**In flight — adopt, do not redispatch:**
| Lane | Card | Task | Dispatch | Terminal |
| --- | --- | --- | --- | --- |
| A `oystercatcher` | INF-E05 curriculum partitions | `task_d20980a80227` | `ctx_96ab85d68052` | `term_013ba2df-7f85-43cb-a9f3-18d03c8efa87` |
| B `terrapin` | INF-A03 queued job over HTTP | `task_f3e13b0172bd` | `ctx_e7e6c014676c` | `term_015a83eb-9a8d-4eaa-b3e9-a373403ec9e8` |
| C `skate` | INF-C06 score comparisons | `task_b813cab54cb5` | `ctx_1fff92b5b6fb` | `term_15a68efc-3eeb-4edf-987b-160f80b31a20` |
| D `comber` | INF-D06 compact extraction | `task_210d55b5b2c4` | `ctx_6dcaeddfd8e4` | `term_d68fa2e3-5c1a-43ef-8704-0f43af00edb6` |
| E `sandworm` | INF-A08 spend reservations | `task_f9fecae99842` | `ctx_5143251a327d` | `term_c34e35aa-59ab-430f-8179-0c6c765d3383` |
| G `prawn` | INF-B03 goal advert progress | `task_a5682b1ca7e1` | `ctx_6b12782f9e6e` | `term_860ca354-a2b0-4c40-b6a0-addd6d2bf47b` |

**Lane F `blobfish` is parked, not deleted.** Both INF-A03 attempts ended on
`401 Invalid or expired token` from the Deploy provider with no file changed. `Q-LR-008` records the
options and the recommendation; do not silently change F's model. A03 moved to B and is a new task;
the old task `task_12b43af34bf2` is `failed: cancelled`.

**Specs written and ready:** `.orca/specs/INF-E05.md`, `INF-C06.md`, `INF-D06.md`, `INF-A03.md`
(retargeted to B). **Next ready cards:** INF-A04 after A03; INF-B04 after B03; INF-D06 is in flight;
INF-E06 after E05 + C04 (C04 merged); INF-B05 after A07+B04; INF-A05 after A04+A08; INF-A06 after
A05+D05; INF-C07 after C06+A06; **LR-20** after LR-19 (lane A, runs the milestone gates and writes
`docs/evidence/learning-revamp/verification.md`). **LR-18 remains parked** until ADR-016's
visual/content reference exists; never claim CP14/CP15 signoff or beta readiness.

**Validation receipts this session.** D05: 140 split/reuse/gap + 49 scope/journey/budget, ruff/format
clean, mypy 192 files, pyright 0. LR-19: learning-revamp 8/8, i5 regression 20/20, vitest 862,
typecheck/lint/build/gen:api clean. C05: 66 + 40 tests, scripted low exit 0 (6 rows), live low exit 1
(redacted, zero calls), ruff/format/mypy/pyright clean.

**Gate commands (authoritative).** Frontend: `npm run typecheck`, `npm run lint`, `npm run test --
--run`, `npm run build`, `npm run gen:api` (no diff), and the **serial** browser gate
`CI=1 npm run test:e2e`. Backend, with `PYTHONIOENCODING=utf-8`: `uv run pytest -q -p no:randomly`,
`uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy roleward`,
`npx --no-install pyright` (**must be 0 errors**), `check-migrations`, `export-schemas --check`,
`export-openapi --check`, `check-fixtures`, `verify --db <temporary migrated database>`.

**Owner questions.** Q-LR-001…008. Q-LR-007 (retention label) is still open; Q-LR-008 is the Deploy
credential and lane F. No CP14/CP15 approval and no beta readiness may be claimed.

**Traps paid for (append, never replace):**
- One browser suite at a time; the full gate is serial. A foreign listener is reported, never killed.
- Lane worktrees carry no `.orca/`; a spec must be self-contained and name its first file to read.
- Measure a claimed baseline yourself: "70 pyright errors" was 4; "0 errors" was 0 only after a repair.
- A new read breaks every legacy fixture server; sweep the whole browser suite in the same wave.
- Playwright name matching is substring; use `exact: true` only where a collision is real.
- A documented-but-visible 404 always logs a console error: name it with one narrow predicate.
- A reorder can orphan a module; remove it in its own commit.
- **Check the `model` field in every `worker-start` result.** A missing `.1` silently changes model.
- Spec symbols can be wrong: read the module before naming its classes.
- INF-A06 must reconcile A02's admission digest with `analysis_reuse.compatibility_digest`; no third.
- LR-17 must not change the retention label or `docs/evidence/i5/cp15/**`.
- A worker turn can end without `worker_done`; check `worker-show`/`worker-read` before assuming a
  stall. A genuine provider 401 needs a fresh dispatch or a recorded park, not an endless retry.
- `task-update --status failed` needs the supervised dispatch stopped first.
- A task's dependency list cannot be edited; create the corrected task and cancel the wrong one.
