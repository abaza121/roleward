---
name: roleward-ux
description: Design or review Roleward user journeys, screen flows, interaction states, copy, and learning exercises. Use for the landing page, onboarding, Skill gaps, Study plan, Notebook, Profile settings, or when turning feedback and mockups into a testable UX brief. Use roleward-frontend for implementation.
---

# Roleward UX

Make the next useful action clear without overstating what Roleward knows about the learner. This skill produces design decisions and handoff briefs. It does not authorize code changes, UI rollout, user outreach, or collection of personal data.

## 1. Frame the task

- Read the nearest `AGENTS.md`, relevant product story, current route or mockup, and acceptance checks. Inspect the actual experience if available. Separate shipped behavior, approved work, and concepts. If you cannot inspect it, say what you relied on.
- Identify the learner, where they enter, the decision or work they came to do, and what counts as success. Start from the existing screen and vocabulary. Use synthetic fixtures rather than real CVs, job descriptions, or transcripts.
- Pick one mode: **design** a bounded flow; **compare** two or three materially different layouts with the same content; or **audit** an existing flow. For an audit, put blockers first and give each a location, user consequence, proposed change, and check. Separate observed problems from hypotheses. For comparisons, recommend one and explain the decisive trade-off.
- Resolve reversible details yourself. If an unknown materially changes the flow, state the assumption or ask one focused question. Do not manufacture user research, testimonials, or usage metrics.

## 2. Design the whole interaction

1. Map **entry → primary action → feedback → next step or safe exit**. Include back and resume where they matter. Use one prominent action per step and label it with what happens next.
2. Specify the default and the relevant alternate states: loading, empty, partial, error, permission denied, unsaved, saved, stale, and reduced motion. Skip irrelevant states; never forget recovery from a failed save or interrupted attempt.
3. Describe desktop and narrow-screen behavior separately. Use one reading order, preserve context and actions after reflow, and say what collapses or becomes a disclosure. Specify keyboard order, visible focus, focus return for overlays, status announcements, and text labels that do not rely on color. Aim for WCAG 2.2 AA; do not claim conformance from a mockup.
4. Write the important UI copy: title, primary action, meaningful empty/error state, and feedback. Use direct wording. Explain why the product made a suggestion and what the learner can change. Do not promise employment, mastery, or confidence unsupported by evidence.
5. Define success as observable learner behavior, not a visual preference. Mark untested assumptions and name the cheapest way to check them. Screenshots can show hierarchy; they cannot prove understanding, persistence, or authorization.

## 3. Apply Roleward's product rules

| Surface | UX decision |
| --- | --- |
| Landing and onboarding | Answer what Roleward does, what inputs are needed, and what the learner gets before asking for sensitive information. Keep a labeled synthetic example available without a CV upload. Use the split preview and guided example as a proposed direction, not a settled choice. On mobile, show one readable preview at a time. |
| Skill gaps | Separate the target requirement, the learner's current capability, and the kind or absence of evidence. Distinguish documented, self-reported, inferred transfer and unknown. Give a source and a next action when available; never treat missing evidence as missing skill. |
| Study plan | Make the next activity, time commitment, and reason obvious. Preview the impact of a changed budget or goal before replacing an active plan. Preserve completed work unless the user knowingly chooses otherwise. |
| Notebook | Keep the lesson, conversation, and next action easy to find. A citation reveals the exact approved passage without breaking reading flow. Differentiate provisional streaming content from the validated reply. Keep notes and sources distinct from tutor output. |
| Settings | Separate account, learning preferences, and privacy. State what changes immediately, what needs saving, and what modifies the learning plan. Make save failure and recovery clear. |

Use the editorial direction where it improves reading: warm neutrals, serif titles, plain controls, restrained brick-red accents. Avoid using ornament or motion to compensate for unclear information hierarchy.

## 4. Inline learning exercises

- Start with one learning objective and one short, observable learner action. Choose the lightest interaction that exposes their reasoning: predict an outcome, explain a choice, or practice a step. Give an intro and the success condition, but do not reveal the solution before an attempt unless they ask.
- Define **ready → selected/input → submitted → feedback → retry or continue**. Include hint/reveal and failed submit if offered. For an answer choice, allow changing the selection before submission. Keep focus near the result and make the state legible without animation. Offer a text explanation when a widget is unavailable.
- Feedback explains why, addresses a plausible misconception, and links to the exact authorized passage when the exercise is sourced. Pin the exercise and its source version for a saved attempt. If resume isn't supported, don't promise it; if it is, specify what survives a reload and how repeated submissions are handled.
- Distinguish participation, practice, and formal assessment. An answer, a reveal, or a completed activity must not silently change skill status. If later assessment is in scope, distinguish independent work, hints and direct solutions; delegate evidence rules to the appropriate requirements. Hand off typed, allowlisted blocks, not arbitrary model-generated controls.

### Worked example: Notebook prediction

Use the synthetic `backend-01` fixture if available. “The server created the order and saved the response, but the client timed out. It retries the same POST with the same key while the outcome is still stored. What happens?” Choices: **Replay the stored response**, **Create a second order**, **Reject the retry**. Feedback: the service replays the stored status and body without running the handler again. Link the exact **Section 3, Recording the outcome** passage in `evaluations/scenarios/backend-01/citations.json`. Do not infer a fixed expiry or cross-instance guarantee. First scope: a fixture-backed practice card with no skill-state mutation, not a durable assessment pipeline.

## 5. Handoff to `roleward-frontend`

Return a brief the next agent can implement without guessing:

- **Goal and scenario:** learner, route or entry point, synthetic fixture, and outcome.
- **Flow and copy:** ordered actions, key wording, layout and mobile behavior.
- **State and accessibility:** trigger → visible response → focus or announcement → recovery.
- **Product boundary:** what must persist, what is mock-only, and what contract or behavior must not change.
- **Acceptance checks:** usually three to six observable Given/When/Then checks, including mobile/keyboard and one meaningful edge case. Include test evidence when you actually observed it, otherwise mark it proposed.
- **Recommendation and scope:** what to build first, why, what to defer, and any open decision.

For the worked example: keyboard selection and submit work; feedback points to the pinned span; closing the citation returns focus to its trigger; the card fits a 390 px viewport without clipping; completing it leaves Skill gaps unchanged. Add a reload acceptance check only when saved attempts are in scope.
