"""Invariants of the eight-section plan document (card I2.05; IDD §7.1; Engine Spec §12).

`build_plan_document` is the one projection the web roadmap and the export both read, so these tests
are the contract for what a rendered plan version is allowed to say and what it may never invent.

**The shape is fixed.** IDD §7.1 and Engine Spec §12 fix the eight named sections in order followed
by the three appendices (A the book companion, B the tutor master prompt, C sources and
assumptions). The document carries exactly those headings, its tables keep one cell count per
block, and no record value can add a heading, a fence or a tag: a title written by the planner is
escaped in a table cell, collapsed to one line in a list, entity-escaped inside a Mermaid label and
inert inside the prompt's fence.

**Everything is derived from records.** Each week's capacity and scheduled minutes come from the
plan version and sum to the total the document states; a week with no activity keeps its row, its
work-sequence line and its diagram node and says so. Every uncovered objective appears with the
reason the plan recorded, and the prerequisite list is a topological order over the plan's own
`depends_on` edges — for a scheduler-produced plan, the order the scheduler placed.

**Prose is the planner's or absent.** A narrative is inserted verbatim as one paragraph and a
section without one carries `ABSENT_NARRATIVE`; the projection never fills a gap with generated
text, and Appendix A says a book companion does not exist in this version instead of naming books
nobody verified. Appendix B names no learner, employer or plan identifier.

**Determinism and one artefact.** The same plan version renders byte-identical Markdown whatever
order the caller supplies records in, and `content_hash` is the SHA-256 of that Markdown, so a
changed document is the only thing that changes the hash. The one call returns the complete Markdown
and the structured sections and appendices, so the export cannot diverge from the web view.

**Persistence is a port.** `persist_plan_document` renders once and files the document under
`(plan_id, version)` through `PlanDocumentStore`. The in-memory double below implements the port's
immutability rule, because the SQLite implementation belongs to the card that mounts the operation
(X.10): a stored version reads back as the document the operation rendered and is never rewritten by
a later render.

Everything here is synthetic and offline. No test reads a clock, calls a model or touches a file, a
network or a database; the purity check uses an audit hook, as the scheduler's suite does.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Generator
from contextlib import contextmanager
from typing import Final

import pytest

from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.ids import ActivityId, ObjectiveId, PlanId, ResourceId
from roleward.engine.contracts.planning import (
    Activity,
    LearningObjective,
    PlanAppendix,
    PlanApprovalState,
    PlanDocument,
    PlanInputKind,
    PlanInputVersion,
    PlanNarrative,
    PlanSection,
    PlanVersion,
    PlanWeek,
    UncoveredObjective,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.errors import ConflictFailure
from roleward.engine.runtime.plan_projection import (
    ABSENT_APPENDIX,
    ABSENT_NARRATIVE,
    CAPSTONE_DIAGRAM_ID,
    DEPENDENCIES_DIAGRAM_ID,
    TIME_ALLOCATION_DIAGRAM_ID,
    PlanDocumentStore,
    build_plan_document,
    persist_plan_document,
)
from roleward.engine.runtime.planning import (
    ActivityCandidate,
    ObjectiveCandidate,
    ScheduleRequest,
    schedule_plan,
)

#: Synthetic principal and journey the persisted document belongs to.
OWNER: Final[str] = "owner:projection"
JOURNEY: Final[str] = "journey:0190f3a0-2000-7000-8000-000000000002"

#: The scope the store is asked to write and read inside.
SCOPE: Final[Scope] = Scope(owner_id=OWNER, journey_id=JOURNEY)

#: The plan version every projection in this module renders unless a test says otherwise.
PLAN_ID: Final[PlanId] = "plan:0190f3a0-2000-7000-8000-000000000001"
PLAN_VERSION: Final[int] = 3

#: The plan's two objectives: one covered by activity, one the plan declares uncovered.
OBJECTIVE_ALPHA: Final[ObjectiveId] = "objective:api-idempotency"
OBJECTIVE_BETA: Final[ObjectiveId] = "objective:concurrency-review"

#: The four scheduled activities of the default plan, one per section-relevant type.
ACTIVITY_ONE: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000011"
ACTIVITY_TWO: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000012"
ACTIVITY_THREE: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000013"
ACTIVITY_FOUR: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000014"

#: Three activities of the scheduler-produced plan, whose declaration order is not the work order.
SCHEDULED_READ: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000021"
SCHEDULED_APPLY: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000022"
SCHEDULED_REVIEW: Final[ActivityId] = "activity:0190f3a0-2000-7000-8000-000000000023"

#: The two resources the default plan's activities name.
RESOURCE_MDN: Final[ResourceId] = "resource:mdn-idempotency"
RESOURCE_GUIDE: Final[ResourceId] = "resource:interview-guide"

#: The reason the default plan records for its uncovered objective.
UNCOVERED_REASON: Final[str] = (
    "No dependency-free slot fits the objective inside the declared weekly capacity."
)

#: The declared capacity of each week of the default plan, in order.
CAPACITIES: Final[tuple[int, ...]] = (300, 240, 180)

#: The frozen planning inputs the plan records.
PIN: Final[tuple[PlanInputVersion, ...]] = (
    PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),
    PlanInputVersion(kind=PlanInputKind.ONTOLOGY, version=1),
)

#: The planner's commentary: two sections carry a narrative, the other six do not.
STRATEGY_NARRATIVE: Final[PlanNarrative] = PlanNarrative(
    section=PlanSection.PREPARATION_STRATEGY,
    text="Target the coordination gap first, then rehearse the walkthrough out loud.",
)
ROADMAP_NARRATIVE: Final[PlanNarrative] = PlanNarrative(
    section=PlanSection.WEEKLY_ROADMAP,
    text="Front-load the write, then let the rehearsal follow it.",
)
NARRATIVES: Final[tuple[PlanNarrative, ...]] = (STRATEGY_NARRATIVE, ROADMAP_NARRATIVE)

#: The planner's stated assumptions, which Appendix C lists in this order.
ASSUMPTIONS: Final[tuple[str, ...]] = ("The learner studies in four blocks per week.",)

#: The headings the document must carry, in order.
EXPECTED_HEADINGS: Final[tuple[str, ...]] = (
    "# Preparation plan",
    "## 1. Preparation strategy",
    "## 2. Weekly roadmap",
    "## 3. Main portfolio project",
    "## 4. Certification strategy",
    "## 5. Essential learning resources",
    "## 6. Interview preparation",
    "## 7. Progress tracking",
    "## 8. Personalised priorities",
    "## Appendix A. Book companion",
    "## Appendix B. Tutor master prompt",
    "## Appendix C. Sources and assumptions",
)

#: Audit events that would mean the projection touched something outside its arguments.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = ("open", "socket.", "subprocess.", "os.system")

#: The objective table's header, which selects it out of the document.
OBJECTIVE_TABLE_HEADER: Final[str] = (
    "| Objective | Target | Observable action | Depth | Essential | Status |"
)

#: The weekly roadmap's header, which selects it out of the document.
ROADMAP_TABLE_HEADER: Final[str] = (
    "| Week | Capacity (minutes) | Scheduled (minutes) | Activities |"
)

#: A title carrying every character that could break a table cell, a list, a Mermaid label or a
#: fence, and a second line that would open a heading if it were rendered verbatim.
HOSTILE_TITLE: Final[str] = (
    'Ship the "atomic" [write] | guard `replay` <b>now</b>\n## Invented heading'
)

#: An observable action carrying a pipe, which would split a table cell, and a raw tag.
HOSTILE_ACTION: Final[str] = "Name the `a | b` boundary <script>alert(1)</script>."


def _activity(
    identifier: ActivityId,
    *,
    title: str = "Write the replay-safe endpoint",
    activity_type: str = "project",
    objective: ObjectiveId = OBJECTIVE_ALPHA,
    minutes: int = 90,
    deliverable: str = "A handler that answers a repeated request without a second write.",
    rationale: str = "It closes the largest documented gap in the reviewed analysis.",
    depends_on: tuple[ActivityId, ...] = (),
    resources: tuple[ResourceId, ...] = (),
) -> Activity:
    """Build one scheduled activity of the synthetic plan.

    Args:
        identifier: `activity:<uuid7>` identifier of the activity.
        title: Title the sections and diagrams render.
        activity_type: Documented activity kind, which selects the typed section.
        objective: The plan objective the activity advances.
        minutes: Exact estimated effort.
        deliverable: What the learner produces.
        rationale: Why the activity holds its place.
        depends_on: Prerequisite activities, which must be scheduled.
        resources: Canonical resources the activity names.

    Returns:
        The activity, with synthetic defaults for everything the test does not vary.
    """
    return Activity(
        id=identifier,
        title=title,
        activity_type=activity_type,
        objective_ids=(objective,),
        minutes=minutes,
        deliverable=deliverable,
        rationale=rationale,
        resource_ids=resources,
        depends_on=depends_on,
    )


def _objective(
    identifier: ObjectiveId, *, essential: bool, action: str | None = None
) -> LearningObjective:
    """Build one objective record the plan targets.

    Args:
        identifier: `objective:<slug>` identifier of the objective.
        essential: Whether the plan is complete only with this objective covered.
        action: Observable action, or the synthetic default for this identifier.

    Returns:
        The objective at version 1 with one observable criterion.
    """
    return LearningObjective(
        id=identifier,
        target_id="skill:api-idempotency",
        observable_action=(
            "Make a repeated request produce one effect." if action is None else action
        ),
        depth="apply",
        essential=essential,
        evidence_criteria=("The endpoint answers a replay without a second write.",),
        version=1,
    )


#: The objective records the default plan targets.
OBJECTIVES: Final[tuple[LearningObjective, ...]] = (
    _objective(OBJECTIVE_ALPHA, essential=True),
    _objective(OBJECTIVE_BETA, essential=False),
)

#: The objective the default plan declares uncovered, with the reason it records.
UNCOVERED: Final[UncoveredObjective] = UncoveredObjective(
    objective_id=OBJECTIVE_BETA, reason=UNCOVERED_REASON
)


def _plan(
    *,
    weeks: tuple[PlanWeek, ...] | None = None,
    uncovered: tuple[UncoveredObjective, ...] = (UNCOVERED,),
) -> PlanVersion:
    """Build the default three-week plan version, or one handed in.

    Args:
        weeks: Study weeks to use, or `None` for the default three-week shape whose last week is
            free.
        uncovered: Objectives the version declares uncovered.

    Returns:
        An approved plan version at `PLAN_VERSION` with one explicit capacity per week, a hard cap
        and the synthetic activities.
    """
    study_weeks = _DEFAULT_WEEKS if weeks is None else weeks
    capacities = tuple(
        CAPACITIES[week.week - 1] if week.week <= len(CAPACITIES) else CAPACITIES[-1]
        for week in study_weeks
    )
    return PlanVersion(
        id=PLAN_ID,
        version=PLAN_VERSION,
        approval_state=PlanApprovalState.APPROVED,
        input_versions=PIN,
        objective_ids=(OBJECTIVE_ALPHA, OBJECTIVE_BETA),
        weeks=study_weeks,
        week_capacity_minutes=capacities,
        total_cap_minutes=900,
        uncovered_objectives=uncovered,
    )


#: The default plan's weeks: two activities in each of the first two, a third week left free.
_DEFAULT_WEEKS: Final[tuple[PlanWeek, ...]] = (
    PlanWeek(
        week=1,
        activities=(
            _activity(ACTIVITY_ONE, resources=(RESOURCE_MDN,)),
            _activity(
                ACTIVITY_TWO,
                title="Read the durable-key chapter",
                activity_type="reading",
                minutes=60,
                depends_on=(ACTIVITY_ONE,),
            ),
        ),
    ),
    PlanWeek(
        week=2,
        activities=(
            _activity(
                ACTIVITY_THREE,
                title="Rehearse the incident walkthrough",
                activity_type="mock interview",
                minutes=120,
                depends_on=(ACTIVITY_TWO,),
                resources=(RESOURCE_GUIDE,),
            ),
            _activity(
                ACTIVITY_FOUR,
                title="Sit the platform exam",
                activity_type="certification",
                minutes=60,
            ),
        ),
    ),
    PlanWeek(week=3, activities=()),
)


def _document(
    plan: PlanVersion | None = None,
    *,
    objectives: tuple[LearningObjective, ...] = OBJECTIVES,
    narratives: tuple[PlanNarrative, ...] = NARRATIVES,
    assumptions: tuple[str, ...] = ASSUMPTIONS,
) -> PlanDocument:
    """Render the default document, or the one a test varies.

    Args:
        plan: Plan version to project, or `None` for the default plan.
        objectives: Objective records the plan targets.
        narratives: The planner's commentary.
        assumptions: The planner's stated assumptions.

    Returns:
        The eight-section projection.
    """
    return build_plan_document(
        _plan() if plan is None else plan,
        objectives=objectives,
        narratives=narratives,
        assumptions=assumptions,
    )


def _section(document: PlanDocument, section: PlanSection) -> str:
    """Return the rendered body of one named section.

    Args:
        document: Projection to read.
        section: Section to select.

    Returns:
        The section's Markdown body.
    """
    return next(entry.markdown for entry in document.sections if entry.section is section)


def _appendix(document: PlanDocument, appendix: PlanAppendix) -> str:
    """Return the rendered body of one named appendix.

    Args:
        document: Projection to read.
        appendix: Appendix to select.

    Returns:
        The appendix's Markdown body.
    """
    return next(entry.markdown for entry in document.appendices if entry.appendix is appendix)


def _outside_fences(markdown: str) -> str:
    """Return the document with every fenced block removed.

    Args:
        markdown: Rendered document text.

    Returns:
        The lines outside any fenced block. Fenced text is inert by definition, so a check for raw
        HTML has to read the surrounding document rather than the code a diagram or prompt carries.
    """
    kept: list[str] = []
    fence: str | None = None
    for line in markdown.splitlines():
        stripped = line.strip()
        if fence is None:
            opening = re.match(r"^(`{3,})", stripped)
            if opening is not None:
                fence = opening.group(1)
                continue
            kept.append(line)
            continue
        if stripped == fence:
            fence = None
    return "\n".join(kept)


def _headings(markdown: str) -> list[str]:
    """Return every Markdown heading outside a fenced block, in document order.

    Args:
        markdown: Rendered document text.

    Returns:
        Each heading line, including its leading hashes.
    """
    return [line for line in _outside_fences(markdown).splitlines() if line.startswith("#")]


def _top_level_headings(markdown: str) -> list[str]:
    """Return the document title and the section and appendix headings, in order.

    Args:
        markdown: Rendered document text.

    Returns:
        Every level-one or level-two heading. A section's own deeper headings are checked
        separately, so a record value cannot hide behind them.
    """
    return [
        heading
        for heading in _headings(markdown)
        if heading.startswith("# ") or heading.startswith("## ")
    ]


def _mermaid_blocks(markdown: str) -> list[tuple[str, str]]:
    """Return every Mermaid diagram's stable identifier and body, in document order.

    Args:
        markdown: Rendered document text.

    Returns:
        One `(identifier, body)` pair per `mermaid` fence, the identifier read from the block's own
        `%% id:` comment.
    """
    lines = markdown.splitlines()
    blocks: list[tuple[str, str]] = []
    position = 0
    while position < len(lines):
        opening = re.fullmatch(r"(`{3,})mermaid", lines[position])
        if opening is None:
            position += 1
            continue
        fence = opening.group(1)
        position += 1
        body: list[str] = []
        while position < len(lines) and lines[position] != fence:
            body.append(lines[position])
            position += 1
        assert position < len(lines), "a mermaid fence was never closed"
        assert body and body[0].startswith("%% id: "), "a mermaid block carries no stable id"
        blocks.append((body[0].removeprefix("%% id: "), "\n".join(body[1:])))
        position += 1
    return blocks


def _table_rows(markdown: str, header: str) -> list[list[str]]:
    """Return the body rows of the table with the given header line.

    Args:
        markdown: Document or section text carrying the table.
        header: Exact header line that selects the table.

    Returns:
        One list of stripped cells per row, split on unescaped pipes only.
    """
    lines = markdown.splitlines()
    start = lines.index(header)
    rows: list[list[str]] = []
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in re.split(r"(?<!\\)\|", line)[1:-1]])
    return rows


def _prerequisite_ids(markdown: str) -> list[str]:
    """Return the activity identifiers the prerequisite list names, in rendered order.

    Args:
        markdown: Rendered document text.

    Returns:
        The leading identifier of every numbered list entry, read from the section itself. Only the
        entry's own identifier is returned, not the prerequisites its "after" clause names.
    """
    section = markdown.split("### Prerequisite order")[1].split("The dependency graph")[0]
    return re.findall(r"(?m)^\d+\. Week \d+ — `(activity:[0-9a-f-]+)`", section)


def _assert_tables_are_intact(markdown: str) -> None:
    """Require every table block to keep one cell count across its header and rows.

    Args:
        markdown: Rendered document text.

    Raises:
        AssertionError: If a block's rows disagree on the number of unescaped cells, which is what a
            record value with an unescaped pipe would cause.
    """
    lines = markdown.splitlines()
    tables = 0
    position = 0
    while position < len(lines):
        if not lines[position].startswith("|"):
            position += 1
            continue
        block: list[str] = []
        while position < len(lines) and lines[position].startswith("|"):
            block.append(lines[position])
            position += 1
        tables += 1
        widths = {len(re.split(r"(?<!\\)\|", row)[1:-1]) for row in block}
        assert len(widths) == 1, f"a table block has ragged rows: {block}"
    assert tables >= 4, "the document carries the objective, roadmap, resource and input tables"


@contextmanager
def _effect_recorder() -> Generator[list[str]]:
    """Record file, socket and process audit events while the block runs.

    Yields:
        The list the hook appends to. `sys.addaudithook` cannot be removed once installed, so the
        hook stays for the session and records nothing outside this block.
    """
    events: list[str] = []
    active = {"recording": True}

    def observe(event: str, args: tuple[object, ...]) -> None:
        """Record one audit event whose name has a watched prefix.

        Args:
            event: Audit event name.
            args: Event arguments, ignored: the name is the whole signal for these prefixes.
        """
        del args
        if active["recording"] and any(
            event.startswith(prefix) for prefix in EFFECT_EVENT_PREFIXES
        ):
            events.append(event)

    sys.addaudithook(observe)
    try:
        yield events
    finally:
        active["recording"] = False


class _DocumentStore:
    """An in-memory `PlanDocumentStore` implementing the port's immutability rule.

    It holds one owner's documents, because the scope columns and the SQL transaction X.10 writes
    are not part of this card; what it does implement is the comparison a stored version needs, so a
    later render cannot replace the bytes a reader already saw.

    Attributes:
        documents: Stored documents by plan identifier and version.
        writes: Documents the store committed, in commit order.
    """

    def __init__(self) -> None:
        """Start with no stored document."""
        self.documents: dict[tuple[PlanId, int], PlanDocument] = {}
        self.writes: list[PlanDocument] = []

    def stored_document(
        self, scope: Scope, plan_id: PlanId, version: RecordVersion
    ) -> PlanDocument | None:
        """Read the document filed for one plan version, if any.

        Args:
            scope: Ignored by the single-owner double.
            plan_id: Plan identifier the document projects.
            version: Exact plan version to read.

        Returns:
            The stored document, or `None` when this version holds none.
        """
        return self.documents.get((plan_id, version))

    def store_document(self, scope: Scope, document: PlanDocument) -> PlanDocument:
        """File one document under its plan version, refusing a changed document.

        Args:
            scope: Ignored by the single-owner double.
            document: Document naming its own plan identifier and version.

        Returns:
            The document just filed, or the identical one already stored.

        Raises:
            ConflictFailure: `STALE_VERSION` when a different document is already filed under this
                key, which the real adapter decides inside its own transaction.
        """
        key = (document.plan_id, document.plan_version)
        stored = self.documents.get(key)
        if stored is not None:
            if stored.content_hash != document.content_hash:
                raise ConflictFailure(
                    ErrorCode.STALE_VERSION, "a stored plan document version is immutable"
                )
            return stored
        self.documents[key] = document
        self.writes.append(document)
        return document


def test_the_document_carries_the_eight_sections_and_three_appendices_in_order() -> None:
    """IDD §7.1 fixes eight sections and three appendices, and the document keeps that order."""
    document = _document()

    assert tuple(_top_level_headings(document.markdown)) == EXPECTED_HEADINGS
    assert tuple(entry.section for entry in document.sections) == tuple(PlanSection)
    assert tuple(entry.appendix for entry in document.appendices) == tuple(PlanAppendix)
    _assert_tables_are_intact(document.markdown)
    assert re.search(r"<\s*/?\s*[A-Za-z!][^<>]*>", _outside_fences(document.markdown)) is None, (
        "the rendered document carries no raw HTML outside its inert fences (ADR-006)"
    )


def test_the_weekly_roadmap_states_each_week_from_the_plan_version() -> None:
    """Capacity and scheduled minutes come from the plan, sum to the total, and fit the capacity."""
    plan = _plan()
    document = _document(plan)

    rows = _table_rows(document.markdown, ROADMAP_TABLE_HEADER)
    assert rows == [
        ["1", "300", "150", "2"],
        ["2", "240", "180", "2"],
        ["3", "180", "0", "0"],
    ]
    scheduled = [int(row[2]) for row in rows]
    assert scheduled == [
        sum(activity.minutes for activity in week.activities) for week in plan.weeks
    ]
    assert sum(scheduled) == sum(
        activity.minutes for week in plan.weeks for activity in week.activities
    )
    assert f"Total scheduled minutes: {sum(scheduled)}." in document.markdown
    assert all(minutes <= int(row[1]) for minutes, row in zip(scheduled, rows, strict=True))
    assert "The plan's hard cap is 900 minutes." in document.markdown


def test_a_week_with_no_activity_is_rendered_honestly() -> None:
    """A free week keeps its table row, its work-sequence line and its diagram node."""
    document = _document()

    assert "| 3 | 180 | 0 | 0 |" in document.markdown
    assert "#### Week 3" in document.markdown
    assert "No activity is scheduled in this week." in document.markdown
    allocation = dict(_mermaid_blocks(document.markdown))[TIME_ALLOCATION_DIAGRAM_ID]
    assert "Week 3: no activity scheduled, 180 minutes unused" in allocation
    assert "Week 1: 150 of 300 minutes scheduled" in allocation


def test_a_plan_that_schedules_nothing_states_that_rather_than_padding() -> None:
    """An empty version keeps every section and says what it does not hold."""
    plan = _plan(weeks=(PlanWeek(week=1, activities=()),))
    document = _document(plan)

    assert (
        "This plan version schedules no activity, so no prerequisite order exists."
        in document.markdown
    )
    assert (
        "This plan version schedules no activity, so there is nothing to check off yet."
        in document.markdown
    )
    assert "This plan version schedules no activity, so it states no priority." in document.markdown
    assert "No activity is scheduled in this week." in document.markdown
    identifiers = {identifier for identifier, _ in _mermaid_blocks(document.markdown)}
    assert DEPENDENCIES_DIAGRAM_ID not in identifiers
    assert CAPSTONE_DIAGRAM_ID not in identifiers
    assert TIME_ALLOCATION_DIAGRAM_ID in identifiers


def test_an_uncovered_objective_is_visible_with_its_reason() -> None:
    """An omission is in the document the learner reads, not only in the plan result."""
    document = _document()

    strategy = _section(document, PlanSection.PREPARATION_STRATEGY)
    assert f"- `{OBJECTIVE_BETA}` — {UNCOVERED_REASON}" in strategy
    assert UNCOVERED_REASON in document.markdown
    rows = _table_rows(strategy, OBJECTIVE_TABLE_HEADER)
    uncovered = next(row for row in rows if OBJECTIVE_BETA in row[0])
    assert uncovered[5] == "not covered"


def test_the_prerequisite_order_matches_the_scheduler_topological_order() -> None:
    """The rendered order is the order the deterministic scheduler placed, prerequisites first."""
    scheduled = schedule_plan(_request())
    plan = scheduled.plan
    document = build_plan_document(plan, objectives=OBJECTIVES)

    work_order = [activity.id for week in plan.weeks for activity in week.activities]
    assert work_order == [SCHEDULED_READ, SCHEDULED_APPLY, SCHEDULED_REVIEW], (
        "the scheduler orders the ready set by rank and key, not by declaration order"
    )
    rendered = _prerequisite_ids(document.markdown)
    assert rendered == work_order
    position = {identifier: index for index, identifier in enumerate(rendered)}
    for week in plan.weeks:
        for activity in week.activities:
            for prerequisite in activity.depends_on:
                assert position[prerequisite] < position[activity.id]


def test_a_plan_recorded_out_of_prerequisite_order_is_ordered_by_its_edges() -> None:
    """A hand-built plan is ordered by its `depends_on` edges rather than trusted as written."""
    plan = _plan(
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    _activity(ACTIVITY_TWO, depends_on=(ACTIVITY_ONE,)),
                    _activity(ACTIVITY_ONE),
                ),
            ),
            PlanWeek(week=2, activities=()),
        )
    )
    document = _document(plan)

    assert _prerequisite_ids(document.markdown) == [ACTIVITY_ONE, ACTIVITY_TWO]


def test_a_prerequisite_the_version_does_not_schedule_is_named() -> None:
    """A dangling prerequisite is stated instead of silently dropped from the order."""
    plan = _plan(
        weeks=(
            PlanWeek(week=1, activities=(_activity(ACTIVITY_ONE, depends_on=(ACTIVITY_FOUR,)),)),
            PlanWeek(week=2, activities=()),
        )
    )
    document = _document(plan)

    assert "This version names prerequisites it does not schedule:" in document.markdown
    assert f"`{ACTIVITY_FOUR}`" in document.markdown
    assert _prerequisite_ids(document.markdown) == [ACTIVITY_ONE]


def test_a_dependency_cycle_is_refused_rather_than_rendered() -> None:
    """No prerequisite order exists inside a cycle, so the projection refuses to claim one."""
    plan = _plan(
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    _activity(ACTIVITY_ONE, depends_on=(ACTIVITY_TWO,)),
                    _activity(ACTIVITY_TWO, depends_on=(ACTIVITY_ONE,)),
                ),
            ),
            PlanWeek(week=2, activities=()),
        )
    )

    with pytest.raises(ValueError, match="cycle"):
        _document(plan)


def test_a_narrative_is_inserted_verbatim_and_an_absent_one_is_marked() -> None:
    """Planner prose is rendered exactly as written, and a section without it says so."""
    document = _document()

    provided = {narrative.section: narrative.text for narrative in NARRATIVES}
    for entry in document.sections:
        if entry.section in provided:
            assert entry.narrative == provided[entry.section]
            assert entry.markdown.endswith(provided[entry.section])
            assert document.markdown.count(provided[entry.section]) == 1
            assert ABSENT_NARRATIVE not in entry.markdown
        else:
            assert entry.narrative is None
            assert entry.markdown.endswith(ABSENT_NARRATIVE)
    absent = [entry for entry in document.sections if entry.narrative is None]
    assert len(absent) == len(PlanSection) - len(NARRATIVES)
    for entry in absent:
        for text in provided.values():
            assert text not in entry.markdown


def test_two_narratives_for_one_section_are_refused() -> None:
    """One heading carries one paragraph, so two narratives for a section are ambiguous."""
    with pytest.raises(ValueError, match="two narratives"):
        _document(
            narratives=(
                STRATEGY_NARRATIVE,
                PlanNarrative(
                    section=PlanSection.PREPARATION_STRATEGY,
                    text="A second paragraph for the same section.",
                ),
            )
        )


def test_the_same_plan_version_renders_byte_identical_text() -> None:
    """Two renders of one version agree byte for byte, whatever order the records arrive in."""
    first = _document()
    second = build_plan_document(
        _plan(),
        objectives=tuple(reversed(OBJECTIVES)),
        narratives=tuple(reversed(NARRATIVES)),
        assumptions=ASSUMPTIONS,
    )

    assert first.markdown == second.markdown
    assert first.content_hash == second.content_hash == content_hash_of(first.markdown)


def test_the_content_hash_changes_only_when_the_document_changes() -> None:
    """The hash describes the Markdown, so an unchanged document cannot change it."""
    without = _document(narratives=())
    with_narrative = _document(narratives=(STRATEGY_NARRATIVE,))

    assert without.markdown != with_narrative.markdown
    assert without.content_hash != with_narrative.content_hash
    assert content_hash_of(with_narrative.markdown) == with_narrative.content_hash
    assert _document() == _document()


def test_the_markdown_is_the_assembled_sections_and_appendices() -> None:
    """One call produces both surfaces, so the export cannot diverge from the web view."""
    document = _document()

    cursor = -1
    for entry in (*document.sections, *document.appendices):
        position = document.markdown.find(entry.markdown)
        assert position > cursor
        cursor = position
    assert document.plan_id == PLAN_ID
    assert document.plan_version == PLAN_VERSION


def test_the_dependency_diagram_draws_exactly_the_recorded_edges() -> None:
    """The diagram's nodes and edges are the scheduled activities and their prerequisites."""
    document = _document()
    blocks = dict(_mermaid_blocks(document.markdown))

    dependencies = blocks[DEPENDENCIES_DIAGRAM_ID]
    assert dependencies.count('["Week') == 4
    assert re.findall(r"(a\d+) --> (a\d+)", dependencies) == [("a1", "a2"), ("a2", "a3")]
    capstone = blocks[CAPSTONE_DIAGRAM_ID]
    assert capstone.count('["Week') == 1
    assert capstone.count("This version declares no prerequisite edge") == 1


def test_a_hostile_record_value_cannot_add_structure() -> None:
    """A title or action cannot open a heading, a column, a label or a fence."""
    hostile = _activity(
        ACTIVITY_ONE,
        title=HOSTILE_TITLE,
        deliverable='A deliverable with "quotes" and a | pipe.',
    )
    plan = _plan(weeks=(PlanWeek(week=1, activities=(hostile,)), PlanWeek(week=2, activities=())))
    objectives = (
        _objective(OBJECTIVE_ALPHA, essential=True, action=HOSTILE_ACTION),
        _objective(OBJECTIVE_BETA, essential=False),
    )
    document = _document(plan, objectives=objectives)

    assert tuple(_top_level_headings(document.markdown)) == EXPECTED_HEADINGS
    assert "## Invented heading" not in _headings(document.markdown)
    assert set(_headings(document.markdown)) <= {
        *EXPECTED_HEADINGS,
        "### Uncovered objectives",
        "### Prerequisite order",
        "### Work sequence",
        "#### Week 1",
        "#### Week 2",
    }
    assert re.search(r"<\s*/?\s*[A-Za-z!][^<>]*>", _outside_fences(document.markdown)) is None
    rows = _table_rows(document.markdown, OBJECTIVE_TABLE_HEADER)
    assert len(rows[0]) == 6
    assert "a \\| b" in rows[0][2]
    assert "&lt;script&gt;" in rows[0][2]
    for identifier, body in _mermaid_blocks(document.markdown):
        assert identifier in {
            DEPENDENCIES_DIAGRAM_ID,
            TIME_ALLOCATION_DIAGRAM_ID,
            CAPSTONE_DIAGRAM_ID,
        }
        assert "```" not in body
        assert HOSTILE_TITLE not in body
    dependencies = dict(_mermaid_blocks(document.markdown))[DEPENDENCIES_DIAGRAM_ID]
    assert "#quot;atomic#quot;" in dependencies
    assert "#91;write#93;" in dependencies
    assert "#124;" in dependencies
    assert "#96;replay#96;" in dependencies
    assert "Ship the #quot;atomic#quot; #91;write#93; #124; guard" in dependencies


def test_an_absent_book_companion_is_stated_rather_than_invented() -> None:
    """Appendix A keeps its place and says no book records exist, naming no title or edition."""
    appendix = _appendix(_document(), PlanAppendix.BOOK_COMPANION)

    assert ABSENT_APPENDIX.format(appendix="book companion") in appendix
    assert "| Rank |" not in appendix
    assert "no book, edition or reading effort" not in appendix, (
        "the appendix states the records are absent instead of describing books nobody verified"
    )
    assert "those records are not part of this version" in appendix


def test_the_master_prompt_embeds_the_syllabus_and_no_learner_identity() -> None:
    """Appendix B restates every week, the criteria and the teaching loop, and no identity."""
    appendix = _appendix(_document(), PlanAppendix.MASTER_PROMPT)

    assert appendix.startswith("## Appendix B. Tutor master prompt")
    assert "````text" in appendix
    for week in (1, 2, 3):
        assert f"Week {week}" in appendix
    assert "THE COMPLETE 3-WEEK CURRICULUM" in appendix
    assert OBJECTIVE_ALPHA in appendix
    assert "The endpoint answers a replay without a second write." in appendix
    assert "Start Week 1, Lesson 1 now." in appendix
    assert OWNER not in appendix
    assert JOURNEY not in appendix
    assert PLAN_ID not in appendix


def test_a_persisted_document_reads_back_as_the_one_the_operation_rendered() -> None:
    """The stored version and a fresh render are the same document for the export and the web."""
    store = _DocumentStore()
    plan = _plan()

    persisted = persist_plan_document(
        store,
        SCOPE,
        plan,
        objectives=OBJECTIVES,
        narratives=NARRATIVES,
        assumptions=ASSUMPTIONS,
    )

    assert persisted == _document(plan)
    assert store.stored_document(SCOPE, PLAN_ID, PLAN_VERSION) == persisted
    assert len(store.writes) == 1
    again = persist_plan_document(
        store,
        SCOPE,
        plan,
        objectives=OBJECTIVES,
        narratives=NARRATIVES,
        assumptions=ASSUMPTIONS,
    )
    assert again == persisted
    assert len(store.writes) == 1, "a re-persist of one version writes nothing"


def test_a_stored_plan_version_is_never_rewritten_by_a_later_render() -> None:
    """A changed document under a stored version is refused, and nothing is written."""
    store = _DocumentStore()
    plan = _plan()
    stored = _document(plan, narratives=())
    store.store_document(SCOPE, stored)

    with pytest.raises(ConflictFailure) as raised:
        persist_plan_document(
            store,
            SCOPE,
            plan,
            objectives=OBJECTIVES,
            narratives=NARRATIVES,
            assumptions=ASSUMPTIONS,
        )

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert raised.value.details["field"] == "content_hash"
    assert store.stored_document(SCOPE, PLAN_ID, PLAN_VERSION) == stored
    assert len(store.writes) == 1


def test_the_projection_reads_nothing_outside_its_arguments() -> None:
    """No clock, file, socket or process is touched while a document is rendered."""
    with _effect_recorder() as events:
        _document()

    assert events == []


def _candidate(
    key: str,
    identifier: ActivityId,
    *,
    depends_on: tuple[str, ...] = (),
) -> ActivityCandidate:
    """Build one scheduler candidate of the synthetic proposal.

    Args:
        key: Call-scoped proposal key the scheduler orders by on a priority tie.
        identifier: Canonical identifier the runtime would mint.
        depends_on: Proposal keys of prerequisite activities.

    Returns:
        The candidate at priority zero, so the key alone breaks a ready-set tie.
    """
    return ActivityCandidate(
        key=key,
        id=identifier,
        title=f"The {key} step",
        activity_type="reading",
        objective_keys=("o1",),
        minutes=60,
        deliverable=f"The artefact of the {key} step.",
        rationale=f"The {key} step precedes the work that depends on it.",
        depends_on_keys=depends_on,
    )


def _request() -> ScheduleRequest:
    """Build one schedule request whose declaration order is not its work order.

    Returns:
        A one-week request with three chained activities declared out of order and enough capacity
        to place every one of them, so the plan's order is the scheduler's topological order.
    """
    return ScheduleRequest(
        plan_id=PLAN_ID,
        plan_version=1,
        input_versions=PIN,
        objectives=(
            ObjectiveCandidate(key="o1", objective=_objective(OBJECTIVE_ALPHA, essential=True)),
        ),
        activities=(
            _candidate("review", SCHEDULED_REVIEW, depends_on=("apply",)),
            _candidate("read", SCHEDULED_READ),
            _candidate("apply", SCHEDULED_APPLY, depends_on=("read",)),
        ),
        week_capacity_minutes=(600,),
    )


def test_the_in_memory_store_satisfies_the_document_port() -> None:
    """The double is a `PlanDocumentStore`, so the persistence tests exercise the real port."""
    store: PlanDocumentStore = _DocumentStore()
    document = _document()

    store.store_document(SCOPE, document)

    assert store.stored_document(SCOPE, PLAN_ID, PLAN_VERSION) == document
    assert store.stored_document(SCOPE, PLAN_ID, PLAN_VERSION + 1) is None
