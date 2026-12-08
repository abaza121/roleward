# Roleward I5 task list — goal layer, E0 evidence and beta readiness

**Status:** active task list for `milestone-i5`, written 2026-12-06 from
[plan.md](plan.md). This file does **not** replace [todo.md](todo.md); that remains the I2–I4
task list while its tail is open. The I5 plan is the approved scope for the overnight run.

**How to read a card.** One card is one worker session and one logical commit. `est` is agent
wall-clock, calibrated on I1/I2–I4 actuals, not human effort. A card is checked only after its
acceptance passes in the integration worktree, not when a worker reports success. Allowlists are
pre-approved; a path outside them is `parked: allowlist` and the lane takes the next ready card.

**Standing rules.** No real personal data. No `reference/` edits. No test weakening or deletion. No
live call outside B5.12. No new dependency without an owner record. Never edit a generated artifact by
hand. Never a sixth worker. Every card follows `AGENTS.md` docstrings, typing and synthetic fixtures.

**Shared-file owners.** X5.03 owns `schema_manifest.py` and `schema/v4/**`. X5.04 owns the migration.
X5.05 owns `api/composition.py`. X5.07 owns `api/settings.py`/`api/telemetry.py`. W5.09a owns
`api/app.py`, `routes/__init__.py`, `openapi.json` and `generated.d.ts`. W5.09b owns `routes.tsx` and
the frontend client reconciliation. W5.01 owns the `/` → `/app` split only. No other card edits those
files.

**Worktrees.** `comber`, `oystercatcher`, `skate`, `terrapin`, and **lane E**: `sandstorm` if it
exists; otherwise `sandworm` only when it is clean and idle. If `sandworm` has uncommitted or
owner-held work (it may hold the owner's P1 work), create `sandstorm` fresh and leave `sandworm`
untouched. Five active I5 lanes; the integration checkout and an inactive owner-held `sandworm` are
not lanes. The first four are on old I1 branches today. X5.02 resets the four and resolves lane E
after a clean/backup check. `eelgrass` is not an I5 lane; leave it alone.

## Carried over from I2–I4

- [x] **P.04-ROUTE · Mount the plan revision surface** · merged as `89f716a` (lane `de65975`).
  `POST /journeys/{id}/plans/{version}/revisions` plus the SQLite revision store, the surface
  binding and regenerated artefacts; 97 tests in the three named modules, then 3131 backend and 536
  Vitest / 57 Playwright at the merged head. One accepted mechanical deviation: `test_i2_plans.py`
  route count and its `_Surface` double (boundary-change rule, `c935286` precedent).
- [x] **LIVE.07 · Bounded live golden-path harness** · merged as `1df5079` (lane `0794026`) and run
  once by the orchestrator at the merged head with `DEPLOY_API_KEY` and a copy of the shared ledger.
  Receipt: `docs/evidence/i5/cp14/live-journey.{json,md}`. The live job analysis **committed**
  (9,696/43,695 tokens, 7,914 micro-USD); the candidate analysis was **refused
  `INVALID_MODEL_OUTPUT`**, so the journey stopped before plan/lesson/tutor/assessment. CP13
  criterion 10 stays **partial** with named evidence. The first attempt exposed a harness defect
  (a provider timeout recorded as `INVALID_DOCUMENT`), fixed before the recorded run.
- [x] **P.07 · Revision-diff UI** · queued behind `P.04-ROUTE`; `W5.08` reuses its component.
  <sub>Delivered with W5.08: `features/path/DiffReview.tsx` is the one shared diff review, exported with its props for P.07 to adopt, and `PathChange.test.tsx` proves it; no second diff UI exists.</sub>
- [x] **P.02 · `gameplay-01`** · parked by owner decision (F-GOLDEN-11); its still-live dispatch was
  stopped and the work belongs to `L5.05`. Not restarted.

## Entry and foundation

- [x] **X5.01 · Verify the I2–I4 tail and record the I5 dispatch** · orchestrator · est 0.5 · deps: owner instruction
  <sub>Done at `d9c32de`: the I5 plan, card ledger and handoff are committed docs-only; the merged
  tail cards are `P.04b 2fa3a44`, `P.04-SCHEMA f610980`, `P.05 419b79a`, `P.06b 1798263`,
  `P.01a-b 58c7c44/0782f92/49fc0dc`, `P.03 417c83f`, all ancestors of `milestone-i5`; CP13 is
  recorded in `docs/evidence/i2/cp13/` with criterion 10 partial; `P.04-ROUTE` and `LIVE.07` were
  still in flight (see X5.02), `P.07` queues behind `P.04-ROUTE`, and P.01/P.02/P.03 are absorbed
  by L5.04/L5.05/W5.11. Baseline receipt: `docs/evidence/i5/cp14/baseline.md`.</sub>
  Confirm which I2–I4 cards are merged (G.06, CP13, P.04–P.07, P.01–P.03). Record the owner's I5
  authorisation, the CP13 disposition, the P1-ahead-of-I5 waiver and D-40 (one diff, one diagnostic).
  Commit the
  I5 spec amendment (PRD/IDD/Engine/LKRES/Tech Design/Backlog, ADR-014–016) as one docs-only change if
  it is still uncommitted. If another worker has uncommitted backend paths, leave them untouched:
  commit only the named docs paths, never `git add -A`, and branch from the last commit; the active
  I2–I4 card merges forward before any I5 code dispatch. Do not carry an I1/I2 card into I5.
  Acceptance: the docs paths are committed clean and any other worker's uncommitted paths are listed
  in the report; the ledger names CP13, every merged tail card and the P1 commits; the shared
  diff/approval and diagnostic mechanism is named; `docs/decisions/index.md` links every new ADR.
  Allowlist: `docs/**`, `tasks/plan.md`, `tasks/todo.md`, `.orca/state.json` (orchestrator only).

- [x] **X5.02 · Create `milestone-i5` and prepare the five worktrees** · orchestrator · est 0.4 · deps: X5.01
  <sub>Done as `5b66e8c`: `milestone-i5` created, the four stale worktrees reset behind recoverable backup refs, lane E resolved to the clean `sandworm`, and the baseline receipt written (`9772768`).</sub>
  <sub>In progress: `milestone-i5` exists at `d9c32de`; lanes B (`terrapin`, `i5-b`), C (`skate`,
  `i5-c`) and E (`sandworm`, `i5-e`) are reset with empty diffs and backed up as
  `backup/i5-pre-<lane>-<sha>`; their dependencies are installed and the baseline gate is green
  (3091 backend, 536 Vitest, 57 Playwright). Lane E resolved to the clean, idle `sandworm` worktree
  (no `sandstorm` exists; `eelgrass` untouched). Lanes A and D are deferred only because their
  carried-over workers (`P.04-ROUTE` `ctx_f21721a621ea`, `LIVE.07` `ctx_1c7f3f12c08f`) are live and
  hold uncommitted work; each lane is reset to `i5-a`/`i5-d` the moment its commit merges.</sub>
  Create the branch from the I2–I4 tip once the active I2–I4 worker has committed and merged; if that
  worker is not moving, branch from the last commit and record the uncommitted paths as a residual.
  Use the main checkout as the integration checkout only when the owner's P1 work is merged and the
  tree is clean; otherwise create a dedicated `i5-integration` worktree at
  `C:/Users/abaza/orca/workspaces/roleward/i5-integration` and leave the main checkout untouched.
  For each existing lane worktree, check `git status --porcelain`, save a patch and a backup ref if
  dirty, then reset it to the I5 base. Create `milestone-i5` as the integration branch in the main checkout
  and one lane branch per worktree (`i5-a`…`i5-e`) from it; never check the same branch out in two
  worktrees. Resolve lane E: use `sandstorm` if it exists; otherwise use `sandworm` only when it is
  clean and idle. If `sandworm` has uncommitted or owner-held work (it may hold the owner's P1
  work), create `sandstorm` fresh from the I5 base at
  `C:/Users/abaza/orca/workspaces/roleward/sandstorm` and leave `sandworm` untouched. Record the I5
  run's `workerCap: 5` and the owner's five-lane instruction. Set `PYTHONIOENCODING=utf-8` for Python
  commands, install dependencies in every lane (`uv sync --frozen`, `npm ci`) and the Playwright
  Chromium browser (`npx playwright install chromium` if the cache is missing), and record the Orca
  run id plus the per-shell `run-use` binding rule. Never reset a lane with unsaved work, never rebase
  another worker's branch and never run more than five active I5 lanes. The integration checkout is
  not a lane; an owner-held `sandworm` is not an I5 lane.
  Acceptance: the five I5 lanes (`comber`, `oystercatcher`, `skate`, `terrapin`, and the resolved
  lane E) are each on their own `i5-<lane>` branch based on `milestone-i5` with an empty
  `git -C <lane> diff --stat milestone-i5`; the run records `workerCap: 5`; baseline receipt under
  `docs/evidence/i5/cp14/`; `eelgrass` and any owner-held lane-E worktree are untouched.
  Allowlist: `docs/evidence/i5/cp14/**`, `.orca/state.json`.

- [x] **X5.03 · Freeze the I5 contracts and publish `schema/v4/`** · lane A · est 1.5 · deps: X5.02
  <sub>Done at `1c524a7` (lane `52356cd`): five contract modules (23 new models/enums), the additive
  `schema/v4/` set (23 files), `SCHEMA_I5_SET`, and 12 contract tests. `export-schemas` is
  byte-idempotent and v1–v3 are untouched; 3200 backend tests at the merge. Accepted deviations: the
  drift test's exported-enum filter narrowed to `enums.py` targets, a pure `path_content_hash`
  helper so `SkillPathVersion.content_hash` is checkable, and no `contracts_manifest.json` exists.</sub>
  Add `engine/contracts/skill_profile.py`, `goal.py` and `path.py` with `SkillProfileVersion`,
  `ProfileSkill`, `SelfReportedLevel`, `GoalType`, `Goal`, `GoalTarget`, `TargetBasis`,
  `SkillPathVersion`, `PathStep`, `StepKind`, `StepState`, `ProgressCheck`, `PathChangeRequest`,
  `PathChangePreview`, `GoalGap`, `GoalGapItem`, `SkillCatalogEntry`, `SkillCatalog`,
  `GoalTemplateTarget`, `GoalTemplate` and `GoalTemplateCatalog`.
  `Goal` carries the pinned `graph_version` and optional `template_version`; `GoalTarget` carries the
  optional source ref/version and reuses `RequirementPriority`/`ObjectiveDepth`. A `PathStep` carries
  the skill, kind and prerequisite keys; `objective_ids`, `activity_id` and `minutes` are optional
  because the path exists before a plan. Every public model is strict, carries a version where it is a
  document, and has a docstring with the three contract sections. Add the
  `schema/v4/` publication set and its manifest entry; the v1–v3 bytes must not move.
  Acceptance: `uv run python -m roleward.dev export-schemas --check && uv run pytest
  tests/contract/test_i5_contracts.py tests/contract/test_schema_drift.py -q`.
  Allowlist: `backend/roleward/engine/contracts/skill_profile.py`, `goal.py`, `path.py`,
  `schema_manifest.py`, `schema/v4/**`, `backend/tests/contract/test_i5_contracts.py`,
  `backend/tests/contract/test_schema_drift.py` (direct v4 inventory assertions only).

- [x] **X5.04 · Add migration `0006_goal_layer` and the record types** · lane A · est 1.0 · deps: X5.03
  <sub>Done as `b97d622`: migration `0006_goal_layer` plus the owner-scoped profile store and the journey-scoped goal store, with the manifest hash recomputed by its command.</sub>
  Two additive tables: `goals` keyed by `(journey_id, version)` and `skill_profiles` keyed by
  `(owner_id, version)`, both with supersession and embedded JSON payloads; add `journeys.goal_version`,
  `journeys.skill_profile_version`, the index `EXPLAIN QUERY PLAN` needs, the receipt counts and the
  `skill_path`/`path_progress`/`goal_gap` projection kinds. No new identifier prefix and no `RecordType`
  member. Prove empty→0006, 0005→0006 and a clean downgrade; update the manifest hash.
  Acceptance: `uv run pytest tests/persistence/test_migrations.py tests/persistence/test_i5_schema.py
  -q && uv run python -m roleward.dev check-migrations`.
  Allowlist: `backend/migrations/versions/0006_goal_layer.py`, `backend/migrations/manifest.json`,
  `backend/migrations/env.py` (mechanical filter only), `backend/roleward/adapters/persistence/sqlite/metadata.py`,
  `backend/roleward/engine/ports/store.py`, `backend/tests/persistence/**`.

- [x] **X5.05 · Register the goal and catalogue operations and bind composition** · lane A · est 1.3 · deps: X5.04
  <sub>Done as `5d69255`: the ten goal-layer operations registered in the closed catalogue and bound through the `i5_handlers` seam; a partial mapping leaves the rest unregistered.</sub>
  Add strict payload/result models and registry entries for `save_skill_profile`,
  `get_skill_profile`, `set_goal`, `get_goal`, `edit_goal_targets`, `derive_goal_gap`,
  `derive_learning_path`, `get_progress`, `preview_path_change`, `apply_path_change`,
  `list_skill_catalog` and `list_goal_templates`. Bind the profile/goal/path/catalogue stores in
  `api/composition.py`. `delete_source` is registered by B5.04. No route mounting and no model call
  from a write transaction.
  Acceptance: `uv run pytest tests/contract/test_i5_operations.py tests/api/test_i5_composition.py -q
  && uv run python -m roleward.dev export-schemas --check`.
  Allowlist: `backend/roleward/engine/runtime/operation_registry.py`, `backend/roleward/api/composition.py`,
  `backend/tests/contract/test_i5_operations.py`, `backend/tests/api/test_i5_composition.py`.

- [x] **X5.06 · Publish typed client seams and MSW fixtures** · lane C · est 1.0 · deps: X5.03
  <sub>Done as `a9e93b3`: typed client seams for the goal layer, proved with the house `fetch` stub rather than a new dependency (Q-I5-003).</sub>
  Add `frontend/src/api/skillProfile.ts`, `goal.ts`, `path.ts` and `progress.ts` with the frozen
  request/response types, including `listSkills`, `listGoalTemplates` and the profile/goal/gap/path
  reads, typed `ApiError` handling, plus MSW handlers and contract tests. The pages build against
  these seams; W5.09b replaces them with generated types and proves no drift.
  Acceptance: `npm run test -- --run src/api/__tests__ && npm run typecheck`.
  Allowlist: `frontend/src/api/skillProfile.ts`, `goal.ts`, `path.ts`, `progress.ts`,
  `frontend/src/api/__tests__/**`.

- [x] **X5.07 · Add the I5 telemetry events and retention settings** · lane D · est 0.6 · deps: X5.02
  <sub>Done as `666f11b`: the I5 telemetry events and the retention settings, with the purge helper callable and no scheduler.</sub>
  Add the closed domain events (`onboarding_step_reached`, `onboarding_step_completed`,
  `skill_profile_saved`, `goal_saved`, `goal_targets_revised`, `learning_path_derived`,
  `path_change_previewed`, `path_change_applied`, `path_step_skipped`) with allowlisted keys and no
  skill/goal text, and the retention/timeout settings for 90/30/14 days and the live smoke timeout.
  Resolve the repo-root `.env` from the backend working directory (or document and test
  `uv run --env-file ../.env`) so the documented start actually reads `ROLEWARD_SEARCH_*`; prove the
  Brave key is read without echoing it. `BRAVE_API_KEY` remains a later alias in B5.07.
  Acceptance: `uv run pytest tests/test_telemetry.py tests/test_settings.py -q`.
  Allowlist: `backend/roleward/api/telemetry.py`, `backend/roleward/api/settings.py`, `.env.example`,
  `backend/tests/**`.

## Knowledge content and corpus

- [x] **L5.01 · Author the reviewed prerequisite graph** · lane B · est 1.5 · deps: X5.02
  <sub>Done at `983ba5c` (lane `3b70b05`): 37 edges (32 `HAS_PREREQUISITE`, 5
  `IS_SPECIALISATION_OF`; 2 explicit, 35 inferred; 13 backend, 12 CUDA/GPU, 12 game), a read-only
  loader over `validate_relation_graph`, the pinned manifest and 17 invariant tests; the orchestrator
  reviewed the conditional acceptance and it holds (no dangling endpoint, duplicate, cycle or missing
  provenance; seed bytes unchanged). 3108 backend tests pass at the merge.</sub>
  Write `knowledge_graph.v1.json` beside the frozen seed: reviewed `HAS_PREREQUISITE` and
  `IS_SPECIALISATION_OF` edges over the 45 entries, each with basis (`sourced`/`inferred`), provenance,
  a condition where the IDD requires one, and a document version. Add a read-only loader and hash it
  in `evaluations/manifests/`. Conditional acceptance: `accepted` only when every endpoint resolves,
  no cycle exists, provenance is complete and the orchestrator reviews the diff (owner pre-authorisation
  §6.5). If that gate does not pass, leave the document `pending_review`; the product answers
  `not_covered` and the code/tests still land.
  Acceptance: `uv run pytest tests/invariants/test_i5_knowledge_graph.py -q && uv run python -m
  roleward.dev check-fixtures`.
  Allowlist: `backend/roleward/engine/knowledge_graph.v1.json`,
  `backend/roleward/engine/runtime/knowledge_graph.py`, `evaluations/manifests/**`,
  `backend/tests/invariants/test_i5_knowledge_graph.py`.

- [x] **L5.02 · Author the role, project and new-stack goal templates** · lane B · est 1.5 · deps: X5.02
  <sub>Done at `1f4be0a` (lane `c808728`): 9 templates (3 role, 3 project, 3 new-stack; all three
  domains in every type), 57 targets (33 essential, 22 desirable, 2 uncertain), a read-only loader,
  the pinned manifest and 16 invariant tests. The orchestrator reviewed the conditional acceptance
  (every target canonical, no URL or employer identity) and repaired two pyright findings in the new
  test in `8185db7`. 3147 backend tests pass at the merge.</sub>
  Write `goal_templates.v1.json`: at least two role, two project and two new-stack templates across
  backend, CUDA/GPU and game engineering. Every target is a canonical catalogue id with priority,
  depth, rationale and provenance. No target outside the catalogue; no employer identity or URL.
  Conditional acceptance as above; if it does not pass, leave the document `pending_review` and the
  product answers `not_covered` rather than inventing a target.
  Acceptance: `uv run pytest tests/invariants/test_i5_goal_templates.py -q && uv run python -m
  roleward.dev check-fixtures`.
  Allowlist: `backend/roleward/engine/goal_templates.v1.json`,
  `backend/roleward/engine/runtime/goal_templates.py`, `evaluations/manifests/**`,
  `backend/tests/invariants/test_i5_goal_templates.py`.

- [x] **L5.03 · Load, seed and pin the graph and templates** · lane B · est 0.8 · deps: L5.01, L5.02
  <sub>Done at `9f1b3d1` (lane `cb685b8`): `runtime/goal_catalog.py` composes seed + graph + templates
  read-only (`graph-v1+templates-v1`, composed digest `dbecedc5…`), delegates the vocabulary seed to
  the existing catalog adapter (`WRITTEN` then `UNCHANGED`), and `check-fixtures` now verifies both
  new manifests. 11 invariant tests; 3211 backend tests at the merge.</sub>
  Add `runtime/goal_catalog.py`: a pure loader that validates both documents against the accepted
  seed, exposes the graph version and template version, and seeds them idempotently through the
  existing catalog path. W5.09a wires the start-up seed; this card supplies the function and proves
  a second start adds nothing and an absent schema still answers `/healthz`.
  Acceptance: `uv run pytest tests/invariants/test_i5_goal_catalog.py -q`.
  Allowlist: `backend/roleward/engine/runtime/goal_catalog.py`,
  `backend/roleward/dev/fixtures.py`, `backend/tests/invariants/test_i5_goal_catalog.py`.

- [x] **L5.04 · Expand the corpus to LKRES §10** · lane B · est 2.0 · deps: L5.01, L5.02 (absorbs P.01)
  <sub>Done as `7a38497` with the measurement at `e487c8c`: the corpus reaches the LKRES §10 size and recall@5 is 19/19 over the labelled questions; precision 26/78 is recorded, not met.</sub>
  Grow the objective corpus to at least 12 packs and 24 questions across the three families, with
  supporting/irrelevant labels and the eight insufficient/conflicting/version-sensitive cases. Add
  the manifest counts and hashes; mark every new human label `pending_review` and report it
  separately. If P.01 already landed, extend it instead of duplicating.
  Acceptance: `uv run pytest tests/invariants/test_i2_i4_corpus.py tests/invariants/test_i5_corpus.py
  -q && uv run python -m roleward.dev check-fixtures`.
  Allowlist: `evaluations/**`, `backend/tests/invariants/test_i5_corpus.py`,
  `backend/tests/invariants/test_i2_i4_corpus.py` (direct count/hash assertions only).

- [ ] **L5.05 · Run `gameplay-01` through the goal path** · lane E · est 1.0 · deps: I5.05, L5.03, L5.06 (absorbs P.02)
  <sub>**Parked: owner decision on F-I5-ASSETS-01.** The scripted adapter resolves one response per `(task, prompt_version, schema, call_index)`, only the assessor registers a request-selected family, and the planner's context carries no goal identifier, so a project, new-stack or gameplay goal cannot be planned. L5.05 and L5.06 depend on a change to the fixture/research and planner selection that is outside this milestone's authorised scope (Q-I5-030, `docs/evidence/i5/cp14/release-readiness.md`).</sub>
  A second scenario through goal → gap → path → plan → lesson → attempt → progress, proving the
  contracts are not overfit to `backend-01`. If P.02 landed, extend it with the goal layer.
  Acceptance: `uv run pytest tests/invariants/test_i5_gameplay.py -q`.
  Allowlist: `backend/tests/invariants/test_i5_gameplay.py`, `evaluations/scenarios/gameplay-01/**`
  (fixture additions only), `evaluations/manifests/**`.

- [ ] **L5.06 · Author the starter plan and lesson assets for the new goals** · lane B · est 1.5 · deps: L5.02, L5.04
  <sub>**Parked: owner decision on F-I5-ASSETS-01.** The scripted adapter resolves one response per `(task, prompt_version, schema, call_index)`, only the assessor registers a request-selected family, and the planner's context carries no goal identifier, so a project, new-stack or gameplay goal cannot be planned. L5.05 and L5.06 depend on a change to the fixture/research and planner selection that is outside this milestone's authorised scope (Q-I5-030, `docs/evidence/i5/cp14/release-readiness.md`).</sub>
  Add exact-key scripted planner, lesson-materialiser and assessor responses for the project,
  new-stack, gameplay and non-backend role goal templates. The backend role goal keeps the existing
  `response-backend-01.json` asset. Each proposal must pass the existing composer and validator and map to canonical targets;
  mark any human label `pending_review` and keep v1 assets readable. This unblocks the three-goal
  golden (`I5.12`), the gameplay run (`L5.05`) and the project/new-stack branch of `W5.14`.
  Acceptance: `uv run pytest tests/invariants/test_i5_goal_assets.py -q` and the `I5.12` golden.
  Allowlist: `backend/roleward/prompts/tasks/planner/v1/**`,
  `backend/roleward/prompts/tasks/lesson-materialiser/v1/**`,
  `backend/roleward/prompts/tasks/assessor/v1/**`, `evaluations/live/cases/**`,
  `backend/tests/invariants/test_i5_goal_assets.py`.

## Engine

- [x] **I5.01 · Save and read the owner-scoped skill profile** · lane A · est 0.8 · deps: X5.05
  <sub>Done as `2674445`: the owner-scoped, versioned skill profile, owner-only with no journey segment and a version conflict that never loses edits.</sub>
  Implement `save_skill_profile`/`get_skill_profile`: owner scope, immutable version, canonical
  skill membership, closed levels, optional experience refs, corrections, expected version, no
  evidence and no projection change. A replay returns the same version; a stale version is
  `STALE_VERSION`; a foreign profile is the identical `NOT_FOUND`.
  Acceptance: `uv run pytest tests/invariants/test_i5_profile_goal.py -q`.
  Allowlist: `backend/roleward/engine/runtime/skill_profile.py`,
  `backend/roleward/adapters/persistence/skill_profile.py`,
  `backend/tests/invariants/test_i5_profile_goal.py`.

- [x] **I5.02 · Set and read the goal with derived targets** · lane A · est 1.0 · deps: I5.01, L5.03
  <sub>Done as `a20ca0c`: goal set and read with derived targets, the template-versus-advert provenance rule and self-report kept out of evidence.</sub>
  Implement `set_goal`/`get_goal`: closed type, title/outcome, optional job snapshot for a role goal,
  optional template for a project/new-stack goal. Pin the reviewed graph version and the template
  version on the goal. Derive targets from the job requirements when a snapshot exists, otherwise from
  the reviewed template; every target carries its basis and, where available, its source ref/version.
  If the advert exists but its analysis has not run, use the template targets and label the absent
  requirement basis; never invent one. A goal outside the catalogue is `not_covered`; a foreign goal
  is `NOT_FOUND`.
  Acceptance: `uv run pytest tests/invariants/test_i5_gap.py -q -k goal`.
  Allowlist: `backend/roleward/engine/runtime/goal.py`,
  `backend/roleward/adapters/persistence/goals.py`,
  `backend/tests/invariants/test_i5_gap.py`.

- [x] **I5.03 · Add and remove target skills with revisions** · lane A · est 0.7 · deps: I5.02
  <sub>Done as `9ed2d5d`: one versioned target revision per learner action; a removed employer target stays uncovered and no evidence is deleted.</sub>
  Implement `edit_goal_targets`: add a canonical skill from the reviewed catalogue, remove any
  target, expected version, auditable `learner_action`, and one versioned goal revision. A removed
  employer target stays an uncovered requirement; no evidence is deleted; the shared catalogue is
  untouched.
  Acceptance: `uv run pytest tests/invariants/test_i5_gap.py -q -k targets`.
  Allowlist: `backend/roleward/engine/runtime/goal.py`,
  `backend/roleward/adapters/persistence/goals.py`,
  `backend/tests/invariants/test_i5_gap.py`.

- [x] **I5.04 · Derive the goal gap** · lane A · est 1.2 · deps: I5.03, L5.03
  <sub>Done as `4d6b91f`: the gap derived at pinned versions with `evidenced`/`missing`/`unknown`/`self_reported` kept apart.</sub>
  Implement `derive_goal_gap`: target set plus prerequisite closure, minus accepted evidence **at
  the target depth and scope**. A target is evidenced only by an accepted evidence record for the same
  skill whose objective depth is at least the target depth and whose scope covers it; a broader target
  needs every required objective (the conservative all-required rule). A narrow, partial or assisted
  pass leaves the skill in the gap. Classify evidenced, missing, unknown and self-reported/unvalidated.
  Deterministic and reproducible; cache in `projections` kind `goal_gap` at the pinned versions and
  watermark.
  Acceptance: `uv run pytest tests/invariants/test_i5_gap.py -q`.
  Allowlist: `backend/roleward/engine/runtime/goal_gap.py`,
  `backend/roleward/adapters/persistence/paths.py`,
  `backend/tests/invariants/test_i5_gap.py`.

- [x] **I5.05 · Derive the deterministic learning path** · lane B · est 1.2 · deps: I5.04
  <sub>Done as `ca10f2a`: deterministic topological path with `not_covered` and a cycle refusal; the read now files the version it derives (`411a765`, F-PATH-FILE-01).</sub>
  Implement `derive_learning_path`: prerequisite closure, topological order (prerequisites before
  dependants), deterministic tie-break (essential first, then target order, then skill id), step
  kinds `learn`/`practise`/`assess`/`validate`, a `validate` first step for every self-reported skill,
  and an explicit `not_covered`/cycle refusal. One step per `(skill, kind)`; a skill that is both a
  target and a prerequisite appears once; a passed validation may skip `learn`, a failed one inserts
  it. Before a plan exists, steps carry no objective/activity/minutes. Pin goal, graph, profile and
  policy versions; a rebuild is byte-identical.
  Acceptance: `uv run pytest tests/invariants/test_i5_path.py -q`.
  Allowlist: `backend/roleward/engine/runtime/learning_path.py`,
  `backend/tests/invariants/test_i5_path.py`.

- [x] **I5.06 · Preview and apply a path change** · lane B · est 1.0 · deps: I5.05, P.04 (or the same diff shape when P1 is still open)
  <sub>Done as `8593cd2`: preview writes nothing, approval carries the reviewed versions, prior paths and evidence stay readable.</sub>
  Implement `preview_path_change` (read-only: added, removed, reordered steps, minutes delta,
  affected evidence/rubrics) and `apply_path_change` (expected versions, explicit approval, new path
  version, prior path/plan/evidence preserved). Applying writes the new goal/profile version and the
  derived path; a timed plan change is a separate approval and is not written by this operation.
  Reuse the P.04 added/removed/reordered/minutes vocabulary and do not add a second diff contract; if
  P.04 is not merged, build that shape so P.04 can adopt it. A declined preview writes nothing.
  Acceptance: `uv run pytest tests/invariants/test_i5_path_change.py -q`.
  Allowlist: `backend/roleward/engine/runtime/path_change.py`,
  `backend/tests/invariants/test_i5_path_change.py`.

- [x] **I5.07 · Fold step progress and the next step** · lane B · est 1.0 · deps: I5.05, P.06 (or the existing assessment path if P1 is still open)
  <sub>Done at `66c4fca` (lane `dc26bb0`): `path_progress.py` folds each step by kind over one read transaction at the watermark (18 tests), `get_progress` answers through `i5_handlers`, skip/reopen are journal events, and a done step never promotes a skill. Full gate green at the merge: 3562 backend, pyright 0, drift clean.</sub>
  Implement `get_progress`: `learn`/`practise` done from activity completion, `assess` from an
  accepted evaluation, `validate` from the P.06 targeted diagnostic or an unassisted accepted
  evaluation; explicit skip/reopen events; `blocked` when a prerequisite or plan is missing;
  deterministic next step with reasons. If P.06 is not merged, use the existing assessment path and
  record the reuse; do not add a second diagnostic flow. Step state never changes the skill
  projection.
  Acceptance: `uv run pytest tests/invariants/test_i5_progress.py -q`.
  Allowlist: `backend/roleward/engine/runtime/path_progress.py`,
  `backend/roleward/adapters/persistence/projections.py`,
  `backend/tests/invariants/test_i5_progress.py`.

- [x] **I5.08 · Publish the US-14 progress read** · lane B · est 0.8 · deps: I5.07
  <sub>Done at `9e1ad32` (lane `2494ba6`): `progress.py` composes learning time (estimated minutes of completed activities), activity/attempt counts and the stored skill states with their evidence ids as three separate metrics (14 tests); `needs_review` and `not_assessed` are distinct and a self-report or assisted pass can never read as `demonstrated`. The listing is a local port rather than a widening of `evidence.py` (allowlist). Gate: 3589 backend, pyright 0.</sub>
  Add the missing progress projection: learning time, tasks completed, attempts and evidence-backed
  skill states as separate metrics, with evidence links per demonstrated skill and `needs_review`
  distinct. Rebuild at the watermark; no percentage and no mastery inference.
  Acceptance: `uv run pytest tests/invariants/test_i5_progress_read.py -q`.
  Allowlist: `backend/roleward/engine/runtime/progress.py`,
  `backend/roleward/adapters/persistence/projections.py`,
  `backend/tests/invariants/test_i5_progress_read.py`.

- [x] **I5.09 · Mint assessment observations** · lane A · est 0.7 · deps: I5.02, P.06 (merge first if the diagnostic card is in flight)
  <sub>Done as `48b0913`: validated observations minted inside the assessment commit with their evidence and attempt references; no skill state changes.</sub>
  Persist each validated `ObservationProposal` as a suspected observation with its evidence and
  attempt references, inside the assessment commit. A later correct answer may resolve it; a single
  weak signal never becomes a permanent label and no skill state changes. Merge the P.06 diagnostic
  changes to `engine/runtime/assessment.py` first; keep the diagnostic path and the observation
  minting path separate.
  Acceptance: `uv run pytest tests/invariants/test_i5_observations.py -q`.
  Allowlist: `backend/roleward/engine/runtime/assessment.py`,
  `backend/roleward/adapters/persistence/evaluations.py`,
  `backend/tests/invariants/test_i5_observations.py`.

- [x] **I5.13 · Expose the skill and goal-template catalogue reads (unmounted)** · lane A · est 0.7 · deps: X5.05, L5.03
  <sub>Done as `dadb41f`: the reviewed skills and goal-template reads, owner-authenticated and bounded; mounted by `5045139`.</sub>
  Add `GET /api/v1/skills` returning the reviewed shared skills and concepts (id, label, definition,
  domain, applicability, status) and `GET /api/v1/goal-templates` returning the reviewed
  role/project/new-stack templates with canonical targets and document version. Owner auth, no
  private data, bounded response, no route mounting.
  Acceptance: `uv run pytest tests/api/test_i5_catalog.py -q`.
  Allowlist: `backend/roleward/api/catalog.py`, `backend/roleward/api/routes/catalog.py`,
  `backend/tests/api/test_i5_catalog.py`.

- [x] **I5.14 · Save and read notebook notes** · lane A · est 0.9 · deps: X5.05
  <sub>Done at `7e45b05` (lane `22f1ec0`): `save_note`/`list_notes` over two additive v4 documents (`NotebookNoteVersion`, `NotebookNoteList`), three routes on the mounted notebook router (no second router), 8 KiB bound refused not truncated, CSRF plus expected version on both writes, note and notebook commit in one transaction so the id is appended once, and a note that can never be read as evidence. 15 tests; gate 3712 backend, schemas/openapi/migrations clean, pyright 0. Q-I5-021/Q-I5-022 record the two allowlist grants.</sub>
  Add `save_note` and `list_notes` operations and `GET /journeys/{id}/notes`,
  `POST /journeys/{id}/notes` and `PUT /journeys/{id}/notes/{note_id}` on the existing notebook
  router. A note is a private, journey-scoped, versioned `note:<uuid7>` record built from the
  existing `NotebookNote` contract; the body is bounded (8 KiB), writes carry CSRF and an expected
  version, and the response is the note with its version. A note is never evidence, never enters
  telemetry and is removed with the journey. Reuse the existing notebook surface and store; no new
  contract version.
  Acceptance: `uv run pytest tests/api/test_i5_notes.py tests/invariants/test_i5_notes.py -q`.
  Allowlist: `backend/roleward/engine/runtime/notebook.py`,
  `backend/roleward/engine/runtime/operation_registry.py`,
  `backend/roleward/adapters/persistence/notebook.py`, `backend/roleward/api/notebook.py`,
  `backend/roleward/api/routes/notebook.py`, `backend/tests/api/test_i5_notes.py`,
  `backend/tests/invariants/test_i5_notes.py`.

- [x] **I5.10 · Expose the profile, goal, gap, path and progress routes (unmounted)** · lane A · est 1.0 · deps: I5.04, I5.06, I5.07
  <sub>Done at `45d4f10` (lane `7d05d3e` + `b7d5590`): ten unmounted routes over the seven services, owner-only `/skill-profile`, scopes derived from the path and the session, journey proved before any body is read, CSRF plus expected versions on the five writes, and `GET .../path/progress` publishing the step fold and the US-14 read as separate members (Q-I5-016). 23 route tests; `export-openapi --check` clean, so nothing was mounted; full gate 3612 backend, pyright 0.</sub>
  Define `GET/PUT /api/v1/skill-profile` with owner scope only (no journey parameter), and
  `POST/GET /api/v1/journeys/{id}/goal`, `PUT .../goal-targets`, `GET .../goal-gap`, `GET .../path`,
  `GET .../progress`, `POST .../path/preview-change` and `POST .../path/apply-change` with journey
  scope. Scope before body, CSRF on writes, expected versions, bounded bodies, typed errors, no
  private content in logs. `create_app` still mounts none of them.
  Acceptance: `uv run pytest tests/api/test_i5_profile_goal.py tests/api/test_i5_path.py -q`.
  Allowlist: `backend/roleward/api/profile.py`, `backend/roleward/api/goal.py`,
  `backend/roleward/api/routes/profile.py`, `backend/roleward/api/routes/goal.py`,
  `backend/tests/api/test_i5_profile_goal.py`, `backend/tests/api/test_i5_path.py`.

- [x] **I5.11 · Prove isolation at the new boundaries** · lane A · est 0.8 · deps: I5.10
  <sub>Done at `98bd8fd` (lane `8a8fb2f`): eight two-actor tests prove the owner-scoped profile and the seven journey-scoped operations refuse a foreign identifier exactly like an unknown one, at both the service and the transport boundary, with every counted table unchanged, no refusal body or log carrying A's material, and the profile outliving a journey deletion; nine security cases prove an unverified write is refused before the body, the cap and the surface. No real leak found. Gate: 3687 backend, pyright 0.</sub>
  Two actors: A's profile, goal, gap, path, progress, preview and apply are byte-identical to the
  unknown-id refusal for B; route and store comparisons; row counts unchanged; logs carry no skill,
  goal or profile content. Include the owner-scoped profile and the journey-scoped goal.
  Acceptance: `uv run pytest tests/invariants/test_i5_isolation.py -q`.
  Allowlist: `backend/tests/invariants/test_i5_isolation.py`, `backend/tests/security/**`.

- [x] **I5.12 · Prove the golden engine journeys for three goals** · lane E · est 1.2 · deps: I5.10, L5.03, L5.06
  <sub>Done at `e643576` (lane `b891a9a`): three journeys (role over the analysed backend-01 advert, project and new-stack over the reviewed templates, the last with a learner-added target) through `compose_i2_i4` over a migrated database, each reaching profile → goal → gap → path → plan → approval → pack → lesson → session → exposure → attempt → judgement → progress → export and restarting to identical bytes. It found three real seams rather than patching them: no operation files a first derived path (F-I5-GOLDEN-01), planning reads the analyst gap and never the goal gap (F-I5-GOLDEN-02), and `generate_plan` declares `PlanGenerationResult` while its handler returns a bare `PlanVersion` (F-I5-GOLDEN-03). 14 tests; gate 3726 backend, pyright 0. Cards: `F-GOLDEN-01/03` in flight; F-I5-GOLDEN-02 parked.</sub>
  <sub>**F-GOLDEN-03 closed as `c20f28e`** (lane `820d0a6`): `_generate_plan` publishes the `PlanGenerationResult` the catalogue registers, read from the pinned run's `result_ready` checkpoint by replay key so a retry is byte-identical, and a generated check fails any handler whose annotation cannot accept its registered model — verified to catch the original defect by reverting the annotation. 5 new tests; gate 3766 backend, 1 skipped, 4 deselected; ruff 374, mypy 181, pyright 0; migrations, schemas, openapi, fixtures clean and `verify` clean on a temporary migrated database (the local dev database is one revision behind, which is workspace state, not drift).</sub>
  <sub>**F-I5-GOLDEN-01 parked with its evidence (Q-I5-030)**: filing the first derived path collides with the store's version key and would make previews write, so it is not a repair inside one allowlist. Product consequence for CP14: a journey that has never had a change applied serves its derived path at `GET .../path` but cannot answer `GET .../path/progress` until one is applied. A follow-up card (F-PATH-FILE-01) owns the version-allocation decision.</sub>
  Through the real factory over a migrated temporary database: role goal (job advert + profile),
  project goal (template), new-stack goal (template + learner-added target). Each runs profile →
  goal → gap → path → plan → lesson → attempt → progress → export, restarts over the same file and
  serves identical JSON. If the reviewed graph/templates are `pending_review`, seed a test-accepted
  copy for the golden run and record that the product answers `not_covered` until CP14. A removed
  target stays uncovered; a self-report never demonstrates.
  Acceptance: `uv run pytest tests/invariants/test_i5_golden.py -q`.
  Allowlist: `backend/tests/invariants/test_i5_golden.py`, `evaluations/scenarios/**` (fixtures only),
  `backend/tests/conftest.py` (fixture helper only).

## Web

- [x] **W5.01 · Split the public landing route and the guarded workspace** · lane C · est 0.8 · deps: X5.02
  <sub>Done at `292b1ba` (lane `c5098eb`): public tree at `/` (`PublicShell`, landing placeholder,
  sign-in, register, not-found) and guarded tree at `/app` with every existing child; the session
  read is lazy, so `GET /` issues **zero** `/api/` requests; the `/app` prefix swept 26 files. Full
  gate green at the merge: typecheck, lint, 538 Vitest, build, `gen:api` no diff, 58 Playwright
  (including the zero-request and unknown-`/app` tests). One mechanical out-of-allowlist line in
  `SettingsDataPage.test.tsx` (the new required context member), recorded as Q-I5-002.</sub>
  Make `/` public and move the existing workspace routes under `/app`; keep the session guard's
  return-path behaviour, update the shell navigation, the not-found copy and the shell/e2e route
  table. The public route must not call `/auth/session`, a journey read or any owner-scoped query, so
  the page emits no API request and no telemetry. The landing page itself is W5.02; a minimal
  placeholder may render until then.
  Acceptance: `npm run test -- --run src/app && npm run typecheck && npx playwright test
  tests/e2e/shell.spec.ts`.
  Allowlist: `frontend/src/app/routes.tsx`, `frontend/src/components/Layout.tsx`,
  `frontend/tests/e2e/shell.spec.ts`, `frontend/src/app/App.module.css`.

- [x] **W5.02 · Build the content-first landing page** · lane C · est 1.2 · deps: W5.01
  <sub>Done as `b5b4ec3`: content-first landing page with the written ACs, one `h1`, axe 0, 375 px and no third-party embed.</sub>
  Implement US-29 with the written ACs: value proposition, how it works, evidence-not-mastery,
  privacy position, limitations, sign-in/register CTAs. No testimonials, user counts, hiring claims
  or third-party embeds; no anonymous telemetry. One `h1`, sequential headings, axe 0, 375 px,
  reduced motion, no secret or fixture text in the bundle. The visual reference is a CP14 residual.
  Acceptance: `npm run test -- --run src/features/landing && npm run build && npm run test:e2e --
  tests/e2e/landing.spec.ts`.
  Allowlist: `frontend/src/features/landing/**`, `frontend/tests/e2e/landing.spec.ts`.

- [x] **W5.03 · Build the five-step onboarding rail** · lane C · est 1.5 · deps: W5.01, X5.06
  <sub>Done as `4b68fcd`: the five-step rail with per-step validation, linked error summary, device-local draft and journey create at step 5.</sub>
  Account → goal → skills/experience → availability → review. No Save control; per-step validation,
  Back/Continue, focused linked error summary, polite step announcement, device-local state that
  survives a reload, profile commit at step 3 and journey create at step 5. No plan generation. The
  rail does not upload a CV or fetch a job URL before the journey exists; it states that a role goal's
  advert and CV are added on the goal page immediately after step 5. No orphan upload path and no
  draft table.
  Acceptance: `npm run test -- --run src/features/onboarding && npm run typecheck`.
  Allowlist: `frontend/src/features/onboarding/**`.

- [x] **W5.04 · Build the skill profile step** · lane C · est 1.0 · deps: W5.03
  <sub>Done as `2f8e73a`: the skill step with search/select, self-reported levels labelled, and a version conflict that keeps the edits.</sub>
  Search/select canonical skills, set a self-reported level, add optional experience refs, label
  every level self-reported, save the owner-scoped profile and show a version conflict without
  losing the edits.
  Acceptance: `npm run test -- --run src/features/onboarding/SkillProfileStep.test.tsx`.
  Allowlist: `frontend/src/features/onboarding/**`.

- [x] **W5.05 · Build the goal and gap page** · lane E · est 1.2 · deps: W5.03, I5.10
  <sub>Done at `a702d2d` (lane `ce37c07`): goal type/title/outcome, role-goal advert and CV through the existing intake routes with the analysis's requirement targets, template targets for project and new-stack goals, the unanalysed-advert state naming the requirement basis absent, `not_covered` as its own answer, and the gap grouped by basis and state. 11 tests including an axe pass at zero violations; new typed seam `src/api/goalGap.ts` (Q-I5-020). 671 Vitest, 76 Playwright, typecheck/lint/build/gen:api clean.</sub>
  Goal type/title/outcome, then the optional job advert/CV for a role goal through the existing
  journey-scoped intake routes, the job analysis and the resulting requirement targets; template
  targets for a project or new-stack goal; and the gap grouped by basis and state. If the advert
  exists but its analysis has not completed, show the template targets with the requirement basis
  absent rather than inventing them. Show `not_covered` honestly; no invented target.
  Acceptance: `npm run test -- --run src/features/goal/GoalPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/goal/**`.

- [x] **W5.06 · Build the gap editor** · lane E · est 1.0 · deps: W5.05
  <sub>Done at `19fd7aa` (lane `147fa69`): one versioned revision per learner action, removal copy derived from the target's basis (an employer requirement survives as uncovered; a learner-added target never claims one), a stale `409` keeps the staged change, names both versions and offers one explicit retry, and evidence is never implied to change. 20 goal tests; gate 680 Vitest, 76 Playwright, typecheck/lint/build clean.</sub>
  Add a canonical skill, remove a target, confirm the versioned revision, warn that a removed
  employer target stays uncovered, and recover from a stale 409 without discarding edits.
  Acceptance: `npm run test -- --run src/features/goal/GapEditor.test.tsx`.
  Allowlist: `frontend/src/features/goal/**`.

- [x] **W5.07 · Build the path and progress page** · lane E · est 1.2 · deps: I5.10, X5.06
  <sub>Done at `d85be96` (lane `2713a4e`): steps in the derived order with kind, prerequisites and their own state, the next step's reason from the fold, and two never-merged columns (done: minutes, activities, attempts, accepted judgements; shown: stored IDD state per skill with the line that completed work is not evidence), where a `done` step and a `practising` skill read differently and `needs_review` keeps its own row. New typed seam `src/api/pathProgress.ts` (Q-I5-023). 13 tests. Found that **no route records a step skip** — the page posts to a documented provisional path — so `F-PATH-SKIP-01` is in flight. Gate 693 Vitest, 76 Playwright.
  <sub>**F-PATH-SKIP-01 closed as `b410c89`** (lane `fa9fb58`, merged `5c795f9` first): `skip_path_step` appends exactly one `path_step_skipped` event in the transaction that reads the fold, answers the refreshed `ProgressCheck`, and is registered as `skipJourneyPathStep`; `POST …/path/steps/{step_key}/skip` is byte-identical to the address `features/path/skipStep.ts` already named. Refusals: `NOT_FOUND` for a foreign journey and an unknown step key (identical body), `STALE_VERSION`, and `POLICY_REJECTED` for a non-validate or already-skipped step; a repeat is a replay proved by an unchanged event count and a byte-identical fold. Three additive route-list pins; both artefacts regenerated (Q-I5-028). Gate: 3761 backend passed, 1 skipped; 693 Vitest; 76 Playwright; drift gates clean.</sub></sub>
  Ordered steps with kind, prerequisites, state, next step and reason; step state and skill state as
  separate columns; an explicit skip action for a validation step; a `not_covered` state; no false
  completion. Link the P.06 diagnostic entry point for a `validate` step when it exists, otherwise the
  existing assessment link.
  Acceptance: `npm run test -- --run src/features/path/PathPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/path/**`.

- [x] **W5.08 · Build the path-change preview and approval** · lane D · est 1.0 · deps: W5.07, I5.06, P.07 (or a shared component when P1 is still open)
  <sub>Done as `87986ac` (lane `93fe9df` + `e534b6c`): the panel previews a new weekly availability against the path's own pinned versions, renders added/removed/reordered steps, the minutes delta and the affected evidence and rubrics through one shared `DiffReview` (props documented for P.07 to adopt), and approves exactly the preview it showed; a `STALE_VERSION` at either stage is terminal for that diff, keeps it on screen, disables approval and offers only a re-read, and a decline sends nothing. 10 tests including axe at zero. The skip seam was reconciled to the published operation and **found the provisional seam wrong twice over**: the body omitted `path_version` (every skip would have been a 422) and it expected an event receipt where the route answers the refreshed `ProgressCheck` (every success would have thrown `INTERNAL`) — both fixed in `e534b6c`. Gate: 703 Vitest, 76 Playwright, 3761 backend, typecheck/lint/build/`gen:api` clean. **F-I5-06**: `SkillProfileStep.test.tsx::test_an_unreadable_profile_is_a_failure_with_retry_that_blocks_the_save` flaked 1 in 6 full runs and passed 12/12 isolated — a latent timing flake in an untouched feature; G5.01 watches it.</sub>
  Preview added/removed/reordered steps, minutes delta and affected evidence/rubrics; approve or
  decline; a stale expected version keeps the preview and sends nothing; declining leaves the active
  path untouched. Reuse `features/plan/RevisionDiff` from P.07 when it exists; otherwise build one
  shared `DiffReview` component and record the import so P.07 can adopt it. No second diff UI.
  Acceptance: `npm run test -- --run src/features/path/PathChange.test.tsx`.
  Allowlist: `frontend/src/features/path/**`.

- [x] **W5.09a · Mount the I5 backend surface and publish artifacts** · lane A · est 1.0 · deps: I5.10, I5.14, B5.04
  <sub>Done as `5045139` (lane `c7ddf24`) with the repair `4392493`: `create_app` composes the six goal-layer services over one store set and one loaded `GoalCatalog`, publishes `ProfileSurface`/`GoalSurface`/`CatalogService` before the includes, mounts `profile`, `goal` and `catalog` exactly once after `deletion.router`, and threads the handlers through the X5.05 `i5_handlers` seam so the live facade dispatches `get_progress`, `derive_learning_path`, `preview_path_change` and `apply_path_change`; the start-up seed runs through `seed_goal_catalog`; `openapi.json` and `generated.d.ts` are regenerated by their committed commands and both gates are clean. Five boundary tests were updated under the route-list rule; `4392493` tightened their replacement assertions from "not 404" to the session refusal for each route's own method. Gate at the merged head: 3735 backend passed, 1 skipped (platform symlink), 2 deselected; ruff check and format clean; mypy 181 files; pyright 0; migrations, schemas, openapi and fixtures clean; typecheck, lint, 693 Vitest, build, `gen:api` with no diff and 76 Playwright.</sub>
  Mount the profile, goal, catalogue and source-delete routers once; the notes paths are added to the
  already-mounted notebook router, so no second notes router exists. Update the router docstring;
  wire the goal-catalog start-up seed; regenerate `openapi.json` and `generated.d.ts`; add the
  registration, auth and CSRF tests. Merge the I2–I4 tip into the lane immediately before this card so the
  concurrent `app.py` changes are present; resolve only mechanical conflicts. This is the only card
  editing the mount/artefact files.
  Acceptance: `uv run python -m roleward.dev export-openapi --check && uv run pytest
  tests/api/test_openapi.py tests/api/test_i5_registration.py -q` and, from `frontend/`,
  `npm run gen:api && git diff --exit-code -- src/api/generated.d.ts`.
  Allowlist: `backend/roleward/api/app.py`, `backend/roleward/api/routes/__init__.py`,
  `backend/roleward/api/composition.py` (start-up seed wiring only), `backend/openapi.json`,
  `frontend/src/api/generated.d.ts`, `backend/tests/api/test_openapi.py`,
  `backend/tests/api/test_i5_registration.py`.

- [x] **W5.09b · Wire the I5 web routes and reconcile the client** · lane A · est 0.7 · deps: W5.09a, W5.03, W5.05, W5.07
  <sub>Done as `3206583` (lane `f777c57`, merged `5c795f9` first) with the repair `ddb505e`: `/app/onboarding` (session-guarded, `onComplete` → `/app/journey`), `/app/journey/goal` and `/app/journey/path` are mounted, the shell lists both new destinations, and `path.ts`, `pathProgress.ts`, `goal.ts`, `goalGap.ts`, `skillProfile.ts` take every document type from `operations[...]`/`components["schemas"]` with each path constant `satisfies keyof paths`; `progress.ts` loses only the provisional `getProgress` fold read (the fold is published at `.../path/progress`), and the API table tests gained a runtime assertion that each declared path is in the committed document. Two generated optionals are narrowed where the guards already prove them (`ProgressCheck.next_step`/`reason`, `StepProgress.reason`); `ddb505e` adds the third (`PathChangePreview.minutes_delta`) after the merge with W5.08 failed typecheck — the one semantic conflict of the wave. Gate: typecheck, lint, 711 Vitest (44 files), 76 Playwright, build, `gen:api` no diff. **F-I5-07**: `GapEditor.test.tsx::test_a_stale_revision_keeps_the_pending_edit_and_states_the_server_version` failed once under the full parallel run, then passed 9/9 isolated and on a 711/711 rerun — a latent order/timing flake; G5.01 watches it.</sub>
  Add the onboarding, goal and path routes to the guarded workspace, replace the hand-written client
  seams with the generated types where they now exist, and prove the client drift gate is clean.
  Acceptance: `npm run typecheck && npm run test -- --run src/app && npm run gen:api && git diff
  --exit-code -- src/api/generated.d.ts`.
  Allowlist: `frontend/src/app/routes.tsx`, `frontend/src/api/skillProfile.ts`, `goal.ts`, `path.ts`,
  `progress.ts`, `frontend/src/app/**`.

- [x] **W5.10 · Run the browser journey for three goals** · lane E · est 1.2 · deps: W5.09b, W5.02, W5.03, W5.08
  <sub>Done as `7c11e94` (lane `cb41fd7`): one 3,143-line spec and one contract-shaped fixture table answer 34 request paths including the notes read from the start. Nine legs pass: rail keyboard + reload, role goal with its analysed advert, project and new-stack goals, gap edit with stale recovery, path change preview/approve/decline, one assessment with progress read separately, export and journey deletion, plus a 375 px reduced-motion pass. axe is zero at every impact on 16 audited states; four refusals are tolerated by exact status and path (401 session, 404 goal, 404 skill-profile, 409 goal-targets) and every other 4xx/5xx fails the run. No `src/` change was needed. Gate: 85 Playwright, 721 Vitest, typecheck/lint/build/`gen:api` clean.</sub>
  Playwright over stubbed HTTP: rail (keyboard and reload), role goal with an advert, project goal,
  new-stack goal, gap edit, path, one assessment, progress, export, journey deletion. axe 0 at every
  impact, 375 px, no console error and no unexpected 4xx/5xx.
  Acceptance: `npm run test:e2e -- tests/e2e/i5-journey.spec.ts && npm run build`.
  Allowlist: `frontend/tests/e2e/i5-journey.spec.ts`, `frontend/tests/e2e/fixtures/**`.

- [x] **W5.11 · Mobile, responsive and reduced-motion polish** · lane D · est 0.8 · deps: W5.02, W5.07 (absorbs P.03)
  <sub>Done as `e0f9e1e` (lane `65b58ed`): eight tests at 375×812 over the landing page, the rail, the goal and gap page, the gap editor and the path page with its change panel, each behind a console gate and ending in axe at zero; no horizontal scroll, 44 px targets, keyboard operation and reduced motion asserted, with the zoom proof stated honestly (Chromium cannot page-zoom, so a 640 px 200 % proxy plus the 320 px WCAG 1.4.10 floor). The 44 px test renders each surface's largest state, not a first paint. One real defect found and fixed inside the allowlist: the rail's radio labels measured 20×20 with a 21 px label; the label now carries the target at 174×44 / 171×44 / 240×44. Gate: 93 Playwright, 732 Vitest, typecheck/lint/build clean.</sub>
  Smaller-screen tabs/drawers, 44 px targets, zoom, focus order and reduced motion on the landing,
  rail, goal, gap and path pages; axe and keyboard checks at 375 px. Start with the landing/rail
  parts and finish the goal/path parts after W5.05/W5.07 so the lane never idles. If P.03 landed,
  extend it.
  Acceptance: `npm run test:e2e -- tests/e2e/i5-mobile.spec.ts && npm run build`.
  Allowlist: `frontend/src/features/landing/**`, `frontend/src/features/onboarding/**`,
  `frontend/src/features/goal/**`, `frontend/src/features/path/**`,
  `frontend/tests/e2e/i5-mobile.spec.ts`.

- [x] **W5.12 · Restructure the notebook into a chat-first workspace** · lane C · est 2.0 · deps: W5.01
  <sub>Done as `d4da4ff`: the chat-first notebook with the lesson card, the sources/notes rail and drawers, keeping every route and action.</sub>
  Use the reference as the layout guide: the notebook becomes three columns — a shell navigation
  that keeps every existing destination reachable, a main tutor chat column, and a right rail with
  `Sources` and `Your notes`. Compare the reference's left rail with the existing top nav and keep
  the one that fits without a second navigation system; do not delete a route. The lesson is a context line plus a collapsible `LessonCard` in the chat; the lesson
  body, exercise and rubric live there, with no inline citation markers or lesson citation list.
  The card is expanded by default when the activity is assessable, so the rubric is visible before
  submission; the learner may collapse it, and the assessment action stays in the card. The
  right-rail Sources and the source inspector keep every validated passage one click away; the
  tutor's claim citations remain. Move source upload, research/selection, the source inspector and
  the plan-activity selector into drawers; move the assessment link into the lesson card. The
  composer is docked; hint/solution and mock interview become compact chat actions, not a large
  modes block. Use existing tokens/components and no visual restyling. Keyboard, axe 0, 375 px and
  reduced motion.
  Acceptance: `npm run test -- --run src/features/notebook && npm run typecheck` plus one axe pass
  on the new layout.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/components/Layout.tsx`.

- [x] **W5.13 · Build the Your notes panel** · lane C · est 0.8 · deps: I5.14, W5.12, W5.09a
  <sub>Done as `b6a6ce3` (lane `512be52` + follow-up `d49e4ce`): three note operations joined `api/notebook.ts` (create names no identifier and no version; update sends the read version and returns `STALE_VERSION` as a typed outcome) and the rail's placeholder became `NotesPanel`: it reads on mount, lists newest first, creates and edits in place, keeps the draft on a stale save with both versions and one explicit reload, labels every note private preparation that is never evidence, and offers no delete because no operation publishes one. The mount read needed the pre-authorised stub update of a new read (`notebook-layout.spec.ts`, `i2-i4-mobile.spec.ts`, `NotebookPage.test.tsx`); without it all nine notebook-layout tests saw an unstubbed `GET .../notes`. Gate: 721 Vitest (45 files), 76 Playwright, typecheck, lint, build, `gen:api` no diff.</sub>
  Add the right-rail `Your notes` panel: list the journey's notes, create or edit one, save with the
  expected version, label it private preparation and never evidence, keep the draft on a stale
  version, and show an empty state. The panel is keyboard operable and works in the 375 px drawer.
  Acceptance: `npm run test -- --run src/features/notebook/NotesPanel.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/api/notebook.ts`.

- [x] **W5.14 · Add one-click Start learning after journey setup** · lane C · est 1.2 · deps: W5.12, W5.03, I5.10, L5.06
  <sub>Done as `ded4845` (lane `bd23cb3`): one card on the journey page, mounted from the detail it already read, enabled only for a role goal (project/new-stack state the L5.06 limit); its click generates a starter plan from that journey version and approves the returned draft with `acknowledge_uncovered: false` under two fresh keys, then opens the notebook. A policy refusal, stale outcome or failure announces its code and opens the plan page with nothing further written or retried. 9 card tests; the goal-kind read needed the pre-authorised stub update in `shell.spec.ts`, `i1-journey.spec.ts` and `i2-i4-journey.spec.ts` (no assertion changed). Gate: 732 Vitest (46 files), 85 Playwright, typecheck/lint/build/`gen:api` clean.</sub>
  After the rail's step 5 or a saved journey, show one explicit `Start learning` action. It generates
  a starter plan for the current goal, polls the existing operation, approves the plan under the
  click, and routes to the notebook with the first assessable activity. The click is the approval;
  the full plan page remains available. The backend role goal uses the existing planner asset; the
  CUDA/game role, project and new-stack goals enable the action only when L5.06 is merged. A generation or approval failure shows
  the plan page with the recoverable error and writes nothing.
  Acceptance: `npm run test -- --run src/features/journey/StartLearning.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/journey/**`, `frontend/src/features/onboarding/**`,
  `frontend/src/api/plans.ts`.

## Beta readiness

- [x] **B5.01 · Implement retention purge jobs** · lane D · est 1.0 · deps: X5.07
  <sub>Done as `4a6176f`: `purge-retention` with an injected clock, dry-run and per-journey transactions; no scheduler.</sub>
  Add a `purge-retention` developer command with an injected clock, dry-run and per-journey
  transaction: journey content older than 90 days after last activity, telemetry files older than
  30 days, backup files older than 14 days. Idempotent; no private payload in the log; a failed purge
  writes nothing for that journey.
  Acceptance: `uv run pytest tests/invariants/test_i5_retention.py -q`.
  Allowlist: `backend/roleward/dev/retention.py`, `backend/roleward/dev/cli.py`,
  `backend/tests/invariants/test_i5_retention.py`.

- [x] **B5.02 · Cover the owner profile in account deletion** · lane D · est 0.7 · deps: X5.04
  <sub>Done as `2d143de`: account deletion removes the profile, goals, path and progress; journey deletion leaves the profile.</sub>
  Account deletion removes every `skill_profiles` row, every `goals` row and every path/progress
  projection in the same transaction, and the receipt counts them. Journey deletion leaves the profile
  and removes the journey's goal and path. A foreign profile is denied identically.
  Acceptance: `uv run pytest tests/invariants/test_i5_deletion.py tests/invariants/test_i4_account_deletion.py -q`.
  Allowlist: `backend/roleward/engine/runtime/deletion.py`,
  `backend/roleward/adapters/persistence/deletion.py`,
  `backend/tests/invariants/test_i5_deletion.py`,
  `backend/tests/invariants/test_i4_account_deletion.py` (direct count assertions only).

- [x] **B5.03 · Add the backup and restore drill** · lane D · est 0.8 · deps: B5.01
  <sub>Done at `7095e2a` (merged earlier; the row was never ticked): `dev/backup.py` copies with `VACUUM INTO`, verifies integrity, foreign keys, the Alembic revision and one row count per family, and `--restore-drill` proves the copy from a temporary path; receipt `docs/evidence/i5/cp15/backup-drill.md`.</sub>
  Add a `backup` developer command using `VACUUM INTO`, a restore drill into a temporary path, a
  `PRAGMA integrity_check`, a migration check and a row count. Document the manual drill and the
  14-day expiry relationship. No scheduler.
  Acceptance: `uv run pytest tests/invariants/test_i5_backup.py -q`.
  Allowlist: `backend/roleward/dev/backup.py`, `backend/roleward/dev/cli.py`,
  `backend/tests/invariants/test_i5_backup.py`, `docs/privacy/data-inventory.md` (direct statement only).

- [x] **B5.04 · Build journey deletion and source deletion** · lane D · est 1.2 · deps: X5.05
  <sub>Done at `f941270` (lane `bb2acf4` + `0b8e06a`): `delete_source` joins the catalogue with a v4 result document, the adapter removes one source's payload, passages and FTS rows without touching evidence, and the settings page mounts the journey danger zone with the typed confirmation, expected versions and the receipt. 8 api tests; the browser gate the lane never ran was repaired at `c747b01` (Q-I5-017).</sub>
  Add the journey danger zone to the web settings/data page (typed confirmation, expected version,
  pending/error/complete states) and the missing `DELETE /journeys/{id}/sources/{source_id}` route:
  expected version, source payload and passages/FTS removed, future retrieval excluded, historical
  citations honestly unavailable, no evidence deletion. Route stays unmounted until W5.09a.
  Register the `delete_source` operation in the same card.
  Acceptance: `uv run pytest tests/api/test_i5_source_delete.py -q && npm run test -- --run
  src/features/settings/JourneyData.test.tsx`.
  Allowlist: `backend/roleward/api/intake.py`, `backend/roleward/api/routes/inputs.py`,
  `backend/roleward/engine/runtime/deletion.py`,
  `backend/roleward/engine/runtime/operation_registry.py`,
  `backend/tests/api/test_i5_source_delete.py`, `frontend/src/features/settings/**`.

- [x] **B5.05 · Implement operational URL source acquisition** · lane D · est 1.2 · deps: B5.04
  <sub>Done at `17d8d86` (lane `05801ba`): `HttpSourceAcquisition` behind the existing port over an injected httpx transport, resolver, clock and instant source; the T23 gate runs on the submitted locator and on every redirect hop, every resolved address is checked, 3 hops / 512 KiB / 10 s caps, an Accept-only header set, and the closed refusal kinds unchanged. 58 tests, no socket in the default suite; whole gate 3670 backend, pyright 0.</sub>
  Add `HttpSourceAcquisition` behind the existing `SourceAcquisition` port: HTTPS only, the existing
  URL safety gate, redirect revalidation, DNS/IP private-address refusal, byte/time caps,
  content-type allowlist, no cookies/auth headers and no script execution. Mocked-HTTP tests; no
  socket opened in the default suite; a blocked or changed URL returns the paste fallback.
  Acceptance: `uv run pytest tests/adapters/test_i5_source_http.py tests/api/test_i5_url_intake.py -q`.
  Allowlist: `backend/roleward/adapters/source_http.py`, `backend/roleward/api/intake.py`,
  `backend/tests/adapters/test_i5_source_http.py`, `backend/tests/api/test_i5_url_intake.py`.

- [x] **B5.06 · Add the fail-closed document scanner port** · lane D · est 0.8 · deps: X5.04
  <sub>Done as `7349fe6`: the fail-closed scanner port and verdict gate; the deployed binary stays a CP15 residual.</sub>
  Add a `DocumentScanner` port and a scanner-verdict gate that refuses when no scanner is configured
  or the verdict is not an identity-matched clean result. Provide a deterministic fake for tests and
  a documented operational adapter seam; never execute document content. The deployed scanner binary
  is a CP15 residual.
  Acceptance: `uv run pytest tests/invariants/test_i5_scanner.py -q`.
  Allowlist: `backend/roleward/engine/ports/pdf_preview.py`, `backend/roleward/adapters/pdf_preview.py`,
  `backend/tests/invariants/test_i5_scanner.py`.

- [x] **B5.07 · Complete the search rights registry and quotas** · lane D · est 1.0 · deps: X5.07
  <sub>Done as `6722d96`: the provider registry with rights, attribution and quotas, the Brave alias, and a 429 or missing key degrading to `limited`.</sub>
  Add a provider registry with per-provider rights/licence, attribution, quota and refresh policy;
  accept the `BRAVE_API_KEY` alias when `ROLEWARD_SEARCH_API_KEY` is blank; keep `pending_review`
  rights visible; a 429 or missing key degrades to `limited`, never a paid fallback. Prove both key
  names select Brave and that no key, prefix or length reaches a log or error. No new vendor.
  Acceptance: `uv run pytest tests/adapters/test_i5_search_registry.py tests/invariants/test_i5_search_rights.py -q`.
  Allowlist: `backend/roleward/adapters/search/**`, `backend/roleward/api/settings.py`,
  `backend/roleward/engine/contracts/research.py`,
  `backend/tests/adapters/test_i5_search_registry.py`,
  `backend/tests/invariants/test_i5_search_rights.py`.

- [x] **B5.08 · Add the local production shape** · lane E · est 1.0 · deps: X5.05 (stretch)
  <sub>Done at `b32f7ad` (lane `0fde7c9`): multi-stage API `Dockerfile`, `web.Dockerfile` +
  `nginx.conf`, `compose.yaml` (api, migrate, web, one volume), `/healthz` healthcheck,
  `deploy/README.md` and three `ROLEWARD_DEPLOY_*` entries in `.env.example`. Proven without a
  daemon: `docker compose config` resolves, `roleward.api --check` exits 0, `/healthz` answered 200,
  `npm run build` + `vite preview` served the index. **No image was built** — the daemon is down,
  and the README records that.</sub>
  Add `deploy/Dockerfile` (multi-stage API), `deploy/compose.yaml` (API, migrate, nginx-served
  `dist`), a `/healthz` health check, a `.env.example` and a documented run. No cloud, TLS, domain,
  Postgres or worker decision. If Docker is unavailable, the card proves the Dockerfile/compose
  syntax and the documented local commands and records the limitation.
  Acceptance: `docker compose -f deploy/compose.yaml config` (or the documented syntax check) and a
  local `/healthz` smoke.
  Allowlist: `deploy/**`, `.env.example`, `README.md` (direct run instructions only).

- [x] **B5.09 · Write the beta operations pack** · lane E · est 0.8 · deps: B5.01, B5.03
  <sub>Done as `49d6804`: the beta operations pack with runbook, rollback, incident response, retention schedule and the open limitations.</sub>
  Runbook, rollback, incident response, support/tester feedback, analytics plan (no anonymous
  tracking), retention schedule, backup drill and the open limitations (provider purge, backup
  expiry, hosting, real data). No claim that a deployed purge exists. Write the sections that do not
  depend on retention/backup first and finalize them after B5.01/B5.03; the pack never waits to start.
  Acceptance: `docs/evidence/i5/cp15/operations.md` linked from the CP15 README.
  Allowlist: `docs/evidence/i5/cp15/**`, `docs/privacy/**`, `README.md` (direct run instructions only).

- [x] **B5.10 · Build the grounding benchmark harness** · lane E · est 1.2 · deps: none (build against the current corpus; L5.04 extends it)
  <sub>Done at `2cd4c9f` (lane `2758296`): `Metric`/`BenchmarkReport`, seven pure scorers across
  eight metric rows, the atomic writer and `python -m roleward.dev.benchmark`. The smoke run reports
  12 reviewed / 1 pending labels, seven of eight metrics measured with denominators
  (retrieval.recall_at_5 19/19 with 5 excluded, plan.feasibility 8/8, extraction 4/4, provenance 4/4,
  citation structure 1/1, assessment agreement 2/3, critical false pass 3/3) and `citation.support`
  honestly unmeasured (0/0, one unjudged). Two findings for CP14: F-I5-BENCH-01 (the aggregate rule
  and one pending label disagree) and F-I5-BENCH-02 (no reviewed support judgement exists). Repair
  `43ffaa4` kept the harness off the annotations path and took pyright to 0.</sub>
  Add deterministic scorers for requirement extraction precision/recall, provenance coverage,
  retrieval recall@5, citation structural validity/support, plan feasibility, assessment agreement
  and critical false passes. Read the reviewed and pending labels separately; report denominators,
  failures, cost and latency. No model-as-judge loop; no live call in the harness. The full 12-pack
  corpus arrives with L5.04; B5.11 runs the report after both.
  Acceptance: `uv run pytest tests/invariants/test_i5_benchmark.py -q`.
  Allowlist: `backend/roleward/dev/benchmark.py`, `evaluations/benchmark/**`,
  `backend/tests/invariants/test_i5_benchmark.py`.

- [x] **B5.11 · Run the benchmark and record the report** · lane B · est 1.0 · deps: B5.10
  <sub>Done as `ef4bb6f`: `docs/evidence/i5/cp14/grounding.{json,md}` record the fixture-corpus run with reviewed and pending labels separated, every measured metric with its denominator, `citation.support` honestly unmeasured, and the sample's limits; F-I5-BENCH-01/-02 are carried in the report. Re-run in the final gate by `tests/invariants/test_i5_benchmark.py`.</sub>
  Run the harness over the fixture corpus and write `docs/evidence/i5/cp14/grounding.json` plus a
  readable summary: scope, counts, reviewed vs pending labels, every metric with its denominator,
  failures, cost/latency where measured, and the limits of the sample. If L5.04 is incomplete, run
  against the available corpus and record the shortfall explicitly; do not wait. No unrun metric and
  no claim of statistical significance.
  Acceptance: `uv run python -m roleward.dev.benchmark --report docs/evidence/i5/cp14/grounding.json`
  and the report exists with no secret or private text.
  Allowlist: `docs/evidence/i5/cp14/**`, `evaluations/benchmark/**`.

- [x] **B5.12 · Run the bounded live grounding smoke** · lane B · est 0.8 · deps: B5.11 (opt-in)
  <sub>Done as `d24063c` (lane `63b7feb`): one opt-in journey record, `provider_family: free` with `configured_family: brave` beside it because no Brave credential was present; one search answered 10 hits (19 dropped, `mdn:malformed_response`), one extraction gave 16 passages, the answer committed with 3/3 citations resolved, spend 70 + 5,829 = 5,899 µUSD and the ledger left at 29,982,997. The receipt carries no key, prompt or answer text and its own sanitiser scan passes. The root `.env` is absent here, so the run supplied the five documented variables explicitly; **the Brave arm stays unproved** and the default 1,500-token completion ceiling for some tasks is recorded for CP14 (Q-I5-029). Gate: 3761 backend passed, 1 skipped, 4 deselected (the two live tests are opt-in); ruff, mypy, pyright and the drift gates clean.</sub>
  One opt-in live run with the configured family (Brave when the key is present, otherwise the free
  composite): one goal with a missing facet, one search, one extraction and one cited answer, plus a
  model smoke if the ledger permits. Record `provider_family`, queries, source snapshots, rights,
  tokens, micro-USD and any partial. A timeout, 429 or ledger refusal records a partial and does not
  fail the lane. A Brave run that falls back to free is recorded as `free`, never as `brave`. No key,
  prompt or response text in the record.
  Acceptance: from `backend/`, `ROLEWARD_ALLOW_NETWORK=1 uv run --env-file ../.env pytest -m live
  tests/live/test_i5_grounding.py -q` (the root `.env` selects live/brave) and a sanitiser scan over
  the evidence; the record names `provider_family`.
  Allowlist: `backend/tests/live/test_i5_grounding.py`, `docs/evidence/i5/cp14/**`.

- [x] **B5.13 · Write the E0 release-readiness report** · lane B · est 0.8 · deps: B5.11
  <sub>Done as `099b564`: the E0 release-readiness report with every gate as pass/fail/partial and no deployed or real-data claim.</sub>
  Consolidate the benchmark, the live smoke, the invariant suites, the known limitations and the
  decisions into the I5-05/E0 report. State every gate as pass/fail/partial with its evidence. Do not
  claim a deployed or real-data gate.
  Acceptance: `docs/evidence/i5/cp14/release-readiness.md` linked from the CP14 README.
  Allowlist: `docs/evidence/i5/cp14/**`.

## Golden, regression and close

- [x] **G5.01 · Run the full regression and drift gates** · lane A · est 0.8 · deps: W5.09a, B5.04
  <sub>Done as `83538bb`: `docs/evidence/i5/cp14/regression.md` records 3779 backend tests, 1 platform skip, 4 live deselected, the five drift gates, 734 Vitest, 98 Playwright, the `gen:api` no-diff and a clean bundle scan at head `0d02e7f`; the deployed checks are CP15 limitations.</sub>
  Run every plan §10 command from a clean shell and a temporary database; include the P1 suites
  (`test_i5_plan_revision.py`, `test_i5_tutor_modes.py`, `test_i5_diagnostic.py` and
  `RevisionDiff.test.tsx`) when merged; include the S6-04-equivalent local checks (prompt injection,
  two-actor denial, accessibility, 375 px and browser regression) and record any deployed-only check
  as a CP15 limitation. Record exact counts, skips, advisories and exit codes; re-run the bundle
  secret scan. Repair only regressions this milestone introduced; record pre-existing issues.
  Acceptance: the receipt is committed under `docs/evidence/i5/cp14/`.
  Allowlist: `docs/evidence/i5/cp14/**`.

- [x] **G5.02 · Prove two-actor isolation across every new boundary** · lane D · est 0.8 · deps: I5.11, B5.04
  <sub>Done as `4dcc6a5` (lane `d62d4a9`): 16 isolation tests (was 8) seed A three journeys with notes, two indexed sources and an attempt, serve the six routers over one composition, and add the note, source, journey-deletion and account-deletion probes; `tests/security` grew to 73 with the three note paths in the unsafe matrix and the oversize gate. 17 denial rows are identical to the unknown-id response in status, body and headers with row counts unchanged; logs carry no content. One honest limitation is recorded: the account route addresses its target only from the session, so that boundary is a body-member refusal plus a no-path-parameter assertion, not a foreign-vs-unknown pair. Gate: 3747 backend passed, 1 skipped, 2 deselected; ruff, format, mypy 181 files, pyright 0; four drift gates clean.</sub>
  Two accounts, two goals, complete material for A: profile, goal, gap, targets, path, preview,
  apply, progress, source delete and account delete. Every denial equals the unknown-id response in
  status, body and headers; row counts unchanged; logs carry no content.
  Acceptance: `uv run pytest tests/invariants/test_i5_isolation.py tests/security -q`.
  Allowlist: `backend/tests/invariants/test_i5_isolation.py`, `backend/tests/security/**`.

- [x] **G5.03 · Prove the golden backend journey and deletion** · lane A · est 1.0 · deps: I5.12, B5.02
  <sub>Done as `0dc48f1` (lane `7eac15f`, merged after `7c11e94`): seven mounted-route tests drive all three goals, a restart and both deletions through `create_app`'s own routes with the session cookie and CSRF. The role journey states its goal, applies one reviewed availability change and reads gap, path, progress, export and the download; the project and new-stack journeys reach goal, gap and path and are refused progress (F-I5-ASSETS-01); the restart compares bytes for all three; journey deletion removed 1 journey, 2 goals, 2 plan documents, 4 projections, 38 records and 8 replay keys while the profile stayed byte-identical, and account deletion removed the profile plus 2 goals, 1 journey, 4 projections, 1 account and 1 session while the shared catalogue's 45 rows and served bytes stayed unchanged. Receipt `docs/evidence/i5/cp14/golden.md`. Gate: 3773 backend, 1 skipped, 4 deselected; ruff 374, mypy 181, pyright 0; fixtures clean. **F-I5-GOLDEN-01 is worse than the parked note said**: `apply_path_change` also answers `NOT_FOUND` without a stored current path, so a fresh journey cannot apply its first change either; the role journey files it through the bound adapter, and `F-PATH-FILE-01` closed it as `411a765`.</sub>
  Role, project and new-stack goals through the mounted routes; restart; identical results; journey
  deletion removes the goal/path; account deletion removes the profile; the shared catalogue is
  unchanged. Include `gameplay-01` if L5.05 landed.
  <sub>**F-PATH-FILE-01 closed as `411a765`** (lane `4a0566f`): the unpinned `GET .../path` now files
  the version it derives, so a fresh journey holds a stored path and can preview, approve and
  read progress; a pinned read and a refusal file nothing, a repeat at the same pins returns the
  stored row byte-identically, and a derivation at new pins is filed at `current.version + 1`.
  `SkillPathStore`/`StoredSkillPath` moved to `engine/ports/paths.py` to break the import cycle,
  one adapter serves both path services, and previews still write nothing (the I5.06 clock and
  write-nothing tests stay green). The handler wiring lives in `api/app.py`, not
  `api/composition.py` as the card said — the allowlist deviation is recorded. Gate: 3779
  backend, 1 skipped, 4 deselected; ruff 375, mypy 182, pyright 0; four drift gates clean.</sub>
  Acceptance: `uv run pytest tests/invariants/test_i5_golden.py -q && uv run python -m roleward.dev
  check-fixtures`.
  Allowlist: `backend/tests/invariants/test_i5_golden.py`, `docs/evidence/i5/cp14/**`.

- [x] **G5.04 · Run the browser golden, axe and 375** · lane C · est 1.0 · deps: W5.10
  <sub>Done as `6ee7066` (lane `3928e6a`): five tests over the shared I5 fixture — a keyboard-only walk (36 stops, 0 missing focus indicators), 17 axe states at zero violations with no filter, the 375 px reduced-motion leg (14 states, scrollWidth = clientWidth = 375, 0 moving elements), the assessment/export/deletion legs, and a guard that proves the console gate by provoking a real console error, an uncaught error and a 501. An opt-in `E2E_CAPTURE=1` run wrote 24 PNGs (largest 71.0 KB, 1,050.5 KB total) plus `manifest.json` and `browser-golden.md`, with the tree unchanged on a plain run. Gate: 98 Playwright, 732 Vitest, typecheck/lint/build/`gen:api` clean. **Two defects found and reported, not fixed (outside the card's allowlist): F-I5-08** — heading-order (moderate) on the rail's skills step with one selected skill and on its review step, states no earlier axe test audited; **F-I5-09** — the journey form's native date input loses its focus ring on its fourth sub-field. Both are **closed as `2b1eaaf`**: the rail's selected-skill title and its four review headings are now `h3` under the step's `h2` with every id and accessible name kept, and the date field's wrapper outlines on `:focus-within` so all four Chromium sub-fields show it. The audit grew to 19 states at zero violations and the keyboard leg tabs the date sub-fields; each new test was proved to fail on the old markup. Gate: 734 Vitest, 98 Playwright, typecheck/lint/build clean.</sub>
  The full browser journey with axe 0 at every impact, keyboard-only path, 375 px and reduced motion;
  landing, rail, goal, gap, path, change and deletion. Capture sanitised screenshots.
  Acceptance: `npm run test:e2e -- tests/e2e/i5-journey.spec.ts tests/e2e/i5-mobile.spec.ts && npm run build`.
  Allowlist: `frontend/tests/e2e/**`, `docs/evidence/i5/cp14/**` (sanitised artefacts only).

- [x] **G5.05 · Reconcile the ledger, decisions, privacy and handoff** · orchestrator · est 0.8 · deps: G5.01, G5.02, G5.03, G5.04
  <sub>Done as this change: every merged card in this ledger names its merge commit and the gate that proved it; the four wave checkpoints are closed with their evidence; `docs/backlog-status.md` gains the I5 merge table and residuals; `docs/decisions/index.md` records the I5 close-out decisions; `docs/privacy/data-inventory.md` is corrected where the milestone changed the facts (source deletion, minted observations, the notes category, the manual purge) and `tasks/handoff-i5.md` is rewritten with the owner gates left open and every limitation named. CP14 and CP15 stay unchecked: they are the owner's reviews.</sub>
  Update `docs/backlog-status.md` with every card's commit and evidence, the I5 rows and residuals;
  update the decision index, the data inventory with the profile/goal/path categories and the
  handoff. Record every `parked: owner` item. No unrun command claimed.
  Acceptance: `git diff --check`; every checked card names its commit and command; the handoff lists
  the next ready card and every open limitation.
  Allowlist: `docs/backlog-status.md`, `docs/decisions/**`, `docs/privacy/**`, `tasks/todo.md`,
  `tasks/handoff-i5.md`.

## Checkpoints

- [x] **Wave 0 checkpoint · Internal** — v4 contracts export clean; `0005`→`0006` round-trip; the ten
  <sub>Closed internally: `9772768` baseline receipt: v4 contracts export clean, `0005`→`0006` round-trip, the ten operations bound, the client seams compile, the graph and templates load with a hash.</sub>
  operations bound; the client seams compile; the graph/templates load with a hash; baseline green.
- [x] **Wave 1 checkpoint · Internal** — profile/goal/gap services and the path/progress services pass
  <sub>Closed internally: `143a66d`: profile/goal/gap and path/progress services pass their focused suites, retention/backup/URL/scanner pass, the rail and landing pages are axe 0.</sub>
  focused suites; retention/backup/URL/scanner pass; the rail and landing pages axe 0.
- [x] **Wave 2 checkpoint · Internal** — routes mounted once; OpenAPI/client drift clean; golden
  <sub>Closed internally: `5045139` + `4dcc6a5` + `7eac15f`: routes mounted once, OpenAPI and client drift clean, golden engine and mounted journeys, isolation at every new boundary, full backend gate.</sub>
  engine + browser journeys; isolation at every new boundary; full backend gate.
- [x] **Wave 3 checkpoint · Internal** — benchmark report with denominators; live smoke partial or
  <sub>Closed internally: `ef4bb6f` + `d24063c` + `099b564` + `83538bb`: benchmark with denominators, the bounded live smoke, the release-readiness report, the full regression and the CP14 pack.</sub>
  complete; release-readiness report; full regression; CP14 pack.
- [ ] **CP14 · Goal layer and E0 evidence · Owner** — Owner reviews the goal layer, the conditional
  <sub>**Pending owner review.** Pass or partial: the goal layer, the mounted surface, the golden journeys, isolation, the regression receipt and the E0 reports. Partial: the visual reference (the landing page is content-first; the CP14 screenshot package is the baseline), `citation.support` unmeasured, and a project/new-stack goal cannot reach a plan (F-I5-ASSETS-01).</sub>
  seed acceptance, the landing page visual and the benchmark; records pass/partial.
- [ ] **CP15 · Beta readiness · Owner** — Owner reviews retention/backup/QA/runbook and the open
  <sub>**Pending owner review.** Pass or partial: retention/backup/QA/runbook and the local production shape. Open: cloud hosting, TLS, domain, managed database, provider purge, backup expiry, the deployed scanner and real-data enablement.</sub>
  hosting/provider/real-data decisions.

## Ready queues (for a blocked lane)

| Lane | Queue |
|---|---|
| A | I5.09 → I5.13 → I5.11 → I5.14 → G5.01 → W5.09a → G5.03 |
| B | L5.04 → L5.06 → B5.11 → B5.12 → B5.13 |
| C | W5.12 → W5.09b → W5.13 → W5.14 → W5.11 |
| D | B5.07 → B5.06 → B5.05 → B5.01 |
| E | B5.10 → B5.08 → B5.09 → W5.05 → L5.05 |

## Parked: owner

- **Cloud hosting, TLS, domain, managed database, multi-worker** — CP15 decision; B5.08 is local only.
- **Provider-side purge and backup expiry** — CP15; B5.09 records the limitation.
- **Real-data enablement (D-3…D-7)** — no real CV, advert or answer enters I5.
- **Landing page visual reference and brand assets** — CP14 review; W5.02 is content-first.
- **Final seed acceptance** — conditional at CP14; the owner may revoke and the gap/path then answer
  `not_covered`.
- **Goal templates beyond the three seeded domains** — a new owner-approved knowledge card.
- **Budget increase for live work** — the $30 cap stands.

## Follow-up cards (not dispatched in I5)

- A server-side `JourneyDraft` for cross-device onboarding resume.
- Multiple concurrent goals and goal switching.
- A P1 residual only if P.04–P.07 cannot land before I5; otherwise the shared diff/approval and
  diagnostic are already in place.
- E1 graph A/B, E2 semantic/temporal memory, L5-02 vector comparison.
- US-19–US-23 P2 stories.
