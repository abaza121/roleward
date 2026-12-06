# I2–I4 handoff — state, gates and first actions

Written 2026-12-05 for milestone `milestone-i2-i4`. This is the active handoff; the I1 handoff is
historical. Read it with [plan](plan.md), [task list](todo.md), [orchestration brief](orchestrator-prompt.md),
[backlog status](../docs/backlog-status.md), [decision index](../docs/decisions/index.md) and
[.orca/state.json](../.orca/state.json).

## Where things stand

- Branch `milestone-i2-i4`, integration worktree `C:/Python Projects/roleward`. The tree must be clean
  between merges. I1 is closed at CP10; **CP11 is passed** (owner, 2026-12-05) with the evidence in
  [docs/evidence/i2/cp11/](../docs/evidence/i2/cp11/README.md).
- Orca run: `run_b885cf08e710` — "Implement the approved Roleward I2–I4 plan". **Run binding is per
  shell invocation**: every `orca orchestration` command must be preceded by
  `orca orchestration run-use --id run_b885cf08e710` in the same shell line.
- Four lanes, one worker each, agent `pi`, effort `max`. **Owner changed the worker model on 2026-12-05
  to `modelark-savings/deepseek-v4-1-flash-economy-261017`** (ModelArk economy route; 1.0M context,
  thinking supported). Workers dispatched before that change ran on `opencode-go/deepseek-v4.1-flash`.
  Lanes: A `oystercatcher` (planning), B `terrapin` (sources/search), C `skate` (teaching), D `comber`
  (evidence/live). Never a fifth worktree.
- `check` consumes mail. If a body is lost, `orca orchestration inbox --terminal run:run_b885cf08e710
  --limit 10 --full` re-reads handled mail.

## Landed so far

| Area | Cards | Evidence |
|---|---|---|
| Entry gate | CP11, X.01, X.02, X.08 | CP11 passed; I1 ledger reconciled; ADR-009…013 for D-11…D-25; change-log header restored |
| Contracts | X.03 | 48 additive `schema/v3` files, contract suite |
| Persistence | X.04 | revision `0005`, FTS5 + 3 triggers, 7 record types, 5 revisions clean |
| Catalogue | X.05 | 16 operations, closed telemetry, validated settings |
| Assets | X.06 | 22 prompt/response files, 16 additive manifest entries, `TutorStream` |
| Corpus | X.07 | 4 packs, 15 passages, 8 questions; `check-fixtures` 3 scenarios |
| Runner | X.09 | claim/lease/attempt/recovery over `operation_runs` |
| Live model | LIVE.01, LIVE.02 | Deploy adapter + probe; integer micro-USD ledger, cap enforced |
| Search | SEARCH.01, SEARCH.02 | free composite + Brave (key-gated); bounded HTML extractor |
| Retrieval | I3.01–I3.04 | packs, passage index, notebook selection, context manifest |
| Planning | I2.01–I2.05 | scheduler, proposal validation, generation, approval, 8-section document |
| Teaching | I3.05, I3.06 | frozen lesson + rubric; session start/resume |
| Evidence | I4.01 | immutable attempts with replay guard |
| Routes | I2.06 | unmounted plan surface (5 paths), no OpenAPI drift |

## Open work at handoff

- Lane A **complete to X.10**: `W.01` needs the mounted API. Nothing else on A is ready.
- The remaining backend verticals: I3.07/I3.08/I3.11 (C), I4.02–I4.05 (D), I3.09/I3.10/SEARCH.03 (B).
- Wave 2 continues: unmounted routes for notebook, sessions, assessment, readiness, export, deletion
  (I3.09, I4.08, I4.09), then **X.10** mounts everything, then X.11 budgets, then wave 3 web.

## Decisions and exceptions on record (all in `.orca/state.json` `i2i4`)

| ID | What | Authority |
|---|---|---|
| `X.06-MANIFEST` | additive entries in `prompts/manifest.json` | owner |
| `X.04-ARTIFACTS` | `migrations/env.py`, `migrations/manifest.json`, regenerated `openapi.json` | orchestrator, mechanical |
| `SEARCH.04-SCHEMA` | one `SCHEMA_I2_I4_EXPORTS` entry + generated `schema/v3/ResearchQueryProposal.json` | owner |
| `SEARCH.04-SCHEMA-TESTS` | two inventory assertions (discovery list, 48→49) | boundary-change rule |

The **boundary-change test rule** (owner-approved, `docs/decisions/index.md`) is the standing authority
for updating *only* the direct assertions of a boundary a card legitimately moved. Production files
still need the owner.

## Findings to carry to CP13

- **F-LIVE-01** live probe ran before the ledger; opening balance recorded as 433 micro-USD
  (155 estimated probe + 278 unknown suite), remaining 29,999,567 of 30,000,000.
- **F-LIVE-02** Deploy accepted developer role / reasoning effort / `max_tokens` contrary to D-19;
  recorded as measured acceptance.
- **Brave alias** plan §7.6 names `BRAVE_API_KEY`; only `ROLEWARD_SEARCH_API_KEY` is wired (settings
  owned by X.05). Brave is optional and absent.
- **Notebook versions** are one row plus an optimistic counter (plan §7.2), so a prior revision is
  named, not stored; citations resolve through the pack version.
- **Lesson provenance** (acceptance/limited mode) rides in the `citation_manifest` envelope because the
  frozen table has no column.
- **`generate_plan`/`approve_plan`/`start_session`** are implemented against ports; the SQLite
  committers and handler bindings are X.10's.
- **`start_session` contract mismatch**: the catalogue declares `StudySession` as the result while the
  runtime returns the wider `StartedSession`; `StartSessionPayload.replay_key` is not consumed because
  resumption is the idempotency rule. Resolve at X.10 (publish the wider document or amend the
  catalogue).
- **X.10 is oversized**: it inherits `PlanDraftCommitter`, `PlanApprovalStore`, `PlanDocumentStore`,
  `SqliteLessonStore`, `PlanSurface`, the pre-dispatch run row and handler bindings for every
  operation, and needs `api/composition.py` added to its allowlist. Review its size before dispatch and
  propose a split if it does not fit one session.

## How to run the next dispatch

1. `git status --porcelain` empty in the integration tree; all four lanes clean.
2. Sync an idle lane: `git -C <lane> merge --ff-only milestone-i2-i4`. **Never sync a lane whose
   worker is running.**
3. Write `.orca/specs/<card>.md`: target, base SHA, lane path, deliverable, acceptance, exact
   allowlist, constraints, and the requirement to **commit its own work and report the SHA**.
4. `orca orchestration run-use --id run_b885cf08e710 --json >/dev/null && orca orchestration
   task-create --environment local --spec-file .orca/specs/<card>.md --task-title "<card> <title>"
   --deps '<json ids>' --json`
5. `worker-start` with `--worktree "path:<lane>" --agent pi --model
   "modelark-savings/deepseek-v4-1-flash-economy-261017" --effort max`, then **end the turn**. Never poll.
6. On `worker_done`: verify the diff is inside the allowlist, the acceptance runs in the integration
   tree, then `git merge --no-ff <sha>`. Record the card in `tasks/todo.md` and `.orca/state.json` and
   commit the docs change.

## Traps already hit

- Workers sometimes hand back a **dirty worktree**. The spec now demands their own commit; if one
  arrives dirty, review the diff and commit it yourself, then tell the lane.
- A lane based behind integration makes `git diff lane..integration` show integration-only files as
  "deleted". Use `git show --stat <sha>` or diff against the lane's own base.
- Console encoding: prefix Python with `PYTHONIOENCODING=utf-8` or printing fails on dashes.
- `check` consumes the message before you read it; save the JSON and re-read from `.orca/lastcheck.json`.
- Do not regenerate `frontend/src/api/generated.d.ts` outside X.10; `openapi.json` now includes the new
  `RecordType` members and the client is stale until then.
