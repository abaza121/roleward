# Roleward I5 implementation plan — goal layer, E0 evidence and beta readiness

**Status:** proposed for immediate dispatch under the owner's instruction of 2026-12-06. The owner
authorised a continuous overnight run on five lanes and asked that the plan include both the M5 beta
work and the goal-first spec change. This file replaces the combined I2–I4 plan, which is archived as
[tasks/plan-i2-i4.md](plan-i2-i4.md) with its card ledger in
[tasks/todo-i2-i4.md](todo-i2-i4.md).

**Naming:** the branch and cards are **I5**; the spec amendment calls the same scope **M5**. Card
IDs use dots (`I5.01`); the Engine Spec's hyphenated `I5-01`…`I5-05` are E1/E2 backlog rows and are
not this milestone.

**Source specs:** [MVP PRD](../docs/job-readiness-platform-mvp-prd.md) (US-24–US-29),
[Intelligence Design](../docs/job-readiness-platform-intelligence-design.md) (§3.2, §5.4, §7.1–§7.2),
[Engine Spec](../docs/job-readiness-platform-intelligence-engine-spec.md) (I6/L6, T31–T36),
[LKRES](../docs/job-readiness-platform-learning-knowledge-research-spec.md) (LK-15, L6-01),
[Technical Design](../docs/roleward-technical-design.md) (§6–§7) and the
[Delivery Backlog](../docs/job-readiness-platform-delivery-backlog.md) §10.

## 1. What this plan commits to

1. **One goal-first vertical loop.** A learner records a role, project or new-stack goal and a
   self-reported skill profile; the app derives an editable gap and a deterministic prerequisite
   path from the reviewed skill graph; a timed plan is generated from that path; every step reports
   its own state; a changed goal or availability shows a preview and needs approval; the learner can
   return, correct and delete.
2. **Truthful self-report.** A self-reported level is stored, labelled and used for priority and a
   `validate` step only. It never satisfies a prerequisite, never removes a step and never appears as
   evidence or a projected skill state. This is the I5 non-negotiable.
3. **The graph becomes real data.** The seed currently has 45 skills and no edges. I5 authors,
   validates and conditionally accepts the prerequisite/specialisation edges and the role, project
   and new-stack goal templates over the three seeded domains. The gap and path answer
   `not_covered` until that content is accepted.
4. **E0 evidence.** The corpus reaches LKRES §10 (12 packs, 24 questions, three families), the
   grounding benchmark reports recall@5, citation support, extraction and assessment metrics with
   denominators, and one bounded live smoke records provider, sources, rights and cost. Reviewed and
   pending labels are reported separately.
5. **P0 gaps and beta readiness.** The progress read (US-14), journey/source deletion UI (US-17),
   operational URL acquisition, a fail-closed document scanner, search rights/registry completion,
   retention jobs, a backup/restore drill, deployed-QA suites and a beta runbook land with evidence.
   Cloud hosting, provider purge and real data remain owner-gated.
6. **One onboarding rail and one public entry.** A five-step rail with no Save control, an
   owner-scoped profile, a device-local step state, and a public landing page with the workspace
   behind `/app`.
7. **No unplanned blockers.** Every owner decision needed to run is recorded in §6 as a
   pre-authorisation. Cards that would need a new decision are `parked: owner` and are never
   dispatched. Each lane has a ready queue, and a blocked card never idles a worker.
8. **One notebook experience.** The notebook is the learner's workspace: a persistent tutor chat,
   a collapsible lesson card, a Sources/Your notes rail and a docked composer. Lessons show no
   inline references; the validated sources stay one click away in the rail and inspector. Notes
   are private and never evidence. After journey setup, one explicit `Start learning` action
   creates a starter plan and opens the first lesson.

## 2. Scope

| Workstream | In I5 | Backlog / spec |
|---|---|---|
| Skill profile and goal | Owner-scoped versioned profile; role/project/new-stack goal; target basis | I6-01, US-24, ADR-014/015 |
| Goal gap and target edits | Graph-derived gap; add/remove canonical targets; removed employer target stays uncovered | I6-02, US-26 |
| Learning path and progress | Deterministic path; step states; next step; change preview/approval | I6-03/I6-04, US-27/US-28 |
| Graph content | Reviewed edges and goal templates | L6-01 |
| Onboarding and landing | Five-step rail; public `/`; workspace `/app` | S7-01/S7-02, US-25/US-29, ADR-015/016 |
| Notebook experience | Chat-first layout, collapsible lesson card, Sources/Your notes rail, docked composer, source drawers | US-11/US-19/US-20, LKRES §8 |
| Notebook notes | Small private notes API and panel; never evidence | LKRES §8 |
| One-click start | Starter plan and first lesson after journey setup | US-09 |
| E0 evidence | Full corpus, benchmark, live smoke, release report | L5-01, I5-05/E0, P.01/P.02 |
| P0 gaps | Progress read, journey/source deletion UI, URL transport, scanner, search rights | S5-03, S6-03, S2-01/S2-02, L1-01/L1-02 |
| Beta operations | Retention, backup/restore, deployed-QA suite, runbook, local production shape | S6-03 remainder, S6-04, S6-05, S6-07 |
| Current-milestone tail | P1 P.04–P.07 is delivered ahead of I5 by owner direction; I5 reuses the diff/approval and diagnostic. Absorb P.01/P.02/P.03 if still open | I2–I4 wave 6/7 |

**Not in I5:** E1 graph A/B, E2 semantic/temporal memory and L5-02 vector comparison; cloud
deployment, TLS, Postgres/multi-worker, provider-side purge, backup expiry and real personal data;
P2 stories US-19–US-23; multiple concurrent goals; cross-device onboarding drafts.

## 3. Entry conditions and the I2–I4 tail

| Condition | Why | If not met |
|---|---|---|
| The owner's I5 dispatch instruction is recorded | The owner asked to run through the night | X5.01 records it before dispatch |
| `milestone-i5` exists from the I2–I4 tip | Every lane must share one base | X5.02 creates it; no I5 card starts before X5.02 |
| The five worktrees are clean or backed up | Four are on stale I1 branches and lane E is new or idle | X5.02 creates a backup ref, resets the four and resolves lane E; never destroys uncommitted work |
| The integration worktree has no active uncommitted card | A concurrent I2–I4 worker may still be writing | X5.01 commits only its own docs paths, never `git add -A`; X5.02 branches from the last commit and the I2–I4 tip is merged forward once the worker commits. Do not reset or commit another worker's files |
| CP13 is recorded, or the owner's I5 authorisation is recorded with CP13 as a morning gate | The I2–I4 exit is an owner gate, not a code gate | X5.01 records the authorisation and lists CP13 as `pending owner`; no card waits on it |
| Backend, frontend, schema, migration and OpenAPI gates are green | A red baseline makes every lane's evidence ambiguous | X5.02 fixes forward before dispatch |
| No real personal data anywhere | D-3…D-7 remain open | Synthetic fixtures only; stop if real data appears |
| The `.env` live key is present but never logged | Live cards are opt-in | Live cards are opt-in and bounded; a missing key parks only that card |

**The current-milestone tail.** `tasks/todo.md` still lists G.06, CP13, P.04–P.07 and P.01–P.03.
X5.01 verifies which are merged. The rules:

- G.06/CP13 are recorded by the orchestrator or the owner; CP13 may stay `pending owner` while I5 runs.
- P.04–P.07 are being delivered **ahead of I5** by owner direction (the CP13 dependency is waived for
  this run and recorded in X5.01). I5 consumes their mechanisms rather than re-planning them:
  `I5.06`/`W5.08` reuse the P.04/P.07 diff vocabulary and review component for the goal path, and
  `I5.07`/`W5.07` use the P.06 targeted diagnostic as the implementation of a `validate` step. If any
  P1 card is still open at I5 dispatch, the I5 card builds the same shape and records the reuse so
  P.04–P.07 can adopt it; there is never a second diff or diagnostic implementation.
- P.01/P.02/P.03 are absorbed if still open: L5.04 owns the corpus, L5.05 the `gameplay-01` run and
  W5.11 the mobile polish. The orchestrator closes the P cards by reference, not by duplicate work.


### Blocker audit (2026-12-06)

Every item below was checked against the running repository and `.orca/state.json`. Each is resolved
by a rule, a pre-authorisation or a parked card; none needs the owner during the night.

| Item | Finding | Resolution |
|---|---|---|
| **Fifth-lane name** | `.orca/state.json` already records an owner-authorised fifth lane **E** at worktree `sandworm` (2026-12-06). The owner's latest instruction names the lane `sandstorm`, and the owner may be using `sandworm` for P1 work right now. | X5.02 uses `sandstorm` if it exists. If it does not, it uses `sandworm` **only when that worktree is clean and idle**; if `sandworm` has uncommitted or owner-held work, it creates `sandstorm` fresh from the I5 base and leaves `sandworm` untouched. Five active I5 lanes; no sixth worker. |
| **Worker cap** | The I2–I4 state records `workerCap: 4`; the owner has now asked for five lanes. | X5.02 records the I5 run's `workerCap: 5` and the owner's instruction. No sixth worker. Orca's run object is a namespace; the cap is orchestrator state, not a CLI limit. |
| **One branch per worktree** | Git refuses to check out `milestone-i5` in five worktrees at once. | `milestone-i5` is the integration branch in the integration checkout (the main checkout or `i5-integration`). X5.02 creates/resets one lane branch per worktree (`i5-a`…`i5-e`) from `milestone-i5`; acceptance compares each lane to `milestone-i5` but never checks the same branch out twice. The orchestrator merges lane branches into `milestone-i5`. |
| **Integration checkout contention** | The main checkout is on `milestone-i2-i4` and may hold the owner's P1 work. | X5.02 uses the main checkout for `milestone-i5` only if it is clean and the P1 work has merged; otherwise it creates a dedicated `i5-integration` worktree and leaves the main checkout to the owner. The integration checkout is the orchestrator's, not a sixth worker. |
| **CP13 / CP14 / CP15** | The owner is off; the gates cannot be signed overnight. | They are morning reviews, not dispatch blockers. The run lands code and evidence; X5.01 records CP13 as `pending owner`, and G5.05/CP14/CP15 stay pending. No card waits. |
| **Seed acceptance** | The owner cannot review the authored graph/templates before CP14. | D-30's conditional acceptance applies only if the structural gate passes. If the orchestrator does not accept it, the content lands as `pending_review` and the gap/path answer `not_covered`; the engine, API and UI still land and are tested against a test-accepted fixture. |
| **Landing reference** | The visual reference is missing. | W5.02 builds the content-first page from US-29 with no invented brand assets; the visual/copy review is a CP14 residual. |
| **Live and network** | The provider or free search hosts may be unavailable overnight. | B5.12 is the only live card; a timeout, 429, key or ledger refusal records a partial and the lane continues. Every other card is offline. |
| **Root `.env` is ignored from `backend/`** | `DEFAULT_ENV_FILE` is `.env` relative to the working directory; the repo-root `.env` is not read by the documented `cd backend && uv run python -m roleward.api` start. The Brave key and `live/brave` values are present but the app reads fixture/free/empty. | X5.07 resolves the repo-root `.env` (or documents and tests `uv run --env-file ../.env`) and proves the key is read without echoing it; B5.07 accepts the `BRAVE_API_KEY` alias; B5.12 asserts `provider_family=brave`. The offline suite stays fixture. |
| **No notebook notes API** | `NotebookNote` and the `note` record type exist, but there is no `save_note`/`list_notes` route, so the reference's "Your notes" panel cannot be built honestly. | I5.14 adds the private, versioned notes operations and routes; W5.13 adds the panel; the notes are never evidence. |
| **Planner/lesson assets are backend-01-only** | `planner/v1` has one `response-backend-01.json`; a project/new-stack starter plan and the three-goal golden cannot run without new exact-key assets. | L5.06 authors the planner/lesson/assessor assets for the CUDA/game role, project, new-stack and gameplay goals; I5.12 and W5.14 depend on it. The backend role goal can start first on the existing asset. |
| **Lesson references** | The current lesson body has inline citation markers and a citation list; removing them from the lesson card must not remove the validated sources. | The layout hides inline lesson references; the right-rail Sources and the source inspector keep every validated passage one click away. The tutor's claim citations remain. No grounding rule changes. |
| **Reference nav is not a route rewrite** | The reference's five-item left nav drops Assessment/Progress/Readiness/Export. | W5.12 treats the reference as a layout guide, keeps every existing route reachable (group/rename as needed), and deletes no destination. |
| **No skill or goal-template read route** | The UI cannot select canonical skills or a project/new-stack template; no existing route lists the reviewed catalog. | X5.03 adds `SkillCatalog`/`GoalTemplateCatalog`; X5.05 and **I5.13** add `list_skill_catalog` and `list_goal_templates` (`GET /api/v1/skills`, `GET /api/v1/goal-templates`); X5.06 publishes the client reads. W5.03–W5.06 consume them. |
| **CV and job-url before the journey exists** | The intake routes are journey-scoped; the rail's steps 2–3 run before the journey is created at step 5, so a CV or advert cannot be uploaded there without an orphan path. | The rail captures only goal type/title/outcome and the skill profile; a role goal's advert and CV are added on the goal page immediately after step 5, using the existing intake routes. W5.03/W5.05 state this; no new upload endpoint and no draft table. |
| **Concurrent I2–I4 work** | The integration tree has uncommitted backend paths from an active worker. | X5.01 commits only its own docs paths and never `git add -A`; X5.02 branches from the last commit and merges the I2–I4 tip forward once the worker commits. The baseline gate decides whether the missing paths are required; they are not silently copied. |
| **Windows / Orca environment** | The workers need stable encoding and the run binding in every shell invocation. | X5.02 sets `PYTHONIOENCODING=utf-8` for Python commands, installs dependencies in each worktree and records the Orca run id and the binding requirement in the handoff. |

**Pre-plan path note.** A `PathStep` exists before a plan: it carries the skill, kind and prerequisite
keys, while `objective_ids`, `activity_id` and `minutes` are optional and are filled when a plan is
approved. The path derivation is therefore valid with no objectives yet; the progress fold treats a
step without a plan as `not_started`/`blocked`, never as done.

## 4. Exit criteria

Run from a clean checkout of `milestone-i5` with the pinned toolchain and Chromium. Fixture mode is
the default; live work is opt-in and bounded.

| # | Criterion | Evidence command |
|---|---|---|
| 1 | The profile is owner-scoped and the goal journey-scoped; both are durable and versioned, and a project or new-stack goal needs no advert | `uv run pytest tests/invariants/test_i5_profile_goal.py -q` |
| 2 | Self-report never satisfies a prerequisite or a state; a self-reported skill gets a `validate` step | `uv run pytest tests/invariants/test_i5_self_report.py -q` |
| 3 | A goal gap lists missing skills with basis, counts evidence only at depth/scope, and survives add/remove revisions | `uv run pytest tests/invariants/test_i5_gap.py -q` |
| 4 | A learning path is deterministic, acyclic, pinned and identical on rebuild; an out-of-catalogue target is `not_covered` | `uv run pytest tests/invariants/test_i5_path.py -q` |
| 5 | A path change is previewed and approved; declining leaves path/plan/evidence unchanged | `uv run pytest tests/invariants/test_i5_path_change.py -q` |
| 6 | Step state and skill state are separate; a done assisted step never demonstrates, and the US-14 metrics (learning time, tasks completed, evidence) stay separate | `uv run pytest tests/invariants/test_i5_progress.py tests/invariants/test_i5_progress_read.py -q` |
| 7 | The onboarding rail and landing page are keyboard operable, axe 0, 375 px and secret-free | `npm run test:e2e -- tests/e2e/i5-journey.spec.ts && npm run build` |
| 8 | Role, project and new-stack golden journeys reach plan, lesson, attempt, progress and export, and restart identically | `uv run pytest tests/invariants/test_i5_golden.py -q` |
| 9 | A second actor is denied identically at every new boundary, including the owner-scoped profile | `uv run pytest tests/invariants/test_i5_isolation.py tests/security -q` |
| 10 | Journey deletion leaves the owner profile; account deletion removes it; no path/progress row survives a journey delete | `uv run pytest tests/invariants/test_i5_deletion.py tests/invariants/test_i4_account_deletion.py -q` |
| 11 | Contracts, migration, OpenAPI and the generated client are reproducible; v1–v3 bytes unchanged | `uv run pytest tests/persistence/test_migrations.py -q && uv run python -m roleward.dev check-migrations && uv run python -m roleward.dev export-schemas --check && uv run python -m roleward.dev export-openapi --check` then `npm run gen:api && git diff --exit-code -- src/api/generated.d.ts` |
| 12 | The full suite, ruff, mypy and Pyright are green | `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy roleward`, `npx --no-install pyright` |
| 13 | Retention, backup/restore and the local production shape are proved without real data | `uv run pytest tests/invariants/test_i5_retention.py tests/invariants/test_i5_backup.py -q` |
| 14 | The grounding benchmark reports reviewed and pending labels with denominators, and the live smoke is bounded and recorded | `uv run python -m roleward.dev.benchmark --report docs/evidence/i5/cp14/grounding.json` then opt-in `uv run pytest -m live tests/live/test_i5_grounding.py -q` |
| 15 | The beta operations pack exists and names every open limitation | `docs/evidence/i5/cp15/README.md` |
| 16 | The notebook is chat-first: the tutor is the main column, the lesson is a collapsible card, Sources/Your notes are the rail, and the composer is docked; lesson inline references are hidden while every validated source is one click away | `npm run test -- --run src/features/notebook && npm run test:e2e -- tests/e2e/i5-journey.spec.ts` plus one axe pass |
| 17 | Notes are private, versioned and never evidence; the panel creates and edits with the expected version | `uv run pytest tests/api/test_i5_notes.py tests/invariants/test_i5_notes.py -q` and `npm run test -- --run src/features/notebook/NotesPanel.test.tsx` |
| 18 | One `Start learning` action generates and approves a starter plan for a role goal and opens the first lesson; a failure shows the plan page and writes nothing; project/new-stack wait for L5.06 | `npm run test -- --run src/features/journey/StartLearning.test.tsx` and `uv run pytest tests/invariants/test_i5_golden.py -q` |

## 5. Architecture and boundaries

| Layer | Responsibility |
|---|---|
| `engine/contracts` | `SkillProfileVersion`, `Goal`/`GoalTarget`, `SkillPathVersion`/`PathStep`, `ProgressCheck`, `PathChangePreview`; strict Pydantic v2, no `Any`, no storage or HTTP imports. New files publish in a `schema/v4/` set; v1–v3 stay byte-identical. |
| `engine/runtime` | Pure profile validation, target derivation, gap composition, deterministic path (topological order), progress fold, change diff. No model writes state; no clock or randomness. |
| `engine/ports` and adapters | Add journey-scoped `goals` and owner-scoped `skill_profiles` versioned tables and adapters; reuse `projections` for `skill_path`, `path_progress` and `goal_gap`; add `delete_source` to the deletion port. No new identifier prefix and no new database engine. |
| Application composition | One registry entry per operation; handlers validate before commit; the existing `BEGIN IMMEDIATE` boundary; no write transaction across a model, search or HTTP call. |
| `api/routes` | New subsystem-named modules `profile`, `goal`, `routes/profile`, `routes/goal`; the source-delete route extends `routes/inputs`. Routes stay unmounted until W5.09a. |
| SQLite | One additive revision `0006_goal_layer`: `goals` (journey-scoped, `(journey_id, version)`) and `skill_profiles` (owner-scoped, `(owner_id, version)`) with embedded JSON payloads, `journeys.goal_version`/`journeys.skill_profile_version`, the index the query plan needs, and the receipt counts. Path, progress and gap live in `projections`. No new identifier prefix. |
| Web | New feature folders `landing`, `onboarding`, `goal`, `path`; existing shell, query client, safe Markdown and session guard. `/` becomes public; `/app/*` stays guarded. |
| Knowledge | A new reviewed `knowledge_graph.v1.json` and `goal_templates.v1.json` beside the frozen seed; the accepted seed bytes are not edited. |

**Boundary rule.** The engine remains free of FastAPI, Starlette, SQLite, HTTP clients and frontend
imports. Scope comes from the authenticated invocation, never from payload JSON. The model never
receives a write tool. A self-reported level is not an evidence record.

## 6. Decisions and owner pre-authorisations

The design decisions are [ADR-014](../docs/decisions/ADR-014-goal-first-profile-gap-and-path.md),
[ADR-015](../docs/decisions/ADR-015-onboarding-rail-and-skill-profile.md) and
[ADR-016](../docs/decisions/ADR-016-public-landing-page.md), all `proposed`, plus the following
milestone decisions.

| ID | Decision |
|---|---|
| D-26 | **Goal-first, self-report separate.** Goal is `role`/`project`/`new_stack`; profile skills carry a closed self-reported level; self-report is never evidence. |
| D-27 | **Targets are goal data, not a new edge.** A goal target is stored on the versioned goal with a basis; only `job_requirement` is an employer requirement. |
| D-28 | **Deterministic path over typed relations.** Topological order over `HAS_PREREQUISITE`; no model in the ordering; no graph database. |
| D-29 | **Step state is not skill state.** `done` is per step kind; the skill projection is unchanged by a step. |
| D-30 | **Conditional seed acceptance.** The authored graph/templates may be marked `accepted` only if the structural gate passes; the owner reviews at CP14 and may revoke. |
| D-31 | **Rail without a draft table.** Five steps, device-local state, profile committed at step 3, journey created at step 5. |
| D-32 | **Public landing, guarded workspace.** `/` is public; `/app/*` is guarded. Content-first fallback is authorised. |
| D-33 | **Additive publication.** New contracts publish in `schema/v4/`; migration `0006` is additive; no v1–v3 byte changes. |
| D-34 | **Local production shape only.** Dockerfile/compose, migration step and health check; no cloud hosting decision. |
| D-35 | **Retention and backup are code; purge is owner-gated.** 90/30/14-day purge jobs and a restore drill land; provider purge and backup expiry remain open. |
| D-36 | **Benchmark honesty.** Reviewed and pending labels are reported separately with denominators, failures and cost; no unrun metric is claimed. |
| D-37 | **Live work is opt-in and bounded.** The $30 ledger applies; a failed live call records a partial and never blocks a lane. |
| D-38 | **Absorb, don't duplicate, the tail.** L5.04/L5.05/W5.11 close P.01/P.02/P.03 if still open. P.04–P.07 land ahead of I5; I5 reuses their diff/approval and targeted-diagnostic mechanisms. |
| D-40 | **One diff, one diagnostic.** `PathChangePreview` and the P.04 plan revision share added/removed/reordered/minutes vocabulary; a `validate` step is satisfied by the P.06 diagnostic or the existing unassisted assessment, never a third flow. |
| D-41 | **Chat-first notebook.** The tutor is the main column, not a tab; the lesson is a context line plus a collapsible card; Sources and Your notes are the right rail; the source inspector, upload, research and plan-activity selector are drawers. Lesson inline references are hidden; validated sources remain in the rail. |
| D-42 | **Private notes, never evidence.** A small `save_note`/`list_notes` API stores `NotebookNote` records under the journey scope, bounded and versioned. The UI labels notes as private preparation, never assessment evidence. |
| D-43 | **One-click starter plan.** `Start learning` is the explicit approval of a starter plan; it generates and approves in one action, then opens the notebook. The full plan page remains for review. The backend role goal works first on the existing planner asset; the CUDA/game role, project and new-stack wait for L5.06. |
| D-44 | **Reference as guide.** The reference supplies the three-column notebook target; the shell nav (left rail or grouped top nav) is chosen by the layout pass against the existing routes. No route is deleted, secondary destinations stay reachable and the existing tokens/components are reused. Visual styling is the next phase. |
| D-39 | **Blocker policy.** §9 governs: pre-authorised mechanical consequences, ready queues, and `parked: owner` cards are never dispatched. |

**Owner pre-authorisations for this run.** These remove the mid-run decisions that would otherwise
block a lane:

1. **Contracts and schema.** Publish `SkillProfileVersion`, `Goal`, `SkillPathVersion`, `PathStep`,
   `ProgressCheck` and `PathChangePreview` in a new `schema/v4/` set; update the manifest and the v4
   inventory test.
2. **Storage.** Add migration `0006_goal_layer` with `goals` (journey-scoped, keyed by
   `(journey_id, version)`) and `skill_profiles` (owner-scoped, keyed by `(owner_id, version)`), the
   two journey pointers, the projection kinds and any index the query plan needs. No new identifier
   prefix and no `RecordType` member; update the migration manifest hash.
3. **Operations and transport.** Register the ten goal operations and the two catalogue reads;
   `delete_source` is registered by B5.04. Add the profile/goal/source-delete routes unmounted, and mount them once in W5.09a with
   regenerated `openapi.json` and `generated.d.ts`; W5.09b wires the web routes. Only W5.09a edits
   `api/app.py`, `routes/__init__.py`, `openapi.json` or the generated client.
4. **Boundary-change tests.** The standing rule applies: a card that moves a boundary may update only
   the direct assertions of the old boundary (route lists, schema inventories, OpenAPI operations,
   route tables). No other line changes.
5. **Seed content.** L5.01/L5.02 may set `review_status: accepted` **only if** every target resolves
   to one of the 45 entries, every edge/template has provenance, no cycle or dangling endpoint
   exists, the hashes are pinned, and the orchestrator reviews the diff. The owner reviews the diff
   at CP14 and may revoke; until then the product treats the content as accepted for the run. This is
   a conditional approval, not a silent review bypass.
6. **Landing page.** W5.02 may build the content-first page from US-29 without the visual reference.
   No invented brand assets, testimonials, metrics or provider logos. The visual comparison is a CP14
   residual.
7. **Deployment scope.** B5.08 may add a local Dockerfile/compose and migration/health checks; no
   hosting, TLS, domain, Postgres or worker decision is made. Those are CP15 owner-gated.
8. **Live calls.** B5.12 is the only live card; it is opt-in, bounded, records a partial on failure
   and never blocks a lane. No key, prompt or response text enters a log or artefact.
9. **No real data.** Every fixture, screenshot and report is synthetic.
10. **Tail absorption.** If P.01/P.02/P.03 are still open, L5.04/L5.05/W5.11 own the work and the
    orchestrator closes the P cards by reference.

## 7. Contract and storage freeze

### 7.1 New public contract models

| Module | Models (key fields) |
|---|---|
| `engine/contracts/skill_profile.py` | `SkillProfileVersion` (version, skills, experience refs, corrections, updated_at; owner comes from `Scope`, never the payload), `ProfileSkill` (skill_id, `SelfReportedLevel`, experience_ids, note), `SelfReportedLevel` = `never`/`basics`/`project_use`/`regular_use` |
| `engine/contracts/goal.py` | `GoalType` = `role`/`project`/`new_stack`; `Goal` (type, title, outcome, optional job snapshot, optional template ref, `graph_version`, optional `template_version`, targets, version; journey comes from `Scope`), `GoalTarget` (skill_id, `TargetBasis`, priority reusing `RequirementPriority`, depth reusing `ObjectiveDepth`, learner_action, optional source_ref and source_version); `TargetBasis` = `job_requirement`/`role_template`/`project_template`/`stack_template`/`learner_added` |
| `engine/contracts/path.py` | `StepKind` = `learn`/`practise`/`assess`/`validate`; `SkillPathVersion` (goal/graph/profile/policy versions, steps, hash); `PathStep` (step key, skill_id, kind, prerequisite step keys, optional objective_ids/activity_id/minutes — empty before a plan); `StepState` = `not_started`/`in_progress`/`done`/`skipped`/`blocked`; `ProgressCheck` (path/goal version, watermark, steps with state, next step, reason); `PathChangeRequest` (proposed goal/profile/availability change plus expected versions); `PathChangePreview` (added/removed/reordered, optional minutes delta, affected evidence/rubrics) |
| `engine/contracts/goal_gap.py` | `GoalGap` (goal/graph/profile/policy versions, watermark, coverage counts, items); `GoalGapItem` (skill_id, basis, state `evidenced`/`missing`/`unknown`/`self_reported`, evidence_ids, objective_ids, reason) |
| `engine/contracts/catalog.py` | `SkillCatalogEntry` (canonical skill/concept id, label, definition, domain, applicability, status) and `SkillCatalog` (document version, entries); `GoalTemplateTarget` (skill_id, priority, depth, rationale) and `GoalTemplate` (slug, type, title, summary, document_version, targets); `GoalTemplateCatalog` (document version, templates) |

Rules: no new canonical identifier prefix (D-16); goal and profile are versioned records, path and
progress are derived projections keyed by their pinned versions; the model never mints an identifier
or a target. `PathChangePreview` reuses the P.04 plan-revision diff vocabulary (added, removed,
reordered, minutes, affected evidence) and the P.07 review component; it is not a second diff shape.

### 7.2 Persistence

| Object | Reason |
|---|---|
| `goals` / `skill_profiles` | Two versioned tables keyed by `(journey_id, version)` and `(owner_id, version)`; goal targets and profile skills are embedded JSON. No new identifier prefix and no `RecordType` member. |
| `projections` (`skill_path`, `path_progress`, `goal_gap`) | Derived, rebuildable rows keyed by the pinned versions and the event watermark. |
| `journeys.goal_version`, `journeys.skill_profile_version` | Scoped read pointers; nullable because a journey starts before either exists. |
| `deletion_receipts` | Additive target counts for goal, profile, path and progress; no payload. |
| `skill_profiles` owner index | The primary key covers `(owner_id, version)`; add one index only if `EXPLAIN QUERY PLAN` shows the current-version lookup needs it. |

No tutor turn, observation or path step becomes a second table. The journal keeps the skip/reopen
events; a step state is a fold.

### 7.3 Operation catalogue

| Operation | Input | Validated output |
|---|---|---|
| `save_skill_profile` | owner, skills/levels, experience refs, expected version | new immutable profile version; no evidence |
| `get_skill_profile` | owner | the current profile version and its labels |
| `set_goal` | journey, type/title/outcome, optional snapshot/template, expected version | versioned goal and labelled targets |
| `get_goal` | journey | the current goal version |
| `edit_goal_targets` | journey, add/remove canonical skills, expected version | auditable target revision; requirement stays uncovered |
| `derive_goal_gap` | goal/graph/profile versions, evidence | evidenced/missing/unknown/self-reported at depth and scope |
| `derive_learning_path` | goal/gap, graph, profile, policy | deterministic path or `not_covered`/cycle refusal |
| `get_progress` | approved plan/path, watermark | step states, next step, reasons |
| `preview_path_change` | changed goal/profile/availability, expected versions | read-only diff |
| `apply_path_change` | preview, approval | new path/plan version; history preserved |
| `delete_source` | journey, source, expected version | source payload deleted, retrieval excluded, citations honestly unavailable |
| `list_skill_catalog` | authenticated owner | the reviewed shared skills and concepts with ids, labels, domains and status; no private data |
| `list_goal_templates` | authenticated owner | the reviewed role/project/new-stack templates with canonical targets and document version |
| `save_note` | journey, note text, optional lesson ref, expected version | one private `note:<uuid7>` record; never evidence |
| `list_notes` | journey | the journey's private notes, newest first, with versions |

No new `ErrorCode`; refusals use the closed set (`NOT_FOUND`, `STALE_VERSION`, `INVALID_DOCUMENT`,
`POLICY_REJECTED`, `BUDGET_EXCEEDED`, `PROVIDER_UNAVAILABLE`, `UNKNOWN_REFERENCE`).

### 7.4 Knowledge content

- `backend/roleward/engine/knowledge_graph.v1.json`: reviewed `HAS_PREREQUISITE` and
  `IS_SPECIALISATION_OF` edges over the 45 entries with basis, provenance and condition; acyclic and
  endpoint-valid under the existing validator.
- `backend/roleward/engine/goal_templates.v1.json`: role, project and new-stack templates across
  backend, CUDA/GPU and game engineering; each target is a canonical `skill:` id with priority, depth, rationale and provenance
  (a concept is a graph node, not a goal target: `GoalTarget` and `PathStep` are skill-only, and the
  loader refuses a concept target); no target outside the catalogue.
- Both load through the engine's read-only loader, are hashed in `evaluations/manifests/`, and pin a
  document version on the goal and the path. The frozen `knowledge_seed.v1.json` bytes do not change.

### 7.5 Serialization points

Only these cards edit the shared files:

| File | Owner card |
|---|---|
| `engine/contracts/schema_manifest.py`, `schema/v4/**` | X5.03 |
| `migrations/**`, `migrations/manifest.json`, `migrations/env.py` | X5.04 |
| `api/composition.py` (operations) | X5.05 |
| `api/settings.py`, `api/telemetry.py` | X5.07 (B5.07 depends on it) |
| `api/app.py`, `api/routes/__init__.py`, `openapi.json`, `frontend/src/api/generated.d.ts` | W5.09a |
| `frontend/src/app/routes.tsx`, shell navigation | W5.01 (public/guarded split) and W5.09b (new I5 entries) |
| `frontend/src/api/skillProfile.ts`, `goal.ts`, `path.ts`, `progress.ts` | X5.06 (W5.09b reconciles with generated types) |
| `frontend/src/features/notebook/**`, `components/Layout.tsx`, notebook CSS | W5.12 (layout; W5.13 owns the notes panel) |
| `frontend/src/features/journey/**` start action | W5.14 |
| `backend/roleward/api/notebook.py`, `routes/notebook.py`, notes registry | I5.14 |

### 7.6 Deployment shape

`deploy/` gains a multi-stage `Dockerfile` for the API and a `compose.yaml` with the API, a migrate
step and an nginx-served `dist`; a `/healthz` health check; a documented `.env.example`; no cloud
provider, TLS, domain or managed database. B5.08 is a stretch card and never blocks the gate.

## 8. Lanes, waves and the overnight protocol

| Wave | Lane A (foundation/engine) | Lane B (knowledge/path/benchmark) | Lane C (onboarding/landing) | Lane D (beta backend) | Lane E (benchmark/deployment/path UI/QA) |
|---|---|---|---|---|---|
| 0 | X5.03 → X5.04 → X5.05 | L5.01 → L5.02 | W5.01 → W5.02 | X5.07 → B5.01 → B5.02 | B5.10 → B5.08 → B5.09 |
| 1 | I5.01 → I5.02 → I5.03 → I5.04 | L5.03 → L5.04 | X5.06 → W5.03 → W5.04 → W5.12 | B5.03 → B5.04 → B5.05 → B5.06 | L5.05 when I5.05 lands |
| 2 | I5.09 → I5.13 → I5.10 → I5.11 → I5.14 → W5.09a | I5.05 → I5.06 → I5.07 → I5.08 → L5.06 | W5.09b → W5.13 → W5.14 | B5.07 | W5.05 → W5.06 → W5.07 → W5.08 |
| 3 | G5.01 → G5.03 | B5.11 → B5.12 → B5.13 | W5.11 | ready queue | W5.10 → I5.12 → G5.02 → G5.04 |
| 4 | Orchestrator: G5.05, CP14/CP15 | | | | |

**Worktrees.** The five active I5 lanes are `comber`, `oystercatcher`, `skate`, `terrapin` and lane
**E**. Lane E is `sandstorm` if it exists. If it does not, use the owner-authorised `sandworm`
worktree only when it is clean and idle; if `sandworm` has uncommitted or owner-held work (it may
hold the owner's P1 work), create `sandstorm` fresh and leave `sandworm` untouched. Five active I5
lanes; the integration checkout and an inactive owner-held `sandworm` are not lanes. `eelgrass` is not
an I5 lane.
X5.02 checks each for uncommitted work, creates a recoverable backup ref, resets the four and resolves
lane E. It uses the main checkout as the integration branch only when the owner's P1 work is merged
and the tree is clean; otherwise it creates a dedicated `i5-integration` worktree. Never a sixth
worker.

**Protocol.**

1. The orchestrator runs X5.01/X5.02, records the baseline receipt and dispatches one ready card per
   lane. End the turn; never poll.
2. On wake, check mail, read the report, verify the diff paths and acceptance **in the integration
   worktree**, then merge with `--no-ff` and record the ledger row.
3. Re-run the focused suite after each merge; run the full backend gate at every wave close.
4. A lane that finishes its queue takes the next ready card from §9; it never waits on another lane.
   The orchestrator may move a ready card to an idle lane when the original lane is blocked, carrying
   the card's allowlist and shared-file ownership with it. This is the only anti-idle reassignment and
   it never creates a second writer for a shared file.
5. The run does not stop for the morning boundary. CP14/CP15 are owner reviews; while they are
   pending, the run continues with §9's ready queue or parks with a recorded residual.

## 9. Blocker policy and ready queues

**Never dispatch a card that needs an owner decision.** Such a card is marked `parked: owner` with
the exact question; it is not a lane assignment.

**Pre-authorised mechanical consequences.** A worker that needs one of the following lists it in the
report; the orchestrator accepts it without an owner round-trip: a generated-artifact update, a
migration-manifest hash, a route-list test, a schema-inventory assertion, a router-docstring line, a
`git mv` import update, or a v4 inventory line. Anything else is `parked: allowlist`.

**When a dependency is missing,** the lane picks the next ready card:

- Lane A fallback: I5.09 observation minting → I5.13 catalogue reads → I5.11 isolation → I5.14 notes API → G5.01 regression.
- Lane B fallback: L5.04 corpus → L5.06 starter assets → B5.10 harness → B5.11 benchmark run.
- Lane C fallback: W5.12 notebook layout → W5.13 notes panel → W5.14 one-click start → W5.11 mobile.
- Lane D fallback: B5.07 search rights → B5.06 scanner → B5.05 URL acquisition.
- Lane E fallback: B5.10 benchmark harness → B5.08 deployment shape → B5.09 runbook → W5.05 goal page → L5.05 gameplay.

**When a worker is blocked,** it commits nothing partial, reports the card, the missing path and the
next ready card it took. The orchestrator never leaves a lane idle.

**If the runtime cannot hold five supervised terminals,** the orchestrator runs the five lane branches
with one queued: the fifth lane starts on the first freed terminal. No card, allowlist, acceptance or
evidence requirement changes; only the concurrency drops. The ledger records the actual concurrency.

**Live/search cards** run only in B5.12 and are opt-in. A provider timeout, a 429, an extraction
failure or an exhausted ledger records a partial and the lane continues.

## 10. Verification receipts

- Backend: `uv run pytest -q`, `uv run ruff check .`, `uv run ruff format --check .`,
  `uv run mypy roleward`, `npx --no-install pyright`.
- Gates: `check-migrations`, `export-schemas --check`, `export-openapi --check`, `check-fixtures`,
  `verify`.
- Frontend: `npm run typecheck`, `npm run lint`, `npm run test -- --run`, `npm run build`,
  `npm run gen:api` (no diff), the bundle secret scan.
- Browser: `npm run test:e2e -- tests/e2e/i5-journey.spec.ts`, axe 0 at every impact, 375 px.
- Live: explicit `ROLEWARD_ALLOW_NETWORK=1` and the ledger cap; record tokens, micro-USD and partials.
- Evidence: `docs/evidence/i5/cp14/` (goal layer + E0 evidence) and `docs/evidence/i5/cp15/`
  (beta readiness), with sanitised artefacts only.

## 11. Traceability

| Spec / backlog | Cards |
|---|---|
| US-24, I6-01, ADR-014/015 | X5.03–X5.05, I5.01, W5.03–W5.04 |
| US-25, S7-02, ADR-015 | W5.01, W5.03, W5.10 |
| US-26, I6-02 | I5.02–I5.04, I5.10, W5.05–W5.06 |
| US-27, I6-03, L6-01 | L5.01–L5.03, I5.05, W5.07 |
| US-28, I6-04 | I5.06–I5.07, W5.08 |
| US-29, S7-01, ADR-016 | W5.01–W5.02, W5.10 |
| US-11/US-19/US-20, LKRES §8 | I5.14, W5.12, W5.13 |
| US-09, one-click start | W5.14, L5.06 |
| US-14, S5-03 | I5.08, W5.07 |
| US-17, S6-03 | B5.02, B5.04 |
| US-02/US-03, S2-01/S2-02 | B5.05, B5.06 |
| L1-01/L1-02/S2-07 | B5.07 |
| L5-01, I5-05/E0 | B5.10–B5.13 |
| S6-04/S6-05/S6-07 | B5.08, B5.09, G5.01–G5.05 |
| P.01/P.02/P.03 | L5.04, L5.05, W5.11 |
| T31–T36 | I5.01–I5.11 |
| P.04/P.07, US-10 (delivered ahead) | I5.06, W5.08 (shared diff and review) |
| P.06, US-07 (delivered ahead) | I5.07, W5.07 (the `validate` step) |
| LK-15/L6-01 | L5.01–L5.05, B5.10 |

## 12. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| The seed graph/templates are authored but rejected or inconsistent | High | L5.01/L5.02 structural gate first: every target resolves, no cycle, provenance complete; the orchestrator reviews the diff; the product answers `not_covered` if acceptance is revoked |
| A self-report becomes evidence | High | Separate record and level vocabulary; T32; a projection test proves no state change; UI labels self-reported everywhere |
| Two lanes edit the same contract or route file | High | §7.5 serialization; only W5.09a edits the mount/artifacts; one migration author |
| The five worktrees carry stale I1 work | High | X5.02 checks, backs up and resets the four; `sandstorm` is created fresh; no I5 card starts before the diff is empty |
| Web lanes block on engine routes | Medium | X5.06 publishes typed client seams; pages build against MSW; W5.09b reconciles |
| The landing page has no visual reference | Medium | Content-first fallback authorised; no invented brand; visual review at CP14 |
| Cloud deployment is undecidable overnight | Medium | B5.08 is local-only and a stretch; hosting is `parked: owner` |
| The benchmark overfits or hides failures | High | Reviewed/pending labels separate; denominators; no unrun metric; failed runs stay in the denominator |
| Live spend or a hung call | High | One opt-in card; pre-call ledger check; timeout; partial recorded; offline lane continues |
| Retention deletes too much or too little | High | Injected clock, dry-run, per-journey transaction, idempotent, restore drill; provider purge excluded |
| P1 and I5 grow two diff or diagnostic mechanisms | High | D-40: one vocabulary and one review component; `I5.06`/`W5.08` import the P.04/P.07 work, and `I5.07`/`W5.07` use the P.06 diagnostic |
| The notebook layout refactor breaks the existing notebook/assessment flows | High | W5.12 keeps every route and action; the existing NotebookPage/TutorChat/LessonPanel suites are updated, not deleted; the browser journey still reaches assessment and export. |
| The notes panel is mistaken for evidence | High | Notes are labelled private, the contract marks them non-evidence, and the evidence fold never reads `note` records. |
| One-click start silently approves a plan | High | The button is the explicit click; the plan page remains the review surface; a generation failure shows the plan page and writes nothing. |
| The run runs out of night before CP14 | Medium | Core target is waves 0–2; wave 3 continues; the ledger records what is unrun |

## 13. Out of scope and owner-gated

**Explicitly out:** E1 graph A/B; E2 semantic/temporal memory; L5-02 vector comparison; US-19–US-23;
multiple goals; cross-device rail drafts; real data; learner-code execution; a paid search vendor;
graph/vector databases; visual restyling (fonts, colours, textures) of the notebook reference, which
is the next phase; deleting or renaming existing destinations to match the reference nav.

**`parked: owner`:** cloud hosting/TLS/domain/Postgres/multi-worker; provider-side purge and backup
expiry; real-data enablement (D-3…D-7); the final seed acceptance review; the landing page visual
reference; any prompt/template beyond the three seeded domains; a budget increase.

## 14. Recorded answers

| ID | Answer |
|---|---|
| A-01 | The owner wants I5 to include the earlier M5 beta work and the goal-first spec change. |
| A-02 | Five workers, five worktrees, parallel lanes; the orchestrator is not a sixth worker. |
| A-03 | The run continues overnight; owner gates do not stop offline work. |
| A-04 | No mid-run owner decisions: §6 pre-authorises the run; §9 parks anything else. |
| A-05 | The landing page visual reference is missing; the content-first fallback is authorised. |
| A-06 | The seed acceptance is conditional on the structural gate and the owner's CP14 review. |
| A-07 | Cloud deployment, provider purge and real data stay owner-gated. |
| A-08 | P.04–P.07 are delivered ahead of I5 and reused; P.01–P.03 are absorbed if still open. |
| A-09 | Notebook layout: the lesson body/exercise/rubric is a collapsible card in the chat; the tutor is the main column; Sources/Your notes are the right rail; references are not in the lesson body. |
| A-10 | Notes: add a small private notes API; notes are never evidence. |
| A-11 | One-click start: yes; the role goal runs first on the existing planner asset, and L5.06 covers project/new-stack/gameplay. |
| A-12 | The reference nav is a guide, not a route rewrite; keep every destination reachable; styling is the next phase. |

## 15. Approval

- [x] Owner directed an I5 plan covering the goal layer and the earlier M5 beta work (2026-12-06).
- [x] Owner approved a five-lane overnight run and asked for a blocker-free dispatch.
- [ ] Owner reviews the conditional seed acceptance and the landing fallback (CP14).
- [ ] Owner records CP14 (goal layer + E0 evidence) and CP15 (beta readiness).
