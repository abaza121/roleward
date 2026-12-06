"""I4.06: the Obsidian export of one approved journey (Engine Spec §12; IDD §7.1; ADR-012).

Each test pins one clause of the delivery card.

* **One document, both surfaces.** The export renders the `PlanDocument` the web view reads: the
  eight sections and Appendix C are carried byte for byte, so a narrative change changes both and
  the export is not a second authoring path. A document projecting another plan version and a
  plan version still in proposal state are both refused.
* **Structure.** The artefact carries YAML front matter, the eight named sections in order, the
  weekly table with capacity and scheduled minutes, the progress checkboxes, appendices A (books),
  B (the master prompt) and C (sources and assumptions), the LKRES source manifest with versions and
  verification states, and the warning block.
* **Three meaningful diagrams.** At least three inert `mermaid` blocks with stable identifiers are
  derived from the records — source coverage, evidence versus activity and the reading path — and
  a hostile title cannot close a label or the fence.
* **Determinism.** The same records and the same instant render byte-identical Markdown with the
  same `content_hash`, whatever order the caller supplies collections in; a different instant
  changes only the recorded `generated_at` property.
* **Privacy.** No contact detail, employer identity or URL, private file path, source text, raw
  submitted answer or secret-shaped string reaches the rendered Markdown. The manifest never
  prints a locator and omits a snapshot no objective selected; free-text metadata passes a
  redaction guard.
* **Rights.** Every manifest entry carries its attribution, version, access and reuse licence, no
  copied page is embedded, and Appendix A is book metadata with a verification status.
* **Bounded output.** An oversized journey is refused with `PAYLOAD_TOO_LARGE`; a capped collection
  is truncated with a warning and an explicit omission line where it was cut.
* **Warnings are visible.** Every omission — an absent narrative, an unverified book, a limited
  or unavailable source, no evidence, omitted answers — appears in `warnings` and in the document,
  so the export never looks finished when a part is missing.

Everything here is synthetic and offline: no model is constructed, no network call is possible and
no clock but the injected one is read. The purity check uses an audit hook, as the projection suite
does.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Final

import pytest

from roleward.engine.contracts.assessment import Attempt
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.evidence import (
    AssistanceLevel,
    Evidence,
    EvidenceClaimDirection,
    EvidenceMethod,
)
from roleward.engine.contracts.export import JourneyExport, SourceManifestEntry
from roleward.engine.contracts.notebook import SourceEvaluationDecision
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
)
from roleward.engine.contracts.sources import (
    SourceAccessState,
    SourceReusePolicy,
)
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure
from roleward.engine.runtime.export import (
    ANSWERS_HEADING,
    DEFAULT_EXPORT_LIMITS,
    EVIDENCE_ACTIVITY_DIAGRAM_ID,
    EVIDENCE_HEADING,
    GROUNDING_RULES,
    NO_WARNING_SENTENCE,
    PROMPT_NO_SOURCES,
    READING_PATH_DIAGRAM_ID,
    SOURCE_COVERAGE_DIAGRAM_ID,
    SOURCE_MANIFEST_HEADING,
    WARNING_ANSWERS_INCLUDED,
    WARNING_ANSWERS_OMITTED,
    WARNING_BOOK_ABSENT,
    WARNING_BOOK_UNVERIFIED,
    WARNING_EVIDENCE_ABSENT,
    WARNING_METADATA_REDACTED,
    WARNING_NARRATIVE_ABSENT,
    WARNING_SOURCE_FACETS_OPEN,
    WARNING_SOURCE_LIMITED,
    WARNING_SOURCE_OMITTED,
    WARNING_SOURCE_PENDING,
    WARNING_SOURCE_UNAVAILABLE,
    WARNING_SOURCES_TRUNCATED,
    BookReference,
    BookVerification,
    ExportLimits,
    export_journey,
)
from roleward.engine.runtime.plan_projection import PROMPT_START, build_plan_document

#: The plan version every export renders unless a test says otherwise.
PLAN_ID: Final[str] = "plan:0190f3a0-2000-7000-8000-000000000001"
PLAN_VERSION: Final[int] = 3

#: The plan's two objectives; both are advanced by a scheduled activity.
OBJECTIVE_ALPHA: Final[str] = "objective:api-idempotency"
OBJECTIVE_BETA: Final[str] = "objective:concurrency-review"

#: The three scheduled activities, one per section-relevant type.
ACTIVITY_ONE: Final[str] = "activity:0190f3a0-2000-7000-8000-000000000011"
ACTIVITY_TWO: Final[str] = "activity:0190f3a0-2000-7000-8000-000000000012"
ACTIVITY_THREE: Final[str] = "activity:0190f3a0-2000-7000-8000-000000000013"

#: The two snapshots that serve an objective, and the two that serve none.
SOURCE_DOCS: Final[str] = "source:0190f3a0-2000-7000-8000-000000000031"
SOURCE_LIMITED: Final[str] = "source:0190f3a0-2000-7000-8000-000000000032"
SOURCE_JOB: Final[str] = "source:0190f3a0-2000-7000-8000-000000000033"
SOURCE_CV: Final[str] = "source:0190f3a0-2000-7000-8000-000000000034"

#: One accepted evidence record and the attempt it rests on.
EVIDENCE_ID: Final[str] = "evidence:0190f3a0-2000-7000-8000-000000000061"
ATTEMPT_ID: Final[str] = "attempt:0190f3a0-2000-7000-8000-000000000051"

#: Two canonical identifiers the manifest and the prompt link together.
PACK_ID: Final[str] = "pack:0190f3a0-2000-7000-8000-000000000041"
RESOURCE_ID: Final[str] = "resource:mdn-idempotency"

#: The export instant the default clock returns, and a later one a second clock returns.
INSTANT: Final[datetime] = datetime(2026, 1, 5, 10, 0, tzinfo=UTC)
LATER: Final[datetime] = datetime(2026, 1, 6, 11, 30, tzinfo=UTC)

#: The synthetic private markers the rendered Markdown must never carry.
PRIVATE_EMAIL: Final[str] = "learner@example.test"
PRIVATE_EMPLOYER: Final[str] = "Acme Analytics"
PRIVATE_EMPLOYER_URL: Final[str] = "https://jobs.acme-analytics.example/staff-backend"
PRIVATE_CV_PATH: Final[str] = "C:\\Users\\learner\\cv-backend.pdf"
PRIVATE_SECRET: Final[str] = "sk-live-5f4d1c2b9a7e"
PRIVATE_ANSWER: Final[str] = "MY RAW ANSWER: the retry loop writes twice"
PRIVATE_MARKERS: Final[tuple[str, ...]] = (
    PRIVATE_EMAIL,
    PRIVATE_EMPLOYER,
    PRIVATE_EMPLOYER_URL,
    PRIVATE_CV_PATH,
    PRIVATE_SECRET,
    PRIVATE_ANSWER,
)

#: A title carrying every character that could break a table cell, a Mermaid label or a fence,
#: followed by a line that would open a heading if the export rendered it verbatim.
HOSTILE_TITLE: Final[str] = (
    'Ship the "atomic" [write] | guard `replay` <b>now</b>\n## Invented heading'
)

#: A facet name with the same hostile characters, which the manifest and the prompt both print.
HOSTILE_FACET: Final[str] = 'version "{x}" [y] | `z`'

#: An answer body carrying a five-backtick fence and a heading, so the block must out-fence it.
HOSTILE_ANSWER: Final[str] = (
    "MY RAW ANSWER with ````\n`````python\nprint('double write')\n`````\n"
    "## Injected answer heading\n" + PRIVATE_SECRET
)

#: The eight section headings IDD §7.1 fixes, in order.
EXPECTED_SECTION_HEADINGS: Final[tuple[str, ...]] = (
    "## 1. Preparation strategy",
    "## 2. Weekly roadmap",
    "## 3. Main portfolio project",
    "## 4. Certification strategy",
    "## 5. Essential learning resources",
    "## 6. Interview preparation",
    "## 7. Progress tracking",
    "## 8. Personalised priorities",
)

#: The three appendix headings IDD §7.1 fixes, in order.
EXPECTED_APPENDIX_HEADINGS: Final[tuple[str, ...]] = (
    "## Appendix A. Book companion",
    "## Appendix B. Tutor master prompt",
    "## Appendix C. Sources and assumptions",
)

#: The properties the front matter publishes, in the order it publishes them.
EXPECTED_PROPERTIES: Final[tuple[str, ...]] = (
    "artifact",
    "plan",
    "plan_version",
    "approval_state",
    "plan_document_hash",
    "generated_at",
    "study_weeks",
    "scheduled_minutes",
    "capacity_minutes",
    "objectives",
    "sources",
    "books",
    "evidence",
    "attempts",
    "sections",
    "appendices",
    "warnings",
    "tags",
)

#: Audit events that would mean the export touched something outside its arguments.
EFFECT_EVENT_PREFIXES: Final[tuple[str, ...]] = ("open", "socket.", "subprocess.", "os.system")


def _activity(
    identifier: str,
    *,
    title: str,
    activity_type: str,
    minutes: int,
    objective: str,
    depends_on: tuple[str, ...] = (),
) -> Activity:
    """Build one scheduled activity of the synthetic plan.

    Args:
        identifier: `activity:<uuid7>` identifier of the activity.
        title: Title the sections and diagrams render.
        activity_type: Documented activity kind, which selects the typed section.
        minutes: Exact estimated effort.
        objective: The plan objective the activity advances.
        depends_on: Prerequisite activities, which must be scheduled earlier.

    Returns:
        The activity, with synthetic defaults for everything the test does not vary.
    """
    return Activity(
        id=identifier,
        title=title,
        activity_type=activity_type,
        objective_ids=(objective,),
        minutes=minutes,
        deliverable="A handler that answers a repeated request without a second write.",
        rationale="It closes the largest documented gap in the reviewed analysis.",
        resource_ids=(RESOURCE_ID,),
        depends_on=depends_on,
    )


def _objective(identifier: str) -> LearningObjective:
    """Build one objective record the plan targets.

    Args:
        identifier: `objective:<slug>` identifier of the objective.

    Returns:
        The objective at version 1 with one observable criterion.
    """
    return LearningObjective(
        id=identifier,
        target_id="skill:api-idempotency",
        observable_action="Make a repeated request produce one effect.",
        depth="apply",
        essential=True,
        evidence_criteria=("The endpoint answers a replay without a second write.",),
        version=1,
    )


#: The planner's commentary: two sections carry a narrative, the other six do not.
STRATEGY_NARRATIVE: Final[str] = "Target the coordination gap first."
STRATEGY_NARRATIVE_CHANGED: Final[str] = "Target the write path first, then the review."


def _plan(*, hostile_title: str | None = None) -> PlanVersion:
    """Build the approved three-week plan every export renders.

    Args:
        hostile_title: Title to use for the first activity, or `None` for the synthetic default.

    Returns:
        An approved plan version whose activities advance both declared objectives, with one week
        carrying project work, one review work and one interview rehearsal.
    """
    project_title = "Write the replay-safe endpoint" if hostile_title is None else hostile_title
    return PlanVersion(
        id=PLAN_ID,
        version=PLAN_VERSION,
        approval_state=PlanApprovalState.APPROVED,
        input_versions=(
            PlanInputVersion(kind=PlanInputKind.EVIDENCE, version=2),
            PlanInputVersion(kind=PlanInputKind.ONTOLOGY, version=1),
        ),
        objective_ids=(OBJECTIVE_ALPHA, OBJECTIVE_BETA),
        weeks=(
            PlanWeek(
                week=1,
                activities=(
                    _activity(
                        ACTIVITY_ONE,
                        title=project_title,
                        activity_type="project",
                        minutes=90,
                        objective=OBJECTIVE_ALPHA,
                    ),
                ),
            ),
            PlanWeek(
                week=2,
                activities=(
                    _activity(
                        ACTIVITY_TWO,
                        title="Review the concurrency window",
                        activity_type="review",
                        minutes=60,
                        objective=OBJECTIVE_BETA,
                    ),
                ),
            ),
            PlanWeek(
                week=3,
                activities=(
                    _activity(
                        ACTIVITY_THREE,
                        title="Rehearse the walkthrough",
                        activity_type="interview rehearsal",
                        minutes=40,
                        objective=OBJECTIVE_ALPHA,
                    ),
                ),
            ),
        ),
        week_capacity_minutes=(120, 90, 60),
        total_cap_minutes=300,
    )


def _document(
    plan: PlanVersion | None = None,
    *,
    narrative: str = STRATEGY_NARRATIVE,
) -> PlanDocument:
    """Render the plan document the web view would read for one plan version.

    Args:
        plan: Plan version to project, or the default approved plan.
        narrative: Text of the one supplied section narrative, which the export carries verbatim.

    Returns:
        The projection whose sections and Appendix C the export must carry unchanged.
    """
    source = _plan() if plan is None else plan
    return build_plan_document(
        source,
        objectives=(_objective(OBJECTIVE_ALPHA), _objective(OBJECTIVE_BETA)),
        narratives=(PlanNarrative(section=PlanSection.PREPARATION_STRATEGY, text=narrative),),
        assumptions=("The learner studies in four blocks per week.",),
    )


def _source(
    snapshot_id: str,
    *,
    title: str,
    publisher: str | None,
    locator: str,
    version: int = 1,
    access: SourceAccessState = SourceAccessState.AVAILABLE,
    reuse: SourceReusePolicy = SourceReusePolicy.PERMITTED,
    review: SourceEvaluationDecision = SourceEvaluationDecision.ACCEPTED,
    objectives: tuple[str, ...] = (),
    facets: tuple[str, ...] = (),
    packs: tuple[str, ...] = (PACK_ID,),
) -> SourceManifestEntry:
    """Build one metadata-only manifest entry of the synthetic journey.

    Args:
        snapshot_id: `source:<uuid7>` identifier of the snapshot.
        title: Human-readable title, which the export may print.
        publisher: Publisher name, or `None` when unknown.
        locator: URL or private file locator, which the export must never print.
        version: Exact snapshot version.
        access: Whether the content could be read.
        reuse: What may be stored and shown (the licence the manifest reports).
        review: The reviewed verification decision.
        objectives: Objectives the snapshot was selected for; empty means no pack selected it.
        facets: Facets the pack could not resolve.
        packs: Packs that selected the snapshot.

    Returns:
        The manifest entry, with a fixed fetch instant.
    """
    return SourceManifestEntry(
        snapshot_id=snapshot_id,
        version=version,
        # `SourceTitle` is an `Annotated[str, ...]` contract alias, so the plain string is the
        # value the entry validates; the constraints are checked by the model that receives it.
        title=title,
        publisher=publisher,
        locator=locator,
        fetched_at=INSTANT,
        access_state=access,
        reuse_policy=reuse,
        review=review,
        pack_ids=() if objectives else packs,
        objective_ids=objectives,
        unresolved_facets=facets,
    )


#: The four manifest entries: two behind an objective, two not selected by any pack.
SOURCES: Final[tuple[SourceManifestEntry, ...]] = (
    _source(
        SOURCE_DOCS,
        title=f"Framework idempotency guide (see {PRIVATE_EMAIL})",
        publisher="Synthetic docs publisher",
        locator="https://example.test/docs/idempotency",
        version=3,
        review=SourceEvaluationDecision.LIMITED,
        objectives=(OBJECTIVE_ALPHA,),
        facets=("framework-specific validation",),
    ),
    _source(
        SOURCE_LIMITED,
        title="Concurrency primitives reference",
        publisher="Synthetic reference publisher",
        locator="https://example.test/reference/concurrency",
        version=2,
        access=SourceAccessState.UNAVAILABLE,
        reuse=SourceReusePolicy.METADATA_ONLY,
        review=SourceEvaluationDecision.PENDING_REVIEW,
        objectives=(OBJECTIVE_BETA,),
    ),
    _source(
        SOURCE_JOB,
        title=f"Staff Backend Engineer — {PRIVATE_EMPLOYER}",
        publisher=PRIVATE_EMPLOYER,
        locator=PRIVATE_EMPLOYER_URL,
        access=SourceAccessState.UNAVAILABLE,
        reuse=SourceReusePolicy.METADATA_ONLY,
        review=SourceEvaluationDecision.PENDING_REVIEW,
    ),
    _source(
        SOURCE_CV,
        title="Curriculum vitae of the learner",
        publisher=None,
        locator=PRIVATE_CV_PATH,
        reuse=SourceReusePolicy.METADATA_ONLY,
        review=SourceEvaluationDecision.ACCEPTED,
    ),
)

#: Two book references: one checked with a mapped effort, one never checked.
BOOKS: Final[tuple[BookReference, ...]] = (
    BookReference(
        title="Designing Data-Intensive Applications",
        author="Martin Kleppmann",
        verification=BookVerification.VERIFIED,
        reading_effort_minutes=240,
        official_alternative="The author's public errata",
    ),
    BookReference(
        title=HOSTILE_TITLE,
        author='Nygard "Michael" [Release It!]',
        verification=BookVerification.UNVERIFIED,
    ),
)

#: One accepted, independent evidence record for the first activity.
EVIDENCE: Final[tuple[Evidence, ...]] = (
    Evidence(
        id=EVIDENCE_ID,
        skill_id="skill:api-idempotency",
        objective_id=OBJECTIVE_ALPHA,
        scope="One endpoint in one service",
        method=EvidenceMethod.PASTED_CODE,
        claim_direction=EvidenceClaimDirection.SUPPORTS,
        assistance_level=AssistanceLevel.UNASSISTED,
        attempt_id=ATTEMPT_ID,
        rubric_version="rubric/replay-safety/v1",
        observed_at=INSTANT,
    ),
)

#: One submitted attempt whose answer text carries every private marker.
ATTEMPTS: Final[tuple[Attempt, ...]] = (
    Attempt(
        id=ATTEMPT_ID,
        activity_id=ACTIVITY_ONE,
        lesson_version=1,
        rubric_id="rubric:replay-safety",
        rubric_version="rubric/replay-safety/v1",
        attempt_number=1,
        response=HOSTILE_ANSWER,
        assistance=AssistanceLevel.UNASSISTED,
        submitted_at=INSTANT,
    ),
)


def _export(
    *,
    document: PlanDocument | None = None,
    plan: PlanVersion | None = None,
    clock: Callable[[], datetime] | None = None,
    source_manifest: Sequence[SourceManifestEntry] | None = None,
    books: Sequence[BookReference] | None = None,
    evidence: Sequence[Evidence] | None = None,
    attempts: Sequence[Attempt] | None = None,
    include_submitted_answers: bool = False,
    limits: ExportLimits | None = None,
) -> JourneyExport:
    """Render the default export, with only the parts a test varies replaced.

    Args:
        document: Plan document to export, or the default projection.
        plan: Plan version to export, or the default approved plan.
        clock: Clock returning the export instant, or a fixed instant.
        source_manifest: Manifest entries, or the four synthetic ones.
        books: Book references, or the two synthetic ones.
        evidence: Evidence records, or the one synthetic one.
        attempts: Attempts, or the one synthetic one.
        include_submitted_answers: Whether to carry the answer text.
        limits: Export bounds, or the module defaults.

    Returns:
        The validated export.
    """
    source_plan = _plan() if plan is None else plan
    return export_journey(
        _document(source_plan) if document is None else document,
        source_plan,
        clock=(lambda: INSTANT) if clock is None else clock,
        source_manifest=SOURCES if source_manifest is None else source_manifest,
        books=BOOKS if books is None else books,
        evidence=EVIDENCE if evidence is None else evidence,
        attempts=ATTEMPTS if attempts is None else attempts,
        include_submitted_answers=include_submitted_answers,
        limits=DEFAULT_EXPORT_LIMITS if limits is None else limits,
    )


def _front_matter(markdown: str) -> dict[str, str]:
    """Parse the YAML front matter of one exported note into its raw property values.

    Args:
        markdown: Markdown the export returned.

    Returns:
        The property values as the file spells them, quoted strings included. The parser is
        deliberately dumb — a two-part split on the first `: ` — because the export writes only
        engine-owned scalars, and a strict YAML reader would be a new dependency this card cannot
        add.
    """
    lines = markdown.splitlines()
    assert lines[0] == "---", "the document must open with a YAML front matter marker"
    closing = lines.index("---", 1)
    properties: dict[str, str] = {}
    for line in lines[1:closing]:
        key, separator, value = line.partition(": ")
        assert separator, f"front matter line {line!r} is not a key and a value"
        properties[key] = value
    return properties


def _unquote(value: str) -> str:
    """Return one front-matter scalar without its surrounding double quotes.

    Args:
        value: Raw property value from the front matter.

    Returns:
        The value, or the input unchanged when it is not quoted.
    """
    if value.startswith('"') and value.endswith('"') and len(value) >= 2:
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return value


def _fenced_blocks(markdown: str) -> tuple[tuple[str, str, str], ...]:
    """Return every fenced block of one note as its fence, info string and body.

    Args:
        markdown: Markdown the export returned.

    Returns:
        One `(fence, info, body)` triple per block, in document order. A block whose fence never
        closes is a failure rather than an empty result, because an unterminated fence is exactly
        what a hostile title would cause.

    Raises:
        AssertionError: If a block is never closed by a fence of its own length.
    """
    lines = markdown.splitlines()
    blocks: list[tuple[str, str, str]] = []
    position = 0
    while position < len(lines):
        opening = re.match(r"^(`{3,})([^`]*)$", lines[position])
        # A run of backticks with no info string closes a block; only an opening starts one.
        if opening is None or not opening.group(2):
            position += 1
            continue
        fence, info = opening.group(1), opening.group(2)
        body: list[str] = []
        position += 1
        while position < len(lines) and lines[position] != fence:
            body.append(lines[position])
            position += 1
        assert position < len(lines), f"an unterminated fence at {lines[position - 1]!r}"
        blocks.append((fence, info, "\n".join(body)))
        position += 1
    return tuple(blocks)


def _mermaid_blocks(markdown: str) -> tuple[tuple[str, str], ...]:
    """Return the fence and body of every fenced `mermaid` block.

    Args:
        markdown: Markdown the export returned.

    Returns:
        One `(fence, body)` pair per diagram, in document order.
    """
    return tuple(
        (fence, body) for fence, info, body in _fenced_blocks(markdown) if info == "mermaid"
    )


def _block_containing(markdown: str, needle: str) -> tuple[str, str]:
    """Return the fenced block that contains one text, whatever its language.

    Args:
        markdown: Markdown the export returned.
        needle: Text the block must contain.

    Returns:
        The fence and the body of the first block containing `needle`.

    Raises:
        AssertionError: If no fenced block contains the text, which would mean a value an export may
            only carry inert was rendered as document structure.
    """
    for fence, _, body in _fenced_blocks(markdown):
        if needle in body:
            return fence, body
    raise AssertionError(f"{needle!r} is not inside any fenced block")


def _diagram_ids(markdown: str) -> tuple[str, ...]:
    """Return the stable identifier of every Mermaid block, asserting each declares one.

    Args:
        markdown: Markdown the export returned.

    Returns:
        The identifiers in document order, so a test can prove they are unique and stable.
    """
    identifiers: list[str] = []
    for _, body in _mermaid_blocks(markdown):
        first = body.splitlines()[0] if body.splitlines() else ""
        assert first.startswith("%% id: "), f"a diagram carries no stable id: {first!r}"
        identifiers.append(first.removeprefix("%% id: "))
    return tuple(identifiers)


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


def _appendix(exported: JourneyExport | PlanDocument, appendix: PlanAppendix) -> str:
    """Return the Markdown of one appendix the export carries.

    Args:
        exported: Export or plan document to read; both carry the same three appendices, so one
            test can compare the export's copy against the document it rendered from.
        appendix: Which of the three appendices to return.

    Returns:
        The appendix body. Both models carry the same three appendices in canonical order.
    """
    for entry in exported.appendices:
        if entry.appendix is appendix:
            return entry.markdown
    raise AssertionError(f"the export carries no {appendix.value} appendix")


def test_the_export_carries_the_plan_document_the_web_view_reads() -> None:
    """The eight sections and Appendix C are the plan document's own bytes, not a re-render."""
    document = _document()
    exported = _export(document=document)

    assert exported.sections == document.sections
    for section in document.sections:
        assert section.markdown in exported.markdown
    assert _appendix(exported, PlanAppendix.SOURCES_AND_ASSUMPTIONS) == _appendix(
        document, PlanAppendix.SOURCES_AND_ASSUMPTIONS
    )
    assert _unquote(_front_matter(exported.markdown)["plan_document_hash"]) == document.content_hash


def test_a_plan_document_change_changes_the_export_and_its_hash() -> None:
    """One narrative edit changes both surfaces, so the export is not a second authoring path."""
    first = _export(document=_document(narrative=STRATEGY_NARRATIVE))
    second = _export(document=_document(narrative=STRATEGY_NARRATIVE_CHANGED))

    assert STRATEGY_NARRATIVE in first.markdown
    assert STRATEGY_NARRATIVE not in second.markdown
    assert STRATEGY_NARRATIVE_CHANGED in second.markdown
    assert first.content_hash != second.content_hash
    assert content_hash_of(second.markdown) == second.content_hash


def test_the_export_refuses_a_document_that_projects_another_version() -> None:
    """A document rendered for another version is never exported under this one."""
    plan = _plan()
    stale_plan = PlanVersion.model_validate({**plan.model_dump(), "version": PLAN_VERSION + 1})
    stale_document = build_plan_document(
        stale_plan,
        objectives=(_objective(OBJECTIVE_ALPHA), _objective(OBJECTIVE_BETA)),
        narratives=(PlanNarrative(section=PlanSection.PREPARATION_STRATEGY, text="Stale."),),
    )
    with pytest.raises(ConflictFailure) as raised:
        _export(document=stale_document, plan=plan)

    assert raised.value.code is ErrorCode.STALE_VERSION
    assert raised.value.details["expected_version"] == PLAN_VERSION
    assert raised.value.details["actual_version"] == PLAN_VERSION + 1


def test_a_proposed_plan_version_is_refused_rather_than_exported() -> None:
    """Only an approved version is exported, as the `JourneyExport` contract states."""
    plan = _plan()
    proposed = PlanVersion.model_validate(
        {**plan.model_dump(), "approval_state": PlanApprovalState.PROPOSED.value}
    )
    document = build_plan_document(
        proposed,
        objectives=(_objective(OBJECTIVE_ALPHA), _objective(OBJECTIVE_BETA)),
        narratives=(PlanNarrative(section=PlanSection.PREPARATION_STRATEGY, text="Draft."),),
    )
    with pytest.raises(ValidationFailure) as raised:
        _export(document=document, plan=proposed)

    assert raised.value.code is ErrorCode.POLICY_REJECTED
    assert raised.value.details["field"] == "approval_state"


def test_an_export_that_omits_nothing_says_so_rather_than_looking_empty() -> None:
    """A complete export states that nothing was omitted instead of an empty warning block."""
    plan = _plan()
    document = build_plan_document(
        plan,
        objectives=(_objective(OBJECTIVE_ALPHA), _objective(OBJECTIVE_BETA)),
        narratives=tuple(
            PlanNarrative(section=section, text=f"Narrative for {section.value}.")
            for section in PlanSection
        ),
    )
    complete_source = _source(
        SOURCE_DOCS,
        title="Framework idempotency guide",
        publisher="Synthetic docs publisher",
        locator="https://example.test/docs/idempotency",
        objectives=(OBJECTIVE_ALPHA,),
    )
    exported = _export(
        document=document,
        plan=plan,
        source_manifest=(complete_source,),
        books=(
            BookReference(
                title="Designing Data-Intensive Applications",
                author="Martin Kleppmann",
                verification=BookVerification.VERIFIED,
                reading_effort_minutes=240,
            ),
        ),
        attempts=(),
    )

    assert exported.warnings == ()
    assert NO_WARNING_SENTENCE in exported.markdown
    assert _front_matter(exported.markdown)["warnings"] == "0"
    assert "| `export_" not in exported.markdown


def test_the_export_publishes_yaml_front_matter_and_the_canonical_structure() -> None:
    """The note carries YAML properties, the eight sections, the appendices and the added blocks."""
    exported = _export()
    properties = _front_matter(exported.markdown)

    assert tuple(properties) == EXPECTED_PROPERTIES
    assert _unquote(properties["artifact"]) == "roleward-journey-export"
    assert _unquote(properties["plan"]) == PLAN_ID
    assert properties["plan_version"] == str(PLAN_VERSION)
    assert _unquote(properties["generated_at"]) == "2026-01-05T10:00:00Z"
    assert properties["study_weeks"] == "3"
    assert properties["scheduled_minutes"] == "190"
    assert properties["capacity_minutes"] == "270"
    assert properties["sources"] == "2"
    assert properties["books"] == "2"
    assert properties["evidence"] == "1"
    assert properties["attempts"] == "1"
    assert properties["sections"] == "8"
    assert properties["appendices"] == "3"
    assert properties["warnings"] == str(len(exported.warnings))
    quoted = {
        "artifact",
        "plan",
        "approval_state",
        "plan_document_hash",
        "generated_at",
        "tags",
    }
    for key, value in properties.items():
        if key in quoted:
            assert value.startswith('"') or value.startswith("["), f"{key} is not quoted"
        else:
            assert value.isdigit(), f"{key} must be a count, got {value!r}"
    for marker in PRIVATE_MARKERS:
        assert marker not in "\n".join(f"{key}: {value}" for key, value in properties.items())
    headings = [line for line in exported.markdown.splitlines() if line.startswith("## ")]
    assert headings[0] == "## Export warnings"
    assert tuple(headings[1:9]) == EXPECTED_SECTION_HEADINGS
    assert tuple(headings[9:12]) == EXPECTED_APPENDIX_HEADINGS
    assert tuple(headings[12:]) == (SOURCE_MANIFEST_HEADING, EVIDENCE_HEADING)
    for link in (
        "[[#1. Preparation strategy]]",
        "[[#8. Personalised priorities]]",
        f"[[#{SOURCE_MANIFEST_HEADING.removeprefix('## ')}]]",
    ):
        assert link in exported.markdown


def test_the_weekly_table_and_checkboxes_come_from_the_plan_version() -> None:
    """Every week's capacity, scheduled minutes and checkbox are the plan's own figures."""
    exported = _export()
    rows = (
        "| 1 | 120 | 90 | 1 |",
        "| 2 | 90 | 60 | 1 |",
        "| 3 | 60 | 40 | 1 |",
    )
    for row in rows:
        assert row in exported.markdown
    assert "| Week | Capacity (minutes) | Scheduled (minutes) | Activities |" in exported.markdown
    checkboxes = [line for line in exported.markdown.splitlines() if line.startswith("- [ ] Week ")]
    assert len(checkboxes) == 3


def test_the_export_carries_three_meaningful_mermaid_sources_with_stable_ids() -> None:
    """The added diagrams derive from records, declare stable ids and are the only fenced blocks."""
    exported = _export()
    identifiers = _diagram_ids(exported.markdown)

    assert set(identifiers) >= {
        SOURCE_COVERAGE_DIAGRAM_ID,
        EVIDENCE_ACTIVITY_DIAGRAM_ID,
        READING_PATH_DIAGRAM_ID,
    }
    assert len(identifiers) >= 3
    assert len(set(identifiers)) == len(identifiers), "two diagrams share one identifier"
    bodies = {
        _diagram_ids(exported.markdown)[position]: body
        for position, (_, body) in enumerate(_mermaid_blocks(exported.markdown))
    }
    assert OBJECTIVE_ALPHA in bodies[SOURCE_COVERAGE_DIAGRAM_ID]
    assert "framework-specific validation" in bodies[SOURCE_COVERAGE_DIAGRAM_ID]
    assert EVIDENCE_ID in bodies[EVIDENCE_ACTIVITY_DIAGRAM_ID]
    assert "skill:api-idempotency" in bodies[EVIDENCE_ACTIVITY_DIAGRAM_ID]
    assert "Designing Data-Intensive Applications" in bodies[READING_PATH_DIAGRAM_ID]
    assert "240 minutes" in bodies[READING_PATH_DIAGRAM_ID]
    for _, body in _mermaid_blocks(exported.markdown):
        assert body.count("`") == 0, "a diagram body carries a backtick that could close the fence"


def test_a_hostile_title_cannot_close_a_mermaid_label_or_the_fence() -> None:
    """A record title is escaped everywhere it reaches a diagram, a cell or a prompt."""
    hostile_plan = _plan(hostile_title=HOSTILE_TITLE)
    hostile_sources = (
        _source(
            SOURCE_DOCS,
            title="Framework guide [with] {quoted} | `names`",
            publisher="Synthetic docs publisher",
            locator="https://example.test/docs/hostile",
            objectives=(OBJECTIVE_ALPHA,),
            facets=(HOSTILE_FACET,),
        ),
    )
    exported = _export(
        document=_document(hostile_plan), plan=hostile_plan, source_manifest=hostile_sources
    )
    bodies = [body for _, body in _mermaid_blocks(exported.markdown)]
    coverage = next(
        body
        for identifier, body in (
            (_diagram_ids(exported.markdown)[position], block)
            for position, block in enumerate(bodies)
        )
        if identifier == SOURCE_COVERAGE_DIAGRAM_ID
    )
    assert HOSTILE_FACET.splitlines()[0] not in coverage
    assert "#124;" in coverage and "#quot;" in coverage and "#96;" in coverage

    assert "#quot;" in exported.markdown
    assert "#91;" in exported.markdown and "#93;" in exported.markdown
    assert "#96;" in exported.markdown
    assert "\n## Invented heading" not in exported.markdown
    for body in bodies:
        assert HOSTILE_TITLE.splitlines()[1] not in body
        for label in re.findall(r'\["(.*?)"\]', body):
            assert '"' not in label, f"a label is not escaped: {label!r}"
            assert "\n" not in label
    for fence, body in _mermaid_blocks(exported.markdown):
        assert len(fence) > max((len(run) for run in re.findall(r"`+", body)), default=0)
    assert len(_fenced_blocks(exported.markdown)) == len(_mermaid_blocks(exported.markdown)) + 1
    appendix = _appendix(exported, PlanAppendix.BOOK_COMPANION)
    hostile_row = next(line for line in appendix.splitlines() if "Release It!" in line)
    assert "\\|" in hostile_row, "a pipe inside a book title must not add a table column"


def test_rendering_is_deterministic_for_the_same_records_and_instant() -> None:
    """Identical records and instant render identical bytes, whatever order the caller supplies."""
    first = _export()
    second = _export()
    reordered = _export(
        source_manifest=tuple(reversed(SOURCES)),
        books=tuple(reversed(BOOKS)),
        evidence=tuple(reversed(EVIDENCE)),
        attempts=tuple(reversed(ATTEMPTS)),
    )

    assert first.markdown == second.markdown == reordered.markdown
    assert first.content_hash == second.content_hash == reordered.content_hash
    assert first.warnings == reordered.warnings
    assert first.source_manifest == reordered.source_manifest
    assert first.master_prompt == reordered.master_prompt


def test_a_different_instant_changes_only_the_recorded_timestamp() -> None:
    """The clock is one property: ordering and every other value stay byte-identical."""
    first = _export(clock=lambda: INSTANT)
    second = _export(clock=lambda: LATER)

    assert "2026-01-05T10:00:00Z" in first.markdown
    assert "2026-01-05T10:00:00Z" not in second.markdown
    assert first.markdown.replace("2026-01-05T10:00:00Z", "2026-01-06T11:30:00Z") == (
        second.markdown
    )
    differing = [
        pair
        for pair in zip(first.markdown.splitlines(), second.markdown.splitlines(), strict=True)
        if pair[0] != pair[1]
    ]
    assert len(differing) == 1
    assert differing[0][0].startswith("generated_at: ")
    assert first.content_hash != second.content_hash
    assert _diagram_ids(first.markdown) == _diagram_ids(second.markdown)


def test_the_export_carries_no_private_marker_or_secret_shaped_string() -> None:
    """The default export omits contact details, the employer, its URL, paths and answer text."""
    exported = _export()

    for marker in PRIVATE_MARKERS:
        assert marker not in exported.markdown
        assert marker not in exported.master_prompt.text
    assert SOURCE_JOB not in exported.markdown
    assert SOURCE_CV not in exported.markdown
    assert {entry.snapshot_id for entry in exported.source_manifest} == {
        SOURCE_DOCS,
        SOURCE_LIMITED,
    }
    for entry in SOURCES:
        assert entry.locator not in exported.master_prompt.text
    assert WARNING_SOURCE_OMITTED in {warning.code for warning in exported.warnings}
    assert WARNING_METADATA_REDACTED in {warning.code for warning in exported.warnings}
    assert "[redacted]" in exported.markdown


def test_the_manifest_carries_attribution_licence_and_verification_without_a_locator() -> None:
    """Each published source states who published it, its version, access, licence and review."""
    exported = _export()
    manifest = "\n".join(
        line for line in exported.markdown.splitlines() if line.startswith("| `source:")
    )

    assert f"`{SOURCE_DOCS}`" in manifest
    assert "Framework idempotency guide" in manifest
    assert "Synthetic docs publisher" in manifest
    assert "| 3 |" in manifest
    assert "2026-01-05" in manifest
    assert "available" in manifest and "unavailable" in manifest
    assert "permitted" in manifest and "metadata_only" in manifest
    assert "limited" in manifest and "pending_review" in manifest
    for entry in SOURCES:
        assert entry.locator not in exported.markdown
    assert tuple(entry.snapshot_id for entry in exported.source_manifest) == (
        SOURCE_DOCS,
        SOURCE_LIMITED,
    )
    assert exported.master_prompt.source_snapshot_ids == (SOURCE_DOCS, SOURCE_LIMITED)


def test_a_repeated_snapshot_in_the_manifest_is_refused() -> None:
    """One snapshot described twice would make its version and review state ambiguous."""
    with pytest.raises(ValueError) as raised:
        _export(source_manifest=(SOURCES[0], SOURCES[0]))

    assert "names one snapshot twice" in str(raised.value)


def test_a_naive_clock_is_refused_rather_than_stamping_local_time() -> None:
    """The instant must carry a timezone, or two machines would render different bytes."""
    naive = datetime(2026, 1, 5, 10, 0)
    with pytest.raises(ValueError) as raised:
        _export(clock=lambda: naive)

    assert "timezone-aware" in str(raised.value)


def test_an_oversized_export_is_refused_rather_than_silently_truncated() -> None:
    """A document beyond its byte budget is refused; a budget that bounds nothing is rejected."""
    with pytest.raises(ValidationFailure) as raised:
        _export(limits=ExportLimits(max_bytes=400))

    assert raised.value.code is ErrorCode.PAYLOAD_TOO_LARGE
    assert raised.value.details["field"] == "markdown"
    assert raised.value.details["limit"] == 400
    assert str(400) in raised.value.message

    with pytest.raises(ValueError) as budget:
        ExportLimits(max_bytes=0)
    assert "max_bytes" in str(budget.value)


def test_a_capped_collection_is_truncated_with_a_visible_omission() -> None:
    """A cap cuts the block, says so where it cut, and records a warning."""
    exported = _export(limits=ExportLimits(max_sources=1))

    assert len(exported.source_manifest) == 1
    assert WARNING_SOURCES_TRUNCATED in {warning.code for warning in exported.warnings}
    assert "1 further source is omitted here" in exported.markdown
    assert _front_matter(exported.markdown)["sources"] == "1"


def test_every_omission_appears_in_warnings_and_the_document_says_so() -> None:
    """The export never looks finished: every missing part is in `warnings` and in the note."""
    exported = _export(books=(), evidence=())

    codes = {warning.code for warning in exported.warnings}
    assert {
        WARNING_NARRATIVE_ABSENT,
        WARNING_BOOK_ABSENT,
        WARNING_SOURCE_LIMITED,
        WARNING_SOURCE_PENDING,
        WARNING_SOURCE_UNAVAILABLE,
        WARNING_SOURCE_FACETS_OPEN,
        WARNING_SOURCE_OMITTED,
        WARNING_METADATA_REDACTED,
        WARNING_EVIDENCE_ABSENT,
        WARNING_ANSWERS_OMITTED,
    } <= codes
    assert "this appendix names no book" in _appendix(exported, PlanAppendix.BOOK_COMPANION)
    assert "No accepted evidence record is carried" in exported.markdown
    warning_rows = [
        line for line in exported.markdown.splitlines() if line.startswith("| `export_")
    ]
    assert len(warning_rows) == len(exported.warnings)
    assert _front_matter(exported.markdown)["warnings"] == str(len(exported.warnings))
    for warning in exported.warnings:
        assert warning.message in exported.markdown.replace("\\|", "|")


def test_a_journey_without_sources_states_that_rather_than_inventing_citations() -> None:
    """No selected source means an honest empty manifest, not a citation nobody authorised."""
    exported = _export(source_manifest=())

    assert exported.source_manifest == ()
    assert "the manifest lists nothing" in exported.markdown
    assert "no source is linked to an objective in this version" in exported.markdown
    assert exported.master_prompt.source_snapshot_ids == ()
    assert PROMPT_NO_SOURCES in exported.master_prompt.text


def test_an_unverified_book_is_marked_and_warned_about() -> None:
    """Appendix A lists a book as metadata with its verification status and no book text."""
    exported = _export()

    assert WARNING_BOOK_UNVERIFIED in {warning.code for warning in exported.warnings}
    appendix = _appendix(exported, PlanAppendix.BOOK_COMPANION)
    assert "| Book | Author | Verification |" in appendix
    assert "Designing Data-Intensive Applications" in appendix
    assert "verified" in appendix and "unverified" in appendix
    assert "240" in appendix
    assert "Verified references map to 240 minutes" in appendix
    assert READING_PATH_DIAGRAM_ID in exported.markdown
    assert "no chapter, page or sentence" in appendix


def test_raw_submitted_answers_are_omitted_by_default_and_fenced_when_asked_for() -> None:
    """The default names the attempt only; the opt-in answer stays inert inside a longer fence."""
    default = _export()
    requested = _export(include_submitted_answers=True)

    assert ATTEMPT_ID in default.markdown
    assert HOSTILE_ANSWER not in default.markdown
    assert PRIVATE_SECRET not in default.markdown
    assert WARNING_ANSWERS_OMITTED in {warning.code for warning in default.warnings}
    assert ANSWERS_HEADING not in default.markdown

    assert HOSTILE_ANSWER in requested.markdown
    assert WARNING_ANSWERS_INCLUDED in {warning.code for warning in requested.warnings}
    fence, body = _block_containing(requested.markdown, HOSTILE_ANSWER)
    assert len(fence) > max((len(run) for run in re.findall(r"`+", body)), default=0)


def test_the_master_prompt_embeds_the_syllabus_and_the_grounding_rules() -> None:
    """Appendix B's prompt is the document's own prompt plus source selection and grounding."""
    exported = _export()
    prompt = exported.master_prompt.text

    assert "THE COMPLETE 3-WEEK CURRICULUM" in prompt
    assert "Write the replay-safe endpoint" in prompt
    assert prompt.rstrip().endswith(PROMPT_START)
    for rule in GROUNDING_RULES:
        assert rule in prompt
    assert f"{SOURCE_DOCS} version 3" in prompt
    assert "SOURCES TO TEACH FROM" in prompt
    assert "SOURCE SELECTION AND GROUNDING RULES" in prompt
    assert PRIVATE_EMAIL not in prompt
    assert PRIVATE_EMPLOYER not in prompt
    assert PRIVATE_EMPLOYER_URL not in prompt
    assert exported.master_prompt.objective_ids == (OBJECTIVE_ALPHA, OBJECTIVE_BETA)
    appendix = _appendix(exported, PlanAppendix.MASTER_PROMPT)
    assert prompt in _block_containing(appendix, "THE COMPLETE 3-WEEK CURRICULUM")[1]


def test_the_export_reads_nothing_outside_its_arguments() -> None:
    """No file, socket or process is touched while the export renders; the clock is injected."""
    with _effect_recorder() as events:
        _export()

    assert events == []
