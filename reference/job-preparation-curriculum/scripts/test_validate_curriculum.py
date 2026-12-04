#!/usr/bin/env python3
"""Unit tests for the Obsidian curriculum validator, with synthetic notes only."""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from validate_curriculum import check  # noqa: E402


def build_note(weeks: int, hours: int, final_hours: int | None = None, candidate: bool = False) -> str:
    final_hours = final_hours if final_hours is not None else hours
    total = (weeks - 1) * hours + final_hours
    def time_split(n: int) -> tuple[float, float, float, float]:
        if n == 6:
            return 1.25, 3, 1.25, .5
        if n == 10:
            return 2, 5, 2, 1
        if n == 2:
            return .5, 1, .25, .25
        return n * .2, n * .5, n * .2, n * .1
    theory, practice, design, review = time_split(hours)
    output = f'''---
aliases:
  - Job Preparation Curriculum
tags:
  - career-preparation
target_role: "Synthetic Role"
duration_weeks: {weeks}
hours_per_week: {hours}
total_hours: {total}
status: planned
candidate_sources: "{'resume_pdf,linkedin_url' if candidate else 'none'}"
---
# Synthetic Role — {weeks}-Week Preparation Curriculum

> [!abstract] Overview
> {weeks} weeks, {hours} hours per week, {total} hours total.

## 1. Your preparation strategy
Target, gaps, priorities and weekly time allocation.

```mermaid
pie showData
    title {hours}-hour week
    "Theory and reading" : {theory}
    "Hands-on practice" : {practice}
    "Design and decisions" : {design}
    "Review and interviews" : {review}
```

## 2. The {weeks}-week learning roadmap

```mermaid
flowchart LR
    A[Foundation] --> B[Application]
    B --> C[Evaluation]
```
'''
    phase_size = 4 if weeks == 24 else 3
    for w in range(1, weeks + 1):
        if w % phase_size == 1:
            phase = (w - 1) // phase_size + 1
            word = "Month" if weeks == 24 else "Phase"
            end = min(weeks, w + phase_size - 1)
            output += f"\n### {word} {phase} — Work ({w}–{end})\n**Outcome:** Skill proof\n\n"
        a, b, c, d = time_split(final_hours if w == weeks else hours)
        output += f'''#### Week {w} — Topic {w}
- **Objectives:** Solve the week {w} task, explain a trade-off.
- **Theory ({a:g}h):** Read a section of current documentation.
- **Practice ({b:g}h):** Implement a testable role-relevant exercise.
- **Design / applied judgment ({c:g}h):** Compare two approaches.
- **Review ({d:g}h):** Discuss and assess the output.
- **Deliverable:** A working and documented artifact {w}.
- **Done when:** The artifact passes a concrete acceptance test.
- **Resources:** Trusted documentation and Appendix A book companion.
- [ ] Complete the practical deliverable and evidence.

'''
    if candidate:
        output = output.replace("Target, gaps, priorities and weekly time allocation.", """Target, gaps, priorities and weekly time allocation.

### Candidate baseline and transferability
**Evidence used:** Synthetic resume read, fictional LinkedIn export read.
**Documented strengths:** Advanced C# projects in game engineering.
**Transferable experience:** System design and concurrency reasoning.
**Unknowns:** Service-level reliability.

### Evidence-based gap analysis
| Target competency | Candidate state | Evidence | Curriculum response | Proof |
| --- | --- | --- | --- | --- |
| Backend services | Not evidenced | Synthetic resume | Diagnostic then practical work | API demo |
""")
    output += '''## 3. Main portfolio project: Demonstration
Role-relevant artifact, scope, milestones and demo plan.

```mermaid
flowchart TD
    A[Input] --> B[Core workflow]
    B --> C[Evidence]
```

## 4. Certification strategy
Focus on demonstrable competence.

## 5. Essential learning resources
Use verified documentation when available.

## 6. Prepare for the Synthetic Role interview
Use real evidence and scenario practice.

## 7. Track your progress
Track every week, actual hours, evidence and blockers.

## 8. Where I would focus your effort
Prioritise core skill gaps.

## Appendix A — Books and reading companion
### My top 3 books
Three ranked books tied to the roadmap. Example data in unit test only.
### Additional targeted books
Optional references.
### Reading plan
Weeks and selective section topics.
### Free and official alternatives
Official docs.
### Bibliography and edition verification
Unverified metadata, for demonstration only.

## Appendix B — Copy-ready AI tutor master prompt

````text
'''
    output += f"You are a structured tutor for Synthetic Role. My schedule is {weeks} weeks at {hours} hours per week, {total} hours total.\n"
    if candidate:
        output += "MY BACKGROUND AND EVIDENCE: Synthetic résumé documented strong C# project work; transferable system design; HTTP APIs unverified. Skip basic C#, diagnose API skills; don't infer credentials.\n"
    output += "This prompt is self-contained. Explain concepts and guide practice. Review exercises against tests and improve trade-off reasoning.\n"
    for w in range(1, weeks + 1):
        output += f"Week {w}: Learn topic {w}. Study one focused resource, implement a realistic small project increment, assess error handling and trade-offs, create a demonstrable deliverable, and pass acceptance criteria before advancing.\n"
    output += '''Capstone: Demonstrate a workflow with input, core process, and evidence. Use milestones each phase and show a final demo.
Books: Three selective sources mapped to learning objectives. Avoid unverified editions; use free official docs first.
Teaching method: Teach one idea, assign a challenge, wait for my attempt, review correctness, performance, design and evidence. Give a model answer if I ask to skip.
Progress note template: Current week and lesson, completed tasks, artifacts, self-score, blockers, and next action.
Start Week 1, Lesson 1 now. Teach the first lesson instead of repeating the plan.
````

## Appendix C — Research notes, sources and assumptions
Research sources would be checked in a real execution. Assumptions are explicitly noted. Synthetic unit test, not real research.
'''
    if candidate:
        output = output.replace("Prioritise core skill gaps.", "Candidate-specific priorities: skip basic C# syntax, focus on HTTP reliability and architecture proof.")
        output = output.replace("Research sources would be checked in a real execution.", """### Candidate source ledger
| Source | Access status | Career evidence | Limitations |
| --- | --- | --- | --- |
| Synthetic resume | Fictional read | C# projects | Not independently verified |
| Synthetic LinkedIn | Fictional export | Prior project leadership | Synthetic |

Research sources would be checked in a real execution.""")
    return output


class TestValidator(unittest.TestCase):
    def run_check(self, text: str) -> list[str]:
        with tempfile.TemporaryDirectory() as directory:
            note = Path(directory) / "obsidian.md"
            note.write_text(text, encoding="utf-8")
            return check(note)

    def test_default_24weeks_10h(self):
        self.assertEqual([], self.run_check(build_note(24, 10)))

    def test_custom_6weeks_6h(self):
        self.assertEqual([], self.run_check(build_note(6, 6)))

    def test_partial_final_week(self):
        self.assertEqual([], self.run_check(build_note(4, 6, final_hours=2)))

    def test_mismatched_total_rejected(self):
        note = build_note(6, 6).replace("total_hours: 36", "total_hours: 50")
        self.assertTrue(any("Scheduled week hours" in e for e in self.run_check(note)))

    def test_missing_diagram_rejected(self):
        note = build_note(6, 6).replace("pie showData", "not_a_pie")
        self.assertTrue(any("pie chart" in e for e in self.run_check(note)))

    def test_pie_budget_rejected(self):
        note = build_note(6, 6).replace('"Hands-on practice" : 3', '"Hands-on practice" : 5')
        self.assertTrue(any("pie totals" in e for e in self.run_check(note)))

    def test_missing_week_rejected(self):
        note = build_note(6, 6).replace("#### Week 4", "#### Lost 4")
        self.assertTrue(any("Weeks 1..6" in e for e in self.run_check(note)))

    def test_candidate_personalisation_passes(self):
        self.assertEqual([], self.run_check(build_note(6, 6, candidate=True)))

    def test_candidate_baseline_missing_rejected(self):
        note = build_note(6, 6, candidate=True).replace("### Candidate baseline and transferability", "### Generic overview")
        self.assertTrue(any("Candidate baseline" in e for e in self.run_check(note)))

    def test_candidate_source_ledger_missing_rejected(self):
        note = build_note(6, 6, candidate=True).replace("### Candidate source ledger", "### Role source ledger")
        self.assertTrue(any("Candidate source ledger" in e for e in self.run_check(note)))

    def test_candidate_master_prompt_missing_rejected(self):
        note = build_note(6, 6, candidate=True).replace("MY BACKGROUND AND EVIDENCE:", "PERSONAL NOTES:")
        self.assertTrue(any("MY BACKGROUND AND EVIDENCE" in e for e in self.run_check(note)))

    def test_stale_10h_week_rejected(self):
        note = build_note(6, 6).replace("**Practice (3h):**", "**Practice (5h):**", 1)
        self.assertTrue(any("Week 1 uses" in e for e in self.run_check(note)))


if __name__ == "__main__":
    unittest.main()
