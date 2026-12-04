---
name: job-preparation-curriculum
description: Research a job advert, role or career target and generate one self-contained, vault-ready Obsidian Markdown file named obsidian.md. Preserve the original eight-section Job Preparation Curriculum structure while adapting the duration (weeks or months), hours per week, weekly workload, Mermaid diagrams, capstone, copy-ready AI tutor master prompt and verified book reading companion. Optionally ingest a candidate résumé/CV PDF and LinkedIn URL or export to calibrate the plan to documented experience, transferable skills and true gaps. Use for role preparation, career transitions, interview roadmaps and guided study plans.
---

# Job Preparation Curriculum — Obsidian edition

Research a target role and produce **one portable `obsidian.md` note** suitable for an Obsidian vault. The note must reproduce the **original eight-section curriculum** and contain its *entire* master prompt, book companion and research notes as appendices. Do not require a second file to understand or use the plan.

## Inputs and time budget

Extract the following from the user request, prior conversation context that is actually available, and any supplied files:

| Input | Accepted values | Default |
| --- | --- | --- |
| `target` | Job URL, job posting text, title, career competency or existing curriculum | **Required**; ask only if no target exists |
| `duration_weeks` | Positive integer, e.g. `12 weeks` | `24` |
| `duration_months` | Positive number, e.g. `3 months`; use only if weeks not specified | — |
| `hours_per_week` | Positive number, e.g. `6h/week`, `10 hours per week` | `10` |
| `start_date` | ISO date, if supplied or needed for a deadline-based schedule | Optional |
| `total_study_hours` | Optional fixed upper bound for study time | Derived: weeks × weekly hours |
| `resume_pdf` / `cv_pdf` | Path or attached candidate résumé/CV PDF | Optional; read actual file, do not infer from filename |
| `linkedin_profile` | Public LinkedIn URL, exported profile PDF, pasted profile text or authorised connector | Optional; record actual access, never assume URL is readable |
| `portfolio` / `github` | Optional candidate projects / code evidence | Optional; only label demonstrated after review |
| `profile` | Confirmed skills, experience, tools, geography, learning preferences | Only documented facts; label assumptions |
| `output_path` | Target Obsidian vault/folder or full `.md` path | `job-prep/<role-slug>/obsidian.md` |

**Time resolution rules:**

1. Explicit `duration_weeks` wins over `duration_months`; if both clash, mention the interpretation in the note.
2. For a duration stated in months without dates, plan **4 study weeks per month**, label it as a learning-phase convention rather than a literal calendar conversion. If a real start/end date is supplied, use actual calendar weeks and state any partial week.
3. If only a `total_study_hours` ceiling is provided alongside weekly hours, calculate `ceil(total_study_hours / hours_per_week)` weeks and make the final week shorter as needed. If the user also gives a duration inconsistent with that ceiling, respect the explicitly stated hard limit and explain the resulting practical workload or scope reduction; never silently overbook.
4. Compute `total_hours` from actual scheduled weekly hours. Default: **24 weeks × 10 h/week = 240 h**. Never leave old 24-week/10h wording after a user override.
5. Allocate each full week approximately **20% theory/reading, 50% hands-on/application, 20% design/decision-making, 10% review/interview**. Round to workable quarter-hours, assigning any remainder to practical work. For extremely small budgets, merge categories into fewer learning sessions but preserve an honest hours breakdown.
6. Size scope to time. A 6-week/4h plan is a focused sprint, not a compressed copy of a 24-week/10h plan. Every week needs achievable tasks and concrete acceptance criteria. Include reading *within* the weekly budget.
7. Preserve six four-week phases for the **default 24-week plan**. Otherwise form clear phases of roughly 3–6 weeks (or shorter if total duration is short), covering every week exactly once. For a month-based input, use the chosen study-month grouping.

## Workflow

1. **Read the target faithfully.** Inspect the user's exact advert or supplied source before researching surrounding topics. Extract required/preferred skills, seniority, responsibilities, industry expectations and interview proof. If a job URL is inaccessible, say so; don't substitute an unrelated posting.
2. **Read candidate evidence when supplied.** Follow [candidate-profile.md](references/candidate-profile.md). Extract the actual résumé PDF (locally via `python scripts/extract_resume_text.py '<path.pdf>'` if useful), and access the exact LinkedIn URL only if it is genuinely accessible. LinkedIn may block anonymous viewing; accept a user-exported PDF or pasted profile details instead. Build a source-labelled candidate evidence ledger, distinguish documented, transferable, unknown and confirmed-gap competencies; omit contact details and never fabricate experience.
3. **Research verifiably.** Follow [research-protocol.md](references/research-protocol.md). Prefer the original posting, official technology/docs, publisher bibliographies and reputable expert material; label all unverified claims. Do not assume a browsing tool exists.
4. **Assess candidate-to-role gaps, prioritise, and fit the clock.** Apply [candidate-profile.md](references/candidate-profile.md) before scheduling: skip proven beginner topics, validate uncertain skills with diagnostic tasks, and redirect time to uncovered competencies. Do not treat skills omitted from a résumé as absent. Build a competency-to-week/proof matrix; map prerequisite dependencies and a manageable capstone. Decide the number of weeks, phases, per-week hours and actual sum **before** writing the plan.
5. **Write the eight curriculum sections in their original order** with the variable-duration rules in [curriculum-contract.md](references/curriculum-contract.md). Create one individually actionable Week N subsection per planned week, including exact hours that sum to that week's budget.
6. **Add native Obsidian affordances** using [obsidian-output.md](references/obsidian-output.md): YAML properties, working internal section links, useful callouts, interactive task checkboxes and at least **three valid Mermaid diagrams** showing curriculum dependencies, weekly time allocation and capstone architecture/workflow. Diagrams must communicate the actual generated plan, not decorative template placeholders.
7. **Embed the books companion** as **Appendix A** according to [books-contract.md](references/books-contract.md). Give top three priorities, optional books, mapped reading, free/official alternatives and accurate verification status. The reading plan must fit the theory allowance.
8. **Embed the self-contained tutor master prompt** as **Appendix B** according to [master-prompt-contract.md](references/master-prompt-contract.md). Include the entire generated syllabus, budget, capstone, resources, teaching/review loop, **anonymised candidate baseline** (if supplied), diagnostic/skip rules and progress template *inside the prompt*, copy-ready for a fresh Gemini or ChatGPT conversation. Default: omit company identity and exact job advert URL from this master prompt unless user asks otherwise.
9. **Embed compact evidence and assumptions** as **Appendix C**, including sources, research date/access limitations, candidate source ledger (if supplied), bibliography verification and any major unknowns.
10. **Write the file** at the selected path using UTF-8, with the default filename **`obsidian.md`**. Do not generate other required output files unless specifically requested. Never overwrite an existing note; use a versioned path or request permission where appropriate.
11. **Validate and review.** Run `python scripts/validate_curriculum.py path/to/obsidian.md` when execution is available. Fix structural failures, then review research quality, Mermaid syntax, time arithmetic, feasibility, book accuracy, master-prompt completeness and Obsidian navigability.

When asked to **start a lesson** rather than generate a note, follow [coaching-mode.md](references/coaching-mode.md) and the user's actual generated syllabus. If the request is only to revise a section, preserve other sections and metadata, and rerun validation.

## Output contract

**One required file:** `obsidian.md` — a complete, independent, Obsidian-compatible curriculum with eight sections and three appendices. The exact internal contract is in [obsidian-output.md](references/obsidian-output.md).

Final response: briefly identify target, weeks, hours/week, total hours, capstone, candidate inputs actually reviewed (or blocked), the most important personalisation adjustment, and the output file path. Link the actual created `.md` file when link support is available. Do not claim verification or file creation without checking.

## Non-negotiable checks

- Eight original sections **in the same order**, not a generic replacement template.
- Variable, consistent time budget in frontmatter, schedules, week breakdown, book reading and copied master prompt.
- No fixed '24 weeks' / '10 hours' text when a different duration or effort was requested.
- One week entry per planned week; unique objectives, hands-on assignment, deliverable and pass criteria.
- Obsidian-native Mermaid blocks (`mermaid`), callouts (`> [!tip]`), checkboxes and plain Markdown links without requiring community plugins.
- One **copyable, expanded** master prompt that does not say 'see my file' or depend on this conversation.
- Verified vs inferred information clearly distinguished; no fabricated adverts, candidate experience, editions, chapters, URLs or outcomes.
- When a résumé PDF or LinkedIn profile is supplied, **actually read what is accessible**; record evidence, accessibility and conflicts. Include baseline/transferable/gap mapping within Section 1, candidate source ledger in Appendix C and anonymised candidate teaching context in Appendix B.
- Personalisation changes real weekly tasks, capstone and interview practice, **not just a résumé paragraph**. Respect the same total time. Keep private contact details out of generated notes and prompts.
