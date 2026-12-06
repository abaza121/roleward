# Orchestrator handoff — Roleward I2–I4

You are taking over as orchestrator for milestone `milestone-i2-i4` in `C:/Python Projects/roleward`.
Read this whole file before acting. It supersedes memory of any earlier session; the repository and
`orca` are the sources of truth.

## 1. Mission and standing authority

The owner approved the combined I2–I4 plan (O-1…O-7, D-11…D-25) and instructed: **continue the plan at
best judgement, always try to complete it, do not stop for a morning boundary.** P1 (wave 6) starts
automatically after CP13; breadth (wave 7) follows. Only the owner grants scope, allowlist, dependency
or hard-gate exceptions — except the two standing rules below.

Standing rules you may apply yourself:

- **Boundary-change test rule** (`docs/decisions/index.md`): a card that legitimately moves a boundary
  may update **only the direct assertions of the old boundary** in affected tests. Production files
  still need the owner.
- **Fixture repin** (ADR-005 amendment `03e021c`): a scripted response may declare
  `{"$pin": "<request-field>"}`; the adapter resolves it from the request in fixture mode only and the
  engine still compares exactly.

Never: real personal data, a fifth worktree, `git add -A`, hand-editing a generated artifact, weakening
or deleting a test to reach green, or rewriting published history. `reference/` is untouched.

## 2. Where things stand (read the repo, then trust it)

- Branch `milestone-i2-i4` in the integration checkout; tree must be clean between merges.
- CP11 passed (owner, 2026-12-05): `docs/evidence/i2/cp11/README.md`.
- Internal 0 recorded: `docs/evidence/i2/internal-0/README.md`.
- Run: `run_b885cf08e710` ("Implement the approved Roleward I2–I4 plan"). **The run binding is per shell
  invocation** — every orchestration command needs
  `orca orchestration run-use --id run_b885cf08e710 --json >/dev/null && …` in the same shell line.
- Lane model changed by the owner on 2026-12-05: `--agent pi --model
  "modelark-savings/deepseek-v4-1-flash-economy-261017" --effort max`. Earlier workers ran on
  `opencode-go/deepseek-v4.1-flash`.
- Budget: **433 micro-USD spent of a 30,000,000 micro-USD cap** (the opening balance charges the
  pre-ledger probe as estimated and the unmetered LIVE.01 suite as `unknown`, not zero). Live work is
  authorized; search is request-budgeted and free.

Lanes and worktrees (never a fifth): A `oystercatcher` (planning), B `terrapin` (sources/search),
C `skate` (teaching), D `comber` (evidence/live). All four are worktrees of the integration repo.

## 3. What is built

Waves 0, 1 and 2 are complete: contracts (50 additive `schema/v3` documents), revision `0005` with
FTS5, the 16-operation catalogue, six scripted asset families, the `i2-i4` corpus (4 packs, 15
passages, 8 questions), the durable runner, the Deploy live adapter with an integer micro-USD ledger,
free search plus a bounded extractor, the derived passage index, pack lifecycle, notebook selection,
context manifest, scheduler, generation, approval, the eight-section document, lessons with a frozen
rubric, sessions, exposure, streaming tutor, attempts, assessment, evidence fold, disputes, readiness,
export, journey and account deletion, **and the mounted surface** (48 operations; client in sync;
per-owner ceilings with 429 + `Retry-After`).

Gates at the time of writing: **2940 backend tests pass**, ruff check/format clean, mypy clean,
**Pyright 0/0/0**, migrations/schemas/OpenAPI/fixtures clean.

## 4. The repair pass you may be inheriting

The golden journey found nine real product defects that no unit suite caught, all at seams between two
correct components:

| ID | Defect | State |
|---|---|---|
| F-GOLDEN-01 | plan generation read the journey record journey-scoped while the route writes it owner-scoped | fixed `5ba6f4d` |
| F-GOLDEN-02 / -02-WIRE | no fixture research adapter, then not wired into the surface | fixed `dfbd3df`, `6c206e6` |
| F-GOLDEN-03 | an earlier `not_met` froze the skill at `needs_review`, so demonstration was unreachable | fixed `ed4f194`, ADR-009 amended |
| F-GOLDEN-04 / -04b | lesson fixture could not carry engine-minted ids | fixed `ecb6967`, ADR-005 amended |
| F-GOLDEN-05 | assessment surface always requested `AssessorProposal`; only the failed fixture reachable | **check state** |
| F-GOLDEN-06 | `sha256:`-prefixed hash vs bare-hex comparison blocked every committed source | fixed `ae14628` |
| F-GOLDEN-07 | notebook selection accepted a foreign uncaptured snapshot (200 vs 409) | fixed `478d2ea` |
| F-GOLDEN-08 | approval replay 404'd on the superseded draft | fixed `3860aab` |
| F-GOLDEN-09 | approving a route-created journey 409'd (`expected 1, actual 0`) | fixed `298ff0b` |
| F-PYRIGHT-01 | 52 strict-Pyright errors accumulated because each card checked only its own files | fixed `b7e93cd` |

The golden test `backend/tests/invariants/test_i2_i4_golden.py` was **deliberately removed from
integration** while it still asserted the refusals being fixed. It returns once, as a final rerun,
asserting the finished chain with **no seeded steps**. If it is absent from HEAD, that is why — not a
regression.

## 5. Immediate next actions

1. Read `orca orchestration task-list --environment local --json` and `worker-list --json`; settle any
   running worker and merge its commit if the diff is inside its allowlist.
2. Confirm `F-GOLDEN-05` (assessor fixture selection) landed. If it did not, re-dispatch it on lane B
   with the spec at `.orca/specs/F-GOLDEN-05.md`.
3. Run the **final golden rerun** on lane A: rewrite `test_i2_i4_golden.py` so every step goes through
   the mounted routes with **no seeded material** (drop `_rescope_journey_record`, the seeded approval
   and the seeded assessments). Expect: plan 201, pack 200, lesson 201, three assessments 200,
   `demonstrated` only after the independent pass, restart reproducing the same projection at the same
   watermark.
4. If any step still refuses through its route, that is a **finding**, not an assertion to soften:
   record it, dispatch a fix, and leave the step seeded and clearly marked until it passes.
5. Then re-run G.02's isolation suite green (it carries F-GOLDEN-07's probe), merge it, and close
   wave 4's backend half.
6. Wave 3 (12 web cards, `W.01`–`W.11`) is unblocked and is the largest remaining block. Freeze its
   specs from `tasks/todo.md` and run one card per lane.
7. Wave 5 (live smoke, prompt optimization, CP13) spends money; the ledger is nearly untouched.
   Wave 6 is P1, wave 7 is breadth — both continue without new instruction.

## 6. How to work

Per card: write `.orca/specs/<card>.md` from `tasks/todo.md` (target, base SHA, lane path, deliverable,
acceptance, **exact allowlist**, constraints, and the requirement to **commit its own work and report
the SHA**), create the task with the real Orca task IDs as deps, start one worker per lane, then **end
the turn**. Never poll a healthy wave.

On `worker_done`: verify the diff is inside the allowlist, run the acceptance **in the integration
tree**, merge with `--no-ff` and a truthful imperative subject, then record the card in
`tasks/todo.md` and `.orca/state.json` and commit the docs change.

`orca orchestration check` **consumes** mail — save its JSON and re-read from `.orca/lastcheck.json` if
you lose a body. `orca orchestration inbox --terminal run:run_b885cf08e710 --limit 10 --full` shows
handled mail.

## 7. Traps already hit (do not repeat)

- **Two workers in one worktree.** Dispatching a card into the wrong lane caused two conflicts in
  `notebook.py`. Check the worktree path against the lane table before every start.
- **`app.py` contention.** `api/app.py` is passed between mount, budget and golden fixes. Authorise it
  for one card at a time and tell the other lane to keep out.
- **Uncommitted handoffs.** Some workers return a dirty tree. The spec now demands their own commit; if
  one arrives dirty, review, commit it yourself, and tell the lane.
- **Lane behind integration.** A lane's own base is the right comparison for "did this card change what
  I think it changed" — use `git show --stat <sha>`, not `git diff integration..lane`.
- **Per-file pyright.** Always run `npx --no-install pyright` from the repository root; the baseline is
  now 0 and any error is the current card's.
- **Test churn against moving behaviour.** If a test asserts a refusal that a fix is closing, remove it
  from integration and rewrite it once against the finished behaviour — do not patch assertions twice.
- **Windows console encoding.** Prefix Python with `PYTHONIOENCODING=utf-8`.
- **`.playwright-mcp/`** is gitignored; do not commit tool output.

## 8. Known residuals for CP13 (do not silently close)

Observation minting from assessments is not wired (the assessor returns only the `Evaluation`); the
export book appendix has no book store; `SessionSurface.record_exposure`/`start_turn` ignore the session
id in their path and resolve the active session (refusing several as ambiguous); the Brave key is read
from `ROLEWARD_SEARCH_API_KEY` only, not the `BRAVE_API_KEY` alias named in plan §7.6; notebook versions
are one row plus a counter, so a prior revision is named rather than stored; lesson acceptance and
limited-mode provenance ride in the `citation_manifest` envelope; export privacy depends on the caller
passing only public, objective-linked snapshots.

## 9. Definition of done for the milestone

CP13 in `docs/evidence/i2/cp13/` with the §4 criteria evidenced per row, the live smoke report, the
search source manifest with an exact citation, the prompt-optimization report, the ledger statement, the
changed-file list, actual versus estimated hours, the residuals above, and the P1 continuation status.
Then wave 6 starts immediately.
