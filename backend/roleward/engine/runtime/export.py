"""Deterministic Obsidian export of one approved journey (I4.06; Engine Spec §12; IDD §7.1).

Engine Spec §12 requires the engine to export "one complete `obsidian.md` from approved structured
records", to keep the eight curriculum sections in order, to append A the book companion, B the
copy-ready anonymised tutor master prompt and C sources and assumptions, and to add "YAML
properties, progress checkboxes, internal section links and at least three meaningful Mermaid
diagrams". IDD §7.1
adds the privacy rule ("No contact details or unnecessary private identifiers in the portable tutor
prompt") and LKRES §8 requires the source manifest with "objective links, snapshot versions,
access/verification states and uncovered facets".

One document, both surfaces
---------------------------
`export_journey` takes the `PlanDocument` the web view already reads — it does not re-render the
curriculum. The eight sections are carried byte for byte, Appendix C is carried byte for byte, and
Appendix B's prompt is extracted from that same appendix and extended with the manifest and the
grounding rules the projection cannot know about. A change to the plan document therefore changes
the export, and a document that projects another plan or version is refused (`STALE_VERSION`)
instead of being rendered under a version the learner never approved (ADR-012 D-17). A plan version
still in proposal state is refused too (`POLICY_REJECTED`), because the export is defined over an
approved curriculum and a draft must not be handed on as one.

The export is a *derived* artefact: it writes no record, mints no identifier, opens no
connection, calls no model and reads no clock of its own. The caller injects the clock, so two runs
with the same records and the same instant produce byte-identical Markdown and the same
`content_hash`.

What the export adds, and what it may never add
-----------------------------------------------
Three blocks exist only here: the source manifest (metadata only), the evidence-versus-activity
block (the §12 distinction), and Appendix A's book companion (metadata only, with a verification
status). Each derived diagram is an inert fenced `mermaid` block whose first body line is a stable
`%% id:` comment, and every record value placed in a label is entity-escaped so a title cannot close
a label, a node shape or the fence. Outside the diagrams, record text is collapsed to one line, its
pipes are escaped and its angle brackets become entities, so a title the planner wrote cannot add a
column, a heading or a tag.

Privacy is structural rather than editorial:

* The manifest **never prints a locator**. A locator can be a private file path or the employer's
  own posting URL (LKRES §3 names both kinds), so it stays inside the application where the citation
  is
  authorised; the snapshot identifier and version locate the source for an authorised reader
  (Engine Spec §12 "avoid raw CV contact details … and the exact employer identity or URL").
* The manifest **lists only sources linked to an objective**. A snapshot no pack selected is not a
  source behind the plan (LKRES §8 "by objective"), and a CV or job-text snapshot — the record that
  names a person or an employer — carries no objective link. Unlinked entries are omitted with a
  warning rather than printed.
* Free-text metadata the export prints (source titles and publishers, book references, facets)
  passes through a redaction guard that removes links, email addresses, long digit runs and private
  paths,
  and records a warning when it did. It is defence in depth for metadata, not a licence to pass a
  private record.
* Submitted answers exist in no block unless the caller asks for them (`include_submitted_answers`),
  and then only the learner's own text inside a fence longer than any backtick run it carries. A
  default export lists the attempt, activity, assistance and rubric version and never the answer.
* Source text, excerpts, bytes and file paths are not representable in any input of this module.

Rights and honesty
------------------
Appendix A is metadata only: a book reference names title, author, a verification status and the
mapped reading effort — never a chapter, a page or a sentence of the book — and an unverified
reference is marked and warned about rather than presented as checked (ADR-012 "Absence is stated,
not invented"). A source the review limited, left pending or rejected, an unavailable source and a
source with unresolved facets each appear in the manifest with their state and raise a warning, so
the export says what it could not cover (Engine Spec §12 "show that honestly" for an unavailable
or resource).

Bounded output
--------------
`ExportLimits` bounds the artefact. A supplementary collection beyond its cap is truncated with a
recorded warning *and* an explicit omission line where it was cut, and a final document beyond the
byte budget is refused with `PAYLOAD_TOO_LARGE` — never a silent partial export that looks complete.

Persistence is a port
---------------------
Nothing here touches the filesystem or storage. The card that mounts the operation (X.10) supplies
the records and the clock and persists the result: the plan document from `PlanDocumentStore`, the
manifest entries, the book companion, the evidence and attempts, and its own
`store_export`/`stored_export` port keyed by `(plan_id, version)` with the adapter's injected
`created_at`. This module stays a pure function of its arguments, which is why the export can be
reproduced from the records a reader already holds.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Final, NamedTuple

from roleward.engine.contracts.assessment import Attempt
from roleward.engine.contracts.base import content_hash_of
from roleward.engine.contracts.enums import ErrorCode
from roleward.engine.contracts.envelope import Warning
from roleward.engine.contracts.evidence import Evidence, EvidenceClaimDirection
from roleward.engine.contracts.export import JourneyExport, MasterPrompt, SourceManifestEntry
from roleward.engine.contracts.notebook import SourceEvaluationDecision
from roleward.engine.contracts.planning import (
    PlanAppendix,
    PlanAppendixContent,
    PlanApprovalState,
    PlanDocument,
    PlanSectionContent,
    PlanVersion,
)
from roleward.engine.contracts.sources import SourceAccessState, SourceReusePolicy
from roleward.engine.runtime.errors import ConflictFailure, ValidationFailure
from roleward.engine.runtime.plan_projection import PROMPT_START

#: Name the artefact publishes in its YAML front matter, so an importer can tell what it read.
ARTIFACT_NAME: Final[str] = "roleward-journey-export"

#: Title of the exported note, which every added block sits under.
DOCUMENT_TITLE: Final[str] = "# Journey export"

#: Stable identifier of the source-coverage diagram (LKRES §8 objective links).
SOURCE_COVERAGE_DIAGRAM_ID: Final[str] = "export-source-coverage"

#: Stable identifier of the evidence-versus-activity diagram (Engine Spec §12).
EVIDENCE_ACTIVITY_DIAGRAM_ID: Final[str] = "export-evidence-activity"

#: Stable identifier of the book reading-path diagram (IDD §7.1 Appendix A).
READING_PATH_DIAGRAM_ID: Final[str] = "export-reading-path"

#: Warning code: a section the planner supplied no narrative for (IDD §7.1; I2.05).
WARNING_NARRATIVE_ABSENT: Final[str] = "export_narrative_absent"

#: Warning code: this plan version records no verified book companion (IDD §7.1 Appendix A).
WARNING_BOOK_ABSENT: Final[str] = "export_book_companion_absent"

#: Warning code: at least one book reference was never checked against its edition.
WARNING_BOOK_UNVERIFIED: Final[str] = "export_book_unverified"

#: Warning code: a verified book reference carries no mapped reading effort (Engine Spec §12).
WARNING_BOOK_EFFORT_ABSENT: Final[str] = "export_book_effort_absent"

#: Warning code: at least one snapshot was omitted from the manifest for carrying no objective link.
WARNING_SOURCE_OMITTED: Final[str] = "export_source_omitted"

#: Warning code: a source's reviewed decision is `limited`, so it covers only what it states.
WARNING_SOURCE_LIMITED: Final[str] = "export_source_limited"

#: Warning code: a source was decided by nobody yet and may not be used as evidence.
WARNING_SOURCE_PENDING: Final[str] = "export_source_pending_review"

#: Warning code: a source's reviewed decision is `rejected`, so nothing may rest on it.
WARNING_SOURCE_REJECTED: Final[str] = "export_source_rejected"

#: Warning code: a source's content could not be read (Engine Spec §3.2; LKRES §7).
WARNING_SOURCE_UNAVAILABLE: Final[str] = "export_source_unavailable"

#: Warning code: a source pack left at least one facet unresolved (LKRES §8).
WARNING_SOURCE_FACETS_OPEN: Final[str] = "export_source_facets_open"

#: Warning code: metadata text carried a link, a contact detail or a private path and was redacted.
WARNING_METADATA_REDACTED: Final[str] = "export_metadata_redacted"

#: Warning code: submitted answers exist but this export does not carry them.
WARNING_ANSWERS_OMITTED: Final[str] = "export_answers_omitted"

#: Warning code: this export carries the learner's submitted answer text because it was asked to.
WARNING_ANSWERS_INCLUDED: Final[str] = "export_answers_included"

#: Warning code: no accepted evidence record was supplied, so the export claims none.
WARNING_EVIDENCE_ABSENT: Final[str] = "export_evidence_absent"

#: Warning code: the source manifest was cut at `ExportLimits.max_sources`.
WARNING_SOURCES_TRUNCATED: Final[str] = "export_sources_truncated"

#: Warning code: the book companion was cut at `ExportLimits.max_books`.
WARNING_BOOKS_TRUNCATED: Final[str] = "export_books_truncated"

#: Warning code: the evidence block was cut at `ExportLimits.max_evidence`.
WARNING_EVIDENCE_TRUNCATED: Final[str] = "export_evidence_truncated"

#: Warning code: the answers block was cut at `ExportLimits.max_attempts`.
WARNING_ATTEMPTS_TRUNCATED: Final[str] = "export_attempts_truncated"

#: Em dash an absent metadata value renders as, matching the plan projection's table cells.
ABSENT: Final[str] = "—"

#: Fixed sentence a block carries when it holds nothing, so no block is silently empty.
NO_WARNING_SENTENCE: Final[str] = (
    "No omission, truncation or limit was recorded for this export: every part the renderer could "
    "produce was produced."
)


class BookVerification(StrEnum):
    """Whether a reviewer checked one book reference against the edition (IDD §7.1 Appendix A).

    Engine Spec §12 requires Appendix A to list "books with verification status and mapped reading
    effort". A reference nobody checked is still listed, marked `unverified`, and warned about,
    because dropping it would hide the gap and presenting it as checked would invent one.

    Attributes:
        VERIFIED: A reviewer checked the title, author and effort against the edition.
        UNVERIFIED: Nobody has checked the reference yet.
    """

    VERIFIED = "verified"  # IDD §7.1 Appendix A "verification status".
    UNVERIFIED = "unverified"  # ADR-012 "Absence is stated, not invented".


@dataclass(frozen=True, slots=True)
class BookReference:
    """One book the plan suggests, as metadata only (IDD §7.1 Appendix A; ADR-012).

    The original skill's book companion ranks books with mapped reading effort and free or official
    alternatives, and ADR-012 forbids copying book text into the export: "Right and provenance;
    metadata and own-words adaptation only." This record therefore carries naming and effort, never
    a chapter, a page or a sentence of the book.

    Attributes:
        title: Book title as the reviewer recorded it.
        author: Author or authors, as the reviewer recorded them.
        verification: Whether a reviewer checked the reference against the edition.
        reading_effort_minutes: Mapped reading effort in whole minutes, or `None` when the reviewer
            did not map one. Minutes are integers for the reason the scheduler states (Engine Spec
            §5.2 "avoiding floating-point accumulation").
        official_alternative: Free or official alternative the reviewer named, as a short reference
            and never a URL: the export prints no link (Engine Spec §12).
    """

    title: str
    author: str
    verification: BookVerification
    reading_effort_minutes: int | None = None
    official_alternative: str | None = None

    def __post_init__(self) -> None:
        """Refuse a book reference that names nothing or maps a non-positive effort.

        Raises:
            ValueError: If the title or author is blank after trimming, if
                `reading_effort_minutes` is given but not positive, or if
                `official_alternative` is given but blank. A blank naming renders an empty table
                row and a non-positive effort would read as a real estimate (Engine Spec §5.2).
        """
        if not self.title.strip():
            raise ValueError(
                "a book reference needs a title; IDD §7.1 Appendix A names every book."
            )
        if not self.author.strip():
            raise ValueError(
                "a book reference needs an author; an unattributed entry cannot be checked "
                "against an edition."
            )
        if self.reading_effort_minutes is not None and self.reading_effort_minutes < 1:
            raise ValueError(
                "a book reference's mapped reading effort is a positive integer minute count; "
                "Engine Spec §5.2 keeps effort in exact integers."
            )
        if self.official_alternative is not None and not self.official_alternative.strip():
            raise ValueError(
                "a book reference's official alternative is a short reference or omitted; a blank "
                "value would render an empty cell."
            )


@dataclass(frozen=True, slots=True)
class ExportLimits:
    """Bounds one export must respect, so an oversized journey is refused or visibly truncated.

    Engine Spec §12 makes the export the artefact a learner keeps, so a partial file must never look
    complete. Two rules implement that: a supplementary collection beyond its cap is truncated
    with a recorded warning and an explicit omission line, while a fully rendered document beyond
    `max_bytes` is refused instead of returned.

    Attributes:
        max_bytes: Byte budget of the assembled Markdown, measured as UTF-8. A larger document is
            refused with `PAYLOAD_TOO_LARGE` rather than truncated mid-sentence.
        max_sources: Most manifest entries one export prints.
        max_books: Most book references Appendix A prints.
        max_evidence: Most evidence records the evidence block prints.
        max_attempts: Most attempts the opt-in answers block prints.
    """

    max_bytes: int = 262_144
    max_sources: int = 64
    max_books: int = 32
    max_evidence: int = 128
    max_attempts: int = 64

    def __post_init__(self) -> None:
        """Refuse a budget that cannot bound anything.

        Raises:
            ValueError: If any limit is not a positive integer. A zero or negative cap would either
                refuse every export or quietly print nothing, and neither is a bound.
        """
        limits = (
            ("max_bytes", self.max_bytes),
            ("max_sources", self.max_sources),
            ("max_books", self.max_books),
            ("max_evidence", self.max_evidence),
            ("max_attempts", self.max_attempts),
        )
        for name, value in limits:
            if isinstance(value, bool) or value < 1:
                raise ValueError(
                    f"ExportLimits.{name} must be a positive integer; a non-positive bound would "
                    "either refuse every export or print nothing at all."
                )


#: Default bounds every export uses unless the caller supplies its own (`ExportLimits`).
DEFAULT_EXPORT_LIMITS: Final[ExportLimits] = ExportLimits()

#: Heading of the warning block, which a reader sees before the curriculum.
WARNINGS_HEADING: Final[str] = "## Export warnings"

#: Heading of the source manifest block (LKRES §8; Engine Spec §12).
SOURCE_MANIFEST_HEADING: Final[str] = "## Source manifest"

#: Heading of the evidence-versus-activity block (Engine Spec §12).
EVIDENCE_HEADING: Final[str] = "## Evidence and activity"

#: Heading of the opt-in submitted-answers block.
ANSWERS_HEADING: Final[str] = "## Submitted answers"

#: Fixed grounding rules the tutor prompt carries after the syllabus and the manifest (Engine Spec
#: §12 "embed source-selection and grounding instructions in the master prompt").
GROUNDING_RULES: Final[tuple[str, ...]] = (
    "Teach only the objectives, criteria, activities and sources listed above, and before each "
    "lesson name the source identifier and version you are teaching from.",
    "Cite the snapshot identifier and version of every source you use, and never claim coverage a "
    "source does not support.",
    "A source marked limited is limited: state its limitation and never extend it to another "
    "version, another page or another claim.",
    "An unresolved facet is not covered. Say so rather than filling the gap with a general answer.",
    "Never invent a source, a quotation, a citation, a test result, a command output or a "
    "benchmark; if a check was not run, say that it was not run.",
    "Teach and evaluate at the depth each objective states, and judge an attempt against the "
    "criteria above rather than against an impression.",
    "Mark assisted work as assisted: hints or a shown solution are practice, never independent "
    "demonstration, and never mastery.",
    "Never ask for, repeat or infer the learner's contact details, employer name or URL, CV text "
    'or private answers; refer to "the target role".',
    "Report no hiring probability, confidence percentage or mastery score; state what the evidence "
    "shows and what it does not.",
    "Keep every lesson inside the weekly time budget above, and never add scope or time silently.",
)

#: Heading the grounding rules sit under inside the prompt.
GROUNDING_HEADING: Final[str] = "SOURCE SELECTION AND GROUNDING RULES"

#: Heading the prompt's source list sits under.
PROMPT_SOURCES_HEADING: Final[str] = "SOURCES TO TEACH FROM"

#: Sentence the prompt carries when the plan version records no authorised source.
PROMPT_NO_SOURCES: Final[str] = (
    "This plan version records no authorised source. Teach from the syllabus above and say plainly "
    "when a topic has no source behind it."
)

#: Text every metadata value loses when the redaction guard matches; the rest of the value stays.
REDACTION_MARKER: Final[str] = "[redacted]"

#: Ordered redaction patterns applied to the free-text metadata the export prints.
#:
#: Each pair names the kind of value it removes and the pattern that finds it. Links come first so a
#: URL that also contains an email-like fragment is removed once, and a private path is removed
#: before the long-digit rule can split it. The guard is deliberately narrow: it removes what a
#: portable export may never redistribute (a link, a contact detail, a file path) and leaves
#: ordinary prose alone.
_REDACTIONS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    ("link", re.compile(r"(?:https?|ftp)://[^\s<>\"'`]+")),
    ("link", re.compile(r"www\.[^\s<>\"'`]+")),
    ("contact", re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")),
    ("path", re.compile(r"[A-Za-z]:\\[^\s<>\"'`]+")),
    ("contact", re.compile(r"\+\d[\d ()./:-]{7,}\d")),
    ("contact", re.compile(r"\d{9,}")),
)

#: Characters a Mermaid label cannot carry literally, with the Mermaid entity that replaces each.
#:
#: This mirrors `roleward.engine.runtime.plan_projection`'s table — the plan projection owns the
#: escape for the eight sections and this module owns it for the three export diagrams, and both use
#: the same ordered pairs so the two surfaces cannot escape a title differently. `#` is first so an
#: entity a record already contains cannot be mistaken for a rendered one.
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

#: Sentence a block carries when a cap cut its collection, so the omission is visible where it
#: happened and not only in the warning table.
TRUNCATION_SENTENCE: Final[str] = (
    "{omitted} further {noun} {verb} omitted here; the export warnings record the cap, so this "
    "block is never mistaken for a complete list."
)


class _Bounded[T](NamedTuple):
    """One supplementary collection after a cap was applied.

    Attributes:
        kept: The entries this export prints.
        omitted: How many entries the cap dropped, so the block can say so where it was cut.
    """

    kept: tuple[T, ...]
    omitted: int


def export_journey(
    document: PlanDocument,
    plan: PlanVersion,
    *,
    clock: Callable[[], datetime],
    source_manifest: Sequence[SourceManifestEntry] = (),
    books: Sequence[BookReference] = (),
    evidence: Sequence[Evidence] = (),
    attempts: Sequence[Attempt] = (),
    include_submitted_answers: bool = False,
    limits: ExportLimits = DEFAULT_EXPORT_LIMITS,
) -> JourneyExport:
    """Render one approved journey as the portable `obsidian.md` artefact.

    Pure: no storage, no file, no network, no model and no clock of its own. The eight sections and
    Appendix C come from `document` unchanged, so the export cannot disagree with the web view; the
    three added blocks derive from the records the caller supplies and every warning they raise
    travels with the result.

    Args:
        document: The plan document the web view reads, projecting the plan version to export.
        plan: The approved plan version the document projects. Its weeks, capacities and objectives
            supply the front matter figures and the prompt's syllabus reference.
        clock: Callable returning the export instant; it must be timezone-aware. The instant is
            recorded once, in the front matter, so the same records and the same instant re-render
            identically.
        source_manifest: Metadata-only entries for the sources behind the plan, in any order.
            Entries are sorted by snapshot identifier; one without an objective link is omitted
            with a warning; a repeated snapshot identifier is refused.
        books: Book references for Appendix A, in any order. Sorted by verification state, mapped
            effort and title, so a caller's ordering cannot change the bytes.
        evidence: Accepted evidence records for the evidence block, in any order. Sorted by
            identifier; none is invented, and none is upgraded to a mastery claim.
        attempts: Submitted attempts the export may name. The default export prints only the
            attempt, activity, assistance and rubric version, never the answer text.
        include_submitted_answers: True to carry the learner's own answer text, inside a fence that
            makes it inert and under a warning that says so. Defaults to False (Engine Spec §12
            "avoid … unnecessary personal data").
        limits: Bounds the export must respect; `DEFAULT_EXPORT_LIMITS` unless the caller narrows
            them.

    Returns:
        The validated export: its Markdown, the same eight sections and three appendices, the
        published manifest, the anonymised master prompt, every warning in emission order and the
        SHA-256 of the Markdown it returns.

    Raises:
        ConflictFailure: `STALE_VERSION` when `document` projects another plan or version, because
            a rendered document is never shown under a version the learner did not approve.
        ValidationFailure: `POLICY_REJECTED` when `plan` is still a proposal, because only an
            approved plan version is exported.
        ValidationFailure: `PAYLOAD_TOO_LARGE` when the assembled Markdown exceeds
            `limits.max_bytes`; nothing is returned, so no truncated file can look complete.
        ValueError: If `clock` is not callable or returns a naive instant, if the manifest names one
            snapshot twice, or if a section or appendix body does not begin with the heading its
            contract names. Each case would make the artefact ambiguous or misdated.
    """
    # The order below is load-bearing: the front matter states how many warnings the export carries,
    # so every warning must exist before the front blocks are rendered. Nothing here sorts records
    # after assembly, and every collection is ordered by record value rather than caller order.
    _require_document_projects(document, plan)
    _require_approved(plan)
    instant = _clock_value(clock)

    # 1. Collect the warnings the records themselves justify before anything is rendered.
    warnings: list[Warning] = []
    _warn_absent_narratives(document.sections, warnings)
    published = _source_collection(source_manifest, warnings)

    # 2. Bound each supplementary collection; a cap emits its own warning and an omission line.

    bounded_sources = _bounded(
        published,
        maximum=limits.max_sources,
        noun="sources",
        code=WARNING_SOURCES_TRUNCATED,
        warnings=warnings,
    )
    bounded_books = _bounded(
        _ordered_books(books, warnings),
        maximum=limits.max_books,
        noun="book references",
        code=WARNING_BOOKS_TRUNCATED,
        warnings=warnings,
    )
    bounded_evidence = _bounded(
        tuple(sorted(evidence, key=lambda record: record.id)),
        maximum=limits.max_evidence,
        noun="evidence records",
        code=WARNING_EVIDENCE_TRUNCATED,
        warnings=warnings,
    )
    bounded_attempts = _bounded(
        _ordered_attempts(attempts),
        maximum=limits.max_attempts,
        noun="submitted attempts",
        code=WARNING_ATTEMPTS_TRUNCATED,
        warnings=warnings,
    )

    # 3. An empty evidence set is stated rather than left as an empty table.
    if not bounded_evidence.kept:
        _warn(
            warnings,
            WARNING_EVIDENCE_ABSENT,
            "This export carries no accepted evidence record, so it shows none; a checked box or a "
            "completed lesson is activity only and never a demonstrated competency.",
        )
    # 4. Render the added blocks. One redaction guard spans them, so a value printed twice is
    # counted once and the warning does not overstate how many values were scrubbed.
    redaction = _Redaction()
    appendix_a = _appendix_a(document, bounded_books, redaction)
    prompt = _master_prompt(document, plan, bounded_sources.kept, redaction)
    appendix_b = _appendix_b(document, plan, prompt, bounded_sources.kept)
    appendix_c = _appendix_c(document)
    manifest_block = _source_manifest_block(bounded_sources, redaction)
    evidence_block = _evidence_block(plan, bounded_evidence)
    _warn_redaction(warnings, redaction)

    # 5. Submitted answers are opt-in; the default names the attempt and says the text is omitted.
    added = [manifest_block, evidence_block]
    if include_submitted_answers and bounded_attempts.kept:
        added.append(_answers_block(bounded_attempts, warnings))
    elif bounded_attempts.kept:
        _warn(
            warnings,
            WARNING_ANSWERS_OMITTED,
            f"{len(bounded_attempts.kept)} submitted "
            f"{_plural(len(bounded_attempts.kept), 'attempt is', 'attempts are')} named by "
            "reference only: the export carries no answer text unless the caller asks for it.",
        )
    # 6. The front blocks come last: they print the final warning count and the bound counts.
    front = _front_blocks(
        document,
        plan,
        bounded_sources,
        bounded_books,
        bounded_evidence,
        bounded_attempts,
        warnings,
        instant,
    )
    markdown = _assemble(document, appendix_a, appendix_b, appendix_c, front, added)
    # 7. A document past its byte budget is refused: a cut file would hide a missing activity.
    _require_within_budget(markdown, limits)
    return JourneyExport(
        plan_id=plan.id,
        plan_version=plan.version,
        markdown=markdown,
        sections=document.sections,
        appendices=(appendix_a, appendix_b, appendix_c),
        source_manifest=bounded_sources.kept,
        master_prompt=prompt,
        warnings=tuple(warnings),
        content_hash=content_hash_of(markdown),
    )


def _require_document_projects(document: PlanDocument, plan: PlanVersion) -> None:
    """Refuse a document that does not project the plan version being exported.

    Args:
        document: The plan document the caller supplied.
        plan: The plan version the export claims to render.

    Raises:
        ConflictFailure: `STALE_VERSION` naming the plan and both versions. Rendering another
            version's document under this version would relabel a curriculum the learner never
            approved (Engine Spec §12 "Deterministic rendering from approved records").
    """
    if document.plan_id == plan.id and document.plan_version == plan.version:
        return
    raise ConflictFailure(
        ErrorCode.STALE_VERSION,
        "the document supplied for this export projects another plan or version; reload the "
        "document rendered for the version being exported.",
        details={
            "record_id": plan.id,
            "expected_version": plan.version,
            "actual_version": document.plan_version,
        },
        retryable=True,
    )


def _require_approved(plan: PlanVersion) -> None:
    """Refuse to export a plan version the learner has not approved.

    Args:
        plan: Plan version the caller asked to export.

    Returns:
        None when the version is approved.

    Raises:
        ValidationFailure: `POLICY_REJECTED` when the version is still a proposal. IDD §7.1 and the
            `JourneyExport.plan_version` contract both scope the export to an approved version, so
            exporting a draft would hand the learner an artefact that no review ever approved.
    """
    if plan.approval_state is PlanApprovalState.APPROVED:
        return
    raise ValidationFailure(
        ErrorCode.POLICY_REJECTED,
        "only an approved plan version is exported; approve or revise this proposal first.",
        details={"field": "approval_state", "record_id": plan.id},
    )


def _clock_value(clock: Callable[[], datetime]) -> datetime:
    """Read the injected clock once and prove it returned a usable instant.

    Args:
        clock: Callable returning the export instant.

    Returns:
        The timezone-aware instant, normalised to UTC.

    Raises:
        ValueError: If the clock is not callable or returns a naive datetime. A naive instant
            would stamp the front matter as local time on one machine and UTC on another, so two
            exports of the same records would no longer compare equal.
    """
    if not callable(clock):
        raise ValueError("export_journey needs a callable clock")
    instant = clock()
    if instant.utcoffset() is None:
        raise ValueError("the export clock must return a timezone-aware datetime")
    return instant.astimezone(UTC)


def _utc_stamp(instant: datetime) -> str:
    """Render one instant as the frozen UTC stamp the front matter records.

    Args:
        instant: Timezone-aware export instant.

    Returns:
        The instant as `YYYY-MM-DDTHH:MM:SSZ`. Sub-second precision is dropped so a clock that ticks
        within one second cannot make two renders of the same records differ.
    """
    return instant.strftime("%Y-%m-%dT%H:%M:%SZ")


def _front_blocks(
    document: PlanDocument,
    plan: PlanVersion,
    sources: _Bounded[SourceManifestEntry],
    books: _Bounded[BookReference],
    evidence: _Bounded[Evidence],
    attempts: _Bounded[Attempt],
    warnings: Sequence[Warning],
    instant: datetime,
) -> list[str]:
    """Render the four blocks that precede the eight sections.

    Args:
        document: Plan document being exported.
        plan: Plan version it projects.
        sources: Published manifest entries after the cap.
        books: Book references after the cap.
        evidence: Evidence records after the cap.
        attempts: Attempts after the cap.
        warnings: Every warning emitted so far, counted in the front matter and printed in the
            warning block.
        instant: Export instant recorded in the front matter.

    Returns:
        The front matter, the title block, the contents links and the warning block, in that order.
    """
    counts = _FrontCounts(
        sources=len(sources.kept),
        books=len(books.kept),
        evidence=len(evidence.kept),
        attempts=len(attempts.kept),
        warnings=len(warnings),
    )
    return [
        _front_matter(document, plan, counts, instant),
        _title_block(plan),
        _contents_block(document, sources.kept),
        _warnings_block(warnings),
    ]


@dataclass(frozen=True, slots=True)
class _FrontCounts:
    """How many of each added record the export carries, as the front matter states it.

    Attributes:
        sources: Manifest entries printed.
        books: Book references printed.
        evidence: Evidence records printed.
        attempts: Attempts named.
        warnings: Warnings the export carries.
    """

    sources: int
    books: int
    evidence: int
    attempts: int
    warnings: int


def _front_matter(
    document: PlanDocument,
    plan: PlanVersion,
    counts: _FrontCounts,
    instant: datetime,
) -> str:
    """Render the YAML properties Obsidian reads, from the plan's own figures.

    Every value is engine-owned — an identifier, a version, a count, an instant or the plan
    document's hash — so no record text can break the YAML and no private value can appear here
    (PRD US-16 "YAML front matter").

    Args:
        document: Plan document being exported, which publishes its own content hash.
        plan: Plan version it projects, the source of every figure.
        counts: How many added records this export carries.
        instant: Export instant to record.

    Returns:
        The front matter block, opening and closing with the YAML document marker.
    """
    weeks = len(plan.weeks)
    scheduled = sum(activity.minutes for week in plan.weeks for activity in week.activities)
    capacity = sum(plan.week_capacity_minutes)
    # Every value is engine-owned (an identifier, a version, a count, an instant), so no narrative,
    # title or answer reaches the properties and none can break the YAML an importer parses.
    properties: tuple[tuple[str, str], ...] = (
        ("artifact", _yaml_string(ARTIFACT_NAME)),
        ("plan", _yaml_string(plan.id)),
        ("plan_version", str(plan.version)),
        ("approval_state", _yaml_string(plan.approval_state.value)),
        ("plan_document_hash", _yaml_string(document.content_hash)),
        ("generated_at", _yaml_string(_utc_stamp(instant))),
        ("study_weeks", str(weeks)),
        ("scheduled_minutes", str(scheduled)),
        ("capacity_minutes", str(capacity)),
        ("objectives", str(len(plan.objective_ids))),
        ("sources", str(counts.sources)),
        ("books", str(counts.books)),
        ("evidence", str(counts.evidence)),
        ("attempts", str(counts.attempts)),
        ("sections", str(len(document.sections))),
        ("appendices", str(len(document.appendices))),
        ("warnings", str(counts.warnings)),
        ("tags", '["roleward", "preparation-plan"]'),
    )
    return "\n".join(["---", *(f"{key}: {value}" for key, value in properties), "---"])


def _yaml_string(value: str) -> str:
    """Quote one value as a double-quoted YAML scalar.

    Args:
        value: Engine-owned text, for example an identifier or an instant.

    Returns:
        The value in double quotes, with a backslash and a quote escaped. Quoting is not cosmetic: a
        canonical identifier contains a colon, and an unquoted `key: value: other` line is a mapping
        a strict YAML reader may refuse.
    """
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _title_block(plan: PlanVersion) -> str:
    """Render the title, the plan summary and the artefact's privacy statement.

    Args:
        plan: Plan version the export projects.

    Returns:
        The block that opens the note: what this file is, which plan version it renders, and what it
        deliberately does not contain.
    """
    weeks = len(plan.weeks)
    scheduled = sum(activity.minutes for week in plan.weeks for activity in week.activities)
    capacity = sum(plan.week_capacity_minutes)
    return "\n\n".join(
        [
            DOCUMENT_TITLE,
            "Plan `{plan}` version {version} (approval state `{state}`): {scheduled} scheduled "
            "minutes across {weeks} study {noun}, against {capacity} minutes of declared capacity. "
            "The eight sections below are the plan document the web view reads, carried over "
            "unchanged, so the two surfaces cannot disagree.".format(
                plan=plan.id,
                version=plan.version,
                state=plan.approval_state.value,
                scheduled=scheduled,
                weeks=weeks,
                noun="week" if weeks == 1 else "weeks",
                capacity=capacity,
            ),
            "This file carries no contact details, no employer identity or URL, no source text, no "
            "private file path and no submitted answer text unless a block below says it does. A "
            "checked box records work done: only accepted, judged evidence appears under evidence "
            "and activity, and this export reports no hiring probability and no confidence "
            "percentage.",
        ]
    )


def _contents_block(document: PlanDocument, sources: Sequence[SourceManifestEntry]) -> str:
    """Render the internal section links Obsidian navigates with (Engine Spec §12).

    Args:
        document: Plan document being exported, whose section and appendix headings are linked.
        sources: Published manifest entries, which decide whether the manifest is linked.

    Returns:
        The contents block. Headings are the document's own, so a link cannot point at a heading the
        document does not carry, and every value here is a fixed heading rather than record text.
    """
    # Headings come from the document itself, so a link cannot point at a heading it does not carry.
    links = [
        f"- [[#{_heading(document_section.markdown, 'section')}]]"
        for document_section in document.sections
    ]
    links.extend(
        f"- [[#{_heading(appendix.markdown, 'appendix')}]]" for appendix in document.appendices
    )
    if sources:
        links.append(f"- [[#{SOURCE_MANIFEST_HEADING.removeprefix('## ')}]]")
    links.append(f"- [[#{EVIDENCE_HEADING.removeprefix('## ')}]]")
    return "\n".join(["### Contents", "", *links])


def _appendix(document: PlanDocument, appendix: PlanAppendix) -> PlanAppendixContent:
    """Return the one appendix a plan document carries for a named appendix.

    Args:
        document: Plan document being exported.
        appendix: Which of the three appendices to return.

    Returns:
        The rendered appendix content. `PlanDocument` already requires all three in canonical order,
        so the lookup never falls back to another appendix.

    Raises:
        ValueError: If the document carries no content for that appendix, which would leave the
            export without a body to carry over.
    """
    for entry in document.appendices:
        if entry.appendix is appendix:
            return entry
    raise ValueError(
        f"the plan document carries no {appendix.value} appendix; IDD §7.1 fixes all three, so the "
        "export cannot carry one over."
    )


def _appendix_body(document: PlanDocument, appendix: PlanAppendix) -> str:
    """Return the rendered Markdown of one appendix a plan document carries.

    Args:
        document: Plan document being exported.
        appendix: Which of the three appendices to read.

    Returns:
        The appendix body, opening with its `## ` heading.
    """
    return _appendix(document, appendix).markdown


def _heading(markdown: str, kind: str) -> str:
    """Return the heading text one rendered body opens with.

    Args:
        markdown: Body of a section or appendix the plan projection rendered.
        kind: `"section"` or `"appendix"`, used in the refusal message.

    Returns:
        The heading without its `## ` marker, for an internal link.

    Raises:
        ValueError: If the body does not begin with a `## ` heading. The projection always writes
            one, so a body without it means the document came from another renderer and a link built
            from it would point nowhere.
    """
    first = markdown.splitlines()[0] if markdown.splitlines() else ""
    if not first.startswith("## "):
        raise ValueError(
            f"a {kind} body must open with a '## ' heading for an internal link to address it; "
            "this body does not, so the document was not rendered by the plan projection."
        )
    return first.removeprefix("## ")


def _warnings_block(warnings: Sequence[Warning]) -> str:
    """Render every warning where a reader sees it before the curriculum.

    Args:
        warnings: Warnings in emission order, or empty.

    Returns:
        The warning block: one table row per warning, or one sentence stating that nothing was
        omitted. The export therefore never looks finished when a part of it is missing.
    """
    if not warnings:
        return "\n\n".join([WARNINGS_HEADING, NO_WARNING_SENTENCE])
    rows = ["| Code | Warning |", "| --- | --- |"]
    rows.extend(f"| `{warning.code}` | {_cell(warning.message)} |" for warning in warnings)
    return "\n\n".join(
        [
            WARNINGS_HEADING,
            "Every omission, truncation, limit or unverified record in this export is listed here:",
            "\n".join(rows),
        ]
    )


def _warn_absent_narratives(
    sections: Sequence[PlanSectionContent], warnings: list[Warning]
) -> None:
    """Record one warning per section the planner supplied no narrative for.

    Args:
        sections: The document's eight sections, in canonical order.
        warnings: Collector the warnings are appended to.

    Returns:
        None. IDD §7.1 requires narrative commentary and I2.05 forbids inventing it, so a section
        without one is visible as a warning rather than as a silently shorter document.
    """
    for section in sections:
        if section.narrative is None:
            _warn(
                warnings,
                WARNING_NARRATIVE_ABSENT,
                f"section {section.section.value} carries no planner narrative; the export shows "
                "it as not provided rather than writing one.",
            )


def _warn(warnings: list[Warning], code: str, message: str) -> None:
    """Append one warning, skipping an exact repeat.

    Args:
        warnings: Collector the warning is appended to.
        code: Emitting operation's code, one of this module's `WARNING_*` constants.
        message: Safe text naming no person, employer, source text or answer.

    Returns:
        None. A repeat of the same code and message is dropped, because a per-record loop would
        otherwise print the same sentence many times and the count in the front matter would stop
        describing distinct findings.
    """
    candidate = Warning(code=code, message=message)
    if any(existing.code == code and existing.message == message for existing in warnings):
        return
    warnings.append(candidate)


def _source_collection(
    entries: Sequence[SourceManifestEntry], warnings: list[Warning]
) -> tuple[SourceManifestEntry, ...]:
    """Sort the manifest, refuse a repeated snapshot and omit entries with no objective link.

    Args:
        entries: Manifest entries the caller supplied, in any order.
        warnings: Collector the omission and review-state warnings are appended to.

    Returns:
        The entries this export publishes, sorted by snapshot identifier so a caller's ordering
        cannot change the bytes.

    Raises:
        ValueError: If one snapshot identifier appears twice. `JourneyExport` refuses such a
            manifest, and merging two descriptions of one source would misstate what it covers
            (LKRES §8 "by objective, title, publisher, URL, version").
    """
    ordered = tuple(sorted(entries, key=lambda entry: entry.snapshot_id))
    identifiers = [entry.snapshot_id for entry in ordered]
    if len(set(identifiers)) != len(identifiers):
        raise ValueError(
            "the source manifest names one snapshot twice; LKRES §8 lists each source once, so two "
            "entries would describe one snapshot twice and the manifest could not say which "
            "version and review state applies."
        )
    unlinked = [entry for entry in ordered if not entry.objective_ids]
    linked = tuple(entry for entry in ordered if entry.objective_ids)
    if unlinked:
        _warn(
            warnings,
            WARNING_SOURCE_OMITTED,
            f"{len(unlinked)} manifest {_plural(len(unlinked), 'entry', 'entries')} "
            f"{_be(len(unlinked), 'names', 'name')} no objective and "
            f"{_be(len(unlinked), 'is', 'are')} omitted: a source no pack selected is not behind "
            "this plan, and a private snapshot would name its subject or employer (LKRES §8 'by "
            "objective').",
        )
    _warn_review_states(linked, warnings)
    return linked


def _warn_review_states(entries: Sequence[SourceManifestEntry], warnings: list[Warning]) -> None:
    """Record what the reviewed states of the published sources could not cover.

    Args:
        entries: Published manifest entries.
        warnings: Collector the warnings are appended to.

    Returns:
        None. A limited, pending or rejected source, an unavailable one and one with unresolved
        facets each limit what the export can claim, so each is stated (Engine Spec §12 "show that
        honestly").
    """
    for decision, code, verbs, wording in (
        (
            SourceEvaluationDecision.LIMITED,
            WARNING_SOURCE_LIMITED,
            ("carries", "carry"),
            "a `limited` review decision; the export restates the limitation and claims no more",
        ),
        (
            SourceEvaluationDecision.PENDING_REVIEW,
            WARNING_SOURCE_PENDING,
            ("has", "have"),
            "a `pending_review` decision, so no evidence may rest on a snapshot nobody reviewed",
        ),
        (
            SourceEvaluationDecision.REJECTED,
            WARNING_SOURCE_REJECTED,
            ("was", "were"),
            "a rejected review decision, so nothing in the export rests on a rejected snapshot",
        ),
    ):
        count = sum(1 for entry in entries if entry.review is decision)
        if count:
            _warn(
                warnings,
                code,
                f"{count} published {_plural(count, 'source', 'sources')} "
                f"{_be(count, *verbs)} {wording}.",
            )
    unavailable = sum(1 for entry in entries if entry.access_state is SourceAccessState.UNAVAILABLE)
    if unavailable:
        _warn(
            warnings,
            WARNING_SOURCE_UNAVAILABLE,
            f"{unavailable} published {_be(unavailable, 'source could', 'sources could')} not be "
            "read, and the export invents no excerpt or coverage for an unread source.",
        )
    open_facets = sum(1 for entry in entries if entry.unresolved_facets)
    if open_facets:
        _warn(
            warnings,
            WARNING_SOURCE_FACETS_OPEN,
            f"{open_facets} published {_be(open_facets, 'source leaves', 'sources leave')} at "
            "least one facet unresolved; the manifest names it and the tutor prompt says it is not "
            "covered.",
        )


def _plural(count: int, singular: str, plural: str) -> str:
    """Return the singular or plural form of a counted noun.

    Args:
        count: Count the noun describes.
        singular: Form used when the count is one.
        plural: Form used otherwise.

    Returns:
        The matching form, so a warning reads as one sentence rather than as a template.
    """
    return singular if count == 1 else plural


def _be(count: int, singular: str, plural: str) -> str:
    """Return the verb form that agrees with a count.

    Args:
        count: Count the verb agrees with.
        singular: Verb phrase used when the count is one.
        plural: Verb phrase used otherwise.

    Returns:
        The matching phrase, for the same reason `_plural` exists.
    """
    return singular if count == 1 else plural


def _bounded[T](
    items: Sequence[T],
    *,
    maximum: int,
    noun: str,
    code: str,
    warnings: list[Warning],
) -> _Bounded[T]:
    """Apply one collection cap and record it when it cut anything.

    Args:
        items: Ordered collection to bound.
        maximum: Most entries the export prints.
        noun: Name of the collection, used in the warning.
        code: Warning code the cap emits.
        warnings: Collector the warning is appended to.

    Returns:
        The entries kept and how many the cap dropped, so the block can state the omission where it
        was cut rather than looking complete.
    """
    if len(items) <= maximum:
        return _Bounded(tuple(items), 0)
    omitted = len(items) - maximum
    _warn(
        warnings,
        code,
        f"only {maximum} of {len(items)} {noun} {_be(maximum, 'is', 'are')} printed; {omitted} "
        "further entries are omitted and the affected block says so.",
    )
    return _Bounded(tuple(items[:maximum]), omitted)


def _ordering_key(book: BookReference) -> tuple[int, int, str, str]:
    """Return the sort key Appendix A and the reading-path diagram order books by.

    Args:
        book: Book reference to key.

    Returns:
        Verification state first, then mapped effort with unmapped references last, then the title
        and author. The key depends only on record values, so a caller's ordering cannot change the
        rendered bytes.
    """
    rank = 0 if book.verification is BookVerification.VERIFIED else 1
    effort = book.reading_effort_minutes
    return (rank, 0 if effort is None else effort, book.title, book.author)


def _ordered_books(
    books: Sequence[BookReference], warnings: list[Warning]
) -> tuple[BookReference, ...]:
    """Sort the book references and record what the companion does not record.

    Args:
        books: Book references the caller supplied, in any order.
        warnings: Collector the warnings are appended to.

    Returns:
        The references in `_ordering_key` order. No reference at all, an unverified reference and a
        verified reference without a mapped effort are each an omission the export states.
    """
    ordered = tuple(sorted(books, key=_ordering_key))
    if not ordered:
        _warn(
            warnings,
            WARNING_BOOK_ABSENT,
            "this plan version records no verified book companion; Appendix A names no book and "
            "invents none, so section 5's resources are the only reading the export lists.",
        )
        return ordered
    unverified = sum(1 for book in ordered if book.verification is BookVerification.UNVERIFIED)
    if unverified:
        _warn(
            warnings,
            WARNING_BOOK_UNVERIFIED,
            f"{unverified} of {len(ordered)} book "
            f"{_plural(len(ordered), 'reference', 'references')} "
            f"{_be(unverified, 'is', 'are')} unverified: Appendix A marks each one and presents "
            "none as checked.",
        )
    unmapped = sum(
        1
        for book in ordered
        if book.verification is BookVerification.VERIFIED and book.reading_effort_minutes is None
    )
    if unmapped:
        _warn(
            warnings,
            WARNING_BOOK_EFFORT_ABSENT,
            f"{unmapped} verified {_be(unmapped, 'book reference maps', 'book references map')} no "
            "reading effort, so the export states no number for them rather than guessing one.",
        )
    return ordered


def _ordered_attempts(attempts: Sequence[Attempt]) -> tuple[Attempt, ...]:
    """Sort submitted attempts by the work they answer, then by ordinal and identifier.

    Args:
        attempts: Attempts the caller supplied, in any order.

    Returns:
        The attempts in a stable order: activity identifier, then attempt number, then identifier.
        Every ordering component is a record value, so callers cannot change the bytes.
    """
    return tuple(
        sorted(
            attempts, key=lambda attempt: (attempt.activity_id, attempt.attempt_number, attempt.id)
        )
    )


def _appendix_a(
    document: PlanDocument,
    books: _Bounded[BookReference],
    redaction: _Redaction,
) -> PlanAppendixContent:
    """Render Appendix A, the book companion, as metadata with a verification status.

    Args:
        document: Plan document being exported, whose Appendix A heading is reused.
        books: Bounded book references.
        redaction: Guard that scrubs the metadata values this appendix prints.

    Returns:
        Appendix A's body. ADR-012 forbids copying book text, so the body names title, author,
        verification status and mapped effort only, and the reading-path diagram is inert text.
    """
    heading = _heading(_appendix_body(document, PlanAppendix.BOOK_COMPANION), "appendix")
    # No books is stated in the appendix itself, not left as an empty table a reader would fill in.
    if not books.kept:
        body = (
            "_This plan version records no verified book companion, so this appendix names no "
            "book; nothing is invented here. The resources the activities name are listed in "
            "section 5._"
        )
        diagram = _reading_path_diagram(())
        return PlanAppendixContent(
            appendix=PlanAppendix.BOOK_COMPANION,
            markdown=f"## {heading}\n\n{body}\n\n{diagram}",
        )
    # A row carries naming, a verification status and a mapped effort: no chapter, page or sentence,
    # because ADR-012 forbids redistributing book text.
    rows = [
        "| Book | Author | Verification | Reading effort (minutes) | Official or free "
        "alternative |",
        "| --- | --- | --- | --- | --- |",
    ]
    for book in books.kept:
        title = redaction.apply(book.title)
        author = redaction.apply(book.author)
        alternative = (
            ABSENT
            if book.official_alternative is None
            else redaction.apply(book.official_alternative)
        )
        effort = ABSENT if book.reading_effort_minutes is None else str(book.reading_effort_minutes)
        rows.append(
            f"| **{_cell(title)}** | {_cell(author)} | {book.verification.value} | {effort} | "
            f"{_cell(alternative)} |"
        )
    mapped = sum(
        book.reading_effort_minutes or 0
        for book in books.kept
        if book.verification is BookVerification.VERIFIED
    )
    blocks = [
        f"## {heading}",
        "Book references are metadata only: this appendix names no chapter, page or sentence of a "
        "book and redistributes nothing from it. `verified` means a reviewer checked the reference "
        "against the edition; an `unverified` reference was checked by nobody and is marked rather "
        "than presented as checked. Reading effort is the mapped estimate in whole minutes.",
        "\n".join(rows),
        f"Verified references map to {mapped} minutes of reading in total; an `{ABSENT}` effort is "
        "unmapped, not zero.",
        _omission_sentence(books.omitted, "book reference", "book references"),
        "The reading path by mapped effort:",
        _reading_path_diagram(books.kept),
    ]
    return PlanAppendixContent(
        appendix=PlanAppendix.BOOK_COMPANION,
        markdown=_join_optional(blocks),
    )


def _reading_path_diagram(books: Sequence[BookReference]) -> str:
    """Render the books in the order the export suggests reading them.

    Args:
        books: Book references already in `_ordering_key` order.

    Returns:
        A fenced `mermaid` block with one node per reference chained by mapped effort, or one node
        stating that no companion is recorded. No record text gains a node identifier, and every
        label is escaped, so a title cannot close the fence.
    """
    if not books:
        return _diagram(
            READING_PATH_DIAGRAM_ID,
            ["graph LR", '  none["no verified book companion is recorded"]'],
        )
    lines = ["graph LR"]
    for position, book in enumerate(books, start=1):
        effort = (
            "unmapped"
            if book.reading_effort_minutes is None
            else f"{book.reading_effort_minutes} minutes"
        )
        label = f"{book.title} — {effort}, {book.verification.value}"
        lines.append(f'  b{position}["{_mermaid_label(label)}"]')
    if len(books) > 1:
        lines.append("  " + " --> ".join(f"b{position}" for position in range(1, len(books) + 1)))
    return _diagram(READING_PATH_DIAGRAM_ID, lines)


def _master_prompt(
    document: PlanDocument,
    plan: PlanVersion,
    sources: Sequence[SourceManifestEntry],
    redaction: _Redaction,
) -> MasterPrompt:
    """Assemble Appendix B's prompt from the plan document's own prompt and the manifest.

    Args:
        document: Plan document being exported, whose Appendix B body carries the syllabus prompt.
        plan: Plan version it projects, whose objectives the prompt embeds.
        sources: Published manifest entries the prompt authorises.
        redaction: Guard that scrubs the titles and publishers the prompt prints.

    Returns:
        The copy-ready prompt with its source list and grounding rules, plus the identifiers of the
        objectives and snapshots it embeds. The syllabus is the plan projection's own prompt, not a
        second assembly: only the source selection and the grounding rules are added here.

    Raises:
        ValueError: If the document's Appendix B carries no fenced prompt body.
    """
    body = _fenced_body(_appendix_body(document, PlanAppendix.MASTER_PROMPT), "text")
    prompt_sources = _prompt_sources(sources, redaction)
    lines = body.splitlines()
    grounding = ["", GROUNDING_HEADING, *(f"- {rule}" for rule in GROUNDING_RULES)]
    # The projection ends its prompt with the start instruction. Insert the manifest and the
    # grounding rules before it, so a copied prompt still ends by opening the first lesson.
    starting_line = bool(lines) and lines[-1].strip() == PROMPT_START
    start = _without_trailing_blanks(lines[:-1] if starting_line else lines)
    text = "\n".join([*start, "", PROMPT_SOURCES_HEADING, *prompt_sources, *grounding])
    if starting_line:
        text = "\n".join([text, "", PROMPT_START])
    return MasterPrompt(
        text=text,
        objective_ids=tuple(plan.objective_ids),
        source_snapshot_ids=tuple(entry.snapshot_id for entry in sources),
    )


def _fenced_body(markdown: str, language: str) -> str:
    """Return the body of the one fenced block a rendered appendix carries.

    Args:
        markdown: Appendix body the plan projection rendered.
        language: Info string of the fence to read, for example `text`.

    Returns:
        The block's content, verbatim.

    Raises:
        ValueError: If the appendix carries no block with that language, or the block is never
            closed. The projection always closes the fence, so either case means another renderer
            produced the document and the prompt cannot be trusted to be complete.
    """
    lines = markdown.splitlines()
    opening = next(
        (
            line
            for line in lines
            if line.startswith("`") and line.lstrip("`") == language and len(line) >= 3
        ),
        None,
    )
    if opening is None:
        raise ValueError(
            f"an appendix needs a fenced `{language}` block to be read; this body carries none, so "
            "the document was not rendered by the plan projection."
        )
    fence = "`" * (len(opening) - len(language))
    start = lines.index(opening) + 1
    for end in range(start, len(lines)):
        if lines[end] == fence:
            return "\n".join(lines[start:end])
    raise ValueError(
        f"the fenced `{language}` block is never closed; a prompt read from it could be cut short "
        "and the export would carry an incomplete instruction."
    )


def _without_trailing_blanks(lines: Sequence[str]) -> list[str]:
    """Drop the blank lines that end a rendered prompt body.

    Args:
        lines: Prompt body lines the plan projection rendered.

    Returns:
        The lines without trailing blank lines, so the block this module appends starts after one
        blank line rather than after the blank the projection left before its closing instruction.
    """
    end = len(lines)
    while end > 0 and not lines[end - 1].strip():
        end -= 1
    return list(lines[:end])


def _prompt_sources(sources: Sequence[SourceManifestEntry], redaction: _Redaction) -> list[str]:
    """Render the prompt's authorised source list.

    Args:
        sources: Published manifest entries, already sorted.
        redaction: Guard that scrubs the titles and publishers the prompt prints.

    Returns:
        One numbered line per source naming the snapshot, version, verification state and the
        objectives it serves, or one sentence stating that the version records none. No locator is
        printed, so the prompt can be pasted into an external chat without a private path or the
        employer's URL.
    """
    if not sources:
        return [PROMPT_NO_SOURCES]
    lines: list[str] = []
    for position, entry in enumerate(sources, start=1):
        name = redaction.apply(entry.title)
        publisher = "" if entry.publisher is None else f" ({redaction.apply(entry.publisher)})"
        facets = (
            ""
            if not entry.unresolved_facets
            else " Unresolved: "
            + ", ".join(_plain(redaction.apply(facet)) for facet in sorted(entry.unresolved_facets))
            + "."
        )
        lines.append(
            f"{position}. {entry.snapshot_id} version {entry.version} — {_plain(name)}"
            f"{publisher}. Access {entry.access_state.value}; reuse {entry.reuse_policy.value}; "
            f"verification {entry.review.value}. Objectives: "
            + ", ".join(sorted(entry.objective_ids))
            + "."
            + facets
        )
    return lines


def _appendix_b(
    document: PlanDocument,
    plan: PlanVersion,
    prompt: MasterPrompt,
    sources: Sequence[SourceManifestEntry],
) -> PlanAppendixContent:
    """Render Appendix B, the copy-ready anonymised tutor prompt.

    Args:
        document: Plan document being exported, whose Appendix B heading is reused.
        plan: Plan version it projects.
        prompt: The prompt assembled from that document's own prompt.
        sources: Published manifest entries the prompt authorises.

    Returns:
        Appendix B's body: the copy instruction, the prompt inside a fence longer than any backtick
        run it carries, and one sentence saying which identifiers the prompt embeds.
    """
    heading = _heading(_appendix_body(document, PlanAppendix.MASTER_PROMPT), "appendix")
    return PlanAppendixContent(
        appendix=PlanAppendix.MASTER_PROMPT,
        markdown="\n\n".join(
            [
                f"## {heading}",
                "Copy the block below into a fresh external tutor conversation. It embeds this "
                "plan version's syllabus, the sources the manifest authorises and the grounding "
                "rules the tutor follows, and it names no learner, employer, link or contact "
                "detail.",
                _fenced("text", prompt.text, minimum=4),
                f"The prompt embeds {len(prompt.objective_ids)} "
                f"{_plural(len(prompt.objective_ids), 'objective', 'objectives')} and "
                f"{len(sources)} {_plural(len(sources), 'source', 'sources')} of `{plan.id}` "
                f"version {plan.version}; their identifiers are recorded on the export so a reader "
                "can check the prompt against the plan and the manifest.",
            ]
        ),
    )


def _appendix_c(document: PlanDocument) -> PlanAppendixContent:
    """Return Appendix C exactly as the plan document renders it.

    Args:
        document: Plan document being exported.

    Returns:
        The document's own Appendix C, which lists the frozen planning inputs and the planner's
        stated assumptions. Carrying it unchanged is what keeps the sources and assumptions block
        one rendering for both surfaces (ADR-012 D-17).
    """
    return _appendix(document, PlanAppendix.SOURCES_AND_ASSUMPTIONS)


def _source_manifest_block(sources: _Bounded[SourceManifestEntry], redaction: _Redaction) -> str:
    """Render the LKRES §8 source manifest and its objective-link diagram.

    Args:
        sources: Published manifest entries after the cap.
        redaction: Guard that scrubs the titles, publishers and facets the manifest prints.

    Returns:
        The manifest block. It states why no locator is printed and what each column means, then one
        row per source with version, access, licence, verification decision and objective links.
    """
    preamble = [
        SOURCE_MANIFEST_HEADING,
        "The manifest lists the sources behind this plan by objective, with the snapshot version, "
        "access state, reuse licence and reviewed verification decision (LKRES §8). It is metadata "
        "only: no source text, excerpt, byte or file path is redistributed.",
        "Locators are withheld on purpose. A locator can be a private file path or the employer's "
        "own posting URL, and a portable export must not redistribute either (Engine Spec §12; IDD "
        "§7.1). The snapshot identifier and version locate the source inside the application, "
        "where the citation is authorised.",
    ]
    # An unresolved plan states its empty manifest rather than presenting an empty table as
    # coverage.
    if not sources.kept:
        return _join_optional(
            [
                *preamble,
                "This plan version records no source linked to an objective, so the manifest lists "
                "nothing; a lesson worked without a selected source is delivered in limited mode "
                "rather than with an invented citation.",
                _source_coverage_diagram(()),
            ]
        )
    # One row per snapshot: identity, version, attribution, licence, review state, objective links.
    rows = [
        "| Source | Version | Title | Publisher | Fetched | Access | Licence | Verification | "
        "Objectives | Packs | Unresolved facets |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for entry in sources.kept:
        title = _cell(redaction.apply(entry.title))
        publisher = ABSENT if entry.publisher is None else _cell(redaction.apply(entry.publisher))
        fetched = entry.fetched_at.astimezone(UTC).strftime("%Y-%m-%d")
        facets = (
            ABSENT
            if not entry.unresolved_facets
            else "; ".join(
                _cell(redaction.apply(facet)) for facet in sorted(entry.unresolved_facets)
            )
        )
        rows.append(
            f"| `{entry.snapshot_id}` | {entry.version} | {title} | {publisher} | {fetched} | "
            f"{entry.access_state.value} | {entry.reuse_policy.value} | {entry.review.value} | "
            f"{_links(entry.objective_ids)} | {_links(entry.pack_ids)} | {facets} |"
        )
    blocks = list(preamble)
    blocks.append("\n".join(rows))
    blocks.append(_manifest_reading(sources.kept))
    blocks.append(_omission_sentence(sources.omitted, "source", "sources"))
    blocks.append("Which source serves which objective:")
    blocks.append(_source_coverage_diagram(sources.kept))
    return _join_optional(blocks)


def _manifest_reading(entries: Sequence[SourceManifestEntry]) -> str:
    """Summarise the reviewed states the manifest lists.

    Args:
        entries: Published manifest entries.

    Returns:
        One sentence with the count per verification decision and reuse licence, so a reader sees at
        a glance that a source is limited or metadata-only without re-reading every row.
    """
    decisions = (
        f"{sum(1 for entry in entries if entry.review is decision)} {decision.value}"
        for decision in SourceEvaluationDecision
    )
    metadata_only = sum(
        1 for entry in entries if entry.reuse_policy is SourceReusePolicy.METADATA_ONLY
    )
    return (
        "Review decisions: "
        + ", ".join(decisions)
        + f". Metadata-only licence: {metadata_only} of {len(entries)}."
    )


def _links(identifiers: Sequence[str]) -> str:
    """Render a tuple of identifiers as escaped, sorted, comma-separated backticked values.

    Args:
        identifiers: Identifiers one manifest entry links.

    Returns:
        The rendered cell, or the absent marker when the entry links none. Sorting makes the cell
        independent of the order a pack recorded its links in.
    """
    if not identifiers:
        return ABSENT
    return ", ".join(f"`{identifier}`" for identifier in sorted(identifiers))


def _source_coverage_diagram(entries: Sequence[SourceManifestEntry]) -> str:
    """Render which snapshot serves which objective, and which facets stay uncovered.

    Args:
        entries: Published manifest entries.

    Returns:
        A fenced `mermaid` block with one node per source, one per linked objective and one per
        unresolved facet. The diagram derives from the entry's own links, so it cannot claim a
        coverage the manifest does not record.
    """
    if not entries:
        return _diagram(
            SOURCE_COVERAGE_DIAGRAM_ID,
            ["graph LR", '  none["no source is linked to an objective in this version"]'],
        )
    objectives = sorted({identifier for entry in entries for identifier in entry.objective_ids})
    objective_nodes = {
        identifier: f"o{position}" for position, identifier in enumerate(objectives, start=1)
    }
    lines = ["graph LR"]
    lines.extend(
        f'  {node}["{_mermaid_label(identifier)}"]' for identifier, node in objective_nodes.items()
    )
    facet_position = 0
    for position, entry in enumerate(entries, start=1):
        lines.append(
            f'  s{position}["{_mermaid_label(f"source {position} version {entry.version}")}"]'
        )
        lines.extend(
            f"  s{position} --> {objective_nodes[identifier]}"
            for identifier in sorted(entry.objective_ids)
        )
        for facet in sorted(entry.unresolved_facets):
            facet_position += 1
            lines.append(
                f'  s{position} --> f{facet_position}["'
                f'{_mermaid_label(f"not covered: {_plain(facet)}")}"]'
            )
    return _diagram(SOURCE_COVERAGE_DIAGRAM_ID, lines)


def _evidence_block(plan: PlanVersion, evidence: _Bounded[Evidence]) -> str:
    """Render the evidence-versus-activity block Engine Spec §12 requires.

    Args:
        plan: Plan version whose scheduled activities are counted as the exposure side.
        evidence: Bounded evidence records.

    Returns:
        The block: the distinction in words, one row per accepted evidence record, a statement of
        what the records do not show, and the diagram. Nothing here reports mastery from completion,
        a reading or an unassessed artefact.
    """
    scheduled = sum(len(week.activities) for week in plan.weeks)
    blocks = [
        EVIDENCE_HEADING,
        "Two different things are recorded in this journey. A scheduled activity and a checked box "
        "record work done — exposure. Evidence is what a competency rests on: an accepted, judged "
        "observation of work the learner produced, with the assistance it involved, the rubric "
        "version it was judged against and the scope it applies to. This plan version schedules "
        f"{scheduled} {_plural(scheduled, 'activity', 'activities')}.",
        "The export states no mastery, no score and no confidence percentage: it lists what the "
        "evidence records show and says where nothing supports a claim.",
    ]
    # No evidence is drawn as the distinction itself: exposure with nothing demonstrating it.
    if not evidence.kept:
        blocks.extend(
            [
                "No accepted evidence record is carried, so nothing in this export supports a "
                "competency claim yet and none is implied by progress.",
                _evidence_activity_diagram(plan, ()),
            ]
        )
        return _join_optional(blocks)
    rows = [
        "| Evidence | Skill | Objective | Method | Direction | Assistance | Scope | Rubric | "
        "Attempt | Observed |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for record in evidence.kept:
        rows.append(
            f"| `{record.id}` | `{record.skill_id}` | {_optional_link(record.objective_id)} | "
            f"{record.method.value} | {record.claim_direction.value} | "
            f"{record.assistance_level.value} | {_cell(record.scope)} | "
            f"{_optional_link(record.rubric_version)} | {_optional_link(record.attempt_id)} | "
            f"{record.observed_at.astimezone(UTC).strftime('%Y-%m-%d')} |"
        )
    contradicting = sum(
        1
        for record in evidence.kept
        if record.claim_direction is EvidenceClaimDirection.CONTRADICTS
    )
    blocks.extend(
        [
            "\n".join(rows),
            f"{len(evidence.kept)} accepted {_be(len(evidence.kept), 'record is', 'records are')} "
            f"listed; {contradicting} {_be(contradicting, 'argues', 'argue')} against a claim, "
            "and a contradiction is shown rather than averaged away.",
            _omission_sentence(evidence.omitted, "evidence record", "evidence records"),
            _evidence_activity_diagram(plan, evidence.kept),
        ]
    )
    return _join_optional(blocks)


def _optional_link(identifier: str | None) -> str:
    """Render one optional identifier reference as a backticked cell.

    Args:
        identifier: Identifier the record names, or `None`.

    Returns:
        The identifier in backticks, or the absent marker when the record names none.
    """
    return ABSENT if identifier is None else f"`{identifier}`"


def _evidence_activity_diagram(plan: PlanVersion, evidence: Sequence[Evidence]) -> str:
    """Render exposure and evidence against the skills they do and do not demonstrate.

    Args:
        plan: Plan version whose scheduled activities are the exposure side.
        evidence: Accepted evidence records, sorted.

    Returns:
        A fenced `mermaid` block. Exposure is drawn as a dashed edge that demonstrates nothing,
        so the diagram states the distinction rather than implying that activity advances a skill
        on its own. Every label is escaped.
    """
    scheduled = sum(len(week.activities) for week in plan.weeks)
    lines = ["graph LR"]
    lines.append(
        f'  exposure["{_mermaid_label(f"{scheduled} scheduled activities, exposure only")}"]'
    )
    if not evidence:
        lines.append(
            '  exposure -.->|"does not demonstrate"| none["no accepted evidence recorded"]'
        )
        lines.append(
            '  none --> rule["a checkbox or a completed reading never demonstrates mastery"]'
        )
        return _diagram(EVIDENCE_ACTIVITY_DIAGRAM_ID, lines)
    skills = sorted({record.skill_id for record in evidence})
    skill_nodes = {skill: f"k{position}" for position, skill in enumerate(skills, start=1)}
    lines.extend(f'  {node}["{_mermaid_label(skill)}"]' for skill, node in skill_nodes.items())
    lines.extend(f"  exposure -.->|does not demonstrate| {node}" for node in skill_nodes.values())
    for position, record in enumerate(evidence, start=1):
        label = f"{record.id}: {record.method.value}, {record.assistance_level.value}"
        lines.append(f'  e{position}["{_mermaid_label(label)}"]')
        arrow = (
            "supports"
            if record.claim_direction is EvidenceClaimDirection.SUPPORTS
            else "contradicts"
        )
        lines.append(f"  e{position} -->|{arrow}| {skill_nodes[record.skill_id]}")
    return _diagram(EVIDENCE_ACTIVITY_DIAGRAM_ID, lines)


def _answers_block(attempts: _Bounded[Attempt], warnings: list[Warning]) -> str:
    """Render the opt-in submitted-answers block with the learner's own text kept inert.

    Args:
        attempts: Bounded attempts after the cap.
        warnings: Collector the inclusion warning is appended to.

    Returns:
        The block: one heading per attempt with its activity, assistance and rubric version, and the
        answer text inside a fence longer than any backtick run it carries. Every answer is the
        learner's own text, so it is never redacted; the fence keeps it from becoming document
        structure.
    """
    _warn(
        warnings,
        WARNING_ANSWERS_INCLUDED,
        "this export carries the learner's submitted answer text because the caller asked for it; "
        "the answers sit in inert fences, and no other block of this export quotes submitted work.",
    )
    blocks = [
        ANSWERS_HEADING,
        "This block is present only because the export was asked to include submitted answers. "
        "Each answer is the learner's own text and sits inside a fence longer than any backtick "
        "run it carries, so no answer can open a section, a table or a link.",
    ]
    for attempt in attempts.kept:
        blocks.append(
            f"### {attempt.id} — {attempt.activity_id}, attempt {attempt.attempt_number}, "
            f"{attempt.assistance.value}, rubric `{attempt.rubric_id}` version "
            f"{attempt.rubric_version}"
        )
        blocks.append(_fenced("text", attempt.response))
    blocks.append(_omission_sentence(attempts.omitted, "submitted attempt", "submitted attempts"))
    return _join_optional(blocks)


def _omission_sentence(omitted: int, singular: str, plural: str) -> str:
    """Return the truncation sentence for one block, or an empty string when the cap cut nothing.

    Args:
        omitted: How many entries the cap dropped.
        singular: Name of the collection when one entry is missing.
        plural: Name of the collection when more than one is missing.

    Returns:
        The sentence stating how many entries are missing, or `""` when none are. It is inserted
        where the cut happened, so the block cannot be read as a complete list.
    """
    if omitted < 1:
        return ""
    return TRUNCATION_SENTENCE.format(
        omitted=omitted,
        noun=_plural(omitted, singular, plural),
        verb=_be(omitted, "is", "are"),
    )


def _join_optional(blocks: Sequence[str]) -> str:
    """Join rendered blocks, dropping the empty strings a caller used for absent sentences.

    Args:
        blocks: Blocks to join with one blank line between each.

    Returns:
        The joined text, so a caller can pass `""` for an absent sentence without leaving a gap.
    """
    return "\n\n".join(block for block in blocks if block)


def _assemble(
    document: PlanDocument,
    appendix_a: PlanAppendixContent,
    appendix_b: PlanAppendixContent,
    appendix_c: PlanAppendixContent,
    front: Sequence[str],
    added: Sequence[str],
) -> str:
    """Join the front blocks, the eight sections, the three appendices and the added blocks.

    Args:
        document: Plan document whose section bodies are carried unchanged.
        appendix_a: Rendered book companion.
        appendix_b: Rendered master prompt appendix.
        appendix_c: The document's own sources and assumptions appendix.
        front: Front matter, title, contents and warnings.
        added: Manifest, evidence and, when asked for, the answers block.

    Returns:
        The complete Markdown, ending with exactly one newline. Sections come from the document, so
        this assembly cannot reword a curriculum the learner approved.
    """
    blocks = list(front)
    blocks.extend(section.markdown for section in document.sections)
    blocks.extend([appendix_a.markdown, appendix_b.markdown, appendix_c.markdown])
    blocks.extend(added)
    return "\n\n".join(block for block in blocks if block).rstrip() + "\n"


def _require_within_budget(markdown: str, limits: ExportLimits) -> None:
    """Refuse an export whose Markdown exceeds its byte budget.

    Args:
        markdown: Assembled document.
        limits: Budgets the export must respect.

    Returns:
        None when the document fits.

    Raises:
        ValidationFailure: `PAYLOAD_TOO_LARGE` naming the measured size and the budget. Returning
            a cut document instead would hide a missing week or activity behind a file that looks
            complete (Engine Spec §12 "show that honestly").
    """
    size = len(markdown.encode("utf-8"))
    if size <= limits.max_bytes:
        return
    raise ValidationFailure(
        ErrorCode.PAYLOAD_TOO_LARGE,
        f"the rendered export is {size} bytes against a {limits.max_bytes}-byte budget, so it was "
        "refused rather than truncated; reduce the plan's scope or raise the export budget.",
        details={"field": "markdown", "limit": limits.max_bytes},
    )


class _Redaction:
    """Counts the distinct metadata values that lost a link, a contact detail or a private path.

    One value is often printed twice — a source title appears in the manifest and again in the tutor
    prompt — so the guard counts distinct values by digest rather than per application. It keeps no
    copy of the text it redacted, because retaining it would undo the removal.

    Attributes:
        digests: SHA-256 digest per distinct value the guard changed.
    """

    def __init__(self) -> None:
        """Start a guard that has redacted nothing yet."""
        self.digests: set[str] = set()

    def apply(self, value: str) -> str:
        """Remove every redistributable fragment from one metadata value.

        Args:
            value: Record text the export may print, for example a source title or an author.

        Returns:
            The value with each match replaced by `REDACTION_MARKER`. The value's digest is recorded
            when anything changed, so one warning reports how many distinct values were affected.
        """
        result = value
        changed = False
        for _, pattern in _REDACTIONS:
            result, replaced = pattern.subn(REDACTION_MARKER, result)
            changed = changed or replaced > 0
        if changed:
            self.digests.add(content_hash_of(value))
        return result


def _warn_redaction(warnings: list[Warning], redaction: _Redaction) -> None:
    """Record that metadata values were redacted before they were printed.

    Args:
        warnings: Collector the warning is appended to.
        redaction: Guard that counted the values it changed.

    Returns:
        None. The warning names the count only, so the removed text is not put back into the
        document through the warning that reports it.
    """
    redacted = len(redaction.digests)
    if redacted:
        _warn(
            warnings,
            WARNING_METADATA_REDACTED,
            f"{redacted} metadata {_plural(redacted, 'value', 'values')} carried a link, a "
            f"contact detail or a private path and {_be(redacted, 'was', 'were')} redacted before "
            f"printing.",
        )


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
        text: Record text, for example a book title or a source facet.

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
        text: Record text, for example a deliverable or a facet name.

    Returns:
        The text on one line, so a value the caller supplied cannot start a new block.
    """
    return " ".join(text.split())


def _cell(text: str) -> str:
    """Make one record value safe to place in a Markdown table cell or bullet.

    Args:
        text: Record text, for example a title, a publisher or a warning message.

    Returns:
        The text collapsed to one line, with `&`, `<` and `>` written as entities and every pipe
        escaped, so a value the caller supplied can neither change a table's structure nor become a
        tag the document's sanitiser has to strip (ADR-006). `&` is escaped first so an entity a
        record already carries renders as the characters it wrote rather than as markup.
    """
    plain = _plain(text)
    escaped = plain.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return escaped.replace("|", "\\|")
