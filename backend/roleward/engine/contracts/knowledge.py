"""Shared-knowledge entity and relation contracts for the canonical graph.

Three things live here: the IDD §3.2 shared metadata (`SharedEntity`) and its three concrete types
(`Skill`, `Concept`, `Technology`), one typed IDD §3.3 edge (`Relation`), and the pure validator the
application calls before it accepts a graph change set (`validate_relation_graph`).

Shared knowledge is not scoped to a person. No contract in this module has an owner or journey
field, and that is what T08 leans on: a private record cannot be written as a shared one, because an
extra owner column is an unknown field the model rejects rather than ignores.

Nothing here does I/O, storage or version accounting. Alias resolution, ambiguity deferral and
canonical-ID minting are I1-03 work; a graph commit and its expected graph version are C4 work; the
facade error family is B5 work, which is why `ContractValidationError` lives here for now.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from enum import StrEnum
from typing import Annotated, Final, Self

from pydantic import StringConstraints, model_validator

from .base import StrictModel
from .enums import ErrorCode, RelationType
from .ids import CanonicalId, ConceptId, PersistedId, SkillId, SourceId, TechnologyId

#: Human-readable label of a shared entity, for example `API idempotency` (IDD §3.2).
EntityLabel = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Definition of a shared entity: what the label means, not a restatement of it (IDD §3.2).
EntityDefinition = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: One reviewed or proposed synonym of an entity label (IDD §3.2).
#:
#: Aliases are deliberately not unique and not case-folded here: T06 needs `DI` to be claimable by
#: several entities at once, and deciding which one a mention means is resolution (I1-03), not a
#: contract invariant. Two entities sharing an alias are still two entities.
EntityAlias = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

#: Optional condition that narrows when a relation applies, for example
#: "For implementation involving concurrent requests" (IDD §3.4).
RelationCondition = Annotated[str, StringConstraints(min_length=1, strip_whitespace=True)]

# Source refs (Engine Spec §3.1 "source refs"; IDD §3.4 node and edge examples) are
# `source:<uuid7>` snapshot identifiers. D-04 defines that prefix, while IDD §3.4's illustrative
# `source:verified-http-doc#span-18` is not a D-04 value — it embeds a slug and a fragment — so no
# fragment grammar is invented here. Passage-level provenance is the `Citation` contract of LKRES
# §3/§7, and requiring an `explicit` edge to carry a reference is E3's citation validation rather
# than part of `validate_relation_graph`, whose B2 behaviour stays unchanged.


class ContractValidationError(ValueError):
    """Typed rejection of a contract invariant, raised by the validators in this package.

    B1 defines `ErrorCode` but no exception family, and the facade errors arrive with B5, so this is
    the narrow, typed outcome the contract validators raise meanwhile. It carries a closed error
    code so the future facade can map it without parsing text, and its message is safe to show: an
    invariant, an identifier grammar and a relation type, never payload text or source excerpts.

    Attributes:
        code: Closed D-06 error code the rejected invariant maps to; `INVALID_DOCUMENT` for a
            violated document invariant and `UNKNOWN_REFERENCE` for an endpoint that does not exist.
    """

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class KnowledgeStatus(StrEnum):
    """Review lifecycle of one shared entity or one relation edge.

    Every member is named by a cited section; the graph lifecycle (IDD §3.5) is otherwise I1 work,
    which is why this vocabulary carries no quarantine or supersession member yet.

    Attributes:
        PROPOSED: Recorded proposal, not yet reviewed (IDD §3.4 node and edge example, §3.5 step 3).
        PENDING_REVIEW: Proposal routed for review before it may be used (Engine Spec §3.3
            "review-required"; LKRES §3 review decision `pending_review`).
        ACCEPTED: Reviewed and accepted into the graph (IDD §3.5 step 5; Engine Spec §3.3).
        REJECTED: Reviewed and refused; retained only where a caller needs the decision (Engine Spec
            §3.3).
    """

    PROPOSED = "proposed"  # IDD §3.4; IDD §3.5 step 3.
    PENDING_REVIEW = "pending_review"  # Engine Spec §3.3; LKRES §3.
    ACCEPTED = "accepted"  # IDD §3.5 step 5; Engine Spec §3.3.
    REJECTED = "rejected"  # Engine Spec §3.3.


class RelationBasis(StrEnum):
    """Whether a relation is stated by a source or inferred by the engine.

    Attributes:
        EXPLICIT: A source states the relation; the edge traces back to a passage (Engine Spec
            §3.2 `"basis": "explicit"`, §4.2).
        INFERRED: The engine inferred the relation, for example a pedagogical prerequisite. It must
            stay distinguishable from a sourced fact (IDD §3.4; Engine Spec §4.2).
    """

    EXPLICIT = "explicit"  # Engine Spec §3.2, §4.2.
    INFERRED = "inferred"  # Engine Spec §4.2; IDD §3.4 inferred edge example.


class SharedEntity(StrictModel):
    """Common metadata of one canonical shared-knowledge entity (IDD §3.2).

    The closed field set is the contract. A shared entity carries a label, a definition, aliases,
    the source snapshots it was established from and a status — and no owner, journey or other
    person-scoped field — so a private record that tries to become shared fails validation instead
    of being narrowed silently (T08). `id` is narrowed by each concrete type, so a `concept:`
    identifier can never be stored in a `Skill`.

    Attributes:
        id: Canonical D-04 identifier; narrowed by every concrete entity type.
        label: Human-readable name shown to a learner and used for review.
        definition: What the entity means; never empty and never merely the label (IDD §3.2).
        aliases: Known synonyms or surface forms in any order; not unique across entities.
        source_refs: Source snapshots the entity was established from, each once (Engine Spec §3.1
            "source refs"; IDD §3.4 node example). Empty is allowed for recorded or inferred
            knowledge, which must then stay distinguishable from a sourced fact (Engine Spec §4.2).
        status: Review lifecycle of this record.
    """

    id: CanonicalId
    label: EntityLabel
    definition: EntityDefinition
    aliases: tuple[EntityAlias, ...] = ()
    status: KnowledgeStatus
    source_refs: tuple[SourceId, ...] = ()


class Skill(SharedEntity):
    """Observable ability in a domain (IDD §3.2).

    Attributes:
        id: `skill:<slug>` canonical identifier.
        level_descriptors: Optional prose descriptors of depth levels (IDD §3.2). They are text, not
            a demonstrated state: a skill record never claims a learner's proficiency.
    """

    id: SkillId
    level_descriptors: tuple[EntityDefinition, ...] = ()


class Concept(SharedEntity):
    """Knowledge or principle a learner can understand (IDD §3.2).

    Attributes:
        id: `concept:<slug>` canonical identifier.
        domain: Optional domain the concept belongs to, for example `software-engineering`.
    """

    id: ConceptId
    domain: EntityLabel | None = None


class Technology(SharedEntity):
    """Named tool, framework or version family (IDD §3.2).

    Attributes:
        id: `technology:<slug>` canonical identifier.
        version_range: Optional applicable version range or version family, for example `.NET 8`.
            A relation that depends on a version states it in its `condition`.
    """

    id: TechnologyId
    version_range: EntityLabel | None = None


class Relation(StrictModel):
    """One typed, directed edge between two graph nodes (IDD §3.3).

    Direction is the IDD's own. An edge is stored from the node it is stated about to the node it
    points at: `skill:api-idempotency HAS_PREREQUISITE skill:concurrency-fundamentals` is stored as
    `from_id="skill:api-idempotency"`, `to_id="skill:concurrency-fundamentals"`, meaning "API
    idempotency has concurrency fundamentals as a prerequisite" (IDD §3.3 and §3.4, Engine Spec §3.3
    change-set example). That is the stored target→source orientation recorded in the decision log:
    the dependent node is stored as `from_id`, while scheduling precedence runs `to_id` before
    `from_id`. Reading the stored edge as execution order is therefore wrong; see ADR-004's recorded
    clarification and IDD §3.3 "Prerequisite orientation".

    Both endpoints are D-04 identifiers, canonical (`skill:api-idempotency`) or instance
    (`requirement:0190…`), and the endpoint kind each one must be is fixed by
    `RELATION_ENDPOINT_KINDS`; `validate_relation_graph` enforces it. A record type that D-04 gives
    no identifier prefix — currently only `CompetencyClaim` — is not representable yet, so the rows
    that need one are rejected with a message naming the missing kind rather than given an invented
    prefix.

    Attributes:
        type: Closed relation vocabulary member (B1 `RelationType`); it fixes direction and meaning.
        from_id: D-04 identifier of the node the relation is stated about.
        to_id: D-04 identifier of the node the relation points at.
        basis: Whether a source states the edge or the engine inferred it.
        condition: Optional qualifier that limits when the edge applies. Required for
            `TRANSFERABLE_TO`, whose "conditions required" constraint is what keeps a plausible
            transfer from reading as proof of competence (IDD §3.3); allowed for `HAS_PREREQUISITE`,
            whose IDD §3.4 example carries one; refused everywhere else, because no specification
            gives it meaning there.
        source_refs: Source snapshots that state the edge, each once (Engine Spec §3.1 "source
            refs"; IDD §3.4 edge example). An inferred edge names none, which is what keeps it from
            reading as a source-established fact (IDD §3.4 "The empty source list on the inferred
            edge").
        status: Review lifecycle of this edge.
    """

    type: RelationType
    from_id: PersistedId
    to_id: PersistedId
    basis: RelationBasis
    condition: RelationCondition | None = None
    status: KnowledgeStatus
    source_refs: tuple[SourceId, ...] = ()

    @model_validator(mode="after")
    def _condition_matches_the_relation(self) -> Self:
        """Require or refuse `condition` according to the relation type's specification.

        Returns:
            The validated edge unchanged.

        Raises:
            ValueError: If a `TRANSFERABLE_TO` edge states no condition, or if an edge of another
                type carries one where IDD §3.3 gives it no meaning.
        """
        if self.type is RelationType.TRANSFERABLE_TO:
            if self.condition is None:
                raise ValueError(
                    "TRANSFERABLE_TO requires a condition: IDD §3.3 makes it 'Not proof of "
                    "competence; conditions required', so the plausible transfer must say when it "
                    "applies."
                )
            return self
        # `HAS_PREREQUISITE` explicitly carries a condition in the IDD §3.4 edge example, and the
        # IDD §18 open question resolves hard-versus-recommended prerequisites through it.
        if self.type is RelationType.HAS_PREREQUISITE:
            return self
        if self.condition is not None:
            raise ValueError(
                f"{self.type.value} carries no condition: IDD §3.3 gives a condition meaning only "
                "for TRANSFERABLE_TO and HAS_PREREQUISITE."
            )
        return self


class EndpointKind(StrEnum):
    """IDD §3.2 entity type that may stand at one end of an IDD §3.3 relation.

    The value is the IDD type name in snake case, used in rejection messages.
    `ENDPOINT_KIND_PREFIXES` is the D-04 identifier prefix each kind needs; a kind mapped to `None`
    has no identifier grammar yet, so a relation that needs it cannot be validated at all.

    Attributes:
        SKILL: Observable ability (IDD §3.2).
        CONCEPT: Knowledge or principle (IDD §3.2).
        TECHNOLOGY: Tool, framework or version family (IDD §3.2).
        OBJECTIVE: Learning objective (IDD §3.2 `LearningObjective`).
        RESOURCE: Documentation, book, article or tutorial (IDD §3.2).
        EXERCISE: Prompt and assessment conditions (IDD §3.2).
        JOB_SNAPSHOT: Actual target posting (IDD §3.2).
        REQUIREMENT: Employer-specific expected ability (IDD §3.2).
        PROFILE: Reviewed candidate baseline (IDD §3.2 `CandidateProfileVersion`).
        EXPERIENCE: Work or project experience claim (IDD §3.2).
        COMPETENCY_CLAIM: Assertion about a learner's skill (IDD §3.2).
        EVIDENCE: Supporting or contradictory observation (IDD §3.2).
        EVALUATION: Assessor's judgement of an attempt (IDD §3.2).
        ATTEMPT: Saved submitted work (IDD §3.2 `AssessmentAttempt`).
        OBSERVATION: Possible misconception or learning preference (IDD §3.2).
    """

    SKILL = "skill"
    CONCEPT = "concept"
    TECHNOLOGY = "technology"
    OBJECTIVE = "learning_objective"
    RESOURCE = "resource"
    EXERCISE = "exercise"
    JOB_SNAPSHOT = "job_snapshot"
    REQUIREMENT = "requirement"
    PROFILE = "candidate_profile_version"
    EXPERIENCE = "experience"
    COMPETENCY_CLAIM = "competency_claim"
    EVIDENCE = "evidence"
    EVALUATION = "evaluation"
    ATTEMPT = "assessment_attempt"
    OBSERVATION = "observation"


#: D-04 identifier prefix for each endpoint kind, or `None` when D-04 defines no grammar for it.
#:
#: `JobSnapshot` maps to `source`: Engine Spec §3.2 records a job text as a source snapshot of
#: `kind: job_text`, and D-04 (ADR-004) names no `job` prefix. `CompetencyClaim` maps to `None`
#: because D-04 names no prefix for it; inventing `claim:` would reopen a confirmed decision, so the
#: rows that need one are rejected instead.
ENDPOINT_KIND_PREFIXES: Final[Mapping[EndpointKind, str | None]] = {
    EndpointKind.SKILL: "skill",
    EndpointKind.CONCEPT: "concept",
    EndpointKind.TECHNOLOGY: "technology",
    EndpointKind.OBJECTIVE: "objective",
    EndpointKind.RESOURCE: "resource",
    EndpointKind.EXERCISE: "exercise",
    EndpointKind.JOB_SNAPSHOT: "source",
    EndpointKind.REQUIREMENT: "requirement",
    EndpointKind.PROFILE: "profile",
    EndpointKind.EXPERIENCE: "experience",
    EndpointKind.COMPETENCY_CLAIM: None,
    EndpointKind.EVIDENCE: "evidence",
    EndpointKind.EVALUATION: "evaluation",
    EndpointKind.ATTEMPT: "attempt",
    EndpointKind.OBSERVATION: "observation",
}

#: Inverse of `ENDPOINT_KIND_PREFIXES`: D-04 prefix to the endpoint kind it identifies.
PREFIX_ENDPOINT_KINDS: Final[Mapping[str, EndpointKind]] = {
    prefix: kind for kind, prefix in ENDPOINT_KIND_PREFIXES.items() if prefix is not None
}

#: Endpoint kinds that no D-04 identifier can express yet.
UNDEFINED_ENDPOINT_KINDS: Final[frozenset[EndpointKind]] = frozenset(
    kind for kind, prefix in ENDPOINT_KIND_PREFIXES.items() if prefix is None
)

#: Allowed endpoint kinds for one relation's `from_id` and `to_id`, in that order.
type EndpointKindPairs = tuple[frozenset[EndpointKind], frozenset[EndpointKind]]


def _one(kind: EndpointKind) -> frozenset[EndpointKind]:
    """Build a single-kind endpoint set for the IDD §3.3 table.

    Args:
        kind: The only endpoint kind IDD §3.3 allows on that side of the relation.

    Returns:
        A frozenset containing just that kind, so the table stays immutable and comparable.
    """
    return frozenset({kind})


#: Learning units that may carry a prerequisite edge (IDD §3.3: "Skill/Concept/Objective → same
#: supported family"). Mixed members are allowed inside that family, because a concept is a
#: legitimate prerequisite of a skill.
LEARNING_UNIT_KINDS: Final[frozenset[EndpointKind]] = frozenset(
    {EndpointKind.SKILL, EndpointKind.CONCEPT, EndpointKind.OBJECTIVE}
)

#: Entity types that can be associated or specialised (IDD §3.3: "Skill/Concept → Skill/Concept").
ASSOCIABLE_KINDS: Final[frozenset[EndpointKind]] = frozenset(
    {EndpointKind.SKILL, EndpointKind.CONCEPT}
)

#: IDD §3.3 transcribed as data: every row's allowed (`from_id`, `to_id`) endpoint kinds.
#:
#: The table is complete and closed: a test proves it covers every `RelationType` exactly once, so
#: no relation can appear without a declared endpoint pair. Whether a row can actually validate
#: depends on D-04 having an identifier for its kinds, which `UNREPRESENTABLE_RELATIONS` derives.
RELATION_ENDPOINT_KINDS: Final[Mapping[RelationType, EndpointKindPairs]] = {
    RelationType.REQUIRES: (_one(EndpointKind.JOB_SNAPSHOT), _one(EndpointKind.REQUIREMENT)),
    RelationType.MAPS_TO_SKILL: (_one(EndpointKind.REQUIREMENT), _one(EndpointKind.SKILL)),
    RelationType.HAS_PREREQUISITE: (LEARNING_UNIT_KINDS, LEARNING_UNIT_KINDS),
    RelationType.IS_SPECIALISATION_OF: (ASSOCIABLE_KINDS, ASSOCIABLE_KINDS),
    RelationType.RELATED_TO: (ASSOCIABLE_KINDS, ASSOCIABLE_KINDS),
    RelationType.TRANSFERABLE_TO: (_one(EndpointKind.SKILL), _one(EndpointKind.SKILL)),
    RelationType.USES_TECHNOLOGY: (
        frozenset({EndpointKind.SKILL, EndpointKind.EXPERIENCE}),
        _one(EndpointKind.TECHNOLOGY),
    ),
    RelationType.HAS_EXPERIENCE: (_one(EndpointKind.PROFILE), _one(EndpointKind.EXPERIENCE)),
    RelationType.CLAIMS_COMPETENCY: (
        _one(EndpointKind.PROFILE),
        _one(EndpointKind.COMPETENCY_CLAIM),
    ),
    RelationType.ABOUT_SKILL: (_one(EndpointKind.COMPETENCY_CLAIM), _one(EndpointKind.SKILL)),
    RelationType.SUPPORTS: (_one(EndpointKind.EVIDENCE), _one(EndpointKind.COMPETENCY_CLAIM)),
    RelationType.CONTRADICTS: (_one(EndpointKind.EVIDENCE), _one(EndpointKind.COMPETENCY_CLAIM)),
    RelationType.TARGETS: (
        _one(EndpointKind.OBJECTIVE),
        frozenset({EndpointKind.SKILL, EndpointKind.CONCEPT}),
    ),
    RelationType.TEACHES: (_one(EndpointKind.RESOURCE), _one(EndpointKind.OBJECTIVE)),
    RelationType.ASSESSES: (_one(EndpointKind.EXERCISE), _one(EndpointKind.OBJECTIVE)),
    RelationType.EVALUATES: (_one(EndpointKind.EVALUATION), _one(EndpointKind.ATTEMPT)),
    RelationType.REVEALS: (_one(EndpointKind.EVALUATION), _one(EndpointKind.OBSERVATION)),
    RelationType.ADDRESSES: (_one(EndpointKind.OBJECTIVE), _one(EndpointKind.OBSERVATION)),
}


def _undefined_kinds(relation_type: RelationType) -> tuple[EndpointKind, ...]:
    """Return the endpoint kinds of one IDD §3.3 row that D-04 cannot identify yet.

    Args:
        relation_type: Row of the relation table to inspect.

    Returns:
        The allowed kinds of that row that have no D-04 prefix, sorted by name; empty when the row
        is fully representable.
    """
    allowed_from, allowed_to = RELATION_ENDPOINT_KINDS[relation_type]
    return tuple(
        sorted((allowed_from | allowed_to) & UNDEFINED_ENDPOINT_KINDS, key=lambda kind: kind.value)
    )


#: IDD §3.3 rows that cannot validate at this contract version, with the kind lacking an ID.
#:
#: Derived from the table rather than hand-listed, so adding a D-04 prefix for the missing record
#: makes the row representable without anyone editing this mapping.
UNREPRESENTABLE_RELATIONS: Final[Mapping[RelationType, tuple[EndpointKind, ...]]] = {
    relation_type: undefined_kinds
    for relation_type in RelationType
    if (undefined_kinds := _undefined_kinds(relation_type))
}

#: Relation types whose stored subgraph must stay acyclic (IDD §3.3 constraint column).
#:
#: `RELATED_TO` and `TRANSFERABLE_TO` are excluded on purpose: IDD §3.3 states that "Relatedness and
#: transfer edges may contain cycles; prerequisite and specialisation subgraphs may not."
STRICT_RELATION_TYPES: Final[frozenset[RelationType]] = frozenset(
    {RelationType.HAS_PREREQUISITE, RelationType.IS_SPECIALISATION_OF}
)

#: Relation types that may carry evidence for a competency claim.
#:
#: Deliberately one member. `SUPPORTS` states evidence for a claim; `CONTRADICTS` states evidence
#: against one; `TRANSFERABLE_TO` is "Not proof of competence" and `RELATED_TO` "No prerequisite
#: implication" (IDD §3.3), so neither may ever promote a claim. Promotion policy itself is I4.
COMPETENCY_EVIDENCE_RELATIONS: Final[frozenset[RelationType]] = frozenset({RelationType.SUPPORTS})


def _endpoint_kind(field_name: str, identifier: str) -> EndpointKind:
    """Resolve the IDD §3.2 endpoint kind of one D-04 identifier.

    Args:
        field_name: Relation field the identifier came from, so a rejection names it.
        identifier: Already-validated D-04 identifier, canonical or instance.

    Returns:
        The endpoint kind whose D-04 prefix the identifier uses.

    Raises:
        ContractValidationError: If the identifier's prefix belongs to a record type that can never
            stand at an IDD §3.3 endpoint, such as a journey, a plan or a run.
    """
    prefix, _, _ = identifier.partition(":")
    kind = PREFIX_ENDPOINT_KINDS.get(prefix)
    if kind is None:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{field_name} {identifier} is not a relation endpoint: `{prefix}` is not an IDD §3.2 "
            "entity type that IDD §3.3 relates.",
        )
    return kind


def supports_competency_claim(relation: Relation) -> bool:
    """Report whether one relation may be used as evidence for a competency claim.

    This is the representability guard only: deciding whether evidence is strong enough to change a
    skill state is I4 policy, and I0 fixes which relations can even reach that decision. It answers
    for the relation *type*, so it is true for `SUPPORTS` even while `validate_relation_graph` still
    rejects a `SUPPORTS` edge: that rejection is the missing `CompetencyClaim` identifier grammar,
    not a statement about evidence.

    Args:
        relation: Edge to test.

    Returns:
        True only for `SUPPORTS`. False for `TRANSFERABLE_TO` and `RELATED_TO`, which IDD §3.3 makes
        advisory, and for every structural or narrative edge.
    """
    return relation.type in COMPETENCY_EVIDENCE_RELATIONS


def _check_endpoint_kinds(relation: Relation) -> None:
    """Require both endpoints to carry the IDD §3.3 endpoint kinds of the relation.

    Args:
        relation: Edge whose endpoint kinds are compared with `RELATION_ENDPOINT_KINDS`.

    Raises:
        ContractValidationError: If the row needs a record type D-04 cannot identify yet, if an
            endpoint is not an IDD §3.2 endpoint kind at all, if the kinds contradict the IDD table,
            or if an `IS_SPECIALISATION_OF` edge crosses entity types where IDD §3.3 requires the
            "corresponding broader type".
    """
    undefined_kinds = UNREPRESENTABLE_RELATIONS.get(relation.type, ())
    if undefined_kinds:
        missing = " and ".join(kind.value for kind in undefined_kinds)
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation.type.value} cannot be validated yet: IDD §3.3 needs a {missing} endpoint "
            "and D-04 defines no identifier prefix for that record type, so no valid identifier "
            "exists for it. This is a grammar gap, not a caller error.",
        )
    allowed_from, allowed_to = RELATION_ENDPOINT_KINDS[relation.type]
    from_kind = _endpoint_kind("from_id", relation.from_id)
    to_kind = _endpoint_kind("to_id", relation.to_id)
    if from_kind not in allowed_from or to_kind not in allowed_to:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"{relation.type.value} does not allow {from_kind.value} -> {to_kind.value}; IDD §3.3 "
            f"allows {_kind_names(allowed_from)} -> {_kind_names(allowed_to)}.",
        )
    # A narrower scope of a corresponding broader type stays in one entity type: no skill is a kind
    # of concept, and no concept is a kind of skill (IDD §3.3 "Not synonymous").
    if relation.type is RelationType.IS_SPECIALISATION_OF and from_kind is not to_kind:
        raise ContractValidationError(
            ErrorCode.INVALID_DOCUMENT,
            f"IS_SPECIALISATION_OF must stay inside one entity type: {from_kind.value} -> "
            f"{to_kind.value} crosses types, but IDD §3.3 requires the corresponding broader type.",
        )


def _kind_names(kinds: frozenset[EndpointKind]) -> str:
    """Render a set of endpoint kinds for an error message, in a stable order.

    Args:
        kinds: Allowed endpoint kinds of one side of a relation.

    Returns:
        The kind values in a comma-separated bracket list, sorted so messages are reproducible.
    """
    return "[" + ", ".join(sorted(kind.value for kind in kinds)) + "]"


def _first_cycle(adjacency: Mapping[str, set[str]]) -> tuple[str, ...]:
    """Return one directed cycle in an adjacency map, or an empty tuple when it is acyclic.

    Iterative depth-first search with three-colour marking: a back edge to a node still on the
    search path closes a cycle. Iteration keeps a long prerequisite chain from hitting the
    recursion limit.

    Args:
        adjacency: Successor sets keyed by node identifier; a node with no entry has no successors.

    Returns:
        Node identifiers of one cycle in traversal order, with the starting node repeated at the
        end, or `()` when no cycle exists.
    """
    unseen, on_path, done = 0, 1, 2
    state: dict[str, int] = {}
    for start in sorted(adjacency):
        if state.get(start, unseen) != unseen:
            continue
        state[start] = on_path
        path: list[str] = [start]
        # Each frame is a node and an iterator over its successors, so the walk can resume.
        stack: list[tuple[str, Iterator[str]]] = [(start, iter(sorted(adjacency.get(start, ()))))]
        while stack:
            node, successors = stack[-1]
            successor = next(successors, None)
            if successor is None:
                state[node] = done
                stack.pop()
                path.pop()
                continue
            if state.get(successor, unseen) == on_path:
                return tuple(path[path.index(successor) :]) + (successor,)
            if state.get(successor, unseen) == done:
                continue
            state[successor] = on_path
            path.append(successor)
            stack.append((successor, iter(sorted(adjacency.get(successor, ())))))
    return ()


def validate_relation_graph(relations: Sequence[Relation], node_ids: Collection[str]) -> None:
    """Reject a relation change set that breaks the IDD §3.3 graph invariants.

    Pure: no I/O, no storage, no graph version counter and no mutation of the change set. A graph
    commit applies this check to the whole change set and then writes it atomically (Engine Spec
    §3.3); a partial write is never allowed.

    Checks in order, so the first failure is the most actionable: duplicate canonical edges,
    dangling endpoints, endpoint kinds, then cycles in each strict subgraph (prerequisite and
    specialisation are checked separately, because IDD §3.3 restricts each subgraph on its own).

    Args:
        relations: Every edge of the proposed change set, in submission order.
        node_ids: Identifiers of the nodes the change set may reference. An endpoint outside this
            collection is dangling.

    Raises:
        ContractValidationError: With `UNKNOWN_REFERENCE` when an endpoint is not a known node, and
            with `INVALID_DOCUMENT` for a duplicate edge, an endpoint kind that is incompatible with
            the relation or is not an IDD §3.2 entity type, a row whose endpoint kind D-04 cannot
            identify yet, or a cycle in the `HAS_PREREQUISITE`/`IS_SPECIALISATION_OF` subgraph.
    """
    known_nodes = set(node_ids)
    seen_edges: set[tuple[RelationType, str, str]] = set()
    strict_edges: dict[RelationType, dict[str, set[str]]] = {
        relation_type: {} for relation_type in STRICT_RELATION_TYPES
    }
    for relation in relations:
        edge = (relation.type, relation.from_id, relation.to_id)
        if edge in seen_edges:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"duplicate {relation.type.value} edge {relation.from_id} -> {relation.to_id}; "
                "Engine Spec §3.3 rejects duplicate canonical keys.",
            )
        seen_edges.add(edge)
        for field_name, endpoint in (("from_id", relation.from_id), ("to_id", relation.to_id)):
            if endpoint not in known_nodes:
                raise ContractValidationError(
                    ErrorCode.UNKNOWN_REFERENCE,
                    f"{relation.type.value} {field_name} {endpoint} is not a node of this change "
                    "set; Engine Spec §3.3 rejects dangling endpoints.",
                )
        _check_endpoint_kinds(relation)
        if relation.type in STRICT_RELATION_TYPES:
            strict_edges[relation.type].setdefault(relation.from_id, set()).add(relation.to_id)
    for relation_type in sorted(strict_edges, key=lambda member: member.value):
        cycle = _first_cycle(strict_edges[relation_type])
        if cycle:
            raise ContractValidationError(
                ErrorCode.INVALID_DOCUMENT,
                f"{relation_type.value} subgraph has a cycle: {' -> '.join(cycle)}; IDD §3.3 "
                "requires the strict subgraph to be acyclic.",
            )
