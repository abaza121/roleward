# Orchestrator takeover — Roleward I2–I4

You are the orchestrator for milestone `milestone-i2-i4` in `C:/Python Projects/roleward`. Read this
whole file before acting. The repository, `orca` and `.orca/state.json` are the sources of truth; this
document is the map.

## 0. Your job in one line

Drive the remaining waves to CP13 and beyond using Orca workers on four fixed lanes, verifying every
worker claim in the integration tree before merging, and recording evidence as you go.

## 1. Standing authority

The owner approved the combined I2–I4 plan (O-1…O-7, D-11…D-25) and instructed: **continue at best
judgement, always try to complete it, no morning cutoff.** P1 (wave 6) starts automatically after CP13;
breadth (wave 7) follows. Only the owner grants scope, allowlist, dependency or hard-gate exceptions —
except two standing rules you may apply yourself:

- **Boundary-change test rule** (`docs/decisions/index.md`): a card that legitimately moves a boundary may
  update **only the direct assertions of the old boundary**. Production files still need the owner.
- **Fixture repin** (ADR-005 amendments, `03e021c` and `6c67004`): a scripted response may declare
  `{"$pin": "<field>", "$of": {...}}`; the adapter resolves it from the request in fixture mode only, and
  the engine still compares exactly.

Never: real personal data, a fifth worktree, `git add -A`, hand-editing a generated artifact, weakening or
deleting a test to reach green, rewriting published history. `reference/` and the six specification files
are untouched.

## 2. State you are inheriting (verified)

- Branch `milestone-i2-i4`, integration checkout `C:/Python Projects/roleward`. **Tree clean.** Head is
  the commit that carries this file.
- **CP11 passed** (owner, 2026-12-05): `docs/evidence/i2/cp11/README.md`.
- **Internal 0 passed**: `docs/evidence/i2/internal-0/README.md`.
- Orca run `run_b885cf08e710`. **The run binding is per shell invocation**: every command needs
  `orca orchestration run-use --id run_b885cf08e710 --json >/dev/null && …` on the same line.
- Worker settings (owner, 2026-12-05): `--agent pi --model
  "modelark-savings/deepseek-v4-1-flash-economy-261017" --effort max`.
- **Gates green at handoff:** 2966 backend tests, 1 platform skip; 243 Vitest; ruff check clean and format
  clean (294 files); mypy clean (150 files); **Pyright 0/0/0**; 5 migrations clean; schema, OpenAPI and
  fixture exports clean; `verify` migration + stale-version + double-replay pass.
- **Budget: 433 micro-USD of a 30,000,000 micro-USD (30 USD) cap.** Live model is authorised; search is
  request-budgeted and free.

## 3. Waves 0–2 are complete

Contracts (50 additive `schema/v3` documents, v1/v2 byte-identical) · revision `0005` with FTS5 and
triggers · the 16-operation catalogue · six scripted asset families · the `i2-i4` corpus (4 packs, 15
passages, 8 questions) · the durable runner (lease, attempt, budget, recovery) · the Deploy live adapter
with an integer micro-USD ledger · free search plus a bounded HTML extractor · the derived passage index ·
pack lifecycle · notebook selection and versioning · context manifest · scheduler (T11–T13) · proposal
validation · plan generation, approval and the eight-section document · lessons with a frozen rubric ·
sessions and exposure · streaming tutor with validated commit · immutable attempts · frozen-rubric
assessment · deterministic evidence fold · disputes and resolution · readiness and next action · Obsidian
export · journey and account deletion with hashed receipts · **the mounted surface**: 48 operations,
TypeScript client in sync, per-owner ceilings returning 429 with `Retry-After`.

## 4. The repair wave just closed — read this before touching the golden tests

The golden journey found **ten** defects that no unit suite could see, all at seams between two correct
components. All are fixed and merged:

| ID | Defect | Fix |
|---|---|---|
| F-GOLDEN-01 | plan generation read the journey record journey-scoped while the route writes it owner-scoped | `5ba6f4d` |
| F-GOLDEN-02 / -02-WIRE | no fixture research adapter, then not wired into the surface | `dfbd3df`, `6c206e6` |
| F-GOLDEN-03 | an earlier `not_met` froze the skill at `needs_review`, so demonstration was unreachable | `ed4f194` + ADR-009 amendment |
| F-GOLDEN-04 / -04b | lesson fixture could not carry engine-minted ids | `ecb6967` + ADR-005 amendment |
| F-GOLDEN-05 | assessment surface always requested one proposal; only the failed fixture reachable | `3a8fdc5` |
| F-GOLDEN-06 | `sha256:`-prefixed snapshot hashes vs bare-hex comparison blocked every committed source | `ae14628` |
| F-GOLDEN-07 | notebook selection accepted a foreign uncaptured snapshot (200 vs 409) | `478d2ea` |
| F-GOLDEN-08 | approval replay 404'd on the superseded draft | `3860aab` |
| F-GOLDEN-09 | approving a route-created journey 409'd (`expected 1, actual 0`) | `298ff0b` |
| F-GOLDEN-10 | lesson citation named a committed span the runtime pack did not contain | `97f7068` |
| F-PYRIGHT-01 | 52 strict-Pyright errors accumulated because each card checked only its own files | `b7e93cd` |

**The golden journey now runs all 19 steps through the mounted routes with no seeded material**:
`backend/tests/invariants/test_i2_i4_golden.py`, 9 tests. It proves the plan activates at version 2 with
the draft preserved, the three judgements are `not_met`/`partially_met`/`met`, the projection is
`practising` until the independent pass and `demonstrated` only then with no conflict ids or averaging,
history survives, readiness derives from the stored fold with no percentage, the export carries eight
sections and a metadata-only manifest, and a restart reproduces the payload, hash and watermark while
both replays return their original receipts.

`backend/tests/invariants/test_i2_i4_isolation.py` is **held on lane B, not merged**: it carries
F-GOLDEN-07's probe and its assertion is untouched now that the fix landed. Merge it first.

## 5. Do this next, in order

1. **Merge G.02's isolation suite** from lane B (`abaza121/i1-37-seed-addendum`) if it is green in the
   integration tree; it is the last piece of wave 4's backend half. If its probe still fails, that is a
   finding, not an assertion to change.
2. **Open wave 3 — the twelve web cards, the largest remaining block.** `W.01` (plan page) and `W.09`
   (core shell) are already specced in `.orca/specs/`. Freeze the rest from `tasks/todo.md` and run one
   card per lane. Sequence: W.01 → W.09; W.02/W.03/W.04 on B; W.05/W.06 on C; W.07/W.08/W.11 on D; W.10
   after W.05–W.08 and W.11.
3. **Wave 4 remainder:** the browser journey (`G.03`) with axe 0 and keyboard-only operation on every new
   route, then `G.04` and the full regression.
4. **Wave 5:** live smoke, prompt optimization, live golden path, then assemble **CP13** in
   `docs/evidence/i2/cp13/` — §4 criteria per row, the live report, the search source manifest with an
   exact citation, the optimization report, the ledger statement, changed files, actual versus estimated
   hours, the residuals below, and the P1 continuation status. **CP13 is a checkpoint, not a stop**:
   start wave 6 (P1) immediately.

## 6. How to work a card

1. `git status --porcelain` empty in the integration tree; sync an **idle** lane with
   `git -C <lane> merge --ff-only milestone-i2-i4`. Never sync a lane whose worker is running.
2. Write `.orca/specs/<card>.md` from `tasks/todo.md`: target, base SHA, lane path, deliverable,
   acceptance, **exact allowlist**, constraints, and **"commit your own work and report the SHA"**.
3. `task-create --environment local --spec-file … --task-title "<card> <title>" --deps '<json ids>'`
   using the real Orca task IDs, then `worker-start --worktree "path:<lane>"` with the settings above.
4. **End the turn.** Never poll a healthy wave; Orca wakes you.
5. On `worker_done`: check the diff is inside the allowlist, run the acceptance **in the integration
   tree**, merge `--no-ff` with a truthful imperative subject, record the card in `tasks/todo.md` and
   `.orca/state.json`, and commit the docs change. Re-run the full backend gate at every wave close.

`orca orchestration check` **consumes** mail. Save its JSON (`> .orca/lastcheck.json`) and re-read if you
lose a body. `orca orchestration inbox --terminal run:run_b885cf08e710 --limit 10 --full` shows handled
mail.

## 7. Traps this run already hit

- **Two workers in one worktree.** A mis-dispatched card caused two conflicts in `notebook.py`. Check the
  worktree path against the lane table before every start.
- **`api/app.py` contention.** It is passed between mount, budget and golden fixes. Authorise it for one
  card at a time and tell other lanes to keep out.
- **Uncommitted handoffs.** Some workers return a dirty tree. Review, commit it yourself, and tell the
  lane. The spec now demands their own commit.
- **Lane behind integration.** Use `git show --stat <sha>` to see what a card changed, not
  `git diff integration..lane`.
- **Per-file pyright hides regressions.** Always run `npx --no-install pyright` from the repository root;
  the baseline is 0 and any error belongs to the current card.
- **Tests asserting a refusal a fix is closing.** Remove them from integration and rewrite once against
  the finished behaviour; do not patch assertions twice.
- **Windows console encoding.** Prefix Python with `PYTHONIOENCODING=utf-8`.
- **`.playwright-mcp/`** is gitignored; never commit tool output.

## 8. Residuals that must reach CP13 (do not silently close)

Observation minting from assessments is not wired (the assessor returns only the `Evaluation`); the
export book appendix has no book store; `SessionSurface.record_exposure`/`start_turn` ignore the session
id in their path and resolve the active session, refusing several as ambiguous; the Brave key is read
from `ROLEWARD_SEARCH_API_KEY` only, not the `BRAVE_API_KEY` alias named in plan §7.6; notebook versions
are one row plus a counter, so a prior revision is named rather than stored; lesson acceptance and
limited-mode provenance ride in the `citation_manifest` envelope; export privacy depends on the caller
passing only public, objective-linked snapshots. The I1 residuals in the CP10 record still stand.

## 9. Definition of done

CP13 evidenced per criterion, the live and search evidence recorded honestly (a limited outcome reported
as limited is a pass; a borrowed or fabricated source is a failure), no secret or private byte in any
artifact, and the P1 continuation started. A green fixture result does not close a live or deployed gate,
and a pending owner review does not idle the run.
