# ADR-015 — Step-rail onboarding and the owner-scoped skill profile

- **Status:** proposed (requirements owner-directed 2026-12-06; design review at CP15)
- **Related:** ADR-004 (identity, scope, versioning), ADR-007 (data inventory and retention),
  ADR-014 (goal, gap and path), PRD US-01, US-04, US-24, US-25; Technical Design §6–§7
- **Scope:** the first-run onboarding experience, its persistence and its accessibility contract

## Context

Onboarding is one form. A learner fills every field, the form autosaves, and the first successful
save creates the journey (`create on first save`, 800 ms autosave, one idempotency key per attempt).
The form is a good editor but a poor first-run experience: it asks for a goal, a job advert, a CV,
a title and a time budget in one screen, and the first save is both the create and the commit. The
owner wants a guided rail in steps, with no explicit "save".

The journey contract requires **complete, frozen constraints** at creation: `JourneyConstraints`
carries the mode, start date, horizon and explicit per-week capacities, and every plan version is
validated against them. Creating a journey at step 1 with placeholder constraints would freeze the
wrong values and force a second "real" create.

## Decision

1. **Five steps.** Account (existing auth) → Goal → Skills and experience → Availability → Review
   and create. Each step is one landmark with a labelled step indicator, Back and Continue, and a
   focused error summary when the step is invalid. No explicit Save button exists.
2. **The rail does not create a journey until the review step.** Steps 1–4 keep their answers on the
   device; step 5 shows the goal, the target-skill count, the self-report assumptions and the time
   budget, and one explicit action commits the journey with the existing idempotent create. No plan
   is generated or activated by the rail.
3. **The skill profile is committed at the end of step 3, owner-scoped.** It is a durable,
   versioned `SkillProfileVersion` (ADR-014), so skills and levels survive an abandoned rail and
   prefill the next visit. It is deleted with the account, not with a journey.
4. **No server-side draft record in M5.** The rail's unfinished answers are device-local; the
   durable parts are the committed skill profile and the existing journey. This deliberately avoids
   a new draft table, a draft retention value and a draft deletion path. Cross-device resume and
   abandoned-rail funnel analytics are the revisit triggers for a `JourneyDraft`.
5. **The existing journey form stays the edit surface.** The rail owns first-run onboarding; the
   journey page owns later constraint edits and resume. The rail is not a second editor for the
   same fields, and neither surface duplicates validation rules — both call the same typed
   validators.
6. **Accessibility and mobile are part of the contract.** Steps are reachable by keyboard, step
   changes are announced politely, the error summary receives focus but is not the default focus,
   targets are at least 44 px, the layout works at 375 px without horizontal scroll, motion has a
   reduced-motion alternative, and no step loses earlier answers on Back.
7. **Telemetry is counts only.** Step reached, step completed, validation failure code and
   abandoned step are emitted under the closed allowlist with no skill names, goal text, employer
   identity or profile content.

## Consequences

- New frontend surface: an onboarding feature folder and route, reusing the existing fields,
  validators, error-summary pattern and session guard.
- One new owner-scoped record and route for the skill profile, plus its account-deletion coverage.
- The first-run path becomes measurable without a draft table: step reached is a client event, and
  completion is the journey create.
- A learner who abandons the rail keeps a committed profile and no journey. That is the intended
  state and must be stated in the data inventory; it is not a hidden partial account.
- The rail must not be the only way to edit availability later, or a returning learner would have
  to re-run onboarding.

## Alternatives rejected

- **Create the journey at step 2 with placeholder constraints.** Rejected: constraints are frozen
  into plan validation; placeholder values would either block the first plan or silently change.
- **A server-side draft record now.** Rejected for M5: it adds a retention value, a deletion path
  and a second "journey-like" object before the cross-device need is demonstrated.
- **A wizard with an explicit Save per step.** Rejected: it is the current friction with more
  clicks, and it makes a half-validated step durable.
- **Add the goal and skills to the existing single form.** Rejected: it makes the first screen
  longer, not shorter.

## Revisit trigger

Revisit if onboarding abandonment becomes material, if cross-device resume is required, if the
owner wants more than one concurrent goal, or if the journey contract gains a supported draft state.

## Amendment 2026-12-08 — the rail advances on a committed answer

Owner-approved change delivered and verified in the guided-setup experiment (delivery backlog US-25,
S7-02; evidence in [tasks/todo-ux.md](../../tasks/todo-ux.md) and
[docs/evidence/ux/onboarding-browser.md](../evidence/ux/onboarding-browser.md)). Decision 1's
Continue control is superseded for the steps whose answers are already validated locally.

- **Advancement is a commitment, not a click.** A deliberate option activation (click, Enter or Space
  on a choice) commits that choice and advances once the step is valid. A changed, valid typed answer
  commits on Enter or on leaving the field; a text area keeps newlines, supports Ctrl/Command+Enter
  and ignores IME composition. Arrow-key traversal, initial defaults, draft hydration, Back and
  focus alone never advance, and blur and Enter for the same answer coalesce into one write.
- **A pending write finishes before the rail moves.** A refusal keeps the input, focuses its error
  and offers retry; invalid or incomplete edits stay visible and never advance.
- **List completion and the journey stay explicit.** The skills list ends on **Done adding skills**
  or **Skip skills** under the existing optionality rules, the profile still commits at the end of
  step 3, and the journey is still created by the one explicit action on the review step.
- **One navigation representation.** The five steps render through one shared ordered rail with
  `aria-current="step"`, visible completed and current states that do not depend on colour, 44 px
  targets, short labels at 375 px and no horizontal scrolling. Only an explicit per-step edit action
  returns to an answered step; an exiting panel leaves the tab order and accessibility tree.
- **Motion is presentation only.** A step change fades and moves at most 8 px over about 160–220 ms,
  forward or back, and moves focus once to the destination heading. A browser with same-document
  View Transitions cross-fades the real outgoing DOM; without the API the incoming panel fades. Under
  `prefers-reduced-motion: reduce` the change is immediate, and no action waits for an animation.

Verification evidence: unit and component suites plus Chromium runs at 375 px and 1280 px on both
panel paths, with a two-digit availability entry, Back with retained answers, one journey create per
intent and no console errors. The browser run also proves the earlier View Transitions defect (lost
answers and destination focus) is closed.
