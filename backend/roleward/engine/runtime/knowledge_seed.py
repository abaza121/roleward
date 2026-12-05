"""The reviewed canonical skill seed: one versioned document and one read-only deterministic loader.

I1-03 versions a narrow seed of canonical shared knowledge for the three domains LKRES §10 already
uses for its fixture corpus — backend engineering, CUDA/GPU engineering and game engineering — so
canonical lookup (I1-13) resolves against committed, reviewed data rather than evaluation labels.
`knowledge_seed.v1.json` is that document; this module validates it and derives the read-only view
the application uses.

Rules this module implements
----------------------------
* **Versioned data, stable identifiers.** The file name and its `version` field carry the seed
  version, and its `comment` and `change_note` say what the file is and what changed in it. A
  canonical identifier is the D-04 slug itself (`skill:api-idempotency`), never an array position,
  so adding, removing or reordering an entry cannot rename an existing skill (ADR-004 D-04).
* **Deterministic and read-only.** `load_seed` parses the bytes it is given and writes nothing: no
  file, no cache, no mutation of committed data. Entries are ordered by declared domain and then by
  canonical identifier, so the same data produces the same catalog whether the file lists entries
  alphabetically, by domain or in review order, and whether a checkout holds LF or CRLF. Two
  processes, and the same process twice, agree.
* **Aliases carry their context, and a conflict is not an ambiguity.** A surface form is owned by a
  node together with the context it appears in and the sense it names there. `DI` legitimately
  names both the composition technique (`skill:dependency-injection`) and the framework's built-in
  container (`skill:aspnet-core-dependency-injection`) because the two claims say different things
  about where the form appears; the catalog reports that surface as ambiguous, so resolution
  defers it rather than merging (IDD §3.5 step 3, T06, I1-13). A *conflict* — two nodes claiming
  one form with the same context and sense, a duplicate canonical identifier or label, an alias
  that repeats another node's label, or one entry listing a surface twice — is a defect in reviewed
  data and raises `KnowledgeSeedError` (Engine Spec §3.3: duplicate canonical keys are rejected,
  never merged).
* **Provenance is a citation, not a fetched snapshot.** Every entry names a publisher, a reference,
  an edition and the licence or permission basis the seed relies on, and every definition is
  written here in this repository's own words: no excerpt, chapter title or taxonomy text is
  reproduced. `retrieved_on` therefore stays empty in version 1 — nothing was fetched in this
  offline milestone — and the contract `source_refs` stay empty too, because a `source:<uuid7>`
  snapshot records a document that was actually retrieved (L1-02). The seed is citable knowledge
  whose exact passages arrive later; it never passes itself off as read material (IDD §4.2).

Why the data models are not `StrictModel`
-----------------------------------------
`roleward.engine.contracts.base.StrictModel` adds `schema_version` as `Literal[1]`, the *wire*
contract version (plan §5). The seed is a reviewed data file with its own `version`, and a second
version field would leave two numbers to keep in step. These models keep `StrictModel`'s two
guarantees — unknown fields rejected, instances frozen — without borrowing its wire version. The
canonical entities themselves are not redefined: `SkillId`, `ConceptId`, `EntityLabel`,
`EntityDefinition`, `EntityAlias`, `KnowledgeStatus`, `Skill` and `Concept` are imported from the
contract modules, so a seed entry cannot drift from the contract the rest of the engine validates.

Out of scope: this module resolves nothing, commits nothing and reads nothing outside the seed
document. Alias resolution and its shortlist are I1-13, transactional catalog seeding is I1-13's
adapter, relations are I1-14, and the annotations tree under `evaluations/` stays off this path —
`tests/invariants/test_i1_skill_seed.py` proves that with an audit hook on `open`.
"""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from importlib.resources import files
from types import MappingProxyType
from typing import Annotated, Final, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from roleward.engine.contracts.ids import CANONICAL_SLUG_PATTERN, ConceptId, SkillId
from roleward.engine.contracts.knowledge import (
    Concept,
    EntityAlias,
    EntityDefinition,
    EntityLabel,
    KnowledgeStatus,
    Skill,
)

#: Committed seed document this loader reads, next to the `roleward.engine` package.
#:
#: The `v1` suffix is `SEED_VERSION`; a later version gets its own file and its own module version,
#: so a reviewer can diff two seeds side by side instead of reading a rewritten file.
SEED_FILENAME: Final[str] = "knowledge_seed.v1.json"

#: Document type this loader accepts, so a file written for another purpose cannot load as a seed.
SEED_DOCUMENT: Final[Literal["roleward.knowledge-seed"]] = "roleward.knowledge-seed"

#: The only seed version this loader understands.
SEED_VERSION: Final[int] = 1

#: D-04 identifier prefix of a skill entry, used to narrow an entry when it is projected.
SKILL_ENTITY_PREFIX: Final[str] = "skill:"

#: Free text in the seed: a domain scope, an alias context, a citation field.
#:
#: The contract's `EntityAlias` is not reused for these because it names a different job: an alias
#: is a surface form a requirement could use, while a citation reference is not. The constraint is
#: the same one the contract applies, so an entry cannot satisfy the schema with a blank field.
SeedText = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Domain key used by entries and declared in the document header.
#:
#: Reuses `CANONICAL_SLUG_PATTERN` rather than defining a second slug grammar: a domain key is a
#: lowercase hyphenated slug for the same reasons a canonical identifier is.
DomainSlug = Annotated[
    str, StringConstraints(pattern=rf"^{CANONICAL_SLUG_PATTERN}$", max_length=48)
]


def normalise_surface(text: str) -> str:
    """Normalise one label or alias into the key a lookup compares.

    NFKC composes compatibility forms, casefolding removes case differences that a plain `lower`
    misses in some scripts, and every whitespace run becomes one space. Punctuation is deliberately
    *not* folded: `ASP.NET Core DI` and `ASP.NET Core dependency injection` are different surface
    forms, and merging them would hide an ambiguity the resolver must report rather than resolve
    (IDD §3.5 step 3).

    Args:
        text: Label or alias exactly as the seed stores it.

    Returns:
        The comparison key: NFKC-normalised, casefolded, whitespace-collapsed and stripped.
    """
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class KnowledgeSeedError(ValueError):
    """Raised when the committed seed cannot be loaded as reviewed data.

    A seed failure is a defect in this repository, never a learner-facing outcome: the document is
    committed, reviewed and immutable at runtime, so a malformed one — a broken schema, a duplicate
    canonical identifier, a conflicting alias claim, an unsupported version — stops the call loudly
    instead of being dropped, defaulted or partially loaded. The message names the offending
    identifier, label or surface form and the rule that rejected it, so a reviewer can correct the
    data without a debugger; it carries only seed text.
    """


class Sense(StrEnum):
    """Which kind of knowledge a surface form names in one context.

    The qualifier is what keeps distinct senses apart when a form such as `DI` is used for more than
    one thing (IDD §3.5 example, T06). It is closed so a resolver can branch on the value and a
    reviewer can see the claimed sense without reading prose.

    Attributes:
        TECHNIQUE: A way of doing something that is not tied to one product, for example
            constructor injection.
        FRAMEWORK_IMPLEMENTATION: A named implementation of a technique inside one framework, for
            example the container ASP.NET Core supplies.
        PRINCIPLE: A design rule or constraint, for example dependency inversion.
        MECHANISM: A provided facility named as a mechanism, for example CUDA graphs.
        PRACTICE: A working habit judged by its outcome, for example kernel profiling.
        TOOL: A named tool rather than an ability, for example a profiler's own name.
        LANGUAGE: A programming language named as a language, for example C#, where a technique
            or tool sense would misdescribe what a requirement is asking for.
    """

    TECHNIQUE = "technique"
    FRAMEWORK_IMPLEMENTATION = "framework_implementation"
    PRINCIPLE = "principle"
    MECHANISM = "mechanism"
    PRACTICE = "practice"
    TOOL = "tool"
    LANGUAGE = "language"


class PermissionBasis(StrEnum):
    """Why the seed may name a reference without reproducing it.

    Every member describes a permission basis that needs no redistribution licence because no text
    is copied, and each says what the reviewer should check. The seed states the basis per entry so
    a licensed corpus can be added later without changing how the existing entries are justified.

    Attributes:
        SPECIFICATION_REFERENCE: A published standard or specification, cited by section.
        DOCUMENTATION_REFERENCE: Vendor or community documentation, cited by title and section.
        OPEN_LICENCE_REFERENCE: Openly licensed material, attributed under its licence.
        BOOK_REFERENCE: A commercially published book or article, cited by edition and chapter.
    """

    SPECIFICATION_REFERENCE = "specification_reference"
    DOCUMENTATION_REFERENCE = "documentation_reference"
    OPEN_LICENCE_REFERENCE = "open_licence_reference"
    BOOK_REFERENCE = "book_reference"


class _SeedModel(BaseModel):
    """Strict, immutable base for the seed document's own models.

    Unknown fields are rejected and instances freeze after construction, exactly as the contract
    models do. The wire `schema_version` is not added here: the seed carries its own `version`, and
    duplicating the contract version would give a reviewer two numbers to reconcile.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, validate_assignment=False)


class SeedDomain(_SeedModel):
    """One domain the seed covers, declared in the document header.

    Attributes:
        slug: Lowercase hyphenated key the entries reference, for example `backend-engineering`.
        label: Human-readable domain name for review and display.
        scope: What the domain covers here, so a reviewer can judge whether an entry belongs in it.
    """

    slug: DomainSlug
    label: EntityLabel
    scope: SeedText


class Applicability(_SeedModel):
    """Where one skill applies, in the terms a requirement or a CV would state it.

    Attributes:
        context: The setting the skill is exercised in, for example a service that accepts retried
            requests.
        technology: Named tool, framework or standard family the skill is specific to, if any.
            `None` means the skill is not tied to one product.
        version_range: Versions the entry is reviewed for, for example `ASP.NET Core 8 and later`.
            Requires `technology`: a version without a product names nothing.
    """

    context: SeedText
    technology: SeedText | None = None
    version_range: SeedText | None = None

    @model_validator(mode="after")
    def _version_range_needs_a_technology(self) -> Self:
        """Refuse a version range that names no technology.

        Returns:
            The validated applicability unchanged.

        Raises:
            ValueError: If `version_range` is set while `technology` is `None`, which records an
                applicability version no reviewer can check against a product.
        """
        if self.version_range is not None and self.technology is None:
            raise ValueError(
                "version_range requires technology: a version range identifies which release of a "
                "named product the skill is reviewed for."
            )
        return self


class AliasContext(_SeedModel):
    """One alternative surface form for an entry, with the context that tells it apart.

    Attributes:
        text: The surface form as a requirement, CV or question writes it, for example `DI`.
        context: Where this form means this node, for example the .NET configuration discussion in
            which the framework container is meant.
        sense: Which kind of knowledge the form names in that context.
    """

    text: EntityAlias
    context: SeedText
    sense: Sense


class Provenance(_SeedModel):
    """The reviewer-checkable citation one entry rests on, and why naming it is permitted.

    Attributes:
        publisher: Organisation or author that publishes the reference.
        reference: Document and section or chapter, specific enough for a reviewer to open it.
        version: Edition, revision or release the reference was read from, for example `RFC 9110`.
        licence: The licence or publication terms the reference is published under.
        permission_basis: Closed category explaining why citing the reference reproduces nothing.
        retrieved_on: Date the reference was last fetched and checked, or `None` when it was cited
            from its edition without a fetch. Version 1 records no date because this milestone is
            offline; claiming one would be fabricated provenance (IDD §4.2).
    """

    publisher: SeedText
    reference: SeedText
    version: SeedText
    licence: SeedText
    permission_basis: PermissionBasis
    retrieved_on: date | None = None


class SeedEntry(_SeedModel):
    """One canonical shared-knowledge entry of the seed.

    Attributes:
        id: D-04 canonical identifier; the `skill:` or `concept:` prefix fixes the entity type.
        label: Human-readable name shown to a learner and used for review (IDD §3.2).
        definition: What the entry means, in this repository's own words.
        domain: Declared domain key the entry belongs to.
        applicability: Where the skill applies, including a version range when it is tied to one.
        alias_contexts: Alternative surface forms, at least one, each with its own context and
            sense. One entry therefore never has an unqualified alias.
        provenance: Citation and permission basis for the entry.
    """

    id: SkillId | ConceptId
    label: EntityLabel
    definition: EntityDefinition
    domain: DomainSlug
    applicability: Applicability
    alias_contexts: tuple[AliasContext, ...] = Field(min_length=1)
    provenance: Provenance

    @model_validator(mode="after")
    def _aliases_add_a_distinct_surface_form(self) -> Self:
        """Refuse aliases that repeat one another or restate the entry's own label.

        Returns:
            The validated entry unchanged.

        Raises:
            ValueError: If two aliases normalise to the same surface form, or if one normalises to
                the label itself, where it would add no lookup value and hide a missing synonym.
        """
        label_surface = normalise_surface(self.label)
        seen: set[str] = set()
        for alias in self.alias_contexts:
            surface = normalise_surface(alias.text)
            if surface == label_surface:
                raise ValueError(
                    f"entry {self.id} lists its own label as an alias; an alias must add a surface "
                    "form a requirement could use instead of the label."
                )
            if surface in seen:
                raise ValueError(
                    f"entry {self.id} lists the surface form {alias.text!r} twice; one entry owns "
                    "one claim per surface form."
                )
            seen.add(surface)
        return self


class SeedDocument(_SeedModel):
    """The whole committed seed document, as parsed and before any cross-entry review.

    Attributes:
        document: Document type marker, so another committed JSON file cannot load as a seed.
        version: Seed data version; must equal `SEED_VERSION`.
        comment: Short header comment: what the file is, its version and its provenance policy.
        change_note: What changed in this version, so a reviewer reads the delta first.
        review_status: Review lifecycle every entry is published under (IDD §3.2). Version 1 is
            `accepted`, because the owner is recorded as the CP8 reviewer, and the flip changed the
            data value plus the three assertions that pin it.
        domains: Every domain the entries may reference, in review order.
        entries: The canonical entries, in the order the file lists them.
    """

    document: Literal["roleward.knowledge-seed"]
    version: int
    comment: SeedText
    change_note: SeedText
    review_status: KnowledgeStatus
    domains: tuple[SeedDomain, ...] = Field(min_length=1)
    entries: tuple[SeedEntry, ...] = Field(min_length=1)


@dataclass(frozen=True, slots=True)
class SurfaceOwner:
    """One node's claim on a surface form, with the context that tells the claims apart.

    Attributes:
        canonical_id: Canonical identifier of the entry that claims the form.
        context: Context the alias was recorded for, or `None` when the claim is the entry's label.
        sense: Sense the alias names in that context, or `None` for a label claim.
    """

    canonical_id: str
    context: str | None
    sense: Sense | None


@dataclass(frozen=True, slots=True)
class AmbiguousSurface:
    """A normalised surface form claimed by more than one entry, kept for deferral.

    The catalog reports these instead of choosing an owner: IDD §3.5 step 3 defers ambiguity rather
    than merging on similarity, and I1-13 needs the shortlist and its contexts to explain the
    deferral (T06). Claims are ordered by canonical identifier, so the report is stable.

    Attributes:
        surface: Normalised surface form, as `normalise_surface` produces it.
        owners: Every claim on that form, each with its context and sense.
    """

    surface: str
    owners: tuple[SurfaceOwner, ...]


@dataclass(frozen=True, slots=True)
class _SurfaceClaim:
    """One claim on one surface form, before the claims are grouped by surface.

    Attributes:
        surface: Normalised surface form the claim is made on.
        owner: The entry, context and sense that make the claim.
    """

    surface: str
    owner: SurfaceOwner


@dataclass(frozen=True, slots=True)
class SeedCatalog:
    """Immutable, ordered view of one loaded seed document.

    The catalog is derived data: every field is built by `load_seed` from the document's bytes and
    nothing here is written back. It holds the document's own values plus three derived indexes the
    resolver and a reviewer both need — the surface-form index, the ambiguity report and the
    identifier lookup — so neither has to rebuild them and neither can disagree about ordering.

    Attributes:
        document: Document type marker the file declared.
        version: Seed data version that was loaded.
        comment: Header comment from the document.
        change_note: Change note from the document.
        review_status: Review lifecycle every entry is published under.
        domains: Declared domains, in the document's review order.
        entries: Entries ordered by declared domain, then canonical identifier.
        alias_index: Read-only map from normalised surface form to the canonical identifiers that
            claim it, sorted by identifier. Labels and aliases are both surface forms.
        ambiguous_surfaces: Surface forms with more than one claim, sorted by surface, each carrying
            every claim with its context and sense.
        by_id: Read-only map from canonical identifier to its entry.
    """

    document: str
    version: int
    comment: str
    change_note: str
    review_status: KnowledgeStatus
    domains: tuple[SeedDomain, ...]
    entries: tuple[SeedEntry, ...]
    alias_index: Mapping[str, tuple[str, ...]]
    ambiguous_surfaces: tuple[AmbiguousSurface, ...]
    by_id: Mapping[str, SeedEntry]

    def shared_entities(self) -> tuple[Skill | Concept, ...]:
        """Project every entry into the contract entity it declares.

        The projection is what proves the seed is contract-shaped rather than an ad-hoc format: a
        `skill:` entry becomes a `Skill` and a `concept:` entry a `Concept`, each carrying the
        document's review status, the alias texts and no source references. `source_refs` stays
        empty on purpose — version 1 cites references a reviewer can open but stores no fetched
        snapshot, so nothing here reads as a source-established fact.

        Returns:
            The contract entities in catalog order, one per entry.
        """
        domain_labels = {domain.slug: domain.label for domain in self.domains}
        return tuple(
            _project(entry, domain_labels[entry.domain], self.review_status)
            for entry in self.entries
        )


def _project(entry: SeedEntry, domain_label: str, status: KnowledgeStatus) -> Skill | Concept:
    """Build the contract entity for one seed entry.

    Args:
        entry: Validated seed entry to project.
        domain_label: Human-readable label of the entry's declared domain.
        status: Review lifecycle the document publishes its entries under.

    Returns:
        A `Skill` for a `skill:` identifier, otherwise a `Concept` carrying the domain label.
    """
    aliases = tuple(alias.text for alias in entry.alias_contexts)
    # The identifier union was validated by its D-04 prefix, so the prefix is a safe branch: a
    # `concept:` identifier can never reach the `Skill` arm and vice versa.
    if entry.id.startswith(SKILL_ENTITY_PREFIX):
        return Skill(
            id=entry.id,
            label=entry.label,
            definition=entry.definition,
            aliases=aliases,
            status=status,
        )
    return Concept(
        id=entry.id,
        label=entry.label,
        definition=entry.definition,
        aliases=aliases,
        status=status,
        domain=domain_label,
    )


def _domain_order(domains: tuple[SeedDomain, ...]) -> Mapping[str, int]:
    """Index the declared domains by their position in the document header.

    Args:
        domains: Declared domains in review order.

    Returns:
        Read-only map from domain slug to its declared position, which is the catalog's first sort
        key.

    Raises:
        KnowledgeSeedError: If one slug is declared twice, because an entry's domain would then
            have two positions and ordering would depend on which declaration came first.
    """
    order: dict[str, int] = {}
    for position, domain in enumerate(domains):
        if domain.slug in order:
            raise KnowledgeSeedError(
                f"domain {domain.slug!r} is declared twice in the seed header; a domain has one "
                "scope and one place in the review order."
            )
        order[domain.slug] = position
    return MappingProxyType(order)


def _require_declared_domains(entries: tuple[SeedEntry, ...], order: Mapping[str, int]) -> None:
    """Require every entry to name a domain the header declares.

    Args:
        entries: Entries to check.
        order: Declared domains from `_domain_order`.

    Raises:
        KnowledgeSeedError: If an entry names a domain the header does not declare, which would put
            the entry in no ordered group and let a typo hide.
    """
    for entry in entries:
        if entry.domain not in order:
            raise KnowledgeSeedError(
                f"entry {entry.id} names domain {entry.domain!r}, which the seed header does not "
                "declare; declare the domain with its scope or correct the entry."
            )


def _require_unique_identities(entries: tuple[SeedEntry, ...]) -> Mapping[str, str]:
    """Require one canonical identifier and one label per entry.

    Args:
        entries: Entries to check.

    Returns:
        Read-only map from normalised label to the canonical identifier that owns it.

    Raises:
        KnowledgeSeedError: If two entries share a canonical identifier, or two entries share a
            label, which would make a lookup depend on entry order and create two nodes a learner
            cannot tell apart.
    """
    identifiers: set[str] = set()
    label_owners: dict[str, str] = {}
    for entry in entries:
        if entry.id in identifiers:
            raise KnowledgeSeedError(
                f"canonical identifier {entry.id} appears twice; a canonical identifier names "
                "exactly one entry (ADR-004 D-04)."
            )
        identifiers.add(entry.id)
        label = normalise_surface(entry.label)
        if label in label_owners:
            raise KnowledgeSeedError(
                f"entries {label_owners[label]} and {entry.id} both declare the label "
                f"{entry.label!r}; a second node with the same label is a duplicate, and a genuine "
                "synonym belongs in its aliases."
            )
        label_owners[label] = entry.id
    return MappingProxyType(label_owners)


def _surface_claims(
    entries: tuple[SeedEntry, ...], label_owners: Mapping[str, str]
) -> tuple[_SurfaceClaim, ...]:
    """Build every surface-form claim and reject the ones that conflict.

    Args:
        entries: Entries whose labels and aliases claim surface forms.
        label_owners: Label ownership from `_require_unique_identities`, used to detect an alias
            that takes a form another entry's label already owns.

    Returns:
        Every claim, in entry order and then alias order.

    Raises:
        KnowledgeSeedError: If an alias normalises to another entry's label, or if two entries claim
            the same form with the same context *and* sense. The first is a conflict because the
            label is that entry's published name; the second states nothing the reader could use to
            tell the claims apart. The same form claimed with different contexts is ambiguity, not a
            conflict, and is reported by `_ambiguous_surfaces` instead.
    """
    claims: list[_SurfaceClaim] = []
    claimed_identities: dict[tuple[str, str, Sense], str] = {}
    for entry in entries:
        claims.append(
            _SurfaceClaim(
                surface=normalise_surface(entry.label),
                owner=SurfaceOwner(canonical_id=entry.id, context=None, sense=None),
            )
        )
        for alias in entry.alias_contexts:
            surface = normalise_surface(alias.text)
            label_owner = label_owners.get(surface)
            if label_owner is not None and label_owner != entry.id:
                raise KnowledgeSeedError(
                    f"entry {entry.id} claims alias {alias.text!r}, which is the label of "
                    f"{label_owner}; an alias cannot take a form another node is named by."
                )
            identity = (surface, normalise_surface(alias.context), alias.sense)
            if identity in claimed_identities:
                raise KnowledgeSeedError(
                    f"entries {claimed_identities[identity]} and {entry.id} both claim "
                    f"{alias.text!r} in the same context with the same sense; record what tells "
                    "the two claims apart, or keep one claim."
                )
            claimed_identities[identity] = entry.id
            claims.append(
                _SurfaceClaim(
                    surface=surface,
                    owner=SurfaceOwner(
                        canonical_id=entry.id, context=alias.context, sense=alias.sense
                    ),
                )
            )
    return tuple(claims)


def _surface_index(claims: tuple[_SurfaceClaim, ...]) -> Mapping[str, tuple[str, ...]]:
    """Group claims into a read-only surface-form index.

    Args:
        claims: Every claim built by `_surface_claims`.

    Returns:
        Read-only map from normalised surface form to the canonical identifiers that claim it,
        sorted by identifier so the map's order never depends on file order.
    """
    owners: dict[str, set[str]] = {}
    for claim in claims:
        owners.setdefault(claim.surface, set()).add(claim.owner.canonical_id)
    return MappingProxyType(
        {surface: tuple(sorted(identifiers)) for surface, identifiers in sorted(owners.items())}
    )


def _ambiguous_surfaces(
    claims: tuple[_SurfaceClaim, ...], index: Mapping[str, tuple[str, ...]]
) -> tuple[AmbiguousSurface, ...]:
    """Collect the surface forms more than one entry claims, with every claim's context.

    Args:
        claims: Every claim built by `_surface_claims`.
        index: Surface-form index from `_surface_index`, which decides which forms are shared.

    Returns:
        One `AmbiguousSurface` per shared form, sorted by surface, each with its claims sorted by
        canonical identifier. An unambiguous surface is not reported: it has exactly one owner, and
        a resolver reads that owner from the index.
    """
    shared = {surface for surface, identifiers in index.items() if len(identifiers) > 1}
    grouped: dict[str, list[SurfaceOwner]] = {surface: [] for surface in sorted(shared)}
    for claim in claims:
        if claim.surface in grouped:
            grouped[claim.surface].append(claim.owner)
    return tuple(
        AmbiguousSurface(
            surface=surface,
            owners=tuple(sorted(owners, key=lambda owner: owner.canonical_id)),
        )
        for surface, owners in grouped.items()
    )


def _build_catalog(document: SeedDocument) -> SeedCatalog:
    """Turn a parsed document into the ordered, read-only catalog.

    Args:
        document: Parsed seed document whose fields already satisfy the schema.

    Returns:
        The catalog, ordered by declared domain and then canonical identifier, with its derived
        surface-form index, ambiguity report and identifier lookup.

    Raises:
        KnowledgeSeedError: For any cross-entry review rule the schema cannot express: an undeclared
            or duplicated domain, a duplicate identifier or label, or a conflicting alias claim.
    """
    order = _domain_order(document.domains)
    _require_declared_domains(document.entries, order)
    label_owners = _require_unique_identities(document.entries)
    claims = _surface_claims(document.entries, label_owners)
    index = _surface_index(claims)
    ordered = tuple(sorted(document.entries, key=lambda entry: (order[entry.domain], entry.id)))
    return SeedCatalog(
        document=document.document,
        version=document.version,
        comment=document.comment,
        change_note=document.change_note,
        review_status=document.review_status,
        domains=document.domains,
        entries=ordered,
        alias_index=index,
        ambiguous_surfaces=_ambiguous_surfaces(claims, index),
        by_id=MappingProxyType({entry.id: entry for entry in ordered}),
    )


def load_seed(raw: bytes) -> SeedCatalog:
    """Load one seed document from the bytes it was committed as.

    Parsing takes the bytes rather than a path so the caller, not the loader, decides what is read:
    the committed document, a copy under review, or a deliberately mutated probe. Nothing is
    written, nothing is cached, and no global state changes, so loading the same bytes twice — in
    one process or two — produces equal catalogs.

    Args:
        raw: The document's bytes, as stored. LF and CRLF both parse, and neither changes the
            resulting catalog because the catalog is derived from parsed values.

    Returns:
        The ordered, read-only catalog.

    Raises:
        KnowledgeSeedError: If the bytes are not UTF-8 JSON, do not meet the document schema, carry
            a document marker or version this loader does not support, or break a cross-entry
            review rule such as a duplicate identifier or a conflicting alias claim.
    """
    try:
        parsed: object = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise KnowledgeSeedError(f"the committed seed is not valid JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise KnowledgeSeedError(f"the committed seed is not UTF-8 text: {exc}") from exc
    try:
        document = SeedDocument.model_validate(parsed)
    except ValidationError as exc:
        raise KnowledgeSeedError(f"the committed seed does not meet its schema: {exc}") from exc
    if document.version != SEED_VERSION:
        raise KnowledgeSeedError(
            f"the seed declares version {document.version}, but {SEED_FILENAME} loader supports "
            f"version {SEED_VERSION}; a new seed version gets its own file and loader version."
        )
    return _build_catalog(document)


def load_committed_seed() -> SeedCatalog:
    """Load the seed document committed beside this package.

    Reads exactly one file, `knowledge_seed.v1.json`, for reading only, and writes nothing back to
    it. The catalog is not cached at module level, so a reviewer can compare two loads and see the
    committed data rather than a value kept alive from an earlier call.

    Returns:
        The ordered, read-only catalog of the committed seed.

    Raises:
        KnowledgeSeedError: If the committed document is missing, unreadable or invalid, in which
            case the repository is broken and must be fixed rather than papered over.
    """
    resource = files("roleward.engine").joinpath(SEED_FILENAME)
    try:
        raw = resource.read_bytes()
    except OSError as exc:
        raise KnowledgeSeedError(
            f"the committed seed {SEED_FILENAME} could not be read: {exc}"
        ) from exc
    return load_seed(raw)
