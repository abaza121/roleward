# ADR-003 — Toolchain and versions

- **Status:** accepted (CP1, 2026-12-04)
- **Decisions:** D-03 (Python runtime), D-07 (frontend majors), D-08 (fixture root)
- **Source:** [plan §4.4, §10.1 and §17.1](../../tasks/plan.md), [Technical Design §1 and §8](../roleward-technical-design.md)

## Context

The design pack deliberately pins nothing: Technical Design §1 lists a suggested stack "subject to a
compatibility/licence check at I0" and says "pin versions during implementation, not in this design
pack". A2 and A3 therefore have to choose concrete versions, and A4 has to reproduce them in CI
without network surprises. Exact pins are also a precondition for the offline claim: a floating
range can resolve to a version that no one tested, or fail to install on the chosen interpreter.

The local toolchain was verified before this plan was approved (plan §4.4): Python 3.14.3 with
`uuid.uuid7` available and `pydantic-core` shipping cp314 wheels; SQLite 3.50.4 with FTS5 compiled
in; Node 24.14.1; npm 11.19.0; uv 0.10.9. Those are the versions the pins were checked against.

Three confirmed decisions govern this record:

- **D-03** — Python 3.14.3, with 3.13.5 as fallback if a core dependency fails in A2. `uuid.uuid7` is
  available for instance IDs, which keeps the hybrid scheme in ADR-004 dependency-free.
- **D-07** — React 19.3, Vite 7.3, TypeScript 5.9.
- **D-08** — `evaluations/` is the fixture root for scenarios and annotations; `backend/tests/fixtures/`
  holds only unit-level JSON.

## Decision

### Runtime and package pins

Python 3.14.3 is the runtime for the backend. The interpreter version is written to
`.python-version` and enforced by `requires-python` in `backend/pyproject.toml`. If any core
dependency fails on 3.14 during A2, fall back to 3.13.5 **before** writing code; a fallback is not a
separate decision, but the resolved interpreter must be recorded in the lockfile and README.

| Package | Pin | Constraint that fixes it |
|---|---|---|
| fastapi | 0.165.1 | requires starlette ≥1.6 |
| starlette | 1.10.0 | transitive; not pinned separately in `pyproject.toml` |
| uvicorn[standard] | 0.55.0 | development server |
| pydantic | 2.14.4 | strict contracts and JSON Schema export |
| pydantic-settings | 2.16.4 | environment configuration |
| httpx | 0.28.1 | Starlette 1.10 declares `httpx<0.29` for `TestClient`; 0.29 installed globally must not leak into the venv |
| pytest | 9.2.0 | test runner |
| sqlalchemy | 2.1.9 | Core SQL and schema metadata for Alembic; no ORM identity map at I0 (ADR-002) |
| alembic | 1.20.1 | versioned migrations and `alembic check` |
| argon2-cffi | 25.1.0 | H1 local credentials: Argon2id through `argon2.PasswordHasher` with explicit RFC 9106 parameters |
| ruff | 0.17.6 | lint and format |
| mypy | 2.4.1 | static types |

SQLAlchemy uses the synchronous `Engine`/`Connection` API: no async driver and no `greenlet` at I0.
Alembic runs with `render_as_batch=True` and an explicit constraint naming convention because SQLite
batch migrations rebuild tables.

Node 24 with npm 11 is the frontend toolchain.

| Package | Pin |
|---|---|
| react / react-dom | 19.3.1 |
| react-router | 7.18.7 (the v7 package, not the `react-router-dom` shim) |
| @tanstack/react-query | 5.108.4 |
| react-markdown | 10.1.0 |
| remark-gfm | 4.0.1 |
| rehype-sanitize | 6.0.0 |
| vite | 7.3.8 |
| @vitejs/plugin-react | 5.2.0 (supports Vite 4–8; Vite 8 requires plugin 6) |
| typescript | 5.9.3 |
| eslint | 10.16.0 |
| vitest | 5.1.2 |
| @testing-library/react | 16.3.3 |
| @playwright/test | 1.65.2 |
| openapi-typescript | 7.13.0 |

A2 and A3 write the lockfiles (`backend/uv.lock`, `frontend/package-lock.json`), and A3 records the
exact resolved versions and the commands used. **The lockfiles are the source of truth**; this table
records what was verified and why, and a resolved version that differs for a forced reason must be
called out in the task report rather than silently accepted.

### Deliberately absent at I0

No async SQLAlchemy driver or `greenlet`, no Mermaid, no syntax highlighter, no PDF/HTML parsers and
no search or extraction SDK at I0. `python-multipart` is added only when uploads land (S2). Mermaid
rendering arrives in S4-01, highlighting in S4, ingestion parsers in I1. H1 added
`argon2-cffi==25.1.0` as the only authentication dependency: it provides Argon2id password hashing;
no auth framework, JWT library or external identity provider is present. Adding any other dependency
is a new decision recorded here, not a silent install.

### Fixture root (D-08)

`evaluations/` holds the frozen synthetic corpus:

```text
evaluations/
  README.md
  manifests/{scenario.v1.json,splits.v1.json}
  scenarios/<scenario-id>/{job.txt,candidate.txt,constraints.json,review-corrections.json,
                           answers/*.txt,sources/*.md,pack.json,manifest.json}
  annotations/<scenario-id>/{requirements,gaps,rubric,expected-evidence}.json
  adversarial/
```

`backend/tests/fixtures/` is reserved for unit-level JSON that a single test owns. Evaluation
fixtures are reviewed, hash-frozen, split-locked and kept out of the runtime path: a test scans
`roleward/**` for `annotations/` and the fixture loader rejects any path under `annotations/`, so gold
labels are unreachable from product code (plan §10.1). Reusing the backend test directory for the
reviewed corpus would put labels and runtime fixtures on the same path and defeat that isolation.

### Tooling defaults

ruff 0.17.6 is both linter and formatter with one pinned configuration in `backend/pyproject.toml`;
mypy 2.4.1 runs against `backend/` from that same configuration for CI, while `pyrightconfig.json`
(`strict`, `backend/` only) remains the editor source of truth. pytest is configured with the network
guard and real-file database fixtures from A2. ESLint 10 and Vitest 5 are the single frontend lint/test
configuration; Playwright 1.65 runs the e2e smoke, including the axe baseline.

## Alternatives considered

- **Pin Python 3.13.5 now and defer 3.14.** Rejected as the default: 3.14.3 was verified locally with
  cp314 wheels and `uuid.uuid7`, which removes an ID dependency for ADR-004. 3.13.5 stays the
  approved fallback and is taken immediately if a core dependency fails in A2.
- **Adopt the newest majors, Vite 8 (the rolldown line) and TypeScript 7.0.2.** Rejected at I0:
  Vite 8 changes the bundler line and requires plugin-react 6; TypeScript 7 changes tooling. D-07
  chose the conservative majors and scheduled re-evaluation after CP5.
- **Floating version ranges or a "latest" install.** Rejected: `uv sync --frozen` and `npm ci` are
  acceptance criteria, and offline CI cannot tolerate resolution drift.
- **Keep the reviewed fixture corpus under `backend/tests/fixtures/`.** Rejected by D-08: reviewed
  scenarios, annotations and adversarial inputs are evaluation assets with a lock and a review
  protocol, not unit fixtures. `backend/tests/fixtures/` stays small and test-owned.
- **Install Mermaid, a highlighter, an auth library and ingestion parsers up front.** Rejected: each
  belongs to a later milestone and each widens the offline, security and licence surface of the
  foundation. Plan §4.4 records the deliberate omissions.

## Consequences

- A2, A3 and A4 all install from lockfiles, so a CI failure points at code rather than at a
  resolution change.
- The `httpx` pin is a trap for future contributors: the globally installed 0.29 must not leak into
  the venv, and `TestClient` breaks if it does.
- A prompt, schema or UI change that needs a new package is a deliberate decision with a version
  record, not an incidental install.
- The fixture root separation gives the label-isolation test a real boundary to enforce, and keeps
  annotation review independent of runtime code.
- Vite 8 and TypeScript 7 remain deferred debt with a named review point after CP5 rather than an
  open-ended "upgrade later".
- The fallback to 3.13.5, if taken, costs a lockfile regeneration and re-verification of
  `uuid.uuid7` availability; that also affects ADR-004's ID implementation.

## Status

`accepted` at CP1 on 2026-12-04 — the human review of layout, pinned versions and the green CI run. See [backlog status](../backlog-status.md).

Originally recorded from the confirmed decisions in plan §17.1 and the verified package set in
plan §4.4. The CP1 review approved it together with the resolved lockfiles; A2/A3 must report any forced deviation.

## Revisit trigger

- A core dependency fails on 3.14.3 during A2: take the 3.13.5 fallback, regenerate the lockfile and
  record the outcome; if `uuid.uuid7` is then unavailable, ADR-004 is reopened.
- CP5 passes: re-evaluate Vite 8 (with plugin-react 6) and TypeScript 7 as a separate decision.
- A milestone needs a dependency deliberately excluded here (Mermaid in S4-01, a highlighter in S4,
  parsers in I1, `python-multipart` in S2); it is added with its version and rationale. H1's
  `argon2-cffi==25.1.0` was added that way and is recorded in the runtime table above.
- The supported Python or Node baseline changes, or a security advisory forces a pin bump; the bump
  is recorded with the reason and the lockfile diff.
- A resolved version differs from the table for any other reason; that is a deviation to review, not
  a silent update.
