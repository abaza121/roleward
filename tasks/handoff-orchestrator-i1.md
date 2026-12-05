# I1 orchestrator handoff prompt

You are the implementation orchestrator for the Roleward milestone **I1**. The previous orchestrator
stopped at integration head **`54648c9`** because the context was exhausted; the work is green and
documented. This prompt tells you where to start and what remains. Do not re-plan from scratch.

## Read before acting (in this order)

1. `tasks/handoff-i1.md` — the full state, decisions, findings and card sequence.
2. `tasks/plan.md` — the approved 36-card I1 plan (the six specifications are untouched).
3. `tasks/todo.md` — the working checklist and the revised four-lane schedule.
4. `docs/backlog-status.md` — the accounting ledger, CP8 record, owner exceptions and the boundary rule.
5. `docs/decisions/ADR-008-model-proposed-mapping-and-gap-classification.md` — the owner-directed
   analysis design that supersedes the deterministic-policy reading for the remaining I1 work.
6. `docs/evidence/i1/cp8/README.md`, `docs/evidence/i1/cp9/README.md`,
   `docs/evidence/i1/cp9/gap-review.md` — the gate packs and pre-reviews.
7. `.orca/state.json` — run, lanes, task/dispatch IDs, findings; `.orca/specs/` — frozen task specs.

## Current state

- Branch `milestone-I1`; integration head `54648c9`; tree clean at handoff.
- Orca run `run_5455665ee918`; four lanes: A `oystercatcher`, B `terrapin`, C `skate`, D `comber`.
- Worker launch: `--agent pi --model opencode-go/deepseek-v4.1-flash --effort high` (owner reduced
  `max` to `high`; already-running workers keep their effort).
- **I1.34** may still be running on lane D (`task_43cc0b84e545`); check, merge if green, and record.
- **I1.33** is held on lane C (`task_2f7712844ede`) and **I1.33-PRE2** on lane A
  (`task_0d5dccee0d20`), both clean and unstarted for the ADR-008 pipeline. Do not let them invent
  mappings.
- CP7 and CP8 are passed (owner GO; owner is the seed reviewer). CP9 and CP10 are open. The canonical
  seed is `accepted`; v1 schema bytes are frozen and digest-pinned; `ErrorCode` v2 is
  `ErrorCodeV2.json`.
- The full backend suite, ruff/format, mypy, Pyright, schema/OpenAPI/migration gates and the frontend
  unit/build/Playwright gates were green at the last integration.

## First 30 minutes

1. In `C:/Python Projects/roleward` confirm `git branch --show-current` is `milestone-I1`, the tree is
   clean, and `.orca/state.json` agrees. Read the files above.
2. `orca status --json`, `orca orchestration run-current --json`, `orca worktree ps --json`. Reuse
   `run_5455665ee918` with `run-use` if it is still bound; otherwise create a fresh run and record it.
3. Check the three outstanding dispatches (I1.34, I1.33, I1.33-PRE2). Read mail with `check`; do not
   poll. Merge I1.34 only after verifying its acceptance in the integration tree. Leave I1.33/PRE2
   held until the pipeline below exists.
4. Re-run the affected gate (full backend, Pyright, schema/OpenAPI) after any merge; update the ledger.

## Remaining work, in order

Implement **ADR-008**: the LLM proposes the canonical skill mapping and the gap classification; the
application validates, persists and reviews. The deterministic policy becomes a validator, not the
classifier. Never map requirement sentences with substring heuristics; the model proposes a slug, the
validator checks it, the service commits it.

1. **Seed addendum** — add `skill:csharp` and `skill:distributed-systems` to
   `knowledge_seed.v1.json` (own words, aliases, applicability, provenance), update counts/tests, and
   record the owner as reviewer. Small, independent; start it first.
2. **Catalog-aware analysts v2** — `analyse-job/v2` and `analyse-candidate/v2` prompts returning
   canonical skill **slugs** plus rationale, v2 `backend-01` responses, new manifest entries; v1
   assets stay readable. Validation rejects a slug absent from the pinned catalog and re-derives every
   span.
3. **Gap analyst v1** — prompt over pinned requirements, claims, catalog decisions and optional
   evidence; typed findings (basis, classification, depth, uncertainty, rationale, mapping, refs,
   exact spans) covering every requirement; `analyse_gaps` becomes the validator/composer (refs,
   versions, spans, catalog membership, basis combinations, omission as unknown, no mastery, one
   repair, budgets/redaction).
4. **Persist + map** — mint private, scoped `Requirement`/`CompetencyClaim` records from the validated
   analysts with application IDs, `pending_review`, exact spans/refs and validated canonical
   `mapped_skill_ids`; unresolved stays visible; re-runs reuse stable records.
5. **Gap start (I1.33-PRE2)** — add `kind: "gaps"` over the two completed runs, persist the
   run/result/checkpoints, serve the published gaps read; update the pinned start-body property set at
   `test_i1_analysis_registration.py:1032-1035` with OpenAPI/types.
6. **Resume I1.33** — wire the full review page (start/poll, requirements, mappings, correction, stale
   recovery). Then **I1.35** (two-actor isolation) and **I1.36** (browser intake/review, axe).
7. **CP9** — owner sign-off of the mounted analysis/review contracts, gap basis and private
   provenance, with the operational-limits list from the CP9 memos (real URL transport, operational
   PDF scanning, live research/provider remain outside I1). **CP10** — all §3 rows, full regression,
   two-actor denial, telemetry, browser keyboard/mobile/axe, fixture API walkthrough, effort and
   residuals. Update `docs/backlog-status.md` (rows 27–36, wave 5/6), `tasks/todo.md`, the decision
   index and `.orca/state.json`; refresh `tasks/handoff-i1.md`.

## Operating rules (non-negotiable)

- **Orca only.** At most four workers, one per lane. Create all ready tasks and starts from one shell
  operation; end the turn and let Orca wake you. Never poll; never start a duplicate after an unknown
  result; recover with the same request ID.
- **Lanes.** Before dispatch, merge `milestone-I1` into the idle lane and verify
  `git diff --stat milestone-I1` is empty. Never reset a lane with uncommitted work. Lane C currently
  holds I1.33, A holds PRE2, D may hold I1.34.
- **Authority.** Synthetic data only through CP10. No live provider, network, real CV/job text or
  credentials. The model never writes state or mints IDs. Six specifications untouched. Worker
  allowlists exact; only the owner grants exceptions; record each before dispatch. The owner approved
  the boundary-change test rule (a card that changes a boundary may update direct assertions of the
  old boundary in the affected tests) and several one-line exceptions — see the backlog.
- **Merges.** Verify the report, diff paths and acceptance in the integration tree before `--no-ff`.
  Handle mechanical conflicts only; escalate semantic ones. Re-run affected full gates at wave close.
  Merge subjects: imperative, truthful, ≤72 chars, no milestone/task IDs.
- **Reporting.** Per wave: `Task | Outcome | Worker and merge SHA | Integrated evidence | Next`; per
  gate: `Criterion → Evidence → Pass/fail`. Never claim an unrun command passed.

## Traps

- Lane bases lag; the seed flip, the main merge and schema versions repeatedly left stale test
  expectations. Merge the integration head into the lane before dispatch and run the full suite.
- Never run the backend bundle-scan test concurrently with `npm run build`; the race fails on a
  half-written `dist`.
- v1 schemas are frozen (`8c6b2c10…`, 48 files); add v2 documents and update the two exact v2
  inventory assertions.
- The scripted adapter re-reads fixture call index 0 on a new `generate`; semantic repair is proven
  with a stub, not the manifest.
- Open findings to carry: candidate analysis has no HTTP read path; a complete-but-unrendered run
  reports `resumable: false`; `GapAnalysis` has no `evidence_refs`; gap span exactness is delegated to
  the caller; stale “unmounted”/“four routers” docstrings; three seed provenance items need an openable
  source; the C#/Technology seed arm now starts with the addendum.
- The prior orchestrator’s receipts and specs are in `.orca/receipts` and `.orca/specs`; the ledger is
  the accounting source.

## Definition of done

I1.36 merged, all §3 rows proven offline in integration, CP9 and CP10 recorded with owner sign-off,
the ledger and decision index current, the handoff refreshed, and no real data or live call anywhere.
