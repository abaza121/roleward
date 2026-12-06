"""The reviewed structural graph over the seed: one versioned document and one read-only loader.

`knowledge_seed.v1.json` names 45 canonical learning units and states no relation between them, so
until this module existed the I5 goal gap and learning path had nothing authoritative to walk: a
goal outside the catalogue answered `not_covered` (IDD §3.3 M5 note, ADR-014). The committed
`knowledge_graph.v1.json` is the reviewed answer for the two structural subgraphs —
`HAS_PREREQUISITE` and `IS_SPECIALISATION_OF` — and this module validates it into the read-only view
the path derivations read.

Rules this module implements
----------------------------
* **Direction is the IDD's, and the loader never re-derives it.** `A HAS_PREREQUISITE B` means B is
  studied before A (IDD §3.3 "Prerequisite orientation"), so `from_id` is the dependent node and
  `to_id` its prerequisite; a specialisation edge runs from the narrower type to the broader one.
  `prerequisites_of` reads `from_id` as the argument and `dependants_of` reads `to_id`, so a caller
  cannot accidentally schedule the edge backwards and cannot find a second copy of the rule here.
* **Graph invariants live in the contract, not in this loader.** Every edge is projected onto the
  contract `Relation` and the whole document is checked by `validate_relation_graph`
  (`roleward.engine.contracts.knowledge`) exactly once per load: duplicate canonical edges, dangling
  endpoints, endpoint kinds that contradict IDD §3.3 and a cycle in either strict subgraph are that
  function's rules. This module adds only what the document itself needs — an exact header, an exact
  edge shape, a usable basis and a citable provenance — and reports every refusal as one typed
  `KnowledgeGraphError`.
* **Provenance is honest about which edges a source states.** An `explicit` edge copies the
  publisher, reference, edition and licence the seed already carries for the endpoint the source
  states it about, so no citation is invented and no retrieval is claimed. An `inferred` edge says
  `basis: "inferred"` and records `permission_basis: "pedagogical_inference"`: the citation names
  the seed entry the reasoning starts from, and the permission basis says plainly that no source
  states the relation (IDD §3.4 "explicitly label inference"; Engine Spec §4.2).

Determinism and what this module never does
-------------------------------------------
`load_graph` parses the bytes it is given, sorts the edges by `(type, from_id, to_id)` and writes
nothing: no file, no cache, no clock, no network and no mutation of committed data. The same bytes
produce an equal `KnowledgeGraph` and the same `digest()` in one process or two, and a checkout with
LF or CRLF resolves to the same values because everything is derived from parsed data. The document
is committed, reviewed and immutable at runtime, so a malformed one is a defect in this repository:
it stops the load with a message naming the edge, never a partial graph.

Out of scope: this module does not schedule, does not rank, does not read a learner record and does
not extend the graph at runtime. The goal gap and learning path that consume these edges are I5
work above this loader; transactional graph change sets remain `runtime.graph_changes`, and the
association, transfer and evidence relations stay out of this document until a card reviews them.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from importlib.resources import files
from types import MappingProxyType
from typing import Final, cast

from roleward.engine.contracts.enums import RelationType
from roleward.engine.contracts.knowledge import (
    ContractValidationError,
    KnowledgeStatus,
    Relation,
    RelationBasis,
    validate_relation_graph,
)
from roleward.engine.runtime.knowledge_seed import SEED_VERSION

#: Document type this loader accepts, so another committed JSON file cannot load as a graph.
GRAPH_DOCUMENT: Final[str] = "roleward.knowledge-graph"

#: The only graph document version this loader understands; the file name carries it as well.
GRAPH_VERSION: Final[int] = 1

#: Committed graph document this loader reads, beside the `roleward.engine` package.
GRAPH_FILENAME: Final[str] = "knowledge_graph.v1.json"

#: Exact top-level keys of the document, so a header field cannot be renamed or added unnoticed.
_DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "version", "seed_version", "comment", "change_note", "review_status", "edges"}
)

#: Exact keys of one edge, so an unversioned extra field cannot ride along with reviewed data.
_EDGE_KEYS: Final[frozenset[str]] = frozenset(
    {"from_id", "to_id", "type", "basis", "status", "condition", "rationale", "provenance"}
)

#: Exact keys of one provenance record, matching `EdgeProvenance`'s five fields.
_PROVENANCE_KEYS: Final[tuple[str, ...]] = (
    "publisher",
    "reference",
    "version",
    "licence",
    "permission_basis",
)

#: Relation types this document may carry: the two strict subgraphs IDD §3.3 makes acyclic.
_STRUCTURAL_RELATIONS: Final[frozenset[RelationType]] = frozenset(
    {RelationType.HAS_PREREQUISITE, RelationType.IS_SPECIALISATION_OF}
)

#: Review statuses an authored edge may be published under: reviewed, or waiting for review.
_EDGE_STATUSES: Final[frozenset[KnowledgeStatus]] = frozenset(
    {KnowledgeStatus.ACCEPTED, KnowledgeStatus.PENDING_REVIEW}
)


class KnowledgeGraphError(ValueError):
    """Raised when the committed graph cannot be loaded as reviewed data.

    A graph failure is a defect in this repository, never a learner-facing outcome: the document is
    committed, reviewed and immutable at runtime, so a broken one — an unknown key, a dangling
    endpoint, a cycle, an edge that names no basis or no citation — stops the call loudly instead of
    being dropped, defaulted or partially loaded. The message names the offending edge and the rule
    that rejected it, so a reviewer can correct the data without a debugger; it carries only graph
    and seed text, never learner content.
    """


@dataclass(frozen=True, slots=True)
class EdgeProvenance:
    """The reviewer-checkable citation one edge rests on, and why stating it is permitted.

    Attributes:
        publisher: Organisation or author that publishes the reference.
        reference: Document and section specific enough for a reviewer to open.
        version: Edition, revision or release the citation was read from.
        licence: The licence or publication terms the reference is published under.
        permission_basis: Why naming the reference reproduces nothing. `pedagogical_inference` marks
            an inferred edge: no source states the relation, so nothing is being quoted.
    """

    publisher: str
    reference: str
    version: str
    licence: str
    permission_basis: str

    def as_payload(self) -> Mapping[str, str]:
        """Render the citation as the JSON object the digest is taken over.

        Returns:
            A read-only map of the five provenance fields, in their declared order.
        """
        return MappingProxyType(
            {
                "publisher": self.publisher,
                "reference": self.reference,
                "version": self.version,
                "licence": self.licence,
                "permission_basis": self.permission_basis,
            }
        )


@dataclass(frozen=True, slots=True)
class GraphEdge:
    """One reviewed structural edge of the committed graph, in IDD §3.3 direction.

    Attributes:
        from_id: Canonical seed identifier of the dependent node, or of the narrower type.
        to_id: Canonical seed identifier of the prerequisite, or of the broader type.
        type: Structural relation this edge states; one of `_STRUCTURAL_RELATIONS`.
        basis: Whether a source states the edge (`explicit`) or pedagogy infers it (`inferred`).
        status: Review lifecycle this edge is published under.
        condition: Qualifier that limits when the prerequisite applies, or `None` when it applies
            unconditionally. Only `HAS_PREREQUISITE` may carry one (IDD §3.3).
        rationale: One sentence in this repository's own words saying why the edge holds.
        provenance: Citation and permission basis for the edge.
    """

    from_id: str
    to_id: str
    type: RelationType
    basis: RelationBasis
    status: KnowledgeStatus
    condition: str | None
    rationale: str
    provenance: EdgeProvenance

    def relation(self) -> Relation:
        """Project this edge onto the contract edge the graph validator checks.

        `source_refs` stays empty because no edge names a fetched source snapshot: the citation a
        reviewer can open is the provenance record, while a `source:<uuid7>` reference would claim a
        document that was actually retrieved (Engine Spec §3.1; I1-02).

        Returns:
            The contract `Relation` for this edge, with its own type, endpoints, basis, condition
            and status.
        """
        return Relation(
            type=self.type,
            from_id=self.from_id,
            to_id=self.to_id,
            basis=self.basis,
            condition=self.condition,
            status=self.status,
            source_refs=(),
        )

    def sort_key(self) -> tuple[str, str, str]:
        """Return the deterministic ordering key of this edge.

        Returns:
            The relation type's wire value, the dependent or narrower endpoint, then the
            prerequisite or broader endpoint. Sorting on the wire value rather than the enum keeps
            the order stable whatever member order the vocabulary declares.
        """
        return (self.type.value, self.from_id, self.to_id)

    def as_payload(self) -> Mapping[str, object]:
        """Render this edge as the JSON object the digest is taken over.

        Returns:
            A read-only map of every authored field, with the relation and basis as their wire
            values and the citation as a nested object.
        """
        return MappingProxyType(
            {
                "from_id": self.from_id,
                "to_id": self.to_id,
                "type": self.type.value,
                "basis": self.basis.value,
                "status": self.status.value,
                "condition": self.condition,
                "rationale": self.rationale,
                "provenance": dict(self.provenance.as_payload()),
            }
        )


@dataclass(frozen=True, slots=True)
class KnowledgeGraph:
    """Immutable, ordered view of one loaded graph document.

    The graph is derived data: every field is built by `load_graph` from the document's bytes and
    nothing here is written back. Edges are sorted by `(type, from_id, to_id)`, so two checkouts
    that list the same edges in another order produce an equal graph and the same digest.

    Attributes:
        version: Graph document version that was loaded.
        seed_version: Seed version the edges are authored against.
        review_status: Review lifecycle the whole document is published under.
        edges: Every edge, sorted by relation type then endpoints.
    """

    version: int
    seed_version: int
    review_status: KnowledgeStatus
    edges: tuple[GraphEdge, ...]

    def prerequisites_of(self, skill_id: str) -> tuple[str, ...]:
        """List what a learner studies before this node, using the IDD's own orientation.

        Args:
            skill_id: Canonical seed identifier of the dependent node.

        Returns:
            The `to_id`s of the `HAS_PREREQUISITE` edges stated about `skill_id`, sorted; empty when
            the node has no reviewed prerequisite.
        """
        return tuple(
            sorted(
                edge.to_id
                for edge in self.edges_of(RelationType.HAS_PREREQUISITE)
                if edge.from_id == skill_id
            )
        )

    def dependants_of(self, skill_id: str) -> tuple[str, ...]:
        """List the nodes this one is a prerequisite of.

        Args:
            skill_id: Canonical seed identifier of a prerequisite node.

        Returns:
            The `from_id`s of the `HAS_PREREQUISITE` edges that point at `skill_id`, sorted; empty
            when nothing reviewed depends on it.
        """
        return tuple(
            sorted(
                edge.from_id
                for edge in self.edges_of(RelationType.HAS_PREREQUISITE)
                if edge.to_id == skill_id
            )
        )

    def specialisations_of(self, skill_id: str) -> tuple[str, ...]:
        """List the broader types this node is a narrower case of.

        Args:
            skill_id: Canonical seed identifier of the narrower node.

        Returns:
            The `to_id`s of the `IS_SPECIALISATION_OF` edges stated about `skill_id`, sorted.
        """
        return tuple(
            sorted(
                edge.to_id
                for edge in self.edges_of(RelationType.IS_SPECIALISATION_OF)
                if edge.from_id == skill_id
            )
        )

    def edges_of(self, relation: RelationType) -> tuple[GraphEdge, ...]:
        """Select the edges of one relation type, in document order.

        Args:
            relation: Relation type to select.

        Returns:
            The matching edges in sorted order; empty when the document states none of that type.
        """
        return tuple(edge for edge in self.edges if edge.type is relation)

    def accepted(self) -> bool:
        """Report whether the document is reviewed and accepted.

        Returns:
            True only when the document's review status is `accepted`; a `pending_review` graph is
            loadable for review but must not be presented as authoritative.
        """
        return self.review_status is KnowledgeStatus.ACCEPTED

    def digest(self) -> str:
        """Return the deterministic SHA-256 of this graph's edges.

        Returns:
            Sixty-four lowercase hexadecimal characters over the canonical JSON of the sorted edges.
            No path, clock or platform value reaches the hash, so two processes that load the same
            bytes compute the same value.
        """
        payload = [dict(edge.as_payload()) for edge in self.edges]
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def counts(self) -> Mapping[str, int]:
        """Count the edges overall and by relation type and basis.

        The keys are flattened so one mapping carries every pinned count without a nested lookup:
        `edges` is the total, `by_type.<MEMBER>` is a relation type's count and `by_basis.<value>`
        is a basis's count.

        Returns:
            A read-only map from count key to count, sorted by key.
        """
        counts: dict[str, int] = {"edges": len(self.edges)}
        for edge in self.edges:
            type_key = f"by_type.{edge.type.value}"
            basis_key = f"by_basis.{edge.basis.value}"
            counts[type_key] = counts.get(type_key, 0) + 1
            counts[basis_key] = counts.get(basis_key, 0) + 1
        return MappingProxyType(dict(sorted(counts.items())))


def _object(value: object, where: str) -> dict[str, object]:
    """Require one parsed JSON value to be an object.

    Args:
        value: Parsed JSON value to check.
        where: Description of the position, so a refusal names it.

    Returns:
        The value as a string-keyed dictionary.

    Raises:
        KnowledgeGraphError: If the value is not a JSON object.
    """
    if not isinstance(value, dict):
        raise KnowledgeGraphError(f"{where} is not a JSON object; the graph document is closed.")
    return cast(dict[str, object], value)


def _keys_exactly(actual: Collection[str], expected: frozenset[str], where: str) -> None:
    """Require a parsed object to carry exactly the expected keys.

    Args:
        actual: Keys the object carries.
        expected: Keys the shape allows.
        where: Description of the position, so a refusal names it.

    Raises:
        KnowledgeGraphError: If a key is missing or an unknown one is present, naming both sets.
    """
    missing = sorted(expected - set(actual))
    unknown = sorted(set(actual) - expected)
    if missing or unknown:
        raise KnowledgeGraphError(
            f"{where} does not carry the required keys: missing {missing}, unknown {unknown}; the "
            "document shape is closed, so a renamed or added field must be a new graph version."
        )


def _text(value: object, where: str) -> str:
    """Require one field to be a non-empty, already-trimmed string.

    Args:
        value: Parsed JSON value of the field.
        where: Field description, so a refusal names it.

    Returns:
        The field's text.

    Raises:
        KnowledgeGraphError: If the field is absent, not a string, blank or padded with whitespace.
    """
    if not isinstance(value, str) or not value.strip():
        raise KnowledgeGraphError(f"{where} must be a non-empty string; it is {value!r}.")
    if value != value.strip():
        raise KnowledgeGraphError(f"{where} carries surrounding whitespace: {value!r}.")
    return value


def _provenance(value: object, where: str) -> EdgeProvenance:
    """Validate one edge's citation into the frozen provenance record.

    Args:
        value: Parsed provenance object of one edge.
        where: Edge description, so a refusal names the edge.

    Returns:
        The validated citation.

    Raises:
        KnowledgeGraphError: If a field is missing, blank, unknown or of the wrong type.
    """
    fields_payload = _object(value, f"{where} provenance")
    _keys_exactly(fields_payload, frozenset(_PROVENANCE_KEYS), f"{where} provenance")
    texts = {
        key: _text(fields_payload[key], f"{where} provenance {key}") for key in _PROVENANCE_KEYS
    }
    return EdgeProvenance(
        publisher=texts["publisher"],
        reference=texts["reference"],
        version=texts["version"],
        licence=texts["licence"],
        permission_basis=texts["permission_basis"],
    )


def _relation_type(value: object, where: str) -> RelationType:
    """Resolve one edge's relation type, refusing a type this document may not carry.

    Args:
        value: Parsed `type` value.
        where: Edge description, so a refusal names the edge.

    Returns:
        The structural relation the edge states.

    Raises:
        KnowledgeGraphError: If the value is not a relation type in the contract vocabulary, or is a
            relation this document does not hold (association, transfer and evidence edges are not
            structural and stay out of the reviewed graph).
    """
    raw = _text(value, f"{where} type")
    try:
        relation = RelationType(raw)
    except ValueError as exc:
        raise KnowledgeGraphError(
            f"{where} names relation {raw!r}, which is not in the contract vocabulary; IDD §3.3 "
            "fixes the relation names."
        ) from exc
    if relation not in _STRUCTURAL_RELATIONS:
        raise KnowledgeGraphError(
            f"{where} states {raw}, which this document does not carry; it holds only the two "
            "strict subgraphs IDD §3.3 makes acyclic."
        )
    return relation


def _relation_basis(value: object, where: str) -> RelationBasis:
    """Resolve one edge's basis, so an edge cannot be published without saying how it is known.

    Args:
        value: Parsed `basis` value.
        where: Edge description, so a refusal names the edge.

    Returns:
        The relation basis the edge states.

    Raises:
        KnowledgeGraphError: If the value is not one of `RelationBasis`'s members.
    """
    raw = _text(value, f"{where} basis")
    try:
        return RelationBasis(raw)
    except ValueError as exc:
        raise KnowledgeGraphError(
            f"{where} names basis {raw!r}; an edge states either {RelationBasis.EXPLICIT.value}, "
            f"which a source supports, or {RelationBasis.INFERRED.value}, which it does not."
        ) from exc


def _edge_status(value: object, where: str) -> KnowledgeStatus:
    """Resolve one edge's review status, refusing a status an authored edge cannot carry.

    Args:
        value: Parsed `status` value.
        where: Edge description, so a refusal names the edge.

    Returns:
        The review status the edge is published under.

    Raises:
        KnowledgeGraphError: If the value is outside `KnowledgeStatus`, or is a proposal or a
            rejection: this document records reviewed edges only.
    """
    raw = _text(value, f"{where} status")
    try:
        status = KnowledgeStatus(raw)
    except ValueError as exc:
        raise KnowledgeGraphError(
            f"{where} names review status {raw!r}, which is not in the review vocabulary."
        ) from exc
    if status not in _EDGE_STATUSES:
        raise KnowledgeGraphError(
            f"{where} carries review status {raw!r}; an authored edge is published as "
            f"{KnowledgeStatus.ACCEPTED.value} or {KnowledgeStatus.PENDING_REVIEW.value}."
        )
    return status


def _condition(value: object, relation: RelationType, where: str) -> str | None:
    """Validate one edge's qualifier against the relation type that may carry it.

    Args:
        value: Parsed `condition` value, which may be `None`.
        relation: Resolved relation type of the edge.
        where: Edge description, so a refusal names the edge.

    Returns:
        The qualifier, or `None` when the edge states none.

    Raises:
        KnowledgeGraphError: If a specialisation states a condition, where IDD §3.3 gives it no
            meaning, or if a condition is blank.
    """
    if value is None:
        return None
    if relation is not RelationType.HAS_PREREQUISITE:
        raise KnowledgeGraphError(
            f"{where} states a condition on {relation.value}; only "
            f"{RelationType.HAS_PREREQUISITE.value} may carry one, because a specialisation is "
            "either true of the narrower type or it is not."
        )
    return _text(value, f"{where} condition")


def _graph_edge(value: object, position: int) -> GraphEdge:
    """Validate one edge object into the frozen edge model.

    Args:
        value: Parsed edge object at this position in the document.
        position: Zero-based position, so a refusal can name an edge before any of its fields parse.

    Returns:
        The validated edge.

    Raises:
        KnowledgeGraphError: If the object does not carry exactly the edge keys, or if a field is
            blank, unusable or inconsistent with the relation type.
    """
    where = f"edge {position}"
    payload = _object(value, where)
    _keys_exactly(payload, _EDGE_KEYS, where)
    from_id = _text(payload["from_id"], f"{where} from_id")
    to_id = _text(payload["to_id"], f"{where} to_id")
    named = f"{from_id} -> {to_id}"
    relation = _relation_type(payload["type"], f"{where} {named}")
    return GraphEdge(
        from_id=from_id,
        to_id=to_id,
        type=relation,
        basis=_relation_basis(payload["basis"], f"{where} {named}"),
        status=_edge_status(payload["status"], f"{where} {named}"),
        condition=_condition(payload["condition"], relation, f"{where} {named}"),
        rationale=_text(payload["rationale"], f"{where} {named} rationale"),
        provenance=_provenance(payload["provenance"], f"{where} {named}"),
    )


def _header(payload: dict[str, object]) -> tuple[int, int, KnowledgeStatus, tuple[object, ...]]:
    """Validate the document header and return the values the graph is built from.

    Args:
        payload: Parsed document object.

    Returns:
        The graph version, the seed version, the review status and the raw edge list, so the caller
        validates edges only after the header is known to be sound.

    Raises:
        KnowledgeGraphError: If a key is missing or unknown, the document marker or version is not
            one this loader supports, the seed version is not the committed one, the review status
            is outside `KnowledgeStatus`, or the header text is blank.
    """
    _keys_exactly(payload, _DOCUMENT_KEYS, "the graph document")
    document = _text(payload["document"], "the graph document marker")
    if document != GRAPH_DOCUMENT:
        raise KnowledgeGraphError(
            f"document {document!r} is not {GRAPH_DOCUMENT!r}; another committed JSON file cannot "
            "load as the reviewed graph."
        )
    version = payload["version"]
    if not isinstance(version, int) or isinstance(version, bool) or version != GRAPH_VERSION:
        raise KnowledgeGraphError(
            f"the graph declares version {version!r}, but {GRAPH_FILENAME} supports version "
            f"{GRAPH_VERSION}; a new graph version gets its own file and loader version."
        )
    seed_version = payload["seed_version"]
    if not isinstance(seed_version, int) or isinstance(seed_version, bool):
        raise KnowledgeGraphError(f"seed_version {seed_version!r} is not an integer seed version.")
    if seed_version != SEED_VERSION:
        raise KnowledgeGraphError(
            f"the graph is authored against seed version {seed_version}, but the committed seed is "
            f"version {SEED_VERSION}; re-author or re-review the graph against the seed it names."
        )
    raw_status = _text(payload["review_status"], "the graph review_status")
    try:
        review_status = KnowledgeStatus(raw_status)
    except ValueError as exc:
        raise KnowledgeGraphError(
            f"review_status {raw_status!r} is not in the review vocabulary; a document is one of "
            f"{', '.join(member.value for member in KnowledgeStatus)}."
        ) from exc
    _text(payload["comment"], "the graph comment")
    _text(payload["change_note"], "the graph change_note")
    edges = payload["edges"]
    if not isinstance(edges, list):
        raise KnowledgeGraphError("edges must be a JSON array of edge objects.")
    return version, seed_version, review_status, tuple(cast(list[object], edges))


def _validated_edges(edges: tuple[GraphEdge, ...], node_ids: Collection[str]) -> None:
    """Check the whole edge set with the contract validator, exactly once.

    Args:
        edges: Every validated edge of the document, in sorted order.
        node_ids: Canonical seed identifiers the edges may reference.

    Raises:
        KnowledgeGraphError: If the contract validator refuses the set: a duplicate edge, an
            endpoint the seed does not carry, a relation whose endpoint kinds contradict IDD §3.3,
            or a cycle in either strict subgraph.
    """
    try:
        validate_relation_graph([edge.relation() for edge in edges], node_ids)
    except ContractValidationError as exc:
        raise KnowledgeGraphError(f"the reviewed graph is not a valid relation set: {exc}") from exc


def load_graph(payload: bytes, *, node_ids: Collection[str]) -> KnowledgeGraph:
    """Load one graph document from the bytes it was committed as.

    Parsing takes the bytes rather than a path so the caller, not the loader, decides what is read:
    the committed document, a copy under review, or a deliberately mutated probe. Nothing is
    written, nothing is cached and no global state changes, so loading the same bytes twice — in one
    process or two — produces equal graphs and equal digests. LF and CRLF both parse, and neither
    changes the result, because the graph is derived from parsed values.

    Args:
        payload: The document's bytes, as stored.
        node_ids: Canonical seed identifiers the edges may reference. An endpoint outside this
            collection is dangling.

    Returns:
        The ordered, read-only graph with its edges sorted by `(type, from_id, to_id)`.

    Raises:
        KnowledgeGraphError: If the bytes are not UTF-8 JSON, the header is not the exact reviewed
            header, an edge carries an unknown or blank field, a basis, type or review status is
            outside its vocabulary, or the contract validator refuses the edge set.
    """
    try:
        parsed: object = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise KnowledgeGraphError(f"the committed graph is not valid JSON: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise KnowledgeGraphError(f"the committed graph is not UTF-8 text: {exc}") from exc
    document = _object(parsed, "the graph document")
    version, seed_version, review_status, raw_edges = _header(document)
    # Edges are validated before they are sorted, so a refusal names the position in the file a
    # reviewer is looking at rather than a position in the derived order.
    validated = tuple(_graph_edge(raw, position) for position, raw in enumerate(raw_edges))
    edges = tuple(sorted(validated, key=GraphEdge.sort_key))
    _validated_edges(edges, node_ids)
    return KnowledgeGraph(
        version=version,
        seed_version=seed_version,
        review_status=review_status,
        edges=edges,
    )


def load_committed_graph(*, node_ids: Collection[str]) -> KnowledgeGraph:
    """Load the graph document committed beside the `roleward.engine` package.

    Reads exactly one file, `knowledge_graph.v1.json`, for reading only, and writes nothing back to
    it. The graph is not cached at module level, so a reviewer can compare two loads and see the
    committed data rather than a value kept alive from an earlier call.

    Args:
        node_ids: Canonical seed identifiers the edges may reference, normally
            `load_committed_seed().by_id`.

    Returns:
        The ordered, read-only graph of the committed document.

    Raises:
        KnowledgeGraphError: If the committed document is missing, unreadable or invalid, in which
            case the repository is broken and must be fixed rather than papered over.
    """
    resource = files("roleward.engine").joinpath(GRAPH_FILENAME)
    try:
        payload = resource.read_bytes()
    except OSError as exc:
        raise KnowledgeGraphError(
            f"the committed graph {GRAPH_FILENAME} could not be read: {exc}"
        ) from exc
    return load_graph(payload, node_ids=node_ids)
