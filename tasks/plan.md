# Roleward I1 implementation plan

**Replaces the I0 plan for milestone I1. I0 is closed.** I0's approved plan and evidence remain on `milestone-I0` and in history. This plan is **proposed for owner review**, 2026-12-05, on `milestone-I1` at baseline `f383e80`.

Sources and authority are the [PRD](../docs/job-readiness-platform-mvp-prd.md) for product scope, [Intelligence Design (IDD)](../docs/job-readiness-platform-intelligence-design.md) for evidence and ontology, [Engine Spec](../docs/job-readiness-platform-intelligence-engine-spec.md) for operations and tests, [LKRES](../docs/job-readiness-platform-learning-knowledge-research-spec.md) for source contracts, [Technical Design](../docs/roleward-technical-design.md) for implementation boundaries, and [Delivery Backlog](../docs/job-readiness-platform-delivery-backlog.md) for sequencing and estimates. Baseline evidence is in [backlog status](../docs/backlog-status.md), [the decision register](../docs/decisions/index.md), and [CP6 receipts](../docs/evidence/cp6/README.md). [AGENTS.md](../AGENTS.md), [README](../README.md) and [KICKOFF](../KICKOFF.md) frame delivery.

## 1. What this plan commits to

1. Save synthetic job and candidate inputs privately as immutable, exact-version snapshots. Deliver paste first, the scoped fixture-URL flow with manual fallback, and the S2-02 PDF preview path under the approved fixture safety policy.
2. Extract reviewable employer requirements and candidate claims independently through strict typed contracts and the scripted gateway. Preserve source spans, priority, context and uncertainty.
3. Load a versioned, reviewed lexical skill seed. Resolve known aliases, retain unresolved or ambiguous candidates, and run the frozen public acquisition workflow from I1-04. Validate proposed graph relationships before any authoritative commit.
4. Map candidate background to the role with separate classification and evidence basis. Confirm, correct or remove a mapping through immutable version history. Hand off pinned, reviewed inputs for I2.
5. Make the flow usable in the existing signed-in web journey. Verify auth, CSRF, accessibility, recovery, replay and restart with synthetic fixtures. Run all I1 acceptance offline.

## 2. Plan-review summary

| Review item | Proposed basis |
|---|---|
| Work | 36 S/M cards over 14 gated waves. Phases cover captured input and proposal contracts, bounded acquisition and intake, web review, and golden verification. I1-01…05 and S2-01…05 are the accounted IDs. |
| Effort | 150 engineering hours versus 134 h for the selected backlog rows. The broader S2 estimate is 210 h. A 20% reserve would bring the I1 proposal to 180 h. See §8 for allocation and variance. |
| Dependencies | Reuse I0's strict contracts and JSON Schema gate, facade, scripted model and manifest, scoped SQLite store/append-only journal/receipts, auth/CSRF/session and active journey, safe web shell, generated API types, fixtures and CI. Alembic starts at `0003`. |
| Gates | Owner approval at CP7 (plan and decisions), CP8 (data and contract seam), CP9 (classification and review contracts), CP10 (I1 exit). Internal gate after every other wave. |
| Confirmed | D-01…D-10 and accepted ADR-001…007 as qualified in §5. I0's 14 exit criteria already have recorded evidence. |
| Conflicts | F-03, fixture-only versus the approved release expectations for acquisition/live operation, PDF scanning under synthetic-only policy, and CP6 status drift. §6 records resolutions for owner approval. |

**Baseline notes.** The owner's brief confirms delivered S1 work is merged and approved. The checked-in backlog still records CP6 as held open with D-3…D-7 deferred. The privacy sign-off records D-1 and D-2 as answered, and ADR-007 is marked accepted. Older summary/body text disagrees. Keep I0 closed and use the delivered S1 code as a dependency. At CP7 record the owner's intended CP6 disposition and check the current record before dispatch. The no-real-data condition applies throughout I1. F-01, F-02, F-07, F-09 and F-11…18 inform integration checks. F-10 remains a build advisory for S4, and the CRLF normalization follow-up in F-02 remains outside I1.

## 3. I1 exit criteria

Use a clean clone with the pinned project toolchain, installed lockfile dependencies, Chromium and an available Pyright CLI. Dependency provisioning may use package registries, or approved local caches in an air-gapped environment. Every acceptance command then runs offline, with fixture mode, the existing pytest network guard, no credentials, and only loopback for HTTP/browser tests. Start a clean shell without a real `.env`, provider configuration or a network opt-in flag. Use `uv run` from `backend/` and `npm run` from `frontend/`. Commands name files the task cards will create. Pass results are recorded only after integration.

| Criterion | Per-run evidence | Offline command |
|---|---|---|
| Inputs are immutable and spans exact | Old text plus hash/version retrievable after repeat, edit and restart. Unicode and CRLF offset tests agree with the saved normalized snapshot. | `uv run pytest tests/contract/test_i1_input_text.py tests/persistence/test_i1_sources.py -q` |
| URL and PDF inputs fail safely | Captured fixture retains its actual content/date. Faults preserve the draft and offer paste; scan gate precedes parsing and failed preview commits no content. T23 is a policy simulation. | `uv run pytest tests/adapters/test_i1_job_url.py tests/adapters/test_i1_pdf_preview.py tests/api/test_i1_inputs.py -q` |
| Extraction is strict and bounded | Unknown fields and false or foreign spans reject. One eligible repair can succeed; a second invalid response records a failure and creates no analysis. | `uv run pytest tests/adapters/test_i1_extraction.py tests/adapters/test_i1_prompt_assets.py -q` |
| Ambiguity stays unresolved | DI fixtures resolve only with context, and unfamiliar or ambiguous topics defer. Invalid graph changes and private-to-shared writes are denied. | `uv run pytest tests/invariants/test_i1_resolver.py tests/invariants/test_i1_graph_changes.py tests/invariants/test_i1_fixture_research.py -q` |
| Gap evidence and uncertainty stay visible | Golden backend mapping shows documented, inferred transfer, self-reported and unknown basis. Omission is unknown. Transfer is scoped and never assessed mastery. | `uv run pytest tests/invariants/test_i1_gap_analysis.py tests/invariants/test_i1_golden.py -q` |
| Corrections preserve history | Review creates monotonic versions, preserves corrections through regeneration, and rejects stale or racing edits. Prior input references remain valid after restart. | `uv run pytest tests/invariants/test_i1_review_versions.py tests/invariants/test_i1_golden.py -q` |
| Two actors cannot access each other's job/CV content | Requests for another actor's content and runs match missing responses. Spans, previews, retries, traces and logs stay scoped. | `uv run pytest tests/invariants/test_i1_isolation.py tests/invariants/test_scope_isolation.py tests/security -q` |
| Synthetic clean-clone replay | Frozen manifests pass, and the golden run consumes only synthetic fixtures. Default network guard stays in force. | `uv run python -m roleward.dev check-fixtures && uv run pytest tests/invariants/test_i1_golden.py -q` |
| Migrations and contracts are reproducible | Empty and upgraded SQLite match metadata, old revision checksums pass, schemas and generated transport types match. | `uv run pytest tests/persistence/test_migrations.py -q && uv run python -m roleward.dev check-migrations && uv run python -m roleward.dev export-schemas --check && uv run python -m roleward.dev export-openapi --check`, then `npm run gen:api && git diff --exit-code -- src/api/generated.d.ts` |
| Review works through the web journey | Keyboard/axe, source inspection, fallback, correction and reload/stale UX. Browser stubs verify UX, real fixture API suite verifies persistence and scope. | `npm run test:e2e -- tests/e2e/i1-journey.spec.ts && npm run build` and `uv run pytest tests/invariants/test_i1_golden.py -q` |

## 4. Architecture and boundaries

| Layer | Allowed dependencies and responsibility |
|---|---|
| `engine/contracts` and `engine/runtime` | Contracts use Pydantic and engine types. Runtime uses contracts, ports and standard library. No imports of API, SQLite, model implementation or frontend. Deterministic rules own spans, graph validation, gap classification and review. No model write tools. |
| `engine/ports` and adapters | Ports define storage, model, job acquisition, PDF preview and public-topic acquisition seams. SQLite implements scoped storage, journal and commit. Fixture fetch/parser/model adapters are interchangeable. Parser and scanner stay outside the engine. Shared seed is loaded by the catalog adapter from reviewed data. Private submissions never update this catalog. |
| Application composition | API application services resolve authenticated journey scope, inject the adapters and build one immutable `OperationRegistry` for the application facade. Register strict payload/result/handler triples for `ingest_source`, `analyse_job`, `analyse_candidate`, `resolve_entity`, `validate_graph_changes`, `research_topic`, `extract_knowledge`, `analyse_gaps`, `review_analysis`. Keep the I0 `describe_contracts` probe. Bind actual results, warnings, refs, usage and safe status via the facade/envelope. Handlers validate their results before committing. |
| `api/routes` | FastAPI uses existing auth, CSRF, typed error mapper and services. Proposed mapping is `POST/GET /api/v1/journeys/{id}/inputs`, `POST /api/v1/journeys/{id}/inputs/pdf-preview`, `POST/GET /api/v1/journeys/{id}/analysis`, `GET /api/v1/operations/{id}` and `PUT /api/v1/journeys/{id}/gap-review`. Resolve identifier ownership before reading text, opening preview, or calling an adapter. Return the uniform missing response for a foreign identifier. Bounded fixture calls may finish inline off the event loop, with persisted status and safe replay. The durable worker queue belongs to S3-04. |
| SQLite | Add only forward revision `0004_i1_records`, its checksum and matching metadata. Reuse scoped `records` for immutable captured snapshots, typed analysis and profile versions and exact span links. Add a unique source-snapshot index, a versioned shared catalog with D-04 `canonical_aliases`, and scoped run provenance/checkpoints. Preserve `0001`–`0003` and old ledger values. Audit upload/confirm without payload content. No raw PDF bytes in authoritative rows. |
| Web and developer tooling | Browser uses generated transport contracts through the same-origin client and existing safe renderers. Show only authorized spans as escaped text. Reuse the existing shell, I0 CI and fixture harness, with new Playwright coverage and an owner walkthrough. `dev/cli.py` extends schema export only. |

Normalize text once into UTF-8, with LF line endings and no whitespace trimming or Unicode composition. Use half-open Unicode code-point offsets, generate/check exact excerpts against the same authorized version and treat browser indexing as a presentation concern. If edited PDF text invalidates original offsets, save the edited preview as a new text snapshot with lineage and drop any stale page locator for that text. Store source metadata and exact input once before model work. Commit accepted outputs, event/run and replay receipt atomically with expected versions. An unavailable or interrupted operation retains saved input and last valid checkpoint. Model/search work runs outside SQLite write transactions, and retry checks are scoped before work starts. Keep hashes as integrity checks and runtime-issued IDs as identity.

## 5. Decisions

### Binding decisions carried over

| Decision | Binding baseline |
|---|---|
| D-01 · ADR-001 | Two app roots, `backend/` and `frontend/`. Engine cannot import transport, frontend or concrete adapters. |
| D-02 · ADR-002 | SQLAlchemy 2.1.9 Core and Alembic 1.20.1 on SQLite. Short transactions, scoped reads and versioned append-only history. Alembic owns DDL. |
| D-03 · ADR-003 | Python 3.14.3. The 3.13.5 fallback was conditional at I0 bootstrap. Any revisit now needs review and UUIDv7 compatibility. |
| D-04 · ADR-004 | Stable canonical slugs plus application-issued lowercase UUIDv7 instance IDs. Aliases are versioned or reviewed, and call-local IDs never persist. Current claim grammar gap needs an approved amendment. |
| D-05 · ADR-004 | I0 used a dev principal. S1 delivered local argon2id auth, server-side sessions and CSRF. Use these for I1. Hosting and production auth stay open. |
| D-06 · ADR-004 | One closed typed error model and central HTTP mapping. Current additions include `NOT_FOUND`, `IDEMPOTENCY_CONFLICT`, `INTERNAL` and `UNAUTHENTICATED`. Invisible and missing records behave identically. |
| D-07 · ADR-003 | React 19.3, Vite 7.3, TypeScript 5.9 and existing lockfiles. |
| D-08 · ADR-003 | Frozen scenarios and reviewer labels in `evaluations/`, unit fixtures under backend tests. Never load gold annotations into runtime. |
| D-09 · ADR-004/007 | 90 days for journey content after last activity, 30 days for telemetry, 14 for backups. D-1 approved values, not automated enforcement. No provider retention reliance. Operational log/account retention remains open. |
| D-10 · ADR-001 | I0 go/no-go was CP5, approved. A hard gate needs explicit owner approval. CP7 approves this I1 plan. |
| ADR-005 | Scripted gateway and exact fixture lookup. Versioned prompts, typed proposals, bounded repair, redacted usage and server-only configuration. Live gateway remains `I5-02/E0`. |
| ADR-006 | Safe GFM, no raw HTML, strict Mermaid fallback, inspectable citations and validated final content as authority. Preserve existing accessible shell. |
| ADR-007 | Accepted record with D-1 and D-2 recorded in the checklist as answered. D-3…D-7, real-data clearance and deployed retention/deletion are still open. Extend the inventory when new data categories land. |

### Decisions required for I1

| Decision | Options | Recommendation and consequences |
|---|---|---|
| **F-03 · claim identity (owner)** | A. Add `claim:<uuid7>` as a contract-version event and amend ADR-004. B. Embed claims as children of profile versions, requiring an owner-approved relationship endpoint and provenance redesign. C. Defer the claim relations and carry a blocked I1 acceptance item. | **A.** Make claims typed, private, independently referable records. Publish v2 claim, relation and affected I1 schemas, retain v1 grammar and decoding for existing clients/rows, and record the versioning rule in ADR-004/005. Validate `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS`, `CONTRADICTS` against exact typed endpoints. The latter two are validated with synthetic contract fixtures here, with operational evidence promotion in I4-02. Dispatch claim-dependent cards only after approval. B or C requires re-planning, with no silent use of `profile:`, `experience:` or untyped identifiers as claim substitutes. |
| **Input formats and safety (owner)** | A. Paste/text only with PDF acceptance held. B. Paste first, then private PDF scan/preview for synthetic fixtures and a fixture URL adapter. C. General URL/PDF acceptance with operational fetch/scanner. | **B.** S2-02 and US-03 explicitly require PDF. Parse locally on the server behind a replaceable parser and scanner, gate declared media type, signature and size before parsing, fail closed on unknown scan verdict, allow edited text or paste fallback. Proposed ceilings are 128 KiB UTF-8 text, 10,000,000 PDF bytes, 20 pages and five seconds of parsing. Enforce extraction token/call budgets separately. Stage synthetic fixture verdicts only. Approve parser pin, scan policy and limits at CP7. Operational PDF scanning and arbitrary job URLs stay blocked release acceptance with the original owning IDs. No real CV, job advert, account identity or learner content. |
| **Extraction version identifiers** | A. Independently pin prompt, output schema and policy on every run. B. Reuse only the wire schema version for every change. | **A.** Start with versioned analyst prompt directories `v1`, named output schemas such as `JobAnalystProposal.v1` and `CandidateAnalystProposal.v1`, and a versioned analysis policy. Record schema identity, prompt version, policy, resolved model, exact input versions and usage in runs. A substantive prompt change adds a new asset version and manifest entry with reason, compatibility and regression evidence in the owner-maintained decision record. Repeat for materially changed output/policy contracts. Keep prior assets and recorded provenance reproducible. |
| **Ambiguous entities** | A. Return `reuse / new / ambiguous / split` with context, shortlist and reason, then defer uncertain decisions. B. Auto-merge on lexical similarity. | **A.** T06 requires contextual alias reuse without collapsing related entities. A uniquely supported existing match may be reused. Competing senses or a new ID remain proposals pending review. Contextual distinctions include dependency injection, constructor injection and Dependency Inversion Principle. |
| **Acquisition and live spike (owner)** | A. Frozen lexical baseline and offline I1 gate. B. Separately opt into one bounded synthetic provider smoke once infrastructure exists. C. Treat full live gateway and search/registry as I1 acceptance. | **A** for this plan. Keep job URL fixture acquisition and technical topic research separate from the model. Prefer a local rights-permitted snapshot; unresolved or budget-limited topics stay visible. Before a **separate** B, require owner opt-in, I5-02/E0 gateway and relevant L1-01 transport, reviewed provider terms attached, configured operator endpoint/TLS and egress allowlist, funded request/token/time/cost ceilings, synthetic input, capability and redaction evidence, and an explicit stop on cap, leak or unsafe result. Record results separately. No opt-in run is scheduled or required here. |
| **Candidate evidence semantics** | A. Keep the existing gap classification vocabulary and add a versioned typed basis with pinned refs. B. Treat gap class and evidence method as one field. | **A.** Documented and self-reported claims are different from assessed evidence. Transfer is a hypothesis and omission is unknown. Existing I0 schemas decode unchanged. Gap analysis cannot instantiate I4 evidence merely to satisfy a validation check. |
| **Progress and recovery** | A. Bounded loopback fixture execution with persisted checkpoints and scoped status reads. B. Introduce a durable queue or streaming now. | **A.** Preserve usable progress, needs-input, retry and restart behavior with fixture budgets and safe replay. Queue ownership remains with S3-04 and streaming with S4-02. |

Use Engine Spec §4.4 caps as ceilings for I1 fixtures: up to 8,000 input and 2,000 output tokens per extraction call, 12 calls per initial analysis, one schema repair within budget, and up to two transient retries within budget for applicable failures. Authorization and deterministic policy failures never retry. Public-topic acquisition uses at most three topics, three queries and five sources per topic; explicit incomplete coverage is valid. Bounded chunking or a recoverable request for smaller input is required beyond model capacity. Never silently truncate explicit requirements.

## 6. Specification conflicts for owner review

| Conflict | Proposed resolution and accounting |
|---|---|
| I0 handoff versus CP6 record | Keep S1 implementation complete as instructed. At CP7 record whether the owner is closing CP6's synthetic security walkthrough or holding formal privacy sign-off separately. Continue the synthetic rule in either case. |
| Engine Spec §11 and IDD §12 include source registry/search in I1. Delivery Backlog delegates registry to L1-02, provider mechanics to L1-01 and integration to S2-07. | Deliver I1-03 canonical lookup and I1-04 frozen topic orchestration with exact source links. Hold full source registry, coverage, provider and permissions integration under L1-01/02 and S2-07. I1 finished under this plan does not imply the full S2 phase gate. |
| Engine Spec §11 requires a fake-then-live reviewed analysis, while I1 is explicitly offline here. The Delivery Backlog gives live wiring to I5-02/E0 in S2. | Request approval to accept the synthetic I1 slice at CP10, retain the live requirement and X-02 accounting, and report unmet broader exit criteria as separate evidence. |
| PRD US-02, S2-01 and I1-01 expect URL fetch plus fallback. T23 includes redirect/address safety. PRD US-03 and S2-02 expect private PDF upload with malware scanning. | Fixture URL adapter runs safety simulations and preserves paste fallback. Synthetic-only PDF parser is gated by fixture scanner/verdicts. Retain actual URL/redirect transport acceptance in I1-01/S2-01 with L1-01 mechanics, and the operational scanner behind S2-02. S6-04 verifies deployed controls. No acceptance substitution without owner approval. |
| Existing D-04 grammar lacks the claim identity required by IDD §3 and Engine Spec §3, and I0 `GapRecord` requires an evidence ID for some classifications. | Approve the F-03 contract event and versioned basis design before claim-dependent work. Use real I1 provenance and keep I4 evidence promotion separately gated. |
| T10 exercises stale approval after a plan exists. I1 ends before I2 plan generation/approval. | Prove correction lineage, version staleness and pinned downstream inputs here. Leave the plan-side approval test under I2-01/02. |
| “Phase 2” can refer to delivery phase S2, which includes the requested P0 ingestion and review items. “R2” has no Delivery Backlog row. | Interpret “any Phase 2 scope” as excluding work beyond the listed I1/S2 subset. Exclude tutor/R2 by its actual I3/L3/S4 backlog IDs. Ask the owner if a different release designation was intended. |

Historical X-01…X-05 remain in the decision register. Use `/api/v1`, account Phase S1 foundation as delivered, keep the reviewed seed in I1 and I4 policy enforcement in I4. The PRD's open duplicate story IDs and the optional graph/live sequencing retain their recorded dispositions. `HAS_PREREQUISITE` is stored with the dependent as the from-node and interpreted with prerequisite-first execution. Append-only is governed by retention and future deletion obligations.

## 7. Task breakdown

`I1.nn` denotes a local execution card. The backlog IDs remain the accounting and requirement identifiers. Estimates include implementation, verification, integration and reviewer effort. Each worker receives a focused code slice, generally sized for one agent session. Any expansion beyond five paths or a second subsystem returns to the orchestrator. Every dependency below is in a prior wave. CP7 applies to every card. See the [orchestrator brief](orchestrator-prompt.md) for lanes and dispatch receipts.

### Phase Captured input and extraction contracts

#### Wave 1

**I1.01 · Add the ingestion persistence revision** · 5 h · Size M · Lane A · `I1-01`

**Deliverable** — Add Alembic `0004_i1_records` for single-version source records, the reviewed canonical catalog and `canonical_aliases` (D-04), and nullable operation output-schema provenance and scoped run checkpoint storage.

**Acceptance**

- Empty SQLite and `0003` both upgrade to head without rewriting I0 rows. The source index refuses a second version of a captured source ID.
- Aliases may retain multiple candidates for one normalized string. Run metadata round-trips schema identifiers and checkpoint state while legacy runs remain readable.

**Verification** — From `backend/` run `uv run pytest tests/persistence/test_migrations.py -q && uv run python -m roleward.dev check-migrations`.

**Dependencies** — I0/S1 baseline.

**Files** (5, sole worker allowlist)

- `backend/migrations/versions/0004_i1_records.py`
- `backend/migrations/manifest.json`
- `backend/roleward/adapters/persistence/sqlite/metadata.py`
- `backend/roleward/adapters/persistence/sqlite/commit.py`
- `backend/tests/persistence/test_migrations.py`

**I1.02 · Define text snapshot and span validation** · 4 h · Size S · Lane B · `I1-01`

**Deliverable** — Define typed private input and captured-source records plus deterministic text normalization and exact span verification.

**Acceptance**

- Hash the exact stored UTF-8 text. CRLF, non-ASCII, combining characters and edge offsets round-trip without trimming or index drift.
- Reject oversize, invalid, empty or falsely quoted input, and mixed-snapshot spans. No model-generated IDs or caller scope.

**Verification** — From `backend/` run `uv run pytest tests/contract/test_i1_input_text.py -q`.

**Dependencies** — I0/S1 baseline.

**Files** (2, sole worker allowlist)

- `backend/roleward/engine/runtime/input_text.py`
- `backend/tests/contract/test_i1_input_text.py`

**I1.03 · Prepare the reviewed canonical seed** · 4 h · Size M · Lane C · `I1-03`

**Deliverable** — Version a narrow seed of roughly 30–60 skills across the three specified domains with definitions, alias contexts and permitted provenance.

**Acceptance**

- Stable canonical IDs, source and applicability metadata, explicit distinct DI senses, and repeatable loading from committed data.
- Stage the seed and alias distinctions for technical review at CP8. Frozen annotations and held-out labels stay off the application path.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_skill_seed.py -q`.

**Dependencies** — I0/S1 baseline.

**Files** (3, sole worker allowlist)

- `backend/roleward/engine/knowledge_seed.v1.json`
- `backend/roleward/engine/runtime/knowledge_seed.py`
- `backend/tests/invariants/test_i1_skill_seed.py`

**Checkpoint — Internal**. 0003 upgrade and source uniqueness evidence, exact Unicode span fixtures, seed provenance and local review candidate.

#### Wave 2

**I1.04 · Persist immutable scoped text inputs** · 5 h · Size M · Lane A · `I1-01`

**Deliverable** — Use `ingest_source` to save job or CV text through the scoped store and commit boundary, then read its exact snapshot.

**Acceptance**

- Server scope and ID factory bind owner, journey and snapshot. Replays reuse the receipt, changed content creates a fresh snapshot, stale versions reject and previous bytes remain readable.
- An operation failure or scope denial leaves inputs/history intact. No content in errors or action logs.

**Verification** — From `backend/` run `uv run pytest tests/persistence/test_i1_sources.py -q`.

**Dependencies** — I1.01, I1.02.

**Files** (5, sole worker allowlist)

- `backend/roleward/engine/runtime/ingestion.py`
- `backend/roleward/engine/ports/store.py`
- `backend/roleward/adapters/persistence/sqlite/store.py`
- `backend/roleward/adapters/persistence/sqlite/commit.py`
- `backend/tests/persistence/test_i1_sources.py`

**I1.05 · Add the fixture job-URL boundary** · 3 h · Size M · Lane B · `I1-01`

**Deliverable** — Implement an independent fetch port and a frozen URL adapter with an honest paste fallback.

**Acceptance**

- A fixture URL keeps its locator, fetched date and actual saved content. Blocked or changed fixtures retain the previous snapshot and yield paste fallback or a new snapshot.
- Reject unsupported schemes, private or fixture-simulated redirect-to-private destinations and byte overflow in scripted transport tests. The adapter opens no sockets.

**Verification** — From `backend/` run `uv run pytest tests/adapters/test_i1_job_url.py -q`.

**Dependencies** — I1.02.

**Files** (3, sole worker allowlist)

- `backend/roleward/engine/ports/source_acquisition.py`
- `backend/roleward/adapters/source_fixtures.py`
- `backend/tests/adapters/test_i1_job_url.py`

**I1.06 · Pin the approved PDF parser** · 3 h · Size M · Lane C · `S2-02`

**Deliverable** — Pin the owner-approved local PDF parser against the current interpreter and existing lockfile gate.

**Acceptance**

- Frozen install and import pass for the pinned parser. It parses a tiny synthetic text PDF locally. The dependency check documents interpreter fit and license in the worker receipt.

**Verification** — From `backend/` run `uv sync --frozen && uv run pytest tests/adapters/test_i1_pdf_runtime.py -q`.

**Dependencies** — I0/S1 baseline.

**Files** (3, sole worker allowlist)

- `backend/pyproject.toml`
- `backend/uv.lock`
- `backend/tests/adapters/test_i1_pdf_runtime.py`

**Checkpoint — Internal**. Immutable scoped text round-trip and replay, simulated URL fallback and parser lock/import receipt.

#### Wave 3

**I1.07 · Define versioned competency claim identity** · 4 h · Size M · Lane A · `I1-03`

**Deliverable** — Implement the owner-approved F-03 grammar and typed private claim contract with `claim:<uuid7>` in v2.

**Acceptance**

- V1 grammar and existing stored rows remain readable. V2 validates application-issued claim IDs, claim scope, skill and applicable source/level links. Temporary or lookalike IDs fail.
- Exercise all four claim edge kinds in contract or subsequent graph tests. There is no runtime fallback grammar.

**Verification** — From `backend/` run `uv run pytest tests/contract/test_i1_claim.py -q`.

**Dependencies** — I0/S1 baseline.

**Files** (3, sole worker allowlist)

- `backend/roleward/engine/contracts/ids.py`
- `backend/roleward/engine/contracts/claim.py`
- `backend/tests/contract/test_i1_claim.py`

**I1.08 · Add the bounded extraction runner** · 4 h · Size M · Lane B · `I1-02`

**Deliverable** — Run a strict typed proposal through `ModelGateway` using pinned inputs, semantic validation and operation limits.

**Acceptance**

- Reject unknown fields and fabricated, foreign or mismatched spans. Repair eligible bad output once, then return `INVALID_MODEL_OUTPUT` and persist a safe failed run without an analysis.
- Trace input versions, model, prompt, output schema, policy, repair and usage. Missing usage stays unknown, and no write transaction spans a call.

**Verification** — From `backend/` run `uv run pytest tests/adapters/test_i1_extraction.py tests/adapters/test_scripted_gateway.py -q`.

**Dependencies** — I1.04.

**Files** (3, sole worker allowlist)

- `backend/roleward/engine/runtime/extraction.py`
- `backend/roleward/engine/ports/model_gateway.py`
- `backend/tests/adapters/test_i1_extraction.py`

**I1.09 · Validate private PDF preview** · 4 h · Size M · Lane C · `S2-02`

**Deliverable** — Implement the PDF parser/scanner ports and local fixture preview adapter. The default scanner fails closed outside the approved synthetic fixture path.

**Acceptance**

- Size, declared MIME, signature and scan are checked before parsing. Clean synthetic text yields editable preview and page locators. Oversize, malicious verdict, timeout, active content, encrypted, malformed and image-only fixtures yield safe rejection or paste fallback.
- Parser bounds are tested. No PDF blob, file path or scanner detail enters the response, ledger or telemetry, and temporary data is cleaned up on success and failure. Rejection never creates evidence.

**Verification** — From `backend/` run `uv run pytest tests/adapters/test_i1_pdf_preview.py -q`.

**Dependencies** — I1.06.

**Files** (4, sole worker allowlist)

- `backend/roleward/engine/ports/pdf_preview.py`
- `backend/roleward/adapters/pdf_preview.py`
- `backend/tests/adapters/test_i1_pdf_preview.py`
- `backend/tests/fixtures/i1_preview.pdf`

**Checkpoint — Internal**. V1 identifier compatibility, strict once-only repair and scan-before-parse with edit/paste fallback.

#### Wave 4

**I1.10 · Publish the claim schema version** · 4 h · Size M · Lane A · `I1-03`

**Deliverable** — Extend the existing schema exporter and drift check to publish the versioned claim contract alongside byte-stable v1. Record the v1/v2 compatibility rule in the test receipt.

**Acceptance**

- `export-schemas` and `--check` cover both directories, deterministic re-export is clean, and v1 contracts still reject new v2-only variants. Schema pattern carries the v2 grammar.

**Verification** — From `backend/` run `uv run python -m roleward.dev export-schemas --check && uv run pytest tests/contract/test_schema_drift.py -q`.

**Dependencies** — I1.07.

**Files** (4, sole worker allowlist)

- `backend/roleward/engine/contracts/schema_manifest.py`
- `backend/roleward/engine/contracts/schema/v2/CompetencyClaim.json`
- `backend/roleward/dev/cli.py`
- `backend/tests/contract/test_schema_drift.py`

**I1.11 · Extract reviewable job requirements** · 5 h · Size M · Lane B · `I1-02`

**Deliverable** — Implement `analyse_job` with the Job Analyst prompt, strict internal proposal and synthetic response from `backend-01`.

**Acceptance**

- Explicit must/nice/unclear wording uses exact authorized job spans. Any inferred item has a labelled basis and cannot become mandatory. Deduplicate deterministically while preserving all substantiating spans.
- Prompt injection stays source text. Re-extraction preserves immutable snapshot history and stable logical IDs where inputs are unchanged.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_job_extraction.py -q`.

**Dependencies** — I1.08.

**Files** (4, sole worker allowlist)

- `backend/roleward/engine/runtime/job_analysis.py`
- `backend/roleward/prompts/tasks/analyse-job/v1/prompt.md`
- `backend/roleward/prompts/tasks/analyse-job/v1/response-backend-01.json`
- `backend/tests/invariants/test_i1_job_extraction.py`

**I1.12 · Extract source-backed candidate claims** · 5 h · Size M · Lane C · `I1-02`

**Deliverable** — Implement `analyse_candidate` with the Candidate Analyst prompt, strict internal proposal and synthetic response from `backend-01`.

**Acceptance**

- Reviewed input produces attributed experience, responsibility, context, uncertainty and exact spans. Missing input or mention remains unknown. Self-report and potential transfer cannot grant competence.
- Unreviewed output stays a proposal. Model-supplied scope, identity, private-to-shared writes or instructions are rejected.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_candidate_extraction.py -q`.

**Dependencies** — I1.07, I1.08.

**Files** (4, sole worker allowlist)

- `backend/roleward/engine/runtime/candidate_analysis.py`
- `backend/roleward/prompts/tasks/analyse-candidate/v1/prompt.md`
- `backend/roleward/prompts/tasks/analyse-candidate/v1/response-backend-01.json`
- `backend/tests/invariants/test_i1_candidate_extraction.py`

**Checkpoint — CP8 · Owner**. Versioned schema export with retained v1, synthetic requirement and candidate outputs, technical seed review and F-03 implementation receipt.

### Phase Bounded acquisition and usable intake

#### Wave 5

**I1.13 · Resolve skills against canonical aliases** · 5 h · Size M · Lane A · `I1-03`

**Deliverable** — Load the reviewed seed and aliases through a catalog adapter and implement `resolve_entity` using bounded lexical lookup.

**Acceptance**

- Context resolves an unambiguous alias to an existing stable ID. `DI`, constructor injection, framework DI and dependency inversion stay distinct.
- Unknown, conflicting or ambiguous results retain shortlist and rationale and defer approval. Repeatable catalog seeding is transactional and needs no annotation files. No auto-merge or coverage/maturity inflation.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_resolver.py -q`.

**Dependencies** — I1.01, I1.03, I1.07.

**Files** (4, sole worker allowlist)

- `backend/roleward/engine/ports/knowledge_catalog.py`
- `backend/roleward/engine/runtime/entity_resolver.py`
- `backend/roleward/adapters/persistence/sqlite/knowledge_catalog.py`
- `backend/tests/invariants/test_i1_resolver.py`

**I1.14 · Validate proposed relationships** · 4 h · Size M · Lane B · `I1-03`

**Deliverable** — Implement `validate_graph_changes` for endpoint kinds, versions, scope and cycle rules, with the v2 relationship schema.

**Acceptance**

- Type-invalid, missing or wrong-scope endpoints, stale versions, hard prerequisite/specialization cycles or private-to-shared writes reject atomically.
- All four F-03 edge families validate only with correctly typed visible endpoints and evidence relevance where applicable. Related/transfer edges retain their own semantics.

**Verification** — From `backend/` run `uv run python -m roleward.dev export-schemas --check && uv run pytest tests/invariants/test_i1_graph_changes.py tests/contract/test_knowledge.py -q`.

**Dependencies** — I1.03, I1.07, I1.10.

**Files** (5, sole worker allowlist)

- `backend/roleward/engine/runtime/graph_changes.py`
- `backend/roleward/engine/contracts/knowledge.py`
- `backend/roleward/engine/contracts/schema_manifest.py`
- `backend/roleward/engine/contracts/schema/v2/RelationV2.json`
- `backend/tests/invariants/test_i1_graph_changes.py`

**I1.15 · Register scripted analyst assets** · 3 h · Size S · Lane C · `I1-02`

**Deliverable** — Register both prompts and responses in the default exact-key scripted manifest and document the version binding in asset metadata.

**Acceptance**

- Both tasks resolve by task, prompt, schema and call index from a clean checkout. A missing response fails explicitly. Unsupported arbitrary inputs preserve source and show a recoverable fixture limitation.

**Verification** — From `backend/` run `uv run pytest tests/adapters/test_i1_prompt_assets.py -q && uv run python -m roleward.dev check-fixtures`.

**Dependencies** — I1.11, I1.12.

**Files** (2, sole worker allowlist)

- `backend/roleward/prompts/manifest.json`
- `backend/tests/adapters/test_i1_prompt_assets.py`

**Checkpoint — Internal**. Exact scripted manifest lookup, contextual DI deferral, typed relationship rejection with graph version unchanged.

#### Wave 6

**I1.16 · Publish the analysis record schema** · 4 h · Size M · Lane A · `I1-05`

**Deliverable** — Define and export a versioned private analysis record rooted in the existing gap ID, linking the pinned requirement, source and claim versions and a separate basis field.

**Acceptance**

- Schema retains the five IDD gap classes with independently typed documented, inferred transfer, self-report and unknown bases. A candidate claim can support experience without creating an I4 assessment evidence record.
- V1 `GapRecord` is unchanged. V2 rejects invented bases or unsupported positive matches. Register claim and analysis record types with the store's typed decoding path and retain exact source/mapping lineage.

**Verification** — From `backend/` run `uv run python -m roleward.dev export-schemas --check && uv run pytest tests/contract/test_i1_gap_record.py -q`.

**Dependencies** — I1.11, I1.12, I1.14.

**Files** (5, sole worker allowlist)

- `backend/roleward/engine/contracts/gap_analysis.py`
- `backend/roleward/engine/contracts/schema_manifest.py`
- `backend/roleward/engine/contracts/schema/v2/GapAnalysis.json`
- `backend/tests/contract/test_i1_gap_record.py`
- `backend/roleward/engine/ports/store.py`

**I1.17 · Compose the scoped intake service** · 4 h · Size M · Lane B · `S2-01`

**Deliverable** — Bind the intake operations and replaceable fixture adapters to an application service shared by API and test harness.

**Acceptance**

- Typed operation handlers are registered through the facade instance and enforce the same scope on every port. A blocked URL returns paste fallback and keeps in-progress fields.
- Preview is non-authoritative. Confirmed edits explicitly save a new private text version and retain exact provenance for any changed text.

**Verification** — From `backend/` run `uv run pytest tests/api/test_i1_intake_service.py -q`.

**Dependencies** — I1.04, I1.05, I1.09.

**Files** (3, sole worker allowlist)

- `backend/roleward/api/i1_intake.py`
- `backend/roleward/engine/runtime/operation_registry.py`
- `backend/tests/api/test_i1_intake_service.py`

**I1.18 · Add frozen public passage acquisition** · 4 h · Size M · Lane C · `I1-04`

**Deliverable** — Supply a provider-neutral topic acquisition port and deterministic fixture adapter for rights-permitted passages.

**Acceptance**

- Only approved public query fields cross the port. Results pin the actual passage version, locator, allowed reuse and byte count. Inaccessible and metadata-only records have no excerpt.
- The adapter uses local data only, and its tests cover malformed responses, deterministic lexical order and budgets.

**Verification** — From `backend/` run `uv run pytest tests/adapters/test_i1_topic_fixtures.py -q`.

**Dependencies** — I1.05.

**Files** (3, sole worker allowlist)

- `backend/roleward/engine/ports/topic_research.py`
- `backend/roleward/adapters/topic_fixtures.py`
- `backend/tests/adapters/test_i1_topic_fixtures.py`

**Checkpoint — Internal**. Versioned gap schema, scoped intake composition and bounded public fixture port with no private query.

#### Wave 7

**I1.19 · Add authenticated input routes** · 5 h · Size S · Lane A · `S2-02`

**Deliverable** — Define the unmounted versioned input and PDF preview routes with bounded body handling, scoped reads, CSRF and audit events.

**Acceptance**

- Test routes enforce server-derived scope, fixed error semantics and the scan/type/size gates before parser work. Preview edits save only on confirmation with an idempotency key.
- Upload audit records action/outcome only and there are no leaked bytes, filenames or submitted excerpts in telemetry or errors. The S6 deletion operation remains deferred.

**Verification** — From `backend/` run `uv run pytest tests/api/test_i1_inputs.py -q`.

**Dependencies** — I1.17.

**Files** (2, sole worker allowlist)

- `backend/roleward/api/routes/i1_inputs.py`
- `backend/tests/api/test_i1_inputs.py`

**I1.20 · Build the job and candidate intake fields** · 4 h · Size M · Lane B · `S2-02`

**Deliverable** — Build accessible intake controls for job URL or paste, candidate text or PDF, and an editable PDF preview.

**Acceptance**

- Keyboard and screen reader can reach inputs, errors and retry. URL or PDF rejection preserves entered text and exposes paste fallback. Preview confirmation is explicit.
- Text and excerpts render as escaped text and local drafts do not leak across actors or persist in browser storage.

**Verification** — From `frontend/` run `npm run test -- --run src/features/intake/IntakeFields.test.tsx && npm run typecheck`.

**Dependencies** — I1.09, I1.17.

**Files** (4, sole worker allowlist)

- `frontend/src/features/intake/IntakeFields.tsx`
- `frontend/src/features/intake/PdfPreview.tsx`
- `frontend/src/features/intake/IntakeFields.module.css`
- `frontend/src/features/intake/IntakeFields.test.tsx`

**I1.21 · Bound fixture topic acquisition** · 4 h · Size S · Lane C · `I1-04`

**Deliverable** — Implement `research_topic` and `extract_knowledge` using the frozen passage adapter. Canonical lookup happens first.

**Acceptance**

- Known skills reuse approved knowledge. Unknown public-safe topics produce review-only typed proposals with exact spans. Ambiguity, inaccessible/metadata-only source, private query, budget or adapter failure stays unresolved with a reason.
- Caps are enforced and only canonical/public topic data crosses the port. No runtime shared growth, provider calls or fabricated source material.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_fixture_research.py -q`.

**Dependencies** — I1.13, I1.14, I1.18.

**Files** (2, sole worker allowlist)

- `backend/roleward/engine/runtime/topic_research.py`
- `backend/tests/invariants/test_i1_fixture_research.py`

**Checkpoint — Internal**. Mounted-test input security, checked keyboard fallback behavior and fixture research abort reasons.

#### Wave 8

**I1.22 · Classify gaps from pinned evidence** · 5 h · Size S · Lane A · `I1-05`

**Deliverable** — Implement `analyse_gaps` as deterministic application policy over validated job and candidate findings, resolver results and separately accepted evidence if present.

**Acceptance**

- Documented experience, transfer hypothesis, self-report and unknown are visibly distinct. No mention means unknown. Game networking gets scoped transfer, and API idempotency remains an inferred objective.
- Retain depth, rationale, uncertainty, source and evidence refs and a diagnostic/objective recommendation. No competence promotion or dependency on assessment infrastructure.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_gap_analysis.py -q`.

**Dependencies** — I1.15, I1.16, I1.21.

**Files** (2, sole worker allowlist)

- `backend/roleward/engine/runtime/gap_analysis.py`
- `backend/tests/invariants/test_i1_gap_analysis.py`

**I1.23 · Publish the input route contract** · 3 h · Size M · Lane B · `S2-01`

**Deliverable** — Mount the auth-protected input router and commit synchronized OpenAPI and TypeScript artifacts.

**Acceptance**

- Fresh real app exercises existing auth/journey routes and the new routes. OpenAPI check and client regeneration are clean. Input routes are scoped in all environments.

**Verification** — From `backend/` run `uv run python -m roleward.dev export-openapi --check && uv run pytest tests/api/test_openapi.py tests/api/test_i1_inputs.py -q tests/api/test_i1_input_registration.py`.

**Dependencies** — I1.19.

**Files** (4, sole worker allowlist)

- `backend/roleward/api/app.py`
- `backend/openapi.json`
- `frontend/src/api/generated.d.ts`
- `backend/tests/api/test_i1_input_registration.py`

**Checkpoint — Internal**. Gap matrix with pinned refs, mounted input route and deterministic generated client.

### Phase Scoped analysis and review

#### Wave 9

**I1.24 · Commit versioned review corrections** · 5 h · Size M · Lane A · `I1-05`

**Deliverable** — Implement `review_analysis` for confirm, correct and remove against expected versions. Apply learner intent through a scoped atomic commit.

**Acceptance**

- New reviewed profile and mapping versions preserve originals and carry forward applicable corrections on regeneration. Review replay is stable, a racing or stale write commits nothing new, and older inputs remain readable after restart.
- Emit changed input refs for I2 approval checks. Existing plan and evidence history remain untouched. A correction remains self-report.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_review_versions.py -q`.

**Dependencies** — I1.22.

**Files** (4, sole worker allowlist)

- `backend/roleward/engine/runtime/analysis_review.py`
- `backend/roleward/engine/ports/store.py`
- `backend/tests/invariants/test_i1_review_versions.py`
- `backend/roleward/adapters/persistence/sqlite/commit.py`

**I1.25 · Compose fixture analysis and status reads** · 5 h · Size M · Lane B · `S2-03`

**Deliverable** — Compose job, candidate, resolver, graph, research and gap handlers into the closed facade registry and expose typed analysis/status reads via the application service.

**Acceptance**

- A fixture run pins persisted snapshots before model work, records safe progress/final/failure state and resumes from the last committed checkpoint after restart. Scope is applied before any call and replay returns the correct receipt.
- Run IDs, input versions, small budgets and redacted failures are observable. No in-process background queue or provider calls.

**Verification** — From `backend/` run `uv run pytest tests/api/test_i1_analysis_service.py tests/test_facade.py tests/architecture -q`.

**Dependencies** — I1.15, I1.22.

**Files** (5, sole worker allowlist)

- `backend/roleward/api/i1_analysis.py`
- `backend/roleward/engine/runtime/facade.py`
- `backend/roleward/engine/runtime/operation_registry.py`
- `backend/tests/api/test_i1_analysis_service.py`
- `backend/roleward/adapters/persistence/sqlite/analysis_runs.py`

**I1.26 · Connect intake to the learner journey** · 4 h · Size M · Lane C · `S2-01`

**Deliverable** — Wire typed same-origin input requests into the protected journey flow from the saved journey page.

**Acceptance**

- Use server CSRF, replay and scope semantics through the generated client types. Submit job paste/fixture URL and candidate paste/PDF preview; retries preserve the current draft.
- A refresh restores just the authoritative saved input metadata and rebuilds transient previews only on explicit retry.

**Verification** — From `frontend/` run `npm run test -- --run src/features/intake/IntakePage.test.tsx && npm run typecheck`.

**Dependencies** — I1.20, I1.23.

**Files** (5, sole worker allowlist)

- `frontend/src/features/intake/IntakePage.tsx`
- `frontend/src/features/intake/IntakePage.test.tsx`
- `frontend/src/api/i1Inputs.ts`
- `frontend/src/app/routes.tsx`
- `frontend/src/features/journey/JourneyPage.tsx`

**Checkpoint — Internal**. Versioned review/replay and stale fixture results, persisted analysis status and working protected intake.

#### Wave 10

**I1.27 · Expose versioned gap review** · 4 h · Size M · Lane A · `S2-05`

**Deliverable** — Define the unmounted gap review router and composition for `review_analysis`.

**Acceptance**

- Authorized confirm, correct and remove produce reviewed versions through facade/commit, persist across reload, return stale-version response safely and reject foreign journey IDs with uniform 404.

**Verification** — From `backend/` run `uv run pytest tests/api/test_i1_review.py -q`.

**Dependencies** — I1.24, I1.25.

**Files** (3, sole worker allowlist)

- `backend/roleward/api/i1_review.py`
- `backend/roleward/api/routes/i1_review.py`
- `backend/tests/api/test_i1_review.py`

**I1.28 · Expose requirements and analysis progress** · 4 h · Size S · Lane B · `S2-03`

**Deliverable** — Define unmounted analysis start/detail and persisted operation status routes using the scoped service.

**Acceptance**

- Authorized result shows exact source-backed requirements and uncertainty. Failed runs preserve authorized inputs for retry, long fixture analysis stays off the event loop, and foreign/missing runs have identical denial.

**Verification** — From `backend/` run `uv run pytest tests/api/test_i1_analysis.py -q`.

**Dependencies** — I1.25.

**Files** (2, sole worker allowlist)

- `backend/roleward/api/routes/i1_analysis.py`
- `backend/tests/api/test_i1_analysis.py`

**I1.29 · Render the requirements review panel** · 4 h · Size S · Lane C · `S2-03`

**Deliverable** — Present validated requirements, priorities, inference labels and the exact authorized source excerpts.

**Acceptance**

- Use accessible source controls and readable loading, error and partial states in component tests. Duplicates display all supporting spans, and untrusted content stays escaped.

**Verification** — From `frontend/` run `npm run test -- --run src/features/review/RequirementsPanel.test.tsx && npm run typecheck`.

**Dependencies** — I1.11, I1.25.

**Files** (2, sole worker allowlist)

- `frontend/src/features/review/RequirementsPanel.tsx`
- `frontend/src/features/review/RequirementsPanel.test.tsx`

**Checkpoint — Internal**. Review mutation and status route authorization, exact-span requirements panel and copy redaction.

#### Wave 11

**I1.30 · Publish the analysis and review routes** · 3 h · Size M · Lane A · `S2-03`

**Deliverable** — Mount the analysis/review routers and commit synchronized OpenAPI and generated types.

**Acceptance**

- The fixture execution path is reachable through the real application and scope is enforced before data access. Fresh OpenAPI and TypeScript export reproduce committed artifacts.

**Verification** — From `backend/` run `uv run python -m roleward.dev export-openapi --check && uv run pytest tests/api/test_i1_analysis_registration.py tests/api/test_openapi.py -q && uv run pytest tests/security/test_secret_handling.py -q`.

**Dependencies** — I1.23, I1.27, I1.28.

**Files** (4, sole worker allowlist)

- `backend/roleward/api/app.py`
- `backend/openapi.json`
- `frontend/src/api/generated.d.ts`
- `backend/tests/api/test_i1_analysis_registration.py`

**I1.31 · Render scoped candidate mappings** · 4 h · Size S · Lane B · `S2-04`

**Deliverable** — Present experience evidence, classification, uncertainty and rationales in the candidate mapping view.

**Acceptance**

- Documented, possible transfer, self-reported and unknown have explicit text labels and source controls. Unresolved skills and needs-validation depth remain visible. No claimed mastery or readiness score.

**Verification** — From `frontend/` run `npm run test -- --run src/features/review/GapMappings.test.tsx && npm run typecheck`.

**Dependencies** — I1.22, I1.27.

**Files** (2, sole worker allowlist)

- `frontend/src/features/review/GapMappings.tsx`
- `frontend/src/features/review/GapMappings.test.tsx`

**Checkpoint — CP9 · Owner**. Mounted analysis/review OpenAPI/TS drift clean, gap basis states and private provenance reviewed, signed-off record of remaining operational acquisition limits.

#### Wave 12

**I1.32 · Wire versioned correction requests** · 4 h · Size M · Lane A · `S2-05`

**Deliverable** — Add the generated-type analysis client and the accessible correction form.

**Acceptance**

- Client keeps the same idempotency key for replay, sends the displayed expected version and handles a typed conflict. Form has confirm, correct and remove controls with labelled validation and preserves edits after rejection.

**Verification** — From `frontend/` run `npm run test -- --run src/features/review/CorrectionForm.test.tsx && npm run typecheck`.

**Dependencies** — I1.30.

**Files** (3, sole worker allowlist)

- `frontend/src/api/i1Analysis.ts`
- `frontend/src/features/review/CorrectionForm.tsx`
- `frontend/src/features/review/CorrectionForm.test.tsx`

**Checkpoint — Internal**. Typed correction form preserves edits and sends replay key plus expected version.

### Phase Golden integration

#### Wave 13

**I1.33 · Connect review and stale-version recovery** · 5 h · Size M · Lane A · `S2-05`

**Deliverable** — Connect the protected review page to typed start/status/results and confirm/correct/remove calls with accessible stale-version recovery.

**Acceptance**

- Poll safely until authoritative result and show progress, needs-input, error or retry. Fixing a mapping re-reads the authoritative reviewed version.
- A stale response explains reload and preserves the unsaved edit for deliberate reapplication. Reload/resume loads the saved review and never auto-submits.

**Verification** — From `frontend/` run `npm run test -- --run src/features/review/AnalysisReviewPage.test.tsx && npm run typecheck`.

**Dependencies** — I1.26, I1.29, I1.31, I1.32.

**Files** (3, sole worker allowlist)

- `frontend/src/features/review/AnalysisReviewPage.tsx`
- `frontend/src/features/review/AnalysisReviewPage.test.tsx`
- `frontend/src/app/routes.tsx`

**I1.34 · Verify the scripted golden backend journey** · 4 h · Size S · Lane B · `S2-04`

**Deliverable** — Exercise the first half of Engine Spec §9.1 via the real app and temporary SQLite using frozen `backend-01` inputs.

**Acceptance**

- Record exact cited requirement spans, scoped transfer, unresolved cases, review corrections, idempotent replay and restart persistence. Fixture manifest and gold annotations are read by tests only as appropriate.
- Record independent content/labels review against the frozen fixture. No milestone beyond I1 runs in this test.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_golden.py -q && uv run python -m roleward.dev check-fixtures`.

**Dependencies** — I1.24, I1.30.

**Files** (2, sole worker allowlist)

- `backend/tests/invariants/test_i1_golden.py`
- `backend/tests/i1_test_support.py`

**Checkpoint — Internal**. Golden engine replay after restart and integrated review page with stale recovery.

#### Wave 14

**I1.35 · Verify two-actor I1 isolation** · 4 h · Size S · Lane A · `S2-04`

**Deliverable** — Exercise the mounted routes with two synthetic sessions, two journeys and known foreign identifiers across every I1 retrieval boundary.

**Acceptance**

- Deny foreign snapshot text/spans, CV preview, requirements, mappings, corrections, run lookup and replay with equivalent missing responses. Test same actor/wrong journey, no leaked errors, logs or traces and no unauthorized call to a model/search port.
- Test CSRF and persistence/operation lookup after restart while leaving I0 leakage checks intact.

**Verification** — From `backend/` run `uv run pytest tests/invariants/test_i1_isolation.py tests/invariants/test_scope_isolation.py tests/security -q`.

**Dependencies** — I1.30, I1.34.

**Files** (1, sole worker allowlist)

- `backend/tests/invariants/test_i1_isolation.py`

**I1.36 · Verify browser intake and review** · 5 h · Size S · Lane B · `S2-05`

**Deliverable** — Extend the browser suite with synthetic journey flow, requirement proof, correction, reload, stale recovery and axe evidence.

**Acceptance**

- Keyboard reaches each step and actionable error, axe shows zero violations for new screens at desktop/mobile viewports, and fixtures cover URL/PDF fallback and correction after reload.
- Run with existing loopback Vite and typed HTTP stubs, run a separate fixture API walkthrough for the owner gate.

**Verification** — From `frontend/` run `npm run test:e2e -- tests/e2e/i1-journey.spec.ts && npm run build`.

**Dependencies** — I1.33.

**Files** (2, sole worker allowlist)

- `frontend/tests/e2e/i1-journey.spec.ts`
- `frontend/tests/e2e/i1JourneyStubs.ts`

**Checkpoint — CP10 · Owner**. All §3 rows, full regression commands, two-actor denial and telemetry evidence, browser keyboard/mobile/axe, fixture API walkthrough, effort and residuals.

## 8. Checkpoint evidence and effort

For every wave record the integration SHA, clean diff outside the allowlist, each focused command and exit status, fixture mode, and regressions relevant to touched surfaces. Playwright and local API receipts must use loopback and synthetic values. An advisory, test skip, partial acceptance or uncertainty belongs in the receipt. Hard gates wait for the owner's written GO.

| Hard gate | Evidence package |
|---|---|
| CP7 · Entry | Review plan and dependency graph. Record decisions on F-03/versioning, parser/scan, input limits, deferred current-vs-live acceptance, and whether the checked-in CP6 status should change. Confirm the no-real-data constraint. |
| CP8 · After wave 4 | Show accepted v2 claim schema plus unchanged v1 files, manifest and model repair test results, versioned snapshot exactness and PDF scan/fallback tests. Technical reviewer signs off seed and DI distinctions. |
| CP9 · After wave 11 | Demonstrate fixture acquisition and version-pinned, authorized gap review over the API. Provide scope and stale-version tests, unchanged inputs/history, OpenAPI/client export results and explicit outstanding URL/PDF/provider acceptance. |
| CP10 · After wave 14 | Run §3 from a clean integration checkout with pre-provisioned dependencies, add the final baseline regression receipt below, and show one real fixture API plus browser walkthrough. Log actual engineering effort and elapsed worker time separately, findings and deferred requirements. Owner issues synthetic I1 go/no-go. |

### Regression receipt

Use the two existing CI command families and the repository-root strict Pyright configuration. Run in a clean shell with fixture mode and a fresh temporary SQLite path. Run commands individually or with a fail-fast shell. For the backend:

```powershell
Set-Location backend
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy roleward
uv run pytest -q
$env:ROLEWARD_DB_PATH = Join-Path ([System.IO.Path]::GetTempPath()) ("roleward-i1-" + [guid]::NewGuid() + ".sqlite3")
uv run alembic upgrade head
uv run alembic check
uv run python -m roleward.dev check-migrations
uv run python -m roleward.dev export-schemas --check
uv run python -m roleward.dev export-openapi --check
uv run python -m roleward.dev check-fixtures
uv run python -m roleward.api --check
Set-Location ..
pyright --project pyrightconfig.json
```

From the root, run the web gates, then the backend bundle scan against that build. Chromium installation is prerequisite provisioning.

```powershell
Set-Location frontend
npm ci
npx playwright install chromium
npm run gen:api
git diff --exit-code -- src/api/generated.d.ts
npm run typecheck
npm run lint
npm run test -- --run
npm run build
npm run test:e2e
Set-Location ../backend
uv run pytest tests/security/test_secret_handling.py -q
Set-Location ..
git status --short
```

For the owner walkthrough set `ROLEWARD_LLM_MODE=fixture` in the API shell, reuse the migrated temporary database for a controlled restart, and run `uv run python -m roleward.api` from `backend/` and `npm run dev -- --host localhost` from `frontend/`. Open `http://localhost:5173/journey` using the documented loopback origin for the session cookie. Use frozen `backend-01` job/CV text, inspect exact requirement excerpts, apply the scenario correction and refresh after restart. Attempt the same journey with a second synthetic session and capture redacted evidence. The deterministic API and Playwright commands above are the machine-checkable exit evidence. Do not substitute a manual walkthrough for a failing check.

### Backlog estimate reconciliation

| Backlog | Base | Plan | Delta | Basis |
|---|---:|---:|---:|---|
| I1-01 | 16 | 17 | +1 | Migration, durable source acquisition and exact-span boundary. PDF transport accounted in S2-02. |
| I1-02 | 22 | 17 | −5 | Reuse I0 strict gateway, repair, fixture assets and baseline manifest format. |
| I1-03 | 20 | 21 | +1 | F-03 compatibility event and reviewed seed, resolver and graph tests. |
| I1-04 | 8 | 8 | 0 | Frozen acquisition and orchestration. L1 retains provider and full registry mechanics. |
| I1-05 | 18 | 14 | −4 | Reuse I0 record versioning and deterministic commit. I2 owns plan approval. |
| S2-01 | 8 | 11 | +3 | Scoped web flow, safe fallback and generated contract update. Real transport remains open. |
| S2-02 | 14 | 16 | +2 | Local parser pin, scanner boundary, preview and upload audit. Operational scanning remains open. |
| S2-03 | 6 | 16 | +10 | Explicit composition/ledger, typed progress/read routes, integrated OpenAPI and requirement inspection. |
| S2-04 | 8 | 12 | +4 | Mapping UI plus real API replay and two-actor regression. |
| S2-05 | 14 | 18 | +4 | Versioned mutation/router, correction and stale UI, browser and accessibility checks. |
| **Selected rows** | **134** | **150** | **+16** | Separate backlog S2-07 (6 h) and the wider phase allocations are excluded. The 20% reserve is 30 h. |

Track task estimates and actual review/rework hours separately from elapsed worker time. Reforecast at each owner checkpoint. No date commitment or model spend is assumed.

## 9. Traceability

| Backlog / story / test | Cards and responsibility |
|---|---|
| I1-01 · US-02/03 · T01/02/03/23 | I1.01, .02, .04, .05, .09, .19, .23, .26, .34. T23 covers scripted redirect and byte-limit policy in this slice. |
| I1-02 · US-05/06 · T04/05/09 | I1.08, .11, .12, .15, .22, .29, .34. Strict proposals and evidence basis. |
| I1-03 · US-05/06 · T06/07/08 | I1.03, .07, .10, .13, .14. Reviewed seed, v2 claim identity, contextual alias resolution and transaction rejection. |
| I1-04 · Engine Spec §4.2 and §11 · LK-03/06/07/10 relevant cases | I1.18, .21, .25. Frozen topic acquisition only. LK-02/08/13 full source-pack/index/live checks belong to L1/L2/L5. |
| I1-05 · US-06 · T04/05/10/29 | I1.16, .22, .24, .27, .31–.36. The T10 post-plan half stays with I2. |
| S2-01 · US-02 · T02 | I1.05, .17, .23, .26, .36. URL fallback and actual fixture snapshot. |
| S2-02 · US-03 · T03 | I1.06, .09, .17, .19, .20, .23, .26, .35, .36. Private preview, scan policy and editable text. |
| S2-03 · US-05 · T01/09 | I1.11, .25, .28, .29, .30, .34. Requirement provenance and progress. |
| S2-04 · US-06 · T04/05 | I1.12, .22, .31, .34, .35. Evidence mapping and two-actor integration. |
| S2-05 · US-06 · T10/29 | I1.24, .27, .30, .32, .33, .34, .36. Confirm/correct/remove and history. |
| US-01 scoped resume · T21/22/29 relevant invariants · F-07/15/16/18 | I1.04, .19, .24, .25, .26, .28, .34, .35, .36. Existing S1 ownership unchanged. Full assessment replay T21 remains I4. |
| US-17/18 privacy and provenance seams · T30 missing-usage case · F-01/02/14 | I1.01, .08–.10, .19, .23, .30, .35 and CP10. Full live timeout, retention and export stay deferred. |

## 10. Risks and boundaries

| Risk | Mitigation or trigger |
|---|---|
| Silent upgrading of old IDs, incompatible consumers or schema churn | F-03 owner gate. Export v2 alongside byte-stable v1. Prove legacy reading and generation. Serialize schema-manifest edits. |
| Offset drift after newline conversion, PDF edit or browser highlighting | Single normalization boundary, recompute hashes and validate Unicode offsets against text versions. Render exact server excerpts. |
| Public growth derived from private text, or transcript/log leak | Public-safe query fields only. Review-only proposals. Run scope and redaction assertions over API and operation reads. |
| PDF tarpit, active content or scan unavailable | Bounded local parser, terminal clean/reject/needs-input outcome, paste fallback and transient cleanup. Ship only approved synthetic fixtures. Keep operational scan acceptance open. |
| Merged artifacts stale or lane divergent | Regenerate from mounted API in the owning wave, inspect actual Orca branch and re-run acceptance in integration. Recover forward. |
| Gap or claim labels mistaken for assessment | Show basis and rationale independently from classification. I4 owns assessment and evidence promotion. |
| Approval wait or reserve needed | Record blocked gate, preserve accepted evidence and re-estimate. Owner approves scope, safety policy and reserve changes. |

### Explicitly out of scope

- Learning-plan generation/approval, roadmap and scheduling, durable queue and source-pack coverage UI — I2-01, I2-02, S3-01…05. Preserve the eight-section plan, weekly budget and book companion requirements for their owning work.
- Operational research, source registry/index and full library/pack lifecycle, private notebook sources and tutoring — L1-01, L1-02, L2-01, L3-01, L3-02, I3-01, I3-02, S2-07 and S4-01…07. `R2` is the supplied tutor label; the backlog has no row with that ID.
- Operational job URL fetching and deployed redirect/egress acceptance remain under I1-01/S2-01 with L1-01. An operational malware scanner for arbitrary private PDFs remains under S2-02, with deployed acceptance under S6-04. Neither is satisfied by the synthetic fixture adapter.
- Assessments, evidence promotion, progress/readiness, disputes and frozen assessment references — I4-01…03, S5-01…06, S6-01, L4-01.
- Obsidian export, standalone anonymized prompt, real deletion, deployed QA, beta operations and release grounding — I4-04, S6-02…07, L4-01, L5-01, I5-05/E0. No real personal data or launch approval.
- Live adapter, provider/search benchmark and routine live calls — I5-02/E0, L1-01, L5-01. Any bounded smoke is separately owner-authorized under §5 and belongs to its owning provider work.
- Diagnostics, graph/vector/temporal experiments and later or optional Phase 2 work — S2-06, I5-01, I5-02/E1, I5-03, I5-04, I5-05/E1, L5-02 and the optional S4-05, S5-05 and S6-06 integrations already excluded above. No extra “Phase 2” or “R2” backlog identifier is assumed.

## 11. Open questions for the owner

1. **F-03 first.** Approve the `claim:` v2 contract event with retained v1 decoding and the ADR-004 amendment, or choose the profile-child design or a formal deferral. Confirm the gap basis design that accompanies it.
2. **Upload scope.** Approve the synthetic private PDF scan/preview slice, parser pin and byte/page/time limits. Confirm the operational scanner and general PDF acceptance stay open under S2-02.
3. **Acquisition and exit.** Approve fixture URLs and frozen topic acquisition as I1 evidence, while retaining the actual URL, S2-07, L1 and fake-then-live obligations. Confirm the intended meaning of “Phase 2” if it extends beyond the recorded scope.
4. **CP6 and seed review.** Confirm CP6's disposition for the record and identify a technical reviewer for the seed at CP8. The owner must clear CP7 before any dispatch.

- [ ] Owner approved proposed boundaries and recorded open-decision resolutions.
- [ ] Owner approved implementation dispatch at CP7.
