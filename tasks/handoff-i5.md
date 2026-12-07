# Orchestrator handoff — Roleward I5

You are the orchestrator for milestone **I5** in `C:/Python Projects/roleward`, taking over from the
fourth orchestrator of this run. Read this whole file before acting. The repository,
`orca orchestration` and `.orca/state.json` (key `i5`) are the sources of truth; `tasks/plan.md` and
`tasks/todo.md` hold the approved plan and the card ledger.

## 0. Your job

Drive the approved I5 plan to completion across five lanes, verifying every worker claim in the
integration tree before merging, recording evidence as you go, and handing your own context to a
successor when you reach half your window.

## 1. Run, binding and settings

- Run id **`run_87954e335d58`**. The binding is **per shell invocation**: every orchestration command
  starts with `orca orchestration run-use --id run_87954e335d58 --json >/dev/null && …` on the same
  line.
- Check mail with `orca orchestration check --run run_87954e335d58 --terminal
  "$ORCA_TERMINAL_HANDLE" --json`. **Always use `$ORCA_TERMINAL_HANDLE`**; this brief was written by
  `term_58a10873-56b1-420a-9946-becf097678da`. `check` consumes mail; `orca orchestration inbox
  --terminal run:run_87954e335d58 --limit 10 --full` recovers a lost body.
- **You** run `opencode-go/deepseek-v4.1-flash` at `--effort max`.
- **Workers**: `--agent pi --model "deploy/deepseek-ai/deepseek-v4.1-flash-1017" --effort max`,
  started with `worker-start --worktree path:C:/Users/abaza/orca/workspaces/roleward/<lane>`.
  A worker that ends its turn without `worker_done` is live but idle: send it a `--type handoff`
  naming the exact state, or read it with `worker-read --dispatch <id>`.
- Integration checkout: `C:/Python Projects/roleward`, branch `milestone-i5`, **yours alone**.
- Five lanes, cap five: A `oystercatcher`/`i5-a`, B `terrapin`/`i5-b`, C `skate`/`i5-c`,
  D `comber`/`i5-d`, E `sandworm`/`i5-e`. **Never merge the integration into a lane with a live
  worker.** An idle lane whose commits are all merged is brought forward with `git reset --hard
  <integration head>`; an idle lane with unmerged work merges the integration in first.

## 2. The owner is offline: never hang

- **Only these stop you**: the plan is complete, or every remaining card is blocked *and* you have
  re-scoped or parked it with a recorded finding and moved on.
- **Anything that would normally be a question** goes to `.orca/owner-questions.md` as one row: the
  card, the question, the options, your recommendation and the decision you took meanwhile. Then take
  the recommendation and continue.
- Take the recommended option yourself unless it would destroy work, publish a contract you cannot
  unpick, spend beyond the recorded live budget, or widen a card's scope. In those four cases, park
  the card with a finding and give the lane the next ready card.
- A red gate is fixed by you or by the lane that broke it, never left for the owner.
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

## 4. Where the run is (this handover, 2026-12-07 ~09:10Z)

Integration head: **`13312c4`** (the commit that carries this file; the five live cards are merging
onto it or onto a later head). Every merge below was gated in the integration tree with the full
backend suite, ruff check and format, mypy, pyright and the four drift gates, and — for any frontend
change — typecheck, lint, Vitest, build and `gen:api` with no diff, plus the full Playwright suite.

### Merged since the previous handover (`997bf8a`)

| Card | Merge | Gate at merge |
|---|---|---|
| I5.07 step-progress fold | `66c4fca` | 3562 backend; pyright 0 |
| B5.04 journey + source deletion | `f941270` | 3575 backend; 660 Vitest; 76 Playwright (after `c747b01`) |
| I5.08 US-14 progress read | `9e1ad32` | 3589 backend; pyright 0 |
| I5.10 profile/goal/path routes | `45d4f10` | 3612 backend; 23 route tests; `export-openapi --check` clean (unmounted) |
| B5.05 operational URL acquisition | `17d8d86` | 3670 backend; 58 new tests; no socket in the default suite |
| I5.11 isolation proof | `98bd8fd` | 3687 backend; 77 isolation+security tests; no real leak |
| I5.14 private notebook notes | `7e45b05` | 3712 backend; 15 notes tests; schemas+openapi+migrations clean |
| W5.05 goal and gap page | `a702d2d` | 671 Vitest; 76 Playwright; axe 0 |
| W5.06 gap editor | `19fd7aa` | 680 Vitest; 76 Playwright |
| I5.12 three-goal golden journeys | `e643576` | 3726 backend; 14 golden tests |
| W5.07 path and progress page | `d85be96` | 693 Vitest; 76 Playwright |

Orchestrator repairs on the integration branch: `540598f` (a pyright-only import of `DELETE_SOURCE`
from a module that does not re-export it), `c747b01` (B5.04's browser gate: source-list stub, two 21 px
jump targets raised to 44 px, heading count and copy), `ca57683` (the keyboard-navigation data-page
test raced the page's journey reads through the dev proxy — a latent flake, fixed by stubbing them).
The last three are also recorded in the ledger commits `31186e4`, `44d967b`, `6a406f4`, `1f0ef13`,
`13312c4`.

### In flight

| Lane | Card | Dispatch | State at handover |
|---|---|---|---|
| A | **W5.09a** mount the I5 surface + regenerate both artefacts | `ctx_c523255bf053` | working |
| B | **B5.12** bounded live grounding smoke | `ctx_a65e87fa5e19` | working (network; may record a partial and still pass) |
| C | **F-PATH-SKIP-01** serve the step-skip write | `ctx_c75edc47fca7` | was blocked on Q-I5-025, answered; now writing |
| D | **G5.02** two-actor isolation across the new boundaries | `ctx_de69f1cae5a8` | working |
| E | **F-GOLDEN-01/03** file the first derived path; `generate_plan` result | `ctx_7700d6f881c3` | working |

Specs for all of them are in `.orca/specs/` (`W5.09a.md`, `B5.12.md`, `F-PATH-SKIP-01.md`,
`G5.02.md`, `F-GOLDEN-01.md`).

### Ready next (with their gating dependencies)

- **A**: `W5.09b` (needs W5.09a, W5.03, W5.05, W5.07 — so it is next once W5.09a merges) →
  `W5.13` (needs I5.14 ✓, W5.12 ✓, W5.09a) → `W5.14` (needs W5.12 ✓, W5.03 ✓, I5.10 ✓, **L5.06** —
  parked, so the project/new-stack branch of that action stays disabled) → `G5.01` (needs W5.09a) →
  `G5.03` (needs I5.12 ✓, B5.02 ✓, and the mounted routes).
- **C**: after F-PATH-SKIP-01 → `W5.09b`, then `W5.13`.
- **D**: after G5.02 → `W5.08` (needs W5.07 ✓ and I5.06 ✓; the shared diff component may be built
  here since P.07 is still queued), then `W5.11`, then `W5.10` (needs W5.09b).
- **E**: after F-GOLDEN-01/03 → `W5.08` or `W5.10`, then `G5.04`.
- **B**: after B5.12 → its queue is empty; `L5.06` is parked (F-I5-ASSETS-01).
- **Orchestrator**: `G5.05` (ledger, decisions, privacy, handoff) once G5.01–G5.04 are merged.
- **Not yet written**: `W5.08`, `W5.09b`, `W5.10`, `W5.11`, `W5.13`, `W5.14`, `L5.05`, `G5.01`,
  `G5.03`, `G5.04`. Write a spec before dispatch; card text and allowlists are in `tasks/todo.md`.

### Findings and parks you inherit

- **F-I5-ASSETS-01 / F-I5-GOLDEN-02** (same root cause, parked): the scripted adapter resolves exactly
  one response per `(task, prompt_version, schema, call_index)`, only the assessor registers a
  request-selected family, and the planner's rendered context carries no goal identifier — so a
  per-goal plan proposal cannot be selected, and planning reads the I1 analyst gap rather than the I5
  goal gap. A project or new-stack goal therefore cannot get a plan. `L5.05` and `L5.06` are parked on
  this; `I5.12` drove the three goals through a **test-local** scripted gateway and says so in its
  module docstring. CP14 must state it as a limitation.
- **F-PATH-SKIP-01** (fix in flight): the plan never carded a skip write, so W5.07's skip control
  posted to a documented provisional path. `F-PATH-SKIP-01` adds it, unmounted.
- **F-I5-BENCH-01 / -02** (inherited): the benchmark's aggregate rule disagrees with one pending
  label, and no reviewed citation-support judgement exists, so `citation.support` is unmeasured.
- **F-I5-05** (inherited): `test_the_report_writer_replaces_the_file_atomically` flaked once on
  Windows; passed in isolation and on rerun. Watch it in G5.01.
- **F-I5-IDENTITY-01**: I5.11 and G5.02 carry the same allowlist; I5.11 proved the surface matrix and
  G5.02 extends it with source deletion, notes and both deletions.

### Decisions recorded this wave (`.orca/owner-questions.md`)

Q-I5-016 (the fold and the US-14 read publish at `GET .../path/progress`; the mounted `/progress`
keeps its `NextActionReport` contract untouched) · Q-I5-017 (B5.04's two contract tables, the intake
registry tuple and two e2e specs) · Q-I5-019 (I5.14 may regenerate `openapi.json` and
`generated.d.ts`) · Q-I5-020 (`src/api/goalGap.ts` added for a read no card published) · Q-I5-021
(I5.14's seven extra paths and two additive v4 note documents, **refusing** the cheaper proposal to
loosen the "every I5 result is a published, versioned document" rule) · Q-I5-022 (the notebook fake and
four catalogue pins, with a test that a client-chosen note id creates nothing) · Q-I5-023
(`src/api/pathProgress.ts`) · Q-I5-024 (the skip write as a card in its own right) · Q-I5-025 (the one
journal-append adapter method, with the replay proved by an unchanged event count).

## 5. Traps this run has already paid for

- **A turn with no tool call is a lost turn.** Every spec opens with "your first action is a tool call
  that reads/writes X".
- **A worker can stall silently.** Lane B's B5.04 worker sat 3.5 h with no write, no status update and
  an idle CPU while its TUI still said "Working". Check `worker-show` liveness (`unverifiable` plus
  `observedAt` older than the last file write) and `git status` timestamps before concluding a worker
  is merely slow; fence it, commit its tree with an honest subject, merge the integration in and hand
  the card to a fresh worker.
- **A card's own allowlist is often wrong; a worker's *proposed* fix can be worse.** Two escalations
  this wave offered "loosen the contract test" as the resolution. Grant the missing paths, never the
  weakened rule — and when a payload can name an identifier, add the test that a client-chosen id
  creates nothing.
- **The browser suite catches what unit tests cannot**, twice already: a new page read with no stub
  (the dev proxy answers 500 and the console gate fails) and prose anchors measured at 21 px against
  the 44 px target rule. A UI card's acceptance must include the full Playwright run before merge.
- **A latent flake can pass the first time.** `shell.spec.ts`'s keyboard test passed, then failed on
  the next run because the error landed in the same tick as its final assertion. If a browser test
  fails after an unrelated merge, check whether the page gained a read, not whether your change broke
  it.
- **Port 8000 is shared** between lanes: the Playwright fixture hardcodes it and refuses a server it
  did not start. Check `curl http://127.0.0.1:8000/healthz` before a merge gate; do not kill a live
  worker's fixture.
- **`.env.example` is a drift gate**: it equals `SETTING_NAMES` plus the three `ROLEWARD_DEPLOY_*`
  compose names, the sets stay disjoint, and compose may interpolate only those three.
- **`evaluations/**` is pinned `-text`**: hash committed bytes, write LF.
- **`backend/tests/contract/test_i5_contracts.py`** discovers I5 models through `I5_MODULES` plus the
  explicit `I5_MODELS_FROM_OLDER_MODULES` tuple; a v4 model living in an older contract module (as
  `DeleteSourceResult` and the two note documents do) is registered by name there.
  `test_i2_i4_contracts.py` subtracts the v4 set for the same reason.
- **The goal is journey-scoped; the profile is owner-scoped and outlives a journey.** Account deletion
  removes the profile; journey deletion must never. Proved in `test_i5_isolation.py`.
- **A step state is never a skill state** (D-29): `ProgressCheck` and the US-14 `ProgressReport` are
  two members of one document and two different facts.
- **`generate_plan` was unreachable through the facade** until F-GOLDEN-01/03; the mounted plan route
  calls the generator directly, which is what hid it.
- **Never mount the same router twice**; W5.09a is the only card that edits `api/app.py`,
  `routes/__init__.py`, `openapi.json` and `generated.d.ts` from here on.
- **`PYTHONIOENCODING=utf-8`** for every Python command.

## 6. Standing rules

- Never: real personal data, a sixth worktree, `git add -A`, hand-editing a generated artefact,
  weakening/skipping/deleting a test to reach green, rewriting published history. `reference/` is
  never edited.
- Generated: `backend/openapi.json` (`uv run python -m roleward.dev export-openapi`) and
  `frontend/src/api/generated.d.ts` (`npm run gen:api`, no diff).
- **Boundary-change test rule**: a card that legitimately moves a boundary may update only the direct
  assertions of the old boundary; a production file outside an allowlist needs a recorded decision.
- **Allowlist widening is not scope widening** (Q-I5-002 precedent; Q-I5-012, -017, -021, -022, -025
  this wave). All rows live in `.orca/owner-questions.md`.
- Gates at every merge: backend `pytest -q -p no:randomly`, `ruff check`, `ruff format --check`,
  `mypy roleward`, `npx --no-install pyright`, `check-migrations`, `export-schemas --check`,
  `export-openapi --check`, `check-fixtures`; frontend `typecheck`, `lint`, `test -- --run`, `build`,
  `gen:api` (no diff) and, for any UI change, the full Playwright suite.
- Commit subjects: imperative, sentence case, ≤72 chars, no card identifier; body explains why.
- `.orca/` is **gitignored**: specs, questions and `state.json` live on disk only. Only `tasks/**` and
  `docs/**` are committed.
- The ledger (`tasks/todo.md`) still has unchecked rows for cards that merged before this handover;
  `G5.05` reconciles them all against the merge table above. Do not trust a checkbox over the table.
