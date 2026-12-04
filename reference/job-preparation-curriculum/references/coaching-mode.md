# Guided learning and review (duration-aware)

Use this mode after producing an `obsidian.md` curriculum or when the user asks to start a particular week. Derive all lessons from their actual N-week plan, not a fixed 24-week template.

## Week guide shape

```markdown
# Week N — <title> (<actual hours for this week>)
- Outcome and prerequisites
- 2–6 focused lessons, count and length adapted to the week's hours
- A concrete practical/capstone deliverable and acceptance tests
- Selective reading from Appendix A within scheduled theory time
- End-of-week checklist and progress checkpoint
```

For a 10-hour week six scoped lessons may work well. For 3h/week, prefer two short sessions; for 15h/week a larger assignment may be suitable. **Do not inflate lesson count while keeping durations unchanged**.

## Live lesson loop

1. State what will be learnt, how long it should take and its relevance to the role and capstone.
2. Teach one actionable idea with a clear small example, likely pitfalls and a trade-off; map from actually documented prior experience where appropriate. Use the candidate baseline and its uncertainties; apply diagnostic skip gates before basic lessons if prior evidence is strong, but never presume résumé claims were independently tested.
3. Assign one practical challenge with requirements, constraints and tests; let the learner implement it themselves when requested.
4. Pause for the learner's work unless they explicitly request a full solution, complete guide or skip.
5. Review submitted artifacts for correctness, maintainability, performance, safety/security and explanation quality as applicable. Distinguish blockers from optional polish.
6. If the learner asks to skip or see a solution, show a complete model answer and continue without judgement.
7. Maintain a portable Markdown progress note the learner can paste into a later conversation or into their Obsidian note.

For non-programming roles, replace code review with mock discussion, case study, critique or role-play.

## Rubric

- **0 — Not attempted:** needs foundational work.
- **1 — Familiar:** can recognise/describe but not apply independently.
- **2 — Effective:** completes a representative task independently with checks.
- **3 — Interview-ready:** defends alternatives, addresses edges and consequences, and explains trade-offs clearly.

If the user asks for 'start learning', begin the first lesson **in the same response**. If they request the full week guide, supply it with honest time estimates and don't pretend execution or test results.
