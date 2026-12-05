"""Deterministic projection of one plan version into the eight-section plan document.

IDD §7.1 and Engine Spec §12 fix the curriculum document as eight sections in order plus three
appendices (A the book companion, B the self-contained tutor master prompt, C sources and
assumptions). plan §7.2 keeps that document *beside* the frozen `PlanVersion` rather than inside it,
so the plan record a learner approves never changes shape when the rendering improves, and ADR-012
makes the one projection the web roadmap and the export both read.

What this module derives, and from what
---------------------------------------
`build_plan_document` renders all eight sections and all three appendices in one pass and returns
both the section bodies and the complete Markdown, so no second renderer can make the export
disagree with the web view:

* Section 1 lists the plan's objectives with their target, observable action, depth, essential
  flag and coverage, and states every uncovered objective with the reason the plan recorded.
* Section 2 is the weekly roadmap: one row per study week with the plan version's own capacity and
  the exact minutes that week schedules, the plan's total, the scheduler's prerequisite order, the
  per-week work sequence, and the dependency and time-allocation diagrams.
* Sections 3, 4 and 6 group the activities the planner typed as project, certification or interview
  work; section 5 lists the resources those activities name; section 7 is the progress checklist;
  section 8 states each activity's recorded priority reason.
* Appendix A states honestly that this plan version carries no book companion. Appendix B is a
  copy-ready tutor prompt assembled from this plan's own records — the schedule, every week's
  activities and deliverables, the capstone, the resources and the objective criteria — never from
  model prose. Appendix C records the frozen input versions and the planner's stated assumptions.

Diagrams are inert text. Each one is a fenced `mermaid` block whose first body line is a stable
`%% id:` comment, and every record value placed in a label is entity-escaped so a title cannot close
a quoted label, a node shape or the fence. Outside the fences, a record value is collapsed to one
line, its pipes are escaped and its angle brackets become entities, so text the planner wrote cannot
add a column, a heading or a tag. A derived document therefore carries no executable instruction and
no raw HTML: ADR-006 renders Markdown through a sanitiser and treats Mermaid as untrusted text with
its fallback.

Narratives and absent narratives
--------------------------------
The planner's commentary is the only model prose in the document. `PlainProse` and I2.02's gate
already refuse a line break and Markdown markup, so a narrative is inserted verbatim as one
paragraph and never parsed, reformatted or trimmed. A section the planner wrote nothing for carries
`ABSENT_NARRATIVE`, which says plainly that the narrative was not provided. No section is padded
with generated text: Engine Spec §12 requires an unavailable part to be shown honestly.

Persistence
-----------
`persist_plan_document` renders one version and files it through `PlanDocumentStore` under
`(plan_id, version)`, the key `plan_documents` holds the projection under, so the export and the web
read the same rows rather than re-rendering. The port's SQLite implementation, including the
`narratives` column and an injected `created_at`, belongs to the card that mounts the operation
(X.10), like `PlanDraftCommitter` and `PlanApprovalStore`. A stored document version is immutable: a
later render that would change its bytes is refused, because the bytes a learner reviewed cannot
change under a version they approved.

Purity and determinism
----------------------
The projection reads no clock, no file, no store and no model: the plan, the objectives it targets,
the narratives and the assumptions are its whole input. Every collection it renders is either taken
in plan order or sorted by identifier, and the `content_hash` is the SHA-256 of the document's own
Markdown, so two processes holding the same records render the same bytes and a changed document
cannot be shown under an unchanged version.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from heapq import heapify, heappop, heappush
from typing import Final, Protocol

from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import ActivityId, PlanId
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
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import ConflictFailure

#: Sentence a section carries when the planner supplied no narrative for it.
#:
#: IDD §7.1 requires narrative commentary and I2.02 forbids inventing it, so an absent narrative is
#: marked honestly instead of being filled with generated text.
ABSENT_NARRATIVE: Final[str] = (
    "_This section's narrative was not provided by the planner; the content above is derived from "
    "the plan records only._"
)

#: Sentence an appendix carries when this plan version records nothing for it.
ABSENT_APPENDIX: Final[str] = "_This plan version records no {appendix}; nothing is invented here._"

#: Title of the rendered document, which every section sits under.
DOCUMENT_TITLE: Final[str] = "# Preparation plan"

#: Stable identifier of the activity-dependency diagram (Engine Spec §12 "curriculum dependencies").
DEPENDENCIES_DIAGRAM_ID: Final[str] = "plan-dependencies"

#: Stable identifier of the weekly time-allocation diagram (Engine Spec §12 "weekly time
#: allocation").
TIME_ALLOCATION_DIAGRAM_ID: Final[str] = "plan-time-allocation"

#: Stable identifier of the capstone-architecture diagram (Engine Spec §12 "capstone
#: architecture").
CAPSTONE_DIAGRAM_ID: Final[str] = "plan-capstone"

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

#: Characters a Mermaid label cannot carry literally, with the Mermaid entity that replaces each.
#:
#: A quote would close the quoted label, a bracket would close the node shape, a backtick could
#: close the fence and a hash could begin an entity the label did not intend. The pairs are an
#: ordered tuple rather than a mapping so the escape is applied identically on every render, and
#: `#` is first so an entity a record already contains cannot be mistaken for a rendered one.
_MERMAID_ESCAPES: Final[tuple[tuple[str, str], ...]] = (
    ("#", "#35;"),
    ('"', "#quot;"),
    ("`", "#96;"),
    ("[", "#91;"),
    ("]", "#93;"),
    ("{", "#123;"),
    ("}", "#125;"),
    ("|", "#124;"),
    ("<", "#60;"),
    (">", "#62;"),
)

#: One scheduled activity with the one-based week it is placed in.
type ActivityPlacement = tuple[int, Activity]

#: Renderer of one named section, given the plan view built once per projection.
type SectionBody = Callable[["_Projection"], str]

#: One-based number of the first entry in a rendered ordered list.
FIRST_POSITION: Final[int] = 1

#: Fixed instructions the tutor prompt carries after this version's records (Engine Spec §12
#: "embed source-selection and grounding instructions in the master prompt").
TEACHING_LOOP: Final[tuple[str, ...]] = (
    "Teach one idea, show one focused example, assign practice and wait for my attempt before "
    "showing a solution.",
    "Score each attempt against the criteria above, explain the trade-offs and adapt the "
    "difficulty to what the attempt showed.",
    "Use only the resources and objectives above, and say plainly when something is not covered "
    "rather than inventing a source or a fact.",
    "Never claim a test, a command or a check ran unless its output is shown.",
)

#: Fixed checkpoint template the tutor prompt asks the learner to paste into a later conversation.
PROGRESS_CHECKPOINT: Final[str] = (
    "Week: / Activity: / What I attempted: / Evidence I produced: / Result: / Blockers: / "
    "Next action:"
)

#: Closing instruction the tutor prompt carries, so the prompt starts teaching instead of repeating
#: the roadmap (reference master-prompt-contract.md).
PROMPT_START: Final[str] = (
    "Start Week 1, Lesson 1 now. Teach the first lesson and do not repeat this roadmap."
)


class PlanDocumentStore(Protocol):
    """The scoped read and write of one rendered plan document (X.10 implements SQLite).

    Two methods, keyed by `(plan_id, version)` — the key `plan_documents` files the projection
    under (plan §7.2) — so the export and the web view of one plan version read the same bytes. The
    protocol lives here rather than in `ports/store.py` for the reason `PlanDraftCommitter` does:
    the store port is the generic record surface, while this row is one plan version's derived
    document with its narratives and hash, written beside the plan rather than inside it.

    A stored document version is immutable. `store_document` returns the stored document when an
    identical one is already filed under the key, and raises `ConflictFailure` (`STALE_VERSION`)
    when a different one is: the comparison and the insert happen inside the adapter's own
    transaction, because two renderers racing on one version must not replace the bytes a reader
    already saw. `stored_document` filters on the caller's `Scope`, so a foreign plan or journey is
    the same `NotFoundFailure` an equivalent read raises (D-06).
    """

    def stored_document(
        self, scope: Scope, plan_id: PlanId, version: RecordVersion
    ) -> PlanDocument | None:
        """Read the document filed for one exact plan version, if any.

        Args:
            scope: Owner and optional journey the plan belongs to; the lookup is filtered on it.
            plan_id: `plan:<uuid7>` identifier the document projects.
            version: Exact plan version to read. It is never "the current version", because the
                document a reader asks for is the one rendered for a version they reviewed.

        Returns:
            The stored document with its sections, appendices and content hash, or `None` when this
            version has no document in the scope yet.

        Raises:
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the stored row no longer decodes as a `PlanDocument`, or its
                content hash disagrees with the Markdown it carries.
        """
        ...

    def store_document(self, scope: Scope, document: PlanDocument) -> PlanDocument:
        """File one rendered document under its plan version, idempotently.

        The adapter writes the row's scope columns from `scope`, never from the document, and takes
        `created_at` from its own injected clock: the projection carries no clock, so the timestamp
        cannot make two renders of one version differ. The `narratives` column holds the section
        narratives the document carries, in canonical section order, so a reader can list the
        planner's commentary without parsing Markdown.

        Args:
            scope: Owner and optional journey the plan version belongs to.
            document: Rendered document naming its own `plan_id` and `plan_version`.

        Returns:
            The stored document, or the identical document already filed under this key. A replay
            writes nothing.

        Raises:
            ConflictFailure: `STALE_VERSION` if this key already holds a document with a different
                content hash. A stored version is never rewritten, because the export and the web
                already read the bytes it would replace.
            NotFoundFailure: If the scope names a journey this owner does not have.
            InvalidDocumentFailure: If the document fails its own contract on the way in.
        """
        ...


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
            section without one is marked absent; the text is inserted verbatim.
        assumptions: The planner's stated assumptions, inserted into Appendix C in the order the
            proposal states them.

    Returns:
        The projection whose `content_hash` is the SHA-256 of its own Markdown, so a re-render is
        comparable and a changed document cannot be shown under an approved version. The same call
        produces the complete Markdown and the structured sections and appendices, so the export and
        the web view cannot diverge.

    Raises:
        ValueError: If `narratives` names one section twice, if two scheduled activities share an
            identifier, or if the plan's activity dependencies contain a cycle. Each case makes one
            paragraph per heading or one prerequisite order ambiguous, and I2.02's gate and the
            scheduler already refuse them, so a plan built by hand is the only way here.
    """
    narrative_by_section = _narrative_index(narratives)
    view = _Projection(
        plan=plan,
        objectives=_objective_index(objectives),
        ordered=_prerequisite_order(plan),
    )
    sections = tuple(
        PlanSectionContent(
            section=section,
            markdown=_render_section(view, section, narrative_by_section.get(section)),
            narrative=narrative_by_section.get(section),
        )
        for section in PlanSection
    )
    appendices = tuple(
        PlanAppendixContent(
            appendix=appendix, markdown=_render_appendix(view, appendix, assumptions)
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


def persist_plan_document(
    store: PlanDocumentStore,
    scope: Scope,
    plan: PlanVersion,
    *,
    objectives: Sequence[LearningObjective] = (),
    narratives: Sequence[PlanNarrative] = (),
    assumptions: Sequence[str] = (),
) -> PlanDocument:
    """Render one plan version and file the document under its own plan id and version.

    The document is rendered once, by `build_plan_document`, and that rending is what storage keeps:
    a reader of the export and a reader of the web view then holds the same Markdown, sections and
    hash for the version, and neither re-renders a different document. A version whose stored bytes
    differ from this render is refused rather than overwritten, because a stored document is what a
    learner already read.

    Args:
        store: Scoped plan-document port; X.10 provides its SQLite implementation.
        scope: Owner and journey the plan version belongs to; the store filters on it.
        plan: Plan version to render and file.
        objectives: Objective records the plan targets, as `build_plan_document` reads them.
        narratives: The planner's validated plain-text commentary, at most one per section.
        assumptions: The planner's stated assumptions for Appendix C.

    Returns:
        The document the store holds for this version: the one just committed, or the identical one
        already filed. It carries the content hash of its own Markdown.

    Raises:
        ConflictFailure: `STALE_VERSION` when storage already holds a different document for this
            plan version, with nothing written. The read here reports the refusal early; the store
            repeats the comparison inside its own transaction, which is the one that guarantees it.
        ValueError: If the projection itself refuses the plan, as `build_plan_document` documents.
    """
    document = build_plan_document(
        plan, objectives=objectives, narratives=narratives, assumptions=assumptions
    )
    stored = store.stored_document(scope, plan.id, plan.version)
    if stored is not None and stored.content_hash != document.content_hash:
        raise ConflictFailure(
            ErrorCode.STALE_VERSION,
            f"plan {plan.id} version {plan.version} already has a stored document with different "
            "content; a rendered document cannot change under a version a learner already read "
            "(Engine Spec §12 'Deterministic rendering from approved records').",
            details={"record_id": plan.id, "field": "content_hash"},
        )
    return store.store_document(scope, document)


@dataclass(frozen=True, slots=True)
class _Projection:
    """The records one render pass reads, indexed once.

    Attributes:
        plan: Plan version being projected, the authoritative source of placement and capacity.
        objectives: Objective records the plan targets, by canonical identifier.
        ordered: Every scheduled activity in an order its prerequisite edges allow, with the week it
            is placed in.
    """

    plan: PlanVersion
    objectives: Mapping[str, LearningObjective]
    ordered: tuple[ActivityPlacement, ...]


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


def _scheduled_placements(plan: PlanVersion) -> tuple[ActivityPlacement, ...]:
    """Return every scheduled activity with its week, in the plan's recorded order.

    Args:
        plan: Plan version to flatten.

    Returns:
        Week one's activities first, each week's own order preserved.

    Raises:
        ValueError: If two activities share an identifier, which would make the prerequisite order
            and both diagrams name one activity twice.
    """
    placements = tuple((week.week, activity) for week in plan.weeks for activity in week.activities)
    identifiers = [activity.id for _, activity in placements]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError(
            "the plan schedules one activity per identifier; a repeated identifier would make the "
            "prerequisite order and every derived diagram ambiguous (Engine Spec §5.2)."
        )
    return placements


def _prerequisite_order(plan: PlanVersion) -> tuple[ActivityPlacement, ...]:
    """Order every scheduled activity so each prerequisite precedes its dependants.

    Kahn's algorithm with a heap ready set ranked by `(week, position in week)`. A plan the
    scheduler produced is already in that order, so the rendered order is the scheduler's
    topological order; a plan built by hand is ordered by its recorded prerequisite edges instead of
    being trusted.

    Args:
        plan: Plan version whose activity dependencies are ordered.

    Returns:
        Every scheduled activity once, prerequisites first. A prerequisite the plan does not
        schedule cannot be ordered and is left out; `_unscheduled_prerequisites` reports it.

    Raises:
        ValueError: If two activities share an identifier, or if the dependency edges form a cycle.
            Neither order can exist, so the document must not claim one.
    """
    placements = _scheduled_placements(plan)
    rank = {activity.id: (week, position) for position, (week, activity) in enumerate(placements)}
    scheduled = set(rank)
    requirements = {
        activity.id: tuple(
            identifier for identifier in activity.depends_on if identifier in scheduled
        )
        for _, activity in placements
    }
    successors: dict[ActivityId, list[ActivityId]] = {identifier: [] for identifier in requirements}
    indegree = {identifier: len(requires) for identifier, requires in requirements.items()}
    for identifier, requires in requirements.items():
        for prerequisite in requires:
            successors[prerequisite].append(identifier)
    ready = [
        (*rank[identifier], identifier) for identifier, degree in indegree.items() if degree == 0
    ]
    heapify(ready)
    activity_by_id = {activity.id: activity for _, activity in placements}
    ordered: list[ActivityPlacement] = []
    while ready:
        week, _, identifier = heappop(ready)
        ordered.append((week, activity_by_id[identifier]))
        for successor in successors[identifier]:
            indegree[successor] -= 1
            if indegree[successor] == 0:
                heappush(ready, (*rank[successor], successor))
    if len(ordered) != len(placements):
        unresolved = ", ".join(
            sorted(identifier for identifier, degree in indegree.items() if degree > 0)
        )
        raise ValueError(
            f"the plan's activity dependencies contain a cycle ({unresolved}); no activity in a "
            "cycle has a first prerequisite, so no prerequisite order can be rendered (IDD §7.2)."
        )
    return tuple(ordered)


def _unscheduled_prerequisites(plan: PlanVersion) -> tuple[ActivityId, ...]:
    """Return the prerequisite identifiers the plan names but does not schedule, sorted.

    Args:
        plan: Plan version whose activities are inspected.

    Returns:
        Every `depends_on` identifier that names no scheduled activity. The scheduler refuses such a
        plan, so a non-empty result is a defect the document states rather than hides.
    """
    scheduled = {activity.id for _, activity in _scheduled_placements(plan)}
    return tuple(
        sorted(
            {
                identifier
                for _, activity in _scheduled_placements(plan)
                for identifier in activity.depends_on
                if identifier not in scheduled
            }
        )
    )


def _render_section(view: _Projection, section: PlanSection, narrative: str | None) -> str:
    """Render one named section from the plan's records.

    Args:
        view: Indexed records the renderers read.
        section: Section to render, which selects the derived body.
        narrative: The planner's paragraph for this section, or `None` when it supplied none.

    Returns:
        The section body: derived Markdown followed by the narrative or the absent-narrative line.
    """
    body = _SECTION_BODIES[section](view)
    return f"{body}\n\n{narrative if narrative is not None else ABSENT_NARRATIVE}"


def _render_appendix(view: _Projection, appendix: PlanAppendix, assumptions: Sequence[str]) -> str:
    """Render one named appendix from the plan's records.

    Args:
        view: Indexed records the renderers read.
        appendix: Appendix to render, which selects the derived body.
        assumptions: Assumptions to list in Appendix C.

    Returns:
        The appendix body. Appendix A states that this version records no book companion rather than
        inventing one; Appendix B is assembled from the plan's own records.
    """
    if appendix is PlanAppendix.BOOK_COMPANION:
        return (
            "## Appendix A. Book companion\n\n"
            + ABSENT_APPENDIX.format(appendix="book companion")
            + " A verified companion ranks books with mapped reading effort, free and official "
            "alternatives and a bibliography, and those records are not part of this version."
        )
    if appendix is PlanAppendix.MASTER_PROMPT:
        return (
            "## Appendix B. Tutor master prompt\n\n"
            "Copy this block into a fresh tutor conversation. It is assembled from this plan "
            "version's own records and names no learner, employer or source text.\n\n"
            + _master_prompt(view)
        )
    return _sources_and_assumptions(view.plan, assumptions)


def _preparation_strategy(view: _Projection) -> str:
    """Render the objective table and the plan's coverage statement.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section one's derived Markdown. An objective without a supplied record renders its
        identifier and coverage only, because the projection never invents an action.
    """
    plan = view.plan
    covered = set(_covered_objective_ids(plan))
    rows = [
        "| Objective | Target | Observable action | Depth | Essential | Status |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for identifier in plan.objective_ids:
        objective = view.objectives.get(identifier)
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
        else "### Uncovered objectives\n\n"
        "The plan declares these objectives uncovered, each with the reason it recorded:\n\n"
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


def _covered_objective_ids(plan: PlanVersion) -> tuple[str, ...]:
    """Return the objectives some scheduled activity advances, in plan order.

    Args:
        plan: Plan version whose weeks are inspected.

    Returns:
        The covered objective identifiers, first-seen order, without repeats.
    """
    seen: dict[str, None] = {}
    for _, activity in _scheduled_placements(plan):
        for identifier in activity.objective_ids:
            seen.setdefault(identifier, None)
    return tuple(seen)


def _weekly_roadmap(view: _Projection) -> str:
    """Render the weekly roadmap with capacity, scheduled minutes and the work sequence.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section two's derived Markdown: the per-week table, the plan's totals, the prerequisite
        order, every week's work sequence, and the dependency and time-allocation diagrams.
    """
    plan = view.plan
    blocks = [
        "## 2. Weekly roadmap",
        "",
        "| Week | Capacity (minutes) | Scheduled (minutes) | Activities |",
        "| --- | --- | --- | --- |",
    ]
    blocks.extend(
        f"| {week.week} | {capacity} | {_scheduled_minutes(week)} | {len(week.activities)} |"
        for week, capacity in zip(plan.weeks, plan.week_capacity_minutes, strict=True)
    )
    blocks.extend(["", _totals_sentence(plan), "", "### Prerequisite order", ""])
    blocks.extend(_prerequisite_lines(view))
    blocks.extend(["", "### Work sequence", ""])
    for week in plan.weeks:
        blocks.append(f"#### Week {week.week}")
        blocks.append("")
        blocks.extend(_activity_lines(week))
        blocks.append("")
    blocks.extend(
        [
            "Capacity and scheduled minutes per week:",
            "",
            _time_allocation_diagram(plan),
        ]
    )
    return "\n".join(blocks).rstrip()


def _totals_sentence(plan: PlanVersion) -> str:
    """State the plan's scheduled minutes against its declared capacity and hard cap.

    Args:
        plan: Plan version whose weeks are summed.

    Returns:
        One sentence with the exact totals, naming the hard cap only when the journey declares one.
    """
    totals = (
        f"Total scheduled minutes: {_total_minutes(plan)}. Declared weekly capacity: "
        f"{sum(plan.week_capacity_minutes)} minutes."
    )
    if plan.total_cap_minutes is None:
        return totals
    return f"{totals} The plan's hard cap is {plan.total_cap_minutes} minutes."


def _prerequisite_lines(view: _Projection) -> list[str]:
    """Render the prerequisite order and the dependency diagram.

    Args:
        view: Indexed records the renderers read.

    Returns:
        An ordered list of the scheduled activities in an order their prerequisites allow, followed
        by the dependency diagram. A plan that schedules nothing says so; a prerequisite the plan
        does not schedule is named rather than silently dropped.
    """
    if not view.ordered:
        return ["This plan version schedules no activity, so no prerequisite order exists."]
    lines = [
        "The scheduler places work in an order its prerequisites allow, so no activity below "
        "precedes one it waits for:",
        "",
    ]
    lines.extend(
        f"{position}. Week {week} — `{activity.id}` **{_cell(activity.title)}**"
        + (
            " — after " + ", ".join(f"`{identifier}`" for identifier in activity.depends_on)
            if activity.depends_on
            else ""
        )
        for position, (week, activity) in enumerate(view.ordered, start=FIRST_POSITION)
    )
    dangling = _unscheduled_prerequisites(view.plan)
    if dangling:
        lines.extend(
            [
                "",
                "This version names prerequisites it does not schedule: "
                + ", ".join(f"`{identifier}`" for identifier in dangling)
                + ".",
            ]
        )
    lines.extend(["", "The dependency graph of the scheduled activities:", ""])
    lines.append(_dependency_diagram(view))
    return lines


def _dependency_diagram(view: _Projection) -> str:
    """Render the activity-dependency diagram from the plan's recorded prerequisite edges.

    Args:
        view: Indexed records the renderers read.

    Returns:
        A fenced `mermaid` block whose nodes are the scheduled activities in prerequisite order and
        whose edges are exactly the `depends_on` references between them. A prerequisite the plan
        does not schedule gets no node, because the diagram may not invent one.
    """
    node = _node_identifiers(view.ordered)
    lines = ["graph LR"]
    lines.extend(
        f'  {node[activity.id]}["Week {week}: {_mermaid_label(activity.title)}"]'
        for week, activity in view.ordered
    )
    drawn: set[tuple[str, str]] = set()
    for _, activity in view.ordered:
        for prerequisite in activity.depends_on:
            if prerequisite not in node:
                continue
            edge = (node[prerequisite], node[activity.id])
            if edge in drawn:
                continue
            drawn.add(edge)
            lines.append(f"  {edge[0]} --> {edge[1]}")
    return _diagram(DEPENDENCIES_DIAGRAM_ID, lines)


def _time_allocation_diagram(plan: PlanVersion) -> str:
    """Render the weekly capacity and scheduled minutes as a timeline diagram.

    Args:
        plan: Plan version whose weeks are drawn.

    Returns:
        A fenced `mermaid` block with one node per week, chained in week order. A week with no
        activity keeps its node and says so, so the diagram cannot hide an empty week or pad one.
    """
    lines = ["graph LR"]
    for week, capacity in zip(plan.weeks, plan.week_capacity_minutes, strict=True):
        scheduled = _scheduled_minutes(week)
        wording = (
            f"Week {week.week}: no activity scheduled, {capacity} minutes unused"
            if scheduled == 0
            else f"Week {week.week}: {scheduled} of {capacity} minutes scheduled"
        )
        lines.append(f'  w{week.week}["{_mermaid_label(wording)}"]')
    if len(plan.weeks) > 1:
        lines.append("  " + " --> ".join(f"w{week.week}" for week in plan.weeks))
    return _diagram(TIME_ALLOCATION_DIAGRAM_ID, lines)


def _portfolio_project(view: _Projection) -> str:
    """Render the activities the planner declared as portfolio or project work.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section three's derived Markdown, or an honest statement that the plan declares none, and
        the capstone diagram when the version schedules project work.
    """
    section = _typed_section("## 3. Main portfolio project", view, PROJECT_TOKENS, "project")
    projects = [
        (week, activity) for week, activity in view.ordered if _typed_as(activity, PROJECT_TOKENS)
    ]
    if not projects:
        return section
    return "\n\n".join(
        [
            section,
            "The capstone sequence this version schedules:",
            _capstone_diagram(view, projects),
        ]
    )


def _capstone_diagram(view: _Projection, projects: Sequence[ActivityPlacement]) -> str:
    """Render the capstone's activities and their recorded prerequisite edges.

    Args:
        view: Indexed records the renderers read, whose node identifiers are shared with the
            dependency diagram so one activity keeps one node name.
        projects: Project activities to draw, in prerequisite order.

    Returns:
        A fenced `mermaid` block. An edge is drawn only where one project activity declares another
        as its prerequisite; nothing is chained to make the diagram look connected.
    """
    node = _node_identifiers(view.ordered)
    project_ids = {activity.id for _, activity in projects}
    lines = ["graph LR"]
    lines.extend(
        f'  {node[activity.id]}["Week {week}: {_mermaid_label(activity.title)}"]'
        for week, activity in projects
    )
    edges = [
        (node[prerequisite], node[activity.id])
        for _, activity in projects
        for prerequisite in activity.depends_on
        if prerequisite in project_ids
    ]
    if not edges:
        lines.extend(
            ["", "%% This version declares no prerequisite edge between these activities."]
        )
    lines.extend(f"  {source} --> {target}" for source, target in edges)
    return _diagram(CAPSTONE_DIAGRAM_ID, lines)


def _certification_strategy(view: _Projection) -> str:
    """Render the activities the planner declared as certification or exam work.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section four's derived Markdown, or an honest statement that the plan declares none.
    """
    return _typed_section(
        "## 4. Certification strategy", view, CERTIFICATION_TOKENS, "certification"
    )


def _essential_resources(view: _Projection) -> str:
    """Render the resources the scheduled activities name, with where each is used.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section five's derived Markdown. A version that resolved no resource states that plainly
        rather than listing a source nothing selected.
    """
    weeks: dict[str, set[int]] = {}
    counts: dict[str, int] = {}
    for week, activity in view.ordered:
        for identifier in activity.resource_ids:
            weeks.setdefault(identifier, set()).add(week)
            counts[identifier] = counts.get(identifier, 0) + 1
    if not counts:
        return (
            "## 5. Essential learning resources\n\n"
            "This plan version names no resolved resource. A source pack is selected per activity "
            "when the plan is worked through, and an activity without a pack is delivered in "
            "limited mode rather than with an invented citation."
        )
    rows = [
        "| Resource | Weeks | Activities |",
        "| --- | --- | --- |",
    ]
    rows.extend(
        f"| `{identifier}` | {', '.join(str(week) for week in sorted(weeks[identifier]))} "
        f"| {counts[identifier]} |"
        for identifier in sorted(counts)
    )
    return "## 5. Essential learning resources\n\n" + "\n".join(rows)


def _interview_preparation(view: _Projection) -> str:
    """Render the activities the planner declared as interview rehearsal.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section six's derived Markdown, or an honest statement that the plan declares none.
    """
    return _typed_section(
        "## 6. Interview preparation", view, INTERVIEW_TOKENS, "interview rehearsal"
    )


def _progress_tracking(view: _Projection) -> str:
    """Render the per-activity checklist the learner marks off.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section seven's derived Markdown. A version that schedules nothing says there is nothing to
        check off rather than presenting an empty list.
    """
    if not view.ordered:
        return (
            "## 7. Progress tracking\n\n"
            "This plan version schedules no activity, so there is nothing to check off yet."
        )
    lines = ["## 7. Progress tracking", "", "Every activity is one checkable item:", ""]
    for week, activity in view.ordered:
        lines.append(f"- [ ] Week {week} — {_cell(activity.title)} ({activity.minutes} min)")
    lines.extend(
        [
            "",
            "Submission and assessment are separate steps: a checked box records work done, never "
            "mastery.",
        ]
    )
    return "\n".join(lines)


def _personalised_priorities(view: _Projection) -> str:
    """Render the recorded priority reason of every activity in work order.

    Args:
        view: Indexed records the renderers read.

    Returns:
        Section eight's derived Markdown. A version that schedules nothing states that plainly.
    """
    if not view.ordered:
        return (
            "## 8. Personalised priorities\n\n"
            "This plan version schedules no activity, so it states no priority."
        )
    lines = [
        "## 8. Personalised priorities",
        "",
        "Each activity records why it holds its place, so the priority stays reviewable:",
        "",
    ]
    lines.extend(
        f"{position}. **{_cell(activity.title)}** ({activity.minutes} min) — "
        f"{_cell(activity.rationale)}"
        for position, (_, activity) in enumerate(view.ordered, start=FIRST_POSITION)
    )
    return "\n".join(lines)


#: Renderer of each named section, in the frozen order `PlanSection` declares.
#:
#: Each body reads the one `_Projection` a render pass builds, so the prerequisite order is computed
#: once and every table, checklist and diagram is derived from the same records.
_SECTION_BODIES: Final[Mapping[PlanSection, SectionBody]] = {
    PlanSection.PREPARATION_STRATEGY: _preparation_strategy,
    PlanSection.WEEKLY_ROADMAP: _weekly_roadmap,
    PlanSection.PORTFOLIO_PROJECT: _portfolio_project,
    PlanSection.CERTIFICATION_STRATEGY: _certification_strategy,
    PlanSection.ESSENTIAL_RESOURCES: _essential_resources,
    PlanSection.INTERVIEW_PREPARATION: _interview_preparation,
    PlanSection.PROGRESS_TRACKING: _progress_tracking,
    PlanSection.PERSONALISED_PRIORITIES: _personalised_priorities,
}


def _typed_section(heading: str, view: _Projection, tokens: Sequence[str], noun: str) -> str:
    """Render every activity whose declared type carries one of the section's tokens.

    Args:
        heading: Markdown heading of the section, including its number.
        view: Indexed records the renderers read.
        tokens: Case-folded substrings that select an activity type for this section.
        noun: What the section calls such an activity, used in the absent case.

    Returns:
        The section body: a bullet per matching activity, or one sentence stating the plan declares
        none. Nothing is inferred from a title or a deliverable.
    """
    matched = [(week, activity) for week, activity in view.ordered if _typed_as(activity, tokens)]
    if not matched:
        return (
            f"{heading}\n\n"
            f"This plan version declares no activity of type `{noun}`; the section is present "
            "because IDD §7.1 fixes its place, and it is left empty rather than filled."
        )
    lines = [heading, ""]
    lines.extend(
        f"- Week {week}: **{_cell(activity.title)}** ({activity.minutes} min) — "
        f"{_cell(activity.deliverable)}"
        + (
            " After: " + ", ".join(f"`{identifier}`" for identifier in activity.depends_on)
            if activity.depends_on
            else ""
        )
        for week, activity in matched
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
        One Markdown bullet per activity, with its minutes, deliverable and prerequisites, or one
        sentence for a week the plan leaves free.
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


def _master_prompt(view: _Projection) -> str:
    """Assemble Appendix B's tutor prompt from this plan version's records.

    Args:
        view: Indexed records the renderers read.

    Returns:
        The prompt, wrapped in a fence longer than any backtick run it carries so it copies as one
        unit. Every claim in it restates a record; the only fixed text is the schedule, teaching and
        checkpoint wording the master-prompt contract prescribes.
    """
    sections = [
        "You are my structured mentor, reviewer and mock interviewer for the role this plan "
        "prepares me for. This prompt is complete: do not assume access to any earlier "
        "conversation, the job advert or the plan document.",
        "",
        "MY SCHEDULE",
        *_prompt_schedule(view.plan),
        "",
        *_prompt_curriculum(view.plan),
        "",
        *_prompt_capstone(view),
        "",
        *_prompt_sources(view),
        "",
        "OBJECTIVES AND CRITERIA",
        *_prompt_objectives(view),
        "",
        "HOW TO TEACH AND EVALUATE",
        *TEACHING_LOOP,
        "",
        "PROGRESS CHECKPOINT",
        PROGRESS_CHECKPOINT,
        "",
        PROMPT_START,
    ]
    return _fenced("text", "\n".join(sections), minimum=4)


def _prompt_schedule(plan: PlanVersion) -> list[str]:
    """Render the prompt's schedule block from the plan version.

    Args:
        plan: Plan version whose weeks and capacities are stated.

    Returns:
        The week count, each week's capacity and scheduled minutes, and the plan's totals.
    """
    weeks = len(plan.weeks)
    lines = [f"{weeks} study {'week' if weeks == 1 else 'weeks'}."]
    lines.extend(
        f"Week {week.week}: {capacity} minutes available, {_scheduled_minutes(week)} scheduled."
        for week, capacity in zip(plan.weeks, plan.week_capacity_minutes, strict=True)
    )
    totals = (
        f"{_total_minutes(plan)} minutes are scheduled in total, against "
        f"{sum(plan.week_capacity_minutes)} minutes of declared weekly capacity."
    )
    lines.append(
        totals
        if plan.total_cap_minutes is None
        else f"{totals} The hard cap is {plan.total_cap_minutes} minutes."
    )
    return lines


def _prompt_curriculum(plan: PlanVersion) -> list[str]:
    """Render the prompt's syllabus block: every week and every activity.

    Args:
        plan: Plan version whose placement is restated.

    Returns:
        The curriculum heading and, per week, each activity with its minutes, type, deliverable,
        objectives and prerequisites. A free week says it holds no activity rather than being
        omitted, so the prompt covers every numbered week.
    """
    lines = [f"THE COMPLETE {len(plan.weeks)}-WEEK CURRICULUM"]
    for week in plan.weeks:
        if not week.activities:
            lines.append(f"Week {week.week}: no activity is scheduled in this week.")
            continue
        lines.append(f"Week {week.week}:")
        for activity in week.activities:
            lines.append(
                f"- {_plain(activity.title)} ({activity.minutes} minutes, type: "
                f"{_plain(activity.activity_type)})"
            )
            lines.append(f"  Deliverable: {_plain(activity.deliverable)}")
            lines.append("  Objectives: " + ", ".join(activity.objective_ids))
            if activity.depends_on:
                lines.append("  After: " + ", ".join(activity.depends_on))
    return lines


def _prompt_capstone(view: _Projection) -> list[str]:
    """Render the prompt's capstone block from the project activities.

    Args:
        view: Indexed records the renderers read.

    Returns:
        The capstone heading and one line per project activity, or one sentence when the version
        declares none.
    """
    projects = [
        (week, activity) for week, activity in view.ordered if _typed_as(activity, PROJECT_TOKENS)
    ]
    if not projects:
        return ["CAPSTONE AND MILESTONES", "This version declares no capstone activity."]
    return [
        "CAPSTONE AND MILESTONES",
        *(
            f"- Week {week}: {_plain(activity.title)} — deliverable: {_plain(activity.deliverable)}"
            for week, activity in projects
        ),
    ]


def _prompt_sources(view: _Projection) -> list[str]:
    """Render the prompt's reading block from the resources the activities name.

    Args:
        view: Indexed records the renderers read.

    Returns:
        The heading, the honest statement that this version records no book companion, and the
        resource identifiers in sorted order. No title, edition or URL is invented.
    """
    resources = sorted(
        {identifier for _, activity in view.ordered for identifier in activity.resource_ids}
    )
    lines = [
        "BOOKS AND LINKS",
        "This version records no book companion, so teach only the resources below.",
        "RESOURCES",
    ]
    if resources:
        lines.extend(f"- {identifier}" for identifier in resources)
    else:
        lines.append("This version names no resolved resource.")
    return lines


def _prompt_objectives(view: _Projection) -> list[str]:
    """Render the prompt's objective and evidence-criteria block.

    Args:
        view: Indexed records the renderers read.

    Returns:
        One line per declared objective with its target, depth, observable action and criteria. An
        objective without a supplied record says so rather than being described.
    """
    lines: list[str] = []
    for identifier in view.plan.objective_ids:
        objective = view.objectives.get(identifier)
        if objective is None:
            lines.append(f"- {identifier}: this version records no objective record.")
            continue
        depth = "" if objective.depth is None else f", depth {_plain(objective.depth)}"
        essential = "essential" if objective.essential else "optional"
        lines.append(
            f"- {identifier} (target {objective.target_id}, {essential}{depth}): "
            f"{_plain(objective.observable_action)}"
        )
        lines.append(
            "  Met when: "
            + "; ".join(_plain(criterion) for criterion in objective.evidence_criteria)
        )
    return lines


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
    header = (
        f"{DOCUMENT_TITLE}\n\n"
        f"Plan `{plan.id}` version {plan.version}, approval state `{plan.approval_state.value}`. "
        f"{_total_minutes(plan)} scheduled minutes across {weeks} study "
        f"{'week' if weeks == 1 else 'weeks'}, capacity {sum(plan.week_capacity_minutes)} minutes."
    )
    blocks = [header]
    blocks.extend(entry.markdown for entry in sections)
    blocks.extend(entry.markdown for entry in appendices)
    return "\n\n".join(blocks).rstrip() + "\n"


def _node_identifiers(ordered: Sequence[ActivityPlacement]) -> Mapping[ActivityId, str]:
    """Name every scheduled activity once, by its position in the prerequisite order.

    Args:
        ordered: Scheduled activities in an order their prerequisites allow.

    Returns:
        A Mermaid node name per activity, so one activity keeps one node name across the dependency
        and capstone diagrams and no record text ever becomes a node identifier.
    """
    return {
        activity.id: f"a{position}"
        for position, (_, activity) in enumerate(ordered, start=FIRST_POSITION)
    }


def _diagram(identifier: str, lines: Sequence[str]) -> str:
    """Fence one Mermaid diagram under its stable identifier.

    Args:
        identifier: Stable diagram identifier, emitted as a Mermaid comment on the first line so a
            reader or a test finds the diagram without parsing its shape.
        lines: Diagram body, starting with its Mermaid diagram type.

    Returns:
        The fenced `mermaid` block.
    """
    return _fenced("mermaid", "\n".join([f"%% id: {identifier}", *lines]))


def _fenced(language: str, body: str, *, minimum: int = 3) -> str:
    """Wrap one inert source block in a fence longer than any backtick run it carries.

    Args:
        language: Info string of the fence, for example `mermaid` or `text`.
        body: Block content, inserted verbatim.
        minimum: Shortest fence this block uses, in backticks.

    Returns:
        The fenced block. The fence is strictly longer than the longest backtick run in `body`, so
        no record value can close the block early and turn text into document structure.
    """
    longest = max((len(run) for run in re.findall(r"`+", body)), default=0)
    fence = "`" * max(minimum, longest + 1)
    return f"{fence}{language}\n{body}\n{fence}"


def _mermaid_label(text: str) -> str:
    """Make one record value safe inside a quoted Mermaid node label.

    Args:
        text: Record text, for example an activity title.

    Returns:
        The text with whitespace runs collapsed to one space and every character that could close a
        label, a node shape or the fence replaced by its Mermaid entity.
    """
    label = _plain(text)
    for character, entity in _MERMAID_ESCAPES:
        label = label.replace(character, entity)
    return label


def _plain(text: str) -> str:
    """Collapse whitespace runs in one record value to a single space.

    Args:
        text: Record text, for example a deliverable or an assumption.

    Returns:
        The text on one line, so a value the planner wrote cannot start a new block.
    """
    return " ".join(text.split())


def _cell(text: str) -> str:
    """Make one record value safe to place in a Markdown table cell or bullet.

    Args:
        text: Record text, for example a deliverable, a title or a deferral reason.

    Returns:
        The text collapsed to one line, with `&`, `<` and `>` written as entities and every pipe
        escaped, so a value the planner wrote can neither change a table's structure nor become a
        tag the document's sanitiser has to strip (ADR-006). `&` is escaped first so an entity a
        record already carries renders as the characters it wrote rather than as markup.
    """
    plain = _plain(text)
    escaped = plain.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return escaped.replace("|", "\\|")
