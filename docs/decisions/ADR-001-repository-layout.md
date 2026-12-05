# ADR-001 — Repository layout

- **Status:** accepted (CP1, 2026-12-04)
- **Decisions:** D-01 (repository layout), D-10 (approval scope)
- **Source:** [plan §4.1–§4.2 and §17.1](../../tasks/plan.md), [Technical Design §2–§3](../roleward-technical-design.md)

## Context

Roleward is one modular monolith: a Python intelligence engine, a FastAPI HTTP API, a
React/TypeScript/Vite learning workspace and SQLite demo persistence (Technical Design §1–§2). The
foundation must run offline, and the engine must stay free of transport and storage imports so the
same code can later serve the web API, tests and evaluation harnesses without being rewritten. That
boundary is a stated repository rule, not a stylistic preference.

The design pack contains two candidate shapes. Technical Design §3 gives a physical layout rooted at
`backend/roleward/...` and `frontend/...`. Engine Spec §7.1 sketches a logical layout with an
`intelligence-engine/` tree. README records the authority order: Technical Design governs the
selected stack and implementation boundaries, Engine Spec governs runtime contracts.

The plan also records an empty top-level `src/` with no content. Leaving that placeholder in place
invites a second, ambiguous source root once packaging, CI and fixtures depend on paths.

The layout is expensive to change after packaging, CI and imports exist, so it is recorded before A2
creates any file. The same record fixes the scope of what has been approved: D-10 records that A–G
(I0) is approved now and that H is reviewed again before implementation.

## Decision

**D-01 — `backend/` + `frontend/`, empty `src/` removed.**

- One repository, two application roots: `backend/` (Python package, packaging, migrations, tests)
  and `frontend/` (Vite workspace, components, tests). The empty `src/` placeholder is removed
  rather than repurposed; there is no shared source root at I0.
- The engine is a package inside the backend: `backend/roleward/engine/` with `contracts/`,
  `ports/`, `runtime/` and the domain subpackages (`knowledge/`, `candidate/`, `planning/`,
  `research/`, `library/`, `notebook/`, `learning/`, `assessment/`, `context/`, `exports/`) added
  empty until used. It is not a standalone distribution or service.
- Adapters (`adapters/llm/`, `adapters/persistence/sqlite/`, `adapters/clock.py`, `adapters/ids.py`),
  the API (`api/`), the developer CLI (`dev/cli.py`) and prompts (`prompts/`) sit beside the engine
  in the same package.
- Dependency direction is `api → application services → engine`; adapters implement engine ports.
  `roleward.engine.*` imports only the standard library, `pydantic` and its own modules. It must not
  import `fastapi`, `starlette`, `uvicorn`, `sqlite3`, `httpx`, provider SDKs,
  `roleward.adapters.*` or `roleward.api.*`. The rule is machine-enforced by an AST test in CI (B5),
  not carried by convention.
- Supporting roots: `evaluations/` for frozen synthetic fixtures and annotations,
  `docs/decisions/` for this record set, `docs/backlog-status.md` for delivery accounting,
  `.github/workflows/ci.yml` for CI, and a gitignored `data/` for the local database and private
  files. Backend configuration lives in `backend/pyproject.toml`, `backend/uv.lock`,
  `backend/alembic.ini` and `backend/migrations/`; the web toolchain lives in
  `frontend/package.json`, `frontend/tsconfig.json` and `frontend/vite.config.ts`.
- The web UI is the product interface. `roleward.dev` is developer tooling only: `verify`, schema
  export, fixture checks and migration checks. It is not a learner interface.
- In development the Vite server proxies `/api` to `127.0.0.1:8000`; a same-origin static build can
  be served behind the API later, without moving the web source into the backend tree.

**D-10 — approval scope.**

- A–G (milestone I0) is approved now. H is reviewed again before implementation begins.
- CP5 is a hard go/no-go: no I1 implementation starts before it, and the H1–H5 work stays planned
  but unstarted until the review.

## Alternatives considered

- **Adopt the Engine Spec §7.1 layout with a top-level `intelligence-engine/` tree.** Rejected: the
  Engine Spec layout is logical, not physical, and Technical Design governs implementation
  boundaries (plan §4.1). Building both shapes would duplicate packaging roots and turn a module
  boundary into a repository split without a stated requirement.
- **Extract the engine into its own repository or installed distribution.** Rejected for I0: no
  measured second consumer exists; Technical Design §2 keeps a modular monolith and excludes
  microservices at I0. An in-process port call also keeps scope, transactions and tests simpler than
  a cross-process contract.
- **Reuse the root `src/` for shared code.** Rejected: no shared code exists at I0. The two
  toolchains already have distinct roots and lockfiles (`backend/pyproject.toml`,
  `frontend/package.json`), and a third root would make the boundary test and ownership ambiguous.
- **One configuration root with a single workspace covering Python and Node.** Rejected: A2 and A3
  own separate dependency sets, and A4 runs backend and frontend as separate CI jobs. Merging them
  would couple the Python and Node release processes for no benefit at this size.

## Consequences

- A2 and A3 create the two roots; A4 adds separate CI jobs; the root README documents setup for
  both.
- An accidental FastAPI, SQLite or HTTP-client import in the engine fails CI rather than being
  caught in review, and the engine stays testable without an HTTP client or a database.
- Adapters are replaceable: the scripted gateway, SQLite store, clock and ID factory are injected
  through ports, which is also what makes deterministic fixtures possible.
- Cost: two toolchains and two lockfiles to maintain. Application services must stay thin enough to
  absorb transport concerns so `roleward.engine` stays transport-free.
- D-10 means H1–H5 do not start on the strength of this approval. The CP5 review is a separate gate
  with its own evidence, and I0 work is reported under the backlog IDs (S1-01 for the web shell, per
  X-04).
- `docs/backlog-status.md` is the single accounting source for delivery; this ADR set does not
  duplicate task status.

## Status

`accepted` at CP1 on 2026-12-04 — the human review of layout, pinned versions and the green CI run. See [backlog status](../backlog-status.md).

Originally recorded from the confirmed decision in plan §17.1. The CP1 review approved the layout and the pinned toolchain, and the record binds A2 onward.

## Revisit trigger

- A second engine consumer appears that cannot share the backend package: a separate worker process,
  another product surface, or an external evaluation service.
- CP5 shows the boundary test cannot be expressed with this package layout, or a shared contract
  package is genuinely needed beyond generated JSON Schema.
- The web application must be released on its own cadence or origin in production; that reopens
  deployment, not the dependency direction.
- Any proposal to convert the engine into a distribution or a service is a new ADR. This record is
  not edited to accommodate it.
