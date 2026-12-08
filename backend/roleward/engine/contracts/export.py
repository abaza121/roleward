"""Portable journey export and anonymised master-prompt contracts (plan §7.1; I4.06).

Engine Spec §12 makes the export one deterministic artefact: "The engine exports one complete
`obsidian.md` from approved structured records", keeping the eight curriculum sections in order,
appending the book companion, the tutor master prompt and the sources and assumptions, and adding
"the LKRES source manifest with objective links, snapshot versions, access/verification states and
uncovered facets". IDD §7.1 adds the privacy rule: the export contains "No contact details or
unnecessary private identifiers in the portable tutor prompt", and the external prompt omits the
exact employer identity and URL by default.

Three properties are therefore structural rather than editorial.

* **The eight sections and three appendices are fixed.** The export reuses the plan projection's
  section and appendix models, so the export and the web view of one plan version render the same
  eight sections and the same appendices — a document that drops or reorders one is not the
  curriculum the learner approved (IDD §7.1; Engine Spec §12).
* **A content hash identifies the artefact.** The export records the SHA-256 of the Markdown it
  returns, so a cache or a reader can detect a changed document without re-rendering it, and the
  export cache plan §7.2 keeps in `projections` can key on it.
* **No private bytes are representable.** A source manifest entry carries identity, version,
  locator, access and review state — never the source text, an excerpt, a file path or a byte
  and the master prompt carries the prompt text with the objectives and snapshot identifiers it
  embeds, never a contact detail or an employer URL. `extra="forbid"` refuses a field nobody
  so a caller cannot smuggle raw content into the artefact through this contract.

The export contains no hiring probability and no coverage percentage: IDD §7.3 forbids reporting
hiring likelihood, IDD §5.1 rejects invented confidence percentages, and neither field exists here
hold one. What the export may say about progress comes from the records it renders, not from this
module, which only types the artefact.

Writing the file, choosing the destination and regenerating on demand are I4.06's work; nothing here
touches the filesystem, a clock or a model.
"""

from __future__ import annotations

from typing import Self

from pydantic import AwareDatetime, Field, model_validator

from .base import ContentHash, DerivedMarkdown, StrictModel
from .envelope import RecordVersion, Warning
from .ids import ObjectiveId, PackId, PlanId, SourceId
from .notebook import FacetName, SourceEvaluationDecision
from .planning import (
    PlanAppendixContent,
    PlanSectionContent,
    require_canonical_appendices,
    require_canonical_sections,
    require_content_hash,
)
from .sources import (
    SnapshotLocator,
    SourceAccessState,
    SourcePublisher,
    SourceReusePolicy,
    SourceTitle,
)


class SourceManifestEntry(StrictModel):
    """One source behind the export, described by metadata only (LKRES §8; Engine Spec §12).

    LKRES §8 requires the manifest to be listed "by objective, title, publisher, URL,
    version/fetched date, access/verification status and unresolved facets", and IDD §7.1 allows
    "authorised excerpts" anywhere in the export. The entry therefore names the snapshot and its
    reviewed state and carries no source text at all: a reader who needs the passage follows the
    locator to the source, which keeps the export free of redistributed content.

    Attributes:
        snapshot_id: `source:<uuid7>` snapshot the entry describes.
        version: Exact snapshot version the export cites (LKRES §3; §4.1).
        title: Human-readable title (LKRES §8 "title").
        publisher: Publisher or site name when known (LKRES §8 "publisher").
        locator: Canonical URL or private file locator the snapshot was read from (LKRES §8 "URL").
        fetched_at: Retrieval instant, so the export states how current the source is (LKRES §8
            "version/fetched date").
        access_state: Whether the content could be read (Engine Spec §3.2; LKRES §7).
        reuse_policy: What may be stored and shown (IDD §4.3 "metadata-only where reuse is
            unavailable").
        review: The reviewed verification decision for the snapshot (LKRES §8 "verification
            status"; §3 `SourceEvaluation`).
        pack_ids: Packs that selected the snapshot, each once (LKRES §8 "objective links").
        objective_ids: Objectives the snapshot was selected for, each once (LKRES §8).
        unresolved_facets: Facets the source pack could not resolve, each once (LKRES §8
            "unresolved facets").
    """

    snapshot_id: SourceId
    version: RecordVersion
    title: SourceTitle
    publisher: SourcePublisher | None = None
    locator: SnapshotLocator
    fetched_at: AwareDatetime
    access_state: SourceAccessState
    reuse_policy: SourceReusePolicy
    review: SourceEvaluationDecision
    pack_ids: tuple[PackId, ...] = ()
    objective_ids: tuple[ObjectiveId, ...] = ()
    unresolved_facets: tuple[FacetName, ...] = ()


class MasterPrompt(StrictModel):
    """The copy-ready, anonymised tutor prompt the export appends as Appendix B (IDD §7.1).

    Engine Spec §12 requires "a copy-ready self-contained anonymised tutor master prompt including
    the actual syllabus", and IDD §7.1 adds that it must contain "No contact details or unnecessary
    private identifiers". The prompt text embeds the syllabus and the selected sources; the two
    identifier lists record what it embeds so a reader can check it against the plan and the
    manifest, and neither list can carry a person, an employer or a URL.

    Attributes:
        text: The prompt itself, copy-ready for an external tutor.
        objective_ids: Objectives whose syllabus the prompt embeds, each once.
        source_snapshot_ids: Snapshots the prompt instructs the tutor to use, each once (LKRES §8
            "the standalone external tutor prompt embeds actual curriculum and source manifest").
    """

    text: DerivedMarkdown
    objective_ids: tuple[ObjectiveId, ...] = ()
    source_snapshot_ids: tuple[SourceId, ...] = ()

    @model_validator(mode="after")
    def _references_are_distinct(self) -> Self:
        """Refuse a repeated objective or source reference.

        Returns:
            The validated prompt unchanged.

        Raises:
            ValueError: If an objective or snapshot is listed twice. The lists say what the prompt
                embeds, so a repeat would misstate its own syllabus.
        """
        for label, identifiers in (
            ("objectives", self.objective_ids),
            ("sources", self.source_snapshot_ids),
        ):
            if len(set(identifiers)) != len(identifiers):
                raise ValueError(
                    f"the master prompt lists each of its {label} once; the list describes what "
                    "the prompt embeds (Engine Spec §12 self-contained export)."
                )
        return self


class JourneyExport(StrictModel):
    """One portable export of an approved journey (Engine Spec §12; LKRES §8; I4.06).

    It is the artefact the learner downloads or keeps in Obsidian: one Markdown document, its eight
    sections, its three appendices, the source manifest, the anonymised master prompt and the
    warnings a renderer raised. The export is deterministic for a plan version, which the content
    hash makes checkable; a warning states honestly what the renderer could not include rather than
    filling the gap with invented content (Engine Spec §12 "show that honestly" for an unavailable
    objective or resource).

    Attributes:
        plan_id: `plan:<uuid7>` approved plan the export renders.
        plan_version: Exact approved plan version; a regenerated draft is never exported under it.
        markdown: The complete `obsidian.md` document.
        sections: The eight named sections, in order (IDD §7.1; Engine Spec §12).
        appendices: The three named appendices, in order (IDD §7.1).
        source_manifest: One metadata-only entry per source behind the export (LKRES §8).
        master_prompt: Appendix B's copy-ready anonymised tutor prompt (Engine Spec §12).
        warnings: Non-fatal renderer warnings in emission order, for example an unavailable
            objective the export states rather than invents.
        content_hash: SHA-256 of `markdown`, so a reader or cache can detect a changed export.
    """

    plan_id: PlanId
    plan_version: RecordVersion
    markdown: DerivedMarkdown
    sections: tuple[PlanSectionContent, ...] = Field(min_length=1)
    appendices: tuple[PlanAppendixContent, ...] = Field(min_length=1)
    source_manifest: tuple[SourceManifestEntry, ...] = ()
    master_prompt: MasterPrompt
    warnings: tuple[Warning, ...] = ()
    content_hash: ContentHash

    @model_validator(mode="after")
    def _document_is_canonical(self) -> Self:
        """Require the canonical sections and appendices, the hash and one entry per source.

        Returns:
            The validated export unchanged.

        Raises:
            ValueError: If a section or appendix is missing, repeated or out of order, if
                `content_hash` is not the digest of `markdown`, or if one snapshot appears twice in
                the manifest. LKRES §8 lists the manifest per source, and IDD §7.1 fixes the section
                order.
        """
        require_canonical_sections(self.sections)
        require_canonical_appendices(self.appendices)
        require_content_hash(self.markdown, self.content_hash)
        snapshot_ids = [entry.snapshot_id for entry in self.source_manifest]
        if len(set(snapshot_ids)) != len(snapshot_ids):
            raise ValueError(
                "the source manifest describes each snapshot once; LKRES §8 lists sources by "
                "objective, title and version, so a repeated entry would describe one source twice."
            )
        return self
