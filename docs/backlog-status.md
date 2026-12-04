# Backlog status — I0 and S1

Plan: [tasks/plan.md](../tasks/plan.md) · Task list: [tasks/todo.md](../tasks/todo.md) · Decisions:
[docs/decisions/index.md](decisions/index.md) · Last evidence: **I0 complete** — CP5 approved 2026-12-04 at `6a0f273`; Phase H authorised, not started.

This file is the single accounting source for milestone **I0** (tasks A–G, reported under backlog IDs
I0-01…03, L0-01 and S1-01) and the following **S1 completion** (tasks H1–H5, backlog S1-02…05). It
records status, the commit that carries the evidence, and the command that produced it. A task is
`done` only after its acceptance passes in the integration worktree (`milestone-I0`), not merely when a
worker reports success.

Actual hours are wall-clock agent time between dispatch and the worker's commit, not
human-equivalent effort; the plan's estimates in
[§12](../tasks/plan.md) are the human baseline and are kept unchanged for comparison.

## I0 tasks (A–G)

| Task | Status | Commit | Evidence | Hours (plan / actual) |
|---|---|---|---|---|
| A1 | done | `052da4c` (merge `d03d98e`) | 6 ADRs + decision log under `docs/decisions/`; link, section and D-01…D-10 coverage checks pass; `git diff --name-only -- docs ':!docs/decisions'` empty | 2 / 0.2 |
| A2 | done | `4f25be9` (merge `a48a1cc`) | 21 files: `backend/pyproject.toml` + `uv.lock` with every plan §4.4 pin exact, package skeleton, network guard + `temp_db_path`, honest README. Verified after merge: `uv sync --frozen`, import, **5 passed**, ruff check/format clean (14 files), mypy strict clean (12 files), `git status` clean | 3 / 0.2 |
| A3 | done | `26c5e11` (merge `974aa26`) | 11 files under `frontend/`: Vite 7.3.8 + React 19.3.1 + TS 5.9.3, flat ESLint, Vitest/jsdom, `/api` proxy. Verified after merge: `npm ci`, typecheck, lint clean, **1 test passed**, build 223.39 kB JS / 69.70 kB gzip | 3 / 0.4 |
| A4 | done | `373511f` (merge `d2834ea`); action bump `2c6d95d` (merge `4cfc640`) | `.github/workflows/ci.yml`: backend (uv, ruff, mypy, pytest + JUnit artefact) and frontend (npm ci, typecheck, lint, vitest, build + dist artefact) jobs, `contents: read`, no `secrets.*`. GitHub run [47378680486](https://github.com/abaza121/roleward/actions/runs/47378680486) green on `a6c6139`. Actions bumped to Node 24 majors (`setup-uv@v7`, `upload-artifact@v7`) after the run's Node 20 deprecation warnings; `runs.using: node24` confirmed from each tag's `action.yml` | 3 / 0.3 |
| B1 | done | `70f0be4` (merge `59978dc`) | Strict base, both D-04 ID grammars, `Scope`, seven closed enums (12 error codes incl. `NOT_FOUND`/`IDEMPOTENCY_CONFLICT`), envelope, manifest of 13 exported schemas, `export-schemas --check`. Re-verified after merge: 72 contract tests, 77 total, second export `written: []`, `--check` clean, ruff/mypy clean; drift probe fails then reverts | 4 / 0.3 |
| B2 | done | `473a74b` (merge `c74267d`) | `knowledge.py` (Skill/Concept/Technology, shared entity, typed IDD §3.3 relation over persisted IDs, pure graph validator) and `sources.py` (snapshot state, span excerpt/offset validation). 7 new schemas, 65 new tests. Four relation rows (`CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS`, `CONTRADICTS`) reject with `INVALID_DOCUMENT` because D-04 has no `claim:` prefix — see F-03 | 3 / 0.4 |
| B3 | done | `b41dd93` (merge `bb5c702`) | Journey/constraints, profile/corrections, requirements with validated spans, gap classification, planning with a pure `validate_schedule()`, evidence policy state + transition table. 18 schemas, 79 tests. T12 returns explicit infeasibility (225 min in a 60-min week) rather than rejecting | 4 / 0.4 |
| B4 | done | `0a8fa38` (merge `6cb1a7c`) | `engine/ports/model_gateway.py`, scripted adapter, static capabilities, versioned `contract-probe` prompt + 10 synthetic responses. Exact four-part fixture key, one bounded repair, unknown usage never zero, redaction proven against pydantic's own echo. 24 tests; no transport module loads | 4 / 0.2 |
| B5 | done | `7aca99b` (merge `f6f2ac6`) | `engine/runtime/facade.py` (`execute(operation, scope, payload, options)`), registry with `describe_contracts`, `errors.py` with the six D-06 families, AST boundary scan. Interim error types consolidated into `errors.py` with port re-exports. 26 focused tests | 2 / 0.3 |
| C1 | done | `ce147a1` (merge `caa23a6`) | Engine factory + pragmas + connection scope, Core metadata for the §6.2 tables with named constraints and four indexes, `0001_init` batch revision, SHA-256 revision manifest, `check-migrations`, 13 migration tests, backend CI steps. After merge: upgrade/check/downgrade/upgrade all exit 0 | 5 / 0.4 |
| C2 | done | `64d8fea` (merge `6754d62`) | `RecordStore` protocol + record-type registry + canonical JSON encoder with SHA-256 payload hash + three interim D-06 failures; adapter implements SQL-scoped read/list, optimistic `put` with `superseded_by`, hash verification and the journeys read model behind the single `BEGIN IMMEDIATE` helper. 21 tests. Foreign and unknown IDs produce identical `NOT_FOUND` payloads; tampering fails as `INVALID_DOCUMENT` on `content_hash` | 4 / 0.4 |
| C3 | done | `89da9bd` (merge `ea0d7df`) | Journal append inside the caller's transaction, SQL-scoped ordered reads, pure projection rebuild. T21 proven: same-prefix replay hashes identical (`9237f61a…`), watermark-2 rebuild equals the truncated prefix, no clock or randomness in the module, duplicate `event_id` refused | 3 / 0.3 |
| C4 | done | `4a345e1` (merge `6ac81c0`) | `SqliteCommitter.commit` (one `BEGIN IMMEDIATE`, canonical request hash, verified receipt replay, `IDEMPOTENCY_CONFLICT` and `STALE_VERSION` with nothing written), gateway transaction guard, `roleward.dev verify` (migration head, stale-version probe, double replay). 28 focused tests, concurrency repeated 20× clean, `verify` exits 0 twice without adding rows | 4 / 0.5 |
| C5 | done | `9e7a1e9` + `2ae4e43` (merge `e8d876b`; assertion fix `bb2c2b4`, merge `3adf277`) | Two-actor isolation across records/journeys/journal/runs/idempotency keys, byte-identical foreign-vs-unknown payloads, trace redaction. Fixed **F-07**: a foreign `run_id` now becomes an identical `NOT_FOUND` instead of leaking `IntegrityError`. 16 isolation + 45 redaction tests. Post-merge the suite found 3 stale `INTERNAL` assertions from a parallel branch; corrected and re-verified at 590 passed | 2 / 0.6 |
| D1 | done | `fcebc53` (merge `ba21794`) | `evaluations/manifests/scenario.v1.json`, read-only loader (`dev/fixtures.py`), `check-fixtures`. Path escapes, backslashes, absolute paths, unlisted files and any `annotations/` entry are rejected; hashes byte-exact. 44 tests + 1 Windows-only symlink skip | 3 / 0.3 |
| D2 | done | `2cb6f04` + `e8ab6df` (merge `0054595`) | Frozen `backend-01`: job, candidate, 8-week constraints, one-mapping correction, three idempotency answers, one permitted passage with a limited pack, 9-file manifest, 5 annotation files. `.gitattributes` (`*.json text eol=lf`, `evaluations/** -text`) proven by `git check-attr text: unset`. 8 span/isolation tests | 5 / 0.5 |
| D3 | done | `6a68742` + `6dbb578` (merge `8613efe`) | `splits.v1.json`: 24 unique pairings, exactly 6 dev / 6 heldout / 12 exploratory, `locked_at` set, canonical assignment hash pinned in-file and as a literal in the test. Minimal held-out `gameplay-01` proves multi-scenario loading. Reviewer protocol written. Label isolation proven by AST scan plus an audit-hook recorder with a positive control. 26 tests | 4 / 0.5 |
| E1 | done | `a25face` + `d0130c2` (merge `98c3784`) | `contracts/notebook.py` (notebook, pack `ready|limited|blocked`, coverage facets on B1's states, citation with claim span, source evaluation, research run, note), pure `validate_pack_citations`. F-04 closed: `locator`/`version` on snapshots, `source_refs` on shared entities and relations. 32 tests, 10 schemas | 4 / 0.4 |
| E2 | done | `8f4ea50` (merge `4a5591e`) | `dev/packs.py` (canonical pack hash over C2's encoder), `hash-pack` command, typed `citations.json` slot in the loader, conflicting second passage inside the note, pack v1 with the conflict in coverage facets. 6 determinism tests: two processes, two entry orders, one flipped byte, offset round-trip, limited-pack facet | 4 / 0.5 |
| E3 | done | `f5afa1a` (merge `52f7a7f`) | `engine/library/citations.py`: pure structural checks (pack id/version, selected-snapshot membership, span existence, offset/excerpt slice, claim span) returning `validated/unsupported/unavailable`, with `NotImplementedError` for semantic support (L3-02). 17 tests read the frozen fixture through the loader | 1 / 0.2 |
| F1 | done | `54582c9` + `ffd26ae` (merge `889e0d8`) | `create_app(settings)` factory, typed fail-fast settings with `SecretStr`, request-ID + redacted access log + security headers/CSP middleware, failure envelope and exhaustive `CODE_TO_STATUS` (13 codes incl. the added `INTERNAL`), `/healthz`, `/api/v1/meta`. 64 API tests; health answers with no DB; live mode fails safely without echoing values | 4 / 0.5 |
| F2 | done | `b0dd4fb` (merge `ca9994e`) | Env-gated dev fixture routes returning IDs/hashes only and the identical `NOT_FOUND` outside dev, deterministic `export-openapi` with `--check`, committed `openapi.json` (no secret-bearing schema, 404/422 reference the failure envelope), generated `generated.d.ts` and a typed `client.ts` with `ApiError`. 24 backend + 9 frontend tests | 3 / 0.5 |
| G1 | done | `93f7e0c`, `240f443`, `210e1a5`, `65e0f20` (merge `f74fa96`) | QueryClient + route error boundary, `/` and `/contracts` with a not-found route, landmarks and skip link, mode/env badges from `/meta`, fixture preview page. 21 unit + 7 Playwright tests; axe 0 violations of any impact on both routes; CI gains the Playwright suite and the OpenAPI drift gate. Recovered after the first worker crashed mid-task | 3 / 0.8 |
| G2 | done | `8a250b9` (merge `3eca797`) | `MarkdownView` (react-markdown + remark-gfm + rehype-sanitize, no raw HTML, URL allowlist), `CitationAnchor` (accessible name from title + locator, explicit unavailable state), `MermaidFence` (inert text + notice), fixture answer on `/contracts` with one resolved and one unknown citation. 34 new tests (55 total), 7 e2e with axe 0 | 3 / 0.5 |

## S1 completion (H, only after CP5)

| Task | Status | Commit | Evidence | Hours (plan / actual) |
|---|---|---|---|---|
| H1 | not started | — | Gated on the CP5 go/no-go | 10 / — |
| H2 | not started | — | Gated on the CP5 go/no-go | 12 / — |
| H3 | not started | — | Gated on the CP5 go/no-go | 12 / — |
| H4 | not started | — | Gated on the CP5 go/no-go; owns ADR-007 | 10 / — |
| H5 | not started | — | Gated on the CP5 go/no-go | 8 / — |

## Checkpoints

| Checkpoint | After | Gate evidence | Human review | Status |
|---|---|---|---|---|
| CP1 — Toolchain | A | CI green on an empty-but-valid repo; pins reproducible; ADRs approved | Yes: confirm pins and layout | **passed 2026-12-04** — owner approved; six ADRs set to `accepted`; pins exact and reproducible; runs [47378680486](https://github.com/abaza121/roleward/actions/runs/47378680486) and [47381331011](https://github.com/abaza121/roleward/actions/runs/47381331011) green, the second with no Node 20 deprecation warnings |
| CP2 — Contracts | B | Strict contracts, schema drift test, scripted gateway, boundary test | Yes: spot-check record shapes | **passed 2026-12-04** (internal) — 327 tests, ruff/format/mypy clean, `export-schemas --check` clean, boundary scan green |
| CP3 — Persistence | C + E | T01/T21/T22/T29, migrations, deterministic manifests | Yes: inspect DDL and one commit trace | **passed 2026-12-04** (internal) — 53 invariant tests, `alembic upgrade/check/downgrade/upgrade` clean, revision checksum gate bites, pack hash deterministic |
| CP4 — Fixtures | D | Frozen hashes, 24-pairing split, label isolation | Yes: technical review of backend-01 labels | **passed 2026-12-04** (internal) — 2 scenarios hash-clean, 24 pairings locked at hash `4257226c…`, label isolation proven; the backend-01 label spot-check stays available for the owner at CP5 |
| CP5 — I0 exit | F + G | All 14 I0 criteria in [plan §3](../tasks/plan.md) | **Required go/no-go** | **passed 2026-12-04** — owner approved after the clean-clone run and the criterion-9 closure (test + CI gate). Phase H is authorised |
| CP6 — Phase 1 exit | H | US-01/04/17 partial; secure journey shell; two-user denial | Yes: manual security walkthrough | not started |

## Evidence log

| Date | Event | Commit | Command / artefact |
|---|---|---|---|
| 2026-12-04 | Coordinator preflight: Orca runtime ready, branch `milestone-I0`, both lane worktrees clean and idle | `30df904` | `orca status --json`, `git status --porcelain`, `git -C … status --porcelain` |
| 2026-12-04 | `.gitignore` extended with `.orca/`, `playwright-report/`, `test-results/`, `*.egg-info/`, `build/`; plan, task list and orchestrator prompt committed | `30df904` | `git add` of the four explicit paths, no `git add -A` |
| 2026-12-04 | A1 merged; ADR and decision-log acceptance re-verified in the integration worktree | `d03d98e` | link extractor `broken links: []`; 6 ADRs with no missing section; index covers D-01…D-10; no `docs/` spec changed |
| 2026-12-04 | Owner added `.agents/skills/backend-testing`, `.agents/skills/frontend-testing`, `.pi/mcp.json` and the AGENTS.md testing-skill pointer; kept as author-supplied tooling | `28f56f4` | Owner confirmation; files reviewed and committed with the A1 status update instead of being discarded |
| 2026-12-04 | A2 and A3 merged; both task verifications re-run in the integration worktree | `a48a1cc`, `974aa26` | `cd backend && uv sync --frozen && uv run pytest -q` (5 passed), `ruff check`/`format --check`, `mypy roleward`; `cd frontend && npm ci && npm run typecheck && npm run lint && npm run test -- --run && npm run build` |
| 2026-12-04 | A4 merged; every workflow step re-run locally in the integration worktree | `d2834ea` | YAML parse (jobs `backend`, `frontend`), `grep -n 'secrets\.'` empty, backend steps green with 5 passed, frontend steps green with 1 test passed, induced failing test exited non-zero and was removed |
| 2026-12-04 | Owner pushed `milestone-I0`; GitHub Actions run green | `a6c6139` | [run 47378680486](https://github.com/abaza121/roleward/actions/runs/47378680486): `conclusion: success`, both jobs success, every step success |
| 2026-12-04 | Action deprecation fix merged; both flagged actions now declare `runs.using: node24` | `4cfc640` | `gh api …/contents/action.yml?ref=v7` for `astral-sh/setup-uv` and `actions/upload-artifact`; YAML parse shows `setup-uv@v7` and `upload-artifact@v7`; post-bump GitHub run pending a human push |
| 2026-12-04 | Second CI run green with no action deprecation warnings | `c3b1397` | [run 47381331011](https://github.com/abaza121/roleward/actions/runs/47381331011): conclusion success |
| 2026-12-04 | Owner approved CP1; the six ADRs moved from `proposed` to `accepted` | `c3b1397` | owner confirmation recorded here; `docs/decisions/ADR-001…006` status lines and `index.md` updated |
| 2026-12-04 | Contract foundation merged; schema export and drift gate re-verified in the integration worktree | `59978dc` | `uv run pytest tests/contract -q` (72 passed), `uv run pytest -q` (77 passed), export twice (`written: []` on the second), `export-schemas --check` clean, ruff and mypy clean |
| 2026-12-04 | Knowledge/source contracts and the scripted gateway merged; both acceptance sets re-run in the integration worktree | `c74267d`, `6cb1a7c` | `pytest tests/contract` (137 passed), `pytest tests/adapters` (24 passed), `pytest -q` (166 passed), export `--check` clean, ruff and mypy clean |
| 2026-12-04 | B3 contracts and C1 persistence merged; full suite, schema export and the Alembic round-trip re-run in the integration worktree | `bb5c702`, `caa23a6` | `pytest -q` (258 passed), export `--check` clean, `alembic upgrade/check/downgrade/upgrade` all exit 0, `check-migrations` clean, ruff and mypy clean |
| 2026-12-04 | Schema-pattern fix and the record store merged; suite, export and type gates re-run | `ac7e85d`, `6754d62` | `pytest -q` (292 passed), export `--check` clean, ruff + mypy clean, pyright `0 errors, 0 warnings` |
| 2026-12-04 | Facade, journal and the CP2 gate | `f6f2ac6`, `ea0d7df` | `pytest -q` (327 passed), `pytest tests/architecture` (2 passed), `ruff check` + `format --check` clean (60 files), `mypy roleward` clean (39 files), `export-schemas --check` clean |
| 2026-12-04 | Fixture loader and notebook contracts merged; suite, export and fixture checks re-run | `ba21794`, `98c3784` | `pytest -q` (403 passed, 1 platform skip), `export-schemas --check` clean, `check-fixtures` clean (0 scenarios), ruff/format/mypy clean |
| 2026-12-04 | Frozen backend-01 scenario merged; fixture and suite checks re-run | `0054595` | `check-fixtures` → `{"scenarios": 1, "problems": [], "status": "clean"}`, `pytest tests/invariants/test_backend_fixture.py` (8 passed), `pytest -q` (411 passed, 1 platform skip), `git check-attr text` reports `unset` |
| 2026-12-04 | Idempotent commit path merged; invariants, suite and `verify` re-run | `6ac81c0` | `pytest tests/invariants` (89 passed), `pytest -q` (439 passed, 1 platform skip), `roleward.dev verify` twice: clean, `migrated` true then false, identical receipts |
| 2026-12-04 | FastAPI shell merged; API suite, export and type gates re-run | `889e0d8` | `pytest tests/api` (64 passed), `pytest -q` (503 passed, 1 platform skip), `export-schemas --check` clean, ruff/format/mypy clean |
| 2026-12-04 | Split registry and reviewer protocol merged | `8613efe` | `check-fixtures` → 2 scenarios clean, `pytest tests/invariants/test_splits.py tests/invariants/test_label_isolation.py` (26 passed), `pytest -q` (529 passed, 1 platform skip) |
| 2026-12-04 | Isolation and redaction merged; post-merge suite caught a stale assertion from a parallel branch, fixed forward | `e8d876b`, `3adf277` | `pytest -q` (590 passed, 1 platform skip), ruff/mypy clean. The three failures were `ErrorCode.INTERNAL` assumptions predating F1's addition; corrected in `test_redaction.py` only |
| 2026-12-04 | Strict pyright cleared on the API layer and its tests | `c7e1585` | `pyright --project pyrightconfig.json` 230 → 0 errors; `pytest -q` (590 passed, 1 skip); ruff/mypy clean; `pyrightconfig.json` unmodified |
| 2026-12-04 | Deterministic pack manifests merged; fixtures, suite and type gates re-run | `4a5591e` | `check-fixtures` → 2 scenarios clean, `hash-pack` → `79fe8546…` clean, `pytest tests/invariants/test_manifest_determinism.py` (6 passed), `pytest -q` (596 passed, 1 skip), ruff/mypy clean, pyright 0 errors |
| 2026-12-04 | Structural citation validation merged | `52f7a7f` | `pytest -q` (613 passed, 1 skip), `check-fixtures` 2 scenarios clean, ruff/mypy clean |
| 2026-12-04 | Dev fixture routes and typed client merged; a `dev/cli.py` import conflict was resolved (both subcommands kept) | `ca9994e` | `pytest -q` (637 passed, 1 skip), `export-openapi --check` clean, `hash-pack` clean, `npm run gen:api` idempotent, typecheck/lint, 10 frontend tests |
| 2026-12-04 | App shell and axe gate merged after a worker crash and spec-driven recovery | `f74fa96` | `npm ci`, typecheck, lint, 21 unit tests, build 359.28 kB (113.73 kB gzip), `playwright test` 7 passed incl. axe 0 violations on both routes, backend 637 passed |
| 2026-12-04 | Safe Markdown and citation rendering merged; all A–G tasks are now merged | `3eca797` | typecheck, lint, 55 unit tests, build 539.72 kB (169.31 kB gzip) with a chunk-size advisory, `playwright test` 7 passed, backend 637 passed, `export-schemas`/`export-openapi`/`check-fixtures` all clean |
| 2026-12-04 | I0 exit criteria run from a clean clone of `milestone-I0` at `9ce1525` | `9ce1525` | 637 backend tests (1 platform skip), 55 frontend unit, 7 Playwright, migrations round-trip, schema/OpenAPI/fixture drift gates, bundle and OpenAPI secret scans — full table in **I0 exit criteria** |
| 2026-12-04 | Secret handling consolidated and the bundle gated in CI, closing the two gaps found at the exit gate | `18de102` | `pytest tests/security` (8 passed), `pytest -q` (645 passed, 1 skip), CI step proven clean on the real build and non-zero with a planted key, ruff/mypy clean, backend CI job byte-identical |
| 2026-12-04 | **CP5 approved by the owner**; I0 closed | `6a0f273` | GO. Handover to a fresh orchestrator documented in `tasks/handoff-prompt.md`; Phase H (H1–H5) authorised, CP6 still required before phase-1 exit |

## I0 exit criteria

Run from a clean clone of `milestone-I0` at `9ce1525`, with no credentials and no provider or search
call. Package installs (`uv sync --frozen`, `npm ci`) were the only network use.

| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | `uv sync --frozen && uv run pytest` green | clean clone: 637 passed, 1 platform skip (Windows cannot create a symlink) | pass |
| 2 | ruff, ruff format, mypy clean | `All checks passed!`, 93 files formatted, mypy clean on 54 files | pass |
| 3 | `npm ci`, typecheck, lint, test, build green | 6 files / 55 tests; build 539.72 kB (169.31 kB gzip) with a chunk-size advisory (F-10) | pass |
| 4 | Playwright smoke against the built app | 7 passed, including axe 0 violations on both routes | pass |
| 5 | Empty DB to head, `alembic check` clean, edited migration fails the checksum | upgrade/check/downgrade/upgrade all clean; editing `0001_init.py` made `check-migrations` exit 1 with the revision named | pass |
| 6 | T01, T21, T22, T29 | 53 invariant tests covering idempotency, replay, two-actor isolation and concurrency | pass |
| 7 | Schema export deterministic, error mapping exhaustive, drift test bites | export twice → no diff; 41 contract/API tests; probe in the drift test fails on a changed enum | pass |
| 8 | Model proposals reject unknown fields, one repair, usage unknown | 24 adapter tests including the malformed-then-valid repair and `unknown=True, cost=None` | pass |
| 9 | No secret reaches logs, errors, OpenAPI or the bundle | `tests/security/test_secret_handling.py` (8 cross-surface tests: every documented route in both feature-flag states, log fields including the defect traceback, settings renderings, the committed OpenAPI export, the local build) plus a **CI step that scans `dist/` after the build** with F-01's credential pattern. Guard proved by a probe that echoed the key and failed, and by a planted key in a copied `dist` failing the CI script | pass |
| 10 | Engine cannot import FastAPI, Starlette, SQLite, HTTP clients, providers or adapters/API | 2 boundary tests; the AST scan fails on an empty scan too | pass |
| 11 | Fixtures hash-frozen, 24 pairings locked, labels unreachable | 84 fixture/split/label tests; registry hash pinned twice; AST + audit-hook isolation | pass |
| 12 | `/healthz`, `/api/v1/meta`, `/api/v1/dev/fixtures` work; OpenAPI snapshot committed; TS client compiles | 30 API tests, `export-openapi --check` clean, `npm run gen:api` idempotent, `tsc --noEmit` clean | pass |
| 13 | UI renders GFM and citations and neutralises raw HTML | 34-case Markdown matrix plus the Playwright accessibility/smoke run | pass |
| 14 | ADRs recorded, backlog updated, effort logged | ADR-001…006 accepted, index complete, 24 task rows done with commits and actual hours | pass |

Two recorded limitations, neither blocking: F-10 (the Markdown stack lifts the main chunk over Rollup's
500 kB advisory) and F-09 (`tests/e2e` is transpiled but not typechecked because `tsconfig.json` includes
only `src`).

## Findings that affect later tasks

| ID | Finding | Consequence |
|---|---|---|
| F-01 | The plan's bundle secret check `grep -rIl "VITE_\|ROLEWARD_\|sk-\|api_key\|Bearer " dist` cannot pass with React 19.3.1: `sk-` matches the SVG attribute `mask-type` in React DOM's production bundle. | **Resolved and enforced** by M3 (`2bc437e`, merge `18de102`): the credential-shaped pattern `sk_live_\|sk_test_\|sk-proj_\|sk-[A-Za-z0-9]{20,}` plus the literal `VITE_`, `ROLEWARD_`, `api_key` and `Bearer ` terms is now both the test constant and the CI step in the frontend job, which runs after `npm run build` and fails on a match. |
| F-02 | This Windows checkout uses `core.autocrlf`, so a fresh checkout materialises the committed JSON Schema as CRLF while `export-schemas` writes LF. `git status` then lists the schema files until `git add` refreshes the stat cache; `git diff --exit-code` is empty either way. | Treat `git diff --exit-code` (the plan's gate) as authoritative and refresh with `git add` after regenerating. A repository `.gitattributes` (`*.json text eol=lf`) would remove the noise; it is not in any I0 task's allowlist, so it stays a follow-up. |
| F-03 | D-04's instance grammar has no prefix for `CompetencyClaim` (IDD §3.2 defines the record), so `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS` and `CONTRADICTS` cannot validate. | B2 rejects them with `INVALID_DOCUMENT` naming the missing kind and invents nothing. Escalated to the owner: adding a prefix is a contract-version event that changes `ids.py`, the grammar and ADR-004; B3 must not resolve it. |
| F-04 | B2 matched its task card but left `SourceSnapshot.locator`/`version` and `Relation.source_refs` unmodelled; the specs name them (LKRES §3, Engine Spec §3.1) while the card did not require them. | **Resolved** by E1 (`d0130c2`, merge `98c3784`): `locator` and `version` are required on a snapshot, `source_refs` is optional on shared entities and relations, and the ten new schemas are committed. |
| F-05 | Pydantic drops `pattern` from the exported JSON Schema for the D-04 ID types because `ids.py` wraps `StringConstraints` behind a `BeforeValidator`; the Python validators enforce the grammar but the wire schema shows a bare `string`. | **Resolved** by M1 (`1ab4db1`, merge `ac7e85d`): `StringConstraints` now precedes the normaliser, every ID field in all 38 schemas carries its pattern (union fields export one per branch), and a regression test walks the committed schemas and pins the regex. |
| F-06 | Three standing pyright findings in files other tasks owned: `scripted.py:487` (unnecessary isinstance guard) and `test_sources.py:111` (raw string where `KnowledgeStatus` is expected). mypy strict and the CI gate were unaffected. | **Resolved** by M1 (`851d49f`, merge `ac7e85d`): the guard moved into a typed helper, the enum member replaced the raw string, and pyright now reports 0 errors. |
| F-07 | `SqliteCommitter.commit()` and `record_failed_run()` leaked `sqlalchemy.exc.IntegrityError` when a change set reused another owner's `run_id` — an existence oracle plus driver text at the client boundary, contradicting D-06 rule 3 and T22's operation-runs boundary. | **Resolved** by C5 (`9e7a1e9`, merge `e8d876b`) under a coordinator-approved allowlist extension: a scope-filtered lookup inside the same `BEGIN IMMEDIATE` maps an invisible row to the identical `NOT_FOUND`, keeps a same-scope duplicate a fixed-text `RuntimeError`, and reads the constraint text in one documented place. Residual: the global unique index still tells an actor that an identifier they already know is taken, never whose row it is or what it contains. |
| F-08 | Strict pyright reported 230 errors at the integration tip after F1: 5 in `api/errors.py` and 225 across `tests/api/*`. F1 met the CI gate (ruff/mypy) but not the repository's stated Python source of truth, and my own pyright runs had been failing on a transient Windows file-handle error, so it was not caught at merge time. | **Resolved** by M2 (`46db8c0`, merge `c7e1585`): Starlette types `TestClient` against an uninstalled httpx2, so each test module casts once through a documented `_typed_client` helper; the only suppressions are four single-line `reportCallIssue` ignores for pydantic-settings' missing `_env_file` stub; `errors.py` narrows `RequestValidationError.errors()` through a TypedDict that reads only `loc`, leaving the untrusted input unread. Revisit both stub gaps at the next dependency upgrade. |
| F-09 | `frontend/tsconfig.json` includes only `src` and `vite.config.ts`, so `npm run typecheck` does not check `frontend/tests/e2e/**`; the Playwright specs are transpiled but never typechecked. | Recorded, not fixed: adding `tests` to the include list is a one-line A3-owned config change and G2 must not touch it. Revisit before the S4 e2e growth or in the first post-I0 maintenance pass. |
| F-10 | The required Markdown stack pushes the main chunk to 539.72 kB, over Rollup's 500 kB advisory (baseline 359.28 kB). The build still exits 0 and CI does not gate on the advisory. | Recorded, not fixed: splitting the renderer into a lazy chunk or raising `build.chunkSizeWarningLimit` are both `vite.config.ts` changes (A3-owned) and neither is needed for I0. Measure and decide at the S4 rendering work, where highlighting and Mermaid would change the graph anyway. |

## Specification conflicts

Recorded from [plan §18](../tasks/plan.md) and [the decision log](decisions/index.md). No specification
file is edited to resolve a conflict.

| ID | Status | Note |
|---|---|---|
| X-01 | open — needs owner approval | Epic D `US-19`/`US-20` are authoritative for now; renumbering the deferred duplicates to US-21+ requires an approved PRD revision. |
| X-02 | applied and recorded here | Sequencing follows the backlog: `I5-02/E0` (live gateway) is phase 2 and `I5-02/E1` (A/B extension) follows it; the split is not re-litigated. |
| X-03 | applied | I0 defines evidence contracts, enums and a policy-version placeholder; enforcement is `I4-02`; fixtures carry an annotation-only smoke seed and `I1-03` seeds the reviewed skill set. |
| X-04 | applied | Web-foundation work is delivered in I0 and reported under `S1-01` so the backlog stays the accounting source. |
| X-05 | applied | Routes use the `/api/v1` prefix; the PRD table is labelled illustrative. |
