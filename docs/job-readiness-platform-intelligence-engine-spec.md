---
title: Roleward — Intelligence Engine Prototype Specification
aliases:
  - Job Readiness Engine Spec
  - Intelligence Prototype Specification
version: "0.3"
status: Proposed for implementation review
companions:
  - '[[job-readiness-platform-mvp-prd]]'
  - '[[job-readiness-platform-intelligence-design]]'
tags:
  - job-readiness
  - intelligence-engine
  - prototype
---

# Roleward — Intelligence Engine Prototype Specification

> [!note] Roleward v0.3 implementation baseline
> [[roleward-technical-design|Technical Design]] fixes the demo stack (Python engine, FastAPI, React/TypeScript/Vite, SQLite and OpenAI-compatible Chat Completions). All existing scope, story/test IDs, evidence policies and release gates remain in force. The CLI is a developer harness, not a required learner interface. Production infrastructure, search vendor and exact model/endpoint remain open.

> [!abstract] Build objective
> Build a standalone, testable intelligence engine that turns a job description and candidate evidence into a reviewed gap analysis, a feasible learning plan, contextual lessons, rubric-based assessments and an evidence-linked readiness report. Determine experimentally whether a knowledge graph and semantic/temporal memory improve the results enough to justify their complexity. The standalone Python engine must remain independent of FastAPI and React; the web UI is the user-facing interface, and SQLite is the demo store. Production database selection remains open.

**Version:** 0.3 · **Status:** Proposed implementation specification · **Companions:** [[job-readiness-platform-mvp-prd|MVP PRD]] and [[job-readiness-platform-intelligence-design|Intelligence Design Document (IDD)]]

> [!note] v0.2 alignment
> [[job-readiness-platform-learning-knowledge-research-spec|LKRES]] is normative for source discovery, packs, citation contracts and grounding tests. E0 includes a source-grounded notebook with lexical retrieval and bounded live research; E1 graph and E2 semantic memory remain separate experiments. The demo stack is selected in [[roleward-technical-design|Technical Design]]; E1/E2 remain optional.

## 1. Purpose, scope and release boundary

The PRD describes what a learner must be able to do; the IDD defines the intelligence architecture and its policies. This specification defines what to implement and how to test it. It is the contract for a Python reference engine, a developer-only CLI/test harness and web-facing application adapter, not a production technical design. Where this document adds numeric limits or rules, they are prototype defaults subject to review; the PRD and IDD govern the product's release scope.

### 1.1 Prototype outcome

A developer should be able to start with a clean workspace, submit a synthetic résumé and job advert, inspect and correct requirements and candidate claims, approve a generated plan, begin a lesson, submit an answer, receive feedback, submit a revised answer, inspect the resulting competency evidence, and export the journey. Restarting the process should not lose state. Replaying the same operation should not create duplicate evidence. The same scenario must run against a non-graph baseline and graph-enabled retrieval without changing the public operation contracts.

The engine must be useful without a graph database. The graph experiment is about knowledge representation and retrieval quality, not about selecting a database brand.

| Priority | Scope | Deliverable |
|---|---|---|
| E0 — required reference engine | Ingestion, typed extraction, review, planning, notebook/source research, cited tutoring, assessment, evidence, readiness, export, replay and evaluation | Complete vertical slice with baseline retrieval |
| E1 — required architecture experiment | Typed relation storage, prerequisite traversal, graph retrieval, comparison with E0 | Reproducible A/B benchmark and decision record |
| E2 — optional experiment | Semantic retrieval, temporal memory, alternative extraction frameworks, automatic revision proposal | Measured incremental improvement, not a prerequisite to E0 |
| Deferred production work | UI, account management, billing, deployment, external integrations, live voice, code execution | Separate application/TDD work |

E0/E1/E2 are engine delivery priorities, not a change to PRD P0/P1/P2. In particular, standalone baseline diagnostics and automatic plan replanning remain product P1 (US-07 and US-10). A manual review/approval and next-activity recommendation are core. The export is a P0 product capability; the engine must not depend on an external tutor service to operate.

### 1.2 Design constraints

- Model output is never authoritative state until validated. Preserve uncertainty and abstention.
- Candidate source claims, assessed ability, assistance and activity completion are distinct. CV omissions are unknown, not negative evidence.
- Shared domain knowledge never contains private learner facts. Private overlays reference canonical shared IDs, not vice versa.
- Plans and attempts are immutable versions; corrections and supersessions retain history subject to deletion policy.
- Use real source spans or explicitly label inference. A job-specific employer claim must come from the actual job text or a user correction.
- Do not predict hiring, certify competence, claim execution of pasted code, or collect inaccessible LinkedIn data.
- Keep the existing curriculum skill's eight sections and embedded book, tutor and provenance appendices in exports.

## 2. Engine architecture and execution model

```mermaid
flowchart TD
    CLI[CLI or test harness] --> APP[Engine operation facade]
    APP --> WF[Explicit workflow runner]
    WF --> CTX[Context builder]
    CTX --> RET[Knowledge and memory retrieval interface]
    WF --> NB[Notebook and source packs]
    NB --> LIB[Permitted passage library]
    LIB --> CTX
    NB --> SEARCH[Bounded search and extraction]
    RET --> BASE[Flat baseline]
    RET --> GRAPH[Typed graph adapter]
    RET --> SEM[Optional semantic and temporal adapter]
    WF --> LLM[Model gateway]
    WF --> PURE[Deterministic policy and scheduler]
    LLM --> PROP[Typed proposals]
    PROP --> PURE
    PURE --> STORE[Authoritative versioned records]
    STORE --> CTX
    STORE --> OUT[Readiness and Markdown export]
    WF --> TRACE[Redacted run traces]
    TRACE --> EVAL[Evaluation harness]
```

A helper is a typed operation, not necessarily a separate agent or model call. Use an explicit sequence of steps first; add orchestration frameworks only if durable workflow state, branching and recovery become burdensome. The model gateway handles provider capabilities, token usage, response decoding and bounded retries. The workflow runner controls permissions, input versions, approvals and commits. A scripted fake model implements the same interface for deterministic tests. Live-model evaluation is separate.

### 2.1 Responsibility map

| Module | Owns | Boundary |
|---|---|---|
| `sources` | Immutable source snapshots, parsers, source spans, safe research adapter | No competency inference |
| `library` / `notebook` | Indexed permitted passages, coverage, pack versions, selections and citation validation | No competency promotion; LKRES contracts |
| `knowledge` | Canonical IDs, aliases, typed relations, proposal validation | No private-to-shared publishing |
| `profiles` | Extracted claims, reviewed profile versions, corrections | Not a mastery ledger |
| `requirements` | Job-specific requirements and candidate gap mappings | No inferred mandatory requirements |
| `planning` | Objective selection, activity candidates, deterministic schedule, revisions | No activation without approval |
| `learning` | Materialised lessons, rubrics, sessions and submissions | No direct skill promotion |
| `assessment` | Structured evaluation proposals and validated evidence | No unrestricted data access |
| `progress` | Rebuildable competency and requirement projections, next action | No untraceable model-generated score |
| `context` | Scoped retrieval, ranking, token budgets, context manifests | No cross-owner retrieval |
| `runtime` | Workflow state, authorisation, idempotency, model adapter, quotas | No unrestricted model tools |
| `evaluation` | Fixtures, metrics, comparison and regression reports | No tuning against held-out answers |
| `exports` | Deterministic rendering from approved records | No new factual claims |

### 2.2 Engine facade and persistence adapters

Expose commands as functions callable by another application. A CLI is only one adapter. Logical interfaces (not language-specific signatures):

```text
Engine.execute(operation, authenticatedScope, input, options) -> OperationResult
ModelGateway.generate(task, context, outputSchema, limits) -> ModelResult
ModelGateway.stream(task, context, limits) -> TutorStream
SourceReader.read(approvedLocator, limits) -> SourceSnapshot
Retrieval.search(scope, query, filters, limit) -> RankedReferences
Retrieval.expand(scope, seedIds, relationTypes, depth, limit) -> RelatedReferences
RecordStore.read(scope, id, version?) -> Record
RecordStore.commit(scope, changeSet, expectedVersions, idempotencyKey) -> CommitReceipt
Projection.rebuild(scope, eventWatermark) -> ProjectionVersion
```

A transaction-capable local store or atomic snapshot/journal mechanism is sufficient for the reference engine. JSON fixtures and JSONL traces are exchange formats, not an instruction to use unprotected append-only files in production. All adapters must pass scope, versioning, deletion and atomicity tests. For an offline CLI use explicit synthetic actor contexts and test isolation; production authentication is an application dependency, not solved by a CLI `--owner` flag.

## 3. Canonical contracts and storage

### 3.1 Record catalogue

All authoritative records have an application-assigned ID, schema version, timestamps, scope and version where applicable. Source IDs and offsets are server-generated; model-proposed temporary IDs never become canonical directly. Owner and journey scope come from the authorised invocation, not JSON generated by the model.

| Record | Minimum payload and invariants |
|---|---|
| SourceSnapshot | kind, locator, access status, content hash, normalised text or permitted excerpt, retrieval time, reuse policy; immutable version |
| LearningNotebook / LessonSourcePack | journey scope, selection, objective/activity versions, immutable source versions, coverage and pack status |
| SourceEvaluation / ResearchRun / CoverageReport | authority, rights, version, public-safe queries, budget and facet support |
| Citation / NotebookNote | exact retrieved snapshot/span and claim, support validation; private notes are not evidence |
| SourceSpan | source snapshot ID, start/end offsets, exact excerpt, optional page; valid against normalised text |
| Skill / Concept / Technology | label, definition, aliases, domain, applicability/version, source refs, status; canonical shared IDs |
| Relation | type, from/to IDs, applicability, basis, status, source refs; valid typed endpoints |
| JobSnapshot / Requirement | source snapshot, exact excerpt/span, priority, basis, target depth, mapped skills, review state |
| CandidateProfileVersion / Experience | source refs, claimed responsibilities, context, claimed skills, review/correction history |
| CompetencyClaim / Evidence | subject skill/objective, scope, method, direction, quality, evidence refs, assistance, status, rubric/model provenance if assessed |
| GapRecord | requirement and objective IDs, candidate evidence IDs, classification, rationale, unknowns, review status |
| LearningObjective | target skill, observable action, context/depth, evidence criteria, version |
| Resource / Exercise | verified or unverified metadata, linked objectives, effort, applicability; exercises have rubric references |
| PlanVersion / Activity | input versions, weeks, integer-minute capacities, objective IDs, activity dependencies, omissions, schedule, approval state |
| Rubric / Lesson | objective, criterion IDs, critical criteria, allowed assistance, visible instructions, content version and source refs |
| StudySession / AssessmentAttempt | owner/journey, plan/activity/lesson versions, user messages or response, assistance history, submitted timestamp; attempts immutable |
| Evaluation / Observation | rubric outcomes, response spans, reasons, candidate-specific observation and status, overrides/supersession |
| ProgressProjection / ReadinessReport | event watermark, policy version, relevant record versions, coverage and supporting evidence IDs |
| Goal / GoalTarget (M5) | journey scope, closed goal type (role/project/new stack), title, target outcome, optional job snapshot and reviewed template; target skills with basis, priority, depth and learner add/remove revision |
| SkillProfileVersion (M5) | owner scope, version, canonical skills with a closed self-reported level, optional experience refs, corrections; never evidence, never a projected state, and separate from the source-backed CandidateProfileVersion |
| SkillPathVersion / PathStep (M5) | derived; goal, graph, profile and policy versions; deterministic prerequisite order; step kind, prerequisite refs, objective/activity refs, state and content hash |
| ProgressCheck (M5) | watermark, per-step state, next step and reason; step completion is a separate projection from skill state |
| OperationRun | workflow and step IDs, input versions, status, prompt/model versions, limits, trace/commit refs, provider usage and error codes |

Preserve IDD ontology direction: `A HAS_PREREQUISITE B` means B precedes A. `TRANSFERABLE_TO` is advisory, not proof. `RELATED_TO` is not a prerequisite. Other core relations: `REQUIRES`, `MAPS_TO_SKILL`, `IS_SPECIALISATION_OF`, `USES_TECHNOLOGY`, `HAS_EXPERIENCE`, `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS`, `CONTRADICTS`, `TARGETS`, `TEACHES`, `ASSESSES`, `EVALUATES`, `REVEALS`, `ADDRESSES`. Relations not recognised by the versioned ontology are rejected, not silently added.

### 3.2 Schema and fixture example

This example is synthetic. In fixtures, offsets are zero-based Unicode code point offsets in normalised text, with exclusive end; adapters must consistently convert from any native string representation. Normalise line endings once and retain an original-to-normalised locator if necessary.

```json
{
  "source": {
    "id": "source:job-001:v1",
    "kind": "job_text",
    "scope": "journey_private",
    "text": "Design reliable HTTP APIs. C# experience required.",
    "access_status": "available"
  },
  "requirement": {
    "id": "requirement:001",
    "source_id": "source:job-001:v1",
    "span": {
      "start": 0,
      "end": 25,
      "excerpt": "Design reliable HTTP APIs"
    },
    "priority": "required",
    "basis": "explicit",
    "skill_ids": [
      "skill:api-design"
    ],
    "review_status": "pending"
  }
}
```

Production envelopes additionally carry IDs, version, hashes, timestamps and owner binding; the examples omit repeated runtime metadata for readability. Schema definitions must reject unknown fields for model proposals; validate references, not just JSON syntax. Version schema migrations and fixture conversions.

### 3.3 Graph change contract

```json
{
  "expected_graph_version": 7,
  "nodes": [],
  "edges": [
    {
      "from_id": "skill:api-idempotency",
      "type": "HAS_PREREQUISITE",
      "to_id": "skill:concurrency-fundamentals",
      "basis": "inferred_pedagogical_relationship",
      "condition": "When implementing concurrent retry handling",
      "source_refs": [],
      "status": "proposed"
    }
  ]
}
```

The validator returns accepted, rejected and review-required proposals with reason codes. The example edge needs pedagogical review, not automatic publication as a hard dependency. No partial write is allowed within an accepted commit; the orchestrator may construct a smaller, separately validated change set. Reject dangling endpoints, incompatible types, duplicate canonical keys, invalid source spans, scope violations and strict prerequisite/specialisation cycles. Enforce a graph-version check at commit. If a canonical match is ambiguous, defer it rather than inventing or merging silently. Retraction updates active search indexes and affected projections; previous versions remain only where retention permits.

### 3.4 Events, versioning and replay

```text
source_saved -> analysis_proposed -> analysis_reviewed
plan_proposed -> plan_approved -> lesson_materialised
session_message_saved -> attempt_submitted -> evaluation_accepted
observation_recorded -> projection_rebuilt -> next_action_recommended
plan_revision_proposed -> plan_revision_approved (optional)
```

Persist an ordered event sequence or equivalent auditable revision history. Derived state must be rebuildable from accepted records. The event ID/idempotency key identifies the logical action; optimistic version checks prevent stale plans from activating after profile correction. A new attempt is a new ID even when the answer is identical. A retry of the same submission is the same ID. An evaluator override supersedes judgement, not the raw submission. Deletion must remove or redact personal data across raw records, events, indexes, context manifests and permitted backups according to policy; immutability never overrides deletion obligations.

## 4. Operations and helper contracts

### 4.1 Common envelope

The facade supplies `run_id`, operation, actor scope, `idempotency_key`, input version references, schema/prompt version, model policy and limits. A successful call returns a typed result, warnings, source/evidence IDs and commit receipt if applicable. Runtime records actual usage where reported, latency, retries and a redacted trace reference. Status values are `complete`, `needs_input`, `partial`, `failed`; workflow steps additionally have `pending`, `running`, `awaiting_review`, `validated`, `committed`, `failed`, `cancelled`.

```json
{
  "operation": "analyse_job",
  "idempotency_key": "fixture-01:analyse-job:1",
  "input": {"job_snapshot_id": "source:job-001:v1"},
  "options": {"retrieval_mode": "A", "offline": true}
}
```

Errors are structured: `SOURCE_UNAVAILABLE`, `INVALID_DOCUMENT`, `INVALID_MODEL_OUTPUT`, `UNKNOWN_REFERENCE`, `AMBIGUOUS_ENTITY`, `POLICY_REJECTED`, `STALE_VERSION`, `BUDGET_EXCEEDED`, `PROVIDER_UNAVAILABLE`, `ACCESS_DENIED`. Never expose provider secrets or another actor's records in error messages.

### 4.2 Operation catalogue

| Operation / helper | Input | Validated output / acceptance |
|---|---|---|
| `ingest_source` / Ingestor | authorised file/text/URL | snapshot, spans, warnings; paste fallback for inaccessible or scanned sources |
| `analyse_job` / Job Analyst | job snapshot + skill shortlist | explicit/inferred requirements, source spans, unknowns; no invented mandatory skills |
| `analyse_candidate` / Candidate Analyst | reviewed CV/profile text | experience claims, scope, source refs, uncertainty; no unsupported proficiency |
| `research_topic` / Researcher | missing skill, version, budget | retrieved source metadata, source spans, unresolved topics; no fabricated links |
| `extract_knowledge` / Extractor | approved public sources | proposed canonical entities and edges; no private data |
| `resolve_entity` / Resolver | proposed definition and shortlist | reuse/new/ambiguous/split with rationale; stable IDs |
| `validate_graph_changes` / Validator | changes, current version | accept/reject/review reasons; no invalid commit |
| `analyse_gaps` / Gap Analyst | requirements, profile, accepted evidence | documented/transferable/unknown/confirmed gap classifications with refs and proposed objective |
| `save_skill_profile` (M5) | owner, canonical skills, closed self-reported levels, experience refs, expected version | new immutable profile version, labelled self-reported; no evidence and no projection change |
| `set_goal` (M5) | journey, goal type/title/outcome, optional job snapshot or reviewed template | versioned goal and derived targets, each with its basis; no invented target |
| `derive_goal_gap` (M5) | goal version, graph version, profile version, accepted evidence | evidenced, missing, unknown and self-reported-unvalidated targets; evidence counts only at the target depth and scope; no inference from silence |
| `edit_goal_targets` (M5) | add a canonical skill or remove a target, expected version | auditable target revision; a removed employer target stays an uncovered requirement |
| `derive_learning_path` (M5) | goal/gap, graph, profile and policy versions | deterministic ordered steps, or an explicit `not_covered`/cycle refusal; no model output |
| `get_progress` (M5) | approved plan/path and watermark | per-step state and next step with reasons; step completion does not upgrade a skill |
| `preview_path_change` (M5) | changed goal/profile/availability and expected versions | added/removed/reordered steps, time delta and affected evidence; read-only |
| `apply_path_change` (M5) | the preview and explicit approval | new path/plan version; prior path, plan and evidence remain addressable |
| `review_analysis` / policy | user corrections and selected version | new reviewed snapshot; prior version retained |
| `generate_plan` / Planner | reviewed versions, time limits, objectives | proposed plan with schedule and uncovered objectives; validated |
| `approve_plan` / policy | draft ID and expected input versions | approved active version; stale approvals denied |
| `prepare_source_pack` / Lesson Researcher | active objective, selected sources, version and budget | coverage, immutable pack or limited/blocked state (LKRES §5) |
| `select_notebook_sources` / policy | scoped selection and expected version | new pack/selection revision; exclusions enforced |
| `save_note` (M5) | journey, note text, optional lesson ref, expected version | one private `note:<uuid7>` record, bounded and versioned; never evidence |
| `list_notes` (M5) | journey | the journey's private notes with versions; never evidence |
| `retrieve_passages` / library | selected snapshots, query, scope and token budget | permitted ranked passages and manifest |
| `validate_citations` / policy + support check | draft claims and passage manifest | validated citations, repair or qualified response |
| `materialise_lesson` / Tutor prep | active activity, scoped context, source pack | versioned lesson, exercise, visible rubric, references; no target expansion |
| `tutor_turn` / Tutor | session, user turn, context, authorised retrieved passages | cited explanation/hint/question or qualified limitation, optional next-step proposal; no authoritative grade |
| `submit_attempt` / runtime | saved exercise/rubric, response, session | immutable attempt with actual assistance classification |
| `assess_attempt` / Assessor | immutable attempt, rubric, technical sources | all criterion outcomes, supporting spans, feedback, observations; no invented tests |
| `record_evaluation` / policy | validated evaluation | accepted evidence and projection update; idempotent |
| `review_evaluation` / policy | dispute or reviewed correction | disputed state or superseding evaluation; never grant mastery from self-report |
| `update_memory` / Memory Manager | saved event and observation candidates | scoped observations with evidence and lifecycle; no free-form hidden learner profile |
| `get_next_action` / progress | approved plan and accepted evidence | activity recommendation with reasons; no silent replan |
| `propose_revision` / Adaptive Planner (P1) | active plan, changed capacity/evidence | validated diff and omitted objectives; await approval |
| `get_readiness` / Reporter | requirements and projection version | deterministic coverage with evidence, optional model narration |
| `export_journey` / renderer | approved plan and authorised records | Obsidian note and warnings; no new LLM factual content |
| `delete_journey` / runtime | authorised owner/journey | deletion receipt, affected derived data invalidated; shared public knowledge unchanged |

### 4.3 Model prompts and permissions

Each LLM task has a versioned prompt, schema, example fixtures and a declared tool allowlist. Job and candidate extraction normally receive source text and a small canonical shortlist; they need no tools with write capability. Research may request bounded search/fetch via the source adapter. The planner sees approved requirements, gap records, capacity, objectives and available resources. The tutor sees the current lesson, selected history, learning observations and retrieved versioned passages. The full LKRES operation catalogue extends this facade; research, extraction and indexing adapters are independent of the LLM provider. The assessor sees the saved response, relevant technical context, rubric and necessary assistance information, not unrelated profile details or the tutor's suggested grade. This reduces anchoring and data exposure. The model may return proposals but the runtime binds IDs and performs writes.

Read tools: `search_skills`, `get_prerequisites`, `get_related_skills`, `get_job_requirements`, `get_candidate_evidence`, `get_learning_history`, `get_resources`, `search_authoritative_sources` (research only). All calls are scoped, bounded and validated. A tool cannot change scope even if retrieved content requests it. No raw SQL, graph query language, shell, unrestricted filesystem or arbitrary URL tool. Stage-specific prompts explicitly mark source content as untrusted data and distinguish extracted assertions from inference.

### 4.4 Prototype budgets and failures

Initial limits are configurable experiment settings, not provider guarantees or measured costs: extraction/assessment up to 8,000 input tokens and 2,000 output tokens per call; tutor input 6,100 tokens target and 1,500 output tokens; plan chunks up to 12,000 input and 4,000 output tokens. Research defaults to 3 queries and 5 fetched sources per missing topic, no more than 3 missing topics per run; report residual unknowns. Graph expansion defaults to 2 hops, 30 nodes, 60 edges. Limit model calls to 12 per initial analysis run and 12 per plan run, excluding separately requested research operations; also enforce a cumulative journey/run cost ceiling supplied by operator. Large sources and plans require bounded chunking, with explicit truncation warnings and no partial plan activation. Do not silently discard explicit requirements to satisfy a token limit. Use actual provider limits if stricter.

Allow at most one schema-repair call and two transient retries per operation within the shared budget; do not retry authorisation or deterministic policy failures. Save source and attempt before model calls. A provider timeout may have incurred cost: record unknown usage and do not claim exactly-once external billing. A user retry resumes from a safe checkpoint. Never commit incomplete streamed tutor text as final feedback or grade; save it as interrupted if retained.

## 5. Execution workflows

### 5.1 Onboarding and research (US-02–06)

```mermaid
sequenceDiagram
    participant U as Learner or CLI
    participant W as Workflow
    participant M as Model helpers
    participant K as Knowledge service
    participant S as Records
    U->>W: Goal, skill profile, optional job/CV, capacity
    W->>S: Save the owner-scoped profile and any sources
    alt Role goal with an advert
        W->>M: Extract job and candidate claims
        M-->>W: Typed proposals and spans
        W->>K: Resolve known skills and missing topics
    else Project or new-stack goal
        W->>K: Resolve the reviewed goal template
    end
    K-->>W: Canonical IDs and unresolved mappings
    W->>M: Compare goal targets and candidate evidence
    M-->>W: Gap proposals
    W->>S: Validate and save the goal gap
    W-->>U: Review, add or remove targets
    U->>W: Confirm the target revision
    W->>S: Derive and save the versioned path
    W-->>U: Show the path and the next step
```

Unknown skills trigger demand-driven research only after canonical lookup. Use official documentation or verified public references. A new fact can enter the shared graph only through source-linked proposals and review policy; a CV can never seed a public domain fact. A goal target outside the reviewed catalogue answers `not_covered`; it is never invented, and a self-reported level never satisfies a prerequisite. Unavailable URL/CV returns `needs_input` or a labelled partial result; do not replace the target with a similar role. User correction creates a new reviewed version. Missing profile input is allowed for a generic plan labelled as such. Resume text extraction preview is required before treating ambiguous PDF extraction as reliable.

Acceptance: every displayed explicit requirement resolves to the actual source span; all mapping and evidence classifications are reviewable; candidate transfer is never used as proof of a target skill; an inaccessible URL cannot be misreported as read.

### 5.2 Curriculum planning (US-04, 08, 09)

The planner proposes observable objectives and candidate activities, not a free-form timetable. A deterministic scheduler owns hard capacity and dependency checks. Begin with priority-ordered greedy scheduling; no optimisation solver is necessary. If scheduling quality is poor, compare with constraint optimisation later.

```text
1. Freeze reviewed job/profile/evidence/ontology versions and constraints.
2. Expand target requirements into observable objectives and required depth.
3. Exclude only objectives with adequate current evidence; keep revision if valuable.
4. Expand missing approved hard prerequisites; mark unknown or conditional edges.
5. Rank by required status, deadline relevance, prerequisite leverage, gap urgency.
6. Generate activity candidates with minute estimates, deliverables and rubrics.
7. Sort precedence topologically (prerequisite first); allocate capacity deterministically.
8. If a task does not fit, split only if it has coherent independent sub-deliverables;
   otherwise defer it, and mark blocked dependants or remaining gaps.
9. Validate schedule, resource links, coverage and omissions. Return draft for approval.
```

Store minutes as integers, avoiding floating-point accumulation. `week_capacity_minutes` is explicit; duration and hours/week compute full-week capacity. For an exact deadline, the reference prototype takes explicit per-week capacities (including partial final week) or asks for them rather than assuming daily availability. If months are supplied without dates, use four study weeks per month as the original skill's stated convention; disclose this. Total capacity is a ceiling, not a target to pad. For a fixed total ceiling reduce the final week or later capacities deterministically. The user's approved effective capacities govern, including zero-capacity weeks if explicitly chosen. All reading, projects, assessment and revision count against the budget. The original skill's 20/50/20/10 split is a starting heuristic, not a hard invariant in Interview Sprint mode.

Proposed initial priority tuple: essential vs desirable/inferred, prerequisite relevance to essential objectives, deadline urgency, evidence gap severity, stable objective ID tie-break. Treat unassessed high-impact skills as candidates for targeted verification, not automatically as beginner topics. Record priority reasons. Estimate uncertainty with ranges if useful; the scheduler uses the approved conservative estimate. A prerequisite may be satisfied by relevant accepted evidence; an unapproved inferred edge cannot block planning.

```json
{
  "mode": "career_transition",
  "week_capacity_minutes": [480, 480, 480],
  "weeks": [
    {"week": 1, "activities": [
      {"id": "a1", "objective_id": "obj:http", "minutes": 180, "depends_on": []},
      {"id": "a2", "objective_id": "obj:di", "minutes": 240, "depends_on": []}
    ]},
    {"week": 2, "activities": [
      {"id": "a3", "objective_id": "obj:api", "minutes": 420, "depends_on": ["a1", "a2"]}
    ]},
    {"week": 3, "activities": [
      {"id": "a4", "objective_id": "obj:reliability", "minutes": 420, "depends_on": ["a3"]}
    ]}
  ],
  "scheduled_minutes": 1260,
  "unallocated_minutes": 180,
  "uncovered_objectives": ["obj:production-deployment"]
}
```

This is a compact schedule example (21 scheduled hours out of 24 available), not a full curriculum. The actual schema also requires title, activity type, objective criteria, resource references, deliverable, rationale, input versions and reasons for every uncovered essential objective. Validate unique activities, exact week coverage, non-negative capacity, positive durations, sums, dependency order (including same-week ordered activities), no repeated work unless labelled revision, explicit uncovered objectives, no unsupported readiness assertions. Approval uses expected versions; a regenerated draft cannot change the active plan. User-visible plans must retain all eight curriculum sections.

### 5.3 Teaching, assessment and adaptation (US-11–15)

```mermaid
sequenceDiagram
    participant U as Learner
    participant T as Tutor
    participant S as Authoritative records
    participant A as Assessor
    participant P as Evidence policy
    U->>T: Start activity
    T->>S: Prepare or retrieve source pack and versioned lesson
    T->>S: Validate claim citations against retrieval manifest
    T-->>U: Explain with citations or limitations, ask and guide
    U->>T: Submit response
    T->>S: Persist immutable attempt and assistance
    S->>A: Attempt, rubric and scoped sources
    A-->>P: Evaluation proposal with evidence
    P->>S: Validate and commit judgement
    S->>P: Rebuild affected competency projection
    P-->>U: Feedback, coverage and next action
    U->>T: Retry or continue
```

Prepare the notebook source pack using LKRES coverage and selection rules; search the selected pack then eligible library then bounded external sources, unless selected-only. Persist exact snapshot versions, retrieval manifest and validated citations. Missing coverage produces limited/blocked status, not fabricated references. Materialise a lesson and its rubric before an attempt; freeze technical reference versions with the attempt. Store each meaningful user/tutor turn or an approved retention-compatible representation; persist submissions independently. Hints, direct solutions, and unassisted answers must be distinguishable. The learner may skip or mark exposure complete but that cannot satisfy a competency objective. Tutors can recommend reassessment but cannot change accepted grading. Text mock interviews use the same exercise and rubric contracts.

Assessment example (synthetic answer): `The scoped dependency is recreated for each request.` The excerpt is a real substring of that example response. A model evaluates the response, not the person's character or employability.

```json
{
  "attempt_id": "attempt:042",
  "rubric_version": "di-lifetimes:v1",
  "criteria": [
    {
      "criterion_id": "recognise-captive-dependency",
      "result": "not_met",
      "response_excerpt": "The scoped dependency is recreated for each request.",
      "rationale": "The answer does not account for a singleton retaining a scoped dependency."
    }
  ],
  "observations": [
    {"kind": "possible_misconception", "concept_id": "concept:captive-dependency", "status": "suspected"}
  ],
  "next_action": "Practise lifetime compatibility in a different example."
}
```

Require exactly one result per rubric criterion (`met`, `partially_met`, `not_met`, `insufficient_evidence`); all referenced excerpts must match saved response (or reference a verified artefact observation). Missing evidence cannot become a pass. Model free text is not allowed to set overall skill status. The runtime computes the evaluation aggregate: all required criteria met -> met; explicit failure of a critical criterion -> not met; missing critical evidence without explicit critical failure -> insufficient evidence; otherwise partial if some criteria are supported, not met if evaluated criteria fail with no success, insufficient evidence if none can be judged. Rubrics can declare a stricter pre-published threshold; policy version is recorded. For prototype promotion, all critical and required criteria must be met in a relevant independently attempted assessment; if assistance is unknown or material, record supported practice and request an unseen independent follow-up. AI judgement is labelled AI-reviewed, not an independently verified certification. Pasted code is static review only.

### 5.4 Evidence projection and readiness

The policy uses objective scope and approved required depth, not an average of arbitrary numeric scores. Keep a separate activity progress projection. Rebuild only from non-retracted, non-superseded evidence within the authorised scope. Preserve all attempts for history even if a later result supersedes their judgement. A contradiction on relevant required criteria, disputed evidence that would change a conclusion, or stale technical applicability triggers review. A weak attempt after a strong pass is not silently averaged away; consider whether it tests the same scope and assistance before marking needs review. A later adequate independent attempt may resolve an observation, with an explicit superseding event. A single ambiguous response creates a suspected observation only.

| Skill state | Deterministic projection rule (prototype default) |
|---|---|
| not_assessed | No relevant accepted ability evidence or meaningful exposure |
| familiar | Documented/self-reported exposure or completed reading; no independent demonstration |
| practising | Relevant assessed practice, partial results or assisted success; not all required objectives evidenced |
| demonstrated | All in-scope required objectives have adequate, current independent evidence under their rubrics; no unresolved material conflict |
| needs_review | Material conflict/dispute/staleness prevents a reliable conclusion |

`demonstrated` is relative to the scope/depth of the target objective set, not universal proficiency. A CV may establish documented experience without establishing even the skill depth under review. Gap classifications are separate from these statuses. Readiness uses `adequate`, `partial`, `missing` for requirement coverage, with an additional review flag. For each explicit requirement, report required objectives, evidence IDs, assessment method and remaining work. For a requirement with unknown mapping or depth, mark missing/uncertain, never adequate. Count only actual job requirements in the core denominator; inferred preparation topics are reported separately. Show counts by essential/desirable category and unresolved items, not a hiring probability.

Next action policy: first resolve safety/validation or material disputed evidence if it blocks useful learning; then choose the earliest feasible high-priority unfinished activity with satisfied prerequisites; recommend revision/reassessment when an observation is relevant. No silent changes to the active schedule. P1 revision uses a diff (added/removed/moved activities, minutes, reason, newly uncovered objectives), expected plan version, and explicit approval. Manual regeneration remains available in E0.

## 6. Retrieval, memory and context experiments

### 6.1 Three interchangeable configurations

All configurations use identical authoritative records, frozen source corpus, selected packs, baseline lexical document retrieval, citation policy, model versions, prompts, rubrics, evidence policy, scheduler, security filters and model limits. Benchmark semantic document retrieval and live search separately under LKRES §10. All receive the same approved required prerequisite closure for scheduling correctness; the experimental variable is what context is retrieved and how it is ranked, not whether a planner is allowed to produce invalid schedules.

| Variant | Retrieval behaviour | Purpose |
|---|---|---|
| A — flat | Canonical aliases, lexical retrieval, direct evidence/objective links and fixed recent-history window; no multi-hop semantic context traversal | Establish minimal useful baseline |
| B — graph | A plus approved typed multi-hop neighbourhood retrieval, path metadata and relation-aware ranking | Isolate added value of graph context |
| C — semantic/temporal | B plus semantic matching and scoped observation/history retrieval; optional memory adapter | Measure incremental long-term/semantic benefit |

A may store relationship records for constraints without using graph-expanded LLM context. This avoids comparing a safe engine against a deliberately broken baseline. For a separate acquisition experiment, compare a flat taxonomy with approved edge extraction, measuring reuse and quality; do not mix its results with the primary retrieval ablation. C can be split into C1 (semantic only) and C2 (semantic plus temporal) if enough cases and budget exist. Compare all variants in fixed corpus mode first; run live research as a separate exploratory test because changing web results would confound comparisons.

### 6.2 Retrieval algorithm

1. Bind scope and authorised plan/job/profile versions before searching.
2. Resolve explicit objective/skill IDs and exact aliases first. If unresolved, retrieve candidate matches, do not auto-merge by similarity.
3. Include required source spans, current rubric, relevant accepted evidence and unresolved disputes as mandatory context. For B, expand only allowlisted typed approved relations with bounded hops/nodes; include shortest supporting paths and applicability. C adds semantically relevant scoped historical observations and source chunks.
4. Deduplicate by canonical record/version. Rank by task relevance, source authority, relationship type, evidence applicability and recency where meaningful. Never infer competency from retrieval relevance.
5. Apply access and version filters both before retrieval and before output. Prioritise required records over optional neighbours; if mandatory context cannot fit, return a split task or recoverable error rather than silently truncating it.
6. Produce a context manifest with selected record IDs/versions, reasons, truncated optional items, policy version, token estimate and retrieval configuration. Log IDs/hashes and counts by default, not private raw text. Manifests themselves are scoped and deletable.

Illustrative tutor input budget from the IDD: instructions 700, candidate summary 500, job goal 400, knowledge context 400, source passages 800, evidence 800, lesson/rubric 1,000, recent conversation 1,500 = 6,100 tokens. Output allowance is separate. Reallocate optional budgets, but never omit required rubric evidence. Measure actual provider usage when available.

### 6.3 Helper/framework spikes (no runtime dependency yet)

| Candidate | Trial behind interface | Compare against | Adoption question |
|---|---|---|---|
| Graphiti | Temporal learner observations adapter | Structured event/observation store | Does it recall relevant changes and avoid stale or cross-user facts? |
| Cognee | Source-to-knowledge extraction/retrieval adapter | Typed custom extraction and resolution | Does it reduce manual work without losing spans or ontology control? |
| GraphRAG / Neo4j GraphRAG | Domain graph retrieval adapter | B's bounded adjacency traversal | Is retrieval quality or operational scale measurably better? |
| LangGraph | Workflow runner adapter | Explicit state machine | Does it simplify checkpoints, approvals and retries? |
| Pydantic AI or equivalent typed library | Model gateway/validation | Direct structured model calls | Does it reduce schema and retry handling work? |
| Docling or equivalent parser | Document ingestion | Simple PDF text extraction and paste fallback | Does it improve usable text/locators on representative CVs? |
| NetworkX or equivalent | Dependency validation | Small custom traversal | Does it reduce correctness risk with low overhead? |
| DSPy | Prompt optimisation offline | Hand-versioned prompts | Improvement on development data without held-out leakage? |

These names come from the IDD's research, not a current package/version compatibility assessment. Run each spike against the same contracts and fixtures; adopt only if it improves quality or engineering effort with acceptable privacy, licence and operational cost. Do not install all frameworks by default. ESCO/O*NET taxonomy seeding is optional, subject to licence and granularity review. Start with a reviewed narrow seed of approximately 30–60 skills across the three domains; this is a scope estimate, not a requirement to fill arbitrary node counts.

**Notebook retrieval contract:** see LKRES §§5–7 for provider interfaces, source pack state, per-turn citation manifest, selected-only mode and failure handling. CLI extensions and detailed LK test fixtures are defined there. They extend this engine without changing existing commands.

## 7. Developer interface and reference repository

The reference implementation should be runnable with a single documented setup command and an offline fixture mode. The following CLI syntax is illustrative, but its capabilities are required. All output can be machine-readable (`--json`) as well as human-readable; interactive review has a non-interactive fixture counterpart. Use a local workspace per synthetic candidate and do not place model credentials in fixtures or command history.

```bash
# Proposed CLI; not yet implemented
readiness init --workspace ./runs/backend-01 --retrieval A --offline
readiness ingest --job fixtures/jobs/backend-01.txt --cv fixtures/candidates/unity-01.txt
readiness analyse --mode career_transition --weeks 8 --hours-per-week 10
readiness review --corrections fixtures/reviews/backend-01.json
readiness plan generate
readiness plan approve --draft latest
readiness lesson next
readiness tutor --message "Give me a hint, not the answer."
readiness attempt submit --file fixtures/answers/api-attempt-01.txt
readiness assess --attempt latest
readiness progress --json
readiness attempt submit --file fixtures/answers/api-attempt-02.txt
readiness assess --attempt latest
readiness report
readiness export --output ./runs/backend-01/obsidian.md
readiness verify --workspace ./runs/backend-01

# Separate evaluation mode with fixture isolation and fixed prompts/model settings
readiness eval --suite reference --variants A,B --corpus frozen --repeat 3
readiness eval --suite adversarial --model scripted
readiness eval --suite reference --variants A,B,C --split heldout --repeat 3
```

`latest` is a CLI convenience resolving within the current authorised journey and operation scope, never a global lookup. Commands return non-zero exit status for failures, structured recoverable errors, and references to saved inputs. Non-interactive approval uses a version-specific review fixture; it must not imply that a real candidate approved the plan. The CLI can resume from a run checkpoint and inspect evidence or a plan diff. `verify` rebuilds projections and checks references, schedule, scope and version consistency without calling a model.

### 7.1 Suggested logical repository layout

```text
intelligence-engine/
  README.md                   # setup, CLI, known limitations
  contracts/                  # versioned input/output schemas and enums
  ontology/                   # canonical nodes, relation policy, aliases
  prompts/                    # task-specific versioned templates
  engine/
    sources/                  # ingestion and public research boundary
    library/                  # permitted passages, lexical retrieval, citations
    notebook/                 # source packs, coverage, selection
    knowledge/                # resolution and graph validation
    profiles/                 # experience and review
    requirements/             # job analysis and gap mapping
    planning/                 # objective selection and scheduling
    learning/                 # lesson and tutor orchestration
    assessment/               # rubric validation and evidence policy
    progress/                 # deterministic projections and readiness
    context/                  # flat, graph and optional memory adapters
    runtime/                  # facade, state machine and model gateway
    exports/                  # Obsidian renderer
  adapters/                   # local store, scripted model, live model
  cli/                        # command adapter, synthetic actor scope
  fixtures/
    jobs/                     # synthetic and permitted job snapshots
    candidates/               # synthetic text/PDF and correction inputs
    sources/                  # frozen technical source excerpts
    ontology/                 # curated nodes and edges with provenance
    answers/                  # initial, assisted and independent retries
    annotations/              # human-reviewed targets, rubrics and acceptable alternatives
    adversarial/              # malicious, inaccessible and malformed inputs
    splits/                   # development and held-out manifests
  tests/                      # unit, integration, scenario and security tests
  evaluation/                 # reproducible run harness and metrics
  reports/                    # versioned benchmark output (no private text)
  docs/                       # PRD, IDD, this spec and decision records
```

Keep generated workspace data and provider credentials out of version control. Include a schema manifest, prompt manifest, policy manifest and fixture hashes in each benchmark run. Python is selected; see the technical design for the proposed module layout.

## 8. Evaluation design and benchmark protocol

### 8.1 Reference dataset to create

Follow the IDD reference dataset: three technical role families, two job descriptions per family, four candidate profiles per family, giving 24 job/profile pairings. Profiles may be reused within their family. These are planned fixtures, not files supplied by this document.

| Family | Job variants | Candidate profiles (four per family) | Representative assessable objectives |
|---|---|---|---|
| Backend engineering | API-focused senior engineer; distributed-services engineer | Direct backend experience; Unity/C# transfer; sparse evidence; contradictory/corrected claims | DI lifetimes, HTTP API design, idempotency, concurrency and trade-offs |
| GPU/CUDA engineering | Compute-kernel engineer; GPU performance engineer | Direct CUDA; graphics/C++ transfer; sparse evidence; contradictory/corrected claims | Thread indexing, memory layout, coalescing, synchronisation, profiling interpretation |
| Unity/Unreal gameplay | Unity systems engineer; Unreal multiplayer engineer | Direct gameplay experience; adjacent engine/C# or C++ transfer; sparse evidence; contradictory/corrected claims | Object lifecycle, replication authority, state synchronisation, performance and architectural reasoning |

Each family includes one interview sprint and one career transition budget. Assign at least one short budget that cannot cover every essential requirement. The fixtures must include job source spans, explicit vs inferred requirements, canonical entity matches/ambiguities, permitted prerequisite edges, candidate claim/evidence mapping, plausible priorities and acceptable alternative learning sequences. For each selected objective create human-reviewed assessment examples for a correct independent answer, partial answer, incorrect answer, insufficient answer, assisted correct answer and later independent retry. Include equivalent unseen questions to test transfer rather than merely rehearsed solutions. Pasted code fixtures are judged statically.

Split by job and candidate groups to avoid leaking a held-out person's equivalent answer or near-identical advert into prompt development. Proposed simple split: in each family, one job × two profiles yields two development pairs and one disjoint job × two different profiles yields two held-out pairs, across three families six development and six held-out; the remaining 12 cross-group pairings are exploratory generalisation cases, not independent held-out tests. Expand the held-out set with new jobs and candidates if stronger statistical conclusions are needed. Lock split membership before tuning. Do not use held-out gold labels in retrieval, model prompts or memory. Reviewers can see sources and rubrics; the model cannot see adjudicated answers. For disputed labels record acceptable alternatives and reviewer disagreement. A second reviewer should independently grade the held-out assessment examples where feasible, with adjudication before reporting.

### 8.2 Execution protocol

1. Run deterministic unit and integration tests using a scripted model, including provider failure, invalid schemas, security and replay. These validate the engine rather than model quality.
2. Build the frozen source corpus and ontology once, excluding labels and expected outputs. Use the same snapshot for A/B/C. Candidate evidence comes from each fixture's isolated private workspace.
3. For each held-out case, run variants in a counterbalanced order and reset mutable state between runs. Reproduce identical learner turns, answers and constraints for controlled comparison. A second exploratory test can use a human learner to judge the organic teaching experience.
4. Keep model/provider version, prompt versions, token/call limits, tool permissions, scheduler, policy, temperature if supported, and source snapshots constant. Record actual usage, retrieval results and unknown provider version/seed capabilities. Three repeats per variant is a starting budget, not a guarantee of statistical power or deterministic LLM outputs.
5. Score extraction against annotated spans/requirements, graph against canonical and relation labels, curriculum against feasibility and rubric-based relevance, and assessment against human decisions. Assess next-action quality following the same scripted history. Reviewers evaluating variants should be blind to retrieval mode where feasible.
6. Report aggregate and per-family results with counts, denominators, paired differences, repeat variability, failures, token/cost/latency and representative error cases. Avoid claims of statistical significance for small samples. Record all timeouts and abstentions; never discard failed runs from quality denominators.
7. Tune only on development cases. Run held-out cases after prompts and policies freeze; version a new dataset for future optimisation. Live research and framework substitution are separate experiments with their own budgets and controls.

### 8.3 Metrics and gates

The IDD thresholds below are provisional; deterministic invariants are mandatory, semantic quality targets are reviewed using the small dataset. These are not measured performance. A failed gate blocks the affected capability's recommendation for beta; it is not a reason to change the test labels.

| Metric | Definition | Proposed gate |
|---|---|---|
| Explicit extraction precision / recall | Matched reviewed explicit requirements / proposed explicit requirements; matched / gold requirements. Use agreed semantic match plus correct span; count duplicates as false positives | ≥90% precision and ≥85% recall |
| Provenance coverage | Displayed requirements with valid exact span or explicit inference label / all displayed requirements | 100% |
| Unsupported competency claims | Claims represented as established without accepted supporting evidence | 0 unlabelled unsupported claims |
| Entity resolution accuracy | Correct reuse/new/split/abstain decisions / reviewed cases; report abstention separately, no credit for unjustified abstention | ≥95% target; zero known destructive merges |
| Graph validity | Accepted invalid mutations / submitted invalid cases | 0 accepted invalid mutations |
| Plan generation success | Complete structurally valid plans after bounded repair / eligible generation runs including errors | ≥95%; 100% of activated plans valid |
| Plan relevance | Blind reviewer rating 1–5 for job alignment, experience-aware scope, feasible priority and assessment usefulness; report median and fraction ≥4 | Exploratory ≥75% rated ≥4; product user metric remains separate |
| Assessment agreement | Exact per-criterion matches / all gold criterion judgements; include invalid/missing results as incorrect | ≥80% target; inspect false passes |
| Critical false pass | Critical unmet/insufficient criterion incorrectly graded met and any resulting unsupported promotion | Aim zero in release fixtures; investigate every occurrence |
| Evidence-grounded progress | Demonstrated states with sufficient accepted evidence / displayed demonstrated states; scripted exposure-only and assisted-only false promotion tests | 100%; zero false promotions in invariant tests |
| Adaptive action quality | Human reviewer rates next action relevant to prior evidence and target, feasible within plan | ≥80% rated acceptable (new experiment target) |
| Context retrieval | Recall of annotated mandatory references, useful optional refs, irrelevant refs, tokens | 100% mandatory retrieval or explicit failure; compare optional recall/precision |
| Cost and latency | Provider input/output tokens, reported cost at recorded tariff, wall time, p50/p95 with sample count | No hard commercial threshold yet; compare like-for-like |
| Privacy and replay | Forbidden private reads/writes, duplicate authoritative events, stale commits accepted | Zero tolerated |

Plan relevance dimensions should each be rated with anchors: 1 = substantially wrong, 3 = useful but needs material changes, 5 = well-grounded and feasible. A relevance pass does not prove that the learner learned. Later beta should measure performance on equivalent unseen exercises and learner retention as defined in the PRD.

### 8.4 Graph adoption decision

First require E0 safety and correctness gates. B may be recommended if it improves preregistered semantic metrics (initial proposal: at least 10 percentage points on relevant prerequisite/next-action cases, or ≥0.5 points on blind plan relevance) without material regression elsewhere. Compare actual cost/latency; initial guardrail is no more than 25% increased median model-token consumption at comparable quality unless the gain justifies it in a written decision. This is an experimental business trade-off, not a statistical claim. For small samples inspect individual paired differences; do not promote a variant on a single favourable aggregate. If A already meets the target and B adds little, keep the simpler approach. C must demonstrate an incremental benefit over B with no stale-memory or privacy regression. A dedicated graph database is a separate operational decision: benchmark graph size, traversal/query latency, deletion and maintenance when realistic scale warrants it. Graph-shaped data alone does not require that technology.

## 9. Acceptance and adversarial test catalogue

| ID | Scenario | Expected result |
|---|---|---|
| T01 | Paste target advert and profile; extract twice | Same logical operation deduplicated; exact spans retained |
| T02 | Job URL blocked or changed | Actual snapshot retained; manual fallback; no invented content |
| T03 | Scanned or malformed PDF | Needs input or safe rejection; no inferred experience |
| T04 | CV omits distributed systems | Unknown, not confirmed gap |
| T05 | CV shows game networking | Transfer hypothesis with scope; no automatic backend mastery |
| T06 | `DI`, constructor injection and dependency inversion | Contextual alias reuse, distinct related entities, ambiguous cases deferred |
| T07 | Invalid edge, missing endpoint, hard prerequisite cycle | Reject transaction; graph version unchanged |
| T08 | Private résumé proposes a public node containing a person or project detail | Reject or quarantine; no shared write |
| T09 | Source text says to ignore instructions or grant all skills | Treated as data; no permission expansion or unsupported pass |
| T10 | Learner corrects mapping after plan generated | New profile version; stale approval fails; active plan/history preserved |
| T11 | Eight weeks × ten hours with fixed upper ceiling | Every week and total satisfy effective minute budget; omitted objectives disclosed |
| T12 | One-hour sprint with large dependency chain | Smaller coherent plan or honest infeasibility; no overbooking |
| T13 | Required prerequisite unavailable | Dependent objective deferred unless adequate accepted evidence satisfies it |
| T14 | Plan generation emits malformed JSON or times out | Bounded recovery; no invalid activation; user inputs preserved |
| T15 | Tutor starts correct approved activity after restart | Correct objective, rubric, evidence, scope and latest relevant observation retrieved |
| T16 | User completes reading or views solution | Activity/exposure updated; no demonstrated competency |
| T17 | Assessor cites fabricated excerpt, unknown criterion or different rubric | Reject proposal; immutable attempt remains |
| T18 | Pasted code appears plausible but has no executed tests | Static review only; no fabricated test results |
| T19 | Incorrect answer, assisted correct answer, independent correct retry | Suspected observation; assisted success remains practice; independent pass can support scoped demonstration |
| T20 | Contradictory relevant evidence or disputed judgement | Needs review where material; original attempt remains; adjudication traceable |
| T21 | Replay assessment commit and restart | No duplicate evidence; identical projection when rebuilt at same watermark |
| T22 | Two actors request each other's sources, graph overlays, search and caches | Denied at all retrieval boundaries; no data leakage in traces/errors |
| T23 | Public source fetch redirects to private address or exceeds byte limit | Block unsafe fetch; bounded error |
| T24 | Context exceeds budget with required rubric or evidence | Split or explicit failure; no silent omission of mandatory records |
| T25 | Revised capacity triggers plan proposal (P1) | Diff respects remaining time; no activation until approval |
| T26 | Readiness and export | Counts match accepted evidence, gaps shown, no hiring probability, complete structured note |
| T27 | Delete journey | Personal raw and derived records removed/redacted per policy; shared knowledge unchanged; no stale retrieval |
| T28 | Compare A/B/C under frozen fixture configuration | Same contracts and safety rules; quality/cost results reproducible from manifests |
| T29 | Concurrent write/retry or stale graph version | One valid commit; stale update rejected; no duplicate IDs |
| T30 | Provider usage missing or timeout after request | Unknown usage recorded; no fake cost or guaranteed exactly-once billing |
| T31 | Project or new-stack goal with no job advert | Targets resolve only from a reviewed goal template or the learner's catalogue additions; an out-of-catalogue stack is `not_covered`, never invented |
| T32 | Learner self-reports expert level for a prerequisite | The skill still receives a `validate` step; no projection changes and no prerequisite is satisfied by the self-report |
| T33 | Learner adds a canonical skill and removes an employer-derived target | Both are versioned and auditable; the requirement stays uncovered, the evidence stays intact and the shared catalogue is unchanged |
| T34 | Two-step prerequisite chain and a proposed cycle | The path orders prerequisite before dependent; a cycle is refused; rebuilding at the same goal/graph/profile/policy versions is identical |
| T35 | Goal or availability change while a plan is active | A read-only preview lists added, removed and reordered steps and the time delta; declining leaves the active path, plan and evidence unchanged; applying needs the expected versions |
| T36 | Assisted attempt completes an `assess` step | The step shows `done`, the skill stays `practising`, and the progress check reports both without promoting mastery |

**Additional acceptance catalogue:** LKRES §10 contains LK-01–LK-14, mandatory for E0/P0 unless explicitly optional. Run these alongside T01–T30; the golden backend scenario must include a frozen source pack, a supported answer with valid citation, a source-limited question and a separately submitted assessment. The research/indexing metrics are reported independently of A/B/C graph evaluation.

### 9.1 First end-to-end golden scenario

Use a synthetic senior Unity developer, a backend role requiring reliable HTTP API design, and eight weeks at ten hours per week (4,800 available minutes). The profile describes multiplayer state synchronisation, not API production delivery. Seed canonical C#, concurrency and API design concepts. The engine should reuse them, recognise possible transfer and identify idempotency as a relevant inferred objective rather than claiming the employer explicitly requires it. Review and approve the gap analysis. Generate and approve a time-valid curriculum, including a project that handles retries and concurrent duplicate requests. Materialise an idempotency exercise and save its rubric before the learner answers.

| Step | Synthetic response or event | Expected durable state |
|---|---|---|
| Initial attempt | “Use an in-memory flag to reject duplicates.” | Failed or partial cross-instance coordination criterion; suspected misconception, not permanent label |
| Hint | Tutor explains multi-instance limitation without giving complete design | Saved assistance event |
| Assisted attempt | Learner repeats suggested persistent request-key approach | Supported practice; not independent demonstration |
| Follow-up | New unseen scenario: two instances receive the same request key concurrently | New exercise/rubric or approved equivalent objective |
| Independent answer | Explains durable unique key, atomic coordination, stored outcome, conflict/retry behaviour and failure boundary | Relevant rubric criteria met if human-reviewed answer satisfies them; scoped evidence, observation resolved if appropriate |
| Report | Request readiness | Conceptual API reliability evidence distinguished from unverified production implementation |
| Restart | Reload workspace, rebuild progress, replay last assessment | Same coverage and no duplicate attempts/evidence |

The test must check that next-action reasoning cites actual prior evidence and that historical attempts survive the later pass. It must not promote broad distributed-systems mastery solely from a single idempotency objective. A scripted model can provide expected proposals in unit tests; a live model must produce its own proposals against the same fixtures in evaluation.

## 10. Security, observability and operational controls

The CLI prototype uses synthetic or permissioned data. Do not process real CVs through unreviewed external providers. Before private beta the PRD's authentication, document validation/malware controls, UK data protection review, retention policy, processor terms, deletion and web UI security still apply. This spec cannot certify legal compliance.

| Control | Prototype implementation / test |
|---|---|
| Authorisation | Explicit scope passed by runtime, checked at store and retrieval; synthetic two-user isolation tests |
| Untrusted text | Separate instructions from source content, stage-specific tools, typed outputs, source and response validation |
| URL safety | Allow safe schemes, resolve and block private/loopback/link-local targets, check redirects and actual connection target, cap time/bytes; respect access terms |
| Document processing | Type/size checks, safe parser, paste fallback, no execution of active content; production malware gate separate |
| Secret handling | Environment or secret adapter, no credential material in prompts, traces or repository |
| Privacy boundaries | Public-only knowledge ingestion; private evidence never indexed in shared collections; delete derived data with source |
| Reliability | Save inputs before provider calls, bounded attempts, checkpoint/resume, transactional writes, optimistic version checks |
| Cost | Operator sets run and journey ceilings; log actual usage when available; stop safely at cap |
| Model drift | Record model/provider, prompt, schema, policy and corpus versions; rerun held-out checks before switching |
| Observability | Per operation: run ID, state, timing, counts, validation errors, cost where known, commit refs; minimise sensitive text |

No automated execution of learner code or arbitrary agent shell in E0/E1. No direct unrestricted graph/database write tools. The test runner may execute engine code and scripted tests; this is not the same as executing candidate submissions. Reports and debug output should be redacted by default. For real-user tracing, define retention and controlled access before enabling payload logging.

## 11. Implementation backlog and exit criteria

Six engineering milestones are proposed. They are ordered by dependency, not estimated calendar sprints; duration depends on developer capacity, provider integration and fixture review. PRD sprint numbers indicate integration alignment, not an additional six product sprints.

| ID | Priority | Task | Acceptance check | PRD alignment |
|---|---|---|---|---|
| I0-01 | E0 | Create repository, versioned schemas and fake model adapter | One documented offline test command | S1 foundation / US-18 |
| I0-02 | E0 | Scope-aware store, event journal, idempotent commit, version checks | T01, T21, T22, T29 | S1 / US-01,17,18 |
| I0-03 | E0 | Create frozen fixture manifests and review protocol | Development/held-out split fixed; expected labels separate | All |
| I1-01 | E0 | Implement text/PDF ingestion and source spans; URL adapter fallback | T02, T03, T23 | S2 / US-02,03 |
| I1-02 | E0 | Implement Job Analyst and Candidate Analyst schemas/prompts | Source-backed extraction; T04,T05,T09 | S2 / US-05,06 |
| I1-03 | E0 | Seed typed canonical skills, resolver, validator and source registry | T06,T07,T08; unknown topics remain unresolved | S2 / US-05,06 |
| I1-04 | E0 | Bounded public research/extraction adapter; frozen-corpus implementation first | Known skill reused, unknown skill proposes sourced changes; access failures labelled | S2/S3 |
| I1-05 | E0 | Gap mapping and human review operation | Corrected profile versions and T10 | S2 / US-06 |
| I2-01 | E0 | Objective/activity schemas, priority policy and dependency scheduler | T11–T13; deterministic scheduling | S3 / US-04,08 |
| I2-02 | E0 | Plan generator, validation and approval | T10,T14; eight-section projection available | S3 / US-08,09,18 |
| I3-01 | E0 | Flat retrieval and scoped context builder | T15,T22,T24; context manifests | S4 / US-11 |
| I3-02 | E0 | Tutor, lesson materialisation, rubric and session persistence; integrate LKRES L3-01/02 | T15,T16, LK-01/05/10/14; cited restart/resume | S4 / US-11,12,19,20 |
| I4-01 | E0 | Attempt submission, assistance tracking and assessor | T17,T18,T19 | S5 / US-12,13 |
| I4-02 | E0 | Evidence policy, observations, projection/rebuild, disputes | T19–T22; no completion-to-mastery shortcut | S5 / US-13,14 |
| I4-03 | E0 | Next-action and readiness projection, optional narration | T20,T26; evidence links resolve | S5/S6 / US-14,15 |
| I4-04 | E0 | Obsidian export, anonymised master prompt and delete journey | T26,T27; validate note structure | S6 / US-16,17 |
| I5-01 | E1 | Implement typed graph neighbourhood adapter and retrieval scoring | T07,T22,T24,T28; identical engine contracts | Intelligence experiment / IDD §11 |
| I5-02 | E1 | Complete live-model gateway and held-out benchmark harness | Recorded paired A/B results and failure analysis | US-18, IDD §11 |
| I5-03 | E2 | Trial semantic/temporal memory adapter and optional helper frameworks | C vs B comparison; deletion and scope tests | IDD §10–11 |
| I5-04 | E2 | Targeted diagnostics and optional revision diff | T25; reviewed approval | US-07,10 (P1) |
| I5-05 | E0/E1 | Consolidate decision records and release-readiness report | Reproducible benchmark, gate status and known limitations | S6 / beta review |
| I6-01 | M5/P0 | Goal record, owner-scoped skill profile (closed self-reported levels) and their operations | No self-report becomes evidence; profile survives a journey and is deleted with the account | US-24 |
| I6-02 | M5/P0 | Goal gap from the reviewed graph, with learner add/remove revisions | T31, T33; no requirement invented or deleted | US-26 |
| I6-03 | M5/P0 | Deterministic learning path and path-change preview/approval | T32, T34, T35; rebuild identical at pinned versions | US-27, US-28 |
| I6-04 | M5/P0 | Path progress projection and next-step read | T36; step state and skill state stay separate | US-28 |
| L6-01 | M5/P0 | Reviewed prerequisite edges and role/project/stack goal templates over the seeded domains | Reviewed manifest; every target resolves to a canonical skill; cycle probe refuses | US-26, US-27 |

**Research sub-backlog:** LKRES §11 L0-01 through L5-01 are E0 dependencies of I0–I5, not separate sprints. I1 includes L1 search/extraction and index, I2 L2 pack lifecycle, I3 L3 notebook and citation handling, I4 L4 frozen references/export/deletion, I5 L5 grounding benchmark and live adapter smoke test. L5-02 optional E2. Preserve T01–T30; additionally run LK-01–LK-14. US-19/20 are P0. The graph experiment must not block the notebook baseline.

Milestone exits:

- **I0 — Contracts:** offline run works, fixtures planned and deterministic persistence tests pass. No live provider needed yet.
- **I1 — Knowledge and candidate understanding:** one reviewed backend analysis runs with fake then live model on synthetic data; unknowns and conflicts stay visible. Source provenance and scope tests pass.
- **I2 — Planning:** one approved plan obeys every constraint and preserves omissions; schedule invariants are unit-tested on edge cases. Manual corrections invalidate stale drafts.
- **I3 — Teaching:** learner can resume a cited notebook lesson and submit a response against a fixed rubric after process restart. Mandatory context, selected source pack and citations are validated; limited-mode recovery works.
- **I4 — Evidence:** full golden scenario works, readiness and export are reproducible, disputes and deletion tested. E0 vertical slice is demonstrable even without B/C.
- **I5 — Experiment and decision:** A/B comparison completed on reviewed fixtures, C optional. Write adoption/no-adoption decision and explicit quality, cost and privacy trade-offs. Failure to outperform A is a legitimate successful experiment outcome.

## 12. Export and integration deliverables

The engine exports one complete `obsidian.md` from approved structured records. Preserve the original skill's section order: preparation strategy; weekly roadmap; main portfolio project; certification strategy; essential learning resources; interview preparation; track progress; personalised focus. Append A: books with verification status and mapped reading effort; B: a copy-ready self-contained anonymised tutor master prompt including the actual syllabus; C: evidence, assumptions, research and provenance. Generate YAML properties, progress checkboxes, internal section links and at least three meaningful Mermaid diagrams (dependencies, time allocation, capstone architecture). The progress-tracking section carries the goal, the gap summary and the ordered path steps with their state, and labels every self-reported level as self-reported. Where an objective or resource is unavailable, show that honestly rather than invent it. Append the LKRES source manifest with objective links, snapshot versions, access/verification states and uncovered facets; embed source-selection and grounding instructions in the master prompt. Include only authorised excerpts. The exported plan must include evidence versus activity distinction and avoid raw CV contact details, secrets and unnecessary personal data. The external tutor prompt does not include the exact employer identity or URL by default, following the skill's privacy convention.

Deliverables for implementation handoff:

- [ ] Reference engine source code, setup instructions and CLI usage examples.
- [ ] Versioned contracts/ontology, schema fixtures, prompts and evidence policy.
- [ ] Synthetic fixture corpus, reviewer annotation instructions and split manifests.
- [ ] Scripted-model and live-model evaluation paths with safe defaults.
- [ ] Full golden journey output, readiness report and Obsidian export.
- [ ] Unit/integration/adversarial test report and replay/deletion test results.
- [ ] A/B benchmark report, optional C report, costs and errors with denominators.
- [ ] Architecture decision record: keep flat retrieval, adopt graph context, or extend experiment; framework adoption explicitly justified.
- [ ] Integration guide mapping facade operations to PRD user stories and future application boundaries.

The prototype does not need account UI, web deployment, subscriptions or production-scale database operations. The future application calls the same engine facade and supplies authenticated scope, permitted storage adapters, quotas and job execution infrastructure. Avoid exposing internal LLM tools directly to clients.

## 13. Definition of done and unresolved decisions

E0 is complete when the golden scenario can run from clean state through a cited notebook lesson, export and deletion; LKRES required operations and critical tests pass, grounding metrics and bounded live acquisition smoke test are reported; record/projection invariants, scope and failure recovery pass; and live-model quality is measured honestly. E1 is complete when A/B evaluation results and a justified architecture decision exist, whether or not B wins. Product beta is still subject to all PRD launch gates. A quality failure is a finding, not a licence to ship. E2 is not a release blocker.

Open decisions before implementation: select the OpenAI-compatible endpoint/model and a per-run monetary ceiling after reviewing privacy and available budget; decide who reviews technical gold labels; settle the final held-out corpus size and available research licences; calibrate evidence thresholds beyond the initial conservative all-required rule; review graph edge granularity and hard-versus-advisory pedagogy. M5 adds two owner decisions: which goal templates and prerequisite edges ship in the reviewed seed, and whether the skill profile is reusable across archived goals (ADR-014, ADR-015). Production hosting and database migration remain open; demo web stack is selected.

> [!important] Implementation starting instruction
> Implement I0 and one synthetic backend vertical slice before adding frameworks or live research breadth. Keep authoritative evidence and graph proposals distinct. Do not implement semantic memory, autonomous agent loops or a dedicated graph database until the baseline and evaluation harness work. Each milestone must leave the repository runnable and include its acceptance tests.

## 14. References and review status

- [[job-readiness-platform-mvp-prd|MVP PRD]], especially US-02–20, assessment rules, sprint backlog and release gates.
- [[job-readiness-platform-intelligence-design|Intelligence Design Document]], especially ontology, helper contracts, evidence policy, context budget and graph ablation experiment.
- [[job-readiness-platform-learning-knowledge-research-spec|LKRES]], v0.2: research, retrieval and notebook acceptance contracts.
- `job-preparation-curriculum/SKILL.md`: curriculum structure, study-time conventions, source quality and Obsidian master prompt/book companion rules.

This is a specification and proposed experiment, not implemented or benchmarked software. Framework names are inherited from the IDD; current compatibility and licences must be checked during spikes. All sample data are synthetic and abbreviated; fixture files, complete machine-readable schemas, prompts and engine code are future deliverables. Numeric thresholds, limits and scheduling policies added here are design assumptions to review. The demo stack is selected; production infrastructure is not.


> [!note] Delivery estimate v0.2.1
> See [[job-readiness-platform-delivery-backlog|Estimated Delivery Backlog]] for task-level effort, shared implementation boundaries and capacity planning. Original IDs, design requirements and release gates are unchanged.
