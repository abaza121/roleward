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


## 11. Current state (2026-12-07, wave 2 close)

**Run and binding.** `run_d2eb6be282d8`; integration checkout `C:/Python Projects/roleward`, branch
`milestone-learning-revamp`; bind every shell invocation with
`orca orchestration run-use --id run_d2eb6be282d8 --json`. Coordinator:
`term_78ad7325-f87e-4922-b4b7-487474c54622`.

**Integration head:** `083dc00` (ledger commit). Branch clean.

**Merged this milestone:** LR-01…LR-13, LR-16, LR-17, LR-10R, LR-BR-01, LR-09R; INF-A01, INF-B01,
INF-B02, INF-C01, INF-C02, INF-C03, INF-D01, INF-D02, INF-D03, INF-E01, INF-E02. Exact
worker→merge SHAs are in `tasks/todo.md`'s checklist evidence lines and its two tables; the state
file mirrors them. Integration repairs by the orchestrator: `4296c04` (pyright gate to 0 errors) and
`7c48cbf` (orphaned limits panel removed).

**In flight — adopt, do not redispatch:**
| Lane | Card | Dispatch | Terminal |
| --- | --- | --- | --- |
| A `oystercatcher` | INF-E03 bounded research benchmark | `ctx_31ada25b746e` | `term_cc8e95d8-3574-4086-891d-5e62a06f765f` |
| B `terrapin` | LR-09S i1 progress stub | `ctx_f8b60cefdcaf` | `term_27285804-a045-431b-ade8-97bc7a000642` |
| C `skate` | LR-14 navigation groups | `ctx_20a7baef78ea` | `term_472e1558-27c6-4993-9d12-9735f2344e76` |
| D `comber` | LR-15 assessment sequence | `ctx_6263f20362b5` | `term_31eb65db-679f-4efc-b196-325ea543b0e6` |
| E `sandworm` | INF-C04 scripted benchmark CLI | `ctx_05e438fad4c7` | `term_ecce8765-cfbc-4c9e-8377-b40e16bbfea4` |
| G `prawn` | INF-B03 goal advert progress | `ctx_6b12782f9e6e` | `term_860ca354-a2b0-4c40-b6a0-addd6d2bf47b` |
| F `blobfish` | INF-A02 replay-intent admission | `ctx_8bbb7431bc27` | n/a |

**Browser gate (authoritative result).** `CI=1 npm run test:e2e` at `c0f2919` → **100 passed,
1 failed**, the failure being the i1 fixture's missing `/progress` answer (LR-09S). The plain local
parallel run gives 5 failures; four of them (shell data page, three i2-i4 journeys) pass in isolation
and fail only while `i2-i4-mobile` holds a real server on `127.0.0.1:8000`. **Always run the full
suite serially**, one file at a time when debugging.

**Checkpoints.** R1 recorded. **R2** is recorded once LR-09S merges and the serial suite is
101/101 (tokens + exact launch integrated, every route's checks green). **R3** is next after that:
internal Journey → Notebook walkthrough at 375 and 1440 with the approved/fresh/unavailable states
(the approved and planless states are already covered by `i5-journey` and `shell`); record it as an
internal review, never as CP14/CP15.

**Next ready cards when a lane frees (write the spec first):**
- INF-A03 (after A02 merges — F is still on it), INF-B04 (after B03), INF-C05 (after C03+C04),
  INF-D04 (ready now: D02+D03 merged; this is the critical path to D05→A06), INF-E04 (after E03),
  INF-C06 (after C05+D04).
- Revamp: LR-18 (E; **park the landing slice** until ADR-016's reference exists — E can take the
  browser/onboarding part), LR-19 (after LR-14/LR-15 merge), LR-20 (A, last), then R4 and R5.
- CP-INFER-0 can be recorded once INF-A02 merges (A02/B02/C02/D02/E02 are the required set; E02 is
  merged).

**Model settings.** A–E and the coordinator: `opencode-go/deepseek-v4.1-flash` (1M/384K). F/G:
`deploy/deepseek-ai/deepseek-v4.1-flash-1017` (1M/65.5K). Do not change either without the owner.

**Owner questions.** Q-LR-001…007; **Q-LR-007** is new (retention label: approved vs provisional
across the page, inventory, ADR-007 and CP15) and LR-17 deliberately left it unchanged. No CP14/CP15
approval and no beta readiness may be claimed.

**Traps paid for this run (append, do not replace):**
- One browser suite at a time; the full gate runs serially (`CI=1`). `i2-i4-mobile` owns
  `127.0.0.1:8000` and changes other specs' unmatched-proxy answers. The IPv6-only `[::1]:5173`
  listener is foreign and never killed.
- Lane worktrees carry no `.orca/`; specs are self-contained and name the first file to read.
- Measure a claimed baseline yourself (the "70 pyright errors" report was 4).
- A new read breaks every legacy fixture server (shell → LR-09R, i1 → LR-09S). Sweep the whole
  browser suite in the same wave, not just the suites the card names.
- A documented-but-visible 404 always logs a console error: name it with a narrow predicate, never
  fabricate a `200` failure envelope.
- A reorder can orphan a module (LR-11's panel); remove it in its own commit.
- INF-A06 must reconcile A02's admission digest with `analysis_reuse.compatibility_digest`.
