# Main curriculum: eight-section contract (variable duration)

Replicate these eight numbered headings **in this exact order**. The *default* 24-week plan uses the same 24-week wording and six four-week phases as the original Job Preparation Curriculum, but the plan must respond to the user's `duration_weeks`, `duration_months` and `hours_per_week` inputs.

```markdown
# <Target Role> — <N>-Week Preparation Curriculum

## 1. Your preparation strategy
## 2. The <N>-week learning roadmap
## 3. Main portfolio project: <Capstone Name>
## 4. Certification strategy
## 5. Essential learning resources
## 6. Prepare for the <Target Role> interview
## 7. Track your progress
## 8. Where I would focus your effort
```

Never rename these sections to generic headings. Adapt domain, role name and the number of weeks; do not carry technologies or career assumptions from the original case into unrelated roles. The three appendices are detailed in `obsidian-output.md`.

## 1. Your preparation strategy

When candidate inputs are supplied, add `### Candidate baseline and transferability` and `### Evidence-based gap analysis` exactly as defined in [candidate-profile.md](candidate-profile.md), giving source-access status, documented strengths, skill transfer, unknowns and evidence-led response for each important target requirement. Map missing résumé keywords to **unverified**, not 'does not know'; explain how demonstrated strengths allow topics to be skipped or tested out.

Include current proven skills vs unverified assumptions; target competencies and seniority; the evidence-based gap/priority matrix; concrete outcomes; stated **N weeks × H hours/week** plus any shorter final week; the exact `total_hours`; and a realistic recurring week split. For engineering roles prefer ~20% theory, 50% applied work, 20% architecture/decision analysis, 10% assessment. For other roles replace engineering terms with appropriate applied practice and judgement.

Add a **Mermaid pie chart** of the standard week that sums to H hours. If the user's total time ceiling means a partial final week, annotate it outside the chart. Clarify whether the purpose is short-horizon interviews, a transition or deep competency development. Provide one `> [!abstract]` callout that shows the real budget, effort and desired result.

## 2. The <N>-week learning roadmap

Each planned week must take account of the candidate evidence matrix: reinforce true gaps, use diagnostic gates for uncertain skills, and avoid redundant beginner instruction for evidenced skills. Document at least one candidate-specific task or clear transfer task per phase where sufficient evidence is supplied.

Group all weeks into titled learning phases. At the default 24 weeks, there are **six study months of four weeks**, with monthly observable outcomes. For custom duration: use approximately 3–6 weeks per phase where sensible, and preserve the exact total of N weeks. **Use `### Month 1` through `### Month 6` for the default 24-week plan; use `### Phase N` for other durations unless the user chose study months.** When users ask for calendar months without dates, a planning month means four study weeks and must be labelled as such. Do not use the word 'Month' for arbitrary phases unless this makes sense for the input.

For every week in sequence, use:

```markdown
### Month 1 — <phase name> (Weeks 1–4)
**Phase outcome:** <testable result>

#### Week 1 — <specific topic>
- **Objectives:** 2–4 verifiable learning outcomes.
- **Theory (2h):** concrete reading and conceptual work.
- **Practice (5h):** real implementation, exercise, role-play, analysis or rehearsal.
- **Design / applied judgment (2h):** trade-offs, system-level reasoning or stakeholder judgment.
- **Review (1h):** quiz, test, mock discussion and reflection.
- **Deliverable:** demonstrable output.
- **Done when:** acceptance criteria/tests and evidence.
- **Resources:** 1–3 sourced official resources and selective books from Appendix A.
- [ ] Complete the practical deliverable and archive evidence.
```

**Important:** The hours in the example are for H=10 only. Replace with the calculated allocations for each actual week, including a partial week if applicable. Never write 10 hours of tasks into a 6-hour week. For H below about 3 hours, consolidate the four allocations into fewer sessions but state how time is used. Monthly/phase gates must measure actual competence and progress on the capstone.

Add a **Mermaid prerequisite / learning-path diagram** showing how phases or major competencies lead to subsequent steps. Use meaningful phase titles and real dependencies, not decorative arrows.

For each week, distinguish mandatory from optional depth and put the most important work first. Have cumulative capstone checkpoints and practical evaluations. Do not add unbudgeted compulsory reading.

## 3. Main portfolio project: <Capstone Name>

Choose a role-relevant, manageable body of work: an application, technology prototype, trading-system simulation, architecture design, case study, sales workflow, policy analysis, campaign or another credible artifact. Include the use case, audience, boundaries, MVP, phase milestones, demonstration criteria, risks and quality/testing method. Project scope must reflect the *total available hours* and the share allocated to practice.

Add a **Mermaid architecture or process-flow diagram** based on the actual proposed project. For nontechnical roles, diagram the process or decision loop. Do not depict modules the learner won't implement; label stretch components if necessary.

## 4. Certification strategy

Group as **Useful now**, **Later / optional**, **Not worth prioritising**. Explain opportunity cost against N×H hours, and do not assert exams/editions/fees without verification. If certifications add little value to the target, say so and prioritise proof-of-work instead.

## 5. Essential learning resources

Choose official docs, strong courses, primary references, credible repositories and communities; distinguish free vs paid. Map each to relevant week numbers. Mention that the expanded book companion is **Appendix A in this note**, not an external `books.md`.

## 6. Prepare for the <Target Role> interview

Include technical/practical depth, system or process design, behavioural and stakeholder communication, role-specific domain questions, business impact and a final mock interview. Give at least 8 targeted prompts for longer tracks; for tracks shorter than 4 weeks provide at least 5 high-value prompts. Budget interview practice **inside** the per-week review allocation. Include a clear scoring rubric.

## 7. Track your progress

Offer usable progress data, e.g. a table with Week, Topic, Planned h, Actual h, Deliverable, Evidence, Score 0–3, Blockers and Next action. Ensure planned hours sum to `total_hours`; include a checkbox per week or an easy-to-maintain task list. Score as: 0 not started, 1 understands terminology, 2 can apply independently, 3 can teach/defend with trade-offs. Add phase gates and programme completion checks.

## 8. Where I would focus your effort

Give 3–5 **personalised priorities** (fewer if the skill gap is narrow), de-prioritised areas, time/scope risks and a single specific Week 1 action. Distinguish confirmed experience from inferred. Add a concise `[!tip]` callout if it improves the first action.

## Cross-section constraints

- Same role, budget, capstone and week labels throughout all sections and Appendices A/B/C.
- Exactly N unique week headers `#### Week 1` through `#### Week N` **inside Section 2**.
- Each full week's numeric allocations sum to `hours_per_week`; any final partial week matches its explicit cap.
- Top-three book recommendations, reading workload, sources, and tutoring prompt reference only valid weeks within 1..N.
- Interview sessions, exercises and books are included in the stated weekly limit rather than added on top.
