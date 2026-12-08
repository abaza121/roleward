# Roleward I1 task list

**Replaces the I0 task list for milestone I1. I0 is closed.** Proposed on 2026-12-05 for `milestone-I1`. [Plan and task allowlists](plan.md) · [Orca brief](orchestrator-prompt.md). Local card IDs `I1.nn` map to the original backlog in the plan. All cards require CP7 approval. Check a card only after integration verification.

- [x] **CP7 · Owner** — **approved 2026-12-05** on the recorded recommendations: F-03 option A with v1 decoding retained, PDF option B with the parser pin and the 128 KiB / 10,000,000 byte / 20-page / 5-second limits, fixture-only acquisition, the synthetic exit accounting, and CP6's synthetic walkthrough closed while the formal privacy sign-off stays open. The CP8 seed reviewer is named before wave 4.

## Captured input and extraction contracts

### Wave 1

- [x] **I1.01 · Add the ingestion persistence revision** · 5 h · deps: I0/S1 baseline · **done** `1278944`\
  Add Alembic `0004_i1_records` for single-version source records, the reviewed canonical catalog and `canonical_aliases` (D-04), and nullable operation output-schema provenance and scoped run checkpoint storage.\
  From `backend/` run `uv run pytest tests/persistence/test_migrations.py -q && uv run python -m roleward.dev check-migrations`.

- [x] **I1.02 · Define text snapshot and span validation** · 4 h · deps: I0/S1 baseline · **done** `0c64750`\
  Define typed private input and captured-source records plus deterministic text normalization and exact span verification.\
  From `backend/` run `uv run pytest tests/contract/test_i1_input_text.py -q`.

- [x] **I1.03 · Prepare the reviewed canonical seed** · 4 h · deps: I0/S1 baseline · **done** `307e9cc`\
  Version a narrow seed of roughly 30–60 skills across the three specified domains with definitions, alias contexts and permitted provenance.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_skill_seed.py -q`.

- [x] **Wave 1 checkpoint · Internal** — **passed 2026-12-05**: `0003`→`0004` keeps every I0 row and the source index refuses a second version; 35 Unicode/CRLF span tests agree with the saved snapshot; the seed carries provenance and licence basis with four distinct DI senses and is `pending_review` for CP8.

### Wave 2

- [x] **I1.04 · Persist immutable scoped text inputs** · 5 h · deps: I1.01, I1.02 · **done** `fe94a93`\
  Use `ingest_source` to save job or CV text through the scoped store and commit boundary, then read its exact snapshot.\
  From `backend/` run `uv run pytest tests/persistence/test_i1_sources.py -q`.

- [x] **I1.05 · Add the fixture job-URL boundary** · 3 h · deps: I1.02 · **done** `966a680`\
  Implement an independent fetch port and a frozen URL adapter with an honest paste fallback.\
  From `backend/` run `uv run pytest tests/adapters/test_i1_job_url.py -q`.

- [x] **I1.06 · Pin the approved PDF parser** · 3 h · deps: I0/S1 baseline · **done** `11feea0`\
  Pin the owner-approved local PDF parser against the current interpreter and existing lockfile gate.\
  From `backend/` run `uv sync --frozen && uv run pytest tests/adapters/test_i1_pdf_runtime.py -q`.

- [x] **Wave 2 checkpoint · Internal** — **passed 2026-12-05**: replay returns the stored receipt and snapshot, changed content mints a new source, stale versions reject and a second source version is a typed refusal; 52 URL-boundary tests refuse schemes, private redirects and overflow with no sockets; `pypdf 7.2.0` installs frozen and parses a synthetic PDF.

### Wave 3

- [x] **I1.07 · Define versioned competency claim identity** · 4 h · deps: I0/S1 baseline · **done** `675db31`\
  Implement the owner-approved F-03 grammar and typed private claim contract with `claim:<uuid7>` in v2.\
  From `backend/` run `uv run pytest tests/contract/test_i1_claim.py -q`.

- [x] **I1.08 · Add the bounded extraction runner** · 4 h · deps: I1.04 · **done** `0a4baa6`\
  Run a strict typed proposal through `ModelGateway` using pinned inputs, semantic validation and operation limits.\
  From `backend/` run `uv run pytest tests/adapters/test_i1_extraction.py tests/adapters/test_scripted_gateway.py -q`.

- [x] **I1.09 · Validate private PDF preview** · 4 h · deps: I1.06 · **done** `e875e2b`\
  Implement the PDF parser/scanner ports and local fixture preview adapter. The default scanner fails closed outside the approved synthetic fixture path.\
  From `backend/` run `uv run pytest tests/adapters/test_i1_pdf_preview.py -q`.

- [x] **Wave 3 checkpoint · Internal** — **passed 2026-12-05**: v1 prefixes, schemas and rows still decode while `claim:<uuid7>` is a separate v2 grammar; extraction rejects false spans, repairs once, then fails `INVALID_MODEL_OUTPUT` without an analysis; the PDF adapter checks media type, signature, size and scan before parsing and enforces page/time bounds with edit/paste fallback. Seed corrections from the CP8 pre-review are merged.

### Wave 4

- [x] **I1.10 · Publish the claim schema version** · 4 h · deps: I1.07 · **done** `6f2b278`\
  Extend the existing schema exporter and drift check to publish the versioned claim contract alongside byte-stable v1. Record the v1/v2 compatibility rule in the test receipt.\
  From `backend/` run `uv run python -m roleward.dev export-schemas --check && uv run pytest tests/contract/test_schema_drift.py -q`.

- [x] **I1.11 · Extract reviewable job requirements** · 5 h · deps: I1.08 · **done** `d5734aa`\
  Implement `analyse_job` with the Job Analyst prompt, strict internal proposal and synthetic response from `backend-01`.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_job_extraction.py -q`.

- [x] **I1.12 · Extract source-backed candidate claims** · 5 h · deps: I1.07, I1.08 · **done** `de96afe`\
  Implement `analyse_candidate` with the Candidate Analyst prompt, strict internal proposal and synthetic response from `backend-01`.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_candidate_extraction.py -q`.

- [x] **Wave 4 checkpoint · CP8 · Owner** — **passed 2026-12-05**: the owner is the named seed reviewer and accepted the corrected seed, and gave GO to continue. Versioned v2 claim export beside 48 unchanged v1 files, 18 job and 47 candidate tests, seed pre-review and five corrections, and the F-03/ADR receipt are recorded in [`docs/evidence/i1/cp8/README.md`](../docs/evidence/i1/cp8/README.md). The seed status flip and the accepted provenance debt are tracked next.

> **Revised lane schedule (owner, 2026-12-05).** Remaining waves are regrouped by dependency readiness
> and run four lanes where a fourth card or an independent review is ready. Card deliverables,
> acceptance and allowlists do not change. Wave 5 carries I1.13, I1.14, I1.15 and I1.17; later rows
> are compacted as their dependencies merge.

## Bounded acquisition and usable intake

### Wave 5

- [x] **I1.13 · Resolve skills against canonical aliases** · 5 h · deps: I1.01, I1.03, I1.07\
  Load the reviewed seed and aliases through a catalog adapter and implement `resolve_entity` using bounded lexical lookup.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_resolver.py -q`.

- [x] **I1.14 · Validate proposed relationships** · 4 h · deps: I1.03, I1.07, I1.10\
  Implement `validate_graph_changes` for endpoint kinds, versions, scope and cycle rules, with the v2 relationship schema.\
  From `backend/` run `uv run python -m roleward.dev export-schemas --check && uv run pytest tests/invariants/test_i1_graph_changes.py tests/contract/test_knowledge.py -q`.

- [x] **I1.15 · Register scripted analyst assets** · 3 h · deps: I1.11, I1.12\
  Register both prompts and responses in the default exact-key scripted manifest and document the version binding in asset metadata.\
  From `backend/` run `uv run pytest tests/adapters/test_i1_prompt_assets.py -q && uv run python -m roleward.dev check-fixtures`.

- [x] **Wave 5 checkpoint · Internal** — Exact scripted manifest lookup, contextual DI deferral, typed relationship rejection with graph version unchanged.

### Wave 6

- [x] **I1.16 · Publish the analysis record schema** · 4 h · deps: I1.11, I1.12, I1.14\
  Define and export a versioned private analysis record rooted in the existing gap ID, linking the pinned requirement, source and claim versions and a separate basis field.\
  From `backend/` run `uv run python -m roleward.dev export-schemas --check && uv run pytest tests/contract/test_i1_gap_record.py -q`.

- [x] **I1.17 · Compose the scoped intake service** · 4 h · deps: I1.04, I1.05, I1.09\
  Bind the intake operations and replaceable fixture adapters to an application service shared by API and test harness.\
  From `backend/` run `uv run pytest tests/api/test_i1_intake_service.py -q`.

- [x] **I1.18 · Add frozen public passage acquisition** · 4 h · deps: I1.05\
  Supply a provider-neutral topic acquisition port and deterministic fixture adapter for rights-permitted passages.\
  From `backend/` run `uv run pytest tests/adapters/test_i1_topic_fixtures.py -q`.

- [x] **Wave 6 checkpoint · Internal** — Versioned gap schema, scoped intake composition and bounded public fixture port with no private query.

### Wave 7

- [x] **I1.19 · Add authenticated input routes** · 5 h · deps: I1.17\
  Define the unmounted versioned input and PDF preview routes with bounded body handling, scoped reads, CSRF and audit events.\
  From `backend/` run `uv run pytest tests/api/test_i1_inputs.py -q`.

- [x] **I1.20 · Build the job and candidate intake fields** · 4 h · deps: I1.09, I1.17\
  Build accessible intake controls for job URL or paste, candidate text or PDF, and an editable PDF preview.\
  From `frontend/` run `npm run test -- --run src/features/intake/IntakeFields.test.tsx && npm run typecheck`.

- [x] **I1.21 · Bound fixture topic acquisition** · 4 h · deps: I1.13, I1.14, I1.18\
  Implement `research_topic` and `extract_knowledge` using the frozen passage adapter. Canonical lookup happens first.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_fixture_research.py -q`.

- [x] **Wave 7 checkpoint · Internal** — Mounted-test input security, checked keyboard fallback behavior and fixture research abort reasons.

### Wave 8

- [x] **I1.22 · Classify gaps from pinned evidence** · 5 h · deps: I1.15, I1.16, I1.21\
  Implement `analyse_gaps` as deterministic application policy over validated job and candidate findings, resolver results and separately accepted evidence if present.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_gap_analysis.py -q`.

- [x] **I1.23 · Publish the input route contract** · 3 h · deps: I1.19\
  Mount the auth-protected input router and commit synchronized OpenAPI and TypeScript artifacts.\
  From `backend/` run `uv run python -m roleward.dev export-openapi --check && uv run pytest tests/api/test_openapi.py tests/api/test_i1_inputs.py -q tests/api/test_i1_input_registration.py`.

- [x] **Wave 8 checkpoint · Internal** — Gap matrix with pinned refs, mounted input route and deterministic generated client.

## Scoped analysis and review

### Wave 9

- [x] **I1.24 · Commit versioned review corrections** · 5 h · deps: I1.22\
  Implement `review_analysis` for confirm, correct and remove against expected versions. Apply learner intent through a scoped atomic commit.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_review_versions.py -q`.

- [x] **I1.25 · Compose fixture analysis and status reads** · 5 h · deps: I1.15, I1.22\
  Compose job, candidate, resolver, graph, research and gap handlers into the closed facade registry and expose typed analysis/status reads via the application service.\
  From `backend/` run `uv run pytest tests/api/test_i1_analysis_service.py tests/test_facade.py tests/architecture -q`.

- [x] **I1.26 · Connect intake to the learner journey** · 4 h · deps: I1.20, I1.23\
  Wire typed same-origin input requests into the protected journey flow from the saved journey page.\
  From `frontend/` run `npm run test -- --run src/features/intake/IntakePage.test.tsx && npm run typecheck`.

- [x] **Wave 9 checkpoint · Internal** — Versioned review/replay and stale fixture results, persisted analysis status and working protected intake.

### Wave 10

- [x] **I1.27 · Expose versioned gap review** · 4 h · deps: I1.24, I1.25\
  Define the unmounted gap review router and composition for `review_analysis`.\
  From `backend/` run `uv run pytest tests/api/test_i1_review.py -q`.

- [x] **I1.28 · Expose requirements and analysis progress** · 4 h · deps: I1.25\
  Define unmounted analysis start/detail and persisted operation status routes using the scoped service.\
  From `backend/` run `uv run pytest tests/api/test_i1_analysis.py -q`.

- [x] **I1.29 · Render the requirements review panel** · 4 h · deps: I1.11, I1.25\
  Present validated requirements, priorities, inference labels and the exact authorized source excerpts.\
  From `frontend/` run `npm run test -- --run src/features/review/RequirementsPanel.test.tsx && npm run typecheck`.

- [x] **Wave 10 checkpoint · Internal** — Review mutation and status route authorization, exact-span requirements panel and copy redaction.

### Wave 11

- [x] **I1.30 · Publish the analysis and review routes** · 3 h · deps: I1.23, I1.27, I1.28\
  Mount the analysis/review routers and commit synchronized OpenAPI and generated types.\
  From `backend/` run `uv run python -m roleward.dev export-openapi --check && uv run pytest tests/api/test_i1_analysis_registration.py tests/api/test_openapi.py -q && uv run pytest tests/security/test_secret_handling.py -q`.

- [x] **I1.31 · Render scoped candidate mappings** · 4 h · deps: I1.22, I1.27\
  Present experience evidence, classification, uncertainty and rationales in the candidate mapping view.\
  From `frontend/` run `npm run test -- --run src/features/review/GapMappings.test.tsx && npm run typecheck`.

- [x] **Wave 11 checkpoint · CP9 · Owner** — Mounted analysis/review OpenAPI/TS drift clean, gap basis states and private provenance reviewed, signed-off record of remaining operational acquisition limits.

### Wave 12

- [x] **I1.32 · Wire versioned correction requests** · 4 h · deps: I1.30\
  Add the generated-type analysis client and the accessible correction form.\
  From `frontend/` run `npm run test -- --run src/features/review/CorrectionForm.test.tsx && npm run typecheck`.

- [x] **Wave 12 checkpoint · Internal** — Typed correction form preserves edits and sends replay key plus expected version.

## Golden integration

### Wave 13

- [x] **I1.33 · Connect review and stale-version recovery** · 5 h · deps: I1.26, I1.29, I1.31, I1.32\
  Connect the protected review page to typed start/status/results and confirm/correct/remove calls with accessible stale-version recovery.\
  From `frontend/` run `npm run test -- --run src/features/review/AnalysisReviewPage.test.tsx && npm run typecheck`.

- [x] **I1.34 · Verify the scripted golden backend journey** · 4 h · deps: I1.24, I1.30, I1.40\
  Exercise the first half of Engine Spec §9.1 via the real app and temporary SQLite using frozen `backend-01` inputs.\
  Re-specced under ADR-008: the first dispatch produced no commit and was cancelled, so the card now\
  runs against the v2 analyst and gap-analyst pipeline.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_golden.py -q && uv run python -m roleward.dev check-fixtures`.

- [x] **Wave 13 checkpoint · Internal** — Golden engine replay after restart and integrated review page with stale recovery.

### Wave 14

- [x] **I1.35 · Verify two-actor I1 isolation** · 4 h · deps: I1.30, I1.34\
  Exercise the mounted routes with two synthetic sessions, two journeys and known foreign identifiers across every I1 retrieval boundary.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_isolation.py tests/invariants/test_scope_isolation.py tests/security -q`.

- [x] **I1.36 · Verify browser intake and review** · 5 h · deps: I1.33\
  Extend the browser suite with synthetic journey flow, requirement proof, correction, reload, stale recovery and axe evidence.\
  From `frontend/` run `npm run test:e2e -- tests/e2e/i1-journey.spec.ts && npm run build`.

- [x] **Wave 14 checkpoint · CP10 · Owner** — All §3 rows, full regression commands, two-actor denial and telemetry evidence, browser keyboard/mobile/axe, fixture API walkthrough, effort and residuals.

> **Closed 2026-12-05.** Every card below is merged and verified in the integration tree; CP9 and
> CP10 are assembled and await the owner's signature. See
> [the CP10 record](../docs/evidence/i1/cp10/README.md) for the §3 evidence.

## ADR-008 mapping pipeline (owner-directed, 2026-12-05)

The model proposes the canonical skill mapping and the gap classification; the application validates,
persists and reviews. These four cards run in dependency order and hold I1.33-PRE2, I1.33 and I1.34
until I1.40 merges. The deterministic gap policy becomes a validator/composer, not a classifier.

- [x] **I1.37 · Add the C# and distributed-systems seed entries** · 2 h · deps: I1.03 \
  Add `skill:csharp` and `skill:distributed-systems` to the accepted seed with own-words definitions,\ alias contexts and provenance, update the change note and counts, and record the owner as addendum reviewer.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_skill_seed.py tests/invariants/test_i1_resolver.py -q`.

- [x] **I1.38 · Propose canonical skills from the analysts** · 6 h · deps: I1.37, I1.11, I1.12 \
  Publish `analyse-job/v2` and `analyse-candidate/v2` prompts and `backend-01` responses that return canonical skill slugs plus rationale, validate every slug against the pinned catalog version and re-derive every span, and keep v1 assets readable.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_job_extraction.py tests/invariants/test_i1_candidate_extraction.py tests/adapters/test_i1_prompt_assets.py -q`.

- [x] **I1.39 · Persist mapped requirements and claims** · 5 h · deps: I1.38 \
  Mint private, scoped `Requirement` and `CompetencyClaim` records from the validated analysts with application ids, `pending_review`, exact spans and refs, and validated `mapped_skill_ids`; reuse stable records on a re-run.\
  From `backend/` run `uv run pytest tests/api/test_i1_analysis_service.py tests/persistence -q`.

- [x] **I1.40 · Classify gaps from model findings** · 6 h · deps: I1.39 \
  Add the `analyse-gaps/v1` prompt returning typed findings for every pinned requirement and turn `analyse_gaps` into the validator/composer: refs, versions, spans, catalog membership, basis combinations, omission as unknown, no mastery field, one repair and ADR-005 budgets.\
  From `backend/` run `uv run pytest tests/invariants/test_i1_gap_analysis.py tests/contract/test_i1_gap_record.py -q`.

## Cleanup after the milestone

- [ ] **CLEANUP-I1 · Rename the milestone-prefixed surface modules** · 1 h · deps: I1.36\
  Rename `backend/roleward/api/i1_analysis.py`, `i1_intake.py`, `i1_review.py` and the matching `api/routes/i1_*.py` modules to subsystem names (`analysis`, `intake`, `review`), update every import and docstring reference, and keep the `test_i1_*` module names because there the prefix is genuine card provenance. Mechanical only: no behaviour, schema, route or contract change, and the OpenAPI document stays byte-identical.\
  From `backend/` run `uv run pytest -q && uv run mypy && uv run python -m roleward.dev export-openapi --check && uv run python -m roleward.dev export-schemas --check`.
