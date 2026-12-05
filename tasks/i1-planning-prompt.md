# Planning prompt — replace the plan, task list and orchestrator brief with the I1 milestone

Copy everything below into a **new planning session** at the repository root. It is a planning task
only: produce documents, write no product code.

---

You are the planning agent for Roleward milestone **I1** ("Ingestion, extraction and gap analysis"). The
repository is `C:/Python Projects/roleward`, branch **`milestone-I1`**. Milestone I0 and the whole of
delivery phase 1's S1 work are complete, merged and approved.

**Load and follow the `planning-and-task-breakdown` skill** for the whole task. Where this prompt and the
skill differ, follow this prompt for content and the skill for method.

## Your deliverable

Replace these three files in place, on `milestone-I1`:

1. `tasks/plan.md` — the I1 implementation plan.
2. `tasks/todo.md` — the I1 task list with dependencies, estimates, verification commands and checkpoints.
3. `tasks/orchestrator-prompt.md` — the operating brief for the agent that will **orchestrate** I1 (not
   implement it). It must target the new plan: its lanes, waves, gates, dispatch procedure, stop
   conditions and reporting.

The owner has **explicitly authorised replacing all three**. The I0 versions are preserved on branch
`milestone-I0` and in git history; do not copy them forward, do not append to them, and do not try to
merge the two plans. State at the top of each new file that it replaces the I0 document for milestone I1
and that I0 is closed.

## Read before planning

- `AGENTS.md` — repository rules, coding style, commit-message convention (no milestone or task IDs in
  subjects), the engine/adapters/API boundaries, the zero-real-data rule.
- `README.md`, `KICKOFF.md` — the product framing and the original planning brief.
- The six specifications in `docs/`: PRD, Intelligence Design (IDD), Intelligence Engine Spec, LKRES,
  Technical Design, Delivery Backlog. **The specs govern.** The backlog governs sequencing and estimates.
- `docs/backlog-status.md` — what I0 actually delivered, the 14 exit criteria, findings F-01…F-18, the
  CP6 state, and the recorded follow-ups.
- `docs/decisions/` — ADR-001…ADR-007 (all accepted except where noted) and `index.md`.
- `tasks/handoff-prompt.md` — how the previous orchestrator actually ran Orca: lanes, dispatch commands,
  the commit convention, and the operating lessons (renamed branches, trust prompts, crash recovery,
  post-merge verification, no amends while lanes are synced). Reuse that knowledge; it is hard-won.
- The I0 `tasks/plan.md` (on branch `milestone-I0`) as the **quality and format precedent**: task cards
  with Deliverable / Acceptance / Verification / Dependencies / Files, explicit decisions, exit criteria,
  checkpoints, risks, traceability table.
- The delivered code, so the plan is grounded in what exists: `backend/roleward/` (engine contracts,
  ports, runtime facade, adapters, API, dev CLI), `backend/migrations/`, `backend/tests/`,
  `frontend/src/`, `evaluations/`.

Do not read `reference/` for runtime requirements; it is a design reference, not a dependency.

## Scope to determine, not invent

I1 per the Delivery Backlog is ingestion, extraction and gap analysis — the first half of the slice that
`tasks/plan.md` §20 (on `milestone-I0`) sketches: job and candidate ingestion with immutable snapshots
and exact spans, requirement and candidate-profile extraction with uncertainty, the canonical skill seed
with a resolver, gap classification and correction versions, plus the S2 web steps that make that slice
usable (paste/upload, review screens, corrections).

Derive the exact task set from the backlog IDs (I1-01…I1-05 and the S2 items the backlog ties to them),
the PRD stories they serve, and the Engine Spec's contracts for those operations. Where the backlog and
the specs disagree, follow the plan's §18 precedent: record the conflict, propose a resolution, and mark
it for the owner — do not silently pick one.

**Do not plan:** the learning-plan generator (I2), source-library retrieval and tutor (L1–L3, I3/R2),
assessment and evidence promotion (I4), export and deletion (S6/I4), live provider work beyond a bounded,
explicitly opt-in smoke test, or any Phase 2 scope. State them as out of scope with the backlog IDs that
own them.

## What each document must contain

### `tasks/plan.md`

Follow the skill's plan template, enriched with the I0 plan's proven sections. At minimum:

- **Status header**: proposed for review, date, branch, the spec sources, and a note that this replaces
  the I0 plan.
- **What this plan commits to** — numbered, concrete, and limited to I1.
- **Plan-review summary** — tasks, effort, checkpoints, dependencies on I0 assets, decisions confirmed,
  conflicts found.
- **Exit criteria** for I1 as a testable table (criterion → evidence → how it is run offline). Each must
  be runnable from a clean clone with no network provider calls and no credentials. Include at least:
  snapshot immutability and span exactness; extraction rejects unknown fields and repairs once;
  unresolved/ambiguous entities are deferred rather than merged; gap records distinguish documented,
  inferred, self-reported and unknown; corrections create new versions without rewriting history;
  two-actor isolation holds for job/CV content; no real personal data is required to run the suite.
- **Architecture and boundaries** — what each new module is allowed to import, how the new operations
  register in the facade, which migrations are added, what stays behind a port so a provider can be
  swapped.
- **Decisions** — restate the binding decisions that carry over (D-01…D-10 and ADR-001…007) and list the
  **new decisions I1 forces**, each with options, a recommendation and a rationale. At minimum:
  - **F-03**: D-04's instance grammar has no `claim:` prefix, so `CLAIMS_COMPETENCY`, `ABOUT_SKILL`,
    `SUPPORTS` and `CONTRADICTS` cannot be represented. The I1 resolver and gap mapping will hit this.
    Present the options (add the prefix as a contract-version event and amend ADR-004; model a claim as a
    child of the profile version; defer), recommend one, and mark it an owner decision.
  - Upload and ingestion: what is accepted at I1 (plain text and paste first; PDF only if the backlog's
    S2 item requires it), where parsing happens, size and type limits, and the no-real-data rule.
  - Extraction contract versioning: prompt, output schema and policy version identifiers, and how a
    prompt change is recorded.
  - Entity resolution: how ambiguity is represented and deferred, and why the resolver must never
    auto-merge (T06).
  - What stays lexical/fixture-only, and what the first live-provider spike would need before it is
    allowed.
- **Task breakdown** — task cards in the I0 format: **Deliverable**, **Acceptance** (testable bullets),
  **Verification** (exact commands), **Dependencies**, **Files** (an explicit allowlist, with hot files
  named), estimate, and size. Every task must be S or M by the skill's sizing (≤5 files); split anything
  larger. Group them in phases with a checkpoint after each phase.
- **Checkpoints** — each with the exact evidence a reviewer would ask for; mark which are internal and
  which need the owner.
- **Effort table** against the backlog estimates, with variance explained.
- **Traceability table** — requirement/story/test ID → the tasks that satisfy it.
- **Risks** and **explicitly out of scope**.
- **Open questions for the owner** — the F-03 decision, the upload scope, anything the specs leave
  silent.

### `tasks/todo.md`

One entry per task, in dependency order, in the same shape as the I0 list: checkbox, ID, title,
estimate, dependencies, one-line deliverable, and the verification command. Add the phase checkpoints.
Keep it scannable — it is the orchestrator's working checklist, not a second plan.

### `tasks/orchestrator-prompt.md`

A self-contained operating brief for the agent that runs I1 through Orca. It must contain:

- The role: plan, dispatch, verify, merge, report; never implement; never change scope.
- The non-negotiable constraints: Orca only; **at most 3 workers alive, one per worktree**; the exact
  worker launch line (`--agent pi --model opencode-go/deepseek-v4.1-flash --effort max`); the three
  existing lane worktrees and their paths; offline, fixture-first, no real personal data, no secrets; the
  owner alone approves scope changes and every hard gate; the sole-writer files.
- The lane discipline actually learned: pass `--worktree "path:<absolute>"` because Orca renames both the
  worktree display name and its branch per dispatch; re-read `orca worktree ps --json` before every merge;
  fast-forward a lane immediately before dispatching into it and never while a worker is active there;
  trust prompts are person-only; a crashed worker's uncommitted files are handed forward with a
  "Recovery context" spec section, never reset.
- A wave schedule across the lanes with the real dependencies, the hot files that force sequencing
  (`backend/pyproject.toml`, `uv.lock`, `package.json`, `package-lock.json`, `conftest.py`,
  `dev/cli.py`, `ci.yml`, `AGENTS.md`, `tasks/*`), and a gate after each wave.
- The dispatch procedure: write a self-contained spec to `.orca/specs/<task>.md` from the plan's task card
  verbatim (deliverable, acceptance, verification), create the task with its dependencies, start the
  worker, and end the turn.
- The integration procedure: read the report, merge with `--no-ff` and a subject describing what was
  integrated, **re-run the task's acceptance in the integration worktree**, fix forward with a targeted
  follow-up rather than reverting, and update the task list, backlog status and decision records.
- The stop-and-escalate list: spec ambiguity, a decision outside the recorded set, a live-call or
  real-data requirement, the same task failing twice, a worker editing outside its allowlist, Orca
  refusing the model or worktree, and any gate needing the owner.
- The reporting format: per wave (task, outcome, commit, evidence, next), per gate (criterion → evidence →
  pass/fail), and an end-of-milestone report with files, commands, actual hours versus estimate,
  deviations and limitations.
- The commit convention from `AGENTS.md` — imperative subject describing the change, no milestone or task
  IDs, merge subjects describing what was integrated, never rewrite published history.

## Verification of your own work

Before you finish, check the plan against the skill's verification list and these additions, and report
each as pass/fail:

- [ ] Every task has testable acceptance criteria and an exact verification command.
- [ ] Every task touches at most about five files, and its file allowlist is explicit.
- [ ] The dependency graph is acyclic and every dependency is satisfied by an earlier task or by I0.
- [ ] Every hot file has exactly one owning task per wave, and no wave has two writers for it.
- [ ] Every I1 exit criterion is runnable offline from a clean clone, with no credentials and no provider
      call.
- [ ] Each new decision is presented with options, a recommendation and its consequences.
- [ ] F-03 is surfaced as an owner decision; nothing in the plan silently works around it.
- [ ] No task requires real CVs, real job adverts, personal data, a secret or a paid API.
- [ ] The traceability table covers every backlog ID in scope, and every out-of-scope ID is named.
- [ ] `tasks/todo.md` and `tasks/plan.md` agree on IDs, order, dependencies and estimates.
- [ ] The orchestrator brief can be followed by an agent that has read only it plus `AGENTS.md`.
- [ ] The I0 documents are replaced, not merged, and each new file says so.

Then commit the three files with a subject like `Plan milestone I1: ingestion, extraction and gap
analysis` and report to the owner: what you planned, the tasks and estimates, the decisions you need
answered (F-03 first), and anything the specs left ambiguous.

## Hard rules

- **Planning only.** Do not modify product code, tests, migrations, contracts, CI or `docs/`.
- The only files you write are `tasks/plan.md`, `tasks/todo.md` and `tasks/orchestrator-prompt.md`.
- Do not invent requirement IDs, stories or backlog items. If a need has no ID, say so and ask.
- Do not weaken a binding decision to make a plan fit. If a decision blocks a task, record it.
