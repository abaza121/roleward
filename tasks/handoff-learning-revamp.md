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


## 11. Current state (2026-12-07, wave 2 open)

**Run and binding.** `run_d2eb6be282d8`; integration checkout `C:/Python Projects/roleward`, branch
`milestone-learning-revamp`. Bind every shell invocation with
`orca orchestration run-use --id run_d2eb6be282d8 --json` before a scoped command. Coordinator now:
`term_78ad7325-f87e-4922-b4b7-487474c54622` (successor of `term_c2e32839-7932-4c1c-a3fa-6fe2139ec86f`).

**Integration head:** `eae1c7f` (docs commit after the wave-1 merges). Branch clean.

**Merged cards (worker → merge):**
- Revamp: LR-01 `04b677a`→`608dcbd`; LR-02 `8fda8bf`→`0168122`; LR-03 `9c19022`→`6c23e98`;
  LR-04 `892977e`→`2153b6d`; LR-05 `af87369`→`c168149`; LR-06 `2320b95`→`66b8a36`;
  LR-07 `9479556`→`b221a6b`; LR-08 `f6172f5`→`19f8e47`; LR-09 `9a80f79`→`3b41784`;
  LR-10 `5d35945`→`a0ca866`; LR-10R `35dfa49`→`2ab75df`.
- Inference: INF-A01 `076e99f`→`6e975dd`; INF-B01 `3033a08`→`45bc07b`; INF-B02 `fbbec36`→`89e474b`;
  INF-C01 `d4b8c20`→`6ee0986`; INF-C02 `6bf38c3`→`f821a77`; INF-D01 `19e4cdc`→`3432bbc`;
  INF-D02 `0a21af7`→`7a1e697`; INF-D03 `1e78464`→`1089774`; INF-E01 `98498ab`→`3729899`.
- R1 recorded. R2 is **not** recorded yet: it waits for the browser gate to be green (LR-BR-01 and
  LR-09R), because "independent route checks green" includes the i5 suites.

**In flight (adopted from the handover, do not redispatch):**
| Lane | Card | Dispatch | Terminal |
| --- | --- | --- | --- |
| F `blobfish` | INF-A02 replay-intent admission | `ctx_8bbb7431bc27` | n/a |
| A `oystercatcher` | INF-E02 generation scope labels | `ctx_2e088b7744f2` | `term_c048f6eb-748a-438a-bcda-13afc5cc0f72` |
| B `terrapin` | LR-BR-01 i5 browser repair | `ctx_6e2e109d9f80` | `term_143be619-1105-4348-afa9-93d8a155d20f` |
| C `skate` | LR-11 Progress summary | `ctx_66dd00fd96ba` | `term_40d2253c-738e-4469-bacc-3f5c4608dc07` |
| D `comber` | LR-12 weekly plan lead | `ctx_8e6c5ec8fbde` | `term_ff2bb9b6-4570-4532-867b-6aa2d4568cfa` |
| E `sandworm` | LR-13 sign-in pass | `ctx_fb7baf666ecb` | `term_802b0706-5e68-4517-a607-6bf0b2832f3e` |
| G `prawn` | LR-16 export download first | `ctx_9a803a025cfb` | `term_3c58c266-be30-4d7c-9a24-bcdf3648c599` |

Task ids: INF-E02 `task_e8152344e052`; LR-BR-01 `task_8a64008dd152`; LR-11 `task_2cdaeb992d06`;
LR-12 `task_60b6aff73864`; LR-13 `task_76e10ea9f49a`; LR-16 `task_6527f38b5ab1`;
INF-A02 `task_934a4082af81`.

**Queued, no dispatch yet:** **LR-09R** — add a local `page.route` for
`**/api/v1/journeys/*/progress` answering the documented `404` in `shell.spec.ts`, so the no-plan
Journey layout (StartLearning + open form) is what the tests see; rerun `shell.spec.ts`,
`i2-i4-journey`, `i5-journey`, `i5-golden` and fix only direct assertions. Dispatch to the first lane
that frees **after LR-BR-01 merges** (shared i5/i2-i4 spec files) and never while another browser
suite runs.

**Browser baseline I measured myself at `2ab75df`** (regenerate after LR-BR-01):
`i5-journey` 6 passed / 3 failed (`test_the_path_change_previews_approves_and_declines_without_writing_on_decline`,
`test_one_assessment_runs_and_its_progress_reads_back_separately_from_the_step_state`,
`test_the_whole_journey_holds_at_375_px_with_reduced_motion`); `i5-golden` 3 passed / 2 failed
(`test_the_whole_journey_is_operable_with_the_keyboard_alone`, `test_the_journey_holds_at_375_px_with_reduced_motion`).
Three test-only classes, all direct assertions of intentional changes: Path's `row`/`tbody tr` after
LR-06, the Journey `Start date` behind **Edit study time** after LR-09, and closed-`<details>`
controls misreported unfocusable by the two width helpers after LR-07. LR-BR-01 repairs exactly
those. `notebook-layout` 10/10 and `i2-i4-journey` 10/10 (worker-reported in the integration tree).

**Next ready cards when lanes free:**
- INF-A03 (after A02), INF-B03 (after B02 → ready now; needs a spec), INF-C03 (after C02 → ready
  now; needs a spec), INF-D04 (after D02 → ready now; needs a spec), INF-D05 (after D03+D04),
  INF-E03 (after E02 + C02). CP-INFER-0 after A02/B02/C02/D02/E02 — E02 is in flight now.
- Revamp: LR-14 (A; deps LR-04, LR-09, LR-11 → after LR-11 merges), LR-15 (B; after LR-10 and the
  browser repair), LR-17 (D; use the 10 stale privacy claims in
  `docs/evidence/learning-revamp/baseline.md`), LR-18 (E; **park the landing slice** until
  ADR-016's reference exists), LR-19 (E), LR-20 (A). R3 after the Journey→Notebook flow is
  browser-verified; R2 before expanding shared navigation.

**Model settings (re-verified this wave).** Lanes A–E and the coordinator:
`opencode-go/deepseek-v4.1-flash`, 1M context, 384K max-out. F/G:
`deploy/deepseek-ai/deepseek-v4.1-flash-1017`, 1M / 65.5K. Do not change either without the owner.

**Owner questions:** `.orca/owner-questions.md` holds Q-LR-001…005 (visual direction, non-blocking,
recommendations taken) and Q-LR-006 (inference plan), resolved by the owner's later instruction. No
CP14/CP15 approval or beta readiness may be claimed.

**Traps paid for this run (add to the list when you find one):**
- A lane worktree has no `.orca/`; every spec must carry everything the worker needs, and the first
  file to read must be named.
- **Only one lane may run Playwright at a time.** The dev server binds `127.0.0.1:5173` per worktree
  and `reuseExistingServer` is on locally, so a second concurrent run tests the *first* lane's code.
  The foreign IPv6-only Vite listener on `[::1]:5173` is never killed.
- A spec's guessed accessible name can be wrong: LR-10R's brief said "How the work will be judged";
  production says "The rubric your answer is judged against". The worker corrected the brief in its
  report; keep the production wording.
- Verify a lane's own claim in the integration tree. I re-ran the two i5 suites before creating the
  repair card and reproduced all five failures on the base specs.
- `pyright` repo-wide currently reports pre-existing errors (INF-C02's worker counted 70 in backend
  files outside its allowlist). Measure it before the backend gate; attribute none of it to a card
  until it is reproduced.
- INF-D03 found `api/analysis_operations.py` absent at its base: INF-A02 creates it, and INF-A06
  must reconcile its minimal admission digest with `analysis_reuse.compatibility_digest` rather than
  adding a second digest.
