# Roleward learning experience revamp plan

Proposed for owner review. This plan covers the next frontend milestone on five worker lanes. [Task checklist](todo.md) · [Approved direction](../docs/ideas/roleward-learning-revamp.md) · [CP14 visual baseline](../docs/evidence/i5/cp14/story-screens/index.md)

## 0. Inference workstream (owner addition, 2026-12-07)

The owner added the inference and prompt-optimisation workstream to this milestone on the same branch,
`milestone-learning-revamp`, with two additional lanes. Its authoritative plan and card ledger are
[`plan-infer.md`](plan-infer.md) and [`todo-infer.md`](todo-infer.md); the confirmed idea is
[`analysis-progress-and-inference-latency.md`](../docs/ideas/analysis-progress-and-inference-latency.md).
The revamp sections below remain in force, and the inference plan's frozen contracts, file ownership
and CP-INFER checkpoints govern that workstream. The owner's instruction is the approval the
inference plan asks for before dispatch.

- Inference lanes **A–E** are logical ownership areas, not new physical worktrees. Existing revamp
  lanes A–E keep their letters and take inference cards only when they are free and the files do not
  overlap; the two owner-added lanes **F (`blobfish`)** and **G (`prawn`)** start the foundational
  cards `INF-A01` and `INF-B01`.
- The new lanes run `--model deploy/deepseek-ai/deepseek-v4.1-flash-1017 --effort max` (1M context,
  65.5K max-out, verified on this host). Existing lanes stay on `opencode-go/deepseek-v4.1-flash`
  until the owner directs otherwise.
- The same integration branch, merge discipline, offline-only evidence and no-live-provider rules
  apply. Live measurement stays opt-in and bounded (CP-INFER-3 disposition may be `unmeasured`).

## 1. Learner outcome

An experienced engineer preparing for a role in a new stack can return to Roleward, identify the recommended activity and its planned effort before scrolling, then open that activity in one action. The initial Notebook view shows the objective and a way to get to work. The rest of the milestone extends the same hierarchy and visual treatment across the journey from public entry to progress, export and data controls. The first prototype uses the supported synthetic backend-role journey and current learning interactions.

The primary design check is a short task walkthrough. Start each reviewer on Journey at 375 px and desktop width. Give them the goal of resuming preparation and ask them to identify the activity and time, open it and find the next useful action in Notebook. Record the scenario, viewport, clicks, first wrong turn and what the reviewer expected. Treat these observations as prototype feedback. The PRD’s beta engagement metrics have their own measurement plan. [PRD §§2, 3 and 8](../docs/job-readiness-platform-mvp-prd.md)

## 2. Product and visual decisions

| Area | Direction |
| --- | --- |
| Shared visual system | Extend `frontend/src/app/App.module.css` with semantic surface, text, border, focus, action, spacing and typography tokens. Start from the skills’ warm neutral surfaces, dark ink and brick-red accent. Use a serif for display headings and a readable sans for controls and prose. Use hierarchy, readable line lengths and whitespace where the current pages depend on boxes or repeated introductions. Keep dev diagnostics accessible in an appropriate secondary place. |
| Journey and Notebook | Show the activity title, planned time and one sentence of recommendation context. Separate continuing an approved plan from first-start approval. Keep the existing chat-first Notebook, with the objective, existing answer action and tutor visible early. Preserve a readable transcript, hints, the rubric and distinct Sources and Notes. |
| Path and progress | Path explains the order of work and what changes when availability changes. Progress answers what the learner did and what their evidence supports. Use readable skill names from authorised reads and separately label step and skill state. Mark planned time as an estimate wherever it represents completed work. |
| Goal and Plan | Put review before editing. Make employer, template and learner-added targets legible alongside their evidence states. Show weekly effort and uncovered objectives before approval. Preserve all eight curriculum sections, book companion, standalone anonymised prompt and versioned export. |
| Entry and utilities | Lead with a public value proposition and the approved entry actions. Use a small HTML preview only with reviewed, public-safe content. Onboarding shows the current step and task. Export puts the download and relevant warnings first. Privacy surfaces high-impact facts and controls up front. |
| Responsive and accessible | Use the same reading order across widths. Use a compact list for linear steps and labelled disclosures for secondary detail. Test rendered contrast, visible focus, reduced motion, keyboard completion and return focus. Keep long Markdown, code and source excerpts usable. |

Preserve the React, Router, Query and sanitised Markdown pipeline, the approved-plan and assessment boundaries, exact citation provenance, and server-scoped reads. First-start acknowledgement and plan/path changes keep their existing consent requirements. Treat displayed gaps in source coverage, retention or product capability as decision-relevant copy. [Technical Design §7](../docs/roleward-technical-design.md) · [Frontend implementation skill](../.agents/skills/frontend-development/SKILL.md) · [Frontend UX skill](../.agents/skills/frontend-ux/SKILL.md)

## 3. Activity selection and recovery

Worker B investigates this first in `LR-02`, using the existing progress recommendation, approved-plan activity read and Notebook bootstrap. Work from the typed `next_action` and its plan version. Treat the path's next step and the scheduled plan recommendation as separate server reads. Use a path step’s activity reference only when the same authorised plan read resolves it.

| State | Learner experience |
| --- | --- |
| Approved plan and openable recommendation | **Continue learning** names the activity. Notebook opens the same activity from the same approved plan and uses the existing lesson/session flow. It restores the conversation and draft the server retained for that session. |
| Reading without a Notebook lesson, blocked or absent recommendation | Show why the named item cannot open in Notebook and offer the existing Path or Plan route where relevant. The learner can use the existing activity chooser when appropriate. |
| Recommendation changed, read failed or session expired | Explain the current state, offer refresh or sign-in where available and let the learner continue from a new recommendation explicitly. A launch for a specific activity cannot silently fall through to another. |
| Fresh journey without an approved plan | Use the existing first-start flow where supported. State the approval effect before activation and send uncovered objectives through the existing review. Project and new-stack goals keep their currently supported goal/gap/path flow with the missing-plan reason. |

The implementation review records how the intended activity reaches Notebook and how Back and reload behave. Carry a validated navigation intent or derive it from the same authorised read. Route state is input, and it conveys neither ownership nor approval. An explicit launch validates activity and plan identity before the pack/lesson/session chain. The ordinary Notebook entry remains available with its documented default and activity chooser. If the current reads cannot support a truthful direct launch, report the missing behavior and document the Path fallback before expanding the backend scope. [Notebook bootstrap](../frontend/src/features/notebook/useNotebookBootstrap.ts) · [Journey first start](../frontend/src/features/journey/StartLearning.tsx) · [CP14 plan limits](../docs/evidence/i5/cp14/golden.md)

## 4. Five worker lanes

Each worker uses an isolated branch or worktree for implementation. The integration lead assigns the same baseline, merges by dependency order and runs the combined browser checkpoints. Workers can verify independent component slices concurrently. Coordinate browser runs on the same host because the checked-in Playwright config binds a fixed local port.

| Worker | Primary ownership | Shared files and handoffs |
| --- | --- | --- |
| A | Visual system, shell and Journey | Owns shared CSS tokens, shell navigation and the Journey launch producer. Reviews shared route edits, if required. Runs the integrated release checks. |
| B | Notebook and assessment | Owns exact launch validation, Notebook layout and the existing assessment handoff. Publishes the launch shape and failure behavior for A before implementation. |
| C | Path, Progress and Export | Owns those route features. Shares Path and Progress status vocabulary with A and D. |
| D | Goal, Plan and privacy | Owns skill and plan review and the Data and privacy screen. Uses the recorded privacy claims check from `LR-03`. |
| E | Public entry, onboarding and browser evidence | Owns public landing, sign-in, onboarding, milestone browser tests and shared fixture coordination. Can update an existing cross-route spec in coordination with the feature owner when an intentional label or layout change affects it. |

Feature workers own their colocated tests. A owns `App.module.css`, `Layout`, `PrimaryNavigation` and any shared route wiring. E coordinates changes to `frontend/tests/e2e/fixtures/i5-journey.ts` and `i5-journey.spec.ts`. Keep shared edits in the owner’s reviewed change or agree a short serialized handoff. Merge each slice with its relevant checks so the baseline stays usable.

### Sequence and checkpoints

| Stage | A | B | C | D | E | Exit |
| --- | --- | --- | --- | --- | --- | --- |
| Design and feasibility | LR-01 | LR-02 | Review CP14 mobile Path states for LR-06 | Review Goal/Plan decisions for LR-07 and LR-12 | LR-03 | **R1** Visual direction reviewed, launch feasibility recorded, baseline checked. |
| First parallel implementation | LR-04 | LR-05 | LR-06 | LR-07 | LR-08 | **R2** Token and launch primitives integrated, independent route checks green. |
| Learning flow | LR-09 | LR-10 | LR-11 | LR-12 | LR-13 | **R3** Review the Journey → Notebook flow at 375 and 1440 px first. Check desktop/mobile before expanding shared navigation. |
| Complete the route pass | LR-14 | LR-15 | LR-16 | LR-17 | LR-18 | **R4** Secondary routes, disclosures and safety copy reviewed. |
| Integration | LR-20 after LR-19 | Fix assigned findings | Fix assigned findings | Fix assigned findings | LR-19 | **R5** Integrated regression, evidence and owner review. |

The first prototype follows `LR-02 → LR-05 → LR-09 → R3`. `LR-04` and `LR-10` also feed R3. Path, Goal and onboarding can start from the agreed visual direction with existing tokens, then adopt the semantic tokens after LR-04. LR-18 depends on the owner’s visual/content reference under ADR-016. If it is pending, E can continue the browser and onboarding work, and the landing slice remains open for review. [ADR-016](../docs/decisions/ADR-016-public-landing-page.md)

Planning allocation is **about 24–35 worker-hours**, excluding owner review and any corrective work from the first browser check. The checklist gives per-task ranges. Use the five lanes to reduce elapsed time once shared decisions are settled. Re-estimate after R1 and R3.

## 5. Acceptance and evidence

- **Resume.** At 375 px and 1440 px, the default Journey screen shows the activity and time before scrolling. Keyboard activation opens the matching approved-plan activity. Reload, stale and missing recommendations, and reading without a rubric have explicit outcomes. A named activity handoff sends no unexpected plan writes. First start still asks for approval as required.
- **Learn.** At 375, 390 and 1440 px, Notebook keeps the objective, tutor and answer action easy to reach. The composer and mobile keyboard leave the focused control readable. Cancelled or failed streaming preserves existing recovery, and validated content and citations retain their authority. An allowed citation opens its exact span, and Escape or close restores focus and reading position.
- **See progress and decide.** Path stays readable at 375 px without horizontal panning for primary actions. Steps and evidence stay distinct. Goal removal, plan approval and path preview surface their consequences first. Export downloads the committed Markdown file. Typed deletion confirmation stays reachable, with receipt and error feedback.
- **Visual review.** Capture the same synthetic scenario at CP14’s 1280×800 and 375×812 for before/after comparison. Also review 390 and 1440 px sizing per the frontend skill. Inspect hierarchy, spacing, wrapping, action emphasis, contrast, keyboard order and reduced motion in rendered states. Record browser and viewport, branch commit, screenshot links and findings.
- **Build and verify.** Run `npm run typecheck`, `npm run lint`, `npm run test -- --run`, `npm run build` and `npm run test:e2e` from `frontend/`. Use focused suites between changes and the existing CI client-drift and bundle checks at integration. The repository Playwright harness intercepts API calls and proves browser behavior. If a persistence claim needs verification, use a supported synthetic fixture server or the relevant mounted-route check and record the result separately. [Frontend testing skill](../.agents/skills/frontend-testing/SKILL.md) · [Playwright config](../frontend/playwright.config.ts) · [Frontend CI](../.github/workflows/ci.yml)

## 6. Requirements traceability

The revamp IDs identify proposed changes to the existing journeys. The PRD stories and Delivery Backlog IDs below govern behavior and acceptance. [PRD](../docs/job-readiness-platform-mvp-prd.md) · [Delivery Backlog](../docs/job-readiness-platform-delivery-backlog.md)

| Revamp cards | Product stories | Delivery Backlog |
| --- | --- | --- |
| LR-02, LR-05, LR-09, LR-10, LR-15 | US-09, US-11–US-13, US-19, US-20 | S3-03, S4-01–S4-03, S4-06, S4-07, S5-01, S5-02 |
| LR-06, LR-11 | US-14, US-27, US-28 | S5-03, S7-04, S7-05 |
| LR-07, LR-12 | US-05, US-06, US-08–US-10, US-24, US-26 | S2-04, S2-05, S3-02, S3-03, S7-03 |
| LR-08, LR-13, LR-14, LR-18 | US-01, US-25, US-29 | S1-01–S1-03, S7-01, S7-02 |
| LR-16, LR-17 | US-16, US-17 | S1-04, S6-02, S6-03 |
| LR-01, LR-03, LR-04, LR-19, LR-20 | PRD §§6 and 10 | S1-01, S6-04 |

## 7. Risks and decisions for review

| Risk or decision | Response |
| --- | --- |
| The apparent “next” step and the timed-plan recommendation diverge. | Check both on the fixture and a deliberately mismatched state. Show what each read means and reserve the main launch for a verified activity. |
| A shorter UI hides information needed for approval, evidence review or privacy. | Keep key consequences and coverage visible at the decision. Move supporting provenance and longer explanations into accessible detail views. |
| Five branches edit shared styles or fixture data at once. | Freeze tokens and the launch boundary first. Assign one writer for shared files and land narrowly scoped changes by dependency order. |
| Public branding is undecided. | Review the warm editorial direction on the signed-in prototype. Confirm the landing reference and any rights-cleared assets with the owner for LR-18. |
| Side effects are overstated in copy or tests. | Verify privacy language against current storage, runtime mode and the CP15 decisions. Report which checks use stubs and which use mounted routes. |
| Legacy tests reflect old copy, or unrelated I5 gates remain open. | Record baseline results. Change assertions tied to intentional UX changes while preserving behavioral coverage. Use the I5 records for evidence and carry forward release limitations. |

Keep new exercise mechanics, new assessment contracts, project/new-stack planner assets, live calls, real learner data and deployment outside this milestone. The existing I5 plan remains the record for CP14, CP15 and related follow-ups. Implementation decisions that change product requirements go through the relevant PRD, Technical Design or ADR and backlog status with evidence. [I5 plan](plan.md) · [Backlog status](../docs/backlog-status.md) · [CP15 operations pack](../docs/evidence/i5/cp15/README.md)
