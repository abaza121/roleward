# Handoff — Roleward I2–I4

You are the orchestrator for milestone `milestone-i2-i4` in `C:/Python Projects/roleward`. This file is
the current map; `.orca/state.json` (key `i2i4`) is the live ledger and `tasks/plan.md` is the approved
plan. Read all three before acting. The accounting record is
[docs/backlog-status.md](../docs/backlog-status.md) and the task list is [tasks/todo.md](todo.md).

## 1. Standing authority

- The owner approved the combined I2–I4 plan (O-1…O-7, D-11…D-25) and instructed: continue at best
  judgement, no morning cutoff. P1 (wave 6) starts immediately after CP13.
- Only the owner grants scope, allowlist, dependency or hard-gate exceptions — except two standing rules:
  - **Boundary-change test rule**: a card that legitimately moves a boundary may update only the direct
    assertions of the old boundary. Production files still need the owner.
  - **Fixture repin** (ADR-005 amendments, `03e021c`, `6c67004`).
- Never: real personal data, a fifth worktree, `git add -A`, hand-editing a generated artifact,
  weakening or deleting a test to reach green, rewriting published history. `reference/` and the six
  specification files are untouched.
- Owner approvals on record: X.12 (2026-12-06) for the three contract seams and the regenerated
  `backend/openapi.json` + `frontend/src/api/generated.d.ts`; the $5 prompt-optimization cycle; the
  32,768-token live completion ceiling; CP11 passed (2026-12-05).

## 2. State at G.05

- Branch `milestone-i2-i4`, integration checkout `C:/Python Projects/roleward`, tree clean at the
  reconciliation commit whose parent is `e67b769`. The lane worktree for this card is
  `C:/Users/abaza/orca/workspaces/roleward/terrapin`; G.05's commit is the reconciliation commit and
  the dispatch report carries its SHA.
- Orca run `run_b885cf08e710`. **The binding is per shell invocation**: every command needs
  `orca orchestration run-use --id run_b885cf08e710 --json >/dev/null && …`.
- Worker settings: `--agent pi --model "modelark-savings/deepseek-v4-1-flash-economy-261017" --effort max`.
- Four lanes: A oystercatcher, B terrapin, C skate, D comber. Never a fifth.
- **Exact counts of the last regression** (CP13 receipt, run from a clean shell at `be824dc`):
  - backend `uv run pytest -q`: **3043 passed, 1 platform skip, 1 live deselected** out of **3045
    collected**, 13 dependency warnings, 87.64 s; the I2–I4 invariant pair is **22 passed**
    (9 golden + 13 isolation);
  - Vitest: **507 passed in 30 files**; Playwright: **36 passed in 3 files** (10 I1 journey, 10 I2–I4
    journey, 16 shell);
  - ruff check `All checks passed!`; ruff format **303 files**; mypy **152 source files**;
    repository-root Pyright **0 errors, 0 warnings, 0 informations**;
  - `check-migrations` **5 revisions** clean, `export-schemas --check`, `export-openapi --check`,
    `check-fixtures` (**3 scenarios**) and `verify` (**3 of 3 probes**) clean; `gen:api` no diff;
  - build 491 modules in 1.96 s: 920.57 kB JS / 265.33 kB gzip, 62.05 kB CSS, 0.41 kB HTML (the
    chunk-size advisory is pre-existing F-10); secret-handling suite **8 passed** with **0 offenders
    in 3 built files**; frontend lockfile **413 entries**, 0 missing, 0 mismatched;
  - `git diff --check` exit `0`.
- **Live spend:** the shared ledger is at **66,394 micro-USD spent of 30,000,000** (29,933,606
  remaining) after LIVE.04's 58,681 and LIVE.05's 7,713. The investigation account holds 7,713 of
  1,000,000. The $30 cap is unchanged and still stops every live call.

## 3. Waves 0–4 are complete, wave 5 is part-done

Gate evidence, in order:

- **CP11 passed** (owner, 2026-12-05): [docs/evidence/i2/cp11/README.md](../docs/evidence/i2/cp11/README.md),
  signed at `b79a4eb`, baseline at `6305ba9`.
- **Internal 0 passed**: [docs/evidence/i2/internal-0/README.md](../docs/evidence/i2/internal-0/README.md),
  `42a30f5`: 2728 backend passed, 1 platform skip, 1 live deselected; format 262 files; mypy 132 files.
- Wave 1 closed card by card, not as its own gate: I3.06 and I4.01 merged after wave 2 had started, so
  the wave-1 checkpoint in `tasks/todo.md` stays unticked with that note.
- **Wave 2 closed** at `fcbcecb`: seven routers mounted, 48 published operations equal the mounted set,
  `tests/api` 452, full suite 2857 at the mount and 2879 after the ceiling wiring.
- **Wave 3 closed** at `9b01ee8`: typecheck, lint and build clean, 482 Vitest and 26 Playwright at that
  point; the axe and keyboard half ran in G.03 (36 Playwright, axe 0 at every impact on all seven
  routes).
- **Wave 4:** G.01 `115f850`/`5e90b92` (9 golden tests, all 19 steps through mounted routes with no
  seeded material), G.02 `466fbf6` (70 passed: 13 isolation + 57 security), G.03 `be824dc` (browser
  journey through export and account deletion), G.04 `e67b769`
  ([CP13 receipt](../docs/evidence/i2/cp13/regression-receipt.md)).
- **Wave 5 part-done:**
  - LIVE.03 `d2e4437`: harness and nine held-back cases, 38 tests, `--budget-usd 5` default.
  - LIVE.04 `6fcc1dd`: live comparison at a $4 admission — v1 6 of 9 at 19,201 micro-USD, v2 5 of 9 at
    20,206; **nothing promoted**, v1 stays the offline pin. Report:
    [prompt-optimization-report.md](../docs/evidence/i2/cp13/prompt-optimization-report.md).
  - LIVE.05 `9a6ea72`: nine live calls, 7,713 micro-USD, 512–16,384 sweep. The pinned reasoning model
    spends the whole completion budget on its reasoning channel; the large planner prompt returned
    HTTP 200 with empty visible content at every ceiling. Report:
    [live-provider-investigation.md](../docs/evidence/i2/cp13/live-provider-investigation.md).
  - LIVE.06 `32ccd99` (+ `e575ba8`): Deploy accepted 32,768 and both constants now carry **65,536
    (2^16)**, the owner's power-of-two choice. The large prompt answers at 64,000 and 65,536 with
    visible content, so the earlier empties were budget-bound; the labelled rerun gave v1 8 of 9 and
    v2 6 of 9, nothing promoted. Card spend 64,266 micro-USD; the shared ledger holds 29,752,704 of
    the 30 USD. Reports: [investigation](../docs/evidence/i2/cp13/live-provider-investigation.md) and
    [32,768 comparison](../docs/evidence/i2/cp13/prompt-optimization-32768.json).
- **G.06, the offline CP13 pack, is still to assemble**; the CP13 owner gate is therefore not taken.
  The live report row must state LIVE.06's outcome, including a bounded/limited result if the ceiling
  is still exhausted.

## 4. What is next, in order

1. **G.06 — assemble the offline CP13 pack** in `docs/evidence/i2/cp13/`: scope, the
   `Criterion → Evidence → Pass/fail` table, golden run output, browser screenshot/receipt, journey
   and account deletion receipts, the export artefact, effort, and every residual below. Record any
   partial criterion and why; no synthetic secret, email, title or journey ID in the pack.
2. **CP13 owner gate**: the owner reviews the pack plus the live cost/quality report and issues the
   combined go/no-go. A green internal gate is not a sign-off; a pending owner review does not idle
   the run.
3. **Wave 6 (P1)**: P.04 (plan revision diff and approval), P.05 (extra tutor modes), P.06 (targeted
   diagnostic), then P.07 (revision-diff UI after P.04 and P.06). Wave 7 (P.01 corpus expansion,
   P.02 `gameplay-01`, P.03 responsive/mobile) runs while the run continues.

**Next ready card:** G.06. P1 unlocks only after CP13.

## 5. Open residuals — do not silently close

Each is recorded here because it is still true at `e67b769`; a card that fixes one updates
`docs/backlog-status.md`, `tasks/todo.md` and this list.

**I1 residuals accepted at CP10** (the CP10 record's eleven, with F-34 closed by CLEANUP-I1 at
`251bd7f`): F-40 (gold-annotation mapping disagreement, pre-catalog), F-35 (negative retry statement
maps weakly and stays `unknown`), F-36 (`asserted_level` is required free text when a CV states none),
F-39 (a stranded gap run re-renders a fresh record set), F-29/F-28 (no candidate-analysis HTTP read
path and no `evidence_refs` on `GapAnalysis`), F-18 (`analysis_reviewed` milestone not appended),
I1.33R (the correction form's reload keeps the caller-supplied profile version), I1-F (a genuinely
concurrent identical ingest pair can still return `IDEMPOTENCY_CONFLICT`), F-10 (the Markdown stack's
chunk over Rollup's advisory), F-22 (journey horizons capped at 104 weeks). The CP9 operational limits
also stand: fixture URL transport, non-operational PDF scanning, single-process SQLite, local telemetry
delivery, policy-only retention, one real-process walkthrough.

**Web contract shortfalls** (the pages report them honestly; none is a failed criterion):
F-WEB-01, the readiness read publishes no requirement wording, per-row assessment method or inferred
topics; F-WEB-02, the plan summary publishes no per-week scheduled-minutes member, so the page renders
the document's committed table; F-WEB-03, the planner's per-query rationale is unpublished, so the
panel shows the recorded query text only; F-WEB-04, a stale refusal names neither the record that moved
nor an uncovered objective's priority; F-WEB-05, the progress read publishes only the next-action
report, so completion, attempts, study time and skill states sit in a named limitation panel; F-WEB-15,
forcing research on an already-adequate pack bumps the pack version without a research run; F-WEB-16,
the download is `journey-export-plan-v2.md` while the page copy says `obsidian.md` — the copy or the
name must be reconciled at CP13.

**Live:** F-LIVE-02, the pinned provider returns empty visible content at the completion ceiling for
the largest planner and lesson prompts, so the live smoke and live golden path must expect a bounded,
reported failure or a limited outcome, not a retry loop. LIVE.06 raised the ceiling to 65,536 and
resolve it and has not landed.

**Unrecorded identifiers.** The G.05 brief also names F-WEB-12 and F-LIVE-03. No commit, evidence row,
task note or decision record in this repository contains either identifier, so they are not claimed
or described here; the recorded residuals are the ones in this section. If they exist in the
coordinator's state, supply the finding text and it becomes a row in the ledger.

**Other open items recorded in the source documents:**
- the Brave credential is read from `ROLEWARD_SEARCH_API_KEY` only, never the plan §7.6 `BRAVE_API_KEY`
  alias (SEARCH.01); the settings change belongs to X.05/the search owner;
- the export's privacy is structural only where the contract allows: the manifest prints no locator
  and no source text, omits sources no pack linked to an objective, and redacts free-text metadata,
  but a journey-private upload a pack selected for an objective is objective-linked, so its redacted
  title and publisher can appear; no visibility check excludes private sources by kind (W.08; the
  runtime export rules);
- the notebook is one row per journey plus an optimistic counter, so a prior revision is named by
  `previous_version` rather than stored; historical citations stay addressable through the pack version
  they pin (I3.03);
- assessment observations are validated but not minted or persisted; only suspected observations and
  review notes are minted today (X.10a);
- `SessionSurface.record_exposure` and `start_turn` carry no session id in their path, so the surface
  resolves the active session and refuses a journey with several active sessions as an ambiguous
  request (X.10b);
- the export's book appendix has no book store, so Appendix A states that no book companion is
  recorded rather than inventing one (X.10a);
- lesson acceptance and limited-mode provenance ride inside the `citation_manifest` JSON envelope
  because the frozen `lessons` table has no column for them (I3.05);
- the journey-deletion UI is not built, so only account deletion has a page control; the data page
  states that (W.11/W.11b);
- deployed purge, backup expiry and a human-reviewed export do not exist, and privacy sign-off rows
  D-3…D-7 remain open; **no real personal data** may enter the system.

## 6. Traps this run has already hit

- **A page-level claim can be a consent defect.** F-WEB-06 passed 410 tests and still took a learner's
  decision for them. Read a card's contract semantics, not only its tests.
- **The browser suite rots silently.** Vitest never runs `tests/e2e`; the data-page assertions were
  stale for two cards before W.11b's report caught them. Run Playwright at every wave close.
- **A worker's `ruff format` gate can fail after its own commit.** X.12's tests needed a formatting
  commit (`de18ffd`); three extractor files needed `0653393`. Re-run the repo-wide formatter gate, not
  only pytest.
- **Generated artifacts:** two are committed and regenerated by command (`backend/openapi.json`,
  `frontend/src/api/generated.d.ts`). Never hand-edit; `gen:api` must produce no diff.
- **`api/app.py` and `routes/*.py` contention.** X.12 owned them; authorise one card at a time.
- **Per-file Pyright hides regressions.** Always `npx --no-install pyright` from the repository root;
  F-PYRIGHT-01 exists because each card checked only its own files.
- **Windows console encoding.** Prefix Python with `PYTHONIOENCODING=utf-8`.
- **A worker can return a dirty tree.** The spec demands its own commit; review and commit if it does not.

## 7. Definition of done

CP13 evidenced per criterion, the live and search evidence recorded honestly (a limited outcome reported
as limited is a pass; a borrowed or fabricated source is a failure), no secret or private byte in any
artifact, and the P1 continuation started. A green fixture result does not close a live or deployed gate,
and a pending owner review does not idle the run.
