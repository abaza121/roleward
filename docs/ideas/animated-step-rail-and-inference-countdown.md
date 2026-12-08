# Animated step rails and an inference countdown

## Problem statement

How might Roleward help first-time learners get from a goal to a reviewed analysis with fewer clicks and a clearer sense of how long the wait will last?

## Recommended direction

Give onboarding, Goal’s advert intake and Analysis Review a horizontal rail above the active panel. Complete a valid answer and advance immediately to the next unanswered prompt or step. Fade the old panel out and the new panel in with a short directional movement. Keep Back available and preserve answers. At 375 px, show compact markers and the current step name. With reduced motion, switch panels immediately.

During inference, show the server-reported stage and a countdown such as **Est. 1:24 left**. Compute the finish estimate from comparable timing evidence. Restore the same estimate when reopening a durable run. Show elapsed time while an estimate is unavailable and **Taking longer than expected** if the estimate expires while work continues. Display results when the validated result is available.

## Key assumptions to validate

- [ ] Immediate advancement saves effort. Walk first-run onboarding and both analysis entry points by touch and keyboard, including editing a two-digit value and revisiting an answer.
- [ ] People can follow the fades as steps change. Check rapid transitions, keyboard focus, narrow layouts and reduced motion.
- [ ] Countdown estimates are useful. Exercise scripted waits, retries and reconnects, then compare predicted and observed time-to-result on held-out comparable timings before enabling an estimate in live mode.

## MVP scope

- Keep the five onboarding milestones. Advance choices on activation and typed answers on a completed edit. Explicit actions confirm journey creation and start inference.
- Use **Advert → Analysis → Results** on Goal and **Advert → Experience → Analysis → Results** on Analysis Review. Display server-confirmed stages and durable recovery.
- Animate the rail marker, step handoffs, a saved source confirmation and results reveal. Give validation messages immediate focus and show retry actions as soon as they are available.

## Deferred

- Site-wide route transitions. This experiment measures motion around decisions and feedback in the affected flows.
- Continuous loading motion and fabricated progress percentages. The stage and estimate carry the status.
- Live provider calibration in this offline run. A measured calibration profile can be enabled separately once it has enough comparable observations.
