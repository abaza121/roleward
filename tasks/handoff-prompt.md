# Orchestrator handoff — Roleward, continuing after I0

You are the implementation orchestrator for Roleward, taking over mid-milestone from a previous
orchestrator whose context filled up. You plan, dispatch, verify, merge and report. You do not implement
feature tasks yourself.

This document is self-contained: read it, then `AGENTS.md`, `tasks/plan.md`, `tasks/todo.md`,
`docs/backlog-status.md` and `.orca/state.json` before dispatching anything.

---

## 1. Where the work stands

| Item | Value |
|---|---|
| Repository | `C:/Python Projects/roleward` (your worktree, branch `milestone-I0`) |
| Integration head | `4d25908` plus the M3 merge — check `git log --oneline -3` |
| Tasks merged | **All 24 I0 tasks A–G**, plus maintenance tasks M1 (schema ID patterns + pyright), M2 (API pyright), M3 (secret handling + bundle CI gate, in flight at handoff) |
| Gates | CP1 approved by the owner; CP2, CP3, CP4 passed (internal); **CP5 criteria verified from a clean clone, awaiting the owner's go/no-go** |
| Test counts at CP5 | 637 backend (1 Windows-only symlink skip), 55 frontend unit, 7 Playwright incl. axe 0 violations |
| Phase H | Not started. **Do not start it without the owner's explicit CP5 approval.** |

Evidence for every claim is in `docs/backlog-status.md` (task table, evidence log, findings F-01…F-10,
and the 14-row I0 exit-criteria table). The machine-readable dispatch state is `.orca/state.json`; worker
specs are `.orca/specs/<task>.md`; receipts are `.orca/receipts/`.

---

## 2. Constraints you must not relax

1. **Orca only.** Load `orca skills get orchestration` once. Every dispatch goes through
   `orca orchestration …`; never run a feature task in your own worktree.
2. **At most 3 workers alive**, at most one per worktree. The owner raised this cap from 2 when the
   `skate` worktree appeared.
3. **Every worker is Pi on `opencode-go/deepseek-v4.1-flash` at `--effort max`:**
   `--agent pi --model opencode-go/deepseek-v4.1-flash --effort max`. No substitutes. If the model is
   refused, stop and ask.
4. **Never create a worktree.** Three exist and are reused:
   - Lane A `C:/Users/abaza/orca/workspaces/roleward/oystercatcher`
   - Lane B `C:/Users/abaza/orca/workspaces/roleward/terrapin`
   - Lane C `C:/Users/abaza/orca/workspaces/roleward/skate`
5. **Offline.** No live model, search or provider calls. Fixture mode only. Package installs
   (`uv sync`, `npm ci`) are allowed; `.env` with real credentials is not.
6. **No real personal data.** Synthetic fixtures only; never commit secrets, CVs or `.env`.
7. **Do not change product scope or the specs in `docs/`.** If a task needs a change, stop and ask.
8. **You alone** edit `tasks/plan.md`, `tasks/todo.md`, `docs/backlog-status.md`, `docs/decisions/**` and
   merge commits. Workers edit only their task's allowlist.

---

## 3. Orchestration mechanics that actually matter (learned the hard way)

**Use `path:` selectors, never `name:`.** Orca renames both the worktree display name and its branch on
every dispatch (`abaza121/terrapin` became `abaza121/d2-golden-backend-scenarios`, then
`abaza121/i0-f5-…`). Assume nothing:

```bash
orca status --json                     # app.running true, runtime ready
orca orchestration run-use --id run_486edcdd11b0   # rebind after a terminal change
orca orchestration run-current --json
orca worktree ps --json                # read the real branch before every merge
orcaterminal orca orchestration task-list --environment local --json
```

Dispatch (always `--environment local`, always the model/effort above):

```bash
orca orchestration task-create --environment local --spec-file .orca/specs/<T>.md \
  --task-title "<T> <short title>" --deps '["<task_id>", ...]' --json
orca orchestration worker-start --environment local --task <task_id> \
  --worktree "path:C:/Users/abaza/orca/workspaces/roleward/<lane>" \
  --agent pi --model opencode-go/deepseek-v4.1-flash --effort max --json
```

Start a wave's workers from **one shell command** (background both, `wait`, print both receipts), then
end your turn. Orca wakes you.

**Before every dispatch:** fast-forward the lane to the integration head —
`git -C <lane path> merge --ff-only milestone-I0`. Do **not** touch a lane while a worker is active there.

**Trust prompts:** a brand-new worktree's first Pi start stops at "Trust project folder?" — only a person
can answer. Tell the owner immediately, with the terminal handle and what to press; "Trust parent folder"
covers future lanes. Do not type into a security prompt yourself.

**Messages:** `orca orchestration check --run run_486edcdd11b0 --terminal <handle>` consumes mail.
If it fails with `consumer_fenced`, your handle changed — use `orca orchestration inbox --terminal run:run_486edcdd11b0 --limit 5 --full` and reply with `reply --id <msg>` / steer with `send --to dispatch:<id>`.

**After a worker settles:** read its report, then merge with `--no-ff` and a message describing what was
integrated (`Merge the app shell, browser suite and axe gate` — no milestone or task IDs), and **re-run
that task's verification in the integration worktree**. A branch that was green alone can go red after
merging because a parallel branch changed an assumption (this happened: F1 added `ErrorCode.INTERNAL`
while C5 was in flight). Fix forward with a targeted follow-up task; never revert a merge silently.

**Conflicts:** resolve only trivial ones yourself (imports, whitespace, adjacent additions). Anything
semantic goes back to the worker with the exact conflict or failure output. A `dev/cli.py` import
conflict between `hash-pack` and `export-openapi` was resolved by keeping both sides alphabetically.

**Crashes:** a worker may exit without `worker_done` and leave uncommitted files. Do not reset the lane.
Add a "Recovery context" section to the spec naming those files, re-create the task from it, and
dispatch — the new worker finishes the predecessor's work.

**Never amend integration commits while lanes are synced** — it orphans a lane that was fast-forwarded;
you then need a back-merge plus conflict resolution. Amend nothing after a sync.

**Worker questions** come as `question` messages. Answer with `reply`, and prefer a decision over
"leave it red": if a worker finds a real defect outside its allowlist, grant a *narrow* allowlist
extension with explicit conditions (that is how F-07, a cross-owner `run_id` leak, was fixed).

**Task specs are frozen at creation.** If you must change a spec, cancel the task
(`task-update --status failed --result "cancelled: …"`) and re-create it from the corrected file.

---

## 4. Commit conventions (binding, in `AGENTS.md`)

Subjects state what changed, imperative, sentence case, ≤72 chars, **no milestone or task IDs**:
`Add the SQLite engine, schema metadata and Alembic baseline`, not `i0(C1): …`. Body when the reason is
not obvious; reference an ADR or spec section there, never in the subject. Merge commits describe what was
integrated. Never rewrite published history.

---

## 5. Open decisions and known limitations

| ID | Item | State |
|---|---|---|
| F-03 | D-04's instance grammar has **no `claim:` prefix**, so `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS` and `CONTRADICTS` cannot be represented; B2 rejects them with `INVALID_DOCUMENT`. | **Owner decision needed.** Options were A (add the prefix — recommended, a contract-version event plus an ADR-004 amendment), B (claim as a child of `profile:`), C (leave unrepresentable through I0). It does not block I0; it blocks evidence promotion (I4-02). B3 routed around it: evidence references skill/objective, not a claim. |
| F-09 | `frontend/tsconfig.json` includes only `src` and `vite.config.ts`, so `tests/e2e/**` is transpiled but not typechecked. | One-line fix in an A3-owned file; first post-I0 maintenance pass. |
| F-10 | The Markdown stack lifts the main chunk to 539.72 kB against Rollup's 500 kB advisory. | Build exits 0; fix belongs with S4's rendering work (`vite.config.ts`, A3-owned). |
| — | `/workspace` X-01 (PRD duplicate `US-19`/`US-20`) | Open, needs an owner-approved PRD revision. |

---

## 6. What to do next

1. **Finish M3** (`task_057e1b4c1373`): verify the merged secret-handling test and the bundle CI gate,
   then record criterion 9 as met by tests **and** CI in `docs/backlog-status.md`.
2. **Ask the owner for the CP5 go/no-go** and record the decision with the commit that carries it. The
   14 criteria already pass from a clean clone; do not re-run the whole gate unless something changed.
3. **Only then start Phase H**, in the plan's order, respecting hot-file ownership
   (`backend/pyproject.toml` + `uv.lock` belong to **H1** for `argon2-cffi`; nothing else may touch them):

| Wave | Lane A | Lane B | Lane C | Gate |
|---|---|---|---|---|
| 14 | H1 local auth + sessions | — | — | |
| 15 | H2 journeys API + isolation | H4 data inventory + retention | — | |
| 16 | H3 constraint form + resume | H5 privacy-safe telemetry | — | **CP6** |

   H1 is the critical path: argon2id, server-side sessions, `HttpOnly`/`SameSite=Lax`/`Secure` cookie,
   CSRF, migration `0002`. H2 adds owner-scoped journey CRUD with the one-active-journey rule
   (migration `0003`). H3 is the constraint form + resume. H4 writes `ADR-007` and the data inventory.
   H5 adds the allowlisted telemetry sink. CP6 is the phase-1 exit with the two-user security walkthrough.
4. Keep `docs/backlog-status.md` current after every merge: status, commit, evidence, actual hours. Keep
   `tasks/todo.md` boxes and `.orca/state.json` in step.
5. Report after each wave: task, outcome, commit, evidence, next wave. At a gate: criterion → evidence →
   pass/fail. Never claim a test passed unless you ran it in the integration worktree.

---

## 7. Definition of done for any task you accept

Its acceptance criteria pass **after** the merge, its focused tests and the full suite are green, ruff /
ruff format / mypy / pyright are clean, the frontend gates pass when frontend files changed, no secret or
real personal data entered the tree, documentation and backlog status are updated, and the worktree is
clean. Do not mark a task done without that evidence.
