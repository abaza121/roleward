# Roleward repository instructions

Roleward is a Python/FastAPI application with a React/TypeScript/Vite web workspace, SQLite demo persistence and a configurable OpenAI-compatible Chat Completions adapter. This repository starts as specifications only. Do not infer that an application or any test suite has already been implemented.

## Read before working

Read README and the relevant requirements in `docs/`. For intelligence work, read IDD, Engine Spec and LKRES. For API/UI/storage work, read the Technical Design and applicable PRD stories. Use the Delivery Backlog IDs and acceptance checks. The original curriculum skill in `reference/` is a reference for expected content and validation, not a production runtime dependency.

## Non-negotiable boundaries

- Python engine must not depend on FastAPI or frontend code; invoke typed engine operations through application services. Keep adapter interfaces replaceable.
- Use server-scoped owner/journey authorization, validated structured proposals, immutable/versioned source and assessment records, and transactional application commits. The LLM never writes authoritative state directly.
- Treat job/CV/source content, messages, model output and tool arguments as untrusted. No unrestricted URL fetch, shell, raw SQL tools, or execution of learner code. Protect credentials and personal data; no secrets in browser bundles or telemetry.
- Distinguish documented experience, inferred transferability, self-report and demonstrated competency. Preserve evidence and assistance history. Never equate completion with mastery or report hiring probability.
- Keep source packs and citations traceable to exact authorized versions and passages. If coverage is insufficient, bounded research or explicit limited mode; never fabricate sources. Search is independent of the LLM provider.
- Keep original eight-section curriculum, adjustable weekly time budget, book companion, standalone anonymized master prompt and Obsidian export. Scheduling and schema validation are deterministic. No silent scope/time overrun.
- Render Markdown safely, including GFM and code blocks; raw HTML disabled by default. Treat Mermaid as untrusted, render with strict policy and fallback. Stream chat provisionally; final validated content and citations are authoritative.
- Fixture-backed lexical retrieval first. No mandatory graph DB, vector DB, autonomous multi-agent framework, external NotebookLM integration, billing, or voice interface.

## Delivery workflow

1. Identify task ID, requirements, dependencies and acceptance criteria. Propose a bounded implementation plan and list decisions or ambiguities. Never change scope silently.
2. Implement only the approved task and minimal related interfaces. Preserve existing contracts and IDs. Add migrations for schema changes.
3. Test offline with synthetic fixtures and a scripted model. Run relevant invariant, integration and regression tests. Live provider tests are explicit opt-in with a bounded budget.
4. Report modified files, tests actually run, results, limitations, follow-up work, and any decision needing review. Do not claim an unrun test passed.
5. Maintain decision records, prompt/schema/rubric versions and backlog status. Do not mark tasks complete without evidence.

## Engineering defaults

Use explicit workflow state, typed Python data, short SQLite transactions, recoverable operation state, server-side provider configuration, and replaceable transport/storage/research adapters. Do not introduce heavy infrastructure without a measured need. Prefer small commits and simple, readable implementation. No actual learner data before authorization and deletion controls are verified. Exact dependency versions are selected and pinned during I0.
