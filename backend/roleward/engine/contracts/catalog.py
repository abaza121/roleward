"""The read-only reviewed catalogues a goal picker reads: shared skills and goal templates.

The UI cannot offer a canonical skill or a project template unless the server can list them, and
ADR-014 §9 forbids inventing one: a learner may add any skill *from the reviewed catalogue*, and a
model may propose a target only *within* it. So two documents are published here and nothing else —
`SkillCatalog` lists the reviewed skills and concepts with their labels, definitions and review
status; `GoalTemplateCatalog` lists the reviewed role, project and new-stack templates with their
canonical targets.

Both are read-only shared knowledge, not journey data: they carry no owner, no journey and no
learner content, so `list_skill_catalog` and `list_goal_templates` (plan §7.3) can serve them to any
authenticated caller. Publishing one is a reviewed content decision, which is why each catalogue
names the document version it was read from: a goal or a path pins that version, so a later content
revision cannot silently change what an existing goal required (plan §7.4).

Three rules hold across the module.

**An entry identifier is canonical and closed.** `SkillCatalogEntry.id` accepts exactly a
`skill:<slug>` or a `concept:<slug>` value under the D-04 grammar; a technology, a role, a free-text
label or a temporary model key is refused. A catalogue entry therefore always names an entity the
relation graph can talk about, and a template target always resolves to one.

**A target never leaves the catalogue.** `GoalTemplateTarget.skill_id` is a `SkillId`, and the
validator on `GoalTemplate` refuses a template that names its own targets twice. Resolving a target
against the skills the caller loaded is the runtime's check (ADR-014 §9); this module can only
refuse what is not a canonical skill at all.

**Nothing here is evidence, priority or a promise.** A catalogue entry states what a reviewed
vocabulary contains; a template target states the priority and depth a goal of that kind asks for.
Neither records a learner, a level or an assessment, and no field could: the only identifiers are
canonical knowledge and the only status is the shared `KnowledgeStatus` review lifecycle.
"""

from __future__ import annotations

import re
from typing import Annotated, Final, Self

from pydantic import Field, StringConstraints, model_validator

from .base import StrictModel
from .goal import GoalType, TemplateSlug
from .ids import CANONICAL_SLUG_PATTERN, SkillId
from .knowledge import KnowledgeStatus
from .planning import ObjectiveDepth
from .requirements import RequirementPriority

#: Canonical prefixes a catalogue entry identifier may carry (IDD §3.3; `list_skill_catalog`).
#:
#: Only the two shared knowledge kinds a goal target can name. A technology is a stack component
#: rather than a learnable skill target, and a role is a goal type rather than an entry.
CATALOG_ENTRY_PREFIXES: Final[tuple[str, ...]] = ("skill", "concept")

#: Full grammar of one catalogue entry identifier: a skill or concept prefix plus a canonical slug.
CATALOG_ENTRY_ID_PATTERN: Final[str] = (
    rf"^(?:{'|'.join(CATALOG_ENTRY_PREFIXES)}):{CANONICAL_SLUG_PATTERN}$"
)

_ENTRY_ID_REGEX: Final[re.Pattern[str]] = re.compile(CATALOG_ENTRY_ID_PATTERN)

#: Maximum length of a catalogue label, one-line definition or domain name.
CATALOG_TEXT_MAX_LENGTH: Final[int] = 200

#: Maximum length of an applicability statement or a template rationale.
CATALOG_LONG_TEXT_MAX_LENGTH: Final[int] = 500

#: One short catalogue or template field: a label, a domain or a title.
CatalogLabel = Annotated[
    str,
    StringConstraints(min_length=1, max_length=CATALOG_TEXT_MAX_LENGTH, strip_whitespace=True),
]

#: One paragraph-length catalogue or template field: a definition, a summary or a rationale.
CatalogProse = Annotated[
    str,
    StringConstraints(min_length=1, max_length=CATALOG_LONG_TEXT_MAX_LENGTH, strip_whitespace=True),
]

#: Monotonic version of one reviewed catalogue document (plan §7.4).
DocumentVersion = Annotated[int, Field(ge=1, strict=True)]


class SkillCatalogEntry(StrictModel):
    """One reviewed shared skill or concept, as a goal picker shows it (plan §7.1).

    Attributes:
        id: `skill:<slug>` or `concept:<slug>` identifier of the shared entity, validated against
            the canonical grammar. The field is a plain string narrowed by a validator rather than a
            union alias, so one lookup can address both kinds.
        label: Human-readable name shown in the picker.
        definition: What the skill or concept is, in one reviewable paragraph.
        domain: The seeded domain family the entry belongs to, for grouping in the picker.
        applicability: Where the entry applies, when the reviewed content states it.
        status: Review lifecycle of the entity, reusing the shared `KnowledgeStatus`.
    """

    id: str
    label: CatalogLabel
    definition: CatalogProse
    domain: CatalogLabel
    applicability: CatalogProse | None = None
    status: KnowledgeStatus

    @model_validator(mode="after")
    def _identifier_is_a_canonical_skill_or_concept(self) -> Self:
        """Require the entry to name a shared skill or concept under the D-04 grammar.

        Returns:
            The validated entry unchanged.

        Raises:
            ValueError: If the identifier is not a canonical `skill:` or `concept:` value. ADR-014
                §9 lets a learner add a skill only from the reviewed catalogue, so an entry naming
                anything else — a technology, a role, a temporary model key, an uppercase slug —
                would offer an entity a goal target could never reference.
        """
        if _ENTRY_ID_REGEX.fullmatch(self.id) is None:
            raise ValueError(
                f"catalogue entry {self.id!r} is not a canonical skill or concept identifier; the "
                "reviewed catalogue carries only skill:<slug> and concept:<slug> values, so a goal "
                "target can always resolve to one (ADR-014 §9; D-04)."
            )
        return self


class SkillCatalog(StrictModel):
    """One version of the reviewed skill-and-concept catalogue (plan §7.1).

    Attributes:
        document_version: Version of the reviewed catalogue document these entries were read from;
            a goal pins it so a later content revision cannot silently change what it required.
        entries: The reviewed entries, each identifier once.
    """

    document_version: DocumentVersion
    entries: tuple[SkillCatalogEntry, ...] = ()

    @model_validator(mode="after")
    def _entries_are_unique(self) -> Self:
        """Require each shared entity to be listed once.

        Returns:
            The validated catalogue unchanged.

        Raises:
            ValueError: If an entry identifier appears twice. Two rows for one skill would leave the
                picker's label and definition for that skill ambiguous.
        """
        identifiers = [entry.id for entry in self.entries]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError(
                "a skill catalogue lists each shared entity once; a repeated identifier would give "
                "one skill two labels in the picker (ADR-014 §9)."
            )
        return self


class GoalTemplateTarget(StrictModel):
    """One canonical skill a reviewed goal template asks for (plan §7.4).

    Attributes:
        skill_id: Canonical skill the template targets; it must be a `skill:` value the reviewed
            catalogue carries, which the runtime resolves before a goal may use the template.
        priority: Essential, desirable or uncertain, reusing the requirement vocabulary so a
            template target and a goal target are counted the same way.
        depth: Depth of knowledge the template asks for, reusing the objective vocabulary.
        rationale: Why this skill is a target of this template, in one reviewable paragraph. It is
            the provenance a reviewer checks, so it is required rather than optional.
    """

    skill_id: SkillId
    priority: RequirementPriority
    depth: ObjectiveDepth
    rationale: CatalogProse


class GoalTemplate(StrictModel):
    """One reviewed goal template a learner can start a project or new-stack goal from.

    Attributes:
        slug: Stable slug of the template, the same grammar a goal's `template_slug` carries, so a
            goal references the template it was built from without inventing an identifier.
        type: Which kind of goal the template builds (see `GoalType`).
        title: Short title shown in the template picker.
        summary: What the template prepares the learner for, in one reviewable paragraph.
        document_version: Version of the reviewed template document this template was read from.
        targets: The canonical skills the template asks for, each once.
    """

    slug: TemplateSlug
    type: GoalType
    title: CatalogLabel
    summary: CatalogProse
    document_version: DocumentVersion
    targets: tuple[GoalTemplateTarget, ...] = ()

    @model_validator(mode="after")
    def _targets_are_unique(self) -> Self:
        """Require each target skill to be named once.

        Returns:
            The validated template unchanged.

        Raises:
            ValueError: If a skill is targeted twice. A goal built from the template carries one
                target per skill (D-27), so a duplicated template target would produce a goal the
                goal contract itself would refuse.
        """
        skill_ids = [target.skill_id for target in self.targets]
        if len(set(skill_ids)) != len(skill_ids):
            raise ValueError(
                "a goal template targets each skill once; a goal built from it carries one target "
                "per skill, so a repeated target could never become a valid goal (D-27)."
            )
        return self


class GoalTemplateCatalog(StrictModel):
    """One version of the reviewed goal-template catalogue (plan §7.1).

    Attributes:
        document_version: Version of the reviewed template document these templates were read from.
        templates: The reviewed templates, each slug once, covering the three goal types as the
            reviewed content allows.
    """

    document_version: DocumentVersion
    templates: tuple[GoalTemplate, ...] = ()

    @model_validator(mode="after")
    def _templates_are_unique(self) -> Self:
        """Require each template slug to appear once.

        Returns:
            The validated catalogue unchanged.

        Raises:
            ValueError: If a slug appears twice. A goal names a template by slug, so two templates
                under one slug would make the goal's provenance ambiguous.
        """
        slugs = [template.slug for template in self.templates]
        if len(set(slugs)) != len(slugs):
            raise ValueError(
                "a goal-template catalogue lists each slug once; a goal names its template by "
                "slug, so a duplicate would make that reference ambiguous (plan §7.4)."
            )
        return self
