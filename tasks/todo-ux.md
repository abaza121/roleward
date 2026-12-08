# Guided setup and analysis tasks

See [plan-ux.md](plan-ux.md) for the interaction contract and dependency graph. Paths below are repository-relative. Run npm commands in `frontend/` and uv commands in `backend/`. A card closes only after the integration tree verifies it. The coordinator records the worker SHA, merge SHA, exact commands and observed results here.

## Wave 1 · Seven independent cards

### UX-01 · A · Build the shared animated rail

- [x] Build a shared `StepRail` and panel transition wrapper. The rail accepts labels, active ID and completed IDs. Fade the previous panel out and the next in, with forward/back direction and reduced-motion fallback.
- [x] Verify ordered semantics, one active panel and rapid changes. Run `npm run test -- --run src/components/StepRail.test.tsx` plus typecheck.
  - Verified: lane A worker `2c40fe7` on `ux-a`, merged `--no-ff` as `6b34168`; integration focused run 20 passed, `npm run typecheck` clean. Accepted deviation: the no-API path fades the incoming panel only; UX-08 adds the supported View Transition cross-fade.
- Dependencies: none. Scope M. Files: `frontend/src/components/{StepRail.tsx,StepRail.module.css,StepPanelTransition.tsx,StepPanelTransition.module.css,StepRail.test.tsx}`.

### UX-02 · B · Advance onboarding when answers commit

- [x] Wire explicit choice activation and committed text/number edits to existing step validation. Retain answers on Back and keep skills/review commit boundaries. Prevent hydration, incomplete edits, focus alone and duplicate submit events from advancing.
- [x] Verify two-digit hours, edits and early/invalid commits in `npm run test -- --run src/features/onboarding`.
  - Verified: lane B worker `a101310` on `ux-b`, merged `--no-ff` as `a3e6379`; integration onboarding run 53 passed, `npm run typecheck` clean. SkillsStep wording moves to UX-09 because that file is outside this card's allowlist.
- Dependencies: none. Scope M. Files: `frontend/src/features/onboarding/{OnboardingRail.tsx,GoalStep.tsx,AvailabilityStep.tsx,onboardingAnswerCommit.ts,OnboardingRail.test.tsx}`. Preserve temporary keyboard fallback controls until UX-09 if needed.

### UX-03 · C · Advance a saved Goal advert

- [x] Commit valid edited advert text using the current source-save endpoint. Show the existing analysis action when the pinned advert is ready. Preserve paste and multiline editing, idempotency and explicit inference start. On error retain the draft and offer recovery.
- [x] Verify duplicate blur/shortcut, source change, failed save and no dispatch before the analysis action in `npm run test -- --run src/features/goal`.
  - Verified: lane C worker `249d739` on `ux-c`, merged `--no-ff` as `fbcc56f`; integration `npm run test -- --run src/features/goal` 35 passed, `npm run typecheck` clean.
- Dependencies: none. Scope S. Files: `frontend/src/features/goal/{RoleIntake.tsx,GoalPage.test.tsx}`. Use the existing test harness and save API.

### UX-04 · D · Advance Review on input selection

- [x] Activate a saved advert to open Experience. Activate saved experience to reveal the existing start action. Reopening either input preserves selection and makes the relevant action available. Blank, invalid, or restored values never cause a start.
- [x] Verify keyboard activation, change/reset/retry cases, unchanged source IDs and zero automatic model requests in `npm run test -- --run src/features/review`.
  - Verified: lane D worker `805515b` on `ux-d`, merged `--no-ff` as `b6238e7`; integration review tests passed (141-test focused run), `npm run typecheck` clean. Existing review tests now activate both saved inputs before starting, which this card intentionally replaces.
- Dependencies: none. Scope M. Files: `frontend/src/features/review/{AnalysisReviewPage.tsx,AnalysisReviewPage.test.tsx,reviewInputSteps.ts}`.

### UX-05 · E · Compute timing profiles offline

- [x] Add typed pure calibration for vetted observations. Group by operation kind, mode/model, prompt pins and Review strategy, using wall time from admission through verified result availability. Require 20 training samples and 10 held out per group. Use training median as the expected duration. Report hold-out median absolute error and late share. Publish only groups with median absolute error within 35% of the estimate and a late share at or below 65%. Count unfinished/malformed samples separately, prevent them from seeding an estimate and report selection bias. Thresholds are experimental and live promotion requires its own review.
- [x] Verify repeatable sorting/splits, small cohorts, bad samples and rejected noisy groups through `uv run pytest tests/invariants/test_analysis_timing.py -q`. Save one aggregate-only synthetic receipt with its command and assumptions.
  - Verified: lane E worker `c1e3617` on `ux-e`, merged `--no-ff` as `ed9e111`; integration invariant run 27 passed, ruff and mypy clean; receipt at `docs/evidence/ux/timing-calibration.md`.
- Dependencies: none. Scope M. Files: `backend/roleward/api/analysis_timing.py`, `backend/tests/invariants/test_analysis_timing.py`, `docs/evidence/ux/timing-calibration.md`. Use an injected observation input and fixed fixtures, no live call.

### UX-06 · F · Render estimated time left

- [x] Implement a standalone `AnalysisCountdown` using an optional typed finish instant and an explicit active state. Render **Est. M:SS left** using derived time, hide the number during reconnect/terminal states, and show **Taking longer than expected** after expiry. Keep visual ticking out of live regions; announce state changes only.
- [x] Verify absent or malformed timestamps, late/reconnect/terminal states, cleanup and clock jumps with fake time in `npm run test -- --run src/features/analysis/AnalysisCountdown.test.tsx`.
  - Verified: lane F worker `fcb2002` on `ux-f`, merged `--no-ff` as `0e57146`; integration focused run 17 passed, `npm run typecheck` clean.
- Dependencies: none. Scope M. Files: `frontend/src/features/analysis/{AnalysisCountdown.tsx,AnalysisCountdown.module.css,AnalysisCountdown.test.tsx}`.

### UX-07 · G · Animate saved source confirmation

- [x] Add a short fade to a newly confirmed save in the shared intake UI. Keep saved state and busy/pressed feedback readable, static with reduced motion, and clear on saved-version change. Preserve current uploads, errors and focus handling.
- [x] Verify save/error precedence and that the underlying status appears immediately in `npm run test -- --run src/features/intake`. Capture default and reduced-motion examples during the integrated browser pass.
  - Verified component behaviour: lane G worker `7c52f5e` on `ux-g`, merged `--no-ff` as `e234c93`; integration intake tests passed (141-test focused run), `npm run typecheck` clean. Browser frames are captured by UX-15/UX-16.
- Dependencies: none. Scope M. Files: `frontend/src/features/intake/{IntakeFields.tsx,IntakeFields.module.css,IntakeFields.test.tsx}`.

## Checkpoint UX-A · Independent work

- [x] Review integration results after the first two or three cards and again after the remaining first-wave cards. Run focused tests on every merge, frontend typecheck/build, and the backend gate at wave close. Verify scope and keep the seven lanes moving as soon as dependencies pass.

## Wave 2 · Apply the shared components

### UX-08 · A · Harden shared motion under rapid input

- [x] Make labels and optional step edit actions fit 375 px, keep the active marker understandable without colour, cover rapid changes and rehearse the transition fallback and unsupported API case.
- [x] Run `npm run test -- --run src/components/StepRail.test.tsx` and typecheck. Verify old panels cannot receive focus.
  - Verified: lane A worker `ae1df16` on `ux-a`, merged `--no-ff` as `7d8bb31`; the View Transition cross-fade is the supported path and the incoming-only CSS fade the fallback; integration StepRail tests passed within a 134-test focused run, typecheck clean. Real 375 px geometry and axe belong to UX-15.
- Dependencies: UX-01. Scope S. Owns the UX-01 component files plus its existing tests.

### UX-09 · B · Mount the horizontal onboarding rail

- [x] Wire the shared rail and panel transitions into the five onboarding steps. Focus the destination once, keep Back and edits consistent, and replace redundant Continue controls with automatic commits. Make **Done adding skills** or **Skip skills** available using the existing profile rules, with progress/error feedback when pending.
- [x] Run `npm run test -- --run src/features/onboarding`. Verify an authenticated and a resumed entry, Back edits, failures and exactly one journey create.
  - Verified: lane B worker `2fea258` on `ux-b`, merged `--no-ff` as `f51d259`; integration onboarding run 56 passed, `npm run typecheck` clean. Obsolete Continue/Back/disclosure assertions were replaced in the same commit with the commit message explaining each. ReviewStep's skills note wording after Skip is left as a finding for UX-17.
- Dependencies: UX-01, UX-02. Scope M. Files: `frontend/src/features/onboarding/{OnboardingRail.tsx,OnboardingRail.module.css,SkillsStep.tsx,OnboardingRail.test.tsx}`.

### UX-10 · C · Mount the Goal analysis rail

- [x] Use the shared rail for Advert, Analysis and Results. Reflect existing pending, running and recovery states. Keep the rail at Analysis until the authorized result document is loaded.
- [x] Run `npm run test -- --run src/features/goal`. Verify new input, existing pinned results and legacy fallback.
  - Verified: lane C worker `773249f` on `ux-c`, merged `--no-ff` as `f611447`; integration goal run 38 passed, `npm run typecheck` clean. Worker also ran lint, full suite (944 tests) and build.
- Dependencies: UX-01, UX-03. Scope M. Files: `frontend/src/features/goal/{RoleIntake.tsx,GoalPage.module.css,GoalPage.test.tsx}`.

### UX-11 · D · Mount the Analysis Review rail

- [x] Use the shared rail for Advert, Experience, Analysis and Results. Keep scope, explicit dispatch, stage dependencies and saved-input editing. Partial, failed and needs-input runs use Analysis and their actual status.
- [x] Run `npm run test -- --run src/features/review`. Verify that partial or interrupted results do not advance to Results.
  - Verified: lane D worker `30667b0` on `ux-d`, merged `--no-ff` as `5a968bc`; integration review tests passed within a 134-test focused run, `npm run typecheck` clean.
- Dependencies: UX-01, UX-04. Scope S. Files: `frontend/src/features/review/{AnalysisReviewPage.tsx,AnalysisReviewPage.test.tsx,reviewInputSteps.ts}`.

### UX-12 · E · Load an optional server-side timing profile

- [x] Add `ROLEWARD_ANALYSIS_TIMING_PATH` as an optional validated settings path. Compose a safe typed profile in the API app. Use settings only at composition time and expose no secret, provider payload, file path, model identity or observation rows to requests. Match the actual execution fingerprint and fail closed to elapsed time when absent, stale, malformed or mismatched. Document the versioned format and how to disable it.
- [x] Verify empty/malformed/mismatched configuration and eligible fixture configuration in `uv run pytest tests/invariants/test_analysis_timing.py -q` plus ruff and mypy on affected modules.
  - Verified: lane E worker `803c596` on `ux-e`, merged `--no-ff` as `328437c`; integration invariant run 88 passed, ruff and mypy clean. Worker also ran the full backend suite (4243 passed, 1 skipped, 4 live deselected).
- Dependencies: UX-05. Scope M. Files: `backend/roleward/api/{analysis_timing.py,settings.py,app.py}`, `backend/tests/invariants/test_analysis_timing.py`, `.env.example`.

### UX-13 · E · Publish the scoped finish estimate

- [x] Add optional UTC `estimated_finish_at` to the durable operation document for eligible active runs. Use its admitted timestamp and profile. Keep the value stable across polls and reattachment with unchanged profile, keep terminal and prior/unknown executions free of an estimate, and calculate a distinct retry deadline if the new operation qualifies.
- [x] Run `uv run pytest tests/api/test_infer_operations.py -q`, `uv run python -m roleward.dev export-openapi --check` and frontend typecheck. Regenerate `backend/openapi.json` and `frontend/src/api/generated.d.ts` using repository commands. Verify omitted estimates, exact eligibility and scope; preserve legacy-contract checks.
  - Verified: lane E worker `bfa0409` on `ux-e`, merged `--no-ff` as `e14be4c`; integration run of `test_infer_operations.py` and `test_openapi.py` 51 passed, `export-openapi --check` clean, ruff and mypy clean, typecheck clean. The coordinator approved the minimal `test_openapi.py` contract update. Finding: a queued attempt has no executed model/prompt pin, so the route composes the fingerprint the deployment will record; exact Review estimates need the executed strategy persisted later.
- Dependencies: UX-12. Scope M. Files: `backend/roleward/api/routes/analysis_operations.py`, `backend/tests/api/test_infer_operations.py`, `backend/openapi.json`, `frontend/src/api/generated.d.ts`. Compose with an app-safe dependency from UX-12.

### UX-14 · F · Connect the countdown to durable progress

- [x] Render one deadline per durable attempt in shared `AnalysisProgress`. Accept only an eligible server deadline for the current run. Handle local pending, legacy, reconnecting, terminal and committed-result handoff. Animate the validated result handoff once, with reduced-motion support and immediate reading/focus.
- [x] Run `npm run test -- --run src/features/analysis` and typecheck. Assert stable wall-clock countdown across reload using the current run, terminal cleanup, no estimated percentage, and no per-second announcement.
  - Verified: lane F worker `375a39b` on `ux-f`, merged `--no-ff` as `5eddd7b`; integration analysis run 69 passed, `npm run typecheck` clean.
  - Follow-up UX-14W (lane F, coordinator-approved allowlist): pass the deadline and clock into `AnalysisProgress` from `RoleIntake.tsx` and `AnalysisReviewPage.tsx`, with page tests for eligible, legacy, foreign and terminal runs.
- Dependencies: UX-06, UX-13. Scope M. Files: `frontend/src/features/analysis/{analysisProgress.ts,AnalysisProgress.tsx,AnalysisProgress.module.css,analysisProgress.test.ts,AnalysisProgress.test.tsx}`.

## Checkpoint UX-B · Guided flows

- [x] After UX-09 through UX-11 merge, exercise both guided flows at wide and mobile widths, with keyboard focus and reduced motion. Verify with frontend typecheck/lint/build. Check additive API, scoped recovery and full backend gate when the countdown contract lands.
  - Verified in the integration tree after every merge; the full browser run is recorded under UX-15/UX-16 and the backend gate under UX-17.

## Wave 3 · Verify and close

### UX-15 · G · Exercise onboarding and motion in a real browser

- [x] Use synthetic first-run flows at 375 px and 1280 px. Verify touch, keyboard, Back, two-digit input, rail/focus, reduced motion, and no duplicate journey writes. Update test steps whose previous Continue actions are intentionally obsolete. Capture before/after frames or video in the local evidence path.
- [x] Run `npm run test:e2e -- tests/e2e/i5-mobile.spec.ts` serially and capture axe results on the changed surface.
  - Verified: lane G worker `6cd664c` + `b42015e` on `ux-g`, merged `--no-ff` as `5047ac4`; integration replay `i5-mobile` 12 passed (12.8s) and `i5-journey` 9 passed (11.8s), serially, console gates clean. Evidence at `docs/evidence/ux/onboarding-browser.md` with frames at 375 px and 1280 px.
  - Two real defects were found and closed: L-1 answers and focus lost on the View Transitions path (UX-08R, `63b091c`), L-2 `getSnapshotBeforeUpdate` without `componentDidUpdate` failing the console gate (UX-08R2, `2e37a33`).

### Repair cards opened by the full serial browser run (coordinator)

- [x] UX-08R · Lane A · `63b091c`: the View Transition path re-rendered the live panel, losing answers and destination focus (found by UX-15).
- [x] UX-08R2 · Lane A · `2e37a33`: pair `componentDidUpdate` with `getSnapshotBeforeUpdate`; the console gate failed on every commit.
- [x] UX-14W · Lane F · `b24f8b1`: pass the deadline and clock from the Goal and Review pages into `AnalysisProgress`, with page tests for eligible, legacy, foreign and terminal runs.
- [x] UX-11R · Lane D · `4ded107`, merged `2b5632a`: the eight `i1-journey` and one `i2-i4-journey` legs now activate the two saved inputs before the start action, assertions preserved. The keyboard leg then exposed a real trap, fixed by UX-04R.
- [x] UX-09R · Lane B · `87cbcf8`, merged `28ff844`: the golden axe walk uses **Done adding skills** and the committed availability answer; every audited state and impact level unchanged.
- [x] UX-04R · Lane D · `5c47a97`, merged `2b5632a`: each saved option offers a native **Use this advert** / **Use this experience** button, so a pre-selected option is keyboard-committable; review 108 tests and i1-journey 10/10.
- The full serial browser run at `b3bfc21` was 121 passed, 10 failed; all ten are these obsolete interactions, not product regressions.
- Dependencies: UX-07, UX-08, UX-09. Scope M. Files: `frontend/tests/e2e/i5-mobile.spec.ts`, affected existing onboarding browser specs identified by the coordinator, `docs/evidence/ux/onboarding-browser.md`. Keep a per-dispatch allowlist of at most five files and split further if needed.

### UX-16 · G · Exercise inference timing in a real browser

- [x] Drive Goal and Review with timestamped scripted results. Verify visible ticks, stable reattach, overdue/reconnect copy, successful result reveal, ownership refusals and no duplicate starts. Exercise reduced motion and timing-unavailable states. Preserve the legacy sentinel scenarios.
- [x] Run `npm run test:e2e -- tests/e2e/infer-progress.spec.ts` serially. Record an axe pass, console/network checks and observed outcomes.
  - Verified: lane G worker `c322b15` on `ux-g`, merged `--no-ff` as `b3bfc21`; integration replay 20 passed (17.2s), axe 0 violations on every audited state, legacy sentinels intact, evidence at `docs/evidence/ux/analysis-browser.md`.
  - The audit found and fixed a real WCAG 2.5.3 label-in-name defect on the review rail edit control (coordinator-authorised allowlist extension).
- Dependencies: UX-07, UX-10, UX-11, UX-14. Scope M. Files: `frontend/tests/e2e/infer-progress.spec.ts`, affected existing analysis browser specs identified by the coordinator, `docs/evidence/ux/analysis-browser.md`. Keep a per-dispatch allowlist of at most five files and split further if needed.

### UX-17 · Coordinator · Record decisions and close verification

- [x] Record the owner-approved advancement rule in ADR-015 and US-25, describe the optional timing contract and carry evidence and limitations into the backlog. Keep existing IDs and the original source trail.
- [x] Run frontend typecheck, lint, unit, build and browser suite; backend pytest, ruff, mypy, migration and schema/OpenAPI checks. Record actual commands and results, including fixtures, generated drift, any verified baseline faults and live calibration status.
  - Final gates at `28ff844`: backend `uv run pytest -q` 4252 passed, 1 platform skip, 4 live deselected (163.6 s); ruff and mypy clean on every touched module; `export-openapi --check`, `export-schemas --check`, `check-migrations` (7 revisions) and `check-fixtures` (3 scenarios) clean. Frontend `npm run test -- --run` 58 files / 1010 passed; `npm run typecheck`, `npm run lint`, `npm run build` clean; `npm run test:e2e -- --workers=1` **131 passed** (3.3 min), including i5-mobile 12/12, i5-journey 9/9, infer-progress 20/20 and the repaired i1-journey 10/10. Generated drift: none (`gen:api` not needed; `openapi-check` clean). Baseline faults verified: none open on the integrated tree; the earlier full run at `b3bfc21` was 121 passed / 10 failed and all ten were obsolete legacy interactions, repaired by UX-11R, UX-04R and UX-09R. Live calibration: none — zero product live calls and zero spend; the receipt is synthetic only.
- Dependencies: UX-08 through UX-16. Scope M. Files: `docs/{decisions/ADR-015-onboarding-rail-and-skill-profile.md,job-readiness-platform-mvp-prd.md,roleward-technical-design.md,backlog-status.md}`, this checklist and a separate evidence receipt if needed.

## Checkpoint UX-C · Complete

- [x] Every card has integrated verification or a specific parked finding. Both flows work with motion on and off and the synthetic countdown respects real operation state. Record that observed live calibration and rollout approval are separate, with no live effectiveness claim from scripted tests.
