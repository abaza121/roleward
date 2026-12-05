# I1 handoff — final state, gates and what is left

Written 2026-12-05 at integration head **`acd7b9a`** for the owner and for anyone picking I1 up after the
gate. Read it with [plan](plan.md), [todo](todo.md), [backlog status](../docs/backlog-status.md),
[CP9](../docs/evidence/i1/cp9/gate.md), [CP10](../docs/evidence/i1/cp10/README.md) and
[`.orca/state.json`](../.orca/state.json).

## Where things stand

- Branch `milestone-I1`, tree clean, every card merged. I1 is **implementation-complete and verified**;
  **CP9 and CP10 are assembled and awaiting the owner's signature**. No real data, no live provider, no
  network call was used anywhere.
- Backend **1739 passed / 1 platform skip**, ruff/format clean (178 files), mypy clean (90 files),
  Pyright 0 errors. Frontend **243 unit / 26 browser**, typecheck, lint and build clean; the post-build
  bundle scan passes serially.
- Every §3 exit row was re-run in the integration tree and is recorded with its command and count in the
  CP10 record. Every contract, schema, migration, fixture and generated-client gate is clean.

## What changed under ADR-008

The owner directed that the model propose the canonical mapping and the gap classification, with the
application validating, persisting and reviewing. That replaced the deterministic classifier and added
cards beyond the original 36:

| Card | What it did |
|---|---|
| I1.37 | Added `skill:csharp` and `skill:distributed-systems` to the accepted seed, with `Sense.LANGUAGE` |
| I1.38 | `analyse-job/v2` and `analyse-candidate/v2` return a canonical slug plus rationale; membership is a validator rule over the pinned catalog version |
| I1.39 | Requirement and claim records mint inside the analysis transaction (atomic, with a rollback proof) |
| I1.40 | `analyse-gaps/v1` classifies by call-local reference; `analyse_gaps` became the validator/composer |
| I1.41 | The application lifespan seeds the reviewed catalog once, skipping an unmigrated database |
| I1.42 | A gaps start mints one `GapAnalysis` per finding and publishes `gap_id`/`gap_version` |
| I1.43 | Job spans quote offsets only; the model never emits an identifier |
| I1.44 | Fixed the three defects the browser suite found (accessible names, 375 px overflow, missing route) |
| I1.33-PRE2R / I1.33R / I1.34R2 / I1.36R | Refreshed and re-run for the new pipeline |
| DOCS-I1 | Corrected the docstrings the mounted contracts made false |

Superseded dispatches were abandoned and their tasks cancelled with a reason; no duplicate worker exists.

## What is left

1. **Owner signature on CP9 and CP10.** Both records end with an empty sign-off block. Neither is a
   pass until signed. CP9 §6 and §7 ask for explicit decisions (operational limits, F-40, F-35, F-36,
   F-39, F-29, F-28, F-18); CP10 asks that its eleven residuals are accepted rather than carried
   silently.
2. **CLEANUP-I1** — rename `api/i1_analysis.py`, `i1_intake.py`, `i1_review.py` and the matching routers
   to subsystem names, keeping the `test_i1_*` names as card provenance. Queued in
   [todo](todo.md#cleanup-after-the-milestone); mechanical only, OpenAPI must stay byte-identical.
3. **Milestone close** — merge `milestone-I1` to `main` and record the merge, once the owner signs.
   `main` currently holds only the setup commits.

## Recorded residuals (do not silently carry them)

F-40 (gold annotation names two ids absent from the reviewed seed), F-35 (weakest mapping), F-36
(`asserted_level` wording), F-39 (re-rendered gap run mints a fresh record set), F-29 (no candidate
read), F-28 (no `evidence_refs` in the reviewed gap record), F-18 (`analysis_reviewed` milestone),
F-34 (one stale docstring), I1.33R (correction form keeps the caller's profile version), I1-F (a genuine
concurrent duplicate ingest can conflict rather than replay), F-10 (chunk-size advisory), F-22
(104-week journey cap). Details and consequences are in the CP10 record's table.

## Conventions that still apply

- One worker per lane, four lanes maximum; worker settings live in `.orca/state.json`
  (`i1.workerSettings`, currently `pi` / `opencode-go/deepseek-v4.1-flash` / `max`).
- Merge the integration head into an idle lane before dispatch and verify `git diff --stat milestone-I1`
  is empty; never reset a lane with uncommitted work.
- Never run the backend bundle-scan test concurrently with `npm run build`.
- Commit subjects are imperative, truthful, ≤72 characters, and carry no milestone or task ID.
- Allowlist exceptions are the owner's; the boundary-change rule (a card that changes a boundary may
  update direct assertions of the old boundary) is recorded in the ledger with its applications.

## Evidence to start from

- [CP10 exit record](../docs/evidence/i1/cp10/README.md) — the ten §3 rows, regression, two-actor denial,
  telemetry, browser/axe, fixture walkthrough, effort, residuals.
- [CP9 gate record](../docs/evidence/i1/cp9/gate.md) — the mounted contract, the four bases, provenance,
  ADR-008, review, operational limits, and the decisions to take.
- [The isolation receipt](../.orca/receipts/i1-35-two-actor-isolation.md) — the case table behind the
  two-actor row.
- `docs/backlog-status.md` — the accounting source: every card's commit, evidence and hours.
