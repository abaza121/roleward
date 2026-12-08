# Backlog status — I0, S1, I1, the active I2–I4 plan and the M5 goal layer

> **Active plan: I2–I4 on `milestone-i2-i4`.** I1 is closed at CP10. The active plan and task
> list are [tasks/plan.md](../tasks/plan.md) and [tasks/todo.md](../tasks/todo.md); the I1 sections
> below are historical. The I2–I4 ledger is complete for waves 0–4 and part-done for wave 5; the
> current handoff is [tasks/handoff-i2-i4.md](../tasks/handoff-i2-i4.md).

## M5 scope addition (owner-directed, 2026-12-06)

The owner added the goal-first layer to M5 and directed that the specifications be amended for it:

1. **Skill profile** — store skills, closed self-reported levels, experience and a goal (a role, a
   project or a new stack).
2. **Goal gap** — the skills missing for the goal, derived from the reviewed skill graph, with
   learner add/remove revisions.
3. **Learning path** — the ordered route to the missing skills.
4. **Progress check** — when a step is done, what comes next and what a path change does.
5. **Onboarding rail** — guided steps instead of one save-the-form screen.
6. **Landing page** — a public entry page; the owner's visual/content reference was not supplied in
   the request, so the design is blocked on it.

Recorded in [ADR-014](decisions/ADR-014-goal-first-profile-gap-and-path.md),
[ADR-015](decisions/ADR-015-onboarding-rail-and-skill-profile.md) and
[ADR-016](decisions/ADR-016-public-landing-page.md) (all `proposed`). PRD US-24–US-29, IDD §3.2/§5.4,
Engine Spec I6-01–I6-04/L6-01, LKRES LK-15/L6-01, Technical Design §6–§7 and Delivery Backlog §10
now carry the scope. **Blocker:** the reviewed seed has 45 skills and **no relation edges or goal
templates**, so the gap and path are `not_covered` until L6-01's reviewed content lands. The plan is
[`tasks/plan-i5.md`](../tasks/plan-i5.md) with [`tasks/todo-i5.md`](../tasks/todo-i5.md): the branch
and cards are **I5**, while the spec amendment calls the same scope **M5**. P1 (P.04–P.07) is being
delivered ahead of I5 by owner direction; I5 reuses its plan-revision diff and targeted diagnostic
rather than growing a second mechanism. The plan records the
owner's conditional seed acceptance, the content-first landing fallback and the owner-gated deployment
items. The historical `M1`–`M7` rows in the evidence log are repair-card labels, not milestone
numbers.

Plan: [tasks/plan.md](../tasks/plan.md) · Task list: [tasks/todo.md](../tasks/todo.md) · Decisions:
[docs/decisions/index.md](decisions/index.md) · Last evidence: the **CP13 regression receipt** at
[`docs/evidence/i2/cp13/regression-receipt.md`](evidence/i2/cp13/regression-receipt.md), run from a clean
shell at `be824dc` (backend 3043 passed, Vitest 507, Playwright 36); the CP13 owner gate awaits the
offline pack (G.06) and the live report.

This file is the single accounting source for milestone **I0** (tasks A–G, reported under backlog IDs
I0-01…03, L0-01 and S1-01), the following **S1 completion** (tasks H1–H5, backlog S1-02…05), **I1**
(cards I1.nn, accounting IDs I1-01…05 and S2-01…05) and the combined **I2–I4** milestone (cards X.nn,
I2.nn, I3.nn, I4.nn, SEARCH.nn, LIVE.nn, W.nn, G.nn and the F-… repairs). It records status, the
commit that carries the evidence, and the command that produced it. A task is `done` only after its
acceptance passes in the integration worktree (`milestone-I0` for I0/S1, `milestone-I1` for I1,
`milestone-i2-i4` for I2–I4), not merely when a worker reports success.

Actual hours are wall-clock agent time between dispatch and the worker's commit, not
human-equivalent effort; the plan's effort sections in
[§2 and §8](../tasks/plan.md) are the human baseline and are kept unchanged for comparison.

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
| H1 | done | `2b5b646` + `2bfb049` (merge `6558a77`) | Argon2id credentials (`argon2-cffi==25.1.0`), migration `0002` for `accounts`/`sessions`, server-side sessions with a SHA-256 token, CSRF synchronizer, four `/api/v1/auth` routes, principal-to-`Scope` dependency, additive `UNAUTHENTICATED` 401 with `WWW-Authenticate: Session`. Re-verified after merge: 46 focused tests, **673 passed / 1 platform skip**, ruff/format/mypy/pyright clean, `0002` round-trip and revision manifest clean, schema/OpenAPI drift clean, fixtures and pack hash clean, 55 frontend unit + build + 7 Playwright. F-11/F-12/F-13 recorded | 10 / 0.4 |
| H2 | done | `ab7145e` + `ecc8d3d` (merge `5d78666`) | Owner-scoped `POST/GET/PATCH /api/v1/journeys` with required `Idempotency-Key`, one active journey per owner (migration `0003` partial unique index plus an in-transaction check), and the `journeys` projection written in the same commit as the authoritative record, run and receipt. Foreign and unknown ids return byte-identical 404s; stale versions return 409 with both versions. Re-verified after merge: 58 focused tests, **731 passed / 1 platform skip** after M4, migration `0003` round-trip and three-revision manifest clean, replay/conflict/concurrency, 65 frontend unit + 10 Playwright | 12 / 0.5 |
| H3 | done | `354e2ea` (merge `032e045`) | Session flow (register, sign in, sign out, restore through `GET /auth/session`, in-memory view only), `/journey` guard with return path, CSRF on unsafe writes, 401 expiry handling, and the US-04 form: linked error summary with focus, create on first save, 800 ms autosave with `expected_version`, one idempotency key per attempt, stale-version reload without discarding edits, policy-422 recovery. Re-verified after merge: **135 unit / 12 files**, **16 Playwright** with axe 0 at every impact on six routes, build 576.89 kB (180.47 kB gzip), backend 740 passed / 1 skip. No live-backend browser run. F-18 later showed the form rejected its own saved start date once the calendar advanced; fixed in `627b9da` (suite now 141 unit) | 12 / 0.4 |
| H4 | done | `a02771f` + `6dee839` (merge `976342f`) | `docs/privacy/data-inventory.md` and `sign-off-checklist.md`, the static `/settings/data` page with route, navigation, component test and browser tests, and **ADR-007 `proposed`** (not accepted). Inventory states what is stored, that 90/30/14-day retention is provisional and unenforced, and that no export or deletion control exists. Re-verified after merge: 63 unit, 10 Playwright, axe 0 on three routes. The post-merge bundle gate caught one configuration term in the copy, fixed by M4 | 10 / 0.3 |
| H5 | done | `3afc0f2` + `a589f0a` (merge `5632412`) | Closed `TelemetryEvent` vocabulary with a per-event allowlist, local JSONL sink selected by `ROLEWARD_TELEMETRY_MODE` (default `off`), one request event per request from the matched route template, typed error codes traced from the failure handlers, and five fixed domain events emitted after their commits. No raw path, query, body, email, title, id or token; sink failure never fails a request. Re-verified after merge: 9 telemetry tests, **740 passed / 1 platform skip**, off mode writes nothing, secret scan over every sink byte clean, all drift/type gates clean | 8 / 0.3 |

## Checkpoints

| Checkpoint | After | Gate evidence | Human review | Status |
|---|---|---|---|---|
| CP1 — Toolchain | A | CI green on an empty-but-valid repo; pins reproducible; ADRs approved | Yes: confirm pins and layout | **passed 2026-12-04** — owner approved; six ADRs set to `accepted`; pins exact and reproducible; runs [47378680486](https://github.com/abaza121/roleward/actions/runs/47378680486) and [47381331011](https://github.com/abaza121/roleward/actions/runs/47381331011) green, the second with no Node 20 deprecation warnings |
| CP2 — Contracts | B | Strict contracts, schema drift test, scripted gateway, boundary test | Yes: spot-check record shapes | **passed 2026-12-04** (internal) — 327 tests, ruff/format/mypy clean, `export-schemas --check` clean, boundary scan green |
| CP3 — Persistence | C + E | T01/T21/T22/T29, migrations, deterministic manifests | Yes: inspect DDL and one commit trace | **passed 2026-12-04** (internal) — 53 invariant tests, `alembic upgrade/check/downgrade/upgrade` clean, revision checksum gate bites, pack hash deterministic |
| CP4 — Fixtures | D | Frozen hashes, 24-pairing split, label isolation | Yes: technical review of backend-01 labels | **passed 2026-12-04** (internal) — 2 scenarios hash-clean, 24 pairings locked at hash `4257226c…`, label isolation proven; the backend-01 label spot-check stays available for the owner at CP5 |
| CP5 — I0 exit | F + G | All 14 I0 criteria in [plan §3](../tasks/plan.md) | **Required go/no-go** | **passed 2026-12-04** — owner approved after the clean-clone run and the criterion-9 closure (test + CI gate). Phase H is authorised |
| CP6 — Phase 1 exit | H | US-01/04/17 partial; secure journey shell; two-user denial | Yes: manual security walkthrough | **walkthrough closed 2026-12-05** — the owner reviewed the evidence and closed the synthetic-security criterion; the formal privacy sign-off stays open (D-3…D-7), so no real data is permitted |
| CP7 — I1 entry | I1 plan | Plan, F-03/versioning, upload and parser policy, fixture acquisition, exit accounting, CP6 disposition | **Required go/no-go** | **passed 2026-12-05** — owner GO on the recorded recommendations; resolutions in [the decision log](decisions/index.md#i1-decisions-approved-at-cp7) |
| CP8 — Claim and extraction seam | I1 plan (claim, extraction, seed) | v2 export with v1 retained, synthetic job/candidate outputs, technical seed review, F-03 receipt | **Required go/no-go** | **passed 2026-12-05** — owner is the seed reviewer and accepted the corrected seed; evidence in [the CP8 pack](evidence/i1/cp8/README.md) |
| CP9 — Analysis and review | I1 plan (analysis, mapping, review) | Mounted analysis/review contracts, gap basis states, private provenance, ADR-008 mapping authority, operational limits | **Required sign-off** | **passed 2026-12-05 (owner)** — [gate record](evidence/i1/cp9/gate.md): six mounted paths drift-clean, the four bases proven on the golden journey, scoped/versioned provenance with 39 HTTP and 19 store denial comparisons, ADR-008 validation with one repair, and the seven operational limits for sign-off |

| CP10 — I1 exit | I1 plan (all cards) | The ten §3 rows, full regression, two-actor denial, telemetry, browser keyboard/mobile/axe, fixture API walkthrough, effort and residuals | **Required go/no-go** | **passed 2026-12-05 (owner)** — [exit record](evidence/i1/cp10/README.md): all ten rows pass offline (49/148/43/113/79/30/64/clean+7/22+gates/10+build+7), backend **1739 passed / 1 skip**, frontend **243 unit / 26 browser**, every gate clean, eleven residuals recorded |


### CP6 evidence (assembled 2026-12-05; the owner gate is still open)

| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | Secure empty journey survives login/logout/restart | Real-process script: register → empty list → create → read → stop the server and start a new process over the same SQLite file → same cookie resumes the journey → logout → old cookie 401 → sign-in → access restored. Live Chromium run against the Vite proxy repeated register → create → autosave v2 → reload/resume → sign-out → sign-in/resume with no console error and no unexpected 4xx/5xx | **pass** |
| 2 | Two-user denial proven | In the same real-process run: B's list is empty, A's list has one, and B's GET and PATCH of A's id are byte-identical to the unknown-id 404 (`NOT_FOUND`) on both methods. The API and invariant suites add 36 journey API and 9 journey-scope tests | **pass** |
| 3 | Privacy inventory signed | `docs/privacy/sign-off-checklist.md` records **D-1 answered 2026-12-05**: journey content 90 days, telemetry 30 days, backups 14 days confirmed as approved policy, with [ADR-007](decisions/ADR-007-data-inventory-and-retention.md) now `accepted`. **D-2 answered 2026-12-05** (provider terms reviewed; no provider is contacted by this build). D-3 provider-retention assumption, D-4/D-5 deletion/export (controls do not exist yet), D-6 telemetry review and D-7 log/account retention remain **open** | **partial** — retention policy signed; the remaining decisions and the no-real-data rule keep criterion 3 from passing in full |
| 4 | Telemetry allowlist proven | 9 focused security tests; the real walkthrough wrote 24 records with exactly the per-event key sets; a raw scan of every sink byte found no synthetic email, password, key, CSRF token, title or journey id; off mode writes no file or directory | **pass** |
| 5 | Security walkthrough reviewed | The scripted backend and live browser evidence above, the screenshot at `.orca/receipts/cp6-ui.png`, and the full authenticated/scoped test suite. The owner reviewed the evidence and chose to defer the remaining privacy decisions (D-3…D-7) rather than close them now | **deferred by owner 2026-12-05** — the walkthrough is reviewed; the formal checklist sign-off stays open with the deferred rows |

Artifacts: the sanitised runs are committed under [`docs/evidence/cp6/`](evidence/cp6/) — `backend-walkthrough.json`, `ui-walkthrough.json` and `ui-walkthrough.png` with a README; the orchestrator-local scripts and raw receipts stay gitignored. The frontend unit count in the 2026-12-04 hand-off (137) was superseded by F-18: six date-dependent journey tests failed once the calendar advanced and were fixed in `627b9da`; the committed suite now reports **141 unit / 12 files** and **16 Playwright**. CP6 is **held open by owner decision** (2026-12-05): D-1 and D-2 are answered, D-3…D-7 are deferred and remain open, and the formal sign-off block covers only what was decided. Implementation continues against the recorded findings (F-11, F-12, F-15, F-16) rather than waiting on policy. At CP7 the owner closed this synthetic security walkthrough for the record and kept the privacy sign-off separate and open.

## I1 — ingestion and review (approved at CP7)

Approved 2026-12-05 with the resolutions in
[I1 decisions approved at CP7](decisions/index.md#i1-decisions-approved-at-cp7). The accounting IDs are
I1-01…05 and S2-01…05; the synthetic I1 slice is accepted at CP10 while operational URL transport,
operational PDF scanning and the broader S2 phase gate stay under their original owners. Dispatch
receipts live in `.orca/state.json`; each wave closes here only after its acceptance is re-verified in
this worktree.

| Wave | Cards | Status | Evidence |
|---|---|---|---|
| 1 | I1.01, I1.02, I1.03 | **closed 2026-12-05** | 22 migration tests plus a clean `check-migrations`; 35 span/normalisation tests; 20 seed tests; full suite **829 passed / 1 platform skip**; ruff, mypy (63 files) and Pyright (0 errors) clean |
| 2 | I1.04, I1.05, I1.06 | **closed 2026-12-05** | 27 source/scope tests, 52 URL-boundary tests and 7 parser tests; full suite **902 passed / 1 platform skip**; ruff, mypy (66 files), Pyright 0 errors, `check-migrations` and `verify` clean |
| 3 | I1.07, I1.08, I1.09 | **closed 2026-12-05** | 86 claim tests, 49 extraction tests and 68 PDF tests; full suite **1081 passed / 1 platform skip**; ruff, mypy (70 files), Pyright 0 errors, schema/migration/verify gates clean; seed corrections merged at `f91c2dd` |
| 4 | I1.10, I1.11, I1.12 | **closed 2026-12-05 (CP8 passed)** | 14 schema, 18 job and 47 candidate tests; full suite **1166 passed / 1 platform skip**; ruff, mypy (72 files), Pyright 0 errors; main's S1 review merged; pack at [`docs/evidence/i1/cp8/README.md`](evidence/i1/cp8/README.md) |
| 5 | I1.13–I1.26 (revised four-lane) | **in progress 2026-12-05** | Resolver 41, relationships 83, assets 16, gap schema 62, intake 24, topics 56, routes 25, intake fields 13, research 26, mounted contract 43 and page 11; CP9 fixes A/B in flight; task rows below |

### I1 tasks

| Card | Backlog | Status | Commit | Evidence | Hours (plan / actual) |
|---|---|---|---|---|---|
| I1.01 | I1-01 | done | `d271e28` (merge `1278944`) | `0003` and empty both reach `0004`; the partial unique index refuses a second `source` version and the commit path raises the typed refusal first; output-schema provenance and scoped checkpoints round-trip; `check-migrations` clean (4 revisions) | 5 / 0.3 |
| I1.02 | I1-01 | done | `7c9757d` (merge `0c64750`) | 35 tests: CRLF and lone CR become LF once, astral/CJK offsets are code points, combining sequences stay uncomposed, whitespace is never trimmed, exactly 128 KiB passes and one byte more refuses, false/foreign/mixed-snapshot spans reject | 4 / 0.3 |
| I1.03 | I1-03 | done | `ba3b1b4` (merge `307e9cc`) | 20 tests; 42 skills plus one concept across backend, CUDA/GPU and game engineering; four distinct DI senses with bare `DI` reported ambiguous; per-entry provenance and licence basis; all entries `pending_review` for the CP8 review | 4 / 0.3 |
| I1.04 | I1-01 | done | `3a48d8d` (merge `fe94a93`) | Replay returns the same receipt/snapshot; changed content mints a fresh `source:`; stale versions raise `STALE_VERSION`; a second version is the typed `INVALID_DOCUMENT`; scope denial writes nothing; conflicts, refusals and logs carry no text or hash fragment; `store.put` guard closed | 5 / 0.4 |
| I1.05 | I1-01 | done | `acad4d4` (merge `966a680`) | 52 tests; non-https, credential-bearing and malformed locators refused; redirects to loopback/private/metadata refused before the hop; 128 KiB accepted, one byte more refused; blocked/changed fixtures; no socket opened | 3 / 0.3 |
| I1.06 | S2-02 | done | `1002c14` (merge `11feea0`) | `pypdf 7.2.0` (BSD-3-Clause, pure Python, `Requires-Python >=3.10`); `uv sync --frozen` exit 0; 7 tests parse a deterministic two-page PDF and refuse encrypted, malformed and image-only input | 3 / 0.2 |
| I1.07 | I1-03 | done | `75dd466` (merge `675db31`) | 86 tests; `claim:<uuid7>` is a separate v2 grammar; v1 prefixes, patterns and schemas unchanged; `CompetencyClaim` is private with source-backed or self-reported basis; four edge families typed; ADR-004/005 amended at `d8496fb` | 4 / 0.2 |
| I1.08 | I1-02 | done | `eb01768` (merge `0a4baa6`) | 49 tests; unknown fields and false/foreign spans reject; one repair succeeds then a second invalid response fails `INVALID_MODEL_OUTPUT` with a failed run and no analysis; retries capped; provenance and unknown usage proven; no write transaction spans a call | 4 / 0.4 |
| I1.09 | S2-02 | done | `15288a2` (merge `e875e2b`) | 68 tests; gate order media type → signature → 10 MB → scan verdict → parse; only an identity-compared clean verdict passes; encrypted/active/malformed/image-only refuse; 20 pages, 5 s and 128 KiB proved at the boundary; no temp file or path in a refusal | 4 / 0.4 |
| I1.10 | I1-03 | done | `d8855b2` (merge `6f2b278`) | 14 tests; v2 `CompetencyClaim` published with the `claim:<uuid7>` pattern and `schema_version` 2; 48 v1 schemas unchanged and digest-pinned; export and `--check` deterministic; compatibility rule recorded | 4 / 0.2 |
| I1.11 | I1-02 | done | `3647b49` (merge `d5734aa`) | 18 tests; exact spans, must/nice/unclear from quoted wording, inferred basis never mandatory, deterministic dedup with all spans, stable keys, injection stays text; responsibility bullet left `uncertain` for CP8 review | 5 / 0.3 |
| I1.12 | I1-02 | done | `fa32290` (merge `de96afe`) | 47 tests; source-backed vs self-reported, stated/partial/unknown, hypothesis-only transfer, no assessed/evidence surface, model ID/scope/instruction rejection, stable keys per snapshot | 5 / 0.3 |
| I1.13 | I1-03 | done | `e25ae6c` (merge `5a04514`; tests `a7dd6b3`) | 41 tests; NFKC/casefold/whitespace alias key; DI ambiguity with both owners; idempotent transactional seeding; status expectations aligned to the accepted seed | 5 / 0.4 |
| I1.14 | I1-03 | done | `6500c1d` (merge `bb6a668`) | 83 tests; `RelationV2` published, v1 untouched; four claim edges validate only with typed visible endpoints; atomic refusals leave the graph version unchanged | 4 / 0.2 |
| I1.15 | I1-02 | done | `16716da` (merge `2bca41d`) | 16 tests; both analyst assets resolve at v1/index 0; missing key/version fails explicitly; repair limitation recorded, no fake index 1 | 3 / 0.3 |
| I1.16 | I1-05 | done | `89da064` (merge `fa5f174`) | 62 tests; v2 `GapAnalysis`; v1 digest unchanged; claim/gap registered with versioned decoding; class/basis matrix; invented basis and foreign refs refuse | 4 / 0.4 |
| I1.17 | S2-01 | done | `2a15dd7` (merge `394fb50`; lineage `742c291`, merge `60a07a0`) | 24 + 44 tests; registry triples, blocked-URL fallback with counters unchanged, preview non-authoritative, scope before ports, lineage persisted on the storage envelope with v1 unchanged | 4 / 0.5 |
| I1.18 | I1-04 | done | `7d08025` (merge `1df7c8f`) | 56 tests; five public query fields, private strings refused without echo; pinned passage version/locator/reuse/excerpt; metadata-only has no excerpt; 3/3/5 and 4 KiB caps | 4 / 0.3 |
| I1.19 | S2-02 | done | `7cef060` (merge `139b50c`) | 25 tests; scope before body, CSRF, 128 KiB/10 MB bounds, 415 before parser, scan-before-parse, idempotent save, preview confirm with lineage, redacted audit | 5 / 0.3 |
| I1.20 | S2-02 | done | `3c7cfc2` (merge `7b93490`) | 13 focused / 161 unit; both modes stay mounted on refusal, drafts preserved, explicit preview confirm, no storage/cookies/URL leakage, escaped text, component axe 0 | 4 / 0.3 |
| I1.21 | I1-04 | done | `07cfc2a` (merge `e4bf33c`) | 26 tests; lookup before research with zero acquisition for known skills, `DI` defers, private payloads refused before port/catalog, metadata-only `LIMITED`, budgets, review-only spans, SELECT-only catalog | 4 / 0.3 |
| I1.22 | I1-05 | running | — | deterministic gap policy; CP9 evidence pending | 5 / — |
| I1.23 | S2-01 | done | `ee11e19` (merge `078b8d1`) | 43 tests; mounted in all environments, 401 without session, foreign/unknown identical; OpenAPI/generated clean after `$defs` hoist | 3 / 0.2 |
| I1.26 | S2-01 | done | `57d4867` (merge `bffd7a9`) | 11 page tests / 172 unit / 16 Playwright; typed client, CSRF and per-draft idempotency, metadata-only refresh, explicit preview | 4 / 0.3 |
| Seed flip | I1-03 | done | `8c9a357` (merge `d22ea75`); doc `719741e` | `review_status` accepted, owner recorded as CP8 reviewer; entries unchanged; loader sentence synced | 0.2 |
| Docs-I1 | — | done | `da97d1c` (merge `594e63e`) | Documentation only: the review router docstring now states the mounted truth, `ValidationFailure` lists `PAYLOAD_TOO_LARGE` (413) and `UNSUPPORTED_MEDIA_TYPE` (415), and two test modules stop calling the router unmounted; 46 focused tests, ruff/format clean, mypy 89 files, Pyright 0, OpenAPI and schema `--check` clean with no artifact edit | 0.3 |
| I1.37 | I1-03 | done | `e9faf5f` (merge `c4d0f59`) | `skill:csharp` and `skill:distributed-systems` added to the accepted seed with own-words definitions, alias contexts, applicability and provenance; `Sense.LANGUAGE` added because the surface names a language rather than a tool; the change note records the owner as addendum reviewer under ADR-008 and the true counts (45 entries: 44 `skill:` plus one `concept:`); `c#` and `distributed systems` each resolve to exactly one entry with `di` still the only ambiguity; 90 focused tests, full suite **1648 passed / 1 platform skip**, schema/OpenAPI/fixture gates and ruff/mypy/Pyright clean | 2 / 0.4 |
| I1.41 | — | done | `f683ec4` (merge `5c2a105`) | The lifespan records the committed reviewed catalog before the first request is served, idempotently: a migrated start stores version 1 with 45 entries and 135 claims, a second start logs the unchanged receipt and adds nothing, and an unmigrated database (absent or zero-length file) still starts, answers `/healthz` and `/api/v1/meta`, logging one fixed skip reason with no path, statement or seed text; no request-path write and no new configuration. 4 focused tests, full suite **1652 passed / 1 platform skip**, migration/OpenAPI gates and ruff/mypy/Pyright clean | 3 / 0.4 |
| I1.38 | I1-02 | done | `a518085` (merge `0565a64`) | `analyse-job/v2` and `analyse-candidate/v2` return a canonical slug plus rationale for every requirement, claim and transfer endpoint; the catalog listing is read from the reviewed seed document and the stored catalog version is pinned on the result and the request, with `INVALID_DOCUMENT` on a version mismatch; membership runs as a gateway business rule (an unlisted slug, a `concept:`, a label or a case variant is refused, repaired once, then fails `INVALID_MODEL_OUTPUT`); v1 assets and manifest entries stay readable and the OpenAPI/schema artifacts are byte-identical. The netcode transfer maps to `skill:distributed-systems`, the C# work to `skill:csharp`; one negative-retry statement is the weakest mapping and is recorded as F-35. 157 focused, full suite **1665 passed / 1 platform skip**, all gates and ruff/mypy/Pyright clean | 6 / 0.9 |
| I1.39 | I1-05 | done | `29111be` (merge `199fc8a`) | Requirements and claims are minted from the validated analysis projections inside the same `BEGIN IMMEDIATE` that stores the run and its analysis: one `Requirement` per logical requirement with the earliest verified span as indexed, the validated canonical slug and `pending_review`; one `CompetencyClaim` per claim with the finding's basis, the captured source exactly when source-backed, and the learner's own level words or one pinned sentence when the CV states none; a conflicting derived record rolls the whole attempt back (run `needs_input`, no record row), a re-run reuses the same identifiers, a replay mints nothing and a second actor is denied identically to a missing record. The record store's row writer was lifted verbatim into `write_record_version` with one additive `skip_identical` flag, `put` unchanged. 67 focused / **1679 passed / 1 platform skip**; schema/OpenAPI/migration gates and ruff/mypy/Pyright clean | 5 / 0.9 |
| I1.40 | I1-05 | done | `c0a4a39` (merge `dbbd3f5`) | `analyse_gaps` becomes the validator and composer of an `analyse-gaps/v1` proposal (`gap-policy-v2`): findings name pinned items by call-local `rN`/`cN`/`eN` references, and the composer supplies identifiers, versions, stored spans, the requirement's catalog-validated skill and the mapping edge. Coverage is exactly once (missing, duplicate or unpinned refused), the basis matrix and no-promotion rules are the contract's own tables, and one repair is proved at unit and service level, with a drift case ending `INVALID_MODEL_OUTPUT` and one failed run. Fixture: C# documented/supported, distributed systems inferred transfer with a scope, the HTTP API work a self-reported confirmed gap, idempotency unknown. 203 focused / **1702 passed / 1 platform skip**; schema/OpenAPI/fixture gates and ruff/mypy/Pyright clean | 6 / 1.1 |
| I1.43 | I1-02 | done | `858e3fb` (merge `294a61c`) | The job proposal quotes offsets and exact text only; `job_task(snapshot_id)` and a pinned span extractor name the capture, mirroring the candidate analyst, so the model never emits an identifier. One frozen v2 response analyses identically under two different snapshot identifiers, the context block carries neither the id nor its version, a schema-level `snapshot_id` and an empty range are refused, and a range past the text or a re-typed excerpt still fails; v1 assets byte-identical and the pinned offsets unchanged. 46 focused / **1715 passed / 1 platform skip**; schema/OpenAPI gates and ruff/mypy/Pyright clean | 2 / 0.5 |
| I1.42 | — | done | `098cfad` (merge `ce08805`) | A completed gap run mints one `GapAnalysis` v2 record per composed finding, `pending_review`, in the same `BEGIN IMMEDIATE` as the run and its result, and publishes `gap_id`/`gap_version` on every finding document (required, preserved on replay). The review walkthrough runs on the minted record through the real routes: confirm at version 1 returns analysis version 2 with profile version 1, version 1 stays readable as history, a stale expected version is 409 with the body unchanged, and a stranger's read is byte-identical to an unknown id. A conflicting derived record rolls the attempt back to a failed run with no records. 91 focused / **1723 passed / 1 platform skip**; OpenAPI/schema gates, `gen:api`, ruff/mypy(90)/Pyright clean | 4 / 0.9 |
| I1.33R | S2-01 | done | `0635a76` + `f55e5c5` (merge `6b7baa6`) | The protected review page drives the journey from the authenticated list, starts job → candidate → gaps in dependency order with CSRF and one UUID replay key per body, polls a bounded five-read status and renders the requirements and gaps panels from the authoritative reads. The correction form mounts on the published `gap_id`/`gap_version` with a caller-supplied profile id, re-reads after a commit, and a stale `409` shows both versions, keeps the learner's note and submits nothing until they act. 14 focused / **240 Vitest**, typecheck, lint, build, the 8-test bundle scan (run after the build) and 16 Playwright shell tests green | 5 / 1.3 |
| I1.34R2 | S2-01 | done | `f42c803` (merge `03fd0f8`) | The golden journey runs through the real factory over a temporary migrated database: register, sign in, create a journey, ingest the frozen job and CV **through the input routes**, start both analyses, start `kind: gaps` over the two completed runs, read the gaps, read and correct one gap record, replay, and restart over the same file. The lifespan seeds catalog version 1 without the test seeding one; the runs mint 4 requirements, 7 claims and 4 gap records; spans `739–796`, `799–821`, `1017–1065` re-derive exactly; the four bases and the transfer scope hold; the correction yields analysis version 2 with profile version 1, the replay writes no second version and the restart serves JSON-identical documents. 7 focused / **1730 passed / 1 platform skip**; fixtures, ruff/mypy(90)/Pyright clean. One gold-annotation disagreement is recorded as F-40 and neither side was edited | 5 / 1.2 |
| I1.35 | S2-01 | done | `3743947` (merge `8ffbce5`) | Two synthetic accounts, two journeys and actor A's complete material: **39 HTTP refusal comparisons** (34 foreign-vs-unknown, 5 cross-oracle) plus **19 scoped-store comparisons** covering inputs, preview lineage, snapshots, job/candidate/gaps starts, status, requirements and gaps reads, the minted requirement/claim/gap records, the reviewed versions, the profile and the gap review GET/PUT. Every denial equals the unknown-identifier response in status, body bytes and headers; row counts are unchanged after each of the 58 probes; all 58 own-access pairs are byte-identical; 204 structured log records carry no synthetic fragment and no whole identifier set. 64 focused / **1739 passed / 1 platform skip**; ruff/mypy(90)/Pyright clean | 4 / 1.0 |
| I1.36R | S2-01 | done | `b329a80` + `4f24bdc` (merge `acd7b9a`) | The Playwright journey runs over stubbed HTTP: sign-in, intake of a synthetic job and CV through the controls (two saves, CSRF, one UUID replay key each), the three analyses started in order with the gap start naming both completed run ids, the requirements proof at an exact span, the four gap bases, one correction, a reload, stale recovery (409 explains versions 1 and 2 and sends nothing until an explicit reload, then commits analysis version 3), URL/PDF paste fallbacks, a keyboard-only flow that reaches the review page through the shell's and journey page's links, a 375×667 viewport measured at 375/375, and axe 0 serious or critical and 0 lower-impact in four states. 10 journey / **26 browser** / 243 Vitest; typecheck, lint and build clean | 5 / 1.1 |
| CLEANUP-I1 | — | done | `def156b` + `4584e9d` (merge `251bd7f`) | Six `git mv` renames of the backend surface modules to subsystem names (`api/analysis`, `intake`, `review`, `routes/analysis`, `routes/inputs`, `routes/review`) with every import, alias, attribute reference and prose module path updated; name-only, no re-export shim, `test_i1_*` names kept as card provenance. `openapi.json` stays `334b8dfb…`, `generated.d.ts` `9cc00957…`, the 52-file schema set unchanged and `gen:api` empty. F-34's stale review-service sentence is corrected in the same lane (`The service mounts nothing: create_app mounts its router in every environment.`). Full suite **1739 passed / 1 platform skip**, ruff/format (178 files), mypy 90, Pyright 0, migration/schema/OpenAPI/fixture gates and 243 Vitest / 26 Playwright / build / bundle scan all green | 1 / 0.6 |
| I1.44 | — | done | `e5a4638` (merge `64ebd28`) | Both review controls now carry an accessible name that starts with their visible text and keeps its suffix, so axe `label-content-name-mismatch` cannot fire; the shell `.body` grid is `border-box`, measured at 375 px in a 375×667 Chromium viewport (415 px before) with no horizontal scroll and the 64 rem cap unchanged; and the journey page links to `/journey/review` outside the form, focusable. 53 focused / **243 Vitest**, typecheck, lint, build and the post-build bundle scan (8) green | 2 / 0.4 |
| I1.33-PRE2R | — | done | `aa5ed24` (merge `962b641`) | `POST …/analyses` accepts `kind: "gaps"` over two explicit completed run ids; the service proves each run's kind and source, reads the snapshots' stored `Requirement` and `CompetencyClaim` records (pairing claims by the mint's logical identity, because result documents carry no record ids), and pins every record id and version, both run ids and the catalog version in the `analyse_gaps` payload; the run and result persist, status and the gaps read serve after restart, replay returns the receipt with one model call, a changed pair under one key is 409, and a refused model output leaves a failed run with no result and a working retry. 83 focused / **1712 passed / 1 platform skip**; OpenAPI, schema and generated-client drift clean (typecheck, 226 Vitest); ruff/mypy(90)/Pyright clean | 4 / 0.8 |

Actuals are wall-clock from the approval/base commit to the worker commit, including spec, dispatch and any owner hold,
not human-equivalent effort. The `store.put` finding is closed by I1.04; I1.13 still must confirm alias normalisation.
Two review notes stay open: `CapturedSourceRecord` sits in `engine/ports/store.py` because the runtime source
type is a dataclass and the contracts file was outside the card's allowlist, and a genuine concurrent
pair of identical ingests can still return `IDEMPOTENCY_CONFLICT` rather than replay, as journey creates
did before their race recovery. I1.08 defines an `ExtractionCommitter` protocol but no adapter: I1.25
must implement it against the real committer and prove a failed run persists. The scripted adapter
re-reads fixture call index 0 on a new `generate` call, so semantic repair success is proven with a
typed stub; I1.15/I1.34 must either exercise it through the fixture path or record the limitation.
The CP8 pre-review's five evidence-preserving seed fixes are merged; three provenance fixes still need
a source that can be opened (OWASP revision, *Game Feel* chapter, resource-modelling reference).

**Owner-approved scope addition, 2026-12-05.** I1.33 cannot wire the review page from the
published contract, so the owner approved two prerequisite cards: (a) a scoped gap-findings route,
the current profile id/version on the gap-review read, and the analysis start request body; (b) a
`gaps` start kind that runs the registered policy over completed job and candidate runs and
persists the result, because nothing produced a gap run. Both regenerate OpenAPI/types. They add
no policy and enable I1.33's full acceptance.

**Owner-directed design change, 2026-12-05 (ADR-008).** The owner accepted
[ADR-008](decisions/ADR-008-model-proposed-mapping-and-gap-classification.md): the model proposes the
canonical skill mapping and the gap classification, and the application validates, persists and
reviews. The deterministic policy becomes a validator and truthfulness gate rather than the
classifier. Four cards carry the change and run in dependency order: **I1.37** seed addendum
(`skill:csharp`, `skill:distributed-systems`), **I1.38** catalog-aware analyst prompts v2 with
canonical slug proposals, **I1.39** persisted and mapped `Requirement`/`CompetencyClaim` records, and
**I1.40** the gap analyst with validated composition. I1.33-PRE2 and I1.33 stay held until I1.40
merges, and I1.34 is re-specced to run against the new pipeline; its first dispatch produced no
commit and was cancelled. No frozen v1 schema changes; the seed's file version stays 1 because the
owner directed the entries into the accepted document, and the change note records the addendum and
its reviewer.

**ADR-008 card-scope decisions, 2026-12-05 (I1.38).** Two implementation decisions were settled
before any code was written, because the frozen seams could not express the approved design:
(a) the analyst prompt listing and entry definitions are read from the reviewable seed document
through the engine's own loader, with the stored catalog version as the authority and an explicit
`INVALID_DOCUMENT` refusal on a version mismatch, so the read port, its adapter and its test
doubles stay untouched and the seed gains no new surfaces; (b) the analyst prompt version is
pinned in the analysis routes' `analysis_gateway()` composition root, which was added to that
card's allowlist for that function alone, leaving the injected gateway contract, `contract-probe`
and every other task on `v1`. Both are recorded here before the worker commits.

A third consequence: because the analysts now read the stored catalog, the application must
record the reviewed seed at start-up, which nothing in the deployed app did — tests were the only
caller of `seed_committed_catalog()`. **I1.41** closes that in the application lifespan: one
idempotent write, a structured skip when the schema is absent so an unmigrated process still
answers `/healthz`, and no write on any request path. Until it lands, an attempt with no reviewed
vocabulary answers `INVALID_DOCUMENT`, which is the honest refusal rather than a weakened guard.

I1.39 then hit the same seam from the other side: the only transaction that stores a run and its
analysis lives in the analysis-run adapter, while minted records were reachable only through the
record store's own transaction. The decision was atomicity, not a smaller diff: the record store's
row writer is lifted into one shared function, the run adapter writes the derived records inside
the transaction it already opens, and `ExtractionCommitRequest` carries them as one additive field.
A convergent write after the checkpoint was rejected because a complete-but-unrendered run never
re-mints, so a crash would leave an analysis whose records nothing recovers.

**I1.33 prerequisite C, 2026-12-05 (owner-directed scope).** A gaps start persisted a result but minted no `gap:<uuid7>` record, while both the review read and the review route address one, so a learner who started a gap run from the page had nothing legitimate to review. **I1.42** closes it: one `GapAnalysis` v2 record per composed finding, `pending_review`, in the same transaction as the run and result, with the identifier and version published on each finding document. I1.33 wires the rest of the page now and mounts the correction form against that identifier in a second commit.

**Owner-approved exceptions, 2026-12-05.** Each extends one task by one path, for one documented edit:

- I1.04 may edit `backend/tests/persistence/test_store_scope.py` solely to swap the seeded unsupported
  record type from `source:` to `span:` and keep its two assertions equivalent. Registering
  `CapturedSource` makes `source` a supported type, so the old example no longer tested an unregistered
  one; the test's intent is unchanged.
- I1.14 may edit `backend/tests/contract/test_schema_drift.py` solely so the missing-v2 assertion expects
  both `CompetencyClaim.json` and `RelationV2.json`. Publishing the second v2 schema is the approved
  change; the test's intent is unchanged.
- The seed flip follow-up may edit `backend/roleward/engine/runtime/knowledge_seed.py:348-349` solely to
  replace the stale `pending_review` sentence with the accepted status. No code or seed data changes.
- The I1.17 lineage follow-up may edit exactly `backend/roleward/engine/contracts/sources.py`,
  `backend/roleward/engine/ports/store.py`, `backend/roleward/engine/runtime/ingestion.py`,
  `backend/roleward/api/i1_intake.py` and `backend/tests/api/test_i1_intake_service.py` solely to
  persist preview-to-snapshot lineage. It must not change the v1 `SourceSnapshot` contract or the
  frozen v1 schema set.
- I1.16 may edit exactly `backend/tests/contract/test_schema_drift.py` and
  `backend/tests/invariants/test_i1_graph_changes.py` to add `GapAnalysis.json` to the two exact v2
  inventory assertions. No other line in either test changes.

**Owner-approved boundary-change rule, 2026-12-05.** A card that legitimately changes a boundary may
update *direct assertions of the old boundary* in the tests it affects, and only those assertions;
the intent of the test must stay the same. Recorded applications:

- I1.30 retargeted the two assertions that expected the analysis and review routers to be unmounted.
- I1.37 updates the two literals `ENTRY_COUNT` (43 → 45) and `CLAIM_COUNT` (129 → 135) in
  `backend/tests/invariants/test_i1_resolver.py`, because the seed addendum changes the catalog size
  those constants assert; no other line in that file changes.
- I1.40 changes what `analyse_gaps` is (validator/composer of a model proposal), so
  `backend/tests/invariants/test_i1_review_versions.py` may change its `_regenerated_analysis`
  helper and its single call site to pass a small truthful proposal; every assertion is
  unchanged.

**Module naming convention, 2026-12-05.** New surface that an I1 card introduced carried an
`i1_` prefix (`api/i1_analysis.py`, `i1_intake.py`, `i1_review.py` and the matching routers, plus
the `test_i1_*` modules), so a milestone's new files were visible in review and an allowlist could
name them unambiguously. The prefix is a milestone marker, not a version or a subsystem name, and in
the production modules it aged badly because `i1_analysis.py` is the product's analysis API rather
than a milestone artifact. **CLEANUP-I1 renamed the six backend modules** (`analysis`, `intake`,
`review`, and `routes/analysis`, `routes/inputs`, `routes/review`) by `git mv`, with imports and
prose paths updated and the OpenAPI document, schema set and generated client byte-identical; the
`test_i1_*` names stay, because there the prefix is genuine card provenance. `frontend/src/api/i1Analysis.ts`
still carries it and renames with the next frontend touch (F-41).

**Worker settings, 2026-12-05 (owner).** New workers launch as `pi` on
`opencode-go/deepseek-v4.1-flash` with `--effort max`, raised from `high`. Workers already running
keep the effort they started with, so I1.40 finished its dispatch at `high`; every card started
after this note runs at `max`. The setting is recorded in `.orca/state.json` under
`i1.workerSettings`, with the three changes of the day in `i1.workerEffortHistory`.

**Defect found by the golden card, 2026-12-05.** The golden journey could not analyse a job it had just ingested: the `analyse-job/v2` proposal required `snapshot_id` in every span, so the scripted response named one literal `source:<uuid7>` and the span audit refused any other capture. That contradicts ADR-008's rule that the model neither receives nor emits an identifier, and the candidate analyst already quoted offsets only. **I1.43** makes the job proposal match: offsets and exact text only, with the task naming the pinned snapshot, and the fixture verifies against two different snapshot identifiers. The golden card was stopped with no commit and restarts on the fixed fixture.

## I2–I4 — combined milestone

Entry gate CP11 passed 2026-12-05 (owner) on the [CP11 record](evidence/i2/cp11/README.md). The
milestone branch is `milestone-i2-i4` and the reconciliation below was written at `e67b769`; the last
full offline gate is the [CP13 regression receipt](evidence/i2/cp13/regression-receipt.md), run from a
clean shell at `be824dc`, and no command below was run by this reconciliation.

**Waves.** Wave 0 complete (Internal 0 passed, `42a30f5`). Wave 1 complete in substance: every card is
merged, but the wave never closed as its own gate because I3.06 and I4.01 merged after wave 2 had
started, and no receipt names the wave-1 gate. Wave 2 complete (closed at `fcbcecb`; the mount and
client proof is `33595ca`). Wave 3 complete (closed at `9b01ee8`; the axe and keyboard half ran in
G.03). Wave 4 complete through G.04 and its receipt; G.06, the offline CP13 pack, is the one wave-4
artefact still to assemble. Wave 5 is part-done: LIVE.03–LIVE.06 merged with the five-dollar optimization cycle and the
65,536-token ceiling measured, and the wave-5 checkpoint and CP13 are not reached. P1 has not started.

**How to read the Evidence column.** `todo` means the count is the acceptance recorded in
[tasks/todo.md](../tasks/todo.md) for that card at merge; `receipt row N` means the command and count
are the numbered row of the CP13 receipt; a named evidence file is a committed artefact. Where a card
recorded no count of its own, the cell says so and names the receipt row whose suite contains its test
module. The commit is the card commit and the merge is the merge commit on the milestone first parent;
a gate or record commit has no merge and is marked `—`.

### Wave 0 — preflight and foundations

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| CP11 entry gate | done | `b79a4eb` | — | [CP11 record](evidence/i2/cp11/README.md): baseline 1739 backend passed / 1 platform skip, 243 Vitest, four lanes clean at `6305ba9` |
| X.01 | done | `3f2a5b0` | — | `git status --short` clean; every I1 card has a commit and the CP10 record exists; the F-15/F-16 table fragments are removed (todo) |
| X.02 | done | `5b66e8c` | — | [CP11 record](evidence/i2/cp11/README.md): lane table and backup refs; every lane clean with an empty `git diff --stat milestone-i2-i4` |
| X.03 | done | `8140227` | `432c917` | receipt row 8 → `export-schemas --check` clean; the Internal 0 record lists 50 additive `schema/v3` documents with v1/v2 byte-identical |
| X.04 | done | `2d12cf3` | `9e269ed` | todo: 37 persistence tests; receipt row 7 → `check-migrations` clean over 5 revisions |
| X.05 | done | `d612739` | `a4cfd00` | todo: 88 focused tests; receipt row 8 → schema export clean |
| X.06 | done | `d06509a` | `279ab01` | todo: 42 focused tests; receipt row 10 → `check-fixtures` clean over 3 scenarios |
| X.07 | done | `5a023cf` + `848f29d` | `4cff9f7` | todo: 43 focused tests; receipt row 10 → 3 scenarios |
| X.08 | done | `36ec4d8` | — | ADR-009…013 and the decision-index entry committed; the card's `git diff --check` acceptance is the receipt's Tree state row `Whitespace clean` (exit `0`) |
| X.09 | done | `7dc508a` | `4fd594d` | todo: 23 focused tests; no write transaction spans a model call |
| LIVE.01 | done | `133de2f` | `594e1af` | todo: 24 mocked cases; the opt-in live probe ran and its findings are in the Internal 0 record |
| LIVE.02 | done | `c10e9cf` | `b55d4fc` | todo: 57 focused tests; opening balance 433 micro-USD recorded |
| Internal 0 gate | passed | `42a30f5` | — | [Internal 0 record](evidence/i2/internal-0/README.md): 2728 passed / 1 platform skip / 1 live deselected, format 262 files, mypy 132 files |

### Wave 1 — backend verticals

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| I2.01 | done | `65cd0eb` | `78918d7` | todo: 34 tests |
| I2.02 | done | `909d7af` | `bb715a5` | todo: 39 tests |
| I2.03 | done | `e50b371` | `b2187ac` | todo: 96 planning tests |
| I2.04 | done | `7e80e8c` | `24840a3` | todo: 31 tests |
| I2.05 | done | `d49bc24` | `996527d` | todo: 22 tests |
| I3.01 | done | `d8ffd05` | `b28e970` | todo: 10 focused tests |
| I3.02 | done | `c4c93e5` | `bb55c57` | todo: 13 focused tests |
| I3.03 | done | `5508939` | `251219e` | todo: 14 new tests |
| I3.04 | done | `6ff4a23` | `8a35c70` | todo: 11 tests (25 with selection) |
| I3.05 | done | `ac88df8` | `39924fd` | todo: 20 tests |
| I3.06 | done | `7167444` | `6340179` | no card count recorded; receipt row 5 → 3043 passed (covers `tests/invariants/test_i3_session.py`) |
| I3.07 | done | `721c6cf` | `9adeb81` | todo: 29 new tests plus 37 pre-existing citation/lesson tests |
| I3.08 | done | `b31e1ae` | `cf3284c` | todo: 17 acceptance tests plus 73 related I3 tests |
| I3.10 | done | `e7e495c` | `38931a3` | todo: 15 tests |
| I3.11 | done | `8645ed2` | `15cc40b` | todo: 11 tests |
| SEARCH.01 | done | `a67eb2e` | `9caee4c` | todo: 52 offline tests |
| SEARCH.02 | done | `6b5a39c` | `81db2e7` | todo: 95 focused tests; no live fetch |
| I4.01 | done | `67fd2be` | `de9933d` | no card count recorded; receipt row 5 → 3043 passed (covers `tests/invariants/test_i4_attempts.py`) |
| I4.02 | done | `4f1068f` | `87d52a3` | todo: 26 tests; the formatter repair `0653393` follows the merge |
| I4.03 | done | `1d2bc7d` | `5691349` | todo: 37 tests, one per truth-table row |
| I4.04 | done | `8e50ee3` | `160da7a` | todo: 14 tests |
| I4.05 | done | `695cfe8` | `72bb885` | todo: 34 tests |

### Wave 2 — routes, transport and the remaining services

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| I2.06 | done | `94d47e8` | `18cc1e8` | todo: 44 tests |
| I3.09 | done | `7dead4e` | `9e53740` | todo: 23 tests |
| SEARCH.03 | done | `eb730e0` | `a61fcf3` | [search-demo.json](evidence/i2/cp13/search-demo.json): live, outcome `ready`, 2 queries, 18 discovered, 5 fetched, 3 selected, 5 captured, exact citation, 0 refusals; receipt row 5 covers `tests/invariants/test_i3_live_search.py` |
| SEARCH.04 | done | `5ceeb9d` | `6edab24` | todo: 49 focused tests (100 with the contract suite) |
| I4.06 | done | `04e5dfd` | `2470e01` | no card count recorded; receipt row 5 → 3043 passed (covers `tests/invariants/test_i4_export.py`) |
| I4.07 | done | `187c24e` | `ab497f9` | todo: 10 tests |
| I4.08 | done | `bd896ea` | `9bab7fa` | todo: 30 tests |
| I4.09 | done | `20479c5` | `63561e8` | todo: 18 tests (11 invariant, 7 API); the route-list assertion is updated in `e7d265f` |
| X.10a | done | `2cdf0a2` | `8fed423` | todo: 96 focused tests; full backend suite 2851 |
| X.10b | done | `85198a6` (backend) + `014f132` (client) | `33595ca` (backend) / `5d401ab` (client) | todo: `tests/api` 452, full suite 2857, `export-openapi --check` clean, `gen:api` no diff |
| X.11 | done | `66387e7` | `fbb5964` | todo: 25 tests |
| X.11-WIRE | done | `7a157c6` | `24a111b` | todo: 11 budget tests; full backend suite 2879 |
| Wave 2 close | done | `fcbcecb` | — | the commit records wave 2 complete; the mount/client proof is X.10b and the wire budget proof is X.11-WIRE |

### Wave 3 — web workspace

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| W.01 | done | `01f01e3` | `5f5a9e9` | todo: 16 tests; typecheck and lint clean |
| W.01b | done | `5b9a714` | `61e2d11` | todo: 21 plan tests; closes F-WEB-07 |
| W.02 | done | `1e0dd68` | `24c0924` | todo: 20 tests |
| W.03 | done | `d2f2cf6` | `3a7f25c` | todo: 15 tests |
| W.04 | done | `a0faced` + `70c1a4e` | `bcd6fc4` | todo: 35 notebook and upload tests; `70c1a4e` is the F-WEB-06 correction |
| W.04b | done | `ddb9e23` | `e7196db` | no card count recorded; receipt row 16 → 507 Vitest (notebook page) and row 18 → 36 Playwright (assessment step) |
| W.05 | done | `762b373` | `775c0ca` | todo: 22 tests |
| W.06 | done | `c3d2062` | `322c162` | todo: 28 tests |
| W.07 | done | `48a874f` | `1db41c3` | todo: 20 tests |
| W.08 | done | `3011ae5` | `a57189a` | todo: 28 tests |
| W.09 | done | `f3da3af` | `bf19279` | todo: 27 tests |
| W.10 | done | `8e84eb0` | `094c860` | todo: 55 route tests; full 482-test Vitest suite |
| W.11 | done | `c237683` | `0b3efe2` | todo: 24 settings tests |
| W.11b | done | `296a9f1` | `33847e2` | todo: 28 settings tests; the shell data-page assertion fix `13898bf` is a direct milestone commit, after which 16 shell tests and the whole 26-test browser suite passed |
| X.12 | done | `f0ebc17` | `d16160a` | todo: 143 focused backend tests and 13 isolation tests; OpenAPI, schema and migration checks clean; `gen:api` no diff; typecheck, lint and Pyright 0/0/0. The formatting follow-up `de18ffd` is a direct milestone commit |
| Wave 3 close | done | `9b01ee8` | — | the commit records the close: typecheck, lint and build clean, 482 Vitest and 26 Playwright at that point; the axe/keyboard half ran in G.03 (receipt row 18) |

### Wave 4 — golden journey, repairs and regression

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| G.01 | done | `9fa453a` (repaired `97f7068`) | `115f850` (`5e90b92`) | todo: 9 golden tests; `check-fixtures` clean over 3 scenarios; receipt row 6 → 22 passed with G.02 |
| G.02 | done | `13be8f6` + `1fd280f` + `7360b57` | `466fbf6` | todo: 70 passed (13 isolation + 57 security); receipt row 6 → 22 golden and isolation tests |
| G.03 | done | `d3f7032` (first pass `7483554`) | `be824dc` (`3ea81e8`) | todo: whole browser suite 36 tests and build green; axe 0 at every impact on all seven routes; keyboard-only pass; receipt row 18 → 36 in 3 files |
| G.04 | done | `b24cc37` | `e67b769` | [CP13 receipt](evidence/i2/cp13/regression-receipt.md) rows 1–27: backend 3043 passed / 1 platform skip / 1 deselected, invariant pair 22, Vitest 507, Playwright 36, every gate clean, `git diff --check` exit `0` |

#### Repairs and follow-ups

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| F-GOLDEN-01 | done | `5ba6f4d` | `2a1e36b` | no card count recorded; receipt row 5 → 3043 passed (covers `tests/api/test_i2_plans.py` and `tests/invariants/test_i2_plan_generation.py`) |
| F-GOLDEN-02 | done | `dfbd3df` | `6721c81` | no card count recorded; receipt row 5 → 3043 passed (covers the pack-lifecycle and notebook API modules) |
| F-GOLDEN-02-WIRE | done | `6c206e6` | `f3fa002` | no card count recorded; receipt row 5 → 3043 passed (covers the notebook API and composition-binding modules) |
| F-GOLDEN-03 | done | `ed4f194` | `f07699b` | todo: six tests; ADR-009 amended at `fa5d151` |
| F-GOLDEN-04 | done | `ecb6967` | `4a9aeec` | no card count recorded; receipt row 5 → 3043 passed (covers the asset suite); ADR-005 amendment at `6c67004` |
| F-GOLDEN-05 | done | `3a8fdc5` | `5f205c7` | no card count recorded; receipt row 5 → 3043 passed (covers the adapter and assessment API modules) |
| F-GOLDEN-06 | done | `ae14628` | `33e5af2` | no card count recorded; receipt row 5 → 3043 passed (covers the pack lifecycle and passage index) |
| F-GOLDEN-07 | done | `478d2ea` | `466fbf6` | receipt rows 5 and 6 → 3043 passed; 22 golden and isolation tests, both suites carrying the module |
| F-GOLDEN-08 | done | `3860aab` | `b901a2f` | no card count recorded; receipt row 5 → 3043 passed (covers the plan API module) |
| F-GOLDEN-09 | done | `298ff0b` | `0ee5d09` | no card count recorded; receipt rows 5 and 6 → 3043 passed; 22 passed |
| F-GOLDEN-10 | done | `97f7068` | `5e90b92` | todo G.01: 9 golden tests; receipt rows 5 and 6 → 3043 passed; 22 passed |
| F-PYRIGHT-01 | done | `b7e93cd` | `f9a30a3` | receipt row 21 → 0 errors, 0 warnings, 0 informations; receipt row 5 → 3043 passed at the milestone head |
| F-SEARCH-01 | done | `e19b440` | `497d2db` | todo: `uv run pytest tests/adapters/test_html_extractor.py -q` → 133 tests (95 baseline) |
| F-WEB-06 | done | `70c1a4e` | `bcd6fc4` | todo W.04: 35 notebook and upload tests; no lesson request before an explicit acceptance |
| F-WEB-07 | done | `5b9a714` | `61e2d11` | todo W.01b: 21 plan tests; the generate action is added |
| F-WEB-08 | done | `a71e83b` | `e4fe56b` | no card count recorded; receipt row 18 → 36 Playwright covers the review step; the first browser pass recorded 9 tests (`7483554`) |
| F-WEB-09a | done | `c935286` | `68c7344` | todo: 76 plan and isolation tests; 494 Vitest |
| F-WEB-09b | done | `f4d9162` | `946db64` | todo: 36 notebook tests; 505 Vitest |
| F-WEB-09c | done | `ef07d2d` | `8319b95` | no card count recorded; receipt row 16 → 507 Vitest and row 18 → 36 Playwright |
| F-WEB-10 | done | `7d63273` | `d316b72` | todo: 125 focused tests and `check-fixtures` clean; closes F-WEB-11 |
| F-WEB-13 | done | `c3531f6` | `84060a6` | fixed by F-WEB-14a; todo: 72 focused tests and 3043 backend tests |
| F-WEB-14a | done | `c3531f6` | `84060a6` | todo: 72 focused tests and 3043 backend tests; `export-openapi --check` clean; `gen:api` no further diff |
| F-WEB-14b | done | `2878231` | `d8cb17f` | todo: 50 tests; 507 Vitest |

### Wave 5 — live provider

| Card | Status | Commit | Merge | Evidence |
|---|---|---|---|---|
| LIVE.03 | done | `9cc3dc3` | `d2e4437` | todo: 38 tests; `optimize-prompts --help` states the $5.00 default; no live call |
| LIVE.04 | done | `e87713f` (+ `7cbc45b`) | `6fcc1dd` | [prompt-optimization report](evidence/i2/cp13/prompt-optimization-report.md): v1 6 of 9 at 19,201 micro-USD, v2 5 of 9 at 20,206; nothing promoted; cumulative 58,681 micro-USD inside the $5 cycle |
| LIVE.05 | done | `f204c5f` | `9a6ea72` | [live-provider investigation](evidence/i2/cp13/live-provider-investigation.md): 9 live calls, 7,713 micro-USD, 512–16,384 sweep; the large prompt returned empty visible content at every ceiling; 10 probe invariants and 25 mocked adapter tests. The ceiling decision record `f7361a4` is a direct milestone commit |
| LIVE.06 | done | `4674859` (+ the 65,536 change `e575ba8`) | `32ccd99` | [live-provider investigation](evidence/i2/cp13/live-provider-investigation.md) addendum and [second optimization report](evidence/i2/cp13/prompt-optimization-32768.json): Deploy accepted 32,768; the large prompt answered at 64,000 (`stop`, 1,760 visible characters) and 65,536 (`stop`, 1,651), so the earlier empty answers were budget-bound; the labelled rerun gave v1 8 of 9 at 26,757 micro-USD and v2 6 of 9 at 31,621, nothing promoted; card spend 64,266 micro-USD |

**LIVE.06 is in flight and merged nowhere.** It raises `DOCUMENTED_DEPLOY_MAX_OUTPUT_TOKENS` and
`MAX_EXTRACTION_OUTPUT_TOKENS` to the owner's 32,768 ceiling, proves the endpoint accepts the request
and re-runs the labelled set under a 100,000 micro-USD allowance; the [ADR-013](decisions/ADR-013-live-provider-budget-prompt-optimization.md)
amendment is the only record. The wave-5 checkpoint and CP13 stay unticked in the task list.

### Open findings carried out of I2–I4

These are open at `e67b769` and are restated with their consequences and sources in the
[current handoff](../tasks/handoff-i2-i4.md). The I1 residuals accepted at CP10 (F-40, F-35, F-36,
F-39, F-29/F-28, F-18, I1.33R, I1-F, F-10 and F-22) are listed there too; F-34 is closed by
CLEANUP-I1.

| ID | Finding | Status |
|---|---|---|
| F-WEB-01 | The readiness read publishes no requirement wording, per-row assessment method or inferred topics | open; the page renders the published fields and says so |
| F-WEB-02 | The plan summary publishes no per-week scheduled-minutes member | open; the page renders the document's committed table |
| F-WEB-03 | The planner's per-query rationale is unpublished | open; only the recorded query text is shown |
| F-WEB-04 | A stale refusal names neither the record that moved nor an uncovered objective's priority | open |
| F-WEB-05 | The progress read publishes only the next-action report, not completion, attempts, study time or skill state | open; named in the page's limitation panel |
| F-WEB-15 | Forcing research on an already-adequate pack bumps the pack version without a research run | recorded limit of the research-again flag |
| F-WEB-16 | The download is `journey-export-plan-v2.md` while the page copy says `obsidian.md` | open; the copy or the filename must be reconciled at CP13 |
| F-LIVE-02 | The pinned provider returns empty visible content at the completion ceiling for the largest planner and lesson prompts | closed by LIVE.06: every labelled planner and lesson case answers at 32,768, and the large synthetic prompt answers at the 64,000 and 65,536 ceilings; the remaining risk is cost, not correctness |
| Brave-key alias | The Brave credential is read from `ROLEWARD_SEARCH_API_KEY` only, never the plan §7.6 `BRAVE_API_KEY` alias | open; the settings change belongs to X.05/the search owner |
| Export privacy | The manifest is metadata-only and prints no locator, but a journey-private upload a pack linked to an objective can contribute its redacted title and publisher; no visibility check excludes private sources by kind | open dependency |
| Notebook version row | One `notebooks` row per journey plus an optimistic counter; a prior revision is named by `previous_version` rather than stored | recorded schema limit (I3.03) |
| Observation minting | Assessment observations are validated but not minted or persisted; only suspected observations and review notes are minted | open (X.10a) |
| Session-surface protocol | `record_exposure`/`start_turn` carry no session id although the path names one, so several active sessions are refused as ambiguous | open (X.10b) |
| F-WEB-12 | No route closes a study session and start-or-resume refuses a second active one per journey, so switching a taught activity answers `422 INVALID_DOCUMENT` | recorded residual; with one assessed activity the switch target disappears |
| F-LIVE-03 | The provider's completion budget is shared with its reasoning channel | closed by LIVE.06: the 64,000 and 65,536 ceilings return `stop` with visible content, so the empties were budget-bound |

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
| 2026-12-05 | Sign-in throttled, cookie origin-bound, journey races made replay-safe | `857f665`, `816e4ea`, `ea5cc7e` | `pytest -q` (768 passed, 1 skip), `pytest tests/security` (39 passed), 16 Playwright, ruff/format/mypy clean. One integration defect fixed forward: a racing test still sent the pre-rename cookie name |
| 2026-12-04 | H1 local auth merged; focused and full verification re-run in the integration worktree | `6558a77` (worker `2bfb049`) | `pytest tests/security tests/api/test_auth.py tests/persistence/test_migrations.py` (46 passed), `pytest -q` (673 passed, 1 platform skip), ruff/format/mypy/pyright clean, `alembic upgrade/check/downgrade/upgrade` clean, `check-migrations` 2 revisions clean, `export-schemas`/`export-openapi`/`check-fixtures`/`hash-pack` clean, typecheck/lint/55 unit/build/7 Playwright green |
| 2026-12-04 | H2 journeys merged; owner isolation, idempotency and the one-active rule re-run in the integration worktree | `5d78666` (worker `ecc8d3d`) | `pytest tests/api/test_journeys.py tests/invariants/test_journey_scope.py tests/persistence/test_journey_commit.py` (58 passed), `pytest -q` (730 passed, 1 skip; the only failure was the later-fixed H4 bundle copy), migration `0003` round-trip and `check-migrations` 3 revisions clean, foreign-vs-unknown bodies byte-identical, replay counts unchanged, two concurrent creates leave one row |
| 2026-12-04 | H4 data inventory and disclosure merged | `976342f` (worker `6dee839`) | 63 frontend unit, 10 Playwright with axe 0 on `/`, `/contracts`, `/settings/data`, typecheck/lint/build green; forbidden-phrase scan empty; `docs/decisions/` untouched by the worker |
| 2026-12-04 | M4 closed the bundle-copy and recorded maintenance gaps | `a5f409a` (worker `1ca1334`) | `pytest tests/security/test_secret_handling.py` (8 passed incl. the built-bundle test), `pytest -q` (731 passed, 1 skip), `tests` added to `frontend/tsconfig.json`, typecheck/lint/65 unit/build/10 Playwright green, `check-migrations` and `alembic check` clean at three revisions |
| 2026-12-04 | H3 session flow and journey form merged; unit, browser, accessibility and backend gates re-run | `032e045` (worker `354e2ea`) | 135 unit in 12 files, 16 Playwright with axe 0 at every impact on `/`, `/contracts`, `/settings/data`, `/signin`, `/register`, `/journey`; build 576.89 kB; backend 740 passed, 1 skip; bundle scan clean; request evidence shows CSRF and idempotency headers and a PATCH with `expected_version` after reload |
| 2026-12-04 | H5 local telemetry merged; allowlist, secret scan and full suite re-run | `5632412` (worker `a589f0a`) | `pytest tests/security/test_telemetry.py` (9 passed), `pytest -q` (740 passed, 1 skip), off mode writes no file or directory, every sink byte scanned after synthetic email/password/key/CSRF/title/id submission, ruff/format/mypy/pyright clean, schema/OpenAPI/migration/fixture/pack gates clean |
| 2026-12-05 | M5 corrected the data-page disclosure for the local telemetry sink | `091a236` (worker `760c813`) | 137 tests passed on that day, 16 Playwright with axe 0 on `/settings/data`, build clean, `pytest tests/security/test_secret_handling.py` 8 passed, no configuration or compliance term in the copy. F-18 later exposed six date-dependent journey failures; fixed in `627b9da`, now 141 |
| 2026-12-05 | M6 added the runnable API entry point and README run steps | `f7fd92e` (worker `4bbb039`) | `pytest tests/api/test_server_entry.py` 8 passed, `pytest -q` 748 passed / 1 skip, `python -m roleward.api --check` exit 0, ruff/format/mypy/pyright and drift gates clean |
| 2026-12-05 | CP6 scripted backend walkthrough over two real server processes and one SQLite file | `f7fd92e` | register 201 → empty list → create/read → restart → resume → logout/401 → sign-in/resume; B's list empty, B GET/PATCH A byte-identical 404; 24 telemetry records with exact allowlists and no synthetic value in any sink byte |
| 2026-12-05 | CP6 live browser walkthrough through the Vite proxy against the real API | `f7fd92e` | Chromium: register → create → autosave version 2 → reload resume → sign out → sign in → resume; console clean apart from the documented anonymous 401, no unexpected 4xx/5xx; screenshot `.orca/receipts/cp6-ui.png` |
| 2026-12-05 | M7 fixed the date-rollover rejection and restored the whole frontend suite | `627b9da` | `pytest`-side unchanged (748 passed, 1 skip); `npm run test -- --run` 141 passed / 12 files (was 6 failed / 131), typecheck and lint clean, build clean, 16 Playwright passed, axe unchanged |
| 2026-12-05 | S1-01 follow-up for A4, C1 and G1 restores workflow validation and the generated-client drift check | [Workflow](../.github/workflows/ci.yml) | `actionlint` 1.7.12 reproduced the invalid `runner` context and passed after the fix. `alembic upgrade head` and `alembic check` passed against the same temporary database. The client check exited 0 on clean output and 1 on drift. GitHub-hosted run pending |
| 2026-12-05 | H3 follow-up scopes private journey queries to the authenticated owner and removes the outgoing owner's cache when the session ends or changes | [Session regression](../frontend/src/features/auth/sessionFlow.test.tsx) | Reproduced the first account's saved form under the second account before the fix. Verified the loading and empty states after the switch and a fresh read when the first owner returned. 142 Vitest tests, 16 Playwright tests, typecheck, lint and build passed. |
| 2026-12-05 | CP7 approved; fresh I1 run `run_5455665ee918` bound; wave 1 dispatched on lanes A–C after fast-forward/reset to `1d1661f` | `1d1661f` | owner GO; `orca orchestration run-create`/`run-use`; lane HEADs verified at the approval commit |
| 2026-12-05 | Wave 1 merged and re-verified in the integration worktree; internal gate passed | `1278944`, `0c64750`, `307e9cc` | `pytest tests/persistence/test_migrations.py` 22 passed; `pytest tests/contract/test_i1_input_text.py` 35 passed; `pytest tests/invariants/test_i1_skill_seed.py` 20 passed; full suite **829 passed / 1 platform skip**; `ruff check`/`format --check`, `mypy` (63 files) and `npx pyright` (0 errors) clean |
| 2026-12-05 | Wave 2 merged and re-verified; source ingestion, URL boundary and parser pin closed the internal gate | `fe94a93`, `966a680`, `11feea0` | 27 source/scope tests, 52 URL tests, 7 parser tests; full suite **902 passed / 1 platform skip**; ruff, mypy (66 files), Pyright 0 errors, `check-migrations` and `verify` clean; `pypdf 7.2.0` pinned and recorded |
| 2026-12-05 | Wave 3 merged and re-verified; claim v2, extraction, PDF preview and the CP8 seed corrections closed the internal gate | `675db31`, `0a4baa6`, `e875e2b`, `f91c2dd` | 86 claim, 49 extraction and 68 PDF tests; full suite **1081 passed / 1 platform skip**; ruff, mypy (70 files), Pyright 0 errors, schema/migration/verify gates clean; ADR-004/005 amended at `d8496fb` |
| 2026-12-05 | Owner's `main` merge integrated; the reviewed S1 journey fixes, workflow and client drift checks came onto the I1 branch | `c224986` | Only `docs/backlog-status.md` conflicted (both evidence rows kept); `bf97bd3` is an ancestor; frontend typecheck/lint/148 unit/16 Playwright/build and `gen:api` clean |
| 2026-12-05 | Wave 4 merged; the main merge's two follow-ups fixed a stale v1 digest and a test-only Pyright import | `6f2b278`, `d5734aa`, `de96afe`, `6a7cfb1`, `9848851` | 14 schema, 18 job and 47 candidate tests; full suite **1166 passed / 1 platform skip**; ruff, mypy (72 files), Pyright 0 errors, schema/OpenAPI/migration/verify clean; CP8 pack at [`docs/evidence/i1/cp8/README.md`](evidence/i1/cp8/README.md) |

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
| F-09 | `frontend/tsconfig.json` includes only `src` and `vite.config.ts`, so `npm run typecheck` does not check `frontend/tests/e2e/**`; the Playwright specs are transpiled but never typechecked. | **Resolved** by M4 (`1ca1334`, merge `a5f409a`): `tests` is in the include list, the e2e specs typecheck under strict mode, and the frontend gates still pass (65 unit, 10 Playwright). |
| F-10 | The required Markdown stack pushes the main chunk to 539.72 kB, over Rollup's 500 kB advisory (baseline 359.28 kB). The build still exits 0 and CI does not gate on the advisory. | Recorded, not fixed: splitting the renderer into a lazy chunk or raising `build.chunkSizeWarningLimit` are both `vite.config.ts` changes (A3-owned) and neither is needed for I0. Measure and decide at the S4 rendering work, where highlighting and Mermaid would change the graph anyway. |
| F-11 | Sign-in had no rate limit or lockout: H1 verified every credential with no throttle. | **Resolved** by T1 (`9c59f8b`, merge `857f665`): per-address failure counting with `BUDGET_EXCEEDED`/429 and `Retry-After`, driven by typed `ROLEWARD_AUTH_*` settings (defaults: 5 failures per 15 minutes, 15-minute cooling-off), identical response for registered and unregistered addresses, counter cleared on success, clock injected for tests. Documented as per-process implementation defaults; S4-04 still owns a shared limiter. |
| F-12 | The session cookie was named `roleward_session` rather than `__Host-roleward_session`. | **Resolved** by T1 (`9c59f8b`, merge `857f665`): the cookie is `__Host-roleward_session` with `Secure`, `Path=/`, no `Domain`, `HttpOnly`, `SameSite=Lax`. Chromium accepts it on `http://localhost` (a secure context); a plain-HTTP deployment elsewhere would drop it, which is the correct failure mode for an origin-bound cookie. |
| F-13 | `backend/roleward/api/routes/__init__.py` still lists only `health`, `meta` and `dev_fixtures`, and `metadata.OWNERS` still carries the comment "Demo principal anchor"; H1's allowlist excluded both files. | **Resolved** by M4 (`1ca1334`, merge `a5f409a`): the router docstring names all five routers and the table comment reads "Principal anchor". |
| F-14 | H4's `/settings/data` page rendered the literal `ROLEWARD_DB_PATH`, so the built bundle contained the configuration term `ROLEWARD_` and the integration `tests/security/test_secret_handling.py` bundle test failed after H4 merged. H4's own run did not execute the backend bundle gate. | **Resolved** by M4 (`8c9bd30`, merge `a5f409a`): the copy names a server-side operator setting instead of the variable, and the component test now asserts all four configuration terms are absent. Lesson: any learner-facing copy change needs the backend bundle test as well as the frontend build. |
| F-15 | Two *concurrent* creates with the same idempotency key and body minted different journey identifiers before either committed, so the loser received `IDEMPOTENCY_CONFLICT` (409) instead of a replay. | **Resolved** by T2 (`0fcee97`, merge `ea5cc7e`): the loser catches the conflict, re-reads the stored receipt once within scope, verifies the request hash and returns the winner's journey and receipt. Different body with the same key is still a conflict; a foreign owner's key stays their own. |
| F-16 | A replayed journey create or update emitted the same domain telemetry event as the first commit. | **Resolved** by T2 (`0fcee97`, merge `ea5cc7e`): the service result carries a typed `replayed` flag, `emit_domain_event` skips the action event on a replay, and both route call sites pass it. Privacy was never affected — the event carries no content. |
| F-17 | No runnable API entry point existed: there was no `roleward.api.__main__`, no module-level app and no documented uvicorn command, so CP6's live login/logout/restart walkthrough could not run and the Vite proxy had no server on port 8000. | **Resolved** by M6 (`4bbb039`, merge `f7fd92e`): `python -m roleward.api` builds the app from validated settings, calls uvicorn with access logging disabled (the app owns the redacted access log), and `--check` constructs without binding. README documents migrate-then-run. |
| F-18 | The journey form applied the no-past-date rule to a resumed journey's own saved `starts_on`/`target_date`. Once the calendar advanced past the saved date, every edit failed client validation before a request, so six `JourneyPage` autosave/error tests failed deterministically from 2026-12-05; the earlier "135/137 unit passed" entries were true only on the day they ran. | **Resolved** by M7 (`627b9da`): validation exempts the exact saved start and target values while still refusing a newly chosen past date; four pure validation regressions added; frontend suite is **141 passed / 12 files**, 16 Playwright with axe 0. |
| F-19 | After a successful S1-03 create or autosave, in-app navigation could reopen an empty form or a previous version because the owner-scoped journey queries still held the pre-write data. | **Resolved** by updating the list and detail caches after either write. The resume regressions failed before the fix and passed after it. Component and Chromium coverage exercise both navigation paths, and a component test covers edits made during create. |
| F-20 | An S1-03 journey read could pair old constraints with a newer projection version. The editor could also take weekly hours from a stale list, letting autosave overwrite a concurrent edit. | **Resolved** by loading the immutable record version named by the owner-scoped projection and prefilling weekly hours from the detail. Both regressions failed before the fix and passed afterward. The API test verifies that a save from the older snapshot returns `409 STALE_VERSION` and preserves the concurrent edit. Backend 769 passed / 1 platform skip, Vitest 146 passed, Chromium 16 passed. |
| F-21 | An S1-03 retry returned the latest journey instead of the revision written under its key. | **Resolved** by reading the immutable revision named in the receipt. The API test replays both create and update after later edits and verifies the original bodies and unchanged row counts. |
| F-22 | S1-03 accepted unbounded journey horizons at the API. | **Resolved** by limiting both explicit durations and deadline-derived horizons to 104 weeks before creating the capacities. API tests verify the accepted boundary and typed validation errors. |
| F-23 | S1-03 assigned a full-week budget to a partial final week. | **Resolved** by capturing explicit final-week minutes, including zero. API and component tests cover entry, persistence and resume, and a scheduling test verifies that a zero-minute week cannot take activities. [Capacity decision](decisions/ADR-004-identity-scope-versioning-errors.md#journey-capacity-at-the-s1-03-boundary). |

The S1-03 review fixes passed 780 pytest tests with one Windows symlink skip, 148 Vitest tests and
16 Playwright tests. Ruff, mypy, TypeScript, ESLint, the Vite build, the schema and OpenAPI checks,
the generated client comparison and the three migration checksums also passed.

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
## I5 — goal layer, E0 evidence and beta readiness

Owner-authorised 2026-12-06, run `run_87954e335d58` across five lanes on `milestone-i5`. The card
ledger is [`tasks/todo.md`](../../tasks/todo.md); every row there names the merge commit and the gate
that proved it. This section is the milestone accounting and the residuals.

### Merged cards (merge commit)

- **Foundations:** X5.01 `d9c32de` · X5.02 `5b66e8c` · X5.03 `1c524a7` · X5.04 `b97d622` ·
  X5.05 `5d69255` · X5.06 `a9e93b3` · X5.07 `666f11b`.
- **Knowledge:** L5.01 `983ba5c` · L5.02 `64c004c` · L5.03 `74fdb2c` · L5.04 `7a38497`.
  **Parked:** L5.05 and L5.06 (F-I5-ASSETS-01).
- **Engine:** I5.01 `2674445` · I5.02 `a20ca0c` · I5.03 `9ed2d5d` · I5.04 `4d6b91f` ·
  I5.05 `ca10f2a` · I5.06 `8593cd2` · I5.07 `66c4fca` · I5.08 `9e1ad32` · I5.09 `48b0913` ·
  I5.10 `45d4f10` · I5.11 `98bd8fd` · I5.12 `e643576` · I5.13 `dadb41f` · I5.14 `7e45b05`.
- **Beta readiness:** B5.01 `4a6176f` · B5.02 `2d143de` · B5.03 `c24b4d3` · B5.04 `f941270` ·
  B5.05 `17d8d86` · B5.06 `7349fe6` · B5.07 `6722d96` · B5.08 `3388eef` · B5.09 `49d6804` ·
  B5.10 `93a919a` · B5.11 `ef4bb6f` · B5.12 `d24063c` · B5.13 `099b564`.
- **Web:** W5.01 `292b1ba` · W5.02 `b5b4ec3` · W5.03 `4b68fcd` · W5.04 `2f8e73a` ·
  W5.05 `a702d2d` · W5.06 `19fd7aa` · W5.07 `d85be96` · W5.08 `87986ac` · W5.09a `5045139` ·
  W5.09b `3206583` · W5.10 `7c11e94` · W5.11 `e0f9e1e` · W5.12 `d4da4ff` · W5.13 `b6a6ce3` ·
  W5.14 `ded4845`.
- **Golden, regression and the repair cards:** G5.01 `83538bb` · G5.02 `4dcc6a5` · G5.03 `0dc48f1` ·
  G5.04 `6ee7066` · F-PATH-SKIP-01 `b410c89` · F-GOLDEN-03 `c20f28e` · F-PATH-FILE-01 `411a765` ·
  F-WEB-A11Y-01 `2b1eaaf`.

### Gate at the final head

`docs/evidence/i5/cp14/regression.md` records the one-shell run: **3,779 backend passed, 1 platform
skip, 4 live-marked deselected**; ruff check and format clean (375 files); mypy 182 files; pyright
0/0/0; `check-migrations` (6 revisions), `export-schemas --check`, `export-openapi --check`,
`check-fixtures` and `verify` (on a fresh temporary database) clean; frontend typecheck, lint,
**734 Vitest in 46 files**, build (one pre-existing chunk advisory), `gen:api` with no diff; bundle
scan of the built `dist` with both CI patterns clean; **98 Playwright** passed.

### Evidence pack

`docs/evidence/i5/cp14/` — `baseline.md`, `grounding.json`/`.md`, `live-grounding.json`/`.md`,
`live-journey.json`/`.md`, `golden.md`, `browser-golden.md` with `screens/` and `manifest.json`,
`regression.md`, `story-screens/` (the owner-requested visual walk), and `release-readiness.md`.
`docs/evidence/i5/cp15/` — the backup drill and the operations pack.

### Residuals and open findings

- **F-I5-ASSETS-01 / F-I5-GOLDEN-02:** a project, new-stack or gameplay goal cannot reach a plan,
  because the scripted adapter selects by `(task, prompt_version, schema, call_index)` and the
  planner's context carries no goal identifier. L5.05 and L5.06 are parked on it; `gameplay-01` is
  undelivered. CP14 must state it.
- **F-I5-BENCH-01/-02:** the benchmark's aggregate rule disagrees with one pending label, and
  `citation.support` has no reviewed judgement, so it stays unmeasured.
- **Live:** the opt-in smoke recorded `provider_family: free` with `configured_family: brave` (no
  Brave credential present), 5,899 micro-USD and one search partial; the Brave arm is unproved. A
  1,500-token default completion ceiling truncates this model for some tasks (Q-I5-029).
- **Latent flakes, watched and not reproduced deterministically:** F-I5-05 (report writer, Windows),
  F-I5-06 (SkillProfileStep), F-I5-07 (GapEditor).
- **Local-only and owner-gated:** cloud hosting, TLS, domain, managed database, provider-side purge,
  backup expiry, the deployed scanner and real-data enablement. The local compose shape was proved
  without a Docker daemon, so no image was built.
- **CP14 and CP15 are owner reviews and remain open.** The matrix is in `tasks/todo.md` and
  `tasks/handoff-i5.md`.

## Guided setup and analysis UX (milestone-ux, 2026-12-08)

Owner-approved local experiment: guided setup advances on committed answers, the Goal and Analysis
Review flows share one step rail, and an analysis operation may publish an optional finish estimate.
Delivered and verified offline on `milestone-ux`; plan and card ledger in
[tasks/plan-ux.md](../tasks/plan-ux.md) and [tasks/todo-ux.md](../tasks/todo-ux.md).

- **Advancement (US-25, ADR-015 amendment):** a deliberate choice activation or a changed, valid
  answer committed on Enter or by leaving the field advances; traversal, defaults, hydration, Back
  and focus never do. Pending writes finish first; refusals keep the input and focus their error.
  The skills list and the journey create stay explicit. Browser evidence at 375 px and 1280 px,
  keyboard and touch, with exactly one journey create per intent:
  [docs/evidence/ux/onboarding-browser.md](evidence/ux/onboarding-browser.md).
- **Rail and motion:** one shared ordered rail with `aria-current`, non-colour state, 44 px targets
  and short 375 px labels, mounted on onboarding, Goal and Analysis Review. The View Transition
  path cross-fades the real outgoing DOM and the no-API path fades the incoming panel; reduced
  motion is immediate. Three real defects found in Chromium were fixed at source: the transition
  re-rendered the live panel and lost answers and destination focus; an unpaired
  `getSnapshotBeforeUpdate` failed the console gate; and a pre-selected saved input could not be
  committed from the keyboard, because a checked radio in a one-option group fires no activation
  event (each saved option now offers a native **Use this advert** / **Use this experience** button).
  The axe pass also found and fixed a WCAG 2.5.3 label-in-name defect on the rail's edit control.
- **Timing estimate (experimental):** optional UTC `estimated_finish_at` on an eligible active
  operation, derived from the persisted admitted instant and a versioned fingerprint-matched
  profile; absent for terminal, prior or unverifiable executions and for legacy documents. The
  client renders **Est. M:SS left**, pauses on reconnect, shows **Taking longer than expected** after
  expiry, and never renders a percentage. Calibration is offline and pure, with deterministic
  grouped splits, 20 training and 10 held-out samples, a 35% held-out median-absolute-error bound
  and a 65% late-share bound; the synthetic receipt is
  [docs/evidence/ux/timing-calibration.md](evidence/ux/timing-calibration.md).
- **Limitations, stated rather than closed:** no timing profile ships enabled for a live provider
  and no live calibration or effectiveness claim follows from scripted fixtures; live promotion
  needs its own review. The supported View Transition path currently plays the browser's default
  cross-fade because the component's motion properties do not inherit into the transition
  pseudo-element tree, so the 160–220 ms directional keyframes apply on the no-API path only. A
  queued attempt records no executed model or prompt pin, so the status route composes the
  fingerprint the deployment will record; an exact estimate for a two-way-overlap Review needs the
  executed strategy persisted on the admitted row later. ReviewStep's skills note still says the
  profile was saved when leaving the step even after **Skip skills** (outside that card's
  allowlist). Product live calls and spend were zero.

## Journey prompt variants (I5-02/E0, US-18, LIVE.07)

Candidate analyst v4, planner v3 and v4, and lesson materialiser v3 are available for evaluation.
Candidate analyst v4 reuses the validated synthetic `backend-01` scripted response. The planner
and lesson variants were evaluated live and carry no scripted recordings. Runtime prompt pins
remain on their earlier versions pending the held-out comparison required by ADR-013.

The isolated ten-pair evaluation (`abaza121/journey-eval`, `dc32490`) recorded 0/10 full passes.
Seven cases reached all 17 stages in the final pass with limited source packs and lessons. Three
stopped at job analysis with invalid output. The baseline, findings and receipts remain on that
branch. On `milestone-ux`, the focused prompt and golden journey suite passed all 74 tests, and
the fixture check was clean for all three scenarios.

## DeepSeek V4.1 Flash as the live default (ADR-013 amendment, D-19)

Live mode on an official Deploy endpoint now defaults to `deepseek-ai/deepseek-v4.1-flash-1017` with
a 300-second request timeout, and prices that model at Deploy's published $0.10 input, $0.35 output
and $0.003 cache-read rates per million tokens. Fixture mode stays the application default; another
endpoint or model still needs an explicit `ROLEWARD_LLM_MODEL`, and an explicit model or timeout
always wins over the default.

The measured basis is recorded in ADR-013: one synthetic `j02` job analysis passed, a resumed journey
committed every stage through `export` on the current prompts, and two of four held-out downstream
cases passed. The two failures (a lesson schema violation and an infeasible planner schedule) are
prompt work the optimization loop owns, and they are reported as failures rather than absorbed. The
GLM receipts and the 8-of-9 labelled baseline keep their recorded prices and stay historical.

DeepSeek refuses the native JSON-format request with HTTP 500 on Deploy and does not document the
`developer` message role, so the capability probe skips those two measurements for these aliases and
keeps measuring plain completion, `reasoning_effort` and streaming. Generated JSON still passes the
strict schema, business validation and the single bounded repair. The dev provider diagnostic now
measures the same route instead of a retired one.

## Relaxation workstream (2026-12-08)

Owner-directed workstream on `milestone-relax-restrictions`. It separates four *claim* rules, which
stay, from the costs the current rules impose on an unresolved gap, a suspicion, assisted practice
and a regenerated plan. Recorded as [ADR-017](decisions/ADR-017-relaxed-model-participation.md),
status `proposed`; all four decisions below are implemented on this branch, and the ADR's "Status of
the implementation" section is the record of what the code does for each one.

| Decision | What changes | What it preserves |
|---|---|---|
| 1. `validate` step for an `unknown` target | An `unknown` goal-gap target enters the path with a `validate` step ahead of the study chain | The step completes only on an unassisted accepted pass; an unresolved target stays `unknown` and falls through to study |
| 2. `suspected` gap classification | A sixth classification, reachable only from the `inferred_transfer` and `unknown` bases | It asserts nothing about coverage, is never evidence-backed, and the five existing classes keep their meaning and basis table |
| 3. `assisted_validated` demonstration tier | A hints-assisted record whose every required criterion was met may support `demonstrated` at a narrower stated scope, labelled assisted | A direct-solution record never may and a self-report never may; independence keeps the full scope; the runtime still computes the tier |
| 4. Taught objectives in the planner context | The planner prompt context gains the objectives existing lessons already covered, so a regenerated plan does not re-teach them | Context only: no evidence, no projection and no skill state changes; the runtime still owns the schedule |

Unchanged and non-negotiable: completion is not mastery, assistance is not independence, silence is
not absence, and a rubric is not frozen after it is read. ADR-017 also names the alternatives it
rejects — a completed activity promoting a skill state, assisted success counted as independent
demonstration, an absent CV skill classified as a confirmed gap, a rubric generated or amended after
the submitted answer is visible, and a model choosing the basis its own proposal rests on.

**Limitations, stated rather than closed.** The assisted tier is implemented in the contract and in
the eligibility gate, but no engine path mints it yet: evidence minted from an accepted evaluation
keeps the `independent` default, so a hints-assisted pass still cannot demonstrate until the runtime
decides which accepted evaluations earn the tier. The other three decisions are implemented end to
end — the leading `validate` step for an `unknown` target, the `suspected` classification reachable
from the gap analyst prompt and worded as a check in the review view, and the taught objectives the
planner context carries — and the ADR states each against the code rather than against the card
that delivered it.

## Change log

| Date | Change | Commits | Evidence |
|---|---|---|---|
| 2026-12-05 | ADR-008 card sequence recorded (I1.37–I1.40) and the stale docstrings corrected; I1.34's first dispatch cancelled with no commit | `7139893`, `594e63e` (worker `da97d1c`) | `pytest tests/api/test_i1_review.py tests/api/test_i1_inputs.py` 46 passed; ruff check/format clean (168 files); mypy clean (89 files); Pyright 0 errors; `export-openapi --check` and `export-schemas --check` clean |
| 2026-12-05 | Seed addendum merged; the frozen scenario's C# and distributed-systems surfaces become reachable | `e9faf5f` (merge `c4d0f59`) | 23 seed + 41 resolver + 26 fixture-research tests; full suite **1648 passed / 1 platform skip**; `export-schemas` and `export-openapi` `--check` clean; `check-fixtures` clean; ruff/format clean (168 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Start-up catalog seeding merged; a migrated process serves a reviewed vocabulary without a test seeding it | `f683ec4` (merge `5c2a105`) | 4 focused tests plus `tests/api` and `tests/persistence` 384 passed; full suite **1652 passed / 1 platform skip**; `check-migrations` clean (4 revisions); `export-openapi --check` clean; ruff/format clean (169 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Analyst proposals now carry validated canonical skills; the gap analyst card was created and is held by the dependency gate until the record mint lands | `a518085` (merge `0565a64`) | 157 focused tests; full suite **1665 passed / 1 platform skip**; `export-schemas`, `export-openapi` and `check-fixtures` clean; `check-migrations` clean; ruff/format clean (171 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Requirement and claim records now ride the analysis transaction; the gap analyst card that depends on them started | `29111be` (merge `199fc8a`) | 67 focused tests; full suite **1679 passed / 1 platform skip**; schema/OpenAPI/migration gates clean; ruff/format clean (172 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Gap classification moved to the model with a validating composer; the gap-start card was refreshed for the new contract and its stale dispatch cancelled | `c0a4a39` (merge `dbbd3f5`) | 203 focused tests; full suite **1702 passed / 1 platform skip**; schema/OpenAPI/fixture gates clean; ruff/format clean (174 files); mypy clean (90 files); Pyright 0 errors |
| 2026-12-05 | Gap start kind merged; the review page and golden journey cards were refreshed for ADR-008 and both started at max effort | `aa5ed24` (merge `962b641`) | 83 focused tests; full suite **1712 passed / 1 platform skip**; OpenAPI/schema clean; `gen:api` idempotent; frontend typecheck and 226 Vitest; ruff/format clean (174 files); mypy clean (90 files); Pyright 0 errors |
| 2026-12-05 | Job spans quote without identity, closing the defect the golden card found | `858e3fb` (merge `294a61c`) | 46 focused tests; full suite **1715 passed / 1 platform skip**; schema/OpenAPI `--check` clean with no artifact edit; ruff/format clean (174 files); mypy clean (90 files); Pyright 0 errors |
| 2026-12-05 | Reviewable gap records published; the review page gained its correction target and the golden journey restarted on the identity-free fixture | `098cfad` (merge `ce08805`) | 91 focused tests; full suite **1723 passed / 1 platform skip**; OpenAPI/schema clean; `gen:api` idempotent; frontend typecheck; ruff/format clean (175 files); mypy clean (90 files); Pyright 0 errors |
| 2026-12-05 | Review page and correction flow merged; the isolation and browser verification cards started on the two free lanes | `0635a76`, `f55e5c5` (merge `6b7baa6`) | frontend typecheck/lint/build clean; 14 focused, **240 Vitest**, 16 Playwright; backend bundle scan 8 passed serially after the build |
| 2026-12-05 | Golden scripted journey verified end to end through the mounted routes | `f42c803` (merge `03fd0f8`) | 7 golden tests; full suite **1730 passed / 1 platform skip**; `check-fixtures` clean; ruff/format clean (177 files); mypy clean (90 files); Pyright 0 errors |
| 2026-12-05 | Two-actor isolation proven across every published I1 boundary; the browser suite found three page defects, now being fixed | `3743947` (merge `8ffbce5`) | 64 focused tests; full suite **1739 passed / 1 platform skip**; ruff/format clean (178 files); mypy clean (90 files); Pyright 0 errors |
| 2026-12-05 | The three browser-found defects fixed; the suite re-runs on its own lane | `e5a4638` (merge `64ebd28`) | 53 focused, **243 Vitest**, typecheck/lint/build clean; bundle scan 8 passed after the build; Chromium 375 px at a 375 viewport, no horizontal scroll |
| 2026-12-05 | Browser journey merged; the CP9 and CP10 gate records assembled for owner sign-off | `b329a80`, `4f24bdc` (merge `acd7b9a`) | 10 journey / **26 browser** / 243 Vitest; typecheck, lint and build clean; bundle scan 8 after the build; every §3 command re-run in the integration tree (49, 148, 43, 113, 79, 30, 64, clean+7, 22+gates, 10+build+7) |
| 2026-12-05 | Owner signed CP9 and CP10; I1 is closed for exit with CLEANUP-I1 running | `a654057` | CP9 and CP10 records carry `Decision: passed`, date and accepted conditions; the eleven CP10 residuals and the §7 CP9 decisions are accepted as recorded |
| 2026-12-05 | Milestone cleanup merged: the surface modules lost their milestone prefix and F-34 closed; the tree is ready for the milestone PR | `def156b`, `4584e9d` (merge `251bd7f`) | full suite **1739 passed / 1 platform skip**; ruff/format clean (178 files); mypy 90; Pyright 0; OpenAPI `334b8dfb…` and generated client `9cc00957…` byte-identical; 243 Vitest, 26 Playwright, build and bundle scan clean |
| 2026-12-05 | I1 closed and the combined milestone opened: CP11 passed on the owner's signature with a green baseline and four synced lanes | `5b66e8c`, `b79a4eb`, `3f2a5b0` | backend **1739 passed / 1 platform skip**, ruff/format clean (178 files), mypy 90, Pyright 0; migrations 4 revisions, schema/OpenAPI/fixture gates clean, `verify` 3× pass, bundle scan 8; frontend typecheck/lint, **243 Vitest**, `gen:api` no diff, build 665.22 kB / 203.40 kB; four lanes at the integration head with recoverable backup refs |
| 2026-12-07 | I5 closed its card set: the goal layer is mounted, the path read files its first version, the three-goal browser and mounted journeys pass, and the regression receipt is recorded; CP14/CP15 remain owner reviews | `5045139`, `411a765`, `7c11e94`, `0dc48f1`, `6ee7066`, `83538bb` | **3,779 backend passed / 1 platform skip / 4 live deselected**; ruff/format clean (375 files), mypy 182, pyright 0; five drift gates and `verify` clean; **734 Vitest / 46 files**, **98 Playwright**, `gen:api` no diff, bundle scan clean |
| 2026-12-07 | Inference workstream's offline scope recorded: durable job/Review operations, spend hold/settlement, progress UI bound to the generated contract, v3 analyst prompts, classified repair diagnostics, and the analysis/learning/live-prompt receipts; the worker and two-way Review stay off, no live analysis comparison exists, and CP14/CP15 remain owner reviews | `bb65792`, `ee45cf5`, `d6cb159`, `01df60d`, `7bd9659` | backend **4155 passed / 1 platform skip / 4 deselected**, ruff/format clean (424 files), mypy 200, pyright 0; migrations 0007, schema/OpenAPI/fixture/`verify` gates clean; **890 Vitest**, **121 serial Playwright**, typecheck/lint/build and `gen:api` no diff; live disposition `unmeasured` in `docs/evidence/inference/offline-scope.md` |
| 2026-12-06 | Waves 5–7 closed at the merged head: the live gateway suite and live-smoke ran, the corpus reached the LKRES §10 target, P1 landed, and the gate was re-run after every merge | `f249cbb`, `919c98a`, `419b79a`, `1798263`, `0852108`, `2fa3a44`, `f610980`, `417c83f`, `58c7c44`, `0782f92`, `dd8d24b`, `cb9e8f3` (merge `d13b62a`) | backend **3085 passed / 1 platform skip / 1 deselected**; ruff/format clean (306 files), mypy 152, Pyright 0/0/0; migrations 5, schema/OpenAPI/fixture gates clean, `verify` 3/3; **536 Vitest / 32 files**, **57 Playwright**, build green, `gen:api` no diff; live gateway suite **1 passed**, `live-smoke` complete at 123 micro-USD; corpus **12 packs / 24 questions / 3 domains**, recall@5 **19/19**, support precision **26/78** recorded honestly as below target |
| 2026-12-07 | Learning revamp verified at its integration head: each plan §5 criterion maps to a receipt, every milestone gate passes on one clean tree, and the open items stay recorded rather than closed | `51494f0` | backend **4155 passed / 1 platform skip / 4 live deselected**, ruff/format clean (424 files), mypy 200, pyright 0; migrations 0007, schema/OpenAPI/fixture gates clean and `verify` 3/3 on a fresh database; frontend typecheck/lint, **890 Vitest / 55 files**, build and `gen:api` no diff, **121 serial Playwright**, bundle scan clean; LR-18 parked on ADR-016, Q-LR-007 open, CP14/CP15 open owner reviews, no live analysis comparison — receipt `docs/evidence/learning-revamp/verification.md` |
| 2026-12-08 | Guided setup and analysis UX delivered on `milestone-ux`: committed-answer advancement, one shared rail on three flows, contextual source-save motion, offline timing calibration, an optional server-side finish estimate, and Chromium verification at both widths; the View Transition answer-loss and lifecycle defects were found in the browser and fixed at source | `28ff844` (plus the card merges recorded in `tasks/todo-ux.md`) | backend **4252 passed / 1 platform skip / 4 live deselected**, ruff and mypy clean on touched modules, OpenAPI/schema/migration/fixture `--check` clean; frontend **1010 Vitest / 58 files**, typecheck/lint/build clean; **131 Playwright legs passed serially** in the integration tree, including i5-mobile 12/12, i5-journey 9/9 and infer-progress 20/20; zero live product calls and zero spend |
