# The redesigned learner journey in the browser

Status: **recorded, not signed off.** This document records the redesigned learner journey as one
reproducible browser story, captures it at the milestone's two viewports, pairs those captures with
the CP14 baseline, and lists what the run does not prove. It claims no CP14 or CP15 approval, no beta
readiness and no live model, search or persistence behaviour.

| Field | Value |
|---|---|
| Date of run | 2026-12-07 (UTC); the capture run wrote its six images and manifest at 18:03 |
| Branch | `lr-d` |
| Commit the run measured (`git rev-parse HEAD`) | `8bdd57ed4f70313eefea6cc30d89fd46f4c3afe7` — "Merge the scripted benchmark command" |
| Worktree | `C:/Users/abaza/orca/workspaces/roleward/comber` |
| Working tree at capture | clean apart from this card's own two paths (`git status --porcelain` listed the new spec and `docs/evidence/learning-revamp/screens/`) |
| Worker | `pi` (Orca worker; terminal `term_fe2c9ea6-4b8d-44bf-b4e9-65aa132b2c67`; session `01a251a1-0995-72cc-9524-7609764a6f05`) |
| Card | LR-19 (lane D), `tasks/todo.md` |
| Files written | this document, `screens/` (six PNGs and `manifest.json`), `frontend/tests/e2e/learning-revamp.spec.ts` |
| Node / Playwright / Chromium project | v24.14.1 / 1.65.2 / `devices["Desktop Chrome"]`, the repository's own `playwright.config.ts` |

`HEAD` at capture was `8bdd57e`; the captures and this document are the one commit on top of it, so
the manifest's `commit` names the tree the images were taken from and the commit that follows names
the review. No production file, fixture, config, dependency, i5 spec or `tasks/todo.md` line was
edited.

## 1. The scenario and its steps

One synthetic, backend-role journey standing at the point where a learner returns to preparation:
the account has one journey, one goal, one approved plan version (`2`), four scheduled activities and
a stored notebook session. Every document is answered at the HTTP boundary by the committed I5 browser
fixture (`frontend/tests/e2e/fixtures/i5-journey.ts`), so no backend, database, provider or port 8000
is involved; the pages still reach their reads only through `src/api/*`, so the client's own guards
run.

The story, in the order the suite drives it:

1. **Return to Journey.** At 375×812 and 1280×800 the page leads with the next-activity card: the
   recommended activity's title, `50 min planned · Exercise`, the runtime's reason, and exactly one
   filled action (`Continue learning`). The availability form is collapsed behind `Edit study time`.
2. **Open it with one key.** The launch — focused with the keyboard — is activated with `Enter` and
   opens `/app/journey/notebook?activity=<stored id>&plan=2`: the same activity title as the page's
   `h1`, the same planned effort in the eyebrow, the pinned lesson version (`2`), pack and rubric in
   `Lesson details`, and the session start naming that activity, lesson and pack.
3. **Restore the session.** The notebook returns to the exchange the session already held: the last
   committed turn is in the transcript, the conversation announces that it was resumed, and no other
   scheduled activity's title appears.
4. **Read one stored passage.** The rail's `Citations in this activity` lists one validated citation.
   Activating its marker with `Enter` opens the `Source inspector` drawer over the page, which shows
   the stored passage verbatim plus its locator, span, snapshot version, content hash, source,
   access state, rights, scope, selection and validation. `Escape` closes it, focus returns to the
   marker, and the reading position is unchanged.
5. **Read progress.** The dashboard's `Next action` names the same activity, and `What this
   recommendation is pinned to` names plan `plan:…3001`, version `2` and watermark `12`.
6. **Meet the two recovery states.** A journey whose progress read answers the documented `404` shows
   the first-start approval card and no launch at all; a recommendation whose activity the approved
   plan no longer schedules states that it could not be verified and offers `Open your plan` instead,
   with no session, pack or lesson request behind it.
7. **Walk the narrow path.** At 375×812, Journey → Notebook → Progress with reduced motion on:
   no sideways pan, no control outside the viewport, no unreachable enabled control, no transition or
   animation, and one axe pass per surface.

### 1.1 What a reviewer meets first

Recorded from the captures in §6, not from a moderated session — nobody outside the agent ran this:

- At 375 px the first controls are the shell's own (`Build metadata`, `Open the main menu`) above the
  `Journey` heading; the recommendation begins below the page title and its saved-context line. A
  reviewer asked to "resume preparation" therefore meets the shell before the activity, but the
  activity, its minutes and its action are all inside the first 812 px.
- At 1280 px the recommendation card sits beside the persistent navigation and above the collapsed
  availability form; nothing else competes for the primary action.
- In Notebook at both widths the objective (`Your task: …`), the assessment action and the whole
  rubric are above the lesson's reading and the conversation.

No first wrong turn is recorded, because no independent reviewer was observed. That observation is
the milestone's R5 walkthrough, not this card's.

## 2. Viewports and widths reviewed

### 2.1 Captured viewports — one image per surface each

| Viewport | Surfaces | Images |
|---|---|---|
| 375×812 | Journey, Notebook, Progress | `screens/journey-375x812.png`, `screens/notebook-375x812.png`, `screens/progress-375x812.png` |
| 1280×800 | Journey, Notebook, Progress | `screens/journey-1280x800.png`, `screens/notebook-1280x800.png`, `screens/progress-1280x800.png` |

Six images, listed with their page, address, viewport, file and byte size in
`screens/manifest.json`, which also names the commit. They are viewport-sized (not full-page) and are
written **only** when `E2E_CAPTURE=1`; the run that produced them is §4.2. Nothing was written into
`docs/evidence/i5/cp14/**`, and no baseline image was overwritten.

### 2.2 Measurement-only widths — 390 and 1440 px

`tasks/plan.md` §5 asks the revamp to review 390 and 1440 px as well. Those widths are measured, not
captured, so no third image set exists. Measured with reduced motion on, one leg per surface per
width, in `test_the_three_surfaces_are_captured_at_both_viewports_and_fit_the_review_widths`:

| Width | Surface | scrollWidth / clientWidth | Controls outside | Unfocusable | Moving elements | Scanned elements |
|---|---|---|---|---|---|---|
| 390×812 | Journey | 390 / 390 | 0 | 0 | 0 | 116 |
| 390×812 | Notebook | 390 / 390 | 0 | 0 | 0 | 155 |
| 390×812 | Progress | 390 / 390 | 0 | 0 | 0 | 251 |
| 1440×900 | Journey | 1440 / 1440 | 0 | 0 | 0 | 113 |
| 1440×900 | Notebook | 1440 / 1440 | 0 | 0 | 0 | 171 |
| 1440×900 | Progress | 1440 / 1440 | 0 | 0 | 0 | 248 |

At 1440 px the leg also re-asserts the plan's own wider statement of the first-viewport claim: the
recommendation's title and its planned effort are fully inside the first viewport.

### 2.3 The 375 px measurements

| Surface | scrollWidth / clientWidth | Controls outside | Unfocusable | Moving elements | axe violations |
|---|---|---|---|---|---|
| Journey | 375 / 375 | 0 | 0 | 0 | 0 |
| Notebook | 375 / 375 | 0 | 0 | 0 | 0 |
| Progress | 375 / 375 | 0 | 0 | 0 | 0 |

The motion scan read 116, 155 and 251 elements respectively, so "no motion" is a reading of the whole
document rather than of one region.

## 3. The commit tested

- Base (the integration head this branch was reset to): `8bdd57ed4f70313eefea6cc30d89fd46f4c3afe7`,
  "Merge the scripted benchmark command", 2026-12-07 17:50:14 +0000.
- The captures were taken from that tree while it was clean, and
  `screens/manifest.json` pins the same identifier as `"commit"`.
- This document, the six images and their manifest, and the spec are one commit on top of it. The
  review therefore reads: base `8bdd57e` + "Record the redesigned learner journey in the browser".

## 4. Commands and totals

Every command ran from `frontend/` unless it says otherwise. Totals are copied from the reporters'
own output.

### 4.1 The listener check, before the first browser run

```bash
curl -s -m 2 -o /dev/null -w "%{http_code}" http://127.0.0.1:5173   # 000
```

`000` means no server answered the IPv4 origin the Playwright config binds, so no other lane was
running Playwright and the suite could start its own Vite server (`--strictPort`, port 5173). No
listener was killed, and the expected foreign IPv6-only listener on `[::1]:5173` was left alone.

### 4.2 The named suite (acceptance commands 1 and 2)

```bash
npm run test:e2e -- tests/e2e/learning-revamp.spec.ts
# 8 passed (9.5s)

E2E_CAPTURE=1 npm run test:e2e -- tests/e2e/learning-revamp.spec.ts
# 8 passed (10.2s); six PNGs and manifest.json written under docs/evidence/learning-revamp/screens/
```

Eight tests: the seven required behaviours plus the capture-and-review-widths leg. The capture run
runs the same eight assertions and only adds the writes, so the images show states the assertions
proved rather than states a screenshot pass visited on its own. Both runs above are of the committed
spec, and the six images were written by the second one.

### 4.3 The regression control (acceptance command 3)

```bash
npm run test:e2e -- tests/e2e/i5-journey.spec.ts tests/e2e/i5-mobile.spec.ts
# 20 passed (16.7s) — 9 in i5-journey.spec.ts, 11 in i5-mobile.spec.ts
```

Both totals match the expected 9 and 11 at this base, so the revamp changed no behaviour those specs
own. Neither of those files was edited.

### 4.4 The static checks (acceptance command 4)

```bash
npm run typecheck   # exit 0, no output
npm run lint        # exit 0, no output
```

### 4.5 What the run wrote

```bash
git show --name-only HEAD   # the allowlisted paths only: the spec, six PNGs, the manifest, this document
git status --porcelain      # empty after the commit
```

The new spec was the only file written outside `docs/evidence/learning-revamp/`; the two ran
specs, the fixtures and `tasks/todo.md` are untouched.

## 5. Acceptance claims, tests and layers

Each claim names the test that proves it and the layer the assertion rests on. **`browser UI`** means
the rendered page in Chromium. **`stub server`** means a document the fixture answered, or the request
log it recorded. **`unit-covered elsewhere`** means a decision another committed test already owns;
this file does not restate it as its own evidence.

| Acceptance claim | Test | Assertion | Layer |
|---|---|---|---|
| **Activity selection** — the recommendation and its planned time are read before scrolling, with one action | `test_the_journey_shows_the_recommended_activity_and_its_planned_time_before_scrolling` | Card title, `50 min planned · Exercise` and the one launch are fully in the first viewport at 375×812 and 1280×800; the card precedes `Edit study time`; exactly one link and no button | browser UI |
| **Activity selection** — one key activation opens exactly that activity | `test_one_keyboard_activation_opens_the_named_activity_in_the_notebook` | `href` is the producer's `?activity=…&plan=2`; `Enter` reaches Notebook with that title as `h1`, the same eyebrow, and the pinned lesson/pack/rubric; the plan's other activity never appears | browser UI |
| **Activity selection** — the session opened is the recommendation's own | same test | Every session start the visit sent carried `activity_id`, `lesson_version: 2` and `pack: {pack_id, version: 1}` | stub server |
| **Session restore** — the recorded session comes back with its exchange | same test | The stored turn's text is in the transcript and the conversation announces the resumed turn at index 1 | browser UI (on a spec-local stub document, §5.1) |
| **Activity selection** — the recommendation is verified before it is launched | `test_a_changed_recommendation_never_opens_a_different_activity_silently` | The card states `This activity could not be verified against your approved plan.` with `70 min planned`, and its only action is `Open your plan` → `/app/journey/plan` | browser UI |
| **Stale recovery** — nothing is started for a stale activity | same test | No `POST …/sessions`, no `…/prepare`, no `…/lessons` was sent; the plan page is reachable instead | stub server |
| **Approval preservation** — a launch writes no plan change | `test_the_launch_writes_no_plan_change_and_preserves_the_approval` | The fixture's approval, goal, target and path logs are empty and no non-`GET` request names a plan path | stub server |
| **Approval preservation** — the pinned version survives the launch | same test | Progress still reports plan `plan:…3001` at version `2`, watermark `12`; a second visit to Journey still launches the same activity at the same version | browser UI |
| **Citation focus return** — a citation opens its exact passage | `test_a_citation_opens_its_exact_passage_and_returns_focus_on_close` | The drawer shows the stored excerpt verbatim, its locator, span, `… at version 1`, content hash, source, `available`, `metadata_only`, `selected`, `validated`, `supported` | browser UI (on a spec-local stub document, §5.1) |
| **Citation focus return** — Escape restores focus and the reading position | same test | The dialog leaves the document, focus is back on the marker that opened it, `window.scrollY` is unchanged, and exactly one `GET` was sent to the citation's own span | browser UI + stub server |
| **Narrow path** — Journey → Notebook → Progress never pans sideways | `test_the_narrow_journey_from_journey_to_progress_never_pans_sideways` | `scrollWidth === clientWidth` at each surface, no control outside or unreachable, no motion, and one axe pass per surface with zero violations | browser UI |
| **Narrow path** — the rail is a drawer, not a second column, at 375 px | same test | `Open the sources and your notes` is offered and no `complementary` landmark is rendered | browser UI |
| **Missing recommendation** — the first-start state explains itself | `test_a_missing_recommendation_explains_the_state_and_offers_the_existing_destination` | `Start learning` names the approval, the availability form is open, and no `Next activity`, launch or recommendation region exists | browser UI |
| **Missing recommendation** — no read is spent on a plan that does not exist | same test | No `/plans/…` activities read was sent; the `404` on `/progress` is the one tolerated refusal | stub server |
| The recommendation's own arithmetic (which activity, which minutes, whether it is assessable) | — | `journeyRecommendation.test.ts`, `NextActivityCard.test.tsx`, `JourneyPage.test.tsx`, `NotebookPage.test.tsx` | unit-covered elsewhere |
| The drawer's focus contract (focus in on open, Escape, Tab cycling) | — | `Drawer`'s component coverage and `notebook-layout.spec.ts` | unit-covered elsewhere |

### 5.1 Two fixture gaps, served by this spec and never hidden

The shared fixture does not yet publish either document the citation and session-restore claims need:

1. **No citation.** `LESSON.citations` is `[]` and `NOTEBOOK_DOCUMENT.sources` is `[]` in
   `frontend/tests/e2e/fixtures/i5-journey.ts`, so the rail renders `This lesson declares no
   citation.` and no marker exists to activate.
2. **No stored turn.** `SESSION_START` reports `resumed: false`, `resumption: "new"` and
   `last_turn: null`, so the fixture's session has no exchange to restore.

Rather than edit a shared fixture this card does not own, `learning-revamp.spec.ts` registers a
spec-local stub layer **over** the shared table (Playwright asks the newest route handler first and
`route.fallback()` returns everything else to the fixture). It serves four documents, each built from
the fixture's own pins — `JOB_SNAPSHOT_ID` at version 1, `PACK_ID` at `PACK_VERSION`,
`LESSON_VERSION`, `PLAN_VERSION` — and each recorded in the fixture's request log so the console gate
and the answered-status rule still see it:

| Overridden read | Document | Used by |
|---|---|---|
| `POST …/sessions` | The fixture's session start with `resumed: true` and the stored turn at index 1 | §5 session restore |
| `POST …/sessions` | The fixture's session start whose lesson declares one validated citation | §5 citation |
| `GET …/notebook` | The fixture's notebook read naming that citation's source | §5 citation |
| `GET …/passages/{span}` | The stored passage the citation quotes (the advert requirement the fixture's goal already points at) | §5 citation |
| `GET …/progress` | The documented `404`, or the stale recommendation, for the two recovery legs | §5 missing / stale |

Nothing else is overridden: every other request in every test is answered by the shared table, and a
request the table does not describe still fails the run as `unanswered`. Deleting the two synthetic
documents would be a fixture change in lane E's ownership, which this card does not make; see §7.

## 6. Before and after against CP14

The "before" set is `docs/evidence/i5/cp14/story-screens/`, captured 2026-12-07 from integration head
`411a765` at the same two viewports.

| After (this run) | Before (CP14) | What a reviewer can see change |
|---|---|---|
| `screens/journey-1280x800.png` | `04-journey.png` | Before: the saved journey with the first-start `Start learning` approval card and the whole availability form open. After: the next-activity card first — title, `50 min planned · Exercise`, the runtime's reason, one `Continue learning` — with the form collapsed behind `Edit study time`. |
| `screens/notebook-1280x800.png` | `08-notebook.png` | Before: `Notebook and tutor` as the page title, a `Lesson context` card holding the pins and both lesson controls, the reading, and `How the work will be judged` below it. After: the activity title is the `h1`, the eyebrow carries the planned minutes and type, `Your task:` and `Write an answer for this lesson` precede the reading, and the whole rubric is its own region above the lesson card. |
| `screens/progress-1280x800.png` | `09-progress.png` | Before: `Next action`, the pinned plan version and watermark, requirement coverage, and a list of four expectations the reads could not answer (activity completion, attempts, study time, skill state). After: the same first two regions, then `Recorded progress and evidence` — the recorded counts and minutes the earlier list said were unpublished. |
| `screens/journey-375x812.png` | **no CP14 counterpart** | CP14's phone set is three images (`12`, `13`, `14`: goal, path, onboarding). The first phone reference for this surface is now this run's. |
| `screens/notebook-375x812.png` | **no CP14 counterpart** | as above |
| `screens/progress-375x812.png` | **no CP14 counterpart** | as above |

Two caveats a reviewer comparing pixels must know:

- **Extent differs.** CP14's images are **full-page** captures at a 1280×800 viewport; this run's are
  **viewport-sized** at the same widths. A pair compares the first 800 px (desktop) or 812 px (phone)
  of one address, not the page's full height.
- **The shell changed around the pages.** CP14's header carries `MODE`, `ENVIRONMENT` and `BUILD`
  badges and a flat navigation list; after LR-04 the same information sits behind `Build metadata` and
  the navigation is grouped into `Learn` and `Plan and records`. That difference belongs to the visual
  system, not to this card, and it is visible in every pair.

## 7. What this run does not verify

- **No live provider.** No model call, no streaming, no tutor turn was requested or committed. The
  transcript in §5 is a synthetic document this spec serves, and the fixture's own promise is
  `model_version: "scripted-fixture"`.
- **No live search.** The pack and lesson reads are fixture documents; no retrieval, ranking or
  research ran, and `search_mode: "fixture"` is what the fixture states.
- **No real learner data.** Every title, identifier, advert requirement and passage is invented; the
  account is `goal.learner@example.test`.
- **No persistence and no authorization.** The stub answers at the HTTP boundary, so nothing was
  written to a database, nothing was scoped by an owner, and no mounted-route test was run. A stub
  browser run proves rendering, never storage.
- **No CP14 or CP15 signoff, and no beta readiness.** Both remain owner reviews. This document
  neither claims nor closes them, and it claims no hiring probability and no mastery.
- **No surface beyond the three captured.** Journey, Notebook and Progress are captured;
  `/app/journey/plan` is only *reached* by the stale leg, `/app/journey/path`, `/app/journey/goal`,
  `/app/journey/export`, `/app/journey/assessment` and `/app/settings/data` are not exercised here at
  all, and their own cards' evidence stands or falls separately. `/app/journey/inputs` and
  `/app/journey/review` remain uncaptured, as `baseline.md` §2.1 recorded.
- **No reading without a rubric.** The plan's "reading without a Notebook lesson" state is covered by
  `NextActivityCard.test.tsx` and `NotebookPage.test.tsx`, not by a browser leg in this file; the
  stale leg proves the unverified state instead.
- **No compatibility beyond Chromium.** One browser engine, one project, no device and no real screen
  reader. `prefers-reduced-motion` is emulated, not a user setting.
- **No fixture change.** The two documents §5.1 lists are served by this spec because the shared
  fixture does not publish them; a fixture export for a lesson citation and a resumable turn would let
  that layer be deleted, and until then the citation and session-restore claims rest on stub documents
  this card wrote.
- **No judge of the milestone.** Test totals prove the suite passes at `8bdd57e`; they do not prove
  the milestone is acceptable, which is R5's decision.

## 8. Evidence layers used

- **browser UI** — Playwright Chromium over the running Vite build, with every API answer fulfilled by
  `page.route`. Proves rendering, accessible names, focus, layout, console cleanliness and reduced
  motion.
- **stub server** — the committed I5 fixture, and this file's own stub layer over it (§5.1), plus the
  request log they record. Proves which request the browser sent and which document it read.
- **unit coverage in another file** — `JourneyPage.test.tsx`, `NextActivityCard.test.tsx`,
  `journeyRecommendation.test.ts`, `NotebookPage.test.tsx`, `ProgressPage.test.tsx` and
  `notebook-layout.spec.ts`. Named where a claim is theirs, never re-claimed here.
- **contract and source inspection** — `frontend/src/api/*.ts` and the generated component schemas,
  read to shape every fixture and stub document. Proves a document matches the client's contract, not
  that a server emits it.

**No live server, no mounted route and no manual browser session was used.** The run used the
repository's own `playwright.config.ts` (Chromium, `devices["Desktop Chrome"]`, `127.0.0.1:5173`,
`reuseExistingServer` outside CI) and the spec's own `page.setViewportSize` legs at 375×812,
1280×800, 390×812 and 1440×900.
