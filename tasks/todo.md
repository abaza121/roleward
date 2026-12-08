# Roleward I2–I4 task list (combined milestone)

**Status:** active task list for milestone `milestone-i2-i4`, reconciled 2026-12-06 at `e67b769`.
I1 is closed at CP10; its task list remains in git history on `milestone-I1`. This list replaces it.
The plan is [tasks/plan.md](plan.md). CP11 is the dispatch gate and has passed; waves 0–4 are complete
in code and gates and wave 5 is part-done. A card is `[x]` only when it is merged and its acceptance
ran; the evidence is the card's own recorded count or the CP13 receipt row named beside it.

**How to read a card.** Each card is one worker session and one logical commit. `est` is agent
wall-clock, calibrated on I1 actuals, not human effort; the human backlog baseline remains the
Delivery Backlog. A card is checked only after its acceptance passes **in the integration worktree**,
not when a worker reports success. A card that needs a path outside its allowlist, or more than five
production paths, returns to the orchestrator; only the owner grants an exception. No card may touch
`reference/`, weaken a test, add an unapproved dependency, make a live call outside the LIVE/SEARCH cards or
their ledgers, or handle real personal data.

**Commit and merge rules.** Imperative subject, sentence case, no trailing period, 72 characters or
fewer, no milestone or task identifier. One logical change per commit. Merge with `--no-ff` only after
reading the report, checking the diff paths and re-running the acceptance. Re-run the full backend
gate at every wave close.

**Style and evidence.** Every card follows `AGENTS.md`: multiline docstrings with contract sections,
typed boundaries and no bare `Any`, no `print` outside a CLI, explicit exception types, synthetic
deterministic fixtures, tests named for the behaviour they prove, and no skipped or deleted test to
reach green. A card is not done until its commit exists, its acceptance ran in the integration tree
and its evidence is recorded in the ledger.

- [x] **CP11 · Entry · Owner** — The owner records I1 CP10 as passed. O-1…O-6 are answered in plan
  §6.3/§14: I1 closed first, all P0 rows, P1 after CP13, Deploy/GLM live with a $30 cap, full local
  deletion/export, full streaming/evidence, and no morning cutoff. Baseline green. No dispatch before
  this.
  **Done 2026-12-05 (owner):** `b79a4eb` signs the gate. The
  [CP11 record](../docs/evidence/i2/cp11/README.md) carries the baseline at `6305ba9`:
  `uv run pytest -q` → 1739 passed / 1 platform skip and `npm run test -- --run` → 243 passed, with the
  four lane heads and the owner approvals recorded there.

## Wave 0 — Preflight and foundations

- [x] **X.01 · Verify I1 CP10 and reconcile the ledger** · lane A/orchestrator · est 0.5 · deps: CP11
  Confirm the owner's CP10 record, that I1.33–I1.36 are merged and that CLEANUP-I1 is either merged or
  explicitly deferred. Do not carry I1 cards into I2. Repair the F-15/F-16 merge fragments in
  `docs/backlog-status.md`; do not rewrite the I1 evidence.
  Acceptance: `git status --short` clean; every I1 card has a commit and CP10 evidence;
  `docs/evidence/i1/cp10/README.md` exists and names the evidence.
  **Done 2026-12-05 (orchestrator):** `3f2a5b0`; `git status --short` is clean, I1.33–I1.36 and
  CLEANUP-I1 all read `done` in the I1 ledger with worker and merge SHAs, the CP10 record carries the
  owner's pass, and the two stale merge fragments that gave F-15 and F-16 a fourth table cell are
  removed. No I1 evidence was rewritten.
  Allowlist: `docs/backlog-status.md`, `docs/evidence/i1/**`, `tasks/plan.md`, `tasks/todo.md`,
  `tasks/handoff-i1.md`.

- [x] **X.02 · Record the combined branch and reset the four lanes** · orchestrator · est 0.2 · deps: X.01
  Confirm the current branch is `milestone-i2-i4` from the I1 tip, fast-forward every idle lane, and
  record the baseline: commit, branch, test counts, gate results, Orca run and lane heads. Reuse
  the four existing worktrees (`comber`, `oystercatcher`, `skate`, `terrapin`) or four fresh ones; never
  exceed four workers.
  Acceptance: `git worktree list`, `git -C <lane> diff --stat milestone-i2-i4` empty for every lane,
  baseline receipt committed under `docs/evidence/i2/cp11/`.
  **Done 2026-12-05:** `5b66e8c`. The [CP11 record](../docs/evidence/i2/cp11/README.md) carries the
  baseline at `6305ba9`, the backup refs and the four lane heads, each clean with an empty
  `git diff --stat milestone-i2-i4`.
  Allowlist: `docs/evidence/i2/cp11/**`, `.orca/state.json` (orchestrator only).

- [x] **X.03 · Freeze the I2–I4 public contracts** · lane A · est 1.5 · deps: X.02
  Add the planning, rubric, lesson, session, attempt, evaluation, observation, projection, readiness,
  export, deletion and live-spend models named in plan §7.1. Register every new schema in the manifest;
  keep every existing v1 file byte-identical and do not invent a v2 document. Add one contract test
  module that pins the invariants (unique criteria, rubric before attempt, exact excerpt type,
  projection vocabulary, export sections, deletion receipt, micro-USD spend arithmetic).
  Acceptance: `uv run python -m roleward.dev export-schemas --check && uv run pytest
  tests/contract/test_i2_i4_contracts.py -q`.
  **Done 2026-12-05:** `8140227` (merge `432c917`). Fifty additive `schema/v3` documents with every
  v1/v2 file byte-identical, recorded in the [Internal 0 gate](../docs/evidence/i2/internal-0/README.md);
  receipt row 8 (`export-schemas --check`) is clean at the milestone head.
  Allowlist: `backend/roleward/engine/contracts/**`, `backend/roleward/engine/contracts/schema/v2/**`,
  `backend/tests/contract/test_i2_i4_contracts.py`, `backend/tests/contract/test_schema_drift.py`
  (direct v2 inventory assertions only).

- [x] **X.04 · Add revision 0005 and register the record types** · lane A · est 1.0 · deps: X.03
  Add the single migration from plan §7.2: plan documents, lessons, notebooks, passages/FTS5,
  projections, deletion receipts, the spend ledger, run lease/attempt columns and journey plan
  pointers. Register the additive `RecordType` members. Tutor turns and exposure events stay in
  `events`; do not add a conversation table. Prove empty and `0004` databases reach `0005`, FTS5
  builds, scope columns are present and the downgrade is clean.
  Acceptance: `uv run pytest tests/persistence/test_migrations.py
  tests/persistence/test_i2_i4_schema.py -q && uv run python -m roleward.dev check-migrations`.
  Allowlist: `backend/migrations/versions/0005_i2_i4_derived.py`, `backend/roleward/adapters/persistence/**`,
  `backend/roleward/engine/ports/store.py`, `backend/tests/persistence/**`, `backend/roleward/dev/**`
  (migration helpers only).
  **Done 2026-12-05:** `2d12cf3` (merge `9e269ed`). Seven tables, the FTS5 index with three
  maintenance triggers, eight indexes, eight additive columns and seven record types. 37 persistence
  tests, `check-migrations` clean with 5 revisions, OpenAPI and schema exports clean. Three paths
  outside the card allowlist were reviewed and taken as mechanical consequences of the deliverable:
  `migrations/env.py` (FTS5 autogenerate filter), `migrations/manifest.json` (the hash
  `check-migrations` requires) and the regenerated `openapi.json` (RecordType widened). Consequence:
  `frontend/src/api/generated.d.ts` is stale until X.10 regenerates it; that is expected, not a
  regression, and the client was deliberately not edited outside its owning card.

- [x] **X.05 · Add the operation catalogue, telemetry and settings** · lane A · est 0.8 · deps: X.04
  Register the sixteen operations from plan §7.3 with strict payload/result models and one composition
  module. Add the closed domain-event vocabulary and allowlisted keys, plus validated settings for
  lease duration, attempt cap, retrieval ceiling, per-owner budget counters, live model mode, Deploy
  base URL/model, `ROLEWARD_LIVE_BUDGET_USD=30`, the $30 ledger cap, and the search settings
  (`ROLEWARD_SEARCH_MODE`, `ROLEWARD_SEARCH_PROVIDER`, optional `ROLEWARD_SEARCH_API_KEY`, timeout and
  query/source caps). No route mounting.
  Acceptance: `uv run pytest tests/test_facade.py tests/contract/test_i2_i4_operations.py -q &&
  uv run python -m roleward.dev export-schemas --check`.
  Allowlist: `backend/roleward/engine/runtime/operation_registry.py`, `backend/roleward/api/composition.py`,
  `backend/roleward/api/telemetry.py`, `backend/roleward/api/settings.py`, `.env.example`,
  `backend/tests/contract/test_i2_i4_operations.py`.
  **Done 2026-12-05:** `d612739` (merge `a4cfd00`). Sixteen operations with strict payload/result
  models and one composition seam, the closed domain-event vocabulary, and validated runtime, live and
  search settings with the $30 cap not raiseable by configuration. 88 focused tests in the integration
  tree, schema export clean. Deliberate deviation: the Deploy base URL and model are documented empty
  constants, not defaults, so fixture mode cannot contact a provider; the live-mode fail-fast test
  requires an explicit endpoint and model. Deferred to their owning cards: X.10 mounts the surface,
  handlers emit the new events, X.11 enforces the per-owner ceilings, LIVE.02 enforces the ledger.

- [x] **LIVE.01 · Implement the Deploy live gateway** · lane D · est 1.5 · deps: X.03, X.05
  Add `adapters/llm/live.py` behind the existing `ModelGateway` port: OpenAI-compatible Chat
  Completions over the already-pinned `httpx` (moved from the dev group to runtime), Deploy base URL
  and `zai-org/glm-5.3-flash`, `SecretStr` key from `ROLEWARD_LLM_API_KEY`, bounded timeout/retry,
  typed provider errors, capability probe (JSON mode, usage fields, streaming, developer role,
  reasoning effort, `max_tokens`), and usage extraction. The key, prompt and response text never
  enter a log, error or trace; never echo the key or run the shell with `set -x` around it. Add a
  mocked-transport suite and an opt-in `live` suite that does not run in CI.
  Acceptance: `uv run pytest tests/adapters/test_live_gateway.py -q` and, explicitly opt-in,
  `uv run pytest -m live tests/live/test_deploy_gateway.py -q`.
  Allowlist: `backend/roleward/adapters/llm/live.py`, `backend/roleward/adapters/llm/__init__.py`,
  `backend/roleward/adapters/llm/capabilities.py`, `backend/pyproject.toml`, `backend/uv.lock`,
  `backend/tests/adapters/test_live_gateway.py`, `backend/tests/live/test_deploy_gateway.py`.
  **Done 2026-12-05:** `133de2f` (merge `594e1af`). Chat Completions gateway over `httpx` (moved to
  the runtime group), measured capability probe, typed redacted provider errors, bounded one-retry
  transport, usage extraction with cached tokens, 24 mocked cases, and an opt-in live suite the
  default run does not collect. **Finding:** the live probe ran before the ledger existed (see
  `docs/evidence/i2/cp11/` notes and the LIVE.02 opening balance). **D-19 correction:** the endpoint
  accepted the developer role, the reasoning-effort field and `max_tokens`, and streaming reported
  usage — the compatibility note was pessimistic, so it is recorded as measured acceptance rather
  than assumed support.

- [x] **LIVE.02 · Enforce the $30 spend ledger** · lane D · est 1.2 · deps: LIVE.01, X.04, X.09
  Add the typed `SpendRecord`/`BudgetState`, the `spend_ledger` adapter and integer micro-USD cost
  arithmetic using Deploy's published prices. Reserve a conservative per-call estimate before a live
  call, refuse with `BUDGET_EXCEEDED` when the remaining $30 cannot cover it, record reported or
  estimated/unknown usage after it, and refuse a retry that may have been billed without a fresh
  check. Add `roleward.dev live-smoke --budget-usd 30` and a report with no key or prompt text.
  Acceptance: `uv run pytest tests/invariants/test_live_budget.py tests/adapters/test_live_gateway.py -q`.
  Allowlist: `backend/roleward/engine/contracts/live.py`, `backend/roleward/engine/runtime/live_budget.py`,
  `backend/roleward/adapters/persistence/spend.py`, `backend/roleward/dev/live.py`,
  `backend/roleward/dev/cli.py`, `backend/tests/invariants/test_live_budget.py`.
  **Done 2026-12-05:** `c10e9cf` (merge `b55d4fc`). Integer micro-USD at 50,000/170,000/10,000 per
  million input/output/cached tokens, per-component ceiling rounding, a `CallCeiling` reserve and a
  `before_call` re-read so a retry after a possibly billed attempt is decided on the current balance.
  Refusal raises `BUDGET_EXCEEDED` with limit/usage and writes nothing; a live call with no
  reservation is `POLICY_REJECTED`; unknown usage stores basis `unknown` with no zero. **Opening
  balance recorded, not assumed:** the LIVE.01 probe (95 prompt + 879 completion, cost `null`) is
  charged 155 micro-USD as estimated, and the unmetered LIVE.01 suite generation is charged 278
  micro-USD as `unknown`; spent 433 micro-USD, remaining **29,999,567 micro-USD** of the unchanged
  $30 cap. 57 focused tests; two CLI refusals proved no request and no spend row. **No live call was
  made by this card.**

- [x] **X.06 · Author the scripted prompts, responses and stream contract** · lane B · est 1.5 · deps: X.03
  Add `planner/v1`, `lesson-materialiser/v1`, `tutor/v1`, `assessor/v1`, `citation-support/v1` and
  `research-query/v1` assets with exact-key `backend-01` responses. Implement the `TutorStream` contract and a scripted
  stream that emits deltas and one terminal validated result. Keep v1 assets readable.
  Acceptance: `uv run pytest tests/adapters/test_i2_i4_assets.py -q && uv run python -m
  roleward.dev check-fixtures`.
  Allowlist: `backend/roleward/prompts/tasks/**`, `backend/roleward/engine/ports/model_gateway.py`,
  `backend/roleward/adapters/llm/scripted.py`, `backend/tests/adapters/test_i2_i4_assets.py`,
  `backend/tests/fixtures/**`.
  **Done 2026-12-05:** `d06509a` (merge `279ab01`). 22 asset files across six task families, 16 new
  sorted manifest entries (16 existing entries byte-identical, no new repair index), the `TutorStream`
  contract on the gateway port and a deterministic recorded-replay stream. 42 focused tests in the
  integration tree, `check-fixtures` clean. Carried: the DI-lifetimes lesson has no permitted passage
  in the `backend-01` pack, so it is delivered in limited mode with no citations; `citation-support`
  and `research-query` have no production contract model yet and their shape is pinned by the asset
  test until I3.07 and the query-planner card. Owner-authorised allowlist extension: `X.06-MANIFEST`.

- [x] **X.07 · Seed the objective corpus and passage fixtures** · lane C · est 2.0 · deps: X.03
  Add four objective packs (API reliability, idempotency, DI lifetimes, distributed systems), at least
  twelve exact passages, eight questions covering adequate/missing/conflicting/version-sensitive
  cases, and labelled supporting/irrelevant passages. Extend the read-only fixture loader and pin
  every hash. Record the reduced corpus size honestly against LKRES §10.
  Acceptance: `uv run pytest tests/invariants/test_i2_i4_corpus.py -q && uv run python -m
  roleward.dev check-fixtures`.
  Allowlist: `evaluations/scenarios/i2-i4/**`, `evaluations/manifests/**`,
  `backend/roleward/dev/fixtures.py`, `backend/tests/invariants/test_i2_i4_corpus.py`.
  **Done 2026-12-05:** `5a023cf` + `848f29d` (merge `4cff9f7`). Four packs, fifteen exact passages,
  eight labelled questions in one domain; corpus and manifest registries pin every hash. The lane
  updated two direct scenario-count assertions under the owner-approved boundary rule; the split
  assertion was sent back once and now states the real invariant (every content link resolves; the
  split set is covered) instead of carving out the new scenario by name. 43 focused tests in the
  integration tree, `check-fixtures` clean with 3 scenarios. `evaluations/README.md` corrected by the
  orchestrator (`7ea5dbc`).

- [x] **X.08 · Record ADRs 009–013 and the decision-index entries** · lane D · est 0.8 · deps: X.03
  Record runtime-owned scheduling and rubric/evidence (D-11–D-13), provisional streaming (D-14),
  derived FTS/deletion (D-15/D-18), no new identifier prefix (D-16), export provenance (D-17), and the
  Deploy/GLM live provider, $30 budget and prompt-optimization rule (D-19–D-21). Update the decision
  index and add the CP11 owner-answer row to `docs/backlog-status.md`.
  Acceptance: `git diff --check`; every ADR has Context, Decision, Alternatives, Consequences, Status
  and Revisit trigger; the index links every ADR.
  Allowlist: `docs/decisions/**`, `docs/backlog-status.md`, `docs/privacy/data-inventory.md`.
  **Done 2026-12-05 (orchestrator, not lane D):** `36ec4d8`. The shared-file table reserves `docs/**`
  for the orchestrator, so the card ran there rather than on the lane. ADR-009–ADR-013 record
  D-11–D-25, the index maps every decision to its ADR, and the card's `git diff --check` acceptance is
  the receipt's Tree state row `Whitespace clean` (exit `0`).

- [x] **X.09 · Implement the single-process durable operation runner** · lane D · est 1.2 · deps: X.04, X.05
  Add claim/lease/retry/recovery over `operation_runs`, a bounded attempt policy, restart recovery and
  per-owner usage counters. Prove a killed run is recoverable, a duplicate claim is refused, a
  budget-exceeded run stops before work and no write transaction spans a model call.
  Acceptance: `uv run pytest tests/invariants/test_operation_runner.py tests/security/test_i2_i4_budgets.py -q`.
  Allowlist: `backend/roleward/engine/runtime/runner.py`, `backend/roleward/adapters/persistence/runs.py`,
  `backend/roleward/api/composition.py`, `backend/tests/invariants/test_operation_runner.py`,
  `backend/tests/security/test_i2_i4_budgets.py`.
  **Done 2026-12-05:** `7dc508a` (merge `4fd594d`). Claim, lease, attempt cap, owner-budget gate,
  retry and recovery over `operation_runs`; a completed run replays its stored result and a different
  result for the same hash is a typed conflict. Budget refusal is written before the step is called;
  no write transaction spans the external call (proved with a zero-timeout writer inside the step).
  23 focused tests in the integration tree. The per-owner budget is currently supplied by the caller
  and unset in the composition default until X.11. The checkpoints table came from `0004`, so no
  migration was needed.

- [x] **Wave 0 checkpoint · Internal** — Contracts export clean; `0004`→`0005` round-trip; operation
  catalogue registered; assets and corpus hash-clean; runner recovery proven; full backend gate green;
  baseline receipt committed.
  **Done 2026-12-05:** `42a30f5`, the
  [Internal 0 record](../docs/evidence/i2/internal-0/README.md): `uv run pytest -q` → 2728 passed / 1
  platform skip / 1 live deselected, ruff and format clean (262 files), mypy 132 files, and every
  migration, schema, OpenAPI, fixture and verify gate clean.

## Wave 1 — Backend verticals

### Lane A — Planning

- [x] **I2.01 · Place activities deterministically** · lane A · est 0.8 · deps: X.03
  Implement the pure scheduler that takes proposed objectives/activities, prerequisite edges,
  priority reasons and effective weekly minutes, and returns a `PlanVersion`: topological order,
  greedy first-fit without splitting unless independently splittable, explicit deferral of what does
  not fit, blocked dependants and uncovered objectives. Reject cycles, duplicate keys, non-positive
  minutes and unknown prerequisites. Prove T11 (8×10 hours), T12 (1-hour sprint with a long chain) and
  T13 (unavailable prerequisite defers the dependant unless accepted evidence satisfies it).
  Acceptance: `uv run pytest tests/invariants/test_i2_schedule.py -q`.
  Allowlist: `backend/roleward/engine/runtime/planning.py`,
  `backend/roleward/engine/contracts/planning.py`, `backend/tests/invariants/test_i2_schedule.py`.
  Backlog: I2-01 · T11–T13.
  **Done 2026-12-05:** `65cd0eb` (merge `78918d7`). Priority-ranked topological sort feeding greedy
  first-fit; a week or the hard total cap is never overbooked; an activity splits only across its
  declared `ActivityPart` sub-deliverables, all parts or none; anything unplaced returns a typed
  deferral plus blocked-dependant and uncovered-objective reasons. T11 schedules 14 activities to
  exactly 4,800 minutes, T12 returns a 60-minute plan or explicit infeasibility, T13 blocks on an
  uncovered prerequisite unless accepted evidence satisfies it. 34 tests. No contract change and every
  committed schema byte-identical. Decision recorded: `schedule_plan` returns a `SchedulingResult`
  whose `.plan` is the `PlanVersion`, because the frozen plan contract has no field for deferrals.

- [x] **I2.02 · Validate planner proposals as proposals** · lane A · est 0.7 · deps: I2.01, X.06
  Validate the scripted planner proposal: every target is a reviewed catalog member, every objective
  has observable criteria, every activity has a deliverable and positive minutes, every rubric has
  unique criteria with observable evidence, every prerequisite exists, and narratives are plain text.
  Reject a mastery/readiness claim, an unknown slug, a duplicate key or an activity with no objective.
  Acceptance: `uv run pytest tests/invariants/test_i2_plan_proposal.py -q`.
  Allowlist: `backend/roleward/engine/runtime/planning.py`,
  `backend/tests/invariants/test_i2_plan_proposal.py`.
  **Done 2026-12-05:** `909d7af` (merge `bb715a5`). `validate_plan_proposal` with a located
  `ProposalRefusal` whose `.field` names the offending location (for example
  `activities[design-request-keys].minutes`), so the gateway's single repair targets one field. 39
  tests cover catalog membership, observable criteria, activity completeness, rubric integrity,
  forbidden mastery/readiness claims, plain-text narratives, unchanged output on success and purity.
  No contract gap: `ProposedRubric` carries no target, so its targets are the objectives of the
  activity it judges.

- [x] **I2.03 · Generate and persist a plan draft** · lane A · est 1.0 · deps: I2.02, X.04, X.09
  Implement `generate_plan`: freeze the reviewed analysis/constraints/catalog versions, call the
  scripted planner outside any write transaction, validate the proposal, schedule it, persist the
  draft plan, objectives, activities and rubric records with a run/checkpoint and replay receipt.
  Malformed output gets one repair then `INVALID_MODEL_OUTPUT` with inputs intact; a timed-out run is
  recoverable; a replay mints nothing.
  Acceptance: `uv run pytest tests/invariants/test_i2_plan_generation.py -q`.
  Allowlist: `backend/roleward/engine/runtime/planning.py`,
  `backend/roleward/engine/runtime/plan_projection.py` (new), `backend/tests/invariants/test_i2_plan_generation.py`.
  **Done 2026-12-05:** `e50b371` (merge `b2187ac`). The run pins the reviewed gap versions, the
  constraints version and the catalogue version in its first checkpoint; the planner is called with
  no write transaction held (proved both ways — the gateway takes SQLite's write lock, with a positive
  control); one located refusal is repaired once (`max_repairs=[1,0]`) and a second records
  `INVALID_MODEL_OUTPUT` with no draft and the pin intact and retryable. One draft commits plan
  version 1 (proposed), four objectives, six activities, five rubrics, a receipt, two run rows and
  three checkpoints. A kill after `plan_scheduled` resumes through the X.09 runner with one total
  model call; a replay returns the original receipt with zero records and zero calls. 96 planning
  tests in the integration tree. **Carried to X.10:** the SQLite `PlanDraftCommitter`, the
  pre-dispatch run row and the handler binding. **Recorded:** `PlanInputKind.EVIDENCE` reduces the
  per-record analysis pin, and the projection is deliberately narrative-free in this card (I2.05 adds
  the narratives and the `plan_documents` row).

- [x] **I2.04 · Approve a plan with expected versions** · lane A · est 0.7 · deps: I2.03
  Implement `approve_plan`: draft→active only, expected input versions checked inside the commit,
  stale approval returns `STALE_VERSION` and leaves the active plan unchanged, a replay returns the
  original receipt, a superseded version cannot be activated, and the journey pointer moves in the
  same transaction. Prove T10's post-plan half and T14.
  Acceptance: `uv run pytest tests/invariants/test_i2_plan_approval.py -q`.
  Allowlist: `backend/roleward/engine/runtime/planning.py`, `backend/tests/invariants/test_i2_plan_approval.py`.
  **Done 2026-12-05:** `7e80e8c` (merge `24840a3`). 31 tests. Reads the exact reviewed plan version;
  refuses a non-draft with `POLICY_REJECTED`; writes the same content at the next record version with
  `APPROVED`; moves the journey pointer in the same commit; returns the approved version read back
  from the receipt. The expected-version check sits **inside** the commit after the replay lookup and
  before the first insert, so a review landing after the read is `STALE_VERSION` with no write; an
  injected mid-commit failure rolls back plan version and pointer together; a replay returns the stored
  receipt with no second version, and a different decision under one key is `IDEMPOTENCY_CONFLICT`.
  X.10 implements four port methods: `stored_approval`, `stored_plan`, `stored_objectives`,
  `commit_approval`.

- [x] **I2.05 · Render the eight-section plan document** · lane A · est 0.8 · deps: I2.03
  Implement the deterministic `PlanDocument` projection used by both the web and the export: the eight
  named sections, weekly roadmap with capacities and scheduled minutes, uncovered objectives with
  reasons, prerequisite order, resource references and the three appendices. Derive tables,
  checklists and Mermaid sources from records; insert validated plain-text narratives; mark an absent
  narrative honestly rather than inventing one. Persist the projection keyed by plan id and version so
  the export and the web read the same document.
  Acceptance: `uv run pytest tests/invariants/test_i2_plan_projection.py -q`.
  Allowlist: `backend/roleward/engine/runtime/plan_projection.py`,
  `backend/tests/invariants/test_i2_plan_projection.py`.
  **Done 2026-12-05:** `d49bc24` (merge `996527d`). Eight named sections in one pass producing both
  Markdown and structured content, plus three appendices; `content_hash = sha256(markdown)`; two
  renders are byte-identical even when objectives and narratives arrive in reverse order; an audit
  hook shows no file/socket/subprocess activity during a render. An absent narrative is marked with
  one fixed sentence and `section.narrative` stays `None`; nothing is invented. Three inert Mermaid
  diagrams with stable ids, with hostile label characters escaped so a title cannot close a label or
  the fence. Appendix B (tutor master prompt) is assembled only from records and names no owner,
  journey or plan id. 22 tests; `PlanDocumentStore.persist_plan_document` is the port X.10
  implements.

### Lane B — Sources, packs and retrieval

- [x] **I3.01 · Prepare an immutable source pack** · lane B · est 1.0 · deps: X.04, X.07, I3.02
  Implement `prepare_source_pack` over the seed corpus: derive coverage facets from the objective and
  rubric, reuse an adequate pack, otherwise run the configured research adapter (fixture by default;
  live search is wired by SEARCH.03), evaluate sources, index eligible passages, and publish
  `ready`/`limited`/`blocked` with reasons and unresolved facets. Exclusions are honoured; no private query field; no fabricated passage.
  Land the passage index (I3.02) first; the pack selects and indexes, it does not invent a second
  index.
  Acceptance: `uv run pytest tests/invariants/test_i3_pack_lifecycle.py -q`.
  Allowlist: `backend/roleward/engine/runtime/notebook.py` (new),
  `backend/roleward/adapters/persistence/notebook.py` (new),
  `backend/tests/invariants/test_i3_pack_lifecycle.py`.
  Backlog: L2-01 · LK-02/09/14.
  **Done 2026-12-05:** `d8ffd05` (merge `b28e970`). One facet per objective evidence and rubric
  criterion; coverage comes only from the passage index under a documented 3/5 significant-term
  lexical rule; one budget-bounded research request whose payload has no candidate, CV, employer, note
  or answer field (an unknown field is a `TypeError`); a candidate is captured only when available,
  permitted and hash-matching. Reuse requires a current ready pack with the same policy, activity,
  objective version, exclusions, facet labels, snapshot set and still-readable cited passages.
  10 focused tests: ready with zero research calls, reuse, limited/blocked with named facets, refresh
  to v2 with v1 still citable, exclusion with an addressable-but-unavailable citation, and
  metadata-only/unavailable/hash-mismatch keeping no text.

- [x] **I3.02 · Build the derived passage index** · lane B · est 0.8 · deps: X.04
  Implement the scoped passage index: stable passage IDs (`span:` instances) allocated once and
  reused by a rebuild, deterministic chunk boundaries from source version + offsets, FTS5 write in
  the same transaction as the passage rows, scope filters before search, rebuild and verify commands,
  deletion hooks and a content hash. Prove a stale or foreign row is never returned, a rebuild
  reproduces the same chunk boundaries and text, and a fresh rebuild is compared by content hash
  rather than by newly minted identifiers.
  Acceptance: `uv run pytest tests/invariants/test_i3_passage_index.py -q`.
  Allowlist: `backend/roleward/adapters/persistence/passages.py`, `backend/roleward/engine/ports/passages.py`,
  `backend/roleward/dev/**` (reindex command), `backend/tests/invariants/test_i3_passage_index.py`.
  **Done 2026-12-05:** `c4c93e5` (merge `bb55c57`). Deterministic code-point chunking (blank-line, then
  whitespace, then hard budget), identity keyed by `(source, version, chunk index)` so a rebuild keeps
  every existing `span:` id, passage and FTS rows in one transaction, owner/journey scope in every
  statement, and `reindex-passages`/`verify-passages` developer commands. 13 focused tests in the
  integration tree: stable ids, content-hash rebuild comparison, byte-identical foreign/unknown
  probes, rollback, and read-only drift reporting. Not wired to a route or the deletion service —
  both outside the card.

- [x] **I3.03 · Version the notebook selection** · lane B · est 0.7 · deps: I3.01
  Implement `select_notebook_sources` and the one-notebook-per-journey rule: expected version, add and
  exclude in one commit, disjoint sets, a new notebook version, explicit refusal of a stale write, and
  no silent pack refresh. Excluded sources are removed from future retrieval but historical citations
  remain addressable with an honest unavailable state.
  Acceptance: `uv run pytest tests/invariants/test_i3_notebook_selection.py -q`.
  Allowlist: `backend/roleward/engine/runtime/notebook.py`, `backend/roleward/adapters/persistence/notebook.py`,
  `backend/tests/invariants/test_i3_notebook_selection.py`.
  Backlog: L3-01 · LK-09/14.
  **Done 2026-12-05:** `5508939` (merge `251219e`). 14 new tests. `expected_notebook_version` must equal
  the stored row version (`None` only for a first revision); a mismatch or a second create refuses with
  `STALE_VERSION` naming both versions and writes nothing, and the adapter repeats the check in its own
  `WHERE`-guarded statement. Selection and exclusion land in one statement so no partial revision is
  observable. Disjointness is proved at v1 and v2. **Recorded schema limit:** the `notebooks` table is
  one row per journey plus an optimistic counter (plan §7.2), so a prior revision is named by
  `previous_version` rather than stored as its own document; historical citations remain addressable
  through the pack version they pinned, not through a notebook revision. No composition binding was
  added; `prepare_source_pack` is likewise unbound at this milestone head.

- [x] **I3.04 · Retrieve passages and build the context manifest** · lane B · est 0.9 · deps: I3.02, I3.03
  Implement `retrieve_passages`: scope before search and again before context, selected pack first,
  eligible library second, selected-only enforced, version applicability, dedup, lexical ranking,
  passage/manifest token budgets and explicit omissions. Never truncate a mandatory rubric or relevant
  contradicting passage silently. The manifest names IDs, versions, ranking reasons and omissions.
  Acceptance: `uv run pytest tests/invariants/test_i3_retrieval.py -q`.
  Allowlist: `backend/roleward/engine/runtime/notebook.py`, `backend/roleward/engine/ports/passages.py`,
  `backend/tests/invariants/test_i3_retrieval.py`.
  Backlog: I3-01 · T15/T22/T24 · LK-01/08.
  **Done 2026-12-05:** `6ff4a23` (merge `8a35c70`). Scope applied before ranking and again before
  context; the selected pack band ranks before the eligible library; both token allotments are
  enforced and every omission carries a reason. Pure manifest builder with 11 tests (25 with the
  selection suite). `query_terms` was promoted out of the passage port's FTS builder rather than
  duplicated. No composition binding yet — X.10 owns it.

- [x] **I3.10 · Admit a private notebook source** · lane B · est 0.9 · deps: I3.02
  Reuse the I1 ingestion and PDF preview path for notebook materials: accept text, PDF or a fixture
  URL, scan/parse behind the existing gates, show an editable preview, require explicit confirmation,
  persist a private `notebook_upload` source with lineage, and index eligible passages only after
  confirmation. `SourceSnapshot.kind` is already a free string and `visibility` already exists, so no
  contract change is expected. A public source never contains private content; exclusion and deletion
  remove future retrieval while historical citations become honestly unavailable.
  Acceptance: `uv run pytest tests/invariants/test_i3_private_source.py -q`.
  Allowlist: `backend/roleward/engine/runtime/notebook.py`, `backend/roleward/api/notebook.py`,
  `backend/tests/invariants/test_i3_private_source.py`.
  Backlog: S4-06 · US-19.
  **Done 2026-12-05:** `e7e495c` (merge `38931a3`). Reuses the I1 `IntakeService` PDF preview (type,
  signature, size, fail-closed scan, page/time/active-content/encryption gates), the fixture URL
  transport and `normalise_input_text` — no second parser or scanner. Preview-before-commit is proved by
  zero records, zero passages and an empty index search until confirmation; a changed hash is refused
  before any write, so an edit is a second preview. Stores a `notebook_upload` source with
  journey-private visibility, available/permitted state and lineage. A leak grep shows the synthetic
  marker only in the private source and its own derived passages, never in the shared source, the pack,
  a manifest entry, events, runs or the log. 15 tests. **X.10** mounts the preview/confirm surface over
  `NotebookAdmissionService` and binds one process-scoped `NotebookPreviewRegistry`; a restart answers
  `NOT_FOUND` because previews are deliberately not persisted.

- [x] **SEARCH.01 · Add the free search providers** · lane B · est 1.5 · deps: X.05, X.07
  Implement `SearchProvider` adapters for the free composite — Microsoft Learn search, MDN search,
  Wikipedia API and Stack Exchange API — plus an optional Brave Web Search adapter when
  `BRAVE_API_KEY`/`ROLEWARD_SEARCH_API_KEY` is set. Normalise results (provider, query, rank, title,
  URL, snippet, authority hint), dedupe by canonical URL, honour the 3 topics × 3 queries × 10 results
  caps, cache by URL hash, and turn 429/quota/malformed responses into typed limited outcomes. No
  private query fields; no key required for the free composite.
  Acceptance: `uv run pytest tests/adapters/test_search_providers.py -q`.
  Allowlist: `backend/roleward/engine/ports/search.py`,
  `backend/roleward/engine/contracts/research.py`, `backend/roleward/adapters/search/**`,
  `backend/tests/adapters/test_search_providers.py`.
  **Done 2026-12-05:** `a67eb2e` (merge `9caee4c`). Provider-neutral `SearchProvider` port, the keyless
  free composite plus optional Brave, one seven-field normalised hit, canonical-URL dedupe naming the
  survivor and the dropped providers, 3×3×10 caps as typed refusals or counted truncations, a URL-hash
  cache, and typed limited outcomes for 429, quota, unexpected status, malformed body, non-JSON content
  type and transport failure. 52 offline tests (MockTransport only). **Limitation:** the Brave
  credential is read from `ROLEWARD_SEARCH_API_KEY` only; the `BRAVE_API_KEY` alias named in plan §7.6
  would need an `api/settings.py` change owned by X.05, and no Brave key is present. **SEARCH.03** still
  wires the composite into pack preparation and runs the owner-budgeted live smoke.

- [x] **SEARCH.02 · Add the safe HTML extractor** · lane C · est 1.5 · deps: X.04, X.05
  Implement `ContentExtractor` over `httpx` and `beautifulsoup4==4.15.0`: HTTPS only, host allowlist,
  DNS/IP and redirect checks, 2 MiB/30 s caps, no cookies/auth/scripts, per-host main-content
  selectors (Learn, MDN, Wikipedia, Stack Overflow) plus a generic fallback. Return a pinned source
  snapshot with title, publisher, locator, version/applicability, access state, reuse policy, exact
  text and spans; metadata-only when extraction or rights are uncertain. Add the `beautifulsoup4`
  runtime pin and lockfile update.
  Acceptance: `uv run pytest tests/adapters/test_html_extractor.py -q`.
  Allowlist: `backend/roleward/engine/ports/extract.py`,
  `backend/roleward/adapters/extract/**`, `backend/pyproject.toml`, `backend/uv.lock`,
  `backend/tests/adapters/test_html_extractor.py`, `backend/tests/live/test_free_search.py`.
  **Done 2026-12-05:** `6b5a39c` (merge `81db2e7`). Exact HTTPS host allowlist, per-hop address
  checks (44 address-safety sites), 2 MiB/30 s caps, one transient retry, no cookies/auth/scripts,
  per-host selectors plus a heuristic generic fallback, exact citation spans and metadata-only
  degradation. `beautifulsoup4==4.15.0` added to the runtime group; 95 focused tests. **No live search
  or source fetch was made** — that evidence belongs to SEARCH.03.

### Lane C — Lessons, sessions and tutor

- [x] **I3.05 · Materialise a lesson and freeze its rubric** · lane C · est 0.9 · deps: I2.03, I3.01
  Implement `materialise_lesson`: require a `ready` or explicitly accepted `limited` pack, freeze the
  activity's rubric and objective version, attach the exact pack version, generate the exercise and
  citations, validate every citation structurally against the pack, and persist a new lesson version.
  A later pack refresh or objective revision creates a new lesson version and cannot change a prior
  attempt's references.
  Acceptance: `uv run pytest tests/invariants/test_i3_lesson.py -q`.
  Allowlist: `backend/roleward/engine/runtime/lesson.py` (new),
  `backend/roleward/adapters/persistence/lessons.py` (new),
  `backend/tests/invariants/test_i3_lesson.py`.
  Backlog: I3-02 · L3-02.
  **Done 2026-12-05:** `ac88df8` (merge `39924fd`). 20 tests. Refuses a blocked pack, requires
  `accept_limited_pack=True` for a limited pack or an objective with no readable covered passage,
  refuses a pack built for a stale objective version with `STALE_VERSION`, pins pack/objective/rubric
  exactly, reuses an identical pin set, and commits one immutable lesson version. Ten named citation
  refusals (`span_exists`, `claim_span`, `pack_id`, `pack_version`, `snapshot_selected`,
  `span_snapshot`, `excerpt`, `offsets`, `text_retrievable`, `snapshot_retrievable`). A rubric or
  objective revision leaves stored lesson 1 unchanged; a refresh yields lesson 2 while an attempt
  pinned to lesson 1 keeps its references. **Decision for review:** acceptance and limited-mode
  provenance live inside the `citation_manifest` JSON envelope because the frozen `lessons` table has
  no column for them and the card adds no migration. X.10 binds `SqliteLessonStore` behind the
  five-method `LessonStore`.

- [x] **I3.06 · Start and resume a study session** · lane C · est 0.7 · deps: I3.05
  Implement `start_session`: scoped activity/lesson lookup, resume the latest session for the same
  activity, return the last completed turn, exercise, rubric and draft, and create a new session only
  when none is resumable. A complete-but-unrendered run stays resumable; a stale lesson version is
  reported rather than silently replaced.
  Acceptance: `uv run pytest tests/invariants/test_i3_session.py -q`.
  Allowlist: `backend/roleward/engine/runtime/session.py` (new),
  `backend/roleward/adapters/persistence/sessions.py` (new),
  `backend/tests/invariants/test_i3_session.py`.
  Backlog: S4-01 · T15.
  **Done 2026-12-05:** `7167444` (merge `6340179`). No card-specific count was recorded; the module
  `tests/invariants/test_i3_session.py` is inside receipt row 5 (3043 passed, 1 platform skip).

- [x] **I3.07 · Extend citation validation to the retrieval manifest** · lane C · est 0.7 · deps: I3.04
  Extend the existing structural validator so a citation must name a passage that was retrieved for
  this turn, belongs to the pack/lesson version, resolves to the exact snapshot version and offsets,
  and carries an exact excerpt. Add the typed support verdict (`supported`, `unsupported`,
  `contradicts`) with one bounded repair and a qualify/omit outcome. Structural validity never implies
  entailment.
  Acceptance: `uv run pytest tests/invariants/test_i3_citations.py -q`.
  Allowlist: `backend/roleward/engine/library/citations.py`,
  `backend/roleward/engine/runtime/lesson.py`,
  `backend/tests/invariants/test_i3_citations.py`.
  Backlog: L3-02 · LK-04/05/07.
  **Done 2026-12-05:** `721c6cf` (merge `9adeb81`). The existing `validate_citation` was extended, not
  duplicated: it now also checks the lesson-version pin and the turn's retrieval manifest (not
  retrieved, manifest pack version, snapshot identity, snapshot version). A closed
  `CitationVerdict`/`SupportVerdict` layer adds `parse_support_verdicts`, `review_citation` with
  exactly one bounded repair, and `answer_with_qualifications` for qualify-or-omit. 29 new tests plus
  37 pre-existing citation/lesson tests. **Vocabulary note:** the frozen contract spells the
  contradiction as `contradictory` while the runtime says `contradicts`; `CitationVerdict.support_status`
  maps them rather than editing the contract.

- [x] **I3.08 · Answer a tutor turn with provisional streaming** · lane C · est 1.0 · deps: I3.06, I3.07, X.06
  Implement `tutor_turn`: bounded context (current objective, lesson, rubric, latest relevant
  evidence/observations, selected passages and recent turns), retrieval manifest, scripted tutor
  proposal, citation validation, one repair, limited-mode fallback, and a provisional SSE stream that
  never commits. Persist the final validated turn with its manifest; persist an interrupted draft on
  disconnect; a replayed turn key returns the original turn without duplication. Ordinary chat never
  grades and never mints evidence.
  Acceptance: `uv run pytest tests/invariants/test_i3_tutor.py -q`.
  Allowlist: `backend/roleward/engine/runtime/tutor.py` (new),
  `backend/roleward/adapters/persistence/sessions.py`,
  `backend/tests/invariants/test_i3_tutor.py`.
  Backlog: I3-02 · S4-02 · T15/LK-05/07/10/12.
  **Done 2026-12-05:** `b31e1ae` (merge `cf3284c`). 17 acceptance tests plus 73 related I3 tests.
  Retrieval-first bounded context, a provisional stream that commits only the terminal validated turn,
  one citation repair, honest limited mode, replay and interrupted-draft persistence, with the SQLite
  session store extended for the turn commit and replay guard. **Left for I3.09:** wire the SSE and
  polling route, bind the collaborators including a `TutorMemory` adapter, and surface the committed
  turn's manifest, citations, replay flag and context report.

- [x] **I3.11 · Record exposure and assistance events** · lane C · est 0.5 · deps: I3.06
  Implement `record_exposure` for a completed reading, a viewed hint and a viewed direct solution,
  persisting an append-only, scoped event with the lesson/objective version. Exposure may move a skill
  to `familiar` at most; a hint or solution changes the assistance recorded on the next attempt. It
  never demonstrates a skill and never grades.
  Acceptance: `uv run pytest tests/invariants/test_i3_exposure.py -q`.
  Allowlist: `backend/roleward/engine/runtime/session.py`,
  `backend/roleward/adapters/persistence/sessions.py`, `backend/tests/invariants/test_i3_exposure.py`.
  Backlog: S4-01 · T16/LK-12.
  **Done 2026-12-05:** `8645ed2` (merge `15cc40b`). Each of the three exposures appends one scoped
  `exposure_recorded` journal event with the session, activity, exact lesson/objective versions, kind,
  assistance and time; a replay appends nothing. `assistance_for_next_attempt` folds the activity's
  exposures to the strongest assistance so the next attempt carries it. 11 tests prove exposure caps a
  skill at `familiar` even with a met aggregate, a demonstrated fold is not downgraded, no
  UPDATE/DELETE runs, and no evidence/observation/attempt/evaluation record is created. **Contract
  mismatch for X.10:** the frozen `RecordExposurePayload` has no session/lesson/kind and its result model
  is `Evidence`, which this card is forbidden to mint; X.10 must reconcile the payload and result, call
  `assistance_for_next_attempt` before `submit_attempt`, and add `exposure_recorded` to `JourneyMilestone`
  if a whole-journal fold must read it.

### Lane D — Assessment, evidence and readiness

- [x] **I4.01 · Submit an immutable attempt** · lane D · est 0.7 · deps: I3.05
  Implement `submit_attempt`: expected lesson/rubric versions, bounded response text, attempt number,
  activity/session association, assistance classification, and an immutable attempt record. Code is
  text and static review only; a link is an unassessed artefact. Older attempts are never mutated.
  Acceptance: `uv run pytest tests/invariants/test_i4_attempts.py -q`.
  Allowlist: `backend/roleward/engine/runtime/assessment.py` (new),
  `backend/roleward/adapters/persistence/assessment.py` (new),
  `backend/tests/invariants/test_i4_attempts.py`.
  Backlog: I4-01 · T16/T18.
  **Done 2026-12-05:** `67fd2be` (merge `de9933d`). No card-specific count was recorded; the module
  `tests/invariants/test_i4_attempts.py` is inside receipt row 5 (3043 passed).

- [x] **I4.02 · Assess against the frozen rubric** · lane D · est 1.0 · deps: I4.01, X.06
  Implement `assess_attempt`: the assessor sees the attempt, rubric and relevant scoped references,
  never the tutor's suggested grade or unrelated profile. Validate exactly one result per criterion,
  known criterion IDs, enum results, exact response excerpts, matching rubric version, no model overall
  grade, and observations that reference known concepts. Compute the aggregate in the runtime:
  all required met -> met; critical failure -> not met; missing critical evidence -> insufficient;
  otherwise partial/not met/insufficient. Reject T17 and T18 cases; persist the evaluation.
  Acceptance: `uv run pytest tests/invariants/test_i4_assessment.py -q`.
  Allowlist: `backend/roleward/engine/runtime/assessment.py`,
  `backend/tests/invariants/test_i4_assessment.py`.
  Backlog: I4-01 · S5-01 · T17–T19.
  **Done 2026-12-05:** `4f1068f` (merge `87d52a3`). The assessor sees the attempt, the frozen rubric and
  relevant scoped references only; exactly one result per criterion, known ids, enum results, exact
  response excerpts, matching rubric version, no model overall grade, and observations on known
  concepts. The aggregate is runtime-owned: all required met → `met`; critical failure → `not met`;
  missing critical evidence → `insufficient`; otherwise `partial`/`not met`/`insufficient`. T17/T18
  fail closed. 26 tests. **Carried to X.10:** the assessment replay guard (`EvaluationStore`) and
  observation minting/persistence; `AssessmentAttemptPayload.replay_key` is validated but unused here.
  **Fixed forward separately:** three files from SEARCH.02 were not formatter-clean, so the repo-wide
  format gate was red; `0653393` applies the formatter (layout only).

- [x] **I4.03 · Mint evidence and project skill state** · lane D · est 1.0 · deps: I4.02
  Mint one scoped `Evidence` record per accepted evaluation with method, assistance, rubric version,
  attempt and scope; mint suspected observations only. Implement the pure projection:
  `not_assessed`/`familiar`/`practising`/`demonstrated`/`needs_review`, no averaging, no
  completion-to-mastery, conflict -> review. Persist the projection with a watermark and prove a full
  rebuild equals the incremental projection at the same watermark; replay mints nothing.
  Acceptance: `uv run pytest tests/invariants/test_i4_evidence.py -q`.
  Allowlist: `backend/roleward/engine/runtime/evidence.py` (new),
  `backend/roleward/adapters/persistence/projections.py` (new),
  `backend/tests/invariants/test_i4_evidence.py`.
  Backlog: I4-02 · T19–T21.
  **Done 2026-12-05:** `1d2bc7d` (merge `5691349`). 37 tests, one per truth-table row. Evidence is
  minted once per accepted evaluation per scoped objective; an evaluation that decided nothing mints
  nothing and consumes no identifier; observations are minted suspected only. The fold proves
  `not_assessed` (no evidence, or an attempt with no materialised lesson), `familiar` from CV and
  completion exposure even with a met aggregate, `practising` from assisted success or a partial
  result, `demonstrated` only when every required objective is met independently at scope with the
  missing ones named, and `needs_review` when a `not_met` evaluation or a live suspected misconception
  contradicts a demonstration. Rebuild equality is proved by re-folding the authoritative records and
  by deleting the projection row to reproduce the same payload, hash and watermark; replay writes no
  second evidence row and leaves `updated_at` untouched; no-averaging is proved by adding a weaker later
  attempt and observing an unchanged state with order-reversed inputs hashing equal.

- [x] **I4.04 · Review or dispute an evaluation** · lane D · est 0.7 · deps: I4.03
  Implement `review_evaluation`: a learner dispute or correction creates a superseding review, keeps
  the original attempt/evaluation, marks the affected projection `needs_review` when material, and
  rejects a stale expected version. A later independent attempt may resolve the observation with an
  explicit superseding event; nothing is silently overwritten.
  Acceptance: `uv run pytest tests/invariants/test_i4_disputes.py -q`.
  Allowlist: `backend/roleward/engine/runtime/assessment.py`,
  `backend/roleward/engine/runtime/evidence.py`, `backend/tests/invariants/test_i4_disputes.py`.
  Backlog: I4-02 · S5-02 · T20.
  **Done 2026-12-05:** `8e50ee3` (merge `160da7a`). 14 tests. A filing re-reads the judgement and its
  attempt; a repeat returns the already-filed review, a different review of the same judgement and kind
  is `STALE_VERSION` naming `expected 0` versus the stored version, and nothing is written. One review
  note per reviewed skill records the canonical review key, kind, materiality and the judgement version
  read; only a **material** review adds a contradicting `candidate_correction` evidence record per judged
  objective. Materiality reuses I4.03's fold rule, so only a `demonstrated` projection is downgraded to
  `needs_review`; an immaterial review stores its rationale and leaves the projection hash and
  `updated_at` untouched. Resolution is the only superseding event: it writes the note at version 2 with
  `resolved`, requires a later unassisted attempt whose own judgement published `met`, and keeps the
  original attempt and evaluation intact.

- [x] **I4.05 · Project next action and readiness** · lane D · est 0.9 · deps: I4.03
  Implement `get_next_action` and `get_readiness`: deterministic recommendation order, evidence-linked
  reasons, no silent plan change, and per-requirement coverage `adequate`/`partial`/`missing` with a
  review flag. The denominator is actual job requirements, split essential/desirable; inferred topics
  are separate. Unknown mapping is `missing`, never `adequate`; no percentage or hiring probability.
  Acceptance: `uv run pytest tests/invariants/test_i4_readiness.py -q`.
  Allowlist: `backend/roleward/engine/runtime/readiness.py` (new),
  `backend/roleward/adapters/persistence/projections.py`,
  `backend/tests/invariants/test_i4_readiness.py`.
  Backlog: I4-03 · S5-03/04 · T26.
  **Done 2026-12-05:** `695cfe8` (merge `72bb885`). 34 tests. Coverage is folded per requirement from
  the pinned job snapshot and the stored skill projections: `adequate`/`partial`/`missing` with a review
  flag, an unknown mapping is `missing`, inferred topics stay out of the denominator, and the result
  carries counts and states only — no percentage, no score, no hiring probability. The next action
  follows the published order (review, missing essential, smallest partial gap, earliest unfinished) and
  writes no plan record; both views cache under the plan version with the journal watermark. **X.10**
  binds the `ReadinessStore` port (`readiness_records`, `stored_readiness`, `store_readiness`,
  `stored_next_action`, `store_next_action`, `report_key` and the two projection kinds).

- [ ] **Wave 1 checkpoint · Internal** — Scheduler T11–T13; generation/approval T10/T14; pack and
  retrieval invariants; lesson/session/citation/tutor paths; assessment T17–T19; evidence T20/T21;
  readiness T26. Full backend gate green. Merge order: A, B, C, D; no mount edits yet.
  **Not recorded as its own gate:** I3.06 and I4.01 merged after wave 2 had started (`6340179`,
  `de9933d`), so this wave never closed exactly as written and no gate receipt names it. Its command
  set is covered by the per-card acceptances above and by later full runs: the Internal 0 gate at
  `42a30f5` (2728 passed) and CP13 receipt row 5 (3043 passed). Not ticked.

## Wave 2 — Routes, transport and the remaining I4 services

- [x] **I2.06 · Expose plan routes (unmounted)** · lane A · est 0.7 · deps: I2.04, I2.05
  Define unmounted `POST/GET /api/v1/journeys/{id}/plans`, `GET /plans/{version}`, `POST
  /plans/{version}/approve` and the operation status read. Scope and CSRF before body; expected
  versions; typed errors; no transport artifact edits.
  Acceptance: `uv run pytest tests/api/test_i2_plans.py -q`.
  Allowlist: `backend/roleward/api/plans.py`, `backend/roleward/api/routes/plans.py`,
  `backend/tests/api/test_i2_plans.py`.
  **Done 2026-12-05:** `94d47e8` (merge `18cc1e8`). Five unmounted paths — generate, list, read one
  version, approve, run status — each with its own request/response models, a `PlanSurface` seam bound
  on `app.state`, and **no body parameter on the writes**, so scope and CSRF resolve before a byte is
  parsed. `create_app` and the committed `openapi.json` still carry no plan path; a foreign and an
  unknown journey answer identically with the body undecoded. 44 tests. **Note:** the plan item is
  named by version, so the surface must resolve a version to exactly one lineage and refuse
  `AMBIGUOUS_ENTITY` otherwise. **X.10 needs `api/composition.py` added to its allowlist** to bind
  `PlanSurface` — that makes five production paths, inside the card rule.

- [x] **I3.09 · Expose notebook, pack, lesson, session and tutor routes (unmounted)** · lane B · est 0.9 · deps: I3.04, I3.08, I3.11
  Define unmounted routes for pack preparation, notebook read/selection, private source admission,
  lesson materialisation, session start/resume, exposure events, tutor turn and the tutor SSE stream
  with polling fallback. Bounded body, scope first, CSRF on writes, typed errors, no private content
  in logs.
  Acceptance: `uv run pytest tests/api/test_i3_notebook.py tests/api/test_i3_sessions.py -q`.
  Allowlist: `backend/roleward/api/notebook.py`, `backend/roleward/api/routes/notebook.py`,
  `backend/roleward/api/sessions.py`, `backend/roleward/api/routes/sessions.py`,
  `backend/tests/api/test_i3_notebook.py`, `backend/tests/api/test_i3_sessions.py`.
  **Done 2026-12-05:** `7dead4e` (merge `9e53740`). Nine unmounted surfaces — pack preparation,
  notebook read/selection, private preview/confirm, lesson materialisation, session start/resume,
  exposure, tutor turn, SSE stream and polling fallback. Scope and CSRF resolve before any body is
  decoded, foreign and unknown journeys/sessions answer identically, every write has a bounded body and
  a typed refusal, the SSE terminal frame and the poll carry the same committed turn, an early stream
  close retains an interrupted draft with no turn, and no private sentinel reaches a log record.
  23 tests. `create_app` still exposes none of these paths. **X.10** binds `notebook_surface`,
  `notebook_admission_service` and `session_surface`, includes both routers, and regenerates OpenAPI
  and the client types.

- [x] **SEARCH.03 · Wire live search into pack preparation and the demo** · lane B · est 1.0 · deps: SEARCH.01, SEARCH.02, SEARCH.04, I3.01, I3.02
  Switch `prepare_source_pack` between fixture and live search by `ROLEWARD_SEARCH_MODE`, record the
  provider/query/result provenance, index only permitted passages, recompute coverage and expose
  live/discovered/selected/limited source cards. Add the live demo: one objective with a missing
  facet fetches a real Learn/MDN/Wikipedia/Stack Exchange source and cites an exact passage; a 429 or
  extraction failure shows limited mode. Add the live smoke command/report; no key is required for
  the free path.
  Acceptance: `uv run pytest tests/invariants/test_i3_live_search.py -q` and one bounded live smoke
  recorded under `docs/evidence/i2/cp13/search-demo.json`.
  Allowlist: `backend/roleward/engine/runtime/notebook.py`, `backend/roleward/dev/search.py`,
  `backend/tests/invariants/test_i3_live_search.py`, `docs/evidence/i2/cp13/search-demo.json`.
  **Done 2026-12-05:** `eb730e0` (merge `a61fcf3`). The live smoke is
  [`search-demo.json`](../docs/evidence/i2/cp13/search-demo.json): live mode, outcome `ready`, 2
  queries, 18 discovered, 5 fetched, 3 selected, 5 captured, one exact citation and 0 refusals;
  `tests/invariants/test_i3_live_search.py` is inside receipt row 5 (3043 passed).

- [x] **SEARCH.04 · Add the AI research-query planner** · lane B · est 1.0 · deps: SEARCH.01, X.06, I3.01
  Add the `research-query/v1` prompt and typed `ResearchQueryProposal` contract. The planner sees the
  objective, rubric criteria, missing facet labels, target technology/version, eligible domains and
  remaining budget, and proposes query text, facet, rationale, domain hint, source type and priority.
  The runtime validates the public-safe field set, rejects a URL or private field, caps at 9 queries,
  dedupes, allows one repair and at most one follow-up round from the recomputed coverage report and
  public result titles. Record and display the approved plan; the model never fetches a page.
  Acceptance: `uv run pytest tests/invariants/test_i3_query_planner.py -q`.
  Allowlist: `backend/roleward/engine/contracts/research.py`,
  `backend/roleward/prompts/tasks/research-query/**`, `backend/roleward/engine/runtime/notebook.py`,
  `backend/tests/invariants/test_i3_query_planner.py`.
  **Done 2026-12-05:** `5ceeb9d` (merge `6edab24`). `ResearchQueryProposal` (objective id, facets,
  queries, rationale) and nested `ProposedResearchQuery` (facet, query_text, rationale, domain,
  source_type, priority) — no URL, scope, owner, budget or fetch field. The planner input carries ten
  public fields; an unknown field is a `TypeError`, and URLs, emails, private markers and multi-line
  values are refused in every public field. The rendered context contains no `backend-01` candidate or
  advert text. Caps, dedupe, one repair and one follow-up round are proved; 49 focused tests (100 with
  the contract suite). Owner-granted `SEARCH.04-SCHEMA` published both models; the boundary rule
  updated the two inventory assertions. 50 v3 schema files, all pre-existing bytes identical.

- [x] **I4.06 · Render the Obsidian export** · lane C · est 1.2 · deps: I2.05, I4.03
  Implement `export_journey` and `JourneyExport`: YAML front matter, eight sections, weekly tables,
  checkboxes, at least three meaningful Mermaid sources, appendices A/B/C, source manifest with
  versions and verification status, master prompt with syllabus and grounding instructions, warnings.
  Deterministic ordering; injected clock; default omit raw answers; no contact details, employer
  identity/URL, private bytes or secrets. Bounded output size.
  Acceptance: `uv run pytest tests/invariants/test_i4_export.py -q`.
  Allowlist: `backend/roleward/engine/runtime/export.py` (new), `backend/roleward/engine/contracts/export.py`,
  `backend/tests/invariants/test_i4_export.py`.
  Backlog: I4-04 · L4-01 · T26/LK-11.
  **Done 2026-12-05:** `04e5dfd` (merge `2470e01`). No card-specific count was recorded; the module
  `tests/invariants/test_i4_export.py` is inside receipt row 5 (3043 passed).

- [x] **I4.07 · Delete a journey and its derived data** · lane D · est 1.0 · deps: X.04, I4.03
  Implement `delete_journey`: expected journey version, scope check, one transaction deleting records,
  events, runs, idempotency keys, plan documents, notebook, lessons, passages/FTS rows, projections
  and export artifacts; write a hashed receipt; leave the shared catalog and public sources untouched.
  Prove no retrieval, readiness, export or citation remains; a second actor gets the identical missing
  response.
  Acceptance: `uv run pytest tests/invariants/test_i4_deletion.py -q`.
  Allowlist: `backend/roleward/engine/runtime/deletion.py` (new),
  `backend/roleward/adapters/persistence/deletion.py` (new),
  `backend/tests/invariants/test_i4_deletion.py`.
  Backlog: I4-04 · S6-03 core · T27.
  **Done 2026-12-05:** `187c24e` (merge `ab497f9`). 10 tests. One `BEGIN IMMEDIATE` transaction removes
  every journey-owned record version, event, run and checkpoint, replay guard, plan document, notebook,
  lesson, passage and FTS row, projection/export cache, spend row and the journey row, then writes an
  owner-scoped hashed receipt; the shared catalog and public/owner-scoped rows stay byte-identical. The
  proofs: a stale version writes nothing; an injected mid-transaction failure rolls the whole inventory
  back; no retrieval or FTS row survives; readiness and the export's approved-plan read return the
  identical missing response; a stored citation becomes unavailable without repointing; a second actor
  is denied identically before and after deletion. **Notes for I4.09/X.10:** export persistence lives in
  `projections` kind `export` (there is no exports table), and idempotency keys are linked only by run id.

- [x] **I4.09 · Delete an account and its retained data** · lane D · est 0.9 · deps: I4.07
  Implement `delete_account`: owner scope, expected account version, one transaction deleting every
  journey and derived row (records, events, runs, idempotency keys, plan documents, notebooks,
  lessons, passages/FTS, projections, exports, receipts) plus credentials and sessions; write a hashed
  receipt; leave the shared catalog and public sources unchanged. Add the scoped `DELETE /api/v1/account`
  route with the same confirmation and CSRF rules as other writes. Prove no retrieval, export or
  session survives; a foreign actor cannot delete another account.
  Acceptance: `uv run pytest tests/invariants/test_i4_account_deletion.py tests/api/test_i4_account.py -q`.
  Allowlist: `backend/roleward/engine/runtime/deletion.py`,
  `backend/roleward/adapters/persistence/deletion.py`, `backend/roleward/api/deletion.py`,
  `backend/roleward/api/routes/deletion.py`, `backend/tests/invariants/test_i4_account_deletion.py`,
  `backend/tests/api/test_i4_account.py`.
  Backlog: S6-03 local core · US-17.
  **Done 2026-12-05:** `20479c5` (merge `63561e8`). 18 tests (11 invariant, 7 API). One transaction
  removes every owner journey and its full inventory, then the credential, all sessions and every prior
  receipt, and writes a hashed account receipt; the `owners` anchor is kept deliberately because its
  foreign key would otherwise cascade the receipt away, so the receipt stays readable and owner-scoped.
  Journey-less public sources stay by design; account generation is `max(1, highest journeys.version)`.
  The unmounted `DELETE /api/v1/account` enforces CSRF, explicit confirmation, the account version and a
  4 KiB bound. **Follow-up fixed forward:** I4.08's route-list assertion was updated in `e7d265f` to
  include the account path (direct boundary assertion; nothing else touched). `tests/api` is 446 green.

- [x] **I4.08 · Expose assessment, readiness, export and deletion routes (unmounted)** · lane D · est 0.9 · deps: I4.02, I4.05, I4.06, I4.07
  Define unmounted routes for attempt submission, assessment/feedback read, dispute, progress,
  readiness, export download and journey deletion. Scope first, expected versions, idempotent submit,
  bounded bodies, no raw response in telemetry or errors.
  Acceptance: `uv run pytest tests/api/test_i4_assessment.py tests/api/test_i4_readiness.py
  tests/api/test_i4_export_delete.py -q`.
  Allowlist: `backend/roleward/api/assessment.py`, `backend/roleward/api/routes/assessment.py`,
  `backend/roleward/api/readiness.py`, `backend/roleward/api/routes/readiness.py`,
  `backend/roleward/api/export.py`, `backend/roleward/api/routes/export.py`,
  `backend/roleward/api/deletion.py`, `backend/roleward/api/routes/deletion.py`,
  `backend/tests/api/test_i4_assessment.py`, `backend/tests/api/test_i4_readiness.py`,
  `backend/tests/api/test_i4_export_delete.py`.
  **Done 2026-12-05:** `bd896ea` (merge `9bab7fa`). Nine paths: attempt submit, assessment, feedback,
  review filing, progress, readiness, export render, export download and journey delete, served through
  four structural Protocols X.10 binds on `app.state`. Scope and CSRF sit in `journey_scope` plus a
  scope-filtered journey read **before any body byte**; a stale version is the engine's `STALE_VERSION`
  with no write; a replay returns the original attempt with `replayed` true. Explicit caps per write
  (256 KiB attempt, 4 KiB assessment/review/export/delete) with typed 413/415. The export download is
  `text/markdown; charset=utf-8` with a filename built only from the approved plan version, and a missing
  export is `NOT_FOUND` rather than an empty file. Log and error captures carry no attempt text,
  criterion excerpt, export body or private marker. 30 tests; `create_app` still exposes none of it.

- [x] **X.10 · Mount the new surface and publish transport artifacts** · orchestrator/lane A · est 1.0 · deps: I2.06, I3.09, I4.08
  Mount every router once, update the router docstring, regenerate `openapi.json` and
  `frontend/src/api/generated.d.ts`, and add the registration tests. This is the only card that edits
  `app.py`, `openapi.json` or the generated client.
  Acceptance: `uv run python -m roleward.dev export-openapi --check && uv run pytest
  tests/api/test_openapi.py tests/security/test_secret_handling.py -q`; then from `frontend/`
  `npm run gen:api && git diff --exit-code -- src/api/generated.d.ts`.
  Allowlist: `backend/roleward/api/app.py`, `backend/roleward/api/routes/__init__.py`,
  `backend/openapi.json`, `frontend/src/api/generated.d.ts`, `backend/tests/api/test_openapi.py`,
  `backend/tests/api/test_i2_i4_registration.py`.
  **Orchestrator decision 2026-12-05 — split into two staged cards, both on lane D.** By the close of
  wave 2 this card had inherited the SQLite committers and handler bindings for sixteen operations
  (including three contract mismatches to reconcile) as well as four router mounts and two generated
  artifacts: more than one worker session and more than the five-production-path rule. It is staged as
  **X.10a** (bind the handlers and stores in `api/composition.py` and the persistence adapters) and
  **X.10b** (mount the routers and regenerate `openapi.json` and `generated.d.ts`). The output is
  unchanged, the allowlists do not overlap, and the owner may recombine them. `X.11` depends on both.
  **X.10a done 2026-12-05:** `2cdf0a2` (merge `8fed423`). All sixteen operations bound through a new
  SQLite store set (`adapters/persistence/plans.py`, `evaluations.py`, `exports.py`, `memory.py`), the
  plan draft committer, the approval store (one `BEGIN IMMEDIATE` activation writing approved version,
  journey pointer and receipt), the plan-document store, the assessment replay guard and the export
  store over `projections` kind `export`; `assistance_for_next_attempt` runs before `submit_attempt`.
  96 focused tests including a composition-binding suite. **Decisions:** `RecordExposurePayload` is a
  reading-completion exposure, so its handler derives the session/lesson from the approved plan and
  returns the persisted completion `Evidence` (ceiling `familiar`, id derived from the exposure event for
  replay safety), refusing a concept-targeted objective as `POLICY_REJECTED`; `start_session` keeps the
  registered `StudySession` result with `StartedSession` as a route projection; its `replay_key` stays
  unconsumed because resumption is the idempotency rule; `review_evaluation` maps `expected_version=0`.
  **Not wired:** observation minting from assessments (the assessment returns only the `Evaluation`) and
  the export book manifest (no book store exists).
  **X.10b done 2026-12-05:** `85198a6` (backend mount) + `014f132` (client), merges `33595ca`/`5d401ab`.
  Seven routers mounted under `/api/v1/journeys`, `/api/v1/sessions`, `/api/v1/operations` and
  `/api/v1/account`; seven storage-backed surfaces on `app.state`. Proof: the published 48 operations
  equal exactly the 48 the mounted routers declare with no duplicate path+method (30 are new), every
  protected operation is 401 unauthenticated, ten new unsafe routes are 403 without `X-CSRF-Token`, a
  stranger's and an unknown journey are identical `NOT_FOUND`, and the document carries no synthetic
  secret, planner-prompt sentence or fixture email. `export-openapi --check` clean, `tests/api` 452,
  full suite 2857, and **`gen:api` now produces no diff** — the client drift opened at X.04 is closed.
  **Protocol gap for a follow-up:** `SessionSurface.record_exposure`/`start_turn` carry no session id
  although the routes name one in the path, so the surface resolves the active session and refuses a
  journey with several active sessions as an explicit ambiguity. The OpenAPI hoist also now compares
  inline definitions with published components after relocating nested refs.
  **Done 2026-12-05:** X.10a `2cdf0a2` (merge `8fed423`) and X.10b `85198a6` + `014f132` (merges
  `33595ca`/`5d401ab`): `tests/api` 452, full backend suite 2857, `export-openapi --check` clean and
  `gen:api` no diff.

- [x] **X.11 · Enforce operation budgets and rate limits** · lane D · est 0.7 · deps: X.09, X.10
  Wire per-owner counters and ceilings for plan generation, research runs, tutor turns and export;
  return typed `BUDGET_EXCEEDED`/429 with `Retry-After`; ensure a cap stops work before a model call and
  preserves inputs. Add telemetry counts without content.
  Acceptance: `uv run pytest tests/security/test_i2_i4_budgets.py tests/api/test_i2_i4_limits.py -q`.
  Allowlist: `backend/roleward/engine/runtime/runner.py`, `backend/roleward/api/middleware.py`,
  `backend/roleward/api/settings.py`, `backend/tests/security/test_i2_i4_budgets.py`,
  `backend/tests/api/test_i2_i4_limits.py`.
  **Done 2026-12-05:** `66387e7` (merge `fbb5964`). 25 tests. A rolling per-owner and per-journey ledger
  in `runner.py` with ceilings plan 10, research 20, tutor 200 and export 20 over a documented
  86,400-second window; a refused family stops before the claim, step or write and leaves the run
  `needs_input` with no attempt or checkpoint; a retry or replay spends one slot; refusals log
  operation/decision/limit/count/window and no identifiers; the $30 live ledger is untouched.
  **Follow-up `X.11-WIRE`:** the mounted surfaces were outside this card's allowlist, so the counters are
  not yet attached to the live routes; that wiring is dispatched separately.
  **X.11-WIRE done 2026-12-05:** `7a157c6` (merge `24a111b`). The composition's `OwnerOperationLedger` is
  wired into the mounted plan runner plus the notebook, session and export surfaces; each of the four
  live routes spends one slot and returns 429 `BUDGET_EXCEEDED` with `Retry-After` at the ceiling, while
  same-key replays and uncounted reads are unaffected. `export-openapi --check` clean, 11 budget tests,
  full suite 2879. **Its test fixture aligns one synthetic journey record to the journey scope the plan
  runtime reads because the route writes it owner-scoped — that is F-GOLDEN-01 being worked around in a
  fixture, and the product defect remains.**

- [x] **Wave 2 checkpoint · Internal** — All new routes mounted once; OpenAPI and generated client
  drift clean; auth/CSRF/scope on every route; SSE framing and polling fallback; budget caps proven;
  full backend gate green.
  **Done 2026-12-05:** `fcbcecb` records wave 2 complete. The mount proof is X.10b (`33595ca`): 48
  published operations equal the 48 mounted routes, 401/403/scope denials hold, `npm run gen:api`
  produced no diff and `uv run pytest tests/api -q` → 452 passed; the ceilings are wired by X.11-WIRE
  (`24a111b`) with `uv run pytest -q` → 2879 passed.

## Wave 3 — Web workspace

- [x] **W.01 · Build the plan page** · lane A · est 1.0 · deps: X.10
  Plan draft/preview, weekly budget table with capacity and scheduled minutes, uncovered objectives
  with reasons, prerequisite order, approve action with expected version, stale-version reload without
  discarding edits, and a clear loading/error/empty state. Keyboard and focus handling; no mastery or
  readiness claims on the page.
  Acceptance: `npm run test -- --run src/features/plan/PlanPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/plan/**`, `frontend/src/api/plans.ts`.
  **Done:** `01f01e3` (merge `5f5a9e9`). Verified in the integration tree: 16 tests passed, typecheck and
  lint clean. The weekly table is the document's committed rendering and the summary's capacity and
  scheduled totals sit beside it (F-WEB-02); the contract names neither the stale record that moved nor
  an uncovered objective's priority (F-WEB-04), so the page states the former generically and renders
  the latter's reason only.

- [x] **W.01b · Generate the plan from the plan page** · lane A · deps: W.01, X.10b
  The mounted generate route passed the golden journey but no frontend module called it, so the browser
  core path stopped at the review step: notebook and progress answer `NOT_FOUND` until a plan version is
  approved. Adds `generateJourneyPlan` with typed `STALE_VERSION`/`IDEMPOTENCY_CONFLICT` outcomes and a
  generate action in the plan page's empty state that sends the journey version the page read.
  Acceptance: `npm run test -- --run src/features/plan/PlanPage.test.tsx && npm run typecheck && npm run lint`.
  Allowlist: `frontend/src/features/plan/**`, `frontend/src/api/plans.ts`.
  **Done:** `5b9a714` (merge `61e2d11`). Verified in the integration tree: 21 plan tests passed, typecheck
  and lint clean. The committed receipt renders and the collection re-reads so the draft appears without
  a browser reload; a stale refusal shows both versions with an explicit journey reload (F-WEB-07).

- [x] **W.02 · Build the sources panel** · lane B · est 1.2 · deps: X.10
  Objective, selected/available sources, coverage facets, `ready`/`limited`/`blocked` states with
  reasons, include/exclude controls with expected version, selected-only mode, research retry and an
  honest unavailable state. Show whether a source came from the frozen corpus, a private upload or
  live search, with publisher/authority and retrieval date. Show the approved research plan
  (facets, queries, rationale, uncovered facets) and the follow-up/limited reason. Preserve the draft
  and conversation across a selection change.
  Acceptance: `npm run test -- --run src/features/notebook/SourcesPanel.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/api/notebook.ts`.
  **Done:** `1e0dd68` (merge `24c0924`). Verified in the integration tree: 20 tests passed, typecheck and
  lint clean. The notebook read publishes no evaluation, so an unassessed source states its absent
  authority; the selection route takes no `Idempotency-Key` and publishes no `replayed`, so replay is
  not claimed; the planner's per-query rationale is unpublished and only the recorded query text is
  shown (F-WEB-03).

- [x] **W.03 · Build the private source upload flow** · lane B · est 0.8 · deps: I3.10, W.02
  Add text, PDF and fixture-URL notebook sources with paste fallback, scanned/malformed refusals,
  editable preview, explicit confirmation, a private-source label, and exclude/delete controls. A
  failed upload preserves the draft and never resets the conversation.
  Acceptance: `npm run test -- --run src/features/notebook/SourceUpload.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/api/notebook.ts`.
  **Done:** `d2f2cf6` (merge `3a7f25c`). Verified in the integration tree: 15 tests passed, typecheck and
  lint clean. Text and public-page sources preview, edit, re-preview and confirm; a refused upload keeps
  the draft. The PDF entry point is disabled with its recorded reason (F-CONTRACT-01, fixed by X.12) so
  the control never hand-writes unpublished query names; exclusion is the only post-commit control
  because the contract has no source-delete route.

- [x] **W.04 · Build the notebook and tutor page** · lane B · est 1.5 · deps: W.02, W.03, X.10
  Lesson body, exercise and visible rubric; persistent chat with hint/direct-solution controls;
  provisional streaming with a polling fallback; citation anchors that open the exact passage;
  limited-mode banner; publisher/version and retrieval date on the source inspector; draft and last
  exchange restored after reload; final validated answer only.
  Acceptance: `npm run test -- --run src/features/notebook/NotebookPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/api/sessions.ts`,
  `frontend/src/api/notebook.ts` (additive; the PDF path X.12 unblocked).
  **Done:** `a0faced` + `70c1a4e` (merge `bcd6fc4`). Verified in the integration tree: 35 notebook and
  upload tests passed, typecheck and lint clean. **F-WEB-06:** the first commit accepted a limited pack
  automatically and was rejected before merge; `70c1a4e` stops at a limited state and materialises only
  after one explicit acceptance, with tests proving no lesson request before it. Citations resolve their
  exact excerpt through `readJourneyPassage`; the final answer comes only from the completed frame or the
  polled operation; the PDF source path is enabled with the typed query contract.

- [x] **W.05 · Build the assessment page** · lane C · est 1.2 · deps: X.10
  Rubric before submission, bounded response form with attempt number and assistance, feedback with
  per-criterion results and rationale, retry, dispute/correction with expected version, and explicit
  `insufficient_evidence`/`not_met` states. Show the frozen lesson, pack and rubric versions on the
  attempt so a later refresh cannot be mistaken for the judged material. Never show a hiring chance or
  a model-only overall grade.
  Acceptance: `npm run test -- --run src/features/assessment/AssessmentPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/assessment/**`, `frontend/src/api/assessment.ts`.
  **Done:** `762b373` (merge `775c0ca`). Verified in the integration tree: 22 tests passed, typecheck and
  lint clean. The frozen target arrives as validated router-entry state because no route lists
  activities or rubrics; a direct visit shows the honest open-from-the-lesson state, and the review-note
  version is the contract's own 0/1.

- [x] **W.06 · Build the progress dashboard** · lane C · est 1.0 · deps: W.05
  Separate activity completion from skill evidence, show study time, attempts and skill states, link
  every `demonstrated` state to its evidence and rubric, show `needs_review` distinctly, and keep
  skipped/completed activities from implying mastery.
  Acceptance: `npm run test -- --run src/features/progress/ProgressPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/progress/**`, `frontend/src/api/progress.ts`.
  **Done:** `c3d2062` (merge `322c162`). Verified in the integration tree: 28 tests passed, typecheck and
  lint clean. The progress read publishes only the next-action report, so the page renders the
  recommendation and a distinct preparation-evidence region and names the unpublished fields in a
  limitation panel (F-WEB-05); a null next action is never read as readiness.

- [x] **W.07 · Build the readiness page** · lane D · est 1.0 · deps: I4.05, X.10
  Group actual requirements by `adequate`/`partial`/`missing` with a review flag, show evidence IDs,
  assessment method and remaining work, separate inferred preparation topics, explain each
  recommendation, and state that readiness is preparation evidence, not a hiring prediction.
  Acceptance: `npm run test -- --run src/features/readiness/ReadinessPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/readiness/**`, `frontend/src/api/readiness.ts`.
  **Done:** `48a874f` (merge `1db41c3`). Verified in the integration tree: 20 tests passed, typecheck and
  lint clean. The published report carries requirement identifiers, coverage, evidence and objective
  ids, the runtime reason and the next action; it does not carry requirement wording, a per-row
  assessment method or the inferred topics (F-WEB-01), so the page renders the published fields and
  says so rather than inventing them.

- [x] **W.08 · Build the export page** · lane D · est 0.8 · deps: I4.06, X.10
  Preview the generated `obsidian.md`, show warnings and section presence, download as UTF-8
  `obsidian.md`, and state what was omitted for privacy. Handle a failed or oversized export safely.
  Acceptance: `npm run test -- --run src/features/export/ExportPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/export/**`, `frontend/src/api/export.ts`.
  **Done:** `3011ae5` (merge `a57189a`). Verified in the integration tree: 28 tests passed, typecheck and
  lint clean. An oversized render is refused and never truncated, the manifest stays metadata-only, and
  the page states the two privacy omissions in its own words.

- [x] **W.11 · Build the account data controls** · lane D · est 0.8 · deps: I4.09, W.09
  Add the signed-in account deletion flow: what is deleted and what is retained, a typed confirmation,
  CSRF and expected version, a clear pending/error/complete state, sign-out after success, and no
  dark-pattern default. Link it from the existing data page without changing the privacy wording.
  Acceptance: `npm run test -- --run src/features/settings/AccountData.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/settings/**`, `frontend/src/api/account.ts`.
  **Done:** `c237683` (merge `0b3efe2`). Verified in the integration tree: 24 settings tests passed,
  typecheck and lint clean. The generation is the highest journey version (1 only with no journey), the
  confirmation is the exact signed-in email and is never the default focus, a stale refusal keeps the
  typed text, and the receipt is rendered before one sign-out. Only the availability claims changed on
  the data page; the stored/provider/retention/telemetry paragraphs are pinned byte-identical by test.
  **W.11b mount:** `296a9f1` (merge `33847e2`) renders the region inside the page's main landmark so the
  copy's `#account-deletion` anchor resolves; 28 settings tests green. Its report found the Playwright
  `shell.spec.ts` data-page assertions stale (five h2, "export is not available", zero buttons), fixed
  under the boundary-change rule in `13898bf`: 16 shell tests and the whole 26-test browser suite pass
  and the build is green.

- [x] **W.09 · Wire the core-path shell** · orchestrator/lane B · est 0.5 · deps: W.01, W.04
  Add the plan and notebook routes behind the session guard; one top-level heading per page;
  navigation and skip link updated; focus moves on route change; no layout rewrite. This is the only
  web card that edits `routes.tsx` and `Layout.tsx` for the core path. It can run as soon as W.01 and
  W.04 land; it does not wait for W.05–W.08.
  Acceptance: `npm run test -- --run src/app/App.test.tsx && npm run typecheck && npm run lint`.
  Allowlist: `frontend/src/app/routes.tsx`, `frontend/src/components/Layout.tsx`,
  `frontend/src/app/App.test.tsx`, `frontend/src/components/Layout.test.tsx`.
  **Done:** `f3da3af` (merge `bf19279`). Verified in the integration tree: 27 tests passed, typecheck and
  lint clean. `/journey/plan` and `/journey/notebook` sit behind the session guard and resolve the
  journey from the account's own list rather than a guessed id; focus moves to the new h1 on navigation
  and not on first load, so the skip link stays the first stop; no existing route or landmark changed.
  One scoped `react-refresh` disable is stated in a JSDoc rationale because the route table can never be
  a Fast Refresh boundary and the card's allowlist forbids a new module.

- [x] **W.10 · Wire the assessment, progress, readiness, export and account routes** · lane B · est 0.5 · deps: W.05, W.06, W.07, W.08, W.11, W.09
  Add the remaining workspace routes, navigation entries and focus handling; keep the shell's existing
  landmarks and error boundary. This is the only other card that edits `routes.tsx`.
  Acceptance: `npm run test -- --run src/app/App.test.tsx && npm run typecheck && npm run lint`.
  Allowlist: `frontend/src/app/routes.tsx`, `frontend/src/components/Layout.tsx`,
  `frontend/src/app/App.test.tsx`, `frontend/src/components/Layout.test.tsx`.
  **Done:** `8e84eb0` (merge `094c860`). Verified in the integration tree: 55 route tests and the full
  **482 Vitest** suite passed, typecheck and lint clean. One shared `JourneyRoute` resolver supplies
  every `journeyId` with loading, failed-with-retry and no-journey states and hands focus to the page's
  own heading; the assessment route renders the page bare so it keeps its validated target state. No
  page folder was touched.

- [x] **X.12 · Publish the three contract seams the web cards need** · lane A · deps: X.10b, I3.02
  The PDF preview already reads four query parameters, the tutor stream already emits three frame
  documents and the passage index already holds the excerpt a citation quotes, but none reached the
  generated client, so three web cards were blocked by the exported contract rather than by behaviour.
  Declares the PDF query metadata, publishes `TutorTurnStreamFrame` (`text_delta` / `completed` /
  `error`), and adds `GET /journeys/{journey_id}/passages/{span_id}` through a new scoped
  `LessonStore.stored_passage`. Owner-approved 2026-12-06 for the regenerated artifacts.
  Acceptance: the focused API and persistence suites, `export-openapi --check`, `export-schemas
  --check`, `check-migrations`, the isolation suite, `gen:api` idempotent, typecheck and lint.
  Allowlist: `backend/roleward/api/routes/{notebook,sessions}.py`, `backend/roleward/api/{notebook,sessions,app}.py`,
  `backend/roleward/engine/runtime/lesson.py`, `backend/roleward/adapters/persistence/lessons.py`,
  `backend/openapi.json`, `frontend/src/api/generated.d.ts`, the three API test modules and
  `backend/tests/persistence/**`.
  **Done:** `f0ebc17` (merge `d16160a`). Verified in the integration tree: 143 focused backend tests and
  13 isolation tests passed; `uv run python -m roleward.dev export-openapi --check`,
  `export-schemas --check` and `check-migrations` clean; `npm run gen:api` produced no diff; typecheck,
  lint and Pyright 0/0/0 clean. The publisher stays optional because the server accepts a missing one; the four parameters are documented through
  `openapi_extra` so FastAPI's own 422 cannot replace the shared `INVALID_DOCUMENT` envelope.

- [x] **Wave 3 checkpoint · Internal** — Typecheck, lint, component tests and build green; axe 0 on
  every new route at every impact; keyboard path through plan → notebook → assessment → progress →
  readiness → export; no console error in the browser run.
  **Done 2026-12-06:** `9b01ee8` records the wave-3 close: `npm run typecheck`, `npm run lint` and
  `npm run build` clean, `npm run test -- --run` → 482 Vitest and `npm run test:e2e` → 26 Playwright at
  that point. The axe and keyboard half ran in G.03's final browser suite (receipt row 18: 36
  Playwright, axe 0 at every impact on all seven routes, keyboard-only pass), so the checkpoint is
  ticked on that evidence rather than claimed at `9b01ee8`.

## Wave 4 — Golden journey, hardening and close

**Ordering:** G.01 and G.02 run immediately after X.10, before the UI breadth; they are the run's
backend proof. G.03–G.06 follow the web cards.

- [x] **G.01 · Prove the golden backend journey** · lane A · est 1.2 · deps: Wave 2
  Exercise Engine Spec §9.1 through the real app and a temporary SQLite database with frozen
  `backend-01` inputs: analysis → reviewed gap → plan → pack → lesson → three attempts (initial,
  assisted, independent) → evaluation → evidence/projection → readiness → export → restart → replay.
  Assert historical attempts survive, the independent pass is scoped, the readiness counts match
  accepted evidence, and a restart reproduces the same projection at the same watermark.
  Acceptance: `uv run pytest tests/invariants/test_i2_i4_golden.py -q && uv run python -m
  roleward.dev check-fixtures`.
  Allowlist: `backend/tests/invariants/test_i2_i4_golden.py`, `backend/tests/fixtures/i2_i4/**`.
  **Done:** `9fa453a` (merge `115f850`), repaired at `97f7068` (merge `5e90b92`). Verified in the
  integration tree: 9 golden tests passed; `check-fixtures` clean, 3 scenarios. All 19 steps reach
  the mounted routes with no seeded material.

- [x] **G.02 · Prove two-actor isolation across the new boundaries** · lane B · est 0.8 · deps: Wave 2
  Two synthetic sessions, two journeys and known foreign identifiers across plans, packs, passages,
  notebooks, lessons, sessions, turns, attempts, evaluations, evidence, projections, readiness, export
  and deletion. Foreign and unknown responses are byte-identical; no trace or log carries content.
  Acceptance: `uv run pytest tests/invariants/test_i2_i4_isolation.py tests/security -q`.
  Allowlist: `backend/tests/invariants/test_i2_i4_isolation.py`, `backend/tests/security/**`.
  **Done 2026-12-05:** `13be8f6` + `1fd280f` + `7360b57` (merged with the milestone base in `d33dfb7`
  and integrated at `466fbf6`). Verified in the integration tree: **70 passed** (13 isolation + 57
  security). The F-GOLDEN-07 assertion is
  unchanged and now proves the refusal, so finding 3 is closed by `478d2ea` rather than by a test
  edit; the module docstring records findings 1–3 as closed.

- [x] **G.03 · Run the browser journey** · lane C · est 1.2 · deps: W.10, G.01
  Playwright against the built app and fixture API: sign in, review, generate/approve plan, open the
  idempotency lesson, inspect a citation, submit the three attempts, see the evidence change, read
  readiness, download the export, reload/resume, delete and confirm no retrieval. Add axe checks at
  every new route at every impact and a keyboard-only pass.
  Acceptance: `npm run test:e2e -- tests/e2e/i2-i4-journey.spec.ts && npm run build`.
  Allowlist: `frontend/tests/e2e/i2-i4-journey.spec.ts`, `frontend/tests/e2e/fixtures/**`.
  **Done:** `d3f7032` (merge `be824dc`). Verified in the integration tree: the whole browser suite passes
  **36 tests** and the build is green. Every step runs against the real mounted API the suite starts from
  a temporary migrated database: the gap decision, plan generation and approval, the pack, lesson,
  rubric and session on the assessable activity with the reading recommendation named but not taught, the
  citation's exact passage, three attempts with per-criterion judgements and no aggregate grade, the
  evidence and readiness, a reload that reuses the pack and resumes the session with its last turn, the
  export download read as non-empty UTF-8 Markdown with the eight sections, and the account deletion with
  its no-retrieval proof. **axe 0 at every impact on all seven routes** and a keyboard-only pass.
  **F-WEB-16:** the downloaded file is the server's `journey-export-plan-v2.md` while the page copy and
  the plan call it `obsidian.md`; the test asserts the server's exact name, and the copy needs correcting
  or the name reconciling at CP13.
  **First pass:** `7483554` (merge `3ea81e8`). 9 tests in 15.1s against the real fixture-mode API the
  suite starts from a temporary migrated database; **axe 0 at every impact on all seven new routes**,
  keyboard-only pass green, register → journey → frozen intake → three analyses → gap read → account
  deletion with its receipt and no-retrieval proof. It found **F-WEB-07** (no way to generate a plan,
  fixed in W.01b) and **F-WEB-08** (the review page minted a UUID v4 profile id, refused 422
  `INVALID_DOCUMENT`; fixed in `a71e83b`). Steps 3–11 are named in the file's pending block, not
  asserted as unreachable; the follow-up drives them in one pass.

- [x] **F-WEB-09b · Let the notebook page choose an assessable activity** · lane D · deps: F-WEB-09a, W.04
  The page bootstrapped from the single progress recommendation, which on a real plan is a reading
  activity the lesson route correctly refuses. It now reads the plan's activities and opens the
  recommended one when it carries a rubric, else the first assessable one in plan order, else announces
  that the plan schedules no assessed activity and prepares nothing; reading activities are listed as
  reading and offer no lesson control.
  Acceptance: `npm run test -- --run src/features/notebook/NotebookPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/api/plans.ts`.
  **Done:** `f4d9162` (merge `946db64`). Verified in the integration tree: 36 notebook tests (28 page +
  8 model), typecheck and lint clean, 505 Vitest in total. Two blocked cases proved by name and the picker
  re-runs the chain on the chosen activity's own route, objective and rubric.

- [x] **F-WEB-09a · Publish the approved plan's activities** · lane A · deps: none (owner option 1)
  A learner's first recommended activity is a reading activity, whose lesson the route correctly refuses
  because it has no frozen rubric, and no read published the plan's activities. Adds
  `GET /journeys/{id}/plans/{plan_version}/activities` with each activity's week, type, objectives,
  minutes, deliverable, rationale, dependencies and the frozen rubric joined from the scoped records,
  `null` where the plan froze none.
  Acceptance: `uv run pytest tests/api/test_i2_plans.py tests/invariants/test_i2_i4_isolation.py -q`,
  `export-openapi --check`, `gen:api`, typecheck.
  Allowlist: `backend/roleward/api/plans.py`, `backend/roleward/api/routes/plans.py`,
  `backend/roleward/api/app.py`, `backend/openapi.json`, `frontend/src/api/generated.d.ts`,
  `backend/tests/api/test_i2_plans.py`, `backend/tests/invariants/test_i2_i4_isolation.py`.
  **Done:** `c935286` (merge `68c7344`). Verified in the integration tree: 76 plan and isolation tests,
  494 Vitest, typecheck and lint clean, `export-openapi --check` clean, `gen:api` no diff. The reading
  activity answers `null` for both rubric members while the five assessed activities carry the rubric
  the generation froze; a foreign and an unknown version answer identically 404 with no-store.

- [x] **F-WEB-10 · Freeze the one rubric the scripted corpus can judge** · lane D · deps: none
  The browser journey's step 8 hit `502 INVALID_MODEL_OUTPUT`: the scripted assessor holds one case per
  output schema and every recorded judgement addresses the idempotency criteria, while the planner froze
  rubrics for five activities. Keeps criteria only on `idempotent-write-design`, so the committed
  scenario freezes exactly one rubric and the page's choice is judgeable, with activities, order, weeks,
  minutes, capacity, uncovered objectives and the eight-section document unchanged.
  Acceptance: `uv run pytest tests/adapters/test_i2_i4_assets.py tests/invariants/test_i2_i4_golden.py
  tests/invariants/test_i2_plan_generation.py tests/invariants/test_i2_plan_proposal.py -q` plus
  `check-fixtures`.
  Allowlist: the planner response asset and the three test modules.
  **Done:** `7d63273` (merge `d316b72`). Verified in the integration tree: 125 focused tests passed and
  `check-fixtures` is clean; the worker measured before and after with the real generator (one rubric
  record instead of five, the six activities, eight weeks, 585 minutes, 4800 capacity, uncovered
  objectives and the Markdown hash `de7731d5` identical) and the golden journey still judges
  NOT_MET/PARTIALLY_MET/MET. The phrase-rule test now proves itself with its own forbidding criterion
  (F-WEB-10-PROPOSAL-TEST).

- [x] **F-WEB-14a · Reuse an unchanged source pack, with an explicit research-again** · lane B · deps: none
  Prepare reused a pack only when coverage was adequate, so a limited pack was researched again on every
  page load, minting a research run, a pack version and a lesson version; a browser reload could not
  resume. Reuse now compares only the request's own inputs (policy, activity, objective id and version,
  exclusions, facet labels, passage resolvability) and `research_again: true` forces research.
  Acceptance: the notebook, pack-lifecycle, live-search and limits modules plus the OpenAPI gate.
  Allowlist: the engine, API module and route, the two regenerated artifacts, and the two named test
  modules; one authorised line in `api/app.py` and two authorised test-call changes.
  **Done:** `c3531f6` (merge `84060a6`). `uv run pytest` passes 72 focused tests and the 3043 backend
  tests, `uv run python -m roleward.dev export-openapi --check` is clean, and `npm run gen:api`
  produces no further diff. F-WEB-15 records that forcing research on an already-adequate pack bumps
  the version without a run. This commit also closes **F-WEB-13**, the reload that re-researched a
  limited pack on every load.

- [x] **F-WEB-14b · Send research-again from the panel retry** · lane D · deps: F-WEB-14a
  The sources panel's research action now sends `research_again: true`, while the page bootstrap omits it
  so a load is a resume.
  Acceptance: `npm run test -- --run src/features/notebook/SourcesPanel.test.tsx
  src/features/notebook/NotebookPage.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/notebook/**`, `frontend/src/api/notebook.ts`.
  **Done:** `2878231` (merge `d8cb17f`). Verified in the integration tree: 50 tests passed, typecheck and
  lint clean, 507 Vitest. The retry body carries the flag and the bootstrap body omits it, each asserted
  exactly.

- [x] **G.04 · Run the full regression and drift gates** · lane D · est 0.8 · deps: G.01, G.02, G.03
  Run every backend and frontend command in plan §10 from a clean shell and a temporary database;
  record the exact counts, skips, advisories and exit codes; re-run the bundle secret scan against the
  build. Repair only regressions introduced by this milestone; record pre-existing issues.
  Acceptance: the full plan §10 receipt is committed under `docs/evidence/i2/cp13/`.
  Allowlist: `docs/evidence/i2/cp13/**`.
  **Done 2026-12-06:** `b24cc37` (merge `e67b769`), the
  [CP13 receipt](../docs/evidence/i2/cp13/regression-receipt.md): backend 3043 passed / 1 platform
  skip / 1 live deselected, the I2–I4 invariant pair 22 passed, Vitest 507 in 30 files, Playwright 36
  in 3 files, ruff/format/mypy/Pyright, the five migration and drift gates, `verify`, the bundle
  secret scan and `git diff --check` all clean.

- [x] **G.05 · Reconcile the ledger, decisions and handoff** · lane B · est 0.8 · deps: G.04
  Update `docs/backlog-status.md` with every card's commit and evidence, the I2–I4 rows and the
  residual findings; update the decision index, privacy inventory with the new data categories, the
  task list checkboxes and `tasks/handoff-i2-i4.md`. No spec edit. No unrun command claimed.
  Acceptance: `git diff --check`; every checked card names its commit and command; the handoff lists
  the next ready card and every open limitation.
  Allowlist: `docs/backlog-status.md`, `docs/decisions/**`, `docs/privacy/**`, `tasks/todo.md`,
  `tasks/handoff-i2-i4.md`.
  **Done:** `58b0c0c` (merge to follow). The ledger gained 79 I2–I4 rows plus the wave-3, repair and
  live rows; the decision log records the contract seams, the single-rubric fixture, the explicit
  research-again option and the limited-pack acceptance correction; the privacy inventory adds the
  milestone's data categories and corrects the stale statements that deletion, export and the live
  adapter did not exist; the handoff carries the gate counts, spend, residuals and next ready card.
  LIVE.06 and its 65,536 ceiling landed after the worker read the tree, so the wave-5 rows and the
  F-LIVE statuses are corrected in the merge commit that follows.

- [ ] **G.06 · Assemble the offline CP13 evidence pack and demo script** · orchestrator · est 0.5 · deps: G.05
  Write the offline pack: scope, criteria table (`Criterion → Evidence → Pass/fail`), golden run output,
  browser screenshot/receipt, journey and account deletion receipts, export artefact, effort and
  residual findings. LIVE.04 adds the live cost/quality report before the owner gate. Record any
  criterion that is partial and why.
  Acceptance: `docs/evidence/i2/cp13/README.md` plus sanitised artefacts; no synthetic secret, email,
  title or journey ID in the pack.
  Allowlist: `docs/evidence/i2/cp13/**`, `.orca/receipts/**` (sanitised only).

## Wave 5 — Live provider and prompt optimization

**Ordering:** only after the offline adapter tests, X.10 mount, G.01/G.02 and the full backend gate
are green. Live work is explicitly opt-in, never in CI, and stops at the $30 ledger cap.

- [x] **LIVE.03 · Build the prompt-optimization harness** · lane B · est 1.2 · deps: LIVE.02, X.07, G.01
  Add a dev-only harness and labelled evaluation set for planner, lesson, tutor and assessor prompts.
  Each variant is scored deterministically (schema validity, span/ref exactness, schedule feasibility,
  citation support, criterion coverage) against a held-back case; the report records pass rate,
  failures and cost per variant. No model-as-judge loop, no prompt content in logs, and the ledger is
  checked before every live call.
  Acceptance: `uv run pytest tests/invariants/test_prompt_optimization.py -q`.
  Allowlist: `backend/roleward/dev/optimize.py`, `backend/roleward/dev/cli.py`,
  `backend/roleward/engine/contracts/live.py`, `evaluations/live/**`,
  `backend/tests/invariants/test_prompt_optimization.py`.
  **Done:** `9cc3dc3` (merge `d2e4437`). Verified in the integration tree: 38 tests passed and
  `optimize-prompts --help` states the owner's **$5.00 default** (5,000,000 micro-USD). Nine held-back
  cases (planner 2, lesson 3, tutor 2, assessor 2) built from the frozen corpus; six scorers, each proved
  to reject a broken response and pass the valid one; budget honesty compares the ledger delta, and an
  amount above the balance or an envelope that cannot fit refuses with `BUDGET_EXCEEDED` before any call.
  No live call was made. The offline replay answers both variants from one recording per case because no
  v2 candidate assets exist yet — authoring them is LIVE.04's work.

- [x] **LIVE.04 · Run live optimization and version the winners** · lane B · est 1.5 · deps: LIVE.03, G.01
  Run the harness against Deploy/GLM 5.3 Flash with the **$5 optimization cap** (owner, 2026-12-06;
  ADR-013 amendment — the shared $30 ledger cap is unchanged and still stops every live call), compare
  variants, and promote only a variant that improves the pass rate at acceptable cost. Iterate within
  the cap, recording each run and stopping at the cap or a clear plateau. A promoted prompt is a new
  version directory with a manifest entry, compatibility note and evidence; v1 stays readable. If a
  promoted version is used by the offline suite, add its exact-key scripted responses so the default
  suite stays deterministic; otherwise record it as live-only with the reason. Then run one bounded
  live journey smoke (plan → lesson → tutor → assessment) with the winning prompts and record actual
  cost.
  Acceptance: `uv run python -m roleward.dev optimize-prompts --budget-usd 5 --report
  docs/evidence/i2/cp13/prompt-optimization.json` plus the offline prompt-asset suite; no key or prompt
  text in the report.
  **Done:** O-3 amendment applied — the cycle is capped at **$5**, not $30 (ADR-013 amendment,
  2026-12-06). Candidates `7cbc45b` (four v2 prompts) and the harness repair `e87713f` (a provider
  failure is scored per case with an unknown ledger row instead of aborting; the per-case completion
  ceiling is the provider's documented 16,384 after the diagnostic showed the reasoning channel spending
  the old 2,000); merged as `6fcc1dd`. Live pass at `--budget-usd 4`: **baseline v1 passed 6 of 9 at
  19,201 micro-USD; candidate v2 passed 5 at 20,206 — nothing promoted**, v1 remains the offline pin and
  v2 stays an unpromoted measured candidate. Report `docs/evidence/i2/cp13/prompt-optimization.json`
  records 58,681 micro-USD cumulative ledger spend inside a 4,018,948 micro-USD cumulative ceiling
  ($0.0587 spent of the $5 cycle), 10 unknown rows charged at the 3,185 per-call ceiling, and no key or
  provider text. **F-LIVE-02:** the pinned model still answers the largest planner prompt with empty
  visible content at `finish_reason=length` even at 16,384 tokens, because its reasoning channel consumes
  the completion budget; that risk now applies to the live smoke and the live golden path.
  Allowlist: `backend/roleward/prompts/tasks/**`, `evaluations/live/**`,
  `docs/evidence/i2/cp13/prompt-optimization.json`, `backend/tests/adapters/test_i2_i4_assets.py`.

- [x] **LIVE.06 · Raise the live completion ceiling to 32,768 and re-measure** · lane A · deps: LIVE.05
  Deploy accepted `max_tokens: 32768` with HTTP 200, so the documented provider ceiling and
  `MAX_EXTRACTION_OUTPUT_TOKENS` move to 32,768 — the latter a recorded deviation from Engine Spec §4.4's
  2,000, with the specification unedited. The labelled set was re-measured into a new report so the first
  one stays byte-unchanged.
  Acceptance: the live-gateway and provider-probe modules, `export-schemas --check`, the probe call and the
  rerun command.
  Allowlist: the two constant modules, the probe, two test modules, the new report and an addendum.
  **Done:** `4674859` (merge `32ccd99`). **v1 passed 8 of 9 at 26,757 µUSD** against 6 at the old ceiling
  and v2 6 of 9 at 31,621, so nothing is promoted and v1 stays the pin; every labelled planner and lesson
  request produced visible content. Card spend 64,266 µUSD, shared ledger 29,841,490 remaining; the
  ledger's cumulative charge line reads 158,510 because ten earlier unknown-cost rows were re-valued at
  the higher per-call ceiling, which is accounting rather than new spend. One synthetic prompt still
  answers empty at 32,768, so the risk is narrowed, not eliminated (F-LIVE-03). The obsolete 2,000-token
  assertion now reads its bound from the constant under the boundary-change rule, and the full backend
  suite is **3044 passed**, 1 platform skip, 1 deselected.
  **Ceiling raised to 2^16:** the owner asked for a power of two above 64,000, so both constants now carry
  **65,536**. Two bounded calls support it on the same large prompt — 64,000 returned `stop` with 1,760
  visible characters (5,239 µUSD) and 65,536 returned `stop` with 1,651 (5,553 µUSD) — after every ceiling
  from 512 to 32,768 had ended at `length` with zero content. The labelled comparison stands as measured
  at 32,768 because its cases answer well below the ceiling. ADR-013's second amendment records it; the
  specification stays unedited.

- [ ] **Wave 5 checkpoint · Internal** — Live probe and smoke succeed; usage and micro-USD cost recorded;
  the $30 cap refuses the next call; optimization report has pass rates and cost per variant; only
  evidence-backed prompt versions are published; no secret is present in any receipt.

- [ ] **CP13 · Exit · Owner** — Owner reviews the offline pack plus the live cost/quality report and
  the demo, and issues the combined milestone go/no-go. Partial criteria are named explicitly; a green
  internal gate is not an owner sign-off. If the owner is not available, mark the gate pending, keep
  the evidence current and continue P1; the owner can stop the run at any point.

## Wave 6 — P1 continuation (included in the run)

**Ordering:** starts immediately after the CP13 checkpoint. CP13 is a checkpoint, not a stop; the run
continues into these cards unless the owner stops it. P1 is the backlog's *Should* priority, not the
P0 rows inside S3–S5.

- [ ] **P.04 · Plan revision diff and approval (P1)** · lane A · est 1.5 · deps: CP13, I2.04
  Added/removed/moved activities, minutes and reasons, expected version, explicit approval; no silent
  change to the active plan. Owner-gated (US-10/T25).
  Acceptance: `uv run pytest tests/invariants/test_i5_plan_revision.py -q`.
  Allowlist: `backend/roleward/engine/runtime/planning.py`, `backend/roleward/engine/contracts/planning.py`,
  `backend/tests/invariants/test_i5_plan_revision.py`.

- [ ] **P.05 · Extra tutor modes (P1)** · lane C · est 1.0 · deps: CP13, W.04
  Hint-first/full-answer preference and a timed text mock interview using the same exercise/rubric
  contracts. The default remains hint-first; a full solution is an explicit request and is recorded as
  assistance.
  Acceptance: `uv run pytest tests/invariants/test_i5_tutor_modes.py -q` and the notebook component
  suite.
  Allowlist: `backend/roleward/engine/runtime/tutor.py`, `frontend/src/features/notebook/**`,
  `backend/tests/invariants/test_i5_tutor_modes.py`.

- [ ] **P.06 · Targeted diagnostic (P1)** · lane D · est 1.5 · deps: CP13, I4.05
  At most three high-impact gaps per session, skippable, rubric-linked, stored with method and
  timestamp; skipping is not failing and a diagnostic result is evidence, not mastery.
  Acceptance: `uv run pytest tests/invariants/test_i5_diagnostic.py -q`.
  Allowlist: `backend/roleward/engine/runtime/assessment.py`,
  `backend/roleward/api/assessment.py`, `backend/tests/invariants/test_i5_diagnostic.py`.

- [ ] **P.07 · Revision-diff UI and diagnostic polish (P1)** · lane A · est 1.0 · deps: P.04, P.06, W.01
  Preview, approval/rejection, impact on postponed skills and accessible states. No silent schedule
  change; the active plan stays stable until approval.
  Acceptance: `npm run test -- --run src/features/plan/RevisionDiff.test.tsx && npm run typecheck`.
  Allowlist: `frontend/src/features/plan/**`, `frontend/src/api/plans.ts`.

- [ ] **Wave 6 checkpoint · Internal** — P1 acceptance suites green; no P0 evidence changed; the
  ledger records P1 actuals separately.

## Wave 7 — Breadth (included while the run continues)

- [ ] **P.01 · Expand to the full LKRES corpus** · est 2.0 — 12 objective packs, 24 questions across
  backend, CUDA/GPU and game engineering, labelled support/irrelevance, objective/source-family split.
  Gate: the corpus manifest pins the counts and the evaluation report states recall@5 and support
  precision honestly; no fabricated citation and no unrun metric claimed.
- [ ] **P.02 · Run `gameplay-01`** · est 1.5 — second scenario through the same loop; proves the
  contracts are not overfit to `backend-01`. Acceptance: `uv run pytest
  tests/invariants/test_i2_i4_golden.py -k gameplay -q`.
- [ ] **P.03 · Responsive and mobile polish** · est 1.0 — smaller-screen drawers/tabs, touch targets,
  zoom, reduced motion; axe and keyboard on mobile viewports. Acceptance: `npm run test:e2e --
  tests/e2e/i2-i4-mobile.spec.ts && npm run build`.

## I1 dependency

There is no I1 carry-over in this milestone. The owner records CP10 before I2 dispatch; if CP10 finds
an open I1 card, it is finished on I1 and I2 waits. `CLEANUP-I1` is either merged before CP11 or
deferred to its own post-CP13 card; it is never smuggled into an I2 allowlist.

## Checkpoints

| Checkpoint | After | Gate |
|---|---|---|
| CP11 | X.01/X.02 | Owner records I1 CP10 passed; O-1…O-6 answers recorded; baseline green |
| Internal 0 | Wave 0 | Contracts, migration, catalogue, assets, corpus, runner, live adapter and ledger; full backend gate |
| Internal 1 | Wave 1 | T10–T27 on the covered paths; search provider/extractor mocked suites; full backend gate |
| Internal 2 | Wave 2 | Mounted routes, OpenAPI/types drift, auth/CSRF, journey and account deletion, live search wiring, budgets, full backend gate |
| Internal 3 | Wave 3 | Typecheck, lint, component, build, axe and keyboard, including account controls |
| Internal 4 | Wave 4 | Golden backend, isolation, browser, full regression, evidence pack |
| Internal 5 | Wave 5 | Live probe/smoke, $30 ledger, prompt optimization report, no secret leak |
| CP13 | Wave 5 | Owner go/no-go on the P0 slice; **P1 is included** and starts immediately after this checkpoint |
| Internal 6 | Wave 6 | P1 acceptance suites green; P0 evidence unchanged; P1 actuals recorded separately |

## Follow-up cards

- [x] **F-SEARCH-01 · Admit Stack Overflow pages in the extractor** · lane B · deps: SEARCH.02
  The SEARCH.03 live run showed Stack Exchange results refused as *host-not-allowed*: the API host was
  allowlisted but `stackoverflow.com` was not, although the plan names its `.js-post-body` selector.
  Adds the page host with the existing selector, proves no other host became reachable, and keeps
  reuse citation-only. Acceptance: `uv run pytest tests/adapters/test_html_extractor.py -q`.
  **Done 2026-12-05:** `e19b440` (merge `497d2db`). Exactly two hosts added
  (`stackoverflow.com`, `www.stackoverflow.com`) with citation-only rights (CC BY-SA 4.0) and the
  `.js-post-body`/`.s-prose`/`article` selectors; a page without them uses the generic list and is
  marked heuristic rather than fabricating a passage. The pinned refused-locator set is unchanged, all
  13 unsafe addresses still refuse the new host before any request, and exact spans/hash still hold.
  133 tests (95 baseline). No live fetch.

- [x] **F-GOLDEN-01 · Make plan generation see a route-created journey** · lane A · deps: I2.06
  A route-created journey's `Journey` record row has `records.journey_id` NULL while
  `PlanGenerator._freeze` reads through a journey-scoped filter, so `POST /journeys/{id}/plans` returns
  `NOT_FOUND`. Fix the mismatch without weakening the filter. Acceptance: `uv run pytest
  tests/api/test_i2_plans.py tests/invariants/test_i2_plan_generation.py -q`.
  **Done 2026-12-05:** `5ba6f4d` (merge `2a1e36b`). Generation resolves the frozen contract in the owner
  scope the create route stores it in, keeps the journey scope for the reviewed analyses, and still
  refuses a foreign or unknown journey identically; both named modules are inside receipt row 5
  (3043 passed).
- [x] **F-GOLDEN-02 · Supply a fixture research adapter to pack preparation** · lane C (from B) · deps: I3.01
  `_NotebookSurface._fixture_research` is None and no committed `PackResearch` fixture adapter exists, so
  fixture-mode pack preparation always returns `POLICY_REJECTED`. Adapter plus composition seam; the
  `app.py` wiring is `F-GOLDEN-02-WIRE` on lane D. Acceptance: `uv run pytest
  tests/invariants/test_i3_pack_lifecycle.py tests/api/test_i3_notebook.py -q`.
  **Done 2026-12-05:** `dfbd3df` (merge `6721c81`); both named modules are inside receipt row 5 (3043
  passed).
- [x] **F-GOLDEN-02-WIRE · Pass the fixture research adapter to the notebook surface** · lane D · deps: F-GOLDEN-02
  The `app.py` half, held behind X.11-WIRE's ownership of that file. Acceptance: `uv run pytest
  tests/api/test_i3_notebook.py tests/integration/test_composition_binding.py -q`.
  **Done 2026-12-05:** `6c206e6` (merge `f3fa002`); both named modules are inside receipt row 5 (3043
  passed).
- [x] **F-GOLDEN-03 · Let a later independent pass supersede an earlier failure** · lane D · deps: I4.03
  The fold froze a skill at `needs_review` after any early failure, so demonstration was unreachable.
  **Done 2026-12-05:** `ed4f194` (merge `f07699b`); six tests; ADR-009 amended in `fa5d151`; the
  evidence module is inside receipt row 5 (`uv run pytest -q` → 3043 passed).
- [x] **F-GOLDEN-04 · Make the lesson fixture keyed to mintable ids** · lane B · deps: I3.05
  The only registered `Lesson` response pins activity/pack ids the app cannot mint, so the lesson route
  always refuses `INVALID_MODEL_OUTPUT`.
  **Done 2026-12-06:** `ecb6967` (merge `4a9aeec`). The adapter resolves a declared
  `{"$pin": "<request-field>"}` placeholder from the rendered request context in fixture mode only,
  under the ADR-005 amendment at `6c67004`; the asset suite is inside receipt row 5 (3043 passed).
- [x] **F-GOLDEN-05 · Select the assessor fixture by attempt** · lane B · deps: I4.02
  The assessment surface always requests `AssessorProposal`, so only the initial-failed fixture is
  reachable and assisted/independent judgements must be seeded.
  **Done 2026-12-06:** `3a8fdc5` (merge `5f205c7`). The adapter names the family in code and maps the
  attempt ordinal the assessor context states to the registered case, so the three judgements are
  reachable through the mounted route; the adapter and API suites are inside receipt row 5 (3043
  passed).
- [x] **F-GOLDEN-06 · Normalise the content-hash prefix** · lane B · deps: I3.01
  Frozen snapshots carry `sha256:`-prefixed hashes while `NormalisedText`, `verify_text_hash` and
  `_capture_candidate` compare bare hex, so no committed source can be captured or indexed.
  **Done:** `ae14628` (merge `33e5af2`) normalises at one boundary (`normalise_content_hash` in
  `contracts/sources.py`); the pack-lifecycle and passage-index modules are inside receipt row 5
  (`uv run pytest -q` → 3043 passed).

- [x] **F-GOLDEN-07 · Refuse a foreign snapshot in notebook selection** · lane B · deps: G.02
  Notebook selection wrote the caller's selected and excluded snapshot ids without proving the caller's
  scope held them, so a foreign id committed and the following stale-version refusal revealed that the
  id was real.
  **Done 2026-12-06:** `478d2ea` (merge `466fbf6`). The adapter resolves every named snapshot inside the
  write transaction before capture state, so a foreign id and an unknown id raise the identical
  `NOT_FOUND`; receipt rows 5 and 6 (3043 passed; 22 golden and isolation tests) cover the modules.

- [x] **F-GOLDEN-08 · Read a superseded plan version** · lane A · deps: G.01
  An approval superseded the reviewed draft, and the version read listed only current plan records, so
  `GET /plans/{version}` and an approval replay answered `NOT_FOUND`.
  **Done 2026-12-06:** `3860aab` (merge `b901a2f`). The read resolves each lineage the named version
  belongs to and refuses an ambiguous version rather than choosing one; the plan module is inside
  receipt row 5 (3043 passed).

- [x] **F-GOLDEN-09 · Approve a route-created journey** · lane A · deps: G.01
  The approval's pinned-constraints check read the journey record journey-scoped while the create route
  stores it owner-scoped, so every such approval answered `STALE_VERSION` with actual version 0.
  **Done 2026-12-06:** `298ff0b` (merge `0ee5d09`). The pin resolves through the scope the contract is
  stored in; the plan and isolation suites are inside receipt rows 5 and 6 (3043 passed; 22 passed).

- [x] **F-GOLDEN-10 · Resolve the lesson citation from the rendered passage** · lane B · deps: G.01
  The committed lesson-materialiser citation named a frozen `backend-01` span while the pack is built
  from the reviewed `i2-i4` corpus, so every materialisation refused `UNKNOWN_REFERENCE`.
  **Done 2026-12-06:** `97f7068` (merge `5e90b92`). The ADR-005 repin mechanism can select the single
  rendered permitted passage by identifier or phrase; the golden module is inside receipt rows 5 and 6
  (3043 passed; 22 passed) and its acceptance is 9 golden tests.

- [x] **F-PYRIGHT-01 · Restore the strict Pyright baseline** · lane D · deps: wave 2
  Each card had checked only its own files, so strict-Pyright errors accumulated across composition and
  test modules while the CI gate (ruff and mypy) stayed green.
  **Done 2026-12-06:** `b7e93cd` (merge `f9a30a3`). `pyrightconfig.json` is unchanged and no global or
  file-level ignore was added; `npx --no-install pyright` → 0 errors / 0 warnings / 0 informations
  (receipt row 21) and the full offline suite stayed green (receipt row 5 → 3043 passed at head).

- [x] **F-WEB-08 · Mint a uuid7 profile id for the first gap review** · lane D · deps: G.03
  The review page minted `crypto.randomUUID()` (v4) where the contract accepts `profile:<uuid7>`, so a
  fresh account's first gap decision was refused 422 `INVALID_DOCUMENT`.
  **Done 2026-12-06:** `a71e83b` (merge `e4fe56b`). The page mints the contract identifier from a
  millisecond clock and random bits; no card-specific count was recorded, and the review step is inside
  receipt row 18 (36 Playwright).

- [x] **F-WEB-09c · Correct the notebook retry step count** · lane D · deps: W.04
  The retry copy still said four steps after the bootstrap grew a plan-activities read between the
  recommendation and the pack, so both labels and the accessibility fixture now say five.
  **Done 2026-12-06:** `ef07d2d` (merge `8319b95`). No card-specific count was recorded; the page module
  is inside receipt row 16 (507 Vitest) and the audit fixture change is inside receipt row 18
  (36 Playwright).

- [x] **W.04b · Link the lesson's frozen target to the assessment step** · lane B · deps: W.04, W.05
  The notebook held the only copy of the frozen assessment target, so the assessment page was reachable
  only by a direct visit and the browser journey could not take it; one action in the ready state now
  carries the target the page validates, and nothing is stored or put in the address.
  **Done 2026-12-06:** `ddb9e23` (merge `e7196db`). No card-specific count was recorded; the notebook
  page is inside receipt row 16 (507 Vitest) and the assessment step is inside receipt row 18
  (36 Playwright).
