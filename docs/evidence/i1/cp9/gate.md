# CP9 — mounted analysis and review contracts, gap basis and private provenance

Gate for the wave-11 checkpoint: *"Mounted analysis/review OpenAPI/TS drift clean, gap basis states and
private provenance reviewed, signed-off record of remaining operational acquisition limits."*

**Status: passed 2026-12-05 — owner sign-off recorded.** Nothing in this record is a pass
until the owner signs the block at the end. Two pre-reviews fed it —
[the input-boundary review](README.md) and [the gap and provenance review](gap-review.md) — and every
blocker they raised is closed below or explicitly carried as an operational limit.

Head the evidence was produced at: `8811fe6` (`milestone-I1`). Backend suite **1739 passed / 1 platform
skip**; frontend **243 Vitest**, typecheck/lint/build clean; Playwright 26 after the browser re-run;
`export-openapi --check`, `export-schemas --check`, `check-fixtures` and `check-migrations` clean;
mypy 90 files, Pyright 0 errors.

## 1. The mounted contract is the product's contract — pass

| Check | Evidence |
|---|---|
| Six analysis paths and both review paths are mounted in every environment | `test_i1_analysis_registration.py` mounts the real factory per environment; `routes/__init__.py` and the review router docstring state the mounted truth |
| The published document and the generated client are the real exports | `export-openapi --check` clean with no artifact edit; `npm run gen:api` idempotent (`git diff --exit-code -- src/api/generated.d.ts`); the registration test re-exports the running app and compares |
| Unauthenticated access is refused before anything else | registration and service tests: 401 without a session on every path; the review route's `403`/`409` responses are published |
| Foreign and unknown identifiers are indistinguishable | I1.35: 39 HTTP comparisons, identical status, body bytes and headers |
| The start body publishes what each kind reads | `kind`, `source_id`, `job_run_id`, `candidate_run_id`, `schema_version`, with `kind` the only required member |

## 2. The four gap bases are real, and nothing claims mastery — pass

The golden journey (I1.34R2, `backend/tests/invariants/test_i1_golden.py`) runs the frozen scenario
through the mounted routes and asserts, per requirement:

| Requirement | Span | Basis → classification | What it proves |
|---|---|---|---|
| C# experience required | `799–821` exact | `documented` → `supported` | a source-backed claim documents it |
| Distributed systems desirable | `1017–1065` exact | `inferred_transfer` → `transferable_needs_validation`, with a stated scope | a hypothesis, scoped, never promoted |
| HTTP API design | `739–796` exact | `self_reported` → `confirmed_learning_gap` | the learner's own words stay self-reported |
| API idempotency (inferred) | no span | `unknown` → `unknown` | omission is unknown, not a silent default |

The composer (I1.40) refuses any basis/classification pair outside the contract tables, refuses a
documented finding with no source-backed claim, refuses a transfer without a scope, and has **no**
mastery, readiness, proficiency, score or hiring-probability field: the proposal schema has no such
field and the greeting is refused rather than dropped. `test_i1_gap_record.py` and the rewritten
`test_i1_gap_analysis.py` hold the matrix.

## 3. Private provenance is scoped, versioned and exact — pass

| Property | Evidence |
|---|---|
| Every record is owner- and journey-scoped, and a denial is the unknown-identifier response | I1.35: 19 store comparisons plus the HTTP matrix; 58 own-access pairs byte-identical |
| Records are immutable and versioned; a review creates a version and never overwrites | I1.24/I1.42: correction yields gap v2 + profile v1 with v1 still readable as history; replay writes no second version |
| Requirement, claim and gap records are minted by the application inside the run's transaction | I1.39/I1.42 rollback proofs: a conflicting derived record leaves a failed run with no record row |
| Spans are the stored slices, re-derived, never the model's text | job and candidate proposals quote offsets and excerpt only (I1.43 removed the last identifier); the audit re-derives every slice |
| The catalog version is pinned on every mapping and gap run | run pins carry it; a catalog that moved under the pin is a refusal, not a re-map |
| No synthetic content reaches logs or telemetry | I1.35: 204 structured records carry no synthetic fragment and no whole identifier set; the bundle scan and secret-handling suite stay green |

## 4. ADR-008 — the model proposes, the application validates, persists and reviews — pass

- The Job and Candidate analysts return a canonical **slug** plus rationale; the application validates
  membership against the pinned catalog version and supplies every identifier, version and span
  (I1.38, I1.43).
- The Gap Analyst classifies every pinned requirement by **call-local reference**; the composer fills
  identifiers, versions, spans, the requirement's validated skill and the mapping edge (I1.40).
- One repair is proven through the fixture manifest for all three tasks, and the failure path stores a
  failed run with no analysis (I1.38, I1.40).
- The model never mints an identifier: the job proposal lost its last one in I1.43.

## 5. What is reviewed, and what a review writes — pass

A gaps start mints one `GapAnalysis` per finding, `pending_review`, and publishes `gap_id`/`gap_version`
(I1.42). The review route applies confirm/correct/remove against expected versions, records the
learner's reason on a profile version, answers a stale request with `409` and both versions, and the
page shows that state without resubmitting (I1.33R). The review is what makes a mapping authoritative;
the model's proposal never is.

## 6. Operational limits — signed-off list

These are outside I1 by plan and are stated here so the owner signs a known scope:

1. **URL transport is fixture-only.** `I1-01/S2-01` own real network transport; this build refuses
   anything but the frozen fixture locator and opens no socket.
2. **PDF scanning is not operational.** The scan gate exists and fails closed outside the approved
   synthetic fixture path; `pypdf 7.2.0` is pinned, but adversarial documents beyond the fixtures
   (recursion, decompression bombs, library resource limits) are not proven.
3. **No live research or provider.** Acquisition and the model are scripted fixtures; the live adapter
   stays `I5-02/E0`. Two prompt versions are composed in one service (analyst + gap), one gateway per
   version (F-37).
4. **Single-process SQLite.** WAL, a bounded busy timeout and short write transactions, but no
   multi-process deployment claim.
5. **Telemetry and audit delivery.** A local JSONL sink selected by an environment variable, off by
   default; a deployed process's log delivery is not configured by this repository.
6. **Retention and deletion.** ADR-007's 90/30/14-day retention is policy, not enforced; no export or
   deletion control exists (D-3…D-7 remain open from CP6).
7. **One process real-app walkthrough only.** The fixture API walkthrough at CP10 runs a real process
   over a temporary file; no hosted deployment is exercised.

## 7. Review items the owner should decide or accept

| ID | Item | Recommendation |
|---|---|---|
| F-40 | The frozen gold annotation maps the span-739 requirement to `skill:http-api-reliability` (and v1 to `skill:rest-api-design`); **neither id exists in the reviewed seed**, whose nearest entry is `skill:rest-resource-modelling`, which the model chose. The same requirement is `uncertain` under the analyst's quoted-wording rule and `essential` in the gold | Accept the model's mapping and record the annotation as pre-catalog debt, or restate the expectation; do not re-hash the frozen fixture at the end of the milestone |
| F-35 | The negative statement about retry handling/rate limits/on-call maps to `skill:http-retry-with-backoff` because it is the only entry naming retry handling; the claim stays `unknown` and the rationale quotes the text | Accept as recorded, or amend the seed alias |
| F-36 | `CompetencyClaim.asserted_level` is required free text while the CV states no level for some claims; the record carries one honest sentence | Accept, or make the field optional in a later contract revision |
| F-39 | A gap run stranded after its analysis and re-rendered mints a fresh record set (no run link on the record) | Accept; the residual is duplicate pending records after a crash, never dangling ones |
| F-29 | Candidate analysis has no HTTP read path; its content is read through status, requirements and gaps | Accept for I1 or schedule a candidate read |
| F-28 | `GapAnalysis` carries no `evidence_refs`; accepted-evidence lineage is not stored in the reviewed record | Accept and state it |
| F-18 | The `analysis_reviewed` journey milestone is not appended (Engine Spec 3.4 names it; the projection was outside the card's allowlist) | Schedule with the journey projection work |
| F-34 | `api/i1_review.py:8` still says nothing mounts a route | One-sentence fix in CLEANUP-I1 |

## Sign-off

| Field | Value |
|---|---|
| Gate | CP9 — analysis/review contracts, gap basis, private provenance, operational limits |
| Reviewer | owner |
| Decision | **passed** |
| Date | 2026-12-05 |
| Conditions | none. The operational limits in §6 are accepted as I1's scope. The decisions in §7 are accepted as recorded: F-40 accepted with the frozen annotation recorded as pre-catalog debt (the reviewed catalog remains the mapping authority), F-35 accepted as the recorded weakest mapping, F-36 accepted with the pinned sentence, F-39 accepted with the duplicate-after-crash residual, F-29 and F-28 accepted for I1, F-18 carried to the journey projection work, F-34 scheduled with CLEANUP-I1 |

To sign: replace the decision with `passed` (or `passed with conditions`), state any condition that
must hold at CP10, and confirm the operational-limits list in §6 and the choices in §7. The evidence
commands and the two pre-reviews are cited above; nothing here is a substitute for the full §3 table,
which CP10 assembles.
