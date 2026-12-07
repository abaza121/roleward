# Orchestrator handoff — Roleward I5

You are the orchestrator for milestone **I5** in `C:/Python Projects/roleward`, taking over from the
third orchestrator of this run. Read this whole file before acting. The repository,
`orca orchestration` and `.orca/state.json` (key `i5`) are the sources of truth;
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
  "$ORCA_TERMINAL_HANDLE" --json`. **Always use `$ORCA_TERMINAL_HANDLE`**; this brief was written by
  `term_ef4dd59b-6880-412d-9d72-01d1c4898fb6`. `check` consumes mail; `orca orchestration inbox
  --terminal run:run_87954e335d58 --limit 10 --full` recovers a lost body.
- **You** run `opencode-go/deepseek-v4.1-flash` at `--effort max`.
- **Workers**: `--agent pi --model "deploy/deepseek-ai/deepseek-v4.1-flash-1017" --effort max`,
  started with `worker-start --worktree path:C:/Users/abaza/orca/workspaces/roleward/<lane>`.
  A worker that ends its turn without `worker_done` is live but idle: send it a `--type handoff`
  naming the exact state, or read it with `worker-read --dispatch <id>`.
- Integration checkout: `C:/Python Projects/roleward`, branch `milestone-i5`, **yours alone**.
- Five lanes, cap five: A `oystercatcher`/`i5-a`, B `terrapin`/`i5-b`, C `skate`/`i5-c`,
  D `comber`/`i5-d`, E `sandworm`/`i5-e`. **Never ff-merge the integration into a lane with a live
  worker**, and ff every idle lane to the integration head before dispatching its next card.

## 2. The owner is offline: never hang

- **Only these stop you**: the plan is complete, or every remaining card is blocked *and* you have
  re-scoped or parked it with a recorded finding and moved on.
- **Anything that would normally be a question** goes to `.orca/owner-questions.md` as one row: the
  card, the question, the options, your recommendation and the decision you took meanwhile. Then take
  the recommendation and continue.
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

## 4. Where the run is now (this handover, 2026-12-07 ~06:00Z)

Integration head: `8593cd2` (the commit that carries this file). Baseline was green at `d9c32de`
(`docs/evidence/i5/cp14/baseline.md`). Last full gate at I5.06's merge: **backend 3544 passed / 1
platform skip / 2 live deselected**, ruff/format/mypy/pyright clean, migrations 6 revisions,
schema/OpenAPI/fixtures drift clean; frontend 654 Vitest, 76 Playwright, typecheck/lint/build/
`gen:api` clean at the W5.12 merge.

### Merged since the previous handover (wave 1 second half onward)

| Card | Merge | Lane commit | Evidence |
|---|---|---|---|
| W5.02 | `b5b4ec3` | `1fc96ee` | content-first landing page; 66 Playwright at that head |
| B5.09 | `49d6804` | `e0b2336` | CP15 operations/retention/backup/limitations pack |
| X5.04 | `b97d622` | `7a2348c` | migration `0006_goal_layer`, metadata, two store protocols, 10 tests |
| L5.04 | `7a38497` | `35e7663` | LKRES §10 proof: 12 packs, 24 questions, 62 labels all pending |
| X5.07 | `666f11b` | `813fc19` | nine I5 events, retention 90/30/14, repo-root `.env` |
| X5.06 | `a9e93b3` | `1691e3d` | four typed client seams + 62 contract tests (no MSW, Q-I5-003) |
| B5.11 | `ef4bb6f` | `5963ebc` | `docs/evidence/i5/cp14/grounding.{json,md}` + CP14 index |
| B5.01 | `4a6176f` | `42fa6ed` | retention purge command + 13 tests |
| B5.13 | `099b564` | `744be2f` | E0 release-readiness report (§10 22 pass/1 partial/0 fail) |
| B5.02 | `2d143de` | `824be48` | account deletion covers goals + owner profile |
| W5.03 | `4b68fcd` | `694f0d6` | five-step onboarding rail (unmounted until W5.09b) |
| X5.05 | `5d69255` | `f477a5d` | twelve-operation I5 catalogue + `i5_handlers` composition seam |
| B5.06 | `7349fe6` | `9f52e9e` | fail-closed unconfigured scanner + no-execution invariant |
| I5.01 | `2674445` | `6ba9e59` | owner-scoped skill profile service + SQL store |
| I5.02 | `a20ca0c` | `7f73687` | goal service + adapter + derived targets |
| F-CONTRACT-01 | `d14a7ed` | `8314669` | concept target removed, loader refuses non-skill targets |
| plan fix | `a707d22` | orchestrator | plan §7.4 now says skill-only template targets |
| W5.04 | `2f8e73a` | `9a9b623` | skill-profile step depth + 16 isolated tests |
| I5.13 | `dadb41f` | `f06137d` | catalogue reads, unmounted, OpenAPI byte-identical |
| W5.12 + F-E2E-01 | `d4da4ff` | `a29943b`+`6458e72` | chat-first notebook; 76 Playwright |
| B5.07 | `6722d96` | `7f873a1` | search rights registry, `BRAVE_API_KEY` alias, `limited` degradation |
| I5.09 | `48b0913` | `2a9a402` | observations minted + resolved on a later MET assessment (Q-I5-014) |
| I5.04 | `4d6b91f` | `a2db889` | goal-gap derivation + `goal_gap` cache + 40 tests |
| I5.05 | `ca10f2a` | `85524b5` | deterministic path + 13 tests |
| I5.06 | `8593cd2` | `760e363` | path-change preview/apply + `skill_path` cache + 14 tests |

Orchestrator repairs: `d3828e8` (API image now ships `evaluations/`, container run receipt),
`1dfafed` (the `.env.example` drift test B5.08 left red), `f4b0b20` (ProgressPage coverage flake),
`4335a9a` (CP15 pack points at the container receipt), `a707d22` (plan wording).

### In flight

| Lane | Card | Task / dispatch |
|---|---|---|
| B | **B5.04** journey deletion + source deletion (six Q-I5-012 extensions) | `task_1fce66eb441b` / `ctx_d0577ad38079` |
| D | **I5.07** fold step progress and the next step | `task_461930aca190` / `ctx_ae2fe2f8288c` |

Lane A is idle (I5.06 merged). Lanes C and E are idle.

### Ready next cards and their specs

- **A**: `I5.08` (US-14 progress read; needs I5.07) → `I5.10` (routes; needs I5.04/I5.06/I5.07) →
  `I5.11` → `W5.09a` (needs I5.10, I5.14, B5.04) → `G5.01`/`G5.03`.
- **B**: `B5.05` (URL acquisition; needs B5.04 → merge it first) → `B5.12` (opt-in live grounding,
  only after B5.05; ledger has ~29.7M micro-USD, `DEPLOY_API_KEY` in the process env, never echo it).
- **C**: `I5.14` (notes; needs X5.05, but it edits `operation_registry.py` — start it only once
  B5.04 has merged to avoid a registry merge conflict) → `W5.13` (needs I5.14, W5.12, W5.09a).
- **D**: after I5.07 → `I5.08` if A has not taken it, else `B5.05`/`I5.10` support.
- **E**: `B5.12` after B5.05; `W5.05` after W5.03+I5.10; `W5.06`/`W5.07`/`W5.08` after I5.10;
  `L5.05` after I5.05/L5.06; `I5.12` after I5.10+L5.06; `G5.02` after I5.11+B5.04.

Specs written: `X5.05`, `X5.06`, `I5.01`–`I5.07`, `I5.09`, `I5.13`, `B5.01`–`B5.04`, `B5.06`,
`B5.07`, `B5.11`, `B5.13`, `W5.03`, `W5.04`, `W5.12`, `F-CONTRACT-01`, `F-E2E-01`. **Not yet
written**: `I5.08`, `I5.10`, `I5.11`, `I5.14`, `L5.05`, `L5.06`, `B5.05`, `B5.12`, `W5.05`–`W5.11`,
`W5.13`, `W5.14`, `G5.01`–`G5.05`. Write a spec before dispatch; the card text and allowlist are in
`tasks/todo.md`.

## 5. Traps this run has already paid for

- **A turn with no tool call is a lost turn.** Every spec opens with "your first action is a tool call
  that reads/writes X".
- **Cards reached the merged head with gates their lane never ran** (pyright on L5.02; the full suite
  and label isolation on B5.10; the env drift test on B5.08). Every spec names the full backend suite
  **and** pyright, and you run both at every merge regardless.
- **The benchmark must not name the annotations tree** in a source string: `test_label_isolation.py`
  scans runtime modules for the word.
- **`python -m roleward.dev benchmark` does not exist**; use `python -m roleward.dev.benchmark
  --report …`.
- **`evaluations/**` is pinned `-text`**: hash committed bytes, write LF.
- **Port 8000 is a shared resource between lanes**: the Playwright fixture hardcodes it and refuses a
  server it did not start. A worker running e2e holds it; your merge gate must wait or fail with a
  clear "port 8000 already answering" message. Do not kill a live worker's fixture; wait for its run
  to finish.
- **The Docker daemon is up** (server 29.10.1, Compose v5.8.1). The API image needs the
  **repository-root** build context because fixture mode reads `evaluations/`; do not "simplify" it
  back to `backend/`. Receipt `docs/evidence/i5/cp14/deploy-image.md`.
- **`.env.example` is a drift gate**: it equals `SETTING_NAMES` plus the three `ROLEWARD_DEPLOY_*`
  compose names, the sets must stay disjoint, and compose may interpolate only those three. An alias
  (e.g. `BRAVE_API_KEY`) must not add a name.
- **`evaluations/manifests/corpus.v1.json` is a closed schema** already carrying counts and hashes;
  a new count key is a schema change. `goal_templates.v1.json` is 9 templates / 56 skill-only
  targets; the loader refuses a `concept:` target (F-CONTRACT-01).
- **A goal-template target is a skill**, not a concept: `GoalTemplateTarget`, `GoalTarget` and
  `PathStep` are all `SkillId`. Do not reopen that.
- **A suspected observation is material conflict**: `evidence.py` forces `needs_review` for a live
  suspected misconception. I5.09 added the resolution rule (a later MET assessment writes a
  `resolved` version in the same commit); nothing is ever `confirmed`. The golden journey depends on
  that resolution.
- **The profile is owner-scoped and outlives a journey; the goal is journey-scoped.** Account
  deletion removes the profile, journey deletion must never.
- **The goal gap refuses with `POLICY_REJECTED` when the owner has no profile** (a journey normally
  starts after the rail commits one).
- **The path is derived, not authored**: I5.05 returns version 1 and no clock value; I5.06 stores
  versions and reuses the P.04 diff vocabulary. A path change is preview → approval; nothing is
  deleted.
- **`test_the_report_writer_replaces_the_file_atomically` flaked once** on Windows (atomic replace);
  passed in isolation and on rerun. Watching (F-I5-05).
- **The live journey does not complete**: candidate analysis is refused `INVALID_MODEL_OUTPUT`.
  Recorded finding, not a harness defect. Receipt `docs/evidence/i5/cp14/live-journey.{json,md}`.
- **`PYTHONIOENCODING=utf-8`** for every Python command.

## 6. Standing rules

- Never: real personal data, a sixth worktree, `git add -A`, hand-editing a generated artefact,
  weakening/skipping/deleting a test to reach green, rewriting published history. `reference/` is
  never edited.
- Generated: `backend/openapi.json` (`uv run python -m roleward.dev export-openapi`) and
  `frontend/src/api/generated.d.ts` (`npm run gen:api`, no diff).
- **Boundary-change test rule**: a card that legitimately moves a boundary may update only the direct
  assertions of the old boundary; a production file outside an allowlist needs a recorded decision.
- **Allowlist widening is not scope widening** (Q-I5-002 precedent). Current grants: Q-I5-008
  (X5.05), Q-I5-009 (B5.02), Q-I5-010/011/012 (B5.04), Q-I5-013 (document correction), Q-I5-014
  (I5.09 resolution + wiring), Q-I5-015 (I5.06 path cache). All in `.orca/owner-questions.md`.
- Gates at every merge: backend `pytest -q -p no:randomly`, `ruff check`, `ruff format --check`,
  `mypy roleward`, `npx --no-install pyright`, `check-migrations`, `export-schemas --check`,
  `export-openapi --check`, `check-fixtures`; frontend `typecheck`, `lint`, `test -- --run`, `build`,
  `gen:api` (no diff) and, for any UI change, the full Playwright suite.
- Commit subjects: imperative, sentence case, ≤72 chars, no card identifier; body explains why.
