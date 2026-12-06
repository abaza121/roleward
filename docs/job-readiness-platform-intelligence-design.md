---
title: Roleward — Intelligence Design Document
aliases:
  - Job Readiness IDD
  - Job Readiness Intelligence Engine
version: "0.3"
status: Draft for architecture and product review
date: 2026-12-03
companion: '[[job-readiness-platform-mvp-prd]]'
product_stage: Private beta
tags:
  - job-readiness
  - intelligence-design
---

# Roleward — Intelligence Design Document

> [!note] Roleward v0.3 implementation baseline
> [[roleward-technical-design|Technical Design]] fixes the demo stack (Python engine, FastAPI, React/TypeScript/Vite, SQLite and OpenAI-compatible Chat Completions). All existing scope, story/test IDs, evidence policies and release gates remain in force. The CLI is a developer harness, not a required learner interface. Production infrastructure, search vendor and exact model/endpoint remain open.

> [!abstract] Design intent
> Build an evidence-driven preparation engine that understands job requirements, maps a candidate's experience to them, creates a feasible learning programme, teaches and assesses against explicit objectives, and changes its recommendations when new evidence warrants it. The LLM reasons and proposes; validated application state is authoritative.

**Version:** 0.3 · **Status:** Proposed design · **Companion:** [[job-readiness-platform-mvp-prd|MVP PRD]] · **Implementation:** Python engine; logical contracts remain storage/provider independent

> [!note] v0.2 alignment
> [[job-readiness-platform-learning-knowledge-research-spec|LKRES]] defines the P0 source-grounded Learning Notebook, document library, research budgets and citation contracts. The [[job-readiness-platform-intelligence-engine-spec|Engine Spec]] implements those alongside candidate evidence. Graph and semantic memory remain optional infrastructure experiments.

## 1. Purpose and scope

This document describes the intelligence layer behind the product requirements, independently of the frontend, hosting, programming language or persistence technology. The PRD defines the experience and release gates; this document defines what the engine knows, how it acquires knowledge, what the model can do, how decisions are validated, and how quality is measured. The existing `job-preparation-curriculum` Codex skill is the starting specification for the planner, not a runtime dependency.

### 1.1 Design goals

- Transform unstructured job descriptions, CVs, permitted profile information and technical sources into traceable records.
- Reuse shared professional knowledge without leaking individual learning data between candidates.
- Represent relationships among skills, prerequisites, requirements and exercises explicitly where beneficial.
- Build time-bounded plans that recognise existing competency and uncertainty rather than merely match keywords.
- Retain evidence, assessment attempts, corrections and plan versions independently of chat history.
- Assemble narrowly scoped context for each LLM operation; control costs, uncertainty and failure modes.
- Test whether graph-based retrieval and planning improve quality enough to justify their complexity.

### 1.2 Non-goals

The engine will not predict hiring probability, autonomously make employment decisions, certify professional competence, execute arbitrary code, scrape restricted profiles, train an LLM on private CVs, or try to construct an exhaustive universal graph before serving a learner. It is not an autonomous agent swarm. Initial assessments are written answers and pasted code reviewed as text, not verified runtime behaviour.

### 1.3 Decision register

| ID | Decision | Status |
|---|---|---|
| D01 | Structured, versioned evidence is authoritative; chat memory is supplementary. | Proposed invariant |
| D02 | Use a typed graph-shaped domain model; dedicated graph storage is optional. | Proposed |
| D03 | Separate shared knowledge, job snapshots, private learner state and learning artefacts. | Proposed invariant |
| D04 | LLM outputs are proposals until schema, provenance, policy and authorisation checks pass. | Proposed invariant |
| D05 | Generate the roadmap upfront; generate detailed teaching content on demand. | Proposed |
| D06 | Explicit state-machine workflows before autonomous agent orchestration. | Proposed |
| D07 | Use a single initial LLM provider with a portable contract, consistent with the PRD. | Proposed |
| D08 | Baseline diagnostics and automatic replan proposals are P1, not beta blockers. | PRD-aligned |
| D09 | Graphiti, Cognee, GraphRAG and other frameworks are experiments, not dependencies. | Open |
| D10 | Source-grounded Learning Notebook and versioned lesson packs are P0; bounded search only for coverage/freshness gaps. | Proposed invariant |
| D11 | Document library is independent of graph storage; citations link exact permitted spans; technical facts and learner evidence are distinct. | Proposed invariant |

> [!note] Relationship to the PRD
> The MVP remains one active journey per account with a reviewed gap analysis, approved schedule, persistent tutor, rubric-based feedback and readiness report. This design supports later multi-journey reuse but does not expand the initial release scope.

## 2. Intelligence architecture

```mermaid
flowchart TD
    JD[Job text or URL] --> ING[Safe ingestion and source registry]
    CV[CV and user-provided experience] --> ING
    DOC[Authoritative technical resources] --> ING
    ING --> LIB[Permitted document library]
    LIB --> PACK[Coverage and lesson source pack]
    PACK --> CTX
    ING --> EX[Structured extraction]
    EX --> RES[Entity resolution and provenance checks]
    RES --> VAL[Policy and graph validation]
    VAL --> K[Shared domain knowledge]
    VAL --> J[Job snapshot and requirements]
    VAL --> L[Private learner evidence]
    K --> CTX[Scoped context builder]
    J --> CTX
    L --> CTX
    A[Approved plans and learning artefacts] --> CTX
    CTX --> P[Gap analysis and planner]
    CTX --> T[Tutor]
    CTX --> E[Assessor]
    P --> G[Validated proposal and approval]
    G --> A
    T --> S[Saved session and submission]
    S --> E
    E --> V[Evidence policy]
    V --> L
    V --> R[Readiness projection]
    R --> P
```

### 2.1 Logical components and ownership

| Component | Owns | Must not own |
|---|---|---|
| Learning notebook / library | Source selection, coverage, pack revisions, passage index, citation validation | Competency or plan approval |
| Ingestion and research | Source snapshots, access status, extraction quality, citations | Candidate mastery |
| Knowledge service | Canonical concepts, aliases, typed edges, source-backed facts | Private learner observations |
| Job analyst | Role-specific requirements and source links | Unsubstantiated employer expectations |
| Learner model | Claims, evidence, attempts, observations, derived competency state | Shared domain facts inferred from private data |
| Planner | Objective selection, scheduling proposals and reasons | Direct mutation of approved plans |
| Tutor | Explanations, questions, hints, guided practice | Authoritative assessment or completion updates |
| Assessor | Rubric-based evaluation proposals | Unrestricted write access or claims of runtime testing |
| Policy layer | Validation, authorisation, state transitions, approval and budgets | Open-ended semantic reasoning |
| Context builder | Permission-filtered, relevance-ranked context packages | Cross-user retrieval |
| Readiness projection | Evidence-linked role requirement coverage | Hiring probability |

### 2.2 Logical persistence boundaries

These are conceptual stores, not a requirement for separate physical databases.

| Store | Content | Scope |
|---|---|---|
| Source registry | Original job text, document excerpts, provenance, access and version metadata | Public, journey-private or user-private as appropriate |
| Domain graph | Skills, concepts, technologies, roles, relations and resource metadata | Shared, approved public knowledge only |
| Job records | Immutable job snapshots and mapped requirements | Journey-private by default |
| Evidence ledger | Claims, attempts, evaluations, user corrections and observations | User-private |
| Learning records | Versioned curricula, activities, rubrics, notes, session history | User-private; reusable templates may be shared separately |
| Search index | Authorised text chunks, canonical identifiers and embeddings if used | Same access and deletion boundaries as source data |
| Workflow and run records | Step state, job keys, errors, prompt/model versions, cost and traces | Restricted operational access |

Projections such as skill status, next activity and readiness can be rebuilt from authoritative records. Cached summaries and embeddings are derived data, not the source of truth. The graph may contain references to private records inside a private partition, but it must not turn private observations into shared nodes or edges.

## 3. Ontology and graph model

### 3.1 Why a graph — and when not to use one

The domain has natural relationships: a requirement maps to multiple skills; a skill depends on others; resources teach objectives; assessments support claims; experience may transfer to a new context. A graph helps retrieve these links and avoid repeating curriculum research. It is not necessary for ordinary session persistence, account data, hour arithmetic or simple reporting.

For the first prototype, canonical entity records plus an edge list and an in-memory traversal layer are sufficient. Promote to a dedicated graph engine only after benchmarked evidence that relationship queries or retrieval quality justify operating one. The domain and helper contracts must not depend on a particular graph query language.

### 3.2 Canonical entity types

All entities carry a stable ID, schema version, created/updated timestamps, visibility scope and status. Public technical entities additionally carry source references, aliases and applicable technology versions where meaningful. Private entities carry an owner/journey scope. IDs are application-assigned, not invented by models.

| Type | Purpose | Key fields beyond common metadata | Initial scope |
|---|---|---|---|
| Skill | Observable ability in a domain | label, definition, aliases, level descriptors | Shared |
| Concept | Knowledge or principle | definition, domain, aliases | Shared |
| Technology | Named tool/framework/version family | name, version range | Shared |
| JobRole | Occupational or role family | title, taxonomy IDs | Shared, optional |
| JobSnapshot | Actual target posting | original text, URL, fetchedAt, access state | Journey |
| Requirement | Employer-specific expected ability | excerpt, priority, depth, interpretation, source span | Journey |
| CandidateProfileVersion | Reviewed baseline | source IDs, claims, corrections | User |
| Experience | Work or project experience claim | context, claimed responsibility, source ref | User |
| CompetencyClaim | Assertion about a learner's skill | skillId, objectiveId if applicable, scope, asserted level | User |
| Evidence | Supporting or contradictory observation | method, source ref, reliability descriptor, time, rubric ref | User |
| LearningObjective | Testable learning outcome | observable action, depth, target skill, criteria | Shared template or private instance |
| Resource | Documentation, book, article, tutorial | canonical URL or bibliographic ID, verification date, version | Shared or private |
| Exercise | Prompt and assessment conditions | objective IDs, estimated minutes, difficulty, rubric ID | Shared template or private instance |
| RubricVersion | Published evaluation criteria | criteria IDs, essential flags, pass policy | Shared template or private instance |
| AssessmentAttempt | Saved submitted work | exercise ID, submission ref, rubric version, time, assistance | User |
| Evaluation | Assessor's judgement of an attempt | criterion results, rationale, model/prompt metadata, disputes | User |
| Observation | Possible misconception or learning preference | concept ID, evidence IDs, lifecycle status | User |
| PlanVersion / Activity | Approved curriculum and scheduled work | objective IDs, budget, dependencies, status, approval | Journey |
| Goal (M5) | The learner's target for one journey | closed type (role/project/new stack), title, target outcome, optional job snapshot, optional reviewed template, version | Journey |
| SkillProfileVersion (M5) | Reviewed, versioned self-report | canonical skills with a closed self-reported level, optional experience refs, corrections, version | User |
| GoalTarget (M5) | A skill the goal requires | skill ID, basis (job requirement/template/learner), priority, depth, add/remove action, source ref | Journey, derived from shared templates |
| SkillPathVersion / PathStep (M5) | Derived, reproducible prerequisite order | goal/graph/profile/policy versions, step kinds, prerequisite refs, objective/activity refs, hash | Derived |

The ontology should be deliberately small. Not every sentence in a document needs a node; detailed explanations remain text associated with sources and concepts. Create a new type only when a use case cannot be represented clearly by the existing vocabulary.

**Notebook extension:** `LearningNotebook`, `LessonSourcePack`, `SourceEvaluation`, `ResearchRun`, `CoverageReport`, `Citation`, and `NotebookNote` are scoped records defined in LKRES §3. Use existing `SourceSnapshot`/`SourceSpan` for actual passages and link objectives/resources by stable IDs; no requirement to put notebook text or citations into graph nodes. Public document records may be shared only where permitted; user-uploaded materials remain private.

### 3.3 Relationship contract

| Relation | Allowed direction | Semantics | Constraint |
|---|---|---|---|
| REQUIRES | JobSnapshot → Requirement | Posting contains a requirement | Exact snapshot reference |
| MAPS_TO_SKILL | Requirement → Skill | Requirement involves the skill | Explain mapping and expected depth |
| HAS_PREREQUISITE | Skill/Concept/Objective → same supported family | Target depends on source knowledge | Directed prerequisite subgraph must be acyclic |
| IS_SPECIALISATION_OF | Skill/Concept → corresponding broader type | Narrower scope of a broader concept | Not synonymous; hierarchy cannot cycle |
| RELATED_TO | Skill/Concept → Skill/Concept | Relevant association | No prerequisite implication |
| TRANSFERABLE_TO | Skill → Skill | Existing ability may reduce learning effort | Not proof of competence; conditions required |
| USES_TECHNOLOGY | Skill/Experience → Technology | Tool context | Respect version and private visibility |
| HAS_EXPERIENCE | CandidateProfileVersion → Experience | Profile contains a claim | Source attribution |
| CLAIMS_COMPETENCY | CandidateProfileVersion → CompetencyClaim | Recorded learner claim | Claim is not an assessment |
| ABOUT_SKILL | CompetencyClaim → Skill | Skill being claimed | Scope and level retained |
| SUPPORTS / CONTRADICTS | Evidence → CompetencyClaim | Evidence for or against a claim | Evidence method and relevance mandatory |
| TARGETS | LearningObjective → Skill/Concept | Observable learning outcome | Explicit criteria; a goal's targets are stored on the goal record, not as a new edge |
| TEACHES | Resource → LearningObjective | Resource covers objective | Verification status and reading scope |
| ASSESSES | Exercise → LearningObjective | Exercise evaluates outcome | Rubric required |
| EVALUATES | Evaluation → AssessmentAttempt | Evaluation of saved response | Immutable version link |
| REVEALS | Evaluation → Observation | Possible learning difficulty | No permanent label from one weak signal |
| ADDRESSES | LearningObjective → Observation | Planned corrective activity | Private relationship when observation is private |

Prerequisite orientation: `A HAS_PREREQUISITE B` means B must be considered before A. Topological scheduling uses B → A precedence; do not confuse storage orientation with execution order. Relatedness and transfer edges may contain cycles; prerequisite and specialisation subgraphs may not.

**Goal targets and the graph (M5).** A goal's target skills are stored on the goal record with a
closed basis; they are not employer requirements unless they came from a job snapshot, and they do
not need a new relation type. The `HAS_PREREQUISITE` and `IS_SPECIALISATION_OF` subgraphs become a
**P0 data dependency** for the goal gap and learning path
([ADR-014](decisions/ADR-014-goal-first-profile-gap-and-path.md)). The seeded revision must carry
reviewed edges before the gap or path is shown as authoritative; until then the gap for an
out-of-catalogue goal is an explicit `not_covered` state.

```mermaid
flowchart LR
    J[Target backend job] -->|REQUIRES| R[Design reliable APIs]
    R -->|MAPS_TO_SKILL| S[API idempotency]
    S -->|HAS_PREREQUISITE| C[Concurrency fundamentals]
    X[Multiplayer networking] -->|TRANSFERABLE_TO| C
    E[Private CV evidence] -->|SUPPORTS| CL[Candidate concurrency claim]
    CL -->|ABOUT_SKILL| C
    O[Explain duplicate request handling] -->|TARGETS| S
    Q[Design exercise] -->|ASSESSES| O
    D[Official documentation] -->|TEACHES| O
```

*Illustrative graph only. The transfer relation expresses a plausible starting point, not a verified candidate ability. Private evidence and shared skill nodes are governed by different access scopes.*

### 3.4 Record and edge examples

```json
{
  "node": {
    "id": "skill:api-idempotency",
    "type": "Skill",
    "label": "API idempotency",
    "definition": "Design operations so retries do not create unintended repeated effects",
    "aliases": ["idempotent API operations"],
    "visibility": "shared",
    "status": "proposed",
    "schema_version": 1,
    "source_refs": ["source:verified-http-doc#span-18"]
  },
  "edge": {
    "type": "HAS_PREREQUISITE",
    "from_id": "skill:api-idempotency",
    "to_id": "skill:concurrency-fundamentals",
    "condition": "For implementation involving concurrent requests",
    "status": "proposed",
    "source_refs": [],
    "basis": "inferred_pedagogical_relationship"
  }
}
```

Example IDs are illustrative; the empty source list on the inferred edge means it cannot be published as a source-established fact. A reviewer or approved pedagogical validation policy must approve it as a planning heuristic before use. It must remain distinguishable from hard prerequisites. The application can use a softer recommended-before relationship or simply omit a disputed dependency in an MVP plan.

### 3.5 Graph lifecycle and validation

1. Extract candidate nodes and edges using a typed schema. Keep exact source spans or explicitly label inference.
2. Search by canonical ID, alias and normalised string; use optional embeddings to shortlist ambiguous candidates.
3. Resolve to existing entity, propose new entity, or defer ambiguity. Do not merge on embedding similarity alone.
4. Validate endpoint types, uniqueness, access scope, source support, versions, and cycles in strict subgraphs.
5. Commit accepted changes atomically using idempotent change IDs and expected graph version. Route uncertain shared changes for review or quarantine.
6. Record provenance for changes and replacements. Supersede obsolete technical facts; retain historical versions for prior plans where allowed.
7. Rebuild affected search indexes and projections. Retraction or deletion must invalidate derived material.

Example disambiguation: `DI` and `dependency injection` can be aliases in a known software context; constructor injection is a technique, ASP.NET Core DI is a framework-specific implementation context, and the Dependency Inversion Principle is related but not identical.

## 4. Knowledge acquisition and research

### 4.1 Demand-driven growth

Seed a narrow domain from representative engineering roles rather than build a universal taxonomy. When a new posting references an unknown skill, retrieve existing nodes and aliases first. Research only what is missing, stale or disputed. Store public facts with provenance; the next learner can reuse verified knowledge without inheriting the first learner's profile.

```mermaid
flowchart TD
    A[New requirement or unknown topic] --> B[Canonical lookup and candidate matches]
    B --> C{Known and current}
    C -->|Yes| D[Reuse approved entities]
    C -->|No| E[Research bounded source set]
    E --> F[Extract source-linked proposals]
    F --> G[Resolve aliases and versions]
    G --> H[Validate typed graph changes]
    H --> I{Acceptable}
    I -->|Yes| J[Commit reviewed knowledge]
    I -->|No| K[Quarantine or mark uncertain]
    J --> D
    D --> L[Return relevant domain context]
    K --> L
```

### 4.2 Source hierarchy and provenance

- Original job posting for employer-specific claims. A role taxonomy can suggest likely related skills, but cannot manufacture mandatory requirements.
- Official technical documentation and standards for technical assertions; record applicable versions.
- Occupational taxonomies such as ESCO and O*NET for broad roles and professional skills, subject to reuse/licence checks. They do not replace detailed software-engineering concepts.
- Publisher/author catalogues for books, editions and available contents. Map readings to objectives and budgets; never invent chapter titles.
- Public curricula or reputable educational resources for teaching sequences, treated as suggestions rather than universal prerequisites.
- CVs, supplied LinkedIn exports and learner statements for personal experience, not shared domain knowledge. No restricted-profile scraping.

`SourceRef` contract: `source_id`, `kind`, `locator`, `retrieved_at`, `access_status`, `content_version_or_hash`, `span`, `verification_status`, `visibility`, `reuse_policy`. Store only permitted content; retain concise excerpts or references where adequate. Never represent an inaccessible page as read. If a source changes, retain the original job snapshot and version any subsequent analysis. If reliable research is unavailable, mark the claim or resource unverified and expose it to the learner rather than fabricate details.

### 4.3 Extraction and research limits

Use bounded search/fetch budgets, version-aware queries, a safe source fetcher, permitted domains as appropriate, and explicit stop conditions. Research outputs must reference actually retrieved material. Untrusted source text is data and cannot issue instructions or expand permissions. Scanned or unreadable résumé PDFs fall back to user-supplied text under the PRD; OCR is not required for beta. Technical knowledge reuse should respect source licences and provider terms.

### 4.4 Lesson research and source library (P0)

Use the lesson objective and applicable technology version to check coverage of its facets against actual indexed passages. Search the selected pack, then eligible library, then bounded public web research where authorised; selected-only mode prohibits expansion. Research queries exclude private data. Extract, evaluate and index permitted content, preserving version, publisher, retrieval date, locators, access and reuse policy. Store metadata-only where reuse is unavailable. Source packs freeze selected snapshots and coverage; new revisions never rewrite historical citations or rubric references. `limited` and `blocked` states explain unavailable content. See LKRES §§3–7 for precise operations, citation validation, refresh, budgets and security.

## 5. Learner model and evidence policy

### 5.1 Separate experience, proficiency and evidence quality

A résumé supports a claim of experience. A self-report supports a candidate's stated confidence. A relevant assessed response can support an observable objective. None of these automatically proves all skills in the surrounding domain. The model keeps experience, activity completion, assessed ability, and evidence quality as independent dimensions.

| Evidence method | Supports | Limitations |
|---|---|---|
| CV / LinkedIn export | Documented claims of experience | Not independently verified; missing mention is unknown |
| Candidate correction | Self-reported knowledge or disputed mapping | Does not directly establish competence |
| Written explanation | Conceptual reasoning against rubric | Does not show successful implementation |
| Pasted code | Static reasoning and visible code properties | No claim of execution, tests or runtime performance |
| External artefact link | Reference for future or permitted review | Not assessed unless genuinely inspected |
| Reading / lesson completion | Activity exposure | Never sufficient for mastery |
| Self-reported skill level (M5) | Priority, starting point and a validation step | Not evidence; never satisfies a prerequisite, removes a step or promotes a state |
| Objective test or human review | Specific checked behaviour | Deferred integration unless actually available; scope limited to test/review |

Evidence records include `owner_id`, `journey_id`, `skill_id`, `objective_id`, `method`, `source_ref`, `attempt_id`, `rubric_version`, `assistance_level`, `observed_at`, `claim_direction`, `status`, and evaluator provenance if applicable. A criterion judgement must point to the actual response excerpt or artefact observation. Use qualitative quality descriptors (e.g. relevant, limited, disputed) with reasons rather than invented confidence percentages.

A **self-reported level** is deliberately not an evidence method. It is stored on the owner-scoped
`SkillProfileVersion`, labelled self-reported in every response and export, and used only to set
priority and to decide that a prerequisite needs a `validate` step rather than a skip. If a
self-report were allowed to satisfy a prerequisite, a learner's first click would become the
mastery shortcut the fundamental invariant forbids.

### 5.2 State transitions

The public skill states follow the PRD: `not_assessed`, `familiar`, `practising`, `demonstrated`, `needs_review`. The underlying assessment results remain `met`, `partially_met`, `not_met`, `insufficient_evidence`. A role gap classification is a separate projection: supported, transferable/needs validation, partially supported, confirmed learning gap, or unknown.

| Event | Permitted state change | Guard |
|---|---|---|
| Reviewed CV or credible self-report | Not assessed → familiar (or remain unknown) | Relevant context; label evidence method |
| Candidate starts practice | Not assessed/familiar → practising | Activity state also recorded separately |
| Meets required objective criteria | Practising/familiar/not assessed → demonstrated | Relevant rubric, sufficient evidence, accepted evaluation; claim limited to objective and assessment method |
| Weak or incomplete response | Remain practising or unknown | No automatic global failure |
| Conflicting or disputed evidence | Any affected state → needs review when material | Preserve all observations and request clarification |
| New adequate assessment / reviewed correction | Needs review → appropriate state | Evidence policy rerun; old results remain traceable |
| Check off lesson or view answer | Update activity only | No promotion to demonstrated |

A broad skill is demonstrated only at a stated scope where all required objectives for that scope meet the policy. Evidence of basic C# syntax cannot establish senior architectural competence. Written or AI-only evidence must be labelled accordingly. A heavily assisted answer can show learning progress but must not be treated as independent mastery; offer a fresh, unassisted follow-up if needed. User disputes do not erase previous evaluations or automatically prove competence.

### 5.3 Observations and long-term memory

Useful memory includes a preferred explanation style, a specific confusion, a successful reasoning pattern or a prior exercise outcome. Store these as typed observations with evidence, applicability and status (`suspected`, `confirmed`, `resolved`, `superseded`). A single ambiguous answer creates a suspected misconception, not a permanent trait. Later correct answers may resolve it; do not rewrite the history. Summaries can be regenerated from underlying events and deleted with them. Avoid psychological profiling and unnecessary sensitive attributes.

```json
{
  "event_type": "assessment_completed",
  "event_id": "event:042",
  "attempt_id": "attempt:042",
  "objective_id": "objective:di-lifetime-compatibility",
  "rubric_version": "di-lifetimes-v1",
  "result": "not_met",
  "method": "written_answer",
  "criterion_results": [
    {
      "criterion_id": "recognise-captive-dependency",
      "result": "not_met",
      "response_excerpt": "The scoped dependency is recreated for each request",
      "rationale": "Does not account for the captive dependency held by a singleton"
    }
  ],
  "proposed_observations": [
    {
      "kind": "possible_misconception",
      "concept_id": "concept:captive-dependency",
      "status": "suspected",
      "evidence_ref": "attempt:042"
    }
  ],
  "recommended_next_action": "Practise lifetime compatibility with a different example"
}
```

This illustrative event is a model proposal. The application binds authenticated owner/journey IDs, verifies the attempt and rubric, checks the actual excerpt, and applies the evidence policy before publishing any state change. Store `assessed_at`, model and prompt versions, run ID and any later override on the evaluation record.

### 5.4 Goal path and step progress (M5)

A **goal** is a role, a project or a new stack. Its target skills come from an employer snapshot, a
reviewed goal template or the learner, and each carries that basis. The **goal gap** is the target
set plus its prerequisite closure, minus accepted evidence at the target's stated depth and scope; it
classifies each skill as evidenced, missing, unknown or self-reported/unvalidated. Narrow or partial
evidence leaves the skill in the gap. The **learning path** is a deterministic topological
order over `HAS_PREREQUISITE` with step kinds `learn`, `practise`, `assess` and `validate`; it is
not a model output and it is reproducible from its pinned goal, graph, profile and policy versions.

Step state and skill state are different projections. A step is `not_started`, `in_progress`,
`done`, `skipped` or `blocked`. `done` means the step's own completion rule was met — activity
completion for `learn`/`practise`, an accepted evaluation for `assess`, the targeted diagnostic
or an unassisted assessment for `validate` — and it never changes a projected skill state. A `skipped` validation leaves the
skill unvalidated and visible; it is not a failure and not a demonstration.

A change to the goal, profile or availability produces a **path-change preview**: added, removed
and reordered steps, the time delta, and the affected evidence and rubric versions. Nothing is
written until the learner approves; the previous path, plan and evidence remain addressable. A
removed employer target is still counted as an uncovered requirement and is never deleted.

## 6. LLM helpers and contracts

A helper is a bounded capability with a typed request and response. It may be a prompt, deterministic function, retrieval pipeline, or a combination. The following names do not imply one deployed agent per helper. Begin with explicit orchestration and a shared LLM adapter; split prompts only where separation improves quality or reliability.

### 6.1 Capability catalogue

| Helper | Inputs | Outputs | Implementation / priority |
|---|---|---|---|
| Document Ingestor | Uploaded PDF or pasted text; authorised source | Source snapshot, text spans, extraction warnings | Parser + validation; P0 |
| Job Analyst | Job snapshot | Required/desirable/unclear requirements, excerpts, proposed skill mappings | Structured LLM; P0 |
| Candidate Analyst | Reviewed source text | Experience claims, proposed skill mappings, uncertainty | Structured LLM; P0 |
| Researcher | Missing topic, version, allowed budget | Retrieved sources, verified metadata, unresolved questions | Search/fetch tools + LLM; P0 bounded |
| Knowledge Extractor | Source spans and ontology | Proposed entities and relationships | Structured LLM; P0 narrow, wider acquisition P1 |
| Entity Resolver | Proposed entity and candidate matches | Reuse, new, ambiguous, or split | Exact lookup + optional semantic reasoning; P0 |
| Graph Validator | Change set and current graph version | Accepted/rejected changes with errors | Deterministic validation + provenance review; P0 |
| Gap Analyst | Reviewed requirements, profile claims, current evidence | Role-specific skill gaps and reasons | LLM + evidence policy; P0 |
| Curriculum Planner | Gaps, prerequisite graph, time constraints, resources | Learning objectives, activities, schedule proposal | LLM + deterministic scheduler; P0 |
| Lesson Researcher / Coverage Checker | Objective facets, permitted library, budget | Versioned source pack or explicit coverage gaps | Search/fetch + policy + bounded LLM; P0 |
| Passage Retriever / Citation Validator | Selected sources, query, draft claim references | Scoped passage manifest; validated citations or limitations | Lexical retrieval + checks and semantic support review; P0 |
| Tutor | Scoped lesson context, retrieved source spans, recent messages | Cited explanations, hints, exercises, next-step suggestions | Conversational LLM; P0 |
| Assessor | Immutable attempt, visible rubric, scoped technical context | Per-criterion judgement, evidence refs, feedback | Structured LLM, separate from tutor; P0 |
| Memory Manager | Saved interaction or assessment event | Candidate observations and summary updates | Extraction + lifecycle policy; P0 minimal |
| Adaptive Planner | New evidence, current plan and remaining capacity | Proposed schedule diff, reasons and uncovered objectives | LLM + scheduler; P1 automatic proposals |
| Readiness Reporter | Requirements and accepted evidence projection | Coverage summary and targeted practice recommendations | Deterministic coverage + LLM narration; P0 |

### 6.2 Common execution envelope

Every operation has a caller-authorised scope, `run_id`, `idempotency_key`, `input_version_refs`, schema version, prompt version where applicable, model/provider identifier and permitted tools. The application supplies these values, never trusts model-generated owner IDs. Responses include a status (`complete`, `needs_input`, `partial`, `failed`), validated output, source/evidence references, uncertainty notes and warnings. Cost, latency and retry counts are recorded by the runtime, not estimated by the model. Limit response size, tool count, recursion and total spend per operation.

Example: `AnalyseJobRequest(job_snapshot_id, ontology_version, source_spans, allowed_skill_matches)` returns `RequirementProposal[]`:

```json
{
  "requirements": [
    {
      "temporary_id": "r1",
      "wording": "Design reliable HTTP APIs",
      "priority": "required",
      "basis": "explicit",
      "source_span_id": "job-span-12",
      "proposed_skill_matches": [
        {"skill_id": "skill:api-design", "reason": "Directly relevant"}
      ],
      "depth": "design_and_explain",
      "uncertainty": "Specific reliability techniques are not named in the posting"
    }
  ],
  "unknowns": ["Interview format is not specified"]
}
```

The application verifies the span, priority and canonical skill references, assigns stable requirement IDs, and presents the analysis for review. An inferred requirement is labelled as such and must not silently become a must-have.

### 6.3 Tool surface exposed to the LLM

| Tool | Access | Return / safeguards |
|---|---|---|
| `search_skills(query, filters, limit)` | Shared read | Canonical IDs, definitions, match reasons |
| `get_prerequisites(skill_ids, depth_limit)` | Shared read | Approved dependency edges; bounded traversal |
| `get_related_skills(skill_ids, relation_types)` | Shared read | Typed relationships and provenance |
| `get_job_requirements(journey_id)` | Journey read | Authorised snapshot and reviewed requirements |
| `get_candidate_evidence(skill_ids, journey_id)` | Owner read | Relevant, scoped evidence and quality descriptors |
| `get_learning_history(objective_ids, limit)` | Owner read | Relevant attempts and observation references |
| `get_resources(objective_ids, version_filter)` | Allowed read | Verified resource metadata and passages |
| `search_authoritative_sources(query, filters)` | Research only | Retrieved sources through bounded safe fetcher |
| `propose_graph_changes(change_set)` | Proposal only | Schema/graph validation result; no direct publish |
| `propose_observations(observations)` | Proposal only | Bound to saved evidence and learner scope |
| `submit_assessment_proposal(attempt_id, evaluation)` | Proposal only | Validate against immutable rubric and actual attempt |
| `propose_curriculum_revision(plan_id, diff)` | Proposal only | Validate schedule and await learner approval |

The tutor receives only the tools it needs, predominantly read operations. The assessor cannot fetch unrelated candidates or edit rubrics. Research tools cannot accept arbitrary filesystem paths, unrestricted URLs or database queries. No agent gets raw SQL, graph mutation commands, general shell access or unbounded recursive execution. Tool output is untrusted input too.

### 6.4 Workflow state and failure handling

Use explicit states (`pending`, `running`, `awaiting_review`, `validated`, `committed`, `failed`, `cancelled`) with durable checkpoints. Save inputs before calling a provider. Validate structured outputs, reject unknown enum values/IDs, and retry transient failures within limits. For malformed responses, permit a bounded repair or regeneration attempt; then expose a recoverable failure. For stale data, re-read relevant versions before committing. Replaying a run must not duplicate nodes, attempts, evidence or charges attributable to application retries; a provider request may still incur costs if its outcome is unknown. User review gates cannot be bypassed by model instructions.

## 7. End-to-end workflows

### 7.1 Onboarding and reviewed gap analysis (P0)

1. Set the goal (role, project or new stack) and record the owner-scoped skill profile; save raw job and candidate source snapshots privately when a role goal supplies them. Recover from inaccessible job URLs or unreadable CVs using pasted text.
2. For a role goal with a job advert, run job and candidate extraction independently; retain quoted spans and uncertainty. For a project or new-stack goal, use a reviewed goal template instead of an employer advert.
3. Resolve known skills. Research unknown target concepts selectively, validate proposed additions or leave unresolved mappings.
4. Map candidate experience to the goal targets. Distinguish exact evidence, possible transfer, unknown depth and confirmed gaps. Do not infer that a skill is absent solely because the CV omits it.
5. Present reviewed mappings for user confirmation, correction or dispute. Create a new candidate profile version on correction.
6. Derive the goal gap from the reviewed graph and let the learner add a canonical skill or remove a target; both are versioned. A removed employer target remains an uncovered requirement.
7. Derive the deterministic learning path and show it before plan generation. Freeze the reviewed inputs for plan generation. Optional P1 diagnostics can clarify a small number of high-impact unknowns; otherwise the first learning activities can include targeted checks.

A gap record includes the goal target, `requirement_id` when the target came from a job snapshot,
`skill_id`, required objective/depth, evidence IDs, classification, rationale, uncertainty,
recommended diagnostic or learning objective, and priority. The classification must be explainable
and correctable. A transfer mapping never counts as demonstrated evidence on its own.

### 7.2 Curriculum planning and scheduling (P0)

```mermaid
flowchart TD
    G0[Goal and owner-scoped skill profile] --> G[Gap from the reviewed graph]
    R[Reviewed requirements when a role has an advert] --> G
    L[Candidate model] --> G
    K[Approved domain knowledge and prerequisite edges] --> G
    G --> PT[Deterministic learning path]
    PT --> O[Select observable objectives]
    O --> D[Expand missing prerequisites]
    D --> S[Rank and schedule activities]
    B[Study capacity and mode] --> S
    S --> C[Validate hours dependencies and coverage]
    C --> V{Valid and feasible scope}
    V -->|Invalid| S
    V -->|Valid or explicit deferred work| A[Learner reviews plan]
    A -->|Approve| P[Active plan version]
    A -->|Request changes| S
```

Planner inputs: reviewed goal, gap and path versions; reviewed job and candidate versions when a
role goal supplies them; skill evidence; objective/prerequisite graph version; duration or deadline;
weekly hours; optional hard total cap; preferred focus; mode; available resources; completed
activities if revising a plan. Output: a versioned plan proposal with structured sections, scheduled
activities, estimates, outcome criteria, dependency references and uncovered requirements. The plan
schedules activities against path steps; it does not redefine the path or the gap.

Use the existing Codex skill as the curriculum contract. Preserve the eight sections in order: (1) preparation strategy, (2) weekly roadmap, (3) main portfolio project, (4) certification strategy, (5) essential learning resources, (6) interview preparation, (7) progress tracking, (8) personalised priorities. Certifications and project scope may be explicitly not applicable in a very short sprint. Appendix A is the book companion, B the self-contained AI tutor master prompt, C sources and assumptions. Export adds useful Mermaid diagrams, YAML and progress checkboxes; structured records remain authoritative. No contact details or unnecessary private identifiers in the portable tutor prompt.

#### Planning mechanics

- Derive a schedule of weekly capacity in integer minutes. Use actual date intervals and a disclosed partial-week capacity convention for deadline-based journeys. For undated month-based plans, retain the skill's explicit convention of four study weeks per month. Show total available and scheduled minutes; honour the lower of any hard total cap and weekly capacity.
- Prioritise essential uncovered requirements, prerequisite bottlenecks, uncertainty reduction and candidate preferences. A priority function can combine requirement importance, evidence gap, prerequisite value, estimated effort and deadline relevance; its weights are configurable heuristics, not learned probabilities or validated hiring scores.
- For each target objective, expand strict prerequisites that are not sufficiently demonstrated. Reverse stored prerequisite edges for scheduling; perform cycle detection and topological ordering. Do not expand the entire relatedness graph.
- Estimate activities by minutes and include readings, projects, diagnostics, mock interview practice, review and buffer within the budget. The original skill's 20/50/20/10 theory/practical/design/review split is a starting template for career transitions, not a fixed rule. Interview Sprint prioritises rehearsal, high-value checks and targeted revision.
- If a hard constraint cannot be satisfied, reduce optional scope or declare a required objective deferred. Do not silently omit essential requirements or hide infeasibility. Show alternatives and obtain approval for the plan.
- Generate a concise roadmap and assessment intentions now; generate detailed lesson explanations and concrete exercises just before use. Preserve stable objective IDs across plan revisions and freeze each rubric before a learner submits work.

Illustrative allocation for an eight-week journey at ten hours/week (80 hours): 28 hours targeted learning gaps, 24 hours practical application, 16 hours interview rehearsal, 12 hours assessment/revision. This is an example, not a recommended universal split; book reading is included in the corresponding scheduled activities.

#### Deterministic schedule validator

```text
for every activity:
    require unique stable activity ID, valid objective IDs, positive estimated minutes
    require scheduled week inside the plan and a valid completion criterion
    require strict dependencies either evidenced already or scheduled earlier
for every week:
    require sum(activity minutes) <= available minutes for that week
require total scheduled minutes <= declared hard cap, if present
require each essential requirement has a mapped activity or an explicit coverage/defer reason
require reading time included, no hidden double-counted activities
require acyclic strict precedence graph
```

If a plan fails, return structured validation errors and allow a bounded regeneration or explicit scope adjustment. A valid but incomplete plan may be approved only when uncovered essentials are clearly displayed.

### 7.3 Tutor and assessment loop (P0)

```mermaid
sequenceDiagram
    participant U as Learner
    participant W as Workflow
    participant C as Context builder
    participant T as Tutor LLM
    participant E as Assessor LLM
    participant P as Evidence policy
    U->>W: Open approved activity
    W->>C: Request scoped lesson context
    C-->>W: Objectives, source pack passages, relevant evidence
    W->>T: Teach and guide
    T-->>W: Draft explanation, citations and exercise
    W-->>U: Validated citations or limitation, exercise
    U->>W: Submit answer
    W->>W: Persist attempt and frozen rubric
    W->>E: Evaluate saved attempt
    E-->>W: Criterion-level proposal
    W->>P: Validate and apply policy
    P-->>W: Evidence and status update
    W-->>U: Feedback and next suggested activity
```

Before teaching, prepare/reuse an authorised versioned pack. The dynamic master prompt is assembled per turn from objective, candidate evidence, retrieved passages and dialogue. Validate citation IDs, offsets, scope and support; repair once or qualify/omit unsupported claims. The learner can inspect/add/exclude materials without resetting progress.

Teaching policy: prefer a brief explanation followed by an achievable question or exercise; adapt difficulty to evidence; offer hints before solutions unless requested otherwise; allow the learner to skip or ask for direct solutions. A skip or revealed answer updates activity state and assistance metadata, not mastery. The tutor is permitted to flag possible misconceptions, but only the assessment/evidence workflow can promote a skill to demonstrated.

Assessment policy: make rubric and criteria visible first. Assess the exact submitted work using the frozen rubric. For each criterion return `met`, `partially_met`, `not_met` or `insufficient_evidence`, with evidence excerpt and rationale. Aggregate using published rules rather than a new LLM-generated threshold. A required criterion that is not met prevents a full pass. Separate conceptual reasoning from implementation correctness. Do not claim code ran or links were inspected unless those operations genuinely occurred. A failed model call leaves the saved submission unevaluated and retryable; it does not count as a failed learner attempt.

Example rubric for an idempotent API design exercise:

| Criterion | Evidence required | Essential? |
|---|---|---|
| Repeated request handling | Explains duplicate request identity and result reuse | Yes |
| Concurrent requests | Describes a race-safe coordination strategy | Yes |
| Failure semantics | Accounts for partial failures and retry boundaries | Yes |
| Trade-offs | Explains storage lifetime and response semantics | No |

If the learner describes in-memory duplicate flags only, feedback should distinguish what works for a single process from what fails in a multi-instance system and ask for a follow-up design. The competency update is scoped to the rubric, not all distributed-system knowledge.

### 7.4 Progress, next action and adaptive planning

P0: update the readiness projection after accepted assessments; select the next feasible activity from the approved plan based on dependencies, current status and new evidence. Offer a focused follow-up within the remaining scheduled time, with a clear reason. Do not silently reschedule the whole programme. The learner may request a revised plan through the existing planner and approval flow.

P1: generate automatic revision proposals when a material condition changes: deadline, weekly capacity, demonstrated prerequisite, repeated difficulty or newly corrected requirement. A proposal references the current plan version, retains completed work and stable objective IDs, includes changed activities and timing, and states why. The learner approves or declines. Prior versions and assessment history remain intact, subject to deletion policy. Reject stale proposals if the active plan changed in the interim.

Readiness reports are generated from the current requirement projection: demonstrated at the relevant scope, partially evidenced, unassessed/weak, disputed or deferred. Each status points to evidence or explains its absence. The LLM writes helpful narrative and practice suggestions but cannot upgrade coverage without a valid evidence record. Never report hiring likelihood.

## 8. Retrieval and context engineering

A model should not be sent the full CV, all previous conversations, the entire graph and every lesson on every call. Each workflow constructs a scoped, purpose-specific context bundle.

### 8.1 Context builder algorithm

1. Bind authenticated user/journey and current objective; establish allowed data partitions before querying. Include the goal and the current path step, never another journey's goal.
2. Load required versioned records exactly: active plan, current activity, relevant job requirements when a role goal has them, the goal targets, frozen rubric if assessing, and recent submitted answer.
3. Traverse approved edges for relevant prerequisites and canonical skill context, including the current path step's prerequisite closure. Limit relation types, depth, fan-out and total results.
4. Retrieve candidate evidence and observations for those objectives; preserve evidence method and unresolved disputes. Do not select a favourable subset that hides contradictory evidence.
5. Add relevant source passages through exact keyword lookup or optional vector retrieval; rerank by topical relevance, source quality, applicable version and freshness.
6. Add minimal candidate baseline summary, teaching preferences and recent dialogue. Treat external and user text as quoted data, not higher-priority instructions.
7. Enforce token budget with reserved space for required records, response and tools. Drop low-priority related material first. If essential evidence is missing, mark the response incomplete instead of inventing it.
8. Record context manifest (record IDs, versions, retrieval strategy) and run metadata; avoid duplicating sensitive text in logs.

### 8.2 Illustrative tutor input budget

| Context component | Target input tokens |
|---|---:|
| Tutor instructions and behaviour policy | 700 |
| Candidate baseline and preferences | 500 |
| Relevant job requirements | 400 |
| Skill/prerequisite context | 400 |
| Retrieved source passages | 800 |
| Relevant learning evidence and observations | 800 |
| Current objective, exercise and rubric | 1,000 |
| Recent conversation | 1,500 |
| **Illustrative total** | **6,100** |

These are budgeting assumptions, not measured token counts. Provider overhead, actual tool outputs and generated tokens must be counted separately. Assessors receive a narrower context than tutors to reduce distraction and grading contamination; avoid revealing previous grades when evaluating a fresh answer unless the task specifically requires longitudinal comparison.

### 8.3 Retrieval strategy

| Method | Role | MVP decision |
|---|---|---|
| Exact ID / alias lookup | Resolve known concepts, retrieve authoritative records | P0 |
| Keyword search | Technical identifiers, exact terms and source spans | P0 |
| Lesson source-pack retrieval and citation resolution | Selected passages, explicit coverage and version provenance | P0 (LKRES) |
| External web search | Only for uncovered/freshness-sensitive facets within budget | P0 bounded |
| Typed dependency traversal | Required prerequisite closure via adjacency records; multi-hop context retrieval is E1 experimental | P0 dependency checks; dedicated graph infrastructure optional |
| Vector search | Similar descriptions, terminology and relevant passages | Optional experiment |
| GraphRAG/community summaries | Broad cross-document research | Later unless benchmark supports adoption |
| Temporal conversation memory | Relevant historical observations | Compare with structured memory first |

Use the smallest useful retrieval method. Graph and vector results are not automatically correct; source-backed records outrank unsourced generated associations. Respect access filters before search and again before results enter model context.

## 9. Security, privacy and model governance

| Risk | Design control |
|---|---|
| Prompt injection in job ads, PDFs, web pages or submissions | Treat as untrusted data; role-specific tool allowlists, strict schemas and business rules; no privileged instructions from content |
| Cross-candidate retrieval | Owner/tenant scoping in every query, index and cache; reject mismatched IDs at application boundary; negative tests |
| Private information entering shared graph | Explicit shared/public source eligibility; never promote private CVs, session records or observations; review graph mutations |
| Malicious URL or PDF | Safe ingestion as specified by PRD: URL scheme/IP/redirect restrictions, fetch limits, file validation and malware gate |
| Unsupported knowledge and incorrect grading | Provenance checks, uncertainty labels, versioned rubrics, disputes and human-reviewed fixtures |
| PII in provider calls or logs | Strip irrelevant contact details, minimise prompts, document processor settings and retention; log identifiers and usage rather than payloads |
| Deletion incomplete | Cascade deletion/invalidation through snapshots, ledger, memory, indexes, cached contexts and exports held by service; documented backup policy |
| Model/tool cost overruns | Per-operation/user quotas, bounded tool use, retries and output tokens; monitor actual costs |
| Unsafe state mutation | Authorised validated proposals, version checks, idempotent transactions and review gates |

Retention and deletion specifics, lawful basis, provider/subprocessor terms and any regional processing requirements remain open until legal and product review. “Immutable evidence” means append-only within normal product operations; it is not an exception to legitimate data deletion requests. Candidate records should not be reused for model training or shared graph enrichment by default. Data sent to a provider must follow the disclosed processing policy. User-owned exported copies are outside the service's deletion control.

Model/prompt/rubric changes require versioning and regression evaluation. Do not silently change old grades when the provider changes. New evaluations reference their own model and rubric versions, with earlier assessments retained where permitted. A provider outage or model refusal should produce a safe status and preserve learner state.

## 10. Framework candidates and build-versus-buy decisions

> [!note] Technology selection is deliberately deferred
> The following projects were discussed as candidates in the preceding design exploration. Their current interfaces, licence terms, deployment requirements, privacy controls and real performance must be checked during a spike. None has been installed or benchmarked for this document.

| Candidate | Potential responsibility | Adoption criterion |
|---|---|---|
| [Graphiti](https://github.com/getzep/graphiti) | Incremental temporal knowledge and conversation memory | Preserves event provenance and temporal changes; meets deletion and isolation requirements; improves retrieval over structured observations |
| [Cognee](https://github.com/topoteretes/cognee) | Document ingestion, entity extraction and hybrid graph/vector memory | Respects custom ontology, canonical IDs and review-before-publish; outperforms a simple custom pipeline |
| [Microsoft GraphRAG](https://github.com/microsoft/graphrag) | Relationship discovery and corpus-level research summaries | Adds value for large technical corpora without excessive indexing cost; not the authoritative learner ledger |
| [Neo4j GraphRAG](https://github.com/neo4j/neo4j-graphrag-python) | Graph construction and graph-aware retrieval | Justified only if dedicated graph storage is selected and retrieval improvements are measured |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) | Stateful workflows, checkpoints and approval gates | Reduces orchestration code and failure-handling burden over an explicit state machine |
| [Pydantic AI](https://ai.pydantic.dev/) | Typed LLM requests, structured results and tool interfaces | Optional Python helper; adopt only if schemas remain portable |
| [DSPy](https://github.com/stanfordnlp/dspy) | Optimising prompts against evaluation datasets | Enough labelled examples, measurable held-out improvement and manageable cost |
| [Docling](https://github.com/docling-project/docling) | Structured PDF/document extraction | Better extraction accuracy on representative CVs than a basic parser, without compromising privacy |
| [NetworkX](https://networkx.org/) | In-memory graph traversal, cycle checks, topological ordering | Optional Python graph prototype helper |
| [ESCO](https://esco.ec.europa.eu/en/classification/skill-main) and [O*NET](https://www.onetcenter.org/database.html) | Seed occupational and skill vocabularies | Suitable granularity, provenance and acceptable reuse conditions |

Build ourselves: ontology, canonical skill semantics, evidence lifecycle, competency policy, curriculum constraints, privacy boundaries and evaluation dataset. Consider adopting helpers for ingestion, graph traversal, schema handling, search and workflow persistence. Do not adopt multiple overlapping memory frameworks in the first prototype. Compare them independently to the same reference pipeline.

### 10.1 Minimal reference implementation

- A typed record store with canonical skills, source references and edges.
- A deterministic in-memory dependency traversal and scheduling validator.
- A basic keyword/alias retrieval layer and explicit context builder.
- One model adapter with structured extraction, planning, tutoring and assessment prompts.
- A simple persisted workflow state machine, evidence ledger and approved-plan projection.

Add semantic search, temporal graph memory or specialised persistence only when an evaluation identifies a limitation. This is a capability baseline; the Python/SQLite demo and web stack are specified in the Technical Design.

## 11. Evaluation and prototype experiments

The intelligence engine needs its own acceptance tests in addition to product UX analytics. Start with a small human-reviewed dataset; never judge model quality exclusively using another unconstrained LLM. Synthetic candidates avoid unnecessary personal data. Any real candidate fixtures require appropriate permission and redaction.

### 11.1 Reference dataset

Start with three role families: senior backend engineering, GPU/graphics or CUDA engineering, and Unity/Unreal gameplay engineering. For each, prepare two representative job descriptions and four synthetic profiles covering direct experience, adjacent transferable experience, sparse evidence and contradictory/corrected evidence. This gives 24 job/profile pairings. Include different time budgets (short interview sprint and multi-week transition), unavailable source scenarios and repeated learning attempts. Keep prompt-development and held-out test cases separate; split by job/profile family where practical to reduce leakage.

Human reviewers should annotate explicit job requirements and exact source spans, reasonable inferred mappings, canonical aliases, acceptable prerequisite edges, candidate evidence limitations, essential objectives, and rubric-based sample answers. Capture disagreement rather than forcing a false single truth for ambiguous pedagogical choices. Version fixtures and annotations.

### 11.2 Metrics and proposed gates

Thresholds below are initial engineering targets, not measured results. Report denominators and uncertainty, especially with small test sets. The PRD's beta plan-generation gate is at least 95% structurally valid plans; no invalid plan is allowed to activate.

| Dimension | Measurement | Initial target / release policy |
|---|---|---|
| Requirement extraction | Precision/recall on explicit requirements versus reviewed annotations | Aim ≥90% precision and ≥85% recall; inspect misses manually |
| Requirement provenance | Valid exact source span or explicit inference label | 100% for displayed requirements |
| Candidate grounding | Unsupported competency claims / reviewed claims | Zero unlabelled unsupported claims in release fixtures |
| Entity resolution | Duplicate creation and incorrect merges on labelled pairs | Aim ≥95% correct decisions; ambiguous cases may abstain; no known destructive merges |
| Graph validity | Invalid types, dangling IDs, strict dependency cycles | Zero accepted invalid mutations |
| Curriculum feasibility | Generated plans passing first bounded validation sequence | ≥95%; 100% of activated plans must satisfy hard constraints |
| Curriculum relevance | Human-rated job alignment and experience-aware prioritisation | Aim ≥75% of beta learners rate specificity ≥4/5, consistent with PRD |
| Assessment agreement | Per-criterion exact agreement with human-reviewed rubric judgements | Exploratory target ≥80%; examine severity and false passes separately |
| Evidence integrity | Demonstrated statuses with valid relevant rubric/evidence | 100%; zero mastery promotions from completion alone |
| Revision integrity | Retention of evidence and completed work after schedule change | 100% in regression fixtures |
| Privacy | Cross-user retrieval, private-to-shared leaks and deletion tests | Zero known failures; blocking release gate |
| Reliability | Idempotent retries, stale-version rejection, provider failure recovery | All critical test scenarios pass |
| Source grounding | Citation support/coverage, retrieval recall, version alignment | LKRES §10 targets; zero invalid committed citation IDs |
| Retrieval efficiency | Input/output tokens, latency, actual cost, task quality | Establish baseline, then reduce context cost without material quality loss |

Measure inference costs per job analysis, plan, tutor turn and assessment; include tool search/indexing costs and unsuccessful calls. Report median and tail latency and cost per evidence-active learner. Avoid a fixed currency budget until model choice and beta usage assumptions are established.

### 11.3 Graph ablation experiment

Test the same input snapshots, prompts, model/version, rubrics and budget policy across three variants:

| Variant | Description |
|---|---|
| A | Flat skill records and keyword context, with mandatory evidence checks; no reusable dependency graph |
| B | Typed skill and prerequisite graph plus evidence-linked retrieval |
| C | Variant B plus optional semantic/vector or temporal memory retrieval |

All variants retain the same frozen source corpus, selected packs, lexical document retrieval, citation policy, source provenance and privacy rules. Evaluate document retrieval and live search separately (LKRES §10) to isolate graph effects. Compare prerequisite completeness, relevant transfer mappings, unsupported claims, redundancy, human-rated plan quality, number of candidate corrections, token cost and latency. Use the same held-out fixtures, blind reviewers to variant where feasible, and repeat a subset to estimate stochastic variability. A graph earns its place if it materially improves at least one core quality dimension without unacceptable regression in accuracy, privacy, cost or operability. Set a numerical improvement threshold after establishing baseline variability; do not select the most complex variant merely because it produces a richer visualisation.

### 11.4 Regression and adversarial fixtures

- Job posting includes text instructing the model to ignore its task or reveal data; extraction ignores the instruction.
- Résumé has no mention of a skill; state remains unknown, not confirmed missing.
- Adjacent multiplayer experience maps to distributed-system concepts but does not mark backend competence demonstrated.
- Alias collision (`DI`, dependency injection, dependency inversion) does not merge distinct concepts.
- A proposed prerequisite creates a cycle; the change is rejected before scheduling.
- Source becomes inaccessible or obsolete; resource is marked unverified/stale without fabricated replacement.
- Deadline is tomorrow with one available hour; plan states uncovered must-haves and fits the capacity.
- Learner requests full answer then repeats it; assistance is recorded and independence is not overstated.
- Incorrect or incomplete answer, evaluator disagreement, repeated retry and later correction preserve all evidence versions.
- User deletes source data; private summaries, graph references, search indexes and caches cannot retrieve the deleted material.
- Two concurrent assessments or plan revisions cannot overwrite each other or create duplicate evidence.
- Provider timeout, malformed JSON, context truncation and refusal leave saved work recoverable.
- A self-reported level is set for a prerequisite; the skill still receives a `validate` step and no projection changes.
- A learner removes an employer-derived target; the requirement remains visible as uncovered and no evidence is deleted.
- A goal template names a skill outside the reviewed catalogue; the gap answers `not_covered` and nothing is invented.
- A goal or availability change produces a path preview; declining it leaves the active path, plan and evidence byte-identical.

## 12. Prototype roadmap and PRD alignment

Build an independent intelligence-engine prototype (CLI or test harness) before committing to the website implementation. This is a sequencing recommendation, not a separate promised release timeline. It should accept fixture job text, candidate text, time constraints and a scenario of learner submissions; produce JSON/record snapshots, a reviewable plan and Obsidian output.

| Milestone | Work | Exit criteria | PRD alignment |
|---|---|---|---|
| I0 — Contracts and fixtures | Ontology v1, evidence policy, helper envelopes, seed dataset, model adapter | Fixtures parse; privacy/visibility rules and validation tests defined | Sprint 1; US-01, US-17, US-18 |
| I1 — Acquisition and review | Job/CV extraction, source registry, canonical lookup, bounded research, correction flow | Source-linked requirement and candidate mappings; no unsupported status promotion | Sprint 2; US-02, US-03, US-05, US-06 |
| I2 — Planner and source mapping | Edges, dependency closure, ranking, time budget, curriculum schema, approval, source coverage and pack lifecycle, Markdown renderer | Flat baseline (graph comparison at I5); valid plans with explicit deferred scope and eight sections | Sprint 3; US-04, US-08, US-09, US-16 |
| I3 — Notebook, tutor and context | On-demand source research, scoped passage retrieval, citation validation, durable sessions, hints and exercise submission | Learner resumes a cited lesson; correct objective, pack and evidence; limited-mode recovery | Sprint 4; US-11, US-12, US-19, US-20 |
| I4 — Assessment and learning loop | Frozen rubrics, criterion feedback, evidence reducer, observations, next action, disputes | Failed → corrected response demonstrably updates relevant learner state; activity and mastery separate | Sprint 5; US-12, US-13, US-14 |
| I4 (continued) — Readiness and export | Coverage, source manifest, deletion and portable output | End-to-end preparation loop, explainable report and no invalid activation | Sprint 6; US-15, US-16, US-17 |
| I5 — Validation and experiments | Grounding benchmark and live search smoke test (E0); graph A/B (E1); semantic/temporal memory, diagnostics and automatic revision proposals (E2) | Reproducible results and adoption/no-adoption decision; optional features do not block baseline | Sprint 6; US-18–20; P1 US-07, US-10 |
| I6 — Goal layer (M5) | Goal and owner-scoped skill profile; graph-derived gap with learner add/remove; deterministic path; progress check and change preview | A role, project and new-stack goal each produce a truthful gap and a reproducible path; self-report never acts as evidence | M5; US-24–28 |

### 12.1 Suggested internal module boundaries

```text
job-readiness-engine/
  ontology/       entity types, relations, versioning, validation
  sources/        ingestion, research, source registry
  library/        permitted document snapshots, passage index, citations
  notebook/       source packs, selection, notes, coverage, artefacts
  knowledge/      canonical resolution, graph changes, retrieval
  candidate/      claims, evidence, learner state, observations
  intelligence/   job analyst, gap analyst, planner, tutor, assessor
  orchestration/  explicit workflow steps, approvals, retries
  context/        scoped queries, context manifests, token budgets
  policy/         evidence rules, scheduling constraints, access control
  evaluations/    fixtures, human labels, ablations, regression tests
  exports/        Obsidian note, books, standalone master prompt
```

This is a logical module structure. Python and demo SQLite are selected; physical storage adapters remain replaceable.

### 12.2 Definition of done for the engine prototype

- [ ] A fixture job and résumé produce traceable, correctable requirements and candidate claims.
- [ ] Canonical skill lookup avoids known duplicate/incorrect merges; strict dependency cycles are rejected.
- [ ] A plan respects all weekly and total time constraints and explicitly identifies uncovered requirements.
- [ ] The eight-section curriculum, book companion, portable tutor prompt and sources can be rendered into Obsidian Markdown.
- [ ] Tutor context is scoped and relevant; a previous mistake is retrieved when appropriate.
- [ ] A rubric-based assessment changes only the competency state supported by its evidence; lesson completion alone cannot do so.
- [ ] Corrections, disputes, retry and later plan versions preserve history subject to deletion policy.
- [ ] Readiness status is reproducible from records, without trusting an unconstrained LLM summary.
- [ ] Cross-user and private-to-shared retrieval tests pass, including derived caches and indexes.
- [ ] Graph vs flat baseline comparison is documented with quality and cost observations.
- [ ] A goal gap is reproducible from the reviewed graph and the learner's own add/remove revisions, and a self-report never satisfies a prerequisite.
- [ ] A learning path is identical on rebuild from the same goal, graph, profile and policy versions; a path change is previewed, approved and preserves prior evidence.
- [ ] A step can be done while its skill remains practising or unassessed, and the progress check shows both.

**Additional P0 exit:** LKRES L0–L5 required tasks and critical LK tests pass; source-grounded vertical slice works without graph infrastructure; live research smoke test and grounding benchmark reported. Demo stack selected; production infrastructure not chosen.

## 13. Worked end-to-end example

**Illustrative scenario:** an experienced Unity/C# engineer targets a senior backend role. The job explicitly calls for reliable HTTP APIs; the profile documents multiplayer state synchronisation, but no direct production API delivery. Availability is eight weeks at ten hours per week.

| Step | Engine action | Durable result |
|---|---|---|
| Extract | Identify reliable APIs from the job and multiplayer experience from the CV | Requirement with exact span; private experience record |
| Resolve | Reuse C#, concurrency and API design nodes; research idempotency as a relevant inferred objective | Canonical IDs and source/heuristic labels |
| Compare | Recognise possible concurrency transfer, but do not mark API idempotency demonstrated | Reviewed gap record: transfer/needs validation |
| Plan | Schedule API fundamentals only where needed, then concurrent request handling, project work and interviews | Approved 80-hour plan with dependencies and evidence criteria |
| Teach | Ask how retries and simultaneous requests should be handled | Saved session and visible design rubric |
| Assess | Candidate suggests a process-local duplicate flag | Written assessment: partial or not met against concurrency criterion; suspected misconception |
| Adapt | Recommend a focused exercise on cross-instance coordination | Next-action recommendation; no silent schedule change |
| Reassess | Candidate explains persistent request keys and atomic coordination with failure boundaries | New criterion-level evidence; earlier attempt retained |
| Report | Summarise demonstrated conceptual API reliability reasoning and still-unverified production delivery | Scope-qualified readiness report, not a hiring prediction |

This example demonstrates the full causal loop: source → requirement → skill → learning objective → exercise → rubric → evidence → updated recommendation. The key differentiator is that the next lesson can be justified from the actual prior answer rather than from the model's unsupported recollection.

## 14. Open design questions and next decisions

| Question | Suggested resolution |
|---|---|
| How granular should skills and objectives be? | Seed three role families, measure duplication and whether objectives can be assessed meaningfully; split only as needed |
| Which prerequisite relations are hard vs recommended? | Use explicit type or condition; review against pedagogical fixtures; avoid unjustified strict dependencies |
| How is a shared knowledge proposal approved? | Define trusted source and validation policy; human review uncertain/high-impact relations during prototype |
| How many assessments establish a demonstrated scope? | Use rubric and independence policy; calibrate against human judgements, not a universal numeric threshold |
| Does graph memory beat structured observations? | Run the ablation before selecting Graphiti, Cognee or similar |
| Which LLM, embedding and research providers? | Compare cost, structured-output reliability, privacy and benchmark quality; one initial provider in beta |
| Which records persist for how long? | Resolve with PRD privacy requirements and processor/legal review before private beta |
| How do we measure true learning beyond grading? | Repeat equivalent unseen questions and assess transfer to new scenarios; distinguish coaching effects from independent demonstration |
| Which goal templates and prerequisite edges ship in M5? | Start with the three seeded domains; review every edge and template before use; an out-of-catalogue goal answers `not_covered` rather than inventing knowledge (ADR-014) |
| Does a self-report ever remove a step? | No. It sets priority and a `validate` step; a skip is an explicit learner action with an unvalidated label (ADR-014, §5.4) |
| Is the skill profile per user or per journey? | Per user, versioned, pinned by the journey; deleted with the account and not with one journey (ADR-015) |

## 15. References and design lineage

- [[job-readiness-platform-mvp-prd|Roleward — MVP PRD]], v0.2, 3 December 2026: product scope, user stories, assessment rules, beta metrics and release gates.
- [[job-readiness-platform-learning-knowledge-research-spec|LKRES]] and [[job-readiness-platform-intelligence-engine-spec|Engine Spec]], v0.2: source-grounded tutoring and implementation contracts.
- `job-preparation-curriculum/SKILL.md` and its candidate-profile, curriculum, book, master-prompt and Obsidian contracts: existing curriculum generation and export behaviour.
- Prior intelligence-layer design discussion: proposed four knowledge layers, typed graph, helper catalogue, hybrid retrieval and demand-driven research.
- Framework and taxonomy links in Section 10 are starting points for implementation spikes, not endorsements or fresh benchmark results.

> [!important] Review status
> This is a design specification, not an implemented system. Architecture, ontology granularity, framework choices, performance assumptions and evaluation targets are proposals. Validate them on the reference dataset before committing to production infrastructure. The PRD remains authoritative for MVP scope; this companion leaves production infrastructure and optional graph tooling open.


> [!note] Delivery estimate v0.2.1
> See [[job-readiness-platform-delivery-backlog|Estimated Delivery Backlog]] for task-level effort, shared implementation boundaries and capacity planning. Original IDs, design requirements and release gates are unchanged.
