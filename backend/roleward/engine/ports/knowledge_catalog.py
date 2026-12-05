"""The shared-knowledge catalog seam: the alias key rule, the read model and the seeding contract.

IDD §3.5 step 2 resolves a mention "by canonical ID, alias and normalised string" before step 3
decides between an existing entity, a new one and a deferred ambiguity. This module is the seam
between that decision and the reviewed vocabulary: `KnowledgeCatalog` is what a resolver reads,
`KnowledgeCatalogSeeder` is what the reviewed seed writes through, and `normalise_alias_key` is the
one rule that decides whether two surface forms are the same lookup key. `I1.13` implements the
resolver against it and the SQLite adapter behind it; the seed document, its loader and the 0004
tables already exist and are not redefined here.

The authoritative alias-key rule
--------------------------------
Three places in the repository describe how a surface form is normalised, and before this module
they disagreed: the seed loader applies NFKC → case folding → whitespace collapse,
`contracts/ids.py` applies `.lower()`, and ADR-004, the 0004 migration comment and the table comment
say "NFKC, ASCII lowercase". `normalise_alias_key` settles it for catalog keys and states the
stricter, Unicode-correct rule:

1. `unicodedata.normalize("NFKC", text)` — compatibility forms become their composed equivalents, so
   a full-width `ＤＩ` and a `ﬁ` ligature are compared as the characters a reader sees.
2. `str.casefold()` — not `.lower()`. Case folding maps `ß` to `ss` and `İ` to `i` plus a combining
   dot, so a lookup key does not depend on the writing system the mention came from.
3. Every whitespace run collapses to one space and the ends are stripped, so a line-wrapped label
   and a double-spaced one are one key.

Punctuation is deliberately *not* folded. `ASP.NET Core dependency injection` and
`ASP.NET Core dependency injection.` differ, and collapsing punctuation would let a matcher slide
across a token boundary the resolver must respect (IDD §3.5 step 3, T06).

The rule is implemented once here, and the two callers share it: the SQLite adapter writes exactly
this key beside the reviewed display text, and the resolver asks for candidate keys built the same
way. `roleward.engine.runtime.knowledge_seed.normalise_surface` still holds its own copy of the same
rule (that module is frozen for this card); `tests/invariants/test_i1_resolver.py` pins the two
implementations to the same output so they cannot drift apart silently.

What the read model carries
----------------------------
One `CatalogClaim` is one reviewed surface form claimed by one canonical entry, with the context and
sense the seed recorded, the entry's kind, label, domain and status, and the catalog version the row
belongs to. A claim therefore explains itself: a shortlist built from claims can say *who* claims a
shared surface, *in what context*, *in which sense* and *at which review state*, without a second
lookup and without parsing prose.

A claim is not an entity. Several claims may name one canonical entry (its label and its aliases),
and several entries may claim one key — `DI` is claimed by both `skill:dependency-injection` and
`skill:aspnet-core-dependency-injection` in the reviewed seed. `claims_for_keys` returns every claim
on the requested keys and never reduces them to one owner, because deciding between them is not a
lookup's job (IDD §3.5 step 3 defers ambiguity; T06 requires the deferral to be explainable).

The seeding contract
--------------------
`KnowledgeCatalogSeeder` writes one reviewed catalog version:

* **Transactional.** All entries and all claims of one version are written inside the caller's one
  `BEGIN IMMEDIATE` transaction, so a failure leaves no partial vocabulary behind.
* **Repeatable.** Recording a version whose rows are already stored with the same content writes
  nothing and reports `CatalogWrite.UNCHANGED`; the same seed can be loaded on every start-up.
* **Append-only across versions.** `catalog_version` is part of the table key, so a changed seed
  arrives as a new version and the earlier reviewed set stays auditable. Rewriting an existing
  version is refused rather than applied in place.
* **No annotations.** Seeding reads the committed seed document and nothing else: no evaluation
  label, held-out annotation or reviewer tree is consulted (plan §5 D-08, ADR-004).

What this module does not do: it stores nothing, resolves nothing and imports no adapter. It is a
Protocol plus plain frozen records, so the engine can depend on it while the SQLite implementation
stays replaceable (ADR-001).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final, Protocol, runtime_checkable

from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.runtime.knowledge_seed import SeedCatalog, Sense

#: Ceiling for the number of keys one lookup may ask for.
#:
#: A lookup is bounded on purpose: the resolver asks about contiguous token windows of one mention,
#: and the SQLite adapter turns those into one `IN` list. With the resolver's documented surface
#: bound (12 tokens) and window bound (6 tokens) the widest possible request is 57 keys, so this
#: ceiling is a guard against an unbounded caller rather than a working limit.
MAX_LOOKUP_KEYS: Final[int] = 64


def normalise_alias_key(text: str) -> str:
    """Normalise one surface form into the key every catalog comparison uses.

    The rule and why each step is there are stated in the module docstring; this function is the
    single implementation the adapter and the resolver share.

    Args:
        text: Surface form exactly as a reviewer wrote it or as a mention reads.

    Returns:
        The comparison key: NFKC-normalised, case-folded, whitespace-collapsed and stripped. An
        empty or whitespace-only input yields an empty string, which no seeded key can equal because
        a reviewed alias is non-empty after trimming.
    """
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


class AliasClaimKind(StrEnum):
    """Whether a matched surface is an entry's published label or one of its reviewed aliases.

    A shortlist distinguishes the two so a reviewer can see that a mention matched a node's own name
    rather than a synonym. It is not a contract's vocabulary: the seed stores the distinction only
    beside the claim, and `SharedEntity.aliases` stays a flat tuple (IDD §3.2).

    Attributes:
        LABEL: The entry's `label`, which is its published name (IDD §3.2).
        ALIAS: One `alias_contexts` entry of the seed: a reviewed synonym with its own context.
    """

    LABEL = "label"
    ALIAS = "alias"


class CatalogWrite(StrEnum):
    """What one seeding call did to the stored catalog.

    Attributes:
        WRITTEN: The version was absent and its entries and claims are now stored.
        UNCHANGED: The version was already stored with exactly this content; nothing was written.
    """

    WRITTEN = "written"
    UNCHANGED = "unchanged"


@dataclass(frozen=True, slots=True)
class CatalogClaim:
    """One reviewed surface form claimed by one canonical entry in one catalog version.

    Attributes:
        key: Normalised lookup key, as `normalise_alias_key` produces it. This is the stored key,
            never the display text.
        text: Surface form as the reviewer wrote it, for display beside the key.
        canonical_id: D-04 identifier of the entry that claims the form (ADR-004 D-04).
        kind: Canonical kind the entry declares (`skill`, `concept`; a later seed may add
            `technology`). Copied verbatim, so resolution cannot promote a concept to a skill.
        label: The claiming entry's published label (IDD §3.2).
        domain: Domain slug the entry was reviewed in, for example `backend-engineering`.
        status: Review lifecycle of the entry this claim belongs to. Copied verbatim: resolving a
            claim never upgrades a pending entity to an accepted one.
        claim: Whether this row is the entry's label or one of its reviewed aliases.
        context: Context the alias was recorded for, or `None` for a label claim.
        sense: Sense the alias names in that context, or `None` for a label claim.
        catalog_version: Reviewed catalog version the claim belongs to.
    """

    key: str
    text: str
    canonical_id: str
    kind: str
    label: str
    domain: str
    status: KnowledgeStatus
    claim: AliasClaimKind
    context: str | None
    sense: Sense | None
    catalog_version: int

    def __post_init__(self) -> None:
        """Prove the claim's own shape, so a shortlist cannot mix claims from two versions.

        Raises:
            ValueError: If the key or display text is empty, if the version is not positive, if a
                label claim carries a context or sense (a label has neither), or if an alias claim
                carries neither. Each case is a storage defect the adapter should have caught, not
                a learner outcome.
        """
        if not self.key or not self.text:
            raise ValueError("a catalog claim needs a normalised key and its display text")
        if self.catalog_version < 1:
            raise ValueError("a catalog claim belongs to a positive catalog version")
        if self.claim is AliasClaimKind.LABEL:
            if self.context is not None or self.sense is not None:
                raise ValueError("a label claim carries no alias context and no sense")
        elif self.context is None or self.sense is None:
            raise ValueError("an alias claim carries the context and sense it was reviewed with")


@dataclass(frozen=True, slots=True)
class CatalogClaims:
    """Every claim on the keys one lookup asked about, read from one catalog version.

    The version travels with the claims so a resolver can pin a result to the vocabulary it read:
    a seed written between two lookups cannot make one shortlist mix two reviewed sets.

    Attributes:
        catalog_version: Highest catalog version present, or `None` when nothing is seeded yet.
        claims: The matching claims, ordered deterministically by key and canonical identifier.
    """

    catalog_version: int | None
    claims: tuple[CatalogClaim, ...]

    def __post_init__(self) -> None:
        """Refuse a claim list that cannot have come from the version it reports.

        Raises:
            ValueError: If claims are reported with no stored version, or a claim belongs to another
                version than the one this read reports.
        """
        if self.claims and self.catalog_version is None:
            raise ValueError("claims cannot be read with no catalog version")
        if any(claim.catalog_version != self.catalog_version for claim in self.claims):
            raise ValueError("every claim of one read belongs to the catalog version it reports")


@dataclass(frozen=True, slots=True)
class CatalogSeedReceipt:
    """What one seeding call wrote, so a caller can log and re-run it idempotently.

    Attributes:
        catalog_version: Reviewed catalog version the receipt describes.
        outcome: Whether this call wrote the version or found it already stored unchanged.
        entry_count: Canonical entries the version holds.
        alias_count: Surface-form claims the version holds, label claims included.
    """

    catalog_version: int
    outcome: CatalogWrite
    entry_count: int
    alias_count: int

    def __post_init__(self) -> None:
        """Refuse a receipt for a version the table's check constraint would reject.

        Raises:
            ValueError: If the version is not positive, or a count is not positive.
        """
        if self.catalog_version < 1:
            raise ValueError("a catalog version is positive")
        if self.entry_count < 1 or self.alias_count < 1:
            raise ValueError("a reviewed catalog holds at least one entry and one claim")


@runtime_checkable
class KnowledgeCatalog(Protocol):
    """The read seam a resolver uses; the resolver never sees SQL or the seed document.

    Implementations must be deterministic and side-effect free on this surface: a read writes
    nothing, and the same request against the same stored version returns the same claims in the
    same order.
    """

    def current_version(self) -> int | None:
        """Return the highest catalog version present, or `None` when the catalog is empty.

        Returns:
            The reviewed catalog version a resolution would read, or `None` before the first seed.
        """
        ...

    def claims_for_keys(self, keys: Sequence[str]) -> CatalogClaims:
        """Return every claim on the given normalised keys of the current catalog version.

        Args:
            keys: Normalised lookup keys, as `normalise_alias_key` produces them; at most
                `MAX_LOOKUP_KEYS` of them and never a display form.

        Returns:
            The claims on those keys, ordered by key and canonical identifier, with the version they
            were read from. An unknown key simply contributes no claim.

        Raises:
            ValueError: If more than `MAX_LOOKUP_KEYS` keys are requested.
        """
        ...


@runtime_checkable
class KnowledgeCatalogSeeder(Protocol):
    """The write seam the reviewed seed is loaded through; the only writer of the shared catalog.

    The reviewed seed is shared knowledge, so this seam takes a `SeedCatalog` (the validated output
    of `roleward.engine.runtime.knowledge_seed`) rather than arbitrary rows: an implementation can
    only write what a reviewed document produced.
    """

    def record_catalog(self, catalog: SeedCatalog) -> CatalogSeedReceipt:
        """Write one reviewed catalog version transactionally, or prove it is already stored.

        Args:
            catalog: Loaded seed catalog to persist; its `version` becomes the catalog version.

        Returns:
            The receipt of the write or of the no-op.

        Raises:
            RolewardError: `INVALID_DOCUMENT` when the version is already stored with different
                content, and when the rows cannot be written at all. Nothing is written in either
                case.
        """
        ...

    def seed_committed_catalog(self) -> CatalogSeedReceipt:
        """Load the committed seed document and record it.

        Returns:
            The receipt of the write or of the no-op, so a start-up path can log whether the
            vocabulary changed.

        Raises:
            KnowledgeSeedError: If the committed document is missing, unreadable or invalid.
            RolewardError: `INVALID_DOCUMENT` when the stored version disagrees with the document.
        """
        ...
