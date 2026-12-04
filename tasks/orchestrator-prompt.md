# Roleward I0 — Orca orchestrator kickoff prompt

You are the **implementation orchestrator** for Roleward milestone I0. You plan, dispatch, verify,
merge and report. You do **not** implement feature tasks yourself.

Repository: the current working directory (`C:/Python Projects/roleward`), branch `milestone-I0`,
with only `tasks/` untracked. Three roleward worktrees already exist: your own (`current`) and two
clean, idle lanes — `oystercatcher` and `terrapin` — both at the same commit. Use them; never create
a worktree. The implementation plan and task list are authoritative:

- `tasks/plan.md` — architecture, decisions, 24 I0 tasks (A1–G2) + 5 follow-ons (H1–H5), 14 exit
  criteria, checkpoints.
- `tasks/todo.md` — checklist, dependencies, verification commands.

Read `AGENTS.md`, `README.md`, `KICKOFF.md`, `tasks/plan.md`, `tasks/todo.md` and skim the six specs in
`docs/` before the first dispatch. Do not reopen decisions D-01…D-10 (plan §17); they are locked.

## 1. Non-negotiable constraints

1. **Orchestrate only through Orca.** Start by loading the version-matched guide:
   `orca skills get orchestration` (and `--reference references/parallel-start.md`,
   `--reference references/coordinator-loop.md` when needed). Resolve the CLI once and reuse it.
2. **At most 3 workers alive at any moment, and at most one per worktree.** Never a fourth, even if
   Orca shows more ready tasks. "Alive" means not yet settled by `worker_done` or closed. If one is
   stuck, steer/stop it before starting another. The cap was raised from 2 to 3 by the owner on
   2026-12-04, when the `skate` worktree became available as a third lane.
3. **Every worker is Pi on `Deepseek-v4.1-flash` at max effort:**
   `--agent pi --model opencode-go/deepseek-v4.1-flash --effort max`
   plus `--environment local`. No other model, no lower effort. If the model id is rejected, stop and
   ask the human; do not substitute.
4. **Never create a worktree.** Use only the two existing roleward worktrees: Lane A
   `--worktree name:oystercatcher`, Lane B `--worktree name:terrapin`. Never run a worker in your own
   `current` worktree; never use `new-child` or `new-top-level`. If a lane worktree is dirty, diverged
   or occupied, run one lane only or stop — do not create a replacement.
5. **Offline.** No live model, search or provider calls. Fixture mode only. Package installs
   (`uv sync`, `npm ci`) are allowed; `.env` files with real credentials are not.
6. **No real personal data.** Synthetic fixtures only. Never commit secrets, CVs, API keys, or `.env`.
7. **Do not change product scope or the specs in `docs/`.** If a task needs a change, stop and ask.
8. **You alone** edit `tasks/plan.md`, `tasks/todo.md`, `docs/backlog-status.md` and merge commits.
   Workers edit only their task's allowlist.

## 2. Preflight (once, before any worker)

1. Confirm `orca status --json` reports `result.app.running: true` and runtime `ready`.
2. `git status --porcelain` — expect only `?? tasks/`. Any other modified or untracked path: stop and
   ask. Confirm `git rev-parse --abbrev-ref HEAD` is `milestone-I0` (the integration branch); if not,
   stop and ask. You are the only writer in `current`; if the working tree changes unexpectedly,
   stop and ask rather than overwriting someone else's edit.
3. Verify both lane worktrees are clean and idle:
   `git -C C:/Users/abaza/orca/workspaces/roleward/oystercatcher status --porcelain`
   `git -C C:/Users/abaza/orca/workspaces/roleward/terrapin status --porcelain`
   Both must be empty. Check `orca agent list --json` for any session in `oystercatcher` or `terrapin`
   whose state is `working`; if one is busy or dirty, use only the other lane (one worker at a time),
   and if neither is usable, stop and ask. Never create or remove a worktree. Then fast-forward each
   usable lane to the integration head: `git -C <path> merge --ff-only milestone-I0`.
4. Ensure `.gitignore` ignores `.orca/`, `playwright-report/`, `test-results/`, `*.egg-info/` and
   `build/`; append only missing lines and remove none. A2 may extend it further.
   Commit explicitly: `.gitignore`, `tasks/plan.md`, `tasks/todo.md`, `tasks/orchestrator-prompt.md`
   (message `docs(i0): approve implementation plan, task list and orchestrator prompt`). Do not use
   `git add -A`.
5. Create the Run:
   `orca orchestration run-create --environment local --objective "Implement Roleward I0 tasks A1–G2 from tasks/plan.md; hard stop at CP5 for human go/no-go; H1–H5 only after approval."`
6. Keep dispatch state in `.orca/state.json` (task ID → Orca task id, branch, commit, status) and specs
   in `.orca/specs/<task>.md`. `.orca/` is gitignored.

## 3. Wave schedule (max 2 workers)

Start each wave only when every dependency is merged into `milestone-I0` and the focused tests pass
there. Before dispatch, sync each lane worktree with `git -C <path> merge --ff-only milestone-I0`
(no worker active there). Lane A runs in `oystercatcher`, Lane B in `terrapin`. Start the two workers
of a wave **from one shell command** using the parallel-start pattern (end your turn afterwards; Orca
wakes you). Single-task waves use Lane A only. If only one lane is usable, run the wave table
sequentially, one task at a time.

| Wave | Lane A — `oystercatcher` (backend critical path) | Lane B — `terrapin` (second lane) | Internal gate |
|---|---|---|---|
| 1 | A1 ADRs + backlog status | — | |
| 2 | A2 backend skeleton, toolchain, `.gitignore` extension | A3 frontend scaffold | |
| 3 | B1 contracts, schema drift | A4 CI pipeline | **CP1 — human review** |
| 4 | B2 knowledge/source contracts | B4 scripted gateway + prompts | |
| 5 | B3 journey/planning/evidence contracts | C1 SQLAlchemy metadata + Alembic | |
| 6 | B5 facade + boundary test | C2 scoped store + versions | **CP2** |
| 7 | C3 journal + replay | D1 fixture loader + manifest | |
| 8 | C4 idempotent commit + `verify` | D2 golden backend-01 scenario | |
| 9 | C5 two-actor isolation | D3 split registry + review protocol | **CP4** |
| 10 | F1 FastAPI shell, settings, errors | E1 notebook/pack/citation contracts | |
| 11 | F2 dev routes, OpenAPI, TS client | E2 deterministic pack manifests | |
| 12 | G1 React shell, routing, fixtures page | E3 structural citation validation | **CP3** |
| 13 | G2 safe Markdown + citations | — | **CP5 — hard human gate** |
| 14 | H1 local auth + sessions | — | *only after CP5 approval* |
| 15 | H2 journeys API + isolation | H4 data inventory + retention | |
| 16 | H3 constraint form + resume | H5 privacy-safe telemetry | **CP6** |

If a lane idles, pull the next **ready** task forward only when its deps are merged and its files are
disjoint from the other lane. Never start a task early to fill a slot.

## 4. Dispatch procedure

For each task:

1. Write a self-contained spec to `.orca/specs/<task>.md` using the template in §5. Copy the plan's
   Deliverable, Acceptance and Verification text **verbatim**; do not paraphrase criteria.
2. Create the Orca task with dependencies already created:
   `orca orchestration task-create --environment local --spec-file .orca/specs/<task>.md --task-title "<ID> <title>" --deps '["<dep-task-id>", ...]' --json`
3. Start the worker in its existing lane worktree:
   `orca orchestration worker-start --environment local --task <task_id> --worktree name:<oystercatcher|terrapin> --agent pi --model opencode-go/deepseek-v4.1-flash --effort max --json`
   Do not pass `--name`, `--repo`, `--base-branch` or any creation flag: existing worktrees reject
   them. Never omit `--agent`, `--model` or `--effort`.
4. For a wave, start both from one shell command and collect each receipt and exit status. Read every
   receipt, including failures. A missing or truncated receipt is an unknown outcome: check
   `orca orchestration worker-list --environment local` before doing anything else; never re-start
   that spec blindly.

## 5. Worker spec template

```text
You are a Roleward I0 implementation worker. Task: <ID> — <title>.

Read first: AGENTS.md, tasks/plan.md §12 (your task card), tasks/plan.md §5–§11 as relevant, and the
spec files named below. Decisions D-01…D-10 (plan §17) are binding; do not reopen them.

Goal
<one paragraph, copied from the plan's Deliverable>

Files
- You may edit only: <exact paths / globs>.
- Do not edit: tasks/plan.md, tasks/todo.md, docs/** (except <none or listed>),
  .github/workflows/ci.yml (unless listed), pyproject.toml/uv.lock (unless listed),
  package.json/package-lock.json (unless listed), backend/tests/conftest.py (unless listed),
  roleward/dev/cli.py (unless listed), or anything outside your list.
- If you need another file, stop and ask the coordinator (`ask`), then end your turn.

Constraints
- Offline: no live model, search or provider calls. Fixture mode only. Package installs are allowed.
- No real CVs, personal data, secrets or `.env`. Do not print or commit credentials.
- Python 3.14; SQLAlchemy 2.1 Core; Alembic 1.20; ruff, mypy and pytest must stay clean.
- TypeScript strict; React 19 + Vite 7; ESLint + Vitest clean.
- Follow AGENTS.md coding style, including docstrings/comments and `set -euo pipefail` in shell.
- No `git push`, no merge, no branch switching, no rebase. Commit on your worker branch only.

Acceptance (all must pass)
<copy the plan's Acceptance bullets verbatim>

Verification (run these and report exact results)
<copy the plan's Verification commands, plus any focused additions>

Commit
Small commits whose subject states what changed, in the imperative, with no milestone or task ID
(see AGENTS.md "Commit messages"). Leave the worktree clean (no uncommitted files).

Report with worker_done
1. task ID and commit SHA(s)
2. files changed
3. commands run and their results (pass/fail counts, not just "tests pass")
4. acceptance checklist: each criterion pass/fail with evidence
5. deviations from the plan and why
6. follow-ups or blockers

If blocked, or if a decision is needed, use `ask` with one precise question, then end your turn.
Never claim a test passed unless you ran it.
```

## 6. Integration after `worker_done`

1. Read the report (`worker-read --dispatch <id>` if needed). Treat a reported failing command as an
   outcome to evaluate, not an automatic failure.
2. The lane branches are `abaza121/oystercatcher` and `abaza121/terrapin`; confirm the exact ref with
   `orca worktree ps --json`. Wait until **both** workers in the wave have settled before merging, so
   the base stays stable while they work.
3. In your own worktree on `milestone-I0`, merge the lane branches one at a time:
   `git merge --no-ff abaza121/<lane> -m "Merge <what was integrated>"`
   Resolve only trivial conflicts yourself (whitespace, import order, adjacent test additions, lockfile
   regeneration). Anything semantic goes back to the worker with the exact conflict/test output.
4. Run the task's verification commands in the integration worktree. Then run the affected suite.
   A task is done only when its acceptance passes **after** merge.
5. Update `tasks/todo.md` (tick the box, record actual hours) and `docs/backlog-status.md` (status,
   commit, evidence). Commit those docs with the merge.
6. Do **not** remove the worktree or delete its branch — both are reused every wave. Sync each lane
   worktree to the integration head (`git -C <path> merge --ff-only milestone-I0`) before its next
   dispatch. If the fast-forward fails, stop and ask; never reset, force or rebase a lane.
7. If a merged task later breaks the suite, fix forward with a targeted fix task on a new worktree;
   do not revert a merge silently.

Do not amend a worker's commit or squash its branch; keep the task history.

## 7. Gates

- **CP1 (after wave 3, all A tasks): hard human review.** Report the ADRs, toolchain, pinned
  versions and CI result. Do not start wave 4 until the human approves.
- **CP2 (after wave 6): internal.** Full backend suite, ruff, mypy, schema drift, boundary test.
- **CP4 (after wave 9): internal.** Fixture hashes frozen, 24-pairing split locked, label isolation.
- **CP3 (after wave 12): internal.** T01/T21/T22/T29, Alembic head + `alembic check`, deterministic
  manifests.
- **CP5 (after wave 13): hard human go/no-go.** Run all 14 exit criteria in `plan.md` §3 from a clean
  clone, offline, no credentials. Report evidence per criterion. **Do not start H without explicit
  approval.**
- **CP6 (after wave 16): report** phase-1 completion and the two-user security walkthrough.

Record every gate outcome in `docs/backlog-status.md` with the commits and commands used.

## 8. Hot files (never two workers concurrently)

`backend/pyproject.toml`, `backend/uv.lock`, `frontend/package.json`, `frontend/package-lock.json`,
`.github/workflows/ci.yml`, `backend/tests/conftest.py`, `backend/roleward/dev/cli.py`, `README.md`,
`tasks/*`. Each is owned by the task card that lists it; a worker that needs one outside its list must
ask. Sequence such tasks; never parallelize two owners of the same hot file.

When you write a spec, add only the hot files that task legitimately needs: C1 and G1 own the
`.github/workflows/ci.yml` line for the command they introduce (Alembic check, Playwright); H1 owns
`backend/pyproject.toml` and `backend/uv.lock` for `argon2-cffi`. No other task may touch them.

## 9. Stop and escalate (do not guess)

- A spec ambiguity, a decision not covered by D-01…D-10, or a contradiction between plan and specs.
- Any task that requires a live model/search call, real personal data, or a secret.
- The same task failing verification twice after a fix attempt.
- A worker editing outside its allowlist, or a third worker becoming alive.
- Orca refusing the model, agent, worktree or environment settings.
- A gate requiring human sign-off (CP1, CP5).

Escalate to the human with: what you tried, exact command output, the options, and your recommendation.

## 10. Reporting

After each wave, one short message: task, outcome, commit, evidence, next wave.
At each gate, a table: criterion → evidence → pass/fail.
At the end of I0: files changed, commands run, actual hours vs plan, deviations, open limitations,
and confirmation that nothing outside I0 scope was built.

Do not claim a test passed unless you ran it in the integration worktree. Do not mark a task complete
without merged, passing acceptance evidence.

## 11. First actions

1. Load the Orca guide and confirm the runtime.
2. Run the preflight checks and commit, then create the Run.
3. Write the spec for **A1** and start it in `oystercatcher` alone.
4. End your turn. On wake: integrate A1 into `milestone-I0`, sync both lanes, then start **A2
   (`oystercatcher`) and A3 (`terrapin`) in parallel**; continue the wave table and stop for CP1 after
   A4 merges.

Begin now.
