# Obsidian Markdown output contract

The **only required generated file is `obsidian.md`**, in a user-provided Obsidian vault location or a role-specific output directory. It must open directly in Obsidian with no plugins beyond built-in functionality. Use UTF-8 and Unix newlines.

## Document order

1. A valid YAML frontmatter block starting at byte 0 with these minimum scalar properties:
   ```yaml
   ---
   aliases:
     - Job Preparation Curriculum
   tags:
     - career-preparation
     - learning-roadmap
   target_role: "Example Target"
   duration_weeks: 24
   hours_per_week: 10
   total_hours: 240
   status: planned
   candidate_sources: "none" # or "resume_pdf,linkedin_url" if actually supplied
   ---
   ```
   Optionally include `start_date: YYYY-MM-DD`, `end_date`, `research_date`, `weekly_time_split` as a **string** (nested properties are not universally handled), or `source_url` if directly verified. Set real values; do not ship `Example Target`.
2. `# <Role> — <Duration> Job Preparation Curriculum` followed by a 2–3 sentence overview and an Obsidian callout summarizing budget and goal.
3. Short navigation using Obsidian heading links: `[[#1. Your preparation strategy|Strategy]]`, etc. Alternatively standard Markdown heading anchors if simpler. Do not point to files that do not exist.
4. The eight `## N. ...` sections specified in `curriculum-contract.md`, in order. When candidate evidence is supplied, Section 1 contains `### Candidate baseline and transferability` and `### Evidence-based gap analysis`, with an actual candidate-to-target skills matrix; Section 8 explicitly records personalised prioritisation.
5. `## Appendix A — Books and reading companion`.
6. `## Appendix B — Copy-ready AI tutor master prompt`.
7. `## Appendix C — Research notes, sources and assumptions`, including `### Candidate source ledger` when candidate inputs are supplied.

Keep all three appendices **inside the same file**. Carry only anonymised, career-relevant candidate facts into the standalone tutor master prompt. Do not expose CV email, phone, address, birth date, contact URLs, or source paths in frontmatter, diagrams or prose by default. Optional separate exports may be made only upon request and must not become prerequisites.

## Diagrams: purposeful, editable and reliable

Include at least **three** fenced `mermaid` blocks:

- **Learning path / dependencies** in or near Section 2, as a `flowchart LR` or `flowchart TD` derived from the actual phase titles and prerequisite edges. For a long curriculum use phases; show branches/joins where meaningful rather than a pointless row of 24 identical boxes.
- **Time allocation** in Section 1 as a `pie showData` with four named slices and hour counts for a typical full week. Match the budget in metadata and in each week; if a partial week exists, state clearly that the pie shows the *standard week*.
- **Capstone architecture / workflow** in Section 3 as a `flowchart TD` or appropriate Mermaid type that shows actual modules, deliverables, data flows, users or decision loops. For non-coding roles, show the business/operational workflow rather than fake software boxes.

A Gantt schedule may be added when real start/end dates are known; do **not** invent dates or use fixed dates from an example. Prefer `flowchart` and `pie` because they work in core Obsidian. Keep Mermaid node IDs simple letters/underscores and quote node text if it contains punctuation. No HTML tags or custom Mermaid theme dependencies.

Example (replace values; do not copy unchanged):

````markdown
```mermaid
pie showData
    title Example 8-hour study week
    "Theory and reading" : 1.5
    "Hands-on practice" : 4
    "Design and decisions" : 1.5
    "Review and interviews" : 1
```
````

Check chart arithmetic; 1.5 + 4 + 1.5 + 1 = 8.

## Useful Obsidian features

- Use callouts such as `> [!abstract] Programme snapshot`, `> [!warning] Unverified requirement`, and `> [!tip] Week 1 first action` for real information, not decorative repetition.
- Provide `- [ ]` checklists for deliverables and monthly gates; progress tracker must be usable directly inside the note.
- Keep headings predictable for Obsidian search, backlinks and in-note navigation.
- Link references using ordinary `[Title](https://...)`. Use `[[Some note]]` only when the user explicitly names an existing vault note. Do not create broken wikilinks to imaginary notes.
- Code samples and master prompts may be fenced; when embedding a prompt that itself contains backticks, use an outer fence of **four** backticks to avoid premature closing.
- Never embed remote images or screenshots merely to create a diagram; Mermaid keeps the result editable and offline.

## Budget and metadata consistency

- `duration_weeks` equals the number of `#### Week N` headings in Section 2.
- `hours_per_week` equals the standard full-week allocation and the master prompt's declared schedule.
- `total_hours` equals the sum of weekly scheduled hours (including any shorter last week) and matches the strategy summary and progress tracking.
- Weeks should allocate real numeric hours; for example:
  ```markdown
  #### Week 1 — Topic
  - **Theory (2h):** ...
  - **Practice (5h):** ...
  - **Design / applied judgment (2h):** ...
  - **Review (1h):** ...
  - **Deliverable:** ...
  - **Done when:** ...
  ```
- If `hours_per_week=6`, do not merely retain these 10-hour bullets. A valid breakdown could be `1.25h / 3h / 1.25h / 0.5h`, totaling 6.
- The master prompt must repeat the *same* weeks and actual effort, rather than reverting to defaults.

## Source and accessibility hygiene

Show verification date only if actually known; label unverifiable items. Put citations next to role-specific claims where useful, and keep a compact evidence ledger in Appendix C. Markdown tables are okay, but avoid excessively wide tables on mobile; prefer structured week bullets for primary learning content.
