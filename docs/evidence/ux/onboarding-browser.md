# UX-15 · The onboarding rail in a real browser

**Status:** both browser suites were driven and one blocking defect was found in the surface they
exercise. This note records what ran, what passed, and what the browser observed. It does not claim
the defect is fixed or that the journey suite is green.

**Base commit:** `f51d2593c67d9d2b85a68ad9cd3c98784e301c76` (branch `ux-g`, after merging
`milestone-ux`, tree clean apart from the two spec files and the two frames below).
**Card:** UX-15 · exercise onboarding and motion in a real browser.
**Browser:** Google Chrome for Testing `159.0.8154.6`, the `chromium-1255` build Playwright `1.65.2`
launches. That build implements `document.startViewTransition`, which decides which of the two panel
paths the rail takes.

## Scope

The two specs this card owns now drive the first-run rail from a cold device state to a created
journey at a phone and at a desktop width, with the API answered at the HTTP boundary and nothing
else started: no backend process, no database, no provider, no new dependency. Every document is
synthetic, from `tests/e2e/fixtures/i5Mobile.ts` and `tests/e2e/fixtures/i5-journey.ts`, which this
card did not edit.

What the legs assert:

- **375 px, keyboard** (`test_the_rail_is_usable_by_keyboard_at_375_px_and_survives_a_reload`): the
  shell's skip link and drawer still work; the rail is the one five-item list at this width with
  exactly one `aria-current="step"`; each move states `Step N of 5: …` in the polite status region;
  a text area's unmodified Enter stays a newline and does not move the rail; the device draft
  restores the step and both answers across a reload; Back (`Edit Account`, `Edit Goal`) returns with
  every answer intact; the document does not scroll sideways; axe is clean.
- **375 px, touch and reduced motion** (`a touch phone at 375 px ›
  test_a_learner_taps_through_the_rail_with_two_digit_hours_and_steps_back`, `hasTouch: true`): every
  control is reached with a real touch tap; the goal step is left by tapping away from the field,
  which is the commit signal a phone reader has instead of a Continue control; the availability
  answers are two-digit (`12` weeks, `12` hours) and the step reads them back as "That is 144 study
  hours in total: 720 minutes a week for 12 study weeks."; the review repeats them; Back returns to
  Availability with both values; forward replays them; nothing was created; axe is clean.
- **1280 px, keyboard** (`test_a_learner_sets_up_with_the_rail_keyboard_only_and_keeps_the_draft_across_a_reload`):
  the same walk from the sign-in form, with arrow-key traversal of the goal kinds (a traversal states
  a value and never moves), a two-line outcome, `Done adding skills`, two-digit availability, Back
  from Review, one create, and exactly one `POST /api/v1/journeys`.
- The reduced-motion and reflow sweeps that already own the five surfaces
  (`test_reduced_motion_disables_every_transition_on_the_five_pages`,
  `test_every_page_is_zoomable_to_200_percent_without_losing_content`) now reach the skills step of
  the rail again, so the rail's own panel transition is included in both.

## Steps that were intentionally obsolete, and were updated rather than deleted

The goal, skills and availability steps no longer carry a `Continue` control: a committed answer
moves the rail (UX-07/UX-08), and the skills step ends on its own explicit decision. Four steps in
the two specs were rewritten for that, and no assertion was dropped to make a run pass:

| Was | Now | Why |
| --- | --- | --- |
| `Continue` on the goal step (`i5-mobile` reveal, `i5-journey` walk) | `Control+Enter` in the outcome text area | The step has no Continue control; a text area keeps an unmodified Enter as a newline, so `finish` is the explicit signal. |
| `Continue` to leave the skills step | `Done adding skills` | The skills step ends on its own action, which is also the profile commit. |
| `Continue` on the availability step | `Enter` in the "Study hours each week" field, or tapping away from it | Same committed-answer rule; a single-line number keeps no newline. |
| The compact step disclosure at 375 px | The five-item shared list, `Edit` on completed steps | UX-07 mounted one rail at every width; the disclosure no longer exists. |

## Commands and results

Run from `frontend/`, one suite at a time so only one browser process holds port 5173:

```sh
npm run test:e2e -- tests/e2e/i5-mobile.spec.ts   # 12 passed (12.4s)
npm run test:e2e -- tests/e2e/i5-journey.spec.ts  # 8 passed, 1 failed (the failure is L-1 below)
npm run typecheck                                 # clean
```

The one failure is
`i5-journey.spec.ts › test_a_learner_sets_up_with_the_rail_keyboard_only_and_keeps_the_draft_across_a_reload`,
at the assertion that the availability answers survived Back from Review:

```
expect(getByLabel('Study weeks')).toHaveValue("12")
Received: ""
```

That is the same defect described under L-1, not a fault in the walk: the eight other legs of the
journey suite, including the 375 px reduced-motion sweep, pass.

## Frames

Both frames are committed beside this note and were written by a scratch spec that was deleted after
the run, so the specs never write into `docs/` on an ordinary run.

| File | Viewport | Motion | What it shows |
| --- | --- | --- | --- |
| [`onboarding-375-goal.png`](onboarding-375-goal.png) | 375 × 812 | `no-preference` | The goal step as a phone reader leaves it: the rail's five rows with `Account` completed and offering `Edit`, `Goal` current, the announcement `Step 2 of 5: Goal.`, the chosen goal kind, and both typed answers. |
| [`onboarding-1280-review.png`](onboarding-1280-review.png) | 1280 × 720 | `reduce` | The review step after the keyboard walk: the rail as a wrapping row with four completed steps, the focused `Review` heading, the summary carrying the typed goal, the two-digit availability sentence, and the one `Create journey` action. |

The 1280 frame was captured with reduced motion because that is the path on which the answers survive
today (L-1); the same frame on the default path shows an empty summary.

## Axe

No violations at any impact level anywhere the changed surface is scanned:

- the rail at 375 px, after the whole keyboard walk (`i5-mobile`, rail leg);
- the review step at 375 px, after the touch walk (`i5-mobile`, touch leg);
- the review step at 1280 px, before the create (`i5-journey`, onboarding leg);
- every page of the journey suite at 375 px under reduced motion, including the rail's own step, from
  `test_the_whole_journey_holds_at_375_px_with_reduced_motion`.

## Limitation L-1 (blocking): the View Transitions path discards each step's answers

**Status:** open, reported to the coordinator at the point this note was written; a bounded repair of
`frontend/src/components/StepPanelTransition.tsx` belongs to the lane that owns that component. This
card does not edit application source, so the defect is recorded here and the specs keep asserting
the intended contract.

**Where.** `OnboardingRail` reports each move to `StepPanelTransition`, which takes the
`view` path whenever `document.startViewTransition` exists (it does in this browser) and the `css`
fallback otherwise. The rail's own state is what the two specs read.

**Exact steps** (all offline, API stubbed, no sign-in needed when the session stub answers):

1. Open `/app/onboarding` and leave the account step with `Continue`.
2. On the goal step choose "A role I am preparing for", type a short title and an outcome.
3. Press `Ctrl+Enter` in the outcome field.
4. Read `localStorage["roleward.onboarding.draft"]`.
5. Continue through the skills step (`Skip skills`), answer Availability with `12` and `12`, press
   `Enter`, and read the review summary.

**Observed, with `data-transition="view"`:**

- After step 3 the draft holds `"goal":{"type":null,"title":"","outcome":""}` and
  `"step":"skills"`: the answers are gone.
- After step 5 the draft holds both goal and availability emptied, and the review step renders
  `Kind: Not chosen`, `Title: Not given`, `Outcome: Not given`, `0 target skills were chosen`. The one
  action that writes would therefore create a journey from an empty goal.
- The destination heading never takes focus: `document.activeElement` is `BODY` after every move, so
  a keyboard reader restarts at the top of the document. The rail's `data-step-key` also lags the
  announced step in the same window, and the held panel can show the previous step's controls.
- `i5-mobile.spec.ts` records the observed `document.activeElement` as the
  `focus-after-step-change` annotation on the rail leg rather than asserting the defect as correct.

**Contrast, same walk, same run:** with `Document.prototype.startViewTransition` deleted before the
page loads (so the component takes its `css` path, `data-transition="css"`), the identical steps keep
`{"type":"role","title":"Probe role","outcome":"Probe outcome."}` in the draft, the review summary
shows the typed goal and outcome, and the destination `h2` is `document.activeElement`. That is also
what the 1280 frame above was captured on.

**Why the unit suite is green.** The rail's `.test.tsx` files run in jsdom, which has no
`startViewTransition`, so they exercise only the fallback path. The defect is visible only in a real
browser, which is the reason this card exists.

## What is left

- Re-run both suites after the `StepPanelTransition` repair lands, and confirm that
  `test_a_learner_sets_up_with_the_rail_keyboard_only_and_keeps_the_draft_across_a_reload` reaches
  the review step with its answers, focuses the destination heading, and still creates exactly one
  journey. The focus observation becomes an assertion at that point.
- No other limitation was found: no duplicate journey write, no second create on a double press, no
  horizontal scroll at 375 px, 640 px or 320 px, no motion under `prefers-reduced-motion: reduce`, and
  no axe violation on the changed surface.
