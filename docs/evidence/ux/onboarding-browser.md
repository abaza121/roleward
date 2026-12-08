# UX-15 · The onboarding rail in a real browser

**Status:** green. The flow this card names is proved end to end at 375 px and at 1280 px on both
panel paths, including the View Transitions path that used to lose every answer: `i5-mobile` passes
12 of 12 and `i5-journey` 9 of 9, serially, with the console gates both suites install satisfied.
Both defects this card found are closed: L-1 by UX-08R's `63b091c`, L-2 by UX-08R2's `2e37a33`.

**Base commit:** `1b19ebf` (branch `ux-g`, after merging `milestone-ux`, which carries `63b091c` and
`2e37a33`; tree clean apart from the two spec files, this note and the two frames).
**Card:** UX-15 · exercise onboarding and motion in a real browser.
**Browser:** Google Chrome for Testing `159.0.8154.6`, the `chromium-1255` build Playwright `1.65.2`
launches. That build implements `document.startViewTransition`, so the rail takes its `view` path in
every run recorded here; the frames, the axe results and the repair's verification are all from that
path.

## Scope

The two specs this card owns drive the first-run rail from a cold device state to a created journey at
a phone and at a desktop width, with the API answered at the HTTP boundary and nothing else started:
no backend process, no database, no provider, no new dependency. Every document is synthetic, from
`tests/e2e/fixtures/i5Mobile.ts` and `tests/e2e/fixtures/i5-journey.ts`, which this card did not edit.

What the legs assert:

- **375 px, keyboard** (`test_the_rail_is_usable_by_keyboard_at_375_px_and_survives_a_reload`): the
  shell's skip link and drawer still work; the rail is the one five-item list at this width with
  exactly one `aria-current="step"`; each move states `Step N of 5: …` in the polite status region,
  puts focus on the destination heading and leaves exactly one panel in the document; a text area's
  unmodified Enter stays a newline and does not move the rail; the device draft restores the step and
  both answers across a reload; Back (`Edit Account`, `Edit Goal`) returns with every answer intact
  and focus on that step's heading; the document does not scroll sideways; axe is clean.
- **375 px, touch and reduced motion** (`a touch phone at 375 px ›
  test_a_learner_taps_through_the_rail_with_two_digit_hours_and_steps_back`, `hasTouch: true`): every
  control is reached with a real touch tap; the goal step is left by tapping away from the field,
  which is the commit signal a phone reader has instead of a Continue control; the availability
  answers are two-digit (`12` weeks, `12` hours) and the step reads them back as "That is 144 study
  hours in total: 720 minutes a week for 12 study weeks."; the review repeats them; Back returns to
  Availability with both values; forward replays them; nothing was created; axe is clean.
- **1280 px, keyboard**
  (`test_a_learner_sets_up_with_the_rail_keyboard_only_and_keeps_the_draft_across_a_reload`): the same
  walk from the sign-in form, with the destination heading focused after each move, arrow-key
  traversal of the goal kinds (a traversal states a value and never moves), a two-line outcome,
  `Done adding skills`, two-digit availability, Back from Review with both numbers intact, one create,
  and exactly one `POST /api/v1/journeys`.
- The reduced-motion and reflow sweeps that already own the five surfaces
  (`test_reduced_motion_disables_every_transition_on_the_five_pages`,
  `test_every_page_is_zoomable_to_200_percent_without_losing_content`) reach the skills step of the
  rail, so the rail's own panel transition is included in both.

## Steps that were intentionally obsolete, and were updated rather than deleted

The goal, skills and availability steps no longer carry a `Continue` control: a committed answer moves
the rail (UX-07/UX-08), and the skills step ends on its own explicit decision. Four steps in the two
specs were rewritten for that, and no assertion was dropped to make a run pass:

| Was | Now | Why |
| --- | --- | --- |
| `Continue` on the goal step (`i5-mobile` reveal, `i5-journey` walk) | `Control+Enter` in the outcome text area | The step has no Continue control; a text area keeps an unmodified Enter as a newline, so `finish` is the explicit signal. |
| `Continue` to leave the skills step | `Done adding skills` | The skills step ends on its own action, which is also the profile commit. |
| `Continue` on the availability step | `Enter` in the "Study hours each week" field, or tapping away from it | Same committed-answer rule; a single-line number keeps no newline. |
| The compact step disclosure at 375 px | The five-item shared list, `Edit` on completed steps | UX-07 mounted one rail at every width; the disclosure no longer exists. |

## Commands and results

Run from `frontend/`, one suite at a time so only one browser process holds port 5173, on the base
commit above:

```sh
npm run test:e2e -- tests/e2e/i5-mobile.spec.ts   # 12 passed (12.3s)
npm run test:e2e -- tests/e2e/i5-journey.spec.ts  # 9 passed (12.1s)
npm run typecheck                                 # clean
```

Every leg is green, so both suites' console gates are satisfied: no console error, no uncaught page
error, no failed request and no answered refusal the flow did not provoke. The legs that carry this
card's own proofs are

- `i5-mobile` › `test_the_rail_is_usable_by_keyboard_at_375_px_and_survives_a_reload`,
- `i5-mobile` › `a touch phone at 375 px` ›
  `test_a_learner_taps_through_the_rail_with_two_digit_hours_and_steps_back`,
- `i5-mobile` › `test_reduced_motion_disables_every_transition_on_the_five_pages` and
  `test_every_page_is_zoomable_to_200_percent_without_losing_content`, which now reach the rail's
  skills step,
- `i5-journey` ›
  `test_a_learner_sets_up_with_the_rail_keyboard_only_and_keeps_the_draft_across_a_reload`,
- `i5-journey` › `test_the_whole_journey_holds_at_375_px_with_reduced_motion`.

**Stability.** The journey suite was run six times while L-2 was being closed: two of those runs
failed on the export title locator described below and the other four passed 9 of 9. After that
locator was disambiguated, three consecutive runs passed 9 of 9, and the last of them is the recorded
result above. `i5-mobile.spec.ts` passed 12 of 12 on every run recorded here.

**One spec defect the runs exposed, fixed here.** `test_the_export_downloads_and_journey_deletion_removes_the_journey`
asserted its title with `getByRole("heading", { level: 1, name: "Export" })`. The page also renders
the exported note as a preview, and that note carries its own `# Journey export` heading, so once the
preview arrived the substring match resolved to two level-one headings and failed in strict mode — a
race between two reads, not a page defect, and unrelated to the onboarding card. The assertion now
names the page's own heading exactly (`exact: true`), which is the same rule the rail's legs already
use; no other assertion in that leg changed.

**L-2's own verification, before it was merged.** With the pairing applied by hand to
`LivePanel` — and nothing else changed — the same two commands reported 12 passed and 9 passed with a
clean typecheck. The committed repair (`2e37a33`) reproduces that, and adds a jsdom regression test
that fails if the console error returns.

## Frames

Both frames are committed beside this note. They were written by a scratch spec that was deleted after
the run, so the specs never write into `docs/` on an ordinary run.

| File | Viewport | Motion | What it shows |
| --- | --- | --- | --- |
| [`onboarding-375-goal.png`](onboarding-375-goal.png) | 375 × 812 | `no-preference` | The goal step as a phone reader leaves it: the rail's five rows with `Account` completed and offering `Edit`, `Goal` current, the announcement `Step 2 of 5: Goal.`, the chosen goal kind, and both typed answers. |
| [`onboarding-1280-review.png`](onboarding-1280-review.png) | 1280 × 720 | `no-preference` | The review step after the keyboard walk, on the `view` path: the rail as a wrapping row with four completed steps, the focused `Review` heading, and the summary carrying the typed goal and the two-digit availability sentence. |

The 1280 frame is the before-and-after of L-1 in one image: the same frame taken before `63b091c` read
`Kind: Not chosen`, `Title: Not given`, `Outcome: Not given`.

## Axe

No violations at any impact level anywhere the changed surface is scanned:

- the rail at 375 px, after the whole keyboard walk (`i5-mobile`, rail leg);
- the review step at 375 px, after the touch walk (`i5-mobile`, touch leg);
- the review step at 1280 px, before the create (`i5-journey`, onboarding leg);
- every page of the journey suite at 375 px under reduced motion, including the rail's own step, from
  `test_the_whole_journey_holds_at_375_px_with_reduced_motion`.

## L-1 (fixed and verified): the View Transitions path discarded each step's answers

**Found by this card, fixed by UX-08R in `63b091c`, verified here.**

**Where.** `OnboardingRail` reports each move to `StepPanelTransition`, which takes the `view` path
whenever `document.startViewTransition` exists (it does in this browser) and its `css` fallback
otherwise.

**Exact steps to reproduce on the pre-repair commit** (`f51d259`, all offline, API stubbed):

1. Open `/app/onboarding` and leave the account step with `Continue`.
2. On the goal step choose "A role I am preparing for", type a short title and an outcome.
3. Press `Ctrl+Enter` in the outcome field.
4. Read `localStorage["roleward.onboarding.draft"]`.
5. Continue through the skills step (`Skip skills`), answer Availability with `12` and `12`, press
   `Enter`, and read the review summary.

**Observed then, with `data-transition="view"`:** after step 3 the draft held
`"goal":{"type":null,"title":"","outcome":""}` with `"step":"skills"`; after step 5 both halves were
empty and the review rendered `Kind: Not chosen`, `Title: Not given`, `Outcome: Not given`,
`0 target skills were chosen`, so the one action that writes would have created a journey from an empty
goal. The destination heading never took focus (`document.activeElement` was `BODY`) and the rail's
`data-step-key` could lag the announced step. With `Document.prototype.startViewTransition` deleted
before load, the identical walk kept its answers and focused the heading, which placed the fault in
that path rather than in the rail's state.

**Observed on `63b091c`, the same steps:** the draft keeps
`{"type":"role","title":"Probe role","outcome":"Probe outcome."}` at the skills step, the review
renders the typed goal, the outcome and the availability sentence, the destination `h2` is
`document.activeElement` after every move, and `document.querySelectorAll("[data-step-key]").length`
is `1`. Both specs now assert that instead of recording it: the focus assertions in the 375 px rail
leg and in the 1280 px leg were added with this verification, and the one journey leg that failed
before the repair passes.

**Why the unit suite never saw it.** The rail's `.test.tsx` files run in jsdom, which has no
`startViewTransition`, so they exercise only the fallback path. The defect was visible only in a real
browser, which is the reason this card exists.

## L-2 (fixed and verified): the first repair logged a React error on every step change

**Found by this card, fixed by UX-08R2 in `2e37a33` (worker `7c06c35`), verified here.**

**Where.** `class LivePanel` implements `getSnapshotBeforeUpdate(previous)` to start the cross-fade at
the right boundary, and implemented no `componentDidUpdate`. React documents the pair as one: the
snapshot hook is only called for a component that also defines `componentDidUpdate`, and the dev build
logs `console.error` when it is defined alone. Every commit of the panel therefore emitted

```
getSnapshotBeforeUpdate() should be used with componentDidUpdate().
  This component defines getSnapshotBeforeUpdate() only. LivePanel
```

which is an error-level console message, so the console gate both suites install fails the test after
its assertions have passed (`i5-mobile` counts 1–7 of them per leg, `i5-journey` 1–2). The warning is a
dev-build check, so a production bundle would not print it, but the repository's contract — and these
specs — treat a console error as a defect, and CI runs the dev server.

**Verified repair:** adding the awaited partner to the class is enough, and that is what `2e37a33`
does (a no-op body beside the hook, plus a jsdom regression test that fails if the console error
returns).

```ts
  /**
   * Pairs the snapshot hook with the update phase React requires beside it.
   *
   * `getSnapshotBeforeUpdate` is only called for a component that also implements this method, and
   * React logs an error when the hook is defined alone. Nothing has to run here: the cross-fade was
   * started at the snapshot boundary, where the outgoing panel still existed.
   */
  componentDidUpdate(): void {}
```

**Verified result on the base commit of this note.** With that method merged, the two suites report 12
passed and 9 passed with a clean typecheck, and neither console gate records a single message across
the whole run: the gate that caught the warning is unchanged, and no spec was loosened to accommodate
it. Before the repair the same commands reported 5
passed / 7 failed and 5 passed / 4 failed with every assertion already passing; afterwards the rule
that produced those failures is satisfied rather than exempted.

## What is left

- Nothing on this card's surface. The two defects it found are closed, both suites are green serially
  on the browser build above, and the evidence, the commands and the frames are in this note.
- No other limitation was found: no discarded answer on either panel path, no lost focus, no second
  panel in the document, no duplicate journey write, no second create on a double press, no horizontal
  scroll at 375 px, 640 px or 320 px, no motion under `prefers-reduced-motion: reduce`, and no axe
  violation on the changed surface.
