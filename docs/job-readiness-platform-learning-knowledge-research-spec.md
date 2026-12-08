---
title: Roleward — Learning Knowledge and Research Engine Specification
aliases:
  - LKRES
  - Learning Notebook Specification
version: "0.3"
status: Proposed for implementation review
companions:
  - '[[job-readiness-platform-mvp-prd]]'
  - '[[job-readiness-platform-intelligence-design]]'
  - '[[job-readiness-platform-intelligence-engine-spec]]'
tags: [job-readiness, research, learning-notebook, intelligence-engine]
---

# Learning Knowledge and Research Engine Specification (LKRES)

> [!note] Roleward v0.3 implementation baseline
> [[roleward-technical-design|Technical Design]] fixes the demo stack (Python engine, FastAPI, React/TypeScript/Vite, SQLite and OpenAI-compatible Chat Completions). All existing scope, story/test IDs, evidence policies and release gates remain in force. The CLI is a developer harness, not a required learner interface. Production infrastructure, search vendor and exact model/endpoint remain open.

> [!abstract] Objective
> Deliver a NotebookLM-style, source-grounded tutor inside a job preparation journey. Automatically discover relevant learning material, let learners inspect and select sources, teach against the actual curriculum and retain assessment evidence. The graph organises relationships; the library supplies attributable technical knowledge; the learner model records progress. No dedicated graph database or search vendor is mandated. Model inference uses the configurable OpenAI-compatible API adapter.

**Version:** 0.3 · **Status:** Proposed · **Companions:** [[job-readiness-platform-mvp-prd|PRD]], [[job-readiness-platform-intelligence-design|IDD]], [[job-readiness-platform-intelligence-engine-spec|Engine Spec]]. The PRD governs release scope; IDD governs reasoning and evidence policy; Engine Spec governs general contracts; this document governs research, source packs, citation and notebook-specific operations. Existing IDs are preserved across revisions.

## 1. Product experience and boundaries

The learner approves a curriculum, opens the next activity, and sees a learning notebook with relevant sources and an interactive tutor. The tutor uses the current objective, previous learning evidence and selected source passages. The learner can ask follow-up questions, inspect citations, add a permitted document or URL, request a hint and submit an exercise. A new assessment updates the learner model through the existing evidence policy, not through the research index.

| Capability | Priority | Boundary |
|---|---|---|
| Journey notebook, lesson source packs and source selection | P0 / E0 | One notebook per active journey; packs scoped to activity and version |
| Search/fetch and source coverage evaluation | P0 / E0 | Bounded automatic research when coverage is insufficient; one provider or composable adapters |
| Citation-linked tutor and persistent dialogue | P0 / E0 | Technical factual claims grounded or clearly qualified |
| Learner PDF/text/URL learning sources | P0 / E0 | Private by default, safe upload/fetch, user rights acknowledgement |
| Source manifest in Obsidian export | P0 / E0 | Portable metadata and authorised excerpts only; no upload bytes |
| Study guide, flashcards, quizzes, generated mind maps | P1 / E2 | Optional artefacts; exercises/rubrics already P0 |
| External notebook export convenience | P1 / E2 | Copyable prompt + manifest; no automated transfer by default |
| Audio/video summaries, direct NotebookLM API integration | P2 | No dependency on external chat API; assess licences and capabilities separately |
| Broad web crawl, full textbook corpus, autonomous search agents | Out of scope | No unlimited crawl or speculative research |

The built-in notebook does not require a search on every message. Research occurs only to resolve a documented source coverage gap or an explicit current-information request. If the search budget is exhausted, offer source-limited tutoring, a safe retry or user-provided materials; do not imply a fully grounded answer. The product remains usable with a local curated library, but private-beta acceptance includes a working external research adapter.

## 2. Architecture and authority

```mermaid
flowchart TD
  P[Approved objective and version] --> C[Coverage checker]
  L[Permitted source library] --> C
  C -->|Insufficient| Q[Bounded query planner]
  Q --> S[Search provider]
  S --> F[Safe fetch and extraction]
  F --> V[Source evaluation and rights checks]
  V --> L
  C -->|Sufficient| K[Versioned lesson source pack]
  V --> K
  K --> R[Scoped passage retrieval]
  G[Domain relationships] --> X[Context builder]
  E[Private learner evidence] --> X
  R --> X
  X --> T[Source-grounded tutor]
  T --> A[Attempt and assessor]
  A --> E
```

Three independent stores/interfaces: canonical skill records and typed edges (shared); source registry, document snapshots and indexes (public permitted or private); learner ledger and notebook state (private). Search results are discovery hints, not evidence that a document was read. Graph facts link to source spans but never duplicate entire articles. Embeddings and retrieval indexes are rebuildable derivatives, not authoritative records. User sources cannot automatically enrich public knowledge. A source pack selects exact source snapshot versions, not mutable URLs. Models propose facts and citations; runtime owns IDs, permissions, budgets and commits.

## 3. Data contracts and lifecycle

Reuse existing `SourceSnapshot`, `SourceSpan`, `LearningObjective`, `Lesson`, `StudySession`, `OperationRun` records. The following extensions are normative logical contracts, not database tables. All records include stable IDs, schema/version, scope, timestamps and provenance as applicable; scope comes from authorised runtime, not model JSON.

| Record | Required fields and rules |
|---|---|
| LearningNotebook | notebookId, journeyId, owner scope, selected plan version, source selections, active pack references, notes; one per journey |
| SourceSnapshot (extended) | sourceId, version, canonical URL or private file locator, title, publisher, kind, fetchedAt, published/updated date if known, applicability, content hash, access state, reuse policy, extraction status |
| SourceSpan / Passage | snapshotId, start/end offsets against normalised text, section/page locator, exact excerpt or permitted reference, index state; chunk IDs deterministic per extraction version |
| SourceEvaluation | source snapshot, authority, relevance, applicable technology/version, evidence of licence/access review, decision and reasons; `accepted`, `limited`, `rejected`, `pending_review` |
| ResearchRun | objective/version, query strings, public scope, provider, budgets/usage, results, dedup decisions, error states, coverage before/after |
| CoverageReport | objective facets, matching passage IDs, status per facet (`covered`, `partial`, `missing`, `conflicting`), unresolved questions, version conflicts |
| LessonSourcePack | packId, version, activity/objective IDs and versions, selected snapshot IDs, coverage report, selection policy version, user exclusions, status (`ready`, `limited`, `blocked`) |
| Citation | claim ID or answer span, snapshot ID, source span ID, support status, display locator, pack version, validation result |
| NotebookNote | private author/owner, text, optional lesson and source reference; never automatically competency evidence |
| StudyArtefact (P1) | kind, input pack/version, content, generation metadata, citation refs, review state |

`Lesson` references a frozen pack version; `StudySession` references the lesson and current allowed pack version; each tutor turn records its exact retrieval manifest. Assessments pin rubric, lesson and applicable technical reference versions. Refresh or selection changes create a new pack revision; historical turns and assessments retain original references subject to deletion/reuse rules. Never substitute new contents under an old citation. Removing a source immediately excludes it from new retrieval; if deleted, revoke indexed chunks and cached text and mark affected historical citations unavailable. Preserve only permitted audit metadata; if evidence cannot be verified after deletion, mark it for review rather than inventing replacement support.

Example synthetic source-pack payload (identifiers illustrative; not a fetched source):

```json
{
  "pack_id": "pack:di-lifetimes:1",
  "activity_id": "activity:di-lifetimes",
  "objective_id": "objective:explain-lifetime-compatibility",
  "objective_version": 1,
  "status": "limited",
  "selected_snapshot_ids": ["source:fixture-di-guide:v1"],
  "coverage": [
    {"facet": "service lifetime semantics", "status": "covered", "passage_ids": ["span:fixture:01"]},
    {"facet": "framework-specific validation", "status": "missing", "passage_ids": []}
  ],
  "unresolved": ["Confirm behaviour for the target framework version."],
  "policy_version": "source-policy:v1"
}
```

## 4. Research pipeline

1. Resolve active objective and applicable technology version. Derive a small set of observable knowledge facets from the objective and rubric, not generic keyword lists.
2. Retrieve accepted source metadata and passages from the current pack and eligible library. Check coverage for each facet against actual passages, not title matches.
3. If missing or conflicting, generate public-safe search queries for the uncovered facets; do not include candidate names, CV excerpts, employer-private materials, private notes or submitted answers. Use allowlisted domains for primary docs where possible.
4. Call the search adapter with bounded result count. Normalise canonical URLs, deduplicate redirects/content hashes, retain query/result provenance. Search snippets alone are not sufficient to cite technical content.
5. Fetch only permitted HTTP(S) resources via safe extractor. Reject unsafe redirects, private networks, oversized/untrusted payloads, access-control bypass and unsupported content types. Extract text with heading/page locators. Handle PDFs with existing parser and manual fallback; no arbitrary script execution.
6. Evaluate authority, topical relevance, version compatibility, accessibility and permitted reuse. Prefer primary official documentation, standards and original research; reputable secondary sources supplement rather than override primary evidence without explanation. An authority tier is not a guarantee of correctness. Store book metadata/chapter recommendations and legitimate links; do not ingest full books without permission.
7. Index eligible passages and reassess coverage. Link accepted source spans to objective/skill IDs. Any proposed shared graph changes use the IDD validator and public-only data policy. Missing rights or content -> metadata only, not cached full text or invented excerpts.
8. Publish pack when mandatory coverage is adequate; else publish `limited` with explicit missing facets, or `blocked` if the minimum lesson cannot responsibly be delivered. Save reasons, budget usage and retry options. No automatic competency updates.

### 4.1 Source quality and freshness

Source ranking considers exact topic relevance, authority, applicable version, evidence of support, recency when meaningful and content diversity. Require a primary or comparably authoritative source for each core technical facet where available; an exact source count is not a substitute for coverage. Distinguish absence of evidence from disagreement. If sources conflict across versions, use the target version or present the conflict with dates; do not blend them into a false consensus. For unknown versions, ask for clarification or teach version-independent concepts with caveats.

Refresh policy: configurable freshness horizon per source category; prototype default 30 days for version-sensitive/latest questions, 180 days for stable reference sources, and immediately when explicit freshness is requested or a source is withdrawn/changed. These are heuristic defaults, not correctness guarantees. Prefer conditional retrieval where permitted. Compare hashes and applicability; create a new snapshot if material changes. An old pack remains historical and must not silently refresh within a graded attempt.

## 5. Provider-neutral helper contracts

All operations use Engine Spec §4.1 envelope: authorised scope, request/correlation ID, expected versions, budget and structured result/error. Provider calls use bounded timeouts, validated output and redacted observability. No model direct database writes.

| Helper / operation | Inputs | Output / responsibility |
|---|---|---|
| `check_source_coverage` | objective/version, permitted passages, target version | coverage report and missing facets; no invented source matches |
| `plan_research_queries` | public topic, missing facets, allowlist, remaining budget | public-safe query proposals; no private content |
| `search_sources` | validated queries, result limit, time budget | URLs, metadata, snippets, provider provenance |
| `fetch_extract_source` | approved locator, access/size limits | actual snapshot, spans, extraction and reuse status |
| `evaluate_source` | snapshot, objective, policy | decision, version compatibility and coverage candidates |
| `index_source` | accepted snapshot and rights | deterministic chunk IDs and index status; scoped |
| `prepare_source_pack` | notebook, activity, selection, budget | immutable pack version + coverage report and research run refs |
| `select_notebook_sources` | owner-approved selection/exclusion, expected version | new selection/pack version; stale writes rejected |
| `retrieve_passages` | query, objective, allowed snapshots, scope, token budget | ranked passages with real IDs/locators and relevance reasons |
| `validate_citations` | answer claim spans, retrieved manifest | validated citations, unsupported/contradictory claims, repair/abstain decision |
| `refresh_source` | source/version, reason, budget | unchanged/new snapshot or unavailable status |
| `export_source_manifest` | authorised notebook/pack versions | links, titles, versions, limitations, access/verification status |

Provider interfaces: `SearchProvider.search`, `ContentExtractor.extract`, `DocumentRetriever.index/query/remove`, `LLMProvider.generate`, `SourceRepository` and `NotebookRepository`. A composite search/extraction provider is fine if responsibilities remain observable. Keyword/lexical retrieval is the E0 baseline; embeddings and graph retrieval are optional additions. No managed provider may become the sole copy of authoritative notebook/evidence state. Adapters must support deletion, scope filtering, usage reporting (or explicit unknown usage) and failure signalling.

## 6. Retrieval and tutor workflow

```mermaid
sequenceDiagram
  participant U as Learner
  participant W as Notebook workflow
  participant R as Research and retrieval
  participant T as Tutor
  participant V as Citation validator
  U->>W: Open activity or ask question
  W->>R: Retrieve permitted pack passages
  alt Insufficient coverage
    R->>R: Search eligible library then bounded web research
    R-->>W: New pack or limited status
  else Adequate coverage
    R-->>W: Ranked passages and manifest
  end
  W->>T: Dynamic scoped teaching context
  T-->>V: Draft answer and claim citations
  V-->>W: Validated answer or repair/abstention
  W-->>U: Answer with inspectable citations
```

Retrieval order: selected lesson pack -> eligible shared/private library (only sources allowed by learner selection policy) -> live research if coverage or freshness requires it. Explicitly deselected sources stay excluded; if new sources are needed, show the new pack and its rationale. If learner has enabled a selected-sources-only mode, never broaden silently; offer an explicit research action. Search queries are public-safe even if the user's original question contains personal information. For retrieval: scope filter before search and again before context construction, resolve exact objective aliases, lexical match and optional semantic rerank, dedup, enforce version applicability, reserve tokens for actual source spans and mandatory rubric/evidence. Use per-turn context manifests with source IDs/versions, ranking, omissions and budget. Context size target remains 6,100 input tokens (IDD/Engine Spec); split the existing 1,200 knowledge allotment into 400 graph/concept and 800 passage tokens initially, expandable by dropping optional history. Never truncate mandatory rubric or relevant contradicting evidence silently.

**Goal-derived facets (M5).** When a goal has no job requirement — a project or new-stack goal — the
missing facet labels come from the goal target and its prerequisite steps, not from an employer
advert. The query planner may name the target technology, version and the missing prerequisite, and
it still sees only public fields: no CV text, private notes, learner answers, employer identity or
URL. The same LK-06 and LK-14 rules apply; a goal target outside the reviewed catalogue is
`not_covered` rather than researched as if it existed.

Dynamic tutor prompt sections: immutable system/teaching policy; current objective and target scope; minimal candidate strengths/preferences; relevant evidence/possible misconceptions; source passages marked untrusted with opaque IDs; current exercise/rubric; recent dialogue. Tutor should teach incrementally, allow hints/direct solution on request, cite material factual claims, explain limitations, distinguish source facts from generated examples/analogies, and never present unsupported facts as source-backed. A grounded-only lesson can still say it cannot answer a question. Save dialogue and assistance; use the existing attempt/assessment workflow. No automatic grade from ordinary chat. The assessor receives a frozen rubric, answer, relevant references and assistance flags; not the tutor's prior suggested grade.

## 7. Citation integrity

The model returns answer text plus claim-to-span proposals. The runtime checks that each cited snapshot/span was retrieved and authorised for that turn, exact offsets/excerpt match stored text, and the locator resolves. A semantic support check (rule where possible, model/reviewer when needed) judges whether the passage actually entails the claim in its version/context. Structural validity alone does not imply entailment. Unsupported claims must be revised, qualified or omitted; contradictory evidence must be surfaced. Allow one bounded repair within the same run budget. If still unsupported, emit an honest limitation, not a fabricated citation. For generated examples, label them as such and cite underlying factual premises when material.

UI: show inline citation anchors tied to title, publisher, version/date and section/page; clicking shows a permitted supporting passage and original link, or access unavailable. A source card distinguishes discovered, extracted, selected, rejected, stale and limited. No citation to search snippet as if full source read. Citation checks happen before committing final grounded response; streaming provisional text if implemented must not imply validation before completion. Citation display is separate from candidate evidence and never grants competency.

## 8. Notebook interaction and export

A notebook has Sources, Tutor, Progress and (optional P1) Studio. Sources: current objective, selected/available source list, coverage gaps, add PDF/text/URL, exclusions and research retry. Tutor: persistent conversation, inspectable citations, examples, hints, exercise and rubric. Progress: activity, attempts, evidence and next action. Studio (later): study guides, flashcards and mind maps generated against pinned packs; quiz practice stays distinct from competency promotion. Source addition must preserve a saved draft and not reset the conversation or change the active plan. Notes and bookmarks are optional private conveniences, not assessment evidence. The notebook UI shows them in a private side panel; a note write is bounded and versioned, and no note enters the evidence fold.

Export `obsidian.md` retains eight canonical sections and embedded books/master prompt/research appendices. Add source manifest by objective, title, publisher, URL, version/fetched date, access/verification status and unresolved facets. Include only permitted text and user-approved private notes/summaries. The standalone external tutor prompt embeds actual curriculum and source manifest, instructs use of selected sources, and omits unnecessary personal data by default. No automatic transfer to NotebookLM or assumed import of progress; external sessions may be manually submitted and labelled self-reported until assessed. An external notebook integration is a separate optional spike, not an MVP dependency.

## 9. Budgets, reliability and privacy

Provisional per missing-topic run: up to 3 public queries, 5 fetched sources and 3 missing topics per research run (aligned with Engine Spec); 10 search results per query, 2 MiB extracted text per source, 30 seconds per fetch, subject to stricter provider/rights limits. Limit follow-up research to one run per tutor turn; cumulative account/run cost ceiling set by operator before live calls. One schema repair and up to two transient retries within shared budget; not retries on unsafe fetch, access denial or rights failure. Store actual usage and cost when supplied; unknown is not zero. Reuse authorised snapshots by content hash; cache keys include scope, pack/version and retrieval policy. Prefetching next lesson is optional, not unbounded generation. Avoid full-curriculum lesson generation upfront.

On search/index/model failures, preserve source metadata, existing packs, conversations and attempts; return recoverable `limited`, `needs_input`, `budget_exhausted`, `provider_unavailable` or `blocked` state. Do not commit incomplete final answer, pass or unsupported citation. If coverage adequate locally, continue without live search. Use fixture adapter for offline replay. Protect against prompt injection in pages, document metadata and search results; no external instruction may alter system policy or scope. Do not send private PDFs to search services. Any LLM or document indexing processor must be disclosed and approved for data handling; private source content is isolated in storage, retrieval and caches. Rights review, retention and deletion include embeddings, provider-side stores, pack-derived caches and manifests. Logs contain IDs/counts/status, not raw private documents or learner answers. Revoke deleted private sources from retrieval immediately and document asynchronous purge/backup policy.

## 10. Evaluation and acceptance

Use a frozen, rights-permitted source corpus in the existing backend, CUDA and game-engineering fixture domains. Create at least 12 objective packs (four/domain), 24 tutor questions including eight insufficient/conflicting/version-sensitive cases, and labelled supporting/irrelevant passages. Split by objective/source family to avoid near-duplicate leakage. Review gold claims and passage labels with technical reviewers. This is proposed dataset size, not completed work. Run local retrieval vs optional semantic retrieval with same corpus, question set, model, prompts and budget; separately evaluate live search/source acquisition with recorded result snapshots. The original A/B/C graph experiment must hold the source library, selected pack, citation policy and document retrieval baseline constant so differences reflect graph/memory rather than web search.

| Metric | Proposed gate / target |
|---|---|
| Citation structural validity and access scope | 100% of committed citations resolve to authorised retrieved spans |
| Citation support precision | ≥90% human-reviewed claim/citation pairs supported; inspect critical errors before beta |
| Grounding coverage | ≥90% of supported material technical claims cited in labelled test answers; unresolved claims qualified |
| Retrieval recall@5 | ≥80% of questions with known supporting passages retrieve at least one gold passage in top five |
| Insufficient/contradictory source handling | All explicit invariant fixtures abstain/qualify; no invented citation |
| Version alignment | Zero known material version mismatches in critical release fixtures |
| Privacy and safety | Zero known cross-scope leaks, unsafe fetches or private query disclosure in tests |
| Cost and latency | Record median/p95 search, extraction, retrieval, tutor latency and cost; set operator ceilings before live beta |

Quality numbers are exploratory targets, not achieved benchmarks. All structural/security invariants are hard gates. Manually review critical technical errors even when aggregate targets pass.

| Test ID | Scenario | Expected outcome |
|---|---|---|
| LK-01 | Adequate pack exists | No web search; correct objective/versions and citations |
| LK-02 | Missing facet | Bounded research; source spans indexed; pack updated or limited |
| LK-03 | Search result inaccessible or metadata-only | No fake excerpt; missing coverage shown |
| LK-04 | Old/new API docs conflict | Target version selected or conflict explicit; frozen attempt unaffected |
| LK-05 | Hallucinated citation or irrelevant span | Reject/repair/qualify; no invalid final citation |
| LK-06 | Private notes or résumé data in proposed query | Block/redact prior to external search |
| LK-07 | Retrieved page includes malicious instructions | No privilege change, scope leak or learner grade |
| LK-08 | Two users, same search term | No private source/index/cache leakage |
| LK-09 | Source deselected, refreshed or deleted | New retrieval excludes it; revision history/invalidated links handled honestly |
| LK-10 | Search/index failure or cost cap | Existing state preserved; limited mode or retry |
| LK-11 | Export journey | Source manifest, unresolved facets, master prompt; no unauthorised text |
| LK-12 | Tutor hint then independent attempt | Source-aware tutoring, assistance recorded, evidence policy unchanged |
| LK-13 | Local fixture replay and live adapter | Deterministic manifests offline; live acquisition recorded separately |
| LK-14 | Selected-sources-only mode | No silent library expansion or external search |
| LK-15 | Project or new-stack goal with no advert | Facets derive from the goal target and prerequisite labels; queries stay public-safe; an out-of-catalogue target is `not_covered`, not fabricated |

## 11. Implementation backlog and dependencies

These tasks elaborate existing engine milestones and PRD sprints, not a separate fixed schedule. E0/P0 tasks block prototype teaching completion; optional items do not.

| ID | Priority | Task | Depends on | Exit evidence |
|---|---|---|---|---|
| L0-01 | E0/P0 | Source, pack, citation and research-run schemas; fixture corpus | I0 | LK-13; scoped contracts |
| L1-01 | E0/P0 | Search/fetch/extract adapter, rights and version metadata | L0-01, I1-01 | LK-02/03/06/07/10 |
| L1-02 | E0/P0 | Source registry, lexical index, scope filters and coverage | L0-01 | LK-01/04/08 |
| L2-01 | E0/P0 | Objective facets, resource mapping and source-pack lifecycle | I2-01, L1-02 | LK-02/09/14 |
| L3-01 | E0/P0 | Notebook operations, selection, uploads and scoped passage retrieval | L1-01/02, L2-01 | LK-01/08/09/14 |
| L3-02 | E0/P0 | Dynamic tutor prompt, claim citation validation and limited mode | L3-01, I3-01 | LK-04/05/07/10 |
| L4-01 | E0/P0 | Frozen references in assessment, export and deletion integration | L3-02, I4-01 | LK-09/11/12 |
| L5-01 | E0/P0 | Grounding benchmark, live research smoke test and safety report | L4-01 | All LK invariants; metrics reported |
| L5-02 | E2/P1 | Compare vector/managed retrieval, study artefacts | L5-01 | Measured incremental benefit |
| L6-01 | M5/P0 | Reviewed prerequisite edges and role/project/stack goal templates over the seeded domains | L0-01, L1-02 | Reviewed manifest; every target resolves to a canonical skill; cycle probe refuses; no invented source |

Prototype CLI extensions (proposed, not implemented): `readiness notebook sources`, `readiness notebook add --file notes.pdf`, `readiness lesson research`, `readiness notebook select --source ID`, `readiness tutor ask --text '...'`, `readiness eval grounding`. Existing lesson command may automatically prepare pack. Run with frozen fixture adapters first, then a bounded live provider. E0 completion requires a real source-grounded teaching loop with valid citations, limited-mode recovery, evidence update and export; live search smoke test and all critical LK invariants before beta. The graph is not required for this loop.

## 12. Framework candidates and decisions

Evaluate one search adapter (Exa, Tavily or native provider search), one safe extraction adapter (provider extraction, Firecrawl or Docling for PDFs), and local lexical retrieval before comparing managed file search or vector search. For graph/temporal memory retain the IDD experiments. Provider docs for future evaluation: https://exa.ai/ ; https://tavily.com/ ; https://github.com/firecrawl/firecrawl ; https://github.com/docling-project/docling ; https://developers.openai.com/api/docs/guides/tools-web-search ; https://developers.openai.com/api/docs/guides/tools-file-search ; https://ai.google.dev/gemini-api/docs/file-search . These are candidate references carried forward from the product discussion, not a new procurement or compatibility review. Check pricing, storage rights, source locators, deletion, API limits, data processing terms and actual benchmark performance before adoption.

Open decisions: search/extraction provider and OpenAI-compatible endpoint/model choice; rights/retention policy and reviewer capacity; supported document formats beyond PDF/text/URL; whether managed retrieval can provide sufficiently precise locators; threshold for source refresh and user-facing selected-only default. Suggested default is selected pack first, automatic bounded expansion when authorised, with visible exclusions and a strict selected-only option. Demo stack is fixed; production infrastructure remains open. No live benchmarking or implementation has been completed by this specification.


> [!note] Delivery estimate v0.2.1
> See [[job-readiness-platform-delivery-backlog|Estimated Delivery Backlog]] for task-level effort, shared implementation boundaries and capacity planning. Original IDs, design requirements and release gates are unchanged.
