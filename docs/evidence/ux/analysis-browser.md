# UX-16 · Inference timing in a real browser

**Status:** green. `infer-progress` passes 20 of 20 serially (45.9 s), axe reports no violation in
any state this card audits, and the console-and-network gate every test installs found no defect.
One real accessibility defect was found on the way and fixed at its source: the review rail's edit
control named itself `Reopen the Advert step` while painting `Edit`.

**Base commit:** `5047ac4` (branch `ux-g`, after merging `milestone-ux`, which carries UX-07, UX-10,
UX-11 and UX-14; tree clean apart from the files this card lists).
**Card:** UX-16 · exercise inference timing in a real browser.
**Browser:** Google Chrome for Testing `159.0.8154.6`, the `chromium-1255` build Playwright `1.65.2`
launches.

## Scope

One spec drives Goal and Analysis Review against scripted operation documents and one shared stub
layer: no backend process, no database, no provider and no port 8000. Every identifier, version,
instant and sentence below is synthetic. The two fixtures this spec reads
(`tests/e2e/fixtures/analysis-operations.ts`, `tests/e2e/fixtures/i5-journey.ts`) were not edited.

**No live provider call, and no calibration of any kind.** The estimate is an absolute instant the
scripted status document publishes; the countdown divides nothing, so what a leg asserts is that the
browser renders an instant truthfully, not how long an analysis takes. This card measures no
provider latency, states no expected duration and does not re-fit the candidate thresholds UX-05
recorded. Any figure under "Timing observations" is a wall-clock reading of this run's own scripted
countdown.

## What the twenty legs prove

Each assertion names its layer, as the spec's header states: `browser UI` for the rendered page,
its names, its focus and the requests it completed, and `stub server` for a document the fixture
answered or the request log it kept.

**Durable progress and the estimate, on both screens (scenarios 1–7 plus §§12–17).**

- `test_the_goal_counts_down_to_its_published_estimate_and_hands_over_to_its_result`: the start's
  instant renders as `Est. M:SS left` inside the `Remaining time` group beside the stage sentence;
  the reading falls within one second (a stopped clock would not); no `progress`, `meter`, `output`
  or `%` exists, because an instant is not a proportion. On completion the estimate disappears even
  though the summary still publishes one, and the reveal of the committed requirement replaces the
  whole analysis panel. One activation, one start, no retry, no legacy call.
- `test_the_goal_reload_keeps_the_same_estimate_and_starts_nothing`: reloading re-reads the
  collection, re-adopts the same run, renders the same instant and keeps counting down from it —
  150 s before the reload, 149 s after, never restarting — and dispatches nothing.
- `test_the_goal_states_an_overdue_estimate_without_inventing_a_number`: a past instant reads
  `Taking longer than expected.`, never zero or a negative time, while the last stage stays named and
  the region stays `aria-busy="true"`.
- `test_the_goal_pauses_its_estimate_while_the_status_cannot_be_read`: after the poll's own six-read
  budget is spent on the documented `500`, the number is hidden, the countdown's polite region says
  `Estimate paused while reconnecting.`, and the goal states its reconnection copy with the
  `Read the status again` control. A refused read is not a failed run: one start, no retry. The
  single reread resumes the countdown beside the later stage.
- `test_the_goal_renders_no_estimate_when_the_server_publishes_none`: the timing-unavailable state.
  The scripted document is a legacy reply that omits `estimated_finish_at`, and the page then renders
  no group, no word `Est.` and no overdue sentence: the fallback is silence rather than a guess.
- `test_the_review_counts_down_under_reduced_motion_and_hands_over_to_its_result`: at 375 px with
  `prefers-reduced-motion: reduce`, the three-stage review counts down, no element carries a
  transition or animation, the column fits the phone, and the committed mappings replace the estimate
  on completion.
- `test_the_review_never_renders_a_foreign_runs_deadline` and
  `test_the_goal_never_renders_another_adverts_deadline`: a newest run of another selection publishes
  an instant ten minutes out. The refusal stays visible in words — the review says `No analysis has
  been started.` and keeps the reader's own committed experience with its `Change the experience`
  control; the goal renders no progress region at all. Neither surface renders a deadline group, the
  word `Est.` or the overdue sentence, and neither polls, reads a result, starts, retries or reaches
  the legacy route.

**The seven scenarios that were already in the file are unchanged in intent**: a recorded stage
announced before any result exists (announced exactly once across a republished revision), a reload
that reattaches without dispatching, two activations that dispatch one operation, a refused status
read that keeps the last stage and offers one explicit reread, a foreign selection that is never
rendered or read, a failed candidate stage that offers one keyboard retry and leaves the gap stage
open, and the keyboard, focus, reduced-motion and axe contract of both progress regions.

## Timing observations

Read from the run's own annotations (`--reporter=json`), on this machine, with every instant scripted:

| Leg | Observation |
| --- | --- |
| Goal countdown | first reading `Est. 120s` (2:00), redrawn lower after 1892 ms |
| Goal reload | 150 s before the reload, 149 s after; still ticking |
| Review countdown, 375 px, reduced motion | first reading 120 s, then redrawn lower |
| Goal countdown, width | region scrollWidth 699 = clientWidth 699 at 1280×800 |
| Review countdown, width | region scrollWidth 306 = clientWidth 306 at 375×812 |
| Goal overdue, paused, no-estimate states, width | scrollWidth = clientWidth at 1280×800 in each |

The redraw is a text change, not motion: under the reduced-motion preference no element reports a
non-zero `transition-duration` or `animation-duration`, and the number still advances.

## The defect this card found, and the fix

**Finding (L-3, closed).** axe reported `label-content-name-mismatch` (serious, WCAG 2.5.3 label in
name) on two nodes of every review state in which a saved input is committed:

```html
<button type="button" aria-label="Reopen the Advert step">Edit</button>
```

The shared rail painted `Edit` and accepted the caller's own accessible name, so the visible text was
not part of the name. It is a real defect for a reader who speaks the word they see: voice control
cannot match `Edit`. It arrived with the review rail (UX-11), and it failed both the pre-existing
`test_the_review_progress_and_retry_controls_are_accessible` audit and this card's review countdown
audit.

**Fix.** `frontend/src/components/StepRail.tsx` no longer holds the painted word as a constant a
caller's wording can contradict: an edit control paints the verb its own accessible name begins with
(`visibleEditTextOf`, `DEFAULT_EDIT_TEXT` as the fallback). The default wording therefore still
paints `Edit` and is still named `Edit <label>`, the review paints `Reopen` and is still named
`Reopen the Advert step` / `Reopen the Experience step`, and the visible text is a prefix of the name
for every caller by construction. `frontend/src/components/StepRail.test.tsx` proves it for both
wordings: each name still identifies its own step, the two names differ, and each name contains the
word its control shows.

The alternative reading of the card — paint `Edit` and name the review control `Edit Advert step` —
was rejected because it renames a control that `src/features/review/AnalysisReviewPage.tsx` and its
unit test own, and both files are outside this card's allowlist. The fix above reaches the same
guarantee without touching them. Neither axe audit was weakened: both run on the real surface with no
rule exclusion and no `include` narrowing, and both now report 0 violations.

## Selectors that UX-10/UX-11 made obsolete, replaced rather than deleted

The spec was written before the two rails landed, so four interactions no longer existed. Each was
rewritten to the gesture a reader makes, and no assertion was dropped to make a run pass:

| Was | Now | Why |
| --- | --- | --- |
| `openReview` waited for both saved-input lists and returned `Start the analyses` | `openReview` opens the page and `chooseReviewInputs` activates the advert, then the experience, then returns the start control | The review opens Experience only after the advert is activated, and the start control belongs to the Analysis step |
| `await expect(analyse).toBeDisabled()` after the goal dispatched | `await expect(analyse).toHaveCount(0)` and the `Starting the analysis of the advert.` status | The goal's rail replaces the Advert step's control with the Analysis panel, so a second press is not offered at all |
| The goal's foreign-latest case expected no `Analyse this advert` control | The same control is asserted visible and enabled | The idle Advert step offers its own action; the claim that nothing of the foreign run is in hand is now asserted on the control instead of its absence |
| The review's foreign-selection case expected the `Pasted experience (synthetic)` radio to stay checked | The committed `Experience: Pasted experience (synthetic)` summary and its `Change the experience` control are asserted | A committed input is shown as a summary with its reopen control, not as a radio group |

Because a reattached review disables its input choice, `openReview` still returns the start control
without asserting it visible, and only the callers that activate it walk the two choices first. The
review reload leg therefore reads progress without choosing anything.

## Legacy sentinels, preserved

The spec's own sentinels are intact and green: every durable leg asserts `operations.legacyCalls` is
empty, so a `POST /analyses` or a legacy `/analyses/{run}/status` read would fail the leg that made
it; the fixture answers both with `501` and logs them separately; every leg asserts one start and no
retry. The separate legacy-path coverage in `i5-journey.spec.ts` is untouched and still passes 9 of 9,
including `test_a_role_goal_reads_its_advert_analysis_gap_and_requirement_basis`, which walks the
synchronous path a build without the additive routes falls back to.

## Console and network gate

Every test in this file inherits the same automatic gate, and no test can opt out: a console error or
uncaught page error fails the run unless it is a documented refusal the leg provoked; every request
the fixture tables did not describe fails the run; and any answered `4xx`/`5xx` the leg did not
deliberately provoke fails the run. Two provocations are declared and no more: the contract's scoped
`404` from the latest-by-kind read, which the client reads as "nothing to reattach to", and the status
route's `500` in the paused-estimate leg, which the poll's own reconnection budget spends. The run
above reported no other console error, page error, unanswered request or unplanned refusal.

## How to reproduce

From `frontend/`:

```sh
npm run test:e2e -- tests/e2e/infer-progress.spec.ts --workers=1
npm run test -- --run src/components/StepRail.test.tsx
npm run typecheck
```

Results at this commit: `infer-progress` 20 of 20 in 45.9 s; `StepRail.test.tsx` 31 of 31; the whole
vitest suite 1008 of 1008; `tsc --noEmit` clean; `eslint` clean on every file this card touched.
`i5-journey.spec.ts` and `i5-mobile.spec.ts` were run once more after the rail change and passed 9 of
9 and 12 of 12.

## Limitations

The suite binds port 5173 through Playwright's own `webServer`, so it cannot run twice on one machine
at the same time. `axe-core` reads the rendered page, not the styling of a real assistive technology:
the label-in-name fix is proved by the rule, not by a voice-control session. Nothing here is a live
model run, an authorization proof, a measure of provider latency or a UX signoff, and the estimate
states no duration this card measured.
