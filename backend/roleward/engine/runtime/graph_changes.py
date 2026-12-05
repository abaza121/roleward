"""Validate one proposed graph change set before anything is written (I1.14).

Engine Spec §3.3 gives the canonical graph one change contract — proposed edges plus the graph
version the caller read — and Engine Spec §4.2 makes `validate_graph_changes` the operation that
turns it into "accept/reject/review reasons; no invalid commit". This module is that validator. It
is pure: it reads only the records the application already read under the caller's scope, and it
writes nothing — no node, no edge, no graph version, no index.

Three rules shape the module.

**One statement of the ontology.** Endpoint kinds, the IDD §3.3 direction table, duplicate canonical
keys and the strict-subgraph cycle rule are not restated here. `knowledge.validate_relation_graph`
owns them and this module calls it with the version-2 edge type, which is the only edge that can
carry the `claim:` endpoint v1 cannot. What is added here is exactly what a typed edge cannot know
on its own: whether its endpoints exist in the caller's scope, whether they are still at the version
the caller read, whether the write would put a person-scoped record into the shared catalog, and the
claim-side constraints IDD §3.3 states in words — `ABOUT_SKILL` names the skill the claim names, and
evidence is relevant to the claim it argues about.

**A refusal is whole.** IDD §3.5 step 5 and Engine Spec §3.3 forbid a partial write: "No partial
write is allowed within an accepted commit." A defect therefore raises the package's typed
`ContractValidationError`, and no subset of the change set is returned. A caller that can commit
something smaller submits a smaller change set, which is the recovery the Engine Spec names. The
successful result separates the edges that may be committed now from the ones that must be reviewed
first, because IDD §3.4 keeps an inferred hard prerequisite distinguishable from a hard one until a
reviewer approves it, and IDD §3.3 keeps inferred evidence from promoting a claim on its own.

**Scope is runtime-owned.** Plan §5 makes the authorisation scope the authenticated invocation's
property, so no payload field selects it. `VisibleEndpoint` therefore records the scope each private
record belongs to, and this validator refuses a change set whose private endpoint belongs to another
scope even when the application supplied it: the boundary immediately before a write is the right
place to catch a caller that read too widely.

Version 2 is not a second ontology. `RelationV2` is the same IDD §3.3 edge with the claim endpoint
grammar, so every row is representable here — `CLAIMS_COMPETENCY`, `ABOUT_SKILL`, `SUPPORTS` and
`CONTRADICTS` included — while `RELATED_TO` and `TRANSFERABLE_TO` keep their documented semantics: a
related or transfer edge may form a cycle, no transfer edge ever supports a claim, and a transfer
still requires its condition (enforced by the edge model itself).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Final

from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.envelope import RecordVersion
from roleward.engine.contracts.evidence import EvidenceClaimDirection
from roleward.engine.contracts.ids import SkillId
from roleward.engine.contracts.knowledge import (
    STRICT_RELATION_TYPES,
    ContractValidationError,
    EndpointKind,
    GraphEndpointId,
    GraphRelation,
    RelationBasis,
    RelationV2,
    graph_endpoint_kind,
    validate_relation_graph,
)
from roleward.engine.contracts.scope import Scope

#: Registered facade operation name this validator implements (Engine Spec §4.2).
VALIDATE_GRAPH_CHANGES: Final[str] = "validate_graph_changes"

#: Direction the evidence record must state for each claim-evidence row (IDD §3.3).
#:
#: The relation type and the record's own `claim_direction` are two statements of one fact, so they
#: must agree: an edge cannot turn evidence *against* a claim into evidence *for* it. It is data
#: rather than a branch per type so a reader sees both rows at once.
EVIDENCE_RELATION_DIRECTIONS: Final[Mapping[RelationType, EvidenceClaimDirection]] = (
    MappingProxyType(
        {
            RelationType.SUPPORTS: EvidenceClaimDirection.SUPPORTS,
            RelationType.CONTRADICTS: EvidenceClaimDirection.CONTRADICTS,
        }
    )
)

#: Relation types that state evidence for or against a competency claim (IDD §3.3).
#:
#: Both rows are evidence; only `SUPPORTS` may ever reach promotion (`COMPETENCY_EVIDENCE_RELATIONS`
#: is the narrower table I4 policy reads). The distinction matters for review below: an inferred
#: edge of either type is a hypothesis about evidence and must be reviewed.
CLAIM_EVIDENCE_RELATIONS: Final[frozenset[RelationType]] = frozenset(EVIDENCE_RELATION_DIRECTIONS)

#: Endpoint kinds IDD §3.2 gives a person-scoped initial visibility, so they can never be shared.
#:
#: The IDD §3.2 "Initial scope" column puts `JobSnapshot` and `Requirement` at journey visibility,
#: and `CandidateProfileVersion`, `Experience`, `CompetencyClaim`, `Evidence`, `Evaluation`,
#: `AssessmentAttempt` and `Observation` at user visibility. `LearningObjective`, `Resource` and
#: `Exercise` are "shared template or private instance", so they are absent: either visibility is
#: legitimate for them. `JobRole` and `RubricVersion` are shared-only but are no relation endpoint.
PRIVATE_RECORD_KINDS: Final[frozenset[EndpointKind]] = frozenset(
    {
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
)


class GraphTarget(StrEnum):
    """Which partition of the graph one change set writes (IDD §2 store table).

    Attributes:
        SHARED_CATALOG: The domain graph, which IDD §2 restricts to "Shared, approved public
            knowledge only".
        PRIVATE_PARTITION: The graph area that may reference private records, which IDD §2 allows
            to exist "inside a private partition" while forbidding it from turning a private
            observation into a shared node or edge.
    """

    SHARED_CATALOG = "shared_catalog"  # IDD §2 "Domain graph ... Shared, approved public only".
    PRIVATE_PARTITION = "private_partition"  # IDD §2 "inside a private partition".


class EndpointVisibility(StrEnum):
    """Visibility scope an endpoint record actually carries (IDD §3.2 "visibility scope").

    Attributes:
        SHARED: Approved shared knowledge every learner can read.
        PRIVATE: A person-scoped record owned by one owner and, usually, one journey.
    """

    SHARED = "shared"  # IDD §3.2 shared canonical knowledge.
    PRIVATE = "private"  # IDD §3.2 user- or journey-visibility records.


class ReviewReason(StrEnum):
    """Why one validated edge must be reviewed before it may act as a fact.

    Attributes:
        INFERRED_HARD_PREREQUISITE: An inferred `HAS_PREREQUISITE` or `IS_SPECIALISATION_OF` edge.
            IDD §3.4 requires a reviewer or an approved pedagogical policy to accept it as a
            planning heuristic before use, and Engine Spec §3.3 says the example edge "needs
            pedagogical review, not automatic publication as a hard dependency".
        INFERRED_COMPETENCY_EVIDENCE: An inferred `SUPPORTS` or `CONTRADICTS` edge. IDD §3.3 makes a
            claim "not an assessment" and IDD §5.1 keeps documented and assessed material apart, so
            the engine may not decide by itself that evidence argues about a claim.
    """

    INFERRED_HARD_PREREQUISITE = "inferred_hard_prerequisite"  # IDD §3.4; Engine Spec §3.3.
    INFERRED_COMPETENCY_EVIDENCE = "inferred_competency_evidence"  # IDD §3.3; IDD §5.1.


def _require_positive_version(field_name: str, version: object) -> None:
    """Refuse a value that is not a positive integer where a version belongs.

    Args:
        field_name: Field the value came from, so a rejection names it.
        version: Candidate value, typed `object` because this is the boundary that narrows it and
            because a caller can supply anything through an unvalidated data holder.

    Raises:
        ContractValidationError: If the value is not an `int` at least 1, or is a `bool`.
    """
    # `bool` is an `int` subclass, so `True` as a version would otherwise pass as 1.
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{field_name} must be a positive integer; versions count committed changes and never "
            "restart or regress (Engine Spec §3.4).",
        )


@dataclass(frozen=True, slots=True)
class VisibleEndpoint:
    """One graph endpoint record the application read under the caller's scope.

    The record carries identifiers, a version, a visibility and the two per-kind facts IDD §3.3's
    constraints need; it never carries payload text. Its kind is derived from the identifier rather
    than accepted as a field, so a caller cannot label a `claim:` record a `skill:` and slip past
    the IDD §3.3 table.

    Attributes:
        id: Endpoint identifier, a D-04 canonical or instance identifier or a version-2 `claim:` id.
        visibility: Visibility the record carries; a person-scoped kind can never be shared.
        version: Version the application read, positive; the graph change must state the same one.
        scope: Owner and journey a private record belongs to, or `None` for a shared record.
        skill_id: Skill a claim is about or evidence is about, when the record is one of those two.
        evidence_direction: Whether the evidence record argues for or against its claim.

    Raises:
        ContractValidationError: If the identifier is not an IDD §3.2 endpoint kind, or a coherence
            rule below is broken. The typed error is a `ValueError`, so a defect in the supplied
            record is reported where it is built instead of becoming a wrong validation outcome.
    """

    id: GraphEndpointId
    visibility: EndpointVisibility
    version: RecordVersion
    scope: Scope | None
    skill_id: SkillId | None = None
    evidence_direction: EvidenceClaimDirection | None = None

    def __post_init__(self) -> None:
        """Check that the supplied record's own fields agree with each other.

        Raises:
            ContractValidationError: If the version is not a positive integer, a shared record
                carries a scope or a private one carries none, or a claim/evidence-only field is
                set on another kind.
        """
        kind = self.kind
        _require_positive_version("version", self.version)
        if self.visibility is EndpointVisibility.SHARED and self.scope is not None:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "a shared endpoint record carries no owner or journey scope; IDD §3.2 keeps "
                "person-scoped fields off shared knowledge.",
            )
        if self.visibility is EndpointVisibility.PRIVATE and self.scope is None:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "a private endpoint record must state the owner and journey scope it belongs to; "
                "an unscoped private record cannot be authorised (IDD §3.2).",
            )
        if self.evidence_direction is not None and kind is not EndpointKind.EVIDENCE:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "only an evidence record states a claim direction; IDD §3.3 keeps that fact on the "
                "evidence edge's source record.",
            )
        if self.skill_id is not None and kind not in (
            EndpointKind.COMPETENCY_CLAIM,
            EndpointKind.EVIDENCE,
        ):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "only a claim or an evidence record names the skill it is about; IDD §3.3 fixes "
                "that link for those two kinds.",
            )

    @property
    def kind(self) -> EndpointKind:
        """Return the IDD §3.2 endpoint kind the identifier identifies.

        Returns:
            The kind resolved through the version-2 prefix table, never a caller-supplied label.

        Raises:
            ContractValidationError: If the identifier is not an endpoint kind.
        """
        return graph_endpoint_kind(self.id)


@dataclass(frozen=True, slots=True)
class GraphChangeRequest:
    """One proposed graph change and the state it was built from.

    Attributes:
        scope: Authenticated owner and journey the call runs under; runtime-owned, never payload
            data (plan §5).
        target: Partition the change writes, which decides whether a private endpoint is admissible.
        expected_graph_version: Graph version the caller read and based the change on.
        current_graph_version: Graph version the store holds now; a mismatch is a stale change.
        visible: Every endpoint record the caller read, keyed by identifier, including the endpoints
            of `existing_relations` so the graph this change produces is checked whole.
        expected_versions: Version the caller read per endpoint a proposed relation references; the
            stale-endpoint check compares it with the same record in `visible`. The graph version
            above covers the existing edges, so a caller states versions only for what it writes.
        relations: Proposed version-2 edges, in submission order.
        existing_relations: Edges already committed in the caller's visible graph. They join the
            strict subgraphs, so a cycle closed through an existing edge is caught, and a
            re-proposed edge is caught as a duplicate canonical key.

    Raises:
        ContractValidationError: If a graph version is not a positive integer or a visible record is
            filed under an identifier it does not have.
    """

    scope: Scope
    target: GraphTarget
    expected_graph_version: int
    current_graph_version: int
    visible: Mapping[GraphEndpointId, VisibleEndpoint]
    expected_versions: Mapping[GraphEndpointId, RecordVersion]
    relations: Sequence[RelationV2]
    existing_relations: Sequence[GraphRelation] = ()

    def __post_init__(self) -> None:
        """Check the request's own shape before any IDD §3.3 rule runs.

        Raises:
            ContractValidationError: If a graph version is not a positive integer or the visible
                mapping is keyed by an identifier other than the record's own.
        """
        _require_positive_version("expected_graph_version", self.expected_graph_version)
        _require_positive_version("current_graph_version", self.current_graph_version)
        for endpoint_id, endpoint in self.visible.items():
            if endpoint.id != endpoint_id:
                raise ContractValidationError(
                    ErrorCode.INVALID_DOCUMENT,
                    "the visible endpoint map is keyed by an identifier that is not the record's "
                    "own; a lookup must return the record the edge actually names.",
                )


@dataclass(frozen=True, slots=True)
class ReviewRequiredRelation:
    """One validated edge that may be stored but must be reviewed before it acts as a fact.

    Attributes:
        relation: The edge, unchanged, so the reviewer sees exactly what would be written.
        reason: Why review is required, from the closed `ReviewReason` vocabulary.
    """

    relation: RelationV2
    reason: ReviewReason


@dataclass(frozen=True, slots=True)
class GraphChangeDecision:
    """The validated outcome of one graph change set; nothing here has been written.

    `accepted` and `review_required` together hold every submitted relation exactly once, and each
    partition keeps submission order, so a caller can commit the accepted edges and route the rest
    to review without discovering a silently dropped or reordered edge. The graph version is the
    view the change was validated against, never a new one.

    Attributes:
        graph_version: The current graph version the change was validated against. A commit states
            it as its expected version, and this validator never changes it.
        accepted: Edges that may be committed as proposed.
        review_required: Edges that must be reviewed first, with the reason.
    """

    graph_version: int
    accepted: tuple[RelationV2, ...]
    review_required: tuple[ReviewRequiredRelation, ...]


def _require_current_graph_version(request: GraphChangeRequest) -> None:
    """Refuse a change set built on a graph version the store no longer holds.

    Args:
        request: Change request whose two graph versions are compared.

    Raises:
        ContractValidationError: With `STALE_VERSION` when the caller's expectation differs from the
            current version, and with `INVALID_DOCUMENT` when the expectation is ahead of it, which
            no read of this store can produce.
    """
    if request.expected_graph_version == request.current_graph_version:
        return
    if request.expected_graph_version > request.current_graph_version:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            "the expected graph version is ahead of the current one; a caller cannot have read a "
            "version this store has not written yet (Engine Spec §3.4).",
        )
    raise ContractValidationError(
        ErrorCode.STALE_VERSION,
        f"the graph changed since it was read: the change set expects version "
        f"{request.expected_graph_version} and the store holds {request.current_graph_version}. "
        "Reload the current graph version and rebuild the change set; Engine Spec §3.3 enforces "
        "this check at commit.",
    )


def _require_endpoint_visibility(request: GraphChangeRequest, relation: RelationV2) -> None:
    """Refuse a relation whose endpoints cross the shared/private boundary unlawfully.

    Args:
        request: Change request supplying the visible records and the target partition.
        relation: Proposed edge whose two endpoints are checked.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when a person-scoped kind is presented as a
            shared record, with `POLICY_REJECTED` when a shared-catalog change references a private
            record, and with `ACCESS_DENIED` when a private endpoint belongs to another scope.
    """
    for field_name, endpoint_id in (("from_id", relation.from_id), ("to_id", relation.to_id)):
        # `validate_relation_graph` already proved the endpoint is visible, so the lookup is total.
        endpoint = request.visible[endpoint_id]
        if (
            endpoint.kind in PRIVATE_RECORD_KINDS
            and endpoint.visibility is EndpointVisibility.SHARED
        ):
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"a {endpoint.kind.value} record is person-scoped and cannot be a shared graph "
                "record: IDD §3.2 gives it user or journey visibility, and IDD §2 forbids turning "
                "a private observation into a shared node or edge.",
            )
        if endpoint.visibility is not EndpointVisibility.PRIVATE:
            continue
        if request.target is GraphTarget.SHARED_CATALOG:
            raise ContractValidationError(
                ErrorCode.POLICY_REJECTED,
                f"{relation.type.value} {field_name} is a private record, and a shared-catalog "
                "change may not reference one: IDD §2 keeps the domain graph to approved public "
                "knowledge and Engine Spec §6 says a CV can never seed a public domain fact.",
            )
        if endpoint.scope != request.scope:
            raise ContractValidationError(
                ErrorCode.ACCESS_DENIED,
                f"{relation.type.value} {field_name} is a private record outside this call's "
                "scope; D-06 requires a record the caller may not see to be treated as "
                "unavailable, so the change set cannot reference it.",
            )


def _require_endpoint_versions(request: GraphChangeRequest, relation: RelationV2) -> None:
    """Require the endpoint versions the edge was built from, and refuse a stale one.

    Args:
        request: Change request supplying the visible versions and the caller's expectations.
        relation: Proposed edge whose two endpoints are checked.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when the change set states no expected
            version for an endpoint it references, and with `STALE_VERSION` when that version is not
            the one the visible record now carries.
    """
    for field_name, endpoint_id in (("from_id", relation.from_id), ("to_id", relation.to_id)):
        expected = request.expected_versions.get(endpoint_id)
        if expected is None:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"{relation.type.value} {field_name} states no expected version; a graph change "
                "names the version of every endpoint it was built from, or a stale read could "
                "attach an edge to a record that has since changed (Engine Spec §3.3).",
            )
        current = request.visible[endpoint_id].version
        if expected != current:
            raise ContractValidationError(
                ErrorCode.STALE_VERSION,
                f"{relation.type.value} {field_name} was read at version {expected} but the record "
                f"is at version {current}; reload the current record and rebuild the change set "
                "(Engine Spec §3.3).",
            )


def _require_claim_edge_semantics(
    visible: Mapping[GraphEndpointId, VisibleEndpoint], relation: RelationV2
) -> None:
    """Check the IDD §3.3 constraint the edge's own fields cannot express.

    `ABOUT_SKILL` must point at the skill the claim names, and an evidence edge must carry evidence
    whose direction and subject match the claim it argues about. Both are IDD §3.3 constraint-column
    requirements — "Scope and level retained" and "Evidence method and relevance mandatory" — and
    both need the referenced records, which is why they are checked here and not by the edge model.

    Args:
        visible: Endpoint records the caller may see, keyed by identifier.
        relation: Proposed edge; rows other than these three return without a check.

    Raises:
        ContractValidationError: With `INVALID_DOCUMENT` when an `ABOUT_SKILL` edge names a
            different skill than its claim, or when evidence relevance cannot be established.
    """
    if relation.type is RelationType.ABOUT_SKILL:
        claim = visible[relation.from_id]
        if claim.skill_id is None:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "the claim of an ABOUT_SKILL edge names no skill; IDD §3.3 puts the claimed skill "
                "on the claim, and the edge must be able to agree with it.",
            )
        if claim.skill_id != relation.to_id:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                "an ABOUT_SKILL edge must point at the skill the claim names; IDD §3.3 keeps the "
                "scope and asserted level on the claim that states it.",
            )
        return
    direction = EVIDENCE_RELATION_DIRECTIONS.get(relation.type)
    if direction is None:
        return
    evidence = visible[relation.from_id]
    claim = visible[relation.to_id]
    if evidence.evidence_direction is None:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation.type.value} needs evidence relevance and the evidence record states no "
            "direction; IDD §3.3 makes method and relevance mandatory.",
        )
    if evidence.evidence_direction is not direction:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation.type.value} cannot carry {evidence.evidence_direction.value} evidence; IDD "
            "§3.3 fixes which way an evidence record argues about a claim.",
        )
    if evidence.skill_id is None or evidence.skill_id != claim.skill_id:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation.type.value} evidence must be about the skill the claim names; IDD §3.3 "
            "makes evidence relevance mandatory, and evidence about another skill is not relevant "
            "to this claim.",
        )


def _review_reason(relation: RelationV2) -> ReviewReason | None:
    """Return why one validated edge needs review, or `None` when it may be committed as it stands.

    Only an inferred edge can need review: a source-stated edge carries the provenance IDD §3.4
    requires, while an inferred edge is the engine's own proposal. The two consequences below are
    exactly the two places a specification forbids reading an inference as a fact.

    Args:
        relation: Validated proposed edge.

    Returns:
        The review reason for an inferred hard prerequisite, specialisation or claim-evidence edge;
        `None` for an explicit edge and for the advisory `RELATED_TO` and `TRANSFERABLE_TO` rows,
        which stay advisory by type and never become a fact.
    """
    if relation.basis is not RelationBasis.INFERRED:
        return None
    if relation.type in STRICT_RELATION_TYPES:
        return ReviewReason.INFERRED_HARD_PREREQUISITE
    if relation.type in CLAIM_EVIDENCE_RELATIONS:
        return ReviewReason.INFERRED_COMPETENCY_EVIDENCE
    return None


def _classify(
    relations: Sequence[RelationV2],
) -> tuple[tuple[RelationV2, ...], tuple[ReviewRequiredRelation, ...]]:
    """Split validated edges into the ones to commit and the ones to review, keeping order.

    Args:
        relations: Validated proposed edges, in submission order.

    Returns:
        The accepted edges and the review-required edges with their reasons; each keeps submission
        order and together they hold every input edge once.
    """
    accepted: list[RelationV2] = []
    review_required: list[ReviewRequiredRelation] = []
    for relation in relations:
        reason = _review_reason(relation)
        if reason is None:
            accepted.append(relation)
        else:
            review_required.append(ReviewRequiredRelation(relation=relation, reason=reason))
    return tuple(accepted), tuple(review_required)


def validate_graph_changes(request: GraphChangeRequest) -> GraphChangeDecision:
    """Validate one proposed graph change set against the caller's visible graph.

    Pure and deterministic: it reads no file, opens no socket, calls no model and writes nothing, so
    the graph version and every supplied record are the same after a refusal as before it. The whole
    change set is validated before any part of it is accepted, which is what makes the refusal
    atomic; a caller that can commit less submits less.

    Checks, in order so the first failure is the most actionable: the graph version, then the IDD
    §3.3 graph invariants over the graph this change would produce (duplicate canonical keys,
    dangling endpoints, endpoint kinds, strict-subgraph cycles), then the visibility and scope
    boundary, then the versions the edges were built from, then the claim-side constraints.

    Args:
        request: Proposed change set with the state it was built from.

    Returns:
        The decision, with the accepted edges, the review-required edges and their reasons, and the
        unchanged graph version the change was validated against.

    Raises:
        ContractValidationError: With `STALE_VERSION` when the graph or an endpoint moved since it
            was read, `UNKNOWN_REFERENCE` when an endpoint is not visible, `ACCESS_DENIED` when a
            private endpoint is outside the caller's scope, `POLICY_REJECTED` when a private record
            would enter the shared catalog, and `INVALID_DOCUMENT` for a duplicate edge, a
            type-invalid endpoint, a person-scoped record presented as shared, an unstated endpoint
            version, a broken claim-side constraint, or a strict-subgraph cycle.
    """
    _require_current_graph_version(request)
    # The existing edges join the check so the cycle rule covers the graph this change produces
    # rather than the change set alone: a two-edge cycle may be closed by one existing edge.
    validate_relation_graph((*request.existing_relations, *request.relations), request.visible)
    for relation in request.relations:
        _require_endpoint_visibility(request, relation)
    for relation in request.relations:
        _require_endpoint_versions(request, relation)
    for relation in request.relations:
        _require_claim_edge_semantics(request.visible, relation)
    accepted, review_required = _classify(request.relations)
    return GraphChangeDecision(
        graph_version=request.current_graph_version,
        accepted=accepted,
        review_required=review_required,
    )
