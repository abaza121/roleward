"""Invariants of the reviewed prerequisite and specialisation graph over the canonical seed.

`knowledge_seed.v1.json` names 45 learning units and states no relation between them, so the I5 goal
gap and learning path had nothing authoritative to walk (IDD §3.3 M5 note, ADR-014). This graph is
the reviewed data that closes the gap, and these tests are its gate:

* the committed document is versioned, explains itself, declares a review status the loader accepts
  and carries the exact header and edge keys the card fixes;
* every endpoint resolves to a seeded entry, no edge repeats another and neither strict subgraph
  contains a cycle — the last proven by loading a copy with an added `A → B, B → A` pair, because
  the committed document alone cannot show that the loader would refuse one;
* every edge carries a basis, a rationale and a citation, and an explicit edge copies the seed
  provenance of the entry it is derived from rather than inventing a reference, an edition or a
  retrieval;
* only a prerequisite states a condition, and the direction is the IDD's: `A HAS_PREREQUISITE B`
  means B is studied before A, so the dependent node is `from_id`;
* the loader is deterministic and read-only: two loads share a digest, loading the committed
  document opens it with a read mode and writes nothing, and it refuses a dangling endpoint, a
  duplicate edge, an unknown relation, a missing provenance field and an unreviewed version;
* the manifest under `evaluations/manifests/` pins the document's exact bytes, counts and seed
  digest, and the frozen seed bytes themselves are unchanged;
* all three seeded domains carry at least six edges and at least three prerequisite chains reach
  length three, so the path derivation has depth to walk in every domain it serves.

Mutation probes work on a parsed copy in memory: `load_graph` takes bytes, so a red test never
leaves a modified graph behind.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Final, cast

import pytest

from roleward.engine.contracts.enums import RelationType
from roleward.engine.contracts.knowledge import KnowledgeStatus, RelationBasis
from roleward.engine.runtime.knowledge_graph import (
    GRAPH_DOCUMENT,
    GRAPH_FILENAME,
    GRAPH_VERSION,
    EdgeProvenance,
    GraphEdge,
    KnowledgeGraph,
    KnowledgeGraphError,
    load_committed_graph,
    load_graph,
)
from roleward.engine.runtime.knowledge_seed import (
    SEED_FILENAME,
    SEED_VERSION,
    load_committed_seed,
)

#: Backend root, resolved from this file so no working directory is assumed.
BACKEND_ROOT: Final[Path] = Path(__file__).resolve().parents[2]

#: Repository root, which holds the reviewed evaluation manifests.
REPO_ROOT: Final[Path] = BACKEND_ROOT.parent

#: The committed graph document this milestone versions.
GRAPH_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / GRAPH_FILENAME

#: The committed seed document the graph is authored against.
SEED_PATH: Final[Path] = BACKEND_ROOT / "roleward" / "engine" / SEED_FILENAME

#: The reviewed manifest that pins the graph's bytes, counts and seed digest.
MANIFEST_PATH: Final[Path] = REPO_ROOT / "evaluations" / "manifests" / "knowledge_graph.v1.json"

#: The exact top-level keys the document declares, per the delivery card.
DOCUMENT_KEYS: Final[frozenset[str]] = frozenset(
    {"document", "version", "seed_version", "comment", "change_note", "review_status", "edges"}
)

#: The exact keys one edge declares, per the delivery card.
EDGE_KEYS: Final[frozenset[str]] = frozenset(
    {"from_id", "to_id", "type", "basis", "status", "condition", "rationale", "provenance"}
)

#: The exact keys one provenance record declares.
PROVENANCE_KEYS: Final[frozenset[str]] = frozenset(
    {"publisher", "reference", "version", "licence", "permission_basis"}
)

#: The manifest's exact keys, so a pinned value cannot be added or renamed unnoticed.
MANIFEST_KEYS: Final[frozenset[str]] = frozenset(
    {
        "document",
        "version",
        "graph_file",
        "sha256",
        "bytes",
        "seed_version",
        "seed_sha256",
        "created_at",
        "counts",
        "notes",
    }
)

#: The three domains LKRES §10 uses for its fixture corpus, in the seed's review order.
EXPECTED_DOMAINS: Final[tuple[str, ...]] = (
    "backend-engineering",
    "cuda-gpu-engineering",
    "game-engineering",
)

#: Per-domain floor the card sets, so no domain can be hollowed out to reach the total.
MIN_EDGES_PER_DOMAIN: Final[int] = 6

#: Document-wide floors and floors per relation type, straight from the card.
MIN_EDGES: Final[int] = 24
MIN_PREREQUISITE_EDGES: Final[int] = 18
MIN_SPECIALISATION_EDGES: Final[int] = 4

#: Chain depth the prerequisite subgraph must reach, so the path is not a set of disjoint pairs.
MIN_CHAIN_LENGTH: Final[int] = 3

#: The one permission basis an inferred edge may state: it records that no source states the edge.
PEDAGOGICAL_INFERENCE: Final[str] = "pedagogical_inference"

#: RFC 3339 date-time with a mandatory offset, which is what a manifest timestamp must be.
RFC3339_WITH_OFFSET: Final[re.Pattern[str]] = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$"
)

#: Mode characters that would mean a write or an update rather than a read.
WRITE_MODE_FLAGS: Final[str] = "wax+"


class GraphOpenRecorder:
    """Record every file open CPython reports while recording is switched on.

    CPython raises an `open` audit event for every `io.open`, which is the call behind `open` and
    `Path.read_bytes`, so the recorder sees a read whatever route the path took. Recording is inert
    until `start()` and again after `stop()`, which keeps a session-wide hook from observing the
    rest of the suite.
    """

    def __init__(self) -> None:
        """Create an inert recorder with no recorded opens."""
        self.opens: list[tuple[str, str]] = []
        self._active = False
        self._installed = False

    def install(self) -> GraphOpenRecorder:
        """Install this recorder as an audit hook, at most once per process.

        Returns:
            This recorder, so the test can read what it collected. `sys.addaudithook` cannot be
            removed once installed, so the hook stays for the session and stays inert.
        """
        if not self._installed:
            sys.addaudithook(self._observe)
            self._installed = True
        return self

    def start(self) -> None:
        """Begin recording opens, discarding anything recorded earlier."""
        self.opens.clear()
        self._active = True

    def stop(self) -> None:
        """Stop recording, leaving the collected opens for the test to inspect."""
        self._active = False

    def _observe(self, event: str, args: tuple[object, ...]) -> None:
        """Audit callback: remember an open with its path and mode.

        Args:
            event: Audit event name; only `open` is recorded.
            args: Event arguments, `(path, mode, flags)`. A path that is neither `str` nor `bytes`
                is ignored rather than coerced, because the hook must never raise into the audited
                call.
        """
        if not self._active or event != "open" or len(args) < 2:
            return
        candidate = args[0]
        if isinstance(candidate, bytes):
            candidate = candidate.decode("utf-8", "replace")
        if not isinstance(candidate, str):
            return
        mode = args[1]
        self.opens.append((candidate, mode if isinstance(mode, str) else ""))


#: The one recorder for the session: an audit hook cannot be uninstalled, so there is one.
RECORDER: Final[GraphOpenRecorder] = GraphOpenRecorder()


def _graph_bytes() -> bytes:
    """Read the committed graph exactly as stored.

    Returns:
        The document's bytes, with no newline translation and no decoding.
    """
    return GRAPH_PATH.read_bytes()


def _graph_document() -> dict[str, object]:
    """Parse the committed graph into a mutable copy for a mutation probe.

    Returns:
        The document as a mutable object tree. `load_graph` validates it again, so the probe only
        needs a copy the test can edit without touching the repository.
    """
    parsed: object = json.loads(_graph_bytes())
    assert isinstance(parsed, dict)
    return cast(dict[str, object], parsed)


def _edges(document: dict[str, object]) -> list[dict[str, object]]:
    """List the document's edge objects as a mutable list.

    Args:
        document: Parsed graph document copy.

    Returns:
        The edge objects, so a probe can edit or append one in place.
    """
    edges = document["edges"]
    assert isinstance(edges, list)
    return cast(list[dict[str, object]], edges)


def _provenance_of(edge: dict[str, object]) -> dict[str, object]:
    """Return one edge's provenance object as a mutable mapping.

    Args:
        edge: Edge object of a parsed document copy.

    Returns:
        The provenance object of that edge.
    """
    provenance = edge["provenance"]
    assert isinstance(provenance, dict)
    return cast(dict[str, object], provenance)


def _load(document: Mapping[str, object], node_ids: frozenset[str]) -> KnowledgeGraph:
    """Load a mutated document copy through the same path the committed file uses.

    Args:
        document: Parsed document copy to validate.
        node_ids: Canonical seed identifiers the copy may reference.

    Returns:
        The graph `load_graph` built from the copy.
    """
    return load_graph(json.dumps(document, indent=2).encode("utf-8"), node_ids=node_ids)


def _seed_entries() -> Mapping[str, dict[str, object]]:
    """Index the committed seed's entries by canonical identifier.

    Returns:
        A map from identifier to the entry object exactly as the seed stores it, which is what an
        explicit edge's citation must be copied from.
    """
    parsed: object = json.loads(SEED_PATH.read_bytes())
    assert isinstance(parsed, dict)
    entries = cast(dict[str, object], parsed)["entries"]
    assert isinstance(entries, list)
    typed_entries = cast(list[dict[str, object]], entries)
    return {cast(str, entry["id"]): entry for entry in typed_entries}


def _citation_of(entry: dict[str, object]) -> tuple[str, str, str, str]:
    """Return one seed entry's citation as a comparable tuple.

    Args:
        entry: Seed entry object, exactly as the committed seed stores it.

    Returns:
        The `(publisher, reference, version, licence)` tuple the entry carries.
    """
    provenance = cast(dict[str, str], entry["provenance"])
    return (
        provenance["publisher"],
        provenance["reference"],
        provenance["version"],
        provenance["licence"],
    )


@pytest.fixture(scope="module")
def node_ids() -> frozenset[str]:
    """Return the canonical identifiers every edge endpoint must resolve to.

    Returns:
        The seed's identifiers, read through the committed seed loader rather than the file.
    """
    return frozenset(load_committed_seed().by_id)


@pytest.fixture(scope="module")
def graph(node_ids: frozenset[str]) -> KnowledgeGraph:
    """Load the committed graph once for the read-only assertions.

    Args:
        node_ids: Canonical seed identifiers the graph may reference.

    Returns:
        The graph the application would see.
    """
    return load_committed_graph(node_ids=node_ids)


def test_the_document_declares_its_version_and_review_status() -> None:
    """The file name, header marker, versions and review status agree with the loader."""
    assert GRAPH_FILENAME == f"knowledge_graph.v{GRAPH_VERSION}.json"
    document = _graph_document()
    assert set(document) == DOCUMENT_KEYS
    assert document["document"] == GRAPH_DOCUMENT
    assert document["version"] == GRAPH_VERSION
    assert document["seed_version"] == SEED_VERSION

    comment = document["comment"]
    change_note = document["change_note"]
    assert isinstance(comment, str) and isinstance(change_note, str)
    assert f"version {GRAPH_VERSION}" in comment.casefold()
    assert len(comment) >= 200 and len(change_note) >= 200
    # The status is one the loader accepts, and the card accepts either reviewed value.
    assert document["review_status"] in {
        KnowledgeStatus.ACCEPTED.value,
        KnowledgeStatus.PENDING_REVIEW.value,
    }


def test_every_edge_endpoint_resolves_to_a_seed_entry(
    graph: KnowledgeGraph, node_ids: frozenset[str]
) -> None:
    """Both ends of every edge name a seeded entry, so no edge points at invented knowledge."""
    assert graph.edges, "a graph with no edges cannot support the goal gap"
    for edge in graph.edges:
        assert edge.from_id in node_ids, f"{edge.sort_key()} names an unseeded from_id"
        assert edge.to_id in node_ids, f"{edge.sort_key()} names an unseeded to_id"
        assert edge.from_id != edge.to_id
    # The positive control: the seed really is the catalogue these tests resolve against.
    assert len(node_ids) == len(load_committed_seed().entries)


def test_no_edge_repeats_another_edge(graph: KnowledgeGraph) -> None:
    """One canonical `(type, from_id, to_id)` names one edge, as Engine Spec §3.3 requires."""
    keys = [edge.sort_key() for edge in graph.edges]
    assert len(set(keys)) == len(keys)
    assert keys == sorted(keys), "the loader must return edges in deterministic order"


def test_no_prerequisite_chain_contains_a_cycle(node_ids: frozenset[str]) -> None:
    """A mutual prerequisite pair in a copy of the document stops the load."""
    document = _graph_document()
    edges = _edges(document)
    sample = edges[0]
    reversed_edge = dict(sample)
    reversed_edge["from_id"] = sample["to_id"]
    reversed_edge["to_id"] = sample["from_id"]
    edges.append(reversed_edge)
    with pytest.raises(KnowledgeGraphError, match="cycle"):
        _load(document, node_ids)

    # The same pair drawn only from prerequisites proves the rule is the subgraph's, not a fluke of
    # which relation the sample edge happened to be.
    prerequisites = [
        edge for edge in edges[:-1] if edge["type"] == RelationType.HAS_PREREQUISITE.value
    ]
    assert prerequisites
    document["edges"] = [
        prerequisites[0],
        dict(reversed_edge, type=RelationType.HAS_PREREQUISITE.value),
    ]
    with pytest.raises(KnowledgeGraphError, match="cycle"):
        _load(document, node_ids)


def test_every_edge_carries_provenance_basis_and_rationale(graph: KnowledgeGraph) -> None:
    """No edge is published without saying how it is known, why it holds and where it is cited."""
    assert graph.review_status in {KnowledgeStatus.ACCEPTED, KnowledgeStatus.PENDING_REVIEW}
    assert {edge.status for edge in graph.edges} == {graph.review_status}
    for edge in graph.edges:
        assert isinstance(edge.basis, RelationBasis)
        assert edge.type in {
            RelationType.HAS_PREREQUISITE,
            RelationType.IS_SPECIALISATION_OF,
        }
        assert edge.rationale.endswith(".")
        assert len(edge.rationale) >= 60, f"{edge.sort_key()} states no real reason"
        assert isinstance(edge.provenance, EdgeProvenance)
        for field in ("publisher", "reference", "version", "licence", "permission_basis"):
            value = getattr(edge.provenance, field)
            assert isinstance(value, str) and value.strip()
        assert len(edge.provenance.reference) >= 20
        assert edge.provenance.permission_basis != edge.provenance.publisher
        # No edge names a fetched snapshot, because nothing was fetched for this milestone.
        assert edge.relation().source_refs == ()


def test_an_explicit_edge_cites_the_seed_entry_it_is_derived_from(graph: KnowledgeGraph) -> None:
    """An explicit edge copies seed provenance; an inferred one records that no source states it."""
    entries = _seed_entries()
    citations = {_citation_of(entry) for entry in entries.values()}
    explicit = graph.edges_of(RelationType.IS_SPECIALISATION_OF) + graph.edges_of(
        RelationType.HAS_PREREQUISITE
    )
    explicit_edges = [edge for edge in explicit if edge.basis is RelationBasis.EXPLICIT]
    assert explicit_edges, "the card requires at least one source-stated edge"

    for edge in explicit_edges:
        cited = (
            edge.provenance.publisher,
            edge.provenance.reference,
            edge.provenance.version,
            edge.provenance.licence,
        )
        # The citation is one the seed already carries, so no reference, edition or retrieval was
        # invented for the graph; and it belongs to one of the two endpoints' entries.
        assert cited in citations, f"{edge.sort_key()} cites a reference no seed entry carries"
        owned = {_citation_of(entries[edge.from_id]), _citation_of(entries[edge.to_id])}
        assert cited in owned

    for edge in graph.edges:
        if edge.basis is not RelationBasis.INFERRED:
            continue
        assert edge.provenance.permission_basis == PEDAGOGICAL_INFERENCE
        assert (
            edge.provenance.publisher,
            edge.provenance.reference,
            edge.provenance.version,
            edge.provenance.licence,
        ) in citations, f"{edge.sort_key()} derives from no seed citation"
    # Every claimed-inference edge is exactly the inferred ones: the honest record cannot leak.
    assert {
        edge.sort_key()
        for edge in graph.edges
        if edge.provenance.permission_basis == PEDAGOGICAL_INFERENCE
    } == {edge.sort_key() for edge in graph.edges if edge.basis is RelationBasis.INFERRED}


def test_only_a_prerequisite_may_state_a_condition(graph: KnowledgeGraph) -> None:
    """A condition qualifies a prerequisite; a specialisation either holds or it does not."""
    for edge in graph.edges:
        if edge.type is RelationType.IS_SPECIALISATION_OF:
            assert edge.condition is None, f"{edge.sort_key()} states a condition"
        else:
            if edge.condition is not None:
                assert edge.condition.strip() == edge.condition
                assert len(edge.condition) >= 20
    # The card's own worked example: judging a repeated write against concurrent state is qualified.
    assert any(
        edge.condition is not None for edge in graph.edges_of(RelationType.HAS_PREREQUISITE)
    ), "at least one reviewed prerequisite states when it applies"

    document = _graph_document()
    specialisation = next(
        edge for edge in _edges(document) if edge["type"] == RelationType.IS_SPECIALISATION_OF.value
    )
    specialisation["condition"] = "For a framework container that supplies collaborators"
    with pytest.raises(KnowledgeGraphError, match="only HAS_PREREQUISITE may carry one"):
        _load(document, frozenset(_seed_entries()))


def test_the_loader_is_deterministic_and_writes_nothing(
    graph: KnowledgeGraph, node_ids: frozenset[str]
) -> None:
    """Two loads of the committed bytes share a digest, and neither opens a file for writing."""
    before_bytes = _graph_bytes()
    before_mtime = GRAPH_PATH.stat().st_mtime_ns
    assert load_committed_graph(node_ids=node_ids) == graph
    assert load_graph(before_bytes, node_ids=node_ids).digest() == graph.digest()

    recorder = RECORDER.install()
    recorder.start()
    try:
        loaded = load_committed_graph(node_ids=node_ids)
    finally:
        recorder.stop()

    opened = recorder.opens
    # The positive control: the loader really did open the committed document.
    assert [path for path, _ in opened if path.endswith(GRAPH_FILENAME)]
    assert not [open_ for open_ in opened if any(flag in open_[1] for flag in WRITE_MODE_FLAGS)]
    assert loaded.digest() == graph.digest()
    assert _graph_bytes() == before_bytes
    assert GRAPH_PATH.stat().st_mtime_ns == before_mtime
    # CRLF is a checkout artefact, never a different graph.
    assert load_graph(before_bytes.replace(b"\n", b"\r\n"), node_ids=node_ids) == graph


def test_the_loader_refuses_a_dangling_endpoint(node_ids: frozenset[str]) -> None:
    """An endpoint the seed does not carry is refused, naming the endpoint."""
    document = _graph_document()
    dependent = _edges(document)[0]["from_id"]
    _edges(document)[0]["to_id"] = "skill:not-in-the-seed"
    with pytest.raises(KnowledgeGraphError, match="skill:not-in-the-seed"):
        _load(document, node_ids)
    assert isinstance(dependent, str)


def test_the_loader_refuses_a_duplicate_edge(node_ids: frozenset[str]) -> None:
    """The same `(type, from_id, to_id)` twice is a duplicate, not a second statement."""
    document = _graph_document()
    edges = _edges(document)
    edges.append(dict(edges[0]))
    with pytest.raises(KnowledgeGraphError, match="duplicate"):
        _load(document, node_ids)


def test_the_loader_refuses_an_unknown_relation(node_ids: frozenset[str]) -> None:
    """A relation outside the two structural subgraphs, or outside the vocabulary, is refused."""
    document = _graph_document()
    _edges(document)[0]["type"] = "RELATED_TO"
    with pytest.raises(KnowledgeGraphError, match="this document does not carry"):
        _load(document, node_ids)

    unknown = _graph_document()
    _edges(unknown)[0]["type"] = "SUPPORTS_HYPOTHESIS"
    with pytest.raises(KnowledgeGraphError, match="not in the contract vocabulary"):
        _load(unknown, node_ids)

    basis = _graph_document()
    _edges(basis)[0]["basis"] = "asserted"
    with pytest.raises(KnowledgeGraphError, match="names basis"):
        _load(basis, node_ids)


def test_the_loader_refuses_a_missing_provenance_field(node_ids: frozenset[str]) -> None:
    """An edge with no citable provenance, or a blank field, is refused rather than defaulted."""
    missing = _graph_document()
    del _provenance_of(_edges(missing)[0])["licence"]
    with pytest.raises(KnowledgeGraphError, match="missing \\['licence'\\]"):
        _load(missing, node_ids)

    blank = _graph_document()
    _provenance_of(_edges(blank)[0])["reference"] = "   "
    with pytest.raises(KnowledgeGraphError, match="must be a non-empty string"):
        _load(blank, node_ids)

    unrationalised = _graph_document()
    _edges(unrationalised)[0]["rationale"] = ""
    with pytest.raises(KnowledgeGraphError, match="rationale"):
        _load(unrationalised, node_ids)


def test_the_loader_refuses_an_unreviewed_document_version(node_ids: frozenset[str]) -> None:
    """A future version, a wrong marker or an unknown review status is refused, not coerced."""
    future = _graph_document()
    future["version"] = GRAPH_VERSION + 1
    with pytest.raises(KnowledgeGraphError, match=f"declares version {GRAPH_VERSION + 1}"):
        _load(future, node_ids)

    other_document = _graph_document()
    other_document["document"] = "roleward.knowledge-seed"
    with pytest.raises(KnowledgeGraphError, match="cannot load as the reviewed graph"):
        _load(other_document, node_ids)

    other_seed = _graph_document()
    other_seed["seed_version"] = SEED_VERSION + 1
    with pytest.raises(KnowledgeGraphError, match="re-author or re-review"):
        _load(other_seed, node_ids)

    unknown_status = _graph_document()
    unknown_status["review_status"] = "approved"
    with pytest.raises(KnowledgeGraphError, match="not in the review vocabulary"):
        _load(unknown_status, node_ids)

    extra_key = _graph_document()
    extra_key["owner_id"] = "profile:0190fixture"
    with pytest.raises(KnowledgeGraphError, match="unknown"):
        _load(extra_key, node_ids)


def test_the_manifest_pins_the_document_bytes_and_counts(graph: KnowledgeGraph) -> None:
    """The reviewed manifest hashes the committed bytes and records the counts the graph holds."""
    parsed: object = json.loads(MANIFEST_PATH.read_bytes())
    assert isinstance(parsed, dict)
    manifest = cast(dict[str, object], parsed)
    assert set(manifest) == MANIFEST_KEYS
    assert manifest["document"] == "roleward.knowledge-graph-manifest"
    assert manifest["version"] == 1
    assert manifest["graph_file"] == GRAPH_FILENAME
    assert manifest["sha256"] == hashlib.sha256(_graph_bytes()).hexdigest()
    assert manifest["bytes"] == len(_graph_bytes())
    assert manifest["seed_version"] == graph.seed_version
    assert manifest["seed_sha256"] == hashlib.sha256(SEED_PATH.read_bytes()).hexdigest()

    created_at = manifest["created_at"]
    assert isinstance(created_at, str) and RFC3339_WITH_OFFSET.match(created_at)

    counts = cast(dict[str, object], manifest["counts"])
    by_type = cast(dict[str, int], counts["by_type"])
    by_basis = cast(dict[str, int], counts["by_basis"])
    assert counts["edges"] == len(graph.edges)
    # The manifest is the pinned record, so it must agree with the loader rather than with itself.
    assert by_type == {
        relation.value: len(graph.edges_of(relation))
        for relation in RelationType
        if graph.edges_of(relation)
    }
    assert by_basis == {
        basis.value: sum(1 for edge in graph.edges if edge.basis is basis)
        for basis in RelationBasis
        if any(edge.basis is basis for edge in graph.edges)
    }
    # The flattened count map the loader offers says the same thing under its own keys.
    flattened = graph.counts()
    assert flattened["edges"] == counts["edges"]
    for relation_name, relation_count in by_type.items():
        assert flattened[f"by_type.{relation_name}"] == relation_count
    for basis_name, basis_count in by_basis.items():
        assert flattened[f"by_basis.{basis_name}"] == basis_count

    notes = manifest["notes"]
    assert isinstance(notes, str)
    assert "not_covered" in notes and "pedagogical_inference" in notes


def test_the_seed_bytes_are_unchanged() -> None:
    """The frozen seed is exactly the document this graph was authored and reviewed against."""
    assert SEED_FILENAME == f"knowledge_seed.v{SEED_VERSION}.json"
    assert (
        hashlib.sha256(SEED_PATH.read_bytes()).hexdigest()
        == "c3675432903fdcdbf978a36e5be930f01571d9651b90f184a6702da59f379b27"
    )


def test_every_seeded_domain_carries_at_least_six_edges(graph: KnowledgeGraph) -> None:
    """Each LKRES §10 domain has reviewed structure, and both subgraphs reach their floors."""
    domains = {entry.id: entry.domain for entry in load_committed_seed().entries}
    assert tuple(sorted(set(domains.values()))) == tuple(sorted(EXPECTED_DOMAINS))

    per_domain = {slug: 0 for slug in EXPECTED_DOMAINS}
    for edge in graph.edges:
        per_domain[domains[edge.from_id]] += 1
    for slug, count in per_domain.items():
        assert count >= MIN_EDGES_PER_DOMAIN, f"{slug} has {count} edges"

    assert len(graph.edges) >= MIN_EDGES
    assert len(graph.edges_of(RelationType.HAS_PREREQUISITE)) >= MIN_PREREQUISITE_EDGES
    assert len(graph.edges_of(RelationType.IS_SPECIALISATION_OF)) >= MIN_SPECIALISATION_EDGES

    # At least three prerequisite chains run to length three: a chain is three or more edges, so
    # three nodes depend on one another in sequence rather than only in pairs.
    assert len(_chains(graph, MIN_CHAIN_LENGTH)) >= 3


def _chains(graph: KnowledgeGraph, length: int) -> tuple[tuple[str, ...], ...]:
    """Enumerate the prerequisite chains that reach a given hop count.

    Args:
        graph: Loaded graph whose prerequisite subgraph is walked.
        length: Minimum number of consecutive prerequisite hops a chain must contain.

    Returns:
        Every longest-first chain of exactly `length` hops, as the node identifiers it visits. The
        document is acyclic (the contract validator proves it), so the walk terminates without a
        visited set beyond the current path.
    """
    successors: dict[str, tuple[str, ...]] = {}
    for edge in graph.edges_of(RelationType.HAS_PREREQUISITE):
        successors[edge.from_id] = successors.get(edge.from_id, ()) + (edge.to_id,)

    chains: list[tuple[str, ...]] = []

    def walk(path: tuple[str, ...]) -> None:
        """Extend one chain depth-first, recording it once it reaches the required hop count."""
        if len(path) - 1 >= length:
            chains.append(path)
            return
        for successor in sorted(successors.get(path[-1], ())):
            walk((*path, successor))

    for start in sorted(successors):
        walk((start,))
    return tuple(chains)


def test_prerequisite_orientation_puts_the_dependent_first(graph: KnowledgeGraph) -> None:
    """`A HAS_PREREQUISITE B` stores the dependent as `from_id`, exactly as IDD §3.3 states."""
    # The IDD's own worked pair: API idempotency depends on concurrency fundamentals.
    dependent = "skill:api-idempotency"
    prerequisite = "skill:concurrency-fundamentals"
    stored = [
        edge
        for edge in graph.edges_of(RelationType.HAS_PREREQUISITE)
        if {edge.from_id, edge.to_id} == {dependent, prerequisite}
    ]
    assert stored, "the reviewed graph must carry the card's worked prerequisite example"
    edge = stored[0]
    assert edge.from_id == dependent
    assert edge.to_id == prerequisite
    assert prerequisite in graph.prerequisites_of(dependent)
    assert dependent in graph.dependants_of(prerequisite)
    assert dependent not in graph.prerequisites_of(prerequisite)
    assert prerequisite not in graph.dependants_of(dependent)

    # The navigation helpers answer only for their own relation type.
    assert graph.prerequisites_of("skill:not-in-the-seed") == ()
    assert graph.dependants_of("skill:not-in-the-seed") == ()
    specialisation = graph.specialisations_of("skill:constructor-injection")
    assert specialisation == ("skill:dependency-injection",)
    for edge in graph.edges:
        assert isinstance(edge, GraphEdge)
