# Integrated milestone verification

Status: **internal verification record, 2026-12-07, integrated head `51494f0`.** This record runs the
milestone gates on one head, maps each criterion in the [learning revamp plan](../../../tasks/plan.md)
§5 to the receipt that proves it, and lists what is still open. It claims **no CP14 or CP15 signoff,
no CP-INFER signoff, no beta readiness, no live analysis speed-up and no promotion**. It supplements
[`browser.md`](browser.md), [`visual-direction.md`](visual-direction.md) and the
[inference receipts](../inference/offline-scope.md); it rewrites no earlier milestone record.

## 1. The head this run measured

| Field | Value |
|---|---|
| Branch | `lr-a` (the learning-revamp integration branch) |
| Worktree | `C:/Users/abaza/orca/workspaces/roleward/oystercatcher` |
| Integrated head (`git rev-parse HEAD`) | `51494f0b6182d4ede2cc6eae8b5e6c32d702b329` — "Record the inference offline closeout", 2026-12-07 23:06:24 +0000 |
| Baseline the lane was reset to (LR-03) | `fbe7e09`; 225 commits between it and this head |
| Working tree before and after the run | clean (`git status --porcelain` printed nothing) |
| Card | LR-20, `tasks/todo.md` |

Every gate below ran in this checkout on `51494f0`, in this order, after the tree was confirmed
clean. Nothing was rebuilt from a different commit, no dependency was reinstalled and no generated
artefact was edited. The two inference closeout commits (`86996d0`, `51494f0`) are ancestors of the
head, so the CP-INFER-2 and CP-INFER-3 boxes are part of the tree being verified.

## 2. Preflight — ports and listeners

Port 8000 and the IPv4 origin the Playwright config binds were both free, so no foreign process
interfered with the browser gate. One IPv6-only listener was present and was **reported, not killed**:

```bash
netstat -ano | grep -E ":8000|:5173"
#   TCP    [::1]:5173             [::]:0    LISTENING    52100
curl -s -m 2 -o /dev/null -w "127.0.0.1:5173 -> %{http_code}\n" http://127.0.0.1:5173
# 127.0.0.1:5173 -> 000
curl -s -m 2 -o /dev/null -w "127.0.0.1:8000 -> %{http_code}\n" http://127.0.0.1:8000
# 127.0.0.1:8000 -> 000
```

`000` means nothing answered the IPv4 origins, and `127.0.0.1:8000` was free for the suites that
start the mounted application. PID `52100` is a foreign `[::1]:5173` listener of the shape
`baseline.md` §4 recorded at a different PID (`40236`); it does not bind IPv4, so the suite started its
own `127.0.0.1` server. No listener was killed and no port was reconfigured.

## 3. Gate results, verbatim

Commands run from `backend/` or `frontend/` as stated; `npx --no-install pyright` ran from the
repository root against `pyrightconfig.json`. Each result below is the reporter's own final line,
copied, with the exit status of that command.

### 3.1 Backend (`backend/`)

| Command | Result | Exit |
|---|---|---|
| `uv run pytest -q -p no:randomly` | `4155 passed, 1 skipped, 4 deselected, 13 warnings in 204.22s (0:03:24)` | 0 |
| `uv run ruff check .` | `All checks passed!` | 0 |
| `uv run ruff format --check .` | `424 files already formatted` | 0 |
| `uv run mypy roleward` | `Success: no issues found in 200 source files` | 0 |
| `npx --no-install pyright` | `0 errors, 0 warnings, 0 informations` | 0 |
| `uv run python -m roleward.dev check-migrations` | `{"checked": 7, "command": "check-migrations", "manifest": "manifest.json", "problems": [], "status": "clean"}` | 0 |
| `uv run python -m roleward.dev export-schemas --check` | `{"command": "export-schemas", "mode": "check", "problems": [], "status": "clean"}` | 0 |
| `uv run python -m roleward.dev export-openapi --check` | `{"command": "export-openapi", "file": "openapi.json", "mode": "check", "problems": [], "status": "clean"}` | 0 |
| `uv run python -m roleward.dev check-fixtures` | `{"command": "check-fixtures", "problems": [], "scenarios": 3, "status": "clean"}` | 0 |

The one skip is the platform exclusion the card set already records, and the four deselections are
the opt-in live tests, not silently dropped cases:

```bash
# uv run pytest ... — short summary
SKIPPED [1] tests\invariants\test_fixtures_frozen.py:453: this platform cannot create a symbolic link for the test
```

```bash
uv run pytest -p no:randomly -m live --collect-only -q
# tests/live/test_deploy_gateway.py::test_deploy_probe_and_one_bounded_smoke
# tests/live/test_i5_grounding.py::test_live_grounding_runs_once_and_records_a_sanitised_receipt
# tests/live/test_i5_grounding.py::test_the_sanitiser_scan_detects_a_planted_secret_and_planted_content
# tests/live/test_live_journey.py::test_the_live_journey_records_every_step_bounded_by_the_ledger
# 4/4160 tests collected (4156 deselected)
```

`backend/pyproject.toml` pins `addopts = "-m 'not live' -ra"`, so those four run only when an
operator opts in with credentials and an explicit budget. **No live provider call was made by this
run.**

### 3.2 The `verify` probe on a freshly migrated disposable database

The migration chain was applied to a new temporary file outside the checkout, then probed:

```bash
TMPD=$(mktemp -d)                                   # /tmp/tmp.WkMDxdBrMQ
ROLEWARD_DB_PATH="$TMPD/roleward-verify.sqlite3" uv run alembic upgrade head
# INFO  [alembic.runtime.migration] Running upgrade 0006 -> 0007, Add the durable analysis work registry: one journey-scoped row per async unit of work.
# exit 0

uv run python -m roleward.dev verify --db "$TMPD/roleward-verify.sqlite3"
# {"checks": [{"facts": {"current": "0007", "head": "0007"}, "name": "migration", "problems": [], "status": "pass"},
#             {"facts": {"actual_version": 1, "code": "STALE_VERSION", "expected_version": 2}, "name": "stale_version", "problems": [], "status": "pass"},
#             {"facts": {... "run_id": "run:0190f3a0-0000-7000-8000-0000000000f4"},
#              "name": "double_replay", "problems": [], "status": "pass"}],
#  "command": "verify", "database": "C:\\Users\\abaza\\AppData\\Local\\Temp\\tmp.WkMDxdBrMQ\\roleward-verify.sqlite3",
#  "migrated": false, "problems": [], "status": "clean"}
# exit 0
```

All three probes pass — the migration head is `0007`, a stale-version commit is refused with
`STALE_VERSION`, and a double replay reuses its recorded versions. `"migrated": false` is the probe's
own report that it did not migrate the file itself; the `alembic upgrade head` above did.

### 3.3 Frontend (`frontend/`)

| Command | Result | Exit |
|---|---|---|
| `npm run typecheck` | no output (`tsc --noEmit`) | 0 |
| `npm run lint` | no output (`eslint .`) | 0 |
| `npm run test -- --run` | `Test Files  55 passed (55)` / `Tests  890 passed (890)` / `Duration  19.32s` | 0 |
| `npm run build` | `✓ 564 modules transformed.` / `dist/assets/index-t4YPjd1w.js  1,183.25 kB │ gzip: 333.04 kB` / `✓ built in 2.46s` | 0 |
| `npm run gen:api` | `🚀 ../backend/openapi.json → src/api/generated.d.ts [169.6ms]`; `git status --porcelain` then printed nothing | 0 |
| `CI=1 npm run test:e2e` | `121 passed (2.8m)` | 0 |

`npm run build` finished the bundle but left Vite's chunk-size notice, which is not a failure and was
already present before this milestone: *`Some chunks are larger than 500 kB after minification`*.
`npm run test` printed jsdom's `Not implemented: HTMLCanvasElement's getContext()` noise; it does not
affect any result. The build wrote `frontend/dist/` (ignored by git) — the tracked tree stayed clean.

### 3.4 Browser gate, one suite at a time

The whole browser suite ran once, serially, with one worker (`playwright.config.ts`), after the
port check in §2. Its 121 tests are distributed across the committed specs as
`npx playwright test --list` reports on this head:

| Spec | Tests |
|---|---|
| `shell.spec.ts` | 17 |
| `i2-i4-mobile.spec.ts` | 21 |
| `i5-mobile.spec.ts` | 11 |
| `i2-i4-journey.spec.ts` | 10 |
| `notebook-layout.spec.ts` | 10 |
| `i1-journey.spec.ts` | 10 |
| `i5-journey.spec.ts` | 9 |
| `infer-progress.spec.ts` | 12 |
| `landing.spec.ts` | 8 |
| `learning-revamp.spec.ts` | 8 |
| `i5-golden.spec.ts` | 5 |
| **Total** | **121** |

The axe lines inside that run reported `0 critical or serious, 0 lower-impact` for the `default`,
`empty`, `needs-input` and `error` states.

### 3.5 The CI drift and bundle checks, reproduced locally

The two frontend checks CI adds beside the npm scripts were reproduced from `.github/workflows/ci.yml`
rather than assumed:

- **Client drift.** `npm run gen:api` followed by `git -C .. diff --exit-code HEAD --
  frontend/src/api/generated.d.ts` — the generator rewrote nothing, so the committed client is
  current with the committed `backend/openapi.json`, whose own `--check` is clean in §3.1.
- **Static bundle scan.** The workflow's `scan` function was run with its own patterns
  (`sk_live_|sk_test_|sk-proj-|sk-[A-Za-z0-9]{20,}` and `VITE_|ROLEWARD_|api_key|Bearer `) over the
  fresh `dist/`:

```text
Scanned 3 file(s) under dist: no credential shape, no configuration term.
```

`dist/` was scanned after `npm run build`, so the scan is not proving an empty directory. **No GitHub
Actions run exists for this head**; this is the workflow's own commands, run locally.

## 4. Criteria map — plan §5

Each row names the criterion, the receipt that proves it at this head and the commit that introduced
the receipt. Commits are the merged integration commits recorded in `tasks/todo.md`; the test counts
were re-measured in this run wherever the receipt is a suite.

### 4.1 Resume

| Plan §5 element | Receipt at this head | Layer | Commit |
|---|---|---|---|
| At 375 and 1440 px the default Journey screen shows the activity and time before scrolling | `learning-revamp.spec.ts` → `test_the_journey_shows_the_recommended_activity_and_its_planned_time_before_scrolling`; measured widths in `browser.md` §2.2–2.3; `JourneyPage.test.tsx` (26) | browser UI + unit | `3a80ce6` (LR-19), `3b41784` (LR-09) |
| Keyboard activation opens the matching approved-plan activity | `test_one_keyboard_activation_opens_the_named_activity_in_the_notebook` (the `?activity=<id>&plan=2` producer, pinned lesson/pack/rubric) | browser UI + request log | `3a80ce6`, `c168149` (LR-05) |
| No unexpected plan writes on the named handoff | `test_the_launch_writes_no_plan_change_and_preserves_the_approval` | request log | `3a80ce6` |
| Reload, stale and missing recommendations have explicit outcomes | stale and missing are browser legs (`test_a_changed_recommendation_never_opens_a_different_activity_silently`, `test_a_missing_recommendation_explains_the_state_and_offers_the_existing_destination`); reload and Back follow `activity-launch.md` §3.7 and are unit-covered in `NotebookPage.test.tsx` (53); `journeyRecommendation.test.ts` (10), `NextActivityCard.test.tsx` (5) | browser UI + unit | `3a80ce6`, `c168149` |
| Reading without a rubric has an explicit outcome | `NotebookPage.test.tsx` (53) and `NextActivityCard.test.tsx` — **unit only**; `browser.md` §7 records no browser leg | unit | `c168149`, `2ab75df` |
| First start still asks for approval | the missing-recommendation leg asserts `Start learning`, the open availability form and no launch; `JourneyPage.test.tsx` | browser UI + unit | `3a80ce6` |

Integration suite totals for this criterion: `learning-revamp.spec.ts` 8/8 and its two regression
controls `i5-journey.spec.ts` 9/9, `i5-mobile.spec.ts` 11/11, all inside the 121-test run in §3.4.

### 4.2 Learn

| Plan §5 element | Receipt at this head | Layer | Commit |
|---|---|---|---|
| Objective, tutor and answer action easy to reach at 375, 390 and 1440 px | `screens/notebook-375x812.png`, `screens/notebook-1280x800.png`; `browser.md` §1.1 and §2.2 (390 and 1440 measured); `NotebookPage.test.tsx` (53) | browser UI + capture | `5d35945`/`a0ca866` (LR-10), `2ab75df` (LR-10R) |
| Composer and mobile keyboard leave the focused control readable | `notebook-layout.spec.ts` (`keeps the composer docked and reachable, and sends the message it holds`) and `test_the_composer_keeps_its_scroll_margin_and_docked_position` (`NotebookPage.test.tsx`) | browser UI + unit | `5d35945`, `2ab75df` |
| Cancelled or failed streaming keeps its recovery; validated content and citations stay authoritative | `NotebookPage.test.tsx`, the LR-05 refusal matrix (zero prepare/lesson/session POSTs for stale, missing, unassessable, incomplete, failed-activities and withdrawn-limited), `AssessmentPage.test.tsx` (17) | unit + request log | `c168149`, `71b5585` (LR-15) |
| An allowed citation opens its exact span | `test_a_citation_opens_its_exact_passage_and_returns_focus_on_close` (stored excerpt, locator, span, `… at version 1`, content hash, source, access state, scope, selection, validation) | browser UI + request log | `3a80ce6` |
| Escape or close restores focus and reading position | same test: dialog removed, focus back on the marker, `window.scrollY` unchanged, one `GET` for the span | browser UI + request log | `3a80ce6` |
| Narrow width, reduced motion and axe | `test_the_narrow_journey_from_journey_to_progress_never_pans_sideways` (Journey → Notebook → Progress at 375×812, zero axe violations) plus the 390/1440 measurement legs | browser UI | `3a80ce6` |

The citation and session-restore legs rest on the spec's own stub documents, because the shared I5
fixture publishes neither a lesson citation nor a resumed turn (`browser.md` §5.1). That is a
fixture-coverage gap, not a passing fixture.

### 4.3 See progress and decide

| Plan §5 element | Receipt at this head | Layer | Commit |
|---|---|---|---|
| Path stays readable at 375 px with no horizontal panning for primary actions | `i5-mobile.spec.ts` 11/11 (`test_the_path_page_and_its_change_panel_hold_at_375_px`, `test_the_step_list_reads_without_panning_at_375_px`); `PathPage.test.tsx` (21) | browser UI + unit | `66b8a36` (LR-06) |
| Steps and evidence stay distinct | `test_one_assessment_runs_and_its_progress_reads_back_separately_from_the_step_state` (`i5-journey.spec.ts`), `ProgressPage.test.tsx` (33) | browser UI + unit | `9db762a` (LR-11), `66b8a36` |
| Goal removal, plan approval and path preview surface their consequences first | `GoalPage.test.tsx` (22) names employer targets a revision removed and what the gap then cannot cover; `PlanPage.test.tsx` (25) covers approval; `test_the_path_change_previews_approves_and_declines_without_writing_on_decline` (`i5-journey.spec.ts`), `test_declining_a_preview_leaves_the_path_at_its_version` (`i5-mobile.spec.ts`) | unit + browser UI | `b221a6b` (LR-07), `685fe41` (LR-12), `66b8a36` |
| Export downloads the committed Markdown file | `ExportPage.test.tsx` (32) and `test_the_export_downloads_and_journey_deletion_removes_the_journey` (`i5-journey.spec.ts`, the served-file download) | unit + browser UI | `3439388` (LR-16) |
| Typed deletion confirmation stays reachable, with receipt and error feedback | `SettingsDataPage.test.tsx` (20) and `JourneyData.test.tsx` (6: the exact-title confirmation, the two-step control and the stale-refusal reload) plus the same `i5-journey` deletion leg and `i2-i4-journey.spec.ts`'s `/app/settings/data` axe leg (10) | unit + browser UI | `c0f2919` (LR-17) |
| Mobile navigation, export and data controls remain keyboard reachable | `shell.spec.ts` (17), `i5-mobile.spec.ts` (`test_every_focusable_control_on_the_five_pages_meets_the_44_px_target`, `test_every_page_is_zoomable_to_200_percent_without_losing_content`, `test_reduced_motion_disables_every_transition_on_the_five_pages`) | browser UI | `5e95908` + `483be1c` (LR-14), `3a80ce6` |

### 4.4 Visual review

| Plan §5 element | Receipt at this head | Notes |
|---|---|---|
| 1280×800 and 375×812 comparisons against CP14 | `browser.md` §6 with `screens/journey-1280x800.png`, `notebook-1280x800.png`, `progress-1280x800.png` and their three 375×812 counterparts; `screens/manifest.json` pins `8bdd57e` | Six images, viewport-sized; CP14 "before" set is `docs/evidence/i5/cp14/story-screens/` at `411a765` |
| 390 and 1440 px reviewed | `browser.md` §2.2 table (scrollWidth/clientWidth, controls outside, unfocusable, moving elements) | **Measured, not captured** — no third image set |
| Hierarchy, spacing, wrapping, action emphasis, focus and reduced motion inspected in rendered states | `browser.md` §5 assertions plus `visual-direction.md` (16 documented contrast pairs recomputed within 0.02) and the five concept boards under `concepts/` | The review is an internal reading of captures; no independent reviewer was observed |
| Browser, viewport, commit and screenshot links recorded | `browser.md` header table, §2.1, §3 and `screens/manifest.json` | The images were captured at `8bdd57e`; the spec was re-run at `51494f0` and the committed images were not regenerated |

### 4.5 Build and verify

This criterion is §3 in full. In the plan's own wording: `npm run typecheck`, `npm run lint`,
`npm run test -- --run`, `npm run build` and `npm run test:e2e` all exit 0 at `51494f0`
(§3.3–3.4), and the CI client-drift and bundle checks were reproduced with no diff and no
secret-shaped match (§3.5). The backend half of the milestone is §3.1–3.2: 4155 tests, four drift
gates, `verify` 3/3 and pyright 0.

## 5. Inference workstream at this head

The milestone added the inference workstream on the same branch (`tasks/plan.md` §0). Its checkpoints
are recorded in `tasks/todo-infer.md`; the gates below are the same ones CP-INFER-2 ran, re-run at
`51494f0` in §3, and this table cites the counts each checkpoint recorded at its own head:

| Record | What it states | Receipt |
|---|---|---|
| CP-INFER-2, integration head `7bd9659` | joined application: 4155 backend tests, 121 serial browser tests, frozen `/analyses` digest equal to the `7ea38f5` baseline | `tasks/todo-infer.md` §CP-INFER-2 |
| CP-INFER-3, integration head `86996d0` | offline scope, settings and defaults (worker off, two-way off, v3 pin), variant dispositions, rollout/rollback, known limits | `docs/evidence/inference/offline-scope.md` |
| Scripted analysis comparison | 6 rows, 6 completed, 0 failed, 0 spent, p95 withheld as `sample_too_small`, live disposition `unmeasured` | `docs/evidence/inference/analysis-comparison.md` |
| Scripted learning comparison | 5 rows over 5 frozen cases, 8 observations over 6 kinds, every row `scripted: true` / `unmeasured` | `docs/evidence/inference/learning-comparison.md` |
| Live prompt/reasoning experiment | 18 cells, 33,889 micro-USD of the owner's 2,000,000 cap, stop `completed`; low reasoning 9/9 validated vs 4/9 default, 1/18 exactly verified spans | `docs/evidence/inference/live-prompt-experiment.md` |

The inference tables, worker settings and prompts are unchanged between `86996d0` and `51494f0`
(both commits are documentation only: the offline-scope record and a backlog row, then the inference
closeout), and the drift gates in §3.1 confirm the committed OpenAPI document, the generated client,
the migration manifest and the fixtures still match the tree. The two scripted benchmark commands
were **not re-run in this pass**; their receipts are the ones CP-INFER-3 recorded on the `86996d0`
head, which is an ancestor of this one.

## 6. Branch review — dependencies, contracts and policy

`git log fbe7e09..HEAD` was scoped to the paths a reviewer would want to see changed for an unrelated
reason, and it printed nothing for two of the three groups:

```bash
git log --oneline fbe7e09..HEAD -- frontend/package.json frontend/package-lock.json backend/pyproject.toml backend/uv.lock
# (no commits)
git log --oneline fbe7e09..HEAD -- AGENTS.md .github/workflows pyrightconfig.json
# (no commits)
git log --oneline fbe7e09..HEAD -- backend/openapi.json frontend/src/api/generated.d.ts backend/migrations
# ae18b62 Reserve spend before a queued dispatch and retry explicitly
# a444790 Publish the additive analysis-operation schema
# 076e99f Add the durable analysis work registry
```

- **Dependencies:** none changed since the LR-03 baseline; the newest dependency commit in the whole
  history is `6b5a39c` (2026-12-05), before this milestone's integration run.
- **Policy:** no `AGENTS.md`, workflow or `pyrightconfig.json` change on the branch.
- **Contract:** the three artefact commits belong to the approved inference cards (INF-A02, INF-A03,
  INF-A05) and add the durable work registry and the additive operation routes. The drift gates are
  clean at this head (§3.1, §3.5) and the legacy `/analyses` digest is frozen by INF-A07's contract
  tests, so no existing consumer contract moved silently.

## 7. Remaining limitations

1. **LR-18's public landing slice is parked.** ADR-016 is `proposed`, blocked on the owner's
   visual/content reference, so no public landing review is claimed. The existing `landing.spec.ts`
   (8) and `LandingPage.test.tsx` (9) pass, but they cover the current content-first page, not a
   revamped split hero.
2. **Q-LR-007's retention label is open**, and it is the one stale claim LR-17 left deliberately
   unchanged. `.orca/owner-questions.md`, which the card set cites for Q-LR-007/008/009, is **not
   present in this checkout** (`.orca/` is gitignored and only `receipts/` is checked out), so the
   open questions were read from `tasks/handoff-learning-revamp.md` and
   `docs/evidence/inference/offline-scope.md` instead. `docs/privacy/data-inventory.md` still states
   the retention window as the page does.
3. **CP14 and CP15 are owner reviews and remain open.** This record closes neither, and no owner
   signoff exists for the visual direction (it is provisional internal evidence).
4. **No beta readiness.** No engagement metric, hiring probability or mastery claim is made; the
   PRD's beta metrics keep their own measurement plan.
5. **Browser evidence is fixture-backed.** Every Playwright answer is a committed fixture, a
   spec-local stub or the mounted app in fixture mode; no production authorization, storage or
   provider behaviour is proved there. §5.1 of `browser.md` records the two documents the shared
   fixture still lacks (a lesson citation and a resumable turn).
6. **No live analysis comparison.** The analysis and learning comparisons are scripted and
   `unmeasured`; the 18-cell live prompt experiment is indicative only, was not a promotion, and
   leaves the app on v2 prompts with default reasoning. Two-way Review and the worker stay off.
7. **The agent Deploy credential still fails.** The owner-added agent lanes report
   `401 Invalid or expired token` from the Deploy provider. That is the agent credential, not the
   product `DEPLOY_API_KEY`; this run made no product live call and did not resolve or re-test that
   credential.
8. **The 1440 px pass is a measurement, not a capture**, and the committed captures pin `8bdd57e`
   rather than this head; the spec was re-run at `51494f0` but the images were not regenerated.
9. **Coverage gaps carried from `baseline.md`:** it recorded five routes with no CP14 capture and
   thirteen without a 375 reference, and `browser.md` §7 records `/app/journey/inputs` and
   `/app/journey/review` as still uncaptured. This milestone added the three 375×812 Journey,
   Notebook and Progress captures, but this run did not re-audit the whole route matrix, so no
   corrected count is claimed. The reading-without-a-rubric state is unit-covered only, and the
   citation and session-restore legs rest on spec-local stub documents.
10. **No GitHub Actions run on this head.** The two CI-only frontend checks were reproduced locally
    (§3.5); the four `live` backend tests are deselected by configuration (§3.1) and no live run was
    made. The single skip is the Windows symlink platform exclusion.
11. **The test totals are not an acceptance judgement.** They prove the suites pass at `51494f0`;
    the milestone decision is R5's, and the prototype walkthrough in `browser.md` §1.1 records that no
    independent reviewer was observed.

## 8. What this record does not claim

- No CP14 or CP15 signoff, no CP-INFER signoff and no owner approval of the visual direction.
- No beta readiness, no production readiness and no deployment.
- No live model, live search, real learner data or mounted-route persistence result.
- No live analysis speed-up, no promoted variant and no measured gain over the baseline.
- No hiring probability and no mastery.

## 9. Reproduction

From `backend/`: `uv run pytest -q -p no:randomly`, `uv run ruff check .`,
`uv run ruff format --check .`, `uv run mypy roleward`, `uv run python -m roleward.dev
check-migrations`, `export-schemas --check`, `export-openapi --check`, `check-fixtures`, and
`alembic upgrade head` into a new temporary `ROLEWARD_DB_PATH` followed by
`uv run python -m roleward.dev verify --db <that file>`. From `frontend/`: `npm run typecheck`,
`npm run lint`, `npm run test -- --run`, `npm run build`, `npm run gen:api` (then `git status
--porcelain`), and the serial `CI=1 npm run test:e2e`. From the repository root:
`npx --no-install pyright` and the workflow's bundle-scan function over `frontend/dist`.

One browser suite at a time: confirm `127.0.0.1:8000` and `127.0.0.1:5173` answer `000` first, and
report a foreign listener rather than killing it.
