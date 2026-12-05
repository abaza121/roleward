# I0 Task List — Foundation and Contracts

Plan: [`tasks/plan.md`](plan.md) · Source: `KICKOFF.md`, `docs/` v0.3 · Status: **plan complete —
all decisions D-01…D-10 confirmed** (hybrid IDs; typed error model with `NOT_FOUND` and
`IDEMPOTENCY_CONFLICT`). No code is written and nothing is installed until you give the go-ahead to
start A1.

Scope: A–G = milestone **I0** (80 h). H = completion of delivery phase **S1** (52 h), executed only
after the CP5 go/no-go. Verification commands apply from the repository root.

> Tooling already in place (2026-12-04, before A1/A2): `pyrightconfig.json` (strict, `backend/` include,
> `reference/` ignored), `.pi-lsp.json` (repo-scoped LSP auto-start; requires project trust),
> `.gitignore` (minimal), and the local pi code-intelligence package (`postinstall` patch hook). A2 must
> extend these rather than replace them, and keep `venvPath` in sync with the real environment
> (`backend/.venv` under the planned layout). Still absent by choice: `tsconfig.json` (A3), ruff and
> ESLint/Prettier (A2/A3), and the ast-grep `sgconfig.yml` rule library.

## Phase A — Decisions and repository foundation

- [x] **A1 · Record ADRs and decision log** · 2 h · actual 0.2 h · deps: go-ahead
  ADR-001…006, index. No spec file modified; `docs/backlog-status.md` is written by the coordinator,
  not the worker. Merged `d03d98e`.
  verify: review; ADR fields present. Passed: link check empty, 6 ADRs with all sections, index
  covers D-01…D-10, `docs/` diff outside `docs/decisions/` empty.

- [x] **A2 · Backend skeleton, packaging, local env** · 3 h · actual 0.2 h · deps: A1
  `.gitignore`, `.editorconfig`, `.env.example`, `.python-version`, `backend/pyproject.toml`,
  `uv.lock` (incl. SQLAlchemy 2.1.9 + Alembic 1.20.1), package skeleton, pytest fixtures with network
  guard, README setup, remove empty `src/`. Empty `src/` did not exist, so nothing was removed.
  Merged `a48a1cc` (worker `4f25be9`).
  verify: `uv sync --frozen && uv run pytest`; `git status` clean. Passed in the integration worktree:
  5 passed, ruff check/format clean (14 files), mypy strict clean (12 files).

- [x] **A3 · Frontend scaffold and build** · 3 h · actual 0.4 h · deps: A1
  Vite 7 + React 19 + TS 5.9, ESLint, Vitest/jsdom, `/api` proxy, placeholder app, scripts.
  Merged `974aa26` (worker `26c5e11`).
  verify: `npm ci && npm run typecheck && npm run lint && npm run test -- --run && npm run build`.
  Passed in the integration worktree: typecheck and lint clean, 1 test passed, build 223.39 kB JS.
  The plan's literal bundle grep for `sk-` false-positives on React DOM's `mask-type`; the
  credential-shaped pattern is clean (recorded in `docs/backlog-status.md`).

- [x] **A4 · CI pipeline** · 3 h · actual 0.2 h · deps: A2, A3
  One workflow, backend + frontend jobs, caches, artefacts, no secrets, no live markers.
  Merged `d2834ea` (worker `373511f`). Alembic (C1), Playwright (G1) and `gen:api`/openapi (F2)
  steps are deliberately absent until their owning task adds them.
  verify: workflow green; induced failure fails the job; runtime < ~8 min. Locally: YAML parses,
  `grep secrets\.` empty, every backend and frontend step green, induced failing test exits non-zero,
  probe removed, tree clean. GitHub Actions run needs a human push — not claimed.

### Checkpoint CP1 — Toolchain
- [x] Passed 2026-12-04 (owner approved): CI green on `a6c6139`/`c3b1397`, pins reproducible,
  six ADRs accepted.

## Phase B — Contracts, scripted gateway, harness (I0-01)

- [x] **B1 · Contract primitives, schema manifest, drift test** · 4 h · actual 0.3 h · deps: A2
  `StrictModel`, ID/scope/enums/envelope, schema export + committed JSON Schema, drift test.
  Merged `59978dc` (worker `70f0be4`); `dev/__main__.py` approved mid-task so `python -m roleward.dev`
  resolves.
  verify: `uv run pytest tests/contract -q`; export twice, `git diff --exit-code`. Passed after merge:
  72 contract tests, 77 total, second export writes nothing, `--check` clean, ruff/mypy clean.

- [x] **B2 · Knowledge and source contracts** · 3 h · actual 0.4 h · deps: B1
  Skill/Concept/Technology/Relation/SourceSnapshot/SourceSpan; cycle + endpoint + span invariants.
  Merged `c74267d` (worker `473a74b`); 65 new contract tests, 7 new schemas. Relation endpoints use
  `PersistedId`; four IDD §3.3 rows stay unrepresentable because D-04 has no `claim:` prefix.
  verify: `uv run pytest tests/contract/test_knowledge.py tests/contract/test_sources.py`. Passed
  after merge: 137 contract tests, full suite green, export idempotent, `--check` clean.

- [x] **B3 · Journey, profile, requirements, planning, evidence contracts** · 4 h · actual 0.4 h · deps: B2
  Constraints, requirement spans, gap classes, integer-minute schedule validator, evidence enums.
  Merged `bb5c702` (worker `b41dd93`); 79 new contract tests, 18 schemas. T12 returns explicit
  infeasibility (225 min in a 60-min week, over by 165) rather than rejecting.
  verify: `uv run pytest tests/contract/test_planning.py tests/contract/test_requirements.py`. Passed
  after merge: 216 contract, 258 total, export `--check` clean.

- [x] **B4 · Scripted model gateway and prompt manifest** · 4 h · actual 0.2 h · deps: B1
  Protocol, capabilities, scripted fixtures, one bounded repair, usage-unknown, redaction.
  Merged `6cb1a7c` (worker `0a8fa38`); 24 adapter tests. `ModelGatewayError` lives in the port until
  B5 adds `engine/runtime/errors.py`.
  verify: `uv run pytest tests/adapters -q`. Passed after merge: 24 passed, 166 total, no transport
  module imported, ruff/mypy clean.

- [x] **B5 · Operation facade and boundary enforcement** · 2 h · actual 0.3 h · deps: B4
  `execute(operation, scope, input, options)`, registry, errors, AST import scan. Consolidated the
  interim error types into `engine/runtime/errors.py` with re-exports.
  Merged `f6f2ac6` (worker `7aca99b`); 26 focused tests, 318 suite.
  verify: `uv run pytest tests/test_facade.py tests/architecture -q`. Passed after merge: 327 total,
  boundary scan green, ruff/mypy clean.

- [x] **M1 · Contract maintenance (not in the plan) · 0.2 h** · actual 0.2 h
  Restored the D-04 ID grammar in the exported schemas (F-05) and cleared three standing pyright
  findings (F-06). Merged `ac7e85d` (worker `1ab4db1`, `851d49f`); pyright now reports 0 errors.
  verify: pointed the regression test at a reordered annotation and watched four rows fail.

- [x] **M2 · Clear the strict-pyright findings in the API layer · 0.2 h** · actual 0.2 h
  230 → 0 pyright errors without weakening `pyrightconfig.json`; 590-test suite unchanged.
  Merged `c7e1585` (worker `46db8c0`).

### Checkpoint CP2 — Contracts
- [x] Passed 2026-12-04: 327 tests green, ruff + format clean (60 files), mypy strict clean (39 files),
  schema drift `--check` clean, boundary scan green.

## Phase C — Scoped persistence and invariants (I0-02)

- [x] **C1 · SQLAlchemy engine, metadata and Alembic baseline** · 5 h · actual 0.4 h · deps: B1
  Engine factory + pragma hooks, Core metadata with named constraints, `alembic.ini`, `migrations/`
  (env, script template, `0001_init` in batch mode), revision checksum manifest. Also added the
  `check-migrations` command and the two Alembic steps to the backend CI job.
  Merged `caa23a6` (worker `ce147a1`); 13 migration tests.
  verify: `(cd backend && uv run alembic upgrade head && uv run alembic check && uv run alembic downgrade base && uv run alembic upgrade head)`;
  `uv run pytest tests/persistence/test_migrations.py`. Passed after merge: 258 total tests, all four
  Alembic commands exit 0, `check-migrations` clean, ruff/mypy clean.

- [x] **C2 · Scoped record store and optimistic versions** · 4 h · actual 0.4 h · deps: C1, B3
  Scope-filtered read/list, canonical payload, content hash, monotonic versions.
  verify: `uv run pytest tests/persistence/test_store_scope.py tests/persistence/test_versions.py`.

- [x] **C3 · Event journal and deterministic rebuild** · 3 h · actual 0.3 h · deps: C2
  Ordered append, watermark rebuild, no clock/randomness. **T21.**
  Merged `ea0d7df` (worker `89da9bd`); 9 replay tests, same-prefix hashes identical.
  verify: `uv run pytest tests/invariants/test_replay.py`. Passed after merge: 327 total.

- [x] **C4 · Idempotent commit, stale-version rejection and `verify`** · 4 h · actual 0.5 h · deps: C3, B4
  Request hashing, receipt replay, conflict + stale errors, transaction guard, `roleward.dev verify`.
  **T01, T29.** Merged `6ac81c0` (worker `4a345e1`); concurrency module 20/20, 439-test suite.
  verify: `uv run pytest tests/invariants/test_idempotency.py tests/invariants/test_concurrency.py -q` (repeat 20×),
  then `uv run python -m roleward.dev verify --db /tmp/verify.sqlite3` twice. Passed after merge: verify
  clean twice, `migrated` true then false, identical receipts.

- [x] **C5 · Two-actor isolation and safe errors** · 2 h · actual 0.6 h · deps: C4
  Records, events, journeys, runs, idempotency keys; redacted traces. **T22.** Found and fixed F-07
  (foreign `run_id` leaked `IntegrityError`). Merged `e8d876b`; 61 focused tests. Post-merge caught a
  stale `INTERNAL` assertion, fixed forward and re-verified.
  verify: `uv run pytest tests/invariants/test_scope_isolation.py`. Passed after the fix: 590-test suite.

### Checkpoint CP3 — Persistence
- [x] Passed 2026-12-04: T01/T21/T22/T29 (53 tests), migrations upgrade/check/downgrade/upgrade,
  revision checksum manifest, deterministic pack manifests. Evidence in `docs/backlog-status.md`.

## Phase D — Frozen fixtures, splits, review protocol (I0-03)

- [x] **D1 · Fixture layout, manifest schema, loader** · 3 h · actual 0.3 h · deps: B3
  `evaluations/manifests/scenario.v1.json`, read-only loader, hash verification, `check-fixtures`.
  Merged `ba21794` (worker `fcebc53`); 44 tests + 1 Windows-only skip. Unlisted files are hard drift.
  verify: `uv run python -m roleward.dev check-fixtures`. Passed after merge: `{"scenarios": 0,
  "problems": [], "status": "clean"}`, 403-test suite.

- [x] **D2 · Golden backend scenario content** · 5 h · actual 0.5 h · deps: D1
  Job/candidate/constraints/corrections/three answers/passages/pack + annotations; no real data.
  Merged `0054595` (workers `2cb6f04`, `e8ab6df`); `.gitattributes` added (`*.json text eol=lf`,
  `evaluations/** -text`), which closes F-02. E2 adds the version-conflicting second passage.
  verify: `check-fixtures`; annotation checklist review. Passed after merge: 1 scenario clean,
  8 fixture tests, 411-test suite.

- [x] **D3 · Split registry and reviewer protocol** · 4 h · actual 0.5 h · deps: D2
  24 pairing IDs locked, held-out stub, review protocol, label isolation test.
  Merged `8613efe` (workers `6a68742`, `6dbb578`); 26 tests, 6/6/12 split, hash pinned twice.
  verify: `uv run pytest tests/invariants/test_label_isolation.py`. Passed after merge; 2 scenarios
  hash-clean, 529-test suite.

### Checkpoint CP4 — Fixtures
- [x] Passed 2026-12-04 (internal): hashes frozen, 24 pairings locked, label isolation proven. The
  backend-01 label spot-check remains available to the owner at CP5.

## Phase E — Source, pack and citation contracts (L0-01)

- [x] **E1 · Notebook/pack/coverage/citation/research contracts** · 4 h · actual 0.4 h · deps: B2
  Pack states, facet statuses, citation-in-pack invariant, research-run budgets/usage. Also closed
  F-04 (`SourceSnapshot.locator`/`version`, `source_refs`). No prefix invented: notebook keyed by
  journey+plan, evaluation by snapshot, citation by pack+snapshot+span+claim.
  Merged `98c3784` (workers `a25face`, `d0130c2`); 32 new tests, 10 new schemas.
  verify: `uv run pytest tests/contract/test_notebook.py`. Passed after merge: 403-test suite.

- [x] **E2 · Fixture source corpus and deterministic manifests** · 4 h · actual 0.5 h · deps: E1, D2
  Canonical JSON, pack/citation manifests, hash stability across processes. **LK-13 structural.**
  Merged `4a5591e` (worker `8f4ea50`); typed `citations.json` needed a loader slot, not a test edit.
  verify: `uv run pytest tests/invariants/test_manifest_determinism.py`. Passed after merge: 6 tests,
  596-test suite, pyright 0.

- [x] **E3 · Structural citation validation skeleton** · 1 h · actual 0.2 h · deps: E2
  Authorised span, offsets, pack version; semantic support seam left unimplemented. **LK-05 structural.**
  Merged `52f7a7f` (worker `f5afa1a`); 17 tests, `validated/unsupported/unavailable`.
  verify: `uv run pytest tests/contract/test_citations.py`. Passed after merge: 613-test suite.

## Phase F — API shell (S1-01)

- [x] **F1 · FastAPI app, settings, middleware, health/meta** · 4 h · actual 0.5 h · deps: B5, C1
  App factory, typed settings with `SecretStr`, request IDs, redacted logs, security headers, error
  envelope mapping, `/healthz`, `/api/v1/meta`. Added `INTERNAL` to `ErrorCode` per plan §6.6.
  Merged `889e0d8` (workers `54582c9`, `ffd26ae`); 64 API tests, 503-test suite.
  verify: `uv run pytest tests/api -q`. Passed after merge; export `--check` and type gates clean.

- [x] **F2 · Dev fixture routes, OpenAPI export, typed client** · 3 h · actual 0.5 h · deps: F1, D1
  Env-gated dev routes, committed `openapi.json`, `npm run gen:api`, typed fetch client.
  Merged `ca9994e` (worker `b0dd4fb`); 24 backend + 9 frontend tests. `dev/cli.py` import conflict
  resolved by keeping both new subcommands. CI drift gate handed to G1.
  verify: `uv run python -m roleward.dev export-openapi && git diff --exit-code`; `npm run gen:api && npm run typecheck`.
  Passed after merge: 637-test suite, `gen:api` idempotent.

## Phase G — Web shell and safe rendering (S1-01)

- [x] **G1 · App shell, routing, providers, fixtures page** · 3 h · actual 0.8 h · deps: A3, F2
  Landmarks, route error boundary, skip link, mode/env badges, `/contracts` page, Playwright + axe.
  Merged `f74fa96` (workers `93f7e0c`, `240f443`, `210e1a5`, `65e0f20`); 21 unit + 7 e2e tests, axe 0.
  The first worker crashed mid-task; the lane was recovered from the spec, not reset.
  verify: `npm run build && npm run test:e2e`. Passed after merge: 7 e2e passed including axe.

- [x] **G2 · Safe Markdown and citation renderer** · 3 h · actual 0.5 h · deps: G1
  `react-markdown` + `remark-gfm` + `rehype-sanitize` (no raw HTML), URL allowlist, citation
  anchors, inert Mermaid fence, XSS/GFM test matrix.
  Merged `3eca797` (worker `8a250b9`); 34 new tests, e2e axe 0. Build carries a chunk-size advisory
  (F-10), recorded not hidden.
  verify: `npm run test -- --run`; manual `/contracts` check. Passed after merge: 55 unit, 7 e2e.

### Checkpoint CP5 — **I0 EXIT GATE** (go/no-go)
- [ ] All 14 I0 exit criteria in `plan.md` §3 pass from a clean clone, offline, with no credentials.
- [ ] Human go/no-go recorded in `docs/backlog-status.md`.

## Phase H — S1 completion (only after CP5)

- [x] **H1 · Local auth and principal/scope plumbing** · 10 h · actual 0.4 h · deps: CP5
  argon2id, server-side sessions, HttpOnly/SameSite/Secure cookie, CSRF, `0002` migration.
  Merged `6558a77` (worker `2b5b646` + `2bfb049`): `accounts`/`sessions`, `argon2-cffi==25.1.0`,
  opaque token stored as SHA-256, 12 h absolute sessions, `X-CSRF-Token`, `UNAUTHENTICATED` 401 and
  a principal-to-`Scope` dependency; the meta probe keeps `DEV_SCOPE` and authenticates nobody.
  verify: `uv run pytest tests/security -q`. Passed after merge: 46 focused tests, full suite
  673 passed / 1 platform skip, ruff/format/mypy/pyright clean, migration `0002` round-trip,
  schema/OpenAPI/fixture/hash-pack drift gates clean, 55 frontend unit, build and 7 Playwright.
  Follow-ups: F-11 (no sign-in throttle), F-12 (`__Host-` prefix), F-13 (stale docstrings).

- [x] **H2 · Journey create/read/resume and owner isolation** · 12 h · actual 0.5 h · deps: H1, C4
  Routes, one-active-journey rule (`0003`), owner-scoped lists, required `Idempotency-Key`.
  Merged `5d78666` (worker `ab7145e` + `ecc8d3d`): `POST/GET/PATCH /api/v1/journeys`, partial unique
  index `uq_journeys_one_active` plus an in-transaction check, and the journey projection written in
  the same commit as the record, run and receipt. Foreign and unknown ids are byte-identical 404s.
  verify: `uv run pytest tests/api/test_journeys.py tests/invariants/test_journey_scope.py`. Passed
  after merge: 58 focused, full suite 731 passed / 1 platform skip after M4, migration `0003`
  round-trip and three-revision manifest clean, isolation/replay/concurrency proofs, 65 unit + 10 e2e.

- [x] **H3 · Journey constraint form and resume** · 12 h · actual 0.4 h · deps: H2
  Mode, weeks/date, hours/week, total cap, autosave draft, resume, accessible validation.
  Merged `032e045` (worker `354e2ea`), with the minimum session UX required to use the form:
  register/sign-in/sign-out/restore, in-memory session view, CSRF on writes, `/journey` guard.
  verify: `npm run test -- --run && npm run test:e2e`. Passed after merge: 135 unit in 12 files,
  16 Playwright with axe 0 at every impact on six routes, build 576.89 kB, backend 740 passed / 1 skip.
  No live-backend browser run; CP6's manual walkthrough remains. F-18: six date-dependent journey
  tests failed after the calendar advanced; fixed in `627b9da`, suite now 141 unit.

- [x] **H4 · Data inventory, retention defaults, disclosure** · 10 h · actual 0.3 h · deps: H1
  Inventory, provisional retention, ADR-007, `/settings/data` copy, sign-off checklist.
  Merged `976342f` (worker `a02771f` + `6dee839`). ADR-007 is committed `proposed`; the owner sign-off
  checklist is still open. The page is static and claims no compliance.
  verify: review sign-off; no compliance claims in copy. Passed after merge: 63 unit, 10 Playwright
  with axe 0 on `/`, `/contracts` and `/settings/data`, forbidden-phrase scan empty. M4 fixed one
  configuration term the bundle gate caught after this merge (F-14).

- [x] **H5 · Privacy-safe analytics and error tracing** · 8 h · actual 0.3 h · deps: H4, F1
  Allowlisted events/properties, local sink, request IDs, redaction; no document/answer text.
  Merged `5632412` (worker `3afc0f2` + `a589f0a`): closed vocabulary, per-event allowlist, local JSONL
  sink (`ROLEWARD_TELEMETRY_MODE`, default off), typed error code tracing, five domain events.
  verify: `uv run pytest tests/security/test_telemetry.py`. Passed after merge: 9 telemetry tests,
  full suite 740 passed / 1 platform skip, secret scan clean, off mode writes no file or directory.
  Follow-up F-16: a replayed journey action counts its domain event again.

### Checkpoint CP6 — Phase 1 exit
- [x] Secure empty journey survives login/logout/restart (scripted real-process walkthrough + live Chromium run).
- [x] Two-user denial proven (B's list empty, B GET/PATCH A byte-identical 404 on both methods).
- [ ] Privacy inventory signed — `docs/privacy/sign-off-checklist.md` is still open; ADR-007 is `proposed`.
- [x] Telemetry allowlist proven (9 tests + 24 real records exact-key scan, no synthetic value).
- [ ] Security walkthrough reviewed by the owner — evidence assembled at `f7fd92e`, screenshot `.orca/receipts/cp6-ui.png`.

## Deferred (not in this plan)

Live model/search calls, ingestion, extraction, planning, notebook retrieval, tutor, assessment,
export, deletion execution, Mermaid rendering, background jobs, graph/semantic experiments.
See `plan.md` §19–20.
