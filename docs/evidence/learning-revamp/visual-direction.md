# Learning revamp — visual direction

**Status.** Provisional direction — internal review, not owner-approved. This is LR-01 evidence for
milestone R1, not an owner gate, not CP14/CP15 signoff and not beta readiness.

| Field | Value |
| --- | --- |
| Card | LR-01 — Establish the visual direction (lane A) |
| Branch | `lr-a` |
| Base commit | `fbe7e0919d7ba779c3e4ef58d6c69c94f12f383c` |
| Worktree | `C:/Users/abaza/orca/workspaces/roleward/oystercatcher` |
| Date | 2026-12-07 |
| Baseline captures | `docs/evidence/i5/cp14/story-screens/` (viewport 1280×800 desktop, 375×812 phone) |
| Baseline fixture | `frontend/tests/e2e/fixtures/i5-journey.ts`, synthetic `backend-01` journey |
| Concept board viewports | 1440×1024 desktop, 375×812 phone |

This document is provisional internal evidence. The owner was offline during the run, so nothing here
claims owner approval: it records the direction the implementation cards will follow and the
questions that still need an owner answer.

The baseline is the synthetic journey exactly as the CP14 package captured it:
`journey:01a5b0c0-0000-7000-8000-000000000001` (“Fixture engineering practice”, 6 hours per week),
plan `plan:01a5b0c0-3000-7000-8000-000000000001` at version 2, activity
`activity:01a5b0c0-4000-7000-8000-000000000001` (“Review one stored passage before publishing”,
50 minutes, exercise, deliverable “One paragraph that names the passage it rests on.”), objective
`objective:01a5b0c0-5000-7000-8000-000000000001`, pack `pack:01a5b0c0-6000-7000-8000-000000000001`
at version 1, rubric `rubric:fixture-review` at `rubric:v3`. The captures show the product's own
components over fixture documents, so every value below is fixture text, not a real learner.

## 1. The problem this direction solves

The CP14 captures are a boxed, form-first product: each region announces itself with a border, a
heading and an introduction, and the one useful action competes with the form that surrounds it.

- `04-journey.png` — Journey opens with a lede, then a bordered “Start learning” card, then a
  bordered notice, then “Saved at 08:00 (version 1)”, then six controls in bordered groups. The page
  answers “what is my journey?” before “what should I do next?”, and the saved-version line is
  larger than the reason for the activity. Nothing on the page names the activity, its minutes or
  why it was chosen.
- `08-notebook.png` — Notebook's `h1` is “Notebook and tutor”, not the activity. Four rows of lesson
  version, objective, pack and rubric identifiers, plus two controls, sit above the reading. The
  action into the assessment, “Write an answer for this lesson”, is at the foot of a bordered card
  below the rubric, so the learner reads provenance before the task and scrolls to the task's door.
- `12-goal-and-gap-375.png`, `13-path-and-progress-375.png` — at 375 px the same bordered panels
  stack into a long column: every region repeats a heading and an introduction, tables move
  sideways, and the next step sits below the evidence summary. The current location is not
  distinguishable from the regions around it.
- `14-onboarding-rail-375.png` — five bordered step rows, including four future steps, render above
  the current step's form, so the task the learner came to do is pushed below the fold.

Three symptoms follow from these captures, and this direction answers each one.

1. **Nothing is ranked.** Borders give every region equal weight. The answer is an editorial
   hierarchy: one display serif title, one filled brick action, muted bands instead of boxes.
2. **Metadata is in front of the work.** Version IDs, pack IDs and rubric IDs precede the action.
   The answer is to move them into a labelled disclosure or below the primary content.
3. **The same reading order is not preserved.** Desktop columns and phone tables diverge. The
   answer is one reading order at both widths, with the same copy and the same primary action.

## 2. Semantic token set

These are the exact names and values LR-04 adds under `:root` in
`frontend/src/app/App.module.css` and aliases the existing `--roleward-*` names to. This table is
LR-04's source.

| Token | Value | Role |
| --- | --- | --- |
| `--rw-color-canvas` | `#F7F1E6` | page background |
| `--rw-color-surface` | `#FFFCF6` | raised content, forms, cards |
| `--rw-color-surface-muted` | `#EFE6D9` | secondary bands, quiet cards, rail |
| `--rw-color-ink` | `#331621` | display and body text |
| `--rw-color-ink-muted` | `#6B4A54` | secondary prose and metadata |
| `--rw-color-border` | `#C4B3A2` | decorative dividers only |
| `--rw-color-border-strong` | `#8B6F5E` | input and control boundaries |
| `--rw-color-action` | `#A53529` | primary action fill |
| `--rw-color-action-hover` | `#8B2B21` | hover and pressed action |
| `--rw-color-action-ink` | `#FFF8F1` | text on the action fill |
| `--rw-color-focus` | `#1F4E5A` | focus ring |
| `--rw-color-danger` | `#8A1F1A` | destructive and error text |
| `--rw-color-success` | `#2C5A3C` | success text and badge text |
| `--rw-color-warning` | `#7A4A00` | warning text and badge text |
| `--rw-color-action-soft` | `#F3DDD6` | action-tinted badge/band |
| `--rw-color-success-soft` | `#DDE9DE` | success-tinted badge/band |
| `--rw-color-warning-soft` | `#F3E4C2` | warning-tinted badge/band |
| `--rw-color-danger-soft` | `#F2D9D6` | danger-tinted badge/band |

No token is a shorthand for another: a route never substitutes `--rw-color-border` for
`--rw-color-border-strong`, because only the strong value clears 3:1 on the canvas, and the two
`-soft` tokens each pair one text colour with its tint.

## 3. Type system

| Token | Value |
| --- | --- |
| `--rw-font-display` | `Georgia, "Iowan Old Style", "Palatino Linotype", "Times New Roman", serif` |
| `--rw-font-body` | `"Segoe UI", system-ui, -apple-system, "Helvetica Neue", Arial, sans-serif` |
| `--rw-font-mono` | `ui-monospace, "Cascadia Mono", Consolas, monospace` |
| `--rw-text-display` | `2rem` |
| `--rw-text-title` | `1.5rem` |
| `--rw-text-subtitle` | `1.25rem` |
| `--rw-text-body` | `1rem` |
| `--rw-text-small` | `0.875rem` |

- Display serif for `h1` and `h2`; sans 600 for `h3`, labels and controls.
- Line heights: display 1.15, headings 1.25, body 1.6, small 1.5.
- Prose measure 68ch maximum; long Markdown 72ch maximum.
- At `max-width: 48rem`, display drops to 1.75rem. Nothing else changes size except spacing.
- The display stack is a system serif only: no font download, no new dependency, no webfont URL.

## 4. Spacing and surface rules

| Token | Value |
| --- | --- |
| `--rw-space-1` | `0.25rem` |
| `--rw-space-2` | `0.5rem` |
| `--rw-space-3` | `0.75rem` |
| `--rw-space-4` | `1rem` |
| `--rw-space-5` | `1.5rem` |
| `--rw-space-6` | `2rem` |
| `--rw-space-7` | `3rem` |
| `--rw-space-8` | `4rem` |

- Page gutter 1.5rem below 48rem, 2rem above.
- Section gap `--rw-space-6`; card padding `--rw-space-4` / `--rw-space-5`.

Surface and action rules, in priority order:

1. **One filled brick primary action per view.** Secondary actions are underlined-on-hover text
   links with a 44 px target. No second filled button competes with the primary, including the
   Notebook composer's send control.
2. **Bands, not boxes.** Use full-width muted bands or unboxed whitespace to separate regions. A
   card is reserved for the one current activity and for a decision that needs a visible boundary.
3. **Metadata recedes.** Version IDs, fixture/technical badges and long provenance sit in a labelled
   `<details>` disclosure or in small muted text below the primary content, never above the action.
4. **Colour never carries the only meaning.** Every state also has a text label.
5. **Focus is always drawn.** A 2 px `--rw-color-focus` ring with a 2 px offset. On a filled action
   the ring also carries a 2 px surface-coloured inner gap, so the ring never sits directly on
   brick: the brick keeps its edge, the surface gap separates it from the ring, and the ring stays
   visible against the canvas as well as against the fill.

## 5. Measured contrast

The ratios below are computed, not estimated. Formula: WCAG 2.x relative luminance with 8-bit sRGB
channels normalised to 0–1, linearised per channel
(`c/12.92` when `c ≤ 0.03928`, otherwise `((c+0.055)/1.055)^2.4`), weighted
`0.2126 R + 0.7152 G + 0.0722 B`; contrast is `(L_lighter + 0.05) / (L_darker + 0.05)`.

| Pair (foreground on background) | Ratio | Minimum | Use |
| --- | --- | --- | --- |
| `--rw-color-ink` on `--rw-color-canvas` | 14.62 | 4.5 | display and body |
| `--rw-color-ink` on `--rw-color-surface` | 16.05 | 4.5 | body in a card |
| `--rw-color-ink` on `--rw-color-surface-muted` | 13.30 | 4.5 | body in a band |
| `--rw-color-ink-muted` on `--rw-color-canvas` | 6.84 | 4.5 | secondary prose |
| `--rw-color-ink-muted` on `--rw-color-surface` | 7.50 | 4.5 | metadata in a card |
| `--rw-color-ink-muted` on `--rw-color-surface-muted` | 6.22 | 4.5 | metadata in a band |
| `--rw-color-action` on `--rw-color-canvas` | 5.95 | 4.5 | action text link on the page |
| `--rw-color-action-ink` on `--rw-color-action` | 6.35 | 4.5 | primary button label |
| `--rw-color-focus` on `--rw-color-canvas` | 8.14 | 3.0 | focus ring on the page |
| `--rw-color-focus` on `--rw-color-surface` | 8.93 | 3.0 | focus ring in a card |
| `--rw-color-border-strong` on `--rw-color-canvas` | 4.12 | 3.0 | control boundary on the page |
| `--rw-color-border-strong` on `--rw-color-surface` | 4.52 | 3.0 | control boundary in a card |
| `--rw-color-ink-muted` on `--rw-color-action-soft` | 5.90 | 4.5 | action badge text |
| `--rw-color-ink-muted` on `--rw-color-success-soft` | 6.14 | 4.5 | success badge text |
| `--rw-color-ink-muted` on `--rw-color-warning-soft` | 6.11 | 4.5 | warning badge text |
| `--rw-color-ink-muted` on `--rw-color-danger-soft` | 5.73 | 4.5 | danger badge text |

Supporting measurements, computed in the same run:

| Pair | Ratio | Note |
| --- | --- | --- |
| `--rw-color-action-ink` on `--rw-color-action-hover` | 8.09 | the label keeps its contrast on hover |
| `--rw-color-action` on `--rw-color-surface` | 6.53 | action text on a card |
| `--rw-color-success` on `--rw-color-surface` | 7.78 | success text |
| `--rw-color-warning` on `--rw-color-surface` | 7.31 | warning text |
| `--rw-color-danger` on `--rw-color-surface` | 8.95 | error and destructive text |
| `--rw-color-focus` on `--rw-color-surface-muted` | 7.40 | focus ring in a band |
| `--rw-color-border` on `--rw-color-surface` | 1.99 | decorative divider only, never a control |
| `--rw-color-border` on `--rw-color-canvas` | 1.81 | decorative divider only |
| `--rw-color-ink-muted` on `--rw-color-action-hover` | 1.11 | forbidden: muted text never sits on the fill |
| `--rw-color-action-ink` on `--rw-color-canvas` | 1.07 | forbidden: the action label is only used on the fill |

Two naming notes, stated so a later reader does not repeat the ambiguity:

- The card's pair list writes “action ink/canvas 5.95”. The measured 5.95 belongs to
  `--rw-color-action` on `--rw-color-canvas`; `--rw-color-action-ink` on the canvas is 1.07 and is
  not a permitted pairing. The acceptance run asserts both `action`/`canvas` and
  `action-ink`/`action`, so the direction proves the pair the card intended.
- `--rw-color-border` is below 3:1 by design and is limited to dividers. A recipe that needs a
  perceptible boundary uses `--rw-color-border-strong`, which clears 3:1 on every surface it is
  authorised for.

## 6. Journey hierarchy

The reading order is identical at 375 px and 1440 px. The concept boards are
`concepts/journey-1440.svg` and `concepts/journey-375.svg`.

1. `h1` **Journey**, display serif, 2rem (1.75rem at 48rem and below).
2. One context line taken from the journey read: its title and weekly hours. Fixture values:
   `Fixture engineering practice · 6 hours per week`. No value is invented; a journey without a
   saved row shows no context line.
3. The **Next activity** card — the one card in the view, surface filled, unboxed otherwise:
   - eyebrow `Next activity`, small-caps sans, letter-spaced, muted;
   - activity title (`Review one stored passage before publishing`) in display serif at 1.5rem;
   - `50 min planned · Exercise` — minutes and the stored type, never elapsed time;
   - one-sentence reason: `It is the next schedulable activity for this objective, and it is not completed.`
   - primary **Continue learning**, 44 px tall, brick fill, the only filled action;
   - secondary text link **Edit study time**, which opens the availability form;
   - the availability form (`JourneyForm` / `StartLearning` controls) is collapsed behind
     **Edit study time** when a saved journey exists, and is the page when no journey exists.
4. Quiet links below the card, in this order: **Add your job and experience**, then
   **Review the analysis of your job and experience**.
5. Any existing notice or alert stays where it is in the document, but below the card.
6. Saved-version and save-time facts move behind a labelled disclosure or into small muted text
   below the primary content. They never precede the action.

First-start state, kept distinct from continuing: a journey with no approved plan keeps the existing
**Start learning** control and its approval sentence, because that click is the approval. The
**Continue learning** primary belongs to a recommendation that a plan already schedules. LR-09 must
not fold the approval into the continuation label, and this direction adds no second approval path.

The Next activity card is built from the recommendation read the plan names: `next_action.title`,
`next_action.minutes`, `next_action.reason`, and the activity type from the approved plan's own
activity record. A recommendation whose type or plan record is missing renders the fallback state
below rather than a guess.

## 7. Notebook hierarchy

The reading order is identical at both widths. The concept boards are
`concepts/notebook-1440.svg` and `concepts/notebook-375.svg`.

1. Eyebrow `Notebook · 50 min planned`; the `h1` is the **activity title**
   (`Review one stored passage before publishing`), not the page name.
2. One line stating the learner's task, taken from published activity data:
   `Exercise · One paragraph that names the passage it rests on.`
3. Primary **Write an answer for this lesson** (the existing label), visible before scrolling at
   375 px.
4. Lesson body and conversation in a readable 68ch column.
5. A disclosure labelled **Lesson details and rubric**; the lesson version, pack, rubric ID and
   objective ID live inside it. Rubric criteria remain reachable before submission — inside the same
   disclosure or immediately beneath it, never only after the answer.
6. Composer docked last: the task, the body and the criteria come before the message box. Its send
   control is a control, not the view's primary action, so it is outlined rather than filled.
7. Sources and Your notes stay a right rail at ≥60rem and become a labelled drawer below it.

Citation behaviour is drawn, not redesigned: a citation marker in the body opens the exact stored
passage and closing it preserves scroll position and returns focus to the marker. A drawer is used
for the passage; there is no modal rewrite of the reading.

## 8. Alternate state — a recommendation that is a reading

The card must draw the state where the recommended activity has no rubric and therefore no Notebook
lesson. The concept board is `concepts/journey-reading-375.svg`, and the same content applies at
1440 px.

- title `Read the reviewed evidence policy`, display serif 1.5rem;
- `20 min planned · Reading`;
- status line `Notebook has no assessed lesson for this reading.`;
- primary **Open your path** (brick fill), because Path is where a reading is opened and where the
  order of work is explained;
- secondary **Read it in Notebook** (text link);
- no **Continue learning** label in this state.

Nothing in the card says the reading is unavailable or incomplete: it says exactly what the
recommendation is and where it opens. The reason line is not reused here, because the settled copy
for this state is the status line above; no additional promise is invented. When a recommendation
is genuinely unavailable, the existing read-failure and refusal panels keep their current copy and
place in the document; this direction does not invent replacement strings for them.

## 9. Keyboard, focus, reduced motion and 375 px

**Keyboard.** Every action is a native element in the reading order above: the primary is a
`button` when it writes and an `a` when it navigates; disclosure toggles carry `aria-expanded` and
`aria-controls`; the availability form is reached with Tab after **Edit study time**. No custom
widget replaces a native control.

**Focus.** One visible treatment everywhere: 2 px `--rw-color-focus`, 2 px offset; on a filled
action a 2 px surface-coloured inner gap keeps the ring off the brick. Every target is at least
44 px (2.75rem) in both dimensions, carried by padding rather than an invisible overlay. Opening a
drawer or a citation moves focus into it; closing it returns focus to the control or marker that
opened it. No drawer traps focus without an escape route: Escape closes it.

**Reduced motion.** Only control transitions of about 120 ms, and only inside
`@media (prefers-reduced-motion: no-preference)`. No entrance animation, no scroll hijacking, no
layout-dimension animation, and no motion that delays access to a control. Reduced-motion mode keeps
the same result, focus order and interactions.

**375 px.** The phone width is the primary review width, not a fallback. The reading order is
identical to 1440 px; the page gutter is 1.5rem; the display size drops to 1.75rem; the rail becomes
a labelled drawer; tables are replaced by ordered lists rather than asked to scroll sideways; and
the primary action of each view is visible before the first scroll. Colour-only meaning is not
allowed, so every badge and state carries its label at this width too.

## 10. Implementation notes

### LR-04 — tokens and aliasing

Add the semantic block under `:root` in `frontend/src/app/App.module.css`, then alias the existing
names so no module CSS has to change in the same commit:

| Existing name | Alias target |
| --- | --- |
| `--roleward-font-sans` | `var(--rw-font-body)` |
| `--roleward-font-mono` | `var(--rw-font-mono)` |
| `--roleward-text` | `var(--rw-color-ink)` |
| `--roleward-text-muted` | `var(--rw-color-ink-muted)` |
| `--roleward-surface` | `var(--rw-color-surface)` |
| `--roleward-surface-muted` | `var(--rw-color-surface-muted)` |
| `--roleward-border` | `var(--rw-color-border-strong)` |
| `--roleward-focus` | `var(--rw-color-focus)` |
| `--roleward-space-block` | `var(--rw-space-5)` (1.5rem, unchanged) |
| `--roleward-danger` (defined locally in `JourneyPage.module.css`) | `var(--rw-color-danger)` |
| `--roleward-radius`, `--roleward-target-min` | unchanged (not colour tokens) |

Three rules for that change:

1. Define each alias as `var(--rw-…)`; never repeat a hex literal. One edit must reach every route.
2. Alias `--roleward-border` to `--rw-color-border-strong`, because every current use is a control
   or panel boundary. New decorative rules use `--rw-color-border` directly.
3. Scope adoption: apply the new tokens to the shell and one route, then migrate features in place.
   Do not rename existing module variables or restyle three routes in one commit.

### LR-09 — Journey

Replace the standalone start card block with the Next activity card in the hierarchy above, keeping
`StartLearning`'s first-start behaviour and label intact for journeys without an approved plan. The
card reads the recommendation the page already obtains (LR-02 settles how); it must not add a second
read of the journey. Move the availability form behind **Edit study time** as a labelled disclosure
that moves focus to its first control when opened, and leave the form as the page when no journey
exists. Keep the existing notice, failure panels and first-start approval sentence where they are in
the document, below the card. Do not render elapsed time, a mastery claim or a second filled button.

### LR-10 — Notebook

Reorder the existing components rather than rebuilding them: eyebrow and activity-title `h1`, task
line from the published deliverable, `AssessmentLink` above the lesson body, lesson body in the 68ch
column, `LessonCard`'s version/pack/objective/rubric facts moved inside a **Lesson details and
rubric** disclosure with the criteria reachable before submission, composer last, rail retained at
≥60rem and as the existing labelled drawer below it. The assessment link keeps its current label and
its frozen target; the disclosure keeps native `details`/`summary` or the existing button toggle with
`aria-expanded`, so no new primitive is introduced. Citation open/close keeps the current focus
return and scroll preservation.

## 11. Concept boards and captures

Five self-contained SVGs, each labelled `Provisional direction — internal review, not owner-approved`,
using only the token hexes above and the system font stacks (no images, no external fonts, no URLs):

| Board | Size | Shows |
| --- | --- | --- |
| `concepts/journey-1440.svg` | 1440×1024 | Journey hierarchy, banded rail, the one brick primary, annotations |
| `concepts/journey-375.svg` | 375×812 | The same order at phone width, focus ring on the primary |
| `concepts/journey-reading-375.svg` | 375×812 | The reading state: Open your path, no Continue learning |
| `concepts/notebook-1440.svg` | 1440×1024 | Activity-title h1, task line, primary, disclosure, rail, composer last |
| `concepts/notebook-375.svg` | 375×812 | The same order at phone width with the rail as a labelled drawer |

Each board's PNG is captured from its SVG with the Playwright CLI
(`npx playwright screenshot --viewport-size "<w>,<h>" "file:///<abs path>" <png>`), so the capture is
the browser's own rendering of the file rather than a hand export. The render method, the five sizes
and the `file` output are recorded in §13.

## 12. Open questions for the owner

Each question has a recommendation and does not block implementation.

1. **Is a system serif the long-term brand face?** Georgia and its fallbacks ship no download and
   need no licence, and they keep the editorial tone. If a licensed display face is intended, it
   arrives with the ADR-016 visual reference and LR-04's `--rw-font-display` value changes in one
   place. Recommendation: keep the system serif for this milestone. Does not block implementation.
2. **Should the assessment step reuse the brick fill for its submit action?** Yes: one filled
   primary per view still applies, so the assessment view's submit is its only brick element and the
   Notebook view keeps **Write an answer for this lesson**. Recommendation: one brick per view, never
   two on the same screen. Does not block implementation.
3. **Does the muted band stop at the content column or run full-bleed?** Full-bleed bands read more
   editorial but compete with the rail on Notebook. Recommendation: bands stop at the content column,
   and the rail keeps its own muted surface; the two never overlap. Does not block implementation.
4. **Is a 48rem single breakpoint enough for the display size?** The scale drops display from 2rem to
   1.75rem once, at 48rem, and changes nothing else. A tablet-specific size would add a second step
   the content does not need yet. Recommendation: keep one step and revisit after R3 walkthroughs.
   Does not block implementation.
5. **Should “Edit study time” be the permanent label for the availability form?** It
   is the settled label for this direction and matches what the form changes. Recommendation: keep
   it, and keep any first-start form in place until a plan exists. Does not block implementation.

## 13. Verification record

- **Contrast.** A Python 3 script with no packages implements the formula in §5, recomputes every
  pair in the table, prints each ratio and asserts body/prose pairs ≥ 4.5:1, focus/canvas ≥ 3:1 and
  border-strong/canvas ≥ 3:1. Every asserted pair passes and every printed ratio matches this
  document within 0.02.
- **Captures.** Five PNGs were rendered from the five SVGs at each board's own viewport, using the
  Playwright CLI against the local `file://` path (no server was needed, so the HTTP fallback in the
  card was not used). Each capture is larger than 10 KB and `file` reports the requested pixel size:

  | Capture | `file` output | Size |
  | --- | --- | --- |
  | `concepts/journey-1440.png` | `PNG image data, 1440 x 1024, 8-bit/color RGB, non-interlaced` | 111,893 bytes |
  | `concepts/journey-375.png` | `PNG image data, 375 x 812, 8-bit/color RGB, non-interlaced` | 46,245 bytes |
  | `concepts/journey-reading-375.png` | `PNG image data, 375 x 812, 8-bit/color RGB, non-interlaced` | 43,766 bytes |
  | `concepts/notebook-1440.png` | `PNG image data, 1440 x 1024, 8-bit/color RGB, non-interlaced` | 129,700 bytes |
  | `concepts/notebook-375.png` | `PNG image data, 375 x 812, 8-bit/color RGB, non-interlaced` | 51,674 bytes |

  The exact commands were `npx playwright screenshot --viewport-size "1440,1024"
  "file:///C:/Users/abaza/orca/workspaces/roleward/oystercatcher/docs/evidence/learning-revamp/concepts/<stem>.svg"
  docs/evidence/learning-revamp/concepts/<stem>.png` for the two desktop boards and
  `--viewport-size "375,812"` for the three phone boards, run from the lane worktree root.
- **Board text fit.** Every SVG was loaded in Chromium at its own viewport and each `text` bounding
  box measured; no text crosses the board edge or the card it belongs to at 375 px.
- **No `npm run` gate.** This card changes no source, test, fixture, dependency, lockfile or config,
  so a build, lint or test run would prove nothing about the repository that this evidence claims.
  The allowlist is documentation, SVG and PNG only.
