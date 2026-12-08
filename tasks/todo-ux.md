# Guided setup and analysis tasks

See [plan-ux.md](plan-ux.md) for the interaction contract and dependency graph. Paths below are repository-relative. Run npm commands in `frontend/` and uv commands in `backend/`. A card closes only after the integration tree verifies it. The coordinator records the worker SHA, merge SHA, exact commands and observed results here.

## Wave 1 · Seven independent cards

### UX-01 · A · Build the shared animated rail

- [ ] Build a shared `StepRail` and panel transition wrapper. The rail accepts labels, active ID and completed IDs. Fade the previous panel out and the next in, with forward/back direction and reduced-motion fallback.
- [ ] Verify ordered semantics, one active panel and rapid changes. Run `npm run test -- --run src/components/StepRail.test.tsx` plus typecheck.
- Dependencies: none. Scope M. Files: `frontend/src/components/{StepRail.tsx,StepRail.module.css,StepPanelTransition.tsx,StepPanelTransition.module.css,StepRail.test.tsx}`.

### UX-02 · B · Advance onboarding when answers commit

- [ ] Wire explicit choice activation and committed text/number edits to existing step validation. Retain answers on Back and keep skills/review commit boundaries. Prevent hydration, incomplete edits, focus alone and duplicate submit events from advancing.
- [ ] Verify two-digit hours, edits and early/invalid commits in `npm run test -- --run src/features/onboarding`.
- Dependencies: none. Scope M. Files: `frontend/src/features/onboarding/{OnboardingRail.tsx,GoalStep.tsx,AvailabilityStep.tsx,onboardingAnswerCommit.ts,OnboardingRail.test.tsx}`. Preserve temporary keyboard fallback controls until UX-09 if needed.

### UX-03 · C · Advance a saved Goal advert

- [ ] Commit valid edited advert text using the current source-save endpoint. Show the existing analysis action when the pinned advert is ready. Preserve paste and multiline editing, idempotency and explicit inference start. On error retain the draft and offer recovery.
- [ ] Verify duplicate blur/shortcut, source change, failed save and no dispatch before the analysis action in `npm run test -- --run src/features/goal`.
- Dependencies: none. Scope S. Files: `frontend/src/features/goal/{RoleIntake.tsx,GoalPage.test.tsx}`. Use the existing test harness and save API.

### UX-04 · D · Advance Review on input selection

- [ ] Activate a saved advert to open Experience. Activate saved experience to reveal the existing start action. Reopening either input preserves selection and makes the relevant action available. Blank, invalid, or restored values never cause a start.
- [ ] Verify keyboard activation, change/reset/retry cases, unchanged source IDs and zero automatic model requests in `npm run test -- --run src/features/review`.
- Dependencies: none. Scope M. Files: `frontend/src/features/review/{AnalysisReviewPage.tsx,AnalysisReviewPage.test.tsx,reviewInputSteps.ts}`.

### UX-05 · E · Compute timing profiles offline

- [ ] Add typed pure calibration for vetted observations. Group by operation kind, mode/model, prompt pins and Review strategy, using wall time from admission through verified result availability. Require 20 training samples and 10 held out per group. Use training median as the expected duration. Report hold-out median absolute error and late share. Publish only groups with median absolute error within 35% of the estimate and a late share at or below 65%. Count unfinished/malformed samples separately, prevent them from seeding an estimate and report selection bias. Thresholds are experimental and live promotion requires its own review.
- [ ] Verify repeatable sorting/splits, small cohorts, bad samples and rejected noisy groups through `uv run pytest tests/invariants/test_analysis_timing.py -q`. Save one aggregate-only synthetic receipt with its command and assumptions.
- Dependencies: none. Scope M. Files: `backend/roleward/api/analysis_timing.py`, `backend/tests/invariants/test_analysis_timing.py`, `docs/evidence/ux/timing-calibration.md`. Use an injected observation input and fixed fixtures, no live call.

### UX-06 · F · Render estimated time left

- [ ] Implement a standalone `AnalysisCountdown` using an optional typed finish instant and an explicit active state. Render **Est. M:SS left** using derived time, hide the number during reconnect/terminal states, and show **Taking longer than expected** after expiry. Keep visual ticking out of live regions; announce state changes only.
- [ ] Verify absent or malformed timestamps, late/reconnect/terminal states, cleanup and clock jumps with fake time in `npm run test -- --run src/features/analysis/AnalysisCountdown.test.tsx`.
- Dependencies: none. Scope M. Files: `frontend/src/features/analysis/{AnalysisCountdown.tsx,AnalysisCountdown.module.css,AnalysisCountdown.test.tsx}`.

### UX-07 · G · Animate saved source confirmation

- [ ] Add a short fade to a newly confirmed save in the shared intake UI. Keep saved state and busy/pressed feedback readable, static with reduced motion, and clear on saved-version change. Preserve current uploads, errors and focus handling.
- [ ] Verify save/error precedence and that the underlying status appears immediately in `npm run test -- --run src/features/intake`. Capture default and reduced-motion examples during the integrated browser pass.
- Dependencies: none. Scope M. Files: `frontend/src/features/intake/{IntakeFields.tsx,IntakeFields.module.css,IntakeFields.test.tsx}`.

## Checkpoint UX-A · Independent work

- [ ] Review integration results after the first two or three cards and again after the remaining first-wave cards. Run focused tests on every merge, frontend typecheck/build, and the backend gate at wave close. Verify scope and keep the seven lanes moving as soon as dependencies pass.

## Wave 2 · Apply the shared components

### UX-08 · A · Harden shared motion under rapid input

- [ ] Make labels and optional step edit actions fit 375 px, keep the active marker understandable without colour, cover rapid changes and rehearse the transition fallback and unsupported API case.
- [ ] Run `npm run test -- --run src/components/StepRail.test.tsx` and typecheck. Verify old panels cannot receive focus.
- Dependencies: UX-01. Scope S. Owns the UX-01 component files plus its existing tests.

### UX-09 · B · Mount the horizontal onboarding rail

- [ ] Wire the shared rail and panel transitions into the five onboarding steps. Focus the destination once, keep Back and edits consistent, and replace redundant Continue controls with automatic commits. Make **Done adding skills** or **Skip skills** available using the existing profile rules, with progress/error feedback when pending.
- [ ] Run `npm run test -- --run src/features/onboarding`. Verify an authenticated and a resumed entry, Back edits, failures and exactly one journey create.
- Dependencies: UX-01, UX-02. Scope M. Files: `frontend/src/features/onboarding/{OnboardingRail.tsx,OnboardingRail.module.css,SkillsStep.tsx,OnboardingRail.test.tsx}`.

### UX-10 · C · Mount the Goal analysis rail

- [ ] Use the shared rail for Advert, Analysis and Results. Reflect existing pending, running and recovery states. Keep the rail at Analysis until the authorized result document is loaded.
- [ ] Run `npm run test -- --run src/features/goal`. Verify new input, existing pinned results and legacy fallback.
- Dependencies: UX-01, UX-03. Scope M. Files: `frontend/src/features/goal/{RoleIntake.tsx,GoalPage.module.css,GoalPage.test.tsx}`.

### UX-11 · D · Mount the Analysis Review rail

- [ ] Use the shared rail for Advert, Experience, Analysis and Results. Keep scope, explicit dispatch, stage dependencies and saved-input editing. Partial, failed and needs-input runs use Analysis and their actual status.
- [ ] Run `npm run test -- --run src/features/review`. Verify that partial or interrupted results do not advance to Results.
- Dependencies: UX-01, UX-04. Scope S. Files: `frontend/src/features/review/{AnalysisReviewPage.tsx,AnalysisReviewPage.test.tsx,reviewInputSteps.ts}`.

### UX-12 · E · Load an optional server-side timing profile

- [ ] Add `ROLEWARD_ANALYSIS_TIMING_PATH` as an optional validated settings path. Compose a safe typed profile in the API app. Use settings only at composition time and expose no secret, provider payload, file path, model identity or observation rows to requests. Match the actual execution fingerprint and fail closed to elapsed time when absent, stale, malformed or mismatched. Document the versioned format and how to disable it.
- [ ] Verify empty/malformed/mismatched configuration and eligible fixture configuration in `uv run pytest tests/invariants/test_analysis_timing.py -q` plus ruff and mypy on affected modules.
- Dependencies: UX-05. Scope M. Files: `backend/roleward/api/{analysis_timing.py,settings.py,app.py}`, `backend/tests/invariants/test_analysis_timing.py`, `.env.example`.

### UX-13 · E · Publish the scoped finish estimate

- [ ] Add optional UTC `estimated_finish_at` to the durable operation document for eligible active runs. Use its admitted timestamp and profile. Keep the value stable across polls and reattachment with unchanged profile, keep terminal and prior/unknown executions free of an estimate, and calculate a distinct retry deadline if the new operation qualifies.
- [ ] Run `uv run pytest tests/api/test_infer_operations.py -q`, `uv run python -m roleward.dev export-openapi --check` and frontend typecheck. Regenerate `backend/openapi.json` and `frontend/src/api/generated.d.ts` using repository commands. Verify omitted estimates, exact eligibility and scope; preserve legacy-contract checks.
- Dependencies: UX-12. Scope M. Files: `backend/roleward/api/routes/analysis_operations.py`, `backend/tests/api/test_infer_operations.py`, `backend/openapi.json`, `frontend/src/api/generated.d.ts`. Compose with an app-safe dependency from UX-12.

### UX-14 · F · Connect the countdown to durable progress

- [ ] Render one deadline per durable attempt in shared `AnalysisProgress`. Accept only an eligible server deadline for the current run. Handle local pending, legacy, reconnecting, terminal and committed-result handoff. Animate the validated result handoff once, with reduced-motion support and immediate reading/focus.
- [ ] Run `npm run test -- --run src/features/analysis` and typecheck. Assert stable wall-clock countdown across reload using the current run, terminal cleanup, no estimated percentage, and no per-second announcement.
- Dependencies: UX-06, UX-13. Scope M. Files: `frontend/src/features/analysis/{analysisProgress.ts,AnalysisProgress.tsx,AnalysisProgress.module.css,analysisProgress.test.ts,AnalysisProgress.test.tsx}`.

## Checkpoint UX-B · Guided flows

- [ ] After UX-09 through UX-11 merge, exercise both guided flows at wide and mobile widths, with keyboard focus and reduced motion. Verify with frontend typecheck/lint/build. Check additive API, scoped recovery and full backend gate when the countdown contract lands.

## Wave 3 · Verify and close

### UX-15 · G · Exercise onboarding and motion in a real browser

- [ ] Use synthetic first-run flows at 375 px and 1280 px. Verify touch, keyboard, Back, two-digit input, rail/focus, reduced motion, and no duplicate journey writes. Update test steps whose previous Continue actions are intentionally obsolete. Capture before/after frames or video in the local evidence path.
- [ ] Run `npm run test:e2e -- tests/e2e/i5-mobile.spec.ts` serially and capture axe results on the changed surface.
- Dependencies: UX-07, UX-08, UX-09. Scope M. Files: `frontend/tests/e2e/i5-mobile.spec.ts`, affected existing onboarding browser specs identified by the coordinator, `docs/evidence/ux/onboarding-browser.md`. Keep a per-dispatch allowlist of at most five files and split further if needed.

### UX-16 · G · Exercise inference timing in a real browser

- [ ] Drive Goal and Review with timestamped scripted results. Verify visible ticks, stable reattach, overdue/reconnect copy, successful result reveal, ownership refusals and no duplicate starts. Exercise reduced motion and timing-unavailable states. Preserve the legacy sentinel scenarios.
- [ ] Run `npm run test:e2e -- tests/e2e/infer-progress.spec.ts` serially. Record an axe pass, console/network checks and observed outcomes.
- Dependencies: UX-07, UX-10, UX-11, UX-14. Scope M. Files: `frontend/tests/e2e/infer-progress.spec.ts`, affected existing analysis browser specs identified by the coordinator, `docs/evidence/ux/analysis-browser.md`. Keep a per-dispatch allowlist of at most five files and split further if needed.

### UX-17 · Coordinator · Record decisions and close verification

- [ ] Record the owner-approved advancement rule in ADR-015 and US-25, describe the optional timing contract and carry evidence and limitations into the backlog. Keep existing IDs and the original source trail.
- [ ] Run frontend typecheck, lint, unit, build and browser suite; backend pytest, ruff, mypy, migration and schema/OpenAPI checks. Record actual commands and results, including fixtures, generated drift, any verified baseline faults and live calibration status.
- Dependencies: UX-08 through UX-16. Scope M. Files: `docs/{decisions/ADR-015-onboarding-rail-and-skill-profile.md,job-readiness-platform-mvp-prd.md,roleward-technical-design.md,backlog-status.md}`, this checklist and a separate evidence receipt if needed.

## Checkpoint UX-C · Complete

- [ ] Every card has integrated verification or a specific parked finding. Both flows work with motion on and off and the synthetic countdown respects real operation state. Record that observed live calibration and rollout approval are separate, with no live effectiveness claim from scripted tests.
