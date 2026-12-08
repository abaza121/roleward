# Implementation plan for guided setup and analysis

Source: [Approved experiment](../docs/ideas/animated-step-rail-and-inference-countdown.md). Delivery anchors: S7-02 and US-25 for onboarding, S2-03 for analysis progress, S3-04 for durable status. See the [delivery backlog](../docs/job-readiness-platform-delivery-backlog.md), [ADR-015](../docs/decisions/ADR-015-onboarding-rail-and-skill-profile.md), [Technical Design](../docs/roleward-technical-design.md), and [inference rollout evidence](../docs/evidence/inference/offline-scope.md).

## Learner flow

| Surface | Rail | Advancement |
| --- | --- | --- |
| First run | Account → Goal → Skills → Availability → Review | Advance to the next unanswered prompt on a committed, valid answer. When a full step qualifies, advance the rail. Account waits for auth and the completed skills step waits for the existing profile commit. Keep the final **Create journey** action. |
| Goal advert intake | Advert → Analysis → Results | Commit valid advert text through the existing scoped intake. Reveal the analysis action once the saved version is available. After **Analyse this advert**, use the actual operation state and validated result. |
| Analysis Review | Advert → Experience → Analysis → Results | Valid saved advert selection opens Experience. Valid saved experience selection lands on the analysis action. After **Start the analyses**, use the actual operation state and validated result. |

- A deliberate option activation commits a choice. Arrow-key traversal, initial defaults, draft hydration, Back and focus alone never auto-advance. A changed, valid typed answer commits on Enter or on leaving the field. For textareas, preserve newline and support Ctrl/Command+Enter. Preserve numbers in progress such as entering `12` hours and respect IME composition. Use only the existing validators and server requests. Coalesce blur and Enter for the same answer. A pending write finishes before advancement. A refusal keeps the input, focuses its error, and offers retry where appropriate.
- A list can accept more skills even after one valid entry. Treat completion of the list as an explicit **Done adding skills** or **Skip skills** decision using the existing optionality rules. The profile commit advances on success. Expose optional answers before committing where useful and keep them accessible via Back or the review edit actions. Preserve revisited/later values and prevent a remount from submitting them.
- Account authentication, profile commit, journey creation, analysis start/retry, input versioning, ownership, legacy routes, spend limits and result validation keep their existing authority. Analysis stages use committed source versions. No analysis starts merely because an input was chosen or autosaved.

## Rail and motion

- Use a shared CSS Modules rail with an ordered list, `aria-current="step"`, programmatically labelled steps, and visible completion/current states. Use a single navigation representation, short labels at 375 px and 44 px hit areas for interactive targets. Keep the layout free of horizontal scrolling and never expose a tab stop in an exiting panel.
- Fade the old panel out and the next panel in. Aim for about 160–220 ms total with at most 8 px of directional movement. Back reverses direction. Update the destination heading, focus and accessible status on the logical transition. For a cross-fade, use a noninteractive snapshot or supported same-document view transition. The fallback can fade the incoming panel and must remain usable without animation APIs. Handle rapid changes without remounting/discarding live form data, waiting for animation events, or delaying actions. Reduced motion uses an immediate change.
- Add short, one-shot movement where it communicates a state change. Animate the rail connector/current marker, a successful saved-source confirmation and the first reveal of a validated analysis result. Keep error messages immediate with focused recovery. Leave countdown ticks, polling updates and layout resizing still. Reuse existing motion tokens where available and avoid a new motion library.

## Inference countdown

- Reuse the durable operation. Publish optional `estimated_finish_at` on its scoped status document. It describes admitted time through expected availability of a validated result. It does not alter stage, dispatch, reuse, retries, ordering or completion. A saved run and unchanged timing configuration produce the same absolute instant. A retry uses its own run identity and admitted time. Omit for unknown/invalid calibration, unsupported configuration, or terminal state. Legacy replies and older clients remain compatible.
- Use an optional server-side, versioned aggregate timing profile. Match operation kind and the actual mode, model, prompt versions and Review execution strategy where applicable. If a run's configuration cannot be verified, omit the estimate. Build a deterministic calibration utility from aggregate-safe, consented synthetic benchmark receipts or future approved observations. Use a median and hold-out error with a sample floor, reject noisy/mismatched or unfinished groups for publishing, and report their counts separately. Implement conservative candidate thresholds in the task list. Document file format, reproducibility and rollback. No profile ships enabled for a live provider. Scripted fixture timing is valid only for the synthetic demonstration.
- Render **Est. M:SS left** from the absolute time, update once per second visually, and announce milestones or meaningful state changes rather than ticks. Keep elapsed/current stage when the deadline is missing. Pause the estimate during reconnect or stale status and show **Taking longer than expected** after expiry while the server reports work active. Stop the timer when results are being loaded from the committed result or the operation is terminal. Keep stage announcements and retry states intact.

## Dependency graph and ownership

All seven lanes have an independent first card. Each owns its files until merge. Wave 2 has one browser writer for existing test selectors. Cross-lane API and shared component integration wait for the listed prerequisites.

| Lane | First independent card | Subsequent work |
| --- | --- | --- |
| A | UX-01 shared rail and panel transition | UX-08, shared rail hardening and disclosures |
| B | UX-02 onboarding answer commits | UX-09, onboarding presentation |
| C | UX-03 Goal advert draft commit | UX-10, Goal rail and stage mapping |
| D | UX-04 Review source progression | UX-11, Review rail and stage mapping |
| E | UX-05 estimate calibration | UX-12 and UX-13, server timing profile and status contract |
| F | UX-06 countdown presentation | UX-14, wire the countdown to durable status |
| G | UX-07 contextual source-save motion | UX-15 and UX-16, browser verification in two slices |

Prefer merging small independent cards as they verify. Checkpoints **UX-A**, **UX-B**, and **UX-C** are defined in the [task list](todo-ux.md). The coordinator owns the final docs/status update. Seven lanes work in existing idle worktrees. Use serial integration browser checks because Playwright uses port 5173. Preserve the separate existing plans.

## Risks and success checks

| Risk | Check |
| --- | --- |
| Auto-advance fires during an edit or replay | Keyboard and touch complete both entry flows, two-digit numbers and multiline text survive, and focus reaches the destination once. Invalid edits stay visible. Repeated activation never creates duplicate writes. |
| Animation interferes with focus, reading or measured speed | Check 375 px and 1280 px, reduced motion, rapid Back/forward, focus order and no duplicate active content. Fake clocks establish that motion never gates navigation. Take paired wide/mobile frames as review evidence. |
| A countdown misrepresents a slow or retried run | Compare observed wait against the estimate on held-out receipts, report median absolute error and late share, show the overrun/reconnect state, and omit the estimate on a mismatched configuration. |
| Saved-input, ownership or review ordering regression | Exercise scoped and foreign-run reads, terminal fallback, idempotency, pinned input versions and job/candidate → gap dependencies. Preserve fixture, fallback and SSR-safe behaviour. |

## Scope and review

Run implementation and verification offline with synthetic inputs and a scripted model. No product live calls, deployment, real learner data or worker enablement changes are in this run. The owner approved local implementation and the seven-lane handoff. Record the automatic-advance change against US-25 and ADR-015, update affected technical and backlog records when verified, and keep live timing promotion as a separate review.
