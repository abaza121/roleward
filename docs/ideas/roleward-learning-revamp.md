# Roleward learning experience revamp

## Problem

How might we help an experienced engineer changing stacks return to Roleward, see what is worth doing in the time they have, and open the right activity in one action?

The CP14 screenshots show a setup form on Journey, an internal step ID on Path, and a title and time estimate on Progress with no way to open the activity. Notebook puts lesson metadata ahead of the work, and the mobile Path tables require horizontal scrolling to reach some content. The screenshots use synthetic fixtures and document layout. [CP14 story screens](../evidence/i5/cp14/story-screens/index.md)

## Recommended direction

Make Journey the place to **Continue learning**. Lead with the current activity title, planned time and a short reason tied to the learner’s goal or the recorded prerequisite when available. Open the named activity in the approved plan. If it is unavailable, explain why and offer the path. Keep first-start plan approval explicit. In Notebook, place the objective and existing answer action near the top of the chat-first workspace. Keep the rubric available before submission and exact sources reachable from citations.

Use warm surfaces, serif headings, readable sans-serif controls and one brick-red primary action. Put version IDs, long explanations and repeated forms behind relevant disclosures. Keep skill evidence labels, source limits, uncovered objectives and approval consequences visible when they affect a decision. [Roleward frontend](../../.agents/skills/frontend-development/SKILL.md) · [Roleward UX](../../.agents/skills/frontend-ux/SKILL.md)

## Assumptions to validate

- [ ] Returning learners recognise their intended activity from its title, reason and planned time. Ask them to identify it before scrolling at 375 px and desktop width.
- [ ] The named activity is reachable using the current approved-plan and Notebook behavior. Test a matching activity, a reading without a rubric, a stale plan and an unavailable recommendation. The current Notebook can fall back to another assessable activity. [Notebook bootstrap](../../frontend/src/features/notebook/useNotebookBootstrap.ts)
- [ ] A compact Notebook preserves access to the objective, rubric, retained session and cited passages. Walk the entry and answer flow by keyboard, including citation close and focus return.

## First prototype

Use the synthetic backend-role journey for an engineer changing stacks. Include the Journey recommendation, its Notebook destination, the entry to the existing answer flow, and an unavailable state that points back to Path. Reuse the current reading, chat, hints, rubric and assessment interactions. Verify at 375 px and desktop widths before applying the visual treatment to other routes. The project and new-stack goal types currently stop before plan generation. [CP14 mounted journey receipt](../evidence/i5/cp14/golden.md)

The wider revamp brings the same hierarchy to Path, Progress, Plan and Goal, then to public entry, onboarding, export and privacy. Start from the CP14 captures. Check the privacy copy against the build and current data inventory before revising it. [Data inventory](../privacy/data-inventory.md)

## Deferred from this revamp

- New exercise mechanics and assessment contracts. The milestone tests whether the existing learning flow becomes easier to enter and use.
- Project and new-stack plan generation. `F-I5-ASSETS-01` tracks the planner and lesson asset dependency.
- Live provider work, real learner data and beta enablement. Those require the existing release decisions and evidence. [CP15 operations pack](../evidence/i5/cp15/README.md)
