# CP10 — I1 exit

Gate: plan §3, "I1 exit criteria" — every acceptance command run offline in the integration tree, from
a clean checkout of `milestone-I1`, with fixture mode, the pytest network guard, no credentials and
loopback only for the browser suite.

**Status: passed 2026-12-05 at `acd7b9a` — owner sign-off recorded.** Nothing here is a pass
until the owner signs the block at the end. CP9's record ([gate.md](../cp9/gate.md)) covers the
analysis, mapping, review and provenance half; this pack covers the ten §3 rows plus the wave-14
evidence the plan names.

Working tree clean (`git status --porcelain` empty), one branch, no uncommitted work.

## §3 criteria

| # | Criterion | Command | Result |
|---|---|---|---|
| 1 | Inputs are immutable and spans exact | `pytest tests/contract/test_i1_input_text.py tests/persistence/test_i1_sources.py -q` | **49 passed** — CRLF/lone-CR normalised once, Unicode and astral offsets agree with the stored snapshot, re-ingest returns the stored receipt, a changed text mints a new source and a second version is the typed refusal |
| 2 | URL and PDF inputs fail safely | `pytest tests/adapters/test_i1_job_url.py tests/adapters/test_i1_pdf_preview.py tests/api/test_i1_inputs.py -q` | **148 passed** — schemes, credentials, redirects to private addresses and oversize refused before a hop; 415 before the parser; scan verdict before parse; failed preview commits nothing and the draft survives with paste |
| 3 | Extraction is strict and bounded | `pytest tests/adapters/test_i1_extraction.py tests/adapters/test_i1_prompt_assets.py -q` | **43 passed** — unknown fields and false or foreign spans reject, one repair can succeed, a second invalid response records a failure and creates no analysis; v1 and v2 analyst assets resolve |
| 4 | Ambiguity stays unresolved | `pytest tests/invariants/test_i1_resolver.py tests/invariants/test_i1_graph_changes.py tests/invariants/test_i1_fixture_research.py -q` | **113 passed** — bare `DI` reports both owners, unfamiliar and private topics defer or refuse, invalid graph changes are denied atomically |
| 5 | Gap evidence and uncertainty stay visible | `pytest tests/invariants/test_i1_gap_analysis.py tests/invariants/test_i1_golden.py -q` | **79 passed** — the four bases are distinct, omission is unknown, transfer is scoped and never mastery; the composer refuses a documented finding with no source-backed claim and a transfer without a scope |
| 6 | Corrections preserve history | `pytest tests/invariants/test_i1_review_versions.py tests/invariants/test_i1_golden.py -q` | **30 passed** — corrections create monotonic versions, a stale expected version is `409` with both versions and no write, a replay writes no second version, and prior references stay valid after a restart |
| 7 | Two actors cannot access each other's job/CV content | `pytest tests/invariants/test_i1_isolation.py tests/invariants/test_scope_isolation.py tests/security -q` | **64 passed** — 39 HTTP refusals and 19 store probes byte-identical to unknown identifiers, 58 own-access pairs unchanged, row counts unchanged after every probe, no synthetic content in 204 log records |
| 8 | Synthetic clean-clone replay | `python -m roleward.dev check-fixtures && pytest tests/invariants/test_i1_golden.py -q` | **clean, 2 scenarios** and **7 passed** — frozen manifests hash-clean; the golden journey consumes only the synthetic fixture through the real app |
| 9 | Migrations and contracts are reproducible | `pytest tests/persistence/test_migrations.py -q && check-migrations && export-schemas --check && export-openapi --check`, then `npm run gen:api && git diff --exit-code -- src/api/generated.d.ts` | **22 passed**, `check-migrations` clean (4 revisions), schema and OpenAPI `--check` clean, `gen:api` idempotent with **no diff**; `dev verify` reports migration, stale-version and double-replay **pass** |
| 10 | Review works through the web journey | `npm run test:e2e -- tests/e2e/i1-journey.spec.ts && npm run build` and `pytest tests/invariants/test_i1_golden.py -q` | **10 passed** browser journey, **build clean** (665.22 kB / 203.40 kB gzip, one pre-existing chunk-size advisory), **7 passed** golden; the real fixture API suite proves persistence and scope behind the stubbed UX |

## Full regression at the gate

| Surface | Command | Result |
|---|---|---|
| Backend | `uv run pytest -q` | **1739 passed, 1 platform skip** (Windows cannot create a symlink for one fixture test) |
| Lint and format | `uv run ruff check . && uv run ruff format --check .` | clean (178 files) |
| Types | `uv run mypy` | clean, 90 files |
| Types (repo) | `npx --no-install pyright` | 0 errors, 0 warnings |
| Frontend unit | `npm run test -- --run` | **243 passed** |
| Frontend types and lint | `npm run typecheck && npm run lint` | clean |
| Build | `npm run build` | clean |
| Browser | `npx playwright test` | **26 passed** (16 shell + 10 I1 journey) |
| Bundle secret scan | `uv run pytest tests/security/test_secret_handling.py -q` | **8 passed**, run serially after the build |

## Wave-14 evidence

- **Two-actor denial.** I1.35: two accounts, two journeys, actor A's complete material (inputs, preview
  lineage, snapshots, job/candidate/gaps runs, the minted requirement/claim/gap records, the reviewed
  versions, the profile and the gap review GET/PUT). Every foreign request equals the unknown-identifier
  response in status, body bytes and headers; the cross-oracle cases prove a caller cannot learn
  *which* identifier was wrong; nothing is written on denial; every own-access read is unchanged.
- **Telemetry.** 204 structured records over the isolation run carry no synthetic job, CV, PDF or
  rationale fragment and no whole identifier set; the sink stays off by default and a sink failure
  never fails a request; the secret-handling suite scans every documented route in both feature-flag
  states, the settings renderings, the committed OpenAPI export and the built bundle.
- **Browser keyboard, mobile and axe.** I1.36R: the journey is completed with the keyboard alone, the
  review page is reached through the shell's link and the journey page's review link (not by typing an
  address), focus lands on the alert on error, a 375×667 viewport measures 375 px with no horizontal
  scroll and every control inside it, and axe reports **0 serious or critical** and **0 lower-impact**
  violations in the default, empty, needs-input and error states.
- **Fixture API walkthrough.** I1.34R2 runs the real factory over a temporary migrated SQLite file and
  walks register → sign in → journey → ingest job and CV → analyse both → `kind: gaps` → gaps read →
  review read → correct → replay → restart. No mock of the app's own wiring; the scripted gateway is the
  only model.

## Effort

Plan §12 estimated **150 h** for I1. The ledger records **35 card rows totalling 142 plan hours and
16.9 actual hours**, where an actual is wall-clock agent time between dispatch and the worker's commit,
not human-equivalent effort, and four lanes ran in parallel so per-card wall-clock sums past elapsed
time. The variance is recorded per card, not asserted here: the implementation is mostly small,
specified slices against a gate that ran on every merge.

## Residuals and limitations carried out of I1

| ID | Residual |
|---|---|
| F-40 | The frozen gold annotation for the span-739 requirement names `skill:http-api-reliability` (v1: `skill:rest-api-design`); neither id exists in the reviewed seed, whose nearest entry is `skill:rest-resource-modelling`. That mapping disagreement is pre-catalog annotation debt, not a model error. The same requirement is `uncertain` under the quoted-wording rule and `essential` in the gold. Neither side was edited |
| F-35 | The negative retry/rate-limit/on-call statement maps to `skill:http-retry-with-backoff`, the only entry naming retry handling; the claim stays `unknown` |
| F-36 | `CompetencyClaim.asserted_level` is required free text while a CV may state no level; one honest sentence is recorded |
| F-39 | A gap run stranded after its analysis and re-rendered mints a fresh record set (no run link on the record); duplicate pending records after a crash, never dangling ones |
| F-29 / F-28 | Candidate analysis has no HTTP read path (content is read through status, requirements and gaps); `GapAnalysis` carries no `evidence_refs`, so accepted-evidence lineage is not stored in the reviewed record |
| F-18 | The `analysis_reviewed` journey milestone is not appended (Engine Spec 3.4 names it; the projection was outside the card's allowlist) |
| F-34 | One stale sentence at `api/i1_review.py:8`; scheduled with CLEANUP-I1 |
| I1.33R | `CorrectionForm`'s own reload keeps the caller-supplied profile version; a concurrent profile change needs the mapping reopened |
| I1-F (I1.17) | A genuine concurrent pair of identical ingests can still return `IDEMPOTENCY_CONFLICT` rather than replay |
| F-10 | The Markdown stack keeps the main chunk over Rollup's 500 kB advisory (665 kB total build, 203 kB gzip) |
| F-22 (upstream) | Journey horizons are capped at 104 weeks; unchanged by I1 |

Operational limits outside I1 are listed in the CP9 record §6 and remain: fixture URL transport,
non-operational PDF scanning, no live research or provider, single-process SQLite, local telemetry
delivery, policy-only retention, one real-process walkthrough.

## Sign-off

| Field | Value |
|---|---|
| Gate | CP10 — I1 exit |
| Reviewer | owner |
| Decision | **passed** |
| Date | 2026-12-05 |
| Conditions | none. The eleven residuals in the table are accepted as recorded. CLEANUP-I1 runs after this gate and is not part of it; the milestone PR is raised by the owner |

To sign: record `passed` (or `passed with conditions`), name any condition that must hold before
milestone close, and confirm the residuals above are accepted as recorded rather than silently carried.
CLEANUP-I1 (module rename) is scheduled after this gate and is not part of it.
