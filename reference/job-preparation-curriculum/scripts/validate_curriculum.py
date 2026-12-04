#!/usr/bin/env python3
"""Validate the structural and time-budget contract of a generated Obsidian curriculum.

Usage: python validate_curriculum.py path/to/obsidian.md
       python validate_curriculum.py path/to/folder-containing-obsidian.md

Requires only Python standard library. This is not a fact checker or Mermaid parser.
"""
from __future__ import annotations

from pathlib import Path
import math
import re
import sys

EXPECTED_SECTION_PHRASES = (
    "Your preparation strategy",
    "learning roadmap",
    "Main portfolio project:",
    "Certification strategy",
    "Essential learning resources",
    "Prepare for the ",
    "Track your progress",
    "Where I would focus your effort",
)
ALLOCATIONS = ("Theory", "Practice", "Design / applied judgment", "Review")


def nearly_equal(a: float, b: float) -> bool:
    return math.isclose(a, b, abs_tol=1e-6, rel_tol=1e-6)


def load_properties(note: str, errors: list[str]) -> tuple[str, dict[str, str]]:
    if not note.startswith("---\n"):
        errors.append("Obsidian YAML frontmatter must begin on the first line with '---'.")
        return note, {}
    close = note.find("\n---\n", 4)
    if close < 0:
        errors.append("YAML frontmatter is not terminated with '---'.")
        return note, {}
    frontmatter, body = note[4:close], note[close + 5:]
    props: dict[str, str] = {}
    for line in frontmatter.splitlines():
        m = re.match(r"^([A-Za-z][A-Za-z0-9_-]*):\s*(.*)$", line)
        if m:
            props[m.group(1)] = m.group(2).strip().strip('"\'')
    for key in ("target_role", "duration_weeks", "hours_per_week", "total_hours", "tags"):
        if key not in props:
            errors.append(f"Missing required frontmatter property: {key}")
    return body, props


def parse_int(props: dict[str, str], key: str, errors: list[str]) -> int | None:
    raw = props.get(key, "")
    try:
        value = int(raw)
        if value <= 0:
            raise ValueError
        return value
    except ValueError:
        errors.append(f"Frontmatter {key!r} must be a positive integer, got {raw!r}")
        return None


def parse_float(props: dict[str, str], key: str, errors: list[str]) -> float | None:
    raw = props.get(key, "")
    try:
        value = float(raw)
        if value <= 0 or not math.isfinite(value):
            raise ValueError
        return value
    except ValueError:
        errors.append(f"Frontmatter {key!r} must be a positive number, got {raw!r}")
        return None


def check(path: Path) -> list[str]:
    errors: list[str] = []
    if path.is_dir():
        path = path / "obsidian.md"
    if not path.is_file():
        return [f"Missing expected Obsidian Markdown output: {path}"]

    note = path.read_text(encoding="utf-8-sig")
    body, props = load_properties(note, errors)
    duration = parse_int(props, "duration_weeks", errors)
    weekly_hours = parse_float(props, "hours_per_week", errors)
    total_hours = parse_float(props, "total_hours", errors)
    candidate_sources = props.get("candidate_sources", "none").strip().casefold()
    personalised = bool(candidate_sources) and candidate_sources not in {"none", "not supplied", "null", "n/a"}

    if not re.search(r"^#\s+\S+", body, re.M):
        errors.append("Main title '# ...' is missing.")

    sections = list(re.finditer(r"^##\s+(\d+)\.\s+(.+)$", body, re.M))
    indices = [int(m.group(1)) for m in sections]
    if indices != list(range(1, 9)):
        errors.append(f"Expected exactly eight numbered sections 1..8, found {indices}.")
    else:
        for i, (match, phrase) in enumerate(zip(sections, EXPECTED_SECTION_PHRASES), 1):
            if phrase.casefold() not in match.group(2).casefold():
                errors.append(f"Section {i} title does not match required structure: {match.group(2)!r}")
        if duration is not None and f"{duration}-week" not in sections[1].group(2).lower():
            errors.append(f"Section 2 heading should reflect {duration}-week duration.")

    if personalised and len(sections) == 8 and indices == list(range(1, 9)):
        strategy = body[sections[0].end():sections[1].start()]
        priorities = body[sections[7].end():]
        if not re.search(r"^### Candidate baseline and transferability\s*$", strategy, re.M):
            errors.append("Candidate sources supplied, but Section 1 lacks Candidate baseline and transferability.")
        if not re.search(r"^### Evidence-based gap analysis\s*$", strategy, re.M):
            errors.append("Candidate sources supplied, but Section 1 lacks Evidence-based gap analysis.")
        if "candidate-specific" not in priorities.casefold():
            errors.append("Candidate sources supplied, but Section 8 lacks candidate-specific priorities.")

    roadmap = ""
    if len(sections) == 8 and indices == list(range(1, 9)):
        roadmap = body[sections[1].end():sections[2].start()]

    week_matches = list(re.finditer(r"^####\s+Week\s+(\d+)\b[^\n]*$", roadmap, re.M | re.I))
    week_numbers = [int(m.group(1)) for m in week_matches]
    if duration is not None and week_numbers != list(range(1, duration + 1)):
        errors.append(f"Section 2 needs exactly Weeks 1..{duration} in order; found {week_numbers}.")

    if duration is not None and duration >= 4:
        phases = re.findall(r"^###\s+(?:Phase|Month)\s+\d+\b", roadmap, re.M | re.I)
        if not phases:
            errors.append("Roadmap has no phase or month headings.")
        if duration == 24:
            months = re.findall(r"^###\s+Month\s+(\d+)\b", roadmap, re.M | re.I)
            if months != list(map(str, range(1, 7))):
                errors.append(f"Default 24-week plan must use Month 1..6; got {months}.")

    allocated: list[float] = []
    for i, match in enumerate(week_matches):
        # Stop a week's text at the next week or any intervening phase heading.
        next_pos = week_matches[i + 1].start() if i + 1 < len(week_matches) else len(roadmap)
        week_text = roadmap[match.end():next_pos]
        phase_m = re.search(r"^###\s+(?:Phase|Month)\s+\d+\b", week_text, re.M | re.I)
        if phase_m:
            week_text = week_text[:phase_m.start()]
        parts: dict[str, float] = {}
        for category, value in re.findall(
            r"^-\s+\*\*(Theory|Practice|Design / applied judgment|Review)\s+\((\d+(?:\.\d+)?)h\):\*\*",
            week_text,
            re.M | re.I,
        ):
            parts[category.casefold()] = float(value)
        required = {c.casefold() for c in ALLOCATIONS}
        if set(parts) != required:
            errors.append(f"Week {match.group(1)} lacks numeric time bullets for: {', '.join(sorted(required - set(parts)))}")
        else:
            subtotal = sum(parts.values())
            allocated.append(subtotal)
            if weekly_hours is not None:
                if i < len(week_matches) - 1 and not nearly_equal(subtotal, weekly_hours):
                    errors.append(f"Week {match.group(1)} uses {subtotal:g}h, expected {weekly_hours:g}h.")
                if i == len(week_matches) - 1 and subtotal > weekly_hours + 1e-6:
                    errors.append(f"Final week is over budget: {subtotal:g}h > {weekly_hours:g}h.")
        if "**Deliverable:**" not in week_text or "**Done when:**" not in week_text:
            errors.append(f"Week {match.group(1)} lacks a deliverable or done-when acceptance criteria.")
        if "- [ ]" not in week_text:
            errors.append(f"Week {match.group(1)} lacks an Obsidian task checkbox.")

    if total_hours is not None and len(allocated) == len(week_matches) and not nearly_equal(sum(allocated), total_hours):
        errors.append(f"Scheduled week hours add to {sum(allocated):g}h, but frontmatter total_hours is {total_hours:g}h.")

    diagrams = re.findall(r"^```mermaid\s*\n(.*?)^```\s*$", body, re.M | re.S | re.I)
    if len(diagrams) < 3:
        errors.append(f"Need at least three Mermaid diagrams; found {len(diagrams)}.")
    pies = [d for d in diagrams if re.match(r"\s*pie\b", d)]
    if not pies:
        errors.append("Time allocation Mermaid pie chart is missing.")
    elif weekly_hours is not None:
        slices = [float(v) for v in re.findall(r'^\s*"[^"\n]+"\s*:\s*(\d+(?:\.\d+)?)\s*$', pies[0], re.M)]
        if len(slices) < 2:
            errors.append("Time allocation pie needs numeric named slices.")
        elif not nearly_equal(sum(slices), weekly_hours):
            errors.append(f"Time-allocation pie totals {sum(slices):g}h, expected {weekly_hours:g}h.")
    if sum(1 for d in diagrams if re.match(r"\s*(?:flowchart|graph)\b", d)) < 2:
        errors.append("Need two meaningful Mermaid flowcharts (learning dependencies and capstone).")

    for name in (
        "Appendix A — Books and reading companion",
        "Appendix B — Copy-ready AI tutor master prompt",
        "Appendix C — Research notes, sources and assumptions",
    ):
        if not re.search(r"^##\s+" + re.escape(name) + r"\s*$", body, re.M):
            errors.append(f"Missing required section: {name}")

    book_match = re.search(r"^## Appendix A\b([\s\S]*?)(?=^## Appendix B\b|\Z)", body, re.M)
    if book_match:
        books = book_match.group(1).lower()
        for keyword in ("top 3", "reading plan", "free", "verification"):
            if keyword not in books:
                errors.append(f"Book companion is missing {keyword!r} content.")

    prompt_match = re.search(r"^## Appendix B\b([\s\S]*?)(?=^## Appendix C\b|\Z)", body, re.M)
    if prompt_match:
        appendix = prompt_match.group(1)
        if "````text" not in appendix and "````markdown" not in appendix:
            errors.append("Copy-ready master prompt should use a four-backtick code fence.")
        else:
            prompt = appendix.split("````", 2)[1]
            found_weeks = {int(n) for n in re.findall(r"\bWeek\s+(\d+)\b", prompt, re.I)}
            if duration is not None and not set(range(1, duration + 1)).issubset(found_weeks):
                errors.append("The embedded master prompt omits one or more weeks of the roadmap.")
            if duration is not None and weekly_hours is not None:
                if not re.search(rf"\b{duration}\s+weeks\b", prompt, re.I):
                    errors.append("The master prompt does not state the actual number of weeks.")
                if not re.search(rf"\b{weekly_hours:g}\s+hours?\b", prompt, re.I):
                    errors.append("The master prompt does not state actual hours per week.")
            if personalised and "MY BACKGROUND AND EVIDENCE" not in prompt:
                errors.append("Personalised master prompt needs MY BACKGROUND AND EVIDENCE.")
            if len(prompt.split()) < max(230, (duration or 0) * 28):
                errors.append("Embedded master prompt seems too short to be self-contained.")
            for phrase in ("see attached", "see the curriculum file", "as we discussed earlier"):
                if phrase in prompt.lower():
                    errors.append(f"Master prompt may depend on external context: {phrase!r}.")

    research_match = re.search(r"^## Appendix C\b([\s\S]*)", body, re.M)
    if research_match:
        notes = research_match.group(1).lower()
        if personalised and not re.search(r"^### Candidate source ledger\s*$", research_match.group(1), re.M):
            errors.append("Candidate sources supplied, but Appendix C lacks Candidate source ledger.")
        if "source" not in notes or "assumption" not in notes:
            errors.append("Appendix C must record sources and assumptions/limitations.")

    return errors


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python validate_curriculum.py <obsidian.md or containing directory>", file=sys.stderr)
        return 2
    errors = check(Path(sys.argv[1]))
    if errors:
        for error in errors:
            print("FAIL:", error)
        return 1
    print("PASS: Obsidian note structure, duration, weekly-hour arithmetic, diagrams, candidate context (if supplied) and appendices")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
