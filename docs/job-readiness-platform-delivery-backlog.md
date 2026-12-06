---
title: Roleward — Estimated Delivery Backlog
version: "0.3"
status: proposed
tags: [job-readiness, planning, backlog]
---
# Estimated Delivery Backlog

> [!note] Roleward v0.3 implementation baseline
> [[roleward-technical-design|Technical Design]] fixes the demo stack (Python engine, FastAPI, React/TypeScript/Vite, SQLite and OpenAI-compatible Chat Completions). All existing scope, story/test IDs, evidence policies and release gates remain in force. The CLI is a developer harness, not a required learner interface. Production infrastructure, search vendor and exact model/endpoint remain open.

> [!note] v0.3 stack alignment
> The 502h engine + 390h web estimate (892h baseline; 1,071h with reserve) is carried forward unchanged as an uncalibrated estimate. Python/FastAPI, React/TypeScript/Vite, SQLite demo and OpenAI-compatible inference are now selected. Re-estimate after I0 and the first provider/retrieval spike; do not treat stack selection as evidence of a speed-up. The developer-only CLI is optional for user-facing delivery; the web UI is the product interface.

Companions: [[job-readiness-platform-mvp-prd|PRD]] · [[job-readiness-platform-intelligence-design|IDD]] · [[job-readiness-platform-intelligence-engine-spec|Engine Spec]] · [[job-readiness-platform-learning-knowledge-research-spec|LKRES]].

> [!important] Planning decision
> This estimate supersedes the original 12-week sequencing assumption. No product feature, acceptance criterion, test ID or engine milestone is removed. Six original PRD sprint IDs remain delivery-phase identifiers, not fixed two-week commitments. This is a planning estimate, not a validated delivery promise.

## 1. Estimate basis

- One experienced developer, using coding agents for scaffolding, implementation and test assistance; no assumed percentage speed-up. Human time includes prompt design, review, debugging, integration, fixture annotation and testing. Estimates are engineering effort, not model runtime.
- One live model provider, one search/extraction adapter, lexical retrieval, bounded source packs, a simple typed relationship store, standard managed authentication/storage/deployment where suitable, responsive web rather than native clients. No dedicated graph DB, vector DB or autonomous multi-agent framework required.
- Reuse the existing curriculum skill's requirements and templates, not assume a production engine exists. Estimates include live baseline evaluation and the proposed three-domain corpus, 24 job/candidate pairings, 12 source packs and 24 grounding questions. Independent specialist reviewers may be needed; their external time/fees and scheduling are not included. The developer's preparation and review time is included.
- Includes per-task implementation and tests; final regression, privacy, deletion, accessibility, operational readiness and integration testing are separately estimated. No duplicate implementation of an engine feature in the web tasks.
- No billing, hiring probability prediction, secure code execution, external NotebookLM integration, native apps, or production-scale operations. Ongoing beta support, legal advice, procurement, model/search spend and hosting fees excluded. Provider selection and terms are not verified here.
- All hours are judgemental point estimates, not measurements or statistical confidence bounds. 20% contingency applied to the combined total, rounded up once. A sensitivity range of 0.8–1.4× the unbuffered baseline is illustrative, not additional contingency or a confidence interval. Re-estimate after the alpha and first live research spike.

## 2. Totals (hours)

| Scope | Base | With 20% reserve |
|---|---:|---:|
| Core engine I tasks (E0 only) | 324 | 389 |
| Research subsystem L tasks (E0 only) | 178 | 214 |
| Complete standalone E0 engine | **502** | **603** |
| Additional P0 web and release work | 390 | 468 |
| Complete P0 private beta | **892** | **1071** |
| M5 goal-first addition (owner-directed 2026-12-06) | **170** | **204** |
| Beta plus M5 | **1062** | **1275** |

Rounded component reserves may differ from aggregate reserve by one hour. Sensitivity: engine 402–703 h; beta 714–1249 h before reserve. Not two overlapping ranges to add.

The M5 row is additive and does not revise the original 892 h baseline: it is new owner scope
(PRD US-24–US-29) estimated at current agent-assisted delivery, before the beta remainder recorded
in `docs/backlog-status.md`. It is shown separately so the original estimate stays comparable.

| Weekly productive engineering hours | E0 weeks (buffered) | Full beta weeks (buffered) |
|---:|---:|---:|
| 10 | 61 | 108 |
| 15 | 41 | 72 |
| 20 | 31 | 54 |
| 30 | 21 | 36 |
| 35 | 18 | 31 |
| 40 | 16 | 27 |

## 3. Delivery phases and sequencing

Phase IDs refer to original S1–S6 in the PRD. Engine I5-02/E0 live gateway and baseline harness (20h) are allocated to phase 2 to enable earlier live integration; its baseline benchmark execution and L5 grounding evaluation finish in phase 6. I5-05/E0 (8h) is in phase 6. I5 graph comparison is not mandatory. UI and engine tasks can be interleaved; totals are summed effort, not an additional parallel schedule.

| Phase | Scope | Engine incl. LKRES | Web incremental | Combined base | Exit gate |
|---|---|---:|---:|---:|---|
| S1 | Foundation | 58 | 66 | 124 | Offline contracts, scoped storage, secure journey shell |
| S2 | Ingestion, research and candidate review | 154 | 56 | 210 | Live/synthetic extraction and reviewed candidate mapping; safe source registry |
| S3 | Planning and source packs | 62 | 50 | 112 | Approved budget-valid plan; versioned source-pack lifecycle |
| S4 | Grounded tutor and notebook | 92 | 88 | 180 | Cited notebook lesson, source selection, resume, limited-mode recovery |
| S5 | Assessment and evidence | 92 | 44 | 136 | Rubric-based attempts, frozen evidence, reproducible readiness |
| S6 | Evaluation, portability and beta | 44 | 86 | 130 | All critical T/LK invariants, held-out quality report, export/deletion and beta gates |
| **Total** | | **502** | **390** | **892** | |

```mermaid
flowchart LR
  A[Contracts] --> B[Candidate analysis and source library]
  B --> C[Timed plan and source packs]
  C --> D[Cited notebook tutor]
  D --> E[Assessment and evidence]
  E --> F[Evaluation and private beta]
  E -. optional .-> G[Graph retrieval trial]
```

For two-week iterations at 15h/week, capacity is 30h; reserve-adjusted total requires about 36 iterations (72 weeks at that capacity). At 30h/week, capacity is 60h; about 18 iterations (36 weeks). These are capacity calculations, not commitments to finish exactly at phase boundaries. Schedule the highest-risk live integration and citation spike early; do not leave all evaluation until the end. Each iteration should have a working demo, checked acceptance criteria and an updated remaining estimate.

## 4. Core intelligence engine task estimates

I task IDs are unchanged. I5-02 and I5-05 are subdivided solely for estimation; E0 live baseline is required even if graph experiments are deferred. L tasks separately itemise research-specific work removed from overlapping I estimates. Existing acceptance checks in the engine spec remain binding.

| ID | Priority | Estimated work boundary | Hours |
|---|---|---|---:|
| I0-01 | E0 | Contracts, fake gateway, test harness | 14 |
| I0-02 | E0 | Scoped store, ledger, idempotency, versions | 20 |
| I0-03 | E0 | Fixture manifests and reviewer protocol | 14 |
| I1-01 | E0 | PDF/text ingestion, source spans, URL fallback | 16 |
| I1-02 | E0 | Job and candidate extraction contracts and prompts | 22 |
| I1-03 | E0 | Canonical skills, resolver and graph validation; registry delegated to L1-02 | 20 |
| I1-04 | E0 | Knowledge acquisition orchestration; provider mechanics in L1-01 | 8 |
| I1-05 | E0 | Gap mapping and review operations | 18 |
| I2-01 | E0 | Objective schema, priorities, scheduler and dependency validation | 24 |
| I2-02 | E0 | Plan generation, validation, approval and eight-section projection | 20 |
| I3-01 | E0 | Candidate context, flat retrieval and manifests; document search in L3-01 | 16 |
| I3-02 | E0 | Lesson materialisation, tutor/session persistence and rubric integration; grounding in L3-02 | 24 |
| I4-01 | E0 | Attempts, assistance tracking and rubric assessor | 22 |
| I4-02 | E0 | Evidence policy, projection rebuild, disputes | 24 |
| I4-03 | E0 | Next action and readiness projection | 14 |
| I4-04 | E0 | Obsidian export, anonymised prompt and journey deletion core | 20 |
| I5-02/E0 | E0 | Live-model gateway and baseline held-out harness (moved earlier for live integration) | 20 |
| I5-05/E0 | E0 | Baseline release report and decision log | 8 |
| I5-01 | E1 | Graph neighbourhood adapter and scoring | 24 |
| I5-02/E1 | E1 | Paired A/B benchmark extension and error analysis | 18 |
| I5-05/E1 | E1 | Graph adoption decision | 6 |
| I5-03 | E2 | Semantic/temporal memory trial | 32 |
| I5-04 | E2 | Diagnostics and optional revision diff | 24 |

E0 subtotal: **324 h**. E1 graph experiment: **48 h**. E2 intelligence extensions: **56 h**.

## 5. Learning knowledge and research estimates

This work is included in E0 engine effort, not another release. Keep selected-source-only mode, private query redaction, safe fetch, source versioning, citation validation and deletion as hard requirements. Semantic retrieval is optional.

| ID | Priority | Estimated work boundary | Hours |
|---|---|---|---:|
| L0-01 | E0/P0 | Source, pack, citation and run contracts; fixture content structure | 10 |
| L1-01 | E0/P0 | One search/fetch/extract adapter, network safety, rights/version metadata | 28 |
| L1-02 | E0/P0 | Source registry, scoped lexical index and coverage checks | 22 |
| L2-01 | E0/P0 | Objective facets, resource mapping and pack version lifecycle | 18 |
| L3-01 | E0/P0 | Notebook operations, source selection, private uploads and passage retrieval | 24 |
| L3-02 | E0/P0 | Grounded prompt, citation integrity, support evaluation and limited mode | 28 |
| L4-01 | E0/P0 | Frozen reference versions, manifest and source cleanup integration | 12 |
| L5-01 | E0/P0 | Grounding corpus labelling, baseline evaluations, live smoke and safety report | 36 |
| L5-02 | E2/P1 | Vector/managed retrieval comparison and minimal study artefact prototype | 28 |

E0 subtotal: **178 h**. Optional L5-02: **28 h**.

## 6. Incremental web product estimates

S tasks below are product integration only; the corresponding engine logic and tests are priced in I/L rows. Existing PRD acceptance criteria remain binding. A task with a short estimate (e.g. plan endpoint) assumes the engine operation already exists.

| ID | Priority | Estimated work boundary | Hours |
|---|---|---|---:|
| S1-01 | P0 | Product shell, environments and deployment; engine harness excluded | 14 |
| S1-02 | P0 | Authentication, account and journey boundary integration | 22 |
| S1-03 | P0 | Journey form, constraints and resume | 12 |
| S1-04 | P0 | Privacy inventory, retention policy and disclosures | 10 |
| S1-05 | P0 | Privacy-safe analytics and error tracing | 8 |
| S2-01 | P0 | Job input screen, fetch integration and fallback | 8 |
| S2-02 | P0 | Private upload boundary, scan and extraction preview | 14 |
| S2-03 | P0 | Role analysis endpoint, progress and requirement display | 6 |
| S2-04 | P0 | Evidence display and mapping integration | 8 |
| S2-05 | P0 | Correction screen and stale-state UX | 14 |
| S2-07 | P0 | Research provider wiring, quotas and permissions integration | 6 |
| S3-01 | P0 | Plan generation endpoint and projection integration | 4 |
| S3-02 | P0 | Schedule controls and validation errors | 4 |
| S3-03 | P0 | Roadmap, draft/active version UI, approval | 18 |
| S3-04 | P0 | Durable job runner, retries, idempotency and usage cap wiring | 16 |
| S3-05 | P0 | Coverage display and pack lifecycle integration | 8 |
| S4-01 | P0 | Study workspace, chat, draft, resume, navigation | 26 |
| S4-02 | P0 | Tutor streaming or response lifecycle and context wiring | 8 |
| S4-03 | P0 | Exercise/rubric and attempt submission UI | 10 |
| S4-04 | P0 | App rate limits and recoverable errors | 10 |
| S4-06 | P0 | Source panel, upload, select/exclude, source viewer | 22 |
| S4-07 | P0 | Clickable citations, unsupported state and limited mode UX | 12 |
| S5-01 | P0 | Assessment integration, rubric results UI | 8 |
| S5-02 | P0 | Attempt history, dispute and evidence display | 12 |
| S5-03 | P0 | Progress dashboard | 14 |
| S5-04 | P0 | Coverage display and readiness integration | 6 |
| S5-06 | P0 | Show reference versions and frozen attempt provenance | 4 |
| S6-01 | P0 | Readiness report UI and interview prompts | 12 |
| S6-02 | P0 | Export delivery and Obsidian opening check | 6 |
| S6-03 | P0 | Account deletion and deployed file/index/retention cleanup | 16 |
| S6-04 | P0 | Deployed security, accessibility, adversarial and browser regression QA | 30 |
| S6-05 | P0 | Beta operations, feedback, rollback and analytics | 14 |
| S6-07 | P0 | Deployed grounding smoke, source manifest UI and cleanup acceptance | 8 |
| S2-06 | P1 | Diagnostic screen/integration; engine I5-04 | 6 |
| S4-05 | P1 | Extra tutor modes, prompts and preference UI | 10 |
| S5-05 | P1 | Revision diff UI; engine I5-04 | 8 |
| S6-06 | P1 | Diagnostic/revision polish; not another implementation | 8 |

P0 subtotal: **390 h**. P1 product integration subtotal: **32 h**.

## 7. Optional scope (not in P0)

| Package | IDs | Base hours |
|---|---|---:|
| A/B graph context experiment | I5-01, I5-02/E1, I5-05/E1 | 48 |
| Temporal/semantic memory trial | I5-03 | 32 |
| Retrieval comparison and minimal study artefacts prototype | L5-02 | 28 |
| Diagnostics and revision workflow plus product integration and tutor modes | I5-04, S2-06, S4-05, S5-05, S6-06 | 56 |
| Total | | 164 |

L5-02 does not price a production Studio UI; expand separately if adopted. Graph trials are not gates for either E0 or P0. Do not conflate a successful benchmark with an adopted architecture.

## 8. Recommended narrow alpha (subset of E0)

Do not build the full 502-hour engine before testing the main hypothesis. Allocate a provisional 180–240h base (216–288h with reserve) to a one-domain local alpha. This is a subset of E0, not additional hours, not a reduction in P0 obligations, and not a multi-user release. Reuse fixtures, contracts and testable boundaries. Use a synthetic profile or the developer's own permitted material; avoid inviting users to upload private data until the release gates pass.

| Alpha slice | Base hours (range) | Demo |
|---|---:|---|
| Contracts, fixtures, local persistence | 24–32 | Repeatable run, scoped data and IDs |
| Job/profile extraction and review | 28–36 | One backend career-transition case |
| Timed curriculum and objective mapping | 28–36 | Approved plan with deferred topics |
| Research, source pack and lexical retrieval | 36–48 | One permitted documentation pack, bounded live research, selected-only fallback |
| Tutor, citation and session loop | 36–48 | Ask, inspect cited passages, resume |
| Assessment, evidence, next action and golden demo | 28–40 | Submit independent answer, persist evidence, update next recommendation |
| Total | 180–240 | Local CLI learning notebook |

At 15h/week, buffered alpha takes approximately 15–20 weeks; at 30h/week, 8–10 weeks. Early demo after any slice is encouraged. Only essential safety/grounding invariants are mandatory for this local demo; the full corpus, all original PRD gates, multi-user isolation, complete exports, account deletion, accessibility and production readiness are still due before beta. For local tests verify deletion of the local workspace and prevent private data in external queries.

### Alpha go/no-go gate

- Real job and candidate input yields a reviewed gap analysis that avoids unsupported competence claims.
- One timed plan satisfies hard prerequisites and weekly budgets.
- Tutor answers are source-linked and reject/qualify missing or contradictory support; selected-only mode never expands silently.
- Assessment records evidence and assistance status, preserves prior records and changes the next action when appropriate.
- Same scenario replayable with frozen source snapshots; record actual effort, token/search cost and failure cases.
- If the workflow cannot provide a useful grounded lesson, fix that before building UI. If research is too expensive, simplify provider/caching choices, not citation or privacy gates.

## 9. Estimation and delivery management

Track actual hours per ID (including human review and AI-generated-code rework), remaining hours, blocking dependencies, pass/fail acceptance checks and research spend. Reforecast every two weeks. Spend the contingency only against identified risks; keep a log. Use the PRD release gates for product launch, Engine Spec for E0 invariants and LKRES for grounded teaching. A/B comparisons should be paired with the same source corpus and model; retain baseline if incremental value is small.

Highest uncertainty: safe web ingestion and content reuse rights; source coverage and citation-support precision; rubric calibration and gold label review; deployed tenant/deletion behavior; provider cost and latency. The 20% reserve is not a guarantee against those risks. Reviewer availability and external approvals can extend elapsed time independently of developer hours. No actual implementation or live performance has been measured.

## 10. M5 — goal-first onboarding and skill path (owner-directed 2026-12-06)

Scope: PRD US-24–US-29, ADR-014, ADR-015 and ADR-016. M5 adds a goal object (role/project/new
stack), an owner-scoped self-reported skill profile, a graph-derived editable gap, a deterministic
learning path, a step progress check with change preview, a five-step onboarding rail and a public
landing page. It does not replace the timed plan, the evidence policy or the readiness report.

| ID | Priority | Deliverable | Depends on | Hours |
|---|---|---|---|---:|
| I6-01 | P0/M5 | Goal and owner-scoped `SkillProfileVersion` contracts, storage, operations and deletion coverage | ADR-014/015 | 16 |
| I6-02 | P0/M5 | Goal target derivation, editable add/remove revisions and the graph gap | I6-01, L6-01 | 16 |
| I6-03 | P0/M5 | Deterministic path and the path-change preview/approval | I6-02 | 20 |
| I6-04 | P0/M5 | Path progress projection, next step and the separate step/skill read | I6-03 | 12 |
| L6-01 | P0/M5 | Reviewed prerequisite/specialisation edges and role, project and stack goal templates over the three seeded domains | L0-01, L1-02 | 24 |
| S7-01 | P0/M5 | Public landing page, `/app` route split and shell/navigation changes | ADR-016 reference | 12 |
| S7-02 | P0/M5 | Five-step onboarding rail with profile commit, device-local step state and accessible step navigation | I6-01 | 20 |
| S7-03 | P0/M5 | Skill profile and goal-gap editor: add/remove targets, basis labels, self-report labels | I6-02, S7-02 | 18 |
| S7-04 | P0/M5 | Learning path and progress page: ordered steps, state, next step, change preview | I6-03, I6-04 | 20 |
| S7-05 | P0/M5 | Path-change approval and preserved-history view | S7-04 | 12 |
| **Total** | | | | **170** |

With the standard 20% reserve the addition is **204 h**. It is additional to the beta remainder
(L5-01, deployment, retention, privacy closure and deployed QA), so the two together are roughly
315 h base; that is why M5 should carry **two owner gates**: a goal-layer gate after I6/L6/S7 and a
beta-readiness gate after the evidence and deployment work.

**Notebook experience (owner-directed 2026-12-06).** The owner added a chat-first notebook layout,
a small private notes API and a one-click `Start learning` starter plan: five cards, about 6.2 agent
hours (W5.12–W5.14, I5.14, L5.06). This is a layout pass; visual styling is a separate phase. The
human estimate is not re-baselined here; the cards carry the agent estimates and the plan carries
the evidence.

**Ordering.** L6-01 (content review) starts first because the gap and path are only truthful once the
edges and templates exist; I6-01 can proceed in parallel. S7-01 is independent of the engine and
can land first. No path or gap screen ships as authoritative while L6-01 is unmerged; it shows the
explicit `not_covered` state instead.

**Out of scope for M5.** Multiple concurrent goals, cross-device onboarding resume (a server-side
`JourneyDraft`), automatic plan generation from the rail, graph-database adoption, E1/E2 experiments
and real personal data.
