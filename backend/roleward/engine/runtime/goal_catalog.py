"""The composed goal catalog: one entry point over the seed, the graph and the goal templates.

Three documents are reviewed, committed and immutable at runtime — `knowledge_seed.v1.json`,
`knowledge_graph.v1.json` and `goal_templates.v1.json` — and until this module existed nothing
answered the question a start-up path and `/healthz` both need to ask: *which seed, graph and
template version is this build serving, and are they accepted?* IDD §3.3 and plan §7.4 make the
three documents one catalogue, so this module composes them into one read-only `GoalCatalog` and
seeds the reviewed vocabulary through the adapter that already owns it.

What this module composes, and what it does not
-----------------------------------------------
* **Three committed documents, read once, read-only.** `load_goal_catalog` reads the seed, then the
  graph and the templates with that seed's own identifiers, so a document naming knowledge the
  committed catalogue does not hold is refused by the loader that owns that rule rather than by a
  second copy of it here. A document that declares another seed version than the seed that was
  loaded stops the composition with one typed `GoalCatalogError`, because a catalog that mixed two
  seed versions would serve one document's identifiers to another document's rules.
* **The vocabulary is seeded by the catalog adapter, never here.** `seed_goal_catalog` delegates to
  the seeder the caller injected — in the application `SqliteKnowledgeCatalog`, which owns the
  merge, the fingerprint and the `WRITTEN`/`UNCHANGED` receipt. The parameter is typed as the
  engine's own `KnowledgeCatalogSeeder` port, because an engine module may not import an adapter
  (`tests/architecture/test_boundaries.py`); the SQLite adapter satisfies it structurally.
* **The graph and the templates are never seeded.** They are reviewed data rather than per-owner
  rows: plan §7.4 keeps them read-only at runtime, so this module writes no graph or template row
  and a second seed of the same database returns `UNCHANGED` from the adapter.

Determinism and what this module never does
-------------------------------------------
Nothing is cached at import time, nothing reads the clock, nothing opens a file for writing and
nothing touches the network: every value is derived from the three documents' parsed bytes, so two
loads in one process or two produce equal versions and an equal `digest()`.

Out of scope: this module derives no gap, orders no path, selects a template for a goal and records
nothing about a learner. Wiring the start-up call, the readiness route and the acceptance surface is
W5.09a work above this composition.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from roleward.engine.contracts.knowledge import KnowledgeStatus
from roleward.engine.ports.knowledge_catalog import CatalogSeedReceipt, KnowledgeCatalogSeeder
from roleward.engine.runtime.goal_templates import (
    GOAL_TEMPLATES_VERSION,
    GoalTemplate,
    GoalTemplateDocument,
    TemplateTarget,
    load_committed_goal_templates,
)
from roleward.engine.runtime.knowledge_graph import (
    GRAPH_VERSION,
    KnowledgeGraph,
    load_committed_graph,
)
from roleward.engine.runtime.knowledge_seed import SeedCatalog, load_committed_seed, load_seed

#: Version string of the composed catalogue, derived from the two document versions it joins.
#:
#: A reader of one `/healthz` document sees `graph-v1+templates-v1`: the graph document version and
#: the template document version this build serves, which is what a support report has to name. The
#: seed carries its own version in `GoalCatalogVersions`.
GOAL_CATALOG_VERSION: Final[str] = f"graph-v{GRAPH_VERSION}+templates-v{GOAL_TEMPLATES_VERSION}"


class GoalCatalogError(ValueError):
    """Raised when the seed, the graph and the templates cannot be served as one catalogue.

    The composition adds one rule of its own — the three documents must agree on the seed version
    they were authored against — and reports it here rather than letting a later derivation read one
    document's identifiers against another document's rules. The message names the document and the
    two versions that disagreed; it carries only committed document text, never learner content.
    """


@dataclass(frozen=True, slots=True)
class GoalCatalogVersions:
    """Which version and digest of each committed document one catalog is serving.

    Attributes:
        graph_version: Declared version string of the graph document, for example `graph-v1`. The
            loader's document version, not the file name, so a future version reads as `graph-v2`
            without this class changing.
        template_version: Declared document version of the goal template document.
        seed_version: Declared version of the canonical seed the other two were authored against.
        graph_digest: `KnowledgeGraph.digest()` of the loaded graph.
        template_digest: `GoalTemplateDocument.digest()` of the loaded templates.
    """

    graph_version: str
    template_version: int
    seed_version: int
    graph_digest: str
    template_digest: str


@dataclass(frozen=True, slots=True)
class GoalCatalogSeedReceipt:
    """What one catalog seed did, composed with the versions it was asked to serve.

    Attributes:
        versions: Versions and digests of the three documents the seeding call composed.
        review_status: Composed review status of the graph and the templates.
        edge_count: Reviewed structural edges the graph holds.
        template_count: Reviewed goal templates the document holds.
        vocabulary: The catalog adapter's own receipt, so a caller logs one object and keeps the
            adapter's `WRITTEN`/`UNCHANGED` outcome, entry count and alias count intact.
    """

    versions: GoalCatalogVersions
    review_status: KnowledgeStatus
    edge_count: int
    template_count: int
    vocabulary: CatalogSeedReceipt


@dataclass(frozen=True, slots=True)
class GoalCatalog:
    """The three committed documents of one build, composed and read-only.

    The catalog is derived data: `load_goal_catalog` builds every field from the documents' parsed
    bytes, and nothing here is written back to them. It holds the loaded seed, graph and template
    document rather than copies of their values, so a caller reads the authoritative view of each
    document through the accessors below instead of comparing three objects by hand.

    Attributes:
        seed: Loaded canonical seed the other two documents are authored against.
        graph: Loaded reviewed prerequisite and specialisation graph.
        templates: Loaded reviewed goal template document.
    """

    seed: SeedCatalog
    graph: KnowledgeGraph
    templates: GoalTemplateDocument

    def versions(self) -> GoalCatalogVersions:
        """Report the version and digest of each composed document.

        Returns:
            The three versions and the two document digests, so a log line or a `/healthz` document
            can name exactly what this build serves.
        """
        return GoalCatalogVersions(
            graph_version=self.graph_version(),
            template_version=self.template_version(),
            seed_version=self.seed.version,
            graph_digest=self.graph.digest(),
            template_digest=self.templates.digest(),
        )

    def review_status(self) -> KnowledgeStatus:
        """Report the review status the composed catalogue is published under.

        The catalogue is only as accepted as its two authored documents: a template set awaiting
        review must not be presented as authoritative even when the graph is accepted.

        Returns:
            `ACCEPTED` only when both documents are accepted; `REJECTED` when either document is
            rejected, which the loaders refuse today and this arm keeps honest if that changes; and
            `PENDING_REVIEW` otherwise.
        """
        statuses = (self.graph.review_status, self.templates.review_status)
        # The accepted case is the only one that may be presented as authoritative, so it is stated
        # positively rather than derived by elimination.
        if all(status is KnowledgeStatus.ACCEPTED for status in statuses):
            return KnowledgeStatus.ACCEPTED
        if any(status is KnowledgeStatus.REJECTED for status in statuses):
            return KnowledgeStatus.REJECTED
        return KnowledgeStatus.PENDING_REVIEW

    def graph_version(self) -> str:
        """Return the declared version string of the graph document.

        Returns:
            For example `graph-v1`, derived from the graph document's own version number.
        """
        return f"graph-v{self.graph.version}"

    def template_version(self) -> int:
        """Return the declared document version of the goal templates.

        Returns:
            The template document's own version number.
        """
        return self.templates.version

    def catalog_version(self) -> str:
        """Return the composed version string of this catalogue.

        Returns:
            The graph and template document versions joined, for example `graph-v1+templates-v1`.
            It is derived from the loaded documents, so it can only equal `GOAL_CATALOG_VERSION`
            while both documents are the versions this build supports.
        """
        return f"graph-v{self.graph.version}+templates-v{self.templates.version}"

    def template(self, slug: str) -> GoalTemplate:
        """Find one reviewed goal template by its slug.

        Args:
            slug: Lowercase kebab-case template slug, as the document declares it.

        Returns:
            The template carrying that slug.

        Raises:
            KeyError: If no loaded template carries the slug, so a caller never receives an empty
                template it would then derive a goal gap from.
        """
        found = next(
            (template for template in self.templates.templates if template.slug == slug), None
        )
        # A missing slug is refused rather than answered with an empty template: a goal gap derived
        # from no targets would report a goal as already met.
        if found is None:
            raise KeyError(
                f"no reviewed goal template carries the slug {slug!r}; the document holds "
                f"{', '.join(template.slug for template in self.templates.templates)}."
            )
        return found

    def targets_for(self, slug: str) -> tuple[TemplateTarget, ...]:
        """List the targets one goal template requires, in `skill_id` order.

        Args:
            slug: Lowercase kebab-case template slug.

        Returns:
            Every target of that template, sorted by canonical skill identifier.

        Raises:
            KeyError: If no loaded template carries the slug; the refusal is the one `template`
                raises, so both accessors answer a missing slug the same way.
        """
        return self.template(slug).targets

    def prerequisites_of(self, skill_id: str) -> tuple[str, ...]:
        """List what a learner studies before one node, in the graph's own orientation.

        Args:
            skill_id: Canonical seed identifier of the dependent node.

        Returns:
            The reviewed prerequisites of that node, sorted; empty when it has none or when the
            identifier is not in the catalogue, exactly as the graph loader answers.
        """
        return self.graph.prerequisites_of(skill_id)

    def digest(self) -> str:
        """Return the deterministic SHA-256 over the three documents' own digests.

        Returns:
            Sixty-four lowercase hexadecimal characters over the canonical JSON of the seed content
            digest and the graph and template document digests. No path, clock or platform value
            reaches the hash, so two processes that load the same documents compute the same value.
        """
        payload = {
            "graph": self.graph.digest(),
            "seed": _seed_digest(self.seed),
            "templates": self.templates.digest(),
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _seed_digest(seed: SeedCatalog) -> str:
    """Return the deterministic SHA-256 of a loaded seed's reviewed content.

    The seed loader exposes no digest of its own, and the composed digest must not depend on the
    file's comment or change note, which are review prose rather than vocabulary. The digest is
    therefore taken over the values the catalogue actually serves: every entry with its label,
    definition, domain, applicability, alias claims and citation.

    Args:
        seed: Loaded canonical seed.

    Returns:
        Sixty-four lowercase hexadecimal characters over the canonical JSON of the entries. Entries
        are already ordered by domain then identifier, so file order cannot change the value.
    """
    entries: list[dict[str, object]] = []
    for entry in seed.entries:
        # One entry's served content, with the alias claims sorted by surface form and the closed
        # vocabularies written as their wire values, so re-encoding is stable across processes.
        entries.append(
            {
                "id": entry.id,
                "label": entry.label,
                "definition": entry.definition,
                "domain": entry.domain,
                "applicability": {
                    "context": entry.applicability.context,
                    "technology": entry.applicability.technology,
                    "version_range": entry.applicability.version_range,
                },
                "aliases": [
                    {
                        "text": alias.text,
                        "context": alias.context,
                        "sense": alias.sense.value,
                    }
                    for alias in entry.alias_contexts
                ],
                "provenance": {
                    "publisher": entry.provenance.publisher,
                    "reference": entry.provenance.reference,
                    "version": entry.provenance.version,
                    "licence": entry.provenance.licence,
                    "permission_basis": entry.provenance.permission_basis.value,
                    "retrieved_on": (
                        None
                        if entry.provenance.retrieved_on is None
                        else entry.provenance.retrieved_on.isoformat()
                    ),
                },
            }
        )
    payload: Mapping[str, object] = {
        "document": seed.document,
        "version": seed.version,
        "review_status": seed.review_status.value,
        "entries": entries,
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_same_seed_version(document: str, declared: int, seed_version: int) -> None:
    """Refuse a document authored against another seed version than the loaded seed.

    Args:
        document: Name of the document that declared the version, used in the message.
        declared: Seed version the document states.
        seed_version: Version of the seed the catalogue loaded.

    Raises:
        GoalCatalogError: If the two differ, naming the document and both versions. A catalogue
            that mixed two seeds would serve one document's identifiers to another document's
            rules, so it is refused rather than composed with a warning.
    """
    if declared == seed_version:
        return
    raise GoalCatalogError(
        f"the {document} document is authored against seed version {declared}, but the seed that "
        f"was loaded is version {seed_version}; compose a seed, a graph and a template document "
        "that name the same seed version."
    )


def load_goal_catalog(*, seed_payload: bytes | None = None) -> GoalCatalog:
    """Load and compose the three committed documents into one read-only catalogue.

    The seed is read first, and the graph and the templates are then loaded with that seed's own
    identifiers, so a document naming knowledge the catalogue does not hold is refused by the
    loader that owns the rule. Nothing is written, nothing is cached and no global state changes, so
    loading twice — in one process or two — produces equal versions and an equal digest.

    Args:
        seed_payload: Seed document bytes to compose instead of the committed seed, for a review
            copy or a deliberately mutated probe. `None` reads the committed seed document. The
            graph and the templates are always read from the committed documents, because they are
            the reviewed record of what this build serves.

    Returns:
        The composed catalogue, with every document loaded through its own loader.

    Raises:
        KnowledgeSeedError: If the seed is missing, unreadable or invalid.
        KnowledgeGraphError: If the committed graph is missing, unreadable or invalid.
        GoalTemplatesError: If the committed templates are missing, unreadable or invalid.
        GoalCatalogError: If the graph or the templates declare a seed version other than the
            loaded seed's version.
    """
    seed = load_committed_seed() if seed_payload is None else load_seed(seed_payload)
    # The graph and the templates resolve their endpoints against the seed just loaded, so the two
    # documents and the catalogue can never disagree about which identifiers exist.
    node_ids = frozenset(seed.by_id)
    graph = load_committed_graph(node_ids=node_ids)
    templates = load_committed_goal_templates(node_ids=node_ids)
    _require_same_seed_version("graph", graph.seed_version, seed.version)
    _require_same_seed_version("goal templates", templates.seed_version, seed.version)
    return GoalCatalog(seed=seed, graph=graph, templates=templates)


def seed_goal_catalog(
    catalog: GoalCatalog, *, catalog_store: KnowledgeCatalogSeeder
) -> GoalCatalogSeedReceipt:
    """Seed the reviewed vocabulary of one composed catalogue, and only that.

    The graph and the templates are reviewed data rather than per-owner rows, so plan §7.4 keeps
    them read-only at runtime: this call writes the canonical vocabulary through the injected
    adapter exactly once and writes no graph or template row. Because the adapter compares content
    before writing, a second call over the same database reports `UNCHANGED` and adds nothing.

    Args:
        catalog: Composed catalogue to seed; its seed is the vocabulary that is written.
        catalog_store: Seeder the application injected, normally `SqliteKnowledgeCatalog`. The
            callable surface is the engine's own port, so no adapter is imported here.

    Returns:
        The composed receipt: the versions and review status that were served, the graph and
        template counts, and the adapter's own written-or-unchanged receipt.

    Raises:
        CatalogSeedConflict: If the stored version holds different content from the committed seed.
            The adapter owns the rule and nothing is written.
        CatalogWriteFailure: If the schema refuses a catalog row.
        sqlalchemy.exc.OperationalError: If the database carries no catalog schema, raised by the
            adapter and not translated here. A caller such as the start-up path treats it as the
            documented skip, which is what lets `/healthz` still answer.
    """
    vocabulary = catalog_store.seed_committed_catalog()
    return GoalCatalogSeedReceipt(
        versions=catalog.versions(),
        review_status=catalog.review_status(),
        edge_count=len(catalog.graph.edges),
        template_count=len(catalog.templates.templates),
        vocabulary=vocabulary,
    )
