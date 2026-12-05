"""Deterministic projection of one draft plan version into the eight-section plan document.

IDD §7.1 and Engine Spec §12 fix the curriculum document as eight sections in order plus three
appendices (A the book companion, B the self-contained tutor master prompt, C sources and
assumptions). plan §7.2 keeps that document *beside* the frozen `PlanVersion` rather than inside it,
so the plan record a learner approves never changes shape when the rendering improves, and ADR-012
makes the one projection the web roadmap and the export both read.

What this module renders, and what it deliberately does not
----------------------------------------------------------
`build_plan_document` is the part I2.03 needs to return a `PlanGenerationResult`: it derives the
sections a plan version can already support from its own records — the objective table with each
objective's target, observable action, depth and coverage, the weekly roadmap with each week's
capacity and scheduled minutes, the activities whose declared type is a portfolio project, a
certification or an interview rehearsal, the resource references the activities name, the progress
checklist and the priority reasons in week order. Every table cell, bullet and count is computed
from the plan and the objectives it targets, so two processes that hold the same plan render the
same text and the same `content_hash`.

The parts of the document that need a source this card does not have are stated as absent rather
than invented: a section without a planner narrative says so, the book companion and the tutor
master prompt are recorded as not present in this version, and no numeric claim about the learner's
ability appears anywhere. I2.05 extends this projection with the narrative insertion rules, the book
companion, the master prompt and the export's Mermaid diagrams; it owns the same file and the same
`PlanDocument`, so the renderer changes in one place.

Purity and safety
-----------------
The projection reads no clock, no file, no store and no model: the plan, the objectives it targets,
the narratives and the assumptions are its whole input, and the plan is the authoritative source of
placement. Narrative text is already validated plain prose (I2.02 refuses markup), so it is
inserted as one paragraph and never parsed. A record value placed in a table cell or bullet is
collapsed to one line and its pipes are escaped, so text the planner wrote cannot change the
document's structure.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Final

from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanAppendix,
    PlanAppendixContent,
    PlanDocument,
    PlanNarrative,
    PlanSection,
    PlanSectionContent,
    PlanVersion,
    PlanWeek,
)

#: Sentence a section carries when the planner supplied no narrative for it.
#:
#: IDD §7.1 requires narrative commentary and I2.02 forbids inventing it, so an absent narrative is
#: marked honestly instead of being filled with generated text.
ABSENT_NARRATIVE: Final[str] = (
    "_The planner supplied no narrative for this section; the content above is derived from the "
    "plan records only._"
)

#: Sentence an appendix carries when this plan version records nothing for it.
ABSENT_APPENDIX: Final[str] = "_This plan version records no {appendix}; nothing is invented here._"

#: Title of the rendered document, which every section sits under.
DOCUMENT_TITLE: Final[str] = "# Preparation plan"

#: Activity types whose activities are grouped into the portfolio-project section.
#:
#: The activity type is an unenumerated documented string (I2-01 owns the vocabulary), so the match
#: is a case-folded token test rather than a closed enum: an activity the planner types as `project`
#: or `portfolio-project` is listed there, and a plan with none says so.
PROJECT_TOKENS: Final[tuple[str, ...]] = ("project", "portfolio")

#: Activity types whose activities are grouped into the certification-strategy section.
CERTIFICATION_TOKENS: Final[tuple[str, ...]] = ("cert", "certification", "exam")

#: Activity types whose activities are grouped into the interview-preparation section.
INTERVIEW_TOKENS: Final[tuple[str, ...]] = ("interview", "mock", "rehearsal")

#: Renderer of one named section, given the plan version being projected.
type SectionBody = Callable[[PlanVersion], str]

#: One-based number of the first entry in a rendered ordered list.
FIRST_POSITION: Final[int] = 1


def build_plan_document(
    plan: PlanVersion,
    *,
    objectives: Sequence[LearningObjective] = (),
    narratives: Sequence[PlanNarrative] = (),
    assumptions: Sequence[str] = (),
) -> PlanDocument:
    """Render the eight-section document of one plan version, deterministically.

    Args:
        plan: Draft or approved plan version to project. It is the only authoritative source of
            placement, capacities and coverage.
        objectives: The objective records the plan targets, keyed by `LearningObjective.id`. One
            that names an objective the plan does not declare is ignored here, because
            `PlanVersion` already fixes the declared set.
        narratives: The planner's validated plain-text commentary, at most one per section. A
            section without one is marked absent; the text is never parsed or reformatted.
        assumptions: The planner's stated assumptions, inserted into Appendix C in the order the
            proposal states them.

    Returns:
        The projection whose `content_hash` is the SHA-256 of its own Markdown, so a re-render is
        comparable and a changed document cannot be shown under an approved version.

    Raises:
        ValueError: If `narratives` names one section twice. I2.02's gate already refuses a repeated
            section, and a projection cannot choose between two paragraphs for one heading.
    """
    narrative_by_section = _narrative_index(narratives)
    objective_by_id = _objective_index(objectives)
    sections = tuple(
        PlanSectionContent(
            section=section,
            markdown=_render_section(
                plan, section, narrative_by_section.get(section), objective_by_id
            ),
            narrative=narrative_by_section.get(section),
        )
        for section in PlanSection
    )
    appendices = tuple(
        PlanAppendixContent(
            appendix=appendix, markdown=_render_appendix(plan, appendix, assumptions)
        )
        for appendix in PlanAppendix
    )
    markdown = _assemble(plan, sections, appendices)
    return PlanDocument(
        plan_id=plan.id,
        plan_version=plan.version,
        markdown=markdown,
        sections=sections,
        appendices=appendices,
        content_hash=content_hash_of(markdown),
    )


def _narrative_index(narratives: Sequence[PlanNarrative]) -> Mapping[PlanSection, str]:
    """Index the planner's narratives by section and refuse an ambiguous pair.

    Args:
        narratives: Narratives the proposal carried, in declaration order.

    Returns:
        A read-only map from section to the one paragraph written for it.

    Raises:
        ValueError: If one section is given two narratives, which no heading could render.
    """
    index: dict[PlanSection, str] = {}
    for narrative in narratives:
        if narrative.section in index:
            raise ValueError(
                f"section {narrative.section.value} carries two narratives; the projection renders "
                "one paragraph per heading, so the document would be ambiguous."
            )
        index[narrative.section] = narrative.text
    return index


def _objective_index(objectives: Sequence[LearningObjective]) -> Mapping[str, LearningObjective]:
    """Index the objective records the plan targets by their canonical identifier.

    Args:
        objectives: Objective records supplied by the caller, in any order.

    Returns:
        A read-only map from identifier to record. A repeated identifier keeps the first record:
        `PlanVersion` already refuses a repeated declared objective, so a duplicate here is a
        caller defect this projection does not need to re-report.
    """
    index: dict[str, LearningObjective] = {}
    for objective in objectives:
        index.setdefault(objective.id, objective)
    return index


def _activities(plan: PlanVersion) -> tuple[Activity, ...]:
    """Return every scheduled activity in plan order.

    Args:
        plan: Plan version to flatten.

    Returns:
        The activities of week one first, each week's own order preserved.
    """
    return tuple(activity for week in plan.weeks for activity in week.activities)


def _covered_objective_ids(plan: PlanVersion) -> tuple[str, ...]:
    """Return the objectives some scheduled activity advances, in plan order.

    Args:
        plan: Plan version whose weeks are inspected.

    Returns:
        The covered objective identifiers, first-seen order, without repeats.
    """
    seen: dict[str, None] = {}
    for activity in _activities(plan):
        for identifier in activity.objective_ids:
            seen.setdefault(identifier, None)
    return tuple(seen)


def _render_section(
    plan: PlanVersion,
    section: PlanSection,
    narrative: str | None,
    objectives: Mapping[str, LearningObjective],
) -> str:
    """Render one named section from the plan's records.

    Args:
        plan: Plan version being projected.
        section: Section to render, which selects the derived body.
        narrative: The planner's paragraph for this section, or `None` when it supplied none.
        objectives: Objective records the plan targets, by identifier.

    Returns:
        The section body: derived Markdown followed by the narrative or the absent-narrative line.
    """
    body = (
        _preparation_strategy(plan, objectives)
        if section is PlanSection.PREPARATION_STRATEGY
        else _SECTION_BODIES[section](plan)
    )
    return f"{body}\n\n{narrative if narrative is not None else ABSENT_NARRATIVE}"


def _render_appendix(plan: PlanVersion, appendix: PlanAppendix, assumptions: Sequence[str]) -> str:
    """Render one named appendix from the plan's records.

    Args:
        plan: Plan version being projected.
        appendix: Appendix to render, which selects the derived body.
        assumptions: Assumptions to list in Appendix C.

    Returns:
        The appendix body. An appendix whose source records do not exist yet states that plainly.
    """
    if appendix is PlanAppendix.BOOK_COMPANION:
        return ABSENT_APPENDIX.format(appendix="book companion (Appendix A)")
    if appendix is PlanAppendix.MASTER_PROMPT:
        return ABSENT_APPENDIX.format(
            appendix="standalone anonymised tutor master prompt (Appendix B)"
        )
    return _sources_and_assumptions(plan, assumptions)


def _preparation_strategy(plan: PlanVersion, objectives: Mapping[str, LearningObjective]) -> str:
    """Render the objective table and the plan's coverage statement.

    Args:
        plan: Plan version being projected.
        objectives: Objective records the plan targets, by identifier; a target without one renders
            only its identifier and coverage, because the projection never invents an action.

    Returns:
        Section one's derived Markdown.
    """
    covered = set(_covered_objective_ids(plan))
    rows = [
        "| Objective | Target | Observable action | Depth | Essential | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for identifier in plan.objective_ids:
        objective = objectives.get(identifier)
        rows.append(
            "| `{objective}` | {target} | {action} | {depth} | {essential} | {status} |".format(
                objective=identifier,
                target="—" if objective is None else f"`{objective.target_id}`",
                action="—" if objective is None else _cell(objective.observable_action),
                depth="—"
                if objective is None or objective.depth is None
                else _cell(objective.depth),
                essential="—" if objective is None else ("yes" if objective.essential else "no"),
                status="covered" if identifier in covered else "not covered",
            )
        )
    uncovered = [
        f"- `{entry.objective_id}` — {_cell(entry.reason)}" for entry in plan.uncovered_objectives
    ]
    coverage = (
        "Every declared objective is advanced by at least one scheduled activity."
        if not uncovered
        else "The plan declares these objectives uncovered, with a reason:\n\n"
        + "\n".join(uncovered)
    )
    return (
        "## 1. Preparation strategy\n\n"
        "The plan targets the objectives below. Each one names what the learner demonstrably does; "
        "a status of `covered` means a scheduled activity advances it.\n\n"
        + "\n".join(rows)
        + "\n\n"
        + coverage
    )


def _weekly_roadmap(plan: PlanVersion) -> str:
    """Render the weekly roadmap with each week's capacity and scheduled minutes.

    Args:
        plan: Plan version being projected.

    Returns:
        Section two's derived Markdown.
    """
    blocks: list[str] = [
        "## 2. Weekly roadmap",
        "",
        "| Week | Capacity (minutes) | Scheduled (minutes) | Activities |",
        "| --- | --- | --- | --- |",
    ]
    for week, capacity in zip(plan.weeks, plan.week_capacity_minutes, strict=True):
        blocks.append(
            f"| {week.week} | {capacity} | {_scheduled_minutes(week)} | {len(week.activities)} |"
        )
    blocks.extend(
        [
            "",
            f"Total scheduled minutes: {_total_minutes(plan)}.",
            "",
            "### Work sequence",
            "",
        ]
    )
    for week in plan.weeks:
        blocks.append(f"#### Week {week.week}")
        blocks.append("")
        blocks.extend(_activity_lines(week))
        blocks.append("")
    return "\n".join(blocks).rstrip()


def _portfolio_project(plan: PlanVersion) -> str:
    """Render the activities the planner declared as portfolio or project work.

    Args:
        plan: Plan version being projected.

    Returns:
        Section three's derived Markdown, or an honest statement that the plan declares none.
    """
    return _typed_section("## 3. Main portfolio project", plan, PROJECT_TOKENS, "project")


def _certification_strategy(plan: PlanVersion) -> str:
    """Render the activities the planner declared as certification or exam work.

    Args:
        plan: Plan version being projected.

    Returns:
        Section four's derived Markdown, or an honest statement that the plan declares none.
    """
    return _typed_section(
        "## 4. Certification strategy", plan, CERTIFICATION_TOKENS, "certification"
    )


def _essential_resources(plan: PlanVersion) -> str:
    """Render the resource identifiers the scheduled activities name.

    Args:
        plan: Plan version being projected.

    Returns:
        Section five's derived Markdown. A draft that resolved no resource states that plainly
        rather than listing a source nothing selected.
    """
    resources = sorted(
        {identifier for activity in _activities(plan) for identifier in activity.resource_ids}
    )
    if not resources:
        return (
            "## 5. Essential learning resources\n\n"
            "This draft names no resolved resource. A source pack is selected per activity when "
            "the plan is worked through, and an activity without a pack is delivered in limited "
            "mode rather than with an invented citation."
        )
    listed = "\n".join(f"- `{identifier}`" for identifier in resources)
    return f"## 5. Essential learning resources\n\n{listed}"


def _interview_preparation(plan: PlanVersion) -> str:
    """Render the activities the planner declared as interview rehearsal.

    Args:
        plan: Plan version being projected.

    Returns:
        Section six's derived Markdown, or an honest statement that the plan declares none.
    """
    return _typed_section(
        "## 6. Interview preparation", plan, INTERVIEW_TOKENS, "interview rehearsal"
    )


def _progress_tracking(plan: PlanVersion) -> str:
    """Render the per-activity checklist the learner marks off.

    Args:
        plan: Plan version being projected.

    Returns:
        Section seven's derived Markdown.
    """
    lines = ["## 7. Progress tracking", "", "Every activity is one checkable item:", ""]
    for week in plan.weeks:
        for activity in week.activities:
            lines.append(
                f"- [ ] Week {week.week} — {_cell(activity.title)} ({activity.minutes} min)"
            )
    lines.extend(
        [
            "",
            "Submission and assessment are separate steps: a checked box records work done, never "
            "mastery.",
        ]
    )
    return "\n".join(lines)


def _personalised_priorities(plan: PlanVersion) -> str:
    """Render the priority reason of every activity in the order the learner works through them.

    Args:
        plan: Plan version being projected.

    Returns:
        Section eight's derived Markdown.
    """
    lines = [
        "## 8. Personalised priorities",
        "",
        "Each activity records why it holds its place, so the priority stays reviewable:",
        "",
    ]
    for position, activity in enumerate(_activities(plan), start=FIRST_POSITION):
        lines.append(
            f"{position}. **{_cell(activity.title)}** ({activity.minutes} min) — "
            f"{_cell(activity.rationale)}"
        )
    return "\n".join(lines)


#: Renderer of each named section, in the frozen order `PlanSection` declares.
#:
#: Section one is dispatched separately because it also reads the objective records; every other
#: section derives from the plan version alone.
_SECTION_BODIES: Final[Mapping[PlanSection, SectionBody]] = {
    PlanSection.PREPARATION_STRATEGY: lambda plan: _preparation_strategy(plan, {}),
    PlanSection.WEEKLY_ROADMAP: _weekly_roadmap,
    PlanSection.PORTFOLIO_PROJECT: _portfolio_project,
    PlanSection.CERTIFICATION_STRATEGY: _certification_strategy,
    PlanSection.ESSENTIAL_RESOURCES: _essential_resources,
    PlanSection.INTERVIEW_PREPARATION: _interview_preparation,
    PlanSection.PROGRESS_TRACKING: _progress_tracking,
    PlanSection.PERSONALISED_PRIORITIES: _personalised_priorities,
}


def _typed_section(heading: str, plan: PlanVersion, tokens: Sequence[str], noun: str) -> str:
    """Render every activity whose declared type carries one of the section's tokens.

    Args:
        heading: Markdown heading of the section, including its number.
        plan: Plan version being projected.
        tokens: Case-folded substrings that select an activity type for this section.
        noun: What the section calls such an activity, used in the absent case.

    Returns:
        The section body: a bullet per matching activity, or one sentence stating the plan declares
        none. Nothing is inferred from a title or a deliverable.
    """
    matched = [
        (week, activity)
        for week in plan.weeks
        for activity in week.activities
        if _typed_as(activity, tokens)
    ]
    if not matched:
        return (
            f"{heading}\n\n"
            f"This plan version declares no activity of type `{noun}`; the section is present "
            "because IDD §7.1 fixes its place, and it is left empty rather than filled."
        )
    lines = [heading, ""]
    for week, activity in matched:
        lines.append(
            f"- Week {week.week}: **{_cell(activity.title)}** ({activity.minutes} min) — "
            f"{_cell(activity.deliverable)}"
        )
    return "\n".join(lines)


def _typed_as(activity: Activity, tokens: Sequence[str]) -> bool:
    """Report whether an activity's declared type carries one of the section's tokens.

    Args:
        activity: Activity whose `activity_type` is tested.
        tokens: Case-folded substrings to look for.

    Returns:
        True when the case-folded type contains one of the tokens. The type is an unenumerated
        documented string, so this is a documented match rather than a closed classification.
    """
    declared = activity.activity_type.casefold()
    return any(token in declared for token in tokens)


def _activity_lines(week: PlanWeek) -> list[str]:
    """Render one week's activities as the learner's work sequence.

    Args:
        week: Week to render.

    Returns:
        One Markdown bullet per activity, with its minutes, deliverable and prerequisites.
    """
    if not week.activities:
        return ["No activity is scheduled in this week."]
    lines: list[str] = []
    for activity in week.activities:
        line = (
            f"- **{_cell(activity.title)}** ({activity.minutes} min) — "
            f"{_cell(activity.deliverable)}"
        )
        if activity.depends_on:
            line += " After: " + ", ".join(f"`{identifier}`" for identifier in activity.depends_on)
        lines.append(line)
    return lines


def _scheduled_minutes(week: PlanWeek) -> int:
    """Return the exact minutes one week schedules.

    Args:
        week: Week to sum.

    Returns:
        The sum of the week's activity minutes, in integers.
    """
    return sum(activity.minutes for activity in week.activities)


def _total_minutes(plan: PlanVersion) -> int:
    """Return the exact minutes the whole plan schedules.

    Args:
        plan: Plan version to sum.

    Returns:
        The sum of every scheduled activity's minutes, in integers.
    """
    return sum(_scheduled_minutes(week) for week in plan.weeks)


def _sources_and_assumptions(plan: PlanVersion, assumptions: Sequence[str]) -> str:
    """Render Appendix C: the frozen input versions and the planner's stated assumptions.

    Args:
        plan: Plan version whose pinned input versions are listed.
        assumptions: Assumptions the proposal stated, in its own order.

    Returns:
        The appendix body. An assumption-free plan says so rather than implying one was made.
    """
    lines = [
        "## Appendix C. Sources and assumptions",
        "",
        "Frozen planning inputs this version records:",
        "",
        "| Input | Version |",
        "| --- | --- |",
    ]
    lines.extend(f"| `{entry.kind.value}` | {entry.version} |" for entry in plan.input_versions)
    lines.extend(["", "Assumptions the plan relies on:", ""])
    if assumptions:
        lines.extend(f"- {_cell(assumption)}" for assumption in assumptions)
    else:
        lines.append("The planner stated no assumption for this version.")
    return "\n".join(lines)


def _assemble(
    plan: PlanVersion,
    sections: Sequence[PlanSectionContent],
    appendices: Sequence[PlanAppendixContent],
) -> str:
    """Join the rendered sections and appendices into the document's one Markdown text.

    Args:
        plan: Plan version being projected, named in the header with its own counts.
        sections: Rendered sections in their frozen order.
        appendices: Rendered appendices in their frozen order.

    Returns:
        The complete document text whose digest becomes `content_hash`.
    """
    weeks = len(plan.weeks)
    blocks = [
        DOCUMENT_TITLE,
        "",
        f"Plan `{plan.id}` version {plan.version}, approval state `{plan.approval_state.value}`. "
        f"{_total_minutes(plan)} scheduled minutes across {weeks} study "
        f"{'week' if weeks == 1 else 'weeks'}, capacity {sum(plan.week_capacity_minutes)} minutes.",
    ]
    blocks.extend(entry.markdown for entry in sections)
    blocks.extend(entry.markdown for entry in appendices)
    return "\n\n".join(blocks).rstrip() + "\n"


def _cell(text: str) -> str:
    """Make one record value safe to place in a Markdown table cell or bullet.

    Args:
        text: Record text, for example a deliverable, a title or a deferral reason.

    Returns:
        The text with runs of whitespace collapsed to one space and every pipe escaped, so a value
        the planner wrote cannot change the table's structure or start a new block.
    """
    return " ".join(text.split()).replace("|", "\\|")
