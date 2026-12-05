# Roleward repository instructions

Roleward is a Python/FastAPI application with a React/TypeScript/Vite web workspace, SQLite demo persistence and a configurable OpenAI-compatible Chat Completions adapter. This repository starts as specifications only. Do not infer that an application or any test suite has already been implemented.

## Read before working

Read README and the relevant requirements in `docs/`. For intelligence work, read IDD, Engine Spec and LKRES. For API/UI/storage work, read the Technical Design and applicable PRD stories. Use the Delivery Backlog IDs and acceptance checks. For test work, load the `backend-testing` or `frontend-testing` skill from `.agents/skills/`. The original curriculum skill in `reference/` is a reference for expected content and validation, not a production runtime dependency.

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

## Commit messages

- The subject says what the change does to the repository, in the imperative: `Add contract primitives and a schema drift gate`, `Bump CI actions off the deprecated Node 20 runtime`. It never names the milestone, the branch or the plan's task identifier (`i0(B1):`, `I0-01`, `A2`) — the branch already scopes the milestone and `docs/backlog-status.md` maps tasks to commits.
- Subject: sentence case, imperative mood, no trailing period, 72 characters or fewer. Use a body when the reason is not obvious: why the change was needed, the decision or trade-off taken, the migration or follow-up it implies. Wrap the body at 72 columns.
- Reference an ADR, a specification section or a requirement ID in the body when it explains the reason; never as a prefix to the subject.
- One logical change per commit. Keep formatting-only churn, dependency bumps and documentation updates in their own commits unless the change is inseparable from the code it describes.
- Merge commits describe what was integrated, for example `Merge backend skeleton and local environment`, never `merge(i0): A2 …`.
- Never rewrite published history to fix a message; correct it going forward and note the correction in the pull request or backlog status.

## Engineering defaults

Use explicit workflow state, typed Python data, short SQLite transactions, recoverable operation state, server-side provider configuration, and replaceable transport/storage/research adapters. Do not introduce heavy infrastructure without a measured need. Prefer small commits and simple, readable implementation. No actual learner data before authorization and deletion controls are verified. Exact dependency versions are selected and pinned during I0.

## Code intelligence

- `pyrightconfig.json` is the Python source of truth: `strict`, `backend/` only, and the vendored `reference/` tree is ignored and excluded. Do not weaken it to silence a real error, and never edit `reference/` code to satisfy a diagnostic.
- Language servers start on first use. A first `lsp_diagnostics` call may return the tree-sitter fallback (`syntax only, no type checking`) or "No diagnostics received yet"; retry before concluding either way. `.pi-lsp.json` auto-starts the Python and TypeScript servers and is only read when this project is trusted.
- `lsp_diagnostics` with `path="*"` can include diagnostics for files deleted or renamed since the server started. Check the files you changed individually.
- There is no project `sgconfig.yml` yet, so `ast_grep_scan` without inline rules fails; pass `rule_yaml` or `rule_file` until I0 adds the rule library. `ast_grep_run`, `ast_grep_outline` and `ast_grep_debug_query` work as-is.
- `grep` is served by the shared tgrep index, so `.gitignore` decides what is searchable. Keep environments, build output, local data and logs ignored.

## Coding style

These rules apply to all code in the repository: Python, TypeScript/TSX, SQL, CSS, shell, YAML/JSON configuration, Markdown and prompt/schema assets. Match the surrounding file; do not reformat or restyle code you are not otherwise changing. Style-only churn belongs in its own commit.

### Comments and documentation in every language

- Every module, class and function carries a documentation comment, including private helpers with non-obvious logic. Document the contract (intent, inputs, outputs, units, error behaviour, side effects), not a restatement of the signature.
- Use a documentation format native to the language: Python docstrings, JSDoc/TSDoc for TypeScript, `--` header comments for SQL objects, a leading block comment for shell and CSS sections, and short header comments for YAML/JSON assets.
- Comment why, not what. Prefer a clearer name over a narrating comment; never leave commented-out code, author/date tags or change logs (git holds that).
- **Long or complex functions:** if a function exceeds 18 lines in any language, or implements a non-obvious algorithm, add inline comments: a short header describing the steps plus a comment at each branch, invariant, boundary condition, tolerance, retry or performance trade-off that a reader cannot infer from the code.
- Keep comments honest. Update them in the same change as the code; a stale comment is a defect, and an inaccurate claim in a docstring is worse than no docstring.

### Python

Every function and method uses a multiline triple-quoted docstring. Include a one-line summary, then `Args`, `Returns` and `Raises` sections when applicable:

```python
def apply_plan(plan: Plan, store: PlanStore) -> ApplyResult:
    """Apply one validated plan version to authoritative state.

    Args:
        plan: Immutable plan version to commit; already schema-validated.
        store: Repository scoped to the authenticated owner and journey.

    Returns:
        The committed result with its new version identifier.

    Raises:
        VersionConflict: If the plan's expected version is stale.
    """
```

- Type everything: public signatures, module-level state and boundary models. Use Pydantic v2 for external contracts and plain dataclasses or `TypedDict` internally. No bare `Any`, no untyped `dict` across module boundaries, no `# type: ignore` without a stated reason.
- PEP 8 with 4-space indentation: `snake_case` functions/modules, `PascalCase` classes, `UPPER_SNAKE_CASE` constants. Prefer `pathlib`, f-strings, explicit exception types and chaining (`raise ... from exc`). Avoid mutable default arguments and bool-flag parameters that hide two behaviours.
- Structure: small functions with early returns instead of deep nesting; imports grouped as standard library / third party / first party; no cycles. Keep the engine free of FastAPI and frontend imports, and reach storage, model and search adapters only through their interfaces.
- Never `print()` outside an explicit CLI entry point: use structured logging. Never swallow exceptions with a bare `except:`.
- Format and lint with one pinned configuration (chosen at I0) and let the tool decide layout; do not hand-format against it.

### TypeScript and React

Classes and functions use block `/** */` documentation with `@param`/`@returns` tags and JSDoc for exported types, hooks and components:

```typescript
/**
 * Adds two numbers
 * @param a First number
 * @param b Second number
 * @returns The sum of a and b
 */
function sum(a: number, b: number): number {}
```

- Strict mode on. No `any`, no non-null `!` without a stated invariant, no type assertions to silence errors (`as unknown as` is a code smell). Model boundaries with `unknown` plus validation and narrowing; model state with discriminated unions and exhaustive `switch` handling.
- Naming and layout: `PascalCase` components and types, `camelCase` functions, hooks and props, `UPPER_SNAKE_CASE` module constants. One component per file, named exports, colocated tests, `index.ts` only for a deliberate public surface.
- Write typed, pure helpers for derivation; never duplicate a server rule in the client. Derive state instead of storing a second copy, and keep effects limited to real external synchronisation with cleanup.
- Preserve the server's authority: treat responses, streamed chunks, model output and rendered Markdown/Mermaid as untrusted. Render Markdown only through the sanitised pipeline, never with raw HTML enabled, and never place credentials or secrets in a browser bundle.
- Accessibility is part of style: semantic elements, labelled controls, visible focus, keyboard operation, `prefers-reduced-motion` respected, and no colour-only meaning.
- Typecheck (`tsc --noEmit`), lint and format through the pinned configuration; do not bypass a rule with a disable comment without a stated reason.

### SQL and migrations

- Uppercase keywords, `snake_case` identifiers, plural table names, explicit column lists (no `SELECT *`). Parameterise every value; never interpolate user input into SQL, including identifiers.
- Every scoped table carries its owner/journey columns and foreign keys, and every query filters inside that scope before results reach the model or the client. Add the index a documented query path needs.
- Keep transactions short and never hold a write transaction across a model, search or HTTP call. Enable foreign keys per connection, WAL on local disk and a bounded busy timeout.
- Migrations are forward-only, ordered, versioned and reviewed, and are the only way to change schema. Destructive steps preserve or explicitly document the provenance and deletion path they affect.
- Use `--` comments to explain non-obvious predicates, denormalisations and index choices.

### CSS

- Keep the CSS approach chosen at I0 (for example CSS Modules) and stay consistent with it. Prefer a small set of design tokens as custom properties over repeated literals; lowercase `kebab-case` class names with semantic names.
- Mobile-first media queries, logical properties, flex/grid for layout, and no `!important` or deep selector chains without a stated reason. Style through classes, not inline styles or element positions.
- Every interactive state has visible focus, hover and disabled styling with WCAG 2.2 AA contrast. Motion needs a reduced-motion alternative and must not block interaction.

### Shell, YAML, JSON and configuration

- Shell: quote expansions, `set -euo pipefail`, small scripts with a header comment describing usage and required environment, no destructive commands against real data.
- YAML/JSON: two spaces, no tabs, comments where a field is not self-explanatory, and a stable key order that groups related settings. Keep machine-generated files out of hand edits.
- Configuration is server-side and read from the environment with validation and explicit defaults; commit `.env.example`, never real `.env` files, keys or tokens. Version prompts, schemas and rubrics in-file with an explicit version field and a change record.

### Markdown and specification documents

- One `#` heading per document, sequential heading levels, fenced code blocks with a language tag and relative links. Use the Delivery Backlog IDs when describing work.
- Record a decision in the same change as the code it governs; do not silently restate or contradict an existing requirement. Update affected docs, backlog status and decision records instead of leaving them drifted.

### Tests

- Name a test for the behaviour it proves, not the function it calls, and keep arrange/act/assert visible. Fixtures are synthetic, deterministic and offline, with a scripted model; live provider tests stay opt-in behind an explicit budget.
- Assert on observable contracts and invariants, not internal call order, unless the ordering is the contract. No real CVs, candidate data or secrets in fixtures, snapshots or logs.
