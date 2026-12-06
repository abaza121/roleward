# Internal 0 — foundation gate

Gate: plan §8 wave 0 and the brief's Internal 0 ("contracts/migration/catalogue/assets/corpus/runner/
live adapter and ledger"). Run offline from the integration worktree, synthetic data only.

**Status: passed 2026-12-05** at the receipt commit named below. Recorded by the orchestrator from the
integration tree, not from a worker's report.

## Criteria

| Criterion | Evidence | Result |
|---|---|---|
| Contracts frozen and exported | 50 additive `schema/v3` documents; `export-schemas --check` clean; every v1/v2 byte identical | **pass** |
| Migration round-trip | `check-migrations` clean over **5** revisions; `verify` reports migration `0005`→head, stale version and double replay each **pass** | **pass** |
| Operation catalogue registered | 16 operations with strict payload/result models and one composition seam (`X.05`) | **pass** |
| Scripted assets hash-clean | six task families, 22 files, 16 additive manifest entries; `check-fixtures` clean over **3** scenarios | **pass** |
| Objective corpus present | four packs, fifteen exact passages, eight labelled questions; hashes pinned | **pass** |
| Durable runner | claim/lease/attempt/budget/recovery proved by 23 tests; no write transaction spans a model call | **pass** |
| Live adapter and ledger | mocked suite 24 cases; live suite opt-in and not collected by default; integer micro-USD ledger with an opening balance | **pass** |
| Full backend gate | **2728 passed, 1 platform skip, 1 live deselected**; ruff check clean; ruff format clean (262 files); mypy clean (132 files) | **pass** |
| OpenAPI unchanged by route cards | `export-openapi --check` clean while plan routes exist unmounted | **pass** |

## Not in this gate

- Frontend gates and the generated TypeScript client: `openapi.json` gained the new `RecordType`
  members at `X.04`, so `generated.d.ts` is deliberately stale until **X.10** regenerates it in its
  owning card. A `gen:api` run would show a ~16-line diff; that is expected, not a regression.
- Live model spend beyond the recorded opening balance, and live search: both belong to the LIVE and
  SEARCH cards and to CP13.

## Deviations recorded rather than waived

| ID | What | Authority |
|---|---|---|
| `X.06-MANIFEST` | additive entries in the prompt manifest, a path above the card's allowlist | owner |
| `X.04-ARTIFACTS` | `migrations/env.py` (FTS5 autogenerate exclusion), `migrations/manifest.json` (revision hash), regenerated `openapi.json` (RecordType) | orchestrator, mechanical |
| `SEARCH.04-SCHEMA` | two model registrations in `SCHEMA_I2_I4_EXPORTS` plus their generated files | owner |
| `SEARCH.04-SCHEMA-TESTS` | two schema-inventory assertions moved with the models | boundary-change rule |

## Findings opened

| ID | Finding | Disposition |
|---|---|---|
| F-LIVE-01 | the live probe ran before the ledger existed | opening balance recorded (433 micro-USD); no live call runs again without a ledger check |
| F-LIVE-02 | Deploy accepted developer role, reasoning effort and `max_tokens` contrary to D-19 | recorded as measured acceptance |
| F-SEARCH-01 | Stack Exchange results refused as host-not-allowed | **resolved** in `e19b440`: the two Stack Overflow page hosts are admitted, all other hosts still refuse |
| F-FORMAT-01 | three extractor files merged unformatted, so the repo-wide format gate was red | fixed in `0653393`; every later spec requires the repo-wide gates |

## Carried into X.10

The mount card inherits the SQLite committers and handler bindings for every operation built so far:
`PlanDraftCommitter`, `PlanApprovalStore`, `PlanDocumentStore`, `SqliteLessonStore`, `PlanSurface`,
`NotebookAdmissionService` with a process-scoped preview registry, `SessionStore`, `TutorMemory`,
`EvaluationStore`, the evidence/projection store, the export store, and the exposure payload/result
reconciliation. It also needs `api/composition.py` in its allowlist. Its size will be reviewed before
dispatch and split if it does not fit one worker session.
