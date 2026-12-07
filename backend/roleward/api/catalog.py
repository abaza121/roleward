"""The two reviewed catalogue documents the goal picker reads, projected once and read-only.

The onboarding picker and the goal page need the reviewed shared vocabulary and the reviewed goal
templates as documents, and the engine already holds both: `knowledge_seed.v1.json` is the accepted
skill-and-concept seed and `GoalCatalog` composes that seed with the reviewed graph and template
documents. Neither is a request input and neither is learner data, so this module does the one thing
the transport needs — project them into the frozen `SkillCatalog` and `GoalTemplateCatalog`
contracts that `list_skill_catalog` and `list_goal_templates` answer with — and nothing else. It
reads no database, runs no statement, calls no model and touches no network.

Three rules shape the module.

**The projection happens once, in the constructor.** A catalogue is committed, reviewed and
immutable at runtime, so a request has nothing to add to it: the constructor builds both documents
and the two methods return those same instances. A read therefore opens no file, and two reads in
one application serve equal documents. Rebuilding a document per request would pay for work that
cannot produce a new answer and would let two responses to one client disagree.

**Review status is carried through, never interpreted.** Every entry is published under the review
status of the seed document that carries it, exactly as `SeedCatalog.shared_entities` publishes it.
A `pending_review` entry therefore stays visible and stays labelled pending: the picker is where a
reviewer's decision becomes visible, so filtering one out would hide the very state the lifecycle
exists to report, and relabelling it `accepted` would publish unreviewed content as reviewed
(Engine Spec §3.3; IDD §3.2).

**Shared knowledge only, and bounded by the committed documents.** No field here can hold an owner,
a journey, a profile, a goal, a note or a passage: an entry carries a label, a definition, a domain
and an applicability, and a template carries a slug, a closed goal type, a title, a summary and its
canonical targets, all of which the reviewed documents already state. The response is bounded by
those documents rather than by anything a caller sends, because neither read takes a parameter: at
seed version 1 the skill catalogue holds one entry per reviewed entry (45), and at template document
version 1 the template catalogue holds one template per reviewed template (9), with every text field
capped by the contract's own limits — `label` and `domain` at 200 characters, `definition`,
`applicability` and `rationale` at 500. A larger answer would need a new reviewed document, not a
longer request.
"""

from __future__ import annotations

from typing import Final

from roleward.engine.contracts.catalog import GoalTemplate as PublishedTemplate
from roleward.engine.contracts.catalog import (
    GoalTemplateCatalog,
    GoalTemplateTarget,
    SkillCatalog,
    SkillCatalogEntry,
)
from roleward.engine.contracts.goal import GoalType
from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.runtime.goal_catalog import GoalCatalog
from roleward.engine.runtime.goal_templates import GoalTemplate as ReviewedTemplate
from roleward.engine.runtime.goal_templates import TemplateTarget
from roleward.engine.runtime.knowledge_seed import Applicability, SeedCatalog, SeedEntry

#: Separator between the parts of one seed applicability statement.
#:
#: The reviewed seed records applicability as a context plus an optional technology and version
#: range, while `SkillCatalogEntry.applicability` is the one prose field a picker shows beside an
#: entry. Joining the parts keeps every reviewed qualifier: dropping the technology or its version
#: range would publish "applies to HTTP endpoints" without saying which product or release the entry
#: was reviewed for. The longest committed applicability composes to 177 characters, inside the
#: contract's 500.
APPLICABILITY_SEPARATOR: Final[str] = "; "


class CatalogService:
    """One application's reviewed catalogues, projected once and served read-only.

    The service is constructed with the collaborators the application already composed — the loaded
    seed and the composed `GoalCatalog` — and holds the two published documents for its lifetime.
    Both are derived from committed bytes, so nothing here reassigns a field after construction and
    neither method can change what a later read answers.

    Attributes:
        seed: The loaded canonical seed both documents were read against.
        goal_catalog: The composed catalogue carrying the reviewed graph and template documents.
        skills_document: The published skill-and-concept catalogue, in canonical identifier order.
        template_document: The published goal-template catalogue, in the loader's `(type, slug)`
            order with each template's canonical targets.
    """

    __slots__ = ("goal_catalog", "seed", "skills_document", "template_document")

    def __init__(self, seed: SeedCatalog, goal_catalog: GoalCatalog) -> None:
        """Compose both catalogues from the documents the application loaded.

        Args:
            seed: The loaded canonical seed, normally `GoalCatalog.seed`, so the vocabulary and the
                templates cannot disagree about which identifiers exist.
            goal_catalog: The composed goal catalogue the application built once through
                `load_goal_catalog`, carrying the reviewed graph and template documents.

        Raises:
            ValueError: If the two arguments name different seed versions, which would publish one
                document's entries under another document's version. `load_goal_catalog` already
                refuses that composition, so reaching it here means a caller passed a seed that did
                not come from the catalogue's own composition.
        """
        if seed.version != goal_catalog.seed.version:
            raise ValueError(
                f"the seed is version {seed.version} but the goal catalogue composed version "
                f"{goal_catalog.seed.version}; project both catalogues from one composition."
            )
        self.seed = seed
        self.goal_catalog = goal_catalog
        # Both documents are built here, once, so a request neither reads a file nor regenerates
        # anything: a reviewed catalogue cannot change between two reads of the same application.
        self.skills_document = _skill_catalog(seed)
        self.template_document = _goal_template_catalog(goal_catalog)

    def skills(self) -> SkillCatalog:
        """Return the reviewed skill-and-concept catalogue.

        Every reviewed entry is listed — `skill:` and `concept:` alike — ordered by canonical
        identifier and published under the seed's own review status. A `pending_review` entry is
        published as pending rather than hidden or relabelled, because the picker is where that
        decision is meant to be visible.

        Returns:
            The projected catalogue with the seed's document version, holding at most one entry per
            reviewed seed entry (45 at seed version 1). No scope or caller value reaches the
            projection, so the same application answers the same document to any signed-in owner.
        """
        return self.skills_document

    def templates(self) -> GoalTemplateCatalog:
        """Return the reviewed goal-template catalogue.

        Each template carries its goal type, title, summary, its own pinned document version and its
        canonical targets with the priority, depth and rationale the reviewed document states. The
        targets are projected in the loader's `skill_id` order, so a template and the goal built
        from it name the same skills in the same order.

        Returns:
            The projected template catalogue with the template document's version, holding at most
            one template per reviewed template (9 at document version 1).
        """
        return self.template_document


def _applicability_text(applicability: Applicability) -> str:
    """Render one seed applicability as the single prose field the contract publishes.

    Args:
        applicability: The entry's reviewed applicability record.

    Returns:
        The context, then the technology and the version range when the entry states them, joined by
        `APPLICABILITY_SEPARATOR`. A version range always follows its technology because the seed
        refuses one without the other, so the sentence never names a release of nothing.
    """
    parts = [applicability.context]
    # The optional qualifiers are appended in the order that reads as a sentence: what the skill
    # applies to, which product it is specific to, then the releases it was reviewed for.
    if applicability.technology is not None:
        parts.append(applicability.technology)
    if applicability.version_range is not None:
        parts.append(applicability.version_range)
    return APPLICABILITY_SEPARATOR.join(parts)


def _entry(
    entry: SeedEntry, domain_labels: dict[str, str], status: KnowledgeStatus
) -> SkillCatalogEntry:
    """Project one seed entry into the published catalogue entry.

    Args:
        entry: Reviewed seed entry to project.
        domain_labels: Map from declared domain slug to its label, built from the seed header.
        status: Review status of the seed document, passed to the contract unchanged.

    Returns:
        The catalogue entry, with every reviewed field carried across and none invented. The domain
        is the header's human-readable label rather than its slug, because
        `SeedCatalog.shared_entities` projects the seed the same way and a picker groups entries by
        the words the reviewer chose.

    Raises:
        KeyError: If the entry names a domain the header does not declare. `load_seed` refuses that
            at load time, so reaching it here means the catalogue was built outside its loader.
    """
    return SkillCatalogEntry(
        id=entry.id,
        label=entry.label,
        definition=entry.definition,
        domain=domain_labels[entry.domain],
        applicability=_applicability_text(entry.applicability),
        status=status,
    )


def _skill_catalog(seed: SeedCatalog) -> SkillCatalog:
    """Project every reviewed seed entry into the published skill catalogue.

    Args:
        seed: Loaded canonical seed document.

    Returns:
        The catalogue with the seed's own document version and its entries ordered by canonical
        identifier. Ordering by identifier rather than by the seed's domain-then-identifier order
        makes the published order a property of the identifiers alone, so a review that regroups
        domains cannot reorder what a client already read.
    """
    domain_labels = {domain.slug: domain.label for domain in seed.domains}
    ordered = sorted(seed.entries, key=lambda entry: entry.id)
    return SkillCatalog(
        document_version=seed.version,
        entries=tuple(_entry(entry, domain_labels, seed.review_status) for entry in ordered),
    )


def _target(target: TemplateTarget) -> GoalTemplateTarget:
    """Project one reviewed template target into the published target.

    Args:
        target: One target of a reviewed template document.

    Returns:
        The published target with its canonical skill, priority, depth and rationale. The loader's
        per-target provenance (`seed_entry` or `authored`) is not published: the contract has no
        field for it and it is the reviewer's record rather than the picker's input.
    """
    return GoalTemplateTarget(
        skill_id=target.skill_id,
        priority=target.priority,
        depth=target.depth,
        rationale=target.rationale,
    )


def _template(template: ReviewedTemplate) -> PublishedTemplate:
    """Project one reviewed goal template into the published template.

    Args:
        template: One template of the reviewed document.

    Returns:
        The published template with its slug, closed goal type, title, summary, pinned document
        version and canonical targets in the reviewer's `skill_id` order.
    """
    return PublishedTemplate(
        slug=template.slug,
        type=GoalType(template.type.value),
        title=template.title,
        summary=template.summary,
        document_version=template.document_version,
        targets=tuple(_target(target) for target in template.targets),
    )


def _goal_template_catalog(goal_catalog: GoalCatalog) -> GoalTemplateCatalog:
    """Project the composed template document into the published template catalogue.

    Args:
        goal_catalog: The composed catalogue the application loaded once.

    Returns:
        The catalogue with the template document's own version and its templates in the loader's
        `(type, slug)` order, each with its canonical targets.
    """
    return GoalTemplateCatalog(
        document_version=goal_catalog.template_version(),
        templates=tuple(_template(template) for template in goal_catalog.templates.templates),
    )


__all__ = ["APPLICABILITY_SEPARATOR", "CatalogService"]
