# Handoff — Roleward I2–I4

You are the orchestrator for milestone `milestone-i2-i4` in `C:/Python Projects/roleward`. This file is
the current map; `.orca/state.json` (key `i2i4`) is the live ledger and `tasks/plan.md` is the approved
plan. Read all three before acting.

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
- Owner approvals on record: X.12 (2026-12-06) covering the three contract seams and the regenerated
  `backend/openapi.json` + `frontend/src/api/generated.d.ts`.

## 2. State at wave 3 close (2026-12-06)

- Branch `milestone-i2-i4`, integration checkout `C:/Python Projects/roleward`, tree clean.
- Orca run `run_b885cf08e710`. **The binding is per shell invocation**: every command needs
  `orca orchestration run-use --id run_b885cf08e710 --json >/dev/null && …`.
- Worker settings: `--agent pi --model "modelark-savings/deepseek-v4-1-flash-economy-261017" --effort max`.
- Four lanes: A oystercatcher, B terrapin, C skate, D comber. Never a fifth.
- **Gates green in the integration tree:**
  - backend **2980 passed, 1 platform skip, 1 deselected**; golden + isolation 22 passed;
  - `check-migrations` (5 revisions), `export-schemas --check`, `export-openapi --check`,
    `check-fixtures` all clean; `verify` migration + stale-version + double-replay pass;
  - ruff check clean, ruff format clean (295 files), mypy clean (150 files), **Pyright 0/0/0**;
  - frontend `gen:api` no diff, typecheck and lint clean, **482 Vitest**, build 811.9 kB JS /
    45.6 kB CSS, bundle secret scan 8 passed;
  - browser: **26 Playwright** tests (shell + I1 journey) pass before G.03.

## 3. Waves 0–3 are complete

Contracts, migration `0005`, the 16-operation catalogue, scripted assets, the I2–I4 corpus, the durable
runner, the live adapter and ledger, free search + extractor, passage index, pack lifecycle, notebook
selection, context manifest, scheduler, proposal validation, plan generation/approval and the
eight-section document, lessons with a frozen rubric, sessions and exposure, streaming tutor with a
validated commit, immutable attempts, frozen-rubric assessment, the evidence fold, disputes, readiness,
export, deletion, and the mounted surface with budgets.

**Wave 3 — all twelve web cards merged:** plan page (W.01), sources panel (W.02), private upload (W.03),
notebook/tutor page (W.04, with W.04b's assessment link), assessment page (W.05), progress dashboard
(W.06), readiness page (W.07), export page (W.08), core shell (W.09), remaining routes (W.10), account
controls (W.11, with W.11b mounting the region), plus **X.12**, which published the three contract seams
the pages needed.

## 4. Contract decisions recorded in wave 3

- The plan summary publishes no per-week scheduled-minutes member; the page renders the document's
  committed table and never parses Markdown into numbers (**F-WEB-02**).
- The readiness read publishes no requirement wording, per-row assessment method or inferred topics
  (**F-WEB-01**); the page renders published fields and says so.
- The progress read publishes only the next-action report; completion, attempts, study time and skill
  state are named in a limitation panel (**F-WEB-05**).
- The assessment page takes its frozen target from validated router-entry state because no route lists
  activities or rubrics; the notebook page carries it (W.04b).
- The data page's capability claims were corrected because they became false; the privacy disclosures
  are pinned byte-identical by test.
- **F-WEB-06** (found in review, fixed before merge): the notebook page auto-accepted a limited pack.
  `accept_limited_pack` is the learner's explicit acceptance; the page now stops at a limited state and
  materialises only after one explicit action.

## 5. What is next, in order

1. **G.03 — browser journey** (lane C, `frontend/tests/e2e/i2-i4-journey.spec.ts`): the real fixture API,
   the eleven journey steps, axe 0 at every new route with no exclusions, and a keyboard-only pass.
2. **G.04 — full regression and drift gates** (lane D): the plan §10 receipt under
   `docs/evidence/i2/cp13/`, exact counts and exit codes, repairs only for regressions this milestone
   introduced.
3. **G.05 — reconcile ledger, decisions and handoff** (orchestrator): `docs/backlog-status.md`, the
   decision index, the privacy inventory, `tasks/todo.md`, this file.
4. **G.06 — assemble the offline CP13 pack** in `docs/evidence/i2/cp13/`, then **wave 5**: live search
   smoke (fixture mode stays the default; the owner's `.env` has live Brave, which only the opt-in live
   command may read), LIVE.03/LIVE.04 prompt optimization, live golden path, CP13 assembly.
5. **CP13 is a checkpoint, not a stop**: wave 6 (P1) starts immediately after it.

## 6. Traps this run has already hit

- **A page-level claim can be a consent defect.** F-WEB-06 passed 410 tests and still took a learner's
  decision for them. Read a card's contract semantics, not only its tests.
- **The browser suite rots silently.** Vitest never runs `tests/e2e`; the data-page assertions were
  stale for two cards before W.11b's report caught them. Run Playwright at every wave close.
- **A worker's `ruff format` gate can fail after its own commit.** X.12's tests needed a formatting
  commit (`de18ffd`). Re-run the formatter gate, not only pytest.
- **Generated artifacts:** two are committed and regenerated by command (`backend/openapi.json`,
  `frontend/src/api/generated.d.ts`). Never hand-edit; `gen:api` must produce no diff.
- **`api/app.py` and `routes/*.py` contention.** X.12 owned them; authorise one card at a time.
- **Per-file Pyright hides regressions.** Always `npx --no-install pyright` from the repository root.
- **Windows console encoding.** Prefix Python with `PYTHONIOENCODING=utf-8`.
- **A worker can return a dirty tree.** The spec demands its own commit; review and commit if it does not.

## 7. Residuals that must reach CP13 (do not silently close)

Observation minting from assessments is not wired; the export book appendix has no book store;
`SessionSurface.record_exposure`/`start_turn` ignore the session id in their path; the Brave key is read
from `ROLEWARD_SEARCH_API_KEY` only, not the `BRAVE_API_KEY` alias in plan §7.6; notebook versions are one
row plus a counter; lesson acceptance and limited-mode provenance ride in the `citation_manifest`
envelope; export privacy depends on the caller passing only public, objective-linked snapshots; the I1
residuals in the CP10 record still stand. New in wave 3: **F-WEB-01**, **F-WEB-02**, **F-WEB-04**,
**F-WEB-05** (contract shortfalls the pages report honestly), and the journey-deletion UI is not built
(only account deletion), which the data page states.

## 8. Definition of done

CP13 evidenced per criterion, the live and search evidence recorded honestly (a limited outcome reported
as limited is a pass; a borrowed or fabricated source is a failure), no secret or private byte in any
artifact, and the P1 continuation started. A green fixture result does not close a live or deployed gate,
and a pending owner review does not idle the run.
