# Roleward I2–I4 implementation plan (combined milestone)

**Status:** active plan for milestone `milestone-i2-i4`, 2026-12-05. I1 is closed at CP10; its plan
and task list remain in git history on `milestone-I1`. This plan replaces them. The owner approved
the scope and decisions in this document; CP11 is the dispatch gate. The working checklist is
[tasks/todo.md](todo.md).

**Sources and authority.** Product scope is the [PRD](../docs/job-readiness-platform-mvp-prd.md);
evidence and ontology are the [IDD](../docs/job-readiness-platform-intelligence-design.md);
operations, schedules and tests are the [Engine Spec](../docs/job-readiness-platform-intelligence-engine-spec.md);
sources, packs and citations are [LKRES](../docs/job-readiness-platform-learning-knowledge-research-spec.md);
boundaries are the [Technical Design](../docs/roleward-technical-design.md); sequencing and estimates
are the [Delivery Backlog](../docs/job-readiness-platform-delivery-backlog.md). Current state is in
[backlog status](../docs/backlog-status.md), the [decision register](../docs/decisions/index.md) and
the [I1 CP10 record](../docs/evidence/i1/cp10/README.md).

## 1. What this plan commits to

1. **One runnable vertical loop.** A reviewed analysis becomes an approved plan whose every week and
   total obey the learner's effective minutes; a lesson is materialised from a frozen source pack;
   the tutor answers with inspectable citations or an honest limitation; an attempt is assessed
   against a rubric frozen before submission; evidence moves a skill projection; progress, readiness,
   an Obsidian export, journey deletion and local account deletion all read the same authoritative
   records.
2. **Deterministic authority around the model.** The model proposes objectives, activities, rubric
   criteria, lesson prose, tutor claims and criterion judgements. The runtime mints every identifier,
   allocates weeks, freezes rubrics and packs, validates spans and references, computes the
   assessment aggregate and the skill projection, and refuses unsupported or fabricated output.
3. **Fixture-first, with an authorized live path.** The deterministic suite, the golden journey and every
   regression run offline with the scripted gateway and synthetic `backend-01` data. A separate, bounded
   live path uses the existing Deploy credential and `zai-org/glm-5.3-flash` (GLM 5.3 Flash) through the
   OpenAI-compatible Chat Completions endpoint, with a hard **$30 USD** API-cost ledger shared by smoke
   and prompt-optimization runs. No live search vendor, real CV, job advert or other credential enters
   the run.
4. **Reuse before invention.** I0/I1 already supply strict contracts, the scoped record store and
   commit path, the scheduler validator, notebook/evidence contracts, auth/CSRF/session, the PDF and
   source ingestion path, the safe Markdown/citation renderers and the scripted gateway. I2–I4 add
   planning, teaching, assessment, evidence, readiness, export, deletion and the live adapter around
   them.
5. **Continuous run, explicit stop rules.** The run does not stop for a morning boundary; it continues
   until the exit criteria pass, every ready card is merged or parked, or a hard blocker is recorded.
   The core target is a demonstrable walking skeleton with every hard invariant on the covered paths
   green; breadth (full corpus, every UI state, `gameplay-01`, P1 work) follows in the same run as time
   and the $30 live budget allow. A run cannot honestly complete 474 exit-baseline hours by assertion;
   breadth is earned card by card.

## 2. Scope

| In scope | Backlog rows | P1 (included after CP13) | Owner |
|---|---|---|---|
| Planning | I2-01, I2-02, L2-01, S3-01…05 | P1 replanning diff (US-10) | S5-05, I5-04 |
| Teaching | I3-01, I3-02, L3-01, L3-02, S4-01…04, S4-06, S4-07 | Extra tutor modes | S4-05 |
| Evidence | I4-01…04, L4-01, S5-01…04, S5-06 | Revision diff UI and diagnostics polish | S5-05, S6-06 |
| Demo end | S6-01 readiness UI, S6-02 export delivery, journey deletion and local account deletion (S6-03 core) | Deployed purge, backup expiry, beta operations | S6-03 remainder, S6-04, S6-05, S6-07 |
| Live model | I5-02/E0 live gateway, GLM 5.3 Flash, $30 budget, prompt-optimization runs | Graph/vector experiments, grounding benchmark | I5-01/02-E1/03/04, L5-01/02 |
| Live search | **In scope for the demo:** free allowlisted search (Microsoft Learn, MDN, Wikipedia, Stack Exchange) + optional Brave; `SEARCH.01`–`SEARCH.04` | Arbitrary open-web scraping, browser automation, paid vendors | L1-01, L1-02, S2-07 |

**What “P1” means here.** P1 is the delivery backlog's **Should** priority, not “phase 1” and not the
P0 rows inside S4/S5. The specific P1 rows are `S4-05` (extra tutor modes), `S5-05` (revision-diff
UI), `S6-06` (diagnostic/revision polish), `S2-06` (diagnostic screen) and `I5-04` (diagnostics and
optional revision diff). They are not part of the CP13 exit gate and are not dropped: they are
**wave 6 of the same continuous run**, started immediately after the CP13 checkpoint. CP13 is a
checkpoint, not a stop. Plan revision remains owner-gated as US-10 requires. The P0 rows inside S3,
S4 and S5 are in the CP13 gate.

**Live internet search is in the demo path.** The plan keeps the provider-neutral
`TopicAcquisition` seam, the frozen fixture adapter and FTS5 retrieval, and adds a free allowlisted
search path so the demo can fetch current public context without a paid search vendor:

- **Free default (no key):** Microsoft Learn search API, MDN search API, Wikipedia API and Stack
  Exchange API, merged behind one `SearchProvider`.
- **Optional Brave:** if `BRAVE_API_KEY` (or `ROLEWARD_SEARCH_API_KEY`) is present and the owner
  accepts Brave's free-tier terms, `ROLEWARD_SEARCH_PROVIDER=brave` uses Brave Web Search for broader
  discovery. Without a key the free composite is the default; Brave is never required.
- **Extraction:** `httpx` + the already-approved HTTP safety gate, with `beautifulsoup4` for
  main-content HTML extraction. No headless browser, no script execution, no paid scraping package.

The $30 cap remains the LLM budget. Search is request-budgeted (queries, sources, bytes, time) and
free-tier limited; a 429 or exhausted quota becomes an honest `limited` pack, not a paid fallback. See
§7.6 for the provider, rights and safety details.

`S6-01`/`S6-02` are included because the I4 exit demo needs a readiness view and an exported note.
`S6-03` is included for the local journey **and account** deletion path: delete the owner's journeys,
credentials, sessions and derived data, write a hashed receipt, and verify no retrieval remains.
Deployed file/index cleanup, provider-side purge and backup expiry remain open under their original
IDs and are recorded as limitations.

**Effort reality.** The selected P0 rows total 446 human base hours (164 engine, 82 research, 200
web). The authorized live work adds about 28 hours (I5-02/E0's 20-hour gateway and baseline harness
plus an estimated 8-hour prompt-optimization harness), for a 474-hour exit baseline and 569 with the
standard 20% reserve. P1 adds about 56 human hours and is included as wave 6 after the CP13
checkpoint, not folded into the exit baseline. The free search adapters are a narrowed L1-01/L1-02
demo slice; the full registry, provider and rights review remain under those IDs. The run's 68
estimated cards total about 68
agent-hours including live search, P1 and breadth work, which is not a claim that 474 human hours complete by assertion: the cards reuse I0/I1 foundations, use
fixture-sized slices and leave breadth for the continuous continuation. The ledger records actual
agent wall-clock separately from the human baseline, as I1 did.

## 3. Entry conditions and the I1 dependency

| Condition | Why it is required | If it is not met |
|---|---|---|
| **I1 CP10 passed by the owner** | The owner is finishing the I1 sign-off before I2; the combined milestone must start from a closed ledger and a green integration head | No I2 dispatch. The orchestrator waits for the owner's CP10 record; it does not carry I1 cards into I2 |
| I1.39 and I1.40 merged | I2 consumes persisted requirements/claims and the validated gap analysis; there is no second analyser | CP10 is not passable; finish those cards before I2 |
| Backend suite, ruff, mypy, Pyright, schema/OpenAPI/migration/fixture gates green | A red baseline makes every lane's evidence ambiguous | Fix forward before any lane dispatch |
| Four idle lanes fast-forwarded to the integration head | Lane bases lag in this repository and have repeatedly produced stale expectations | Merge the integration head into each idle lane; never reset a lane with uncommitted work |
| `DEPLOY_API_KEY` is present in the process environment; the endpoint is `https://api-cdn.deploy.com/api/v1`; the model is `zai-org/glm-5.3-flash` | The owner authorized live use with a $30 cap; the adapter must never fall back to a guessed endpoint or a committed key | Live cards wait; offline cards continue. Do not store the key in a file or print it |
| No real personal data anywhere | ADR-007's D-3…D-7 remain open | Synthetic fixtures only; stop if a real CV or job text appears |
| Egress to the free search hosts is allowed: `learn.microsoft.com`, `developer.mozilla.org`, `en.wikipedia.org`, `api.stackexchange.com` (and `api.search.brave.com` only if the optional Brave key is set) | The demo fetches current public context; the free path needs no key | Use the fixture path and report `limited`; do not substitute a paid vendor or invent a source |

**Documentation defect to close in Phase 0.** The F-15/F-16 rows in `docs/backlog-status.md` still
contain merge fragments (“orth a decision…”, “y flag…”). Repair those two rows while adding the
I2–I4 ledger; do not rewrite the I1 evidence or its commit history. The active task list has already
replaced the stale I1 checklist.

**Carried I1 findings that this milestone must not silently forget.** Candidate analysis still has no
HTTP read path; `GapAnalysis` has no `evidence_refs`; gap span exactness is delegated to the caller; a
complete-but-unrendered run reports `resumable: false`; three seed provenance items still need an
openable source; the I1.11 responsibility bullet is `uncertain` against the gold `essential`. None
blocks the vertical slice. Each is either fixed by a named card here or listed in the CP13 residuals
with its owning ID; none is closed by assertion.

## 4. Exit criteria

Run from a clean checkout of the combined milestone with the pinned toolchain, installed lockfile
dependencies, Chromium and an available Pyright CLI. The default suite, the golden journey and every
regression run offline with fixture mode and synthetic data. The live criterion is explicitly opt-in,
uses the existing Deploy credential and stops at the $30 ledger cap. Commands run from `backend/` or
`frontend/` as noted. Pass is recorded only after integration verification.

| # | Criterion | Per-run evidence | Offline command |
|---|---|---|---|
| 1 | A plan is feasible and honest | Every week and total within effective minutes; uncovered essential objectives listed with reasons; an oversized dependency chain yields a smaller coherent plan or explicit infeasibility; stale approval denied and the active plan unchanged | `uv run pytest tests/invariants/test_i2_schedule.py tests/invariants/test_i2_plan_approval.py -q` |
| 2 | Generation is bounded and recoverable | Malformed or timed-out planner output leaves inputs intact, a draft may be shown but never activated, and a retry resumes from a safe checkpoint | `uv run pytest tests/invariants/test_i2_plan_generation.py tests/invariants/test_i2_plan_proposal.py -q` |
| 3 | Packs and retrieval are scoped and honest | Adequate pack does no research; a missing facet yields `limited`/`blocked` with reasons; selected-only never expands; versions and exclusions hold; two actors cannot retrieve each other's passages | `uv run pytest tests/invariants/test_i3_pack_lifecycle.py tests/invariants/test_i3_retrieval.py tests/invariants/test_i3_notebook_selection.py -q` |
| 4 | Lessons freeze before attempts | A lesson and its rubric exist before submission; the attempt pins lesson, pack, objective and rubric versions; a later refresh cannot change a prior judgement | `uv run pytest tests/invariants/test_i3_lesson.py tests/invariants/test_i3_session.py -q` |
| 5 | Tutor citations are inspectable or refused | Every committed citation resolves to an authorised retrieved span at the exact version; a fabricated or irrelevant citation is repaired once, then qualified or omitted; restart resumes the conversation and draft | `uv run pytest tests/invariants/test_i3_tutor.py tests/invariants/test_i3_citations.py -q` |
| 6 | Assessment cannot invent evidence | Exactly one result per rubric criterion; fabricated excerpts, unknown criteria, wrong rubric versions and model-supplied overall grades are rejected; pasted code is static review only | `uv run pytest tests/invariants/test_i4_assessment.py tests/invariants/test_i4_attempts.py -q` |
| 7 | Evidence and progress stay truthful | Completion never demonstrates; assisted success is practice; an independent unassisted attempt can support scoped demonstration; a material conflict becomes `needs_review`; replay and rebuild produce the same projection at the same watermark; disputes preserve the original | `uv run pytest tests/invariants/test_i4_evidence.py tests/invariants/test_i4_disputes.py -q` |
| 8 | Readiness and export are reproducible | Coverage is `adequate`/`partial`/`missing` per actual requirement with evidence links and no hiring probability; `obsidian.md` has the eight sections, appendices, manifest and master prompt, with no private bytes or secrets | `uv run pytest tests/invariants/test_i4_readiness.py tests/invariants/test_i4_export.py -q` |
| 9 | Deletion and isolation hold | A deleted journey leaves no retrieval, notebook, lesson, attempt, evidence or export rows; the shared catalog is unchanged; a second actor is denied identically to a missing journey at every new boundary | `uv run pytest tests/invariants/test_i4_deletion.py tests/invariants/test_i2_i4_isolation.py tests/security -q` |
| 10 | The golden journey runs end to end | `backend-01` runs job + candidate → reviewed gap → plan → pack → lesson → tutor → attempt → evaluation → evidence → readiness → export → restart → deletion with identical results at the same watermark | `uv run pytest tests/invariants/test_i2_i4_golden.py -q && uv run python -m roleward.dev check-fixtures` |
| 11 | Contracts and transport are reproducible | Empty and upgraded SQLite match metadata; schema export, OpenAPI and the generated TypeScript client match; v1 schemas stay byte-identical | `uv run pytest tests/persistence/test_migrations.py -q && uv run python -m roleward.dev check-migrations && uv run python -m roleward.dev export-schemas --check && uv run python -m roleward.dev export-openapi --check`, then `npm run gen:api && git diff --exit-code -- src/api/generated.d.ts` |
| 12 | The web loop is usable and accessible | Plan, notebook/tutor, assessment, progress and readiness work by keyboard; axe reports zero violations at every impact; streaming announces only the final validated answer | `npm run test:e2e -- tests/e2e/i2-i4-journey.spec.ts && npm run build` |
| 13 | The live path is bounded and honest | Deploy/GLM 5.3 Flash answers one smoke and the prompt-optimization run; capability probe records JSON/usage support; every call records tokens and micro-USD cost; the shared cap refuses the next call at $30; no key or prompt content appears in logs, errors or export | `uv run pytest -m live tests/live/test_deploy_gateway.py -q` then `uv run python -m roleward.dev optimize-prompts --budget-usd 30 --report docs/evidence/i2/cp13/prompt-optimization.json` |
| 14 | Account deletion is complete locally | Deleting an account removes its journeys, credentials, sessions, records, events, runs, idempotency keys, notebooks, lessons, passages, projections, receipts and exports; no retrieval or export remains; the shared catalog and public sources are unchanged; deployed purge and backup expiry are recorded limitations | `uv run pytest tests/invariants/test_i4_account_deletion.py tests/security -q` |
| 15 | Live search supplies relevant, rights-safe context | A missing facet triggers the free allowlisted search (Learn/MDN/Wikipedia/Stack Exchange); Brave is optional; fetched pages pass the URL safety gate; extracted passages are exact and citation-only; a 429/parse/rights failure becomes `limited`, not a fabricated source; no private query leaves the app | `uv run pytest tests/invariants/test_i3_live_search.py tests/adapters/test_search_providers.py tests/adapters/test_html_extractor.py -q` and one bounded live smoke with a recorded source manifest |
| 16 | AI query planning is public-safe and bounded | The planner proposes facets, queries, rationale, domain hints and source types from public inputs; the runtime rejects URLs/private data, caps and dedupes, allows one repair and at most one follow-up round; the query plan is recorded and visible; the model never fetches a page | `uv run pytest tests/invariants/test_i3_query_planner.py -q` |

## 5. Architecture and boundaries

| Layer | Responsibility and constraints |
|---|---|
| `engine/contracts` | New planning, rubric, lesson, session, attempt, evaluation, observation, projection, readiness, export and deletion models. Pydantic v2, strict, no `Any` at a boundary. No HTTP or storage imports. |
| `engine/runtime` | Pure determinism: scheduler placement, plan validation, rubric validation, citation structure, assessment aggregate, evidence projection, next action, readiness, export rendering. The model never writes state or mints IDs. |
| `engine/ports` and adapters | Reuse the store, scripted gateway, source/PDF and topic-research ports. Add a scoped passage index port and a derived-index adapter, plus a live OpenAI-compatible adapter behind the existing `ModelGateway` port (`adapters/llm/live.py`) using the already-pinned `httpx` (moved from the dev group to runtime) and the Deploy endpoint/model. Search adapters are the free allowlisted providers and the optional Brave adapter; no paid search vendor. |
| Application composition | One operation registry entry per new operation, handlers validate results before commit, and the commit boundary stays the existing `BEGIN IMMEDIATE` helper. Plan generation, research, tutor and live-model calls run outside write transactions; the spend ledger records actual usage after each call. |
| `api/routes` | New **subsystem-named** modules (`plans`, `notebook`, `sessions`, `assessment`, `readiness`, `export`, `deletion`), not `i2_` milestone prefixes. Routes stay unmounted until the wave's single mount card so parallel lanes never edit `app.py` or `openapi.json`. |
| SQLite | One additive revision `0005` for plan documents, lessons, notebooks, passages/FTS, projections, deletion receipts, the spend ledger, operation leases and journey plan pointers. Everything else reuses `records`, `events`, `operation_runs` and `idempotency_keys`. |
| Web | Existing shell, query client, generated client, safe Markdown and citation components. New feature folders only; no design-system rewrite, no new runtime dependency. Streaming is SSE with a polling fallback and a final validated commit. |

**Boundary rule.** The engine remains free of FastAPI, Starlette, SQLite, HTTP clients and frontend
imports; the CI AST boundary test stays in force. The application owns scope resolution and commits.
The model never receives a write tool and never sees another owner's content.

## 6. Decisions

### 6.1 Binding decisions carried over

D-01…D-10, ADR-001…ADR-008 as qualified in the I1 plan and decision log. In particular: hybrid
canonical slugs and UUIDv7 instances (D-04), one typed error model (D-06), scripted gateway with one
bounded repair (ADR-005), safe rendering with no raw HTML (ADR-006), approved retention values but no
real data (ADR-007), and model-proposed mapping with application validation (ADR-008). X-01 (the
duplicate US-19/US-20 numbering between Epic D and the deferred P2 list) stays open: this plan uses
Epic D's US-19/US-20 for source and citation work and does not renumber the deferred stories.

### 6.2 New decisions for this milestone

| ID | Decision | Recommendation and consequence |
|---|---|---|
| D-11 | **Runtime-owned scheduling.** The planner proposes objectives and activity candidates with minutes, deliverables, prerequisites and rubric criteria; the runtime topologically orders and greedily packs them into the learner's effective weekly minutes. The model never returns week assignments. | Recommended. It makes T11/T12/T13 properties of pure code, keeps the eight-section document derivable, and prevents a model from silently overbooking. `validate_schedule` stays the second gate. |
| D-12 | **Rubric frozen before the attempt.** The rubric is proposed with the activity, validated and frozen when the lesson is materialised. The assessor maps a response to criteria only; the runtime computes the aggregate. | Recommended. It satisfies PRD §5 rule 1 and Engine Spec §5.3 and prevents a model from grading the person or changing the rubric after seeing the answer. |
| D-13 | **Deterministic evidence projection.** Evidence is minted only from accepted evaluations or explicit exposure events. `demonstrated` requires all required objectives at the stated scope, independent and unassisted evidence; assisted success is `practising`; documented or reading-only exposure is `familiar`; material conflict is `needs_review`. Rebuild at a watermark, never average. | Recommended. It keeps PRD's fundamental invariant true and makes T19–T21 testable without a model. |
| D-14 | **Provisional streaming, validated final.** `tutor_turn` streams `text_delta` events over SSE and a polling fallback exists; only the final validated turn with its citation manifest is authoritative and persisted. A disconnect stores an interrupted draft, never a final answer. | Recommended. ADR-006 deferred the decision to S4-02; this is that decision. If the owner prefers less risk, the fallback is polling only; the contract stays the same. |
| D-15 | **Derived lexical retrieval.** SQLite FTS5 is a derived, scope-filtered index over authorised passages; it is rebuilt and verified from authoritative source records and deleted with its sources. Packs freeze exact snapshot versions; selected-only is enforced before search and again before context construction. | Recommended. FTS5 is available in the pinned interpreter (verified: SQLite 3.50.4, FTS5 builds successfully), needs no new dependency, and keeps the graph/vector experiments out of the baseline. |
| D-16 | **No new identifier prefix.** Lessons are versioned projections keyed by `(activity_id, version)`; notebooks are keyed by journey and plan version; skill/readiness/export views are derived. The frozen `InstanceId` grammar and its v1 schema stay byte-identical. | Recommended. It avoids a contract-version event that would otherwise block every lane. Only additive record-type registrations are needed. |
| D-17 | **One export projection.** The web roadmap and `obsidian.md` render from the same deterministic `PlanDocument`; curriculum prose is adapted in our own words with provenance, books are metadata-only with verification status, and the master prompt embeds the actual syllabus and source manifest without employer identity or personal data. | Recommended. It satisfies US-16/LK-11 without importing the reference skill as runtime content or copying book text. |
| D-18 | **Journey-scoped hard deletion.** Delete journey-owned records, events, runs, idempotency keys, notebooks, lessons, passages, projections and exports in one transaction; write a hashed receipt; leave the shared catalog and public sources unchanged; record provider/backup purge as an open limitation. | Recommended. It is reversible in the only sense that matters (synthetic data), satisfies T27 for the local demo, and does not pretend to close S6-03. |
| D-19 | **Deploy live provider, GLM 5.3 Flash.** The live adapter is an OpenAI-compatible Chat Completions client behind the existing `ModelGateway` port. Endpoint `https://api-cdn.deploy.com/api/v1` (or the account's assigned Deploy region), model `zai-org/glm-5.3-flash`, key read from `DEPLOY_API_KEY` into `ROLEWARD_LLM_API_KEY` at process start, never written to a file. Published prices: input $0.05/M, output $0.17/M, cached input $0.01/M; context 1,000,000; output limit 16,384; Deploy's Pi compatibility notes say no developer role, no reasoning-effort field and `max_tokens`, so the adapter probes and uses those rather than assuming them. | Recommended. It uses the owner's existing credential and the cheapest published model, keeps the interface interchangeable, and adds no new package: `httpx` 0.28.1 is already pinned and moves from the dev group to runtime. The key is never logged, rendered, exported or committed. |
| D-20 | **Hard $30 live budget.** A persisted `spend_ledger` stores integer micro-USD per call with reported or estimated usage; the gateway reserves a conservative per-call estimate before a live call and refuses with `BUDGET_EXCEEDED` when the remaining budget cannot cover it. The $30 cap is shared by smoke, prompt optimization and any live regression; a suggested split is $2 smoke, $24 optimization and $4 reserve, all tracked in the same ledger. Offline work is unaffected. | Recommended. Deploy's session total is not a hard limit, so the application must enforce its own. Unknown usage is recorded as unknown/estimated, never zero; the ledger stops live work before the cap rather than after it. |
| D-21 | **Prompt optimization is measured, versioned and bounded.** A small labelled evaluation set scores each prompt variant deterministically (schema validity, span/ref exactness, schedule feasibility, citation support, criterion coverage) and records cost per variant. Only a variant that improves the pass rate at acceptable cost becomes a new prompt version with a manifest entry and evidence; v1 assets stay readable. No model-as-judge loop in the $30 budget. | Recommended. It keeps optimization honest and cheap, preserves reproducibility, and prevents a live run from silently changing the prompts the offline suite pins. |
| D-22 | **Local account deletion.** The account-deletion path removes every owner-scoped journey and all derived data, credentials, sessions and receipts, writes a hashed receipt, and proves no retrieval or export remains. Deployed file/index cleanup, provider-side purge and backup expiry remain open under S6-03. | Recommended. The owner asked for deletion to be implemented fully; this is the complete local path without claiming a deployed purge the build cannot perform. |
| D-23 | **Free live search, optional Brave.** A provider-neutral `SearchProvider` defaults to a free composite (Microsoft Learn, MDN, Wikipedia, Stack Exchange) with no key; Brave Web Search is optional when a key is supplied. `beautifulsoup4` 4.15.0 is added as the runtime HTML extractor; `httpx` 0.28.1 remains the transport. | Recommended. It gives the demo current, relevant public context for free, keeps search independent of the LLM, and avoids a paid vendor or a headless browser. The free APIs are rate-limited and can change; every failure degrades to `limited`, never a fabricated source. |
| D-24 | **Search is request-budgeted and rights-first.** At most 9 queries/run, 10 results/query, 5 fetched sources/topic, 2 MiB/source, 30 s/fetch, one transient retry, and a URL-hash cache. Official docs are primary; Wikipedia/Stack Exchange secondary; excerpts are citation-only with attribution and licence stored. | Recommended. It keeps the free tier usable, respects site terms and avoids full-text redistribution, and makes rate-limit or rights failures visible instead of silently substituting content. |
| D-25 | **AI proposes queries; runtime approves them.** A versioned `research-query/v1` planner proposes facets, query text, rationale, domain hint, source type and priority from public inputs. The runtime validates the public-safe field set, rejects URLs/private data, caps and dedupes, executes the search and permits at most one follow-up round. | Recommended. It gets the model's semantic help without giving it a browser, a credential or a scope, and makes query provenance reviewable. Invalid proposals get one repair, then `limited`; a query plan is never a licence to fetch arbitrary URLs. |

### 6.3 Owner decisions recorded on 2026-12-05

The owner answered the six planning questions. O-1 remains the only sequencing gate; O-6 removes the
time gate; the $30 live budget is the only spend gate.

| ID | Owner answer | Consequence in this plan |
|---|---|---|
| O-1 | **The owner finishes the I1 sign-off before I2 starts.** No delegation. | CP11 requires the owner's recorded CP10 pass. X.01 verifies it and reconciles the I1 ledger; there is no I2 dispatch, no carry-over lane and no provisional I1 closure. |
| O-2 | **Clarify P1; keep P0 in scope.** P1 is the backlog's *Should* rows (`S4-05`, `S5-05`, `S6-06`, `S2-06`, `I5-04`), not “phase 1” and not the P0 rows inside S3–S5. | All P0 rows remain in scope. P1 is **wave 6 of the same run**, not a permanent exclusion; plan revision stays owner-gated under US-10. |
| O-3 | **Live is authorized.** The Deploy credential and endpoint exist; use the cheapest published model, `zai-org/glm-5.3-flash` (GLM 5.3 Flash); run prompt optimization with a **$30 USD** API-cost cap. | Add I5-02/E0 live adapter, spend ledger, capability probe, live smoke and a measured prompt-optimization harness. The free search path is separate and needs no vendor key. The Deploy key is read from `DEPLOY_API_KEY`; it is never committed, logged or exported. |
| O-4 | **Implement deletion and rights fully.** | Local journey **and account** deletion with derived-data cleanup and a hashed receipt; own-words curriculum adaptation with provenance; metadata-only book appendix; no private bytes in the export. Deployed/provider purge remains a recorded limitation. |
| O-5 | **Implement streaming and evidence fully.** | SSE provisional + polling fallback, final validated commit, interrupted draft recovery; conservative all-required, independent, unassisted evidence rule; AI-reviewed label, no certification. |
| O-6 | **Keep going until done; no morning stop.** | Remove the time cutoff. Continue until all exit criteria pass, every ready card is merged or parked, or a hard blocker is recorded. The $30 live budget is a hard stop for live work only; offline work continues. |

### 6.4 Already unblocked — investigated in this session

- **No new package.** FTS5 is built into the pinned interpreter; export, scheduling, assessment
  aggregation and evidence projection are pure Python and standard library. `httpx` 0.28.1 is already
  pinned for tests and moves to the runtime group for the live adapter; that is a dependency-group
  move, not a new package or version.
- **The Deploy provider is configured and priced.** The owner's `DEPLOY_API_KEY` is present in the
  environment; the documented endpoints are `https://api-cdn.deploy.com/api/v1` (default), the
  assigned region's `api-*.deploy.com/api/v1`, or `https://api.deploy.com/api/v1`; the cheapest model is
  `zai-org/glm-5.3-flash` at $0.05 input / $0.17 output / $0.01 cached input per million tokens, with a
  1,000,000 context window and a 16,384 output limit. The Pi extension's compatibility notes say no
  developer role, no reasoning-effort field and `max_tokens`; the adapter probes rather than assumes.
- **No new identifier grammar.** The existing prefixes cover plans, activities, rubrics, packs,
  sessions, attempts, evaluations, evidence, observations and notes. Lessons, notebooks and
  projections are keyed by existing identifiers, so no v2 `InstanceId` schema is needed.
- **One migration, not four.** Plan versions, rubrics, packs, sessions, attempts, evaluations,
  observations and evidence fit the existing `records` table after additive record-type registration.
  Only plan documents, lessons, notebooks, passages/FTS, projections, deletion receipts, the spend
  ledger, operation leases and journey plan pointers need tables.
- **The scheduler validator already exists.** `validate_schedule()` already enforces week coverage,
  dependency order, omissions and capacity; the new work is the deterministic placement function that
  produces a valid plan from candidates.
- **The notebook and evidence contracts already exist.** `LessonSourcePack`, coverage, citations,
  `LearningNotebook`, `Evidence` and its transition table were built in I0/I1; this milestone adds the
  operations and projections around them.
- **Auth, CSRF, sessions, PDF preview, source snapshots, Markdown and citation rendering already
  exist.** No new security stack or rendering stack is needed.
- **The scripted gateway already exists.** The live adapter is new; the exact-key lookup, one-repair
  rule, unknown usage and redaction are done, and `LlmMode.LIVE` plus base URL/model/key/timeout/retry
  settings already exist in `api/settings.py`.

## 7. Contract and storage freeze

This section is the coordination artifact. It is frozen before lane dispatch so four workers can code
against the same shapes without editing the same schema files.

### 7.1 New public contract models

| Module | Models (key fields) |
|---|---|
| `engine/contracts/planning.py` | `PlanProposal` (objectives, activities, narratives, assumptions), `ProposedObjective` (key, target, action, depth, essential, criteria), `ProposedActivity` (key, title, type, objective_keys, minutes, deliverable, rationale, depends_on_keys, rubric), `Rubric` / `RubricCriterion` (id, statement, observable evidence, required, critical), `PlanDocument` (eight named sections + appendices), `PlanGenerationResult` |
| `engine/contracts/notebook.py` | `StudySession` (session id, activity, lesson version, status, last turn, draft), `TutorTurn` (role, text, citations, assistance), `TutorProposal` (answer text, claim citations), `Lesson` (activity, version, pack ref, objective version, rubric version, body, exercise, citations), `RetrievalManifest` (passages, ranking, omissions, budget), `NotebookSelectionRevision` |
| `engine/contracts/assessment.py` | `Attempt` (activity, lesson, rubric version, response, attempt number, assistance), `AssessorProposal`, `CriterionResult`, `Evaluation` (criterion results, aggregate, observations, evaluator provenance), `Observation`, `EvaluationReview`, `SkillProjection`, `ReadinessReport`, `ReadinessItem`, `NextAction` |
| `engine/contracts/export.py` | `JourneyExport` (markdown, sections, source manifest, warnings, content hash), `SourceManifestEntry`, `MasterPrompt` |
| `engine/contracts/live.py` | `SpendRecord` (tokens, micro-USD, reported/estimated/unknown), `BudgetState` (cap, spent, remaining), `PromptVariant`, `PromptOptimizationReport`, `LiveSmokeResult` |
| `engine/contracts/deletion.py` | `DeletionRequest`, `DeletionReceipt` (counts, hashes, timestamp) |

`PlanVersion`, `LearningObjective`, `Activity`, `LearningNotebook`, `LessonSourcePack`, `Citation`,
`Evidence` and `Journey` keep their existing shapes. The rubric is a separate record keyed by
`activity_id`, so `Activity` is not extended. New models are published under new schema names; no
existing v1 file changes and no v2 document is expected. If a card must change an existing published
model, it stops and returns to the orchestrator: that is a contract-version event with its own owner
decision, exactly as F-03 was.

### 7.2 Persistence

One additive revision, `0005_i2_i4_derived`, authored by one lane before fan-out:

| Object | Reason |
|---|---|
| `lessons` | Frozen lesson projection keyed by `(activity_id, version)`; body, exercise, rubric version, pack version, objective version, citation manifest, hash |
| `plan_documents` | Validated eight-section projection and appendices keyed by `(plan_id, version)`; narratives and hash. It is separate from `PlanVersion` so the frozen plan record is not extended |
| `notebooks` | One per journey, keyed by `journey_id`; plan id/version, selections, exclusions, active packs, version |
| `passages` + `passage_fts` | Derived passage chunks and the FTS5 index; scope columns, stable `span:` passage IDs, source/span offsets, locator, content hash; rebuildable and deletion-aware |
| `projections` | `(owner, journey, kind, key)` -> watermark, payload, hash, updated_at; skill state, readiness cache, next-action cache, export cache |
| `deletion_receipts` | Owner-scoped hashed receipt after a journey or account delete; no private payload |
| `spend_ledger` | Owner/journey/run, model, input/output/cached tokens, integer `cost_micro_usd`, `reported`/`estimated`/`unknown`, recorded_at; the hard-cap source |
| `operation_runs` additive columns | `lease_owner`, `lease_expires_at`, `attempt_count`, `result_hash` for the single-process durable runner |
| `journeys` additive columns | `active_plan_id`, `active_plan_version`, `profile_version`, `job_snapshot_id` (nullable) for scoped reads |

Tutor turns and exposure events are append-only `events`, not records: the session record holds the
last-turn pointer and draft, and the turn payload carries the manifest and citations. This reuses the
scope-filtered journal instead of adding a conversation table. `SourceEvaluation` and `CoverageReport`
ride in the pack payload; a research run is the existing operation run plus its checkpoints, not a
second record.

Additive `RecordType` members: `RUBRIC`, `PACK`, `SESSION`, `ATTEMPT`, `EVALUATION`, `OBSERVATION`,
`NOTE`. `PlanVersion`, `LearningObjective`, `Activity`, `Evidence` already have members. No new
identifier prefixes; no change to the frozen v1 schema bytes.

### 7.3 Operation catalogue

New facade operations, each with strict payload and result models and one registry entry:
`generate_plan`, `approve_plan`, `prepare_source_pack`, `select_notebook_sources`, `retrieve_passages`,
`materialise_lesson`, `start_session`, `tutor_turn`, `submit_attempt`, `assess_attempt`,
`review_evaluation`, `get_next_action`, `get_readiness`, `export_journey`, `delete_journey`,
`record_exposure`. `tutor_turn` has one validated final result; its SSE route consumes the same
service's provisional stream and commits only that result.

Error codes: the existing closed set already covers every refusal (`STALE_VERSION`,
`INVALID_MODEL_OUTPUT`, `UNKNOWN_REFERENCE`, `POLICY_REJECTED`, `BUDGET_EXCEEDED`,
`PROVIDER_UNAVAILABLE`, `ACCESS_DENIED`, `NOT_FOUND`, `INVALID_DOCUMENT`). **No `ErrorCode` v3 is
needed.** Telemetry gains a closed set of domain events with allowlisted keys and no content.

Live calls use the same `generate`/`stream` port; the composition selects the scripted or live adapter
by `ROLEWARD_LLM_MODE`. The principal's budget check happens before the call and the spend record after
it. `ROLEWARD_LIVE_BUDGET_USD` defaults to 10 and is server-side only; `live-smoke` and
`optimize-prompts` are developer commands, not learner operations.

### 7.4 Scripted assets and seed corpus

| Asset | Content |
|---|---|
| `planner/v1` | Proposal for `backend-01`: objectives for API reliability, idempotency, DI lifetimes and distributed coordination; activities with minutes, deliverables, prerequisites and rubrics; eight-section narratives |
| `lesson-materialiser/v1` | Two lessons (idempotency, DI lifetimes) with exercise, visible rubric and claim citations |
| `tutor/v1` | A supported answer with valid citations, a source-limited answer, a contradictory-source answer and a prompt-injection answer that stays data |
| `assessor/v1` | Proposals for the initial failed attempt, the assisted attempt and the independent retry; a fabricated-excerpt case and a wrong-rubric case |
| `citation-support/v1` | Supported, unsupported and contradictory verdicts for the citation fixtures |
| Seed corpus | Four objective packs (API reliability, idempotency, DI lifetimes, distributed systems), at least twelve passages, eight questions covering adequate / missing / conflicting / version-sensitive cases |
| Research query | `research-query/v1` proposes facets, query text, rationale, domain hint, source type and priority from public inputs; the runtime approves and records it |
| Live evaluation | A bounded labelled set of planner/lesson/tutor/assessor cases with deterministic scorers, a variant manifest and a cost report; the $30 ledger is shared by smoke and optimization. A promoted prompt version either gains exact-key scripted responses for the offline suite or is recorded as live-only with the reason |

The full LKRES §10 corpus (12 packs, 24 questions, three domains) is a milestone exit deliverable and
a stretch card, not a core prerequisite. The run records the reduced seed as a limitation. The
owner, or a named technical reviewer, accepts the seed passages, rubric criteria and support labels
at CP13; synthetic content is labelled as such and is never described as gold until reviewed.

### 7.5 Serialization points

Only the mount card for a wave edits `api/app.py`, `api/routes/__init__.py`, `openapi.json`,
`frontend/src/api/generated.d.ts` or `frontend/src/app/routes.tsx`. Only the contract card edits
`engine/contracts/schema_manifest.py` and the v2 schema inventory. Only one lane authors migrations.
Workers create unmounted routers and focused tests; they do not regenerate transport artifacts.

### 7.6 Live internet search — free allowlisted providers, optional Brave

**What exists now.** The I1 `TopicAcquisition` port defines the public-safe query shape, the
3-topics / 3-queries / 5-sources budgets, pinned passages with exact offsets, access and reuse states,
and the typed failure cases. `FixtureTopicAcquisition` answers from the frozen seed corpus;
`prepare_source_pack` adds coverage, selection and FTS5 retrieval; private text/PDF uploads cover the
learner's own material.

**What the demo adds.** One provider-neutral `SearchProvider` and `ContentExtractor` pair behind the
existing port, with a free composite default and Brave as an optional broad-web provider:

1. `check_source_coverage` names the missing facets from the prepared pack and eligible library.
2. `check_source_coverage` names the missing facets. `plan_research_queries` combines deterministic
   facet extraction with a **model-assisted query planner**: the model sees the objective, rubric
   criteria, missing facet labels, target technology/version, eligible domains and remaining budget,
   and returns typed proposals — query text, facet, rationale, domain hint, expected source type and
   priority. The runtime rejects or redacts private fields, caps and dedupes, and is the only caller of
   `SearchProvider`; the model never receives a URL to fetch. Query text never contains CV text, the
   employer name, private notes or a submitted answer (LK-06).
3. `SearchProvider.search` fans out to the configured providers:
   - **free (default, no key):** Microsoft Learn search (`learn.microsoft.com/api/search`), MDN
     (`developer.mozilla.org/api/v1/search`), Wikipedia (`en.wikipedia.org/w/api.php`) and Stack
     Exchange (`api.stackexchange.com/2.3/search/advanced`), merged and deduplicated;
   - **brave (optional):** Brave Web Search (`api.search.brave.com/res/v1/web/search`) when
     `BRAVE_API_KEY` or `ROLEWARD_SEARCH_API_KEY` is set and the owner accepts the free-tier terms.
   A search snippet is discovery only, never a citation. Each result records provider, query, rank,
   title, canonical URL and a source-authority hint.
4. The extractor fetches only approved HTTPS resources through the URL safety gate: scheme allowlist,
   DNS/IP check against loopback/private/link-local/metadata, redirect revalidation, byte/time caps,
   content-type allowlist, no cookies, auth headers or script execution. `beautifulsoup4` extracts
   main content with per-host selectors (Learn `main`, MDN `main/article`, Wikipedia
   `#mw-content-text`, Stack Overflow `.js-post-body`); no headless browser and no JavaScript.
5. `evaluate_source` records authority, relevance, applicable version, access state and permitted
   reuse. Official documentation is primary; Wikipedia and Stack Exchange are secondary. `METADATA_ONLY`
   or unreadable sources keep metadata and no excerpt (LK-03). Rights stay citation-only; full text is
   never redistributed, and attribution/licence is stored with the snapshot.
6. `index_source` writes exact passages and FTS5 rows only for permitted content; coverage is
   recomputed; the pack becomes `ready`, `limited` or `blocked` with reasons and unresolved facets.
7. The research run records provider, queries, results, dedupe, fetch outcomes, usage and errors.
   The model never searches and never sees a provider key.

**AI suggests, runtime decides.** The model is useful for naming what to look for: the missing
concept, synonyms, the source type (official docs, standard, Q&A, overview), a domain hint and a
version or recency constraint. It is not allowed to fetch a page, choose an arbitrary URL, see the CV
or private notes, change scope or exceed the query budget. After the first search and extraction, the
runtime may run **one** follow-up query round, using only the recomputed coverage report and public
result titles; if coverage is still missing it returns `limited` with the uncovered facets. The query
plan, approvals, results and reasons are recorded and shown to the learner, so “what the system looked
for” is inspectable. In selected-only mode the plan is shown and awaits the learner's research action
instead of expanding silently.

**Hard rules.** Search is independent of the LLM provider; a Chat Completions endpoint is not a
search engine. Selected-only mode never expands silently. No private data in a query. No unsafe
redirect, access bypass or unlicensed full-text reuse. A search or extraction failure preserves the
existing pack, conversation and attempts and returns limited/needs-input, never an invented source.
Search has its own request budget: at most 9 queries per run (3 topics × 3 queries), 5 fetched sources
per topic, 10 results per query, 2 MiB per source, 30 seconds per fetch, one retry only for a transient
5xx, and a cache keyed by URL hash. Free-tier 429/quota exhaustion is a `limited` pack, not a paid
fallback. Brave is optional and never required for the demo.

**Provisioning.** The free composite needs no key. Brave needs a key in the environment; it is never
committed, echoed or logged. `ROLEWARD_SEARCH_MODE=fixture|live`, `ROLEWARD_SEARCH_PROVIDER=free|brave`,
`ROLEWARD_SEARCH_API_KEY`, `ROLEWARD_SEARCH_TIMEOUT_SECONDS` and the request caps are server-side
settings. The default suite and CI stay fixture-only; live search tests are opt-in.

**Acceptance.** LK-02/03/06/07/10/13/14, the offline extraction/search suites with mocked HTTP and
one bounded live smoke that records provider, queries, source snapshots, rights and cost/usage. The
demo must show at least one source fetched from the live free path with an exact citation; otherwise
the limited-mode path is demonstrated and reported honestly.

## 8. Waves, lanes and checkpoints

| Wave | Content | Lane(s) | Gate |
|---|---|---|---|
| 0 | Preflight, I1 CP10 verification, contracts, migration, operation catalogue, scripted assets, seed corpus, ADRs, durable runner, live adapter and spend ledger | A (serial foundation), B/C/D (assets/docs/runner/live) | Internal: baseline green, contracts export, migration round-trip, assets hash clean, live probe within budget |
| 1 | Planning vertical (A), packs/index/selection/retrieval (B), lesson/session/citations/tutor (C), attempts/assessment/evidence/readiness (D) | A, B, C, D | Internal: focused suites per lane, full backend gate at wave close |
| 1b | Free search providers, safe HTML extractor, query planner and pack wiring (`SEARCH.01`–`SEARCH.04`) | B/C | Internal: mocked provider/extractor suites; one bounded live smoke; no key required |
| 2 | Unmounted routes for plans, notebook, sessions, assessment, readiness, export, deletion; export/deletion services; account deletion; budgets/errors; one mount card | A, B, C, D | Internal: OpenAPI/types drift clean, route auth/CSRF, focused API suites |
| 3 | Plan page, sources panel with private upload, notebook/tutor page, assessment page, progress dashboard, readiness page, export page, shell/navigation | A, B, C, D | Internal: typecheck, lint, component tests, axe 0 on every new route |
| 4 | Golden backend journey, two-actor isolation, browser journey, full regression, docs/ledger | A, B, C, D + orchestrator | Internal: full regression and evidence pack |
| 5 | Live smoke, prompt optimization, live golden path, versioned prompt updates; CP13 checkpoint | A/B, live lane | $30 ledger cap; no secret leak; CP13 pack |
| 6 | **P1 continuation (included):** plan revision, extra tutor modes, targeted diagnostic, revision-diff/polish | A, B, C, D | Internal: P1 acceptance; no change to the P0 exit evidence |

**Core target (must):** waves 0–2 complete and **G.01/G.02 pulled forward immediately after X.10**:
a running local app whose golden journey reaches export, journey deletion and account deletion with
every hard invariant green, including at least one live free-search source with an exact citation. **Web target (should):** W.01, W.04 and W.09, so the plan and
notebook/tutor paths are usable in a browser. **Search target (must for the demo):** SEARCH.01–SEARCH.04 (free providers, safe extractor, query planner, pack
wiring) with at least one live source and exact citation. **Live model target (must):** LIVE.01/
LIVE.02 (adapter, capability probe, spend ledger) and one bounded live smoke; LIVE.03/LIVE.04 (prompt
optimization) run after the offline gates. **P1 (included):** wave 6 starts after the CP13 checkpoint: plan revision,
extra tutor modes, targeted diagnostic, revision-diff/polish. **Breadth:** the remaining wave 3 pages
(W.05–W.08, W.10), G.03–G.06, `gameplay-01`, the full LKRES corpus and responsive polish. **Never:**
live search, deployed QA, graph/vector experiments, real personal data.

The run does not stop for a morning boundary. It continues until the CP13 evidence is assembled and
every ready card is merged or parked, or a hard blocker is recorded. The owner's CP13 review is
recorded when they are available; while it is pending, P1 work continues unless the owner stops the
run. The $30 live budget is the only spend stop; offline
work continues after it is exhausted. The full list is 69 estimated cards and about 69 agent-hours;
the core target is about 41, live search, query planning and the live model add about 9, P1 about 5 and breadth
about 4.5. Four lanes and
pre-landed X.03–X.05 keep the critical path short, but the plan does not promise a finish time.

## 9. Continuous execution protocol

1. **Preflight.** Confirm branch, clean tree, lane heads and Orca run; run the backend and
   frontend gate once; record counts. Merge the integration head into every idle lane and verify an
   empty diff. The four current worktrees are `comber`, `oystercatcher`, `skate` and `terrapin`; reuse
   them or create four fresh ones, never more than four workers.
2. **CP11.** Record the owner's CP10 pass and the O-1…O-6 answers in `docs/backlog-status.md` and the
   decision index. Freeze this plan's §7 contract and storage decisions. No semantic change after this
   point without an orchestrator record.
3. **Foundation wave.** Contracts → migration → operation catalogue → assets/corpus → ADRs → runner →
   live adapter/ledger. Merge in dependency order; run `export-schemas`, `check-migrations`,
   `check-fixtures` and the focused contract/persistence suites. If the owner wants the web target
   early, land X.03–X.05 **before** the clock starts; they are the only serial path.
4. **Fan out.** Dispatch one card per lane at a time in wave order. Create all ready tasks in one shell
   operation and end the turn; never poll. On wake, check mail, verify the report, diff paths and
   acceptance in the integration tree, then merge with `--no-ff`.
5. **Merge discipline.** Re-run the card's focused command and the affected gate. Re-run the full
   backend gate at every wave close. Mechanical conflicts only; a semantic conflict parks the card and
   records a finding. Never reset a lane with uncommitted work.
6. **Failure policy.** A card that fails twice is parked with its failing command and finding; the
   lane takes the next ready card. A red gate is fixed forward by the lane that broke it. Tests are
   never weakened, skipped or deleted to reach green; a changed boundary may update only the direct
   assertions of the old boundary, as the owner approved for I1.
7. **Live sequence.** Live work starts only after the offline adapter and budget tests are green and
   X.10 has mounted the routes. Search providers and the extractor land in wave 1b; wire the live
   search path and run its bounded smoke with the pack demo before the live model optimization. Then
   run LIVE.01/LIVE.02 (probe and one smoke) and LIVE.03/LIVE.04 (prompt optimization). Check the
   $30 ledger before every model call and the search request caps before every query; when a cap is
   reached, stop that live path, record the balance and continue offline/P1 work. Never retry a live
   call that may have incurred cost without a fresh budget check. The free search path needs no key;
   Brave is used only if its optional key is present.
8. **Stop conditions — no morning cutoff.** The run continues until every exit criterion passes and
   the CP13 pack is assembled, every ready card is merged or parked, or a hard blocker needs the
   owner. The owner's CP13 review is recorded when available; a pending review does not idle the run.
   There is no time-based stop. A parked card is not a finished milestone; the orchestrator keeps
   taking the next ready card. After CP13 the run starts wave 6 (P1) immediately; CP13 is not a stop.
   The $30 live budget stops live calls only.
9. **Continuous handoff.** Keep `tasks/handoff-i2-i4.md`, the ledger and the decision index current at
   every wave close. When CP13 is reached, produce `docs/evidence/i2/cp13/README.md`, the demo script,
   the live cost/quality report and the residual findings. After CP13, start wave 6 (P1) immediately;
   continue unless the owner has stopped the run.

## 10. Verification receipts

Backend, from `backend/` (set `ROLEWARD_DB_PATH` to a fresh temporary file before the migration and
`verify` steps; the suite uses its own temporary databases):

```bash
uv sync --frozen
uv run ruff check .
uv run ruff format --check .
uv run mypy roleward
uv run pytest -q
uv run pytest tests/invariants/test_i2_i4_golden.py tests/invariants/test_i2_i4_isolation.py -q
uv run python -m roleward.dev check-migrations
uv run python -m roleward.dev export-schemas --check
uv run python -m roleward.dev export-openapi --check
uv run python -m roleward.dev check-fixtures
uv run python -m roleward.dev verify
```

Frontend and browser, from `frontend/`:

```bash
npm ci
npx playwright install chromium
npm run gen:api
git diff --exit-code -- src/api/generated.d.ts
npm run typecheck
npm run lint
npm run test -- --run
npm run build
npm run test:e2e -- tests/e2e/i2-i4-journey.spec.ts
```

Then the backend bundle scan against the build, from `backend/`:
`uv run pytest tests/security/test_secret_handling.py -q`. Strict Pyright runs from the repository
root: `npx --no-install pyright`.

Live verification is explicit opt-in and is never part of CI or the default suite. The key is read
from the existing `DEPLOY_API_KEY`; it is never echoed, committed or copied into a report.

```bash
# from backend/, with the owner's existing Deploy credential
export ROLEWARD_LLM_MODE=live
export ROLEWARD_LLM_BASE_URL=https://api-cdn.deploy.com/api/v1
export ROLEWARD_LLM_MODEL=zai-org/glm-5.3-flash
export ROLEWARD_LLM_API_KEY="$DEPLOY_API_KEY"
export ROLEWARD_LIVE_BUDGET_USD=30
uv run pytest -m live tests/live/test_deploy_gateway.py -q
uv run python -m roleward.dev live-smoke --budget-usd 30
uv run python -m roleward.dev optimize-prompts --budget-usd 30 --report docs/evidence/i2/cp13/prompt-optimization.json
```

The live commands refuse to start without a base URL, model and key; they check the shared ledger
before each call and stop at $30. A 401/403 or an unexpected price is a finding, not a retry loop.

The owner walkthrough uses the migrated temporary database, fixture mode, loopback only: sign in,
review the analysed `backend-01` gap, generate and approve the plan, open the idempotency lesson,
inspect citations, submit the three attempts, inspect the evidence/projection change, read readiness,
download `obsidian.md`, restart, resume, delete the journey, then delete the account and confirm no
retrieval or export remains.

## 11. Traceability

| Backlog / test | Cards |
|---|---|
| I2-01 · T11–T13 · deterministic scheduling | I2.01, I2.02, I2.03 |
| I2-02 · T10, T14 · generation and approval, eight sections | I2.04, I2.05, I2.06, W.01 |
| L2-01 · LK-02/09/14 · pack lifecycle and coverage | I3.01, I3.03, I3.04, W.02 |
| I3-01 · T15, T22, T24 · retrieval and context | I3.02, I3.04, I3.06 |
| I3-02 · T15, T16 · lesson, session, tutor, citations | I3.05, I3.06, I3.07, I3.08, W.04 |
| L3-01/L3-02 · LK-01/04/05/07/08/10/14 | I3.01–I3.11, W.02, W.04, W.03 |
| I4-01 · T17–T19 · attempts, assistance, assessor | I4.01, I4.02, I4.08, W.05 |
| I4-02 · T19–T22 · evidence, observations, disputes, rebuild | I4.03, I4.04, I4.08, W.05, W.06 |
| I4-03 · T20, T26 · next action and readiness | I4.05, I4.08, W.06, W.07 |
| I4-04 · T26, T27 · export, master prompt, deletion | I4.06, I4.07, I4.08, W.08 |
| L4-01 · LK-09/11/12 · frozen refs, export, deletion | I4.06, I4.07, W.07, W.08 |
| S3-01…05 · plan schema, schedule, approval, jobs, coverage | I2.01–I2.06, X.09, X.11, W.01 |
| S4-01…04, S4-06, S4-07 · session, tutor, rubric, limits, sources, citations | I3.01–I3.11, W.02, W.04, W.09, W.10, W.03, X.11 |
| S5-01…04, S5-06 · assessment, attempts, dashboard, readiness, frozen refs | I4.01–I4.08, W.05, W.06, W.07 |
| S6-01/S6-02 · readiness and export delivery | I4.06, I4.08, W.07, W.08 |
| S6-03 · local journey and account deletion | I4.07, I4.09, W.11 |
| I5-02/E0 · live Deploy gateway, GLM 5.3 Flash, $30 budget, prompt optimization | LIVE.01–LIVE.04, X.04, X.05, X.08 |
| L1-01/L1-02/S2-07 · live search, query planning, rights, registry, coverage | SEARCH.01–SEARCH.04 (free default, Brave optional) |
| P1 continuation · S4-05, S5-05, S6-06, S2-06, I5-04 | P.04–P.07 after CP13 |
| US-01/17/18 · scoped resume, privacy, recovery | X.01, X.09, I3.03, I4.07, G.02 |
| T01/T21/T22/T29/T30 · idempotency, replay, isolation, stale, unknown usage | X.04, X.09, G.01, G.02 |

## 12. Risks and mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| The combined scope is far larger than one run | High | Vertical skeleton first; breadth and P1 continue in the same run; the park rule prevents half-merged work |
| Four lanes edit the same schema/OpenAPI/mount files | High | §7.5 serialization points; one migration author; one mount card per wave |
| Scripted fixtures do not cover the three new prompts | High | Assets are a foundation card, not a late task; exact-key lookup; author them against `backend-01` before services |
| Semantic citation support is model-judged | Medium | Structural checks are hard gates; support verdicts are typed, one repair, then qualify/omit; record the limitation |
| Evidence thresholds are uncalibrated | Medium | Conservative all-required, independent, unassisted rule; disputes and conflicts go to `needs_review`; no averaging |
| Streaming commits provisional text or duplicates a turn | High | Final validated commit only; interrupted draft; idempotent turn key; SSE/polling tests |
| Free search APIs change shape, rate-limit or are unavailable | High | One adapter per provider behind `SearchProvider`; mocked contract tests; 429/HTML-change becomes `limited`; Brave is optional; fixtures remain the offline default |
| Search HTML extraction varies by site or breaks | Medium | Per-host selectors with a generic fallback; exact-span tests; metadata-only when extraction is uncertain; no script execution |
| Search provider terms or rights are unclear | High | Allowlisted official docs and Q&A/wiki; citation-only excerpts with attribution; no full-text redistribution; owner reviews the provider terms |
| Live search provider, rights, SSRF or cost | High | One adapter behind `SearchProvider`, URL safety gate, public-only queries, separate cost cap, selected-only enforcement, fixture default |
| Live spend exceeds $30 or a call runs without usage | High | Integer micro-USD ledger, pre-call reserve, hard refusal, unknown usage never zero, live tests opt-in, no retry after a possibly billed call |
| Deploy changes the model, price, endpoint or compatibility | Medium | Capability probe records the result; config is server-side; a mismatch is a finding and a stop, never a silent fallback |
| Prompt optimization overfits the small labelled set | Medium | Deterministic scorers, hold back one case, keep v1 readable, record the variant and evidence, no model-as-judge loop |
| The Deploy key leaks into a log, error, export or commit | High | `SecretStr`, env-only provisioning, secret scanning, no key in reports, `.env` gitignored, redacted errors |
| Export leaks private bytes or overstates readiness | High | Deterministic projection; default omit raw answers; forbidden-phrase and secret scans; no hiring probability |
| Deletion misses derived data or leaves an account row | High | One transactional delete across records/tables/FTS/projections; post-delete retrieval and export assertions; account-deletion test; receipt |
| I1 is not actually closed | Medium | Strict CP10 gate; no I2 dispatch before the owner's record; no carry-over |
| A worker weakens a test to pass | High | Owner's boundary-change rule; diff review; no skipped/deleted tests; full gate at wave close |
| Long runs hide a failure or burn budget | Medium | Focused suites per card; full suite at wave close; live ledger; parked cards and findings visible in the handoff |
| Documentation drifts again | Medium | Docs card at every checkpoint; ledger rows checked only after integration; handoff refreshed |

## 13. Out of scope

- Arbitrary open-web scraping, headless browsers, paid search vendors and unlicensed full-text
  storage are out of scope. The **free allowlisted search** path (Learn/MDN/Wikipedia/Stack Exchange,
  optional Brave) is in scope for the demo; see §7.6 and `SEARCH.01`–`SEARCH.04`. The live **model**
  gateway (I5-02/E0) is in scope under the $30 cap; the E1/E2 graph and semantic experiments are not.
- Deployed QA, provider-side purge, backup expiry, beta operations and the grounding benchmark.
  Owned by S6-03 remainder, S6-04…S6-07 and L5-01.
- P1 rows (extra tutor modes, revision-diff UI, diagnostics/polish) are **included as wave 6** of
  the same run, starting after the CP13 checkpoint. They are not optional and not dropped.
- Graph, vector or temporal retrieval experiments. Owned by I5-01/03 and L5-02.
- Live spend beyond $30, model-as-judge optimization loops, or any live call in CI/default tests.
- Real CVs, job adverts, accounts or learner content. ADR-007's D-3…D-7 remain open.
- Any execution of learner code, shell, raw SQL or unrestricted URL fetch.

## 14. Recorded answers

| ID | Answer |
|---|---|
| O-1 | The owner finishes the I1 sign-off before I2 starts. CP11 is a strict gate; no delegation. |
| O-2 | P1 means the delivery backlog's *Should* rows (`S4-05`, `S5-05`, `S6-06`, `S2-06`, `I5-04`), not “phase 1” and not the P0 rows inside S3–S5. All P0 rows stay in scope; P1 is **included as wave 6** immediately after the CP13 checkpoint. |
| O-3 | Live is authorized. Use the existing Deploy credential, `https://api-cdn.deploy.com/api/v1`, `zai-org/glm-5.3-flash`, and a $30 USD API-cost cap shared by smoke and prompt optimization. |
| O-4 | Implement deletion and rights fully: local journey and account deletion, own-words curriculum, metadata-only books, no private bytes in export. |
| O-5 | Implement streaming and evidence fully: SSE provisional + polling, final validated commit, conservative evidence rule. |
| O-6 | Keep going until done. No morning cutoff; the $30 live budget is the only spend stop. |
| O-7 | **Live search is in the demo path, free first.** The free allowlisted composite (Learn/MDN/Wikipedia/Stack Exchange) needs no key; Brave is optional if you add `BRAVE_API_KEY` and accept its free-tier terms. Search is request-budgeted, not part of the $30 LLM cap. |

**P1 is included, not optional.** After the CP13 checkpoint the run starts wave 6 (plan revision,
extra tutor modes, targeted diagnostic, revision-diff/polish) without waiting for a new instruction.
The owner can still stop the run at any point.

## 15. Approval

- [x] Owner requires I1 CP10 before I2 (O-1).
- [x] Owner approved all P0 rows and the P1 continuation after CP13 (O-2).
- [x] Owner authorized the Deploy/GLM 5.3 Flash live path with a $30 cap (O-3).
- [x] Owner authorized full local journey/account deletion and export rights handling (O-4).
- [x] Owner authorized full streaming and evidence behaviour (O-5).
- [x] Owner requires a continuous run with no morning cutoff (O-6).
- [x] Owner confirmed P1 is included in the run after the CP13 checkpoint.
- [x] Owner wants live internet search for the demo; free allowlisted providers are the default and Brave is optional.
- [x] Orchestrator promotes this plan/task list after I1 CP10 and before dispatch.
- [ ] Owner records CP11 after the baseline receipt and lane verification.
