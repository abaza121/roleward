"""Graph-change validation: endpoint kinds, versions, scope and cycles, without a write (I1.14).

The I1.14 acceptance items proven here, in the order the card states them.

1. **Atomic refusal.** A type-invalid endpoint, a missing or foreign one, a stale graph or endpoint
   version, a hard prerequisite or specialisation cycle, and a private-to-shared write each reject
   the whole change set with the package's typed error. Every refusal runs against a mutable
   stand-in for the stored graph, and the test asserts the store — graph version, existing edges,
   visible records and expected versions — is value-identical afterwards.
2. **The four F-03 edge families.** `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS` and `CONTRADICTS`
   validate only with correctly typed visible endpoints: the claim on the end IDD §3.3 gives it, a
   skill or evidence record on the other end, `ABOUT_SKILL` pointing at the skill the claim names,
   and evidence whose direction and subject match the claim. Their v1 counterparts still refuse the
   claim endpoint, so the grammar is a version-2 event and not a widening.
3. **Related and transfer semantics.** `RELATED_TO` and `TRANSFERABLE_TO` cycles stay legal, a
   transfer still requires its condition, and neither ever counts as competency evidence.
4. **Purity.** Validating an accepted change set opens no file, opens no socket and calls no model;
   the recording is proved by a positive control in the same test.
5. **Versioning.** `schema/v2/RelationV2.json` publishes the claim endpoint pattern at contract
   version 2 beside a byte-frozen v1 `Relation.json` that still refuses it.

Every identifier, label and version here is synthetic and deterministic, and the suite stays
offline: the session-wide network guard in `conftest.py` is never relaxed.
"""

from __future__ import annotations

import copy
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final, cast

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import ids, schema_manifest
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.evidence import EvidenceClaimDirection
from roleward.engine.contracts.knowledge import (
    ENDPOINT_KIND_PREFIXES_V2,
    UNDEFINED_ENDPOINT_KINDS,
    UNDEFINED_ENDPOINT_KINDS_V2,
    UNREPRESENTABLE_RELATIONS,
    ContractValidationError,
    EndpointKind,
    GraphRelation,
    KnowledgeStatus,
    Relation,
    RelationBasis,
    RelationV2,
    supports_competency_claim,
    validate_relation_graph,
)
from roleward.engine.contracts.scope import Scope
from roleward.engine.runtime.graph_changes import (
    EVIDENCE_RELATION_DIRECTIONS,
    PRIVATE_RECORD_KINDS,
    EndpointVisibility,
    GraphChangeRequest,
    GraphTarget,
    ReviewReason,
    VisibleEndpoint,
    validate_graph_changes,
)

# --- Synthetic identifiers ---------------------------------------------------------------------

JOURNEY_ID: Final[str] = "journey:0190f3a0-0000-7000-8000-0000000000a0"
PROFILE_ID: Final[str] = "profile:0190f3a0-0000-7000-8000-0000000000a1"
CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-0000000000a2"
EVIDENCE_ID: Final[str] = "evidence:0190f3a0-0000-7000-8000-0000000000a3"
OTHER_CLAIM_ID: Final[str] = "claim:0190f3a0-0000-7000-8000-0000000000a4"
OTHER_EVIDENCE_ID: Final[str] = "evidence:0190f3a0-0000-7000-8000-0000000000a5"
SOURCE_ID: Final[str] = "source:0190f3a0-0000-7000-8000-0000000000a6"
EXPERIENCE_ID: Final[str] = "experience:0190f3a0-0000-7000-8000-0000000000a7"
REQUIREMENT_ID: Final[str] = "requirement:0190f3a0-0000-7000-8000-0000000000a9"

SKILL_ID: Final[str] = "skill:api-idempotency"
OTHER_SKILL_ID: Final[str] = "skill:concurrency-fundamentals"
CONCEPT_ID: Final[str] = "concept:dependency-injection"
TECHNOLOGY_ID: Final[str] = "technology:http"

#: Owner the synthetic calls run as.
OWNER_ID: Final[str] = "owner-graph-01"

#: Owner another journey's records belong to; a refusal must never echo it.
FOREIGN_OWNER_ID: Final[str] = "owner-graph-02"

#: Graph version the synthetic store holds and the caller expects.
GRAPH_VERSION: Final[int] = 7

#: Audit events that would prove an effect outside this process's memory.
EFFECT_EVENTS: Final[frozenset[str]] = frozenset(
    {"open", "socket.connect", "socket.bind", "socket.getaddrinfo", "socket.gethostbyname"}
)


# --- Synthetic records -------------------------------------------------------------------------


def _scope(owner_id: str = OWNER_ID) -> Scope:
    """Build the synthetic authorisation scope one call runs under.

    Args:
        owner_id: Owner the call is authenticated as; the default is this suite's owner.

    Returns:
        An owner-and-journey scope, so a journey-bound record is inside the caller's scope.
    """
    return Scope(owner_id=owner_id, journey_id=JOURNEY_ID)


def _shared(identifier: str, version: int = 3) -> VisibleEndpoint:
    """Build one shared canonical endpoint record.

    Args:
        identifier: Canonical D-04 identifier of the record.
        version: Graph version of the record as the application read it.

    Returns:
        A shared endpoint with no owner scope.
    """
    return VisibleEndpoint(
        id=identifier,
        visibility=EndpointVisibility.SHARED,
        version=version,
        scope=None,
    )


def _private_claim(
    identifier: str = CLAIM_ID,
    skill_id: str = SKILL_ID,
    version: int = 1,
    owner_id: str = OWNER_ID,
) -> VisibleEndpoint:
    """Build one private competency claim endpoint with the skill it is about.

    Args:
        identifier: `claim:<uuid7>` identifier of the claim.
        skill_id: Canonical skill the claim is about.
        version: Record version the application read.
        owner_id: Owner the claim belongs to.

    Returns:
        A private endpoint carrying the claim's skill link.
    """
    return VisibleEndpoint(
        id=identifier,
        visibility=EndpointVisibility.PRIVATE,
        version=version,
        scope=_scope(owner_id),
        skill_id=skill_id,
    )


def _private_evidence(
    identifier: str = EVIDENCE_ID,
    skill_id: str = SKILL_ID,
    direction: EvidenceClaimDirection | None = EvidenceClaimDirection.SUPPORTS,
    version: int = 2,
) -> VisibleEndpoint:
    """Build one private evidence endpoint with its direction and subject.

    Args:
        identifier: `evidence:<uuid7>` identifier of the record.
        skill_id: Canonical skill the evidence is about.
        direction: Whether the evidence argues for or against a claim; `None` states none.
        version: Record version the application read.

    Returns:
        A private endpoint carrying the evidence relevance facts.
    """
    return VisibleEndpoint(
        id=identifier,
        visibility=EndpointVisibility.PRIVATE,
        version=version,
        scope=_scope(),
        skill_id=skill_id,
        evidence_direction=direction,
    )


def _default_visible() -> dict[str, VisibleEndpoint]:
    """Return the endpoint records the synthetic store makes visible.

    Returns:
        Shared canonical records plus this journey's profile, claims and evidence, keyed by
        identifier. Two claims and two evidence records exist so a mismatched pairing can be built
        without inventing an endpoint the store never held.
    """
    return {
        PROFILE_ID: VisibleEndpoint(
            id=PROFILE_ID,
            visibility=EndpointVisibility.PRIVATE,
            version=4,
            scope=_scope(),
        ),
        CLAIM_ID: _private_claim(),
        OTHER_CLAIM_ID: _private_claim(OTHER_CLAIM_ID, OTHER_SKILL_ID),
        EVIDENCE_ID: _private_evidence(),
        OTHER_EVIDENCE_ID: _private_evidence(
            OTHER_EVIDENCE_ID, OTHER_SKILL_ID, EvidenceClaimDirection.CONTRADICTS
        ),
        SOURCE_ID: VisibleEndpoint(
            id=SOURCE_ID,
            visibility=EndpointVisibility.PRIVATE,
            version=1,
            scope=_scope(),
        ),
        EXPERIENCE_ID: VisibleEndpoint(
            id=EXPERIENCE_ID,
            visibility=EndpointVisibility.PRIVATE,
            version=1,
            scope=_scope(),
        ),
        REQUIREMENT_ID: VisibleEndpoint(
            id=REQUIREMENT_ID,
            visibility=EndpointVisibility.PRIVATE,
            version=1,
            scope=_scope(),
        ),
        SKILL_ID: _shared(SKILL_ID),
        OTHER_SKILL_ID: _shared(OTHER_SKILL_ID),
        CONCEPT_ID: _shared(CONCEPT_ID),
        TECHNOLOGY_ID: _shared(TECHNOLOGY_ID),
    }


@dataclass(slots=True)
class _GraphStore:
    """Mutable stand-in for the stored graph, used to prove a refusal changes nothing.

    The validator receives these containers by reference, so a record, an edge or the graph version
    it changed would be visible as a difference from the deep copy a test takes first. The fields
    are deliberately mutable: a frozen stand-in would make the atomicity assertion vacuous.

    Attributes:
        graph_version: Current committed graph version.
        relations: Edges already committed and visible to the caller.
        visible: Endpoint records the caller read, keyed by identifier.
        expected_versions: Endpoint version the caller read, keyed by identifier.
    """

    graph_version: int = GRAPH_VERSION
    relations: list[GraphRelation] = field(default_factory=list[GraphRelation])
    visible: dict[str, VisibleEndpoint] = field(default_factory=_default_visible)
    expected_versions: dict[str, int] = field(
        default_factory=lambda: {
            endpoint_id: endpoint.version for endpoint_id, endpoint in _default_visible().items()
        }
    )


def _relation(
    relation_type: RelationType,
    from_id: str,
    to_id: str,
    basis: RelationBasis = RelationBasis.EXPLICIT,
    condition: str | None = None,
    status: KnowledgeStatus = KnowledgeStatus.PROPOSED,
) -> RelationV2:
    """Build one synthetic version-2 edge in the IDD §3.3 direction.

    Args:
        relation_type: Closed relation vocabulary member.
        from_id: Identifier of the node the relation is stated about.
        to_id: Identifier of the node the relation points at.
        basis: Whether a source states the edge or the engine inferred it.
        condition: Optional qualifier; required for `TRANSFERABLE_TO`.
        status: Review lifecycle of the edge.

    Returns:
        A valid v2 edge carrying synthetic identifiers only.
    """
    return RelationV2(
        type=relation_type,
        from_id=from_id,
        to_id=to_id,
        basis=basis,
        condition=condition,
        status=status,
    )


def _request(
    store: _GraphStore,
    *relations: RelationV2,
    target: GraphTarget = GraphTarget.PRIVATE_PARTITION,
    scope: Scope | None = None,
    expected_graph_version: int | None = None,
    current_graph_version: int | None = None,
    visible: Mapping[str, VisibleEndpoint] | None = None,
    expected_versions: Mapping[str, int] | None = None,
) -> GraphChangeRequest:
    """Build one change request over a store, defaulting to an admissible change.

    Args:
        store: Stored-graph stand-in supplying the current version and the existing edges.
        relations: Proposed version-2 edges.
        target: Partition the change writes.
        scope: Caller scope; defaults to this journey's owner.
        expected_graph_version: Version the caller read; defaults to the store's version.
        current_graph_version: Version the store holds; defaults to the store's version.
        visible: Visible endpoint records; defaults to the store's own mapping, by reference.
        expected_versions: Endpoint versions the caller read; defaults to the store's mapping.

    Returns:
        A change request that shares the store's containers, so a mutation would be detectable.
    """
    return GraphChangeRequest(
        scope=_scope() if scope is None else scope,
        target=target,
        expected_graph_version=(
            store.graph_version if expected_graph_version is None else expected_graph_version
        ),
        current_graph_version=(
            store.graph_version if current_graph_version is None else current_graph_version
        ),
        visible=store.visible if visible is None else visible,
        expected_versions=(
            store.expected_versions if expected_versions is None else expected_versions
        ),
        relations=relations,
        existing_relations=store.relations,
    )


def _claim_edges() -> tuple[RelationV2, ...]:
    """Return the four F-03 edge families as one admissible change set.

    Returns:
        `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS` and `CONTRADICTS`, each with the claim on the
        end IDD §3.3 gives it and a visible, correctly typed counterpart.
    """
    return (
        _relation(RelationType.CLAIMS_COMPETENCY, PROFILE_ID, CLAIM_ID),
        _relation(RelationType.ABOUT_SKILL, CLAIM_ID, SKILL_ID),
        _relation(RelationType.SUPPORTS, EVIDENCE_ID, CLAIM_ID),
        _relation(RelationType.CONTRADICTS, OTHER_EVIDENCE_ID, OTHER_CLAIM_ID),
    )


# --- The four F-03 edge families ----------------------------------------------------------------


def test_the_four_claim_edge_families_validate_together() -> None:
    """All four F-03 rows validate in one change set with typed, visible endpoints."""
    store = _GraphStore()

    decision = validate_graph_changes(_request(store, *_claim_edges()))

    assert len(decision.accepted) == 4
    assert decision.review_required == ()
    assert decision.graph_version == GRAPH_VERSION
    assert {edge.type for edge in decision.accepted} == {
        RelationType.CLAIMS_COMPETENCY,
        RelationType.ABOUT_SKILL,
        RelationType.SUPPORTS,
        RelationType.CONTRADICTS,
    }
    assert ids.is_claim_id(decision.accepted[0].to_id)


@pytest.mark.parametrize(
    "relation",
    [
        pytest.param(
            _relation(RelationType.CLAIMS_COMPETENCY, SKILL_ID, CLAIM_ID),
            id="claims-competency-from-a-skill",
        ),
        pytest.param(
            _relation(RelationType.CLAIMS_COMPETENCY, PROFILE_ID, SKILL_ID),
            id="claims-competency-into-a-skill",
        ),
        pytest.param(
            _relation(RelationType.ABOUT_SKILL, SKILL_ID, CLAIM_ID),
            id="about-skill-reversed",
        ),
        pytest.param(
            _relation(RelationType.SUPPORTS, CLAIM_ID, EVIDENCE_ID),
            id="supports-reversed",
        ),
        pytest.param(
            _relation(RelationType.CONTRADICTS, EVIDENCE_ID, PROFILE_ID),
            id="contradicts-into-a-profile",
        ),
        pytest.param(
            _relation(RelationType.HAS_PREREQUISITE, CLAIM_ID, SKILL_ID),
            id="prerequisite-from-a-claim",
        ),
        pytest.param(
            _relation(RelationType.MAPS_TO_SKILL, REQUIREMENT_ID, CLAIM_ID),
            id="maps-to-skill-into-a-claim",
        ),
    ],
)
def test_a_claim_row_rejects_a_wrongly_typed_endpoint(relation: RelationV2) -> None:
    """A claim row whose endpoint kind contradicts IDD §3.3 is refused, naming the allowed pair."""
    store = _GraphStore()

    with pytest.raises(ContractValidationError, match="does not allow") as caught:
        validate_graph_changes(_request(store, relation))

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_about_skill_must_name_the_skill_the_claim_names() -> None:
    """`ABOUT_SKILL` is the skill being claimed, so a different skill is refused."""
    store = _GraphStore()

    with pytest.raises(ContractValidationError, match="skill the claim names") as caught:
        validate_graph_changes(
            _request(store, _relation(RelationType.ABOUT_SKILL, CLAIM_ID, OTHER_SKILL_ID))
        )

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_about_skill_needs_a_claim_that_states_its_skill() -> None:
    """A claim endpoint that names no skill cannot anchor `ABOUT_SKILL` and is refused."""
    store = _GraphStore()
    store.visible[CLAIM_ID] = VisibleEndpoint(
        id=CLAIM_ID,
        visibility=EndpointVisibility.PRIVATE,
        version=1,
        scope=_scope(),
    )

    with pytest.raises(ContractValidationError, match="names no skill") as caught:
        validate_graph_changes(
            _request(store, _relation(RelationType.ABOUT_SKILL, CLAIM_ID, SKILL_ID))
        )

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


@pytest.mark.parametrize(
    ("relation", "evidence", "message"),
    [
        pytest.param(
            _relation(RelationType.SUPPORTS, EVIDENCE_ID, CLAIM_ID),
            _private_evidence(direction=EvidenceClaimDirection.CONTRADICTS),
            "cannot carry contradicts evidence",
            id="supporting-edge-with-contradicting-evidence",
        ),
        pytest.param(
            _relation(RelationType.CONTRADICTS, EVIDENCE_ID, CLAIM_ID),
            _private_evidence(direction=EvidenceClaimDirection.SUPPORTS),
            "cannot carry supports evidence",
            id="contradicting-edge-with-supporting-evidence",
        ),
        pytest.param(
            _relation(RelationType.SUPPORTS, EVIDENCE_ID, CLAIM_ID),
            _private_evidence(direction=None),
            "states no direction",
            id="evidence-without-a-direction",
        ),
        pytest.param(
            _relation(RelationType.SUPPORTS, EVIDENCE_ID, CLAIM_ID),
            _private_evidence(skill_id=OTHER_SKILL_ID),
            "must be about the skill the claim names",
            id="evidence-about-another-skill",
        ),
    ],
)
def test_evidence_relevance_is_mandatory(
    relation: RelationV2, evidence: VisibleEndpoint, message: str
) -> None:
    """Evidence must argue the way the edge states and be about the claim's own skill."""
    store = _GraphStore()
    store.visible[evidence.id] = evidence

    with pytest.raises(ContractValidationError, match=message) as caught:
        validate_graph_changes(_request(store, relation))

    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_a_claim_endpoint_is_a_version_event_not_a_widened_v1_grammar() -> None:
    """V1 refuses the claim endpoint at every layer while the v2 edge and schema admit it."""
    with pytest.raises(ValidationError):
        Relation(
            type=RelationType.SUPPORTS,
            from_id=EVIDENCE_ID,
            to_id=CLAIM_ID,
            basis=RelationBasis.EXPLICIT,
            status=KnowledgeStatus.PROPOSED,
        )
    with pytest.raises(ContractValidationError, match="D-04 defines no identifier prefix"):
        validate_relation_graph(
            [
                Relation(
                    type=RelationType.SUPPORTS,
                    from_id=EVIDENCE_ID,
                    to_id=SOURCE_ID,
                    basis=RelationBasis.EXPLICIT,
                    status=KnowledgeStatus.PROPOSED,
                )
            ],
            {EVIDENCE_ID, SOURCE_ID},
        )
    assert UNDEFINED_ENDPOINT_KINDS == {EndpointKind.COMPETENCY_CLAIM}
    assert set(UNREPRESENTABLE_RELATIONS) == {
        RelationType.CLAIMS_COMPETENCY,
        RelationType.ABOUT_SKILL,
        RelationType.SUPPORTS,
        RelationType.CONTRADICTS,
    }
    # The same row that v1 calls unrepresentable validates at version 2, so the gap is closed by
    # the version event and not by weakening the frozen table.
    validate_relation_graph(
        [_relation(RelationType.SUPPORTS, EVIDENCE_ID, CLAIM_ID)], {EVIDENCE_ID, CLAIM_ID}
    )
    assert UNDEFINED_ENDPOINT_KINDS_V2 == frozenset()
    assert set(ENDPOINT_KIND_PREFIXES_V2) == set(EndpointKind)


# --- Related and transfer edges -----------------------------------------------------------------


def test_related_and_transfer_edges_keep_their_own_semantics() -> None:
    """Cycles are legal for related and transfer edges, which stay advisory and never evidence."""
    store = _GraphStore()
    condition = "Only while the target role is backend-focused"
    relations = (
        _relation(RelationType.RELATED_TO, SKILL_ID, OTHER_SKILL_ID),
        _relation(RelationType.RELATED_TO, OTHER_SKILL_ID, SKILL_ID),
        _relation(RelationType.TRANSFERABLE_TO, SKILL_ID, OTHER_SKILL_ID, condition=condition),
        _relation(RelationType.TRANSFERABLE_TO, OTHER_SKILL_ID, SKILL_ID, condition=condition),
    )

    decision = validate_graph_changes(_request(store, *relations))

    assert decision.accepted == relations
    for relation in relations:
        assert not supports_competency_claim(relation)


def test_a_transfer_without_its_condition_is_not_representable() -> None:
    """IDD §3.3 makes a transfer's condition mandatory, so the edge model refuses one without it."""
    with pytest.raises(ValidationError, match="TRANSFERABLE_TO requires a condition"):
        _relation(RelationType.TRANSFERABLE_TO, SKILL_ID, OTHER_SKILL_ID)


def test_a_related_edge_carries_no_condition() -> None:
    """No specification gives `RELATED_TO` a condition, so one is refused rather than stored."""
    with pytest.raises(ValidationError, match="carries no condition"):
        _relation(
            RelationType.RELATED_TO,
            SKILL_ID,
            OTHER_SKILL_ID,
            condition="Relatedness is not conditioned",
        )


# --- Refusals, each proved atomic ---------------------------------------------------------------


def _wrong_kind(store: _GraphStore) -> GraphChangeRequest:
    """Return a request whose claim edge puts a skill where the claim belongs."""
    return _request(store, _relation(RelationType.CLAIMS_COMPETENCY, SKILL_ID, CLAIM_ID))


def _unseen_endpoint(store: _GraphStore) -> GraphChangeRequest:
    """Return a request referencing an evidence record the caller never read."""
    unknown = "evidence:0190f3a0-0000-7000-8000-0000000000b0"
    return _request(store, _relation(RelationType.SUPPORTS, unknown, CLAIM_ID))


def _foreign_endpoint(store: _GraphStore) -> GraphChangeRequest:
    """Return a request whose claim belongs to another owner's scope."""
    store.visible[CLAIM_ID] = _private_claim(owner_id=FOREIGN_OWNER_ID)
    return _request(store, _relation(RelationType.ABOUT_SKILL, CLAIM_ID, SKILL_ID))


def _stale_graph(store: _GraphStore) -> GraphChangeRequest:
    """Return a request built on the graph version before the current one."""
    return _request(store, *_claim_edges(), expected_graph_version=GRAPH_VERSION - 1)


def _future_graph(store: _GraphStore) -> GraphChangeRequest:
    """Return a request whose expected graph version is ahead of the store."""
    return _request(store, *_claim_edges(), expected_graph_version=GRAPH_VERSION + 1)


def _stale_endpoint(store: _GraphStore) -> GraphChangeRequest:
    """Return a request that read the claim one version before the store's record."""
    store.expected_versions[CLAIM_ID] = store.visible[CLAIM_ID].version - 1
    return _request(store, _relation(RelationType.ABOUT_SKILL, CLAIM_ID, SKILL_ID))


def _unstated_endpoint_version(store: _GraphStore) -> GraphChangeRequest:
    """Return a request that names an endpoint without the version it read."""
    store.expected_versions.pop(CLAIM_ID)
    return _request(store, _relation(RelationType.ABOUT_SKILL, CLAIM_ID, SKILL_ID))


def _prerequisite_cycle(store: _GraphStore) -> GraphChangeRequest:
    """Return a request that closes a hard prerequisite cycle through an existing edge."""
    store.relations.append(_relation(RelationType.HAS_PREREQUISITE, SKILL_ID, OTHER_SKILL_ID))
    return _request(store, _relation(RelationType.HAS_PREREQUISITE, OTHER_SKILL_ID, SKILL_ID))


def _specialisation_cycle(store: _GraphStore) -> GraphChangeRequest:
    """Return a request that closes a specialisation cycle inside the change set itself."""
    return _request(
        store,
        _relation(RelationType.IS_SPECIALISATION_OF, SKILL_ID, OTHER_SKILL_ID),
        _relation(RelationType.IS_SPECIALISATION_OF, OTHER_SKILL_ID, SKILL_ID),
    )


def _private_into_shared(store: _GraphStore) -> GraphChangeRequest:
    """Return a shared-catalog change that would store the learner's own claim as shared."""
    return _request(store, *_claim_edges(), target=GraphTarget.SHARED_CATALOG)


def _shared_claim(store: _GraphStore) -> GraphChangeRequest:
    """Return a change presenting a person-scoped claim as a shared graph record."""
    store.visible[CLAIM_ID] = VisibleEndpoint(
        id=CLAIM_ID,
        visibility=EndpointVisibility.SHARED,
        version=1,
        scope=None,
        skill_id=SKILL_ID,
    )
    return _request(store, _relation(RelationType.ABOUT_SKILL, CLAIM_ID, SKILL_ID))


def _duplicate_edge(store: _GraphStore) -> GraphChangeRequest:
    """Return a request that re-proposes an edge the graph already holds."""
    store.relations.append(_relation(RelationType.RELATED_TO, SKILL_ID, CONCEPT_ID))
    return _request(store, _relation(RelationType.RELATED_TO, SKILL_ID, CONCEPT_ID))


@pytest.mark.parametrize(
    ("build", "code"),
    [
        pytest.param(_wrong_kind, ErrorCode.INVALID_DOCUMENT, id="wrongly-typed-endpoint"),
        pytest.param(_unseen_endpoint, ErrorCode.UNKNOWN_REFERENCE, id="unseen-endpoint"),
        pytest.param(_foreign_endpoint, ErrorCode.ACCESS_DENIED, id="foreign-scope-endpoint"),
        pytest.param(_stale_graph, ErrorCode.STALE_VERSION, id="stale-graph-version"),
        pytest.param(_future_graph, ErrorCode.INVALID_DOCUMENT, id="future-graph-version"),
        pytest.param(_stale_endpoint, ErrorCode.STALE_VERSION, id="stale-endpoint-version"),
        pytest.param(
            _unstated_endpoint_version,
            ErrorCode.INVALID_DOCUMENT,
            id="unstated-endpoint-version",
        ),
        pytest.param(_prerequisite_cycle, ErrorCode.INVALID_DOCUMENT, id="prerequisite-cycle"),
        pytest.param(_specialisation_cycle, ErrorCode.INVALID_DOCUMENT, id="specialisation-cycle"),
        pytest.param(_private_into_shared, ErrorCode.POLICY_REJECTED, id="private-to-shared"),
        pytest.param(_shared_claim, ErrorCode.INVALID_DOCUMENT, id="claim-presented-as-shared"),
        pytest.param(_duplicate_edge, ErrorCode.INVALID_DOCUMENT, id="duplicate-canonical-edge"),
    ],
)
def test_every_refusal_is_atomic_and_leaves_the_graph_unchanged(
    build: Callable[[_GraphStore], GraphChangeRequest], code: ErrorCode
) -> None:
    """A refused change returns nothing and changes no record, edge or graph version."""
    store = _GraphStore()
    request = build(store)
    # The snapshot is taken after the case built its condition, so it is the state validation sees.
    snapshot = copy.deepcopy(store)

    with pytest.raises(ContractValidationError) as caught:
        validate_graph_changes(request)

    assert caught.value.code is code
    assert store == snapshot
    assert request.current_graph_version == store.graph_version


def test_a_refusal_names_no_other_actors_identifier() -> None:
    """A scope refusal never echoes the owner or record another actor owns."""
    store = _GraphStore()

    with pytest.raises(ContractValidationError) as caught:
        validate_graph_changes(_foreign_endpoint(store))

    message = str(caught.value)
    assert FOREIGN_OWNER_ID not in message
    assert CLAIM_ID not in message
    assert JOURNEY_ID not in message


# --- Review routing -----------------------------------------------------------------------------


def test_an_inferred_hard_edge_and_inferred_evidence_are_routed_to_review() -> None:
    """An inferred hard prerequisite or claim-evidence edge is validated but needs review."""
    store = _GraphStore()
    inferred_prerequisite = _relation(
        RelationType.HAS_PREREQUISITE,
        SKILL_ID,
        CONCEPT_ID,
        basis=RelationBasis.INFERRED,
    )
    inferred_evidence = _relation(
        RelationType.SUPPORTS,
        EVIDENCE_ID,
        CLAIM_ID,
        basis=RelationBasis.INFERRED,
    )
    explicit_evidence = _relation(RelationType.CONTRADICTS, OTHER_EVIDENCE_ID, OTHER_CLAIM_ID)
    advisory_transfer = _relation(
        RelationType.TRANSFERABLE_TO,
        SKILL_ID,
        OTHER_SKILL_ID,
        basis=RelationBasis.INFERRED,
        condition="Only between similar backend roles",
    )

    decision = validate_graph_changes(
        _request(
            store,
            inferred_prerequisite,
            inferred_evidence,
            explicit_evidence,
            advisory_transfer,
        )
    )

    assert decision.accepted == (explicit_evidence, advisory_transfer)
    assert [(entry.relation, entry.reason) for entry in decision.review_required] == [
        (inferred_prerequisite, ReviewReason.INFERRED_HARD_PREREQUISITE),
        (inferred_evidence, ReviewReason.INFERRED_COMPETENCY_EVIDENCE),
    ]


def test_the_decision_holds_every_proposed_edge_once() -> None:
    """Accepted and review-required edges together cover the submission without a silent drop."""
    store = _GraphStore()
    relations = (
        _relation(RelationType.RELATED_TO, SKILL_ID, CONCEPT_ID),
        _relation(
            RelationType.HAS_PREREQUISITE,
            SKILL_ID,
            CONCEPT_ID,
            basis=RelationBasis.INFERRED,
        ),
    )

    decision = validate_graph_changes(_request(store, *relations))

    reviewed = tuple(entry.relation for entry in decision.review_required)
    assert decision.accepted + reviewed == relations
    assert decision.graph_version == GRAPH_VERSION


# --- Purity ------------------------------------------------------------------------------------


class _EffectRecorder:
    """Record the audit events that would prove a file or socket effect.

    CPython raises an `open` event for every `io.open` and a `socket.*` event around each socket
    call, so the recorder sees an effect whatever route reached it. It is inert until `start()` and
    again after `stop()`, which keeps a process-wide hook from observing the rest of the suite: an
    audit hook cannot be removed once installed.
    """

    def __init__(self) -> None:
        """Create an inert recorder with no recorded events."""
        self.events: list[tuple[str, str]] = []
        self._active = False
        self._installed = False

    def install(self) -> _EffectRecorder:
        """Install this recorder as an audit hook, at most once per process.

        Returns:
            This recorder, so a test can read what it collected.
        """
        if not self._installed:
            sys.addaudithook(self._observe)
            self._installed = True
        return self

    def start(self) -> None:
        """Begin recording, discarding anything recorded earlier."""
        self.events.clear()
        self._active = True

    def stop(self) -> None:
        """Stop recording, leaving the collected events for the test to inspect."""
        self._active = False

    def _observe(self, event: str, args: tuple[object, ...]) -> None:
        """Audit callback: remember one effect event and a printable first argument.

        Args:
            event: Audit event name; only `EFFECT_EVENTS` are recorded.
            args: Event arguments; the first is stringified when it is text or bytes, so a path and
                a socket address both read the same way. The hook must never raise into the call it
                observes, so nothing here validates or decodes beyond `utf-8`.
        """
        if not self._active or event not in EFFECT_EVENTS:
            return
        raw = args[0] if args else ""
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        self.events.append((event, raw if isinstance(raw, str) else type(raw).__name__))


#: The one recorder for the session: an audit hook cannot be uninstalled, so there is one.
RECORDER: Final[_EffectRecorder] = _EffectRecorder()


def test_validating_an_accepted_change_opens_no_file_and_no_socket(tmp_path: Path) -> None:
    """Validation is in-memory: no read, no write, no socket, while a positive control proves it."""
    store = _GraphStore()

    recorder = RECORDER.install()
    recorder.start()
    try:
        control = tmp_path / "control.txt"
        control.write_text("positive control", encoding="utf-8")
        control.read_text(encoding="utf-8")
        decision = validate_graph_changes(_request(store, *_claim_edges()))
    finally:
        recorder.stop()

    # The positive control: the recorder really does see a file this test opened itself.
    assert [event for event, _ in recorder.events if event == "open"]
    assert len(decision.accepted) == 4
    assert [event for event, _ in recorder.events if event.startswith("socket.")] == []
    # The only opened path is the control file, so validation read and wrote nothing at all.
    assert {path for event, path in recorder.events if event == "open"} == {str(control)}


# --- The versioned schema and its frozen v1 neighbour -------------------------------------------


def _schema_text(version: str, name: str) -> dict[str, object]:
    """Parse one committed schema document of one contract version.

    Args:
        version: Schema directory name, `v1` or `v2`.
        name: File name inside that directory, for example `RelationV2.json`.

    Returns:
        The parsed JSON object.

    Raises:
        AssertionError: If the committed file is not a JSON object.
    """
    document: object = json.loads(
        (schema_manifest.SCHEMA_ROOT / version / name).read_text(encoding="utf-8")
    )
    assert isinstance(document, dict), f"{version}/{name} is not a JSON object"
    return cast("dict[str, object]", document)


def _json_object(value: object) -> dict[str, object] | None:
    """Narrow one parsed JSON value to a string-keyed mapping.

    Args:
        value: Parsed JSON value of unknown shape.

    Returns:
        The value when it is a JSON object, otherwise `None`; JSON object keys are strings by the
        grammar, so the cast restates the document shape rather than hiding a type error.
    """
    if not isinstance(value, dict):
        return None
    return cast("dict[str, object]", value)


def _identifier_patterns(property_schema: object) -> tuple[str, ...]:
    """Return every `pattern` an exported property declares, descending into its union branches.

    Args:
        property_schema: Exported property schema, possibly an `anyOf` union.

    Returns:
        One pattern per branch that declares one, in document order.
    """
    schema = _json_object(property_schema)
    assert schema is not None, "the exported property is not a schema object"
    patterns: list[str] = []
    alternatives = schema.get("anyOf")
    if isinstance(alternatives, list):
        for alternative in cast("list[object]", alternatives):
            patterns.extend(_identifier_patterns(alternative))
    declared = schema.get("pattern")
    if isinstance(declared, str):
        patterns.append(declared)
    return tuple(patterns)


def test_the_v2_relation_schema_publishes_the_claim_endpoint_beside_a_frozen_v1() -> None:
    """`RelationV2` declares version 2 and the claim pattern; `Relation` still refuses it."""
    v2 = _schema_text("v2", "RelationV2.json")
    assert v2.get("$schema") == schema_manifest.JSON_SCHEMA_DIALECT
    assert v2.get("additionalProperties") is False
    properties = _json_object(v2.get("properties"))
    assert properties is not None, "RelationV2.json declares no properties"
    version = _json_object(properties.get("schema_version"))
    assert version is not None and version.get("const") == 2
    for field_name in ("from_id", "to_id"):
        patterns = _identifier_patterns(properties.get(field_name))
        assert ids.CLAIM_ID_PATTERN in patterns
        assert any(pattern == ids.INSTANCE_ID_PATTERN for pattern in patterns)

    v1 = _schema_text("v1", "Relation.json")
    v1_properties = _json_object(v1.get("properties"))
    assert v1_properties is not None, "Relation.json declares no properties"
    v1_version = _json_object(v1_properties.get("schema_version"))
    assert v1_version is not None and v1_version.get("const") == 1
    assert ids.CLAIM_ID_PATTERN not in _identifier_patterns(v1_properties.get("from_id"))
    assert ids.CLAIM_ID_PATTERN not in _identifier_patterns(v1_properties.get("to_id"))


def test_the_v2_relation_schema_is_in_the_v2_manifest_and_the_v1_set_is_untouched() -> None:
    """The additive publication adds v2 files and moves no v1 contract into v2."""
    names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V2_SET.exports
    }
    assert names == {
        "CompetencyClaim.json",
        "ErrorCodeV2.json",
        "GapAnalysis.json",
        "RelationV2.json",
    }
    v1_names = {
        schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_V1_SET.exports
    }
    assert v1_names & names == set()
    assert "Relation.json" in v1_names
    assert schema_manifest.schema_sets_drift() == ()


# --- Request records and their own coherence ----------------------------------------------------


def test_private_record_kinds_are_the_person_scoped_row_of_the_idd_table() -> None:
    """The private kinds are exactly IDD §3.2's journey and user rows that can be endpoints."""
    assert PRIVATE_RECORD_KINDS == {
        EndpointKind.JOB_SNAPSHOT,
        EndpointKind.REQUIREMENT,
        EndpointKind.PROFILE,
        EndpointKind.EXPERIENCE,
        EndpointKind.COMPETENCY_CLAIM,
        EndpointKind.EVIDENCE,
        EndpointKind.EVALUATION,
        EndpointKind.ATTEMPT,
        EndpointKind.OBSERVATION,
    }
    assert EndpointKind.SKILL not in PRIVATE_RECORD_KINDS
    assert set(EVIDENCE_RELATION_DIRECTIONS) == {RelationType.SUPPORTS, RelationType.CONTRADICTS}


@pytest.mark.parametrize(
    "build",
    [
        pytest.param(
            lambda: VisibleEndpoint(
                id=CLAIM_ID,
                visibility=EndpointVisibility.SHARED,
                version=1,
                scope=_scope(),
                skill_id=SKILL_ID,
            ),
            id="shared-record-with-a-private-scope",
        ),
        pytest.param(
            lambda: VisibleEndpoint(
                id=CLAIM_ID,
                visibility=EndpointVisibility.PRIVATE,
                version=1,
                scope=None,
                skill_id=SKILL_ID,
            ),
            id="private-record-without-a-scope",
        ),
        pytest.param(
            lambda: VisibleEndpoint(
                id=SKILL_ID,
                visibility=EndpointVisibility.SHARED,
                version=0,
                scope=None,
            ),
            id="zero-version",
        ),
        pytest.param(
            lambda: VisibleEndpoint(
                id=SKILL_ID,
                visibility=EndpointVisibility.SHARED,
                version=1,
                scope=None,
                evidence_direction=EvidenceClaimDirection.SUPPORTS,
            ),
            id="direction-on-a-skill",
        ),
        pytest.param(
            lambda: VisibleEndpoint(
                id=PROFILE_ID,
                visibility=EndpointVisibility.PRIVATE,
                version=1,
                scope=_scope(),
                skill_id=SKILL_ID,
            ),
            id="skill-link-on-a-profile",
        ),
        pytest.param(
            lambda: VisibleEndpoint(
                id="plan:0190f3a0-0000-7000-8000-0000000000a8",
                visibility=EndpointVisibility.PRIVATE,
                version=1,
                scope=_scope(),
            ),
            id="identifier-that-is-not-an-endpoint",
        ),
    ],
)
def test_an_incoherent_visible_record_is_refused_where_it_is_built(
    build: Callable[[], VisibleEndpoint],
) -> None:
    """A supplied record whose own fields disagree fails at construction, not during validation."""
    with pytest.raises(ContractValidationError):
        build()


def test_a_change_request_must_name_a_positive_graph_version() -> None:
    """A graph version of zero is a defect, because versions count committed changes."""
    store = _GraphStore()

    with pytest.raises(ContractValidationError, match="positive integer"):
        _request(store, *_claim_edges(), current_graph_version=0)


def test_a_visible_mapping_must_be_keyed_by_its_own_records() -> None:
    """A lookup keyed by another identifier would return the wrong record for an edge."""
    store = _GraphStore()
    visible = {CLAIM_ID: _shared(SKILL_ID)}

    with pytest.raises(ContractValidationError, match="not the record's own"):
        _request(store, *_claim_edges(), visible=visible)


def test_the_supplied_containers_are_the_same_objects_a_mutation_would_change() -> None:
    """The atomicity tests are meaningful: the request shares the store's own containers."""
    store = _GraphStore()
    request = _request(store, *_claim_edges())

    assert request.visible is store.visible
    assert request.expected_versions is store.expected_versions
    assert isinstance(request.relations, Sequence)
    assert store.graph_version == request.current_graph_version
