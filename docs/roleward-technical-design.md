---
title: Roleward — Technical Design
version: "0.3"
status: proposed implementation baseline
tags: [roleward, architecture, starter-kit]
---
# Roleward — Technical Design

> [!abstract] Purpose
> Translate the existing PRD, IDD, Engine Spec, LKRES and Delivery Backlog into a concrete demo implementation direction. This document specifies boundaries and decisions, not implemented software.

## 1. Technology decisions

| Decision | Selected baseline | Reason / boundary |
|---|---|---|
| Product name | Roleward | Use `roleward` for repository and package namespace. |
| Intelligence engine | Python (suggest 3.12+) | Typed domain services and independent tests; no HTTP or UI coupling. |
| Web API | FastAPI | Pydantic contracts, OpenAPI, async I/O and streaming. |
| Web UI | React + TypeScript + Vite | Interactive notebook, chat, source panel and rich Markdown; no SSR requirement. |
| Demo storage | SQLite, WAL mode | Transactional local persistence, easy backup; one demo deployment, bounded write concurrency. |
| LLM | OpenAI-compatible `/chat/completions` | Configurable endpoint/model and server-only key. No dependency on provider-specific Responses, files or search APIs. |
| Search | Replaceable provider interface | One real search/extraction path required for E0, vendor deferred. |
| Retrieval | SQLite FTS5 lexical baseline + typed relationships | Test FTS5 availability; fallback lexical implementation for fixtures. Graph/vector systems remain experiments. |

Suggested tooling, subject to a compatibility/licence check at I0: Pydantic v2, HTTPX, SQLAlchemy 2 and Alembic (or a justified thin SQLite adapter with versioned migrations), pytest; React Router, TanStack Query, react-markdown, remark-gfm, rehype-sanitize, a syntax highlighter, and lazily rendered Mermaid diagrams. CSS approach open; avoid heavy UI frameworks until the workspace interaction is proven. Pin versions during implementation, not in this design pack.

React/Vite is selected over a server-rendered framework because Roleward is primarily an authenticated interactive workspace rather than an SEO-oriented content site. A static marketing site can be added separately later.

## 2. Logical deployment

```mermaid
flowchart TD
  Browser[React learning workspace] -->|REST and SSE| API[FastAPI application]
  API --> App[Application services and auth scope]
  App --> Engine[Python intelligence engine]
  Engine --> Models[OpenAI-compatible adapter]
  Engine --> Research[Search and extraction adapters]
  Engine --> Store[Repository and retrieval ports]
  Store --> SQLite[(SQLite demo database)]
  Store --> Files[Private source files]
  App --> Jobs[Persisted operation runner]
  Jobs --> Engine
```

One repository and modular monolith. In development Vite proxies `/api` to FastAPI; in the demo a same-origin static build can be served behind the API/reverse proxy. User-facing workflows use the web UI. A small CLI or direct engine test harness is optional developer tooling. The engine must execute independently of the HTTP transport. Do not introduce microservices, distributed queues or a graph database for I0.

## 3. Proposed repository layout (not created source)

```text
roleward/
  AGENTS.md
  README.md
  docs/
  reference/
  backend/
    pyproject.toml
    .env.example
    roleward/
      api/                 # FastAPI routers, DTOs, auth and SSE
      application/         # workflows, scoped operations, jobs
      engine/
        contracts/         # versioned canonical and proposal schemas
        knowledge/         # ontology and entity resolution
        candidate/         # profile, gaps, learner model
        planning/          # scheduling and curriculum
        research/          # query planner and coverage checks
        library/           # source versions, spans and retrieval
        notebook/          # packs, selection and notes
        learning/          # lesson and tutor orchestration
        assessment/        # rubric evaluation and evidence policy
        context/           # scoped prompt builder and budgets
        exports/           # Obsidian and master prompt
      adapters/
        llm/               # OpenAI-compatible and scripted fake
        persistence/       # SQLite repositories and migrations
        search/            # one selected vendor, offline fixture
        documents/         # PDF/text/HTML processing
      prompts/             # versioned templates
    tests/                 # unit, integration, invariants, fixtures
  frontend/
    src/
      app/                 # routing and shared providers
      features/            # journeys, gaps, roadmap, notebook, reports
      components/          # Markdown, citations, chat, accessible UI
      api/                 # typed HTTP/SSE clients
    tests/
  evaluations/             # frozen corpus, benchmark runners and reports
  data/                    # ignored local runtime files
```

Dependency direction: `api -> application -> engine` and `adapters -> engine ports`. Engine modules must not import FastAPI, React-specific data or provider SDK objects. Storage and providers are injected; application operations control actor/journey scope. Use ordinary Python functions and explicit workflow states before adding an agent framework.

## 4. Persistence and ownership

Use the Engine Spec's canonical record catalogue. Map it to SQLite tables with foreign keys, transactions, migration history and explicit owner/journey columns. The exact DDL is I0/I1 work. Store shared skills separately from private candidate evidence, immutable source snapshots, source spans, plan versions, rubrics, attempts, evaluations, evidence and operation runs. Index ownership and foreign keys, and use FTS5 over authorised source passages if available. Search results must be filtered within scope before being returned to the model. FTS indexes are derived and rebuilt/deleted with their sources. Do not store raw credentials or private resumes in shared indices.

Event/evidence history is append-oriented within retention rules; correction/supersession preserves provenance, and deletion must remove private payloads and derived indexes/caches. SQLite transactions must be short; never hold a write transaction during a model or search call. Enable foreign keys per connection, WAL on local disk, bounded busy timeout and tested backup/restore. One process/worker initially; use a durable operation table with explicit state and retry/claim policy. Multiple web workers, external queue or production DB are later decisions. A local synthetic single-user demo is not equivalent to a secure multi-user private beta: implement authenticated scoped access and deletion before real users or CVs are accepted.

## 5. Model gateway

The model provider is an interchangeable OpenAI-compatible API, not necessarily OpenAI itself. Use a configurable base URL including the provider's version path, a selected model identifier and server-side credential. Do not hard-code an OpenAI host or append `/v1` twice. The same gateway supports scripted fixture responses for reproducible tests. Keep task routing optional (planner/tutor/assessor model overrides) and store actual resolved model and prompt versions in operation records.

### Configuration contract (example only)

```dotenv
ROLEWARD_LLM_MODE=fixture
ROLEWARD_LLM_BASE_URL=https://your-provider.example/v1
ROLEWARD_LLM_API_KEY=
ROLEWARD_LLM_MODEL=
ROLEWARD_LLM_TIMEOUT_SECONDS=60
ROLEWARD_LLM_MAX_RETRIES=1
ROLEWARD_DB_PATH=./data/roleward.sqlite3
ROLEWARD_STORAGE_PATH=./data/private
ROLEWARD_SEARCH_MODE=fixture
```

Live mode requires a valid base URL and any credential the endpoint requires. Official Deploy
endpoints default to DeepSeek V4.1 Flash 1017 and a 300-second request timeout. An explicit model or
timeout overrides those defaults. Other endpoints require an explicit model. Base URL is operator
configuration, never a model tool or browser-provided arbitrary destination. Check endpoint
capabilities with a controlled smoke test before enabling live mode. Never expose keys through
frontend environment variables, SSE, logs, prompt content or exported files. A local no-key endpoint
must be explicitly configured. TLS and egress policy are required for hosted real-user use.

### Required gateway operations

| Operation | Behaviour |
|---|---|
| `generate` | Send a scoped prompt/context; decode and validate a typed proposal. |
| `stream` | Yield assistant text deltas plus a final structured result or error; no direct commits. |
| `capabilities` | Record tested support for streaming, JSON schema/JSON mode, tools, token fields and context limits. |
| `usage` | Record reported tokens and latency; missing usage is unknown, not zero cost. |

Use `POST {base_url}/chat/completions`. Native structured output is a capability, not an assumption. If unsupported, request JSON in the prompt, parse strictly, validate against Pydantic and business constraints, and allow at most one bounded repair attempt. Fail explicitly if still invalid. Tool calls are optional: orchestrator-controlled retrieval works even on models without reliable function calling. Keep a token and request budget per operation; apply timeouts, cancellation, bounded retry for transient failures and idempotent application commits. Never automatically retry a partially emitted chat as if nothing happened. Treat provider-returned citations and tool arguments as untrusted. Cite only exact authorised source spans returned by the retrieval layer; no fabricated citations. Research uses separate search adapters; a Chat Completions endpoint alone is not a search engine.

## 6. API and async operation design

REST routes below are suggested transport mappings, not new authoritative operation IDs. Preserve Engine Spec operations, envelope, expected versions and idempotency contracts; publish OpenAPI and generate or validate TypeScript client types during implementation.

| Route | Purpose |
|---|---|
| `POST /api/v1/journeys` | Create a scoped preparation journey |
| `POST /api/v1/journeys/{id}/inputs` | Job text/URL, CV PDF or profile text upload |
| `POST /api/v1/journeys/{id}/analysis` | Start requirements and candidate analysis |
| `PUT /api/v1/journeys/{id}/gap-review` | Correct/approve gap records with versions |
| `PUT /api/v1/skill-profile` | Save the owner-scoped, versioned skill profile (M5) |
| `POST /api/v1/journeys/{id}/goal` | Set the goal type, title and target outcome (M5) |
| `GET /api/v1/journeys/{id}/goal-gap` | Read the graph-derived goal gap (M5) |
| `PUT /api/v1/journeys/{id}/goal-targets` | Add or remove target skills with versions (M5) |
| `GET /api/v1/journeys/{id}/path` | Read the versioned learning path (M5) |
| `GET /api/v1/journeys/{id}/progress` | Read step progress and the next step (M5) |
| `POST /api/v1/journeys/{id}/path/preview-change` | Preview a goal/profile/availability change (M5) |
| `POST /api/v1/journeys/{id}/path/apply-change` | Approve and apply the previewed change (M5) |
| `POST /api/v1/journeys/{id}/plans` | Start curriculum generation |
| `POST /api/v1/journeys/{id}/plans/{version}/approve` | Approve validated plan |
| `POST /api/v1/journeys/{id}/activities/{activity_id}/prepare` | Prepare/reuse lesson source pack |
| `GET /api/v1/journeys/{id}/notebook` | Notebook and selected source versions |
| `PUT /api/v1/journeys/{id}/notebook/selection` | Apply versioned inclusion/exclusion |
| `POST /api/v1/journeys/{id}/sessions` | Start or resume study session |
| `POST /api/v1/sessions/{id}/turns` | Persist user message; start tutor operation |
| `GET /api/v1/operations/{id}` | Poll persisted operation status |
| `GET /api/v1/operations/{id}/events` | SSE stream for operation progress/turn text |
| `POST /api/v1/sessions/{id}/attempts` | Submit answer and request assessment |
| `GET /api/v1/journeys/{id}/notes` | Read the journey's private notebook notes |
| `POST /api/v1/journeys/{id}/notes` | Create one private, versioned notebook note |
| `PUT /api/v1/journeys/{id}/notes/{note_id}` | Update one note with its expected version |
| `GET /api/v1/journeys/{id}/readiness` | Evidence-linked progress/readiness |
| `GET /api/v1/journeys/{id}/export` | UTF-8 Obsidian output |
| `DELETE /api/v1/journeys/{id}` | Scoped deletion workflow |

All identifiers checked against actor scope, even session-only routes. Slow operations return an operation ID and status (`queued`, `running`, `succeeded`, `failed`, `cancelled`); preserve input and last committed state on error. Persist events or reconstruct safe final state for reconnection; no duplicate user turn on retry. SSE events suggested: `status`, `text_delta`, `citation_manifest`, `completed`, `error`. Render deltas as provisional, not final cited claims; commit the validated final response and exact source manifest atomically. When support is insufficient, disclose limited mode rather than invent references. Provide polling fallback. Handle disconnect and cancellation explicitly. Avoid blocking the event loop on PDF extraction or long synchronous calls. FastAPI BackgroundTasks alone is not durable; persisted operation state plus recovery is required where the PRD requires it.

### Optional finish estimate on an analysis operation

- The durable operation status document may publish an optional UTC `estimated_finish_at` for an
  eligible active run. It is derived from that run's own admitted instant and a server-side,
  versioned aggregate timing profile matched on operation kind, execution mode and model, prompt
  pins and the Review execution strategy. It describes admitted time through expected availability
  of a validated result and never alters stage, dispatch, reuse, retries, ordering or completion.
- It fails closed: no estimate for terminal, prior or unknown executions, missing or invalid
  calibration, unsupported configuration or an unverifiable fingerprint. A retry states its own
  admitted instant, the value stays stable across polls and reattachment with an unchanged profile,
  and the member is optional so older clients and recorded documents remain compatible.
- Calibration is offline and pure (`backend/roleward/api/analysis_timing.py`): deterministic grouped
  splits, 20 training and 10 held-out observations per group, the training median as the expected
  duration, published only when the held-out median absolute error is within 35% of the estimate and
  the late share is at most 65%. Unfinished and malformed observations are counted separately, never
  seed an estimate, and selection bias is reported. Thresholds are experimental.
- `ROLEWARD_ANALYSIS_TIMING_PATH` is an optional validated settings path read once at composition;
  absent or empty disables estimates, and a malformed, stale or mismatched document composes no
  profile rather than failing a request. No profile ships enabled for a live provider, and scripted
  fixture timing is valid only for the synthetic demonstration.
- The web client renders **Est. M:SS left** from the absolute instant, updates the number visually
  once per second without announcing ticks, pauses and hides the number while reconnecting or stale,
  shows **Taking longer than expected** after expiry while the server reports work active, and stops
  when a committed result is being loaded or the operation is terminal. It never renders an
  estimated percentage.

## 7. Web workspace design

```mermaid
flowchart LR
  P[Public landing page] --> A[Sign in or register]
  A --> R[Onboarding rail]
  R --> B[Goal and skill profile]
  B --> C[Goal gap]
  C --> H[Learning path]
  H --> D[Plan approval]
  D --> E[Learning notebook]
  E --> F[Assessment and feedback]
  F --> S[Progress check]
  S -->|next step| E
  S -->|goal, profile or time changed| C
```

`/` is the public landing page (ADR-016). The signed-in workspace lives behind `/app`; the
onboarding rail is a five-step flow with no Save control, the profile commits at step 3 and the
journey at step 5 (ADR-015). Goal, gap, path and progress are first-class pages for every goal type;
a role goal with an advert also carries the requirements and readiness pages. The gap editor adds,
removes and reviews target skills without inventing canonical knowledge. The path page shows ordered
steps with kind, prerequisite, state and next step, and a change preview before anything applies.

Each rail move is presentation only: the outgoing panel leaves the tab order and accessibility tree,
the destination heading takes focus once, a same-document View Transition cross-fades the real
outgoing DOM where the API exists, the incoming panel fades without it, and reduced motion changes
steps immediately; no action waits for an animation and no exiting panel keeps a tab stop. The Goal
and Analysis Review flows share the same rail for Advert, Analysis and Results, with the estimate
rendered inside the shared progress surface described in §6.

Desktop notebook: a chat-first three-column workspace — the shell navigation, the tutor chat as the main column with a collapsible lesson card, and a Sources/Your notes rail. Source upload, research/selection and the source inspector open as drawers; the composer is docked. Lesson inline reference markers and the lesson citation list are hidden; the validated sources stay one click away in the rail and inspector, and the tutor's claim citations remain. The visual styling pass is separate. On smaller screens the rail becomes a drawer and the chat stays primary. Sources show actual title, version, selected state, authority and limited-mode warning. Citation interactions open the exact passage and source locator, not just the homepage. Progress distinguishes completion from demonstrated skill; no invented readiness percentage. Preserve user's draft, scroll position and selected source state appropriately. Provide explicit retry/error UI, visible model/research state and clear hint vs solution controls.

Markdown: support GFM tables, lists, fenced code, links and checkboxes with react-markdown + remark-gfm. Use safe renderers and disable raw HTML by default; sanitise any allowed extensions and validate URLs. Syntax highlight code without evaluating it. Render Mermaid only from validated fenced blocks in strict/sandboxed mode, with size/time limits and a text fallback; no arbitrary scripts. Consider KaTeX only if maths lessons need it. Never treat user/LLM text as trusted HTML; enforce safe links, CSP, keyboard navigation and screen-reader announcements that do not spam each token. Use server-authoritative progress; do not derive mastery by parsing chatbot text.

## 8. Research and intelligence boundaries

Use LKRES source snapshots, selected source packs, coverage tests and citation validation. The first learning slice uses synthetic fixtures and lexical retrieval. Live search adapter discovery/fetch must enforce URL/redirect/SSRF restrictions, budgets, content rights, versioning and scoped indexing. Research queries exclude CV/identifying data. Model-generated plans and evidence updates are proposals, validated with deterministic policies. The eight original curriculum sections, verified book companion, expanded anonymised master prompt and Obsidian export remain requirements. Graph retrieval and semantic/temporal memory variants must use the same frozen fixtures and be benchmarked separately, not block the demo.

## 9. Testing and rollout

- I0: package structure, schema manifests, SQLite migrations/scope/transaction tests, scripted gateway, minimal FastAPI route, React shell and CI. No real candidate data.
- M5 goal layer: a role, a project and a new-stack fixture each produce a gap and a path from the reviewed graph; self-report never becomes evidence; the rail completes by keyboard and at 375 px; the landing page has axe 0 and no anonymous tracking. The path is rebuilt from pinned versions and a change preview is declined and accepted in tests.
- Alpha: one synthetic Unity/C# to backend journey through web UI; approval, time budget, selected sources, cited chat, assessment and evidence persistence. Developer harness optional. Fail safely on invalid outputs, insufficient sources, provider outages and restarts. One bounded live search/model smoke test once credentials are supplied.
- E0: complete existing T and LK invariant suites and three-domain evaluation. Implement original acceptance criteria, rights/deletion and export; compare live and fixture runs.
- Private beta: authenticated multi-user boundary, secure storage, accessibility, operational recovery, budgets and privacy disclosures. Review SQLite concurrency/hosting before accepting load. Do not confuse a synthetic demo with beta readiness.

Use pytest for unit/integration/invariant tests, frontend unit/component tests (e.g. Vitest and Testing Library), browser end-to-end tests (e.g. Playwright), and separate opt-in live provider tests. Pin dependencies and record tool/provider capabilities. No live tests in default CI; no real API secrets or CVs in fixtures.

## 10. Decisions still open

Exact model/base URL, API budget, search/extraction provider, production authentication/hosting, production database, file storage deployment, package versions, design tokens and whether optional helpers improve quality. M5 adds: the landing page visual/content reference and brand assets (ADR-016), the reviewed goal templates and prerequisite edges that ship (ADR-014), and whether the skill profile is reusable across archived goals (ADR-015). The selected stack is not an assertion of provider compatibility or benchmark performance. Preserve v0.2.1 estimates until actual velocity is measured. See [[job-readiness-platform-delivery-backlog|Delivery Backlog]].
