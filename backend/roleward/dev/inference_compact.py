"""Compact advert extraction: a proposal that names a passage key, and the server derives the rest.

What this prototype measures
----------------------------
INF-D06 attacks the extraction hotspot from the one place the current analyst response is provably
redundant: `JobAnalystProposal` makes the model return each requirement's wording, offsets, excerpt,
basis and priority even though the application already holds the pinned capture. The prototype
therefore defines a second, compact proposal shape that a model could answer with — the canonical
skill, the mapping rationale, the basis, and, for an explicit item, nothing but the server-supplied
passage key — plus the expansion that rebuilds the *same* `JobAnalystProposal` the strict validator
and span extractor already accept. It is one extraction kind, the advert/job extraction; candidate
extraction is deliberately out of scope.

Expansion, never a second validator
-----------------------------------
`expand_compact_proposal` adds no semantic rule of its own and rewrites no engine module. An
explicit item resolves its `passage_key` in the server's passage map and is expanded to
`text=span.excerpt`, `spans=(span,)`, `basis=EXPLICIT` and `priority=stated_priority((excerpt,))`,
which is exactly the value `ProposedJobRequirement` and `job_task(...).span_extractor` already
check. An inferred item carries `basis=INFERRED`, `priority=UNCERTAIN`, no spans and the item's own
`basis_note` and `uncertainty`, and the existing model rules then refuse a missing or unlabelled
basis. The returned document is a `JobAnalystProposal`, so the strict schema, the priority-wording
rule, the inference rule, the single bounded repair and the span audit all stay where they are.

The model never states a position or a quotation
------------------------------------------------
`CompactRequirement` has no `start`, no `end`, no `excerpt` and no `priority`. A re-typed passage
and an invented offset are unrepresentable rather than merely discouraged: the only way an explicit
item can be substantiated is by naming a passage the application supplied, whose exact slice becomes
both
the wording and the citation. A compact explicit item that supplies its own `text` is refused as
`UNKNOWN_PASSAGE`, because a re-typed passage is not a passage the server holds. The refusal
vocabulary is closed (`CompactRefusal`) and every refusal the expander raises is one of its values;
the message is the reason's own label, so no text, excerpt, offset or locator can leak through an
error.

An inference never gains a citation
-----------------------------------
A passage on an inferred item is refused (`PASSAGE_FOR_INFERENCE`) and an inference with no wording
is refused (`MISSING_INFERENCE_TEXT`). Both refusals keep the PRD US-05 rule intact: an inference is
something the advert does not state, so it can carry neither an employer quotation nor a silent
promotion to a must-have, and the expanded requirement is still subject to the model's own
uncertainty and labelled-basis rules.

Scripted bytes, never a token or a latency claim
------------------------------------------------
`run_compact_experiment` serialises the fixture proposal and its expansion with sorted keys and
reports the size difference as `savings_basis="scripted_bytes"`. That is a scripted size proxy on
one synthetic case: it is not a token count, not a latency and not a spend. Every result is
`scripted=True`, `live_disposition="unmeasured"` with `unmeasured_reason="no_live_approval"`, and
`measured=True` is refused before any serialisation, so no arm can invent a provider figure this
prototype has no approval to take.

Section windows, for a later held-out experiment
------------------------------------------------
Plan §4's variant order allows a section experiment only after a compact result justifies it. This
module therefore records the design without wiring it: `section_windows` splits a Markdown advert at
heading lines into windows that tile the input exactly, `local_to_global` maps an offset inside one
window back to the global code-point space a citation uses, and `SECTION_OVERLAP_CODE_POINTS = 0`
records the design's default bounded overlap. Nothing in a runtime path calls either function.

No runtime reachability
-----------------------
No production prompt, manifest, model, gateway, route, setting or default reads this module, and the
candidate prompt under `prompts/experiments/` is not registered in `prompts/manifest.json`, so the
scripted gateway cannot resolve it. The module imports two engine modules and no adapter, provider,
transport, API or CLI: it reads no file, clock, environment or database and opens no socket. It
holds no excerpt of a job text either — a passage arrives as the caller's `SpanProposal`, which the
caller's capture already owns.

Two decisions this card left open
---------------------------------
* An explicit item that supplies `text` is refused as `UNKNOWN_PASSAGE` rather than with a fifth
  refusal label: the card fixes the closed set at four values, and a re-typed passage is precisely a
  passage the server cannot resolve. The behaviour is tested beside the derived-text rule.
* The candidate fixture is labelled `analysis-backend-01`, the card's own key: the frozen analysis
  registry holds `analysis-001` … `analysis-006`, none of which is this prototype's document, and
  the registry is deliberately not edited.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Literal

from roleward.engine.contracts.requirements import RequirementBasis, RequirementPriority
from roleward.engine.runtime.input_text import TEXT_ENCODING, SpanProposal
from roleward.engine.runtime.job_analysis import (
    JobAnalystProposal,
    ProposedJobRequirement,
    ProposedJobSpan,
    stated_priority,
)

#: Version of the candidate compact prompt. It is a versioned candidate only: no manifest entry and
#: no runtime pin names it, so the scripted gateway can never resolve a response for it.
COMPACT_PROMPT_VERSION: Final[str] = "compact-extraction-v1"

#: What the reported saving is measured in. Bytes of one scripted fixture, never a token count.
SAVINGS_BASIS: Final[Literal["scripted_bytes"]] = "scripted_bytes"

#: Why no measured arm exists: the prototype has no approved live call, so it reports nothing it did
#: not observe.
UNMEASURED_REASON: Final[Literal["no_live_approval"]] = "no_live_approval"

#: Code points two adjacent section windows share. Zero is the design's default: the windows tile
#: the input exactly, so a claim split across a heading is joined by offsets rather than by overlap.
SECTION_OVERLAP_CODE_POINTS: Final[int] = 0

#: One Markdown ATX heading line, which is where a section window starts. The markdown grammar is
#: the plan's own (`^#{1,6} `): one to six hashes and a space, at the start of a line.
HEADING_LINE: Final[re.Pattern[str]] = re.compile(r"^#{1,6} (?P<label>.*)$", re.MULTILINE)

#: Message of the refusal a measured arm receives. It names the missing approval and the figures a
#: measured run would have to invent; it states no number.
MEASURED_ARM_MESSAGE: Final[str] = (
    "the compact extraction prototype holds no approved live call, so a measured arm would invent "
    "token counts, latency and spend; only the scripted byte proxy may be reported."
)


class CompactBasis(StrEnum):
    """Which evidence a compact item names, in the same two classes the strict proposal uses.

    Attributes:
        EXPLICIT: The advert states it, so the item names the server-supplied passage key and the
            server derives the wording, the offsets and the priority from that passage.
        INFERRED: The advert does not state it, so the item supplies its own wording and labelled
            basis and cites nothing.
    """

    EXPLICIT = "explicit"
    INFERRED = "inferred"


class CompactRefusal(StrEnum):
    """The closed reasons a compact proposal cannot be re-expanded into a strict proposal.

    Every reason is about the proposal's own data, and none of them carries text: a refusal that
    quoted the item would leak the content it refused.

    Attributes:
        UNKNOWN_PASSAGE: An explicit item names no passage, or a key the server does not hold, or
            states its own `text` instead of relying on the referenced passage.
        FOREIGN_SNAPSHOT: The named passage belongs to another capture than the context's snapshot.
        PASSAGE_FOR_INFERENCE: An inferred item names a passage, which would manufacture a citation.
        MISSING_INFERENCE_TEXT: An inferred item states no wording for the server to carry.
    """

    UNKNOWN_PASSAGE = "unknown_passage"
    FOREIGN_SNAPSHOT = "foreign_snapshot"
    PASSAGE_FOR_INFERENCE = "passage_for_inference"
    MISSING_INFERENCE_TEXT = "missing_inference_text"


class CompactExpansionError(ValueError):
    """One compact proposal the server cannot re-expand, reported by a closed reason only.

    It subclasses `ValueError` so a caller that only guards against a bad document still catches it,
    while a caller that needs to distinguish a data refusal from a setup defect can read `reason`.

    Attributes:
        reason: The one `CompactRefusal` value that names why the proposal was refused.
    """

    __slots__ = ("reason",)

    reason: CompactRefusal

    def __init__(self, reason: CompactRefusal) -> None:
        """Build the refusal from its closed reason and nothing else.

        Args:
            reason: One `CompactRefusal` value; the message is the value's own label, so no excerpt,
                offset or locator in the proposal can travel in the exception text.
        """
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class CompactRequirement:
    """One requirement a compact response proposes, with no position and no quotation.

    The record is deliberately poorer than `ProposedJobRequirement`: it has no offset, no excerpt
    and no priority field, so a compact response cannot state a citation or a priority the server
    should have derived. `text` is the inference's own wording and is refused on an explicit item,
    whose wording is the referenced passage's own slice.

    Attributes:
        skill: Exact `skill:<slug>` identifier the pinned review catalog contains.
        mapping_rationale: One bounded sentence saying why that entry is the requirement's subject.
        basis: Explicit when the advert states it, inferred when it does not.
        passage_key: Server-supplied key (`p1`) of the passage that states an explicit item; `None`
            on an inferred item, and required on an explicit one.
        text: Wording of an inferred item; `None` on an explicit item, whose text the server
            derives.
        basis_note: Labelled inference basis ("implied by …", "inferred from …"), if any.
        uncertainty: What the advert leaves unestablished about this item, if anything.
        temporary_id: Optional call-local reference (`r1`) that is never persisted.
    """

    skill: str
    mapping_rationale: str
    basis: CompactBasis
    passage_key: str | None = None
    text: str | None = None
    basis_note: str | None = None
    uncertainty: str | None = None
    temporary_id: str | None = None


@dataclass(frozen=True, slots=True)
class CompactProposal:
    """The compact response document: compact requirements and the advert's unknowns.

    Attributes:
        requirements: The proposed requirements, in the model's own order.
        unknowns: What the advert never establishes, carried unchanged into the expansion.
    """

    requirements: tuple[CompactRequirement, ...]
    unknowns: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class CompactContext:
    """The server-held material one compact proposal is expanded against.

    Attributes:
        snapshot_id: Application-issued `source:<uuid7>` identifier of the pinned capture. Every
            passage the proposal may name has to belong to exactly this capture.
        passages: Server-supplied key (`p1`) to the exact passage of that capture, carrying the
            snapshot identifier, the half-open offsets and the excerpt the server already owns.
    """

    snapshot_id: str
    passages: Mapping[str, SpanProposal]


@dataclass(frozen=True, slots=True)
class SectionWindow:
    """One Markdown section of an advert, as a half-open range of global code points.

    Attributes:
        index: Zero-based position of the window in the tiled document.
        heading: The heading line's label, or `None` for the text before the first heading and for a
            document that carries no heading at all.
        start: Global code-point offset of the window's first character, inclusive.
        end: Global code-point offset just past its last character, exclusive.
    """

    index: int
    heading: str | None
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class CompactResult:
    """What one scripted compact-versus-expanded experiment observed, and nothing it did not.

    Attributes:
        case_id: Case label the run is filed under.
        requirements: Number of requirements in the expanded proposal.
        explicit: Number of those that are explicit.
        inferred: Number of those that are inferred.
        unknowns: Number of unknown statements carried through.
        passages_used: Passage keys an explicit item referenced, unique in first-use order.
        compact_bytes: UTF-8 bytes of the compact proposal's sorted-key JSON.
        expanded_bytes: UTF-8 bytes of the expanded proposal's sorted-key JSON.
        bytes_saved: `expanded_bytes - compact_bytes`, a scripted size proxy only.
        savings_basis: Always `scripted_bytes`, so no reader can take the figure for a token count.
        scripted: Always `True`; this prototype never calls a provider.
        live_disposition: Always `unmeasured`, because no live run was approved or taken.
        unmeasured_reason: Always `no_live_approval`, the closed reason for that disposition.
    """

    case_id: str
    requirements: int
    explicit: int
    inferred: int
    unknowns: int
    passages_used: tuple[str, ...]
    compact_bytes: int
    expanded_bytes: int
    bytes_saved: int
    savings_basis: Literal["scripted_bytes"]
    scripted: bool
    live_disposition: Literal["unmeasured"]
    unmeasured_reason: Literal["no_live_approval"]


def expand_compact_proposal(
    proposal: CompactProposal, context: CompactContext
) -> JobAnalystProposal:
    """Re-expand one compact proposal into the strict analyst proposal the engine accepts.

    The expansion is total over valid compact data and adds no rule of its own: an explicit item
    becomes the passage's own wording, span and stated priority, an inferred item keeps its labelled
    basis and cites nothing, and the unknowns travel unchanged. Every refusal is a
    `CompactExpansionError` whose reason is one closed `CompactRefusal` value.

    Args:
        proposal: Compact response document to expand.
        context: Server-held snapshot identifier and passage map the response may name.

    Returns:
        The equivalent `JobAnalystProposal`, ready for the existing strict validator and span
        extractor.

    Raises:
        CompactExpansionError: If an explicit item names no passage the context holds or states its
            own text, if a passage belongs to another capture, if an inferred item names a passage,
            or if an inferred item states no wording.
        ValueError: If the arguments are not a compact proposal and context, or a supplied context
            passage carries no excerpt and so cannot be the wording the server derives. Both are
            setup defects rather than anything a compact response could cause.
        pydantic.ValidationError: If the expanded requirement still breaks a semantic rule of
            `ProposedJobRequirement`, for example an inference with no labelled basis. The expansion
            reports that rather than adding a second copy of the rule.
    """
    checked_proposal = _compact_proposal_or_refuse(proposal)
    checked_context = _compact_context_or_refuse(context)
    return JobAnalystProposal(
        requirements=tuple(
            _expanded_requirement(item, checked_context) for item in checked_proposal.requirements
        ),
        unknowns=checked_proposal.unknowns,
    )


def run_compact_experiment(
    case_id: str,
    proposal: CompactProposal,
    context: CompactContext,
    *,
    measured: bool = False,
) -> CompactResult:
    """Report one scripted size comparison between a compact proposal and its expansion.

    The compact and expanded documents are serialised with sorted keys and compared in UTF-8 bytes.
    That is a size proxy over one synthetic fixture: it claims no token count, no latency and no
    spend, and the result says so in three closed fields. A measured arm is refused before anything
    is serialised, because there is no approved live call to measure.

    Args:
        case_id: Case label the run is filed under, for example `analysis-backend-01`.
        proposal: Compact response document, normally decoded from the candidate fixture.
        context: Server-held snapshot identifier and passage map the proposal names.
        measured: Refused when true; the prototype never invents a provider figure.

    Returns:
        The counts, the two serialised sizes, their difference and the scripted disposition.

    Raises:
        ValueError: When `measured` is true, before any expansion or serialisation, and for the
            setup defects `expand_compact_proposal` reports.
        CompactExpansionError: If the compact proposal cannot be re-expanded.
    """
    if measured:
        raise ValueError(MEASURED_ARM_MESSAGE)
    expanded = expand_compact_proposal(proposal, context)
    compact_bytes = _serialised_bytes(_compact_payload(proposal))
    expanded_bytes = _serialised_bytes(expanded.model_dump(mode="json"))
    return CompactResult(
        case_id=case_id,
        requirements=len(expanded.requirements),
        explicit=sum(
            1 for item in expanded.requirements if item.basis is RequirementBasis.EXPLICIT
        ),
        inferred=sum(
            1 for item in expanded.requirements if item.basis is RequirementBasis.INFERRED
        ),
        unknowns=len(expanded.unknowns),
        passages_used=_passage_keys(proposal),
        compact_bytes=compact_bytes,
        expanded_bytes=expanded_bytes,
        bytes_saved=expanded_bytes - compact_bytes,
        savings_basis=SAVINGS_BASIS,
        scripted=True,
        live_disposition="unmeasured",
        unmeasured_reason=UNMEASURED_REASON,
    )


def section_windows(text: str) -> tuple[SectionWindow, ...]:
    """Split one Markdown document at its heading lines into windows that tile it exactly.

    The first window starts at offset 0 and carries no heading when the document opens with
    preamble text; each later window starts on a heading line. Boundaries come only from the
    document's own line starts, so the windows are contiguous and their concatenation is the input:
    `"".join(text[w.start:w.end] for w in windows) == text`. A document with no heading, including
    an empty one, is a single window whose heading is `None`.

    Args:
        text: Document to split, in the half-open code-point space every span uses.

    Returns:
        The windows in document order, each naming the heading line it starts on when it starts on
        one.
    """
    headings = [(match.start(), _heading_label(match)) for match in HEADING_LINE.finditer(text)]
    boundaries = [0]
    # A heading at offset 0 already bounds the first window; any other heading opens a new one.
    boundaries.extend(start for start, _ in headings if start > 0)
    boundaries.append(len(text))
    label_by_start = dict(headings)
    return tuple(
        SectionWindow(
            index=index,
            heading=label_by_start.get(start),
            start=start,
            end=boundaries[index + 1],
        )
        for index, start in enumerate(boundaries[:-1])
    )


def local_to_global(window: SectionWindow, offset: int) -> int:
    """Map an offset inside one section window to the document-wide code-point offset.

    A window is a slice of the document, so a claim quoted from it is addressed globally. The end
    offset is accepted because a half-open range uses it as a position: `offset == end - start`
    maps to the window's global end, which is how two adjacent windows join one excerpt.

    Args:
        window: Window the offset was read in.
        offset: Zero-based offset relative to `window.start`, inclusive of the window's width.

    Returns:
        `window.start + offset`, the same position in the document's own code-point space.

    Raises:
        ValueError: If the offset is negative or beyond the window's width. A local offset that
            cannot be inside the window would silently point at another section.
    """
    width = window.end - window.start
    if offset < 0 or offset > width:
        raise ValueError(
            f"the local offset {offset} lies outside a section window that is {width} code points "
            "wide; map only an offset read inside that window."
        )
    return window.start + offset


def _compact_proposal_or_refuse(value: object) -> CompactProposal:
    """Return one compact proposal, refusing a caller that passed another document.

    The guard takes `object` so the check stays meaningful to a type checker: typed callers reach it
    with a `CompactProposal`, while an untyped caller decoding JSON by hand is refused here rather
    than failing later with an unrelated attribute error.

    Args:
        value: Candidate document, as the caller handed it over.

    Returns:
        The same value, now known to be a `CompactProposal`.

    Raises:
        ValueError: If the value is not a compact proposal. This is a setup defect, not a compact
            data defect, so it carries no closed refusal reason.
    """
    if not isinstance(value, CompactProposal):
        raise ValueError(
            "expand_compact_proposal takes a CompactProposal and a CompactContext; decode the "
            "candidate fixture into those records before expanding it."
        )
    return value


def _compact_context_or_refuse(value: object) -> CompactContext:
    """Return one compact context, refusing a caller that passed something else.

    Args:
        value: Candidate context, as the caller handed it over.

    Returns:
        The same value, now known to be a `CompactContext`.

    Raises:
        ValueError: If the value is not a compact context. A context is engine-supplied, so a wrong
            one is a composition defect rather than a refusal of model data.
    """
    if not isinstance(value, CompactContext):
        raise ValueError(
            "expand_compact_proposal takes the CompactContext the application built from the "
            "pinned capture; a compact response never supplies its own context."
        )
    return value


def _expanded_requirement(
    item: CompactRequirement, context: CompactContext
) -> ProposedJobRequirement:
    """Expand one compact requirement by dispatching on the basis it names.

    Args:
        item: Compact requirement to expand.
        context: Server-held material the item may reference.

    Returns:
        The strict proposal requirement carrying what the item claimed and what the server derived.

    Raises:
        CompactExpansionError: For a refusal that belongs to the item's own data.
    """
    if item.basis is CompactBasis.EXPLICIT:
        return _expanded_explicit(item, context)
    return _expanded_inferred(item)


def _expanded_explicit(item: CompactRequirement, context: CompactContext) -> ProposedJobRequirement:
    """Expand one explicit item from the passage it names, deriving its text and priority.

    The item states no wording, offset or priority, so everything the strict proposal needs comes
    from the server's own passage: the excerpt is the wording, the half-open offsets are the span,
    and `stated_priority` reads the priority out of that same excerpt.

    Args:
        item: Explicit compact requirement.
        context: Server-held snapshot identifier and passage map.

    Returns:
        The strict requirement whose single span is the referenced passage.

    Raises:
        CompactExpansionError: `UNKNOWN_PASSAGE` when the item states its own text or names no
            passage the context holds; `FOREIGN_SNAPSHOT` when the passage belongs to another
            capture.
        ValueError: If the context passage carries no excerpt, which no pinned passage may do.
    """
    if item.text is not None:
        # A re-typed passage is not a passage the server holds, so it cannot be resolved by key.
        raise CompactExpansionError(CompactRefusal.UNKNOWN_PASSAGE)
    span = context.passages.get(item.passage_key) if item.passage_key is not None else None
    if span is None:
        raise CompactExpansionError(CompactRefusal.UNKNOWN_PASSAGE)
    if span.snapshot_id != context.snapshot_id:
        raise CompactExpansionError(CompactRefusal.FOREIGN_SNAPSHOT)
    excerpt = span.excerpt
    if excerpt is None:
        # Nothing to derive the wording from: the context is not the exact passage it claims to be.
        raise ValueError(
            "a compact context passage carries the exact excerpt of the pinned capture; a passage "
            "without one cannot become a requirement's wording."
        )
    return ProposedJobRequirement(
        temporary_id=item.temporary_id,
        text=excerpt,
        skill=item.skill,
        mapping_rationale=item.mapping_rationale,
        basis=RequirementBasis.EXPLICIT,
        priority=stated_priority((excerpt,)),
        spans=(ProposedJobSpan(start=span.start, end=span.end, excerpt=excerpt),),
        basis_note=None,
        uncertainty=item.uncertainty,
    )


def _expanded_inferred(item: CompactRequirement) -> ProposedJobRequirement:
    """Expand one inferred item, keeping it uncited, labelled and uncertain.

    Args:
        item: Inferred compact requirement.

    Returns:
        The strict requirement wording the item supplied, with no span and an uncertain priority.

    Raises:
        CompactExpansionError: `PASSAGE_FOR_INFERENCE` when the item names a passage;
            `MISSING_INFERENCE_TEXT` when it states no wording. A labelled basis is not checked
            here: `ProposedJobRequirement` already refuses a missing or unlabelled one.
    """
    if item.passage_key is not None:
        raise CompactExpansionError(CompactRefusal.PASSAGE_FOR_INFERENCE)
    if item.text is None or not item.text.strip():
        raise CompactExpansionError(CompactRefusal.MISSING_INFERENCE_TEXT)
    return ProposedJobRequirement(
        temporary_id=item.temporary_id,
        text=item.text,
        skill=item.skill,
        mapping_rationale=item.mapping_rationale,
        basis=RequirementBasis.INFERRED,
        priority=RequirementPriority.UNCERTAIN,
        spans=(),
        basis_note=item.basis_note,
        uncertainty=item.uncertainty,
    )


def _compact_payload(proposal: CompactProposal) -> object:
    """Render one compact proposal as JSON-ready data without losing a field.

    Args:
        proposal: Compact response document to render.

    Returns:
        A nested mapping of the proposal's fields, with the closed basis values as their strings, so
        the same document always serialises to the same bytes.
    """
    return {
        "requirements": [_compact_item_payload(item) for item in proposal.requirements],
        "unknowns": list(proposal.unknowns),
    }


def _compact_item_payload(item: CompactRequirement) -> dict[str, object]:
    """Render one compact requirement as JSON-ready data, field for field.

    Args:
        item: Compact requirement to render.

    Returns:
        Every declared field of the requirement, keyed by name, with the basis as its string value
        so a `CompactBasis` member never serialises as an enum repr.
    """
    return {
        "basis": item.basis.value,
        "basis_note": item.basis_note,
        "mapping_rationale": item.mapping_rationale,
        "passage_key": item.passage_key,
        "skill": item.skill,
        "temporary_id": item.temporary_id,
        "text": item.text,
        "uncertainty": item.uncertainty,
    }


def _serialised_bytes(payload: object) -> int:
    """Return the UTF-8 byte length of one payload's canonical JSON.

    Args:
        payload: JSON-serialisable document, normally a compact or an expanded proposal.

    Returns:
        The size in bytes of the sorted-key, compact-separator JSON encoding, which is the
        `scripted_bytes` figure the experiment reports.
    """
    return len(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode(
            TEXT_ENCODING
        )
    )


def _passage_keys(proposal: CompactProposal) -> tuple[str, ...]:
    """Return the passage keys the proposal's explicit items referenced, once each.

    Args:
        proposal: Compact response document to read.

    Returns:
        The keys in first-use order, so two runs over one document report the same tuple.
    """
    return tuple(
        dict.fromkeys(
            item.passage_key for item in proposal.requirements if item.passage_key is not None
        )
    )


def _heading_label(match: re.Match[str]) -> str:
    """Return one heading line's label without its marker or trailing whitespace.

    Args:
        match: Match of `HEADING_LINE` against the document.

    Returns:
        The heading's text, for example `Responsibilities`, so a window names what it covers without
        repeating the Markdown marker.
    """
    return match.group("label").rstrip()
