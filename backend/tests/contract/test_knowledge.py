"""Knowledge contract tests: shared entities, relation edges and the pure graph validator.

The B2 acceptance items proven here are: strict prerequisite and specialisation cycles rejected,
`RELATED_TO`/`TRANSFERABLE_TO` cycles allowed, `TRANSFERABLE_TO` never usable as evidence, dangling
endpoints rejected and canonical slug identifiers validated. T06 is contract-level: three distinct
canonical entities may share one surface acronym, and nothing merges them by label — resolution and
ambiguity deferral are I1-03. T08's knowledge half is here too: a shared entity has no owner or
journey field, so a private record cannot be written as shared.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from roleward.engine.contracts import schema_manifest
from roleward.engine.contracts.enums import ErrorCode, RelationType
from roleward.engine.contracts.knowledge import (
    RELATION_ENDPOINT_KINDS,
    UNDEFINED_ENDPOINT_KINDS,
    UNREPRESENTABLE_RELATIONS,
    Concept,
    ContractValidationError,
    EndpointKind,
    KnowledgeStatus,
    Relation,
    RelationBasis,
    SharedEntity,
    Skill,
    Technology,
    supports_competency_claim,
    validate_relation_graph,
)


def _skill(
    identifier: str = "skill:api-idempotency",
    label: str = "API idempotency",
    aliases: tuple[str, ...] = (),
    status: KnowledgeStatus = KnowledgeStatus.PROPOSED,
) -> Skill:
    """Build one synthetic shared skill.

    Args:
        identifier: Canonical identifier of the skill.
        label: Human-readable label.
        aliases: Surface forms known for the label.
        status: Review lifecycle of the record.

    Returns:
        A valid skill carrying synthetic text only.
    """
    return Skill(
        id=identifier,
        label=label,
        definition="Design operations so a retry does not repeat an unintended effect",
        aliases=aliases,
        status=status,
    )


def _relation(
    relation_type: RelationType,
    from_id: str,
    to_id: str,
    basis: RelationBasis = RelationBasis.INFERRED,
    condition: str | None = None,
    status: KnowledgeStatus = KnowledgeStatus.PROPOSED,
) -> Relation:
    """Build one synthetic relation edge in the IDD §3.3 direction.

    Args:
        relation_type: Closed relation vocabulary member.
        from_id: Canonical identifier of the node the relation is stated about.
        to_id: Canonical identifier of the node the relation points at.
        basis: Whether a source states the edge or the engine inferred it.
        condition: Optional qualifier; required for `TRANSFERABLE_TO`.
        status: Review lifecycle of the edge.

    Returns:
        A valid relation carrying synthetic text only.
    """
    return Relation(
        type=relation_type,
        from_id=from_id,
        to_id=to_id,
        basis=basis,
        condition=condition,
        status=status,
    )


def test_entity_identifiers_are_canonical_slugs() -> None:
    """A shared entity accepts only a D-04 canonical identifier, normalised per D-04."""
    assert _skill("Skill:API-Idempotency").id == "skill:api-idempotency"
    assert (
        Concept(
            id="concept:dependency-inversion-principle",
            label="Dependency Inversion Principle",
            definition="Depend on abstractions, not on concretions",
            status=KnowledgeStatus.ACCEPTED,
        ).id
        == "concept:dependency-inversion-principle"
    )
    assert (
        Technology(
            id="technology:aspnet-core-di",
            label="ASP.NET Core dependency injection",
            definition="The framework's built-in service container",
            version_range="8.x",
            status=KnowledgeStatus.PROPOSED,
        ).id
        == "technology:aspnet-core-di"
    )


@pytest.mark.parametrize(
    "identifier",
    [
        "api-idempotency",  # No D-04 type prefix.
        "skill:API Idempotency",  # Free text: a space cannot be in a slug.
        "skill:api_idempotency",  # An underscore is not the chosen separator.
        "concept:dependency-injection",  # Wrong type prefix for a Skill.
        "skill:",  # Empty slug.
        "t1",  # A call-scoped model temporary ID is not a persisted identifier.
    ],
)
def test_entity_rejects_a_non_canonical_identifier(identifier: str) -> None:
    """A free-form or wrongly prefixed identifier is rejected, never stored as a Skill ID."""
    with pytest.raises(ValidationError):
        _skill(identifier)


def test_shared_entity_rejects_owner_and_journey_fields() -> None:
    """T08: shared knowledge has no person scope, so an owner column is an unknown field."""
    payload = _skill().model_dump()
    for scoped_field in ("owner_id", "journey_id"):
        with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
            Skill.model_validate({**payload, scoped_field: "not-part-of-a-shared-entity"})
    assert not {"owner_id", "journey_id"} & set(SharedEntity.model_fields)


def test_three_entities_can_share_one_surface_acronym() -> None:
    """T06: `DI` may name three distinct canonical entities without any contract merge."""
    entities = (
        Concept(
            id="concept:dependency-injection",
            label="Dependency injection",
            definition="Supply a dependency from outside the object that uses it",
            aliases=("DI",),
            status=KnowledgeStatus.ACCEPTED,
        ),
        _skill("skill:constructor-injection", "Constructor injection", aliases=("DI",)),
        Concept(
            id="concept:dependency-inversion-principle",
            label="Dependency Inversion Principle",
            definition="High-level policy and low-level detail both depend on abstractions",
            aliases=("DI",),
            domain="software-engineering",
            status=KnowledgeStatus.ACCEPTED,
        ),
    )

    assert len({entity.id for entity in entities}) == 3
    assert {entity.label for entity in entities} == {
        "Dependency injection",
        "Constructor injection",
        "Dependency Inversion Principle",
    }
    # All three keep the same surface form; a resolver must defer, and no field here collapses them.
    assert {alias for entity in entities for alias in entity.aliases} == {"DI"}
    validate_relation_graph(
        [
            _relation(
                RelationType.RELATED_TO,
                "concept:dependency-injection",
                "skill:constructor-injection",
            ),
            _relation(
                RelationType.RELATED_TO,
                "skill:constructor-injection",
                "concept:dependency-inversion-principle",
            ),
        ],
        {entity.id for entity in entities},
    )


def test_no_contract_merges_entities_by_label() -> None:
    """Two entities with one label stay two: identity comes from the ID, never from the label."""
    first = _skill("skill:api-idempotency", "API idempotency")
    second = _skill("skill:retry-idempotency", "API idempotency")

    assert first.label == second.label
    assert first.id != second.id
    assert first != second
    assert {first.id, second.id} == {"skill:api-idempotency", "skill:retry-idempotency"}


def test_relation_type_basis_and_status_vocabularies_are_closed() -> None:
    """An unknown relation type, basis or status is rejected instead of silently narrowed."""
    for field, invalid in (
        ("type", "PRECEDES"),
        ("basis", "guessed"),
        ("status", "quarantined"),
    ):
        with pytest.raises(ValidationError):
            Relation.model_validate(
                {
                    "type": RelationType.RELATED_TO.value,
                    "from_id": "skill:api-idempotency",
                    "to_id": "skill:concurrency-fundamentals",
                    "basis": RelationBasis.INFERRED.value,
                    "status": KnowledgeStatus.PROPOSED.value,
                    field: invalid,
                }
            )


def test_transfer_relation_requires_a_condition() -> None:
    """A `TRANSFERABLE_TO` edge needs a condition: transfer is never automatically proof."""
    with pytest.raises(ValidationError, match="TRANSFERABLE_TO requires a condition"):
        _relation(
            RelationType.TRANSFERABLE_TO,
            "skill:multiplayer-networking",
            "skill:concurrency-fundamentals",
        )
    edge = _relation(
        RelationType.TRANSFERABLE_TO,
        "skill:multiplayer-networking",
        "skill:concurrency-fundamentals",
        condition="When the target work involves concurrent request handling",
    )
    assert edge.condition is not None


def test_condition_is_refused_where_the_spec_gives_it_no_meaning() -> None:
    """Only `TRANSFERABLE_TO` and `HAS_PREREQUISITE` carry a condition; the rest refuse one."""
    for relation_type in (
        RelationType.RELATED_TO,
        RelationType.IS_SPECIALISATION_OF,
        RelationType.TARGETS,
        RelationType.USES_TECHNOLOGY,
    ):
        with pytest.raises(ValidationError, match="carries no condition"):
            _relation(
                relation_type,
                "skill:api-idempotency",
                "skill:concurrency-fundamentals",
                condition="A condition with no meaning for this relation",
            )
    # The IDD §3.4 edge example is a HAS_PREREQUISITE edge that does carry one.
    assert (
        _relation(
            RelationType.HAS_PREREQUISITE,
            "skill:api-idempotency",
            "skill:concurrency-fundamentals",
            condition="For implementation involving concurrent requests",
        ).condition
        is not None
    )


def test_has_prerequisite_is_stored_from_dependent_to_prerequisite() -> None:
    """The stored edge is `dependent -> prerequisite`; precedence follows `to_id` first."""
    edge = _relation(
        RelationType.HAS_PREREQUISITE,
        "skill:api-idempotency",
        "skill:concurrency-fundamentals",
    )

    # IDD §3.3/§3.4: "API idempotency HAS_PREREQUISITE concurrency fundamentals" means the
    # prerequisite must be considered first, but it is stored after `from_id`.
    assert edge.from_id == "skill:api-idempotency"
    assert edge.to_id == "skill:concurrency-fundamentals"
    # A scheduler that swapped the reading would order idempotency before concurrency fundamentals.
    assert (edge.from_id, edge.to_id) != (edge.to_id, edge.from_id)


def test_valid_change_set_is_accepted() -> None:
    """A consistent change set of prerequisite, association and technology edges is accepted."""
    nodes = {
        "skill:api-idempotency",
        "skill:concurrency-fundamentals",
        "concept:http-semantics",
        "technology:http",
    }
    validate_relation_graph(
        [
            _relation(
                RelationType.HAS_PREREQUISITE,
                "skill:api-idempotency",
                "concept:http-semantics",
            ),
            _relation(
                RelationType.HAS_PREREQUISITE,
                "concept:http-semantics",
                "skill:concurrency-fundamentals",
            ),
            _relation(
                RelationType.RELATED_TO,
                "skill:concurrency-fundamentals",
                "skill:api-idempotency",
            ),
            _relation(RelationType.USES_TECHNOLOGY, "skill:api-idempotency", "technology:http"),
        ],
        nodes,
    )


def test_dangling_endpoint_is_rejected() -> None:
    """An endpoint that is not a node of the change set is rejected with `UNKNOWN_REFERENCE`."""
    with pytest.raises(ContractValidationError, match="is not a node of this change set") as caught:
        validate_relation_graph(
            [
                _relation(
                    RelationType.HAS_PREREQUISITE,
                    "skill:api-idempotency",
                    "skill:missing-prerequisite",
                )
            ],
            {"skill:api-idempotency"},
        )
    assert caught.value.code is ErrorCode.UNKNOWN_REFERENCE


@pytest.mark.parametrize(
    ("relation_type", "from_id", "to_id"),
    [
        (RelationType.HAS_PREREQUISITE, "skill:api-idempotency", "technology:http"),
        (RelationType.TRANSFERABLE_TO, "concept:dependency-injection", "skill:api-idempotency"),
        (RelationType.TARGETS, "skill:api-idempotency", "skill:concurrency-fundamentals"),
        (RelationType.TEACHES, "skill:api-idempotency", "objective:explain-idempotency"),
    ],
)
def test_incompatible_endpoint_kinds_are_rejected(
    relation_type: RelationType,
    from_id: str,
    to_id: str,
) -> None:
    """An edge whose endpoint kinds contradict the IDD §3.3 table is rejected."""
    condition = (
        "Only with a named transfer condition"
        if relation_type is RelationType.TRANSFERABLE_TO
        else None
    )
    with pytest.raises(ContractValidationError, match="does not allow") as caught:
        validate_relation_graph(
            [_relation(relation_type, from_id, to_id, condition=condition)],
            {from_id, to_id},
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_specialisation_must_stay_inside_one_entity_type() -> None:
    """`IS_SPECIALISATION_OF` links a narrower type to the corresponding broader type only."""
    with pytest.raises(ContractValidationError, match="must stay inside one entity type") as caught:
        validate_relation_graph(
            [
                _relation(
                    RelationType.IS_SPECIALISATION_OF,
                    "skill:api-idempotency",
                    "concept:http-semantics",
                )
            ],
            {"skill:api-idempotency", "concept:http-semantics"},
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_relation_needing_an_undefined_identifier_is_rejected() -> None:
    """A row whose endpoint kind has no D-04 grammar is rejected, naming the missing kind (T07)."""
    with pytest.raises(
        ContractValidationError, match="D-04 defines no identifier prefix"
    ) as caught:
        validate_relation_graph(
            [
                _relation(
                    RelationType.SUPPORTS,
                    "evidence:0190f3a0-4444-7000-8000-abcdefabcdef",
                    "skill:api-idempotency",
                )
            ],
            {
                "evidence:0190f3a0-4444-7000-8000-abcdefabcdef",
                "skill:api-idempotency",
            },
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert "competency_claim" in str(caught.value)


def test_unrepresentable_rows_are_exactly_the_claim_rows() -> None:
    """Only `CompetencyClaim` lacks a D-04 prefix, so exactly four IDD §3.3 rows cannot validate."""
    assert UNDEFINED_ENDPOINT_KINDS == {EndpointKind.COMPETENCY_CLAIM}
    assert set(UNREPRESENTABLE_RELATIONS) == {
        RelationType.CLAIMS_COMPETENCY,
        RelationType.ABOUT_SKILL,
        RelationType.SUPPORTS,
        RelationType.CONTRADICTS,
    }
    for kinds in UNREPRESENTABLE_RELATIONS.values():
        assert kinds == (EndpointKind.COMPETENCY_CLAIM,)


def test_journey_scoped_rows_validate_against_the_idd_table() -> None:
    """Every IDD row whose kinds D-04 does name accepts the direction the IDD §3.3 table allows."""
    validate_relation_graph(
        [
            _relation(
                RelationType.REQUIRES,
                "source:0190f3a0-1111-7000-8000-abcdefabcdef",
                "requirement:0190f3a0-2222-7000-8000-abcdefabcdef",
            ),
            _relation(
                RelationType.MAPS_TO_SKILL,
                "requirement:0190f3a0-2222-7000-8000-abcdefabcdef",
                "skill:api-idempotency",
            ),
            _relation(
                RelationType.HAS_EXPERIENCE,
                "profile:0190f3a0-3333-7000-8000-abcdefabcdef",
                "experience:0190f3a0-5555-7000-8000-abcdefabcdef",
            ),
            _relation(
                RelationType.USES_TECHNOLOGY,
                "experience:0190f3a0-5555-7000-8000-abcdefabcdef",
                "technology:http",
            ),
            _relation(
                RelationType.EVALUATES,
                "evaluation:0190f3a0-6666-7000-8000-abcdefabcdef",
                "attempt:0190f3a0-7777-7000-8000-abcdefabcdef",
            ),
            _relation(
                RelationType.REVEALS,
                "evaluation:0190f3a0-6666-7000-8000-abcdefabcdef",
                "observation:0190f3a0-8888-7000-8000-abcdefabcdef",
            ),
            _relation(
                RelationType.ADDRESSES,
                "objective:explain-idempotency",
                "observation:0190f3a0-8888-7000-8000-abcdefabcdef",
            ),
        ],
        {
            "source:0190f3a0-1111-7000-8000-abcdefabcdef",
            "requirement:0190f3a0-2222-7000-8000-abcdefabcdef",
            "profile:0190f3a0-3333-7000-8000-abcdefabcdef",
            "experience:0190f3a0-5555-7000-8000-abcdefabcdef",
            "evaluation:0190f3a0-6666-7000-8000-abcdefabcdef",
            "attempt:0190f3a0-7777-7000-8000-abcdefabcdef",
            "observation:0190f3a0-8888-7000-8000-abcdefabcdef",
            "skill:api-idempotency",
            "technology:http",
            "objective:explain-idempotency",
        },
    )


def test_endpoint_that_is_not_an_idd_entity_type_is_rejected() -> None:
    """A plan, run or journey record is a real identifier but never a relation endpoint."""
    journey_id = "journey:0190f3a0-9999-7000-8000-abcdefabcdef"
    with pytest.raises(ContractValidationError, match="is not a relation endpoint") as caught:
        validate_relation_graph(
            [_relation(RelationType.RELATED_TO, journey_id, "skill:api-idempotency")],
            {journey_id, "skill:api-idempotency"},
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


@pytest.mark.parametrize("identifier", ["t1", "r2", "skill:API Idempotency", "api-idempotency"])
def test_relation_endpoints_are_d04_identifiers(identifier: str) -> None:
    """An endpoint is a persisted D-04 identifier, never a call-scoped temporary ID or free text."""
    with pytest.raises(ValidationError):
        _relation(RelationType.HAS_PREREQUISITE, identifier, "skill:concurrency-fundamentals")


def test_duplicate_edge_is_rejected() -> None:
    """The same relation type between the same endpoints twice is a duplicate canonical key."""
    edge = _relation(
        RelationType.RELATED_TO,
        "skill:api-idempotency",
        "skill:concurrency-fundamentals",
    )
    with pytest.raises(ContractValidationError, match="duplicate RELATED_TO edge") as caught:
        validate_relation_graph(
            [edge, edge.model_copy(update={"basis": RelationBasis.EXPLICIT})],
            {"skill:api-idempotency", "skill:concurrency-fundamentals"},
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT


def test_has_prerequisite_cycle_is_rejected() -> None:
    """A directed prerequisite cycle is rejected: IDD §3.3 requires an acyclic strict subgraph."""
    nodes = {"skill:api-idempotency", "skill:concurrency-fundamentals", "concept:http-semantics"}
    with pytest.raises(
        ContractValidationError, match="HAS_PREREQUISITE subgraph has a cycle"
    ) as caught:
        validate_relation_graph(
            [
                _relation(
                    RelationType.HAS_PREREQUISITE,
                    "skill:api-idempotency",
                    "skill:concurrency-fundamentals",
                ),
                _relation(
                    RelationType.HAS_PREREQUISITE,
                    "skill:concurrency-fundamentals",
                    "concept:http-semantics",
                ),
                _relation(
                    RelationType.HAS_PREREQUISITE,
                    "concept:http-semantics",
                    "skill:api-idempotency",
                ),
            ],
            nodes,
        )
    assert caught.value.code is ErrorCode.INVALID_DOCUMENT
    assert "->" in str(caught.value)


def test_is_specialisation_of_cycle_is_rejected() -> None:
    """A specialisation hierarchy cannot cycle either (IDD §3.3)."""
    with pytest.raises(ContractValidationError, match="IS_SPECIALISATION_OF subgraph has a cycle"):
        validate_relation_graph(
            [
                _relation(
                    RelationType.IS_SPECIALISATION_OF,
                    "skill:api-idempotency",
                    "skill:retry-semantics",
                ),
                _relation(
                    RelationType.IS_SPECIALISATION_OF,
                    "skill:retry-semantics",
                    "skill:api-idempotency",
                ),
            ],
            {"skill:api-idempotency", "skill:retry-semantics"},
        )


def test_related_to_cycle_is_allowed() -> None:
    """Association edges may cycle: IDD §3.3 exempts relatedness from the acyclic rule."""
    validate_relation_graph(
        [
            _relation(
                RelationType.RELATED_TO,
                "concept:dependency-injection",
                "skill:constructor-injection",
            ),
            _relation(
                RelationType.RELATED_TO,
                "skill:constructor-injection",
                "concept:dependency-inversion-principle",
            ),
            _relation(
                RelationType.RELATED_TO,
                "concept:dependency-inversion-principle",
                "concept:dependency-injection",
            ),
        ],
        {
            "concept:dependency-injection",
            "skill:constructor-injection",
            "concept:dependency-inversion-principle",
        },
    )


def test_transferable_to_cycle_is_allowed() -> None:
    """Transfer edges may cycle: IDD §3.3 exempts them, and a condition keeps them advisory."""
    validate_relation_graph(
        [
            _relation(
                RelationType.TRANSFERABLE_TO,
                "skill:multiplayer-networking",
                "skill:concurrency-fundamentals",
                condition="When the target work involves concurrent request handling",
            ),
            _relation(
                RelationType.TRANSFERABLE_TO,
                "skill:concurrency-fundamentals",
                "skill:multiplayer-networking",
                condition="When the target work involves real-time networking",
            ),
        ],
        {"skill:multiplayer-networking", "skill:concurrency-fundamentals"},
    )


def test_transferable_to_cannot_support_a_competency_claim() -> None:
    """Advisory edges are never evidence: only `SUPPORTS` can reach a competency claim."""
    transfer = _relation(
        RelationType.TRANSFERABLE_TO,
        "skill:multiplayer-networking",
        "skill:concurrency-fundamentals",
        condition="When the target work involves concurrent request handling",
    )
    related = _relation(
        RelationType.RELATED_TO,
        "concept:dependency-injection",
        "skill:constructor-injection",
    )
    prerequisite = _relation(
        RelationType.HAS_PREREQUISITE,
        "skill:api-idempotency",
        "skill:concurrency-fundamentals",
    )
    support = _relation(
        RelationType.SUPPORTS,
        "skill:api-idempotency",
        "skill:concurrency-fundamentals",
    )

    assert supports_competency_claim(transfer) is False
    assert supports_competency_claim(related) is False
    assert supports_competency_claim(prerequisite) is False
    assert supports_competency_claim(support) is True


def test_relation_endpoint_table_covers_every_relation_type_exactly_once() -> None:
    """Every IDD §3.3 row declares one endpoint pair, so no relation escapes the table."""
    assert set(RELATION_ENDPOINT_KINDS) == set(RelationType)
    for relation_type, (allowed_from, allowed_to) in RELATION_ENDPOINT_KINDS.items():
        assert allowed_from, f"{relation_type.value} declares no allowed from_id kind"
        assert allowed_to, f"{relation_type.value} declares no allowed to_id kind"


def test_knowledge_models_are_registered_in_the_schema_manifest() -> None:
    """Every knowledge contract is exported, so a schema reader sees the same shapes."""
    exported = {schema_manifest.export_name(target) for target in schema_manifest.SCHEMA_EXPORTS}
    assert {
        "Skill.json",
        "Concept.json",
        "Technology.json",
        "Relation.json",
    } <= exported
