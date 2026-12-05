# Backlog status — I0, S1 and I1

Plan: [tasks/plan.md](../tasks/plan.md) · Task list: [tasks/todo.md](../tasks/todo.md) · Decisions:
[docs/decisions/index.md](decisions/index.md) · Last evidence: **CP8 passed 2026-12-05** — the owner is the seed reviewer and accepted the corrected seed; wave 4 is closed and wave 5 is authorised under the revised four-lane schedule.

This file is the single accounting source for milestone **I0** (tasks A–G, reported under backlog IDs
I0-01…03, L0-01 and S1-01), the following **S1 completion** (tasks H1–H5, backlog S1-02…05) and
**I1** (cards I1.nn, accounting IDs I1-01…05 and S2-01…05). It records status, the commit that carries
the evidence, and the command that produced it. A task is `done` only after its acceptance passes in
the integration worktree (`milestone-I0` for I0/S1, `milestone-I1` for I1), not merely when a worker
reports success.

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

### CP6 evidence (assembled 2026-12-05; the owner gate is still open)

| # | Criterion | Evidence | Result |
|---|---|---|---|
| 1 | Secure empty journey survives login/logout/restart | Real-process script: register → empty list → create → read → stop the server and start a new process over the same SQLite file → same cookie resumes the journey → logout → old cookie 401 → sign-in → access restored. Live Chromium run against the Vite proxy repeated register → create → autosave v2 → reload/resume → sign-out → sign-in/resume with no console error and no unexpected 4xx/5xx | **pass** |
| 2 | Two-user denial proven | In the same real-process run: B's list is empty, A's list has one, and B's GET and PATCH of A's id are byte-identical to the unknown-id 404 (`NOT_FOUND`) on both methods. The API and invariant suites add 36 journey API and 9 journey-scope tests | **pass** |
| 3 | Privacy inventory signed | `docs/privacy/sign-off-checklist.md` records **D-1 answered 2026-12-05**: journey content 90 days, telemetry 30 days, backups 14 days confirmed as approved policy, with [ADR-007](../decisions/ADR-007-data-inventory-and-retention.md) now `accepted`. **D-2 answered 2026-12-05** (provider terms reviewed; no provider is contacted by this build). D-3 provider-retention assumption, D-4/D-5 deletion/export (controls do not exist yet), D-6 telemetry review and D-7 log/account retention remain **open** | **partial** — retention policy signed; the remaining decisions and the no-real-data rule keep criterion 3 from passing in full |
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

**Module naming convention, 2026-12-05.** New surface that an I1 card introduced carries an
`i1_` prefix (`api/i1_analysis.py`, `i1_intake.py`, `i1_review.py`, the matching routers and the
`test_i1_*` modules), so a milestone's new files are visible in review and an allowlist can name
them unambiguously. The prefix is a milestone marker, not a version or a subsystem name: in the
tests it is card provenance and stays, while in the production modules it ages badly because
`i1_analysis.py` is the product's analysis API rather than a milestone artifact. Renaming those
modules to subsystem names is deferred to the **CLEANUP-I1** card after I1.36, because I1.39 and
I1.40 hold `api/i1_analysis.py` in their allowlists and a rename mid-flight would invalidate
them and collide with the live lanes.

**Worker settings, 2026-12-05 (owner).** New workers launch as `pi` on
`opencode-go/deepseek-v4.1-flash` with `--effort max`, raised from `high`. Workers already running
keep the effort they started with, so I1.40 finished its dispatch at `high`; every card started
after this note runs at `max`. The setting is recorded in `.orca/state.json` under
`i1.workerSettings`, with the three changes of the day in `i1.workerEffortHistory`.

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
| F-15 | Two *concurrent* creates with the same idempotency key and body minted different journey identifiers before either committed, so the loser received `IDEMPOTENCY_CONFLICT` (409) instead of a replay. | **Resolved** by T2 (`0fcee97`, merge `ea5cc7e`): the loser catches the conflict, re-reads the stored receipt once within scope, verifies the request hash and returns the winner's journey and receipt. Different body with the same key is still a conflict; a foreign owner's key stays their own. |orth a decision (key-derived identifier or a pre-commit reservation) before a client retries creates aggressively or a background worker retries them automatically. |
| F-16 | A replayed journey create or update emitted the same domain telemetry event as the first commit. | **Resolved** by T2 (`0fcee97`, merge `ea5cc7e`): the service result carries a typed `replayed` flag, `emit_domain_event` skips the action event on a replay, and both route call sites pass it. Privacy was never affected — the event carries no content. |y flag on the service result when telemetry is consumed for measurement, before any dashboard or budget uses these counts. |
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
| 2026-12-05 | ADR-008 card sequence recorded (I1.37–I1.40) and the stale docstrings corrected; I1.34's first dispatch cancelled with no commit | `7139893`, `594e63e` (worker `da97d1c`) | `pytest tests/api/test_i1_review.py tests/api/test_i1_inputs.py` 46 passed; ruff check/format clean (168 files); mypy clean (89 files); Pyright 0 errors; `export-openapi --check` and `export-schemas --check` clean |
| 2026-12-05 | Seed addendum merged; the frozen scenario's C# and distributed-systems surfaces become reachable | `e9faf5f` (merge `c4d0f59`) | 23 seed + 41 resolver + 26 fixture-research tests; full suite **1648 passed / 1 platform skip**; `export-schemas` and `export-openapi` `--check` clean; `check-fixtures` clean; ruff/format clean (168 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Start-up catalog seeding merged; a migrated process serves a reviewed vocabulary without a test seeding it | `f683ec4` (merge `5c2a105`) | 4 focused tests plus `tests/api` and `tests/persistence` 384 passed; full suite **1652 passed / 1 platform skip**; `check-migrations` clean (4 revisions); `export-openapi --check` clean; ruff/format clean (169 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Analyst proposals now carry validated canonical skills; the gap analyst card was created and is held by the dependency gate until the record mint lands | `a518085` (merge `0565a64`) | 157 focused tests; full suite **1665 passed / 1 platform skip**; `export-schemas`, `export-openapi` and `check-fixtures` clean; `check-migrations` clean; ruff/format clean (171 files); mypy clean (89 files); Pyright 0 errors |
| 2026-12-05 | Requirement and claim records now ride the analysis transaction; the gap analyst card that depends on them started | `29111be` (merge `199fc8a`) | 67 focused tests; full suite **1679 passed / 1 platform skip**; schema/OpenAPI/migration gates clean; ruff/format clean (172 files); mypy clean (89 files); Pyright 0 errors |
