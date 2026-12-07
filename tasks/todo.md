# Roleward learning experience revamp checklist

[Milestone plan](plan.md) · [Approved idea](../docs/ideas/roleward-learning-revamp.md) · [I5 record](handoff-i5.md)

The owner added an **inference and prompt-optimisation workstream** to this milestone on the same
branch. Its cards are [`todo-infer.md`](todo-infer.md), governed by [`plan-infer.md`](plan-infer.md)
and the idea [`analysis-progress-and-inference-latency.md`](../docs/ideas/analysis-progress-and-inference-latency.md).
The revamp cards here and the `INF-*` cards share one integration branch and merge discipline; the
inference plan's file ownership and CP-INFER checkpoints apply to its workstream.

Tasks are proposed and estimates are worker-hours. Run the named commands from `frontend/` unless noted. At each checkpoint review the integrated slice and record the result, including failures and limitations. Run focused checks after every task and integration checks after staggered batches of two to three merged tasks. Ask the integration lead to split a slice if implementation would exceed five files or a focused session. Use separate changes for explicit requirement or scope decisions.

## Design and feasibility

### LR-01 — Establish the visual direction

- [x] **A · 1–1.5 h · M · No dependencies.** Compare the CP14 Journey and Notebook with a paired desktop and 375 px concept using the same synthetic activity. Show title, reason, time, primary action and one alternate state. Pick a type hierarchy and semantic colour roles with visible focus.
- [x] **Accept** when the owner can review the same content at both widths, see where the learning action sits and identify which elements carry emphasis. Record visual decisions and open questions in the milestone evidence.
- [x] **Verify** by walking the concept with the prototype task from the plan and measuring the proposed token pairs for text and focus contrast. Keep the baseline viewport and fixture recorded.

Likely files or evidence — `docs/evidence/learning-revamp/visual-direction.md`, responsive concept captures.

**Evidence.** Lane A `04b677a`, merged `608dcbd`. `docs/evidence/learning-revamp/visual-direction.md`
plus five settled concept boards (`journey-1440`, `journey-375`, `journey-reading-375`,
`notebook-1440`, `notebook-375`) and their PNG captures at 1440×1024 / 375×812. The Python contrast
proof recomputed all 16 documented pairs within 0.02 and cleared every stated minimum (ink/canvas
14.62, focus/canvas 8.14, border-strong/canvas 4.12). `git show --name-only` listed exactly the 11
allowlisted files; no source, test, dependency or config changed, so no npm gate applied. Status is
provisional internal R1 evidence, not owner approval; five open questions are carried to
`.orca/owner-questions.md`.

### LR-02 — Prove the activity launch boundary

- [x] **B · 1–1.5 h · S · No dependencies.** Trace the authorised plan version, recommended ID, activity kind, existing rubric requirement, session and explicit chooser. Define a narrow launch intent that A can produce and B can validate.
- [x] **Accept** when the handoff records the matching, reading, stale, absent and failed-read outcomes, identifies any contract gap and defines Back/reload behavior. Confirm whether the supported fixture can use the existing reads.
- [x] **Verify** the existing selection tests and inspect the I5 browser fixture for the approved plan and recommended activity. Record the exact scenario and fallback with the affected files.

Likely evidence — `docs/evidence/learning-revamp/activity-launch.md`. Read `src/features/notebook/useNotebookBootstrap.ts`, the notebook activity selection and the I5 fixture.

**Evidence.** Lane B `8fda8bf`, merged `0168122`. `docs/evidence/learning-revamp/activity-launch.md`
settles the `?activity=&plan=` transport, a four-outcome parser, the stale/missing/unassessable
refusals with no write, the request matrix, the state shape, exact copy and the proposed LR-05
allowlist. Acceptance in the integration tree: `npm run test -- --run
src/features/notebook/notebookActivities.test.ts src/features/notebook/NotebookPage.test.tsx` →
2 files, 46 tests passed; `npm run typecheck` → clean. No server read is missing. Recorded decisions:
the committed fixture proves matching/unassessable/missing/stale unmodified; failed-activities and
no-next_action use stub answers; D1 clarifies the matrix's ordinary row (a literal null
recommendation still stops at `no_next_action`, while an unassessable recommendation falls through),
and D15 adds `RequireSession` to LR-05 so an expired session does not drop the intent.

### LR-03 — Capture the regression baseline

- [x] **E · 1–1.5 h · S · No dependencies.** Record the agreed starting commit, existing browser checks, reference captures and any existing failures. Cross-check the privacy page’s claims about stored data, live mode and retention against current repository evidence. Give D the discrepancies with references.
- [x] **Accept** when each planned route has a baseline reference or an explicit evidence gap and each disputed data claim has a verification path.
- [x] **Verify** `npm run test:e2e -- tests/e2e/i5-journey.spec.ts tests/e2e/i5-mobile.spec.ts`. Cross-check the current Data and privacy code, the data inventory and CP14/CP15 records. Keep fixture vs mounted-route claims distinct.

Likely evidence — `docs/evidence/learning-revamp/baseline.md`.

**Evidence.** Lane E `9c19022`, merged `6c23e98`. `docs/evidence/learning-revamp/baseline.md`
records the base `fbe7e09`, the 16-route coverage table (five routes have no CP14 capture,
thirteen lack a 375 reference), and 25 audited privacy claims: 15 supported, 10 stale across nine
defects (no live transport, no route writes, no CV/source/assessment records, telemetry field list,
retention/purge, backup sentence, inventory/CP15 rows). Acceptance re-run in the integration tree at
`6c23e98`: `npm run test:e2e -- tests/e2e/i5-journey.spec.ts tests/e2e/i5-mobile.spec.ts` →
17 passed (13.5s); `npm run test -- --run src/features/settings/SettingsDataPage.test.tsx` → 17
passed. Lane run also recorded 734 unit tests, typecheck and lint clean. The foreign Vite listener on
`[::1]:5173` (PID 40236, integration checkout, started 2026-12-05) was reported and left running; it
does not bind IPv4, so the suite started its own `127.0.0.1` server. Mounted-route persistence and
live provider remain unproved.

### R1 — Design and feasibility checkpoint

- [x] Review the narrow and desktop concepts, approve the visual direction for implementation and record the launch boundary and limitations. A, B and E publish their decisions so all five lanes can proceed from the same baseline.

**R1 record (internal, owner offline).** Visual direction accepted for implementation as
provisional: tokens, type scale, surface rules and the five concept boards are settled in
`docs/evidence/learning-revamp/visual-direction.md`; the exact-launch boundary is settled in
`docs/evidence/learning-revamp/activity-launch.md`; the regression baseline and route coverage are in
`docs/evidence/learning-revamp/baseline.md`. Limitations carried forward: ADR-016's visual/content
reference is absent (LR-18's landing slice parks if it truly needs it); ten stale privacy claims are
assigned to LR-17; five routes have no CP14 capture and thirteen lack a 375 reference; no
mounted-route persistence or live-provider evidence; owner approval and CP14/CP15 signoff are not
claimed.

## First parallel implementation

### LR-04 — Add shared visual tokens

- [x] **A · 1–1.5 h · S · LR-01.** Add semantic aliases for layout surfaces, actions, focus, spacing and type in the existing CSS entry point. Scope adoption so the first route demonstrates the direction and independent features can migrate in place.
- [x] **Accept** when the shared tokens support body and display type, one primary action, default/hover/focus/disabled states and a readable warm palette. Existing app and public shell landmarks still operate.
- [x] **Verify** `npm run build`, focused `Layout` tests and manual 375/1440 px contrast and focus checks on the integrated shell.

Likely files — `src/app/App.module.css`, `src/components/Layout.module.css`.

**Evidence.** Lane A `892977e`, merged `2153b6d`. Added the 18 colour tokens, the type and spacing
scales, and aliased every existing `--roleward-*` name; adopted them in `App`, `Layout`,
`PrimaryNavigation` and `ShellSession` CSS only. Integration checks: `npm run build` exit 0;
`npm run test -- --run src/components/Layout.test.tsx src/features/auth` → 4 files, 55 tests passed;
legacy-hex grep in the four files → no matches. Rendered 375×812 and 1440×1024 Journey captures in
`.orca/evidence/lr04/` show the warm canvas/surface and display serif; a keyboard-focused **Start
learning** control computes `2px solid rgb(31, 78, 90)` at `2px` offset. `--roleward-space-block` is
kept at 1.5rem (`--rw-space-5`) and `--roleward-border` maps to the strong boundary; the LR-01 alias
table was corrected to match. Palette remains provisional, not owner-approved.

### LR-05 — Validate a named Notebook launch

- [x] **B · 1.5–2 h · M · LR-02.** Validate a named launch against authorised approved-plan activity data before preparing the pack or starting the lesson. Handle stale, absent, mismatched and unopenable intent with recovery. Let the ordinary Notebook entry and chooser use their existing selection rules.
- [x] **Accept** when an exact eligible activity opens and ineligible or changed intent explains the stop without opening a different lesson. Direct visits, Back and reload follow the recorded LR-02 behavior.
- [x] **Verify** `npm run test -- --run src/features/notebook` with matching and mismatched activity cases. Check at the HTTP boundary that a refused launch performs no lesson/session writes.

Likely files — `src/features/notebook/useNotebookBootstrap.ts`, `NotebookPage.tsx`, `NotebookPage.test.tsx` and related selection code.

**Evidence.** Lane B `af87369`, merged `c168149`. Added `notebookLaunch.ts` (four-outcome parser
and the one path producer), wired the bootstrap order and the `launch_unavailable` state, rendered
the link/refusal regions, made the chooser write the address, and preserved the full sign-in return
target. Integration acceptance: `npm run test -- --run src/features/notebook src/features/auth` →
11 files, 141 tests passed (baseline 126; +10 NotebookPage, +4 parser, +1 session flow);
`npm run typecheck` and `npm run lint` exit 0. Refused launches assert zero prepare/lesson/session
POSTs for stale, missing, unassessable, incomplete, failed-activities and withdrawn-limited cases.
Findings: a pending limited-pack confirmation is now withdrawn when the address names a different
target; the record's no-stylesheet line was superseded by additive launch classes using existing
tokens. No e2e: LR-19 owns the launch browser scenario.

### LR-06 — Make the mobile path actionable

- [x] **C · 1.5–2 h · M · LR-01, LR-04 at integration.** Lead with the next step, its reason and a link when the destination is supported. Render ordered steps with kind, state, prerequisites and applicable actions together. Use readable names from authorised data where available, keeping raw keys in details.
- [x] **Accept** when a 375 px learner can read the order, state, prerequisite and existing skip/assessment actions without moving a table sideways. Preview decline and approval retain their existing behavior.
- [x] **Verify** `npm run test -- --run src/features/path` and the Path scenario in `i5-mobile.spec.ts`, including keyboard access and visible focus for disclosures.

Likely files — `src/features/path/PathPage.tsx`, `PathPage.module.css`, `PathPage.test.tsx`, `pathView.ts`.

**Evidence.** Lane C `2320b95`, merged `66b8a36`. Path is one ordered card list with the next step, reason, prerequisite links, supported action and identifier disclosures; the 640 px step table and the 26/40 rem floors are gone. Integration `npm run test -- --run src/features/path` → 31 tests passed. Integration browser run `npm run test:e2e -- tests/e2e/i5-mobile.spec.ts` → 11 passed, including the new no-pan assertion (both steps and state text inside 375 px, zero overflowing scroll boxes), keyboard disclosure focus, decline-leaves-version, plus the goal and rail scenarios from LR-07/LR-08. Fixture-stubbed, so this proves layout/interaction, not mounted-route persistence. One existing test renamed from `..._columns` to `..._places` and strengthened; `STEP_KIND_NOTES` remains exported but unrendered.

### LR-07 — Move skill review ahead of input forms

- [x] **D · 1–2 h · M · LR-01, LR-04 at integration.** Put goal and skill review before advert/CV intake. Use human-readable catalogue names where the read provides them. Keep target basis, capability state and evidence distinct. Put add/remove and intake near their relevant entries or behind labelled disclosures.
- [x] **Accept** when a mobile learner can tell whether a target comes from an employer, template or personal choice, inspect the supporting record and see the employer coverage consequence before removing a target. Preserve unknown, not covered and self-reported states with their own labels.
- [x] **Verify** `npm run test -- --run src/features/goal` and the goal scenario in `i5-mobile.spec.ts`. Check a failed save with the entered text retained where supported.

Likely files — `src/features/goal/GoalPage.tsx`, `GoalPage.module.css`, `GoalPage.test.tsx`, `GapEditor.tsx`, `GapEditor.test.tsx`.

**Evidence.** Lane D `9479556`, merged `b221a6b`. Stored-goal order is now goal statement → targets → gap → removal → add search disclosure → one intake disclosure; **Send this revision** is secondary. Integration `npm run test -- --run src/features/goal` → 2 files, 25 tests passed (21 existing + 4 new). Playwright deferred: lane C held the browser port; the coordinator runs the extended goal scenario in the merged tree. Known limitations: `RoleIntake.tsx` is untouched, so a template-only role goal still lists template suggestions inside the folded intake as well as in the authoritative target list; the add search starts expanded to keep the unchanged gap-editor browser scenario working.

### LR-08 — Put the current onboarding step first

- [x] **E · 1–1.5 h · M · LR-01, LR-04 at integration.** Compact the mobile rail with the step count and current task above its navigation. Keep earlier completed steps reachable and preserve the five-step flow, device-local draft and linked errors.
- [x] **Accept** when a learner at 375 px can reach the current form without scrolling through future steps. Back preserves answers and errors take focus after invalid Continue. The final create step remains explicit.
- [x] **Verify** `npm run test -- --run src/features/onboarding` and the rail scenario in `i5-mobile.spec.ts`, including narrow touch targets and keyboard flow.

Likely files — `src/features/onboarding/OnboardingRail.tsx`, `OnboardingRail.module.css`, `OnboardingRail.test.tsx`.

**Evidence.** Lane E `f6172f5`, merged `19f8e47`. Narrow render shows `Step n of 5 · <label>` above the panel and keeps the five-step list behind a collapsed **Show all five steps** disclosure; wide render is unchanged. Integration `npm run test -- --run src/features/onboarding` → 2 files, 42 tests passed (26 rail tests incl. 4 new). One existing corrupted-draft assertion moved to read storage at restore time, strength unchanged. Playwright rail scenario deferred to the merged-tree run.

### R2 — Foundations checkpoint

- [x] Integrate the tokens and exact Notebook launch. Smoke-test Path, Goal and onboarding on the shared branch. Run typecheck and the focused suites. Publish any vocabulary or token changes for the remaining lanes.

**Evidence (recorded 2026-12-07, internal review).** Tokens (LR-04), the exact launch (LR-05),
Journey's recommendation (LR-09), Notebook's hierarchy (LR-10), the Path list (LR-06), Goal's review
order (LR-07) and onboarding's rail (LR-08) are all merged. The **serial** browser gate,
`CI=1 npm run test:e2e`, is **101 passed** at `bb73e58`; the four suites that were red through wave 2
(`shell` 17, `i5-mobile` 11, `i2-i4-journey` 10, `i5-golden` 5) are green after LR-BR-01/02/03, and
`i1-journey` is green after LR-09S. Backend gates: pyright **0 errors**, mypy clean (187 files), ruff
and format clean, `check-fixtures` clean. Published for the remaining lanes: the semantic tokens
(`--rw-*`), the launch shape (server-validated activity + plan version, no silent fall-through), and
the rule that a new page read needs its stub plus a narrow named console-gate predicate.

## Learning flow

### LR-09 — Put the next activity on Journey

- [x] **A · 1.5–2 h · M · LR-04, LR-05.** Show the approved-plan recommendation as a title, planned time, concise reason and **Continue learning** action backed by the agreed handoff. Put the availability form behind **Edit study time**. Preserve the existing first-start approval and refusal behavior.
- [x] **Accept** when the first viewport at 375/1440 px shows the recommendation and one action opens the named activity. Missing/blocked recommendations offer a relevant existing destination and a fresh journey states the approval effect before activation.
- [x] **Verify** `npm run test -- --run src/features/journey src/features/notebook` and a browser walkthrough with approved, fresh and unavailable fixture states.

Likely files — `src/features/journey/JourneyPage.tsx`, `JourneyPage.module.css`, `JourneyPage.test.tsx` and a colocated recommendation component if needed.

**Evidence.** Lane A `9a80f79`, merged `3b41784`. A saved journey reads progress; an approved plan leads with the next-activity card (eyebrow, title, minutes/type, verbatim reason, one filled action), the form sits behind **Edit study time**, a documented 404 keeps the StartLearning approval and open form, a null recommendation names the plan destination, and any other progress failure offers a retry without the approval card. Integration `npm run test -- --run src/features/journey src/features/notebook` → 13 files, 213 tests passed. Browser repair **LR-09R** is queued because the legacy shell/i2–i4 specs do not stub the new progress read (500 on the Vite proxy) and i2–i4's rubric assertion is fixed by LR-10R.

### LR-10 — Put the learning task at the top of Notebook

- [x] **B · 1.5–2 h · M · LR-04, LR-05.** Lead with the activity title, objective and existing answer action. Place lesson metadata and the full rubric in appropriate disclosure/detail views with the rubric visible before submission. Refine the composer and keep Sources and Notes usable across widths.
- [x] **Accept** when the initial learning view shows the next action, the focused content remains readable above the docked composer, and a citation opens its exact authorised passage with focus restored on close. Loading, limited coverage and failed-stream recovery remain discoverable.
- [x] **Verify** `npm run test -- --run src/features/notebook` and `npm run test:e2e -- tests/e2e/notebook-layout.spec.ts`, plus a mobile keyboard and citation walkthrough with reduced motion enabled.

Likely files — `src/features/notebook/NotebookPage.tsx`, `NotebookPage.module.css`, `NotebookRail.tsx`, `NotebookPage.test.tsx`.

**Evidence.** Lane B `5d35945`, merged `a0ca866`. The ready Notebook leads with the activity title as its `h1`, the objective and the answer action; metadata sits in a **Lesson details** disclosure and the rubric is its own region before the lesson body, so collapsing the lesson leaves the rubric visible. Browser repair **LR-10R** (`35dfa49`, merged `2ab75df`) aligned the four specs' ready-state assertions: `notebook-layout` 10/10 and `i2-i4-journey` 10/10 pass in the integration tree. The `i5-journey` (6/9) and `i5-golden` (3/5) suites still fail on three pre-existing drifts repaired by **LR-BR-01** (Path's list rows, the `Edit study time` and intake disclosures, and the width helper's treatment of a folded control), all reproduced on the base specs.

### LR-11 — Summarise work and skill evidence on Progress

- [x] **C · 1–2 h · M · LR-04, LR-06.** Put the recommendation and available learner-facing progress above provenance. Keep activity completion, assessed skill and requirement coverage legible as separate concepts using the values each server read supplies. Link to the owning view when the report lacks a detail.
- [x] **Accept** when the default view explains the next action and makes evidence inspectable without requiring a journal watermark or raw ID. Zero and unavailable values read differently, and no implied readiness score is rendered.
- [x] **Verify** `npm run test -- --run src/features/progress` and a manual keyboard traversal from the recommendation to an evidence record at 375 and 1440 px.

Likely files — `src/features/progress/ProgressPage.tsx`, `ProgressPage.module.css`, `NextActionPanel.tsx`, `ProgressPage.test.tsx`.

**Evidence.** Lane C `360a907`, merged `9db762a`. The ready page now reads `path/progress` behind a settled plan-pinned report (a documented `404` renders as an absence, a planless journey spends no request), and renders **Next action** → **What you did** → **What your evidence supports** → **Preparation evidence for requirements** → **What this recommendation is pinned to** → **Evidence identifiers cited on this page** → limits. Recorded zeros are stated as recorded, planned minutes are labelled an estimate, and no percentage, score or readiness figure is rendered. Integration `npm run test -- --run src/features/progress` → 41 passed. The unused `UnpublishedStatePanel.tsx` was removed in `7c48cbf`. Browser re-run owed: `i2-i4-journey`, `i2-i4-mobile`, `i5-journey`, `i5-golden`.


### LR-12 — Bring the weekly plan to the top

- [x] **D · 1.5–2 h · M · LR-04, LR-07.** Lead with the relevant week, next scheduled work where available, declared budget and uncovered objectives. Put version history and detailed curriculum in readable secondary views. Keep draft and approved states visually clear and use the existing approval flow.
- [x] **Accept** when the learner can find the time commitment and coverage trade-off before approving, inspect the eight-section curriculum and review an older version without making it active.
- [x] **Verify** `npm run test -- --run src/features/plan` and browser checks for draft, approved, uncovered and failed approval states at 375 px.

Likely files — `src/features/plan/PlanPage.tsx`, `PlanPage.module.css`, `PlanBudget.tsx`, `PlanApproval.tsx`, `PlanPage.test.tsx`.

**Evidence.** Lane D `0dcadf9`, merged `685fe41`. New **Where this plan starts** (version, state, week count, scheduled minutes, first-week capacity, roadmap narrative) leads, then **Weekly budget**, **Objectives this plan does not cover**, the approval, a new **The eight sections of this plan** (text behind native disclosures, Markdown never as markup), **The draft you are reading**, and version history last. Integration `npm run test -- --run src/features/plan` → 35 passed. The curriculum assertion was scoped to the sanitised budget region in one test (`window.__planInjected` still proves text, and no script element or `in window` remains); no behavioural assertion was removed.


### LR-13 — Simplify sign-in

- [x] **E · 0.5–1 h · S · LR-04, LR-08.** Use the shared typography and action styling on the existing sign-in form. Keep the copy focused on signing in, feedback and the route to registration.
- [x] **Accept** when keyboard users can submit, recover from an error and reach the existing registration route. Return navigation and the session guard still work.
- [x] **Verify** `npm run test -- --run src/features/auth` and `npm run test:e2e -- tests/e2e/shell.spec.ts`.

Likely files — `src/features/auth/SignInPage.tsx`, `SignInPage.test.tsx`.

**Evidence.** Lane E `fb35f2e`, merged (see this wave's log). The page uses the display face and size, the action colour for submit and the registration link with the shared focus ring, 44 px targets and a 32 rem column; the lede now names the session and the return path and drops build-specific wording. Integration `npm run test -- --run src/features/auth src/app` → 57 passed, typecheck and lint clean. The shared stylesheet also improves the registration page and the guard's retry styling; `RegisterPage.test.tsx` was untouched and passes. Gate: 375 px sign-in, invalid submit, refused-session notice, registration link, pending state.


### R3 — First learning walkthrough

- [x] Put the Journey → Notebook flow in front of the owner using the synthetic role scenario. Record how quickly the intended activity is identified, click count, title match and one recovery case. Compare the narrow and desktop captures. Resolve any launch, clipping or consent problem before expanding the shared navigation.

**Evidence (recorded 2026-12-07, internal walkthrough, not an owner signoff).** The flow is the one
`docs/evidence/learning-revamp/browser.md` records: the recommended activity's title, `50 min
planned`, the reason and one `Continue learning` action are inside the first 812 px, and one
keyboard `Enter` opens the same activity, lesson and pack with the stored session restored. One
citation opens its exact passage and returns focus on `Escape`; the 375 px Journey → Notebook →
Progress walk has no sideways pan, no unreachable control and zero axe violations; the missing and
changed recommendation states each explain themselves without a fallback launch. Findings resolved
before this record: LR-09's launch producer, LR-10R's ready-state assertions and LR-BR-01/02/03's
navigation repairs (all merged). Open findings: the 1440 px review was a width measurement, not a
third capture; no independent reviewer was observed, so the first-wrong-turn observation belongs to
R5; and CP14/CP15 remain open owner reviews. The `LR-04 → LR-09 → LR-10` sequence is merged at
`3a80ce6`, so the launch, clipping and consent checks are recorded and no card is blocked by R3.

## Complete the route pass

### LR-14 — Organise learner navigation

- [x] **A · 1–1.5 h · M · LR-04, LR-09, LR-11.** Group learning destinations around Journey, Path, Notebook and Progress, with planning, records and account actions easy to find. Put technical preview and fixture metadata in suitable secondary UI. Retain a compact mobile menu.
- [x] **Accept** when deep links and authorization behave as before, the active destination is unambiguous and mobile navigation, export and data controls are keyboard reachable.
- [x] **Verify** `npm run test -- --run src/components/Layout.test.tsx` and `npm run test:e2e -- tests/e2e/shell.spec.ts tests/e2e/i5-mobile.spec.ts`.

Likely files — `src/components/PrimaryNavigation.tsx`, `PrimaryNavigation.module.css`, `Layout.tsx`, `Layout.module.css`, `Layout.test.tsx`.

**Evidence.** Lane C `d2e6cc2`, merged `5e95908`. The one `nav aria-label="Main"` now holds three labelled groups — **Learn** (Journey, Your path and progress, Notebook and tutor, Progress), **Plan and records** (Goal and gap, Plan, Assess your work, Readiness, Export) and **Site and account** (Start, Contracts preview, Data and privacy, then Sign in or Sign out) — with every label, path and the drawer behaviour unchanged and sign-out still the landmark's last control. The Mode/Environment/Build block moved into one closed **Build metadata** disclosure. Integration `npm run test -- --run src/components src/app` → 118 passed. Browser repair **LR-BR-02** follows for five assertions the new stop and group headings moved.


### LR-15 — Clarify the existing assessment handoff

- [x] **B · 1–1.5 h · M · LR-10.** Make the answer, criteria, submission, rubric feedback and retry sequence legible in the existing assessment view. Preserve the frozen activity, lesson, source and rubric references at the boundary.
- [x] **Accept** when learners can inspect criteria before submitting, review feedback and find the next action or retry. Failed submission gives recoverable feedback and older attempts and assistance history remain inspectable as supported.
- [x] **Verify** `npm run test -- --run src/features/assessment src/features/notebook` and the assessment handoff in `i5-journey.spec.ts`, including a recoverable failure case in the focused suite.

Likely files — `src/features/assessment/AssessmentPage.tsx`, `AssessmentPage.module.css`, `AssessmentPage.test.tsx`, `src/features/notebook/AssessmentLink.tsx`.

**Evidence.** Lane D `71b5585`, merged (see log). The ready view states one five-step sequence in **How this works**, keeps the criteria before the form (not behind a disclosure), labels the attempt region, and adds one sentence plus a **Filed record** provenance row to the judgement naming the judgement and attempt identifiers — it does not invent an older-attempt list the read does not publish. Frozen target values and the rubric identifier are printed verbatim; a failed submission keeps the answer and the same submit control; a refused session keeps its no-retry state. Integration `npm run test -- --run src/features/assessment src/features/notebook` → 159 passed.


### LR-16 — Put the export action first

- [x] **C · 1–1.5 h · M · LR-04.** Lead with **Download for Obsidian**, the applicable plan version and important warnings. Put the preview, section inventory and technical metadata in readable secondary views.
- [x] **Accept** when a learner can download the committed file directly, see material omissions before downloading and navigate the preview by keyboard. The export artefact remains byte-identical for a fixed committed version.
- [x] **Verify** `npm run test -- --run src/features/export` and the export download fixture in `i5-journey.spec.ts`. Compare the response fixture or intercepted bytes as appropriate.

Likely files — `src/features/export/ExportPage.tsx`, `ExportPage.module.css`, `ExportDownload.tsx`, `ExportPage.test.tsx`.

**Evidence.** Lane G `747ceb1`, merged `3439388`. The ready page now leads with **Download the note** (plan version and served filename as labelled facts), then **Warnings this render raised**, **What this export leaves out**, **The artefact this render filed**, the preview, the eight sections and the metadata-only sources. Empty, failed, stale, oversized and refused states are untouched, and the download still uses the same hook and `saveDownload` with the server-declared `journey-export-plan-v<version>.md`. Integration `npm run test -- --run src/features/export` → 32 passed.


### LR-17 — Reconcile the privacy surface

- [x] **D · 1.5–2 h · M · LR-03, LR-04.** Verify the claims flagged in the baseline and replace stale build descriptions with supported statements. Show the data restrictions and direct links to relevant controls. Keep typed confirmations, scoped consequences, receipts and actual retention limitations accessible.
- [x] **Accept** when each revised material claim can be traced to the current implementation or approved privacy position, and keyboard users can reach the account, journey and source controls. Unresolved retention decisions remain explicit.
- [x] **Verify** `npm run test -- --run src/features/settings`, review CP15 and the inventory, and exercise the fixture deletion/receipt browser cases. Record mounted-route evidence separately if used.

Likely files — `src/features/settings/SettingsDataPage.tsx`, `SettingsDataPage.module.css`, `SettingsDataPage.test.tsx` and the data inventory if a verified factual correction affects it.

**Evidence.** Lane D `a60ca05`, merged `c0f2919`. Claims 1–7 and the inventory staleness are corrected from the tree: the operator-mode live transport, the five committed content families with evidence minted only by an accepted evaluation, the per-event telemetry allowlist, the operator-run `purge-retention` command with its three unscheduled windows, and the backup route scoped to copies inside 14 days. The page leads with a labelled four-fact summary and direct links to the account, journey, source-selection and export controls; every mounted confirmation, refusal and receipt is unchanged. `docs/privacy/data-inventory.md` is reconciled with its own correct rows and cites the tree. The **retention label is deliberately unchanged** (owner-gated; `.orca/owner-questions.md` Q-LR-007) and is the one remaining stale claim. Integration `npm run test -- --run src/features/settings` → 37 passed.


### LR-18 — Give the public landing a visual hierarchy

- [ ] **E · 1.5–2 h · M · LR-04, LR-13, owner visual/content reference per ADR-016.** Build the split hero with reviewed copy and public-safe preview if approved. Show one readable preview view per mobile screen. Keep sign-in and register visible early and retain the required value, evidence, privacy and limitations copy in concise form.
- [ ] **Accept** when a visitor can understand the product and reach both entry options before scrolling at 375 px, and the page makes only supported claims. The public route makes no session/journey reads or third-party requests.
- [ ] **Verify** `npm run test -- --run src/features/landing`, `npm run test:e2e -- tests/e2e/landing.spec.ts`, then inspect the built bundle and rendered mobile and desktop states.

Likely files — `src/features/landing/LandingPage.tsx`, `LandingPage.module.css`, `LandingPage.test.tsx`, `tests/e2e/landing.spec.ts`.

### R4 — Route review

- [x] Review the route matrix, including secondary disclosures, copy decisions and the public landing reference. Record each missing screen or unresolved claim as open. Verify shared navigation, keyboard focus, reduced motion, 375 px layout and screen-specific tests before final integration.

**Evidence (recorded 2026-12-07, internal review, not an owner signoff).** The signed-in route
matrix is merged and each route carries its integration receipt in this ledger: Journey (`3b41784`,
repairs `9c64d24`/`18a6a95`), Notebook (`5d35945`/`a0ca866` + `2ab75df`), Path (`66b8a36`), Goal
(`b221a6b`), Plan (`685fe41`), Progress (`9db762a`), Assessment (`c0f2919` region), Export
(`3439388`), Sign-in (`fb35f2e`/`19f8e47`), Data and privacy (`c0f2919`), and the shared shell
(`5e95908` + `483be1c`). Shared navigation, keyboard focus, reduced motion, 44 px targets, 200 %
zoom and the 375 px layout are covered by `shell` (17), `i5-mobile` (11) and `i5-journey` (9/9 at
`bb73e58`). Open items recorded, not hidden: **LR-18's public landing slice is parked** until
ADR-016's visual/content reference exists, so no public landing review is claimed; **Q-LR-007's
retention label** remains the one stale privacy claim; the CP14/CP15 packs are open owner reviews;
and the 1440 px pass is a measurement rather than a capture. No beta readiness is claimed.

## Integration

### LR-19 — Record the redesigned browser journey

- [x] **E · 1.5–2 h · M · LR-06, LR-08–LR-11, LR-14, LR-15.** Exercise the synthetic story from returning to Journey through the named lesson, existing answer/feedback flow and progress. Cover missing/stale recommendation and reopen recovery. Reuse the I5 fixture and the existing browser runner.
- [x] **Accept** when repeatable checks cover exact activity selection, recorded session restore, approval preservation, citation focus return and the narrow path. The evidence lists scenario, viewport, commit, test totals and unverified cases.
- [x] **Verify** the focused I5/mobile/Notebook specs, axe, keyboard and reduced motion. Capture before/after comparisons at 1280×800 and 375×812 and review 390/1440 px. Note the layer behind each assertion.

Likely files — `tests/e2e/i5-journey.spec.ts`, `tests/e2e/i5-mobile.spec.ts` or a dedicated revamp spec, `docs/evidence/learning-revamp/browser.md` and linked captures.

**Evidence.** Lane D `64a3e03`, merged `3a80ce6`. `frontend/tests/e2e/learning-revamp.spec.ts` adds the seven journey behaviours (recommended activity and planned time before scrolling, keyboard launch, approval preservation with a write log, exact citation passage and focus return, narrow Journey→Notebook→Progress with zero axe violations, missing recommendation, changed recommendation) plus one capture leg over the shared I5 fixture at 375×812 and 1280×800; six captures and `manifest.json` are committed under `docs/evidence/learning-revamp/screens/`, and `browser.md` maps each layer (browser UI, stub server, one GET) and lists the unverified cases. Integration `npm run test:e2e -- tests/e2e/learning-revamp.spec.ts` → 8 passed; regression control `i5-journey` + `i5-mobile` → 20 passed; `npm run test -- --run` → 862 passed; typecheck, lint, build and `gen:api` (no diff) clean. 390/1440 px widths were measured by the spec, not captured; no CP14/CP15 signoff is claimed.

### LR-20 — Verify the integrated milestone

- [x] **A · 1–1.5 h · S · LR-16–LR-19.** Run the milestone gates on the integration head. Reconcile decisions, open defects and task evidence with the backlog. Review the branch for unrelated dependency, contract or policy changes.
- [x] **Accept** when the integration evidence maps each checked criterion to a receipt and identifies remaining limitations. Archive or amend milestone status through the repository’s normal review, keeping I5 release decisions in their existing records.
- [x] **Verify** `npm run typecheck`, `npm run lint`, `npm run test -- --run`, `npm run build` and `npm run test:e2e`, then review CI client drift and the bundle scan.

Likely files — `docs/evidence/learning-revamp/verification.md`, `docs/backlog-status.md`.

**Evidence.** Recorded 2026-12-07 on integrated head `51494f0` ("Record the inference offline
closeout"), clean tree before and after. `docs/evidence/learning-revamp/verification.md` maps each
plan §5 criterion (Resume, Learn, See progress and decide, Visual review, Build and verify) to its
receipt, the head and the open limitations, and copies every gate result verbatim. Backend: 4155
passed, 1 skipped (Windows symlink exclusion), 4 `live` deselected, 13 warnings in 204.22s; ruff
check/format clean (424 files); mypy 200 files; pyright `0 errors`; `check-migrations` 7 clean,
`export-schemas`/`export-openapi`/`check-fixtures` clean; a fresh `0007` database answered `verify`
3/3 clean. Frontend: typecheck and lint exit 0, **890 Vitest / 55 files**, build 1,183.25 kB
(333.04 kB gzip) exit 0, `gen:api` no diff, and the serial `CI=1 npm run test:e2e` **121 passed
(2.8m)**; the workflow's bundle scan found no credential shape or configuration term in three dist
files. Branch review: no dependency or policy commit between the LR-03 baseline `fbe7e09` and this
head, and the only contract commits are the approved additive inference artefacts, whose drift gates
are clean. Open items recorded, not hidden: **LR-18's landing slice is parked on ADR-016**, Q-LR-007's
retention label stays open (and `.orca/owner-questions.md` is not in this checkout), CP14/CP15 remain
owner reviews, no beta readiness, the browser evidence is fixture-backed, there is no live analysis
comparison, the agent Deploy 401 stands, the captures pin `8bdd57e` and the 1440 px pass is a
measurement, and no GitHub Actions run exists for this head.

### R5 — Owner closeout

- [ ] Review the integrated before/after captures, task walkthrough, test results and unresolved findings. Accept the milestone after the named activity opens reliably, the complete route pass has evidence and the owner has reviewed the changes.

## Inference workstream ledger

The cards, acceptance and file ownership are in [`todo-infer.md`](todo-infer.md). This ledger
records what this run merged; a checked `todo-infer.md` card without a row here is not integrated.

| Card | Lane | Worker commit | Merge commit | Status |
| --- | --- | --- | --- | --- |
| INF-A01 | F `blobfish` | `076e99f` | `6e975dd` | merged; 54 focused tests, migrations/ruff/mypy clean |
| INF-A02 | F `blobfish` | `b81a6c7` | `ccfd59d` | merged; 64 focused + 10 admission tests; one BEGIN IMMEDIATE commits key, reserved run and queued work item; intent digest excludes key/clock/provider, and the alias join deliberately ignores catalog/prompt/model/policy so A06 must narrow it |
| INF-B01 | G `prawn` | `3033a08` | `45bc07b` | merged; 11 tests, full suite 760 |
| INF-B02 | G `prawn` | `fbbec36` | `89e474b` | merged; 22 analysis tests; start/latest/retry/poll with injected wait, stale-run rejection and one result read |
| INF-C01 | D `comber` | `d4b8c20` | `6ee0986` | merged; 8 invariant tests, fixtures clean |
| INF-C02 | D `comber` | `6bf38c3` | `f821a77` | merged; 22 report+telemetry tests; closed 14-key row, injected ns clock, p95 withheld below 20 samples |
| INF-D01 | E `sandworm` | `19e4cdc` | `3432bbc` | merged; 111 focused tests, ruff/mypy clean |
| INF-D02 | E `sandworm` | `0a21af7` | `7a1e697` | merged; 169 focused tests, whole backend 3806 passed; scope enforced at finding composition |
| INF-D03 | A `oystercatcher` | `1e78464` | `1089774` | merged; 58 focused tests; digest over pins, closed eligibility reasons, idempotency key excluded |
| INF-E01 | C `skate` | `98498ab` | `3729899` | merged; 57 focused tests, fixtures clean; five scripted stage cases |
| INF-E02 | A `oystercatcher` | `13984db` | `857e987` | merged; 105 focused tests; 11 closed scope samples over the lesson case and its two pinned passages |
| INF-C03 | E `sandworm` | `c2cf26a` | `50df146` | merged; 53 adapter+telemetry tests; stream observation with TTFT None when no content delta, usage None when unreported, assembled text through the same strict validation |
| INF-C04 | E `sandworm` | `58ddd05` | `8bdd57e` | merged; 20 benchmark+report tests; `analysis` 6/6 and `learning` 5/5 scripted rows, live refused with zero calls |
| INF-E04 | A `oystercatcher` | `a6c8b83` | `46a427f` | merged; 55 lesson/pack tests; both arrangements identical outcome signatures, peak 1 vs 2, a blocked pack records only `pack_decision` |
| INF-D05 | B `terrapin` | `ff1ae6c` | `24dc8f8` | merged; 140 split/reuse/gap tests, 49 scope/journey/budget tests, ruff/format clean, mypy 192 files, pyright 0; recovery selects a compatible committed child, reuses its identifier and never runs its executable; gaps join only committed or reused children |
| INF-A03 | F `blobfish` | — | — | dispatched: queued job over HTTP |
| INF-A08 | E `sandworm` | `de1857a` | `843a2e7` | merged; 62 reservations/live-budget/budget tests + 29 migration/work-item tests; migration head 0007 unchanged; ruff/format/mypy 193 files clean, pyright 0. Limitation: `call_kind` is validated but not stored, and a second settle answers unknown instead of repeating the first answer |
| INF-C05 | C `skate` | `2f13e91` | `d654631` | merged; 66 focused + 40 telemetry/gateway tests; scripted low command 6 unmeasured rows, live low refused redacted with zero calls; ruff/format/mypy clean, pyright 0. Limitation: `live.py` has no extra request-body seam, so live low stays refused and unmeasured |
| INF-D06 | D `comber` | `a121080` | `9c58c30` | merged; 89 compact/extraction tests; fixture-only compact advert proposal expands to the identical strict `JobAnalystProposal` and passes `job_task` span extraction; 1310 vs 1676 bytes (366 saved, `scripted_bytes`); section windows tile 158/158 code points; measured arm refused by design. Limitations: explicit-with-text reuses `unknown_passage`, fixture case id is not a registry id |
| INF-C06 | C `skate` | `a683637` | `ff97b24` | merged; 38 scoring tests + 24 telemetry/lesson tests; ten closed ineligibility reasons, 20-sample/20-paired floors, per-counter quality gates, cost cap and compact eligibility; the scripted analysis command is unchanged (6 rows, exit 0); ruff/format/mypy 194 files, pyright 0. Limitations: two-arm scoring is library-only and the six-case registry cannot reach the 20 paired-case floor; `variant_cold` was added for mixed temperatures |
| INF-E05 | A `oystercatcher` | `f514fa9` | `bb65792` | merged; 88 curriculum/plan/export tests + 20 lesson/learning-case tests; whole and grouped arms produce the identical plan and document hash, peak 1 vs 2; capacity, cap, prerequisite closure, source allowlist and the declared-uncovered objective all observed; ruff/format/mypy 195 files clean, pyright 0, fixtures clean. Limitations: deterministic grouping not concurrency; the document stays a proposed draft; two setup defects raise `ValueError` rather than a closed refusal |
| INF-A03 | B `terrapin` | `d290596` | `e8ecfa3` | merged; 11 operation tests + 17 related API tests; three additive routes with 202/Location, no-store, scoped 404 and a closed summary; integration repair `a444790` published `openapi.json` and `generated.d.ts` by their commands and listed the moved boundary in the registration inventory (642 API tests pass). Findings: latest-by-kind is the documented 404 (B05 aligns the client), `retryable` is provisional until A05, child stage rows arrive with A04 |
| INF-E06 | E `sandworm` | `53170f5` | `c69abc1` | merged; 50 inference tests; one scripted learning command composes 8 observations over 6 kinds from the 5 frozen cases, 2 supported citations and 3 explicit limits, every observation scripted/unmeasured, and the recommended live experiment is held by `no_live_approval`; learning 5 rows and analysis 6 rows exit 0; ruff/format/mypy 197 files, pyright 0; receipt at `docs/evidence/inference/learning-comparison.md` |
| INF-A04 | B `terrapin` | `3c1ad54` | `eae4a4b` | merged; 80 worker/work-item tests + 654 API tests; one default-off bounded worker claims with `BEGIN IMMEDIATE` and a generation/token fence, publishes loading_inputs → requesting_model → validating → committing → ready, re-renders `analysis_committed` with no provider call, and refuses a stale claimant; ruff/format/mypy 198 files, pyright 0. Findings: review parents stay queued (A06), no mid-call lease renewal (A05), and repair **A04R** publishes the two worker settings and makes a queued result readable through the requirements route |
| INF-A04R | B `terrapin` | `e59b145`, `b0363c4` | `a7acf66` | merged repair; the two worker settings are in `SETTING_NAMES` and `.env.example`, and job/candidate result reads accept the canonical plus admitted operation names (typed document still decides); end-to-end queued-job requirements 200, review 422, foreign 404; 160 focused + 1392 API/contract tests; ruff/format/mypy 198 files, pyright 0 |
| INF-B03 | C `skate` | `4498223` | `1b8c0c8` | merged; 58 goal/analysis tests + 873 vitest; Goal starts, follows and reattaches the durable advert operation only when the summary pins the exact saved advert, and falls back to the existing synchronous path on a build without the additive routes; typecheck/lint/build/gen:api clean. Limitations: the new `AnalysisProgress.tsx` differs by case only from `analysisProgress.ts` (imports spell `.jsx` on Windows), and the B02 latest-empty contract vs the 404 is left to B05 |
| INF-C05R | A `oystercatcher` | `71b60ab` | `0cf41ea` | merged repair; the closed `body_members` seam now carries `reasoning_effort: low` on both buffered `generate` and the diagnostic stream, refuses any other member before a request, and leaves the default body unchanged; 71 focused + 627 adapter/telemetry tests; ruff/format/mypy 198 files, pyright 0. Deviation: `live.py` keeps one copy of the member/vocabulary constants (a production import of the diagnostics module is refused by an invariant test) with an equality test |
| INF-A05 | B `terrapin` | `ae18b62` | `8c11adc` | merged; 90 worker/operation tests + 694 persistence/API tests; a dispatch takes the hold then the marker in a fenced transaction, settles once (ceiling when the request crossed), recovers an expired marked row as `interrupted` with unknown settlement, and adds an idempotent retry that aliases, adopts a compatible committed result and refuses deleted/stale pins; ruff/format/mypy 198 files, pyright 0. Findings: `create_app` did not compose the budget port (repair A05R), adopted retries have no key row, and review retries stay refused until A06 |
| INF-A05R | A `oystercatcher` | `a911531` | `63a9920` | merged repair; an enabled application composes the worker with a `DispatchBudget` over `SqliteSpendReservations` on its own engine (138,504 µUSD hold, 11,542 µUSD unknown charge), constructs nothing when disabled, and a recorded tick proves reserve → settle; 69 focused + 673 API tests; ruff/format/mypy 198 files, pyright 0. **Open defect:** settled spend is not written to `spend_ledger`, so sequential dispatches can exceed the cap — repair A05R2 queued behind A06 |
| INF-B04 | C `skate` | `4dafb5f` | `fb23652` | merged; 35 review/client tests + 146 feature tests + 884 vitest; Review starts one durable operation, renders the server's job/candidate/gaps steps through the shared component, reads each committed child result from the existing detail routes, adopts `latest(review)` only for the pinned selection, keeps the unchanged serial chain behind one 404/405 probe, and shows a failed child with retry while the gap stays skipped; typecheck/lint/build/gen:api clean. Limitation: the real executor is A06, so browser evidence waits for the wave gate |
| INF-A06 | B `terrapin` | `04e9aa3` | `ee45cf5` | merged; 85 review/operation/analysis tests + 94 work-item/split/reuse tests; a claimed review appends job/candidate/gaps child rows, runs `run_split` under the hold-and-marker seam, persists each step, adopts committed children on restart, re-renders a committed gap with no call, and admits a review retry that adopts committed children; migrations/export-openapi/ruff/format/mypy/pyright clean. Findings: `app.py` did not compose the two-way flag (repair A06R) and the pre-A06 review-queued test is now stale (A06R replaces it) |
| INF-LIVE-01 | E `sandworm` | `8873d97`, `f3a74cb` | `9314d6c` | merged owner-approved live experiment; 18 cells, 33,889 µUSD of the 2,000,000 cap, stop `completed`; low reasoning validated 9/9 cells while default validated 4/9 and 7/9 default cells returned empty 2xx bodies; v2 low 3/3, v6 low 3/3, v5 weak; only 1/18 cells produced an exactly verified span. Indicative only: 3 samples per arm, no promotion, app stays v2/default; receipt at `docs/evidence/inference/live-prompt-experiment.md` |
| INF-A06R | B `terrapin` | `065e28a` | `21417f8` | merged repair; `_build_analysis_worker` now composes `ReviewOptions(two_way_enabled=settings.analysis_review_two_way_enabled)` beside the dispatch budget; the pre-executor review-queued test is replaced by one that claims and completes a review (3 scripted calls), with default-serial and flag-on composition tests; 36 review/worker + 687 API tests; ruff/mypy 198 files, pyright 0 |
| INF-A05R3 | E `sandworm` | `0273f53` | `e059a5b` | merged repair; `price_micro_usd`, the three published rates and `CallCeiling` moved to `engine/runtime/llm_pricing.py` (pure arithmetic), `live_budget` re-exports them and `app.py` imports the pure module; the offline-import invariant is green again and the prices are pinned to the same integers; 62 + 738 budget/security/API tests; ruff/format/mypy 200 files, pyright 0 |
| INF-C07 | D `comber` | `02ad08f` | `e7f4ad6` | merged; `docs/evidence/inference/analysis-comparison.md` records the reproduction commands, six case ids, the scripted counts (6 completed, 0 failed, 0 spent, p95 withheld) and the live disposition `unmeasured` / `no_live_approval_for_analysis_comparison` under serial Review, v3 prompts, default reasoning and buffered transport; 38 focused tests and the scripted command exit 0. Limitation: the live follow-up is refused before a gateway, and the 20-sample floor needs more cases or repetition |
| INF-A07 | C `skate` | `fc704d6` | `01df60d` | merged; contract tests pin the four additive operation ids/methods, the start/summary/step schemas, the failure envelope, CSRF + Idempotency-Key, no-store + Location, a frozen legacy `/analyses` digest equal at the `7ea38f5` baseline, and compare `evaluations/inference/operation-contract.md` examples with the committed schemas; 42 focused tests; `export-openapi --check` clean (no artifact change) |
| INF-B05 | B `terrapin` | `386d1ef` | `d456e26` | merged; the client's summary/step/envelope types are now extractions of `generated.d.ts` with a compiler-checked closed vocabulary, and `latest(kind)` maps the scoped 404 to absent (a 200-with-null is unreadable) so both screens stay idle and start nothing; 152 analysis/goal/review + 890 vitest; typecheck/lint/build/gen:api clean |
| INF-B06 | B `terrapin` | `bd2afdd` | `fdea649` | merged; `infer-progress.spec.ts` 12/12 and `learning-revamp` 8/8 regression; paused provider, progress before result, refresh/reattach with no second dispatch, double activation one start, one reread after a recoverable fault, foreign-run refusal, failed-candidate retry with the gap still skipped, axe/focus/reduced-motion at 375 and 1280; typecheck/lint/build and 890 vitest clean. Layer: every document is route-fixture backed; no live provider, latency, backend or authorization claim. The full serial gate is deferred because a listener this run did not start holds 127.0.0.1:8000 |
| LR-BR-04 | B `terrapin` | `445d051` | `7bd9659` | merged browser repair; legacy fixtures answer `/analysis-operations` with the documented scoped 404 (i5-journey, i5Mobile, i1), each gate tolerates only that exact prefix+404, and i2-i4 runs the worker and asserts the durable three-step review; i5 25, i1+i2-i4 20, infer-progress 12, learning-revamp 8, and the full serial gate **121 passed** (2.8m) |
| INF-A05R2 | A `oystercatcher` | `f4859bc` | `d6cb159` | merged repair; every settlement that closes a hold for a call that crossed the provider boundary appends one `spend_ledger` row from the run's stored usage (reported / estimated / unknown, never zero); hold arithmetic and rates unchanged; two sequential dispatches with cap 1000 and 600 ceilings prove the second is `BUDGET_EXCEEDED` with no call; 92 focused + 835 API/persistence tests; ruff/format/mypy 200 files, pyright 0. Limitations: `scope_is_serial` records no row, cached tokens stay NULL, `_reported_micro_usd` duplicates a two-line conversion |
| INF-LIVE-01 | E `sandworm` | — | — | dispatched: owner-approved live prompt/reasoning experiment, $2 cap, Q-LR-009 |
| INF-B03 | G `prawn` | — | — | dispatched: goal advert progress from the durable contract, with the synchronous fallback |

### Repair cards

A repair card fixes the direct assertions or test helpers an intentional change left stale. It is
not a new feature and it never weakens a check.

| Card | Lane | Worker commit | Merge commit | Status |
| --- | --- | --- | --- | --- |
| LR-09R | B `terrapin` | `37f675a` | `9c64d24` | merged; shell 17/17, i2-i4-journey 10/10, i5-journey+i5-golden 14/14. One narrow named gate predicate (`isPlanlessProgressResourceLog`) for the documented absence; one `STUB_NOT_FOUND` constant |
| LR-09S | B `terrapin` | `0c1c3c8` | `(see log)` | merged; i1-journey 10/10, shell 17/17 |
| LR-BR-02 | B `terrapin` | `483be1c` | `(see log)` | merged; shell 17/17, i5-mobile 11/11, i2-i4-journey 10/10, i5-golden 5/5. Six assertions: two reachability walks, the metadata stop, main-scoped h2 count, drawer walk, data-route `firstControl`, and the 200% zoom heading scoped to `main` |
| LR-BR-03 | B `terrapin` | `bb73e58` | `(see log)` | merged; one locator made `exact`; i5-journey 9/9 and the serial suite 101/101 |
| LR-10R | B `terrapin` | `35dfa49` | `2ab75df` | merged; `notebook-layout` 10/10, `i2-i4-journey` 10/10 |
| LR-BR-01 | B `terrapin` | `c7c8725` | `18a6a95` | merged; integration `i5-journey` 9/9 and `i5-golden` 5/5 (14 passed) |

Two integration repairs were made by the orchestrator, not a card:

- `4296c04` clears the four pyright errors INF-A01 left (`analysis_work_items.py` narrowed through
  `object`-typed validators; the test's optional member access hoisted into an asserted local). The
  backend pyright gate is now `0 errors`; measured before the fix at `685fe41`.
- `7c48cbf` removes `UnpublishedStatePanel.tsx`, which LR-11's reorder left unreferenced.

Checkpoints `CP-INFER-0`…`CP-INFER-3` are internal verifiable gates, not owner signoffs. The
`CP-INFER-3` live disposition may be `unmeasured`; no live provider call is authorised by default.
