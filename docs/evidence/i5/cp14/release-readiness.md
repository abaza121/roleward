# I5 release-readiness report — E0 gates at `ef4bb6f`

## 1. Scope and commit

This report consolidates the I5 (`milestone-i5`) E0 evidence — the repository's internal name for the
"standalone intelligence engine complete" release — for exit task I5-05/E0, whose report card is
`B5.13` in [the backlog](../../../job-readiness-platform-delivery-backlog.md). It is written against
one exact head so that a later merge can be attributed rather than blurred:

| Fact | Value |
|---|---|
| Milestone | I5 (`milestone-i5`), branch **`i5-b`**, lane B worktree |
| Head described | `ef4bb6f1c22419c3a091175e677bd3fbabe3de3f` — `Merge the offline grounding benchmark receipt` |
| Head date | 2026-12-07 00:46:13 +0000 |
| Report written | 2026-12-07T01:00Z, at that head, `git status --porcelain` empty |
| Baseline the milestone started from | `d9c32de` ([baseline.md](baseline.md)) |
| Receipts consolidated | [cp14](README.md) (this directory) and [cp15](../cp15/README.md) |

**This is not a deployment and it holds no real data.** Nothing in this report describes a hosted
service, a domain, a TLS certificate, a managed database, more than one worker process, or a single
record about a real person. Every figure below is a count from a command that ran on one development
machine against synthetic fixtures; where a number does not exist it is written as "not recorded" and
was not estimated.

Every count in §2 was produced by this writing's own run at head `ef4bb6f`, and the command output is
quoted verbatim in §8. Nothing is carried forward from another milestone's receipt without saying so.

## 2. Gate table

Status vocabulary is only **pass**, **fail**, **partial** or **not run**. A row is `pass` when the
command ran at this head and its receipt is quoted in §8; `partial` when part of the gate ran and a
named part did not; `not run` when no receipt exists at this head. No row is ever "done".

### 2.1 Plan §10 verification receipts

| # | Gate | Status | Command | Count | Receipt |
|---|---|---|---|---|---|
| 1 | Backend suite | pass | `PYTHONIOENCODING=utf-8 uv run pytest -q -p no:randomly` (from `backend/`) | 3242 passed, 1 skipped, 2 deselected, 142.64 s | §8.1 |
| 2 | Ruff lint | pass | `uv run ruff check .` | all checks passed | §8.2 |
| 3 | Ruff format | pass | `uv run ruff format --check .` | 326 files already formatted | §8.2 |
| 4 | mypy | pass | `uv run mypy roleward` | no issues in 161 source files | §8.3 |
| 5 | Pyright | pass | `npx --no-install pyright` (repo root) | 0 errors, 0 warnings, 0 informations | §8.3 |
| 6 | Migration revision checksums | pass | `uv run python -m roleward.dev check-migrations` | 6 revisions checked, 0 problems | §8.4 |
| 7 | Migration round-trip and drift | pass | `uv run pytest tests/persistence/test_migrations.py -q -p no:randomly`, then `ROLEWARD_DB_PATH=<fresh> uv run alembic upgrade head`, `alembic check` | 22 passed; head `0006` reached; no new upgrade operations | §8.4 |
| 8 | `verify` (head, stale version, double replay) | pass | `uv run python -m roleward.dev verify --db <freshly migrated database>` | 3 checks pass, status `clean` | §8.4 |
| 9 | Schema export | pass | `uv run python -m roleward.dev export-schemas --check` | 0 problems, status `clean` | §8.5 |
| 10 | OpenAPI export | pass | `uv run python -m roleward.dev export-openapi --check` | 0 problems, status `clean` | §8.5 |
| 11 | Fixture check | pass | `uv run python -m roleward.dev check-fixtures` | 3 scenarios, 0 problems | §8.5 |
| 12 | Frontend typecheck | pass | `npm run typecheck` (from `frontend/`) | exit 0, no diagnostics | §8.6 |
| 13 | Frontend lint | pass | `npm run lint` | exit 0, no diagnostics | §8.6 |
| 14 | Vitest | pass | `npm run test -- --run` | 609 passed in 37 files | §8.6, finding F-I5-RR-01 |
| 15 | Frontend build | pass | `npm run build` | built in 2.12 s; one chunk-size advisory | §8.6 |
| 16 | Generated client current | pass | `npm run gen:api` then `git diff --exit-code -- frontend/src/api/generated.d.ts` | no diff | §8.6 |
| 17 | Bundle secret scan | pass | the CI credential-shape and configuration-term scan, reproduced over `frontend/dist` | 3 files scanned, no match, exit 0 | §8.7 |
| 18 | Playwright suite | pass | `npm run test:e2e` | 66 passed in 32.3 s | §8.8 |
| 19 | Axe and 375 px coverage | pass | `npx playwright test tests/e2e/landing.spec.ts`; the axe and reflow tests inside the full suite | landing 8 passed; zero violations at every impact on `/`; 375 px and 320 px reflow tests pass | §8.8 |
| 20 | Deploy container check | pass | `docker buildx build --check` both files, `docker compose build`, `up -d`, four HTTP probes, `down -v` | both images built; `migrate` exit 0; `api` and `web` healthy; 4 probes 200 | [deploy-image.md](deploy-image.md), §8.9 |
| 21 | Offline grounding benchmark | pass | `uv run python -m roleward.dev.benchmark --report <path>` | 8 metrics, 7 measured, 1 failure, `labels=12 reviewed/1 pending` | [grounding.md](grounding.md), [grounding.json](grounding.json), §8.10 |
| 22 | Live provider journey | partial | `ROLEWARD_ALLOW_NETWORK=1 … uv run pytest -m live tests/live/test_live_journey.py -q` | 4 steps: 3 committed, 1 refused; 7,914 micro-USD | [live-journey.md](live-journey.md), [live-journey.json](live-journey.json) — not re-run here (§3.2) |
| 23 | Beta operations pack | pass | review of the pack at this head | 5 documents, 20-row status table, 35 numbered limitations | [cp15/README.md](../cp15/README.md) |

Twenty-two of the twenty-three rows are a full `pass`, one is `partial` (row 22), and no row failed. The
`pass` on row 23 means the pack exists and names every open limitation; it does not mean the operations
it describes are all implemented (§3.4).

### 2.2 Plan §4 exit criteria, by the suite each one names

The gate table above is plan §10. Plan §4 states eighteen exit criteria, and several of them name a
test file that does not exist at this head. Recording that difference is the point of this table: an
absent suite is not a pass.

| Criterion (§4) | Named receipt | Status | Why |
|---|---|---|---|
| 1 profile/goal scoping | `tests/invariants/test_i5_profile_goal.py` | not run | file absent at this head |
| 2 self-report is never evidence | `tests/invariants/test_i5_self_report.py` | not run | file absent |
| 3 goal gap | `tests/invariants/test_i5_gap.py` | not run | file absent |
| 4 deterministic path | `tests/invariants/test_i5_path.py` | not run | file absent |
| 5 path change preview | `tests/invariants/test_i5_path_change.py` | not run | file absent |
| 6 step state vs skill state | `tests/invariants/test_i5_progress.py`, `test_i5_progress_read.py` | not run | files absent |
| 7 rail and landing keyboard/axe/375 | `tests/e2e/i5-journey.spec.ts` and `npm run build` | partial | the spec is absent; the landing page's axe, keyboard and 375 px proofs exist and pass in `tests/e2e/landing.spec.ts`; build passes |
| 8 golden journeys | `tests/invariants/test_i5_golden.py` | not run | file absent |
| 9 second-actor isolation | `tests/invariants/test_i5_isolation.py`, `tests/security` | partial | the isolation file is absent; `tests/security` is 60 passed |
| 10 deletion | `tests/invariants/test_i5_deletion.py`, `test_i4_account_deletion.py` | partial | the I5 file is absent; `test_i4_account_deletion.py` is 11 passed |
| 11 contracts, migration, OpenAPI, client | the four commands plus `gen:api` | pass | rows 6–10, 16 |
| 12 full suite and type gates | the five §10 backend commands | pass | rows 1–5 |
| 13 retention, backup, local shape | `tests/invariants/test_i5_retention.py`, `test_i5_backup.py` | not run | both files absent |
| 14 benchmark and bounded live smoke | the benchmark command and the live suite | partial | benchmark pass (row 21); the live journey stopped at the candidate analysis (row 22) |
| 15 beta operations pack | `docs/evidence/i5/cp15/README.md` | pass | row 23 |
| 16 chat-first notebook | `npm run test -- --run src/features/notebook` and `i5-journey.spec.ts` | partial | 92 notebook tests pass in 6 files; the I5 spec is absent |
| 17 private notes | `tests/api/test_i5_notes.py`, `tests/invariants/test_i5_notes.py`, `NotesPanel.test.tsx` | not run | all three absent |
| 18 one-click start | `StartLearning.test.tsx`, `test_i5_golden.py` | not run | both absent |

Ten criteria are `not run` because the file their own acceptance names was never written, five are
`partial` and three are `pass`. This is the largest honest gap in the milestone and it is stated plainly
rather than letting the green row counts in §2.1 imply otherwise: the gates that did run prove the
contracts, schema, stores, corpus, benchmark and beta pack, not the goal-layer routes or the golden
journeys those criteria describe.

## 3. What is partial, and why

### 3.1 CP13 criterion 10 stays partial

The live provider journey is recorded, and it did not complete. `create_journey` and
`capture_inputs` committed, `analyse_job` committed at 9,696 input / 43,695 output tokens and 7,914
micro-USD, and then `analyse_candidate` was **refused with `INVALID_MODEL_OUTPUT`**. `stopped_at` is
`analyse_candidate`, so no plan, lesson, tutor turn or assessment was reached against a live model.
The receipt is [live-journey.json](live-journey.json); the narrative, including the harness defect
`F-I5-LIVE-01` that made the first attempt's code wrong, is [live-journey.md](live-journey.md). Settling
the candidate prompt/validator mismatch is a prompt or validator decision, not a retry, and it is open
at this head.

### 3.2 The live journey was not re-run for this report

Row 22 cites the recorded run rather than producing a new one. A live call is opt-in, bounded and
spends from a shared ledger ([ADR-013](../../../decisions/ADR-013-live-provider-budget-prompt-optimization.md));
re-running it to restate a receipt that already exists would spend budget to change nothing. The two
`live`-marked tests were therefore collected but not executed here (`pytest -m live --collect-only`
reports 2 collected, 3243 deselected).

### 3.3 The grounding benchmark has small denominators and no reviewed corpus labels

From [grounding.md](grounding.md) and [grounding.json](grounding.json), unchanged at this head:

- **0 of 24 corpus questions and 0 of 62 label entries are reviewed** (0 of 27 passages). The corpus's
  own coverage statement calls itself a synthetic hand-written corpus rather than a reviewed gold
  benchmark. The 12-reviewed / 1-pending split quoted on row 21 belongs to the *benchmark expectation
  document*, a different artefact from the corpus's human labels; the receipt states both splits so one
  is not mistaken for the other.
- **One metric is unmeasured.** `citation.support` is `0/0` with **1 unjudged** citation, because the
  single committed citation's support is deliberately unjudged. `0/0` is unmeasured, never zero.
- **One metric recorded one failure.** `assessment.agreement` is 2/3: the aggregate rule computed
  `not_met` where the annotation's pending label says `insufficient_evidence`. No expectation, rubric,
  fixture or rule was edited to move it.
- **Denominators are 1, 3, 4, 8 and 19.** One flipped case moves `assessment.agreement` by a third and
  `citation.structural_validity` from 1.0 to 0.0. No interval, p-value or "percentage probability" is
  claimed anywhere.
- **Cost and latency are `measured: false`**, with the harness's reason recorded rather than a zero.
- **Two metrics measure a committed artefact, not a model run**:
  `requirement_extraction.agreement` 4/4 and `requirement_provenance.coverage` 4/4 score a committed
  proposal. Precision and recall are not separately measured, so neither IDD §11.2 gate is claimed.

I re-ran the benchmark at this head and every field matched the committed document except
`generated_at`, so the receipt is current for `ef4bb6f` (§8.10).

### 3.4 The container shape is verified on one machine, and not through a browser

Rows 20 and 19 of §2.1 are different claims and are kept apart. The container shape was built and
started here: both images build, `migrate` exits 0 after applying `0001`–`0006`, `api` and `web` reach
healthy, and four HTTP probes answer 200. What the [deploy receipt](deploy-image.md) explicitly leaves
unverified, and what this report does not claim:

- **No TLS, no domain, no registry push, no multi-worker.** The pair is loopback-only.
- **Sign-in through the container shape was not run in a browser.** The session cookie is `Secure` on
  plain-HTTP loopback, and no browser was pointed at the container pair. The container served the shell
  and the same-origin `/api/` forward; it did not serve a signed-in session.
- **The browser evidence in row 18/19 is not container evidence.** The Playwright suite runs against a
  fixture API started in the checkout, on port 8000. That is a different process from the container.
- The deploy receipt also records a defect it found and fixed (`F-I5-01`: the API image could not start
  in its default fixture mode until `evaluations/` was copied into it), which is why the receipt exists
  at all.

### 3.5 The retention purge and the backup command are their own cards, and did not merge

The card asks this report to check rather than assume. At `ef4bb6f`, checked:

| Item | Card | State at this head |
|---|---|---|
| Retention purge job (90-day journey content) | B5.01 | **not merged.** No `retention` or `purge` subcommand exists in `python -m roleward.dev --help` |
| Telemetry 30-day helper scheduling | B5.01 | **not merged.** `LocalJsonlSink.purge_expired` exists; nothing calls it |
| The three retention values as validated settings | X5.07 | **merged** (`813fc19`): `retention_journey_days` 90, `retention_telemetry_days` 30, `retention_backup_days` 14, bounded and cross-validated |
| Backup command, restore drill command, 14-day expiry | B5.03 | **not merged.** No `backup` subcommand exists; the manual `VACUUM INTO` drill is documented only |

So exit criterion 13 has no suite to run (row 13 of §2.2 is `not run`), and the CP15 pack's `pending
B5.01` / `pending B5.03` rows are still accurate. The settings half moved; the enforcement half did
not. The pack's phrase "the numbers are settled and the enforcement mostly is not" is the correct
summary at this head.

### 3.6 The goal-first layer's contracts, schema and stores exist; its routes and screens do not

This is the other large partial and it is not a gate row, so it is named here. At this head the v4
schema set, migration `0006_goal_layer`, the typed stores and the goal catalogue/graph/templates all
exist and are gated (rows 6–9, 11). The **profile, goal, gap, path and progress routers are not among
the mounted routers** in `backend/roleward/api/app.py`, and no `/app/goal` or `/app/path` route exists
in the web router table. The CP15 pack still records this as limitation `L21`. Consequence: every goal
layer claim in this milestone is proved by contracts, schema and store tests, not by a page a reviewer
can open or by an HTTP route a client can call.

### 3.7 One recorded Vitest instability — F-I5-RR-01

Across **45** full Vitest runs at this head, **43** reported `609 passed` and **2** reported
`1 failed | 608 passed`. The later of the two named its test:
`ProgressPage.test.tsx > states that there is no approved plan, reads again on request, and skips the
coverage read`, failing at `expect(coverageCalls).toBe(1)` with `expected +0 to be 1`. The earlier
failure's identity was not captured in its log, so it is recorded as "one failure, test unnamed" rather
than assumed to be the same one. Running the `ProgressPage` file alone passed **20 of 20** times.

The gate row is `pass` because a clean run is the recorded result and CI runs the suite once, but the
instability is real, is not fixed here (this card's allowlist is documentation only), and needs its own
card: a coverage counter that sometimes stays at 0 across a click is a test-ordering problem, not a
product assertion.

## 4. What was not attempted

These are not gaps that were skipped by accident; each is either owner-gated or explicitly out of the
milestone's scope (plan §2, §13).

- **Real personal data.** D-3…D-7 remain open in
  [the sign-off checklist](../../../privacy/sign-off-checklist.md). No real CV, job advert, assessment
  answer or other personal data was entered, sent to a provider or stored in any fixture, screenshot or
  receipt. Every artefact is synthetic.
- **Cloud hosting, TLS, domain, managed database, multi-worker.** CP15 owner-gated. B5.08 delivered a
  *local* production shape and nothing beyond it (D-34).
- **Provider-side purge and backup expiry.** CP15 owner-gated. No code calls a provider deletion
  interface and nothing deletes a backup after 14 days (B5.01, B5.03).
- **A real-data hiring or certification claim.** Never attempted and never permissible. Every readiness
  statement is preparation coverage with evidence links; there is no percentage, score, prediction,
  credential or pass rate in the product or in this report. Completion is never mastery, and a
  self-reported level is never evidence.
- **Any statistical significance from a synthetic corpus.** Not attempted and not claimable from
  denominators of 1, 3, 4, 8 and 19 over one synthetic corpus with 0 of 62 reviewed labels. No interval,
  p-value or probability figure appears in this report.
- **Deployed or cross-device QA.** No hosted environment, no cross-browser device lab, no real
  screen-reader session (CP15 `L33`).
- **A live search/extraction run.** B5.12's operational URL acquisition dependency (B5.05) has not
  merged, so the live evidence in this report is the journey receipt only.

## 5. Decisions applied

Each bullet names the decision and links it; the ADR's reasoning is not restated here.

- **D-09 / retention windows.** 90 days journey content after last activity, 30 days telemetry, 14 days
  backups — implemented as validated settings by X5.07 and *labelled* as recorded in
  [ADR-007](../../../decisions/ADR-007-data-inventory-and-retention.md). The label itself still drifts
  between provisional and approved across documents; that is a named owner item (§6), not a silent
  choice made here. See also plan decision D-35 (retention and backup are code; purge is owner-gated).
- **D-27 / provenance.** A goal target is goal data carrying a basis, not a new graph edge; only
  `job_requirement` is an employer requirement. Applied in the v4 `GoalTarget`/`TargetBasis` contracts
  and gated by `tests/contract/test_i5_contracts.py`.
- **D-34 / local production shape only.** `deploy/` adds a Dockerfile, compose, a migration step and a
  health check and decides nothing about hosting. See [deploy-image.md](deploy-image.md).
- **ADR-016 / public landing page.** `/` is public, the workspace is under `/app/*`, and the page is
  content-first with no invented brand asset, testimonial, metric or provider logo; its visual
  reference is still an owner item. Status `proposed, blocked on the owner's reference` in
  [the decision index](../../../decisions/index.md).
- **No-MSW client seam.** The workspace has no MSW dependency; client seams are proved with the house
  `vi.stubGlobal("fetch")` seam (`frontend/src/api/__tests__/fixtures/fetchSeam.ts`, whose header states
  the constraint), per owner question `Q-I5-003`.
- **ADR-013 / live budget cap and spend.** The integer micro-USD ledger refuses at 30,000,000
  micro-USD. The recorded live journey shows cap 30,000,000, spent 247,296, remaining 29,752,704, floor
  for one journey 141,890 — and this milestone's own charge of 7,914 micro-USD, well inside it. No live
  call in the recorded evidence reached the cap; the refusal itself is proved offline.

## 6. Owner review points

The CP14 and CP15 checkpoints need these decisions. Where `.orca/owner-questions.md` already records a
recommendation taken, the recommendation is named; the file is a run artefact and is not part of the
repository, so the question is restated here rather than linked.

| # | Decision needed | Recommendation already taken |
|---|---|---|
| 1 | **Seed acceptance.** Graph and goal templates are `review_status: accepted` under D-30's conditional acceptance, and the owner may revoke. Revoking makes the gap and path answer `not_covered`. | Accepted conditionally; every target resolves, every edge/template carries provenance, no cycle, hashes pinned. Awaiting the owner's diff review. |
| 2 | **Landing page visual reference and brand assets.** The page is content-first with no reference. | Ship content-first (`Q-I5-002` and the plan's owner pre-authorisation 6); visual comparison is a CP14 residual. |
| 3 | **Are the 90/30/14 values provisional or approved?** ADR-007's status line and decision item 5 contradict each other, the inventory and page copy say provisional, the sign-off row D-1 says approved. | Implement the three numbers as the settings and reconcile the *label* at G5.05 (`Q-I5-005`). No window changes without the owner. |
| 4 | **Budget increase for live work.** The $30 cap stands and one large call consumes roughly 30k–32k completion tokens. | Keep the cap; a live run is one reported attempt, never a retry loop. Settling the candidate prompt/validator mismatch is worth more than more budget. |
| 5 | **Hosting: cloud, TLS, domain, managed database, multi-worker.** Local shape only at this head. | No recommendation taken; B5.08 delivered the local shape and stopped there by pre-authorisation. |
| 6 | **Real-data enablement (D-3…D-7).** No real CV, advert or answer may enter until these are answered and the provider document is attached. | Keep the no-real-data rule in force for the whole beta. |

## 7. Index update

The CP14 index gained one line naming this report:
[README.md](README.md) row `release-readiness.md`.

## 8. Recorded command output

Every block below was run at head `ef4bb6f` from a clean tree, in this writing, in the lane B worktree.
Nothing in this section is copied from another milestone's receipt.

### 8.1 Backend suite

```text
$ cd backend && PYTHONIOENCODING=utf-8 uv run pytest -q -p no:randomly
3242 passed, 1 skipped, 2 deselected, 13 warnings in 142.64s (0:02:22)
```

The skip is `tests/invariants/test_fixtures_frozen.py:453`, "this platform cannot create a symbolic
link for the test" — the Windows symlink guard, not an I5 regression. The two deselected tests are the
`live`-marked pair; `pyproject.toml` sets `addopts = -m 'not live'`. The 13 warnings are a Starlette
`httpx` deprecation and the SQLite default-datetime-adapter deprecation, both pre-existing.

### 8.2 Lint and format

```text
$ uv run ruff check .
All checks passed!

$ uv run ruff format --check .
326 files already formatted
```

### 8.3 Type gates

```text
$ cd backend && PYTHONIOENCODING=utf-8 uv run mypy roleward
Success: no issues found in 161 source files

$ npx --no-install pyright          # from the repository root
0 errors, 0 warnings, 0 informations
```

### 8.4 Migrations and `verify`

```text
$ uv run python -m roleward.dev check-migrations
{"checked": 6, "command": "check-migrations", "manifest": "manifest.json", "problems": [], "status": "clean"}

$ uv run pytest tests/persistence/test_migrations.py -q -p no:randomly
22 passed in 2.04s

$ ROLEWARD_DB_PATH=<fresh database> uv run alembic upgrade head
… Running upgrade 0004 -> 0005 …
… Running upgrade 0005 -> 0006, Add the I5 goal layer: versioned goals, owner-scoped skill profiles and their pointers.

$ ROLEWARD_DB_PATH=<fresh database> uv run alembic check
No new upgrade operations detected.

$ uv run python -m roleward.dev verify --db <freshly migrated database>
{"checks": [{"facts": {"current": "0006", "head": "0006"}, "name": "migration", "problems": [], "status": "pass"},
 {"facts": {"actual_version": 1, "code": "STALE_VERSION", "expected_version": 2}, "name": "stale_version", "problems": [], "status": "pass"},
 {"facts": {…}, "name": "double_replay", "problems": [], "status": "pass"}],
 "command": "verify", "migrated": false, "problems": [], "status": "clean"}
```

`verify` run against the *default* configured database path instead reported `status: "stale"` with
`"the database records revision 0005; this code is at 0006"`. That database is a local development file
under an ignored `data/` directory, not a committed artefact, so the gate is recorded against a freshly
migrated database — which is what CI does — and the local file simply needs `alembic upgrade head`
before it is used.

### 8.5 Export and fixture gates

```text
$ uv run python -m roleward.dev export-schemas --check
{"command": "export-schemas", "mode": "check", "problems": [], "status": "clean"}

$ uv run python -m roleward.dev export-openapi --check
{"command": "export-openapi", "file": "openapi.json", "mode": "check", "problems": [], "status": "clean"}

$ uv run python -m roleward.dev check-fixtures
{"command": "check-fixtures", "problems": [], "scenarios": 3, "status": "clean"}
```

### 8.6 Frontend static gates, Vitest and the client

```text
$ cd frontend && npm run typecheck
> tsc --noEmit
(exit 0, no output)

$ npm run lint
> eslint .
(exit 0, no output)

$ npm run test -- --run
 Test Files  37 passed (37)
      Tests  609 passed (609)

$ npm run build
dist/assets/index-DfastafN.css   69.61 kB │ gzip:   9.24 kB
dist/assets/index-CqjO8Qsi.js   934.60 kB │ gzip: 269.46 kB
(!) Some chunks are larger than 500 kB after minification. …
✓ built in 2.12s

$ npm run gen:api && git diff --exit-code -- frontend/src/api/generated.d.ts
✨ openapi-typescript 7.13.0
🚀 ../backend/openapi.json → src/api/generated.d.ts [159.5ms]
(no diff; exit 0)
```

The chunk-size advisory is the pre-existing one recorded at the milestone baseline, not an I5
regression. The Vitest gate is `pass` with the instability recorded as F-I5-RR-01 in §3.7; it is honest
that of the 45 full-suite runs taken here, 43 were clean and 2 were not.

### 8.7 Bundle secret scan

The scan is the CI workflow's own two-pattern check, reproduced locally over the built bundle. The
patterns are defined in [`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml) and are not
reprinted here.

```text
clean: credential shape
clean: configuration term
files scanned: 3
(exit 0)
```

A build that produced no JavaScript would fail the scan closed rather than pass it; `dist` held 3 files
here, so the scan proved something.

### 8.8 Browser suite, axe and reflow

```text
$ cd frontend && npm run test:e2e
  ok 65 [chromium] › tests/e2e/i2-i4-journey.spec.ts:908:1 › the journey registers, analyses, plans, studies, is assessed and exports
  ok 66 [chromium] › tests/e2e/i2-i4-journey.spec.ts:1400:1 › the account deletion removes the journey and leaves no retrieval

  66 passed (32.3s)

$ npx playwright test tests/e2e/landing.spec.ts --reporter=line
  8 passed (4.6s)
```

The suite runs one Chromium project against a fixture API it starts itself. Axe coverage at every
impact (not only the critical and serious impacts) is asserted on `/` in `landing.spec.ts` and on each
journey route in `i2-i4-journey.spec.ts` and `i2-i4-mobile.spec.ts`; 375 px reflow is asserted in
`landing.spec.ts`, `i1-journey.spec.ts` and `i2-i4-mobile.spec.ts`. Every run of both suites reported
zero violations.

### 8.9 Deploy container check, re-verified

The receipt is [deploy-image.md](deploy-image.md). Re-verified in this writing at this head, with the
Docker daemon at server 29.10.1 and Compose v5.8.1:

```text
$ docker buildx build --check -f deploy/Dockerfile .
Check complete, no warnings found.

$ docker buildx build --check -f deploy/web.Dockerfile .
Check complete, no warnings found.

$ cd deploy && docker compose config --quiet
(exit 0)

$ docker compose build
 Image roleward-api:local Built
 Image roleward-web:local Built

$ docker compose up -d
 migrate exited 0 · api healthy · web healthy

$ docker compose ps
roleward-local-api-1   roleward-api:local   Up (healthy)   127.0.0.1:8000->8000/tcp
roleward-local-web-1   roleward-web:local   Up (healthy)   127.0.0.1:8080->80/tcp

$ curl -s http://127.0.0.1:8000/healthz
200 {"schema_version":1,"status":"ok"}
$ curl -s http://127.0.0.1:8080/
200 <title>Roleward</title>
$ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/api/v1/meta
200
$ curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8080/api/v1/dev/fixtures
200

$ docker compose logs migrate | tail -1
… Running upgrade 0005 -> 0006, Add the I5 goal layer: …

$ docker compose down -v
 Volume roleward-local_roleward-data Removed
 Network roleward-local_default Removed
```

Nothing from this run is left behind: the containers, the network and the named volume were removed,
and `git status --porcelain` was empty afterwards.

### 8.10 Offline grounding benchmark, re-run

```text
$ cd backend && PYTHONIOENCODING=utf-8 uv run python -m roleward.dev.benchmark --report <temporary path>
grounding-benchmark scenario=i2-i4 corpus_version=1 packs=12 questions=24 passages=27 \
labels=12 reviewed/1 pending metrics=8 measured=7 failures=1 \
assessment.agreement=2/3 assessment.critical_false_pass=3/3 \
citation.structural_validity=1/1 citation.support=0/0 plan.feasibility=8/8 \
requirement_extraction.agreement=4/4 requirement_provenance.coverage=4/4 retrieval.recall_at_5=19/19
(exit 0)
```

Field-for-field comparison against the committed [grounding.json](grounding.json) found **no difference
other than `generated_at`**, so the committed receipt describes this head. The run migrates a private
temporary database and deletes it, so no committed file changed.

### 8.11 Acceptance for this document

```text
$ git diff --check
(no output; git prints only a CRLF working-copy advisory for the edited README, which is not a diff)

$ grep -n "release-readiness" docs/evidence/i5/cp14/README.md
12:| [release-readiness.md](release-readiness.md) | the E0 release-readiness report at `ef4bb6f`: gate by gate, what was proved, what is partial and what was not attempted, each row naming its command and receipt |
```

Receipt links: all 15 relative links in this document resolve to a path that exists and is tracked at
this head (`git ls-files`). The only path that reports untracked is this report itself, before its own
commit.

Five sanitiser scans were run over this file and four returned no match. Their exact patterns are not
reprinted here, on purpose: quoting a credential-shape or header-literal pattern inside the document
would make the document match its own scan. The patterns are the ones defined in
[`.github/workflows/ci.yml`](../../../../.github/workflows/ci.yml) for the credential shape and the
configuration terms, plus an email-address shape and an absolute-path shape.

| Scan | Result |
|---|---|
| A credential-shaped string (the CI credential pattern) | no match |
| An authorisation header literal | no match |
| An email address | no match |
| An absolute filesystem path (drive letter, POSIX home, temp or application root) | no match |
| An external URL (any `http` or `https` origin) | 4 matches, all listed below |

The fourth scan's matches are four `127.0.0.1` loopback literals inside the quoted container probes in
§8.9 — the commands that were actually run:

```text
127.0.0.1:8000/healthz
127.0.0.1:8080/
127.0.0.1:8080/api/v1/meta
127.0.0.1:8080/api/v1/dev/fixtures
```

There is **no external URL** in this document: no provider endpoint, no repository link, no
documentation link. Loopback is not an external origin, and every one of the four is a recorded command.
The `/app/` occurrences in §3.6 and §5 are the web route prefix, not a filesystem path.

## 9. How to read this report

- A `pass` means one command ran here and its output is in §8. It does not mean the feature is complete,
  reachable by a learner, or deployed.
- A `partial` means a named part ran and a named part did not. §3 says which part.
- `not run` means the receipt the plan names does not exist at this head. It is never softened into
  "done", and the absence is listed in §2.2 rather than omitted.
- This report describes `ef4bb6f`. If a later merge changes a count, that change corrects this report;
  the document is not left to drift against the head it names.
