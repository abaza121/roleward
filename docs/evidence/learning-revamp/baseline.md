# Learning revamp regression baseline

Status: **captured, not signed off.** This is a record of what the learning revamp starts from, at the
agreed base commit, on one branch, in one worktree. It fixes the before side of every later
before/after claim, maps each revamped route to the CP14 capture that covers it, and lists the Data
and privacy page's statements that disagree with the tree so LR-17 can correct them. It fixes nothing
and claims no owner review.

| Field | Value |
|---|---|
| Date of capture | 2026-12-07 (UTC) |
| Branch | `lr-e` |
| Base commit | `fbe7e0919d7ba779c3e4ef58d6c69c94f12f383c` |
| `git rev-parse HEAD` at capture | `fbe7e0919d7ba779c3e4ef58d6c69c94f12f383c` |
| Worktree | `C:/Users/abaza/orca/workspaces/roleward/sandworm` |
| Working tree at capture | clean (`git status --porcelain` printed nothing) |
| Worker | `pi` (Orca worker; terminal `term_f4adcb5d-2c66-4213-aa79-d2f29989db0c`; session `01a25117-5d79-71bb-ab30-dd2462b62f85`) |
| Card | LR-03 (lane E), `tasks/todo.md` |
| Only file written | this document |

At capture `HEAD` equalled the base commit; this document is the one commit on top of it. Nothing
under `frontend/src`, `frontend/tests`, `docs/privacy` or any production path was edited, and
`C:/Python Projects/roleward` was not touched.

## 1. Commands actually run

Every command below ran from `frontend/` unless it says otherwise. Times are wall clock as reported
by the shell, and totals are copied from the tool's own output, not reconstructed.

### 1.1 Listener and ownership check, before the browser run

```bash
curl -s -m 2 http://127.0.0.1:8000/healthz    # exit 28 (timeout), empty body
curl -s -m 2 -o /dev/null -w '%{http_code}' http://127.0.0.1:5173/   # http_code=000, exit 28
netstat -ano | grep -E ':(8000|5173)\s'
```

| Check | Result | Reading |
|---|---|---|
| `127.0.0.1:8000` | no listener in `netstat`; `curl` timed out after 2 s (exit 28) rather than refusing | Nothing served port 8000. The two chosen specs stub the API at the HTTP boundary and need no API process, so no server was started. |
| `127.0.0.1:5173` | `curl` timed out (exit 28, `http_code=000`) | The Playwright origin on IPv4 did not answer, so the suite's own `webServer` could start. |
| `[::1]:5173` | **LISTENING, PID 40236** | A Vite dev server from the owner's other checkout: `node "...\C:\Python Projects\roleward\frontend\node_modules\...\vite\bin\vite.js" --port 5173 --strictPort`, started 2026-12-05 22:08:16, alive throughout and still alive after the run. It was **not** killed, not signalled and not reloaded. It binds IPv6 loopback only, which is why the IPv4 origin stayed free. |
| `frontend/node_modules` | present (Node v24.14.1, npm 11.19.0) | `npm ci` was not run. |

The Playwright config pins `127.0.0.1:5173` with `--strictPort` and `reuseExistingServer: true`
outside CI (`playwright.config.ts:33-39`, `:58-65`). Because no IPv4 server answered, the run started
and stopped its own dev server; connections to `127.0.0.1:5173` were in `TIME_WAIT` after the run and
the foreign IPv6 listener was untouched.

### 1.2 The named browser run (acceptance command 2)

```bash
npm run test:e2e -- tests/e2e/i5-journey.spec.ts tests/e2e/i5-mobile.spec.ts
```

- Start: `2026-12-07T15:21:58Z`. End: `2026-12-07T15:22:15Z`. Shell duration: 17 s.
- Reporter total: **`17 passed (15.2s)`** — 9 tests in `i5-journey.spec.ts`, 8 in
  `i5-mobile.spec.ts`, 8 workers, Chromium project only (`playwright.config.ts:91`).
- Failed: 0. Skipped: 0. Flaky: 0. **No failure name or first error exists to record**, because the
  suite passed at base.
- Tests that ran, in reporter order: the nine `i5-journey` legs (onboarding rail keyboard-only and
  device draft; role goal; project goal; new-stack goal; gap-editor stale conflict; path change
  preview/approve/decline; assessment and read-back; export download and journey deletion; the whole
  journey at 375 px with reduced motion) and the eight `i5-mobile` legs (landing at 375 px; rail
  keyboard and reload; goal page; gap editor; path page and change panel; 44 px targets on the five
  surfaces; reduced motion on the five surfaces; 200% zoom reflow).
- `playwright-report/` and `test-results/` were written and are gitignored (`.gitignore:15`,
  `.gitignore:18`); `git status --porcelain` stayed empty.

### 1.3 Focused unit run (acceptance command 3)

```bash
npm run test -- --run src/features/settings/SettingsDataPage.test.tsx
```

**`Test Files 1 passed (1)` · `Tests 17 passed (17)` · Duration 2.90 s.** The frozen-copy assertions
pass at base, so the strings quoted in §3 are the base's copy.

### 1.4 Optional checks (run because §1.2 was clean)

| Command | Result | Duration |
|---|---|---|
| `npm run test -- --run` | `Test Files 46 passed (46)` · `Tests 734 passed (734)` | 16.36 s |
| `npm run typecheck` | exit 0, no output | 4 s |
| `npm run lint` | exit 0, no output | 10 s |

The full unit run printed two jsdom notices, `Not implemented: HTMLCanvasElement's getContext()
method: without installing the canvas npm package`. They are emitted by a rendering test through
jsdom, do not fail any test and are identical at base; they are recorded here so a later run that
still prints them is not mistaken for a new regression.

### 1.5 Read-only backend inspection

No backend test, server or CLI write was run. The evidence for the privacy audit is source
inspection plus the committed API contract:

```bash
cd backend && PYTHONIOENCODING=utf-8 uv run python -m roleward.dev --help
```

The command list includes **`purge-retention`** ("delete journeys, telemetry files and backups older
than their retention window") and **`backup`** ("write one verified backup and optionally prove it
can be restored"). It is help output only: no command was executed, no database was opened.

`backend/openapi.json` (60 paths) was read as the committed contract generated from the mounted
routers; it lists `POST /api/v1/journeys/{journey_id}/inputs`, `POST …/plans`, `POST …/attempts`,
`POST …/notebook/sources`, `POST …/export`, `POST …/{activity_id}/prepare`, `DELETE /api/v1/account`
and the goal/path routes. That is a contract artefact, not a mounted-route run.

## 2. Route baseline

Width evidence codes. Three of them are the **only** executed measurements in this baseline; the
rest are committed coverage that this card did not run.

| Code | Source | Viewport | Ran here? |
|---|---|---|---|
| `M` | `tests/e2e/i5-mobile.spec.ts` (`MOBILE_VIEWPORT`, line 32) | 375×812, plus 320×640 and 640×900 reflow legs | yes |
| `J` | `tests/e2e/i5-journey.spec.ts` (Playwright `Desktop Chrome`) | 1280×720 | yes |
| `J375` | `tests/e2e/i5-journey.spec.ts` narrow leg (line 971) | 375×667 | yes |
| `G` | `tests/e2e/i5-golden.spec.ts` (`DESKTOP_VIEWPORT` line 233, `PHONE_CAPTURE` in `fixtures/i5GoldenCapture.ts:86`) | 1280×800 and 375×812, 12 pages, axe at every state | no — it writes captures under `E2E_CAPTURE=1` |
| `I24M` | `tests/e2e/i2-i4-mobile.spec.ts` | 375×667, plus 320×640 | no |
| `I24J` | `tests/e2e/i2-i4-journey.spec.ts` | 1280×720 | no |
| `I1` | `tests/e2e/i1-journey.spec.ts` | 1280×720 and one 375×667 leg | no |
| `S` | `tests/e2e/shell.spec.ts` | 1280×720 | no |
| `L` | `tests/e2e/landing.spec.ts` | 1280×720 and one 375×667 leg | no |

`CP14` means the PNG named in the capture column, captured at 1280×800 (desktop set) or 375×812
(phone set). **No Playwright viewport in this repository is 1280×800 except `G`'s**, so a 1280×800
row that cites only `J`, `I24J` or `S` is a 1280×720 measurement and says so.

| Route | Owning lane · card | CP14 capture | 1280×800 evidence | 375×812 evidence | Current head check (`411a765..fbe7e09`) |
|---|---|---|---|---|---|
| `/` | E · LR-18 | `01-landing.png` | CP14; `G` (not run) | **CP14 gap**; `M` landing leg (run); `L` at 375×667 (not run) | **unchanged** |
| `/signin` | E · LR-13 | `02-signin.png` | CP14; `G` (not run); `S`/`I24J` at 1280×720 (not run) | **CP14 gap**; `J` renders it as the guard redirect at 1280×720 and 375×667 but measures nothing | **unchanged** |
| `/register` | **no card names it**; nearest owner E (auth, LR-13) | **gap** | **CP14 gap** and not in `G`; `S` at 1280×720 and `I24J` (not run) | **CP14 gap**; no committed spec measures it at any phone width | **unchanged** |
| `/app/onboarding` | E · LR-08 | `03-onboarding-rail.png`, `14-onboarding-rail-375.png` | CP14; `G`; `J` (run) | CP14 `14`; `M` rail leg (run) | **changed — `de28758`**: `ReviewStep.tsx` and `SkillsStep.tsx` render section and skill headings as `h3` instead of `h4` (axe `heading-order`), and `OnboardingRail.module.css` wraps `h3`. CP14's two captures predate that fix; the heading level change is visually identical (same CSS class), so they remain usable as before/after references. |
| `/app/journey` | A · LR-09 | `04-journey.png` | CP14; `G`; `J` (run, journey-deletion leg) | **CP14 gap**; nearest is `J375` at 375×667 | **changed — `de28758`**: `JourneyForm.module.css` adds a `:focus-within` outline for the `input[type="date"]` field (+17 lines). It is a focus-state addition, so the resting capture is still a valid comparison. |
| `/app/journey/inputs` | D · LR-07 | **gap** | **CP14 gap** and not in `G`; `I1` at 1280×720 (not run) | **CP14 gap**; `I1` at 375×667 (not run) | **unchanged** |
| `/app/journey/review` | D · LR-07 by adjacency (it owns the intake ordering; the route itself is the I1 "Review the analysis" page and **no card names it**) | **gap** | **CP14 gap**; `I1` and `I24J:956` at 1280×720 (not run) | **CP14 gap**; `I1` at 375×667 (not run) | **unchanged** |
| `/app/journey/goal` | D · LR-07 | `05-goal-and-gap.png`, `12-goal-and-gap-375.png` | CP14; `G`; `J` (run) | CP14 `12`; `M` goal page and gap editor (run) | **unchanged** |
| `/app/journey/plan` | D · LR-12 | `07-plan.png` | CP14; `G` (not run) | **CP14 gap**; `J375` and `I24M` at 375×667 | **unchanged** |
| `/app/journey/path` | C · LR-06 | `06-path-and-progress.png`, `13-path-and-progress-375.png` | CP14; `G`; `J` (run) | CP14 `13`; `M` path page and change panel (run) | **unchanged** |
| `/app/journey/notebook` | B · LR-10 (with LR-05) | `08-notebook.png` | CP14; `G`; `J` (run) | **CP14 gap**; `J375` (run) and `I24M` at 375×667 | **unchanged** |
| `/app/journey/assessment` | B · LR-15 | **gap** | **CP14 gap**; not in `G`; `J` reaches it through the lesson handoff (run) | **CP14 gap**; `I24M` at 375×667 (not run) | **unchanged** |
| `/app/journey/progress` | C · LR-11 | `09-progress.png` | CP14; `G` (not run); the two chosen specs do not measure this page at desktop width | **CP14 gap**; `J375` (run) and `I24M` at 375×667 | **unchanged** |
| `/app/journey/readiness` | **no card names it** | **gap** | **CP14 gap**; not in `G`; `I24J` at 1280×720 (not run) | **CP14 gap**; `I24M` at 375×667 (not run) | **unchanged** |
| `/app/journey/export` | C · LR-16 | `10-export.png` | CP14; `G`; `J` (run) | **CP14 gap**; `J375` (run) and `I24M` at 375×667 | **unchanged** |
| `/app/settings/data` | D · LR-17 | `11-data-and-privacy.png` | CP14; `G`; `J` (run); `S` (not run) | **CP14 gap**; `J375` (run) and `I24M` at 375×667 | **unchanged** |

How the head-check column was decided, not guessed:

```text
git log --oneline 411a765..fbe7e09 -- frontend/src
de28758 Make the onboarding outline sequential and ring the date field

git diff --stat 411a765..fbe7e09 -- frontend/src
 .../src/features/journey/JourneyForm.module.css    | 17 ++++
 frontend/src/features/journey/JourneyPage.test.tsx | 98 ++++++++++++++++++++++
 .../features/onboarding/OnboardingRail.module.css  |  6 +-
 .../features/onboarding/OnboardingRail.test.tsx    | 47 +++++++++++
 frontend/src/features/onboarding/ReviewStep.tsx    | 20 +++--
 frontend/src/features/onboarding/SkillsStep.tsx    |  5 +-
 6 files changed, 182 insertions(+), 11 deletions(-)
```

One commit touched `frontend/src` in the range, and it touched only the journey form's CSS and the
onboarding rail (`ReviewStep`, `SkillsStep`, its CSS and two tests). Every other route directory
(`settings`, `landing`, `auth`, `goal`, `plan`, `path`, `notebook`, `assessment`, `progress`,
`readiness`, `export`, `intake`, `review`, `app`) has an empty diff in the range. `411a765` is an
ancestor of `fbe7e09`. The `frontend/tests` side of the range also added `i5-golden.spec.ts` and its
fixture and changed four lines of `i5-journey.spec.ts` (an `h4` → `h3` expectation), which is why the
`h3` fix is a base fact and not a revamp change.

### 2.1 CP14 coverage and gaps

CP14 is the reference package: captured 2026-12-07 from integration head `411a765` (F-PATH-FILE-01
merged), 1280×800 desktop and 375×812 phone, full-page, driven by the committed I5 browser fixture
(`frontend/tests/e2e/fixtures/i5-journey.ts`). Its index records the capture as "a visual record, not
a live-server proof", with every name, identifier and passage synthetic.

- **The eleven distinct pages CP14 captures all map to a revamped route**: landing, sign-in,
  onboarding, journey, goal, path, plan, notebook, progress, export, data and privacy. The phone set
  repeats only three of them: onboarding, goal and path.
- **Five revamped routes have no capture at all**: `/register`, `/app/journey/inputs`,
  `/app/journey/review`, `/app/journey/assessment` and `/app/journey/readiness`. `/app/contracts` is
  also uncaptured but is not a revamp route. Of the five, `/register` and `/app/journey/readiness`
  are not named by any revamp card.
- **Thirteen of the sixteen routes have no 375×812 reference**: landing, sign-in, register, journey,
  inputs, review, plan, notebook, assessment, progress, readiness, export and data — all except
  onboarding, goal and path. Several have a 375×667 browser proof instead (`J375`, `I24M`), which is
  a different viewport from the reference set.
- **Two captures predate a code change on their own route** (`de28758`, see the table). Both are
  focus/heading-level changes with no resting visual difference, but a reviewer comparing pixels
  should know.

The index's own limitations, quoted verbatim:

> - A **project or new-stack goal with a plan**: the planner cannot plan either kind yet
>   (F-I5-ASSETS-01), so those goals stop at goal, gap and path. L5.05 and L5.06 are parked on that
>   finding.
> - A **live provider answer**: every document is a fixture. The one opt-in live run recorded
>   `provider_family: free` with `configured_family: brave`; the Brave arm is unproved.
> - **Real data**: none is enabled (D-3…D-7 are owner-gated).

In summary: **no project or new-stack plan, no live provider answer, no real data.** A later route
capture must not claim to show any of the three.

## 3. Privacy claims audit

Scope: the five disclosure sections of `/app/settings/data`
(`frontend/src/features/settings/SettingsDataPage.tsx`) and the two deletion regions it mounts
(`JourneyData.tsx`, `AccountData.tsx`). Frozen legal-style wording is left alone unless it is
factually wrong; the frozen-copy test was not changed.

Evidence layers used in the table:

- **component test** — Vitest + Testing Library over the page and its mounted regions. Proves render,
  copy and anchors, never persistence or authorization.
- **stub browser** — Playwright with `page.route`. Proves rendering, focus and layout; never
  persistence or authorization.
- **contract** — the committed `backend/openapi.json` and the committed schemas, generated from the
  mounted routers. Proves a path exists in the contract, not that a row was written.
- **source inspection** — reading the backend/frontend source at `fbe7e09`. Proves what the code
  does on the path read; not an execution.
- **mounted route** — a FastAPI test client or real SQLite run. **Not used in this baseline; no
  mounted-route evidence is claimed by any row.**
- **documentation only** — a statement in `docs/`, ADR, inventory or CP15 with no code behind the
  claim being checked.

| # | Section | Claim (quoted) | Frozen copy asserted in test | Current evidence | Layer | Status | Correction LR-17 should consider |
|---|---|---|---|---|---|---|---|
| 1 | What this build stores | "The engine tables for versioned records, the event journal, operation runs and replay keys exist in the database." | `SettingsDataPage.test.tsx:26-54` (`STORED_DISCLOSURE`), exact-match `:452-457` | `backend/migrations/versions/0005_i2_i4_derived.py`; `metadata.py`; the table families in `JOURNEY_DELETION_TABLES`, `engine/runtime/deletion.py:96-120` | contract + source inspection | **supported** | none |
| 2 | What this build stores | "…and no route writes analysis, plan, lesson, source or assessment content yet." | `SettingsDataPage.tsx:89`; `SettingsDataPage.test.tsx:51` | Mounted routers write all five: `routes/analysis.py:578`, `routes/plans.py:750`, `routes/notebook.py:986` (prepare → pack + lesson), `routes/inputs.py:785` (`source`), `routes/assessment.py:544`, `:635`; `openapi.json` carries every path | contract + source inspection | **stale** (overstates absence) | Replace with what the routes commit, and name the content families the database now holds. Update `STORED_DISCLOSURE` and its assertion. |
| 3 | What this build stores | "Nothing else is stored. This build holds no CV, job advert, source pack, assessment or evidence record, and no running server writes a table that would hold one." | `SettingsDataPage.tsx:93-95`; `SettingsDataPage.test.tsx:53-54` | `POST …/inputs` writes the private CV/advert text as a `source` record (`routes/inputs.py:785`, inventory "Private job/CV text"); packs and passages under `records(pack)`, `passages`, `passage_fts`; attempts/evaluations/evidence under `records`, `projections` — inventory rows "Source packs, snapshots and passages", "Attempts, evaluations and reviews", "Evidence and skill projections" | contract + source inspection | **stale** (directly contradicted) | Replace with the categories the build now stores and keep the synthetic-only restriction, which is still true (D-3…D-7 open). Update `STORED_DISCLOSURE`. |
| 4 | What this build stores | "the server appends one JSON object per line to `<storage path>/telemetry/events-YYYY-MM-DD.jsonl`" | `SettingsDataPage.tsx:76-78`; `SettingsDataPage.test.tsx:43-44`; assertion `:375` | `telemetry.py:19`, `:103-106` (`EVENT_FILE_PREFIX`/`SUFFIX`); sink writes under `settings.storage_path` (`app.py:3684`) | component test + source inspection | **supported** | none |
| 5 | What this build stores | "A line holds only the event name, the UTC time, the request identifier, the method, the matched route template, the response status, the duration and, on a failure, the typed error code." | `SettingsDataPage.tsx:78-85`; `SettingsDataPage.test.tsx:45-47`; assertions `:377-381` | The allowlist is per event: request events carry `method`/`route`/`status_code`/`duration_ms`; a domain event carries `route`/`status_code` only; an operation event adds `operation`, and `retrieval_completed` adds `count` (`telemetry.py:233-273`). Emitters: `routes/journeys.py:361,544`, `routes/auth.py:241,293,385`, `routes/assessment.py:626,713,856`, `routes/export.py:324`, `routes/deletion.py:381` | component test + source inspection | **stale** (incomplete, and "only" is too strong) | State the shape per event family, including `route`, `status_code`, `operation` and `count`, and keep the "no email, password, token, CSRF, identifier, title, query, body" guarantee, which holds. Update `STORED_DISCLOSURE` and the assertion block. |
| 6 | What this build stores | "Request log lines on the server: a request identifier, the method, the path, the response status and how long it took. Request bodies, headers, query strings and tokens are not logged." | `SettingsDataPage.tsx:71-75`; `SettingsDataPage.test.tsx:279-294`, assertion `:293` | `api/middleware.py:10-16`, `:331-340`; inventory row "Operational request log" | component test + source inspection | **supported** | none |
| 7 | What this build stores | Account, session and journey fields as listed | `SettingsDataPage.tsx:50-70`; `SettingsDataPage.test.tsx:279-317` | inventory rows "Account", "Session", "Journey read model"; `adapters/persistence/sqlite/accounts.py`; `settings.py:108` (`data/roleward.sqlite3`) | component test + source inspection | **supported** | none |
| 8 | Model providers | "This build runs in fixture mode by default, and fixture mode makes no call to a model provider." | `SettingsDataPage.tsx:105-106`; `PROVIDER_DISCLOSURE` `SettingsDataPage.test.tsx:62-78`; assertion `:341` | `settings.py:503` (`llm_mode` defaults to `LlmMode.FIXTURE`) and `:357` (fixture is "the only mode CI runs"); inventory "Provider processing"; `routes/dev_fixtures.py` serves frozen scenarios only under `ROLEWARD_ENV=dev` | source inspection | **supported** | none |
| 9 | Model providers | "The server settings already accept a live mode, but this build contains no live transport, so no configuration can send a request to a provider today." | `SettingsDataPage.tsx:110-112`; `SettingsDataPage.test.tsx:66-67`; assertion `:342` | `backend/roleward/adapters/llm/live.py:932` (`class LiveGateway`, Chat Completions over `httpx`); `settings.py:38-57`, `:247-249`, `:290-293` (`ROLEWARD_LLM_MODE`, base URL, model, `SecretStr` key); live runs recorded in CP13 and inventory "Provider processing" | source inspection | **stale** (factually wrong) | Replace with: a live transport exists behind `ROLEWARD_LLM_MODE=live` plus an operator key; fixture mode is the default and CI never sets live. Update `PROVIDER_DISCLOSURE` and assertion `:342`. |
| 10 | Model providers | "Live mode is a future condition, not a current capability." | `SettingsDataPage.tsx:114`; test `:68-73`; assertion `:343` | same as row 9 | source inspection | **stale** | Same correction as row 9. |
| 11 | Model providers | "No provider retention is assumed." | `SettingsDataPage.tsx:118-121`; assertion `:344` | inventory "Provider processing" and "No provider retention is assumed"; CP15 `retention.md` §6 | documentation only + source inspection | **supported** | none |
| 12 | How long data is kept | "The retention defaults are 90 days, 30 days and 14 days." | `SettingsDataPage.tsx:133`; `RETENTION_DISCLOSURE` `SettingsDataPage.test.tsx:81-94`; assertions `:357-359` | `settings.py:154-162` (`DEFAULT_RETENTION_JOURNEY_DAYS` 90, telemetry 30, backup 14), `:577-585` | component test + source inspection | **supported** | none |
| 13 | How long data is kept | "All three are provisional pending legal review and are not approved policy." | `SettingsDataPage.tsx:133-135`; test `:83-85`; assertion `:360` | Sign-off row D-1: "**answered 2026-12-05** — all three values confirmed by the owner and promoted … to approved policy"; `ADR-007` status line "accepted … D-1 confirmed"; ADR-007 decision item 5 still says "provisional … None is approved policy"; inventory line 14 and 115 say provisional. CP15 `retention.md` §1.2 and `limitations.md` L12 record the disagreement as **owner-gated** | documentation only (contested) | **stale** if D-1 governs; no tree fact settles it | Do **not** flip the copy on this card's authority: the label is an owner decision recorded as pending at CP15. Either keep the sentence and correct ADR-007/decision-index/D-1, or adopt "approved" and change the page, the inventory and ADR-007 item 5 in one change. Row names `RETENTION_DISCLOSURE:83-85` and assertion `:360`. |
| 14 | How long data is kept | "No purge job exists yet." | `SettingsDataPage.tsx:151`; test `:86`; assertion `:361`; **also asserted in the stub browser** at `shell.spec.ts:644` (`/no purge job exists yet/i`) | `python -m roleward.dev purge-retention` exists (`dev/cli.py:1124-1132`; `dev/retention.py:1`) and applies all three windows once; `backup` exists (`dev/cli.py` command list). Nothing schedules either | source inspection + committed CLI help | **stale** | Replace with: an explicit, dry-runnable `purge-retention` command exists and applies the three windows; **nothing schedules it**, so nothing is deleted on a timer. Update page, `RETENTION_DISCLOSURE`, assertion `:361`, and `shell.spec.ts:644`. |
| 15 | How long data is kept | "Nothing is deleted on a timer today" | `SettingsDataPage.tsx:151`; test `:86` | `dev/retention.py` docstring states there is no scheduler, and a search of `backend/roleward` for a timer, cron entry, startup action or background task calling the purge finds none | source inspection | **supported** | none |
| 16 | How long data is kept | "…so these numbers are obligations that still have to be implemented, not behaviour you can rely on." | `SettingsDataPage.tsx:152-153`; test `:87-88`; assertion `:362-363` | All three are implemented as one manual command (`dev/retention.py` journeys/telemetry/backups; backups command `dev/backup.py`), with the same inclusive boundary as `LocalJsonlSink.purge_expired` | source inspection | **stale** | Say the numbers are implemented but unscheduled and operator-run, and that only a run enforces them. |
| 17 | How long data is kept | "the 30-day value is implemented as a `purge_expired` helper, but no scheduler calls it, so event files stay until an operator removes them." | `SettingsDataPage.tsx:155-158`; test `:89-91`; assertions `:396-399` | `telemetry.py:113` (`TELEMETRY_RETENTION_DAYS = 30`), `LocalJsonlSink.purge_expired`; `dev/retention.py` calls it via `purge-retention`; no scheduler | component test + source inspection | **supported** (one qualification: an operator can now run a command rather than delete files by hand) | Optional: add that `purge-retention` invokes the helper. Not a factual defect. |
| 18 | How long data is kept | "The 30-day value is provisional pending legal review." | `SettingsDataPage.tsx:158`; test `:91` | same as row 13 | documentation only (contested) | **stale** if D-1 governs | Same correction as row 13. |
| 19 | Export and deletion controls | "Export exists for a journey. … lists its sources by metadata only" | `SettingsDataPage.tsx:169-173`; assertion `:417` | `routes/export.py:249,333`; inventory "Journey exports"; `i5-journey.spec.ts:873` downloads the note (stub browser, run) | component test + stub browser | **supported** | none |
| 20 | Export and deletion controls | "Deletion exists for the account. … keeps one hashed receipt … asks you to type the account's email address, and it refuses a confirmation that is out of date." + anchor `#account-deletion` | `SettingsDataPage.tsx:175-183`; `SettingsDataPage.test.tsx:241-260`; `AccountData.tsx:33,143` | `routes/deletion.py:302,443`; inventory "Deletion receipts"; stub browser `shell.spec.ts:622-680` (not run) and `i2-i4-journey.spec.ts:1443` (not run) | component test + contract + source inspection | **supported** | none |
| 21 | Export and deletion controls | "Deleting one journey is available. … it keeps your skill profile … asks you to type the journey title" + anchor `#journey-deletion` | `SettingsDataPage.tsx:185-193`; test `:404-433`; `JourneyData.tsx:39,293` | `routes/deletion.py`; `engine/runtime/deletion.py:96-122`; `i5-journey.spec.ts:873` (run) | component test + stub browser | **supported** | none |
| 22 | Export and deletion controls | "Deleting one source of a journey is also available there. It removes that source's stored text, the passages cut from it and their search index rows … what you proved in an attempt or an evaluation is not removed." | `SettingsDataPage.tsx:195-199`; test `:420-423`; `JourneyData.test.tsx:68-71` | `JourneyData.tsx:237-276` (`deleteSource`); `DELETE …/sources/{source_id}` in `openapi.json` and inventory "Notebook selection and private uploads" | component test + contract | **supported** (no stub-browser source deletion exists; component test only) | none |
| 23 | Asking for removal today | "An operator can still remove data by hand from the SQLite file, and that is the only route for a backup taken with the documented backup command." | `SettingsDataPage.tsx:216-219`; test `:435-450` | `dev/retention.py` deletes backup files older than `retention_backup_days`, and the documented `backup` command writes the name it recognises; account deletion still does not reach a copy | source inspection | **stale** ("only route") | Say the operator route is what remains for a copy **inside** the 14-day window, and that `purge-retention` removes older copies when an operator runs it. Nothing schedules it. |
| 24 | Page lede | "It is a description of the build, not a policy, and it names the controls that do not exist yet instead of implying them." | `SettingsDataPage.tsx:33-35`; test `:520-533` (no forbidden vocabulary) | page contains no certification, guarantee, regulation or encryption claim; `FORBIDDEN_PHRASES` assertion passes | component test + stub browser (`shell.spec.ts:671-680`, not run) | **supported** | none |
| 25 | Notice | "Do not enter a real CV, a real job advert or anything about a real person." | `SettingsDataPage.tsx:37-40`; assertions `:427-429` | inventory "What may not enter the system yet"; sign-off checklist D-3…D-7 open | component test + documentation | **supported** | none |

**Counts: 25 material claims audited — 15 supported, 10 stale, 0 unverified.** Nothing was left
`unverified`: every claim could be traced to either a test assertion or a source path at `fbe7e09`.
The ten stale rows are #2, #3, #5, #9, #10, #13, #14, #16, #18 and #23, and they are nine distinct
defects, because #13/#18 are one sentence repeated and #9/#10 are one paragraph.

### 3.1 Handoff to D (LR-17): confirmed defects

Ordered by risk. Every line number is at `fbe7e09`. The frozen-copy test must move with each copy
change; that is LR-17's change, not this card's.

1. **The page says there is no live transport, and there is one.** Page
   `frontend/src/features/settings/SettingsDataPage.tsx:110-115`; frozen string
   `SettingsDataPage.test.tsx:62-78` (`PROVIDER_DISCLOSURE`); assertions `:342-343`; wrong since
   `backend/roleward/adapters/llm/live.py:932` and the `ROLEWARD_LLM_MODE` block in
   `backend/roleward/api/settings.py:38-57`. Recommended: "A live OpenAI-compatible transport exists
   behind an explicit operator mode; fixture mode is the default, CI never sets live, and no
   configuration in this repository's tests can call a provider."
2. **The page says no route writes analysis, plan, lesson, source or assessment content.** Page
   `:89`; frozen string `SettingsDataPage.test.tsx:51`. Contradicted by `routes/inputs.py:785`,
   `routes/plans.py:750`, `routes/notebook.py:986`, `routes/assessment.py:544` and
   `routes/analysis.py:578`, all listed in `backend/openapi.json`. Recommended: name the five
   families as committed content and keep the rule that evidence is minted only by an accepted
   evaluation (inventory row "Attempts, evaluations and reviews").
3. **The page says the build holds no CV, job advert, source pack, assessment or evidence record.**
   Page `:93-95`; frozen string `SettingsDataPage.test.tsx:53-54`. Contradicted by the `source`
   record written at `routes/inputs.py:785` and by inventory rows "Private job/CV text", "Source
   packs, snapshots and passages", "Attempts, evaluations and reviews", "Evidence and skill
   projections". Recommended: list the categories and keep "synthetic content only" (D-3…D-7 open).
4. **The telemetry field list is incomplete and overstated as "only".** Page `:78-85`; frozen string
   `SettingsDataPage.test.tsx:45-47`; assertions `:377-381`. Current allowlist
   `backend/roleward/api/telemetry.py:233-273` adds `operation` and `count`, and a domain event
   carries `route`/`status_code` without `method`/`duration_ms`. Recommended: describe the three
   event families or say "one closed, per-event allowlist of request fields plus a registered
   operation name and a bounded count".
5. **"No purge job exists yet" is wrong.** Page `:151`; frozen string `SettingsDataPage.test.tsx:86`;
   assertion `:361`; **stub-browser assertion** `frontend/tests/e2e/shell.spec.ts:644`. The command
   exists: `backend/roleward/dev/cli.py:1124-1132` and `backend/roleward/dev/retention.py:1`.
   Recommended: "An operator can run `purge-retention` once to apply the three windows; nothing
   schedules it, so nothing is deleted on a timer." Update both tests.
6. **"These numbers … still have to be implemented" is wrong.** Page `:151-153`; frozen string
   `SettingsDataPage.test.tsx:86-88`. All three windows are implemented in `dev/retention.py`
   (journeys, telemetry files and backups) and the backup command exists. Recommended: implemented
   but unscheduled and operator-run.
7. **"The only route for a backup" is wrong for copies past 14 days.** Page `:216-219`; test
   `:435-450`. `dev/retention.py` removes backup files older than the configured window when the
   command runs. Recommended: scope the operator route to copies inside the window and name the
   command, keeping "account deletion does not reach a backup".
8. **The retention status label is contested, not merely wrong.** Page `:133-135` and `:158`; frozen
   string `SettingsDataPage.test.tsx:83-85` and `:91`; assertion `:360`. Sign-off D-1 and ADR-007's
   status line say approved; ADR-007 decision item 5, inventory lines 14/115 and this page say
   provisional. CP15 `retention.md` §1.2 and `limitations.md` L12 record the conflict as
   **owner-gated**. Recommended: no copy change until the owner records one label; then change the
   page, the inventory and ADR-007 in one commit.
9. **The evidence D is told to trust is itself stale.** `docs/privacy/data-inventory.md:14-15`,
   `:108`, `:116`, `:155` still say no purge job and "nothing enforces" any value, while the same
   file's rows at `:66`, `:86` and `:110` describe `purge-retention` and the `backup` command — an
   internal contradiction. `docs/evidence/i5/cp15/retention.md:15`, `:24-27`, `:126`, `:199-204`,
   `docs/evidence/i5/cp15/README.md:34`, `:36`, `:37` and `limitations.md` L7-L9 all describe the
   absence of a purge job, the retention settings and a backup command, while
   `42fa6ed` (retention purge) and `7095e2a` (backup command) are ancestors of the base commit. The
   pack was last written at `e0b2336` and `4335a9a`, both ancestors of base, so the rows are stale at
   `fbe7e09` whichever branch order produced them. `docs/decisions/ADR-007-…md` context items 1 and 3
   repeat the same superseded facts.
   Recommended: LR-17 corrects the page and the inventory in one change and cites the tree, not
   CP15; the CP15 pack and the ADR context are a separate owner-visible correction because CP15's
   review is still open.

Not a defect, recorded so nobody "fixes" it: the page's "provisional" wording is **not** a legal
promise, and the notice "no real personal data yet" is still correct (D-3…D-7 open). Both stay.

## 4. Existing failures and limitations

### 4.1 Pre-existing at base (recorded, not fixed here)

| # | Finding | Owning card |
|---|---|---|
| B1 | Ten stale Data and privacy claims, nine distinct defects (§3.1 items 1–7 and 9; item 8 is owner-gated) | **LR-17** (D) |
| B2 | `shell.spec.ts:644` asserts the stale "no purge job exists yet" sentence in the stub browser, so the copy change must move that assertion too | **LR-17** |
| B3 | Data inventory contradicts itself on the purge (lines 14-15/108/116/155 vs 66/86/110) and still lists revisions `0001`–`0005` while `0006_goal_layer.py` exists | **LR-17** (page/inventory), with the inventory correction recorded there |
| B4 | CP15 `retention.md` §1.1/§2/§3, §8 rows and `README.md` status rows say the purge, its settings and the backup command do not exist; the commands predate the pack's own head. CP15's owner review stays open | **CP15 (owner)** — not LR-17, and not this card |
| B5 | ADR-007's context items 1 and 3 describe the H4 build (no live transport, no purge, no export/deletion) beside a D-1-approved status line | **CP15 (owner) / LR-17** to cite the tree; the ADR edit is a decision record change |
| B6 | The retention status label disagrees across ADR-007, the inventory, the sign-off row D-1 and the page (CP15 `retention.md` §1.2, `limitations.md` L12) | **CP15 (owner)** |
| B7 | The engine cannot plan a project or new-stack goal (F-I5-ASSETS-01); those goals stop at goal, gap and path | **CP14 limitation**, unchanged; LR-07/LR-12 must not promise it |
| B8 | The last recorded live journey stopped at `analyse_candidate` with `INVALID_MODEL_OUTPUT` (CP15 L23) | **CP14/CP15 (owner)**; no lane may claim a live end-to-end run |
| B9 | Two jsdom `getContext()` notices in the full unit run, non-failing and pre-existing | none; recorded so a later run is compared correctly |
| B10 | Code coverage gaps in this baseline: 7 of the 9 committed e2e specs were not run, and 5 revamped routes have no CP14 capture | each route's owning card (§2) |

No test failed at base. Nothing in B1–B10 is a new regression, and none of it was fixed here.

### 4.2 Not verified by this baseline

- **Mounted-route behaviour.** No FastAPI test client, no real SQLite, no server process. Every
  "the route writes X" statement is contract or source inspection, not persistence. Whether a row
  lands, whether authorization scopes it, and whether deletion cascades remain unproven here.
- **The rest of the browser suite.** `shell.spec.ts`, `landing.spec.ts`, `i1-journey.spec.ts`,
  `i2-i4-journey.spec.ts`, `i2-i4-mobile.spec.ts`, `notebook-layout.spec.ts` and `i5-golden.spec.ts`
  were not run. They remain the named proofs for `/register`, `/app/journey/inputs`,
  `/app/journey/review`, `/app/journey/readiness`, the account deletion and the 1280×800/375×812
  capture matrix.
- **1280×800 measured in a run.** The two named specs measure 1280×720 and 375×812/375×667. CP14
  images are 1280×800; `i5-golden.spec.ts` measures 1280×800 but was not run.
- **390 px and 1440 px**, which `tasks/plan.md` §5 asks the revamp to review.
- **Live provider.** No live call, no provider probe, no spend.
- **Accessibility beyond the two specs.** `i5-journey.spec.ts` runs axe on each leg and asserts zero
  violations at every impact; no separate axe sweep of the other routes ran here, and no real
  screen-reader session is recorded anywhere in the tree (CP15 L33).
- **CP14/CP15 sign-off.** Both remain open owner reviews. This document neither claims nor closes
  them.

## 5. Evidence layers, and what kind of browser was used

- **component test** — Vitest + Testing Library, jsdom, stubbed `fetch`. Proves render, copy,
  anchors, focus behaviour of the page itself; proves nothing about a server.
- **stub browser** — Playwright Chromium with every API answer fulfilled by `page.route` from a
  committed fixture. Proves rendering, layout, keyboard and console cleanliness. **A stub browser
  run proves rendering, never persistence or authorization.**
- **contract** — `backend/openapi.json` and committed schemas generated from the mounted routers.
- **source inspection** — reading source at `fbe7e09`; the code path is proved by reading, not by
  running.
- **mounted route** — FastAPI test client or real SQLite. **Not used in this baseline.**
- **documentation only** — inventory, ADR, CP14/CP15 statements with no execution behind the claim.

**No live browser was used beyond the repository Playwright run.** That run used the repository's own
`playwright.config.ts`: Chromium (`devices["Desktop Chrome"]`, 1280×720), and the suite's own
`test.use({ viewport: { width: 375, height: 812 } })` plus its 320×640 and 640×900 legs. No manual
browser session, no other browser engine, no device, no extension and no screenshot tool was opened.
No screenshot was added: the allowlist for this card is this document alone.

`CP14` is a visual record at 1280×800/375×812 and is not behaviour evidence; this card cites it as
the before reference, not as proof. `CP15` is an operations pack and is not behaviour evidence either;
where it disagrees with the tree (§3.1 defect 9), the tree governs.

## 6. What this baseline does not prove

- **No mounted-route persistence.** Nothing here proves a row was written, scoped, versioned or
  deleted by a server. Every content claim is contract or source inspection.
- **No live provider.** No model call, no search call, no spend, no provider capability.
- **No CP14 or CP15 sign-off.** The captures and the operations pack remain owner reviews; this card
  neither claims nor resolves them.
- **No beta readiness.** Synthetic content only; D-3…D-7 open; no hosting, TLS, domain, managed
  database or purge schedule (CP15 §1 and L1-L13).
- **No "before" for the five routes without a capture, and no 1280×800 measurement in a run.**
  Those are gaps named in §2, not zeros.
- **No claim that the revamp starts from a clean privacy position.** It starts from nine stale
  defects (ten stale claim rows), listed for LR-17.

## 7. Acceptance state

| Acceptance command | Expected | Actual |
|---|---|---|
| `curl -s -m 2 http://127.0.0.1:8000/healthz` | refused, or a listener recorded with its owner | no listener; `curl` exit 28 after 2 s (§1.1) |
| `npm run test:e2e -- tests/e2e/i5-journey.spec.ts tests/e2e/i5-mobile.spec.ts` | passes at base | `17 passed (15.2s)` (§1.2) |
| `npm run test -- --run src/features/settings/SettingsDataPage.test.tsx` | passes, so the frozen copy is the base's copy | `17 passed (17)` in 1 file (§1.3) |
| `git show --name-only HEAD` after the one commit | only this file | only this file, checked after the commit; the SHA is in the commit and the worker report |
| `git status --porcelain` | empty | empty at capture and after the commit |
